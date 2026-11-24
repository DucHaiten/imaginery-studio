#!/usr/bin/env python3
"""pack SOURCE ARCHIVE | verify ARCHIVE | restore ARCHIVE DESTINATION. No implicit exclusions."""
import argparse
import hashlib
import json
import re
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
SCHEMA = "imaginery.content-addressed-evidence.v1"

def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()

def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()

def relative(name):
    if not isinstance(name, str) or not name or "\\" in name or "\0" in name or ":" in name:
        raise ValueError(f"Invalid virtual path: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or str(path) != name or any(part in (".", "..", "") for part in name.split("/")):
        raise ValueError(f"Unsafe virtual path: {name!r}")
    return path

def target(root, name):
    parts = relative(name).parts
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root) or any(root.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts) + 1)):
        raise ValueError(f"Destination escapes or traverses a symlink: {name}")
    return path

def info(name):
    entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    entry.create_system, entry.compress_type, entry._compresslevel = 3, zipfile.ZIP_DEFLATED, 9
    entry.external_attr = (stat.S_IFREG | 0o444) << 16
    return entry

def verify(archive):
    manifest = json.loads(archive.read("manifest.json"))
    if manifest.get("schema") != SCHEMA:
        raise ValueError("Unsupported manifest schema")
    paths, files, objects = set(), manifest["files"], {}
    for row in manifest["directories"] + files:
        name = str(relative(row["path"]))
        if name in paths or type(row["mode"]) is not int or not 0 <= row["mode"] <= 0o7777:
            raise ValueError(f"Duplicate path or invalid mode: {name}")
        paths.add(name)
    file_paths = {row["path"] for row in files}
    if any(str(parent) in file_paths for name in paths for parent in relative(name).parents):
        raise ValueError("A file is also a parent directory")
    for row in files:
        sha, size = row["sha256"], row["size"]
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha) or type(size) is not int or size < 0:
            raise ValueError("Invalid payload hash or size")
        if sha in objects and objects[sha] != size:
            raise ValueError("Conflicting sizes for one payload")
        objects[sha] = size
    names = archive.namelist()
    if len(names) != len(set(names)) or set(names) != {"manifest.json", *("blobs/" + sha for sha in objects)}:
        raise ValueError("Archive has missing, duplicate, or undeclared members")
    for sha, size in sorted(objects.items()):
        if archive.getinfo("blobs/" + sha).file_size != size:
            raise ValueError(f"Payload size mismatch: {sha}")
        with archive.open("blobs/" + sha) as stream:
            if digest(stream) != sha:
                raise ValueError(f"Payload SHA256 mismatch: {sha}")
    return manifest

def pack(source, output, prefix, excluded):
    source, output = Path(source).resolve(), Path(output).resolve()
    prefix, excluded = str(relative(prefix)), sorted({str(relative(x)) for x in excluded})
    if not source.is_dir() or output.is_relative_to(source):
        raise ValueError("Source must be a directory; archive must be outside it")
    files, directories, objects, found = [], [], {}, set()
    for path in [source, *sorted(source.rglob("*"), key=lambda p: p.relative_to(source).as_posix())]:
        name = prefix if path == source else prefix + "/" + path.relative_to(source).as_posix()
        relative(name)
        metadata = path.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            directories.append({"path": name, "mode": stat.S_IMODE(metadata.st_mode)})
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"Cannot preserve a symlink or special file: {path}")
        if name in excluded:
            found.add(name)
            continue
        with path.open("rb") as stream:
            sha = digest(stream)
        after = path.lstat()
        if any(getattr(after, key) != getattr(metadata, key) for key in ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns")):
            raise ValueError(f"Source changed while hashing: {path}")
        size = metadata.st_size
        files.append({"path": name, "mode": stat.S_IMODE(metadata.st_mode), "sha256": sha, "size": size})
        objects.setdefault(sha, (path, size))
    if found != set(excluded):
        raise ValueError("An explicit exclusion does not identify a source file")
    manifest = {"schema": SCHEMA, "files": files, "directories": directories, "excluded_paths": excluded}
    encoded = canonical(manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x", allowZip64=True) as archive:
        archive.writestr(info("manifest.json"), encoded)
        for sha, (path, _) in sorted(objects.items()):
            with path.open("rb") as stream, archive.open(info("blobs/" + sha), "w", force_zip64=True) as sink:
                shutil.copyfileobj(stream, sink, 1024 * 1024)
    with zipfile.ZipFile(output) as archive:
        verify(archive)
    with output.open("rb") as stream:
        archive_sha = digest(stream)
    summary = {"schema": SCHEMA, "file_count": len(files), "directory_count": len(directories), "unique_payloads": len(objects),
               "source_bytes": sum(row["size"] for row in files), "unique_payload_bytes": sum(size for _, size in objects.values()),
               "archive_bytes": output.stat().st_size, "archive_sha256": archive_sha, "manifest_sha256": hashlib.sha256(encoded).hexdigest(), "excluded_paths": excluded}
    output.with_suffix(output.suffix + ".manifest.json").write_bytes(canonical(summary))
    return summary

def restore(source, destination):
    root = Path(destination).resolve()
    with zipfile.ZipFile(source) as archive:
        manifest = verify(archive)
        for row in manifest["directories"]:
            target(root, row["path"]).mkdir(parents=True, exist_ok=True)
        for row in manifest["files"]:
            path = target(root, row["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                with path.open("rb") as stream:
                    if digest(stream) != row["sha256"]:
                        raise ValueError(f"Existing destination differs: {path}")
            else:
                with archive.open("blobs/" + row["sha256"]) as stream, path.open("xb") as sink:
                    shutil.copyfileobj(stream, sink, 1024 * 1024)
            path.chmod(row["mode"])
        for row in sorted(manifest["directories"], key=lambda r: len(relative(r["path"]).parts), reverse=True):
            target(root, row["path"]).chmod(row["mode"])
    return {"restored_files": len(manifest["files"]), "destination": str(root)}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pack", "verify", "restore")); parser.add_argument("source"); parser.add_argument("destination", nargs="?")
    parser.add_argument("--prefix", default="evidence/p1-ordinary-room-v051"); parser.add_argument("--exclude", action="append", default=[])
    args = parser.parse_args()
    if args.action == "verify":
        with zipfile.ZipFile(args.source) as archive:
            result = verify(archive)
        print(json.dumps({"verified_files": len(result["files"]), "unique_payloads": len({r["sha256"] for r in result["files"]})}))
    else:
        if not args.destination: parser.error("destination is required for pack and restore")
        result = pack(args.source, args.destination, args.prefix, args.exclude) if args.action == "pack" else restore(args.source, args.destination)
        print(json.dumps(result, sort_keys=True))

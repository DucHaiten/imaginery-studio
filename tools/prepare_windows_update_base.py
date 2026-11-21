#!/usr/bin/env python3
"""Restore the verified v0.2 Windows runtime subset for application-update CI."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import zipfile

from verify_split_zip import SplitZipReader, _discover_parts, verify_archive


def selected(relative):
    parts = PurePosixPath(relative).parts
    return (parts and parts[0] in {"runtime", "app", "tools", "vendor", "docs"} or
            parts[:2] in {("assets", "fonts"), ("projects", "00_welcome")} or
            len(parts) == 1)


def restore(archive_path, destination, delete_parts=False):
    if destination.exists():
        raise FileExistsError("Windows baseline destination already exists")
    verification = verify_archive(archive_path)
    parts, _ = _discover_parts(archive_path)
    records = []
    with SplitZipReader(parts) as stream, zipfile.ZipFile(stream) as archive:
        names = set()
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            value = PurePosixPath(entry.filename)
            if (value.is_absolute() or not value.parts or value.parts[0] != "Imaginery-Studio" or
                    any(part in {"", ".", ".."} or ":" in part or "\\" in part for part in value.parts)):
                raise ValueError("Unexpected baseline archive path: " + entry.filename)
            relative = PurePosixPath(*value.parts[1:]).as_posix()
            if not selected(relative):
                continue
            if relative.casefold() in names:
                raise ValueError("Duplicate baseline path: " + relative)
            names.add(relative.casefold())
            mode = entry.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError("Baseline archive contains a symlink: " + relative)
            target = destination.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(entry) as source, target.open("wb") as output:
                while data := source.read(1024 * 1024):
                    output.write(data)
                    digest.update(data)
            if target.stat().st_size != entry.file_size:
                raise RuntimeError("Baseline extraction size mismatch: " + relative)
            if relative.startswith("runtime/"):
                records.append({"path": relative, "bytes": entry.file_size, "sha256": digest.hexdigest()})
    build = json.loads((destination / "runtime/WINDOWS_BUILD.json").read_text(encoding="utf-8"))
    if (build.get("version") != "0.2.0" or
            build.get("source_commit") != "7b748b1a653c41fc7c723fde4602f3a6eecd279d" or
            build.get("hardware_validation", {}).get("windows_cpu") != "passed"):
        raise RuntimeError("Expected the released and validated v0.2.0 Windows runtime")
    record = {"schema_version": 1, "status": "verified_and_restored", "runtime_version": "0.2.0",
              "source_commit": build["source_commit"], "archive_sha256": verification["archive_sha256"],
              "archive_bytes": verification["archive_bytes"], "archive_sha256_and_crc_verified": True,
              "runtime_files": records, "authored_scene_assets_extracted": False}
    (destination / "BASE_RUNTIME_RECORD.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if delete_parts:
        for part in parts:
            part.unlink()
    return {"status": record["status"], "runtime_files": len(records),
            "runtime_bytes": sum(item["bytes"] for item in records), "root": str(destination)}


def restore_library(archive_path, destination, delete_parts=False):
    """Restore the authored asset bytes excluded from the runtime-only cache."""
    verification = verify_archive(archive_path)
    parts, _ = _discover_parts(archive_path)
    records, names = [], set()
    with SplitZipReader(parts) as stream, zipfile.ZipFile(stream) as archive:
        build = json.loads(archive.read('Imaginery-Studio/runtime/WINDOWS_BUILD.json'))
        if (build.get('version') != '0.2.0' or
                build.get('source_commit') != '7b748b1a653c41fc7c723fde4602f3a6eecd279d' or
                build.get('hardware_validation', {}).get('windows_cpu') != 'passed'):
            raise RuntimeError('Expected the exact released v0.2.0 Windows archive')
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            value = PurePosixPath(entry.filename)
            if (value.is_absolute() or not value.parts or value.parts[0] != 'Imaginery-Studio' or
                    any(part in {'', '.', '..'} or ':' in part or '\\' in part for part in value.parts)):
                raise ValueError('Unexpected baseline archive path: '+entry.filename)
            relative = PurePosixPath(*value.parts[1:])
            if relative.parts[:2] != ('assets', 'library'):
                continue
            key = relative.as_posix()
            if key.casefold() in names or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError('Duplicate or symlink library path: '+key)
            names.add(key.casefold())
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            temporary = target.with_name(target.name+'.restore-tmp')
            with archive.open(entry) as source, temporary.open('wb') as output:
                while data := source.read(1024 * 1024):
                    output.write(data); digest.update(data)
            if temporary.stat().st_size != entry.file_size:
                raise RuntimeError('Library extraction size mismatch: '+key)
            if target.is_file():
                with target.open('rb') as existing:
                    if hashlib.file_digest(existing, 'sha256').hexdigest() != digest.hexdigest():
                        temporary.unlink()
                        raise RuntimeError('Existing asset differs from the released bytes: '+key)
            temporary.replace(target)
            records.append({'path':key, 'bytes':entry.file_size, 'sha256':digest.hexdigest()})
    if not records or not (destination/'assets/library/manifest.json').is_file():
        raise RuntimeError('The released archive did not contain its asset library')
    record = {'schema_version':1, 'status':'verified_and_restored',
              'source_commit':build['source_commit'], 'archive_sha256':verification['archive_sha256'],
              'archive_sha256_and_crc_verified':True, 'files':records,
              'file_count':len(records), 'bytes':sum(item['bytes'] for item in records)}
    (destination/'LIBRARY_RESTORE_RECORD.json').write_text(json.dumps(record, indent=2)+'\n', encoding='utf-8')
    if delete_parts:
        for part in parts:
            part.unlink()
    return {'status':record['status'], 'library_files':len(records),
            'library_bytes':record['bytes'], 'root':str(destination)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--delete-parts-after-extract", action="store_true")
    parser.add_argument("--library-only", action="store_true")
    args = parser.parse_args()
    operation = restore_library if args.library_only else restore
    print(json.dumps(operation(args.archive.resolve(), args.destination.resolve(), args.delete_parts_after_extract), indent=2))


if __name__ == "__main__":
    main()

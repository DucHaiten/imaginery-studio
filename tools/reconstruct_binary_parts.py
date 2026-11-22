"""Reconstruct a published binary from ordered parts and verify every SHA256.

Usage: python tools/reconstruct_binary_parts.py path/to/file.parts.json
Use --output to write to a different path. An existing unequal output is kept.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile


def reconstruct(manifest_path: Path, output: Path | None = None):
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "imaginery.binary-parts.v1":
        raise ValueError("Unsupported binary-parts manifest")
    filename = manifest["filename"]
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise ValueError("The output filename must be a single path component")
    if not manifest.get("parts"):
        raise ValueError("The ordered part list is empty")
    output = Path(output).resolve() if output else manifest_path.parent / filename
    output.parent.mkdir(parents=True, exist_ok=True)
    expected_size, expected_hash = manifest["bytes"], manifest["sha256"]
    if output.exists():
        if output.is_file() and output.stat().st_size == expected_size:
            with output.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == expected_hash:
                    return {"output": str(output), "bytes": expected_size,
                            "sha256": expected_hash, "existing_output_verified": True}
        raise FileExistsError("An unequal output already exists: " + str(output))
    combined, count, seen = hashlib.sha256(), 0, set()
    with tempfile.NamedTemporaryFile(prefix="." + output.name + ".",
                                     dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            for row in manifest["parts"]:
                name = row["filename"]
                if not isinstance(name, str) or Path(name).name != name or name in seen:
                    raise ValueError("Part names must be unique single path components")
                seen.add(name)
                part = manifest_path.parent / name
                if part.is_symlink() or not part.is_file():
                    raise ValueError("Missing regular part: " + name)
                digest, size = hashlib.sha256(), 0
                with part.open("rb") as source:
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(block)
                        combined.update(block)
                        stream.write(block)
                        size += len(block)
                if size != row["bytes"] or digest.hexdigest() != row["sha256"]:
                    raise ValueError("Part size or SHA256 mismatch: " + name)
                count += size
            if count != expected_size or combined.hexdigest() != expected_hash:
                raise ValueError("Reconstructed size or SHA256 mismatch")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    # Exclusive destination creation preserves an output created concurrently.
    try:
        output.hardlink_to(temporary)
    finally:
        temporary.unlink(missing_ok=True)
    return {"output": str(output), "bytes": count, "sha256": combined.hexdigest(),
            "verified_parts": len(seen), "existing_output_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(json.dumps(reconstruct(args.manifest, args.output), indent=2))


if __name__ == "__main__":
    main()

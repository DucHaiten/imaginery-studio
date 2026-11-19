#!/usr/bin/env python3
"""Join a release ZIP's numbered parts, then verify its published SHA256."""
import argparse
import hashlib
from pathlib import Path
import shutil


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--delete-parts", action="store_true")
    args = parser.parse_args()
    target = args.archive.resolve()
    parts = sorted(target.parent.glob(target.name + ".part[0-9][0-9][0-9]"))
    if not parts:
        parts = sorted(target.parent.glob(target.name + ".[0-9][0-9][0-9]"))
    if not target.is_file():
        if not parts:
            raise FileNotFoundError("Archive and numbered parts are missing: " + str(target))
        numbers = [int(path.name[-3:]) for path in parts]
        if numbers != list(range(numbers[0], numbers[0] + len(numbers))) or numbers[0] not in {0, 1}:
            raise RuntimeError("Release parts have a missing or invalid number")
        temporary = target.with_suffix(target.suffix + ".joining")
        with temporary.open("wb") as output:
            for part in parts:
                with part.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        temporary.replace(target)
    checksums = [target.with_suffix(target.suffix + ".sha256"), target.parent / "SHA256SUMS"]
    expected = None
    for path in checksums:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            words = line.split()
            if len(words) >= 2 and words[-1].lstrip("*") == target.name:
                expected = words[0]
    if expected is None:
        raise RuntimeError("Published archive SHA256 is missing")
    actual = sha(target)
    if actual.lower() != expected.lower():
        raise RuntimeError("Archive SHA256 mismatch")
    if args.delete_parts:
        for part in parts:
            part.unlink()
    print(actual + "  " + target.name)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verify a release ZIP or its numbered parts without creating a joined copy."""
from __future__ import annotations

import argparse
from bisect import bisect_right
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
import zipfile


class ArchiveVerificationError(ValueError):
    """Verification failed; ``report`` retains the available hashes/evidence."""
    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


class SplitZipReader(io.RawIOBase):
    """Read-only seekable concatenation, opening at most one part at a time."""
    def __init__(self, parts):
        super().__init__()
        self.parts = [Path(part) for part in parts]
        if not self.parts:
            raise ValueError("At least one archive part is required")
        self.sizes = [part.stat().st_size for part in self.parts]
        self.offsets = [0]
        for size in self.sizes:
            self.offsets.append(self.offsets[-1] + size)
        self.size = self.offsets[-1]
        self.position = 0
        self._stream = None
        self._part_index = None

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        self._checkClosed()
        return self.position

    def seek(self, offset, whence=os.SEEK_SET):
        self._checkClosed()
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = self.position + offset
        elif whence == os.SEEK_END:
            position = self.size + offset
        else:
            raise ValueError("Invalid seek origin")
        if position < 0:
            raise ValueError("Cannot seek before the start of the archive")
        self.position = position
        return position

    def readinto(self, buffer):
        self._checkClosed()
        view = memoryview(buffer).cast("B")
        wanted = min(len(view), max(0, self.size - self.position))
        completed = 0
        while completed < wanted:
            index = bisect_right(self.offsets, self.position) - 1
            if index != self._part_index:
                if self._stream is not None:
                    self._stream.close()
                self._stream = self.parts[index].open("rb")
                self._part_index = index
            local = self.position - self.offsets[index]
            count = min(wanted - completed, self.sizes[index] - local)
            self._stream.seek(local)
            received = self._stream.readinto(view[completed:completed + count])
            if not received:
                raise OSError("Archive part became truncated while reading: " + str(self.parts[index]))
            completed += received
            self.position += received
        return completed

    def read(self, size=-1):
        self._checkClosed()
        remaining = max(0, self.size - self.position)
        size = remaining if size is None or size < 0 else min(size, remaining)
        buffer = bytearray(size)
        count = self.readinto(buffer)
        return bytes(buffer[:count])

    def close(self):
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        super().close()


def _discover_parts(target):
    if target.is_file():
        return [target], "zip"
    pattern = re.compile(re.escape(target.name) + r"\.part([0-9]{3,})$")
    numbered = []
    for path in target.parent.glob(target.name + ".part*"):
        match = pattern.fullmatch(path.name)
        if match and path.is_file():
            numbered.append((int(match.group(1)), path))
    numbered.sort(key=lambda item: (item[0], item[1].name))
    if not numbered:
        raise FileNotFoundError("ZIP and numbered parts are missing: " + str(target))
    for expected, (number, path) in enumerate(numbered, start=1):
        if number != expected:
            raise ValueError(f"Archive parts must be contiguous from .part001; expected {expected:03d}, found {path.name}")
    return [path for _, path in numbered], "split_zip"


def _expected_sha256(target):
    sidecar = target.with_name(target.name + ".sha256")
    matches = []
    for line in sidecar.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if re.fullmatch(r"[0-9a-fA-F]{64}", line):
            matches.append(line.lower())
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?(.+)", line)
        if match and match.group(2).strip() in {target.name, "./" + target.name}:
            matches.append(match.group(1).lower())
    if not matches or len(set(matches)) != 1:
        raise ValueError("Archive SHA256 is missing or ambiguous in " + str(sidecar))
    return matches[0], sidecar


def verify_archive(target):
    """Check concatenated SHA256 and every ZIP member CRC; raise on any failure.

    ``target`` is the logical ``name.zip`` even when only numbered parts exist.
    The returned JSON-compatible report includes each physical part's size/hash.
    No archive extraction or joined output file is created.
    """
    target = Path(target).expanduser().resolve()
    started = time.monotonic()
    report = {"schema_version": 1, "status": "running", "archive": str(target),
              "stage": "discovery", "parts": [], "joined_copy_created": False,
              "sha256_verified": False, "zip_crc_verified": False}
    try:
        parts, kind = _discover_parts(target)
        report["storage"] = kind
        report["part_count"] = len(parts)
        report["stage"] = "checksum"
        expected, sidecar = _expected_sha256(target)
        report.update(expected_sha256=expected, checksum_file=str(sidecar))
        combined = hashlib.sha256()
        fingerprints = []
        for path in parts:
            initial = path.stat()
            fingerprints.append((initial.st_size, initial.st_mtime_ns))
            digest, count = hashlib.sha256(), 0
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    combined.update(chunk)
                    digest.update(chunk)
                    count += len(chunk)
            report["parts"].append({"path": str(path), "name": path.name,
                                    "bytes": count, "sha256": digest.hexdigest()})
            if count != initial.st_size:
                raise ValueError("Archive part changed size during checksum: " + str(path))
        actual = combined.hexdigest()
        report.update(archive_bytes=sum(part["bytes"] for part in report["parts"]), archive_sha256=actual)
        if actual != expected:
            raise ValueError(f"Archive SHA256 mismatch: expected {expected}, received {actual}")
        report["sha256_verified"] = True
        report["stage"] = "crc"
        with SplitZipReader(parts) as stream, zipfile.ZipFile(stream, "r") as archive:
            entries = archive.infolist()
            report.update(entry_count=len(entries), file_count=sum(not entry.is_dir() for entry in entries),
                uncompressed_bytes=sum(entry.file_size for entry in entries),
                member_compressed_bytes=sum(entry.compress_size for entry in entries))
            bad_member = archive.testzip()
            if bad_member is not None:
                report["bad_member"] = bad_member
                raise ValueError("ZIP member CRC or header failed: " + bad_member)
        for path, initial in zip(parts, fingerprints):
            final = path.stat()
            if (final.st_size, final.st_mtime_ns) != initial:
                raise ValueError("Archive part changed during verification: " + str(path))
        report.update(status="passed", stage="complete", zip_crc_verified=True)
        report["elapsed_seconds"] = time.monotonic() - started
        return report
    except Exception as exc:
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}", elapsed_seconds=time.monotonic() - started)
        raise ArchiveVerificationError(str(exc), report) from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Logical ZIP path, without .part001")
    parser.add_argument("--output", type=Path, help="Write a JSON verification receipt, including failures")
    args = parser.parse_args(argv)
    try:
        report = verify_archive(args.archive)
        code = 0
    except ArchiveVerificationError as exc:
        report, code = exc.report, 1
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

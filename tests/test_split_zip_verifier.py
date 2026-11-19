"""Small real archives exercise member/header boundaries and failure paths."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

SPEC = importlib.util.spec_from_file_location("verify_split_zip", Path(__file__).resolve().parents[1] / "tools/verify_split_zip.py")
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


def archive_bytes():
    stream = io.BytesIO()
    contents = {"ảnh/đèn.txt": "Ánh sáng và vật liệu\n".encode("utf-8"),
                "mesh/data.bin": bytes(range(256)) * 3, "empty/": b""}
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data, compress_type=zipfile.ZIP_STORED if name.endswith(".txt") else zipfile.ZIP_DEFLATED)
    return stream.getvalue(), contents


def write_split(target, data):
    # Seventeen-byte parts divide local headers, UTF-8 names, member payloads,
    # the central directory, and the end-of-central-directory record.
    parts = []
    for index, offset in enumerate(range(0, len(data), 17), start=1):
        path = target.with_name(target.name + f".part{index:03d}")
        path.write_bytes(data[offset:offset + 17])
        parts.append(path)
    target.with_name(target.name + ".sha256").write_text(hashlib.sha256(data).hexdigest() + "  " + target.name + "\n", encoding="utf-8")
    return parts


class SplitZipVerifierTests(unittest.TestCase):
    def test_direct_split_unicode_checksum_crc_and_gap(self):
        data, contents = archive_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            direct = root / "direct.zip"
            direct.write_bytes(data)
            direct.with_name(direct.name + ".sha256").write_text(hashlib.sha256(data).hexdigest() + "  direct.zip\n")
            report = verifier.verify_archive(direct)
            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["storage"], "zip")
            logical = root / "bản thử.zip"
            parts = write_split(logical, data)
            report = verifier.verify_archive(logical)
            self.assertTrue(report["sha256_verified"] and report["zip_crc_verified"])
            self.assertEqual(report["archive_bytes"], len(data))
            self.assertEqual(report["entry_count"], len(contents))
            self.assertEqual(report["uncompressed_bytes"], sum(map(len, contents.values())))
            self.assertEqual(report["part_count"], len(parts))
            self.assertEqual(report["parts"][0]["sha256"], hashlib.sha256(data[:17]).hexdigest())
            self.assertFalse(logical.exists(), "Verification must not join a second full ZIP")
            with verifier.SplitZipReader(parts) as reader:
                reader.seek(11)
                self.assertEqual(reader.read(39), data[11:50])
                reader.seek(-22, 2)
                self.assertEqual(reader.read(), data[-22:])
                with zipfile.ZipFile(reader) as archive:
                    self.assertIsNone(archive.testzip())
                    for name, expected in contents.items():
                        self.assertEqual(archive.read(name), expected)
            checksum = logical.with_name(logical.name + ".sha256")
            checksum.write_text("0" * 64 + "  " + logical.name + "\n", encoding="utf-8")
            with self.assertRaises(verifier.ArchiveVerificationError) as failure:
                verifier.verify_archive(logical)
            self.assertEqual(failure.exception.report["stage"], "checksum")
            self.assertEqual(len(failure.exception.report["parts"]), len(parts))
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entry = archive.getinfo("ảnh/đèn.txt")
                offset = entry.header_offset + 30 + len(entry.filename.encode("utf-8")) + len(entry.extra)
            damaged = bytearray(data)
            damaged[offset] ^= 1
            write_split(logical, damaged)
            with self.assertRaises(verifier.ArchiveVerificationError) as failure:
                verifier.verify_archive(logical)
            self.assertTrue(failure.exception.report["sha256_verified"])
            self.assertEqual(failure.exception.report["stage"], "crc")
            self.assertEqual(failure.exception.report["bad_member"], "ảnh/đèn.txt")
            parts[1].unlink()
            with self.assertRaises(verifier.ArchiveVerificationError) as failure:
                verifier.verify_archive(logical)
            self.assertEqual(failure.exception.report["stage"], "discovery")


if __name__ == "__main__":
    unittest.main()

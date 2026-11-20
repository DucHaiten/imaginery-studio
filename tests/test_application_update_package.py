"""Versioned update identity, integrity and reversible installation contracts."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock
import zipfile


TOOLS = Path(__file__).resolve().parents[1] / "tools"


def load(name):
    spec = importlib.util.spec_from_file_location("package_test_" + name, TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


package = load("package_application_update")
installer = load("install_application_update")


class ApplicationUpdatePackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="imaginery-update-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        for name in ("app/imaginery", "docs", "tools", "tests", "runtime", "projects", "assets"):
            (self.source / name).mkdir(parents=True, exist_ok=True)
        self.write("app/imaginery/__init__.py", '__version__ = "0.3.1"\n')
        self.write("app/imaginery/update_fixture.py", "VALUE = 'new application'\n")
        self.write("launch.py", "# application launcher fixture\n")
        self.write("README.md", "Update fixture\n")
        for version in ("0.3.0", "0.3.1"):
            self.write(f"docs/APPLICATION_UPDATE_v{version}.md", f"Install {version}\n")
        shutil.copy2(TOOLS.parent / "requirements-runtime.txt", self.source / "requirements-runtime.txt")
        for name in ("install_application_update.py", "Install-Application-Update.cmd",
                     "Install-Application-Update.ps1", "install-application-update.sh"):
            shutil.copy2(TOOLS / name, self.source / "tools" / name)
        for folder in ("runtime", "projects", "assets"):
            self.write(folder + "/keep.bin", "protected content\n")

    def write(self, relative, content):
        (self.source / relative).write_text(content, encoding="utf-8")

    def build(self, output="dist"):
        with mock.patch.object(sys, "path", [str(TOOLS), *sys.path]):
            return package.build(self.source, self.root / output, "a" * 40)

    def test_versioned_archive_preserves_source_and_accepts_prior_releases(self):
        for version in ("0.3.0", "0.3.1"):
            with self.subTest(version=version):
                self.write("app/imaginery/__init__.py", f'__version__ = "{version}"\n')
                report = self.build("dist-" + version)
                archive = Path(report["archive"])
                self.assertEqual(archive.name, f"Imaginery_Studio_Application_Update_v{version}.zip")
                self.assertEqual(report["version"], version)
                self.assertEqual(report["source_commit"], "a" * 40)
                self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), report["archive_sha256"])
                self.assertEqual(archive.with_suffix(".zip.sha256").read_text(encoding="utf-8"),
                                 report["archive_sha256"] + "  " + archive.name + "\n")
                with zipfile.ZipFile(archive) as stream:
                    self.assertIsNone(stream.testzip())
                    extracted = self.root / ("extracted-" + version)
                    stream.extractall(extracted)
                manifest = installer.validate_package(extracted)
                self.assertEqual(manifest["version"], version)
                expected = ["0.2.0", "0.3.0"] + (["0.3.1"] if version == "0.3.1" else [])
                self.assertEqual(manifest["compatible_application_versions"], expected)
                self.assertTrue(all(item["path"].split("/")[0] not in {"runtime", "projects", "assets"}
                                    for item in manifest["files"]))
                self.assertEqual((extracted / "README_UPDATE.md").read_text(encoding="utf-8"), f"Install {version}\n")

    def test_install_and_rollback_preserve_runtime_and_user_content(self):
        report = self.build()
        stage = Path(report["stage"])
        manifest = installer.validate_package(stage)
        target = self.root / "Studio with spaces"
        (target / "app/imaginery").mkdir(parents=True)
        old_version = b'__version__ = "0.3.0"\n'
        (target / "app/imaginery/__init__.py").write_bytes(old_version)
        for folder in ("runtime", "projects", "assets"):
            (target / folder).mkdir()
            (target / folder / "keep.bin").write_bytes((folder + " preserved").encode())
        protected = {p: p.read_bytes() for folder in ("runtime", "projects", "assets")
                     for p in (target / folder).iterdir()}
        with installer.update_lock(target):
            result = installer.install(target, stage, manifest, {"scope": "transaction fixture without native runtime execution"})
        self.assertEqual(result["version"], "0.3.1")
        self.assertEqual(installer.app_version(target), "0.3.1")
        self.assertTrue((target / "app/imaginery/update_fixture.py").is_file())
        with installer.update_lock(target):
            result = installer.rollback(target)
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual((target / "app/imaginery/__init__.py").read_bytes(), old_version)
        self.assertFalse((target / "app/imaginery/update_fixture.py").exists())
        for path, data in protected.items():
            self.assertEqual(path.read_bytes(), data)

    def test_payload_tampering_and_mismatched_release_version_are_rejected(self):
        stage = Path(self.build()["stage"])
        init = stage / "payload/app/imaginery/__init__.py"
        init.write_text('__version__ = "0.3.2"\n', encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "Payload checksum"):
            installer.validate_package(stage)
        manifest_path = stage / "UPDATE_MANIFEST.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in manifest["files"]:
            if item["path"] == "app/imaginery/__init__.py":
                item.update(bytes=init.stat().st_size, sha256=hashlib.sha256(init.read_bytes()).hexdigest())
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "version does not match"):
            installer.validate_package(stage)

    def test_runtime_replacement_and_other_version_family_are_rejected(self):
        stage = Path(self.build()["stage"])
        manifest_path = stage / "UPDATE_MANIFEST.json"
        original = json.loads(manifest_path.read_text(encoding="utf-8"))
        for changed in ({"runtime_files_replaced": 1}, {"project_and_asset_files_replaced": 1},
                        {"runtime_baseline": "0.3.0"}, {"version": "0.4.0"}):
            with self.subTest(changed=changed):
                manifest_path.write_text(json.dumps(dict(original, **changed)), encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    installer.validate_package(stage)

    def test_version_parser_rejects_non_release_strings(self):
        self.assertEqual(installer.parse_application_version("0.3.1"), (0, 3, 1))
        for value in (None, "v0.3.1", "0.3", "0.3.01", "0.3.1-beta", "0.3.1/../../runtime"):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeError):
                    installer.parse_application_version(value)


if __name__ == "__main__":
    unittest.main()

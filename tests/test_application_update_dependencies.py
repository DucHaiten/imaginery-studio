"""The application overlay must accept the shipped OS-specific runtime pins."""
import importlib.util
from pathlib import Path
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


package = load("package_application_update")
installer = load("install_application_update")


class ApplicationUpdateDependencyTests(unittest.TestCase):
    def setUp(self):
        lines = (TOOLS.parent / "requirements-runtime.txt").read_text(encoding="utf-8").splitlines()
        raw = dict(line.strip().split("==", 1) for line in lines if line.strip() and not line.startswith("#"))
        self.pins = {name.lower().replace("_", "-"): version for name, version in raw.items()}
        self.platforms = package.runtime_dependencies_by_platform(self.pins)
        self.manifest = {"runtime_dependencies_by_platform": self.platforms}

    def test_only_the_proven_platform_difference_changes(self):
        self.assertEqual(self.platforms["Windows"], self.pins)
        difference = {key: value for key, value in self.platforms["Linux"].items() if value != self.pins[key]}
        self.assertEqual(difference, {"pycparser": "3.0"})
        self.assertEqual(self.platforms["Windows"]["pycparser"], "3.12")
        for system in ("Windows", "Linux"):
            self.assertEqual(installer.validate_dependency_versions(self.manifest, self.platforms[system], system), self.platforms[system])

    def test_other_platform_pin_and_changed_shared_dependency_are_rejected(self):
        for system, wrong in [("Windows", "3.0"), ("Linux", "3.12")]:
            actual = dict(self.platforms[system], pycparser=wrong)
            with self.subTest(system=system, package="pycparser"):
                with self.assertRaisesRegex(RuntimeError, "pycparser"):
                    installer.validate_dependency_versions(self.manifest, actual, system)
            actual = dict(self.platforms[system], mitsuba="0.0.0")
            with self.subTest(system=system, package="mitsuba"):
                with self.assertRaisesRegex(RuntimeError, "mitsuba"):
                    installer.validate_dependency_versions(self.manifest, actual, system)

    def test_missing_platform_contract_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "validated runtime pins"):
            installer.validate_dependency_versions({}, self.pins, "Linux")


if __name__ == "__main__":
    unittest.main()

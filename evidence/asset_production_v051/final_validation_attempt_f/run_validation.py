from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
import zipfile


out = Path(__file__).resolve().parent
root = out.parents[2]
if (out / "summary.json").exists() or (out / "pytest.log").exists():
    raise SystemExit("Evidence already exists. Preserve this attempt and select a new output folder.")
os.chdir(root)
sys.path[:0] = [str(root / "app"), str(root / "runtime/python")]
from imaginery.provenance import implementation_hash
from imaginery.store import atomic_json


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def app_hashes():
    return {
        str(p.relative_to(root)): sha(p)
        for p in sorted((root / "app").rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }


prior_path = root / "evidence/asset_production_v051/final_validation_attempt_e/summary.json"
prior = json.loads(prior_path.read_text())
tests = list(dict.fromkeys(prior["test_modules"] + [
    "tests/test_asset_consumer_v051.py",
    "tests/test_asset_qualification_harness_v051.py",
    "tests/test_continuation_reconcile_v051.py",
    "tests/test_authoring_topology_v051.py",
    "tests/test_asset_topology_v051.py",
    "tests/test_diagnosis_request_preflight_v051.py",
]))


def test_hashes():
    paths = {p for p in (root / "tests").rglob("*.py") if "__pycache__" not in p.parts}
    if (root / "conftest.py").is_file():
        paths.add(root / "conftest.py")
    return {str(p.relative_to(root)): sha(p) for p in sorted(paths)}


def retain_source_bytes(label, hashes):
    mismatches = []
    archive = out / (label + "-sources.zip")
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, expected in sorted(hashes.items()):
            payload = (root / name).read_bytes()
            actual = hashlib.sha256(payload).hexdigest()
            if actual != expected:
                mismatches.append({"path": name, "expected": expected, "actual": actual})
            zf.writestr(name, payload)
    return {"path": str(archive.relative_to(root)), "sha256": sha(archive),
            "bytes": archive.stat().st_size, "file_count": len(hashes), "mismatches": mismatches}


def config_hashes():
    return {
        name: sha(root / name)
        for name in ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini")
        if (root / name).is_file()
    }


command = [sys.executable, "-m", "pytest", "-q", "--disable-warnings",
           f"--junitxml={out / 'results.xml'}", *tests]
settings = {
    "PYTHONPATH": "app:runtime/python",
    "IMAGINERY_ROOT": str(root),
    "QT_QPA_PLATFORM": "offscreen",
    "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
}
env = dict(os.environ)
env.update(settings)
before = app_hashes()
test_before = test_hashes()
config_before = config_hashes()
impl_before = implementation_hash()
before_archive = retain_source_bytes("before", {**before, **test_before, **config_before})
versions = {}
for name in ("numpy", "trimesh", "python-fcl", "mitsuba", "drjit", "pytest", "Pillow", "pygltflib", "jsonschema"):
    try:
        versions[name] = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        versions[name] = None

summary = {
    "schema": "imaginery.asset-production-final-validation.v051",
    "status": "running",
    "goal_id": "IS-MASTER-2026-11-22-R1",
    "started_at_utc": now(),
    "command": command,
    "shell_command": shlex.join(["env", *[f"{key}={value}" for key, value in settings.items()], *command]),
    "runner_command": [sys.executable, str(Path(__file__).resolve())],
    "runner_sha256": sha(__file__),
    "environment": settings,
    "source_baseline_commit": "12f7efde55c82634d312933cae6fb65b7d12d693",
    "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "platform": platform.platform(),
    "python": sys.version,
    "python_executable": sys.executable,
    "runtime_python_path": str((root / "runtime/python").resolve()),
    "runtime_versions": versions,
    "test_modules": tests,
    "test_source_scope": "All Python sources under tests, including selected modules, imported fixture helpers and conftest files, plus repository-root conftest.py when present.",
    "source_archive_before": before_archive,
    "prior_selection_source": str(prior_path.relative_to(root)),
    "prior_selection_sha256": sha(prior_path),
    "application_sources_before": before,
    "test_sources_before": test_before,
    "pytest_configuration_before": config_before,
    "implementation_hash_before": impl_before,
    "final_product_acceptance": False,
    "scope": str(len(tests)) + " selected affected regression modules, real native mesh/UV/topology/asset integration and exact continuation recovery on Linux CPU. Full studio replacement and other platform acceptance remain open.",
}
atomic_json(out / "summary.json", summary)
(out / "command.txt").write_text(summary["shell_command"] + "\n", encoding="utf-8")
start = time.monotonic()
print(json.dumps({"event": "started", "test_modules": len(tests),
                  "app_files": len(before), "test_files": len(test_before),
                  "implementation_hash": impl_before}), flush=True)
with (out / "pytest.log").open("wb", buffering=0) as log:
    proc = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    printed = 0.0
    while proc.poll() is None:
        elapsed = time.monotonic() - start
        if elapsed - printed >= 30:
            raw = (out / "pytest.log").read_bytes()
            progress = {"event": "running", "elapsed_seconds": round(elapsed, 2),
                        "log_bytes": len(raw), "latest_output": raw[-1200:].decode("utf-8", errors="replace")}
            atomic_json(out / "progress.json", progress)
            print(json.dumps(progress), flush=True)
            printed = elapsed
        time.sleep(1)
code = proc.returncode
after = app_hashes()
test_after = test_hashes()
config_after = config_hashes()
impl_after = implementation_hash()
after_archive = retain_source_bytes("after", {**after, **test_after, **config_after})
changed = sorted(key for key in set(before) | set(after) if before.get(key) != after.get(key))
changed_tests = sorted(key for key in set(test_before) | set(test_after) if test_before.get(key) != test_after.get(key))
changed_config = sorted(key for key in set(config_before) | set(config_after) if config_before.get(key) != config_after.get(key))
counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
failures = []
if (out / "results.xml").is_file():
    tree = ET.parse(out / "results.xml").getroot()
    suites = [tree] if tree.tag == "testsuite" else list(tree.findall("testsuite"))
    for suite in suites:
        for name in counts:
            counts[name] += int(suite.attrib.get(name, 0))
        for case in suite.findall("testcase"):
            for kind in ("failure", "error"):
                for issue in case.findall(kind):
                    failures.append({"classname": case.attrib.get("classname"),
                                     "name": case.attrib.get("name"), "kind": kind,
                                     "message": issue.attrib.get("message"), "detail": issue.text})
stable = not changed and not changed_tests and not changed_config and impl_before == impl_after and not before_archive["mismatches"] and not after_archive["mismatches"]
passed = code == 0 and counts["tests"] > 0 and not counts["failures"] and not counts["errors"]
summary.update(
    status="passed" if passed and stable else "invalidated" if passed else "failed",
    finished_at_utc=now(), elapsed_seconds=time.monotonic() - start, exit_code=code,
    application_sources_after=after, test_sources_after=test_after,
    source_archive_after=after_archive,
    pytest_configuration_after=config_after, implementation_hash_after=impl_after,
    application_sources_unchanged=not changed, test_sources_unchanged=not changed_tests,
    pytest_configuration_unchanged=not changed_config,
    implementation_unchanged=impl_before == impl_after,
    changed_application_sources=changed, changed_test_sources=changed_tests,
    changed_pytest_configuration=changed_config, counts=counts,
    passed=counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"],
    failures=failures,
    artifacts=[{"path": str(p.relative_to(root)), "sha256": sha(p), "bytes": p.stat().st_size}
               for p in (Path(__file__).resolve(), out / "command.txt", out / "pytest.log", out / "results.xml",
                         out / "before-sources.zip", out / "after-sources.zip")
               if p.is_file()],
)
atomic_json(out / "summary.json", summary)
print(json.dumps({"event": "finished", "status": summary["status"], "counts": counts,
                  "passed": summary["passed"], "elapsed_seconds": summary["elapsed_seconds"],
                  "changed_application_sources": changed, "changed_test_sources": changed_tests,
                  "changed_pytest_configuration": changed_config, "implementation_hash": impl_after}), flush=True)
raise SystemExit(code if code else 0 if summary["status"] == "passed" else 2)

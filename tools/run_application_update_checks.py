#!/usr/bin/env python3
"""Run targeted R2 checks in an updated app with its unchanged bundled runtime."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

TARGET_TESTS = ["test_temporal.py", "test_motion_guides.py", "test_video_r2.py"]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_runtime(studio):
    record = json.loads((studio / "BASE_RUNTIME_RECORD.json").read_text(encoding="utf-8"))
    expected = {item["path"]: item for item in record["runtime_files"]}
    actual = {p.relative_to(studio).as_posix(): p for p in (studio / "runtime").rglob("*")
              if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}
    expected = {path: item for path, item in expected.items() if "__pycache__" not in Path(path).parts and not path.endswith(".pyc")}
    if set(expected) != set(actual):
        raise RuntimeError("Runtime file set changed during application update")
    for relative, item in expected.items():
        path = actual[relative]
        if path.stat().st_size != item["bytes"] or sha256(path) != item["sha256"]:
            raise RuntimeError("Runtime file changed: " + relative)
    return {"status": "unchanged", "files": len(expected), "baseline_source_commit": record["source_commit"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path, required=True)
    parser.add_argument("--test-deps", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    root, deps, out = args.studio.resolve(), args.test_deps.resolve(), args.output_dir.resolve()
    if out.exists():
        raise FileExistsError("Use a fresh application validation directory")
    out.mkdir(parents=True)
    python = root / ("runtime/cpython/python.exe" if sys.platform == "win32" else "runtime/cpython/bin/python3.12")
    if not python.is_file():
        raise FileNotFoundError(python)
    tests = [root / "tests" / filename for filename in TARGET_TESTS]
    for test in tests:
        if not test.is_file():
            raise FileNotFoundError(test)
    probe = root / "tools/verify_r2_runtime.py"
    if not probe.is_file():
        raise FileNotFoundError(probe)
    started = time.monotonic()
    report = {"schema_version": 1, "status": "running", "platform": platform.platform(),
              "application_release": json.loads((root / "APPLICATION_RELEASE.json").read_text(encoding="utf-8")),
              "gpu_hardware_revalidated": False, "checks": {}}
    env = dict(os.environ, IMAGINERY_ROOT=str(root), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", QT_QPA_PLATFORM="offscreen", IMAGINERY_RENDER_THREADS="2",
               DRJIT_CACHE_DIR=str(out / "kernel-cache"))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(root / "runtime/lib") + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    try:
        report["checks"]["runtime_before"] = verify_runtime(root)
        code = ("import sys;from pathlib import Path;root=Path(sys.argv[1]);"
                "sys.path[:0]=[sys.argv[2],str(root/'runtime/python'),str(root/'app')];"
                "from imaginery.runtime_paths import configure_runtime;configure_runtime(root);"
                "import pytest;raise SystemExit(pytest.main(sys.argv[3:]))")
        command = [str(python), "-I", "-B", "-X", "utf8", "-c", code, str(root), str(deps),
                   *map(str, tests), "-q", "--junitxml=" + str(out / "targeted-tests.xml")]
        completed = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        (out / "targeted-tests.stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (out / "targeted-tests.stderr.txt").write_text(completed.stderr, encoding="utf-8")
        report["checks"]["targeted_tests"] = {"exit_code": completed.returncode, "tests": TARGET_TESTS}
        if completed.returncode:
            raise RuntimeError("Targeted R2 tests failed; see retained stdout/stderr")
        command = [str(python), "-I", "-B", "-X", "utf8", str(probe), "--output", str(out / "native-r2.json"), "--work-dir", str(out / "native-r2-work")]
        completed = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        (out / "native-r2.stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (out / "native-r2.stderr.txt").write_text(completed.stderr, encoding="utf-8")
        native = json.loads((out / "native-r2.json").read_text(encoding="utf-8")) if (out / "native-r2.json").is_file() else {}
        report["checks"]["native_r2"] = {"exit_code": completed.returncode, "report": native}
        if completed.returncode or native.get("status") != "passed":
            raise RuntimeError("Native R2 guide/video check did not pass")
        report["checks"]["runtime_after"] = verify_runtime(root)
        report["status"] = "passed"
    except Exception as exc:
        report.update(status="failed", error=str(exc))
    report["elapsed_seconds"] = time.monotonic() - started
    (out / "APPLICATION_UPDATE_VALIDATION.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "report": str(out / "APPLICATION_UPDATE_VALIDATION.json"), "elapsed_seconds": report["elapsed_seconds"]}, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

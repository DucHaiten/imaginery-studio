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

TARGET_TESTS = ["test_temporal.py", "test_motion_guides.py", "test_video_r2.py",
                "test_application_update_dependencies.py"]
CLEAN_EXIT_RUNS = 5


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
               PYTHONUTF8="1", PYTHONFAULTHANDLER="1", QT_QPA_PLATFORM="offscreen", IMAGINERY_RENDER_THREADS="2",
               DRJIT_CACHE_DIR=str(out / "kernel-cache"))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(root / "runtime/lib") + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    def execute(command, label):
        process_env = dict(env, IMAGINERY_NATIVE_LIFECYCLE_TRACE=str(out / (label + ".lifecycle.jsonl")))
        completed = subprocess.run(command, cwd=root, env=process_env, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=1200)
        (out / (label + ".stdout.txt")).write_text(completed.stdout, encoding="utf-8")
        (out / (label + ".stderr.txt")).write_text(completed.stderr, encoding="utf-8")
        print(json.dumps({"phase": label, "exit_code": completed.returncode,
                          "exit_hex": hex(completed.returncode & 0xFFFFFFFF)}), flush=True)
        if completed.returncode:
            print(completed.stdout[-20000:], flush=True)
            print(completed.stderr[-20000:], flush=True)
        return completed

    try:
        report["checks"]["runtime_before"] = verify_runtime(root)
        code = ("import sys;from pathlib import Path;root=Path(sys.argv[1]);"
                "sys.path[:0]=[sys.argv[2],str(root/'runtime/python'),str(root/'app')];"
                "from imaginery.runtime_paths import configure_runtime;configure_runtime(root);"
                "import pytest;raise SystemExit(pytest.main(sys.argv[3:]))")
        bootstrap = [str(python), "-I", "-B", "-X", "utf8", "-X", "faulthandler", "-c", code, str(root), str(deps)]
        attempts = []
        first_failure = None
        # Previous Windows runs passed every assertion but intermittently
        # crashed during native shutdown. A fixed cold/warm process sequence
        # must all exit cleanly; a later success cannot erase an earlier error.
        for index in range(CLEAN_EXIT_RUNS):
            label = "targeted-tests" if index == 0 else "targeted-tests-" + str(index + 1)
            command = [*bootstrap, *map(str, tests), "-q", "--junitxml=" + str(out / (label + ".xml"))]
            completed = execute(command, label)
            attempts.append({"attempt": index + 1, "exit_code": completed.returncode,
                             "exit_hex": hex(completed.returncode & 0xFFFFFFFF)})
            if completed.returncode and first_failure is None:
                first_failure = completed
        completed = first_failure or completed
        report["checks"]["targeted_tests"] = {"exit_code": completed.returncode, "tests": TARGET_TESTS,
                                              "clean_exit_runs_required": CLEAN_EXIT_RUNS, "attempts": attempts}
        failures = []
        if completed.returncode:
            failures.append("Targeted R2 test process did not exit successfully")
            # A native exception after pytest's summary is still a failure.
            # Separate processes identify the responsible subsystem while
            # preserving the original combined-process failure as a gate.
            if completed.returncode < 0 or completed.returncode > 255:
                isolated = {}
                for test in tests:
                    label = "isolated-" + test.stem
                    result = execute([*bootstrap, str(test), "-q", "--junitxml=" + str(out / (label + ".xml"))], label)
                    isolated[test.name] = {"exit_code": result.returncode,
                                           "exit_hex": hex(result.returncode & 0xFFFFFFFF)}
                report["checks"]["native_exit_diagnostics"] = isolated
        cleanup = ("import pytest\nresult = pytest.main(sys.argv[3:])\n"
                   "from imaginery import renderer as renderer_module\n"
                   "renderer_module.release_native_resources()\n"
                   "print('Explicit product native resource release completed', flush=True)\n"
                   "raise SystemExit(result)")
        cleanup_code = code.replace("import pytest;raise SystemExit(pytest.main(sys.argv[3:]))", cleanup)
        cleanup_bootstrap = bootstrap.copy()
        cleanup_bootstrap[cleanup_bootstrap.index("-c") + 1] = cleanup_code
        release_attempts = []
        for index in range(CLEAN_EXIT_RUNS):
            label = "diagnostic-native-release-" + str(index + 1)
            result = execute([*cleanup_bootstrap, *map(str, tests), "-q",
                              "--junitxml=" + str(out / (label + ".xml"))], label)
            release_attempts.append({"attempt": index + 1, "exit_code": result.returncode,
                                     "exit_hex": hex(result.returncode & 0xFFFFFFFF)})
        all_released = all(attempt["exit_code"] == 0 for attempt in release_attempts)
        report["checks"]["explicit_native_release_diagnostic"] = {
            "clean_exit_runs_required": CLEAN_EXIT_RUNS, "attempts": release_attempts,
            "all_exited_successfully": all_released,
            "scope": "Five explicit calls to the product native resource operation; original failure remains a release gate"}
        if not all_released:
            failures.append("Explicit product native resource release did not produce five clean process exits")
        command = [str(python), "-I", "-B", "-X", "utf8", "-X", "faulthandler", str(probe),
                   "--output", str(out / "native-r2.json"), "--work-dir", str(out / "native-r2-work")]
        completed = execute(command, "native-r2")
        native = json.loads((out / "native-r2.json").read_text(encoding="utf-8")) if (out / "native-r2.json").is_file() else {}
        report["checks"]["native_r2"] = {"exit_code": completed.returncode, "report": native}
        if completed.returncode or native.get("status") != "passed":
            failures.append("Native R2 guide/video process did not pass and exit successfully")
        report["checks"]["runtime_after"] = verify_runtime(root)
        if failures:
            raise RuntimeError("; ".join(failures) + "; see retained stdout/stderr")
        report["status"] = "passed"
    except Exception as exc:
        report.update(status="failed", error=str(exc))
    report["elapsed_seconds"] = time.monotonic() - started
    (out / "APPLICATION_UPDATE_VALIDATION.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "report": str(out / "APPLICATION_UPDATE_VALIDATION.json"), "elapsed_seconds": report["elapsed_seconds"]}, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Run native R2 lifecycle and connected workflow checks on the preserved runtime."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

TARGET_TESTS = ["test_temporal.py", "test_motion_guides.py", "test_video_r2.py",
                "test_application_update_dependencies.py", "test_opaque_directional.py"]
UPGRADE_TESTS = ["test_assets_upgrade.py", "test_geometry_upgrade.py", "test_provenance_upgrade.py",
                 "test_portability_upgrade.py", "test_recipe_upgrade.py", "test_job_upgrade.py",
                 "test_video_upgrade.py", "test_workflow_upgrade.py", "test_narrative_upgrade.py",
                 "test_service_upgrade.py", "test_review_upgrade.py", "test_store.py", "test_service.py", "test_assets.py",
                 "test_geometry.py", "test_physics.py", "test_bindings.py", "test_recipes.py",
                 "test_animation_pipeline.py", "test_runtime_overlay.py", "test_runtime_provenance.py"]
CLEAN_EXIT_RUNS = 5
UPGRADE_CLEAN_EXIT_RUNS = 5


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
    parser.add_argument("--native-exit-observer", type=Path,
                        help="Optional Windows diagnostic observer; never changes the release gate")
    parser.add_argument("--native-fault-tracer", type=Path,
                        help="Optional CI-only native exception recorder for normal Windows children")
    args = parser.parse_args()
    root, deps, out = args.studio.resolve(), args.test_deps.resolve(), args.output_dir.resolve()
    if out.exists():
        raise FileExistsError("Use a fresh application validation directory")
    out.mkdir(parents=True)
    python = root / ("runtime/cpython/python.exe" if sys.platform == "win32" else "runtime/cpython/bin/python3.12")
    if not python.is_file():
        raise FileNotFoundError(python)
    tests = [root / "tests" / filename for filename in TARGET_TESTS]
    upgrade_tests = [root / "tests" / filename for filename in UPGRADE_TESTS]
    for test in tests + upgrade_tests:
        if not test.is_file():
            raise FileNotFoundError(test)
    probe = root / "tools/verify_r2_runtime.py"
    if not probe.is_file():
        raise FileNotFoundError(probe)
    entrypoint_probe = root / "tools/verify_application_exit.py"
    if not entrypoint_probe.is_file():
        raise FileNotFoundError(entrypoint_probe)
    started = time.monotonic()
    started_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    report = {"schema_version": 1, "status": "running", "platform": platform.platform(),
              "started_utc": started_utc,
              "application_release": json.loads((root / "APPLICATION_RELEASE.json").read_text(encoding="utf-8")),
              "gpu_hardware_revalidated": False, "checks": {}}
    expected_core = report["application_release"].get("application_native_core") if sys.platform == "win32" else None
    env = dict(os.environ, IMAGINERY_ROOT=str(root), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", PYTHONFAULTHANDLER="1", QT_QPA_PLATFORM="offscreen", IMAGINERY_RENDER_THREADS="2",
               DRJIT_CACHE_DIR=str(out / "kernel-cache"))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(root / "runtime/lib") + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    def execute(command, label, extra_env=None):
        process_env = dict(env, IMAGINERY_NATIVE_LIFECYCLE_TRACE=str(out / (label + ".lifecycle.jsonl")),
                           IMAGINERY_FAILED_VIDEO_EVIDENCE=str(out / (label + "-failed-video")))
        process_env.update(extra_env or {})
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

    def lifecycle_order(label, require_last_marker=False):
        path = out / (label + ".lifecycle.jsonl")
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
        if require_last_marker:
            # Connected tests launch native workers which inherit this trace
            # path. A worker's successful release cannot prove that pytest's
            # own process released its native state before finalization.
            owners = {record["pid"] for record in records
                      if record["event"] in ("bootstrap.begin", "bootstrap.atexit.last")}
            records = [record for record in records if record.get("pid") in owners] if len(owners) == 1 else []
        events = [record["event"] for record in records]
        first_atexit = events.index("atexit.begin") if "atexit.begin" in events else len(events)
        result = {"explicit_release_before_atexit": "release.complete" in events[:first_atexit],
                  "atexit_completed": "atexit.complete" in events}
        if require_last_marker:
            result["last_bootstrap_atexit_completed"] = "bootstrap.atexit.last" in events
            if expected_core:
                identities = [record.get("identity") for record in records if record["event"] == "bootstrap.native_core"]
                expected_dlls = {item["name"]: item["sha256"] for item in expected_core["dlls"]}
                result["native_core_identity_verified"] = len(identities) == 2 and all(
                    isinstance(identity, dict) and identity.get("manifest_sha256") == expected_core["manifest_sha256"] and
                    identity.get("llvm_context_ownership") == "drjit" and identity.get("llvm_global_context_used") is False and
                    {item["name"]: item["sha256"] for item in identity.get("dlls", [])} == expected_dlls
                    for identity in identities)
        return result

    try:
        report["checks"]["runtime_before"] = verify_runtime(root)
        if sys.platform == "win32" and not expected_core:
            raise RuntimeError("Windows qualification requires the application native overlay identity")
        code = ("import sys, os, atexit, json;from pathlib import Path;root=Path(sys.argv[1]);"
                "sys.path[:0]=[sys.argv[2],str(root/'runtime/python'),str(root/'app')]\n"
                "def bootstrap_last_atexit(path=os.environ['IMAGINERY_NATIVE_LIFECYCLE_TRACE'], line=json.dumps({'event':'bootstrap.atexit.last','pid':os.getpid()})+'\\n'):\n"
                "    with open(path, 'a', encoding='utf-8') as stream: stream.write(line)\n"
                "atexit.register(bootstrap_last_atexit)\n"
                "def bootstrap_event(event, **details):\n"
                "    with open(os.environ['IMAGINERY_NATIVE_LIFECYCLE_TRACE'], 'a', encoding='utf-8') as stream:\n"
                "        stream.write(json.dumps({'event':event, 'pid':os.getpid(), **details})+'\\n')\n"
                "bootstrap_event('bootstrap.begin')\n"
                "from imaginery.runtime_paths import configure_runtime, native_core_identity;configure_runtime(root);"
                "bootstrap_event('bootstrap.native_core', identity=native_core_identity());"
                "import pytest, os\n"
                "try:\n"
                "    result = pytest.main(sys.argv[3:])\n"
                "finally:\n"
                "    bootstrap_event('bootstrap.pytest.returned', result=locals().get('result'))\n"
                "    bootstrap_event('bootstrap.native_core', identity=native_core_identity())\n"
                "    if sys.platform == 'win32' and os.environ.get('IMAGINERY_NATIVE_FAULT_TRACER_DLL'):\n"
                "        import ctypes\n"
                "        native_tracer = ctypes.WinDLL(os.environ['IMAGINERY_NATIVE_FAULT_TRACER_DLL'])\n"
                "        native_tracer.ImagineryInstallNativeFaultTrace.argtypes = [ctypes.c_wchar_p]\n"
                "        native_tracer.ImagineryInstallNativeFaultTrace.restype = ctypes.c_uint32\n"
                "        tracer_error = native_tracer.ImagineryInstallNativeFaultTrace(os.environ['IMAGINERY_NATIVE_FAULT_TRACE'])\n"
                "        if tracer_error: raise RuntimeError('Native diagnostic recorder initialization failed: ' + str(tracer_error))\n"
                "    from imaginery.renderer import release_native_resources\n"
                "    release_native_resources()\n"
                "raise SystemExit(result)")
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
            lifecycle = lifecycle_order(label, require_last_marker=True)
            attempts.append({"attempt": index + 1, "exit_code": completed.returncode,
                             "exit_hex": hex(completed.returncode & 0xFFFFFFFF), **lifecycle})
            if (completed.returncode or not all(lifecycle.values())) and first_failure is None:
                first_failure = completed
        completed = first_failure or completed
        report["checks"]["targeted_tests"] = {"exit_code": completed.returncode, "tests": TARGET_TESTS,
                                              "clean_exit_runs_required": CLEAN_EXIT_RUNS, "attempts": attempts,
                                              "lifecycle": "Explicit product native resource release before interpreter finalization"}
        failures = []
        if first_failure is not None:
            failures.append("Targeted R2 test process did not exit successfully with verified native lifecycle ordering")
            # A native exception after pytest's summary is still a failure.
            # Separate processes identify the responsible subsystem while
            # preserving the original combined-process failure as a gate.
            if any(attempt["exit_code"] < 0 or attempt["exit_code"] > 255 for attempt in attempts):
                isolated = {}
                for test in tests:
                    label = "isolated-" + test.stem
                    result = execute([*bootstrap, str(test), "-q", "--junitxml=" + str(out / (label + ".xml"))], label)
                    isolated[test.name] = {"exit_code": result.returncode,
                                           "exit_hex": hex(result.returncode & 0xFFFFFFFF)}
                report["checks"]["native_exit_diagnostics"] = isolated
                if sys.platform == "win32" and args.native_fault_tracer:
                    tracer = args.native_fault_tracer.resolve()
                    if not tracer.is_file():
                        raise FileNotFoundError(tracer)
                    captures = []
                    for index in range(3):
                        label = "traced-native-exit-" + str(index + 1)
                        trace = out / (label + ".native.jsonl")
                        result = execute([*bootstrap, *map(str, tests), "-q", "--junitxml=" + str(out / (label + ".xml"))], label,
                                         {"IMAGINERY_NATIVE_FAULT_TRACER_DLL": str(tracer),
                                          "IMAGINERY_NATIVE_FAULT_TRACE": str(trace),
                                          "DRJIT_CACHE_DIR": str(out / (label + "-diagnostic") / "kernel-cache")})
                        records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.is_file() else []
                        captures.append({"exit_code": result.returncode, "exit_hex": hex(result.returncode & 0xFFFFFFFF),
                                         "native_trace": trace.name,
                                         "installed": any(r.get("event") == "trace.installed" and r.get("success") for r in records),
                                         "exceptions": [r for r in records if r.get("event") == "exception"]})
                    report["checks"]["native_exception_capture"] = {
                        "scope": "CI-only read-only native callback in normal children after pytest returns; each diagnostic has a fresh kernel cache to exercise LLVM compilation; original failing gate is preserved",
                        "tracer_sha256": sha256(tracer), "captures": captures}
                elif sys.platform == "win32" and args.native_exit_observer:
                    observer = args.native_exit_observer.resolve()
                    if not observer.is_file():
                        raise FileNotFoundError(observer)
                    observed = []
                    # Fixed diagnostic captures retain the earlier failing gate.
                    # Windows receives every non-loader exception unchanged.
                    for index in range(3):
                        label = "observed-native-exit-" + str(index + 1)
                        trace = out / (label + ".native.jsonl")
                        result = execute([str(observer), "--log", str(trace), "--", *bootstrap,
                                          *map(str, tests), "-q", "--junitxml=" + str(out / (label + ".xml"))], label,
                                         {"_NO_DEBUG_HEAP": "1"})
                        records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.is_file() else []
                        observed.append({"exit_code": result.returncode,
                                         "exit_hex": hex(result.returncode & 0xFFFFFFFF),
                                         "native_trace": trace.name,
                                         "exceptions": [r for r in records if r.get("event") == "exception"],
                                         "child_exits": [r for r in records if r.get("event") == "process.exit"]})
                    report["checks"]["native_exception_capture"] = {
                        "scope": "Diagnostic only; original five-process gate failure is preserved",
                        "heap_request": "Standard Windows heap: _NO_DEBUG_HEAP=1 in observed children only",
                        "observer_sha256": sha256(observer), "captures": observed}
        tracer = None
        if sys.platform == "win32" and args.native_fault_tracer:
            tracer = args.native_fault_tracer.resolve()
            if not tracer.is_file():
                raise FileNotFoundError(tracer)
        connected_attempts = []
        connected_first_failure = None
        connected_cache = out / "connected-workflow-kernel-cache"
        connected = report["checks"]["connected_workflow"] = {
            "status": "running", "tests": UPGRADE_TESTS,
            "clean_exit_runs_required": UPGRADE_CLEAN_EXIT_RUNS,
            "cache_policy": "Five fresh processes: cold, warm, warm, cold, cold. Cold processes use three independent initially empty caches.",
            "kernel_cache": str(connected_cache), "attempts": connected_attempts,
            "scope": "Actual import/export, geometry, closure, job ownership, media, goal and accepted-state regressions"}
        for index in range(UPGRADE_CLEAN_EXIT_RUNS):
            label = "connected-workflow-tests" if index == 0 else "connected-workflow-tests-" + str(index + 1)
            cache = connected_cache if index < 3 else out / (label + "-cold") / "kernel-cache"
            cache_mode = "cold" if index == 0 or index >= 3 else "warm"
            cache_files_before = sum(p.is_file() for p in cache.rglob("*")) if cache.is_dir() else 0
            if cache_mode == "cold" and cache_files_before:
                raise RuntimeError("Cold native qualification cache was not empty: " + str(cache))
            connected_env = {"DRJIT_CACHE_DIR": str(cache)}
            if tracer is not None:
                trace = out / (label + ".native.jsonl")
                connected_env.update(IMAGINERY_NATIVE_FAULT_TRACER_DLL=str(tracer),
                                     IMAGINERY_NATIVE_FAULT_TRACE=str(trace))
            completed = execute([*bootstrap, *map(str, upgrade_tests), "-q", "--junitxml=" + str(out / (label + ".xml"))], label,
                                connected_env)
            lifecycle = lifecycle_order(label, require_last_marker=True)
            attempt = {"attempt": index + 1, "label": label, "exit_code": completed.returncode,
                       "exit_hex": hex(completed.returncode & 0xFFFFFFFF), **lifecycle,
                       "cache_mode": cache_mode, "kernel_cache": str(cache),
                       "kernel_cache_files_before": cache_files_before,
                       "kernel_cache_files_after": sum(p.is_file() for p in cache.rglob("*")) if cache.is_dir() else 0,
                       "failure_reasons": []}
            if tracer is not None:
                records, malformed = [], []
                if trace.is_file():
                    for number, line in enumerate(trace.read_text(encoding="utf-8").splitlines(), 1):
                        try:
                            records.append(json.loads(line))
                        except ValueError:
                            malformed.append({"line": number, "text": line})
                installed = any(record.get("event") == "trace.installed" and record.get("success") for record in records)
                attempt["native_exception_capture"] = {
                    "scope": "CI-only read-only native callback installed after pytest returns and before explicit native release; no exit override, recovery or exception handling",
                    "tracer_sha256": sha256(tracer), "native_trace": trace.name,
                    "installed": installed,
                    "module_snapshots": sum(record.get("event") == "module.snapshot" for record in records),
                    "exceptions": [record for record in records if record.get("event") == "exception"],
                    "malformed_lines": malformed}
                if not installed or malformed:
                    attempt["failure_reasons"].append("Native fault recorder did not produce a valid installation trace")
                if attempt["native_exception_capture"]["exceptions"]:
                    attempt["failure_reasons"].append("Native exception recorded during normal shutdown")
                if expected_core:
                    observed = {}
                    for item in expected_core["dlls"]:
                        matches = [record for record in records if record.get("event") == "module.snapshot" and
                                   Path(record.get("path", "")).name.lower() == item["name"]]
                        wanted = root / "app/imaginery/_native/windows" / item["name"]
                        observed[item["name"]] = {"module_count": len(matches), "paths": [record["path"] for record in matches]}
                        if len(matches) != 1 or not Path(matches[0]["path"]).samefile(wanted):
                            attempt["failure_reasons"].append("Process did not use exactly one application-owned " + item["name"])
                    attempt["native_core_modules"] = observed
            if cache_mode == "cold" and not attempt["kernel_cache_files_after"]:
                attempt["failure_reasons"].append("Cold process did not produce any retained JIT kernel cache evidence")
            if completed.returncode:
                attempt["failure_reasons"].append("Connected workflow process returned " + attempt["exit_hex"])
            if not all(lifecycle.values()):
                attempt["failure_reasons"].append("Parent native release ordering was not verified")
            attempt["status"] = "failed" if attempt["failure_reasons"] else "passed"
            connected_attempts.append(attempt)
            if attempt["failure_reasons"] and connected_first_failure is None:
                connected_first_failure = attempt
        representative = connected_first_failure or connected_attempts[-1]
        connected.update(status="failed" if connected_first_failure else "passed",
                         exit_code=representative["exit_code"], exit_hex=representative["exit_hex"],
                         first_failure_attempt=connected_first_failure["attempt"] if connected_first_failure else None,
                         representative_attempt=representative["attempt"])
        connected.update({key: all(attempt[key] for attempt in connected_attempts) for key in lifecycle})
        if tracer is not None:
            connected["native_exception_capture"] = representative["native_exception_capture"]
        if connected_first_failure is not None:
            failures.append("Connected workflow clean-exit gate failed in attempt " +
                            str(connected_first_failure["attempt"]) + "; later attempts cannot erase this failure")
        if expected_core:
            core_processes = attempts + connected_attempts
            report["checks"]["native_overlay"] = {
                "status": "passed" if all(a.get("native_core_identity_verified") for a in core_processes) else "failed",
                "manifest_sha256": expected_core["manifest_sha256"],
                "application_native_core": expected_core,
                "processes_verified": sum(bool(a.get("native_core_identity_verified")) for a in core_processes),
                "processes_required": len(core_processes),
                "scope": "Actual loaded module paths checked before and after pytest; connected tracer also requires exactly one mapping of each owned DLL"}
            if report["checks"]["native_overlay"]["status"] != "passed":
                failures.append("Application-owned native implementation was not verified in every qualification process")
        command = [str(python), "-I", "-B", "-X", "utf8", "-X", "faulthandler", str(probe),
                   "--output", str(out / "native-r2.json"), "--work-dir", str(out / "native-r2-work")]
        completed = execute(command, "native-r2")
        native = json.loads((out / "native-r2.json").read_text(encoding="utf-8")) if (out / "native-r2.json").is_file() else {}
        lifecycle = lifecycle_order("native-r2")
        report["checks"]["native_r2"] = {"exit_code": completed.returncode, "report": native, **lifecycle}
        if completed.returncode or native.get("status") != "passed" or not all(lifecycle.values()):
            failures.append("Native R2 guide/video process did not pass and exit successfully")
        command = [str(python), "-I", "-B", "-X", "utf8", "-X", "faulthandler", str(entrypoint_probe),
                   "--root", str(root), "--output", str(out / "native-entrypoints.json"),
                   "--work-dir", str(out / "native-entrypoints-work")]
        completed = execute(command, "native-entrypoints")
        entrypoints = json.loads((out / "native-entrypoints.json").read_text(encoding="utf-8")) if (out / "native-entrypoints.json").is_file() else {}
        report["checks"]["native_entrypoints"] = {"exit_code": completed.returncode, "report": entrypoints}
        if completed.returncode or entrypoints.get("status") != "passed":
            failures.append("Real CLI, persistent render worker or Qt main did not release native state and exit successfully")
        if sys.platform == "win32":
            shell = shutil.which("pwsh") or shutil.which("powershell")
            if shell:
                script = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$since = [DateTimeOffset]::Parse($env:IMAGINERY_EVENT_START).LocalDateTime
try {
    $events = @(Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1001; StartTime=$since} -ErrorAction Stop |
        Where-Object { $_.Message -match 'python(\.exe|312)' } |
        ForEach-Object { @{id=$_.Id; provider=$_.ProviderName; time=$_.TimeCreated.ToUniversalTime().ToString('o'); message=$_.Message; xml=$_.ToXml()} })
    @{status='collected'; events=$events} | ConvertTo-Json -Depth 6 -Compress
} catch {
    if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') {
        @{status='no_matching_events'; events=@()} | ConvertTo-Json -Compress
    } else {
        @{status='read_error'; error=$_.Exception.Message; events=@()} | ConvertTo-Json -Compress
    }
}
'''
                result = execute([shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                 "windows-application-events", {"IMAGINERY_EVENT_START": started_utc})
                try:
                    events = json.loads(result.stdout)
                except ValueError:
                    events = {"status": "invalid_response", "exit_code": result.returncode}
                report["checks"]["windows_application_events"] = events
                (out / "windows-application-events.json").write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
            else:
                report["checks"]["windows_application_events"] = {"status": "powershell_unavailable"}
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

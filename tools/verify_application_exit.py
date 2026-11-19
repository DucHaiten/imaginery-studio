#!/usr/bin/env python3
"""Verify real CLI, persistent-worker and Qt entrypoints release native state."""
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
import traceback


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def configure(root):
    os.environ["IMAGINERY_ROOT"] = str(root)
    sys.path[:0] = [str(root / "app"), str(root / "runtime/python")]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)


def fixture(work):
    from imaginery.store import ProjectStore, empty_project
    source = empty_project("Native entrypoint exit fixture")
    source.update(id="entrypoint-exit-fixture", seed=4723)
    source["camera"].update(position=[0, -3, 1.5], target=[0, 0, .5], profile="neutral")
    source["render"].update(width=32, height=24, spp=2, batch_spp=2, tile_size=32,
                            max_depth=2, denoise=False, backend="mitsuba", device="cpu")
    source["entities"] = [{"id": "sphere", "kind": "sphere", "position": [0, 0, .5],
                           "rotation": [0, 0, 0], "scale": [1, 1, 1], "material": "default",
                           "params": {"radius": .5}, "geometry": {}, "visible": True}]
    project = work / "project"
    ProjectStore.create(project, source=source)
    # This fixture contains only a native sphere, with no procedural assets,
    # fields, animation or dependencies requiring a separate compilation pass.
    write_json(work / "snapshot.json", source)
    write_json(work / "settings.json", source["render"])
    return project


def frame_evidence(frame):
    if frame.get("status") != "completed" or frame.get("dimensions") != [32, 24]:
        raise AssertionError("The tiny native render did not complete at 32 by 24 pixels")
    if frame.get("sampling", {}).get("complete_pixel_samples") != 32 * 24 * 2:
        raise AssertionError("The tiny native render did not complete its requested samples")
    paths = frame["paths"]
    png, exr = Path(paths["png"]), Path(paths["linear_exr"])
    if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n" or exr.read_bytes()[:4] != b"\x76\x2f\x31\x01":
        raise AssertionError("The native output is missing its PNG or linear EXR")
    return {"dimensions": frame["dimensions"], "samples_per_pixel": 2,
            "png": str(png), "linear_exr": str(exr), "backend": frame["renderer"]["backend"],
            "variant": frame["renderer"]["variant"],
            "scene_cache_hit": frame.get("scene_audit", {}).get("scene_cache", {}).get("hit")}


def lifecycle_evidence(path):
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
    by_pid = {}
    for record in records:
        by_pid.setdefault(str(record["pid"]), []).append(record["event"])
    processes = []
    for pid, events in by_pid.items():
        initialized = "atexit.registered" in events
        first_atexit = events.index("atexit.begin") if "atexit.begin" in events else len(events)
        explicit = "release.complete" in events[:first_atexit]
        ended = "atexit.complete" in events
        processes.append({"pid": int(pid), "native_initialized": initialized,
                          "explicit_release_before_atexit": explicit, "atexit_completed": ended,
                          "events": events, "passed": not initialized or (explicit and ended)})
    native = [item for item in processes if item["native_initialized"]]
    return {"path": str(path), "native_processes": len(native), "processes": processes,
            "passed": bool(native) and all(item["passed"] for item in processes)}


def ui_child(root, work):
    """Call ui.main itself; let its finally, not this verifier, release state."""
    configure(root)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from imaginery import ui
    from imaginery.renderer import render_snapshot
    app = QApplication.instance() or QApplication(["Imaginery entrypoint exit check"])
    state = {"status": "running", "exit_method": "QApplication.exit(0), without window.close()"}
    objects = {}
    started = time.monotonic()
    poll = QTimer()
    poll.setInterval(40)

    def step():
        try:
            if time.monotonic() - started > 180:
                raise TimeoutError("Qt entrypoint render or device discovery did not finish")
            if "window" not in objects:
                windows = [w for w in app.topLevelWidgets() if isinstance(w, ui.StudioWindow)]
                if not windows:
                    return
                window = objects["window"] = windows[0]
                window.live.setChecked(False)
                job_id = window.render_scene("render")
                if not job_id:
                    raise AssertionError("Qt could not submit the tiny native render")
                objects["job_id"] = job_id
            window = objects["window"]
            job = window.manager.status(objects["job_id"])
            if job["status"] not in ui.TERMINAL or not window.device_refresh_button.isEnabled():
                return
            if not window.manager.jobs[objects["job_id"]]["_done"].is_set():
                return
            if job["status"] != "completed":
                raise AssertionError("Qt render failed: " + str(job.get("error")))
            state["worker_frame"] = frame_evidence(job["result"])
            worker = objects["worker"] = window.manager._worker_holder[0]
            state["worker_pid"] = worker.pid
            # Populate a real, small native cache in the GUI process as well.
            # This checks ui.main's explicit release with native state already
            # alive; the GUI worker remains a separate actual product process.
            native = render_snapshot(window.store.snapshot(), window.store.project_dir,
                                     work / "ui-parent-native-frame")
            state["gui_process_frame"] = frame_evidence(native)
            state["native_gui_pid"] = os.getpid()
            poll.stop()
            app.exit(0)
        except Exception as exc:
            state.update(status="failed", error=str(exc), traceback=traceback.format_exc())
            poll.stop()
            app.exit(1)

    poll.timeout.connect(step)
    poll.start()
    code = ui.main(["--project", str(work / "project"), "--no-auto-render", "--offscreen"])
    window, worker = objects.get("window"), objects.get("worker")
    state["main_exit_code"] = code
    state["window_shutdown_complete"] = bool(window and getattr(window, "_shutdown_complete", False))
    state["manager_worker_released"] = bool(window and window.manager._worker_holder[0] is None)
    state["worker_exit_code"] = worker.poll() if worker else None
    passed = (code == 0 and state["status"] != "failed" and state["window_shutdown_complete"]
              and state["manager_worker_released"] and state["worker_exit_code"] == 0)
    state["status"] = "passed" if passed else "failed"
    write_json(work / "ui-child.json", state)
    return 0 if passed else 1


def verify(root, work):
    configure(root)
    from imaginery.process_utils import process_group_options, terminate_process_tree
    python = root / ("runtime/cpython/python.exe" if os.name == "nt" else "runtime/cpython/bin/python3.12")
    if not python.is_file():
        raise FileNotFoundError(python)
    if work.exists():
        raise FileExistsError("Use a fresh --work-dir: " + str(work))
    work.mkdir(parents=True)
    project = fixture(work)
    env = dict(os.environ, IMAGINERY_ROOT=str(root), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", PYTHONFAULTHANDLER="1", QT_QPA_PLATFORM="offscreen",
               IMAGINERY_RENDER_THREADS="2", DRJIT_CACHE_DIR=str(work / "kernel-cache"))
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(root / "runtime/lib") + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    prefix = [str(python), "-I", "-B", "-X", "utf8", "-X", "faulthandler"]
    bootstrap = ("import sys,runpy;from pathlib import Path;root=Path(sys.argv.pop(1));"
                 "sys.path[:0]=[str(root/'app'),str(root/'runtime/python')];"
                 "from imaginery.runtime_paths import configure_runtime;configure_runtime(root);"
                 "module=sys.argv.pop(1);sys.argv[0]=module;runpy.run_module(module,run_name='__main__')")

    def module(name, arguments):
        return [*prefix, "-c", bootstrap, str(root), name, *arguments]

    def execute(label, command, input_text=None):
        trace = work / (label + ".lifecycle.jsonl")
        process_env = dict(env, IMAGINERY_NATIVE_LIFECYCLE_TRACE=str(trace))
        started = time.monotonic()
        with (work / (label + ".stdout.txt")).open("w", encoding="utf-8") as stdout, \
             (work / (label + ".stderr.txt")).open("w", encoding="utf-8") as stderr:
            process = subprocess.Popen(command, cwd=root, env=process_env, stdin=subprocess.PIPE,
                                       stdout=stdout, stderr=stderr, text=True, encoding="utf-8",
                                       **process_group_options())
            timeout = False
            try:
                process.communicate(input_text, timeout=240)
            except subprocess.TimeoutExpired:
                timeout = True
                terminate_process_tree(process)
                process.communicate()
        lifecycle = lifecycle_evidence(trace)
        result = {"exit_code": process.returncode, "exit_hex": hex(process.returncode & 0xFFFFFFFF),
                  "pid": process.pid, "timed_out": timeout, "elapsed_seconds": time.monotonic() - started,
                  "stdout": str(work / (label + ".stdout.txt")), "stderr": str(work / (label + ".stderr.txt")),
                  "lifecycle": lifecycle}
        result["status"] = "passed" if process.returncode == 0 and not timeout and lifecycle["passed"] else "failed"
        print(json.dumps({"phase": label, "status": result["status"], "exit_code": process.returncode}), flush=True)
        return result

    report = {"schema_version": 1, "status": "running", "platform": platform.platform(),
              "root": str(root), "work_dir": str(work),
              "scope": "Actual 32x24 CPU native renders through CLI, stdin-EOF worker and Qt main; explicit cleanup before interpreter finalization",
              "gpu_hardware_revalidated": False, "checks": {}, "source_sha256": {}}
    for name in ("renderer.py", "jobs.py", "cli.py", "ui.py", "render_worker.py"):
        report["source_sha256"][name] = hashlib.sha256((root / "app/imaginery" / name).read_bytes()).hexdigest()
    report["verifier_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    started = time.monotonic()
    cases = [
        ("cli", module("imaginery.cli", ["--project", str(project), "render", "--width", "32", "--height", "24", "--spp", "2", "--backend", "mitsuba", "--device", "cpu"]), None),
        ("worker", module("imaginery.render_worker", ["--serve"]), "".join(json.dumps({
            "job_id": "exit-fixture-" + str(index), "snapshot": str(work / "snapshot.json"),
            "settings": str(work / "settings.json"), "project_dir": str(project),
            "output_dir": str(work / ("worker-frame-" + str(index)))}) + "\n" for index in range(2))),
        ("ui", [*prefix, str(Path(__file__).resolve()), "--root", str(root), "--work-dir", str(work), "--output", str(work / "ui-child.json"), "--ui-child"], None),
    ]
    for label, command, input_text in cases:
        try:
            result = execute(label, command, input_text)
            report["checks"][label] = result
            if label == "cli":
                job = json.loads((work / "cli.stdout.txt").read_text(encoding="utf-8"))
                if job.get("status") != "completed":
                    raise AssertionError("CLI did not report a completed job")
                result["frame"] = frame_evidence(job["result"])
                expected_pids = {job["worker_pid"]}
            elif label == "worker":
                responses = []
                for line in (work / "worker.stdout.txt").read_text(encoding="utf-8").splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("event") == "result":
                        responses.append(event)
                if [item.get("job_id") for item in responses] != ["exit-fixture-0", "exit-fixture-1"]:
                    raise AssertionError("Persistent worker did not complete both real requests")
                result["frames"] = [frame_evidence(item["result"]) for item in responses]
                result["normal_exit_trigger"] = "stdin EOF after both requests"
                expected_pids = {item["worker_pid"] for item in responses}
                if expected_pids != {result["pid"]}:
                    raise AssertionError("Requests did not run in the same persistent worker")
            else:
                result["ui"] = json.loads((work / "ui-child.json").read_text(encoding="utf-8"))
                if result["ui"]["status"] != "passed":
                    raise AssertionError("Qt main did not shut down its window and worker cleanly")
                expected_pids = {result["ui"]["native_gui_pid"], result["ui"]["worker_pid"]}
            observed_pids = {item["pid"] for item in result["lifecycle"]["processes"] if item["native_initialized"]}
            result["expected_native_pids"] = sorted(expected_pids)
            if not expected_pids.issubset(observed_pids):
                raise AssertionError("Native lifecycle trace is missing an actual render process")
        except Exception as exc:
            result = report["checks"].setdefault(label, {})
            result.update(status="failed", error=str(exc), traceback=traceback.format_exc())
    report["status"] = "passed" if all(item["status"] == "passed" for item in report["checks"].values()) else "failed"
    report["elapsed_seconds"] = time.monotonic() - started
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--ui-child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root, work = args.root.resolve(), args.work_dir.resolve()
    if args.ui_child:
        return ui_child(root, work)
    try:
        report = verify(root, work)
    except Exception as exc:
        report = {"status": "failed", "error": str(exc), "traceback": traceback.format_exc()}
    write_json(args.output, report)
    print(json.dumps({"status": report["status"], "report": str(args.output.resolve())}), flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

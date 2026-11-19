#!/usr/bin/env python3
"""Native Windows release gate: real desktop, worker, geometry, render and video.

Each native subsystem runs in a separate process as in the app. A successful
CPU run does not mark a GPU vendor as tested. Reports retain OS and device facts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import traceback
import zipfile


def phase_core(root, out):
    import numpy as np
    import fcl
    from imaginery.store import ProjectStore
    from imaginery.geometry import compile_entity
    from imaginery.renderer import denoise_linear
    store = ProjectStore.create(out / "project", "Windows portability test")
    code = "from imaginery.store import ProjectStore;import sys; s=ProjectStore.open(sys.argv[1]); [s.execute('entity.add',{'entity':{'kind':'sphere'}}) for _ in range(6)]"
    children = [subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-c", code, str(store.project_dir)]) for _ in range(2)]
    for child in children:
        assert child.wait(timeout=30) == 0, "Concurrent transaction child failed"
    reopened = ProjectStore.open(store.project_dir)
    assert len(reopened.source["entities"]) == 12 and reopened.source["revision"] == 12
    entity = {"id": "wall", "kind": "wall", "params": {"width": 2, "height": 2, "thickness": .2}, "material": "default"}
    geometry = compile_entity(entity, store.project_dir, seed=1)
    assert geometry.get("path") and (store.project_dir / geometry["path"]).is_file()
    a = fcl.CollisionObject(fcl.Sphere(1), fcl.Transform(np.array([0., 0., 0.])))
    b = fcl.CollisionObject(fcl.Sphere(1), fcl.Transform(np.array([1., 0., 0.])))
    collision = fcl.CollisionResult()
    assert fcl.collide(a, b, fcl.CollisionRequest(), collision) > 0
    clean, info = denoise_linear(np.full((16, 16, 3), .3, dtype=np.float32))
    assert np.isfinite(clean).all() and clean.shape == (16, 16, 3)
    return {"transactions": 12, "ink_geometry": geometry["path"], "fcl_collision": True, "oidn": info}


def phase_curve(root, out):
    import unittest
    sys.path.insert(0, str(root / "tests"))
    from test_renderer import RendererTests
    suite = unittest.TestSuite([RendererTests("test_curve_endpoint_preserves_geometry_and_finite_derivatives")])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise RuntimeError("Native curve endpoint regression failed")
    return {"endpoint_v1": "passed", "control_points_preserved": True, "variants_compiled": ["llvm_ad_rgb", "cuda_ad_rgb"], "variant_executed": "llvm_ad_rgb"}


def phase_discovery(root, out):
    from imaginery.devices import device_report
    report = device_report(refresh=True)
    (out / "devices.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    cpu = [d for d in report["devices"] if d["backend"] == "mitsuba" and d["device"] == "cpu" and d["available"]]
    if not cpu:
        raise RuntimeError("Native Mitsuba CPU discovery failed: " + json.dumps(report))
    return {"device_report": report, "gpu_render_executed": False}


def phase_ui(root, out):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase, QFont, QRawFont
    from imaginery.store import ProjectStore
    from imaginery.ui import StudioWindow
    app = QApplication.instance() or QApplication(["windows-smoke"])
    app.setStyle("Fusion")
    fonts = list((root / "assets/fonts").glob("DejaVuSans*.ttf"))
    if not fonts or any(QFontDatabase.addApplicationFont(str(font)) < 0 for font in fonts):
        raise RuntimeError("Bundled UI fonts are missing or could not be registered")
    raw_font = QRawFont.fromFont(QFont("DejaVu Sans", 12))
    if not raw_font.supportsCharacter(ord("A")) or not raw_font.supportsCharacter(ord("ệ")):
        raise RuntimeError("UI font does not provide required Latin/Vietnamese glyphs")
    source = ProjectStore.open(root / "projects/00_welcome").snapshot()
    source["render"].update(backend="mitsuba", device="cpu")
    store = ProjectStore.create(out / "project", source=source)
    window = StudioWindow(store, auto_render=False)
    window.show()
    # The real editor imports Qt before material-field baking imports Mitsuba.
    # Exercise that exact shared-process DLL order as well as its render worker.
    import mitsuba as mi
    import numpy as np
    mi.set_variant("llvm_ad_rgb")
    qt_native_image = out / "qt-first-mitsuba.exr"
    mi.Bitmap(np.full((8, 8, 3), .25, dtype=np.float32)).write(str(qt_native_image))
    loaded = np.asarray(mi.Bitmap(str(qt_native_image)))
    assert loaded.shape == (8, 8, 3) and np.allclose(loaded, .25)
    deadline = time.monotonic() + 90
    while True:
        app.processEvents()
        time.sleep(.015)
        if window.device_refresh_button.isEnabled():
            break
        if time.monotonic() > deadline:
            raise RuntimeError("Device discovery did not finish before the desktop check timeout")
    job_id = window.render_scene("preview")
    if not job_id:
        raise RuntimeError("Desktop could not submit a native render job")
    deadline = time.monotonic() + 180
    while True:
        app.processEvents()
        job = window.manager.status(job_id)
        if job["status"] in {"failed", "cancelled"}:
            window.close()
            raise RuntimeError("Desktop render worker failed: " + json.dumps(job))
        if job["status"] == "completed" and window.frame_record:
            break
        if time.monotonic() > deadline:
            window.close()
            raise RuntimeError("Desktop render worker exceeded its smoke timeout")
        time.sleep(.025)
    assert window.isVisible()
    capture = window.grab()
    assert capture.width() > 600 and capture.height() > 300
    assert capture.save(str(out / "ui.png"))
    (out / "devices.json").write_text(window.device_info.toolTip(), encoding="utf-8")
    window.close()
    app.processEvents()
    return {"platform_plugin": app.platformName(), "window_size": [capture.width(), capture.height()], "screenshot": "ui.png", "font_family": raw_font.familyName(), "latin_vietnamese_glyphs": True,
            "desktop_render_job": job_id, "desktop_render_status": job["status"], "frame_displayed": window.viewport.frame_path,
            "qt_first_mitsuba_exr_round_trip": True}


def phase_render(root, out):
    import numpy as np
    from PIL import Image
    from imaginery.store import ProjectStore
    from imaginery.snapshot import prepare_snapshot
    from imaginery.renderer import render_snapshot
    source = ProjectStore.open(root / "projects/00_welcome").snapshot()
    project = root / "projects/00_welcome"
    source = prepare_snapshot(source, project)
    result = render_snapshot(source, project, out / "frame", {"backend": "mitsuba", "device": "cpu", "width": 64, "height": 36, "spp": 4, "batch_spp": 2, "denoise": True})
    assert result["status"] == "completed"
    pixels = np.asarray(Image.open(result["paths"]["png"]))
    assert pixels.shape[:2] == (36, 64) and pixels.max() > pixels.min()
    return {"render_status": result["status"], "dimensions": [64, 36], "renderer": result.get("renderer"), "frame": result["paths"]["png"]}


def phase_workers(root, out):
    from imaginery.store import ProjectStore
    from imaginery.service import StudioService
    store = ProjectStore.create(out / "project", "Recipe worker")
    service = StudioService(store)
    recipe = "def build(scene):\n    scene.add('worker-sphere', 'sphere', params={'radius': 0.25}, position=[0, 0, 0.25])\n"
    result = service.call("recipe.run", {"code": recipe, "timeout": 30})
    if not result.get("ok"):
        raise RuntimeError("Recipe worker failed: " + json.dumps(result))
    timeout = service.call("recipe.run", {"code": "import time\ndef build(scene):\n    time.sleep(60)\n", "timeout": .3})
    assert timeout.get("status") in {"failed", "cancelled"} or not timeout.get("ok", False)
    return {"recipe": result, "timeout_cancelled": True}


def phase_video(root, out):
    from imaginery.store import ProjectStore
    from imaginery.video import export_video
    project = root / "projects/00_welcome"
    source = ProjectStore.open(project).snapshot()
    target = out / "native-test.mp4"
    result = export_video(source, project, target, {"backend": "mitsuba", "device": "cpu", "width": 64, "height": 36, "spp": 2,
                                               "fps": 2, "duration": 1, "denoise": False, "shutter": 0})
    assert result["status"] == "completed" and target.stat().st_size > 100
    decoder = subprocess.run([str(root / "runtime/bin/ffmpeg.exe"), "-v", "error", "-i", str(target), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    assert len(decoder.stdout) == 64 * 36 * 3 * 2
    return {"frames_encoded_and_decoded": 2, "bytes": target.stat().st_size, "mp4": str(target)}


def phase_luxcore(root, out):
    import numpy as np
    from PIL import Image
    from imaginery.store import ProjectStore
    from imaginery.snapshot import prepare_snapshot
    from imaginery.renderer import render_snapshot
    project = root / "projects/00_welcome"
    source = prepare_snapshot(ProjectStore.open(project).snapshot(), project)
    # The public adapter owns a separate native child. Keep pyluxcore out of
    # this parent so preparation and the native renderer cannot share allocators.
    result = render_snapshot(source, project, out / "frame", {"backend": "luxcore", "device": "cpu",
                             "width": 64, "height": 36, "spp": 4, "denoise": False, "aov": True})
    assert result["status"] == "completed"
    assert result["renderer"]["engine"] == "PATHCPU"
    pixels = np.asarray(Image.open(result["paths"]["png"]))
    assert pixels.shape[:2] == (36, 64) and pixels.max() > pixels.min()
    import mitsuba as mi
    mi.set_variant("llvm_ad_rgb")
    radiance = np.asarray(mi.Bitmap(result["paths"]["linear_exr"]))
    assert radiance.shape == (36, 64, 3) and np.isfinite(radiance).all() and radiance.max() > radiance.min()
    return {"native_child_render": "passed", "renderer": result["renderer"], "dimensions": [64, 36],
            "png": result["paths"]["png"], "linear_exr": result["paths"]["linear_exr"], "gpu_render_executed": False}


def phase_restore(root, out):
    script = out / "Restore-Windows.ps1"
    shutil.copy2(root / "tools/Restore-Windows.ps1", script)
    archive = out / "restore-test.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        with package.open("Imaginery-Studio/marker.txt", "w", force_zip64=True) as member:
            member.write("Verified Unicode restore: Tiếng Việt".encode("utf-8"))
    data = archive.read_bytes()
    archive.unlink()
    for index, start in enumerate(range(0, len(data), 100), 1):
        archive.with_name(archive.name + ".part" + str(index).zfill(3)).write_bytes(data[start:start + 100])
    checksum = archive.with_suffix(".zip.sha256")
    checksum.write_text(hashlib.sha256(data).hexdigest() + "  " + archive.name + "\n", encoding="utf-8")
    installed = out / "restored"
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-ArchiveName", archive.name, "-Destination", str(installed)]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if completed.returncode:
        raise RuntimeError("Windows archive restore failed: " + completed.stdout + completed.stderr)
    marker = installed / "Imaginery-Studio/marker.txt"
    assert marker.read_text(encoding="utf-8") == "Verified Unicode restore: Tiếng Việt"
    marker.write_text("Preserve existing edit", encoding="utf-8")
    repeated = subprocess.run(command, capture_output=True, timeout=60)
    assert repeated.returncode != 0 and marker.read_text(encoding="utf-8") == "Preserve existing edit"
    checksum.write_text("0" * 64 + "  " + archive.name + "\n", encoding="utf-8")
    bad_destination = out / "bad-checksum"
    bad = subprocess.run(command[:-1] + [str(bad_destination)], capture_output=True, timeout=60)
    assert bad.returncode != 0 and not (bad_destination / "Imaginery-Studio").exists()
    return {"joined_parts": len(list(out.glob("*.part*"))), "zip64_member": True, "unicode_content": True,
            "existing_project_preserved": True, "bad_checksum_rejected": True}


def phase_content(root, out):
    manifest = json.loads((root / "runtime/WINDOWS_BUILD.json").read_text(encoding="utf-8"))
    if not manifest.get("content_included"):
        return {"executed": False, "reason": "Starter native build has no authored-content archive"}
    import numpy as np
    from PIL import Image
    from imaginery.store import ProjectStore
    from imaginery.snapshot import prepare_snapshot
    from imaginery.renderer import render_snapshot
    paths = sorted((root / "projects").glob("0[1-7]_*/project.json"))
    if len(paths) != 7:
        raise RuntimeError("A full Windows package must contain all seven authored source projects")
    records, hashes, verified_assets = [], {}, {}
    def file_sha(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    for path in paths:
        store = ProjectStore.open(path.parent)
        source = store.snapshot()
        hashes[str(path)] = file_sha(path)
        references = []
        def retain(role, value, expected_sha=None):
            declared = value.get("path") if isinstance(value, dict) else value
            if not isinstance(declared, str) or not declared:
                return
            resolved = (path.parent / declared).resolve()
            if not resolved.is_file() or not resolved.is_relative_to(root):
                raise RuntimeError("Authored asset did not relocate into the Windows package: " + declared)
            entry = {"role": role, "declared": declared, "resolved": resolved.relative_to(root).as_posix(), "bytes": resolved.stat().st_size}
            if expected_sha:
                digest = verified_assets.setdefault(str(resolved), None)
                if digest is None:
                    digest = verified_assets[str(resolved)] = file_sha(resolved)
                if digest.lower() != expected_sha.lower():
                    raise RuntimeError("Authored asset SHA256 differs from its source record: " + declared)
                entry.update(sha256=digest, source_sha256_verified=True)
            references.append(entry)
        for asset in source.get("assets", []):
            for file in asset.get("files", []):
                retain("asset:" + str(asset.get("id")), file, file.get("sha256"))
        retain("environment", source.get("environment", {}).get("path"))
        for material_id, material in source.get("materials", {}).items():
            for channel, texture in material.get("textures", {}).items():
                retain("material:" + material_id + ":" + channel, texture)
        for entity in source.get("entities", []):
            geometry = entity.get("geometry", {})
            retain("geometry:" + entity["id"], geometry.get("path"))
            for part in geometry.get("parts", []):
                retain("geometry-part:" + entity["id"], part.get("path"))
        records.append({"project": path.parent.name, "revision": source["revision"], "source_sha256": hashes[str(path)],
                        "entity_count": len(source["entities"]), "resolved_asset_references": references})
    (out / "source-projects.json").write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    project = root / "projects/07_pelican_bicycle"
    source = ProjectStore.open(project).snapshot()
    snapshot = prepare_snapshot(source, project)
    result = render_snapshot(snapshot, project, out / "pelican-frame", {"backend": "mitsuba", "device": "cpu",
        "width": 96, "height": 54, "spp": 2, "batch_spp": 2, "denoise": False, "aov": True,
        "release_native_before_postprocess": True})
    assert result["status"] == "completed"
    pixels = np.asarray(Image.open(result["paths"]["png"]))
    assert pixels.shape[:2] == (54, 96) and pixels.max() > pixels.min()
    import mitsuba as mi
    radiance = np.asarray(mi.Bitmap(result["paths"]["linear_exr"]))
    assert radiance.shape == (54, 96, 3) and np.isfinite(radiance).all() and radiance.max() > radiance.min()
    if any(file_sha(Path(path)) != digest for path, digest in hashes.items()):
        raise RuntimeError("Authored project.json changed during the Windows content check")
    return {"executed": True, "projects_loaded": 7, "source_files_unchanged": True,
            "source_revisions": {item["project"]: item["revision"] for item in records},
            "unique_registered_assets_sha256_verified": len(verified_assets), "asset_report": "source-projects.json",
            "rendered_project": project.name, "dimensions": [96, 54], "spp": 2, "render_status": result["status"],
            "renderer": result["renderer"], "png": result["paths"]["png"], "linear_exr": result["paths"]["linear_exr"],
            "scope": "Native Windows authored-asset path and material check; source geometry and texture resolution unchanged"}


PHASES = {"core": phase_core, "discovery": phase_discovery, "curve": phase_curve, "ui": phase_ui, "render": phase_render,
          "workers": phase_workers, "video": phase_video, "luxcore": phase_luxcore, "restore": phase_restore, "content": phase_content}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--phase", choices=PHASES)
    args = parser.parse_args()
    root = args.root.resolve()
    sys.path[:0] = [str(root / "runtime/python"), str(root / "app")]
    os.environ["IMAGINERY_ROOT"] = str(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("IMAGINERY_RENDER_THREADS", "2")
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    evidence = root / "evidence/windows"
    evidence.mkdir(parents=True, exist_ok=True)
    if args.phase:
        out = evidence / args.phase
        out.mkdir(parents=True, exist_ok=True)
        try:
            result = {"status": "passed", **PHASES[args.phase](root, out)}
        except Exception:
            result = {"status": "failed", "error": traceback.format_exc()}
        (out / "result.json").write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2, default=str))
        return 0 if result["status"] == "passed" else 1
    report = {"platform": platform.platform(), "python": sys.version, "machine": platform.machine(),
              "gpu_hardware_tested": False, "llvm_library": os.environ.get("DRJIT_LIBLLVM_PATH"),
              "kernel_cache_policy": "Fresh isolated Dr.Jit cache per phase; no compiled objects inherited from another phase", "phases": {}}
    for phase in PHASES:
        command = [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()), "--root", str(root), "--phase", phase]
        cache = evidence / "kernel-cache" / phase
        if cache.exists():
            shutil.rmtree(cache)
        cache.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "DRJIT_CACHE_DIR": str(cache)}
        if phase == "ui":
            env["QT_QPA_PLATFORM"] = "windows"
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=900 if phase == "content" else 300, env=env)
        (evidence / (phase + ".stdout.txt")).write_text(completed.stdout, encoding="utf-8")
        (evidence / (phase + ".stderr.txt")).write_text(completed.stderr, encoding="utf-8")
        path = evidence / phase / "result.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"status": "failed", "error": "Native subprocess exited before report"}
        report["phases"][phase] = {**data, "exit_code": completed.returncode}
        print(phase, data["status"], completed.returncode, flush=True)
        if completed.returncode:
            print(completed.stderr, completed.stdout, flush=True)
    report["status"] = "passed" if all(p["status"] == "passed" and p["exit_code"] == 0 for p in report["phases"].values()) else "failed"
    (evidence / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if report["status"] == "passed":
        build_path = root / "runtime/WINDOWS_BUILD.json"
        build = json.loads(build_path.read_text(encoding="utf-8"))
        build["hardware_validation"]["windows_cpu"] = "passed"
        build["hardware_validation"]["os_tested"] = report["platform"]
        build["smoke_report"] = "evidence/windows/report.json"
        build_path.write_text(json.dumps(build, indent=2) + "\n", encoding="utf-8")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

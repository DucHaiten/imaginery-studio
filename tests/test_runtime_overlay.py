"""Application/native binding guards; real DLL execution is qualified on Windows."""
import ctypes
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from imaginery import runtime_paths


def write_overlay(tmp_path):
    application = tmp_path / "application"
    baseline = tmp_path / "baseline"
    folder = application / "app/imaginery/_native/windows"
    folder.mkdir(parents=True)
    (baseline / "runtime/python/drjit").mkdir(parents=True)
    (baseline / "runtime/lib").mkdir(parents=True)
    llvm = b"verified fixture llvm"
    (baseline / "runtime/lib/LLVM-C.dll").write_bytes(llvm)
    entries = []
    for name in ("drjit-core.dll", "nanothread.dll"):
        before, after = ("baseline " + name).encode(), ("application " + name).encode()
        (baseline / "runtime/python/drjit" / name).write_bytes(before)
        (folder / name).write_bytes(after)
        entries.append({"name": name, "bytes": len(after),
                        "original_sha256": hashlib.sha256(before).hexdigest(),
                        "sha256": hashlib.sha256(after).hexdigest(), "export_names_preserved": True})
    manifest = {"status": "built", "installation_mode": "application_overlay",
                "llvm_context_ownership": "drjit", "llvm_global_context_used": False,
                "drjit": "1.5.0", "mitsuba": "3.9.1", "dlls": entries,
                "llvm": {"dll_sha256": hashlib.sha256(llvm).hexdigest()}}
    path = folder / "DRJIT_WINDOWS.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return application, baseline, folder, path, manifest


def test_split_application_and_runtime_load_exact_owned_dlls(tmp_path, monkeypatch):
    application, baseline, folder, _, _ = write_overlay(tmp_path)
    calls = []
    monkeypatch.setattr(runtime_paths, "_WINDOWS_CORE_PATH", None)
    monkeypatch.setattr(runtime_paths, "_WINDOWS_CORE_IDENTITY", None)
    monkeypatch.setattr(runtime_paths, "_load_exact_windows_dll", lambda path: calls.append(path))
    runtime_paths._configure_windows_core(baseline, application)
    assert calls == [folder / "nanothread.dll", folder / "drjit-core.dll"]
    assert runtime_paths.active_drjit_core_path() == (folder / "drjit-core.dll").resolve()


@pytest.mark.parametrize("changed", ["overlay", "baseline", "llvm"])
def test_changed_binary_rejected_before_any_native_load(tmp_path, monkeypatch, changed):
    application, baseline, folder, _, _ = write_overlay(tmp_path)
    targets = {"overlay": folder / "drjit-core.dll",
               "baseline": baseline / "runtime/python/drjit/drjit-core.dll",
               "llvm": baseline / "runtime/lib/LLVM-C.dll"}
    targets[changed].write_bytes(b"same name, different implementation")
    calls = []
    monkeypatch.setattr(runtime_paths, "_load_exact_windows_dll", lambda path: calls.append(path))
    with pytest.raises(RuntimeError):
        runtime_paths._configure_windows_core(baseline, application)
    assert not calls


@pytest.mark.parametrize("change", ["global_context", "duplicate", "foreign_name"])
def test_invalid_ownership_or_dll_inventory_rejected(tmp_path, change):
    application, _, _, path, manifest = write_overlay(tmp_path)
    if change == "global_context":
        manifest["llvm_global_context_used"] = True
    elif change == "duplicate":
        manifest["dlls"][1] = manifest["dlls"][0]
    else:
        manifest["dlls"][0]["name"] = "../../drjit-core.dll"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError):
        runtime_paths.windows_native_overlay_manifest(application)


def test_preloaded_baseline_core_rejected_without_loading_second_core(tmp_path):
    _, baseline, folder, _, _ = write_overlay(tmp_path)

    class Function:
        def __call__(self, *args):
            return 42

    class Kernel:
        GetModuleHandleW = Function()

    with patch.object(ctypes, "WinDLL", return_value=Kernel(), create=True) as load, \
         patch.object(runtime_paths, "_windows_module_path", return_value=baseline / "runtime/python/drjit/drjit-core.dll"):
        with pytest.raises(RuntimeError, match="already loaded"):
            runtime_paths._load_exact_windows_dll(folder / "drjit-core.dll")
    assert load.call_count == 1
    assert load.call_args.args == ("kernel32",)


def test_native_implementation_gets_independent_kernel_namespace(tmp_path, monkeypatch):
    application, baseline, _, path, manifest = write_overlay(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    first = runtime_paths._windows_kernel_cache(baseline, application)
    manifest["dlls"][0]["sha256"] = "a" * 64
    path.write_text(json.dumps(manifest), encoding="utf-8")
    second = runtime_paths._windows_kernel_cache(baseline, application)
    assert first != second
    assert Path(first).is_dir() and Path(second).is_dir()


def test_missing_overlay_is_not_silent_fallback_for_installed_release(tmp_path):
    application, baseline, folder, _, _ = write_overlay(tmp_path)
    for path in folder.iterdir():
        path.unlink()
    (application / "APPLICATION_RELEASE.json").write_text(json.dumps({"application_native_core": {"required": True}}))
    with pytest.raises(RuntimeError, match="missing its required native core"):
        runtime_paths._configure_windows_core(baseline, application)

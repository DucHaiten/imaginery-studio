"""Portable native-library and tool discovery, shared by parent and workers."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys

_DLL_HANDLES = []
_RUNTIME_DLLS = []
_CONFIGURED = set()


def _windows_kernel_cache(root):
    """Keep compiled objects separate across shipped LLVM/core builds."""
    manifest = root / "runtime/WINDOWS_BUILD.json"
    if manifest.is_file():
        identity = manifest.read_bytes()
    else:
        # Assembly imports the app before its final build record exists.
        # Distinguish those temporary runtimes by their actual native files.
        records = [str(root)]
        for relative in ("runtime/lib/LLVM-C.dll", "runtime/python/drjit/drjit-core.dll"):
            path = root / relative
            if path.is_file():
                stat = path.stat()
                records.append(f"{relative}:{stat.st_size}:{stat.st_mtime_ns}")
        identity = "\n".join(records).encode("utf-8")
    namespace = hashlib.sha256(b"imaginery-windows-native-v1\0" + identity).hexdigest()[:24]
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    cache = local / "Imaginery/kernel-cache" / namespace
    cache.mkdir(parents=True, exist_ok=True)
    return str(cache)


def configure_runtime(root=None):
    root = Path(root or os.environ.get("IMAGINERY_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    key = str(root)
    if key in _CONFIGURED:
        return root
    _CONFIGURED.add(key)
    native, binaries, packages = root / "runtime/lib", root / "runtime/bin", root / "runtime/python"
    os.environ.setdefault("IMAGINERY_ROOT", key)
    os.environ.setdefault("PYTHONNOUSERSITE", "1")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                # Embedding callers may already have read stdin or replaced a
                # stream. Their selected codec remains usable by that caller.
                pass
    windows = sys.platform == "win32"
    suffix = ".exe" if windows else ""
    for variable, name in (("IMAGINERY_NODE", "node"), ("IMAGINERY_FFMPEG", "ffmpeg"), ("IMAGINERY_FFPROBE", "ffprobe")):
        candidate = binaries / (name + suffix)
        if candidate.is_file():
            os.environ.setdefault(variable, str(candidate))
    candidates = ([native / "LLVM-C.dll", Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "LLVM/bin/LLVM-C.dll"]
                  if windows else [native / "libLLVM.so.19.1", native / "libLLVM.so"])
    for index, candidate in enumerate(candidates):
        if candidate.is_file():
            if candidate.parent == native:
                # A portable bundle must use its matching LLVM runtime even
                # when a build host or another app exported a different DLL.
                os.environ["DRJIT_LIBLLVM_PATH"] = str(candidate)
            else:
                os.environ.setdefault("DRJIT_LIBLLVM_PATH", str(candidate))
            break
    if windows and not os.environ.get("DRJIT_CACHE_DIR"):
        os.environ["DRJIT_CACHE_DIR"] = _windows_kernel_cache(root)
    qt = packages / "PySide6"
    for candidate in (qt / "plugins", qt / "Qt/plugins"):
        if candidate.is_dir():
            os.environ.setdefault("QT_PLUGIN_PATH", str(candidate))
            os.environ.setdefault("QT_QPA_PLATFORM_PLUGIN_PATH", str(candidate / "platforms"))
            break
    if (root / "assets/fonts").is_dir():
        os.environ.setdefault("QT_QPA_FONTDIR", str(root / "assets/fonts"))
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    directories = [binaries, native]
    if windows:
        directories += [root / "runtime/cpython", packages, packages / "mitsuba", packages / "drjit",
                        qt, qt / "Qt/bin", packages / "shiboken6", packages / "pyluxcore",
                        packages / "pyoidn", packages / "pyoidn/bin", packages / "pyoidn/lib", packages / "pyoidn/libs",
                        packages / "pyoidn/oidn/bin", packages / "nvidia/cuda_nvrtc/bin", packages / "bin"]
        directories += sorted(packages.glob("*.libs"))
        if os.environ.get("DRJIT_LIBLLVM_PATH"):
            directories.append(Path(os.environ["DRJIT_LIBLLVM_PATH"]).parent)
    directories = list(dict.fromkeys(str(path) for path in directories if path.is_dir()))
    previous = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys([*directories, *previous]))
    if windows and hasattr(os, "add_dll_directory"):
        for directory in directories:
            # Handles must remain alive for delayed imports of native modules.
            _DLL_HANDLES.append(os.add_dll_directory(directory))
    if windows:
        current_msvcp = native / "msvcp140.dll"
        if current_msvcp.is_file():
            # Qt may otherwise load the older copy beside its .pyd first via
            # LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR. The GUI subsequently imports
            # Mitsuba while baking native EXR material fields, so both must use
            # the bundled CRT that satisfies the newer renderer wheel.
            import ctypes
            _RUNTIME_DLLS.append(ctypes.WinDLL(str(current_msvcp)))
    return root

"""Portable native-library and tool discovery, shared by parent and workers."""
from __future__ import annotations

import os
from pathlib import Path
import sys

_DLL_HANDLES = []
_CONFIGURED = set()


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
    return root

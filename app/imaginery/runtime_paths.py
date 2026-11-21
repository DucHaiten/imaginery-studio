"""Portable native-library and tool discovery, shared by parent and workers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

_DLL_HANDLES = []
_RUNTIME_DLLS = []
_CONFIGURED = set()
_WINDOWS_CORE_PATH = None
_WINDOWS_CORE_IDENTITY = None


def _file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _windows_module_path(kernel, handle):
    import ctypes

    filename = kernel.GetModuleFileNameW
    filename.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    filename.restype = ctypes.c_uint32
    buffer = ctypes.create_unicode_buffer(32768)
    size = filename(ctypes.c_void_p(handle), buffer, len(buffer))
    if not size or size >= len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buffer.value).resolve()


def _load_exact_windows_dll(path):
    """Never introduce a second copy of a process-wide native backend."""
    import ctypes

    path = Path(path).resolve(strict=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    lookup = kernel.GetModuleHandleW
    lookup.argtypes = [ctypes.c_wchar_p]
    lookup.restype = ctypes.c_void_p
    existing = lookup(path.name)
    if existing and not _windows_module_path(kernel, existing).samefile(path):
        raise RuntimeError("A different " + path.name + " is already loaded; initialize Imaginery before the native renderer")
    library = ctypes.WinDLL(str(path), use_last_error=True)
    if not _windows_module_path(kernel, library._handle).samefile(path):
        raise RuntimeError("Loaded native module does not match its selected path: " + path.name)
    _RUNTIME_DLLS.append(library)
    return library


def windows_native_overlay_manifest(root):
    """Validate the application-owned DLLs without importing a native backend."""
    folder = Path(root) / "app/imaginery/_native/windows"
    manifest_path = folder / "DRJIT_WINDOWS.json"
    if not manifest_path.is_file():
        if folder.exists() and any(folder.glob("*.dll")):
            raise RuntimeError("Application native DLLs have no verified build receipt")
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (manifest.get("status") != "built" or manifest.get("installation_mode") != "application_overlay" or
            manifest.get("llvm_context_ownership") != "drjit" or manifest.get("llvm_global_context_used") is not False or
            manifest.get("drjit") != "1.5.0" or manifest.get("mitsuba") != "3.9.1"):
        raise RuntimeError("Unsupported application native core receipt")
    entries = manifest.get("dlls", [])
    if len(entries) != 2 or {item.get("name") for item in entries} != {"drjit-core.dll", "nanothread.dll"}:
        raise RuntimeError("Application native core receipt must contain exactly its two owned DLLs")
    for item in entries:
        path = folder / item["name"]
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != item.get("bytes") or
                _file_sha256(path) != item.get("sha256") or item.get("export_names_preserved") is not True):
            raise RuntimeError("Application native DLL identity mismatch: " + item["name"])
    return manifest


def _configure_windows_core(root, application_root=None):
    global _WINDOWS_CORE_PATH, _WINDOWS_CORE_IDENTITY

    application_root = Path(application_root or Path(__file__).resolve().parents[2])
    manifest = windows_native_overlay_manifest(application_root)
    if manifest is None:
        release_path = application_root / "APPLICATION_RELEASE.json"
        if release_path.is_file() and json.loads(release_path.read_text(encoding="utf-8")).get("application_native_core"):
            raise RuntimeError("This application release is missing its required native core overlay")
        return
    folder = application_root / "app/imaginery/_native/windows"
    if _file_sha256(root / "runtime/lib/LLVM-C.dll") != manifest["llvm"]["dll_sha256"]:
        raise RuntimeError("Application native core requires its exact bundled LLVM build")
    entries = {item["name"]: item for item in manifest["dlls"]}
    # A validated application overlay is paired with the released wheel/core
    # ABI, not an arbitrary DLL with the same basename or package version.
    for name, item in entries.items():
        baseline = root / "runtime/python/drjit" / name
        if not baseline.is_file() or _file_sha256(baseline) != item["original_sha256"]:
            raise RuntimeError("Application native core baseline mismatch: " + name)
    for name in ("nanothread.dll", "drjit-core.dll"):
        _load_exact_windows_dll(folder / name)
    _WINDOWS_CORE_PATH = (folder / "drjit-core.dll").resolve()
    _WINDOWS_CORE_IDENTITY = {
        "installation_mode": "application_overlay", "llvm_context_ownership": "drjit",
        "llvm_global_context_used": False,
        "manifest_sha256": _file_sha256(folder / "DRJIT_WINDOWS.json"),
        "dlls": [{"name": name, "path": str((folder / name).resolve()), "sha256": entries[name]["sha256"]}
                 for name in ("nanothread.dll", "drjit-core.dll")],
    }


def active_drjit_core_path():
    """The same core used by Python imports and explicit CUDA API calls."""
    return _WINDOWS_CORE_PATH


def native_core_identity():
    """Return checked backend identity for execution receipts, without loading another DLL."""
    if _WINDOWS_CORE_IDENTITY is None:
        return None
    # Resolve the current module handles too: an identity file alone is not
    # evidence that Windows selected those modules in this process.
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    lookup = kernel.GetModuleHandleW
    lookup.argtypes = [ctypes.c_wchar_p]
    lookup.restype = ctypes.c_void_p
    for item in _WINDOWS_CORE_IDENTITY["dlls"]:
        handle = lookup(item["name"])
        if not handle or not _windows_module_path(kernel, handle).samefile(item["path"]):
            raise RuntimeError("The active native core changed after configuration: " + item["name"])
    return json.loads(json.dumps(_WINDOWS_CORE_IDENTITY))


def _pin_windows_llvm(path):
    """Keep the bundled compiler mapped until Windows finishes native exit callbacks.

    Dr.Jit releases its LLVM LoadLibrary reference during shutdown. Windows
    can still invoke LLVM-owned FLS callbacks after Python finalization, so
    the application owns this module for the full process lifetime. PIN delays
    unmapping, while normal resource cleanup and process exit remain active.
    """
    import ctypes

    library = ctypes.WinDLL(str(path.resolve()), use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    filename = kernel.GetModuleFileNameW
    filename.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    filename.restype = ctypes.c_uint32
    buffer = ctypes.create_unicode_buffer(32768)
    size = filename(ctypes.c_void_p(library._handle), buffer, len(buffer))
    if not size or size >= len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    if not Path(buffer.value).samefile(path):
        raise RuntimeError("Loaded LLVM module does not match the bundled compiler")
    pin = kernel.GetModuleHandleExW
    pin.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    pin.restype = ctypes.c_int
    pinned = ctypes.c_void_p()
    # PIN | FROM_ADDRESS: operate on this exact mapping, not a matching basename.
    if not pin(0x00000001 | 0x00000004, ctypes.c_void_p(library._handle), ctypes.byref(pinned)):
        raise ctypes.WinError(ctypes.get_last_error())
    if pinned.value != library._handle:
        raise RuntimeError("Windows returned a different module while pinning bundled LLVM")
    _RUNTIME_DLLS.append(library)


def _windows_kernel_cache(root, application_root=None):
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
    application_root = Path(application_root or Path(__file__).resolve().parents[2])
    overlay = application_root / "app/imaginery/_native/windows/DRJIT_WINDOWS.json"
    if overlay.is_file():
        # Application-owned compiler changes must not reuse baseline kernels.
        identity += b"\0application-native-core\0" + overlay.read_bytes()
    namespace = hashlib.sha256(b"imaginery-windows-native-v1\0" + identity).hexdigest()[:24]
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    cache = local / "Imaginery/kernel-cache" / namespace
    cache.mkdir(parents=True, exist_ok=True)
    return str(cache)


def configure_runtime(root=None):
    # The shipped ORT 1DS provider otherwise creates its uploader during import.
    # Its pinned Privacy.md specifies this pre-initialization opt-out; the
    # later disable_telemetry_events API alone cannot undo the initial event.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    ort = sys.modules.get("onnxruntime")
    if ort is not None and hasattr(ort, "disable_telemetry_events"):
        ort.disable_telemetry_events()
    root = Path(root or os.environ.get("IMAGINERY_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    key = str(root)
    packages = root / "runtime/python"
    # Direct ``python -m imaginery.cli`` and detached owners may inherit only
    # the application path. Bind the same owned packages as the launcher before
    # any native import. Repeated configuration restores a removed path too.
    if packages.is_dir() and str(packages) not in sys.path:
        sys.path.insert(0, str(packages))
    if key in _CONFIGURED:
        return root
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
    if (root / "runtime/cairo/fonts.conf").is_file():
        os.environ.setdefault("FONTCONFIG_FILE", str(root / "runtime/cairo/fonts.conf"))
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    directories = [binaries, native]
    if windows:
        directories += [root / "runtime/cpython", root / "runtime/cairo/bin", packages, packages / "mitsuba", packages / "drjit",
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
        bundled_llvm = native / "LLVM-C.dll"
        if bundled_llvm.is_file():
            _pin_windows_llvm(bundled_llvm)
        _configure_windows_core(root)
    _CONFIGURED.add(key)
    return root


def private_onnxruntime():
    """Initialize the actual ORT provider with both supported privacy controls."""
    configure_runtime()
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    return onnxruntime

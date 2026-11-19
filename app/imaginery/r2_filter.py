"""Optional original CPU accelerator for the unchanged R2 à-trous kernel."""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import threading

import numpy as np

_LOCK = threading.Lock()
_LIBRARY = None
_DETAILS = None


def availability():
    """Resolve once; incompatible/missing native libraries retain NumPy support."""
    global _LIBRARY, _DETAILS
    with _LOCK:
        if _DETAILS is not None:
            return dict(_DETAILS)
        _DETAILS = {"available": False, "name": "NumPy", "reason": "unsupported platform"}
        if platform.machine().lower() not in ("x86_64", "amd64"):
            return dict(_DETAILS)
        if os.name == "nt":
            name = "_r2_filter_windows.dll"
        elif platform.system() == "Linux":
            name = "_r2_filter_linux.so"
        else:
            return dict(_DETAILS)
        root = Path(__file__).resolve().parent
        library_path, receipt_path = root / name, (root / name).with_suffix(".json")
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            source_hash = hashlib.sha256((root / "r2_filter_native.cpp").read_bytes()).hexdigest()
            binary_hash = hashlib.sha256(library_path.read_bytes()).hexdigest()
            if receipt.get("abi") != 1 or receipt.get("source_sha256") != source_hash or receipt.get("library_sha256") != binary_hash:
                raise ValueError("R2 native binary/source identity differs from build receipt")
            library = ctypes.CDLL(str(library_path))
            library.imaginery_r2_filter_abi.restype = ctypes.c_int
            library.imaginery_r2_filter_source_sha256.restype = ctypes.c_char_p
            if library.imaginery_r2_filter_abi() != 1 or library.imaginery_r2_filter_source_sha256().decode("ascii") != source_hash:
                raise ValueError("R2 native ABI/source fingerprint differs")
            pointer = ctypes.c_void_p
            library.imaginery_r2_atrous.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                pointer, pointer, pointer, pointer, pointer, pointer, pointer, pointer, pointer, pointer,
                pointer, ctypes.c_size_t]
            library.imaginery_r2_atrous.restype = ctypes.c_int
            _LIBRARY = library
            _DETAILS = {"available": True, "name": "C++ CPU row-parallel", "abi": 1,
                        "source_sha256": source_hash, "library_sha256": binary_hash,
                        "compiler": receipt.get("compiler"), "platform": receipt.get("platform"),
                        "authorship": "Original Imaginery implementation; no third-party kernel source"}
        except (OSError, ValueError, KeyError, AttributeError) as exc:
            _DETAILS["reason"] = str(exc)
        return dict(_DETAILS)


def filter_atrous(rgba, variance, guides, pixel_size, settings, threads=None):
    """Return (same-kernel result, receipt), or None if this CPU library is absent.

    Loading incompatibility falls back. A failure in an already loaded kernel
    is an actual error, never a silently substituted successful native result.
    """
    details = availability()
    if not details["available"]:
        return None
    rgba = np.ascontiguousarray(rgba, dtype=np.float32)
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("R2 native input must be HxWx4")
    h, w = rgba.shape[:2]
    arrays = [rgba, np.ascontiguousarray(variance, dtype=np.float32)]
    for key in ("world_position", "normal", "spatial_albedo"):
        value = np.ascontiguousarray(guides[key], dtype=np.float32)
        if value.shape != (h, w, 3): raise ValueError("R2 native guide dimensions: " + key)
        arrays.append(value)
    arrays.extend([np.ascontiguousarray(pixel_size, dtype=np.float32),
                   np.ascontiguousarray(guides["object_id"], dtype=np.int64),
                   np.ascontiguousarray(guides["material_id"], dtype=np.int64),
                   np.ascontiguousarray(guides["geometry_valid"], dtype=np.uint8)])
    if any(value.shape != (h, w) for value in [arrays[1], *arrays[5:]]):
        raise ValueError("R2 native scalar guide dimensions")
    if not all(np.isfinite(value).all() for value in arrays):
        raise ValueError("R2 native arrays must be finite")
    output = np.empty_like(rgba)
    count = min(8, os.cpu_count() or 1) if threads is None else int(threads)
    if not 1 <= count <= 256:
        raise ValueError("R2 native thread count must be in [1,256]")
    error = ctypes.create_string_buffer(1024)
    status = _LIBRARY.imaginery_r2_atrous(w, h, settings["spatial_iterations"], count,
        settings["spatial_normal_power"], settings["spatial_luminance_sigma"],
        settings["spatial_albedo_sigma"], settings["depth_absolute"],
        *(ctypes.c_void_p(value.ctypes.data) for value in arrays), ctypes.c_void_p(output.ctypes.data),
        ctypes.cast(error, ctypes.c_void_p), len(error))
    if status:
        raise RuntimeError("R2 native kernel failed: " + error.value.decode("utf-8", errors="replace"))
    details["threads"] = count
    details["determinism"] = "independent pixels; fixed tap and pass order; no parallel reductions"
    return output, details

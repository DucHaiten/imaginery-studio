"""Discover native render devices without changing the studio's render context.

Mitsuba CUDA/OptiX is NVIDIA-only. LuxCore's OpenCL device list supplies the
actual vendor devices and native indices used by PATHOCL. Discovery runs in
short-lived processes so driver loading cannot switch the active Mitsuba
variant, and a broken driver cannot take down the studio process.
"""
from __future__ import annotations

import argparse
import ctypes
import importlib.metadata
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


class DeviceError(RuntimeError):
    pass


_CACHE = None
_CACHE_TIME = 0.0
_LOCK = threading.Lock()
_MARKER = "IMAGINERY_DEVICE_JSON="
_DRJIT_CORE = None


def _drjit_cuda_api():
    """Load the same Dr.Jit core used by its Python extension (cdecl ABI)."""
    global _DRJIT_CORE
    if _DRJIT_CORE is not None:
        return _DRJIT_CORE
    import drjit
    folder = Path(drjit.__file__).resolve().parent
    names = ("drjit-core.dll", "libdrjit-core.dll") if os.name == "nt" else ("libdrjit-core.so", "libdrjit-core.dylib")
    from .runtime_paths import active_drjit_core_path
    selected = active_drjit_core_path()
    paths = [selected] if selected is not None else [folder / name for name in names]
    errors = []
    for path in paths:
        if not path.is_file():
            continue
        try:
            core = ctypes.CDLL(str(path))
            for symbol in ("jit_cuda_device_count", "jit_cuda_device", "jit_cuda_device_raw"):
                call = getattr(core, symbol)
                call.argtypes = []
                call.restype = ctypes.c_int
            core.jit_cuda_set_device.argtypes = [ctypes.c_int]
            core.jit_cuda_set_device.restype = None
            _DRJIT_CORE = core
            return core
        except (OSError, AttributeError) as exc:
            errors.append(str(exc))
    raise DeviceError("The installed Dr.Jit core does not expose its supported CUDA device API: " + "; ".join(errors))


def _drjit_cuda_indices(core):
    """Map Dr.Jit's compatible-device ordinals to CUDA driver ordinals."""
    count = core.jit_cuda_device_count()
    previous = core.jit_cuda_device() if count else -1
    result = []
    try:
        for index in range(count):
            core.jit_cuda_set_device(index)
            result.append((index, core.jit_cuda_device_raw()))
    finally:
        if previous >= 0:
            core.jit_cuda_set_device(previous)
    return result


def select_mitsuba_device(selection):
    """Activate the selected CUDA GPU in Dr.Jit's calling-thread context.

    Call after setting ``cuda_ad_rgb`` and before constructing native arrays.
    CUDA driver ordinals and Dr.Jit's compatible-device ordinals can differ;
    this verifies the mapping instead of changing an unrelated CUDA context.
    """
    if selection.get("backend") != "mitsuba" or selection.get("device_type") != "cuda":
        return selection
    import drjit as dr
    if not dr.has_backend(dr.JitBackend.CUDA):
        raise DeviceError("Mitsuba CUDA is unavailable in this process")
    core = _drjit_cuda_api()
    raw = int(selection["device_index"])
    if core.jit_cuda_device_count() and core.jit_cuda_device_raw() == raw:
        return dict(selection, drjit_device_index=core.jit_cuda_device(), cuda_raw_device_index=raw)
    matches = [native for native, physical in _drjit_cuda_indices(core) if physical == raw]
    if not matches:
        raise DeviceError(f"CUDA device {raw} is not compatible with this Dr.Jit runtime")
    core.jit_cuda_set_device(matches[0])
    if core.jit_cuda_device_raw() != raw:
        raise DeviceError("Dr.Jit did not activate the requested CUDA device")
    result = dict(selection, drjit_device_index=matches[0], cuda_raw_device_index=raw)
    return result


def _probe_mitsuba():
    import drjit as dr
    import mitsuba as mi
    result = {"backend": "mitsuba", "version": mi.__version__, "devices": [], "errors": []}
    if "llvm_ad_rgb" in mi.variants() and dr.has_backend(dr.JitBackend.LLVM):
        result["devices"].append({"id": "mitsuba:cpu", "backend": "mitsuba", "device": "cpu",
            "device_type": "cpu", "device_index": None, "variant": "llvm_ad_rgb",
            "label": "CPU · Mitsuba LLVM/Embree", "name": platform.processor() or platform.machine(),
            "vendor": "CPU", "available": True, "hardware_render_verified": False})
    if "cuda_ad_rgb" not in mi.variants():
        result["errors"].append("Mitsuba CUDA variant is unavailable in this installation.")
        return result
    try:
        driver = ctypes.WinDLL("nvcuda.dll") if os.name == "nt" else ctypes.CDLL("libcuda.so.1")
        if driver.cuInit(0) != 0:
            raise DeviceError("NVIDIA CUDA driver initialization failed")
        if not dr.has_backend(dr.JitBackend.CUDA):
            raise DeviceError("Mitsuba CUDA backend is unavailable with this NVIDIA driver")
        compatible = _drjit_cuda_indices(_drjit_cuda_api())
        for native_index, index in compatible:
            handle = ctypes.c_int()
            if driver.cuDeviceGet(ctypes.byref(handle), index) != 0:
                continue
            name = ctypes.create_string_buffer(256)
            driver.cuDeviceGetName(name, len(name), handle)
            memory = ctypes.c_size_t()
            memory_call = getattr(driver, "cuDeviceTotalMem_v2", None)
            if memory_call:
                memory_call(ctypes.byref(memory), handle)
            label = name.value.decode("utf-8", "replace") or f"NVIDIA CUDA device {index}"
            result["devices"].append({"id": f"mitsuba:cuda:{index}", "backend": "mitsuba",
                "device": f"cuda:{index}", "device_type": "cuda", "device_index": index,
                "variant": "cuda_ad_rgb", "label": f"{label} · Mitsuba CUDA/OptiX",
                "name": label, "vendor": "NVIDIA", "memory_bytes": memory.value,
                "drjit_device_index": native_index, "cuda_raw_device_index": index,
                "available": True, "hardware_render_verified": False})
    except (OSError, RuntimeError) as exc:
        result["errors"].append(str(exc))
    return result


def _probe_luxcore():
    import pyluxcore as lux
    # A temporary Python callback can outlive the interpreter at native shutdown.
    # LuxCore's built-in logger has no Python lifetime dependency.
    lux.Init()
    result = {"backend": "luxcore", "version": lux.Version(), "devices": [
        {"id": "luxcore:cpu", "backend": "luxcore", "device": "cpu", "device_type": "cpu",
         "device_index": None, "engine": "PATHCPU", "label": "CPU · LuxCore PATHCPU",
         "name": platform.processor() or platform.machine(), "vendor": "CPU", "available": True,
         "hardware_render_verified": False}], "errors": []}
    raw = lux.GetOpenCLDeviceList()
    result["native_device_count"] = len(raw)
    result["native_device_descriptions"] = lux.GetOpenCLDeviceDescs().ToString()
    for index, record in enumerate(raw):
        name, native_type, compute_units, vector_width, memory, allocation = record
        # The native list can contain OpenCL CPU and CUDA devices as well. Keep
        # their positions in the selection mask, but never label them OpenCL GPU.
        if "OPENCL" not in str(native_type).upper() or "GPU" not in str(native_type).upper():
            continue
        vendor = ("NVIDIA" if "nvidia" in name.lower() or "geforce" in name.lower() else
                  "AMD" if any(v in name.lower() for v in ("amd", "radeon", "gfx")) else
                  "Intel" if any(v in name.lower() for v in ("intel", "arc ", "iris")) else "OpenCL vendor")
        result["devices"].append({"id": f"luxcore:opencl:{index}", "backend": "luxcore",
            "device": f"opencl:{index}", "device_type": "opencl", "device_index": index,
            "engine": "PATHOCL", "label": f"{name} · LuxCore OpenCL", "name": name,
            "vendor": vendor, "native_type": native_type, "native_device_count": len(raw),
            "compute_units": compute_units, "memory_bytes": memory, "max_allocation_bytes": allocation,
            "available": True, "hardware_render_verified": False})
    return result


def _run_probe(backend):
    environment = os.environ.copy()
    # Include the active Python search path for portable installs and tests that
    # inject their dependency directory without installing into site-packages.
    environment["PYTHONPATH"] = os.pathsep.join(str(p) for p in sys.path if p)
    try:
        process = subprocess.run([sys.executable, "-X", "utf8", "-m", "imaginery.devices", "--probe", backend],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=environment, timeout=35, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"backend": backend, "devices": [], "errors": [str(exc)]}
    for line in reversed(process.stdout.splitlines()):
        if line.startswith(_MARKER):
            data = json.loads(line[len(_MARKER):])
            if process.returncode:
                return {"backend": backend, "devices": [], "errors": [
                    f"Native discovery exited with code {process.returncode}; reported devices were discarded."]}
            return data
    error = (process.stderr.strip() or process.stdout.strip())[-1600:]
    return {"backend": backend, "devices": [], "errors": [error or f"Discovery exited with code {process.returncode}"]}


def device_report(refresh=False):
    """Return discoverable devices and installation/driver errors, cached 30 s."""
    global _CACHE, _CACHE_TIME
    with _LOCK:
        if refresh or _CACHE is None or time.monotonic() - _CACHE_TIME > 30:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                reports = list(pool.map(_run_probe, ("mitsuba", "luxcore")))
            _CACHE = {"schema_version": 1, "platform": platform.platform(), "backends": reports,
                      "devices": [device for item in reports for device in item["devices"]],
                      "policy": "auto: NVIDIA Mitsuba CUDA, then LuxCore OpenCL GPU, then native CPU; explicit GPU never falls back to CPU"}
            _CACHE_TIME = time.monotonic()
        return json.loads(json.dumps(_CACHE))


def enumerate_devices(refresh=False):
    return device_report(refresh)["devices"]


def scene_requirements(source=None, settings=None):
    """Features with established native-adapter incompatibilities, before launch."""
    source = source or {}
    effective = {**source.get('render', {}), **(settings or {})}
    requirements = []
    if int(effective.get('max_depth', 16)) == -1:
        requirements.append('unlimited_path_depth')
    from .meshes import active_geometry_parts
    materials = source.get('materials', {})
    entities = source.get('entities', [])
    by_id = {str(entity['id']): entity for entity in entities if 'id' in entity}
    for entity in entities:
        # Match inherited visibility and part material overrides in the native
        # adapter. Inactive imported parts must not disqualify another backend.
        current = entity
        visited = set()
        visible = True
        while current is not None:
            if not current.get('visible', True):
                visible = False
                break
            parent = current.get('parent')
            if not parent or str(parent) in visited:
                break  # Parent integrity is checked by the scene compiler.
            visited.add(str(parent))
            current = by_id.get(str(parent))
        if not visible:
            continue
        geometry=entity.get('geometry') or {}
        uses_parts=bool(geometry.get('parts')) and geometry.get('render_parts') is not False
        for part in active_geometry_parts(entity):
            material = (part.get('material') if uses_parts else None) or entity.get('material')
            record = materials.get(material, {})
            if record.get('type') == 'hair':
                requirements.append('pigment_hair_bsdf')
            for texture in record.get('textures', {}).values():
                if isinstance(texture,dict) and texture.get('path') and texture.get('wrap') in {'mirror','black','white'}:
                    requirements.append('texture_wrap_'+texture['wrap'])
            if Path(part.get('path', '')).suffix.lower() == '.serialized':
                requirements.append('mitsuba_serialized_geometry')
    return sorted(set(requirements))


def select_backend(settings=None, *, devices=None, source=None):
    """Resolve a request to a real native device; explicit GPU failure is fatal.

    ``devices`` is an injection point for deterministic policy tests. Production
    callers omit it so selection always uses native driver discovery.
    """
    settings = settings or {}
    backend = str(settings.get("backend", "auto")).lower()
    request = str(settings.get("device", "auto")).lower()
    if backend not in {"auto", "mitsuba", "luxcore"}:
        raise DeviceError(f"Unknown renderer backend: {backend}")
    if not re.fullmatch(r"auto|cpu|gpu|(?:cuda|opencl)(?::[0-9]+)?", request):
        raise DeviceError(f"Unknown render device: {request}")
    inventory = enumerate_devices() if devices is None else devices
    candidates = [dict(d) for d in inventory if d.get("available", True) and
                  (backend == "auto" or d["backend"] == backend)]
    if request not in {"auto", "gpu"}:
        kind, _, index = request.partition(":")
        candidates = [d for d in candidates if d["device_type"] == kind and
                      (not index or d.get("device_index") == int(index))]
    elif request == "gpu":
        candidates = [d for d in candidates if d["device_type"] != "cpu"]
    requirements = scene_requirements(source, settings)
    rejected = []
    compatible = []
    exclusions = {
        'luxcore': {'unlimited_path_depth','pigment_hair_bsdf','mitsuba_serialized_geometry','texture_wrap_mirror'},
        'mitsuba': {'texture_wrap_black','texture_wrap_white'},
    }
    for candidate in candidates:
        unsupported = [feature for feature in requirements if feature in exclusions[candidate['backend']]]
        if unsupported:
            rejected.append({'backend': candidate['backend'], 'device_type': candidate['device_type'],
                             'device_index': candidate.get('device_index'), 'unsupported_features': unsupported})
        else:
            compatible.append(candidate)
    candidates = compatible
    rank = {("mitsuba", "cuda"): 0, ("luxcore", "opencl"): 1,
            ("mitsuba", "cpu"): 2, ("luxcore", "cpu"): 3}
    candidates.sort(key=lambda d: (rank.get((d["backend"], d["device_type"]), 9), d.get("device_index") or 0))
    if not candidates:
        requested = f"backend={backend}, device={request}"
        if rejected:
            error = DeviceError('No scene-compatible native device for ' + requested + ': ' +
                                json.dumps({'required_features': requirements, 'rejected_devices': rejected}))
            error.requirements = requirements
            error.rejected_devices = rejected
            raise error
        raise DeviceError(f"No available native render device matches {requested}. "
            "Install the selected renderer and its hardware vendor driver. "
            "An explicit GPU request does not fall back to CPU.")
    selected = candidates[0]
    selected["requested_backend"] = backend
    selected["requested_device"] = request
    selected["automatic_cpu_selection"] = request == "auto" and selected["device_type"] == "cpu"
    selected['required_features'] = requirements
    selected['feature_rejections'] = rejected
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", choices=("mitsuba", "luxcore"))
    args = parser.parse_args()
    if args.probe:
        try:
            result = _probe_mitsuba() if args.probe == "mitsuba" else _probe_luxcore()
        except Exception as exc:
            result = {"backend": args.probe, "devices": [], "errors": [f"{type(exc).__name__}: {exc}"]}
        print(_MARKER + json.dumps(result), flush=True)
    else:
        print(json.dumps(device_report(refresh=True), indent=2))


if __name__ == "__main__":
    main()

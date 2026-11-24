"""Native CPU/GPU rendering of an Imaginery source snapshot.

Scene coordinates are metres, right handed, Z up.  Geometry is never normalized.
Raw EXR stores linear RGB radiance.  Camera profiles only affect display PNGs.
Mitsuba supplies the physical integrators and BSDFs; this module is an adapter,
not an implementation of a new path tracer or an OpenPBR conformance claim.
"""
from __future__ import annotations

import atexit
import copy
from contextvars import ContextVar
import functools
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import time
import threading
from typing import Any, Callable

import numpy as np


class RendererError(RuntimeError):
    pass


class UnsupportedFeature(RendererError):
    pass


class RenderCancelled(RendererError):
    pass


_IMPLEMENTATION_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
_MI = None
_DR = None
_RUNTIME_KEY = None
_ACTIVE_SELECTION = None
_PROGRESS: Callable[[dict], None] | None = None
_TILE_SENSOR_TYPE = None
_TEXTURE_GAIN_TYPE = None
_METRIC_NORMAL_TYPE = None
_CURVE_BACKEND = None
_CURVE_PLUGIN_TYPE = "imaginery_bsplinecurve"
_NULL_SURFACE_BACKEND = None
_NULL_SURFACE_PLUGIN_TYPE = "imaginery_null_volpath"
_RENDER_CACHE = {}
_RENDER_LOCK = threading.RLock()
_RENDER_THREAD_CONFIGURATION = ContextVar('imaginery_native_threads', default=None)
_NATIVE_SHUTDOWN_REGISTERED = False
AOV_CHANNELS = ["radiance.R", "radiance.G", "radiance.B", "depth.T",
                "normal.X", "normal.Y", "normal.Z", "shape.I", "primitive.I",
                "albedo.R", "albedo.G", "albedo.B"]
PROFILE_DEFAULTS = {
    "neutral": {"distortion": 0.0, "chromatic_aberration": 0.0,
                "grain": 0.0, "vignette": 0.0, "contrast": 1.0},
    "bodycam": {"distortion": 0.085, "chromatic_aberration": 0.0025,
                "grain": 0.018, "vignette": 0.26, "contrast": 1.04},
    "cinematic": {"distortion": 0.0, "chromatic_aberration": 0.0,
                  "grain": 0.004, "vignette": 0.11, "contrast": 1.025},
}


def _trace_native_lifecycle(event):
    """Optional per-process evidence for native teardown diagnosis only."""
    target = os.environ.get("IMAGINERY_NATIVE_LIFECYCLE_TRACE")
    if target:
        with Path(target).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, "pid": os.getpid(),
                                     "thread": threading.get_ident()}) + "\n")


def release_native_resources():
    """Release app-owned scene references while Mitsuba and Dr.Jit are alive.

    The native runtimes retain their own shutdown hooks. This hook only
    synchronizes completed work, releases our scene/cache ownership, and
    returns unused allocations before those runtimes begin finalization.
    It is also safe to call between render jobs; later jobs rebuild the cache.
    """
    _trace_native_lifecycle("release.begin")
    with _RENDER_LOCK:
        if _DR is None:
            _trace_native_lifecycle("release.no_runtime")
            return
        _DR.sync_thread()
        _trace_native_lifecycle("release.synchronized")
        _RENDER_CACHE.clear()
        _trace_native_lifecycle("release.scene_cache_cleared")
        gc.collect()
        _trace_native_lifecycle("release.garbage_collected")
        _DR.flush_malloc_cache()
        _DR.sync_thread()
        _trace_native_lifecycle("release.complete")


def _release_native_resources_at_exit():
    _trace_native_lifecycle("atexit.begin")
    release_native_resources()
    _trace_native_lifecycle("atexit.complete")


def _thread_configuration(snapshot=None, settings=None):
    """Keep explicit native requests within an existing worker's CPU limit.

    Managed still workers receive their admitted count in the environment.
    Direct/video callers carry the request in source or call settings instead.
    Neither route changes the process environment or treats requested metadata
    as evidence of the native pool's actual size.
    """
    source_settings = (snapshot or {}).get('render', {})
    supplied = settings or {}
    request_source = ('settings' if 'threads' in supplied else
                      'source' if 'threads' in source_settings else None)
    requested = (supplied['threads'] if request_source == 'settings' else
                 source_settings['threads'] if request_source == 'source' else None)
    if request_source is not None:
        if (isinstance(requested, bool) or not isinstance(requested, (int, float))
                or not math.isfinite(requested) or int(requested) != requested or requested < 1):
            raise RendererError('threads must be a finite integer of at least 1')
        requested = int(requested)
    raw_limit = os.environ.get('IMAGINERY_RENDER_THREADS')
    limit = None
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except (ValueError, TypeError) as exc:
            raise RendererError('IMAGINERY_RENDER_THREADS must be a positive integer') from exc
        if limit < 1:
            raise RendererError('IMAGINERY_RENDER_THREADS must be a positive integer')
    configured = requested if requested is not None else limit or min(8, os.cpu_count() or 1)
    if limit is not None:
        configured = min(configured, limit)
    return {'requested': requested, 'request_source': request_source,
            'environment_limit': limit, 'configured': configured,
            'scope': 'Dr.Jit CPU worker pool'}


def _runtime(selection=None):
    global _MI, _DR, _RUNTIME_KEY, _ACTIVE_SELECTION
    global _TILE_SENSOR_TYPE, _TEXTURE_GAIN_TYPE, _METRIC_NORMAL_TYPE, _CURVE_BACKEND, _NULL_SURFACE_BACKEND
    global _NATIVE_SHUTDOWN_REGISTERED, _EXR_THREADPOOL_BACKEND
    if _MI is None:
        try:
            import mitsuba as mi
            import drjit as dr
        except ImportError as exc:
            raise RendererError("Native renderer unavailable. Install mitsuba==3.9.1 and drjit==1.5.0.") from exc
        _MI, _DR = mi, dr
    selected = selection or _ACTIVE_SELECTION or {"variant": "llvm_ad_rgb", "device_type": "cpu",
        "device_index": None, "label": "CPU · Mitsuba LLVM/Embree"}
    key = (selected["variant"], selected.get("device_index"))
    runtime_changed = key != _RUNTIME_KEY
    if runtime_changed:
        if _RUNTIME_KEY is not None:
            _DR.sync_thread()
            _RENDER_CACHE.clear()
            gc.collect()
            _DR.flush_malloc_cache()
        _MI.set_variant(selected["variant"])
        _TILE_SENSOR_TYPE = _TEXTURE_GAIN_TYPE = _METRIC_NORMAL_TYPE = _CURVE_BACKEND = _NULL_SURFACE_BACKEND = None
        _RUNTIME_KEY = key
    if selected["device_type"] == "cuda":
        from .devices import select_mitsuba_device
        selected = select_mitsuba_device(selected)
    configuration = _RENDER_THREAD_CONFIGURATION.get() or _thread_configuration()
    if _DR.thread_count() != configuration['configured']:
        _DR.set_thread_count(configuration['configured'])
    if _DR.thread_count() != configuration['configured']:
        raise RendererError('Native CPU worker pool did not apply the configured thread count')
    from .native_exr import ensure_exr_threadpool
    _EXR_THREADPOOL_BACKEND = ensure_exr_threadpool(_MI, _DR)
    _ACTIVE_SELECTION = copy.deepcopy(selected)
    if runtime_changed or not _NATIVE_SHUTDOWN_REGISTERED:
        # Register after importing/initializing native dependencies so LIFO
        # shutdown releases our owning scene references before their hooks.
        # Reposition the same hook after a newly initialized backend variant.
        atexit.unregister(_release_native_resources_at_exit)
        atexit.register(_release_native_resources_at_exit)
        _NATIVE_SHUTDOWN_REGISTERED = True
        _trace_native_lifecycle("atexit.registered")
    return _MI, _DR


def set_progress_callback(callback: Callable[[dict], None] | None):
    """Worker-only event hook. It does not alter source data or sampling."""
    global _PROGRESS
    _PROGRESS = callback


def _native_curve_backend():
    """Load the verified endpoint fix without replacing upstream Mitsuba files.

    Mitsuba 3.9.1's curve partials can turn global v==1 into segment N and
    gather past the N-element index buffer. The included plugin clamps that
    segment to N-1 while preserving local v==1, geometry and native transport.
    """
    global _CURVE_BACKEND
    if _CURVE_BACKEND is None:
        root = Path(os.environ.get("IMAGINERY_ROOT", Path(__file__).resolve().parents[2]))
        folder = root / "runtime" / "native"
        manifest_path = folder / "CURVE_PLUGIN.json"
        binary = folder / "plugins" / (_CURVE_PLUGIN_TYPE + (".dll" if os.name == "nt" else ".so"))
        if not manifest_path.is_file() or not binary.is_file():
            raise RendererError("The bundled native B-spline endpoint fix is missing")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        with binary.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != manifest.get("sha256"):
            raise RendererError("Native B-spline plugin does not match its verified manifest")
        mi, _ = _runtime()
        variants = manifest.get("variants", [manifest.get("variant", "llvm_ad_rgb")])
        if mi.variant() not in variants:
            raise RendererError("The native curve plugin does not support " + mi.variant() +
                                ". Install the matching v0.2 runtime or rebuild with tools/build_native_curve_portable.py.")
        mi.file_resolver().prepend(str(folder))
        _CURVE_BACKEND = {
            "plugin": _CURVE_PLUGIN_TYPE,
            "binary": str(binary.relative_to(root)),
            "sha256": digest,
            "upstream": "Mitsuba 3.9.1 B-spline curve",
            "fix": "Clamp the global-v endpoint to the final valid segment; preserve local endpoint and all control points",
            "variant": mi.variant(),
            "supported_variants": variants,
            "source_manifest": "runtime/sources/imaginery-bsplinecurve/SOURCES.json",
        }
    return copy.deepcopy(_CURVE_BACKEND)


def _native_null_surface_backend():
    """Load the separately named native volpath surface-offset correction.

    The upstream 1500-unit-roundoff ray origin skips genuine layers separated
    by tens of micrometres. The retained native plugin uses 16 steps for
    surface-ray spawn copies, without changing source geometry, normals,
    BSDFs, MIS, depth, medium sampling or the upstream runtime installation.
    """
    global _NULL_SURFACE_BACKEND
    if _NULL_SURFACE_BACKEND is None:
        folder = Path(__file__).resolve().parent / 'native/null_surface_transport'
        manifest_path = folder / 'PLUGIN.json'
        binary = folder / 'plugins' / (_NULL_SURFACE_PLUGIN_TYPE + ('.dll' if os.name == 'nt' else '.so'))
        if not manifest_path.is_file() or not binary.is_file():
            raise RendererError('The native null-surface transport plugin is missing. '
                                'Build it with tools/build_null_surface_plugin.py --install.')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        with binary.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != manifest.get('sha256') or binary.stat().st_size != manifest.get('bytes'):
            raise RendererError('Native null-surface transport plugin differs from its build manifest')
        with (folder / 'SOURCES.json').open('rb') as stream:
            source_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if source_digest != manifest.get('source_manifest_sha256'):
            raise RendererError('Native null-surface source manifest differs from the compiled build')
        mi, dr = _runtime()
        if (mi.__version__ != '3.9.1' or dr.__version__ != '1.5.0'
                or manifest.get('platform') != platform.system()
                or manifest.get('architecture', '').lower() != platform.machine().lower()
                or mi.variant() not in manifest.get('variants', [])):
            raise UnsupportedFeature('Native null-surface plugin ABI, platform or variant does not match; '
                                     'rebuild using tools/build_null_surface_plugin.py --install')
        mi.file_resolver().prepend(str(folder))
        _NULL_SURFACE_BACKEND = {
            'plugin': _NULL_SURFACE_PLUGIN_TYPE, 'sha256': digest,
            'binary': 'native/null_surface_transport/plugins/' + binary.name,
            'source_manifest_sha256': source_digest,
            'upstream': 'Mitsuba 3.9.1 volpath', 'variant': mi.variant(),
            'surface_offset_unit_roundoffs': 16, 'upstream_surface_offset_unit_roundoffs': 1500,
            'offset_policy': '(1 + max(abs(surface_position_m))) * Float32 unit roundoff * 16 along the geometric normal',
            'scope': 'Surface ray origin copies only; native geometry, shading normals, MIS, BSDF and medium transport retained',
        }
    return copy.deepcopy(_NULL_SURFACE_BACKEND)


def _json_write(path: Path, value: dict):
    from .file_io import atomic_output
    with atomic_output(path) as temporary:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def _png_write(path, pixels):
    """Publish a complete PNG so the editor never reads a partial encoder stream."""
    from PIL import Image
    from .file_io import atomic_output
    with atomic_output(path) as temporary:
        Image.fromarray(pixels).save(temporary, format="PNG")


def _resident_rss_bytes():
    if os.name == "nt":
        return _windows_memory_usage()[0]
    try:
        return int(Path("/proc/self/statm").read_text(encoding='utf-8').split()[1]) * int(os.sysconf("SC_PAGE_SIZE"))
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _windows_memory_usage():
    import ctypes
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize",
            "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    counters = Counters(); counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None, None
    return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)


def _peak_rss_bytes():
    if os.name == "nt":
        return _windows_memory_usage()[1]
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if platform.system() == "Darwin" else value * 1024)


def _vec(value, n=3, name="vector", default=None):
    if value is None:
        value = default
    a = np.asarray(value, dtype=np.float64)
    if a.shape != (n,) or not np.isfinite(a).all():
        raise RendererError(f"{name} must have {n} finite components")
    return a.tolist()


def _number(value, name, lo=None, hi=None):
    value = float(value)
    if not math.isfinite(value) or (lo is not None and value < lo) or (hi is not None and value > hi):
        raise RendererError(f"Invalid {name}: {value}")
    return value


def _rgb(value, name="color", reflectance=True):
    value = _vec(value, name=name)
    if min(value) < 0 or (reflectance and max(value) > 1):
        raise RendererError(f"{name} must be nonnegative" + (" and <= 1" if reflectance else ""))
    return {"type": "rgb", "value": value}


def _asset(project_dir, value):
    p = Path(value)
    if not p.is_absolute():
        p = Path(project_dir) / p
    if not p.is_file():
        raise RendererError(f"Missing render asset: {p}")
    return str(p.resolve())


def _transform(entity):
    mi, _ = _runtime()
    T = mi.ScalarTransform4f
    p = _vec(entity.get("position"), default=[0, 0, 0], name="position")
    r = _vec(entity.get("rotation"), default=[0, 0, 0], name="rotation")
    s = _vec(entity.get("scale"), default=[1, 1, 1], name="scale")
    if min(s) <= 0:
        raise RendererError("Entity scale components must be positive")
    return T.translate(p) @ T.rotate([0, 0, 1], r[2]) @ T.rotate([0, 1, 0], r[1]) @ T.rotate([1, 0, 0], r[0]) @ T.scale(s)


def _texture_gain(texture, gain, lower, upper, color):
    """Evaluate gain inside the native shader without rebaking the source map.

    Factors operate on linear texture values. Only bounded material channels use
    this adapter; radiance, height and tangent normals retain their own units.
    The map's source resolution, filtering and UV transform are unchanged.
    """
    global _TEXTURE_GAIN_TYPE
    mi, dr = _runtime()
    if _TEXTURE_GAIN_TYPE is None:
        class TextureGain(mi.Texture):
            def __init__(self, props):
                super().__init__(props)
                self.texture = props["texture"]
                self.gain = mi.Color3f(props.get("gain", mi.ScalarColor3f(1)))
                dr.make_opaque(self.gain)
                self.lower = float(props.get("lower", 0))
                self.upper = float(props.get("upper", 1))
                self.color = bool(props.get("color", False))

            def eval(self, si, active=True):
                return self.eval_3(si, active)

            def eval_3(self, si, active=True):
                return dr.clip(self.texture.eval_3(si, active) * self.gain,
                               self.lower, self.upper)

            def eval_1(self, si, active=True):
                if self.color:
                    return mi.luminance(self.eval_3(si, active))
                return dr.clip(self.texture.eval_1(si, active) * self.gain.x,
                               self.lower, self.upper)

            def resolution(self):
                return self.texture.resolution()

            def is_spatially_varying(self):
                return self.texture.is_spatially_varying()

            def mean(self):
                # Native bitmap mean is a scalar approximation. This mean is
                # used only for BSDF sampling weights, never to shade pixels.
                gain = mi.luminance(self.gain) if self.color else self.gain.x
                return dr.clip(self.texture.mean() * gain, self.lower, self.upper)

            def max(self):
                return min(self.upper, max(self.lower, float(self.texture.max()) *
                           float(dr.max(self.gain)[0])))

            def traverse(self, callback):
                callback.put_object("texture", self.texture, mi.ParamFlags.Differentiable)
                callback.put("gain", self.gain, mi.ParamFlags.Differentiable)

            def to_string(self):
                return "ImagineryTextureGain[linear gain, bounded material channel]"

        _TEXTURE_GAIN_TYPE = TextureGain
        mi.register_texture("imaginery_texture_gain", lambda props: TextureGain(props))
    if isinstance(texture, dict):
        texture = mi.load_dict(texture)
    return mi.load_dict({"type": "imaginery_texture_gain", "texture": texture,
                         "gain": mi.ScalarColor3f(gain), "lower": float(lower),
                         "upper": float(upper), "color": bool(color)})


def _metric_normal_texture(texture):
    """Express UV-frame normals in Mitsuba's right-handed shading frame.

    The normalized metric maps encode their green component along +V. Some
    generated mesh charts reverse V relative to cross(normal, tangent). Mitsuba
    normalmap does not carry that handedness itself. Imported asset normals use
    their original conventions and never enter this explicit metric adapter.
    """
    global _METRIC_NORMAL_TYPE
    mi, dr = _runtime()
    if _METRIC_NORMAL_TYPE is None:
        class MetricNormalTexture(mi.Texture):
            def __init__(self, props):
                super().__init__(props)
                self.texture = props["texture"]

            def eval_3(self, si, active=True):
                value = self.texture.eval_3(si, active)
                mirrored = dr.dot(si.sh_frame.t, si.dp_dv) < 0
                return mi.Color3f(value.x, dr.select(mirrored, 1 - value.y, value.y), value.z)

            def eval(self, si, active=True):
                return self.eval_3(si, active)

            def eval_1(self, si, active=True):
                return mi.luminance(self.eval_3(si, active))

            def resolution(self):
                return self.texture.resolution()

            def is_spatially_varying(self):
                return True

            def mean(self):
                return self.texture.mean()

            def max(self):
                return 1.0

            def traverse(self, callback):
                callback.put_object("texture", self.texture, mi.ParamFlags.Differentiable)

            def to_string(self):
                return "ImagineryMetricNormalTexture[UV handedness to native right-handed frame]"

        _METRIC_NORMAL_TYPE = MetricNormalTexture
        mi.register_texture("imaginery_metric_normal", lambda props: MetricNormalTexture(props))
    if isinstance(texture, dict):
        texture = mi.load_dict(texture)
    return mi.load_dict({"type": "imaginery_metric_normal", "texture": texture})


def _texture(material, key, project_dir, fallback, cache=None):
    textures = material.get("textures", {})
    if key not in textures or not textures[key]:
        return fallback
    spec = textures[key]
    if isinstance(spec, str):
        spec = {"path": spec}
    if not isinstance(spec, dict) or "path" not in spec:
        raise RendererError(f"Texture {key} requires a path")
    allowed = {"path", "uv_scale", "uv_offset", "uv_rotation", "filter", "wrap", "color_space", "sha256",
               "normal_convention", "normal_source_sha256"}
    unknown = set(spec) - allowed
    if unknown:
        raise UnsupportedFeature(f"Unsupported texture properties: {sorted(unknown)}")
    is_color = key in {"base_color", "emission"}
    expected = "linear" if not is_color or Path(spec["path"]).suffix.lower() in {".exr", ".hdr"} else "sRGB"
    space = str(spec.get("color_space", expected)).lower()
    if space not in {"srgb", "linear"} or (not is_color and space != "linear"):
        raise RendererError(f"Invalid {key} texture color space: {space}")
    mi, _ = _runtime()
    uv_scale = _vec(spec.get("uv_scale"), 2, "UV scale", material.get("texture_scale", [1, 1]))
    uv_offset = _vec(spec.get("uv_offset"), 2, "UV offset", material.get("texture_offset", [0, 0]))
    uv = mi.ScalarTransform3f.translate(uv_offset) @ mi.ScalarTransform3f.rotate(float(spec.get("uv_rotation", 0))) @ mi.ScalarTransform3f.scale(uv_scale)
    filename = _asset(project_dir, spec["path"])
    desc = {"type": "bitmap", "filename": filename, "raw": space == "linear",
            "filter_type": spec.get("filter", "bilinear"), "wrap_mode": spec.get("wrap", "repeat"), "to_uv": uv}
    if cache is not None:
        identity = (filename, space, desc["filter_type"], desc["wrap_mode"], tuple(uv_scale), tuple(uv_offset), float(spec.get("uv_rotation", 0)))
        if identity not in cache:
            cache[identity] = mi.load_dict(desc)
        result = cache[identity]
    else:
        result = desc
    if key == "normal" and spec.get("normal_convention") == "native_metric_uv":
        return _metric_normal_texture(result)
    if key in {"base_color", "roughness", "metallic", "opacity"}:
        factor = material.get("texture_factors", {}).get(key, 1)
        gain = (_vec(factor, name=f"{key} texture factor") if isinstance(factor, (list, tuple))
                else [_number(factor, f"{key} texture factor", 0)] * 3)
        if min(gain) < 0:
            raise RendererError(f"{key} texture factor must be nonnegative")
        if key != "base_color" and len(set(gain)) != 1:
            raise RendererError(f"{key} texture factor must be scalar")
        return _texture_gain(result, gain, .001 if key == "roughness" else 0, 1,
                             key == "base_color")
    return result


def _material_native(material, project_dir, texture_cache=None):
    """Return BSDF dictionary, optional medium, optional emission, audit record."""
    if material.get("fields"):
        raise UnsupportedFeature(f"Material {material.get('id')} has unevaluated procedural fields. Bake fields before rendering.")
    if material.get("layers") or material.get("displacement"):
        raise UnsupportedFeature("Custom material layers and true displacement require a compiled adapter; they are not silently flattened")
    known_textures = {"base_color", "roughness", "normal", "bump", "opacity", "metallic", "emission", "sigma_a"}
    unknown = set(material.get("textures", {})) - known_textures
    if unknown:
        raise UnsupportedFeature(f"Unsupported material texture layers: {sorted(unknown)}")
    factors = material.get("texture_factors", {})
    if not isinstance(factors, dict):
        raise RendererError("texture_factors must be a dictionary")
    if set(factors) - {"base_color", "roughness", "metallic", "opacity"}:
        raise UnsupportedFeature(f"Unsupported texture factors: {sorted(set(factors) - {'base_color', 'roughness', 'metallic', 'opacity'})}")
    kind = material.get("type", "principled")
    native = material.get("native", {})
    native_allowed = {"clearcoat_gloss", "sheen_tint", "spec_tint", "specular", "bump_scale", "two_sided",
                      "eumelanin", "pheomelanin", "longitudinal_roughness", "azimuthal_roughness",
                      "scale_tilt", "sigma_a", "absorption_scale", "ext_ior", "diff_trans", "emission_strength", "epidermal_weight"}
    if set(native) - native_allowed:
        raise UnsupportedFeature(f"Unsupported native material properties: {sorted(set(native) - native_allowed)}")
    param = lambda k, default: native.get(k, material.get(k, default))
    texture = lambda key, fallback: _texture(material, key, project_dir, fallback, texture_cache)
    base = texture("base_color", _rgb(material.get("base_color", [1, 1, 1] if kind in {"skin", "glass", "water"} else [.5, .5, .5])))
    roughness = _number(material.get("roughness", .4), "roughness", 0, 1)
    rough = texture("roughness", max(0.001, roughness))
    opacity = texture("opacity", _number(material.get("opacity", 1), "opacity", 0, 1))
    ior = _number(material.get("ior", 1.333 if kind == "water" else 1.4 if kind == "skin" else 1.5), "IOR", 1.00001, 10)
    medium = None
    emission = None
    audit = {"source_type": kind, "source_id": material.get("id"), "field_manifest": material.get("field_manifest"),
             "parameterization": "Mitsuba native, not full OpenPBR"}
    audit["texture_factors"] = {"values": copy.deepcopy(factors), "default": 1,
        "applied_channels": sorted(set(material.get("textures", {})) & {"base_color", "roughness", "metallic", "opacity"}),
        "mapping": "linear mapped value times explicit factor; reflectance/metallic/opacity clamped to [0,1], roughness to [0.001,1]; scalar material values remain map-absent fallbacks"}
    normal_spec = material.get("textures", {}).get("normal")
    if isinstance(normal_spec, dict) and normal_spec.get("normal_convention"):
        audit["normal_map_source"] = {key: normal_spec[key] for key in
            ("normal_convention", "normal_source_sha256", "path") if key in normal_spec}
        if normal_spec["normal_convention"] == "native_metric_uv":
            audit["normal_map_source"]["native_basis_adapter"] = "decoded green multiplied by sign(dot(shading_frame.t, dp_dv)) at each surface hit"
    if kind in {"principled", "metal"}:
        bsdf = {"type": "principled", "base_color": base, "roughness": rough,
                "metallic": texture("metallic", _number(material.get("metallic", 1 if kind == "metal" else 0), "metallic", 0, 1)),
                "eta": ior,
                "anisotropic": _number(material.get("anisotropic", 0), "anisotropic", 0, 1),
                "clearcoat": _number(material.get("clearcoat", 0), "clearcoat", 0, 1),
                "clearcoat_gloss": _number(param("clearcoat_gloss", .8), "clearcoat gloss", 0, 1),
                "sheen": _number(material.get("sheen", 0), "sheen", 0, 1),
                "sheen_tint": _number(param("sheen_tint", 0), "sheen tint", 0, 1),
                "spec_tint": _number(param("spec_tint", 0), "specular tint", 0, 1),
                "spec_trans": _number(material.get("transmission", 0), "transmission", 0, 1)}
        if "specular" in native or "specular" in material:
            del bsdf["eta"]
            bsdf["specular"] = _number(param("specular", .5), "specular", 0, 1)
    elif kind in {"diffuse", "emissive"}:
        bsdf = {"type": "diffuse", "reflectance": base}
        if kind == "emissive":
            strength = _number(param("emission_strength", 1), "emission strength", 0)
            radiance = [v * strength for v in material.get("base_color", [1, 1, 1])]
            if max(radiance) > 0:
                emission = {"type": "area", "radiance": _rgb(radiance, reflectance=False)}
    elif kind in {"glass", "water", "skin"}:
        bsdf = {"type": "roughdielectric", "distribution": "ggx", "alpha": rough,
                "int_ior": ior, "ext_ior": _number(param("ext_ior", 1.0), "exterior IOR", 1)}
        bsdf["specular_transmittance"] = base
        audit["surface_color_mapping"] = ("base color tints epidermal boundary transmission; repeated crossings compound tint; simplified absorbing boundary, not anatomical calibration"
                                          if kind == "skin" else "base color tints boundary transmission; bulk absorption/scattering belongs to medium coefficients")
        # Tint belongs to absorption in physical closed glass, not a fake diffuse lobe.
        if material.get("medium") or kind == "skin":
            medium, medium_report = _medium(material.get("medium"), kind)
            audit["medium"] = medium_report
        if kind == "skin":
            epidermal = _number(param("epidermal_weight", .65), "epidermal weight", 0, 1)
            # A convex mixture of two energy-conserving native BSDFs. The
            # transmitting branch still enters the actual interior medium.
            # Base-color pigmentation belongs to the rough epidermal branch;
            # the volume branch does not square the photographic color map.
            bsdf["specular_transmittance"] = _rgb([1, 1, 1])
            boundary = bsdf
            surface = {"type": "principled", "base_color": base, "roughness": rough,
                       "metallic": 0.0, "eta": ior, "clearcoat": 0.0, "sheen": 0.0}
            bsdf = {"type": "blendbsdf", "weight": epidermal, "bsdf_0": boundary, "bsdf_1": surface}
            audit["surface_color_mapping"] = "photographic base color on a rough epidermal surface branch; neutral dielectric branch enters the physical interior medium"
            audit["skin_model"] = {"name": "simplified two-lobe epidermal/volume mixture", "epidermal_weight": epidermal,
                                   "volume_boundary_weight": 1 - epidermal, "calibrated_anatomical_bssrdf": False}
    elif kind == "leaf":
        bsdf = {"type": "principledthin", "base_color": base, "roughness": rough,
                "eta": ior, "diff_trans": _number(param("diff_trans", .55), "diffuse transmission", 0, 2),
                "spec_trans": _number(material.get("transmission", 0), "transmission", 0, 1),
                "flatness": 0.0}
        audit["model"] = "thin-sheet reflection/transmission; not volumetric skin SSS"
    elif kind == "hair":
        bsdf = {"type": "hair", "int_ior": ior,
                "longitudinal_roughness": _number(param("longitudinal_roughness", roughness), "longitudinal hair roughness", .001, 1),
                "azimuthal_roughness": _number(param("azimuthal_roughness", roughness), "azimuthal hair roughness", .001, 1),
                "scale_tilt": _number(param("scale_tilt", 2), "hair scale tilt", -90, 90)}
        sigma_a = param("sigma_a", None)
        if material.get('textures', {}).get('sigma_a'):
            bsdf.update(sigma_a=texture('sigma_a', None),
                        scale=_number(param('absorption_scale', 1), 'hair absorption scale', 0))
            audit['hair_absorption_mapping'] = {'source': 'textures.sigma_a', 'working_units': 'inverse metres',
                'color_conversion': 'none; coefficient texture is linear data',
                'coordinate_domain': 'native curve surface UV', 'scale': bsdf['scale']}
        elif sigma_a is not None:
            sigma = np.asarray(_vec(sigma_a, name="hair sigma_a"))
            if np.min(sigma) < 0:
                raise RendererError("hair sigma_a must be nonnegative inverse metres")
            scale = max(float(np.max(sigma)), 1.0)
            bsdf.update(sigma_a=_rgb((sigma / scale).tolist()), scale=scale)
        else:
            bsdf.update(eumelanin=_number(param("eumelanin", 1.3), "eumelanin", 0),
                        pheomelanin=_number(param("pheomelanin", .2), "pheomelanin", 0))
        unknown_hair = set(material.get('textures', {})) - {'sigma_a'}
        if unknown_hair:
            raise UnsupportedFeature('Native hair texture channels must describe absorption in inverse metres: '+str(sorted(unknown_hair)))
    else:
        raise UnsupportedFeature(f"Unsupported material type: {kind}")
    if kind not in {"glass", "water", "skin"} and material.get("medium"):
        raise UnsupportedFeature("Interior media currently require glass, water or skin material boundaries")
    if material.get("textures", {}).get("emission"):
        emission = {"type": "area", "radiance": texture("emission", None)}
        audit["emission_mapping"] = "texture contains baked linear radiance including emission factor and strength; no second multiplier"
    elif material.get("emission_color") is not None:
        strength = _number(param("emission_strength", 1), "emission strength", 0)
        radiance = [v * strength for v in _vec(material["emission_color"], name="emission color")]
        if max(radiance) > 0:
            emission = {"type": "area", "radiance": _rgb(radiance, reflectance=False)}
        else:
            audit["emission_mapping"] = "zero radiance: no native emitter attached"
    if kind != 'hair' and material.get('textures', {}).get('sigma_a'):
        raise UnsupportedFeature('textures.sigma_a is a native hair coefficient; volume absorption belongs to medium.sigma_a')
    consumed = {'sigma_a'} if kind == 'hair' else {"base_color", "normal", "bump", "opacity", "emission"}
    if kind not in {"diffuse", "emissive"}:
        consumed.add("roughness")
    if kind in {"principled", "metal"}:
        consumed.add("metallic")
    audit["unapplied_texture_layers"] = sorted(set(material.get("textures", {})) - consumed)
    if kind != "hair":
        if material.get("textures", {}).get("bump"):
            bsdf = {"type": "bumpmap", "texture": texture("bump", 0),
                    "scale": _number(param("bump_scale", .001), "bump scale in metres", 0), "bsdf": bsdf}
        if material.get("textures", {}).get("normal"):
            bsdf = {"type": "normalmap", "normalmap": texture("normal", None), "bsdf": bsdf}
        if param("two_sided", kind == "diffuse"):
            transmits = kind in {"glass", "water", "skin", "leaf"} or float(material.get("transmission", 0)) > 0
            if transmits:
                audit["two_sided_mapping"] = "native transmitting BSDF incidence behavior retained; BRDF-only twosided adapter is inapplicable"
            else:
                bsdf = {"type": "twosided", "bsdf": bsdf}
                audit["two_sided_mapping"] = "native twosided reflection adapter"
        if not isinstance(opacity, (int, float, np.floating)) or opacity < 1:
            bsdf = {"type": "mask", "opacity": opacity, "bsdf": bsdf}
    audit["bsdf_plugin"] = bsdf["type"]
    return bsdf, medium, emission, audit


def _medium(record, material_kind):
    default = record is None
    if default:
        record = {"mean_free_path": [.0015, .0009, .0006], "albedo": [.95, .90, .80], "g": .8}
    allowed = {"sigma_a", "sigma_s", "mean_free_path", "albedo", "g", "type", "units", "sample_emitters"}
    if set(record) - allowed:
        raise UnsupportedFeature(f"Unsupported medium properties: {sorted(set(record) - allowed)}")
    if record.get("type", "homogeneous") != "homogeneous":
        raise UnsupportedFeature("This adapter currently implements homogeneous interior media")
    if "sigma_a" in record or "sigma_s" in record:
        a = np.asarray(_vec(record.get("sigma_a", [0, 0, 0]), name="sigma_a"))
        s = np.asarray(_vec(record.get("sigma_s", [0, 0, 0]), name="sigma_s"))
        if np.min(a) < 0 or np.min(s) < 0:
            raise RendererError("Medium coefficients must be nonnegative inverse metres")
        sigma = a + s
        albedo = np.divide(s, sigma, out=np.zeros(3), where=sigma > 0)
    elif "mean_free_path" in record:
        mfp = np.asarray(_vec(record["mean_free_path"], name="mean free path in metres"))
        if np.min(mfp) <= 0:
            raise RendererError("Mean free paths must be positive metres")
        sigma = 1.0 / mfp
        albedo = np.asarray(_vec(record.get("albedo", [.9, .9, .9]), name="medium albedo"))
        if np.min(albedo) < 0 or np.max(albedo) > 1:
            raise RendererError("Medium albedo must be between zero and one")
    else:
        raise RendererError("Medium requires sigma_a/sigma_s or mean_free_path")
    scale = max(float(np.max(sigma)), 1.0)
    g = _number(record.get("g", 0), "phase anisotropy", -.99, .99)
    medium = {"type": "homogeneous", "sigma_t": _rgb((sigma / scale).tolist()), "scale": scale,
              "albedo": _rgb(albedo.tolist()), "sample_emitters": bool(record.get("sample_emitters", False)),
              "phase": {"type": "hg", "g": g}}
    return medium, {"model": "homogeneous volume transport", "sigma_t_inverse_metres": sigma.tolist(),
                    "albedo": albedo.tolist(), "g": g, "used_generic_defaults": default,
                    "calibrated_anatomical_skin": False}


def _settings(snapshot, settings=None):
    s = {"width": 960, "height": 540, "spp": 16, "seed": snapshot.get("seed", 0),
         "max_depth": 16, "integrator": "volpath", "denoise": False,
         "batch_spp": 8, "tile_size": 256, "aov": True, "transparent_background": False,
         "release_native_before_postprocess": "auto", "backend": "auto", "device": "auto"}
    # A retained request is not evidence that the native renderer applied it.
    # Reject controls without an implementation instead of echoing them into
    # frame metadata while silently using different transport settings.
    from .resource_pool import SCHEDULER_SETTINGS
    # JobManager consumes these controls before starting the native worker and
    # records its admission and measured RSS separately from transport settings.
    # resource_timeout_seconds is not yet consumed there, so still reject it.
    scheduler_controls = SCHEDULER_SETTINGS - {"resource_timeout_seconds"}
    requested = set(snapshot.get("render", {})) | set(settings or {})
    unsupported = requested - set(s) - scheduler_controls
    if unsupported:
        raise UnsupportedFeature("Unsupported render settings: " + ", ".join(sorted(unsupported)))
    s.update({key: value for key, value in snapshot.get("render", {}).items()
              if key not in scheduler_controls})
    s.update({key: value for key, value in (settings or {}).items()
              if key not in scheduler_controls})
    for k in ("width", "height", "spp", "batch_spp", "tile_size"):
        s[k] = int(s[k])
        if s[k] < 1:
            raise RendererError(f"{k} must be positive")
    if max(s["width"], s["height"]) > 16384:
        raise RendererError("Maximum supported image dimension is 16384 pixels")
    s["max_depth"] = int(s["max_depth"])
    if s["max_depth"] != -1 and s["max_depth"] < 2:
        raise RendererError("max_depth must be -1 (unlimited) or at least 2")
    if s["integrator"] not in {"path", "volpath"}:
        raise UnsupportedFeature(f"Unsupported integrator: {s['integrator']}")
    release = s["release_native_before_postprocess"]
    if release != "auto" and not isinstance(release, bool):
        raise RendererError("release_native_before_postprocess must be 'auto', true or false")
    if not isinstance(s["transparent_background"], bool):
        raise RendererError("transparent_background must be true or false")
    return s


def _camera_sensor(camera, settings):
    mi, dr = _runtime()
    if 'world_to_camera' in camera or any(key in camera for key in ('fx', 'fy', 'cx', 'cy')) or camera.get('projection') == 'orthographic':
        from .calibrated_camera import calibrated_sensor
        return calibrated_sensor(camera, settings, mi, dr)
    pos = _vec(camera.get("position"), name="camera position", default=[5, -7, 3])
    target = _vec(camera.get("target"), name="camera target", default=[0, 0, 1])
    up = _vec(camera.get("up"), name="camera up", default=[0, 0, 1])
    if np.linalg.norm(np.cross(np.subtract(target, pos), up)) < 1e-8:
        raise RendererError("Camera up and viewing direction must not be parallel")
    aperture = _number(camera.get("aperture_radius", 0), "aperture radius", 0)
    sensor = {"type": "thinlens" if aperture > 0 else "perspective",
              "fov": _number(camera.get("fov", 50), "vertical camera FOV", 1, 175), "fov_axis": "y",
              "near_clip": _number(camera.get("near_clip", .01), "near clip", .000001),
              "far_clip": _number(camera.get("far_clip", 10000), "far clip", .001),
              "to_world": mi.ScalarTransform4f.look_at(origin=pos, target=target, up=up),
              "film": {"type": "hdrfilm", "width": settings["width"], "height": settings["height"],
                       "crop_width": settings["width"],
                       "crop_height": settings["height"],
                       "crop_offset_x": 0, "crop_offset_y": 0,
                       "pixel_format": "rgba" if settings.get("transparent_background") else "rgb", "component_format": "float32", "rfilter": {"type": "box"}},
              "sampler": {"type": "independent", "sample_count": min(8, settings["spp"])}}
    if aperture:
        sensor.update(aperture_radius=aperture,
                      focus_distance=_number(camera.get("focus_distance", np.linalg.norm(np.subtract(target, pos))), "focus distance", .000001))
    return sensor


def _make_tile_sensor(base_camera, full_width, full_height, tile_width, tile_height, transparent=False):
    """A native-camera delegate with opaque crop coordinates.

    A scalar crop offset in Mitsuba's film specializes the path kernel for every
    tile. This sensor keeps the output film at a fixed local origin, maps tile
    samples to the unchanged full-image camera through opaque Dr.Jit values,
    and retains that camera's true full-pixel ray differentials and aperture.
    """
    global _TILE_SENSOR_TYPE
    mi, dr = _runtime()
    if _TILE_SENSOR_TYPE is None:
        class NativeTileSensor(mi.Sensor):
            def __init__(self, camera, fw, fh, tw, th, transparent):
                props = mi.Properties()
                props["film"] = mi.load_dict({"type": "hdrfilm", "width": tw, "height": th,
                    "pixel_format": "rgba" if transparent else "rgb", "component_format": "float32", "rfilter": {"type": "box"}})
                props["sampler"] = mi.load_dict({"type": "independent", "sample_count": 4})
                super().__init__(props)
                self.base_camera = camera
                self.full_size = (fw, fh)
                self.offset = dr.opaque(mi.Point2f, [0, 0])
                self.factor = dr.opaque(mi.Vector2f, [tw / fw, th / fh])
                self.m_needs_sample_3 = camera.needs_aperture_sample()

            def set_offset(self, x, y):
                self.offset = dr.opaque(mi.Point2f, [x / self.full_size[0], y / self.full_size[1]])

            def sample_ray(self, time, sample1, sample2, sample3, active=True):
                return self.base_camera.sample_ray(time, sample1, self.offset + sample2*self.factor, sample3, active)

            def sample_ray_differential(self, time, sample1, sample2, sample3, active=True):
                return self.base_camera.sample_ray_differential(time, sample1, self.offset + sample2*self.factor, sample3, active)

            def bbox(self):
                return self.base_camera.bbox()

            def to_string(self):
                return "Imaginery native camera tile delegate"

        _TILE_SENSOR_TYPE = NativeTileSensor
    return _TILE_SENSOR_TYPE(base_camera, full_width, full_height, tile_width, tile_height, transparent)


def _needs_affine_mesh(transform):
    matrix = np.asarray(transform.matrix, dtype=np.float64)[:3, :3]
    gram = matrix.T @ matrix
    return not np.allclose(gram, np.eye(3) * np.trace(gram) / 3, rtol=1e-6, atol=1e-9)


def _primitive_mesh(kind, desc, params, transform):
    """Preserve affine source geometry unsupported by analytic plugins.

    Mitsuba's analytic sphere silently warns and replaces nonuniform scale with
    a scalar radius.  Use an explicitly reported smooth-normal UV mesh instead.
    Closed cylinders are meshed so their end caps are real medium boundaries.
    """
    mi, _ = _runtime()
    from .meshes import primitive_mesh_arrays
    vertices, faces, normals, texcoords = primitive_mesh_arrays(kind, params)
    matrix = np.asarray(transform.matrix, dtype=np.float64)
    vertices = np.asarray(vertices) @ matrix[:3, :3].T + matrix[:3, 3]
    normals = np.asarray(normals) @ np.linalg.inv(matrix[:3, :3])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    props = mi.Properties()
    for key in ("bsdf", "interior", "exterior", "emitter"):
        if key in desc:
            props[key] = mi.load_dict(desc[key]) if isinstance(desc[key], dict) else desc[key]
    mesh = mi.Mesh(f"source_{kind}", len(vertices), len(faces), props, has_vertex_normals=True, has_vertex_texcoords=True)
    values = mi.traverse(mesh)
    values["vertex_positions"] = np.asarray(vertices, dtype=np.float32).ravel()
    values["vertex_normals"] = np.asarray(normals, dtype=np.float32).ravel()
    values["vertex_texcoords"] = np.asarray(texcoords, dtype=np.float32).ravel()
    values["faces"] = np.asarray(faces, dtype=np.uint32).ravel()
    values.update()
    return mesh


def _build(snapshot, project_dir, settings=None):
    mi, _ = _runtime()
    T = mi.ScalarTransform4f
    if snapshot.get("units", "m") != "m" or snapshot.get("up_axis", "Z") != "Z":
        raise UnsupportedFeature("Render source units must be metres with Z up")
    settings = _settings(snapshot, settings)
    entities = snapshot.get("entities", [])
    ids = [str(e.get("id", "")) for e in entities]
    if "" in ids or len(set(ids)) != len(ids):
        raise RendererError("Every entity needs a unique nonempty ID")
    by_id = dict(zip(ids, entities))
    transforms = {}
    visible = {}
    def transform_for(eid, visited=None):
        if eid in transforms:
            return transforms[eid]
        visited = set() if visited is None else set(visited)
        if eid in visited:
            raise RendererError("Entity parent cycle")
        visited.add(eid)
        e = by_id[eid]
        t = _transform(e)
        p = e.get("parent")
        if p:
            if p not in by_id:
                raise RendererError(f"Unknown parent ID: {p}")
            t = transform_for(p, visited) @ t
        transforms[eid] = t
        visible[eid] = bool(e.get("visible", True)) and (visible.get(p, True) if p else True)
        return t
    materials = snapshot.get("materials", {})
    used_materials = set()
    for entity in entities:
        transform_for(str(entity["id"]))
        if not visible[str(entity["id"])]:
            continue
        from .meshes import active_geometry_parts, effective_material_id
        for part in active_geometry_parts(entity):
            used_materials.add(effective_material_id(entity,part))
    material_objects = {}
    material_extra = {}
    texture_cache = {}
    audit = {"materials": {}, "shapes": {}, "lights": {}, "coordinate_system": "metres, right handed, Z up",
             "rotation_order": "local X then Y then Z, degrees", "camera_fov_axis": "vertical"}
    for mid, source in materials.items():
        if mid not in used_materials:
            continue
        m = dict(source, id=mid)
        b, medium, emitter, report = _material_native(m, project_dir, texture_cache)
        material_objects[mid] = mi.load_dict(b)
        material_extra[mid] = (mi.load_dict(medium) if medium else None, emitter)
        audit["materials"][mid] = report
    default = mi.load_dict({"type": "diffuse", "reflectance": _rgb([.5, .5, .5])})
    has_media = any(m is not None for m, _ in material_extra.values())
    null_materials = sorted(mid for mid, material in material_objects.items()
                            if mi.has_flag(material.flags(), mi.BSDFFlags.Null))
    has_null_surfaces = bool(null_materials)
    if has_media and settings["integrator"] != "volpath":
        raise RendererError("Scene contains participating media; select the volpath integrator")
    requested_integrator = settings["integrator"]
    if not has_media and not has_null_surfaces and requested_integrator == "volpath":
        settings["integrator"] = "path"
        settings["requested_integrator"] = requested_integrator
    if has_media:
        selection_reason = "physical interior medium requires volumetric transport"
    elif has_null_surfaces:
        selection_reason = ("retain volumetric visibility sampling through null-transmitting surfaces"
                            if requested_integrator == "volpath" else
                            "explicit surface path request with null-transmitting surfaces")
    else:
        selection_reason = "opaque surface path transport is equivalent without media or null transmission"
    audit["integrator_selection"] = {"requested": requested_integrator, "native": settings["integrator"],
                                     "has_participating_media": has_media,
                                     "has_null_surfaces": has_null_surfaces,
                                     "null_surface_material_ids": null_materials,
                                     "reason": selection_reason}
    audit["unused_source_materials_not_loaded"] = sorted(set(materials) - set(material_objects))
    native_integrator = settings["integrator"]
    if has_null_surfaces and native_integrator == 'volpath':
        audit['native_null_surface_backend'] = _native_null_surface_backend()
        native_integrator = _NULL_SURFACE_PLUGIN_TYPE
    audit['integrator_selection']['native_plugin'] = native_integrator
    integrator = {"type": native_integrator, "max_depth": settings["max_depth"], "rr_depth": 5}
    if settings.get("transparent_background"):
        integrator["hide_emitters"] = True
    if settings.get("aov", True) or settings.get("denoise"):
        integrator = {"type": "aov", "aovs": "depth:depth,normal:sh_normal,shape:shape_index,primitive:prim_index,albedo:albedo", "integrator": integrator}
    scene_dict = {"type": "scene", "integrator": integrator, "sensor": _camera_sensor(snapshot.get("camera", {}), settings)}
    part_count = 0
    native_ids_by_scene_key = {}
    for e in entities:
        eid = str(e["id"])
        to_world = transform_for(eid)
        if not visible[eid]:
            continue
        geometry = e.get("geometry", {}) or {}
        from .meshes import active_geometry_parts
        active_parts = active_geometry_parts(e)
        render_parts = [None] if not geometry.get('parts') or geometry.get('render_parts') is False else active_parts
        for part in render_parts:
            kind = "mesh" if part else e.get("kind", "box")
            params = e.get("params", {}) or {}
            mid = effective_material_id(e,part)
            if mid and mid not in material_objects:
                raise RendererError(f"Unknown material {mid} on entity {eid}")
            shape = {"to_world": to_world, "bsdf": material_objects.get(mid, default)}
            source = (part or geometry).get("path")
            if source:
                filename = _asset(project_dir, source)
                suffix = Path(filename).suffix.lower()
                if kind == "curves" or suffix in {".curves", ".hair"}:
                    audit["native_curve_backend"] = _native_curve_backend()
                    shape.update(type=_CURVE_PLUGIN_TYPE, filename=filename)
                elif suffix in {".ply", ".obj", ".serialized"}:
                    shape.update(type=suffix[1:], filename=filename,
                                 face_normals=bool((part or geometry).get("face_normals", False)))
                else:
                    raise UnsupportedFeature(f"Native renderer requires PLY/OBJ/serialized mesh or curves, got {suffix}")
            elif kind == "box":
                size = _vec(params.get("size"), name="box size", default=[1, 1, 1])
                if min(size) <= 0:
                    raise RendererError("Box dimensions must be positive")
                shape.update(type="cube", to_world=to_world @ T.scale([v / 2 for v in size]))
            elif kind == "sphere":
                radius = _number(params.get("radius", .5), "sphere radius", .000001)
                shape.update(type="sphere", radius=radius)
            elif kind == "cylinder":
                length = _number(params.get("length", params.get("height", 1)), "cylinder length", .000001)
                shape.update(type="cylinder", radius=_number(params.get("radius", .5), "cylinder radius", .000001),
                             p0=[0, 0, -length / 2], p1=[0, 0, length / 2])
            elif kind in {"rectangle", "disk"}:
                if kind == "disk":
                    scale = _number(params.get("radius", .5), "disk radius", .000001)
                    shape.update(type="disk", to_world=to_world @ T.scale([scale, scale, 1]))
                else:
                    size = _vec(params.get("size"), 2, "rectangle size", [1, 1])
                    shape.update(type="rectangle", to_world=to_world @ T.scale([size[0] / 2, size[1] / 2, 1]))
            elif kind in {"mesh", "wall", "terrain", "curves"}:
                raise RendererError(f"Entity {eid} requires compiled geometry.path")
            else:
                raise UnsupportedFeature(f"Unsupported entity kind: {kind}")
            if mid and materials[mid].get("type") == "hair" and shape["type"] != _CURVE_PLUGIN_TYPE:
                raise RendererError("The native hair BSDF requires bsplinecurve geometry")
            if mid:
                medium, emitter = material_extra[mid]
                if medium is not None:
                    shape["interior"] = medium
                if emitter:
                    shape["emitter"] = emitter
            pid = str(part.get("id", part.get("part_id", part_count))) if part else None
            native_id = json.dumps([eid, pid], ensure_ascii=False, separators=(",", ":"))
            mesh_adapter = None
            if not source and kind == "sphere" and _needs_affine_mesh(to_world):
                obj = _primitive_mesh("sphere", shape, params, to_world)
                mesh_adapter = "affine sphere: 256 segments x 128 rings, smooth normals and source UVs"
            elif not source and kind == "cylinder":
                obj = _primitive_mesh("cylinder", shape, params, to_world)
                mesh_adapter = "256 segment cylinder with closed caps by default"
            else:
                obj = mi.load_dict(shape)
            obj.set_id(native_id)
            scene_dict[f"source_shape_{part_count}"] = obj
            native_ids_by_scene_key[f"source_shape_{part_count}"] = native_id
            audit["shapes"][native_id] = {"entity_id": eid, "part_id": pid, "material_id": mid,
                                           "source_path": source, "native_type": shape["type"]}
            if mesh_adapter:
                audit["shapes"][native_id].update(native_type="mesh", geometry_adapter=mesh_adapter)
            part_count += 1
    for i, light in enumerate(snapshot.get("lights", [])):
        if not light.get("enabled", True):
            continue
        kind = light.get("type", "area")
        lid = str(light.get("id", f"light-{i}"))
        power = _number(light.get("intensity", 1), "light intensity", 0)
        color = [v * power for v in _vec(light.get("color"), name="light color", default=[1, 1, 1])]
        tr = _transform(light)
        if kind == "area":
            size = _vec(light.get("size"), 2, "area light size", [1, 1])
            if min(size) <= 0:
                raise RendererError("Area light dimensions must be positive")
            desc = {"type": "rectangle", "to_world": tr @ T.scale([size[0] / 2, size[1] / 2, 1]),
                    "emitter": {"type": "area", "radiance": _rgb(color, reflectance=False)}}
        elif kind == "point":
            desc = {"type": "point", "position": light.get("position", [0, 0, 0]),
                    "intensity": _rgb(color, reflectance=False)}
        elif kind == "directional":
            direction = tr @ mi.ScalarVector3f(0, 0, 1)
            desc = {"type": "directional", "direction": direction,
                    "irradiance": _rgb(color, reflectance=False)}
        else:
            raise UnsupportedFeature(f"Unsupported light type: {kind}")
        if kind == "directional":
            from .opaque_directional import make_directional_emitter
            obj = make_directional_emitter(desc)
        else:
            obj = mi.load_dict(desc)
        obj.set_id(json.dumps(["light", lid], separators=(",", ":")))
        scene_dict[f"source_light_{i}"] = obj
        native_ids_by_scene_key[f"source_light_{i}"] = json.dumps(["light", lid], separators=(",", ":"))
        audit["lights"][lid] = {"type": kind, "emission_direction": "local +Z", "intensity": power,
                                 "quantity": "RGB radiance" if kind == "area" else "RGB radiant intensity" if kind == "point" else "RGB irradiance"}
    environment = snapshot.get("environment", {"type": "constant", "color": [.1, .1, .1], "strength": 1})
    strength = _number(environment.get("strength", 1), "environment strength", 0)
    if environment.get("type", "constant") == "constant":
        scene_dict["environment"] = {"type": "constant", "radiance": _rgb([v * strength for v in environment.get("color", [.1, .1, .1])], reflectance=False)}
    elif environment.get("type") == "envmap":
        # Native latitude/longitude environments are Y up. Rotate their pole to source Z.
        scene_dict["environment"] = {"type": "envmap", "filename": _asset(project_dir, environment["path"]),
                                     "scale": strength, "to_world": T.rotate([0, 0, 1], float(environment.get("rotation_z", 0))) @ T.rotate([1, 0, 0], 90)}
    else:
        raise UnsupportedFeature(f"Unsupported environment type: {environment.get('type')}")
    scene = mi.load_dict(scene_dict)
    # Mitsuba's dictionary loader names inserted objects after dictionary keys.
    # Restore source identities after scene construction, not before it.
    for shape in scene.shapes():
        if shape.id() in native_ids_by_scene_key:
            shape.set_id(native_ids_by_scene_key[shape.id()])
    # Native directional emitters specialize large path kernels on the scalar
    # scene bounding sphere. Preserve its exact values as runtime JIT inputs so
    # an animated pose does not recompile otherwise identical light transport.
    from .opaque_directional import bind_directional_emitters
    audit["directional_emitters"] = bind_directional_emitters(scene)
    audit["shape_index_mapping"] = [{"index": i + 1, "native_id": shape.id()} for i, shape in enumerate(scene.shapes())]
    audit["shape_index_warning"] = "AOV indices may mix under partial pixel coverage; exact selection uses a native camera ray and source IDs."
    audit["unique_native_bitmap_objects"] = len(texture_cache)
    return scene, audit, settings


def build_scene(snapshot, project_dir):
    """Construct a native Mitsuba scene from source units without rendering."""
    return _build(snapshot, project_dir)[0]


def _profile(camera):
    name = camera.get("profile", "neutral")
    if name not in PROFILE_DEFAULTS:
        raise UnsupportedFeature(f"Unsupported camera profile: {name}")
    p = dict(PROFILE_DEFAULTS[name])
    if name != "neutral":
        for key in p:
            if key in camera:
                p[key] = _number(camera[key], key)
    p.update(name=name, exposure_ev=_number(camera.get("exposure", 0), "exposure"),
             view_transform="fixed ACES fitted RGB curve then sRGB OETF", auto_exposure=False)
    p["lens_crop_scale"] = 1 + 2*max(0, p["distortion"] + abs(p["chromatic_aberration"]))
    p["lens_edge_policy"] = "inscribed lens crop; no stretched edge pixels"
    return p


def _bilinear(image, u, v, channel=None):
    h, w = image.shape[:2]
    x, y = np.clip(u * w - .5, 0, w - 1), np.clip(v * h - .5, 0, h - 1)
    x0, y0 = x.astype(np.int32), y.astype(np.int32)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = x - x0, y - y0
    data = image if channel is None else image[:, :, channel]
    if channel is None:
        fx, fy = fx[..., None], fy[..., None]
    return (data[y0, x0] * (1 - fx) + data[y0, x1] * fx) * (1 - fy) + (data[y1, x0] * (1 - fx) + data[y1, x1] * fx) * fy


def display_transform(linear_rgb, camera, seed=0):
    """Camera display only. Raw linear EXR is never passed through this function."""
    p = _profile(camera)
    x = np.maximum(np.asarray(linear_rgb, dtype=np.float32), 0) * (2.0 ** p["exposure_ev"])
    x = np.clip((x * (2.51 * x + .03)) / (x * (2.43 * x + .59) + .14), 0, 1)
    x = np.where(x <= .0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - .055)
    h, w = x.shape[:2]
    if any(p[k] for k in ("distortion", "chromatic_aberration", "vignette")):
        out = np.empty_like(x)
        ux = ((np.arange(w, dtype=np.float32) + .5) / w * 2 - 1)[None, :]
        for y0 in range(0, h, 128):
            vy = ((np.arange(y0, min(y0 + 128, h), dtype=np.float32) + .5) / h * 2 - 1)[:, None]
            r2 = ux * ux + vy * vy
            for c, ca in enumerate([-p["chromatic_aberration"], 0, p["chromatic_aberration"]]):
                factor = (1 + (p["distortion"] + ca) * r2) / p["lens_crop_scale"]
                out[y0:y0 + len(vy), :, c] = _bilinear(x, (ux * factor + 1) / 2, (vy * factor + 1) / 2, c)
            out[y0:y0 + len(vy)] *= np.clip(1 - p["vignette"] * r2, 0, 1)[..., None]
        x = out
    x = (x - .5) * p["contrast"] + .5
    if p["grain"]:
        rng = np.random.default_rng(int(seed))
        x += rng.normal(0, p["grain"], (h, w, 1)).astype(np.float32)
    return np.uint8(np.rint(np.clip(x, 0, 1) * 255))


def display_rgba(linear_rgb, alpha, camera, seed=0):
    """Straight PNG from native premultiplied radiance and sampled coverage.

    Unpremultiplication precedes exposure/tone mapping. Lens resampling operates
    on premultiplied display RGB and coverage together, including per-channel
    chromatic offsets. No image colour is used to invent a foreground mask.
    """
    alpha=np.asarray(alpha,dtype=np.float32)
    if alpha.shape!=np.shape(linear_rgb)[:2] or not np.isfinite(alpha).all() or alpha.min() < -.00001 or alpha.max() > 1.00001:
        raise RendererError("Native alpha must contain finite coverage between zero and one")
    alpha=np.clip(alpha,0,1)
    straight=np.divide(linear_rgb,alpha[...,None],out=np.zeros_like(linear_rgb),where=alpha[...,None]>0)
    p=_profile(camera);x=np.maximum(straight,0)*(2.0**p['exposure_ev'])
    x=np.clip((x*(2.51*x+.03))/(x*(2.43*x+.59)+.14),0,1)
    x=np.where(x<=.0031308,12.92*x,1.055*np.power(x,1/2.4)-.055)
    h,w=alpha.shape;coverage=alpha
    if any(p[k] for k in ('distortion','chromatic_aberration','vignette')):
        out=np.empty_like(x);coverage=np.zeros_like(alpha);premultiplied=x*alpha[...,None]
        ux=((np.arange(w,dtype=np.float32)+.5)/w*2-1)[None,:]
        for y0 in range(0,h,128):
            vy=((np.arange(y0,min(y0+128,h),dtype=np.float32)+.5)/h*2-1)[:,None];r2=ux*ux+vy*vy
            for channel,ca in enumerate([-p['chromatic_aberration'],0,p['chromatic_aberration']]):
                factor=(1+(p['distortion']+ca)*r2)/p['lens_crop_scale'];u=(ux*factor+1)/2;v=(vy*factor+1)/2
                out[y0:y0+len(vy),:,channel]=_bilinear(premultiplied,u,v,channel)
                coverage[y0:y0+len(vy)]=np.maximum(coverage[y0:y0+len(vy)],_bilinear(alpha[...,None],u,v,0))
            out[y0:y0+len(vy)]*=np.clip(1-p['vignette']*r2,0,1)[...,None]
        x=np.divide(out,coverage[...,None],out=np.zeros_like(out),where=coverage[...,None]>0)
    x=(x-.5)*p['contrast']+.5
    if p['grain']:x+=np.random.default_rng(int(seed)).normal(0,p['grain'],(h,w,1)).astype(np.float32)
    x=np.where(coverage[...,None]>0,x,0)
    return np.concatenate([np.uint8(np.rint(np.clip(x,0,1)*255)),np.uint8(np.rint(coverage*255))[...,None]],axis=2)


def denoise_linear(linear_rgb, albedo=None, normal=None):
    """Run native OIDN RT on CPU. Return a separate array and method metadata."""
    try:
        import pyoidn
        from importlib.metadata import version
    except ImportError as exc:
        raise UnsupportedFeature("CPU denoising requires pyoidn==2.5.1.0") from exc
    color = np.ascontiguousarray(linear_rgb, dtype=np.float32)
    output = np.empty_like(color)
    start = time.perf_counter()
    def check(device):
        error = device.get_error()
        if error is not None:
            raise RendererError(f"Open Image Denoise: {error}")
    with pyoidn.Device(pyoidn.OIDN_DEVICE_TYPE_CPU) as device:
        check(device)
        device.set_int("numThreads", max(1, min(8, os.cpu_count() or 1)))
        device.commit()
        check(device)
        filt = pyoidn.Filter(device, pyoidn.OIDN_FILTER_TYPE_RT)
        try:
            check(device)
            filt.set_image(pyoidn.OIDN_IMAGE_COLOR, color, pyoidn.OIDN_FORMAT_FLOAT3)
            # Keep these contiguous arrays alive through execute().
            auxiliary = []
            if albedo is not None:
                auxiliary.append(np.ascontiguousarray(np.clip(albedo, 0, 1), dtype=np.float32))
                filt.set_image(pyoidn.OIDN_IMAGE_ALBEDO, auxiliary[-1], pyoidn.OIDN_FORMAT_FLOAT3)
            if normal is not None:
                auxiliary.append(np.ascontiguousarray(np.clip(normal, -1, 1), dtype=np.float32))
                filt.set_image(pyoidn.OIDN_IMAGE_NORMAL, auxiliary[-1], pyoidn.OIDN_FORMAT_FLOAT3)
            filt.set_image(pyoidn.OIDN_IMAGE_OUTPUT, output, pyoidn.OIDN_FORMAT_FLOAT3)
            filt.set_bool("hdr", True)
            filt.set_bool("cleanAux", False)
            filt.set_int("maxMemoryMB", 1024)
            filt.set_quality(pyoidn.OIDN_QUALITY_HIGH)
            filt.commit()
            check(device)
            filt.execute()
            check(device)
        finally:
            filt.release()
    if not np.isfinite(output).all():
        raise RendererError("Open Image Denoise returned non-finite pixels")
    return output, {"algorithm": "Intel Open Image Denoise RT", "binding_version": version("pyoidn"),
                    "device": "CPU", "hdr": True, "quality": "high", "clean_aux": False,
                    "auxiliary": [name for name, value in (("albedo", albedo), ("normal", normal)) if value is not None],
                    "raw_linear_unchanged": True, "seconds_synchronized": time.perf_counter() - start,
                    "nature": "learned denoising postprocess; raw Monte Carlo radiance remains a separate file"}


def pick(snapshot, project_dir, x, y, width, height):
    """Pick a displayed pixel through the same camera and native geometry.

    Depth of field uses the central aperture sample for deterministic editor
    selection. Chromatic profiles select their green-channel geometric ray.
    This query selects the first geometric surface, including an alpha-masked
    triangle; it does not perform stochastic opacity or transmission traversal.
    Only geometry and native camera data are required, so material bitmaps and
    volumes are not decoded into a second full rendering scene.
    """
    mi, _ = _runtime()
    width, height = int(width), int(height)
    if width < 1 or height < 1 or not (0 <= x < width and 0 <= y < height):
        raise RendererError("Pick coordinate is outside the displayed frame")
    selection_source = copy.deepcopy(snapshot)
    selection_source["materials"] = {
        mid: {"id": mid, "type": "diffuse", "base_color": [.5, .5, .5]}
        for mid in snapshot.get("materials", {})
    }
    selection_source["environment"] = {"type": "constant", "color": [0, 0, 0], "strength": 0}
    scene, audit, _ = _build(selection_source, project_dir, {"width": width, "height": height,
                                                   "spp": 1, "tile_size": max(width, height), "aov": False, "denoise": False})
    profile = _profile(snapshot.get("camera", {}))
    u, v = (float(x) + .5) / width, (float(y) + .5) / height
    a, b = 2 * u - 1, 2 * v - 1
    factor = (1 + profile["distortion"] * (a * a + b * b)) / profile["lens_crop_scale"]
    u, v = (a * factor + 1) / 2, (b * factor + 1) / 2
    u, v = min(1, max(0, u)), min(1, max(0, v))
    ray, _ = scene.sensors()[0].sample_ray(0.0, 0.5, mi.Point2f(u, v), mi.Point2f(.5, .5))
    si = scene.ray_intersect(ray)
    hit = bool(si.is_valid()[0])
    result = {"hit": hit, "revision": snapshot.get("revision", 0), "camera": copy.deepcopy(snapshot.get("camera", {})),
              "pixel": [float(x), float(y)], "image_size": [width, height], "ray_uv": [u, v],
              "selection_model": "first native geometric surface on the central-aperture camera ray, green lens channel; no alpha or transmission traversal",
              "material_bitmaps_loaded": False}
    if hit:
        shape = si.shape[0]
        native_id = shape.id()
        identity = audit["shapes"].get(native_id, {})
        result.update(identity, native_id=native_id, primitive_id=int(si.prim_index[0]),
                      position=[float(si.p[i][0]) for i in range(3)], normal=[float(si.n[i][0]) for i in range(3)],
                      uv=[float(si.uv[i][0]) for i in range(2)], distance=float(si.t[0]))
        if not identity and native_id.startswith('["light",'):
            result["light_id"] = json.loads(native_id)[1]
    return result


def _render_cache_key(snapshot, project_dir, settings):
    camera = snapshot.get("camera", {})
    pose_or_display = {"position", "target", "up", "exposure", "profile", "distortion", "chromatic_aberration", "grain", "vignette", "contrast"}
    optics = {k: v for k, v in camera.items() if k not in pose_or_display}
    if camera.get("aperture_radius", 0) and "focus_distance" not in camera:
        optics["focus_distance"] = float(np.linalg.norm(np.asarray(camera.get("target", [0,0,1])) - np.asarray(camera.get("position", [5,-7,3]))))
    content = {k: snapshot.get(k) for k in ("schema_version", "units", "up_axis", "seed", "entities", "materials", "lights", "environment")}
    content.update(project_dir=str(Path(project_dir).resolve()), camera_optics=optics,
                   render_optics={k: settings[k] for k in ("width", "height", "integrator", "max_depth", "backend", "device", "transparent_background")},
                   runtime_device=_RUNTIME_KEY,
                   native_aovs=bool(settings.get("aov", True) or settings.get("denoise")))
    paths = set()
    suffixes = {".ply", ".obj", ".serialized", ".curves", ".hair", ".png", ".jpg", ".jpeg", ".exr", ".hdr", ".tiff", ".tif"}
    def visit(value):
        if isinstance(value, dict):
            for v in value.values(): visit(v)
        elif isinstance(value, (list, tuple)):
            for v in value: visit(v)
        elif isinstance(value, str) and "://" not in value and Path(value).suffix.lower() in suffixes:
            paths.add(value)
    visit(content)
    fingerprints = []
    for value in sorted(paths):
        path = Path(value)
        if not path.is_absolute(): path = Path(project_dir) / path
        try:
            stat = path.stat()
            fingerprints.append([str(path.resolve()), stat.st_size, stat.st_mtime_ns])
        except FileNotFoundError:
            fingerprints.append([str(path), None, None])
    content["asset_fingerprints"] = fingerprints
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _update_opaque_camera(scene, camera):
    mi, dr = _runtime()
    if hasattr(scene.sensors()[0], 'calibration'):
        # Calibrated extrinsics and intrinsics are already part of the scene
        # cache key; standard look-at defaults must not overwrite them.
        return
    pos = _vec(camera.get("position"), name="camera position", default=[5, -7, 3])
    target = _vec(camera.get("target"), name="camera target", default=[0, 0, 1])
    up = _vec(camera.get("up"), name="camera up", default=[0, 0, 1])
    if np.linalg.norm(np.cross(np.subtract(target, pos), up)) < 1e-8:
        raise RendererError("Camera up and viewing direction must not be parallel")
    transform = mi.AffineTransform4f(mi.ScalarTransform4f.look_at(origin=pos, target=target, up=up))
    dr.make_opaque(transform)
    params = mi.traverse(scene.sensors()[0])
    params["to_world"] = transform
    if "x_fov" in params:
        fov = params["x_fov"]
        dr.make_opaque(fov)
        params["x_fov"] = fov
    params.update()


def _render_scene(snapshot, project_dir, settings):
    """Reuse exactly one scene for camera-pose-only sequences.

    Source content, native optics, resolution and asset file fingerprints are
    part of the key. Geometry, materials, lights or other relevant changes
    invalidate the cache. No old output image is reused.
    """
    mi, dr = _runtime()
    key = _render_cache_key(snapshot, project_dir, settings)
    hit = _RENDER_CACHE.get("key") == key
    if not hit:
        _RENDER_CACHE.clear()
        gc.collect()
        dr.flush_malloc_cache()
        scene, audit, actual_settings = _build(snapshot, project_dir, settings)
        _RENDER_CACHE.update(key=key, scene=scene, audit=copy.deepcopy(audit),
                             integrator=actual_settings["integrator"], tile_sensors={})
    scene = _RENDER_CACHE["scene"]
    _update_opaque_camera(scene, snapshot.get("camera", {}))
    audit = copy.deepcopy(_RENDER_CACHE["audit"])
    actual_settings = dict(settings)
    if actual_settings["integrator"] != _RENDER_CACHE["integrator"]:
        actual_settings["requested_integrator"] = actual_settings["integrator"]
    actual_settings["integrator"] = _RENDER_CACHE["integrator"]
    audit["scene_cache"] = {"hit": hit, "content_sha256": key, "camera_pose_updated": True,
                            "key_excludes": "camera pose, display controls, source revision, sampling count and random seed",
                            "asset_validation": "resolved path, byte size and modification timestamp"}
    return scene, audit, actual_settings


def _serialized_native_render(function):
    @functools.wraps(function)
    def call(*args, **kwargs):
        with _RENDER_LOCK:
            token = _RENDER_THREAD_CONFIGURATION.set(None)
            try:
                return function(*args, **kwargs)
            finally:
                _RENDER_THREAD_CONFIGURATION.reset(token)
    return call


def _native_batch_spp(remaining, cap, cpu_packet_width=None):
    """Keep each LLVM pixel's samples inside packet-aligned native work items."""
    count = min(remaining, cap)
    if cpu_packet_width is None:
        return count
    count = min(count, cpu_packet_width)
    return 1 << (int(count).bit_length() - 1)


@_serialized_native_render
def render_snapshot(snapshot, project_dir, output_dir, settings=None, cancel_path=None):
    """Render a source snapshot on the requested native CPU or GPU device.

    The returned metadata records source revision, exact sampling, timings,
    camera mapping and supported material mappings. It is also frame.json.
    """
    if cancel_path and Path(cancel_path).exists():
        folder = Path(output_dir).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        result = {"status": "cancelled", "revision": snapshot.get("revision", 0),
                  "message": "Cancelled before native scene construction", "native_scene_constructed": False,
                  "paths": {"metadata": str(folder / "frame.json")},
                  "timing": {"build_seconds": 0, "render_seconds_synchronized": 0, "total_seconds": 0}}
        _json_write(folder / "frame.json", result)
        return result
    s = _settings(snapshot, settings)
    _RENDER_THREAD_CONFIGURATION.set(_thread_configuration(snapshot, settings))
    from .devices import select_backend
    selection = select_backend(s, source=snapshot)
    if selection["backend"] == "luxcore":
        from .luxcore_backend import render_snapshot as render_luxcore
        return render_luxcore(snapshot, project_dir, output_dir, s,
                              cancel_path=cancel_path, progress=_PROGRESS)
    mi, dr = _runtime(selection)
    from .runtime_paths import native_core_identity
    core_identity = native_core_identity()
    from PIL import Image
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    project_dir = Path(project_dir).resolve()
    start = time.perf_counter()
    source = copy.deepcopy(snapshot)
    _json_write(output_dir / "snapshot.json", source)
    snapshot_hash = hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    camera = source.get("camera", {})
    profile = _profile(camera)
    scene, audit, s = _render_scene(source, project_dir, s)
    actual_threads = int(dr.thread_count())
    cpu_packet = None
    if selection['variant'].startswith('llvm'):
        from .native_exr import llvm_packet_width
        cpu_packet = llvm_packet_width(mi, dr)
    thread_configuration = dict(_RENDER_THREAD_CONFIGURATION.get(), observed=actual_threads,
                                native_api='drjit.thread_count')
    thread_configuration['request_honored'] = (thread_configuration['requested'] is None
                                               or actual_threads == thread_configuration['requested'])
    build_seconds = time.perf_counter() - start
    channels = len(AOV_CHANNELS) if s.get("aov", True) or s.get("denoise") else 3
    image = np.zeros((s["height"], s["width"], channels), dtype=np.float32)
    alpha = np.zeros((s["height"], s["width"]), dtype=np.float32) if s['transparent_background'] else None
    total_work = s["height"] * s["width"] * s["spp"]
    completed = 0
    render_seconds = 0.0
    batch_counter = 0
    base_camera = scene.sensors()[0]
    tile_sensors = _RENDER_CACHE["tile_sensors"]
    tile_size = s["tile_size"]
    paths = {"snapshot": str(output_dir / "snapshot.json"), "metadata": str(output_dir / "frame.json"),
             "preview": str(output_dir / "preview.png"), "progress": str(output_dir / "progress.json")}
    result = {"status": "running", "revision": source.get("revision", 0), "source_id": source.get("id"),
              "snapshot_sha256": snapshot_hash, "camera": copy.deepcopy(camera), "display_profile": profile,
              "dimensions": [s["width"], s["height"]], "width": s["width"], "height": s["height"],
              "settings": s, "paths": paths, "renderer": {"name": "Mitsuba", "version": mi.__version__,
              "drjit_version": dr.__version__, "implementation_sha256": _IMPLEMENTATION_SHA256,
              "native_core_identity": core_identity,
              "exr_threadpool_backend": copy.deepcopy(_EXR_THREADPOOL_BACKEND),
              "variant": mi.variant(), "device": selection["label"],
              "backend": "mitsuba", "device_type": selection["device_type"],
              "device_selection": selection,
              "native_curve_backend": audit.get("native_curve_backend"),
              "native_null_surface_backend": audit.get("native_null_surface_backend"),
              "platform": platform.platform(), "thread_count": actual_threads,
              "thread_configuration": thread_configuration},
              "scene_audit": audit, "color": {"raw_exr": "linear RGB scene radiance, no exposure or lens effects",
              "png": "fixed camera exposure + ACES fitted + sRGB + selected display profile"},
              "motion_blur": {"applied": False, "shutter_seconds_requested": camera.get("shutter", 0),
                              "method": "instantaneous source snapshot; timeline motion blur requires external temporal supersampling"},
              "memory": {"released_before_postprocess": False,
                         "release_native_before_postprocess_policy": s["release_native_before_postprocess"],
                         "automatic_release_pixel_threshold": 8000000},
              "sampling": {"requested_spp": s["spp"], "max_wavefront_samples_per_batch": 1048576,
              "tile_size": tile_size, "complete_pixel_samples": 0,
              "cpu_packet": cpu_packet,
              "batch_policy": "power_of_two_within_cpu_packet" if cpu_packet else "native_wavefront_cap",
              "batch_seed_sequence": "seed + global_batch_index * 104729, modulo 4294967296",
              "batch_spp_histogram": {},
              "tile_mapping": "opaque tile coordinates delegated to the unchanged native full-frame camera; no upscaling"}, "timing": {"build_seconds": build_seconds}}
    def progress(event):
        event.update(revision=result["revision"], elapsed_seconds=time.perf_counter() - start)
        event["peak_rss_bytes"] = _peak_rss_bytes()
        _json_write(output_dir / "progress.json", event)
        if _PROGRESS:
            _PROGRESS(event)
    def cancelled():
        if cancel_path and Path(cancel_path).exists():
            raise RenderCancelled("Render cancelled at a native batch boundary")
    def display(pixels):
        return display_rgba(pixels,alpha,camera,s['seed']) if alpha is not None else display_transform(pixels,camera,s['seed'])
    progress({"event": "render_started", "fraction": 0, "width": s["width"], "height": s["height"]})
    try:
        for y in range(0, s["height"], tile_size):
            for x in range(0, s["width"], tile_size):
                cancelled()
                w, h = min(tile_size, s["width"] - x), min(tile_size, s["height"] - y)
                if (w, h) not in tile_sensors:
                    tile_sensors[w, h] = _make_tile_sensor(base_camera, s["width"], s["height"], w, h,alpha is not None)
                tile_sensor = tile_sensors[w, h]
                tile_sensor.set_offset(x, y)
                cap = max(1, min(s["batch_spp"], 1048576 // (w * h)))
                tile = np.zeros((h, w, channels), dtype=np.float32)
                tile_alpha = np.zeros((h,w),dtype=np.float32) if alpha is not None else None
                done = 0
                while done < s["spp"]:
                    cancelled()
                    spp = _native_batch_spp(s["spp"] - done, cap,
                                            cpu_packet['width'] if cpu_packet else None)
                    batch_seed = (int(s["seed"]) + batch_counter * 104729) & 0xFFFFFFFF
                    t0 = time.perf_counter()
                    rendered = mi.render(scene, sensor=tile_sensor, spp=spp, seed=batch_seed)
                    data = np.array(rendered, dtype=np.float32, copy=True)
                    # The owning NumPy copy synchronizes CPU/GPU execution before timing.
                    render_seconds += time.perf_counter() - t0
                    native_channels=channels+int(alpha is not None)
                    if data.shape != (h, w, native_channels):
                        raise RendererError(f"Unexpected native film layout {data.shape}; expected {(h,w,native_channels)}")
                    if alpha is not None:
                        native_alpha=data[:,:,3]
                        if not np.isfinite(native_alpha).all() or native_alpha.min()<-.00001 or native_alpha.max()>1.00001:
                            raise RendererError('Native RGBA film returned invalid alpha coverage')
                        tile_alpha+=native_alpha*spp
                        # Keep public AOV offsets identical to the established RGB film.
                        data=np.concatenate([data[:,:,:3],data[:,:,4:]],axis=2)
                    if channels > 3:
                        # A primary ray which misses every shape may have
                        # +infinity distance. Encode only that known absence
                        # as zero, with an explicit AOV convention. Never alter
                        # invalid radiance or a non-background invalid value.
                        absent_depth = np.isposinf(data[:, :, 3]) & (data[:, :, 7] == 0)
                        if absent_depth.any():
                            data[:, :, 3][absent_depth] = 0
                            result.setdefault("aov_background_depth_conversions", 0)
                            result["aov_background_depth_conversions"] += int(absent_depth.sum())
                    if not np.isfinite(data).all():
                        filename = output_dir / f"failed-tile-{x}-{y}-batch-{batch_counter}.npy"
                        np.save(filename, data)
                        diagnostic = {"tile": [x, y, w, h], "batch": batch_counter, "seed": batch_seed,
                                      "spp": spp, "array": str(filename), "channels": {}}
                        for ci, name in enumerate(AOV_CHANNELS if channels > 3 else ["radiance.R", "radiance.G", "radiance.B"]):
                            plane = data[:, :, ci]
                            count = int(np.count_nonzero(~np.isfinite(plane)))
                            if count:
                                diagnostic["channels"][name] = {"nonfinite": count, "nan": int(np.isnan(plane).sum()),
                                                               "positive_infinity": int(np.isposinf(plane).sum()),
                                                               "negative_infinity": int(np.isneginf(plane).sum())}
                        _json_write(output_dir / "nonfinite-diagnostic.json", diagnostic)
                        raise RendererError("Native render produced invalid values: " + json.dumps(diagnostic["channels"]) + "; preserved failed tile at " + str(filename))
                    tile += data * spp
                    done += spp
                    completed += w * h * spp
                    batch_counter += 1
                    histogram = result['sampling']['batch_spp_histogram']
                    histogram[str(spp)] = histogram.get(str(spp), 0) + 1
                    image[y:y+h, x:x+w] = tile / done
                    if alpha is not None:alpha[y:y+h,x:x+w]=tile_alpha/done
                    progress({"event": "render_progress", "fraction": completed / total_work,
                              "tile": [x, y, w, h], "tile_spp": done, "target_spp": s["spp"],
                              "render_seconds": render_seconds, "batches": batch_counter})
                # Complete tiles are a truthful, partially populated preview.
                if s["width"] <= 1280:
                    _png_write(paths["preview"], display(image[:, :, :3]))
        cancelled()
        release_policy = s["release_native_before_postprocess"]
        release_native = (s["width"] * s["height"] >= 8000000 if release_policy == "auto"
                          else release_policy)
        if release_native:
            # Every native sample is already synchronized and copied into the
            # owning NumPy array. Free the scene and full-resolution texture
            # buffers before allocating EXR/display/OIDN working memory. Small
            # interactive/video frames keep their camera-reuse fast path.
            progress({"event": "native_scene_release_started", "fraction": 1})
            before = _resident_rss_bytes()
            dr.sync_thread()
            _RENDER_CACHE.clear()
            scene = base_camera = tile_sensor = rendered = None
            tile_sensors.clear()
            tile_sensors = None
            gc.collect()
            dr.flush_malloc_cache()
            result["memory"].update(released_before_postprocess=True,
                                    resident_rss_before_release_bytes=before,
                                    resident_rss_after_release_bytes=_resident_rss_bytes(),
                                    release_preserves="owning NumPy radiance and AOV samples; no resampling or pixel changes")
        raw = np.ascontiguousarray(image[:, :, :3])
        paths["linear_exr"] = str(output_dir / "linear.exr")
        paths["png"] = str(output_dir / "frame.png")
        mi.Bitmap(raw).write(paths["linear_exr"])
        if alpha is not None:
            paths['alpha_exr']=str(output_dir/'alpha.exr');mi.Bitmap(alpha).write(paths['alpha_exr'])
            result['alpha']={'enabled':True,'source':'native Mitsuba RGBA sample coverage','hide_emitters':True,
                'linear_exr':'premultiplied linear RGB radiance with transparent background','alpha_exr':'unwarped native sample coverage, float32',
                'png':'straight RGBA; linear unpremultiplication before camera display transform',
                'display_lens_resampling':'premultiplied RGB and coverage together; maximum per-channel coverage under chromatic offsets',
                'background_inferred_from_rgb':False,'mean_coverage':float(alpha.mean())}
        displayed_linear = raw
        if s.get("denoise"):
            progress({"event": "denoise_started", "fraction": 1, "device": "CPU"})
            displayed_linear, result["denoise"] = denoise_linear(raw, image[:, :, 9:12], image[:, :, 4:7])
            paths["denoised_exr"] = str(output_dir / "denoised.exr")
            paths["raw_png"] = str(output_dir / "raw.png")
            mi.Bitmap(displayed_linear).write(paths["denoised_exr"])
            _png_write(paths["raw_png"], display(raw))
        png = display(displayed_linear)
        _png_write(paths["png"], png)
        _png_write(paths["preview"], png)
        if s.get("aov", True):
            paths["aov_exr"] = str(output_dir / "aovs.exr")
            mi.Bitmap(image, mi.Bitmap.PixelFormat.MultiChannel, channel_names=AOV_CHANNELS).write(paths["aov_exr"])
            result["aov"] = {"channels": AOV_CHANNELS, "space": "unwarped native camera, source metres",
                             "index_semantics": "sample-averaged native indices; use pick for stable geometric identity",
                             "background_depth_sentinel": 0, "sampled_surface_present": "shape.I > 0"}
        result.update(status="completed", finite=True, mean_linear_rgb=raw.mean(axis=(0, 1)).tolist())
        result["renderer"]["device_selection"]["hardware_render_verified"] = True
    except RenderCancelled as exc:
        result.update(status="cancelled", message=str(exc))
        if completed:
            _png_write(paths["preview"], display(image[:, :, :3]))
    result["sampling"].update(complete_pixel_samples=completed, native_batches=batch_counter)
    result["memory"].update(peak_rss_bytes=_peak_rss_bytes(),
                            scope="this native worker process")
    result["timing"].update(render_seconds_synchronized=render_seconds, total_seconds=time.perf_counter() - start)
    _json_write(output_dir / "frame.json", result)
    progress({"event": "render_finished", "status": result["status"], "fraction": completed / total_work})
    return result

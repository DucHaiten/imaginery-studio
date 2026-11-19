"""R2 reconstruction on native linear samples and source-derived surface guides.

This is a CPU NumPy implementation of the v1.5 R2DENOISE/R2TAA operators.
It does not estimate optical flow, interpolate output frames, or implement R2UPSCALE.
History follows primary surfaces. Reflections, transmission, depth of field and
shutter coverage are guarded approximations, not secondary-path correspondence.
The spatial result is never fed back into history, avoiding repeated spatial blur.

``prev_uv`` uses pixel centres (0.5, 0.5 is the first pixel), and ``prev_depth``
uses the same positive metric as the preceding frame's ``depth``. Colour is
linear premultiplied RGB when an optional alpha guide is supplied, otherwise
opaque linear RGB. All arrays passed by the caller remain unchanged.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

import numpy as np


VERSION = "imaginery-r2-numpy-1"
IMPLEMENTATION_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_DEFAULTS = {
    "history_limit": 32, "max_history_weight": 0.9,
    "depth_relative": 0.003, "depth_absolute": 0.001,
    "normal_agreement": 0.9, "history_min_coverage": 0.5,
    "clamp_sigma": 1.5, "reactivity_sigma": 2.5,
    "reactivity_relative": 0.04, "reactivity_absolute": 0.002,
    "spatial_iterations": 4, "spatial_strength": 0.85,
    "spatial_normal_power": 32.0, "spatial_luminance_sigma": 3.0,
    "spatial_albedo_sigma": 0.15, "albedo_floor": 0.04,
    "shutter_fraction": 0.0, "maximum_footprint_guard": 8,
}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _settings(values):
    supplied = dict(values or {})
    unknown = set(supplied) - set(_DEFAULTS)
    if unknown:
        raise ValueError("Unsupported R2 settings: " + ", ".join(sorted(unknown)))
    result = {**_DEFAULTS, **supplied}
    for key, value in result.items():
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError("R2 setting must be a finite number: " + key)
    for key in ("history_limit", "spatial_iterations", "maximum_footprint_guard"):
        if int(result[key]) != result[key]:
            raise ValueError("R2 setting must be an integer: " + key)
        result[key] = int(result[key])
    if not 1 <= result["history_limit"] <= 32:
        raise ValueError("R2 history_limit must be in [1, 32]")
    if not 0 <= result["spatial_iterations"] <= 4:
        raise ValueError("R2 spatial_iterations must be in [0, 4]")
    if not 1 <= result["maximum_footprint_guard"] <= 32:
        raise ValueError("R2 maximum_footprint_guard must be in [1, 32]")
    for key in ("max_history_weight", "spatial_strength"):
        if not 0 <= result[key] <= (0.9 if key == "max_history_weight" else 1):
            raise ValueError("Invalid R2 setting: " + key)
    for key in ("normal_agreement", "history_min_coverage"):
        if not 0 < result[key] <= 1:
            raise ValueError("Invalid R2 setting: " + key)
    for key in ("depth_relative", "depth_absolute", "clamp_sigma", "reactivity_sigma",
                "reactivity_relative", "reactivity_absolute", "spatial_normal_power",
                "spatial_luminance_sigma", "spatial_albedo_sigma", "albedo_floor"):
        if result[key] <= 0:
            raise ValueError("R2 setting must be positive: " + key)
    if result["shutter_fraction"] < 0:
        raise ValueError("R2 shutter_fraction must be nonnegative")
    return result


def _overlap(height, width, dy, dx):
    """Matched slices with no wraparound or duplicated border taps."""
    if abs(dy) >= height or abs(dx) >= width:
        return None
    y0, y1 = max(0, -dy), min(height, height - dy)
    x0, x1 = max(0, -dx), min(width, width - dx)
    return (slice(y0, y1), slice(x0, x1)), (slice(y0 + dy, y1 + dy), slice(x0 + dx, x1 + dx))


def _array(guides, key, shape, *, default=None, dtype=np.float32):
    if key not in guides:
        if default is None:
            raise ValueError("R2 missing guide: " + key)
        return np.full(shape, default, dtype=dtype)
    array = np.asarray(guides[key])
    if array.shape != shape:
        raise ValueError(f"R2 guide {key} has shape {array.shape}; expected {shape}")
    if dtype == np.int64 and (array.dtype.kind not in "iu" or
                              array.dtype.kind == "u" and array.max(initial=0) > np.iinfo(np.int64).max):
        raise ValueError("R2 IDs must be exact integers fitting int64: " + key)
    if not np.isfinite(array).all():
        raise ValueError("R2 guide contains non-finite values: " + key)
    return np.asarray(array, dtype=dtype)


def _prepare_guides(guides, shape):
    h, w = shape
    vector = (h, w, 3)
    result = {key: _array(guides, key, vector) for key in ("world_position", "normal", "albedo")}
    result["depth"] = _array(guides, "depth", shape)
    result["object_id"] = _array(guides, "object_id", shape, dtype=np.int64)
    result["material_id"] = (_array(guides, "material_id", shape, dtype=np.int64)
                             if "material_id" in guides else result["object_id"])
    for key, default in (("alpha", 1), ("roughness", 1), ("reflectivity", 0), ("surface_opacity", 1),
                         ("coc_radius", 0), ("motion_length", 0), ("reprojection_confidence", 1)):
        result[key] = _array(guides, key, shape, default=default)
    for key in ("alpha", "roughness", "reflectivity", "surface_opacity", "reprojection_confidence"):
        if np.any((result[key] < 0) | (result[key] > 1)):
            raise ValueError("R2 guide must be in [0,1]: " + key)
    if np.any(result["coc_radius"] < 0) or np.any(result["motion_length"] < 0):
        raise ValueError("R2 footprint and motion length must be nonnegative")
    norm = np.linalg.norm(result["normal"], axis=2)
    valid = ((result["object_id"] > 0) & (result["depth"] > 0) & (norm > 0.5))
    if "geometry_valid" in guides:
        valid &= _array(guides, "geometry_valid", shape, dtype=bool)
    result["geometry_valid"] = valid
    result["normal"] = result["normal"] / np.maximum(norm[..., None], 1e-8)
    if "prev_uv" in guides:
        result["prev_uv"] = _array(guides, "prev_uv", (h, w, 2))
        result["prev_depth"] = _array(guides, "prev_depth", shape)
        result["motion_valid"] = _array(guides, "motion_valid", shape, dtype=bool)
    else:
        result["motion_valid"] = np.zeros(shape, dtype=bool)
    previous_normal = _array(guides, "prev_normal", vector) if "prev_normal" in guides else result["normal"]
    result["prev_normal"] = previous_normal / np.maximum(np.linalg.norm(previous_normal, axis=2)[..., None], 1e-8)
    result["albedo"] = np.clip(result["albedo"], 0, 1)
    result["spatial_albedo"] = (np.clip(_array(guides, "spatial_albedo", vector), 0, 1)
                                if "spatial_albedo" in guides else result["albedo"])
    result["spatial_normal"] = _array(guides, "spatial_normal", vector) if "spatial_normal" in guides else None
    result["shading_normal"] = _array(guides, "shading_normal", vector) if "shading_normal" in guides else result["normal"]
    return result


def _neighborhood(rgba, illumination, g, settings):
    """Current 3x3 same-surface ranges/moments, including the centre exactly once."""
    h, w = rgba.shape[:2]
    low, high = rgba.copy(), rgba.copy()
    total, squares = rgba.copy(), rgba * rgba
    lum = illumination @ _LUMA
    lum_sum, lum_square = lum.copy(), lum * lum
    count = np.ones((h, w), dtype=np.float32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == dy == 0:
                continue
            pair = _overlap(h, w, dy, dx)
            if pair is None:
                continue
            a, b = pair
            valid = (g["geometry_valid"][a] & g["geometry_valid"][b]
                     & (g["object_id"][a] == g["object_id"][b])
                     & (g["material_id"][a] == g["material_id"][b])
                     & (np.sum(g["normal"][a] * g["normal"][b], axis=2) >= settings["normal_agreement"]))
            delta = g["world_position"][b] - g["world_position"][a]
            plane_distance = np.sum(delta * g["normal"][a], axis=2)
            tangent_distance = np.linalg.norm(delta - plane_distance[..., None] * g["normal"][a], axis=2)
            valid &= np.abs(plane_distance) <= (settings["depth_absolute"]
                + settings["depth_relative"] * g["depth"][a] + 2 * tangent_distance)
            weight = valid.astype(np.float32)
            low[a] = np.where(valid[..., None], np.minimum(low[a], rgba[b]), low[a])
            high[a] = np.where(valid[..., None], np.maximum(high[a], rgba[b]), high[a])
            total[a] += rgba[b] * weight[..., None]
            squares[a] += rgba[b] * rgba[b] * weight[..., None]
            lum_sum[a] += lum[b] * weight
            lum_square[a] += lum[b] * lum[b] * weight
            count[a] += weight
    mean = total / count[..., None]
    deviation = np.sqrt(np.maximum(squares / count[..., None] - mean * mean, 0))
    lower = np.maximum(low, mean - settings["clamp_sigma"] * deviation)
    upper = np.minimum(high, mean + settings["clamp_sigma"] * deviation)
    lower[..., 3] = np.maximum(lower[..., 3], 0)
    upper[..., 3] = np.minimum(upper[..., 3], 1)
    lum_mean = lum_sum / count
    variance = np.maximum(lum_square / count - lum_mean * lum_mean, 0)
    return lower, upper, mean, deviation, lum_mean, variance


def _footprint_guards(g, settings):
    """Silhouette distance and beauty/central-ray mismatch guard DOF/shutter reuse."""
    h, w = g["depth"].shape
    edges = np.zeros((h, w), dtype=bool)
    pixel_size = np.zeros((h, w), dtype=np.float32)
    for dy, dx in ((0, 1), (1, 0)):
        pair = _overlap(h, w, dy, dx)
        if pair is None:
            continue
        a, b = pair
        same = (g["geometry_valid"][a] & g["geometry_valid"][b]
                & (g["object_id"][a] == g["object_id"][b])
                & (g["material_id"][a] == g["material_id"][b]))
        delta = g["world_position"][b] - g["world_position"][a]
        plane_distance = np.sum(delta * g["normal"][a], axis=2)
        distance = np.linalg.norm(delta - plane_distance[..., None] * g["normal"][a], axis=2)
        pixel_size[a] = np.maximum(pixel_size[a], np.where(same, distance, 0))
        pixel_size[b] = np.maximum(pixel_size[b], np.where(same, distance, 0))
        discontinuity = (~same | (np.sum(g["normal"][a] * g["normal"][b], axis=2) < settings["normal_agreement"]))
        discontinuity |= np.abs(plane_distance) > (settings["depth_absolute"]
            + settings["depth_relative"] * g["depth"][a] + 2 * distance)
        edges[a] |= discontinuity
        edges[b] |= discontinuity
    footprint = g["coc_radius"] + 0.5 * settings["shutter_fraction"] * g["motion_length"]
    required = np.ceil(footprint + 1).astype(np.int32)
    maximum = settings["maximum_footprint_guard"]
    distance_to_edge = np.full((h, w), maximum + 1, dtype=np.int16)
    distance_to_edge[edges] = 0
    reached = edges.copy()
    for radius in range(1, min(maximum, int(required.max(initial=1))) + 1):
        expanded = reached.copy()
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            pair = _overlap(h, w, dy, dx)
            if pair:
                a, b = pair
                expanded[a] |= reached[b]
        distance_to_edge[expanded & ~reached] = radius
        reached = expanded
    guarded = distance_to_edge <= required
    temporal = np.ones((h, w), dtype=np.float32)
    # A sharp silhouette retains at most a small, accurately reprojected history;
    # a footprint crossing surfaces has no single trustworthy primary hit.
    temporal[guarded] = np.clip(0.25 - footprint[guarded] * 0.5, 0, 0.25)
    temporal[required > maximum] = 0
    albedo_error = np.max(np.abs(g["spatial_albedo"] - g["albedo"]), axis=2)
    mismatch = np.clip((albedo_error - 0.025) / 0.15, 0, 1)
    if g["spatial_normal"] is not None:
        agreement = np.sum(g["spatial_normal"] * g["shading_normal"], axis=2)
        mismatch = np.maximum(mismatch, np.clip((0.95 - agreement) / 0.25, 0, 1))
    temporal *= (1 - mismatch) * g["surface_opacity"]
    spatial = np.ones((h, w), dtype=np.float32)
    spatial[guarded] *= 1 - np.clip(footprint[guarded], 0, 1)
    spatial *= (1 - mismatch) * g["surface_opacity"]
    return temporal, spatial, np.maximum(pixel_size, settings["depth_absolute"]), guarded, mismatch


def _reproject(previous, g, settings):
    h, w = g["depth"].shape
    result = {key: np.zeros((h, w) + previous[key].shape[2:], dtype=np.float32)
              for key in ("color", "alpha", "moments", "length", "weight_square_sum")}
    coverage = np.zeros((h, w), dtype=np.float32)
    counts = {key: 0 for key in ("outside_taps", "identity_rejected_taps", "depth_rejected_taps", "normal_rejected_taps")}
    if "prev_uv" not in g:
        return result, coverage, counts
    coordinates = g["prev_uv"] - np.float32(0.5)
    # Invalid projected positions may be finite but far beyond integer range.
    coordinates = np.clip(coordinates, -2, np.array([w + 1, h + 1], dtype=np.float32))
    base = np.floor(coordinates).astype(np.int32)
    fraction = coordinates - base
    eligible = g["geometry_valid"] & g["motion_valid"] & (g["prev_depth"] > 0)
    for dy in (0, 1):
        for dx in (0, 1):
            x, y = base[..., 0] + dx, base[..., 1] + dy
            inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
            x = np.clip(x, 0, w - 1); y = np.clip(y, 0, h - 1)
            weight = ((fraction[..., 0] if dx else 1 - fraction[..., 0])
                      * (fraction[..., 1] if dy else 1 - fraction[..., 1])).astype(np.float32)
            active = eligible & (weight > 1e-6)
            identity = (previous["geometry_valid"][y, x]
                        & (previous["object_id"][y, x] == g["object_id"])
                        & (previous["material_id"][y, x] == g["material_id"]))
            tolerance = settings["depth_absolute"] + settings["depth_relative"] * g["prev_depth"]
            depth_ok = np.abs(previous["depth"][y, x] - g["prev_depth"]) <= tolerance
            normal_ok = np.sum(previous["normal"][y, x] * g["prev_normal"], axis=2) >= settings["normal_agreement"]
            counts["outside_taps"] += int(np.count_nonzero(active & ~inside))
            counts["identity_rejected_taps"] += int(np.count_nonzero(active & inside & ~identity))
            counts["depth_rejected_taps"] += int(np.count_nonzero(active & inside & identity & ~depth_ok))
            counts["normal_rejected_taps"] += int(np.count_nonzero(active & inside & identity & depth_ok & ~normal_ok))
            weight *= active & inside & identity & depth_ok & normal_ok
            coverage += weight
            for key in result:
                result[key] += previous[key][y, x] * (weight[..., None] if result[key].ndim == 3 else weight)
    denominator = np.maximum(coverage, 1e-8)
    for key in result:
        result[key] /= denominator[..., None] if result[key].ndim == 3 else denominator
    return result, coverage, counts


def _atrous(rgba, variance, factor, g, pixel_size, strength, settings):
    iterations = settings["spatial_iterations"]
    if not iterations or settings["spatial_strength"] == 0:
        return rgba.copy(), {"passes": 0, "strides": [], "active_pixels": 0}
    current = rgba.copy()
    current[..., :3] /= factor
    original = current.copy()
    current_variance = variance.copy()
    h, w = rgba.shape[:2]
    kernel = (1, 4, 6, 4, 1)
    from .r2_filter import availability, filter_atrous
    native = filter_atrous(current, current_variance, g, pixel_size, settings)
    if native is None:
        accelerator = {"name": "NumPy", "native_availability": availability()}
    else:
        current, accelerator = native
    for iteration in range(iterations if native is None else 0):
        step = 1 << iteration
        total = np.zeros_like(current)
        weights = np.zeros((h, w), dtype=np.float32)
        variance_sum = np.zeros((h, w), dtype=np.float32)
        lum = current[..., :3] @ _LUMA
        for ky, dy in enumerate(range(-2, 3)):
            for kx, dx in enumerate(range(-2, 3)):
                pair = _overlap(h, w, dy * step, dx * step)
                if pair is None:
                    continue
                a, b = pair
                if dx == dy == 0:
                    weight = np.full(weights[a].shape, kernel[ky] * kernel[kx] / 256, dtype=np.float32)
                else:
                    same = (g["geometry_valid"][a] & g["geometry_valid"][b]
                            & (g["object_id"][a] == g["object_id"][b])
                            & (g["material_id"][a] == g["material_id"][b]))
                    normal_dot = np.maximum(np.sum(g["normal"][a] * g["normal"][b], axis=2), 0)
                    plane = np.abs(np.sum((g["world_position"][b] - g["world_position"][a]) * g["normal"][a], axis=2))
                    plane_sigma = np.maximum(pixel_size[a] * step * 0.5, settings["depth_absolute"])
                    color_sigma = settings["spatial_luminance_sigma"] * np.sqrt(np.maximum(current_variance[a] + current_variance[b], 0)) + 1e-4
                    color_distance = np.abs(lum[b] - lum[a]) / color_sigma
                    albedo_distance = np.linalg.norm(g["spatial_albedo"][b] - g["spatial_albedo"][a], axis=2) / settings["spatial_albedo_sigma"]
                    weight = ((kernel[ky] * kernel[kx] / 256) * same
                              * np.power(normal_dot, settings["spatial_normal_power"])
                              * np.exp(-plane / plane_sigma - color_distance - albedo_distance)).astype(np.float32)
                total[a] += current[b] * weight[..., None]
                weights[a] += weight
                variance_sum[a] += current_variance[b] * weight * weight
        current = total / np.maximum(weights[..., None], 1e-12)
        current_variance = variance_sum / np.maximum(weights * weights, 1e-12)
    amount = settings["spatial_strength"] * strength * g["geometry_valid"]
    # Glossy detail receives less spatial smoothing when no lobe decomposition
    # exists. This is explicitly approximate combined-radiance reconstruction.
    amount *= 1 - 0.75 * g["reflectivity"] * (1 - g["roughness"]) ** 2
    current = original + amount[..., None] * (current - original)
    current[..., :3] *= factor
    current[..., 3] = np.clip(current[..., 3], 0, 1)
    current[..., :3][current[..., 3] <= 1e-8] = 0
    return current, {"passes": iterations, "strides": [1 << i for i in range(iterations)],
                     "accelerator": accelerator,
                     "active_pixels": int(np.count_nonzero(amount)), "mean_strength": float(amount.mean()),
                     "kernel": "5x5 outer [1,4,6,4,1]/16; normalized nonnegative guided weights",
                     "albedo_demodulated": True, "history_feedback": "pre-spatial temporal radiance only"}


class TemporalReconstructor:
    """One previous-frame state; create one instance per export sequence."""

    def __init__(self, settings=None):
        self.settings = _settings(settings)
        self.settings_sha256 = hashlib.sha256(_json(self.settings).encode()).hexdigest()
        self._state = None
        self._history_key = None
        self._frame_index = None
        self._reset_reason = "first_frame"
        self._output_alpha = None

    @property
    def output_alpha(self):
        """Coverage paired with the last returned premultiplied RGB, as a copy."""
        return None if self._output_alpha is None else self._output_alpha.copy()

    def reset(self, reason="explicit_reset"):
        self._state = None
        self._history_key = self._frame_index = None
        self._reset_reason = str(reason)
        self._output_alpha = None

    def process(self, color_linear, guides, history_key, frame_index):
        began = time.perf_counter()
        raw = np.asarray(color_linear, dtype=np.float32)
        if raw.ndim != 3 or raw.shape[2] != 3 or min(raw.shape[:2]) < 1 or not np.isfinite(raw).all():
            raise ValueError("R2 color_linear must be a finite HxWx3 array")
        if not isinstance(history_key, str) or not history_key:
            raise ValueError("R2 history_key must identify the complete reusable scene context")
        if isinstance(frame_index, bool) or not isinstance(frame_index, (int, np.integer)) or frame_index < 0:
            raise ValueError("R2 frame_index must be a nonnegative integer")
        frame_index = int(frame_index)
        g = _prepare_guides(guides, raw.shape[:2])
        settings = self.settings
        reset_reason = self._reset_reason
        if self._state is not None:
            if self._state["color"].shape != raw.shape:
                reset_reason = "dimensions_changed"
            elif self._history_key != history_key:
                reset_reason = "scene_context_changed"
            elif frame_index != self._frame_index + 1:
                reset_reason = "nonconsecutive_frame"
            else:
                reset_reason = None
        previous = None if reset_reason else self._state
        color = np.maximum(raw, 0).copy()
        color[g["alpha"] <= 1e-8] = 0
        rgba = np.concatenate((color, g["alpha"][..., None]), axis=2)
        factor = np.maximum(g["spatial_albedo"], settings["albedo_floor"])
        factor = factor * (1 - g["reflectivity"][..., None]) + g["reflectivity"][..., None]
        illumination = color / factor
        lower, upper, mean, deviation, local_luminance, local_variance = _neighborhood(rgba, illumination, g, settings)
        footprint_confidence, spatial_confidence, pixel_size, edge_guard, mismatch = _footprint_guards(g, settings)
        luminance = illumination @ _LUMA
        moments = np.stack((luminance, luminance * luminance), axis=2)
        length = np.ones(raw.shape[:2], dtype=np.float32)
        weight_square_sum = np.ones_like(length)
        weight = np.zeros_like(length)
        coverage = np.zeros_like(length)
        clipped_pixels = reactive_pixels = 0
        tap_counts = {}
        if previous is not None:
            history, coverage, tap_counts = _reproject(previous, g, settings)
            valid = (coverage >= settings["history_min_coverage"]) & g["geometry_valid"] & g["motion_valid"]
            history_rgba = np.concatenate((history["color"], history["alpha"][..., None]), axis=2)
            clipped = np.minimum(np.maximum(history_rgba, lower), upper)
            clipped[..., :3][clipped[..., 3] <= 1e-8] = 0
            clipped_pixels = int(np.count_nonzero(valid & np.any(np.abs(clipped - history_rgba) > 1e-6, axis=2)))
            history_luminance = (history["color"] / factor) @ _LUMA
            difference = np.abs(history_luminance - local_luminance)
            threshold = (settings["reactivity_sigma"] * np.sqrt(local_variance)
                         + settings["reactivity_relative"] * np.maximum(local_luminance, history_luminance)
                         + settings["reactivity_absolute"])
            reactivity = np.clip((difference - threshold) / np.maximum(threshold, 1e-8), 0, 1)
            reactive_pixels = int(np.count_nonzero(valid & (reactivity > 0)))
            age = np.minimum(np.maximum(history["length"], 1), settings["history_limit"] - 1)
            weight = np.minimum(settings["max_history_weight"], age / (age + 1))
            motion = np.clip(g["motion_length"] / 2, 0, 1)
            specular = g["reflectivity"] * (1 - g["roughness"]) ** 2 * motion
            weight *= valid * (1 - reactivity) * footprint_confidence * g["reprojection_confidence"] * (1 - 0.75 * specular)
            rgba = rgba * (1 - weight[..., None]) + clipped * weight[..., None]
            old_variance = np.maximum(history["moments"][..., 1] - history["moments"][..., 0] ** 2, 0)
            clipped_luminance = (clipped[..., :3] / factor) @ _LUMA
            corrected_moments = np.stack((clipped_luminance, old_variance + clipped_luminance * clipped_luminance), axis=2)
            moments = moments * (1 - weight[..., None]) + corrected_moments * weight[..., None]
            weight_square_sum = (1 - weight) ** 2 + weight ** 2 * history["weight_square_sum"]
            length = np.where(weight > 0, np.minimum(history["length"] + 1, settings["history_limit"]), 1).astype(np.float32)
        sample_variance = np.maximum(moments[..., 1] - moments[..., 0] ** 2, 0)
        variance = sample_variance * weight_square_sum / np.maximum(1 - weight_square_sum, 1e-4)
        variance = np.where(length < 4, np.maximum(variance, local_variance * weight_square_sum), variance).astype(np.float32)
        # Commit only after every operation succeeds, retaining the previously
        # completed state if validation or a filter raises before publication.
        pending = {"color": rgba[..., :3].copy(), "alpha": rgba[..., 3].copy(),
                   "moments": moments, "length": length, "weight_square_sum": weight_square_sum,
                   **{key: g[key].copy() for key in ("depth", "normal", "object_id", "material_id", "albedo", "geometry_valid")}}
        output, spatial = _atrous(rgba, variance, factor, g, pixel_size, spatial_confidence, settings)
        if not np.isfinite(output).all():
            raise FloatingPointError("R2 reconstruction produced non-finite output")
        self._state, self._history_key, self._frame_index = pending, history_key, frame_index
        self._reset_reason = None
        self._output_alpha = output[..., 3].copy()
        metadata = {"algorithm": VERSION, "implementation_sha256": IMPLEMENTATION_SHA256,
                    "settings": dict(settings), "settings_sha256": self.settings_sha256,
                    "device": "CPU NumPy", "frame_index": frame_index, "history_key": history_key,
                    "reset_reason": reset_reason, "raw_linear_unchanged": True,
                    "temporal": {"reprojection": "source-derived previous posed surface; pixel centres at +0.5",
                                 "accepted_pixels": int(np.count_nonzero(weight)),
                                 "geometric_correspondence_pixels": int(np.count_nonzero(coverage >= settings["history_min_coverage"])),
                                 "clamped_pixels": clipped_pixels, "reactive_pixels": reactive_pixels,
                                 "footprint_guarded_pixels": int(np.count_nonzero(edge_guard)),
                                 "beauty_guide_mismatch_pixels": int(np.count_nonzero(mismatch > 0)),
                                 "mean_history_weight": float(np.mean(weight, dtype=np.float64)), "maximum_history_weight": float(weight.max()),
                                 "maximum_history_length": float(length.max()),
                                 "mean_effective_samples": float(np.mean(1 / np.maximum(weight_square_sum, 1e-8))),
                                 "tap_rejection": tap_counts},
                    "spatial": spatial,
                    "guides": {"spatial_albedo": "beauty AOV" if "spatial_albedo" in guides else "primary surface",
                               "previous_normal": "previous pose" if "prev_normal" in guides else "current world normal",
                               "alpha": "premultiplied input, paired output_alpha, same temporal/spatial weights" if "alpha" in guides else "opaque"},
                    "scope": "R2DENOISE/R2TAA CPU implementation; no upscale or secondary-ray history; footprint/specular reactive rejection",
                    "seconds_synchronized": time.perf_counter() - began}
        return np.ascontiguousarray(output[..., :3]), metadata

    def save_state(self, path):
        """Atomically save the single completed history without Python pickles."""
        if self._state is None:
            raise ValueError("R2 has no completed history to checkpoint")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        header = {"version": VERSION, "implementation_sha256": IMPLEMENTATION_SHA256,
                  "settings_sha256": self.settings_sha256, "settings": self.settings,
                  "history_key": self._history_key, "frame_index": self._frame_index,
                  "shape": list(self._state["color"].shape), "arrays": sorted(self._state)}
        handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "wb") as stream:
                np.savez(stream, header=np.frombuffer(_json(header).encode("utf-8"), dtype=np.uint8), **self._state)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return self._checkpoint_receipt(path, header)

    def load_state(self, path):
        """Validate then publish a checkpoint; a failed load leaves state intact."""
        path = Path(path)
        with np.load(path, allow_pickle=False) as archive:
            data = archive["header"]
            if data.dtype != np.uint8 or data.ndim != 1 or data.size > 100000:
                raise ValueError("Invalid R2 checkpoint header")
            header = json.loads(data.tobytes().decode("utf-8"))
            if (header.get("version") != VERSION or header.get("implementation_sha256") != IMPLEMENTATION_SHA256
                    or header.get("settings_sha256") != self.settings_sha256 or header.get("settings") != self.settings):
                raise ValueError("R2 checkpoint implementation/settings do not match")
            shape = header.get("shape")
            if not isinstance(shape, list) or len(shape) != 3 or shape[2] != 3 or any(not isinstance(x, int) or x < 1 for x in shape):
                raise ValueError("Invalid R2 checkpoint shape")
            h, w, _ = shape
            expected = {"color": (h, w, 3), "alpha": (h, w), "moments": (h, w, 2), "length": (h, w),
                        "weight_square_sum": (h, w), "depth": (h, w), "normal": (h, w, 3),
                        "object_id": (h, w), "material_id": (h, w), "albedo": (h, w, 3), "geometry_valid": (h, w)}
            if set(header.get("arrays", [])) != set(expected) or set(archive.files) != set(expected) | {"header"}:
                raise ValueError("R2 checkpoint array set does not match")
            state = {}
            for key, dimensions in expected.items():
                array = archive[key]
                dtype = np.dtype(np.int64 if key in ("object_id", "material_id") else bool if key == "geometry_valid" else np.float32)
                if array.shape != dimensions or array.dtype != dtype or not np.isfinite(array).all():
                    raise ValueError("Invalid R2 checkpoint array: " + key)
                state[key] = array.copy()
            if (np.any((state["length"] < 1) | (state["length"] > self.settings["history_limit"]))
                    or np.any((state["weight_square_sum"] <= 0) | (state["weight_square_sum"] > 1.00001))
                    or np.any((state["alpha"] < 0) | (state["alpha"] > 1))):
                raise ValueError("Invalid R2 checkpoint history values")
            index, key = header.get("frame_index"), header.get("history_key")
            if isinstance(index, bool) or not isinstance(index, int) or index < 0 or not isinstance(key, str) or not key:
                raise ValueError("Invalid R2 checkpoint sequence identity")
        receipt = self._checkpoint_receipt(path, header)
        self._state, self._frame_index, self._history_key = state, index, key
        self._reset_reason = None
        self._output_alpha = None
        return receipt

    @staticmethod
    def _checkpoint_receipt(path, header):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest.hexdigest(),
                "version": VERSION, "implementation_sha256": IMPLEMENTATION_SHA256,
                "settings_sha256": header["settings_sha256"], "frame_index": header["frame_index"],
                "history_key": header["history_key"], "shape": header["shape"]}

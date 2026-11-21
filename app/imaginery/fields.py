"""Seeded material field baking in metric surface coordinates.

This is a deterministic authoring field model, not a fluid, erosion or fracture
simulation. All channels derive from the same masks. Source image dimensions and
detail are retained; scalar channels are linear and base colour is saved as sRGB.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile

import numpy as np
from PIL import Image

FIELD_VERSION = 2
FIELD_NAMES = ("wetness", "peel", "wear", "dust", "grain")


def _file_hash(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def field_input_fingerprint(material, project_dir):
    """Resolve texture bytes before *any* field cache lookup, including snapshot caches."""
    project = Path(project_dir).resolve()
    images = {}
    for channel, value in material.get("textures", {}).items():
        if not value:
            continue
        name = value.get("path") if isinstance(value, dict) else value
        if not isinstance(name, str) or not name:
            raise ValueError(f"Field texture {channel} requires a path")
        path = (project / name).resolve()
        if not path.is_file():
            raise ValueError(f"Source texture is missing: {name}")
        images[channel] = {"path": name, "sha256": _file_hash(path)}
    return {"version": FIELD_VERSION, "source_code_hash": _FIELD_SOURCE_HASH, "source_images": images}


def validate_baked_field_material(material, project_dir):
    """Verify the complete generated payload and its material/manifest association.

    The outer snapshot cache uses the same validator as the inner field cache.
    Invalid or older cache entries are rebuilt, never treated as accepted output.
    """
    project = Path(project_dir).resolve()
    name = material.get("field_manifest")
    if not isinstance(name, str) or not name:
        raise ValueError("Baked field material has no manifest")
    manifest_path = (project / name).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("compiled_material_sha256") != _canonical_hash(material):
        raise ValueError("Field material does not match its output manifest")
    if manifest.get("algorithm_version") != FIELD_VERSION or manifest.get("source_code_hash") != _FIELD_SOURCE_HASH:
        raise ValueError("Field cache uses a different implementation")
    for source in manifest.get("source_images", {}).values():
        path = project / source["path"]
        if not path.is_file() or _file_hash(path) != source["sha256"]:
            raise ValueError("Field source texture bytes changed after compilation")
    output = manifest_path.parent
    hashes = manifest.get("artifact_hashes")
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("Field cache has no output integrity witness")
    for relative, expected in hashes.items():
        path = (output / relative).resolve()
        if not path.is_relative_to(output) or not path.is_file() or _file_hash(path) != expected:
            raise ValueError(f"Field output is missing or changed: {relative}")
    expected_outputs = [manifest["height_map"]["path"], manifest["height_map"]["encoded_path"]]
    expected_outputs.extend(item["path"] for item in manifest["channels"].values())
    expected_outputs.extend(manifest.get("masks", {}).values())
    for relative in expected_outputs:
        path = (project / relative).resolve()
        if not path.is_relative_to(output) or path.relative_to(output).as_posix() not in hashes:
            raise ValueError("Field manifest refers to an unverified generated output")
    for value in material.get("textures", {}).values():
        if value and not (project / (value.get("path") if isinstance(value, dict) else value)).is_file():
            raise ValueError("Baked material references a missing texture")
    return manifest


class _FloatImage:
    """Small image interface retaining native linear EXR values and dimensions."""
    def __init__(self, values):
        self.array = np.asarray(values, dtype=np.float32)
        self.height, self.width = self.array.shape[:2]
        self.size = (self.width, self.height)
        self.mode = "F" if self.array.ndim == 2 else "F_RGB"
        self.is_linear = True

    def resize(self, size, resample=Image.Resampling.BILINEAR):
        if self.array.ndim == 2:
            values = np.asarray(Image.fromarray(self.array).resize(size, resample))
        else:
            values = np.stack([np.asarray(Image.fromarray(self.array[..., i]).resize(size, resample)) for i in range(self.array.shape[2])], axis=2)
        return _FloatImage(values)

    def close(self):
        self.array = None


def _smooth(a, b, value):
    t = np.clip((value - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _lattice(ix, iy, seed):
    # Same unsigned 32-bit hash as the Ink mesh worker's noise implementation.
    with np.errstate(over="ignore"):
        h = np.asarray(ix, dtype=np.uint32) * np.uint32(374761393)
        h = h + np.asarray(iy, dtype=np.uint32) * np.uint32(668265263) + np.uint32(seed & 0xFFFFFFFF) * np.uint32(1442695041)
        h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
        h = h ^ (h >> np.uint32(16))
    return h.astype(np.float64) / 4294967295.0


def value_noise(x, y, seed=0):
    """Deterministic, continuous value noise at arbitrary metric coordinates."""
    ix, iy = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = x - ix, y - iy
    u = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
    v = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)
    a, b = _lattice(ix, iy, seed), _lattice(ix + 1, iy, seed)
    c, d = _lattice(ix, iy + 1, seed), _lattice(ix + 1, iy + 1, seed)
    return (a + (b - a) * u) * (1 - v) + (c + (d - c) * u) * v


def field_noise(x, y, seed=0, octaves=3):
    total, weight, norm = 0.0, 1.0, 0.0
    for i in range(octaves):
        total = total + value_noise(x, y, seed + i * 1013) * weight
        norm += weight
        weight *= 0.5
        x, y = x * 2, y * 2
    return total / norm


def _number(config, key, default, minimum=None, maximum=None):
    value = float(config.get(key, default))
    if not math.isfinite(value) or minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise ValueError(f"Material field {key} is outside its finite range")
    return value


def _config(fields, key):
    config = fields.get(key, {})
    if isinstance(config, (int, float)):
        config = {"amount": config}
    if not isinstance(config, dict):
        raise ValueError(f"Field {key} must be an amount or a parameter object")
    return config


def sample_fields(fields, x, y, seed=0, size_m=(2.0, 2.0)):
    """Evaluate linked masks and displacement in metres, without image sampling.

    x and y are surface chart coordinates in metres and can be NumPy arrays.
    The returned height is normal displacement, not a geometry allocation.
    """
    shape = np.broadcast_shapes(np.shape(x), np.shape(y))
    masks = {name: np.zeros(shape, dtype=np.float32) for name in FIELD_NAMES}
    height = np.zeros(shape, dtype=np.float32)
    for name in FIELD_NAMES:
        c = _config(fields, name)
        amount = _number(c, "amount", 0, 0, 1)
        if amount == 0:
            continue
        scale = _number(c, "scale_m", {"wetness": 0.6, "peel": 0.25, "wear": 0.35, "dust": 0.5, "grain": 0.01}[name], 0.00001)
        local_seed = int(seed) + int(c.get("seed", 0))
        if name == "grain":
            direction = math.radians(_number(c, "direction", 0))
            along = x * math.cos(direction) + y * math.sin(direction)
            across = -x * math.sin(direction) + y * math.cos(direction)
            warp = (field_noise(along / (scale * 12), across / (scale * 12), local_seed + 503) - 0.5) * 2
            grain = 0.5 + 0.5 * np.sin(across / scale * (2 * math.pi) + warp * 2.3)
            masks[name] = (grain * amount).astype(np.float32)
            height += ((grain - 0.5) * amount * _number(c, "height_m", 0.00006, 0)).astype(np.float32)
            continue
        offset = {"wetness": 101, "peel": 211, "wear": 307, "dust": 401}[name]
        n = field_noise(x / scale, y / scale, local_seed + offset)
        threshold = 1 - amount
        mask = _smooth(threshold - 0.08, threshold + 0.08, n)
        if amount == 1:
            mask = np.ones(shape, dtype=np.float64)
        if name == "wetness":
            if "height_m" in c:
                limit = _number(c, "height_m", 0)
                falloff = _number(c, "falloff_m", 0.2, 0.00001)
                mask *= 1 - _smooth(limit, limit + falloff, y)
        elif name == "peel":
            thickness = _number(c, "thickness_m", 0.002, 0)
            curl = _number(c, "curl_height_m", thickness * 0.6, 0)
            edge = np.exp(-np.square((n - threshold) / 0.045))
            height += (-thickness * mask + curl * edge * (1 - mask)).astype(np.float32)
        elif name == "wear":
            if c.get("edge_bias", 0):
                edge_width = _number(c, "edge_width_m", 0.05, 0.00001)
                distance = np.minimum(np.minimum(np.mod(x, size_m[0]), size_m[0] - np.mod(x, size_m[0])), np.minimum(np.mod(y, size_m[1]), size_m[1] - np.mod(y, size_m[1])))
                edge = np.exp(-distance / edge_width)
                bias = _number(c, "edge_bias", 0, 0, 1)
                mask = mask * (1 - bias) + np.maximum(mask, edge * amount) * bias
            height -= (mask * _number(c, "depth_m", 0.0001, 0)).astype(np.float32)
        elif name == "dust":
            # Exposed deposition mask; no claim of particle transport simulation.
            height += (mask * _number(c, "thickness_m", 0.00003, 0)).astype(np.float32)
        masks[name] = mask.astype(np.float32)
    return {"masks": masks, "height_m": height}


def _linear(srgb):
    return np.where(srgb <= 0.04045, srgb / 12.92, np.power((srgb + 0.055) / 1.055, 2.4))


def _srgb(linear):
    value = np.clip(linear, 0, 1)
    return np.where(value <= 0.0031308, value * 12.92, 1.055 * np.power(value, 1 / 2.4) - 0.055)


def _read_image(path):
    if Path(path).suffix.lower() in {".exr", ".hdr", ".pfm"}:
        import mitsuba as mi
        bitmap = mi.Bitmap(str(path))
        values = np.asarray(bitmap)
        if values.dtype != np.float32:
            bitmap = bitmap.convert(bitmap.pixel_format(), mi.Struct.Type.Float32, False)
            values = np.asarray(bitmap)
        return _FloatImage(values.copy())
    image = Image.open(path)
    image.load()
    return image


def normalize_metric_normal_texture(texture, project_dir):
    """Convert an explicitly supplied OpenGL normal map for positive metric UVs.

    Native bitmap V increases down the image, while these authored metric charts
    have a right-handed +U,+V frame. Poly Haven ``nor_gl`` maps therefore need
    their green component inverted. Imported glTF/OBJ maps must not be routed
    through this helper: their UV handedness belongs to the original mesh.
    The full original resolution and native float channels are preserved.
    """
    if isinstance(texture, dict) and texture.get("normal_convention") == "native_metric_uv":
        return copy.deepcopy(texture)
    project = Path(project_dir).resolve()
    source_name = texture.get("path") if isinstance(texture, dict) else texture
    source = (project / source_name).resolve()
    if not source.is_file():
        raise ValueError(f"Source normal texture is missing: {source_name}")
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    key = hashlib.sha256(json.dumps({"version": 1, "source_sha256": source_sha,
                                    "operation": "green=1-green; native positive metric UV"}, sort_keys=True).encode()).hexdigest()
    folder = project / "textures" / "normal_convention" / key[:24]
    record = folder / "texture.json"
    if record.is_file():
        cached = json.loads(record.read_text())
        if (project / cached["path"]).is_file():
            return cached
    folder.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".normal-", dir=folder.parent))
    source_image = _read_image(source)
    try:
        native_float = isinstance(source_image, _FloatImage)
        if native_float:
            pixels = source_image.array
            if pixels.ndim != 3 or pixels.shape[2] < 3:
                raise ValueError("A tangent normal map requires at least three channels")
            pixels[..., 1] = 1 - pixels[..., 1]
            import mitsuba as mi
            filename = "normal.exr"
            mi.Bitmap(pixels).write(str(temporary / filename))
        else:
            pixels = np.asarray(source_image.convert("RGB")).copy()
            pixels[..., 1] = 255 - pixels[..., 1]
            filename = "normal.png"
            Image.fromarray(pixels).save(temporary / filename)
        result = dict(texture if isinstance(texture, dict) else {},
                      path=(folder / filename).relative_to(project).as_posix(),
                      color_space="linear", normal_convention="native_metric_uv",
                      normal_source_sha256=source_sha)
        (temporary / "texture.json").write_text(json.dumps(result, indent=2))
        manifest = {"schema_version": 1, "input": str(source_name), "source_sha256": source_sha,
                    "operation": "G = 1 - G", "width": source_image.width, "height": source_image.height,
                    "resampled": False, "scope": "explicit OpenGL normal maps used on positive metric UV charts",
                    "source_format": source.suffix.lower(), "output": result["path"]}
        (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2))
        try:
            temporary.rename(folder)
        except OSError:
            if not record.is_file():
                raise
        return result
    finally:
        source_image.close()
        if temporary.exists():
            shutil.rmtree(temporary)


def _stripe(image, start, end, width, rgb=False):
    if isinstance(image, _FloatImage):
        values = image.array[start:end, :width]
        if rgb:
            if values.ndim == 2:
                return np.repeat(values[..., None], 3, axis=2)
            return values[..., :3].copy()
        return values[..., :3].mean(axis=2) if values.ndim == 3 else values.copy()
    crop = image.crop((0, start, width, end))
    if rgb:
        return np.asarray(crop.convert("RGB"), dtype=np.float32) / 255.0
    values = np.asarray(crop)
    if values.ndim == 3:
        values = values[..., :3].mean(axis=2)
    scale = 65535.0 if image.mode.startswith("I;16") or image.mode == "I" and values.max(initial=0) > 255 else 255.0
    if image.mode == "F":
        scale = 1.0
    return values.astype(np.float32) / scale


def bake_field_material(material, project_dir, seed=0, resolution=1024, size_m=(2.0, 2.0), origin=(0.0, 0.0, 0.0)):
    """Return a renderer-ready material copy with baked, linked field channels.

    Any larger source texture determines the output dimensions. Field maps use
    a metric surface chart and return texture_scale for metre-valued mesh UVs.
    Original material source is not modified, and its fields remain recoverable.
    """
    result = copy.deepcopy(material)
    seed = material.get('field_seed', seed)
    if material.get('_geometry_field_binding'):
        seed = material['_geometry_field_binding'].get('seed', seed)
    if type(seed) is not int:raise ValueError('Material field seed must be an integer')
    fields = material.get("fields", {})
    if not fields:
        return result
    unknown = set(fields) - set(FIELD_NAMES) - {"mapping"}
    if unknown:
        raise ValueError(f"Unsupported material fields: {', '.join(sorted(unknown))}")
    mapping = fields.get("mapping", {})
    size_m = tuple(float(v) for v in mapping.get("size_m", size_m))
    origin = tuple(float(v) for v in mapping.get("origin", origin))
    if len(size_m) != 2 or any(not math.isfinite(v) or v <= 0 for v in size_m):
        raise ValueError("Field chart size_m must contain two positive metre dimensions")
    if len(origin) not in (2, 3) or any(not math.isfinite(v) for v in origin):
        raise ValueError("Field chart origin must contain two or three finite coordinates")
    dimensions = (resolution, resolution) if isinstance(resolution, int) else tuple(resolution)
    if len(dimensions) != 2 or any(not isinstance(v, int) or v < 8 or v > 16384 for v in dimensions):
        raise ValueError("Field resolution must be between 8 and 16384 pixels per dimension")
    project = Path(project_dir).resolve()
    project.mkdir(parents=True, exist_ok=True)
    textures = material.get("textures", {})
    images, source_info = {}, {}
    width, height = dimensions
    for channel, value in textures.items():
        if not value or channel not in {"base_color", "roughness", "normal", "bump", "metallic", "opacity"}:
            continue
        texture_path = value.get("path") if isinstance(value, dict) else value
        path = project / texture_path
        if not path.is_file():
            raise ValueError(f"Source texture is missing: {texture_path}")
        source_sha256 = _file_hash(path)
        image = _read_image(path)
        if _file_hash(path) != source_sha256:
            image.close()
            raise ValueError("Source texture changed while loading its field input")
        width, height = max(width, image.width), max(height, image.height)
        source_info[channel] = {"path": texture_path, "width": image.width, "height": image.height, "sha256": source_sha256}
        if channel in {"base_color", "roughness", "normal"}:
            images[channel] = image
        else:
            image.close()
    if width * height > 268435456:
        raise ValueError("Field map exceeds the 256 megapixel explicit allocation limit")
    for channel, image in list(images.items()):
        if image.size != (width, height):
            images[channel] = image.resize((width, height), Image.Resampling.BILINEAR)
            image.close()
    key_data = {"version": FIELD_VERSION, "source_code_hash": _FIELD_SOURCE_HASH, "material": material, "seed": int(seed), "dimensions": [width, height], "size_m": size_m, "origin": origin, "source_images": source_info}
    digest = hashlib.sha256(json.dumps(key_data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    label = re.sub(r"[^A-Za-z0-9._-]", "_", str(material.get("id", "material")))[:60]
    root = project / "textures" / "fields"
    root.mkdir(parents=True, exist_ok=True)
    output = root / f"{label}-{digest[:20]}"
    cached = output / "material.json"
    if cached.is_file():
        try:
            compiled = json.loads(cached.read_text(encoding="utf-8"))
            validate_baked_field_material(compiled, project)
        except (OSError, ValueError, KeyError, TypeError):
            shutil.rmtree(output)
        else:
            for image in images.values():
                image.close()
            return compiled
    temporary = Path(tempfile.mkdtemp(prefix=f".{label}-", dir=root))
    try:
        rough_image = images.get("roughness")
        rough_bits = 16 if rough_image is not None and (rough_image.mode.startswith("I;16") or rough_image.mode == "I") else 8
        rough_maximum = 65535 if rough_bits == 16 else 255
        rgb = np.empty((height, width, 3), dtype=np.uint8)
        rough = np.empty((height, width), dtype=np.uint16 if rough_bits == 16 else np.uint8)
        normals = np.empty((height, width, 3), dtype=np.uint8)
        mask_images = {name: np.empty((height, width), dtype=np.uint8) for name in FIELD_NAMES if _number(_config(fields, name), "amount", 0, 0, 1) > 0}
        heights = np.lib.format.open_memmap(temporary / "height_m.npy", mode="w+", dtype="float32", shape=(height, width))
        native_float = any(isinstance(image, _FloatImage) for image in images.values())
        source_normal_present = "normal" in images
        float_channels = {}
        if native_float:
            for channel in ("base_color", "roughness", "normal"):
                shape = (height, width) if channel == "roughness" else (height, width, 3)
                float_channels[channel] = np.lib.format.open_memmap(temporary / f".{channel}-float.npy", mode="w+", dtype="float32", shape=shape)
        dx, dy = size_m[0] / width, size_m[1] / height
        xx = origin[0] + (np.arange(width, dtype=np.float64)[None, :] + 0.5) * dx
        stats = {name: {"sum": 0.0, "min": 1.0, "max": 0.0} for name in mask_images}
        min_height, max_height = math.inf, -math.inf
        base_factor = np.asarray(material.get("base_color", [0.5, 0.5, 0.5]), dtype=np.float32)
        if base_factor.shape != (3,) or not np.isfinite(base_factor).all():
            raise ValueError("Material base_color requires three finite channels")
        for start in range(0, height, 128):
            end = min(height, start + 128)
            yy = origin[1] + (np.arange(start - 1, end + 1, dtype=np.float64)[:, None] + 0.5) * dy
            sampled = sample_fields(fields, xx, yy, seed=seed, size_m=size_m)
            h_all = sampled["height_m"]
            if not np.isfinite(h_all).all():
                raise ValueError("Field height contains non-finite values")
            hh = h_all[1:-1]
            # A bound field already supplies the geometric normal. Only the
            # remaining field heights belong in the tangent normal texture.
            residual = h_all
            binding = material.get("_geometry_field_binding", {})
            represented_fields = binding.get('fields', [binding['field']] if binding.get('field') else [])
            if represented_fields:
                represented = sample_fields({name: fields[name] for name in represented_fields}, xx, yy, seed=seed, size_m=size_m)["height_m"] * binding.get('scale', 1)
                residual = h_all - represented
            dhdy = (residual[2:] - residual[:-2]) / (2 * dy)
            dhdx = np.gradient(residual[1:-1], dx, axis=1)
            masks = {name: values[1:-1] for name, values in sampled["masks"].items()}
            if "base_color" in images:
                base = _stripe(images["base_color"], start, end, width, rgb=True)
                if not getattr(images["base_color"], "is_linear", False):
                    base = _linear(base)
            else:
                base = np.broadcast_to(base_factor, (end - start, width, 3)).copy()
            r = _stripe(images["roughness"], start, end, width) if "roughness" in images else np.full((end - start, width), float(material.get("roughness", 0.6)), dtype=np.float32)
            wet, peel, wear, dust, grain = (masks[name] for name in FIELD_NAMES)
            wc, pc, rc, dc, gc = (_config(fields, name) for name in FIELD_NAMES)
            base *= 1 - wet[..., None] * _number(wc, "darkening", 0.35, 0, 1)
            r = r * (1 - wet) + wet * _number(wc, "roughness", 0.12, 0, 1)
            substrate = np.asarray(pc.get("substrate_color", [0.21, 0.19, 0.16]), dtype=np.float32)
            base = base * (1 - peel[..., None]) + substrate * peel[..., None]
            r = r * (1 - peel) + peel * _number(pc, "roughness", 0.88, 0, 1)
            base *= 1 + wear[..., None] * _number(rc, "lightening", 0.12, 0, 1)
            r = r * (1 - wear * 0.65) + wear * 0.65 * _number(rc, "roughness", 0.35, 0, 1)
            dust_color = np.asarray(dc.get("color", [0.39, 0.34, 0.26]), dtype=np.float32)
            base = base * (1 - dust[..., None] * 0.65) + dust_color * dust[..., None] * 0.65
            r = r * (1 - dust * 0.7) + dust * 0.7 * _number(dc, "roughness", 0.93, 0, 1)
            base *= 1 + (grain[..., None] - _number(gc, "amount", 0, 0, 1) * 0.5) * _number(gc, "contrast", 0.15, 0, 1)
            n = _stripe(images["normal"], start, end, width, rgb=True) * 2 - 1 if "normal" in images else np.broadcast_to(np.array([0.0, 0.0, 1.0], dtype=np.float32), (end - start, width, 3)).copy()
            n[..., 0] -= dhdx * n[..., 2]
            n[..., 1] -= dhdy * n[..., 2]
            n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 0.000001)
            if not all(np.isfinite(values).all() for values in (base, r, n)):
                raise ValueError("Material field channels contain non-finite values")
            rgb[start:end] = np.clip(np.rint(_srgb(base) * 255), 0, 255).astype(np.uint8)
            rough[start:end] = np.clip(np.rint(r * rough_maximum), 0, rough_maximum).astype(rough.dtype)
            normals[start:end] = np.clip(np.rint((n * 0.5 + 0.5) * 255), 0, 255).astype(np.uint8)
            if native_float:
                float_channels["base_color"][start:end] = np.clip(base, 0, 1)
                float_channels["roughness"][start:end] = np.clip(r, 0, 1)
                float_channels["normal"][start:end] = np.clip(n * 0.5 + 0.5, 0, 1)
            heights[start:end] = hh
            min_height, max_height = min(min_height, float(hh.min())), max(max_height, float(hh.max()))
            for name, pixels in mask_images.items():
                m = masks[name]
                pixels[start:end] = np.clip(np.rint(m * 255), 0, 255).astype(np.uint8)
                stats[name]["sum"] += float(m.sum(dtype=np.float64))
                stats[name]["min"] = min(stats[name]["min"], float(m.min()))
                stats[name]["max"] = max(stats[name]["max"], float(m.max()))
        heights.flush()
        # Source images are no longer needed while PNG/EXR encoders allocate
        # their buffers. Release full-resolution inputs before that phase.
        for source_image in images.values():
            source_image.close()
        images.clear()
        Image.fromarray(rgb).save(temporary / "base_color.png")
        Image.fromarray(rough).save(temporary / "roughness.png")
        Image.fromarray(normals).save(temporary / "normal.png")
        del rgb, rough, normals
        if native_float:
            import mitsuba as mi
            for channel, values in float_channels.items():
                values.flush()
                mi.Bitmap(np.asarray(values)).write(str(temporary / f"{channel}.exr"))
                values._mmap.close()
                (temporary / f".{channel}-float.npy").unlink()
        span = max(max_height - min_height, 0.000000001)
        height_image = np.empty((height, width), dtype=np.uint16)
        for start in range(0, height, 128):
            end = min(height, start + 128)
            height_image[start:end] = np.clip(np.rint((heights[start:end] - min_height) / span * 65535), 0, 65535).astype(np.uint16)
        Image.fromarray(height_image).save(temporary / "height.png")
        for name, pixels in mask_images.items():
            Image.fromarray(pixels).save(temporary / f"mask_{name}.png")
            stats[name]["mean"] = stats[name].pop("sum") / (width * height)
        del heights
        relative = output.relative_to(project)
        result["textures"] = dict(textures)
        for name in ("base_color", "roughness", "normal"):
            path = (relative / f"{name}.{'exr' if native_float else 'png'}").as_posix()
            original_spec = textures.get(name)
            metric_normal = name == "normal" and (not source_normal_present or
                            isinstance(original_spec, dict) and original_spec.get("normal_convention") == "native_metric_uv")
            if native_float or isinstance(original_spec, dict) or metric_normal:
                result["textures"][name] = dict(original_spec if isinstance(original_spec, dict) else {}, path=path, color_space="linear" if native_float or name != "base_color" else "sRGB")
                if metric_normal:
                    result["textures"][name]["normal_convention"] = "native_metric_uv"
            else:
                result["textures"][name] = path
        result["fields"] = {}
        result["field_source"] = copy.deepcopy(fields)
        result["field_manifest"] = (relative / "manifest.json").as_posix()
        result["texture_scale"] = copy.deepcopy(material.get("texture_scale", [1, 1] if textures else [1 / size_m[0], 1 / size_m[1]]))
        default_offset = [0.0, 0.0] if textures else [-origin[0] / size_m[0], -origin[1] / size_m[1]]
        result["texture_offset"] = copy.deepcopy(material.get("texture_offset", default_offset))
        manifest = {"schema_version": 1, "algorithm_version": FIELD_VERSION, "source_code_hash": _FIELD_SOURCE_HASH, "kind": "seeded_metric_authoring_fields", "physical_simulation": False, "geometry_displaced": False, "seed": int(seed), "width": width, "height": height, "requested_resolution": list(dimensions), "source_images": source_info, "source_dimensions_preserved": True, "chart": {"size_m": list(size_m), "origin": list(origin), "uv_units": "m"}, "fields": fields, "mask_statistics": stats, "height_map": {"path": (relative / "height_m.npy").as_posix(), "encoded_path": (relative / "height.png").as_posix(), "units": "m", "minimum": min_height, "maximum": max_height, "encoding": "uint16: h = minimum + value/65535 * (maximum-minimum)"}, "normal": {"space": "tangent", "convention": "+X,+Y,+Z", "source_normal_preserved": source_normal_present}, "channels": {name: {"path": result["textures"][name]["path"] if isinstance(result["textures"][name], dict) else result["textures"][name], "color_space": "sRGB" if name == "base_color" and not native_float else "linear"} for name in ("base_color", "roughness", "normal")}, "masks": {name: (relative / f"mask_{name}.png").as_posix() for name in mask_images}, "cache_key": digest}
        binding = material.get("_geometry_field_binding")
        if binding:
            manifest["geometry_displaced"] = True
            manifest["geometry_binding"] = copy.deepcopy(binding)
            manifest["normal"]["excluded_geometry_fields"] = binding.get('fields', [binding['field']] if binding.get('field') else [])
        manifest["artifact_hashes"] = {path.name: _file_hash(path) for path in sorted(temporary.iterdir()) if path.is_file()}
        manifest["compiled_material_sha256"] = _canonical_hash(result)
        (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (temporary / "material.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        try:
            temporary.rename(output)
        except OSError:
            if not cached.is_file():
                raise
            result = json.loads(cached.read_text(encoding="utf-8"))
        validate_baked_field_material(result, project)
        return result
    finally:
        for image in images.values():
            image.close()
        if temporary.exists():
            shutil.rmtree(temporary)


# Hash the implementation loaded by this process, not a later edited file.
_FIELD_SOURCE_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

"""Offline model import, CPU glTF animation evaluation and portable GLB export.

Geometry, source files, texture channels and source licenses remain inspectable.
glTF coordinates are Y-up; project geometry is metres, Z-up. No normalization is
performed. Unsupported source extensions are recorded, not called implemented.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import struct
import tempfile
import uuid
from urllib.parse import unquote, urlparse

import numpy as np
from PIL import Image

VERSION = 2
Y_TO_Z = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=np.float64)
Z_TO_Y = Y_TO_Z.T
COMPONENTS = {5120: np.dtype("i1"), 5121: np.dtype("u1"), 5122: np.dtype("<i2"), 5123: np.dtype("<u2"), 5125: np.dtype("<u4"), 5126: np.dtype("<f4")}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


class AssetError(RuntimeError):
    pass


def _safe(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(name))[:80] or "asset"


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _import_code_hash():
    # Changes confined to the scene exporter do not invalidate imported scans.
    return _IMPORTER_IMPLEMENTATION_HASH


def _uri_bytes(uri, directory):
    if uri.startswith("data:"):
        header, payload = uri.split(",", 1)
        return base64.b64decode(payload) if ";base64" in header else unquote(payload).encode()
    parsed = urlparse(uri)
    if parsed.scheme or parsed.netloc:
        raise AssetError("Model dependencies must be local files or embedded data")
    path = Path(directory) / unquote(uri)
    if not path.is_file():
        raise AssetError(f"Missing model dependency: {uri}")
    return path.read_bytes()


def _read_gltf(source):
    source = Path(source)
    data = source.read_bytes()
    chunks = []
    if source.suffix.lower() == ".glb":
        if data[:4] != b"glTF" or struct.unpack_from("<II", data, 4) != (2, len(data)):
            raise AssetError("Invalid glTF 2 binary header")
        at, document = 12, None
        while at < len(data):
            length, kind = struct.unpack_from("<II", data, at)
            payload = data[at + 8:at + 8 + length]
            if len(payload) != length:
                raise AssetError("Truncated GLB chunk")
            if kind == 0x4E4F534A:
                document = json.loads(payload)
            elif kind == 0x004E4942:
                chunks.append(payload)
            at += 8 + length
        if document is None:
            raise AssetError("GLB has no JSON document")
    else:
        document = json.loads(data)
    if str(document.get("asset", {}).get("version", "")) != "2.0":
        raise AssetError("Only glTF 2.0 source is supported")
    buffers = []
    for index, info in enumerate(document.get("buffers", [])):
        payload = _uri_bytes(info["uri"], source.parent) if info.get("uri") else chunks[0] if chunks and index == 0 else None
        if payload is None or len(payload) < info["byteLength"]:
            raise AssetError("glTF buffer is missing or truncated")
        buffers.append(payload)
    images = []
    for image in document.get("images", []):
        if "uri" in image:
            images.append(_uri_bytes(image["uri"], source.parent))
        elif "bufferView" in image:
            view = document["bufferViews"][image["bufferView"]]
            start = view.get("byteOffset", 0)
            images.append(buffers[view["buffer"]][start:start + view["byteLength"]])
        else:
            raise AssetError("glTF image has no source")
    return document, buffers, images


def _accessor(doc, buffers, index):
    a = doc["accessors"][index]
    dtype, width, count = COMPONENTS[a["componentType"]], WIDTHS[a["type"]], a["count"]
    if "bufferView" in a:
        view = doc["bufferViews"][a["bufferView"]]
        offset = view.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = view.get("byteStride", width * dtype.itemsize)
        try:
            result = np.ndarray((count, width), dtype=dtype, buffer=buffers[view["buffer"]], offset=offset, strides=(stride, dtype.itemsize)).copy()
        except (ValueError, TypeError) as exc:
            raise AssetError(f"Invalid glTF accessor {index}: {exc}") from exc
    else:
        result = np.zeros((count, width), dtype=dtype)
    if "sparse" in a:
        sparse = a["sparse"]
        iv = doc["bufferViews"][sparse["indices"]["bufferView"]]
        vv = doc["bufferViews"][sparse["values"]["bufferView"]]
        indices = np.frombuffer(buffers[iv["buffer"]], dtype=COMPONENTS[sparse["indices"]["componentType"]], count=sparse["count"], offset=iv.get("byteOffset", 0) + sparse["indices"].get("byteOffset", 0))
        values = np.frombuffer(buffers[vv["buffer"]], dtype=dtype, count=sparse["count"] * width, offset=vv.get("byteOffset", 0) + sparse["values"].get("byteOffset", 0)).reshape(-1, width)
        result[indices] = values
    if a.get("normalized") and dtype.kind in "ui":
        result = result.astype(np.float32) / np.iinfo(dtype).max
        if dtype.kind == "i":
            result = np.maximum(result, -1)
    return result


def _quaternion(q):
    x, y, z, w = np.asarray(q, dtype=float) / max(np.linalg.norm(q), 0.000000001)
    return np.array([[1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w), 0], [2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w), 0], [2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y), 0], [0, 0, 0, 1]], dtype=float)


def _node_matrix(node):
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=float).reshape(4, 4).T
    matrix = _quaternion(node.get("rotation", [0, 0, 0, 1]))
    matrix[:3, :3] *= np.asarray(node.get("scale", [1, 1, 1]))[None, :]
    matrix[:3, 3] = node.get("translation", [0, 0, 0])
    return matrix


def _world_matrices(doc, nodes=None):
    nodes = nodes or doc.get("nodes", [])
    parents = {}
    for index, node in enumerate(nodes):
        for child in node.get("children", []):
            if child in parents:
                raise AssetError("glTF node has multiple parents")
            parents[child] = index
    worlds = {}
    def visit(index, stack=()):
        if index in worlds:
            return worlds[index]
        if index in stack:
            raise AssetError("glTF node graph contains a cycle")
        matrix = _node_matrix(nodes[index])
        worlds[index] = visit(parents[index], stack + (index,)) @ matrix if index in parents else matrix
        return worlds[index]
    for index in range(len(nodes)):
        visit(index)
    return worlds


def _normalise(v):
    result = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 0.000000001)
    result[np.linalg.norm(result, axis=1) < 0.000001] = [0, 0, 1]
    return result


def _vertex_normals(vertices, faces):
    normals = np.zeros_like(vertices, dtype=np.float64)
    cross = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    for k in range(3):
        np.add.at(normals, faces[:, k], cross)
    return _normalise(normals)


def _triangles(indices, mode):
    indices = np.asarray(indices, dtype=np.uint32).ravel()
    if mode == 4:
        if len(indices) % 3:
            raise AssetError("Triangle primitive index count is not divisible by three")
        return indices.reshape(-1, 3)
    if mode == 5:
        faces = np.column_stack([indices[:-2], indices[1:-1], indices[2:]])
        faces[1::2] = faces[1::2, [1, 0, 2]]
        return faces
    if mode == 6:
        return np.column_stack([np.full(len(indices) - 2, indices[0], dtype=np.uint32), indices[1:-1], indices[2:]])
    raise AssetError(f"glTF primitive mode {mode} is not a triangle surface")


def _write_ply(path, vertices, faces, normals=None, uv=None):
    from .meshes import validate_mesh_arrays
    checked = validate_mesh_arrays(vertices, faces, normals, uv)
    vertices = np.asarray(checked["vertices"], dtype=np.float32)
    faces = np.asarray(checked["faces"], dtype=np.uint32)
    normals, uv = checked["normals"], checked["uv"]
    normals = _vertex_normals(vertices, faces) if normals is None else _normalise(np.asarray(normals, dtype=np.float32))
    uv = np.zeros((len(vertices), 2), dtype=np.float32) if uv is None else np.asarray(uv, dtype=np.float32)
    if not all(np.isfinite(a).all() for a in (vertices, normals, uv)):
        raise AssetError("Imported geometry has non-finite attributes")
    if faces.max(initial=0) >= len(vertices):
        raise AssetError("Imported geometry contains an out-of-range vertex index")
    header = f"ply\nformat binary_little_endian 1.0\ncomment Imaginery metres Z-up\nelement vertex {len(vertices)}\nproperty float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\nproperty float u\nproperty float v\nelement face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n".encode()
    packed = np.empty((len(vertices), 8), dtype="<f4")
    packed[:, :3], packed[:, 3:6], packed[:, 6:8] = vertices, normals, uv
    triangles = np.empty(len(faces), dtype=[("count", "u1"), ("indices", "<u4", (3,))])
    triangles["count"], triangles["indices"] = 3, faces
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as file:
        file.write(header)
        file.write(packed.tobytes())
        file.write(triangles.tobytes())
    return {"vertex_count": len(vertices), "triangle_count": len(faces), "bounds": {"min": vertices.min(axis=0).tolist(), "max": vertices.max(axis=0).tolist()}, "sha256": _hash(path.read_bytes())}


def _read_ply(path):
    data = Path(path).read_bytes()
    offset = data.index(b"end_header\n") + len(b"end_header\n")
    header = data[:offset].decode()
    if "format binary_little_endian" not in header:
        import trimesh
        mesh = trimesh.load_mesh(path, process=False)
        return np.asarray(mesh.vertices), np.asarray(mesh.faces), np.asarray(mesh.vertex_normals), getattr(mesh.visual, "uv", None)
    vertices = int(re.search(r"element vertex (\d+)", header).group(1))
    faces = int(re.search(r"element face (\d+)", header).group(1))
    props = re.findall(r"property (float|double|uchar|uint|int) (\w+)\n", header.split("element face")[0])
    dtypes = {"float": "<f4", "double": "<f8", "uchar": "u1", "uint": "<u4", "int": "<i4"}
    dtype = np.dtype([(name, dtypes[kind]) for kind, name in props])
    values = np.frombuffer(data, dtype=dtype, count=vertices, offset=offset)
    triangles = np.frombuffer(data, dtype=[("count", "u1"), ("indices", "<u4", (3,))], count=faces, offset=offset + vertices*dtype.itemsize)
    if not np.all(triangles["count"] == 3):
        raise AssetError("Only triangular PLY faces are supported by the scene exporter")
    v = np.column_stack([values[k] for k in ("x", "y", "z")])
    n = np.column_stack([values[k] for k in ("nx", "ny", "nz")]) if "nx" in values.dtype.names else None
    uvnames = ("u", "v") if "u" in values.dtype.names else ("s", "t")
    uv = np.column_stack([values[k] for k in uvnames]) if uvnames[0] in values.dtype.names else None
    return v, triangles["indices"].copy(), n, uv


def _source_attribution(source):
    for parent in source.parents:
        manifest = parent / "manifest.json"
        if manifest.is_file():
            try:
                entries = json.loads(manifest.read_text()).get("assets", {})
                if not isinstance(entries, dict):
                    continue
                for item in entries.values():
                    if item.get("model") and (parent / item["model"]).resolve() == source.resolve():
                        return {"license": item.get("license", "unspecified"), "source_url": item.get("source_page", item.get("source_url", "")), "credit": item.get("credit", item.get("owner", "")), "source_asset_id": item.get("id"), "library_root": str(parent), "material_overrides": item.get("material_overrides", {})}
            except (OSError, ValueError, AttributeError):
                continue
    return {"license": "unspecified", "source_url": "", "credit": ""}


def _resolve_override(value, source, project, attribution):
    p = Path(value)
    candidates = [p] if p.is_absolute() else [project / p, source.parent / p] + [parent / p for parent in source.parents[:4]]
    if attribution.get("library_root"):
        candidates.insert(0, Path(attribution["library_root"]) / p)
    for path in candidates:
        if path.is_file():
            return path
    raise AssetError(f"Missing imported material texture override: {value}")


def _override_content_hashes(overrides, source, project, attribution):
    """The cache identity includes override bytes, not just their filenames."""
    result = {}
    for material, override in overrides.items():
        values = dict(override.get("textures", {}))
        if isinstance(override.get("opacity"), str):
            values["opacity_override"] = override["opacity"]
        for channel, spec in values.items():
            value = spec.get("path") if isinstance(spec, dict) else spec
            path = _resolve_override(value, source, project, attribution)
            result[f"{material}/{channel}"] = _hash(path.read_bytes())
    return result


def _validated_import_cache(directory, project, key):
    """Accept only a complete, content-verified derivative closure."""
    try:
        record = json.loads((directory / "import.json").read_text())
        if record.get("metadata", {}).get("cache_key") != key:
            return None
        assets = {a["path"]: a for a in record["assets"]}
        required = {e["geometry"]["path"] for e in record["entities"]}
        required.add(record["metadata"]["source_path"])
        for material in record["materials"].values():
            for spec in material.get("textures", {}).values():
                required.add(spec["path"] if isinstance(spec, dict) else spec)
        if not required.issubset(assets):
            return None
        for path, asset in assets.items():
            absolute = project / path
            if not absolute.is_file() or _hash(absolute.read_bytes()) != asset.get("sha256"):
                return None
        return record
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _install_import_cache(temporary, final, project, key):
    """Replace corrupt derived cache directories without accepting partial data."""
    backup = None
    if final.exists():
        valid = _validated_import_cache(final, project, key)
        if valid is not None:
            return valid
        backup = final.with_name(final.name + ".stale-" + uuid.uuid4().hex)
        final.rename(backup)
    try:
        temporary.rename(final)
    except OSError:
        valid = _validated_import_cache(final, project, key)
        if valid is None:
            if backup is not None and not final.exists():
                backup.rename(final)
            raise
        return valid
    finally:
        if backup is not None and backup.exists() and final.exists():
            shutil.rmtree(backup)
    valid = _validated_import_cache(final, project, key)
    if valid is None:
        raise AssetError(f"Imported cache failed output verification: {final}")
    return valid


def material_mapping_diagnostics(entities, materials):
    """A placeholder UV field is never evidence of an authored mapping."""
    diagnostics = []
    for entity in entities:
        material = materials.get(entity.get("material"), {})
        geometry = entity.get("geometry", {})
        required = {0} if material.get("textures") else set()
        def collect(value):
            if not isinstance(value, dict):
                return
            for key, child in value.items():
                if key.endswith("Texture") and isinstance(child, dict) and "index" in child:
                    required.add(child.get("extensions", {}).get("KHR_texture_transform", {}).get("texCoord", child.get("texCoord", 0)))
                elif isinstance(child, dict):
                    collect(child)
        collect(material.get("gltf_source", {}))
        present = geometry.get("authored_uv_sets")
        if present is None and geometry.get("has_authored_uv") is False:
            present = []
        if present is not None:
            for index in sorted(required - set(present)):
                diagnostics.append({"entity": entity["id"], "material": entity.get("material"),
                                    "feature": f"TEXCOORD_{index}", "status": "mapping-required",
                                    "reason": "textured surface has no complete authored UV set; zero placeholders are not a mapping"})
    return diagnostics


def register_imported_clip_binding(source, metadata, entity_ids, instance_id=None):
    """One ordinary import binding path for Builder and service/store callers."""
    if not metadata.get("clips") or not metadata.get("import_record"):
        return None
    ids = list(entity_ids)
    identity = {"import_record": metadata["import_record"], "entity_ids": sorted(ids)}
    clips = source.setdefault("timeline", {}).setdefault("clips", [])
    for existing in clips:
        if existing.get("import_record") == identity["import_record"] and sorted(existing.get("entity_ids", [])) == identity["entity_ids"]:
            return existing
    binding = {"id": "clip_" + _hash(_json(identity).encode())[:16], "asset_id": metadata["asset_id"],
               "import_record": metadata["import_record"], "clip": 0, "start": 0, "speed": 1,
               "loop": True, "enabled": True, "entity_ids": ids,
               "available_clips": copy.deepcopy(metadata["clips"])}
    if instance_id is not None:
        binding["instance_id"] = instance_id
    clips.append(binding)
    return binding


def _image(bytes_or_path):
    if not isinstance(bytes_or_path, bytes) and Path(bytes_or_path).suffix.lower() in {".exr", ".hdr", ".pfm"}:
        import mitsuba as mi
        values = np.asarray(mi.Bitmap(str(bytes_or_path)), dtype=np.float32)
        if values.ndim == 2 or values.shape[2] == 1:
            return Image.fromarray(np.clip(np.rint(values.reshape(values.shape[:2])*65535), 0, 65535).astype(np.uint16))
        return Image.fromarray(np.clip(np.rint(values[..., :3]*255), 0, 255).astype(np.uint8))
    image = Image.open(io.BytesIO(bytes_or_path) if isinstance(bytes_or_path, bytes) else bytes_or_path)
    image.load()
    return image


def _to_linear(x):
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4))


def _scalar_pixels(image):
    values = np.asarray(image)
    if values.ndim == 3:
        values = values[..., :3].astype(np.float32).mean(axis=2)
    if image.mode == "F":
        return values.astype(np.float32)
    divisor = 65535 if image.mode.startswith("I;16") or image.mode == "I" and values.max(initial=0) > 255 else 255
    return values.astype(np.float32) / divisor


def _to_srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, 12.92*x, 1.055*np.power(x, 1/2.4) - 0.055)


def _save_rgb(path, linear):
    Image.fromarray(np.clip(np.rint(_to_srgb(linear) * 255), 0, 255).astype(np.uint8)).save(path)


def _bake_base_texture(image, factor, target, with_alpha):
    """Preserve every source pixel while bounding float work to row stripes."""
    width, height = image.size
    output = np.empty((height, width, 3), dtype=np.uint8)
    alpha = np.empty((height, width), dtype=np.float32) if with_alpha else None
    multiplier = np.asarray(factor, dtype=np.float32)
    for start in range(0, height, 128):
        end = min(height, start + 128)
        rgba = np.asarray(image.crop((0, start, width, end)).convert("RGBA"), dtype=np.float32) / 255
        linear = _to_linear(rgba[..., :3]) * multiplier[:3]
        output[start:end] = np.clip(np.rint(_to_srgb(linear) * 255), 0, 255).astype(np.uint8)
        if alpha is not None:
            alpha[start:end] = rgba[..., 3] * multiplier[3]
    Image.fromarray(output).save(target)
    return alpha


def _bake_arm_component(image, component, multiplier, target):
    width, height = image.size
    output = np.empty((height, width), dtype=np.uint16)
    for start in range(0, height, 128):
        end = min(height, start + 128)
        pixels = np.asarray(image.crop((0, start, width, end)).convert("RGB"))
        values = pixels[..., component].astype(np.float32) / 255
        output[start:end] = np.clip(np.rint(values * multiplier * 65535), 0, 65535).astype(np.uint16)
    Image.fromarray(output).save(target)


def _bake_normal_texture(image, scale, target):
    width, height = image.size
    output = np.empty((height, width, 3), dtype=np.uint8)
    for start in range(0, height, 128):
        end = min(height, start + 128)
        normal = np.asarray(image.crop((0, start, width, end)).convert("RGB"), dtype=np.float32) / 127.5 - 1
        normal[..., :2] *= scale
        normal /= np.maximum(np.linalg.norm(normal, axis=2, keepdims=True), 0.000001)
        output[start:end] = np.clip(np.rint((normal * 0.5 + 0.5) * 255), 0, 255).astype(np.uint8)
    Image.fromarray(output).save(target)


def _texture_spec(doc, info, target, relative):
    result = {"path": (relative / target.name).as_posix()}
    transform = info.get("extensions", {}).get("KHR_texture_transform", {})
    if transform.get("scale"):
        result["uv_scale"] = transform["scale"]
    if transform.get("offset"):
        result["uv_offset"] = transform["offset"]
    if transform.get("rotation"):
        result["uv_rotation"] = math.degrees(transform["rotation"])
    texture = doc.get("textures", [])[info["index"]]
    sampler = doc.get("samplers", [])[texture["sampler"]] if "sampler" in texture else {}
    if sampler.get("wrapS", 10497) == sampler.get("wrapT", 10497):
        result["wrap"] = {10497: "repeat", 33071: "clamp", 33648: "mirror"}.get(sampler.get("wrapS", 10497), "repeat")
    result["filter"] = "nearest" if sampler.get("magFilter") == 9728 else "bilinear"
    return result


def _texture_image(doc, images, info):
    tex = doc["textures"][info["index"]]
    source = tex.get("source")
    if source is None:
        raise AssetError("Compressed texture has no supported ordinary image source")
    return _image(images[source])


def _materials(doc, images, directory, final_directory, project, asset_id, overrides, source, attribution):
    directory.mkdir(parents=True, exist_ok=True)
    relative = final_directory.relative_to(project)
    result, limitations = {}, []
    source_materials = doc.get("materials", [])
    needs_default = not source_materials or any("material" not in p for mesh in doc.get("meshes", []) for p in mesh.get("primitives", []))
    for index, original in enumerate(source_materials + ([{}] if needs_default else [])):
        name = original.get("name", f"material-{index}")
        mid = f"{asset_id}/material/{index}"
        pbr = original.get("pbrMetallicRoughness", {})
        factor = np.asarray(pbr.get("baseColorFactor", [1, 1, 1, 1]), dtype=float)
        ext = original.get("extensions", {})
        result[mid] = material = {"id": mid, "name": name, "type": "principled", "base_color": factor[:3].tolist(), "roughness": float(pbr.get("roughnessFactor", 1)), "metallic": float(pbr.get("metallicFactor", 1)), "ior": float(ext.get("KHR_materials_ior", {}).get("ior", 1.5)), "clearcoat": float(ext.get("KHR_materials_clearcoat", {}).get("clearcoatFactor", 0)), "transmission": float(ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0)), "opacity": float(factor[3]) if original.get("alphaMode", "OPAQUE") != "OPAQUE" else 1.0, "textures": {}, "fields": {}, "native": {"two_sided": bool(original.get("doubleSided", False)), "clearcoat_gloss": 1 - float(ext.get("KHR_materials_clearcoat", {}).get("clearcoatRoughnessFactor", 0))}, "gltf_source": copy.deepcopy(original), "alpha_mode": original.get("alphaMode", "OPAQUE").lower(), "alpha_cutoff": float(original.get("alphaCutoff", 0.5))}
        prefix = f"m{index}"
        opacity = None
        opacity_info = None
        if "baseColorTexture" in pbr:
            info = pbr["baseColorTexture"]
            image = _texture_image(doc, images, info)
            target = directory / f"{prefix}-base.png"
            opacity = _bake_base_texture(image, factor, target, material["alpha_mode"] != "opaque")
            material["textures"]["base_color"] = _texture_spec(doc, info, target, relative)
            material["base_color"] = [1, 1, 1]
            if material["alpha_mode"] != "opaque":
                opacity_info = info
            image.close()
        if "metallicRoughnessTexture" in pbr:
            info = pbr["metallicRoughnessTexture"]
            image = _texture_image(doc, images, info)
            for channel, component, multiplier in (("roughness", 1, material["roughness"]), ("metallic", 2, material["metallic"])):
                target = directory / f"{prefix}-{channel}.png"
                _bake_arm_component(image, component, multiplier, target)
                material["textures"][channel] = _texture_spec(doc, info, target, relative)
            image.close()
        if original.get("normalTexture"):
            info = original["normalTexture"]
            image = _texture_image(doc, images, info)
            target = directory / f"{prefix}-normal.png"
            _bake_normal_texture(image, float(info.get("scale", 1)), target)
            material["textures"]["normal"] = _texture_spec(doc, info, target, relative)
            image.close()
        emissive = np.asarray(original.get("emissiveFactor", [0, 0, 0]), dtype=np.float32)
        strength = float(ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1))
        if np.max(emissive) > 0:
            material["emission_color"], material["emission_strength"] = emissive.tolist(), strength
        if original.get("emissiveTexture") and np.max(emissive) > 0:
            info = original["emissiveTexture"]
            image = _texture_image(doc, images, info).convert("RGB")
            radiance = _to_linear(np.asarray(image, dtype=np.float32) / 255) * emissive * strength
            if radiance.max(initial=0) > 1:
                import mitsuba as mi
                target = directory / f"{prefix}-emission.exr"
                mi.Bitmap(np.asarray(radiance, dtype=np.float32)).write(str(target))
                color_space = "linear"
            else:
                target = directory / f"{prefix}-emission.png"
                _save_rgb(target, radiance)
                color_space = "sRGB"
            material["textures"]["emission"] = dict(_texture_spec(doc, info, target, relative), color_space=color_space)
            image.close()
        override = copy.deepcopy(overrides.get("*", {}))
        for key in (str(index), name, mid):
            override.update(overrides.get(key, {}))
        if isinstance(override.get("opacity"), str):
            image = _image(_resolve_override(override.pop("opacity"), source, project, attribution))
            opacity = _scalar_pixels(image)
            opacity_info = pbr.get("baseColorTexture")
            image.close()
        if override.get("alpha_mode"):
            material["alpha_mode"] = override.pop("alpha_mode").lower()
        if "alpha_cutoff" in override:
            material["alpha_cutoff"] = float(override.pop("alpha_cutoff"))
        if opacity is not None:
            if material["alpha_mode"] == "mask":
                opacity = (opacity >= material["alpha_cutoff"]).astype(np.float32)
            target = directory / f"{prefix}-opacity.png"
            Image.fromarray(np.clip(np.rint(opacity * 255), 0, 255).astype(np.uint8)).save(target)
            material["textures"]["opacity"] = _texture_spec(doc, opacity_info, target, relative) if opacity_info else {"path": (relative / target.name).as_posix()}
            material["opacity"] = 1
        for channel, spec in override.pop("textures", {}).items():
            value = spec.get("path") if isinstance(spec, dict) else spec
            path = _resolve_override(value, source, project, attribution)
            target = directory / f"{prefix}-override-{_safe(channel)}{path.suffix.lower()}"
            shutil.copy2(path, target)
            new_spec = copy.deepcopy(spec) if isinstance(spec, dict) else {}
            new_spec["path"] = (relative / target.name).as_posix()
            material["textures"][channel] = new_spec
        material.update(override)
        known = {"KHR_materials_ior", "KHR_materials_clearcoat", "KHR_materials_transmission", "KHR_materials_emissive_strength", "KHR_materials_specular", "KHR_materials_unlit"}
        for key in ext:
            if key not in known:
                limitations.append({"material": mid, "feature": key, "status": "retained in source; not mapped to native BSDF"})
        for key in ("KHR_materials_clearcoat", "KHR_materials_transmission"):
            for prop in ext.get(key, {}):
                if prop.endswith("Texture"):
                    limitations.append({"material": mid, "feature": f"{key}.{prop}", "status": "retained in source; scalar factor mapped"})
        for prop, value in ext.get("KHR_materials_specular", {}).items():
            limitations.append({"material": mid, "feature": f"KHR_materials_specular.{prop}",
                                "value": copy.deepcopy(value), "status": "retained in source; not mapped to native BSDF",
                                "reason": "glTF specular weight/color is not the native principled specular/tint parameterization"})
        if "KHR_materials_unlit" in ext:
            limitations.append({"material": mid, "feature": "KHR_materials_unlit", "status": "retained in source; rendered with physical BSDF"})
        for info in [pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), original.get("normalTexture"), original.get("emissiveTexture")]:
            if info and info.get("extensions", {}).get("KHR_texture_transform", {}).get("texCoord", info.get("texCoord", 0)) != 0:
                limitations.append({"material": mid, "feature": "secondary texture-coordinate set", "status": "UV sets retained in source; native PLY uses TEXCOORD_0"})
    return result, limitations


def _active_nodes(doc):
    if not doc.get("scenes"):
        return set(range(len(doc.get("nodes", []))))
    active = set()
    def collect(i):
        if i in active:
            return
        active.add(i)
        for child in doc["nodes"][i].get("children", []):
            collect(child)
    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        collect(root)
    return active


def _compile_gltf(doc, buffers, directory, final_directory, project, asset_id, material_ids, up_axis="Y", nodes=None, import_record=None):
    nodes = nodes or doc.get("nodes", [])
    worlds = _world_matrices(doc, nodes)
    conversion = Y_TO_Z if up_axis == "Y" else np.eye(4)
    entities, stats = [], {"triangles": 0, "vertices": 0, "skinned_primitives": 0, "morph_primitives": 0}
    directory.mkdir(parents=True, exist_ok=True)
    for ni in sorted(_active_nodes(doc)):
        node = nodes[ni]
        if "mesh" not in node:
            continue
        mesh = doc["meshes"][node["mesh"]]
        for pi, primitive in enumerate(mesh.get("primitives", [])):
            if "KHR_draco_mesh_compression" in primitive.get("extensions", {}):
                raise AssetError("Draco-compressed glTF needs decompression before import")
            attrs = primitive["attributes"]
            positions = _accessor(doc, buffers, attrs["POSITION"]).astype(np.float64)
            normals = _accessor(doc, buffers, attrs["NORMAL"]).astype(np.float64) if "NORMAL" in attrs else None
            uv = _accessor(doc, buffers, attrs["TEXCOORD_0"]) if "TEXCOORD_0" in attrs else None
            if uv is not None and (uv.shape != (len(positions), 2) or not np.isfinite(uv).all()):
                raise AssetError(f"Node {ni} primitive {pi} has an invalid TEXCOORD_0 cardinality or value")
            uv_sets = []
            for attribute, accessor in attrs.items():
                if attribute.startswith("TEXCOORD_"):
                    coordinates = _accessor(doc, buffers, accessor)
                    if coordinates.shape != (len(positions), 2) or not np.isfinite(coordinates).all():
                        raise AssetError(f"Node {ni} primitive {pi} has invalid {attribute} cardinality or values")
                    uv_sets.append(int(attribute.split("_")[-1]))
            indices = _accessor(doc, buffers, primitive["indices"]) if "indices" in primitive else np.arange(len(positions))
            faces = _triangles(indices, primitive.get("mode", 4))
            weights = node.get("weights", mesh.get("weights", [0] * len(primitive.get("targets", []))))
            if primitive.get("targets"):
                stats["morph_primitives"] += 1
                for weight, target in zip(weights, primitive["targets"]):
                    if "POSITION" in target:
                        positions += float(weight) * _accessor(doc, buffers, target["POSITION"])
                    if normals is not None and "NORMAL" in target:
                        normals += float(weight) * _accessor(doc, buffers, target["NORMAL"])
            if normals is None:
                normals = _vertex_normals(positions, faces)
            if "skin" in node:
                skin = doc["skins"][node["skin"]]
                if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                    raise AssetError("Skin is missing joint indices or vertex weights")
                joint_indices = _accessor(doc, buffers, attrs["JOINTS_0"]).astype(int)
                vertex_weights = _accessor(doc, buffers, attrs["WEIGHTS_0"]).astype(float)
                if "JOINTS_1" in attrs and "WEIGHTS_1" in attrs:
                    joint_indices = np.column_stack([joint_indices, _accessor(doc, buffers, attrs["JOINTS_1"]).astype(int)])
                    vertex_weights = np.column_stack([vertex_weights, _accessor(doc, buffers, attrs["WEIGHTS_1"]).astype(float)])
                vertex_weights /= np.maximum(vertex_weights.sum(axis=1, keepdims=True), 0.000000001)
                inverse_bind = _accessor(doc, buffers, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1) if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(skin["joints"]), 1, 1))
                matrices = np.stack([worlds[joint] @ inverse_bind[j] for j, joint in enumerate(skin["joints"])])
                world_positions = np.zeros_like(positions)
                world_normals = np.zeros_like(normals)
                inverse_normals = np.linalg.inv(matrices[:, :3, :3])
                for column in range(joint_indices.shape[1]):
                    selected = matrices[joint_indices[:, column]]
                    world_positions += (np.einsum("nij,nj->ni", selected[:, :3, :3], positions) + selected[:, :3, 3]) * vertex_weights[:, column:column+1]
                    world_normals += np.einsum("ni,nij->nj", normals, inverse_normals[joint_indices[:, column]]) * vertex_weights[:, column:column+1]
                positions, normals = world_positions, world_normals
                stats["skinned_primitives"] += 1
            else:
                matrix = worlds[ni]
                positions = positions @ matrix[:3, :3].T + matrix[:3, 3]
                normals = normals @ np.linalg.inv(matrix[:3, :3])
                if np.linalg.det(matrix[:3, :3]) < 0:
                    faces = faces[:, [0, 2, 1]]
            positions = positions @ conversion[:3, :3].T
            normals = _normalise(normals @ conversion[:3, :3].T)
            filename = f"node-{ni}-primitive-{pi}.ply"
            evidence = _write_ply(directory / filename, positions, faces, normals, uv)
            mid = material_ids[min(primitive.get("material", len(doc.get("materials", []))), len(material_ids)-1)]
            entity_id = f"{asset_id}/node/{ni}/primitive/{pi}"
            geometry = {"path": (final_directory / filename).relative_to(project).as_posix(), "format": "ply", "source_entity_id": entity_id, "render_parts": False, "up_axis": "Z", "uv_units": "source", "source_node": ni, "source_primitive": pi, "source_mesh": node["mesh"], "has_authored_uv": uv is not None, "has_authored_normals": "NORMAL" in attrs, **evidence}
            if import_record:
                geometry["import_record"] = import_record
            geometry["authored_uv_sets"] = sorted(uv_sets)
            entities.append({"id": entity_id, "name": node.get("name", mesh.get("name", f"Mesh {ni}")) + (f" / {pi}" if len(mesh["primitives"]) > 1 else ""), "kind": "mesh", "visible": True, "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1], "material": mid, "params": {"import": {"asset_id": asset_id, "node": ni, "primitive": pi, "skin": node.get("skin"), "morph_targets": len(primitive.get("targets", []))}}, "geometry": geometry, "tags": ["imported", "source-geometry"], "parent": None})
            stats["triangles"] += len(faces)
            stats["vertices"] += len(positions)
    return entities, stats


def _clip_metadata(doc, buffers):
    result = []
    for index, animation in enumerate(doc.get("animations", [])):
        starts, ends = [], []
        for sampler in animation.get("samplers", []):
            times = _accessor(doc, buffers, sampler["input"]).ravel()
            starts.append(float(times.min()))
            ends.append(float(times.max()))
        result.append({"index": index, "name": animation.get("name", f"Clip {index}"), "start": min(starts, default=0), "duration": max(ends, default=0) - min(starts, default=0), "channels": len(animation.get("channels", [])), "cpu_evaluation": True})
    return result


def import_model(source_path, project_dir, asset_id=None, material_overrides=None, import_options=None):
    """Import actual model surfaces and return source records for caller merging.

    GLB/glTF import preserves source nodes, skins, morph targets and animation in
    a self-contained source bundle. CPU evaluation emits a real posed mesh.
    OBJ defaults to Z-up; import_options can explicitly choose source_up_axis.
    """
    source, project = Path(source_path).resolve(), Path(project_dir).resolve()
    if not source.is_file():
        raise AssetError(f"Model source not found: {source}")
    options = dict(import_options or {})
    up_axis = options.get("source_up_axis", "Z" if source.suffix.lower() == ".obj" else "Y").upper()
    if up_axis not in {"Y", "Z"}:
        raise AssetError("source_up_axis must be Y or Z")
    source_hash = _hash(source.read_bytes())
    asset_id = str(asset_id or f"{_safe(source.stem)}-{source_hash[:8]}")
    attribution = _source_attribution(source)
    overrides = copy.deepcopy(attribution.get("material_overrides", {}))
    for key, value in (material_overrides or {}).items():
        overrides.setdefault(key, {}).update(value)
    if source.suffix.lower() == ".obj":
        return _import_obj(source, project, asset_id, overrides, options, up_axis, attribution)
    if source.suffix.lower() not in {".gltf", ".glb"}:
        raise AssetError("Supported model sources are GLB, glTF and OBJ")
    doc, buffers, images = _read_gltf(source)
    key = _hash(_json({"source": source_hash, "buffers": list(map(_hash, buffers)), "images": list(map(_hash, images)), "overrides": overrides, "override_bytes": _override_content_hashes(overrides, source, project, attribution), "options": options, "asset_id": asset_id, "implementation": _import_code_hash()}).encode())
    root = project / "assets" / "imports"
    root.mkdir(parents=True, exist_ok=True)
    final = root / f"{_safe(asset_id)}-{key[:16]}"
    cached = _validated_import_cache(final, project, key)
    if cached is not None:
        return cached
    temporary = Path(tempfile.mkdtemp(prefix=f".{_safe(asset_id)}-", dir=root))
    try:
        source_dir = temporary / "source"
        source_dir.mkdir()
        shutil.copy2(source, source_dir / ("original" + source.suffix.lower()))
        bundled = copy.deepcopy(doc)
        for index, payload in enumerate(buffers):
            name = f"buffer-{index}.bin"
            (source_dir / name).write_bytes(payload)
            bundled["buffers"][index]["uri"] = name
        for index, image in enumerate(bundled.get("images", [])):
            if "uri" in image:
                ext = ".jpg" if images[index][:2] == b"\xff\xd8" else ".png"
                name = f"image-{index}{ext}"
                (source_dir / name).write_bytes(images[index])
                image["uri"] = name
        (source_dir / "model.gltf").write_text(json.dumps(bundled, indent=2))
        for file in source.parent.iterdir():
            if file.is_file() and ("license" in file.name.lower() or file.name.lower().startswith("cc-by") or file.name.lower() in {"readme.md", "copyright.txt", "notices.txt"}):
                shutil.copy2(file, source_dir / file.name)
        record_path = (final / "import.json").relative_to(project).as_posix()
        materials, limitations = _materials(doc, images, temporary / "textures", final / "textures", project, asset_id, overrides, source, attribution)
        entities, stats = _compile_gltf(doc, buffers, temporary / "geometry", final / "geometry", project, asset_id, list(materials), up_axis, import_record=record_path)
        limitations.extend(material_mapping_diagnostics(entities, materials))
        if not entities:
            raise AssetError("Source contains no visible triangle mesh nodes")
        bounds = {"min": np.min([e["geometry"]["bounds"]["min"] for e in entities], axis=0).tolist(), "max": np.max([e["geometry"]["bounds"]["max"] for e in entities], axis=0).tolist()}
        metadata = {"schema_version": 1, "importer_version": VERSION, "importer_hash": _import_code_hash(), "asset_id": asset_id, "source_name": source.name, "source_sha256": source_hash, "source_path": (final / "source" / "model.gltf").relative_to(project).as_posix(), "original_path": (final / "source" / ("original" + source.suffix.lower())).relative_to(project).as_posix(), "import_record": record_path, "source_up_axis": up_axis, "up_axis": "Z", "units": "m", "normalized": False, "world_transforms_baked": True, "source_node_hierarchy": copy.deepcopy(doc.get("nodes", [])), "source_skins": copy.deepcopy(doc.get("skins", [])), "clips": _clip_metadata(doc, buffers), "source_extensions": doc.get("extensionsUsed", []), "render_limitations": limitations, "bounds": bounds, "geometry": stats, "license": attribution["license"], "source_url": attribution["source_url"], "credit": attribution["credit"], "material_order": list(materials), "cache_key": key}
        assets = []
        for path in sorted(temporary.rglob("*")):
            if path.is_file():
                rel = final / path.relative_to(temporary)
                assets.append({"id": f"{asset_id}/file/{path.relative_to(temporary).as_posix()}", "path": rel.relative_to(project).as_posix(), "source_url": attribution["source_url"], "license": attribution["license"], "sha256": _hash(path.read_bytes()), "kind": "model-source" if "source" in path.parts else "texture" if "textures" in path.parts else "mesh"})
        result = {"entities": entities, "materials": materials, "assets": assets, "metadata": metadata}
        (temporary / "import.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
        return _install_import_cache(temporary, final, project, key)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def _parse_obj_source(source):
    import shlex
    positions, texcoords, normals, source_triangles, records = [], [], [], [], []
    group, material, libraries = "Object", "default", []
    def index(token, length):
        value = int(token)
        value = value - 1 if value > 0 else length + value
        if value < 0 or value >= length:
            raise AssetError("OBJ face references a missing coordinate")
        return value
    for raw in source.read_text(errors="strict").splitlines():
        words = raw.strip().split()
        if not words or words[0].startswith("#"):
            continue
        tag, values = words[0], words[1:]
        if tag == "v":
            positions.append([float(v) for v in values[:3]])
        elif tag == "vt":
            texcoords.append([float(v) for v in values[:2]])
        elif tag == "vn":
            normals.append([float(v) for v in values[:3]])
        elif tag in {"o", "g"}:
            group = " ".join(values) or "Object"
        elif tag == "usemtl":
            material = " ".join(values)
        elif tag == "mtllib":
            libraries.extend(shlex.split(raw.strip()[7:]))
        elif tag == "f":
            corners = []
            for value in values:
                parts = value.split("/")
                corners.append((index(parts[0], len(positions)), index(parts[1], len(texcoords)) if len(parts)>1 and parts[1] else None, index(parts[2], len(normals)) if len(parts)>2 and parts[2] else None))
            if len(corners) < 3:
                raise AssetError("OBJ face needs at least three vertices")
            # OBJ polygons are planar. Ear clipping handles concave faces while
            # retaining the exact independent position/UV/normal corner tuple.
            points = np.asarray([positions[c[0]] for c in corners])
            normal = np.sum(np.cross(points, np.roll(points,-1,axis=0)),axis=0)
            axis = int(np.argmax(np.abs(normal)))
            flat = np.delete(points,axis,axis=1)
            cross2 = lambda a,b,c: (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
            area = sum(flat[i,0]*flat[(i+1)%len(flat),1]-flat[(i+1)%len(flat),0]*flat[i,1] for i in range(len(flat)))
            sign = 1 if area >= 0 else -1
            remaining = list(range(len(corners)))
            triangles = []
            while len(remaining)>3:
                found=False
                for slot,b in enumerate(remaining):
                    a,c=remaining[slot-1],remaining[(slot+1)%len(remaining)]
                    if sign*cross2(flat[a],flat[b],flat[c]) <= 1e-15:
                        continue
                    inside=False
                    for other in remaining:
                        if other in (a,b,c):
                            continue
                        if all(sign*cross2(flat[u],flat[v],flat[other]) >= -1e-15 for u,v in ((a,b),(b,c),(c,a))):
                            inside=True;break
                    if not inside:
                        triangles.append([a,b,c]);remaining.pop(slot);found=True;break
                if not found:
                    raise AssetError("OBJ polygon is degenerate or self-intersecting")
            triangles.append(remaining)
            for triangle in triangles:
                record=[corners[i] for i in triangle]
                source_triangles.append([v[0] for v in record]);records.append((group,material,record))
    if not records:
        raise AssetError("OBJ contains no polygon surfaces")
    vertices=np.asarray(positions,dtype=float)
    smooth=_vertex_normals(vertices,np.asarray(source_triangles))
    groups={}
    for group,material,corners in records:
        part=groups.setdefault((group,material),{"vertices":[],"normals":[],"uv":[],"faces":[],"lookup":{},"has_uv":True,"has_normals":True})
        face=[]
        for vi,ti,ni in corners:
            key=(vi,ti,ni)
            if key not in part["lookup"]:
                part["lookup"][key]=len(part["vertices"])
                part["vertices"].append(positions[vi]);part["normals"].append(normals[ni] if ni is not None else smooth[vi]);part["uv"].append(texcoords[ti] if ti is not None else [0,0])
            face.append(part["lookup"][key]);part["has_uv"] &= ti is not None;part["has_normals"] &= ni is not None
        part["faces"].append(face)
    mtls={};dependencies=[]
    for library in libraries:
        path=source.parent/library
        if not path.is_file():
            raise AssetError(f"OBJ material library missing: {library}")
        dependencies.append(path);current=None
        for raw in path.read_text(errors="replace").splitlines():
            tokens=shlex.split(raw,comments=True)
            if not tokens:continue
            if tokens[0]=="newmtl":
                current=mtls.setdefault(" ".join(tokens[1:]),{})
            elif current is not None:
                key=tokens[0]
                if key in {"Kd","Ks","Ka","Ke"}:current[key]=[float(v) for v in tokens[1:4]]
                elif key in {"Ns","Ni","d","Tr","Pr","Pm"}:current[key]=float(tokens[1])
                elif key.lower().startswith("map_") or key.lower() in {"bump","norm"}:
                    args=tokens[1:];i=0;options={}
                    counts={"-o":3,"-s":3,"-t":3,"-mm":2,"-bm":1,"-clamp":1,"-blendu":1,"-blendv":1,"-boost":1,"-texres":1,"-imfchan":1,"-type":1}
                    while i<len(args) and args[i].startswith("-"):
                        flag=args[i];n=counts.get(flag,1);options[flag]=args[i+1:i+1+n];i+=n+1
                    texture=path.parent/" ".join(args[i:])
                    if not texture.is_file():raise AssetError(f"OBJ texture missing: {texture}")
                    current[key]={"path":texture,"options":options};dependencies.append(texture)
    return groups,mtls,dependencies,{"source_position_count":len(positions),"source_uv_count":len(texcoords),"source_normal_count":len(normals),"triangles":len(records)}


def _import_obj(source, project, asset_id, overrides, options, up_axis, attribution):
    groups,mtls,dependencies,counts=_parse_obj_source(source)
    root=project/"assets"/"imports";root.mkdir(parents=True,exist_ok=True)
    key=_hash(_json({"source":_hash(source.read_bytes()),"dependencies":[_hash(p.read_bytes()) for p in dependencies],"overrides":overrides,"override_bytes":_override_content_hashes(overrides,source,project,attribution),"options":options,"asset_id":asset_id,"implementation":_import_code_hash()}).encode())
    final=root/f"{_safe(asset_id)}-{key[:16]}"
    cached=_validated_import_cache(final,project,key)
    if cached is not None:return cached
    units={"m":1.0,"cm":.01,"mm":.001,"km":1000.0,"in":.0254,"ft":.3048}
    source_units=options.get("source_units")
    if source_units is not None and source_units not in units:
        raise AssetError(f"Unsupported OBJ source_units: {source_units}")
    scale=float(options.get("source_unit_scale",units.get(source_units,1.0)))
    if not math.isfinite(scale) or scale<=0:
        raise AssetError("source_unit_scale must be finite and positive metres per source unit")
    if source_units is not None and "source_unit_scale" in options and not math.isclose(scale,units[source_units]):
        raise AssetError("source_units and source_unit_scale disagree")
    unit_evidence={"source_units":source_units or "unspecified","metres_per_source_unit":scale,
                   "status":"declared" if source_units is not None or "source_unit_scale" in options else "assumed",
                   "basis":options.get("unit_provenance","import_options" if source_units is not None or "source_unit_scale" in options else "OBJ has no unit contract; assumed metres"),
                   "conversion_applied_once":True}
    temporary=Path(tempfile.mkdtemp(prefix=f".{_safe(asset_id)}-",dir=root))
    try:
        source_dir=temporary/"source";source_dir.mkdir();shutil.copy2(source,source_dir/source.name)
        for dependency in dependencies:
            try:relative=dependency.relative_to(source.parent)
            except ValueError:relative=Path(dependency.name)
            target=source_dir/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dependency,target)
        for sibling in source.parent.iterdir():
            if sibling.is_file() and any(k in sibling.name.lower() for k in ("license","copyright","notice")):shutil.copy2(sibling,source_dir/sibling.name)
        materials,entities,material_map={},{},{}
        entities=[];conversion=Y_TO_Z if up_axis=="Y" else np.eye(4)
        record_path=(final/"import.json").relative_to(project).as_posix()
        for index,((group,name),part) in enumerate(groups.items()):
            if name not in material_map:
                mi=len(material_map);mid=f"{asset_id}/material/{mi}";material_map[name]=mid;original=mtls.get(name,{})
                material={"id":mid,"name":name,"type":"principled","base_color":original.get("Kd",[.7,.7,.7]),"roughness":float(original.get("Pr",min(1,math.sqrt(2/(original.get("Ns",2)+2))))),"metallic":float(original.get("Pm",0)),"ior":float(original.get("Ni",1.5)),"opacity":float(original.get("d",1-original.get("Tr",0))),"textures":{},"fields":{},"native":{}}
                texture_map={"map_Kd":"base_color","map_Pr":"roughness","map_Pm":"metallic","map_d":"opacity","map_bump":"bump","bump":"bump","norm":"normal"}
                for mtl_key,channel in texture_map.items():
                    if mtl_key not in original:continue
                    info=original[mtl_key];texture=info["path"];target=temporary/"textures"/f"material-{mi}-{channel}{texture.suffix.lower()}";target.parent.mkdir(exist_ok=True);shutil.copy2(texture,target)
                    material["textures"][channel]=(final/target.relative_to(temporary)).relative_to(project).as_posix()
                    if channel=="bump" and "-bm" in info["options"]:material["native"]["bump_scale"]=float(info["options"]["-bm"][0])
                override=copy.deepcopy(overrides.get("*",{}));override.update(overrides.get(name,{}));override.update(overrides.get(mid,{}))
                for channel,spec in override.pop("textures",{}).items():
                    value=spec.get("path") if isinstance(spec,dict) else spec;p=_resolve_override(value,source,project,attribution);target=temporary/"textures"/f"material-{mi}-override-{_safe(channel)}{p.suffix.lower()}";target.parent.mkdir(exist_ok=True);shutil.copy2(p,target)
                    new_spec=copy.deepcopy(spec) if isinstance(spec,dict) else {};new_spec["path"]=(final/target.relative_to(temporary)).relative_to(project).as_posix();material["textures"][channel]=new_spec
                material.update(override);materials[mid]=material
            mid=material_map[name];vertices=(np.asarray(part["vertices"])@conversion[:3,:3].T)*scale;normals=_normalise(np.asarray(part["normals"])@conversion[:3,:3].T);uv=np.asarray(part["uv"],dtype=float)
            source_uv_bounds={"min":uv.min(axis=0).tolist(),"max":uv.max(axis=0).tolist()}
            # OBJ uses bottom-origin V; Mitsuba bitmap + PLY uses top-origin V.
            # Only this convention conversion occurs; corner tuples stay split.
            uv[:,1]=1-uv[:,1]
            filename=f"geometry/mesh-{index}.ply";evidence=_write_ply(temporary/filename,vertices,part["faces"],normals,uv)
            eid=f"{asset_id}/node/{index}/primitive/0"
            entities.append({"id":eid,"name":group,"kind":"mesh","visible":True,"position":[0,0,0],"rotation":[0,0,0],"scale":[1,1,1],"material":mid,"params":{"import":{"asset_id":asset_id,"node":index,"primitive":0}},"geometry":{"path":(final/filename).relative_to(project).as_posix(),"format":"ply","source_entity_id":eid,"render_parts":False,"import_record":record_path,"has_authored_uv":part["has_uv"],"has_authored_normals":part["has_normals"],"uv_bounds":{"min":uv.min(axis=0).tolist(),"max":uv.max(axis=0).tolist()},"source_uv_bounds":source_uv_bounds,"uv_v_flipped":True,**evidence},"tags":["imported","source-geometry"],"parent":None})
        metadata={"schema_version":1,"importer_version":VERSION,"importer_hash":_import_code_hash(),"asset_id":asset_id,"source_name":source.name,"source_path":(final/"source"/source.name).relative_to(project).as_posix(),"source_sha256":_hash(source.read_bytes()),"import_record":record_path,"source_up_axis":up_axis,"up_axis":"Z","units":"m","normalized":False,"clips":[],"bounds":{"min":np.min([e["geometry"]["bounds"]["min"] for e in entities],axis=0).tolist(),"max":np.max([e["geometry"]["bounds"]["max"] for e in entities],axis=0).tolist()},"geometry":{"vertices":sum(e["geometry"]["vertex_count"] for e in entities),"triangles":sum(e["geometry"]["triangle_count"] for e in entities),**counts},"obj_corner_tuples_preserved":True,"material_order":list(materials),"render_limitations":[],"license":attribution["license"],"source_url":attribution["source_url"],"cache_key":key}
        assets=[{"id":f"{asset_id}/file/{p.relative_to(temporary).as_posix()}","path":(final/p.relative_to(temporary)).relative_to(project).as_posix(),"sha256":_hash(p.read_bytes()),"license":attribution["license"],"source_url":attribution["source_url"],"kind":"model-source" if "source" in p.parts else "texture" if "textures" in p.parts else "mesh"} for p in temporary.rglob("*") if p.is_file()]
        metadata["unit_conversion"]=unit_evidence
        metadata["render_limitations"].extend(material_mapping_diagnostics(entities,materials))
        result={"entities":entities,"materials":materials,"assets":assets,"metadata":metadata};(temporary/"import.json").write_text(json.dumps(result,indent=2))
        return _install_import_cache(temporary,final,project,key)
    finally:
        if temporary.exists():shutil.rmtree(temporary)


def _slerp(a, b, t):
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    dot = float(a @ b)
    if dot < 0:
        b, dot = -b, -dot
    if dot > 0.9995:
        value = (1-t)*a + t*b
        return value / np.linalg.norm(value)
    angle = math.acos(np.clip(dot, -1, 1))
    return (math.sin((1-t)*angle)*a + math.sin(t*angle)*b) / math.sin(angle)


def _animated_nodes(doc, buffers, time, clip, loop):
    animations = doc.get("animations", [])
    if isinstance(clip, str):
        clip = next((i for i, a in enumerate(animations) if a.get("name") == clip), -1)
    if not isinstance(clip, int) or clip < 0 or clip >= len(animations):
        raise AssetError("Requested imported animation clip does not exist")
    animation = animations[clip]
    metadata = _clip_metadata(doc, buffers)[clip]
    start, duration = metadata["start"], metadata["duration"]
    t = start + ((float(time) % duration) if loop and duration > 0 else np.clip(float(time), 0, duration))
    nodes = copy.deepcopy(doc.get("nodes", []))
    for channel in animation.get("channels", []):
        target = channel["target"]
        if "node" not in target:
            raise AssetError("Animation pointer extensions require an explicit adapter")
        sampler = animation["samplers"][channel["sampler"]]
        times = _accessor(doc, buffers, sampler["input"]).ravel()
        values = _accessor(doc, buffers, sampler["output"])
        mode = sampler.get("interpolation", "LINEAR")
        path = target["path"]
        multiplier = 3 if mode == "CUBICSPLINE" else 1
        values = values.reshape(len(times), multiplier, -1)
        i = min(max(0, int(np.searchsorted(times, t, side="right")) - 1), len(times)-1)
        j = min(i+1, len(times)-1)
        dt = float(times[j] - times[i])
        a = 0 if dt == 0 else float(np.clip((t-times[i]) / dt, 0, 1))
        if mode == "STEP":
            value = values[i, 0]
        elif mode == "CUBICSPLINE":
            value = (2*a*a*a-3*a*a+1)*values[i, 1] + (a*a*a-2*a*a+a)*dt*values[i, 2] + (-2*a*a*a+3*a*a)*values[j, 1] + (a*a*a-a*a)*dt*values[j, 0]
            if path == "rotation":
                value /= max(np.linalg.norm(value), 0.000000001)
        elif mode == "LINEAR":
            value = _slerp(values[i, 0], values[j, 0], a) if path == "rotation" else (1-a)*values[i, 0] + a*values[j, 0]
        else:
            raise AssetError(f"Unsupported animation interpolation: {mode}")
        if path not in {"translation", "rotation", "scale", "weights"}:
            raise AssetError(f"Unsupported animation target: {path}")
        node = nodes[target["node"]]
        if path != "weights" and "matrix" in node:
            raise AssetError("Animated glTF nodes must use TRS, not a matrix")
        node[path] = value.tolist()
    return nodes, metadata, float(t)


def evaluate_imported_clip(import_record, project_dir, time, clip=0, loop=True):
    """Evaluate node animation, morph weights and linear blend skinning on CPU.

    Returns posed replacement entities with their original stable IDs. The
    caller chooses whether to display a frame or commit it; source is untouched.
    """
    project = Path(project_dir).resolve()
    record = json.loads((project / import_record).read_text()) if isinstance(import_record, (str, Path)) else import_record
    metadata = record["metadata"]
    doc, buffers, _ = _read_gltf(project / metadata["source_path"])
    nodes, clip_info, evaluated_time = _animated_nodes(doc, buffers, time, clip, loop)
    key = _hash(_json({"source": metadata["cache_key"], "clip": clip_info["index"], "time": evaluated_time, "nodes": nodes}).encode())[:20]
    output = project / "geometry" / "animation" / f"{_safe(metadata['asset_id'])}-{key}"
    output.mkdir(parents=True, exist_ok=True)
    entities, stats = _compile_gltf(doc, buffers, output, output, project, metadata["asset_id"], metadata["material_order"], metadata["source_up_axis"], nodes=nodes, import_record=metadata["import_record"])
    result = {"entities": entities, "metadata": {"asset_id": metadata["asset_id"], "clip": clip_info, "time": evaluated_time, "geometry": stats, "cpu_skinning": True, "source_modified": False}}
    (output / "frame.json").write_text(json.dumps(result, indent=2))
    return result


class _GLB:
    def __init__(self):
        self.doc = {"asset": {"version": "2.0", "generator": "Imaginery Studio native source export"}, "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [], "materials": [], "accessors": [], "bufferViews": [], "buffers": [{"byteLength": 0}], "images": [], "textures": [], "samplers": [], "extensionsUsed": []}
        self.binary = bytearray()
        self.texture_cache = {}

    def blob(self, data, target=None):
        self.binary.extend(b"\x00" * (-len(self.binary) % 4))
        view = {"buffer": 0, "byteOffset": len(self.binary), "byteLength": len(data)}
        if target:
            view["target"] = target
        self.binary.extend(data)
        self.doc["bufferViews"].append(view)
        return len(self.doc["bufferViews"]) - 1

    def accessor(self, array, kind, component=5126, target=None, bounds=False):
        array = np.asarray(array, dtype=COMPONENTS[component])
        width = WIDTHS[kind]
        array = array.reshape(-1, width)
        view = self.blob(array.tobytes(), target)
        info = {"bufferView": view, "componentType": component, "count": len(array), "type": kind}
        if bounds:
            info.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        self.doc["accessors"].append(info)
        return len(self.doc["accessors"]) - 1

    def image_texture(self, data, name="texture", wrap="repeat", nearest=False):
        key = (_hash(data), wrap, nearest)
        if key in self.texture_cache:
            return self.texture_cache[key]
        view = self.blob(data)
        self.doc["images"].append({"bufferView": view, "mimeType": "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png", "name": name})
        wrap_code = {"repeat": 10497, "clamp": 33071, "mirror": 33648}.get(wrap, 10497)
        sampler = {"wrapS": wrap_code, "wrapT": wrap_code, "magFilter": 9728 if nearest else 9729, "minFilter": 9984 if nearest else 9987}
        if sampler not in self.doc["samplers"]:
            self.doc["samplers"].append(sampler)
        self.doc["textures"].append({"source": len(self.doc["images"])-1, "sampler": self.doc["samplers"].index(sampler)})
        index = len(self.doc["textures"])-1
        self.texture_cache[key] = index
        return index

    def extension(self, name):
        if name not in self.doc["extensionsUsed"]:
            self.doc["extensionsUsed"].append(name)

    def save(self, output):
        self.binary.extend(b"\x00" * (-len(self.binary) % 4))
        self.doc["buffers"][0]["byteLength"] = len(self.binary)
        for key in ("images", "textures", "samplers", "extensionsUsed", "animations", "skins", "cameras"):
            if not self.doc.get(key):
                self.doc.pop(key, None)
        json_bytes = json.dumps(self.doc, separators=(",", ":"), allow_nan=False).encode()
        json_bytes += b" " * (-len(json_bytes) % 4)
        data = struct.pack("<III", 0x46546C67, 2, 12+8+len(json_bytes)+8+len(self.binary)) + struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes + struct.pack("<II", len(self.binary), 0x004E4942) + self.binary
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(output.name + ".tmp")
        temporary.write_bytes(data)
        temporary.replace(output)
        return {"path": str(output.resolve()), "bytes": len(data), "sha256": _hash(data), "meshes": len(self.doc["meshes"]), "nodes": len(self.doc["nodes"]), "materials": len(self.doc["materials"]), "skins": len(self.doc.get("skins", [])), "animations": len(self.doc.get("animations", [])), "up_axis": "Y", "units": "m"}


def _png_bytes(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _gltf_image_bytes(path, color=False, color_space=None):
    path = Path(path)
    if color and str(color_space).lower() == "linear" and path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        image = _image(path)
        rgba = np.asarray(image.convert("RGBA"), dtype=np.float32) / 255
        rgba[..., :3] = _to_srgb(rgba[..., :3])
        return _png_bytes(Image.fromarray(np.clip(np.rint(rgba * 255), 0, 255).astype(np.uint8)))
    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        return path.read_bytes()
    if path.suffix.lower() in {".exr", ".hdr", ".pfm"}:
        import mitsuba as mi
        values = np.asarray(mi.Bitmap(str(path)), dtype=np.float32)
        if values.ndim == 2:
            values = np.repeat(values[..., None], 3, axis=2)
        values = values[..., :3]
        if color:
            values = _to_srgb(values)
        return _png_bytes(Image.fromarray(np.clip(np.rint(values*255), 0, 255).astype(np.uint8)))
    return _png_bytes(_image(path))


def _spec(material, key):
    spec = material.get("textures", {}).get(key)
    return {"path": spec} if isinstance(spec, str) else copy.deepcopy(spec) if spec else None


def _sampling_contract(spec, material):
    return {"scale": list(spec.get("uv_scale", material.get("texture_scale", [1, 1]))),
            "offset": list(spec.get("uv_offset", material.get("texture_offset", [0, 0]))),
            "rotation": float(spec.get("uv_rotation", 0)), "wrap": spec.get("wrap", "repeat"),
            "filter": spec.get("filter", "bilinear")}


def _require_packable(material, first, second):
    a, b = _spec(material, first), _spec(material, second)
    if a and b and _sampling_contract(a, material) != _sampling_contract(b, material):
        raise AssetError(f"Material {material.get('id')}: cannot pack {first}/{second}: independent UV transforms, wrap or filters require an explicit common-chart bake")


def _linear_color_pixels(path, spec):
    path = Path(path)
    high_range = path.suffix.lower() in {".exr", ".hdr", ".pfm"}
    space = str(spec.get("color_space", "linear" if high_range else "sRGB")).lower()
    if space not in {"linear", "srgb"}:
        raise AssetError(f"Invalid color texture color_space: {space}")
    if high_range:
        import mitsuba as mi
        values = np.asarray(mi.Bitmap(str(path)).convert(mi.Bitmap.PixelFormat.RGB, mi.Struct.Type.Float32, False))
    else:
        with _image(path) as image:
            values = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    if not np.isfinite(values).all() or np.min(values) < 0:
        raise AssetError(f"Color texture contains invalid radiance: {path}")
    return _to_linear(values) if space == "srgb" else values


def _texture_factor(material, channel):
    factor = np.asarray(material.get("texture_factors", {}).get(channel, 1), dtype=float)
    if factor.ndim > 1 or factor.size not in ({1, 3} if channel == "base_color" else {1}) or not np.isfinite(factor).all() or np.min(factor) < 0:
        raise AssetError(f"Invalid {channel} texture factor on material {material.get('id')}")
    return factor


def _linear_channel_pixels(material, channel, project):
    spec = _spec(material, channel)
    if channel == "base_color":
        values = _linear_color_pixels(project / spec["path"], spec)
    else:
        if str(spec.get("color_space", "linear")).lower() != "linear":
            raise AssetError(f"Scalar texture {channel} must use linear color_space")
        with _image(project / spec["path"]) as image:
            values = _scalar_pixels(image)
    if not np.isfinite(values).all():
        raise AssetError(f"Non-finite {channel} texture values")
    return values


def _factored_pixels(material, channel, project):
    return np.clip(_linear_channel_pixels(material, channel, project) * _texture_factor(material, channel),
                   .001 if channel == "roughness" else 0, 1)


def _material_export_losses(material, project=None):
    mid, native = material.get("id"), material.get("native", {})
    result = []
    def loss(feature, value, reason):
        result.append({"material": mid, "feature": feature, "value": copy.deepcopy(value),
                       "status": "not mapped to GLB surface", "reason": reason})
    for key in ("anisotropic", "sheen"):
        if material.get(key, 0):
            loss(key, material[key], "native lobe has no verified equivalent in this exporter")
    for key in ("specular", "spec_tint", "sheen_tint"):
        owner = native if key in native else material
        if key in owner and (key == "specular" or owner[key]):
            loss(("native." if owner is native else "") + key, owner[key], "native principled parameter is not an equivalent glTF factor")
    for key in ("layers", "displacement", "fields"):
        if material.get(key):
            loss(key, material[key], "must be compiled or baked before a faithful surface export")
    if material.get("textures", {}).get("bump"):
        loss("textures.bump", material["textures"]["bump"], "glTF core has no bump slot; a simultaneous normal map does not preserve the height layer")
    if material.get("medium") or material.get("type") == "skin":
        loss("medium" if material.get("medium") else "implicit_skin_medium", material.get("medium", "native default skin medium"), "participating medium is not represented by surface transmission")
    if material.get("type") in {"skin", "hair", "leaf", "water", "glass"}:
        loss("type", material["type"], "native scattering model differs from glTF metallic-roughness/transmission surface")
    mapped_native = {"clearcoat_gloss", "two_sided", "emission_strength", "specular", "spec_tint", "sheen_tint"}
    for key, value in native.items():
        if key not in mapped_native:
            loss("native." + key, value, "native shader property has no export adapter")
    normal = _spec(material, "normal")
    if normal and normal.get("normal_convention") == "native_metric_uv":
        loss("textures.normal.normal_convention", "native_metric_uv", "native per-hit tangent handedness adapter is not encoded in glTF")
    known_textures = {"base_color", "opacity", "roughness", "metallic", "normal", "emission", "bump"}
    for key, value in material.get("textures", {}).items():
        if key not in known_textures:
            loss("textures." + key, value, "texture channel has no export slot")
    if project is not None:
        for channel in ("base_color", "roughness", "metallic", "opacity"):
            spec = _spec(material, channel)
            if not spec or spec.get("filter", "bilinear") == "nearest":
                continue
            factor = _texture_factor(material, channel)
            if np.max(factor) <= 1 and channel != "roughness":
                continue
            values = _linear_channel_pixels(material, channel, project) * factor
            low, high = values.min(axis=(0, 1)), values.max(axis=(0, 1))
            crosses = np.any((low < 1) & (high > 1))
            if channel == "roughness":
                crosses = crosses or np.any((low < .001) & (high > .001))
            if crosses:
                loss("texture_factors." + channel + ".post_filter_clamp", factor.tolist(),
                     "export bakes clamped texels; native clamps after filtering, so interpolation across a clamp threshold is not equivalent")
    return result


def _gltf_texture(builder, data, spec, material, name):
    index = builder.image_texture(data, name, spec.get("wrap", "repeat"), spec.get("filter") == "nearest")
    info = {"index": index}
    scale = spec.get("uv_scale", material.get("texture_scale", [1, 1]))
    offset = spec.get("uv_offset", material.get("texture_offset", [0, 0]))
    rotation = math.radians(spec.get("uv_rotation", 0))
    if scale != [1, 1] or offset != [0, 0] or rotation:
        info["extensions"] = {"KHR_texture_transform": {"scale": scale, "offset": offset, "rotation": rotation}}
        builder.extension("KHR_texture_transform")
    return info


def _export_material(builder, material, project):
    factors = material.get("texture_factors", {})
    if not isinstance(factors, dict) or set(factors) - {"base_color", "roughness", "metallic", "opacity"}:
        raise AssetError(f"Unsupported texture factors on material {material.get('id')}")
    _require_packable(material, "base_color", "opacity")
    _require_packable(material, "roughness", "metallic")
    kind = material.get("type", "principled")
    base_default = [1, 1, 1] if kind in {"skin", "glass", "water"} else [.5, .5, .5]
    roughness = max(.001, float(material.get("roughness", .4)))
    metallic = float(material.get("metallic", 1 if kind == "metal" else 0))
    opacity = float(material.get("opacity", 1))
    result = {"name": material.get("name", material.get("id", "Material")),
              "pbrMetallicRoughness": {"baseColorFactor": list(material.get("base_color", base_default)) + [opacity],
                                      "roughnessFactor": roughness, "metallicFactor": metallic},
              "doubleSided": bool(material.get("native", {}).get("two_sided", material.get("two_sided", kind == "diffuse"))),
              "extras": {"imaginery_material_id": material.get("id"), "source_type": kind,
                         "texture_factor_semantics": "linear sample times explicit factor, clamped; mapped channels replace scalar fallbacks",
                         "texture_quantization": "8-bit PNG; RGB color slots encoded sRGB, scalar and normal slots linear"}}
    pbr = result["pbrMetallicRoughness"]
    base_spec, alpha_spec = _spec(material, "base_color"), _spec(material, "opacity")
    if base_spec or alpha_spec:
        if base_spec:
            rgb = _to_srgb(_factored_pixels(material, "base_color", project))
            image = Image.fromarray(np.clip(np.rint(rgb * 255), 0, 255).astype(np.uint8)).convert("RGBA")
        else:
            alpha_values = _factored_pixels(material, "opacity", project)
            color = np.clip(np.rint(_to_srgb(np.asarray(material.get("base_color", base_default))) * 255), 0, 255).astype(np.uint8)
            image = Image.new("RGBA", (alpha_values.shape[1], alpha_values.shape[0]), tuple(color.tolist() + [255]))
        if alpha_spec:
            alpha_values = _factored_pixels(material, "opacity", project)
            alpha = Image.fromarray(np.clip(np.rint(alpha_values * 255), 0, 255).astype(np.uint8))
            if image.size != alpha.size:
                raise AssetError(f"Material {material.get('id')}: base_color/opacity sizes differ; explicit common-resolution bake required")
            image.putalpha(alpha)
            opacity = 1.0  # Native mapped opacity replaces, rather than multiplies, fallback.
        pbr["baseColorTexture"] = _gltf_texture(builder, _png_bytes(image), base_spec or alpha_spec, material, result["name"] + " base")
        pbr["baseColorFactor"] = [1, 1, 1, opacity]
        image.close()
    if alpha_spec or opacity < 1:
        # Native mask opacity is continuous. Imported cutoff maps are already binary.
        result["alphaMode"] = "BLEND"
        if alpha_spec and material.get("alpha_mode", "").lower() == "mask" and np.all(np.isin(alpha_values, [0, 1])):
            result["alphaMode"] = "MASK"
            result["alphaCutoff"] = float(material.get("alpha_cutoff", .5))
    rough_spec, metal_spec = _spec(material, "roughness"), _spec(material, "metallic")
    if rough_spec or metal_spec:
        values = {name: _factored_pixels(material, name, project) for name, spec in (("roughness", rough_spec), ("metallic", metal_spec)) if spec}
        shapes = {value.shape for value in values.values()}
        if len(shapes) != 1:
            raise AssetError(f"Material {material.get('id')}: roughness/metallic sizes differ; explicit common-resolution bake required")
        height, width = next(iter(shapes))
        packed = np.empty((height, width, 3), dtype=np.uint8)
        packed[..., 0] = 255
        for name, slot, default in (("roughness", 1, roughness), ("metallic", 2, metallic)):
            packed[..., slot] = np.clip(np.rint(values.get(name, default) * 255), 0, 255).astype(np.uint8)
        pbr["metallicRoughnessTexture"] = _gltf_texture(builder, _png_bytes(Image.fromarray(packed)), rough_spec or metal_spec, material, result["name"] + " ORM")
        pbr["roughnessFactor"], pbr["metallicFactor"] = 1, 1
    normal_spec = _spec(material, "normal")
    if normal_spec:
        if str(normal_spec.get("color_space", "linear")).lower() != "linear":
            raise AssetError("Normal maps must use linear color_space")
        result["normalTexture"] = _gltf_texture(builder, _gltf_image_bytes(project / normal_spec["path"]), normal_spec, material, result["name"] + " normal")
    extensions = {}
    ior = float(material.get("ior", 1.333 if kind == "water" else 1.4 if kind == "skin" else 1.5))
    if ior != 1.5:
        extensions["KHR_materials_ior"] = {"ior": ior}
    if kind in {"diffuse", "emissive"}:
        extensions["KHR_materials_specular"] = {"specularFactor": 0}
    clearcoat = float(material.get("clearcoat", 0))
    if clearcoat:
        extensions["KHR_materials_clearcoat"] = {"clearcoatFactor": clearcoat, "clearcoatRoughnessFactor": 1 - float(material.get("native", {}).get("clearcoat_gloss", .8))}
    transmission = float(material.get("transmission", 1 if kind in {"glass", "water", "skin"} else 0))
    if transmission:
        extensions["KHR_materials_transmission"] = {"transmissionFactor": transmission}
    emission_spec = _spec(material, "emission")
    emission_color = material.get("emission_color")
    if emission_color is None:
        emission_color = material.get("base_color", [1, 1, 1]) if kind == "emissive" else [0, 0, 0]
    emission = np.asarray(emission_color, dtype=float)
    strength = float(material.get("native", {}).get("emission_strength", material.get("emission_strength", 1)))
    if emission_spec:
        radiance = _linear_color_pixels(project / emission_spec["path"], emission_spec)
        strength = max(1.0, float(radiance.max()))
        data = _png_bytes(Image.fromarray(np.clip(np.rint(_to_srgb(radiance / strength) * 255), 0, 255).astype(np.uint8)))
        result["emissiveTexture"] = _gltf_texture(builder, data, emission_spec, material, result["name"] + " emission")
        result["emissiveFactor"] = [1, 1, 1]
    elif emission.max(initial=0) > 0:
        normalized = max(1.0, float(emission.max()))
        result["emissiveFactor"] = (emission / normalized).tolist()
        strength *= normalized
    if "emissiveFactor" in result and strength != 1:
        extensions["KHR_materials_emissive_strength"] = {"emissiveStrength": strength}
    if extensions:
        result["extensions"] = extensions
        for name in extensions:
            builder.extension(name)
    builder.doc["materials"].append(result)
    return len(builder.doc["materials"])-1


def _entity_matrix(entity):
    angles = np.radians(np.asarray(entity.get("rotation", [0, 0, 0]), dtype=float))
    matrix = np.eye(4)
    for axis, a in enumerate(angles):
        rotation = np.eye(4)
        i, j = (axis+1)%3, (axis+2)%3
        rotation[i, i] = rotation[j, j] = math.cos(a)
        rotation[i, j], rotation[j, i] = -math.sin(a), math.sin(a)
        matrix = rotation @ matrix
    matrix[:3, :3] *= np.asarray(entity.get("scale", [1, 1, 1]))[None, :]
    matrix[:3, 3] = entity.get("position", [0, 0, 0])
    return matrix


def _native_geometry(entity):
    from .meshes import primitive_mesh_arrays
    return primitive_mesh_arrays(entity["kind"], entity.get("params", {}))


def _read_mesh_source(path):
    """Use source corner tuples for OBJ; never route a file mesh to a primitive."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ply":
        return _read_ply(path)
    if suffix == ".obj":
        groups, _, _, _ = _parse_obj_source(path)
        vertices, faces, normals, uv = [], [], [], []
        count = 0
        has_uv = all(part["has_uv"] for part in groups.values())
        for part in groups.values():
            vertices.extend(part["vertices"])
            normals.extend(part["normals"])
            faces.extend((np.asarray(part["faces"]) + count).tolist())
            uv.extend(part["uv"])
            count += len(part["vertices"])
        texture_uv = np.asarray(uv, dtype=float) if has_uv else None
        if texture_uv is not None:
            texture_uv[:, 1] = 1 - texture_uv[:, 1]
        return np.asarray(vertices), np.asarray(faces), np.asarray(normals), texture_uv
    raise AssetError(f"Geometry export preflight: unsupported mesh format {suffix}: {path}; no GLB adapter is registered")


def _curve_tubes(path, subdivisions=8, sides=8):
    """Tessellate Mitsuba ASCII cubic B-spline source curves into actual tubes."""
    curves, current = [], []
    for line in Path(path).read_text().splitlines() + [""]:
        if not line.strip():
            if current:
                curves.append(np.asarray(current, dtype=float))
                current = []
            continue
        if line.lstrip().startswith("#"):
            continue
        values = [float(v) for v in line.split()]
        if len(values) != 4 or not all(math.isfinite(v) for v in values) or values[3] <= 0:
            raise AssetError("Curve source requires finite x y z and positive radius")
        current.append(values)
    vertices, normals, uv, faces = [], [], [], []
    for control in curves:
        if len(control) < 4:
            raise AssetError("A cubic B-spline source curve needs at least four points")
        sampled = []
        for i in range(len(control)-3):
            for t in np.linspace(0, 1, subdivisions, endpoint=False):
                basis = np.asarray([(1-t)**3, 3*t**3-6*t*t+4, -3*t**3+3*t*t+3*t+1, t**3])/6
                sampled.append(basis @ control[i:i+4])
        sampled.append(np.asarray([0, 1, 4, 1]) @ control[-4:] / 6)
        sampled = np.asarray(sampled)
        tangents = _normalise(np.gradient(sampled[:, :3], axis=0))
        start = len(vertices)
        distance = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(sampled[:, :3], axis=0), axis=1))])
        previous = None
        for i, point in enumerate(sampled):
            tangent = tangents[i]
            reference = previous if previous is not None else np.asarray([0, 0, 1] if abs(tangent[2]) < 0.9 else [1, 0, 0])
            axis = reference - tangent * (reference @ tangent)
            if np.linalg.norm(axis) < 0.0000001:
                axis = np.cross(tangent, [0, 1, 0] if abs(tangent[1]) < 0.9 else [1, 0, 0])
            axis /= np.linalg.norm(axis)
            second, previous = np.cross(tangent, axis), axis
            for j in range(sides):
                angle = 2*math.pi*j/sides
                n = math.cos(angle)*axis + math.sin(angle)*second
                vertices.append(point[:3] + n*point[3])
                normals.append(n)
                uv.append([j/sides, distance[i]])
            if i:
                a, b = start+(i-1)*sides, start+i*sides
                for j in range(sides):
                    k = (j+1)%sides
                    faces.extend([[a+j, a+k, b+k], [a+j, b+k, b+j]])
    if not vertices:
        raise AssetError("Curve source contains no cubic splines")
    return np.asarray(vertices), np.asarray(faces), np.asarray(normals), np.asarray(uv)


def _merge_source_animation(builder, doc, buffers, images, material_indices, wrapper_matrix, name, primitive_materials=None):
    """Merge an unchanged imported glTF hierarchy with all core animation data."""
    # Core node/skin/animation references below are remapped explicitly. Unknown
    # extension-local indices cannot be copied into another document unchanged.
    for kind in ("nodes", "skins", "animations"):
        for value in doc.get(kind, []):
            if value.get("extensions"):
                raise AssetError(f"Deformation preservation preflight: {kind} extensions require an index-remapping adapter: {sorted(value['extensions'])}")
    for animation in doc.get("animations", []):
        if any("node" not in channel.get("target", {}) or channel.get("target", {}).get("extensions") for channel in animation.get("channels", [])):
            raise AssetError("Deformation preservation preflight: animation pointer targets require an explicit adapter")
    if "KHR_mesh_quantization" in doc.get("extensionsUsed", []):
        builder.extension("KHR_mesh_quantization")
        if "KHR_mesh_quantization" in doc.get("extensionsRequired", []):
            required = builder.doc.setdefault("extensionsRequired", [])
            if "KHR_mesh_quantization" not in required:
                required.append("KHR_mesh_quantization")
    offsets = {key: len(builder.doc.setdefault(key, [])) for key in ("bufferViews", "accessors", "images", "textures", "samplers", "materials", "meshes", "nodes", "skins", "cameras", "animations")}
    buffer_offsets = []
    for data in buffers:
        builder.binary.extend(b"\x00" * (-len(builder.binary) % 4))
        buffer_offsets.append(len(builder.binary))
        builder.binary.extend(data)
    for raw in doc.get("bufferViews", []):
        view = copy.deepcopy(raw)
        view["byteOffset"] = view.get("byteOffset", 0) + buffer_offsets[view["buffer"]]
        view["buffer"] = 0
        builder.doc["bufferViews"].append(view)
    for raw in doc.get("accessors", []):
        a = copy.deepcopy(raw)
        if "bufferView" in a:
            a["bufferView"] += offsets["bufferViews"]
        if "sparse" in a:
            for key in ("indices", "values"):
                a["sparse"][key]["bufferView"] += offsets["bufferViews"]
        builder.doc["accessors"].append(a)
    # Material data uses the project's export textures and IDs. Original texture
    # buffers remain in source for any extension records retained in metadata.
    mesh_by_node = {}
    for ni, source_node in enumerate(doc.get("nodes", [])):
        if "mesh" not in source_node:
            continue
        mesh = copy.deepcopy(doc["meshes"][source_node["mesh"]])
        for pi, p in enumerate(mesh["primitives"]):
            p["attributes"] = {k: v+offsets["accessors"] for k, v in p["attributes"].items()}
            if "indices" in p:
                p["indices"] += offsets["accessors"]
            p["material"] = (primitive_materials or {}).get((ni, pi), material_indices[min(p.get("material", len(doc.get("materials", []))), len(material_indices)-1)])
            for target in p.get("targets", []):
                for key in target:
                    target[key] += offsets["accessors"]
            # Variant material references are source-local; active material is
            # retained, and untouched source file remains the full variant set.
            if "KHR_materials_variants" in p.get("extensions", {}):
                del p["extensions"]["KHR_materials_variants"]
        mesh_by_node[ni] = len(builder.doc["meshes"])
        builder.doc["meshes"].append(mesh)
    for ni, raw in enumerate(doc.get("nodes", [])):
        node = copy.deepcopy(raw)
        if "mesh" in node:
            node["mesh"] = mesh_by_node[ni]
        for key, target in (("skin", "skins"), ("camera", "cameras")):
            if key in node:
                node[key] += offsets[target]
        if "children" in node:
            node["children"] = [i+offsets["nodes"] for i in node["children"]]
        builder.doc["nodes"].append(node)
    for raw in doc.get("skins", []):
        skin = copy.deepcopy(raw)
        skin["joints"] = [i+offsets["nodes"] for i in skin["joints"]]
        if "skeleton" in skin:
            skin["skeleton"] += offsets["nodes"]
        if "inverseBindMatrices" in skin:
            skin["inverseBindMatrices"] += offsets["accessors"]
        builder.doc["skins"].append(skin)
    builder.doc["cameras"].extend(copy.deepcopy(doc.get("cameras", [])))
    for raw in doc.get("animations", []):
        animation = copy.deepcopy(raw)
        for sampler in animation["samplers"]:
            sampler["input"] += offsets["accessors"]
            sampler["output"] += offsets["accessors"]
        for channel in animation["channels"]:
            channel["target"]["node"] += offsets["nodes"]
        builder.doc["animations"].append(animation)
    root_nodes = doc.get("scenes", [{}])[doc.get("scene", 0)].get("nodes")
    if root_nodes is None:
        children = {c for n in doc.get("nodes", []) for c in n.get("children", [])}
        root_nodes = [i for i in range(len(doc.get("nodes", []))) if i not in children]
    wrapper = {"name": name, "children": [i+offsets["nodes"] for i in root_nodes], "matrix": wrapper_matrix.T.ravel().tolist(), "extras": {"imaginery_source_animation_preserved": True}}
    builder.doc["nodes"].append(wrapper)
    builder.doc["scenes"][0]["nodes"].append(len(builder.doc["nodes"])-1)
    return {"node_offset": offsets["nodes"], "wrapper_node": len(builder.doc["nodes"])-1}


def _matrix_quaternion(matrix):
    """Return XYZW for a proper rotation matrix without a scipy dependency."""
    m = np.asarray(matrix, dtype=float)
    trace = float(np.trace(m))
    if trace > 0:
        size = math.sqrt(trace + 1) * 2
        q = [(m[2, 1]-m[1, 2])/size, (m[0, 2]-m[2, 0])/size, (m[1, 0]-m[0, 1])/size, size/4]
    else:
        i = int(np.argmax(np.diag(m)))
        j, k = (i+1)%3, (i+2)%3
        size = math.sqrt(max(0, 1 + m[i, i] - m[j, j] - m[k, k])) * 2
        q = [0., 0., 0., (m[k, j]-m[j, k])/size]
        q[i], q[j], q[k] = size/4, (m[j, i]+m[i, j])/size, (m[k, i]+m[i, k])/size
    q = np.asarray(q)
    return (q / np.linalg.norm(q)).tolist()


def _node_trs(entity):
    matrix = Z_TO_Y @ _entity_matrix(entity) @ Y_TO_Z
    scale = np.linalg.norm(matrix[:3, :3], axis=0)
    if np.any(scale <= 0) or np.linalg.det(matrix[:3, :3]) <= 0:
        raise AssetError(f"Animated node {entity['id']} requires positive, nonsingular scale")
    return {"translation": matrix[:3, 3].tolist(), "rotation": _matrix_quaternion(matrix[:3, :3] / scale), "scale": scale.tolist()}


def _sample_animation_channel(evaluate, times, path, tolerance=0.00001):
    """Adaptive sampler verified at quarter points in every accepted interval.

    glTF LINEAR rotation uses quaternion slerp, whereas authored Euler curves
    interpolate Euler components.  The actual source evaluator drives this
    adapter; conversion of endpoints alone would lose multi-axis rotations.
    """
    times = sorted(set(float(np.float32(t)) for t in times if t >= 0))
    values = {}
    def value(t):
        if t not in values:
            values[t] = np.asarray(evaluate(t), dtype=float)
            if not np.isfinite(values[t]).all():raise AssetError('Animation evaluator returned nonfinite values')
            if path=='rotation':values[t] /= np.linalg.norm(values[t])
        return values[t]
    def interpolate(a,b,f):
        return _slerp(a,b,f) if path=='rotation' else a*(1-f)+b*f
    def error(a,b):
        if path=='rotation':return 2*math.acos(float(np.clip(abs(a@b),0,1)))
        return float(np.max(np.abs(a-b)))
    output=[];maximum_error=0.0
    def segment(a,b,depth=0):
        nonlocal maximum_error
        av,bv=value(a),value(b)
        # Adjacent float32 times encode an authored step discontinuity. There
        # is no representable glTF timestamp between these two samples.
        if np.nextafter(np.float32(a),np.float32(np.inf)) >= np.float32(b):
            output.append(a);return
        probes=[a+(b-a)*f for f in (.25,.5,.75)]
        errors=[error(value(t),interpolate(av,bv,f)) for t,f in zip(probes,(.25,.5,.75))]
        if max(errors)>tolerance:
            if depth>=18:raise AssetError('Animation sampling could not meet the declared interpolation error')
            middle=float(np.float32((a+b)*.5))
            if middle<=a or middle>=b:raise AssetError('Animation temporal precision exhausted before tolerance')
            segment(a,middle,depth+1);segment(middle,b,depth+1)
        else:
            maximum_error=max(maximum_error,max(errors));output.append(a)
    for a,b in zip(times,times[1:]):segment(a,b)
    output.append(times[-1])
    samples=np.asarray([value(t) for t in output])
    if path=='rotation':
        for i in range(1,len(samples)):
            if samples[i-1]@samples[i]<0:samples[i]*=-1
    return np.asarray(output),samples,maximum_error


def _composed_imported_animation(builder, doc, buffers, node_offset, bindings, duration):
    """Compile selected, scheduled and looping source clips into scene time."""
    metadata=_clip_metadata(doc,buffers)
    applicable=[];targets=set();times={0.,float(duration)}
    for binding in bindings:
        if not binding.get('enabled',True):continue
        speed=float(binding.get('speed',1));start=float(binding.get('start',0))
        if not math.isfinite(speed) or speed<=0 or not math.isfinite(start) or start<0:
            raise AssetError('Clip composition requires positive finite speed and nonnegative start')
        clip=binding.get('clip',0)
        if isinstance(clip,str):clip=next((i for i,a in enumerate(doc.get('animations',[])) if a.get('name')==clip),-1)
        if type(clip) is not int or not 0<=clip<len(metadata):raise AssetError('Selected imported clip does not exist')
        animation=doc['animations'][clip];info=metadata[clip]
        entry={**binding,'clip':clip,'start':start,'speed':speed};applicable.append(entry)
        for channel in animation.get('channels',[]):targets.add((channel['target']['node'],channel['target']['path']))
        if start<=duration:
            times.add(start)
            if start>0:
                times.add(float(np.nextafter(np.float32(start),np.float32(-np.inf))))
                times.add(float(np.nextafter(np.float32(start),np.float32(np.inf))))
        period=info['duration']/speed
        cycles=range(max(1,int(math.ceil(max(0,duration-start)/period))+1)) if binding.get('loop',True) and period>0 else range(1)
        if len(cycles)>100000:raise AssetError('Clip repetition exceeds the declared export sampling budget')
        for cycle in cycles:
            offset=start+cycle*period
            if cycle and offset<=duration:
                times.add(offset);times.add(float(np.nextafter(np.float32(offset),np.float32(-np.inf))))
                times.add(float(np.nextafter(np.float32(offset),np.float32(np.inf))))
            for sampler in animation.get('samplers',[]):
                for value in _accessor(doc,buffers,sampler['input']).ravel():
                    point=offset+(float(value)-info['start'])/speed
                    if 0<=point<=duration:
                        times.add(point)
                        if sampler.get('interpolation','LINEAR')=='STEP' and point>0:
                            times.add(float(np.nextafter(np.float32(point),np.float32(-np.inf))))
                            times.add(float(np.nextafter(np.float32(point),np.float32(np.inf))))
    if not applicable:return {'channels':0,'max_error':0,'scheduled_bindings':len(bindings)}
    # This grid also separates quaternion windings before adaptive refinement.
    times.update(np.linspace(0,duration,max(2,int(math.ceil(duration*30))+1)).tolist())
    cache={}
    def nodes_at(t):
        if t not in cache:
            nodes=doc['nodes']
            for binding in applicable:
                if t>=binding['start']:
                    nodes=_animated_nodes(doc,buffers,(t-binding['start'])*binding['speed'],binding['clip'],binding.get('loop',True))[0]
            cache[t]=nodes
        return cache[t]
    animation={'name':'Imaginery composed source timeline','samplers':[],'channels':[]}
    maximum_error=0
    for node,path in sorted(targets):
        defaults={'translation':[0,0,0],'rotation':[0,0,0,1],'scale':[1,1,1]}
        def at(t,node=node,path=path):
            item=nodes_at(t)[node]
            if path=='weights':return item.get('weights',doc['meshes'][item['mesh']].get('weights',[0]*len(doc['meshes'][item['mesh']]['primitives'][0].get('targets',[]))))
            return item.get(path,defaults[path])
        sampled,values,error=_sample_animation_channel(at,times,path)
        maximum_error=max(maximum_error,error)
        sampler=len(animation['samplers'])
        animation['samplers'].append({'input':builder.accessor(sampled,'SCALAR',bounds=True),
                                     'output':builder.accessor(values,'SCALAR' if path=='weights' else 'VEC4' if path=='rotation' else 'VEC3'),
                                     'interpolation':'LINEAR'})
        animation['channels'].append({'sampler':sampler,'target':{'node':node_offset+node,'path':path}})
    builder.doc.setdefault('animations',[]).append(animation)
    return {'channels':len(animation['channels']),'max_error':maximum_error,'tolerance':0.00001,
            'scheduled_bindings':len(applicable),'time_domain_seconds':[0,duration],
            'discontinuities':'adjacent float32 keys retain clip starts, loops and STEP boundaries'}


def _export_tracks(source, entity_ids):
    result, seen = [], set()
    for track in source.get("timeline", {}).get("tracks", []):
        target, prop = track.get("target"), track.get("property")
        if target not in entity_ids or prop not in {"position", "scale", "rotation"}:
            raise AssetError(f"Animated GLB preflight: unsupported native track {target}.{prop}; expected an entity transform track")
        interpolation = str(track.get("interpolation", "linear")).upper()
        if interpolation not in {"LINEAR", "STEP"}:
            raise AssetError(f"Animated GLB preflight: unsupported interpolation {interpolation} for {target}.{prop}")
        if (target, prop) in seen:
            raise AssetError(f"Animated GLB preflight: duplicate target track {target}.{prop}")
        seen.add((target, prop))
        keys = sorted(track.get("keyframes", []), key=lambda key: key["time"])
        if not keys:
            raise AssetError(f"Animated GLB preflight: empty track {target}.{prop}")
        times = np.asarray([key["time"] for key in keys], dtype=float)
        values = np.asarray([key["value"] for key in keys], dtype=float)
        if not np.isfinite(times).all() or times[0] < 0 or np.any(np.diff(times) <= 0) or values.shape != (len(times), 3) or not np.isfinite(values).all():
            raise AssetError(f"Animated GLB preflight: invalid time/value samples for {target}.{prop}")
        if prop == "scale" and np.any(values <= 0):
            raise AssetError(f"Animated GLB preflight: nonpositive scale for {target}")
        if prop=='rotation':
            def rotation_at(t):
                angle=[np.interp(t,times,values[:,i]) for i in range(3)]
                return _node_trs({'id':target,'rotation':angle})['rotation']
            if interpolation=='STEP':
                output=np.asarray([_node_trs({'id':target,'rotation':v})['rotation'] for v in values])
                sampled=times
            else:
                samples=set(times.tolist())
                for i in range(len(times)-1):
                    count=max(1,int(math.ceil(np.max(np.abs(values[i+1]-values[i]))/20)))
                    samples.update(np.linspace(times[i],times[i+1],count+1).tolist())
                sampled,output,error=_sample_animation_channel(rotation_at,samples,'rotation')
            result.append({'target':target,'path':'rotation','times':sampled,'values':output,'interpolation':interpolation})
        else:
            output = values @ Z_TO_Y[:3, :3].T if prop == "position" else values[:, [0, 2, 1]]
            result.append({"target": target, "path": "translation" if prop == "position" else "scale", "times": times, "values": output, "interpolation": interpolation})
    return result


def _actor_material_seam_mesh(rest, part):
    """Split delivered material seams without changing the authored rest owner."""
    first, end = part['face_start'], part['face_start'] + part['face_count']
    source_faces = np.asarray(rest['faces'], dtype=np.int64)[first:end]
    corners = np.asarray(part['material_uv_corners'], dtype='<f4')
    if corners.shape != (*source_faces.shape, 2) or not np.isfinite(corners).all():
        raise AssetError('Actor material coordinate export lost its finite triangle-corner coordinates')
    start, stop = part['vertex_start'], part['vertex_start'] + part['vertex_count']
    if np.any(source_faces < start) or np.any(source_faces >= stop):
        raise AssetError('Actor material coordinate export exceeds its retained part')
    mapping, coordinates, lookup, delivered = [], [], {}, []
    for source_index, uv in zip(source_faces.reshape(-1), corners.reshape(-1, 2)):
        key = (int(source_index), uv.tobytes())
        if key not in lookup:
            lookup[key] = len(mapping)
            mapping.append(int(source_index)); coordinates.append(uv.copy())
        delivered.append(lookup[key])
    indices = np.asarray(mapping, dtype=np.int64)
    vertices = np.asarray(rest['vertices'])[indices]
    normals = np.asarray(rest['normals'])[indices] if rest.get('normals') is not None else None
    return (vertices, np.asarray(delivered, dtype=np.int64).reshape(-1, 3), normals,
            np.asarray(coordinates, dtype='<f4').reshape(-1, 2), mapping)


def export_glb(compiled_snapshot, project_dir, output_path, preserve_animation=True, *, export_mode=None,
               source_snapshot=None, require_material_fidelity=False):
    """Export a preflighted candidate with explicit source/animated/static intent.

    source retains compatible imported skins, morphs and clips. animated also
    serializes native translation/scale and adaptively sampled Euler tracks.
    Native authored rigs retain local rest geometry, skin bindings and clips.
    static_snapshot consumes the
    evaluated input geometry and declares its pose time. Unsupported animated
    properties and incompatible channel packing fail before any output write.
    """
    from .meshes import active_geometry_parts, effective_material_id, validate_mesh_arrays
    project = Path(project_dir).resolve()
    authored = source_snapshot if source_snapshot is not None else compiled_snapshot
    if source_snapshot is None and authored.get('actor_attachments'):
        raise AssetError('Native actor attachments require their authoritative source_snapshot for export')
    if source_snapshot is None and any(actor.get('surface_binding') for actor in authored.get('actors', {}).values()):
        raise AssetError('Native actor surfaces require their authoritative source_snapshot for export')
    timeline = authored.get("timeline", {})
    mode = export_mode or ("static_snapshot" if not preserve_animation else "animated" if timeline.get("tracks") or timeline.get("clips") else "source")
    if mode not in {"source", "animated", "static_snapshot"}:
        raise AssetError(f"Unknown GLB export_mode: {mode}")
    if not preserve_animation and mode != "static_snapshot":
        raise AssetError("preserve_animation=False requires static_snapshot mode")
    if mode == "source" and timeline.get("tracks"):
        raise AssetError("Source GLB mode cannot discard native timeline tracks; choose animated or static_snapshot")
    if mode != 'static_snapshot' and authored.get('actor_attachments'):
        from .appearance_hair import resolve_attachments
        authored = resolve_attachments(authored, project, for_export=True)
    entities = copy.deepcopy(compiled_snapshot.get("entities", []))
    authored_ids = {e["id"]: e for e in authored.get("entities", [])}
    if mode == "animated":
        for entity in entities:
            original = authored_ids.get(entity["id"], entity)
            for field in ("position", "rotation", "scale", "parent", "visible"):
                if field in original:
                    entity[field] = copy.deepcopy(original[field])
    by_id = {e["id"]: e for e in entities}
    if len(by_id) != len(entities):
        raise AssetError("Export preflight: duplicate entity IDs")
    tracks = _export_tracks(authored, by_id) if mode == "animated" else []
    actor_by_entity = {actor['entity_id']: actor for actor in authored.get('actors', {}).values()} if mode != 'static_snapshot' else {}
    for entity_id in actor_by_entity:
        candidates = [by_id[entity_id], authored_ids.get(entity_id, by_id[entity_id])]
        if any(part.get('face_normals', False) for candidate in candidates
               for part in active_geometry_parts(candidate)):
            raise AssetError('Native actor face_normals require an explicit static_snapshot; '
                             'deforming face-corner normal evaluation is not exported')
    actor_surface_rests = {}
    for actor in authored.get('actors', {}).values():
        entity_id = actor['entity_id']
        if actor.get('surface_binding'):
            from .actor_surface import export_rest
            actor_surface_rests[entity_id] = export_rest(compiled_snapshot, authored, project, entity_id, export_mode=mode)
    preserved_transforms = set(actor_by_entity)
    for eid in list(preserved_transforms):
        parent = by_id[eid].get('parent')
        while parent:
            if parent in preserved_transforms:
                break
            preserved_transforms.add(parent)
            parent = by_id[parent].get('parent')
    matrices, visible = {}, {}
    def world(eid, stack=()):
        if eid in matrices:
            return matrices[eid]
        if eid in stack or eid not in by_id:
            raise AssetError(f"Export entity parent cycle or missing parent: {eid}")
        entity = by_id[eid]
        matrix = _entity_matrix(entity)
        matrices[eid] = world(entity["parent"], stack+(eid,)) @ matrix if entity.get("parent") else matrix
        if not np.isfinite(matrices[eid]).all() or abs(np.linalg.det(matrices[eid][:3, :3])) < 1e-15:
            raise AssetError(f"Export entity has a nonfinite or singular transform: {eid}")
        return matrices[eid]
    def shown(eid):
        if eid not in visible:
            entity = by_id[eid]
            visible[eid] = bool(entity.get("visible", True)) and (shown(entity["parent"]) if entity.get("parent") else True)
        return visible[eid]
    for eid in by_id:
        world(eid)
    if any(not shown(track["target"]) for track in tracks):
        raise AssetError("Animated GLB preflight: track targets a hidden entity")
    materials = compiled_snapshot.get("materials", {})
    if not materials:
        materials = {"default": {"id": "default", "base_color": [.5]*3, "roughness": .5}}
    limits = [item for mid, material in materials.items() for item in _material_export_losses(dict(material, id=mid), project)]
    limits.extend(material_mapping_diagnostics(entities, materials))
    parts_by_entity = {}
    for entity in entities:
        if not shown(entity["id"]):
            continue
        actor = actor_by_entity.get(entity['id'])
        actor_rest = actor_surface_rests.get(entity['id'], actor['rest_mesh']) if actor else None
        parts = copy.deepcopy(actor_rest.get('parts') or [{'id': entity['id'], 'material': entity.get('material', 'default'),
            'vertex_start': 0, 'vertex_count': len(actor['rest_mesh']['vertices']), 'face_start': 0, 'face_count': len(actor['rest_mesh']['faces'])}]) if actor else active_geometry_parts(entity)
        parts_by_entity[entity["id"]] = parts
        for part in parts:
            source = part.get("path")
            if source and Path(source).suffix.lower() not in {".ply", ".obj", ".curves", ".hair"}:
                raise AssetError(f"Geometry export preflight: unsupported mesh format {Path(source).suffix.lower()}: {source}; no GLB adapter is registered")
            if part.get('face_normals', False) and (not source or Path(source).suffix.lower() not in {'.ply', '.obj'}):
                raise AssetError('face_normals export requires an explicit rigid PLY or OBJ mesh; '
                                 'this geometry has no matching native face-normal adapter')
            mid = effective_material_id(entity, part)
            if mid not in materials:
                raise AssetError(f"Export preflight: unknown material {mid} on {entity['id']}")
    if require_material_fidelity and limits:
        raise AssetError("Material fidelity preflight failed: " + _json(limits))
    builder = _GLB()
    material_indices = {mid: _export_material(builder, dict(material, id=mid), project) for mid, material in materials.items()}
    skipped, preserved, deformation_assets = set(), [], []
    node_indices, composed_reports, native_actor_reports = {}, [], []
    records = {}
    for entity in entities:
        if entity['id'] in actor_by_entity:
            continue
        path = entity.get("geometry", {}).get("import_record")
        if path:
            instance = entity.get("params", {}).get("import", {}).get("instance_id")
            records.setdefault((path, instance), []).append(entity)
    for (path, instance), imported in records.items():
        record = json.loads((project / path).read_text())
        meta = record["metadata"]
        if Path(meta["source_path"]).suffix.lower() not in {".gltf", ".glb"}:
            continue
        doc, buffers, images = _read_gltf(project / meta["source_path"])
        deformable = bool(doc.get("skins") or doc.get("animations") or any(p.get("targets") for m in doc.get("meshes", []) for p in m.get("primitives", [])))
        if not deformable:
            continue
        if mode == "static_snapshot":
            limits.append({"asset": meta["asset_id"], "feature": "source_deformation", "status": "explicit static_snapshot flatten", "skins": len(doc.get("skins", [])), "animations": len(doc.get("animations", []))})
            continue
        if any(part.get('face_normals', False) for entity in imported
               for candidate in (entity, authored_ids.get(entity['id'], entity))
               for part in active_geometry_parts(candidate)):
            raise AssetError('Imported deformation with face_normals requires an explicit static_snapshot; '
                             'source skin or morph normals cannot represent geometric face normals')
        if any(part.get('surface_domain') is not None or part.get('material_coordinates') is not None
               for entity in imported
               for candidate in (entity, authored_ids.get(entity['id'], entity))
               for part in active_geometry_parts(candidate)):
            raise AssetError('Deformation preservation cannot replace retained surface-domain or material coordinates; '
                             'use an explicit rigid source or static_snapshot')
        for asset in record.get("assets", []):
            if asset.get("kind") == "model-source":
                source_file = project / asset["path"]
                if not source_file.is_file() or _hash(source_file.read_bytes()) != asset.get("sha256"):
                    raise AssetError(f"Deformation preservation preflight: source dependency changed: {asset['path']}")
        originals = {(e["params"]["import"]["node"], e["params"]["import"]["primitive"]): e for e in record["entities"]}
        current = {(e.get("params", {}).get("import", {}).get("node"), e.get("params", {}).get("import", {}).get("primitive")): e for e in imported}
        common = world(imported[0]["id"])
        unchanged = len(current) == len(imported) and set(current) == set(originals)
        for identity, entity in current.items():
            original = originals.get(identity)
            authored_entity = authored_ids.get(entity["id"], entity)
            geometry = authored_entity.get("geometry", {})
            unchanged = unchanged and original is not None and shown(entity["id"]) and np.allclose(world(entity["id"]), common, rtol=0, atol=1e-10)
            if original is not None:
                active = active_geometry_parts(authored_entity)
                unchanged = unchanged and len(active) == 1 and active[0].get("path") == original["geometry"].get("path") and not active[0].get("face_normals", False)
                unchanged = unchanged and entity.get("params", {}).get("import", {}).get("asset_id") == meta["asset_id"]
                original_path = project / original["geometry"]["path"]
                unchanged = unchanged and original_path.is_file() and _hash(original_path.read_bytes()) == original["geometry"].get("sha256")
        if not unchanged:
            raise AssetError(f"Deformation preservation preflight: edited or incomplete instance {instance or meta['asset_id']} cannot retain source rig/clips; select static_snapshot explicitly")
        ancestors = set()
        for entity in imported:
            parent = entity["id"]
            while parent:
                ancestors.add(parent)
                parent = by_id[parent].get("parent")
        mapping = [material_indices.get(mid, next(iter(material_indices.values()))) for mid in meta["material_order"]]
        primitive_materials = {identity: material_indices[effective_material_id(authored_ids.get(e["id"], e), active_geometry_parts(authored_ids.get(e["id"], e))[0])] for identity, e in current.items()}
        conversion = Y_TO_Z if meta["source_up_axis"] == "Y" else np.eye(4)
        wrapper = Z_TO_Y @ common @ conversion
        if mode=='animated':
            parents={entity.get('parent') for entity in imported}
            locals_equal=all(np.allclose(_entity_matrix(entity),_entity_matrix(imported[0]),rtol=0,atol=1e-10) for entity in imported)
            if len(parents)!=1 or not locals_equal:
                raise AssetError('An imported animated instance must share its authored transform and parent across primitives')
            bindings=[binding for binding in timeline.get('clips',[]) if binding.get('import_record')==path and
                      (not binding.get('entity_ids') or set(binding['entity_ids']) & {e['id'] for e in imported})]
            if any(binding.get('entity_ids') and not {e['id'] for e in imported}<=set(binding['entity_ids']) for binding in bindings):
                raise AssetError('A source-rig clip must cover its complete imported instance')
            if not bindings and doc.get('animations'):
                bindings=[{'clip':0,'start':0,'speed':1,'loop':False,'enabled':True}]
            copy_doc=copy.deepcopy(doc);copy_doc['animations']=[]
            merged=_merge_source_animation(builder,copy_doc,buffers,images,mapping,Z_TO_Y@conversion,instance or meta['asset_id'],primitive_materials)
            inner=merged['wrapper_node']
            builder.doc['scenes'][0]['nodes'].remove(inner)
            outer={'name':instance or meta['asset_id'],'children':[inner],**_node_trs(imported[0]),
                   'extras':{'imaginery_entity_ids':[e['id'] for e in imported],'imaginery_composed_instance':True}}
            outer_index=len(builder.doc['nodes']);builder.doc['nodes'].append(outer)
            for entity in imported:node_indices[entity['id']]=outer_index
            report=_composed_imported_animation(builder,doc,buffers,merged['node_offset'],bindings,float(timeline.get('duration',15)))
            composed_reports.append({'asset':instance or meta['asset_id'],**report})
        else:
            _merge_source_animation(builder, doc, buffers, images, mapping, wrapper, instance or meta["asset_id"], primitive_materials)
        if any("KHR_materials_variants" in p.get("extensions", {}) for m in doc.get("meshes", []) for p in m.get("primitives", [])):
            limits.append({"asset": meta["asset_id"], "feature": "KHR_materials_variants", "status": "current assigned materials preserved; alternative variants remain in source bundle"})
        skipped.update(e["id"] for e in imported)
        deformation_assets.append(instance or meta["asset_id"])
        if doc.get("animations"):
            preserved.append(instance or meta["asset_id"])
    triangles = 0
    for entity in entities:
        if entity["id"] in skipped or not shown(entity["id"]):
            continue
        geometry, primitives = entity.get("geometry", {}), []
        actor = actor_by_entity.get(entity['id'])
        for part in parts_by_entity[entity["id"]]:
            source = part.get("path")
            actor_vertex_indices = None
            if actor:
                rest = actor_surface_rests.get(entity['id'], actor['rest_mesh']); start = part['vertex_start']; end = start+part['vertex_count']
                face_start = part['face_start']; face_end = face_start+part['face_count']
                if 'material_uv_corners' in part:
                    vertices, faces, normals, uv, actor_vertex_indices = _actor_material_seam_mesh(rest, part)
                else:
                    vertices = np.asarray(rest['vertices'])[start:end]
                    faces = np.asarray(rest['faces'], dtype=int)[face_start:face_end]-start
                    normals = np.asarray(rest['normals'])[start:end] if rest.get('normals') is not None else None
                    uv = np.asarray(rest['uv'])[start:end] if rest.get('uv') is not None else None
            elif entity.get("kind") == "curves" or source and Path(source).suffix.lower() in {".curves", ".hair"}:
                vertices, faces, normals, uv = _curve_tubes(project / source)
                limits.append({"entity": entity["id"], "feature": "native_hair_curves", "status": "cubic B-spline tessellated to 8-sided tubes, 8 samples per span"})
            else:
                vertices, faces, normals, uv = _read_mesh_source(project / source) if source else _native_geometry(entity)
            checked = validate_mesh_arrays(vertices, faces, normals, uv)
            vertices, faces, normals, uv = (checked[key] for key in ("vertices", "faces", "normals", "uv"))
            face_normals = bool(part.get('face_normals', False))
            if face_normals:
                # Native PLY/OBJ loading discards stored smooth normals under
                # this source flag. A GLB has one normal per vertex, so retain
                # each oriented source corner and its UV with a separate vertex.
                # Derive normals before world conversion; the usual inverse
                # transform and reflected winding handling below apply once.
                corners = faces.ravel()
                triangles_local = vertices[faces].astype(np.float64)
                flat_normals = _normalise(np.cross(triangles_local[:, 1] - triangles_local[:, 0],
                                                    triangles_local[:, 2] - triangles_local[:, 0]))
                vertices = vertices[corners]
                normals = np.repeat(flat_normals, 3, axis=0)
                uv = None if uv is None else uv[corners]
                faces = np.arange(len(corners), dtype=np.int32).reshape(-1, 3)
            mid = effective_material_id(entity, part)
            if uv is None and materials[mid].get("textures"):
                diagnostic = {"entity": entity["id"], "material": mid, "feature": "TEXCOORD_0", "status": "mapping-required"}
                if require_material_fidelity:
                    raise AssetError("Material fidelity preflight failed: " + _json(diagnostic))
                limits.append(diagnostic)
            matrix = Z_TO_Y if mode == "animated" or entity['id'] in preserved_transforms else Z_TO_Y @ world(entity["id"])
            vertices = np.asarray(vertices) @ matrix[:3, :3].T + matrix[:3, 3]
            normals = _vertex_normals(vertices, faces) if normals is None else _normalise(np.asarray(normals) @ np.linalg.inv(matrix[:3, :3]))
            if np.linalg.det(matrix[:3, :3]) < 0:
                faces = np.asarray(faces)[:, [0, 2, 1]]
            attributes = {"POSITION": builder.accessor(vertices, "VEC3", target=34962, bounds=True), "NORMAL": builder.accessor(normals, "VEC3", target=34962)}
            if uv is not None:
                attributes["TEXCOORD_0"] = builder.accessor(uv, "VEC2", target=34962)
            primitives.append({"attributes": attributes, "indices": builder.accessor(faces.ravel(), "SCALAR", 5125, target=34963), "mode": 4, "material": material_indices[mid], "extras": {"source_entity_id": entity["id"], "source_part_id": part.get("id")}})
            if face_normals:
                primitives[-1]['extras']['imaginery_normal_policy'] = 'geometric_face_corners'
            if actor:
                primitives[-1]['extras']['imaginery_actor_vertex_start'] = part['vertex_start']
                if actor_vertex_indices is not None:
                    primitives[-1]['extras']['imaginery_actor_vertex_indices'] = actor_vertex_indices
                    primitives[-1]['extras']['imaginery_material_coordinates_identity'] = part['material_coordinates_identity']
            triangles += len(faces)
        builder.doc["meshes"].append({"name": entity.get("name", entity["id"]), "primitives": primitives})
        node = {"name": entity.get("name", entity["id"]), "mesh": len(builder.doc["meshes"])-1, "extras": {"imaginery_entity_id": entity["id"]}}
        if mode == "animated" or entity['id'] in preserved_transforms:
            node.update(_node_trs(entity))
        node_indices[entity["id"]] = len(builder.doc["nodes"])
        builder.doc["nodes"].append(node)
        if actor:
            from .actors import export_binding
            native_actor_reports.append(export_binding(builder, actor, node_indices[entity['id']], Z_TO_Y, project_dir=project))
    if mode != 'static_snapshot' and authored.get('actor_attachments'):
        from .appearance_hair import export_attachment_channels
        export_attachment_channels(builder, authored, native_actor_reports)
    attached=set()
    for eid, index in node_indices.items():
        if index in attached:continue
        attached.add(index)
        parent = by_id[eid].get("parent") if mode == "animated" or eid in preserved_transforms else None
        if parent in node_indices:
            builder.doc["nodes"][node_indices[parent]].setdefault("children", []).append(index)
        else:
            if parent:
                raise AssetError(f"Animated GLB preflight: cannot preserve hierarchy parent {parent}")
            builder.doc["scenes"][0]["nodes"].append(index)
    if tracks:
        animation = {"name": "Imaginery native timeline", "samplers": [], "channels": []}
        seen_channels={}
        for track in tracks:
            identity=(node_indices[track['target']],track['path'])
            if identity in seen_channels:
                prior=seen_channels[identity]
                if prior['interpolation']!=track['interpolation'] or not np.array_equal(prior['times'],track['times']) or not np.allclose(prior['values'],track['values'],rtol=0,atol=1e-10):
                    raise AssetError('Imported instance primitives have conflicting transform animation')
                continue
            seen_channels[identity]=track
            sampler = len(animation["samplers"])
            animation["samplers"].append({"input": builder.accessor(track["times"], "SCALAR", bounds=True), "output": builder.accessor(track["values"], "VEC4" if track['path']=='rotation' else "VEC3"), "interpolation": track["interpolation"]})
            animation["channels"].append({"sampler": sampler, "target": {"node": node_indices[track["target"]], "path": track["path"]}})
        builder.doc.setdefault("animations", []).append(animation)
    if mode=='animated' and len(builder.doc.get('animations',[]))>1:
        if any(animation.get('extras', {}).get('imaginery_facial_composition', {}).get('loop')
               for animation in builder.doc['animations']):
            raise AssetError('Animated composed loops with other scene clips require a shared finite clock bake')
        # A consumer plays one scene-time clip; separate simultaneous clips
        # would not preserve native wrapper motion and imported skin motion.
        combined={'name':'Imaginery scene timeline','samplers':[],'channels':[]}
        library = [animation for animation in builder.doc['animations']
                   if animation.get('extras', {}).get('imaginery_motion_id')
                   and not animation.get('extras', {}).get('imaginery_facial_composition')]
        for animation in builder.doc['animations']:
            if animation in library:
                continue
            offset=len(combined['samplers']);combined['samplers'].extend(animation['samplers'])
            for channel in animation['channels']:
                value=copy.deepcopy(channel);value['sampler']+=offset;combined['channels'].append(value)
        builder.doc['animations'] = [combined] if combined['channels'] else []
        for animation in library:
            copy_animation = copy.deepcopy(animation)
            offset = len(copy_animation['samplers']); copy_animation['samplers'].extend(copy.deepcopy(combined['samplers']))
            # An alternative native body motion owns its joint channels. Keep
            # the active scene's face and entity tracks without double-writing
            # those same joints from the active composed body motion.
            alternative_targets = {(c['target']['node'], c['target']['path']) for c in copy_animation['channels']}
            for channel in combined['channels']:
                if (channel['target']['node'], channel['target']['path']) in alternative_targets:
                    continue
                value = copy.deepcopy(channel); value['sampler'] += offset; copy_animation['channels'].append(value)
            builder.doc['animations'].append(copy_animation)
    if require_material_fidelity and any(item.get("material") for item in limits):
        raise AssetError("Material fidelity preflight failed: " + _json(limits))
    extras = {"imaginery_revision": compiled_snapshot.get("revision"), "source_units": "m", "source_up_axis": "Z", "export_up_axis": "Y", "export_mode": mode,
              "preserved_animation_assets": preserved, "preserved_deformation_assets": deformation_assets,
              "native_animation_tracks": len(tracks), "composed_animation": composed_reports, "native_actor_bindings": native_actor_reports, "export_limitations": limits}
    if mode == "static_snapshot":
        extras["pose_time"] = compiled_snapshot.get("timeline", {}).get("time", 0)
    builder.doc["extras"] = extras
    report = builder.save(output_path)
    report.update(triangle_count_static=triangles, preserved_animation_assets=preserved, preserved_deformation_assets=deformation_assets,
                  native_animation_tracks=len(tracks), composed_animation=composed_reports, native_actor_bindings=native_actor_reports, export_mode=mode, limitations=limits, source_revision=compiled_snapshot.get("revision"))
    if mode == "static_snapshot":
        report["pose_time"] = extras["pose_time"]
    Path(output_path).with_suffix(".export.json").write_text(json.dumps(report, indent=2))
    return report


# Fixed per imported module, so a running process reports its own implementation.
_IMPORTER_IMPLEMENTATION_HASH = _hash(Path(__file__).read_text().split("\nclass _GLB:\n", 1)[0].encode() + Path(__file__).with_name("meshes.py").read_bytes())

"""Deterministic native geometry guides for temporal reconstruction.

These are pixel-centre, central-aperture primary intersections at an evaluated
source time, before lens/display warping.  They are not averaged radiance AOVs.
``motion_valid`` establishes surface correspondence, not previous visibility;
the temporal consumer must check previous depth, identity, normal and coverage.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from . import renderer as R


_PREVIOUS_SIGNATURES = OrderedDict()
_CAPTURED_RECORDS = OrderedDict()
_CHUNK_PIXELS = 131072
_DEFORMATION_KEYS = {"skin", "skinning", "skeleton", "deform", "deformation",
                     "morph", "morph_weights", "blend_shapes", "vertex_animation"}


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def _stable_id(token):
    # Full source identities are retained in _meta and collisions are checked
    # across both snapshots.  Integers never depend on native pointer order.
    return (int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(),
                           "little") & 0x7fffffffffffffff) or 1


def _snapshot_key(snapshot, project_dir):
    return (str(Path(project_dir).resolve()),
            hashlib.sha256(_canonical(snapshot).encode("utf-8")).hexdigest())


def _world_transforms(snapshot):
    entities = {str(e["id"]): e for e in snapshot.get("entities", [])}
    transforms, visible = {}, {}

    def resolve(eid, active=()):
        if eid in transforms:
            return transforms[eid]
        if eid in active:
            raise R.RendererError("Entity parent cycle in motion guides")
        if eid not in entities:
            raise R.RendererError("Unknown parent ID in motion guides: " + eid)
        e = entities[eid]
        matrix = np.asarray(R._transform(e).matrix, dtype=np.float64)
        parent = e.get("parent")
        if parent:
            parent = str(parent)
            matrix = resolve(parent, (*active, eid)) @ matrix
        transforms[eid] = matrix
        visible[eid] = bool(e.get("visible", True)) and (visible[parent] if parent else True)
        return matrix

    for eid in entities:
        resolve(eid)
    return transforms, visible


def _file_signature(project_dir, path):
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = Path(project_dir) / p
    p = p.resolve()
    stat = p.stat()
    return [str(p), stat.st_size, stat.st_mtime_ns]


def _records(snapshot, project_dir):
    transforms, visible = _world_transforms(snapshot)
    records = {}
    part_count = 0
    for entity in snapshot.get("entities", []):
        eid = str(entity["id"])
        if not visible[eid]:
            continue
        geometry = entity.get("geometry", {}) or {}
        parts = [p for p in geometry.get("parts", []) if p.get("path")] or [None]
        # A path is a valid fallback identity only when unique within an entity.
        paths = [p.get("path") for p in parts if p is not None]
        for part in parts:
            pid = str(part.get("id", part.get("part_id", part_count))) if part else None
            native_id = json.dumps([eid, pid], ensure_ascii=False, separators=(",", ":"))
            path = (part or geometry).get("path")
            explicit_id = part is None or "id" in part or "part_id" in part
            identity_ok = explicit_id or paths.count(path) == 1
            identity = ["entity", eid, pid if explicit_id else {"source_path": path}]
            token = _canonical(identity)
            mid = (part.get("material") if part else None) or entity.get("material")
            deformation = bool(_DEFORMATION_KEYS.intersection(entity) or
                               _DEFORMATION_KEYS.intersection(geometry))
            signature = _canonical({"kind": "mesh" if part else entity.get("kind", "box"),
                                    "params": entity.get("params", {}),
                                    "geometry": part or geometry,
                                    "source_file": _file_signature(project_dir, path)})
            record = {"token": token, "object_id": _stable_id(token), "entity_id": eid,
                      "part_id": pid if explicit_id else None, "material_id": mid,
                      "world": transforms[eid], "signature": signature,
                      "correspondence_supported": identity_ok and not deformation,
                      "identity_source": "source ID" if explicit_id else "unique source path",
                      "deformation_unsupported": deformation}
            if native_id in records:
                raise R.RendererError("Duplicate native part identity in motion guides: " + native_id)
            records[native_id] = record
            part_count += 1
    # Area emitters are native geometric surfaces too.  Keep their identities
    # separate from scene entities, but do not claim a material correspondence.
    for index, light in enumerate(snapshot.get("lights", [])):
        if not light.get("enabled", True) or light.get("type", "area") != "area":
            continue
        lid = str(light.get("id", f"light-{index}"))
        native_id = json.dumps(["light", lid], separators=(",", ":"))
        token = _canonical(["area_light", lid])
        if native_id in records:
            raise R.RendererError("Ambiguous entity/emitter native identity: " + native_id)
        records[native_id] = {"token": token, "object_id": _stable_id(token),
                              "entity_id": None, "part_id": None, "light_id": lid,
                              "material_id": None, "world": np.eye(4),
                              "signature": _canonical(light),
                              "correspondence_supported": False,
                              "identity_source": "area light source ID"}
    return records


def _camera_frame(camera):
    origin = np.asarray(camera.get("position", [5, -7, 3]), dtype=np.float64)
    target = np.asarray(camera.get("target", [0, 0, 1]), dtype=np.float64)
    up = np.asarray(camera.get("up", [0, 0, 1]), dtype=np.float64)
    forward = target - origin
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    vertical = np.cross(right, forward)
    return origin, right, vertical, forward


def _project(points, camera, width, height):
    """Project native perspective central rays; output x+.5/y+.5 pixels."""
    origin, right, up, forward = _camera_frame(camera)
    delta = points - origin
    z = delta @ forward
    tan_y = math.tan(math.radians(float(camera.get("fov", 50))) * .5)
    safe_z = np.maximum(z, np.finfo(np.float32).tiny)
    uv = np.empty((len(points), 2), dtype=np.float64)
    uv[:, 0] = width * .5 + (delta @ right) * height / (2 * tan_y * safe_z)
    uv[:, 1] = height * .5 - (delta @ up) * height / (2 * tan_y * safe_z)
    near, far = float(camera.get("near_clip", .01)), float(camera.get("far_clip", 10000))
    valid = np.isfinite(uv).all(axis=1) & (z >= near) & (z <= far)
    # Native intersections use float32. Permit only sub-millipixel rounding
    # at the outer pixel centres, then clamp those numerical overshoots.
    epsilon = 1e-4
    valid &= (uv[:, 0] >= .5 - epsilon) & (uv[:, 0] <= width - .5 + epsilon)
    valid &= (uv[:, 1] >= .5 - epsilon) & (uv[:, 1] <= height - .5 + epsilon)
    uv[:, 0] = np.clip(uv[:, 0], .5, width - .5)
    uv[:, 1] = np.clip(uv[:, 1], .5, height - .5)
    return uv, np.linalg.norm(delta, axis=1), z, valid


def _normalise(normals):
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return np.divide(normals, np.maximum(length, 1e-20))


def _project_directions(directions, camera, width, height):
    """Sky history depends on orientation/FOV, never on camera translation."""
    _, right, up, forward = _camera_frame(camera)
    z = directions @ forward
    scale = height / (2 * math.tan(math.radians(float(camera.get("fov", 50))) * .5))
    denominator = np.maximum(z, 1e-20)
    uv = np.stack((width * .5 + (directions @ right) * scale / denominator,
                   height * .5 - (directions @ up) * scale / denominator), axis=1)
    valid = (np.isfinite(uv).all(axis=1) & (z > 0)
             & (uv[:, 0] >= .5 - 1e-4) & (uv[:, 0] <= width - .5 + 1e-4)
             & (uv[:, 1] >= .5 - 1e-4) & (uv[:, 1] <= height - .5 + 1e-4))
    uv[:, 0] = np.clip(uv[:, 0], .5, width - .5)
    uv[:, 1] = np.clip(uv[:, 1], .5, height - .5)
    return np.where(valid[:, None], uv, 0), valid


@R._serialized_native_render
def capture_guides(snapshot, previous_snapshot, project_dir, width, height, settings=None, *, resolve_only=False):
    """Capture native geometry and affine correspondence, without rendering light.

    Input snapshots must already have timeline/geometry/fields evaluated.  The
    current scene uses the beauty settings and cache; no guide-only integrator,
    film or AOV setting invalidates it.  LuxCore beauty uses an explicitly
    recorded Mitsuba CPU guide query; Mitsuba beauty retains its selected device.
    """
    started = time.perf_counter()
    s = R._settings(snapshot, dict(settings or {}, width=int(width), height=int(height)))
    width, height = s["width"], s["height"]
    from .devices import select_backend
    beauty_selection = select_backend(s)
    selection = beauty_selection if beauty_selection["backend"] == "mitsuba" else {
        "variant": "llvm_ad_rgb", "device_type": "cpu", "device_index": None,
        "backend": "mitsuba", "label": "CPU geometry guides for LuxCore beauty"}
    mi, dr = R._runtime(selection)
    scene, audit, _ = R._render_scene(snapshot, project_dir, s)
    build_seconds = time.perf_counter() - started
    records = _records(snapshot, project_dir)
    previous_key = _snapshot_key(previous_snapshot, project_dir) if previous_snapshot is not None else None
    previous = (_CAPTURED_RECORDS.get(previous_key) or _records(previous_snapshot, project_dir)
                if previous_snapshot is not None else {})
    previous_by_token = {r["token"]: r for r in previous.values()}
    # Preserve the geometry fingerprint that actually generated the prior
    # guides.  A mutable file at the same source path cannot inherit history.
    prior_signatures = (_PREVIOUS_SIGNATURES.get(_snapshot_key(previous_snapshot, project_dir), {})
                        if previous_snapshot is not None else {})
    ids = {}
    for record in [*records.values(), *previous.values()]:
        ident, token = record["object_id"], record["token"]
        if ident in ids and ids[ident] != token:
            raise R.RendererError("Stable motion-guide ID collision")
        ids[ident] = token
    materials = snapshot.get("materials", {})
    registry = []
    # Share the native scene's content/lifetime boundary. Re-decoding mapped
    # roughness textures at every camera-only frame dominated guide capture.
    # Asset/material edits replace this cache; native cleanup destroys it too.
    guide_texture_cache = R._RENDER_CACHE.setdefault("guide_texture_cache", {})
    rejected = {}
    for shape in scene.shapes():
        native_id = shape.id()
        record = records.get(native_id)
        if record is None:
            raise R.RendererError("Native shape is missing source identity: " + native_id)
        prev = previous_by_token.get(record["token"])
        prior_signature = prior_signatures.get(record["token"], prev["signature"] if prev else None)
        reason = None
        if prev is None:
            reason = "no previous source part"
        elif not record["correspondence_supported"] or not prev["correspondence_supported"]:
            reason = "unsupported deformation, ambiguous part or emitter"
        elif record["signature"] != prior_signature:
            reason = "changed source geometry or file fingerprint"
        elif record["material_id"] != prev["material_id"]:
            reason = "changed material assignment"
        if reason:
            rejected[record["token"]] = reason
        else:
            record["to_previous"] = prev["world"] @ np.linalg.inv(record["world"])
            record["normal_to_previous"] = np.linalg.inv(record["to_previous"][:3, :3]).T
        mid = record["material_id"]
        material = materials.get(mid, {})
        kind = material.get("type", "diffuse" if mid is None else "principled")
        # Scalar fallback remains conservative when a wrapper does not expose
        # its roughness attribute. Native attributes take precedence per hit.
        record["roughness_fallback"] = (0.0 if material.get("textures", {}).get("roughness")
                                        else float(material.get("roughness", .4)))
        if material.get("textures", {}).get("roughness") and kind not in {"diffuse", "emissive", "hair"}:
            # Native wrappers generally do not expose a roughness attribute.
            # Evaluate the same mapped parameter instead of treating all mapped
            # sand, asphalt and rock as perfectly smooth reflective surfaces.
            record["roughness_texture"] = R._texture(material, "roughness", project_dir,
                max(.001, float(material.get("roughness", .4))), guide_texture_cache)
        if kind in {"diffuse", "emissive"}:
            record["roughness_fallback"] = 1.0
        metal = float(material.get("metallic", 1 if kind == "metal" else 0))
        if material.get("textures", {}).get("metallic"):
            metal = 1.0
        # This is a conservative reflection/transmission risk guide, not the
        # measured proportion of reflected radiance in the beauty image.
        ior = float(material.get("ior", 1.333 if kind == "water" else 1.5))
        fresnel = ((ior - 1) / (ior + 1)) ** 2
        record["reflectivity"] = min(1.0, max(metal, float(material.get("transmission", 0)),
                                            float(material.get("clearcoat", 0)),
                                            1.0 if kind in {"glass", "water", "skin", "hair"} else
                                            0.0 if kind in {"diffuse", "emissive"} else fresnel))
        record["material_integer"] = _stable_id(_canonical(["material", mid])) if mid is not None else 0
        pointer = int(dr.reinterpret_array(mi.UInt32, mi.ShapePtr(shape))[0])
        registry.append((pointer, record))
    pointers = np.asarray([p for p, _ in registry], dtype=np.uint32)
    sorted_order = np.argsort(pointers)
    sorted_pointers = pointers[sorted_order]
    pixel_count = width * height
    arrays = {name: np.zeros((pixel_count, channels), dtype=np.float32) for name, channels in
              (("world_position", 3), ("normal", 3), ("shading_normal", 3), ("albedo", 3),
               ("prev_world_position", 3), ("prev_normal", 3), ("prev_uv", 2),
               ("background_prev_uv", 2))}
    arrays.update({name: np.zeros(pixel_count, dtype=np.float32) for name in
                   ("depth", "prev_depth", "roughness", "reflectivity", "surface_opacity", "coc_radius", "motion_length")})
    arrays.update({name: np.zeros(pixel_count, dtype=np.int64) for name in ("object_id", "material_id")})
    arrays.update({name: np.zeros(pixel_count, dtype=bool) for name in
                   ("geometry_valid", "motion_valid", "background_motion_valid")})
    camera = snapshot.get("camera", {})
    origin, _, _, forward = _camera_frame(camera)
    aperture = float(camera.get("aperture_radius", 0))
    focus = float(camera.get("focus_distance", np.linalg.norm(np.asarray(camera.get("target", [0, 0, 1])) - origin)))
    focal_pixels = height / (2 * math.tan(math.radians(float(camera.get("fov", 50))) * .5))
    sensor = scene.sensors()[0]
    # Native sh_normal is BSDF.sh_frame(si).n, which can differ from
    # si.sh_frame.n for bump/normal wrappers. That method is not exposed by
    # Mitsuba 3.9.1's Python bindings. An AOV-only native integrator evaluates
    # the exact same operation on our deterministic ray without light transport.
    shading_aov = None if resolve_only else mi.load_dict({"type": "aov", "aovs": "guide:sh_normal"})
    guide_sampler = None if resolve_only else mi.load_dict({"type": "independent", "sample_count": 1})
    query_start = time.perf_counter()
    for start in range(0, pixel_count, _CHUNK_PIXELS):
        end = min(pixel_count, start + _CHUNK_PIXELS)
        index = np.arange(start, end, dtype=np.int64)
        u = (index % width + .5).astype(np.float32) / width
        v = (index // width + .5).astype(np.float32) / height
        ray, _ = sensor.sample_ray_differential(0.0, .5, mi.Point2f(mi.Float(u), mi.Float(v)), mi.Point2f(.5, .5))
        si = scene.ray_intersect(ray)
        hit = si.is_valid()
        bsdf = si.bsdf(ray)
        native_albedo = mi.Color3f(0) if resolve_only else bsdf.eval_diffuse_reflectance(si, hit)
        native_null = bsdf.eval_null_transmission(si, hit)
        native_roughness = bsdf.eval_attribute_1("roughness", si, hit)
        roughness_known = bsdf.has_attribute("roughness") & hit
        if resolve_only:
            native_shading = [si.n.x, si.n.y, si.n.z]
        else:
            guide_sampler.seed(0, end - start)
            _, _, native_shading = shading_aov.sample(scene, guide_sampler, ray, None, True)
        dr.eval(si.p, si.n, si.shape, hit, native_albedo, native_null, native_roughness, roughness_known,
                *native_shading)
        points = np.asarray(si.p, dtype=np.float32).T.copy()
        normals = _normalise(np.asarray(si.n, dtype=np.float32).T)
        shading_normals = _normalise(np.asarray(native_shading, dtype=np.float32).T)
        valid = np.asarray(hit, dtype=bool).copy()
        native_ids = np.asarray(dr.reinterpret_array(mi.UInt32, si.shape), dtype=np.uint32)
        valid &= np.isfinite(points).all(axis=1) & np.isfinite(normals).all(axis=1)
        points[~valid] = 0
        normals[~valid] = 0
        shading_normals[~valid] = 0
        arrays["world_position"][start:end] = points
        arrays["normal"][start:end] = normals
        arrays["shading_normal"][start:end] = shading_normals
        arrays["geometry_valid"][start:end] = valid
        if previous_snapshot is not None:
            directions = _normalise(np.asarray(ray.d, dtype=np.float32).T)
            sky_uv, sky_valid = _project_directions(directions,
                previous_snapshot.get("camera", {}), width, height)
            sky_valid &= ~valid
            arrays["background_prev_uv"][start:end] = np.where(sky_valid[:, None], sky_uv, 0)
            arrays["background_motion_valid"][start:end] = sky_valid
        arrays["depth"][start:end] = np.where(valid, np.linalg.norm(points - origin, axis=1), 0)
        albedo = (np.zeros((end - start, 3), np.float32) if resolve_only else
                  np.nan_to_num(np.asarray(native_albedo, dtype=np.float32).T, nan=0, posinf=0, neginf=0))
        albedo[~valid] = 0
        arrays["albedo"][start:end] = np.clip(albedo, 0, 1)
        null = np.asarray(native_null, dtype=np.float32).T
        arrays["surface_opacity"][start:end] = np.where(valid, np.clip(1 - np.max(null, axis=1), 0, 1), 0)
        native_r = np.asarray(native_roughness, dtype=np.float32)
        known_r = np.asarray(roughness_known, dtype=bool) & np.isfinite(native_r)
        if aperture:
            z = (points - origin) @ forward
            arrays["coc_radius"][start:end] = np.where(valid,
                aperture * focal_pixels * np.abs(1 / focus - 1 / np.maximum(z, 1e-20)), 0)
        # Group by exact native pointer IDs, then map through immutable source
        # identities. No float AOV or per-pixel Python pointer dereference.
        for pointer in np.unique(native_ids[valid]):
            location = np.searchsorted(sorted_pointers, pointer)
            if location >= len(sorted_pointers) or sorted_pointers[location] != pointer:
                raise R.RendererError("Unregistered native shape in primary guides")
            record = registry[int(sorted_order[location])][1]
            local = np.flatnonzero(valid & (native_ids == pointer))
            absolute = local + start
            arrays["object_id"][absolute] = record["object_id"]
            arrays["material_id"][absolute] = record["material_integer"]
            arrays["roughness"][absolute] = np.clip(np.where(known_r[local], native_r[local],
                                                            record["roughness_fallback"]), 0, 1)
            if "roughness_texture" in record:
                selected = mi.Bool(valid & (native_ids == pointer))
                mapped = record["roughness_texture"].eval_1(si, selected)
                dr.eval(mapped)
                mapped_values = np.asarray(mapped, dtype=np.float32)
                arrays["roughness"][absolute] = np.clip(mapped_values[local], .001, 1)
            arrays["reflectivity"][absolute] = record["reflectivity"]
            if "to_previous" not in record:
                continue
            matrix = record["to_previous"]
            previous_points = points[local].astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3]
            previous_normals = _normalise(normals[local].astype(np.float64) @ record["normal_to_previous"].T)
            uv, depth, _, in_view = _project(previous_points, previous_snapshot.get("camera", {}), width, height)
            # Small native-float projection error on the outer pixel centre
            # cannot establish visibility outside the previous image.
            arrays["prev_uv"][absolute] = np.where(in_view[:, None], uv, 0)
            arrays["prev_world_position"][absolute] = np.where(in_view[:, None], previous_points, 0)
            arrays["prev_depth"][absolute] = np.where(in_view, depth, 0)
            arrays["prev_normal"][absolute] = np.where(in_view[:, None], previous_normals, 0)
            arrays["motion_valid"][absolute] = in_view
            current_uv = np.stack((absolute % width + .5, absolute // width + .5), axis=1)
            arrays["motion_length"][absolute] = np.where(in_view, np.linalg.norm(uv - current_uv, axis=1), 0)
    dr.sync_thread()
    key = _snapshot_key(snapshot, project_dir)
    _PREVIOUS_SIGNATURES[key] = {r["token"]: r["signature"] for r in records.values()}
    _PREVIOUS_SIGNATURES.move_to_end(key)
    while len(_PREVIOUS_SIGNATURES) > 4:
        _PREVIOUS_SIGNATURES.popitem(last=False)
    # Retain only source records, never native texture objects whose lifetime
    # belongs to renderer.release_native_resources().
    _CAPTURED_RECORDS[key] = {token: {k: v for k, v in record.items() if k != "roughness_texture"}
                              for token, record in records.items()}
    _CAPTURED_RECORDS.move_to_end(key)
    while len(_CAPTURED_RECORDS) > 4:
        _CAPTURED_RECORDS.popitem(last=False)
    result = {name: value.reshape((height, width) + value.shape[1:]) for name, value in arrays.items()}
    result["_meta"] = {
        "method": "native deterministic central-aperture pixel-centre primary ray intersections",
        "guide_backend": "Mitsuba " + mi.variant(), "beauty_backend": beauty_selection["backend"],
        "camera_fov_axis": "vertical", "coordinate_space": "unwarped native film; source world metres",
        "pixel_coordinates": "pixel centres x+0.5,y+0.5; subtract 0.5 for array interpolation",
        "depth_metric": "Euclidean distance from camera origin, metres; misses are zero",
        "near_clip_policy": "native perspective sensor axial near/far clipping; previous projection uses axial clipping",
        "normal_source": "native geometric world normal; affine inverse-transpose previous normal",
        "shading_normal_source": ("not used in final-image resolve; geometric normal retained" if resolve_only else
            "native AOV-only sh_normal query: exact BSDF.sh_frame(si).n including bump/normal wrappers; native BSDF-frame semantics, not assumed si.sh_frame.n; no light transport"),
        "primary_intersections_per_pixel": 1 if resolve_only else 2,
        "albedo_source": ("not used in final-image resolve; zero placeholder" if resolve_only else
            "native per-hit BSDF eval_diffuse_reflectance, including source textures"),
        "resolve_only": bool(resolve_only),
        "roughness_source": "native roughness attribute, exact source roughness texture including UV/factor, or scalar fallback",
        "reflectivity_meaning": "0..1 conservative reflection/transmission risk, max of metallic, transmission, clearcoat and dielectric F0; glass/water/skin/hair=1; diffuse=0; not measured specular radiance fraction",
        "surface_opacity_source": "1 - max native eval_null_transmission; first-surface correspondence risk only, not beauty film alpha; no alpha traversal",
        "alpha_policy": "no alpha array: native beauty includes background and is not premultiplied by material surface opacity",
        "coc_radius": "central-depth thin-lens circle radius in output pixels",
        "background_policy": "world position/depth zero; separate camera-direction reprojection; history requires previous miss and unchanged environment context",
        "visibility_policy": "motion_valid proves correspondence and in-frame projection only; consumer must reject occlusion with previous guides",
        "source_geometry_validation": "evaluated geometry/params plus resolved file size and modification timestamp; prior captured signatures retained",
        "scene_cache": audit.get("scene_cache", {}),
        "objects": {str(r["object_id"]): {k: r[k] for k in
                    ("token", "entity_id", "part_id", "material_id", "identity_source")} for r in records.values()},
        "rejected_correspondences": rejected,
        "valid_geometry_pixels": int(np.count_nonzero(result["geometry_valid"])),
        "valid_motion_pixels": int(np.count_nonzero(result["motion_valid"])),
        "array_bytes": sum(a.nbytes for a in arrays.values()),
        "timing": {"build_seconds": build_seconds, "query_and_projection_seconds": time.perf_counter() - query_start,
                   "total_seconds": time.perf_counter() - started}}
    return result

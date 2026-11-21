"""LuxCore native path tracing for vendor OpenCL GPUs and a CPU reference mode.

This adapter consumes the same prepared, metre-scale source snapshot as Mitsuba.
It translates geometry, PBR textures, optics and interior volumes to LuxCore;
it does not render a raster preview or reuse an existing image. Material models
that differ between the two renderers are identified in the scene audit.
"""
from __future__ import annotations

from array import array
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time

import numpy as np

from .devices import DeviceError, select_backend
from .file_io import read_text

_LUX = None
_LOCK = threading.RLock()


def _runtime():
    global _LUX
    if _LUX is None:
        try:
            # The Linux wheel loads TBB's allocator proxy with RTLD_GLOBAL.
            # Load the geometry/image extensions first so a later SciPy import
            # cannot bind allocation and deallocation to different libraries.
            # Importing Mitsuba here does not initialize a JIT variant or GPU.
            import trimesh
            import mitsuba
            import pyluxcore
        except ImportError as exc:
            raise DeviceError("LuxCore is not installed. Install the pinned pyluxcore package for this Python version.") from exc
        pyluxcore.Init()
        _LUX = pyluxcore
    return _LUX


def _properties(values):
    lux = _runtime()
    props = lux.Properties()
    for name, value in values.items():
        if isinstance(value, np.ndarray):
            value = value.ravel().tolist()
        if isinstance(value, np.generic):
            value = value.item()
        props.Set(lux.Property(name, value if isinstance(value, (list, tuple)) else [value]))
    return props


def _identifier(prefix, value):
    return prefix + hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:24]


def _write_exr(path, pixels, channels=None):
    # Bitmap is the backend-independent image I/O class. No Mitsuba variant,
    # scene, JIT backend or GPU context is initialized by these calls.
    import mitsuba as mi
    pixels = np.ascontiguousarray(pixels, dtype=np.float32)
    bitmap = (mi.Bitmap(pixels, mi.Bitmap.PixelFormat.MultiChannel, channel_names=channels)
              if channels else mi.Bitmap(pixels))
    bitmap.write(str(path))


class SceneAdapter:
    def __init__(self, snapshot, project_dir, output_dir, settings):
        from .renderer import RendererError, UnsupportedFeature
        self.Error, self.Unsupported = RendererError, UnsupportedFeature
        self.source = snapshot
        self.project = Path(project_dir).resolve()
        self.output = Path(output_dir).resolve()
        self.settings = settings
        self.lux = _runtime()
        self.scene = self.lux.Scene()
        self.values = {}
        self.texture_count = 0
        self.converted_images = {}
        self.audit = {"coordinate_system": "metres, right handed, Z up",
            "rotation_order": "local X then Y then Z, degrees", "camera_fov_axis": "vertical",
            "materials": {}, "shapes": {}, "lights": {}, "shape_index_mapping": [],
            "adapter": "Imaginery LuxCore scene adapter v1", "renderer_equivalence":
            "physical scene parameters retained; native BSDF parameterizations differ and are recorded per material"}

    def number(self, value, name, low=None, high=None):
        from .renderer import _number
        return _number(value, name, low, high)

    def vector(self, value, size=3, name="vector", default=None):
        from .renderer import _vec
        return _vec(value, size, name, default)

    def asset(self, path):
        from .renderer import _asset
        return _asset(self.project, path)

    def put(self, prefix, values):
        self.values.update({prefix + "." + key: value for key, value in values.items()})

    def texture_node(self, kind, **arguments):
        name = "texture_" + str(self.texture_count)
        self.texture_count += 1
        self.put("scene.textures." + name, {"type": kind, **arguments})
        return name

    def linear_image(self, filename, color_space):
        """Decode exact sRGB before rendering; don't approximate it by gamma 2.2."""
        key = (str(filename), color_space)
        if key in self.converted_images:
            return self.converted_images[key]
        import mitsuba as mi
        bitmap = mi.Bitmap(str(filename))
        # Mitsuba's bitmap conversion understands the file's channel layout;
        # linear=False gives raw encoded values, followed by explicit source decoding.
        bitmap.set_srgb_gamma(False)
        pixels = np.asarray(bitmap.convert(mi.Bitmap.PixelFormat.RGB, mi.Struct.Type.Float32, False))
        if not np.isfinite(pixels).all():
            raise self.Error(f"Texture contains nonfinite values: {filename}")
        if color_space == "srgb":
            pixels = np.where(pixels <= .04045, pixels / 12.92, ((pixels + .055) / 1.055) ** 2.4)
        folder = self.output / "luxcore-textures"
        folder.mkdir(exist_ok=True)
        digest = hashlib.sha256(Path(filename).read_bytes() + color_space.encode()).hexdigest()[:24]
        destination = folder / (digest + ".exr")
        if not destination.exists():
            _write_exr(destination, pixels)
        self.converted_images[key] = str(destination)
        return str(destination)

    def texture(self, material, channel, fallback):
        spec = material.get("textures", {}).get(channel)
        if not spec:
            return fallback
        if isinstance(spec, str):
            spec = {"path": spec}
        if not isinstance(spec, dict) or not spec.get("path"):
            raise self.Error(f"Texture {channel} requires a path")
        allowed = {"path", "uv_scale", "uv_offset", "uv_rotation", "filter", "wrap", "color_space",
                   "sha256", "normal_convention", "normal_source_sha256"}
        if set(spec) - allowed:
            raise self.Unsupported(f"Unsupported texture properties: {sorted(set(spec) - allowed)}")
        filename = self.asset(spec["path"])
        color = channel in {"base_color", "emission"}
        default_space = "srgb" if color and Path(filename).suffix.lower() not in {".exr", ".hdr"} else "linear"
        space = str(spec.get("color_space", default_space)).lower()
        if space not in {"linear", "srgb"} or (not color and space != "linear"):
            raise self.Error(f"Invalid color space for {channel}: {space}")
        wrapping = spec.get("wrap", "repeat")
        if wrapping not in {"repeat", "clamp", "black", "white"}:
            raise self.Unsupported(f"LuxCore does not implement source texture wrap={wrapping}")
        filtering = spec.get("filter", "bilinear")
        if filtering not in {"bilinear", "nearest"}:
            raise self.Unsupported(f"Unsupported source texture filter: {filtering}")
        scale = self.vector(spec.get("uv_scale"), 2, "UV scale", material.get("texture_scale", [1, 1]))
        offset = self.vector(spec.get("uv_offset"), 2, "UV offset", material.get("texture_offset", [0, 0]))
        name = self.texture_node("imagemap", file=self.linear_image(filename, space), gamma=1.0,
            storage="float", wrap=wrapping, filter="linear" if filtering == "bilinear" else "nearest")
        self.put("scene.textures." + name, {"mapping.type": "uvmapping2d", "mapping.uvscale": scale,
            "mapping.uvdelta": offset, "mapping.rotation": -float(spec.get("uv_rotation", 0)),
            "mapping.centerrotation": False})
        if channel in {"base_color", "roughness", "metallic", "opacity"}:
            factor = material.get("texture_factors", {}).get(channel, 1)
            gain = (self.vector(factor, name=f"{channel} texture factor") if isinstance(factor, (list, tuple))
                    else [self.number(factor, f"{channel} texture factor", 0)] * 3)
            if min(gain) < 0 or (channel != "base_color" and len(set(gain)) != 1):
                raise self.Error(f"Invalid texture factor for {channel}")
            name = self.texture_node("scale", texture1=name, texture2=gain)
            name = self.texture_node("clamp", texture=name, min=.001 if channel == "roughness" else 0., max=1.)
        return name

    def volume(self, material, native_name, ior):
        record = material.get("medium")
        if not record and material.get("type") != "skin":
            return None
        from .renderer import _medium
        _, report = _medium(record, material.get("type"))
        extinction = np.asarray(report["sigma_t_inverse_metres"])
        albedo = np.asarray(report["albedo"])
        name = native_name + "_volume"
        self.put("scene.volumes." + name, {"type": "homogeneous", "ior": ior,
            "absorption": (extinction * (1 - albedo)).tolist(), "scattering": (extinction * albedo).tolist(),
            "asymmetry": [report["g"]] * 3, "multiscattering": True, "priority": 0})
        return name, report

    def material(self, mid, material):
        if material.get("fields"):
            raise self.Unsupported(f"Material {mid} has unevaluated fields; prepare the source snapshot first")
        if material.get("layers") or material.get("displacement"):
            raise self.Unsupported("Custom layers and true displacement require compiled source geometry")
        known = {"base_color", "roughness", "metallic", "normal", "bump", "opacity", "emission"}
        if set(material.get("textures", {})) - known:
            raise self.Unsupported(f"Unsupported texture layers on material {mid}")
        factors = material.get("texture_factors", {})
        if not isinstance(factors, dict) or set(factors) - {"base_color", "roughness", "metallic", "opacity"}:
            raise self.Unsupported(f"Unsupported texture factors on material {mid}")
        kind = material.get("type", "principled")
        native = material.get("native", {})
        allowed_native = {"clearcoat_gloss", "sheen_tint", "spec_tint", "specular", "bump_scale", "two_sided",
            "ext_ior", "diff_trans", "emission_strength", "epidermal_weight"}
        if kind == "hair":
            raise self.Unsupported("LuxCore has no equivalent of the Mitsuba pigment-based longitudinal/azimuthal hair BSDF. Select Mitsuba CPU/CUDA for this source hair material.")
        if set(native) - allowed_native:
            raise self.Unsupported(f"LuxCore does not implement native material properties {sorted(set(native) - allowed_native)}")
        name = _identifier("mat_", mid)
        prefix = "scene.materials." + name
        report = {"source_id": mid, "source_type": kind, "parameterization": "LuxCore native PBR, not full OpenPBR",
            "texture_factors": copy.deepcopy(factors), "field_manifest": material.get("field_manifest")}
        param = lambda key, default: native.get(key, material.get(key, default))
        default_color = [1, 1, 1] if kind in {"skin", "glass", "water"} else [.5, .5, .5]
        from .renderer import _rgb
        raw_base = material.get("base_color", default_color)
        _rgb(raw_base)
        base = self.texture(material, "base_color", raw_base)
        roughness = self.number(material.get("roughness", .4), "roughness", 0, 1)
        rough = self.texture(material, "roughness", max(.001, roughness))
        opacity = self.texture(material, "opacity", self.number(material.get("opacity", 1), "opacity", 0, 1))
        ior = self.number(material.get("ior", 1.333 if kind == "water" else 1.4 if kind == "skin" else 1.5), "IOR", 1.00001, 10)
        exterior = self.number(param("ext_ior", 1.), "exterior IOR", 1.)
        specular = self.number(param("specular", ((ior - 1) / (ior + 1)) ** 2 / .08), "specular", 0)
        disney = {"type": "disney", "basecolor": base, "roughness": rough, "specular": specular,
            "metallic": self.texture(material, "metallic", self.number(material.get("metallic", 1 if kind == "metal" else 0), "metallic", 0, 1)),
            "anisotropic": self.number(material.get("anisotropic", 0), "anisotropic", 0, 1),
            "clearcoat": self.number(material.get("clearcoat", 0), "clearcoat", 0, 1),
            "clearcoatgloss": self.number(param("clearcoat_gloss", .8), "clearcoat gloss", 0, 1),
            "sheen": self.number(material.get("sheen", 0), "sheen", 0, 1),
            "sheentint": self.number(param("sheen_tint", 0), "sheen tint", 0, 1),
            "speculartint": self.number(param("spec_tint", 0), "specular tint", 0, 1)}
        glass = {"type": "roughglass", "kr": [1, 1, 1], "kt": base, "interiorior": ior,
                 "exteriorior": exterior, "uroughness": rough, "vroughness": rough}
        transmission = self.number(material.get("transmission", 0), "transmission", 0, 1)
        if kind in {"principled", "metal"}:
            if transmission:
                reflection, boundary = name + "_reflection", name + "_boundary"
                self.put("scene.materials." + reflection, disney)
                self.put("scene.materials." + boundary, glass)
                surface = {"type": "mix", "material1": reflection, "material2": boundary, "amount": transmission}
                report["transmission_mapping"] = "energy-conserving Disney reflection / rough dielectric mixture; LuxCore does not share Mitsuba's principled sampling model"
            else:
                surface = disney
        elif kind in {"diffuse", "emissive"}:
            surface = {"type": "matte", "kd": base}
        elif kind in {"glass", "water"}:
            surface = glass
            report["roughness_mapping"] = "source roughness mapped to LuxCore native isotropic rough dielectric; native distribution differs from Mitsuba GGX"
        elif kind == "skin":
            boundary, epidermis = name + "_boundary", name + "_epidermis"
            glass["kt"] = [1, 1, 1]
            disney["metallic"] = 0
            self.put("scene.materials." + boundary, glass)
            self.put("scene.materials." + epidermis, disney)
            weight = self.number(param("epidermal_weight", .65), "epidermal weight", 0, 1)
            surface = {"type": "mix", "material1": boundary, "material2": epidermis, "amount": weight}
            report["skin_model"] = {"name": "rough epidermal and dielectric-volume mixture", "epidermal_weight": weight,
                "calibrated_anatomical_bssrdf": False}
        elif kind == "leaf":
            diffuse_transmission = self.number(param("diff_trans", .55), "diffuse transmission", 0, 2) / 2
            reflected = self.texture_node("scale", texture1=base, texture2=1 - diffuse_transmission)
            transmitted = self.texture_node("scale", texture1=base, texture2=diffuse_transmission)
            surface = {"type": "glossytranslucent", "kd": reflected, "kt": transmitted,
                "ks": [1, 1, 1], "ks_bf": [1, 1, 1], "index": ior, "index_bf": ior,
                "uroughness": rough, "vroughness": rough, "uroughness_bf": rough, "vroughness_bf": rough}
            if transmission:
                sheet, boundary = name + "_sheet", name + "_boundary"
                self.put("scene.materials." + sheet, surface)
                self.put("scene.materials." + boundary, dict(glass, type="archglass"))
                surface = {"type": "mix", "material1": sheet, "material2": boundary, "amount": transmission}
            report["model"] = "thin diffuse reflecting/transmitting sheet with rough Fresnel surface reflection on both sides; diffuse transmission weight = source diff_trans / 2"
        else:
            raise self.Unsupported(f"Unsupported source material type: {kind}")
        if material.get("medium") and kind not in {"glass", "water", "skin"}:
            raise self.Unsupported("Interior media require glass, water or skin boundaries")
        volume = self.volume(material, name, ior)
        if volume:
            surface["volume.interior"] = volume[0]
            report["medium"] = volume[1]
            if self.settings["integrator"] != "volpath":
                raise self.Error("Scene contains participating media; select volpath")
            if kind == "skin":
                self.values["scene.materials." + name + "_boundary.volume.interior"] = volume[0]
        # LuxCore's historical 'transparency' field is opacity: 1 is opaque.
        surface["transparency"] = opacity
        bump = None
        if material.get("textures", {}).get("bump"):
            bump = self.texture_node("scale", texture1=self.texture(material, "bump", 0),
                                     texture2=self.number(param("bump_scale", .001), "bump scale", 0))
        if material.get("textures", {}).get("normal"):
            normal = self.texture_node("normalmap", texture=self.texture(material, "normal", [0.5, .5, 1]), scale=1.)
            bump = self.texture_node("add", texture1=bump, texture2=normal) if bump else normal
            report["normal_map_mapping"] = "native tangent frame derived from authored UV coordinates"
        if bump:
            surface["bumptex"] = bump
        emission = None
        if material.get("textures", {}).get("emission"):
            emission = self.texture(material, "emission", None)
            report["emission_mapping"] = "texture is baked linear radiance; no additional gain"
        elif material.get("emission_color") is not None or kind == "emissive":
            color = self.vector(material.get("emission_color", raw_base), name="emission color")
            strength = self.number(param("emission_strength", 1), "emission strength", 0)
            emission = [float(v * strength) for v in color]
            if max(emission) == 0:
                emission = None
        if emission is not None:
            surface.update({"emission": emission, "emission.power": 0., "emission.efficency": 0., "emission.gain": [1, 1, 1]})
        self.put(prefix, surface)
        report["bsdf_plugin"] = surface["type"]
        report["two_sided_mapping"] = "LuxCore native incidence handling"
        self.audit["materials"][mid] = report
        return name

    def camera(self):
        camera = self.source.get("camera", {})
        pos = self.vector(camera.get("position"), name="camera position", default=[5, -7, 3])
        target = self.vector(camera.get("target"), name="camera target", default=[0, 0, 1])
        up = self.vector(camera.get("up"), name="camera up", default=[0, 0, 1])
        if np.linalg.norm(np.cross(np.subtract(target, pos), up)) < 1e-8:
            raise self.Error("Camera viewing direction and up must not be parallel")
        aspect = self.settings["width"] / self.settings["height"]
        self.put("scene.camera", {"type": "perspective", "lookat.orig": pos, "lookat.target": target, "up": up,
            "fieldofview": self.number(camera.get("fov", 50), "vertical FOV", 1, 175),
            "screenwindow": [-aspect, aspect, -1, 1],
            "cliphither": self.number(camera.get("near_clip", .01), "near clip", .000001),
            "clipyon": self.number(camera.get("far_clip", 10000), "far clip", .001),
            "lensradius": self.number(camera.get("aperture_radius", 0), "aperture radius", 0),
            "focaldistance": self.number(camera.get("focus_distance", np.linalg.norm(np.subtract(target, pos))), "focus distance", .000001),
            "shutteropen": 0., "shutterclose": 0.})

    def mesh(self, entity, geometry, transform, name):
        from .assets import _read_ply, _native_geometry, _curve_tubes
        source = geometry.get("path")
        adapter = "source triangles and authored UVs"
        if source:
            filename = self.asset(source)
            suffix = Path(filename).suffix.lower()
            if suffix == ".ply":
                vertices, faces, normals, uv = _read_ply(filename)
            elif suffix == ".obj":
                import trimesh
                mesh = trimesh.load_mesh(filename, process=False)
                vertices, faces, normals = np.asarray(mesh.vertices), np.asarray(mesh.faces), np.asarray(mesh.vertex_normals)
                uv = getattr(mesh.visual, "uv", None)
            elif entity.get("kind") == "curves" or suffix in {".curves", ".hair"}:
                vertices, faces, normals, uv = _curve_tubes(filename, subdivisions=16, sides=32)
                adapter = "source cubic B-splines tessellated at 16 samples/span and 32 radial segments, smooth authored normals"
            else:
                raise self.Unsupported(f"LuxCore source geometry adapter requires PLY/OBJ/ASCII curves, got {suffix}")
        else:
            primitive = copy.deepcopy(entity)
            params = primitive.setdefault("params", {})
            kind = primitive.get("kind")
            if kind in {"sphere", "cylinder", "disk"}:
                params.setdefault("radius", .5)
            if kind == "cylinder":
                params.setdefault("length", params.get("height", 1))
            vertices, faces, normals, uv = _native_geometry(primitive)
            # The native sphere uses normalized spherical UVs; source planes use
            # normalized [0,1] UVs, and source cylinders one wrap around the axis.
            if kind == "rectangle":
                size = np.asarray(params.get("size", [1, 1]))
                uv = vertices[:, :2] / size + .5
            elif kind == "cylinder":
                count = 257
                uv[:count, :] = np.column_stack([np.linspace(0, 1, count), np.zeros(count)])
                uv[count:2 * count, :] = np.column_stack([np.linspace(0, 1, count), np.ones(count)])
                if not params.get("capped", True):
                    faces = faces[:512]
                else:
                    uv[2 * count:, :] = vertices[2 * count:, :2] / (2 * params["radius"]) + .5
            adapter = "256-segment smooth native mesh adapter" if kind in {"sphere", "cylinder", "disk"} else "native primitive triangle adapter"
        vertices = np.asarray(vertices, dtype=np.float64)
        vertices = vertices @ transform[:3, :3].T + transform[:3, 3]
        faces = np.asarray(faces, dtype=np.uint32)
        if geometry.get("face_normals"):
            normals = None
        elif normals is not None:
            normals = np.asarray(normals) @ np.linalg.inv(transform[:3, :3])
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-20)
        if not np.isfinite(vertices).all() or (normals is not None and not np.isfinite(normals).all()):
            raise self.Error(f"Nonfinite source geometry on {entity['id']}")
        self.scene.DefineMeshExt(name, np.ascontiguousarray(vertices, dtype=np.float32),
            np.ascontiguousarray(faces, dtype=np.uint32),
            np.ascontiguousarray(normals, dtype=np.float32) if normals is not None else None,
            [np.ascontiguousarray(uv, dtype=np.float32)] if uv is not None else None, None, None, None)
        return adapter, len(vertices), len(faces)

    def build(self):
        if self.source.get("units", "m") != "m" or self.source.get("up_axis", "Z") != "Z":
            raise self.Unsupported("Source units must be metres with Z up")
        self.camera()
        from .assets import _entity_matrix
        from .meshes import active_geometry_parts, effective_material_id
        entities = self.source.get("entities", [])
        by_id = {str(e.get("id", "")): e for e in entities}
        if "" in by_id or len(by_id) != len(entities):
            raise self.Error("Every source entity requires a unique nonempty ID")
        transforms, visible = {}, {}
        def transform(eid, visited=None):
            if eid in transforms:
                return transforms[eid]
            visited = set() if visited is None else set(visited)
            if eid in visited:
                raise self.Error("Entity parent cycle")
            visited.add(eid)
            e = by_id[eid]
            scale = self.vector(e.get("scale"), name="scale", default=[1, 1, 1])
            if min(scale) <= 0:
                raise self.Error("Source scale components must be positive")
            matrix = _entity_matrix(e)
            parent = e.get("parent")
            if parent:
                if parent not in by_id:
                    raise self.Error(f"Unknown parent: {parent}")
                matrix = transform(parent, visited) @ matrix
            transforms[eid] = matrix
            visible[eid] = bool(e.get("visible", True)) and visible.get(parent, True)
            return matrix
        for eid in by_id:
            transform(eid)
        used = set()
        for entity in entities:
            if visible[entity["id"]]:
                used.update(effective_material_id(entity, part)
                            for part in active_geometry_parts(entity))
        materials = self.source.get("materials", {})
        native_materials = {mid: self.material(mid, material) for mid, material in materials.items() if mid in used}
        native_materials[None] = self.material("__default", {"type": "diffuse", "base_color": [.5, .5, .5]})
        self.audit["unused_source_materials_not_loaded"] = sorted(set(materials) - used)
        object_id = 1
        for entity in entities:
            eid = entity["id"]
            if not visible[eid]:
                continue
            geometry = entity.get("geometry") or {}
            uses_parts = bool(geometry.get("parts")) and geometry.get("render_parts") is not False
            for part in active_geometry_parts(entity):
                mid = effective_material_id(entity, part)
                if mid not in native_materials:
                    raise self.Error(f"Unknown material {mid} on entity {eid}")
                pid = str(part.get("id", part.get("part_id", object_id))) if uses_parts else None
                native_id = json.dumps([eid, pid], ensure_ascii=False, separators=(",", ":"))
                name = "object_" + str(object_id)
                mesh_name = name + "_mesh"
                adapter, vertices, triangles = self.mesh(entity, part or geometry, transforms[eid], mesh_name)
                self.put("scene.objects." + name, {"shape": mesh_name, "material": native_materials[mid], "id": object_id})
                self.audit["shapes"][native_id] = {"entity_id": eid, "part_id": pid, "material_id": mid,
                    "source_path": (part or geometry).get("path"), "native_type": "trianglemesh",
                    "geometry_adapter": adapter, "vertices": vertices, "triangles": triangles}
                self.audit["shape_index_mapping"].append({"index": object_id, "native_id": native_id})
                object_id += 1
        for index, light in enumerate(self.source.get("lights", [])):
            if not light.get("enabled", True):
                continue
            kind = light.get("type", "area")
            lid = str(light.get("id", f"light-{index}"))
            power = self.number(light.get("intensity", 1), "light intensity", 0)
            color = [v * power for v in self.vector(light.get("color"), name="light color", default=[1, 1, 1])]
            matrix = _entity_matrix(light)
            if kind == "area":
                size = self.vector(light.get("size"), 2, "area light size", [1, 1])
                if min(size) <= 0:
                    raise self.Error("Area light size must be positive")
                name = "area_" + str(index)
                mat = name + "_material"
                self.put("scene.materials." + mat, {"type": "matte", "kd": [0, 0, 0], "emission": color,
                    "emission.power": 0., "emission.efficency": 0., "emission.gain": [1, 1, 1]})
                self.mesh({"id": lid, "kind": "rectangle", "params": {"size": size}}, {}, matrix, name + "_mesh")
                self.put("scene.objects." + name, {"shape": name + "_mesh", "material": mat, "id": object_id})
                self.audit["shape_index_mapping"].append({"index": object_id, "native_id": json.dumps(["light", lid])})
                object_id += 1
            elif kind == "point":
                self.put("scene.lights.point_" + str(index), {"type": "point", "position": light.get("position", [0, 0, 0]),
                    "color": color, "gain": [1, 1, 1], "power": 0., "efficency": 0.})
            elif kind == "directional":
                self.put("scene.lights.directional_" + str(index), {"type": "sharpdistant", "direction": (matrix[:3, :3] @ [0, 0, 1]).tolist(),
                    "color": color, "gain": [1, 1, 1]})
            else:
                raise self.Unsupported(f"Unsupported light type: {kind}")
            self.audit["lights"][lid] = {"type": kind, "intensity": power, "emission_direction": "local +Z"}
        environment = self.source.get("environment", {"type": "constant", "color": [.1, .1, .1], "strength": 1})
        strength = self.number(environment.get("strength", 1), "environment strength", 0)
        if environment.get("type", "constant") == "constant":
            self.put("scene.lights.environment", {"type": "constantinfinite", "color": environment.get("color", [.1, .1, .1]), "gain": [strength] * 3})
        elif environment.get("type") == "envmap":
            filename = self.asset(environment["path"])
            matrix = _entity_matrix({"rotation": [0, 0, environment.get("rotation_z", 0)]})
            self.put("scene.lights.environment", {"type": "infinite", "file": filename, "gamma": 1. if Path(filename).suffix.lower() in {".exr", ".hdr"} else 2.2,
                "gain": [strength] * 3, "transformation": matrix.T.ravel().tolist(), "storage": "float"})
        else:
            raise self.Unsupported(f"Unsupported environment: {environment.get('type')}")
        self.audit["unique_linear_images"] = len(self.converted_images)
        self.audit["texture_nodes"] = self.texture_count
        self.scene.Parse(_properties(self.values))
        (self.output / "luxcore-scene.properties").write_text(_properties(self.values).ToString(), encoding="utf-8")
        return self.scene, self.audit


def _configuration_values(settings, selection, output_dir):
    from .renderer import UnsupportedFeature
    if settings["max_depth"] == -1:
        raise UnsupportedFeature("LuxCore adapter requires an explicit finite max_depth; unlimited path length is not silently capped")
    values = {"renderengine.type": selection["engine"], "renderengine.seed": int(settings["seed"]) & 0x7FFFFFFF,
        "sampler.type": "RANDOM", "sampler.random.adaptive.strength": 0.,
        "film.width": settings["width"], "film.height": settings["height"],
        "film.filter.type": "BOX", "film.filter.width": 1.0,
        "batch.haltspp": settings["spp"], "batch.haltthreshold": -1.,
        "path.pathdepth.total": settings["max_depth"], "path.pathdepth.diffuse": settings["max_depth"],
        "path.pathdepth.glossy": settings["max_depth"], "path.pathdepth.specular": settings["max_depth"],
        "path.russianroulette.depth": 5, "path.clamping.variance.maxvalue": 0.,
        "path.hybridbackforward.enable": False,
        "film.imagepipelines.0.0.type": "NOP", "film.opencl.enable": False,
        "native.threads.count": max(1, int(os.environ.get("IMAGINERY_RENDER_THREADS", os.environ.get("IMAGINERY_THREADS", min(8, os.cpu_count() or 1))))),
        "periodicsave.film.outputs.period": 0, "periodicsave.film.period": 0}
    if selection["device_type"] == "opencl":
        index = selection["device_index"]
        count = selection["native_device_count"]
        if index is None or index < 0 or index >= count:
            raise DeviceError("Invalid native OpenCL device selection")
        values.update({"opencl.cpu.use": False, "opencl.gpu.use": True,
            "opencl.devices.select": "".join("1" if i == index else "0" for i in range(count)),
            "opencl.native.threads.count": 0})
    outputs = ["RGB", "SAMPLECOUNT"]
    if settings.get("transparent_background"):
        values['path.forceblackbackground.enable'] = True
        outputs.append('ALPHA')
    if settings.get("aov") or settings.get("denoise"):
        outputs += ["DEPTH", "SHADING_NORMAL", "OBJECT_ID", "ALBEDO"]
    for index, name in enumerate(outputs):
        values[f"film.outputs.{index}.type"] = name
        extension = ".png" if name == "OBJECT_ID" else ".exr"
        values[f"film.outputs.{index}.filename"] = str(Path(output_dir) / (name.lower() + extension))
    return values


def _configuration(settings, selection, output_dir):
    values = _configuration_values(settings, selection, output_dir)
    return _properties(values), values


def _film_output(film, name, width, height, channels=1, integer=False):
    lux = _runtime()
    dtype = "I" if integer else "f"
    buffer = array(dtype, [0]) * (width * height * channels)
    operation = film.GetOutputUInt if integer else film.GetOutputFloat
    operation(getattr(lux.FilmOutputType, name), buffer)
    pixels = np.frombuffer(buffer, dtype=np.uint32 if integer else np.float32).reshape(height, width, channels)
    # LuxCore's film buffer starts at the bottom left; studio outputs are top down.
    return np.ascontiguousarray(pixels[::-1])


def _stats(session):
    session.UpdateStats()
    stats = session.GetStats()
    return {name: stats.Get(name).GetFloat() for name in
        ("stats.renderengine.pass", "stats.renderengine.time", "stats.renderengine.total.samplesec") if stats.IsDefined(name)}


def render_snapshot(snapshot, project_dir, output_dir, settings=None, cancel_path=None, progress=None):
    """Render in an isolated native process and return the frame.json contract.

    pyluxcore's Linux wheel globally loads an allocator proxy. Its allocation
    symbols must never enter the process that loads Mitsuba scene plugins. The
    child produces all native pixels itself; this boundary does not approximate
    geometry, resample results or change the selected render device.
    """
    with _LOCK:
        return _render_isolated(snapshot, project_dir, output_dir, settings, cancel_path, progress)


def _render_isolated(snapshot, project_dir, output_dir, settings, cancel_path, callback):
    from .renderer import _json_write, RendererError
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata_path, progress_path = output_dir / "frame.json", output_dir / "progress.json"
    cancelled = Path(cancel_path).resolve() if cancel_path else output_dir / "luxcore.cancel"
    if not cancel_path:
        cancelled.unlink(missing_ok=True)
    if cancelled.exists():
        result = {"status": "cancelled", "revision": snapshot.get("revision", 0), "native_scene_constructed": False,
            "message": "Cancelled before native scene construction", "paths": {"metadata": str(metadata_path)},
            "timing": {"build_seconds": 0, "render_seconds_synchronized": 0, "total_seconds": 0}}
        _json_write(metadata_path, result)
        return result
    # A previous render in this directory must not supply stale final metadata.
    metadata_path.unlink(missing_ok=True)
    progress_path.unlink(missing_ok=True)
    request = output_dir / "luxcore-request.json"
    _json_write(request, {"snapshot": snapshot, "project_dir": str(Path(project_dir).resolve()),
        "output_dir": str(output_dir), "settings": settings, "cancel_path": str(cancelled)})
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(str(p) for p in sys.path if p)
    command = [sys.executable, "-X", "utf8", "-m", "imaginery.luxcore_backend", "--worker", str(request)]
    started = time.perf_counter()
    last_progress = None
    cancellation_started = None
    log_path = output_dir / "luxcore-native.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            while process.poll() is None:
                if progress_path.is_file():
                    encoded = read_text(progress_path)
                    if encoded != last_progress:
                        last_progress = encoded
                        if callback:
                            callback(json.loads(encoded))
                if cancelled.exists():
                    cancellation_started = cancellation_started or time.monotonic()
                    if time.monotonic() - cancellation_started > 2:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        break
                time.sleep(.05)
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
    if metadata_path.is_file():
        result = json.loads(read_text(metadata_path))
    else:
        result = {"revision": snapshot.get("revision", 0), "paths": {"metadata": str(metadata_path)}}
    result.setdefault("paths", {})["native_log"] = str(log_path)
    result["process_isolation"] = {"enabled": True, "reason": "native renderer allocator isolation",
        "returncode": process.returncode, "total_seconds_including_startup": time.perf_counter() - started}
    if cancelled.exists():
        result.update(status="cancelled", message="LuxCore render cancelled")
        result.setdefault("timing", {})["total_seconds"] = time.perf_counter() - started
    elif process.returncode or result.get("status") != "completed":
        detail = result.get("message") or log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        result.update(status="failed", message=f"LuxCore native worker exited with code {process.returncode}: {detail}")
        _json_write(metadata_path, result)
        # Preserve the source error class for callers handling unsupported input.
        if result.get("error_type") == "UnsupportedFeature":
            from .renderer import UnsupportedFeature
            raise UnsupportedFeature(detail)
        raise RendererError(result["message"])
    _json_write(metadata_path, result)
    if callback:
        callback({"event": "render_finished", "status": result["status"], "revision": snapshot.get("revision", 0),
                  "fraction": 1. if result["status"] == "completed" else 0.})
    return result


def _main():
    import argparse
    from .renderer import _json_write
    parser = argparse.ArgumentParser(description="Imaginery isolated LuxCore worker")
    parser.add_argument("--worker", required=True)
    args = parser.parse_args()
    request = json.loads(Path(args.worker).read_text(encoding="utf-8"))
    try:
        _render_snapshot(request["snapshot"], request["project_dir"], request["output_dir"],
                         request.get("settings"), request.get("cancel_path"), None)
    except Exception as exc:
        target = Path(request["output_dir"]) / "frame.json"
        result = json.loads(read_text(target)) if target.is_file() else {}
        result.update(status="failed", message=str(exc), error_type=type(exc).__name__)
        result.setdefault("paths", {})["metadata"] = str(target)
        _json_write(target, result)
        raise


def _render_snapshot(snapshot, project_dir, output_dir, settings, cancel_path, callback):
    from .renderer import (_settings, _profile, _json_write, _png_write, display_transform, display_rgba,
                           denoise_linear, RendererError, RenderCancelled, AOV_CHANNELS)
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    project_dir = Path(project_dir).resolve()
    start = time.perf_counter()
    if cancel_path and Path(cancel_path).exists():
        result = {"status": "cancelled", "revision": snapshot.get("revision", 0), "message": "Cancelled before native scene construction",
            "native_scene_constructed": False, "paths": {"metadata": str(output_dir / "frame.json")},
            "timing": {"build_seconds": 0, "render_seconds_synchronized": 0, "total_seconds": 0}}
        _json_write(output_dir / "frame.json", result)
        return result
    source = copy.deepcopy(snapshot)
    s = _settings(source, settings)
    selected = select_backend(dict(s, backend="luxcore"))
    lux = _runtime()
    _json_write(output_dir / "snapshot.json", source)
    camera = source.get("camera", {})
    scene, audit = SceneAdapter(source, project_dir, output_dir, s).build()
    configuration, native_settings = _configuration(s, selected, output_dir)
    (output_dir / "luxcore-render.properties").write_text(configuration.ToString(), encoding="utf-8")
    session = lux.RenderSession(lux.RenderConfig(configuration, scene))
    paths = {"snapshot": str(output_dir / "snapshot.json"), "metadata": str(output_dir / "frame.json"),
             "preview": str(output_dir / "preview.png"), "progress": str(output_dir / "progress.json"),
             "native_scene": str(output_dir / "luxcore-scene.properties"), "native_settings": str(output_dir / "luxcore-render.properties")}
    result = {"status": "running", "revision": source.get("revision", 0), "source_id": source.get("id"),
        "snapshot_sha256": hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest(),
        "camera": camera, "display_profile": _profile(camera), "dimensions": [s["width"], s["height"]],
        "width": s["width"], "height": s["height"], "settings": s, "paths": paths,
        "renderer": {"name": "LuxCoreRender", "version": lux.Version(), "backend": "luxcore",
            "engine": selected["engine"], "variant": selected["engine"], "device": selected["label"],
            "device_selection": selected, "implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "platform": platform.platform(), "thread_count": native_settings["native.threads.count"] if selected["device_type"] == "cpu" else 0},
        "scene_audit": audit, "color": {"raw_exr": "linear RGB scene radiance, no exposure or lens effects",
            "png": "fixed camera exposure + ACES fitted + sRGB + selected display profile"},
        "motion_blur": {"applied": False, "shutter_seconds_requested": camera.get("shutter", 0),
            "method": "instantaneous evaluated snapshot; external temporal integration"},
        "sampling": {"requested_spp": s["spp"], "sampler": "native independent random sampling", "seed": s["seed"],
            "native_seed": native_settings["renderengine.seed"], "complete_pixel_samples": 0, "native_batches": 0,
            "scheduler": "LuxCore full-film native path scheduler; progress polled every 100 milliseconds",
            "inactive_source_controls": {"batch_spp": {"requested": s["batch_spp"], "applied": False,
                "reason": "LuxCore manages native sample batches internally"},
                "tile_size": {"requested": s["tile_size"], "applied": False,
                "reason": "PATHCPU/PATHOCL render the full film; Mitsuba tiling is not used"}}},
        "memory": {"scope": "native renderer process", "measured": False,
            "policy": "retain native session and film through postprocessing; release when this render returns",
            "inactive_source_controls": {"release_native_before_postprocess": {"requested": s["release_native_before_postprocess"],
                "applied": False, "reason": "LuxCore output and AOV extraction require the live native film"}}},
        "timing": {"build_seconds": time.perf_counter() - start}}
    _json_write(output_dir / "frame.json", result)
    def progress(event):
        event.update(revision=source.get("revision", 0), elapsed_seconds=time.perf_counter() - start)
        _json_write(output_dir / "progress.json", event)
        if callback:
            callback(event)
    render_start = time.perf_counter()
    started = False
    last_preview = -1.
    passes = 0.
    try:
        if cancel_path and Path(cancel_path).exists():
            raise RenderCancelled("Cancelled before native render start")
        progress({"event": "render_started", "fraction": 0., "device": selected["label"]})
        session.Start()
        started = True
        while True:
            if cancel_path and Path(cancel_path).exists():
                raise RenderCancelled("Cancelled at LuxCore native progress boundary")
            stats = _stats(session)
            passes = float(stats.get("stats.renderengine.pass", 0))
            done = session.HasDone()
            now = time.perf_counter()
            if passes > 0 and (done or now - last_preview >= .5):
                raw = _film_output(session.GetFilm(), "RGB", s["width"], s["height"], 3)
                if np.isfinite(raw).all():
                    if s.get('transparent_background'):
                        preview_alpha=_film_output(session.GetFilm(),'ALPHA',s['width'],s['height'])[:,:,0]
                        _png_write(paths['preview'],display_rgba(raw,preview_alpha,camera,s['seed']))
                    else:
                        _png_write(paths["preview"], display_transform(raw, camera, s["seed"]))
                last_preview = now
                result["sampling"]["native_batches"] += 1
                progress({"event": "batch_completed", "fraction": min(1., passes / s["spp"]), "completed_spp": passes,
                    "total_spp": s["spp"], "samples_per_second": stats.get("stats.renderengine.total.samplesec", 0)})
            if done:
                break
            time.sleep(.1)
        session.Stop()
        started = False
        result["timing"]["render_seconds_synchronized"] = time.perf_counter() - render_start
        film = session.GetFilm()
        raw = _film_output(film, "RGB", s["width"], s["height"], 3)
        if not np.isfinite(raw).all():
            raise RendererError("LuxCore radiance contains nonfinite values")
        counts = _film_output(film, "SAMPLECOUNT", s["width"], s["height"], integer=True)[:, :, 0]
        result["sampling"].update(complete_pixel_samples=int(counts.astype(np.uint64).sum()),
            actual_min_spp=int(counts.min()), actual_max_spp=int(counts.max()), actual_mean_spp=float(counts.mean()),
            halt_semantics="native sample-count threshold; in-flight worker samples may exceed requested spp")
        image = np.zeros((s["height"], s["width"], len(AOV_CHANNELS)), dtype=np.float32)
        image[:, :, :3] = raw
        if s.get("aov") or s.get("denoise"):
            depth = _film_output(film, "DEPTH", s["width"], s["height"])
            normals = _film_output(film, "SHADING_NORMAL", s["width"], s["height"], 3)
            identities = _film_output(film, "OBJECT_ID", s["width"], s["height"], integer=True)
            albedo = _film_output(film, "ALBEDO", s["width"], s["height"], 3)
            mask = np.isfinite(depth[:, :, 0]) & (identities[:, :, 0] != np.iinfo(np.uint32).max)
            image[:, :, 3] = np.where(mask, depth[:, :, 0], 0)
            image[:, :, 4:7] = np.where(mask[:, :, None], np.nan_to_num(normals), 0)
            image[:, :, 7] = np.where(mask, identities[:, :, 0], 0)
            image[:, :, 9:12] = np.nan_to_num(albedo)
        paths["linear_exr"] = str(output_dir / "linear.exr")
        paths["png"] = str(output_dir / "frame.png")
        _write_exr(paths["linear_exr"], raw)
        alpha=None
        if s.get('transparent_background'):
            alpha=_film_output(film,'ALPHA',s['width'],s['height'])[:,:,0]
            # Retain an independent native writer's output for exact coverage
            # verification. LuxCore's SaveOutput writes its own weighted film
            # values through OIIO; these pixels never pass through NumPy or our
            # EXR/display transforms. Keep the native float32 endpoint values.
            paths['native_alpha_exr']=str(output_dir/'native-alpha.exr')
            film.SaveOutput(paths['native_alpha_exr'],lux.FilmOutputType.ALPHA,lux.Properties())
            paths['alpha_exr']=str(output_dir/'alpha.exr');_write_exr(paths['alpha_exr'],alpha[...,None],['A'])
            result['alpha']={'enabled':True,'source':'native LuxCore ALPHA sample coverage','force_black_background':True,
                'linear_exr':'premultiplied linear RGB radiance with transparent background','alpha_exr':'unwarped native sample coverage, float32',
                'native_alpha_exr':'direct LuxCore Film.SaveOutput ALPHA; independent native float32 witness',
                'png':'straight RGBA; linear unpremultiplication before camera display transform',
                'display_lens_resampling':'premultiplied RGB and coverage together; maximum per-channel coverage under chromatic offsets',
                'background_inferred_from_rgb':False,'mean_coverage':float(alpha.mean())}
        def display(pixels):
            return display_rgba(pixels,alpha,camera,s['seed']) if alpha is not None else display_transform(pixels,camera,s['seed'])
        displayed = raw
        if s.get("denoise"):
            progress({"event": "denoise_started", "fraction": 1., "device": "CPU"})
            displayed, result["denoise"] = denoise_linear(raw, image[:, :, 9:12], image[:, :, 4:7])
            paths["denoised_exr"] = str(output_dir / "denoised.exr")
            paths["raw_png"] = str(output_dir / "raw.png")
            _write_exr(paths["denoised_exr"], displayed)
            _png_write(paths["raw_png"], display(raw))
        png = display(displayed)
        _png_write(paths["png"], png)
        _png_write(paths["preview"], png)
        if s.get("aov"):
            paths["aov_exr"] = str(output_dir / "aovs.exr")
            _write_exr(paths["aov_exr"], image, AOV_CHANNELS)
            result["aov"] = {"channels": AOV_CHANNELS, "space": "unwarped native camera, source metres",
                "index_semantics": "LuxCore first-hit source object IDs; primitive.I is unavailable and explicitly zero",
                "unavailable_channels": ["primitive.I"], "background_depth_sentinel": 0,
                "sampled_surface_present": "shape.I > 0", "native_normal_output": "SHADING_NORMAL"}
        result.update(status="completed", finite=True, mean_linear_rgb=raw.mean(axis=(0, 1)).tolist())
        result["renderer"]["device_selection"]["hardware_render_verified"] = True
    except RenderCancelled as exc:
        result.update(status="cancelled", message=str(exc))
    except Exception as exc:
        result.update(status="failed", message=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        if started:
            session.Stop()
        result["timing"].setdefault("render_seconds_synchronized", time.perf_counter() - render_start)
        result["timing"]["total_seconds"] = time.perf_counter() - start
        _json_write(output_dir / "frame.json", result)
        progress({"event": "render_finished", "status": result["status"], "fraction": min(1., passes / s["spp"])})
    return result


if __name__ == "__main__":
    _main()

"""Geometric and linked-field tests for the production Ink adapter."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from imaginery.geometry import GeometryError, compile_entity, read_mesh_arrays
from imaginery.fields import bake_field_material, sample_fields, normalize_metric_normal_texture


def ray_hits(arrays, origin, direction=(0, 1, 0)):
    """Intersect actual emitted triangles, without looking at source parameters."""
    triangles = arrays["positions"][arrays["indices"]].astype(np.float64)
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    direction = np.asarray(direction, dtype=np.float64)
    origin = np.asarray(origin, dtype=np.float64)
    e1, e2 = b - a, c - a
    p = np.cross(np.broadcast_to(direction, e2.shape), e2)
    det = np.einsum("ij,ij->i", e1, p)
    valid = np.abs(det) > 0.000000001
    inverse = np.zeros_like(det)
    inverse[valid] = 1 / det[valid]
    offset = origin - a
    u = np.einsum("ij,ij->i", offset, p) * inverse
    q = np.cross(offset, e1)
    v = np.einsum("ij,j->i", q, direction) * inverse
    t = np.einsum("ij,ij->i", e2, q) * inverse
    return t[valid & (u >= -0.00000001) & (v >= -0.00000001) & (u + v <= 1.00000001) & (t > 0.00000001)]


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.project = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def compile(self, entity, seed=23):
        manifest = compile_entity(entity, self.project, seed)
        arrays = read_mesh_arrays(manifest, self.project)
        self.assertEqual(manifest["source_entity_id"], entity["id"])
        self.assertEqual(manifest["up_axis"], "Z")
        self.assertFalse(manifest["pixel_bake"])
        self.assertTrue(manifest["render_parts"])
        self.assertEqual(manifest["triangle_count"], len(arrays["indices"]))
        self.assertTrue(np.isfinite(arrays["positions"]).all())
        self.assertTrue(np.isfinite(arrays["uv"]).all())
        self.assertTrue(np.allclose(np.linalg.norm(arrays["normals"], axis=1), 1, atol=0.00001))
        for part in manifest["parts"]:
            self.assertEqual(part["source_entity_id"], entity["id"])
            self.assertTrue((self.project / part["path"]).is_file())
        glb = (self.project / manifest["glb_path"]).read_bytes()
        self.assertEqual(glb[:4], b"glTF")
        self.assertEqual(int.from_bytes(glb[8:12], "little"), len(glb))
        return manifest, arrays

    def test_door_edit_changes_real_opening_by_twenty_centimetres(self):
        entity = {"id": "room/front", "kind": "wall", "material": "plaster", "params": {"width": 4, "height": 3, "thickness": 0.24, "openings": [{"id": "door/main", "kind": "door", "width": 1, "height": 2.1, "x": 0, "z": 0}, {"id": "window/side", "kind": "window", "width": 0.5, "height": 0.7, "x": 1.3, "z": 1.2}]}}
        original_source = copy.deepcopy(entity)
        before, a = self.compile(entity)
        self.assertEqual(len(ray_hits(a, (0.0, -2, 1.0))), 0)
        self.assertEqual(len(ray_hits(a, (1.3, -2, 1.5))), 0)
        self.assertGreater(len(ray_hits(a, (0.55, -2, 1.0))), 0)
        entity["params"]["openings"][0]["width"] = 1.2
        after, b = self.compile(entity)
        self.assertEqual(len(ray_hits(b, (0.55, -2, 1.0))), 0)
        self.assertNotEqual(before["sha256"], after["sha256"])
        self.assertEqual(before["parts"][0]["id"], after["parts"][0]["id"])
        self.assertEqual(before["features"]["openings"][0]["id"], after["features"]["openings"][0]["id"])
        restored, _ = self.compile(json.loads(json.dumps(original_source)))
        self.assertEqual(restored["sha256"], before["sha256"])
        self.assertEqual(restored["cache_key"], before["cache_key"])
        moved = copy.deepcopy(original_source)
        moved["position"] = [10, 20, 30]
        moved_manifest, _ = self.compile(moved)
        self.assertEqual(moved_manifest["cache_key"], before["cache_key"])

    def test_invalid_opening_is_rejected_without_clipping(self):
        with self.assertRaises(GeometryError):
            compile_entity({"id": "bad", "kind": "wall", "params": {"width": 2, "height": 2, "openings": [{"width": 3, "height": 2}]}}, self.project)

    def test_terrain_input_and_microdetail_are_actual_geometry(self):
        entity = {"id": "ground", "kind": "terrain", "params": {"size": [4, 3], "resolution": [24, 20], "heights": [[0, 0.1], [0.2, 0.4]]}}
        flat, a = self.compile(entity)
        expected = (a["positions"][:, 0] / 4 + 0.5) * 0.1 * (1 - (a["positions"][:, 1] / 3 + 0.5)) + (0.2 + (a["positions"][:, 0] / 4 + 0.5) * 0.2) * (a["positions"][:, 1] / 3 + 0.5)
        self.assertTrue(np.allclose(a["positions"][:, 2], expected, atol=0.000001))
        entity["params"]["microdetail"] = {"amplitude": 0.03, "wavelength": 0.4}
        detailed, b = self.compile(entity)
        self.assertNotEqual(flat["sha256"], detailed["sha256"])
        self.assertGreater(float(np.std(b["positions"][:, 2] - a["positions"][:, 2])), 0.002)
        different_seed, _ = self.compile(entity, seed=24)
        self.assertNotEqual(different_seed["sha256"], detailed["sha256"])

    def test_stairs_frame_and_arch_have_requested_structure(self):
        stairs, a = self.compile({"id": "steps", "kind": "stairs", "params": {"width": 1.2, "depth": 3, "height": 1.6, "steps": 8}})
        self.assertEqual(stairs["features"]["steps"], 8)
        self.assertAlmostEqual(stairs["bounds"]["max"][2], 1.6)
        self.assertGreater(len(ray_hits(a, (0, -3, 0.1))), 0)
        frame, a = self.compile({"id": "frame", "kind": "frame", "params": {"width": 1.6, "height": 2.4, "border": 0.1}})
        self.assertEqual(frame["features"]["profile"], "rectangular")
        self.assertEqual(len(ray_hits(a, (0, -2, 1.2))), 0)
        self.assertGreater(len(ray_hits(a, (-0.75, -2, 1.2))), 0)
        doorway, door_mesh = self.compile({"id": "door-frame", "kind": "frame", "params": {"width": 1.2, "height": 2.2, "border": 0.1, "open_bottom": True}})
        self.assertTrue(doorway["features"]["open_bottom"])
        self.assertEqual(len(ray_hits(door_mesh, (0.03, -2, 0.04))), 0)
        self.assertGreater(len(ray_hits(door_mesh, (-0.55, -2, 0.04))), 0)
        self.assertGreater(len(ray_hits(a, (0.03, -2, 0.04))), 0)
        arch, a = self.compile({"id": "arch", "kind": "arch", "params": {"width": 1.6, "height": 2.4, "border": 0.15}})
        self.assertEqual(arch["features"]["profile"], "arch")
        self.assertEqual(len(ray_hits(a, (0, -2, 1.0))), 0)
        self.assertGreater(len(ray_hits(a, (0.01, -2, 2.34))), 0)

    def test_rock_and_local_boolean_emit_native_mesh(self):
        rock, _ = self.compile({"id": "rock", "kind": "rock", "params": {"radii": [0.5, 0.4, 0.3], "resolution": 0.025}})
        self.assertGreater(rock["triangle_count"], 1000)
        entity = {"id": "cut", "kind": "boolean", "params": {"operation": "difference", "resolution": 0.04, "operands": [{"kind": "box", "params": {"size": [1, 1, 1]}}, {"kind": "cylinder", "rotation": [90, 0, 0], "params": {"radius": 0.25, "length": 2}}]}}
        manifest, a = self.compile(entity)
        self.assertEqual(manifest["features"]["operation"], "difference")
        self.assertEqual(len(ray_hits(a, (0.02, -2, 0.02))), 0)
        self.assertGreater(len(ray_hits(a, (0.4, -2, 0.1))), 0)

    def test_geometric_peeling_matches_material_field_values(self):
        config = {"amount": 0.4, "scale_m": 0.2, "thickness_m": 0.002, "curl_height_m": 0.001, "spacing_m": 0.035}
        entity = {"id": "peeling", "kind": "wall", "params": {"width": 1, "height": 1, "thickness": 0.2, "peel_displacement": config}}
        manifest, a = self.compile(entity, seed=17)
        groups = [g for g in manifest["groups"] if g["surface"] == "front"]
        vertices = np.concatenate([a["positions"][g["start"]:g["start"] + g["count"]] for g in groups])
        expected = sample_fields({"peel": config}, vertices[:, 0].astype(float), vertices[:, 2].astype(float), seed=17)["height_m"]
        self.assertTrue(np.allclose(vertices[:, 1], -0.1 - expected, atol=0.0000001))
        self.assertGreater(float(np.ptp(vertices[:, 1])), 0.001)
        self.assertEqual(manifest["features"]["displacements"][0]["type"], "geometric_normal_displacement")
        entity["params"]["peel_displacement"]["amount"] = 1
        full, full_arrays = self.compile(entity, seed=17)
        front = np.concatenate([full_arrays["positions"][g["start"]:g["start"]+g["count"]]
                                for g in full["groups"] if g["surface"] == "front"])
        self.assertTrue(np.allclose(front[:, 1], -0.1 + config["thickness_m"], atol=0.0000001))


class MaterialFieldTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.project = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_linked_masks_seed_and_metric_height(self):
        material = {"id": "wet-plaster", "base_color": [0.5, 0.4, 0.3], "roughness": 0.8, "fields": {"wetness": {"amount": 0.5, "scale_m": 0.3}}}
        source = copy.deepcopy(material)
        result = bake_field_material(material, self.project, seed=17, resolution=128)
        manifest = json.loads((self.project / result["field_manifest"]).read_text())
        mask = np.asarray(Image.open(self.project / manifest["masks"]["wetness"])).astype(float)
        rough = np.asarray(Image.open(self.project / result["textures"]["roughness"])).astype(float)
        base = np.asarray(Image.open(self.project / result["textures"]["base_color"])).astype(float).mean(axis=2)
        self.assertLess(np.corrcoef(mask.ravel(), rough.ravel())[0, 1], -0.99)
        self.assertLess(np.corrcoef(mask.ravel(), base.ravel())[0, 1], -0.98)
        self.assertEqual(source, material)
        self.assertEqual(result["fields"], {})
        self.assertEqual(result["field_source"], material["fields"])
        repeat = bake_field_material(material, self.project, seed=17, resolution=128)
        self.assertEqual(result, repeat)
        other = bake_field_material(material, self.project, seed=18, resolution=128)
        self.assertNotEqual(result["field_manifest"], other["field_manifest"])
        self.assertFalse(manifest["geometry_displaced"])
        self.assertFalse(manifest["physical_simulation"])

    def test_source_pixels_and_native_dimensions_are_retained(self):
        width, height = 4096, 32
        pixels = np.zeros((height, width, 3), dtype=np.uint8)
        pixels[:, :, 0] = np.arange(width) % 256
        pixels[:, :, 1] = (np.arange(width) // 4) % 256
        pixels[:, :, 2] = 140
        roughness = np.broadcast_to((np.arange(width) % 230 + 20).astype(np.uint8), (height, width)).copy()
        normal = np.zeros((height, width, 3), dtype=np.uint8)
        normal[:] = [145, 120, 253]
        Image.fromarray(pixels).save(self.project / "source.png")
        Image.fromarray(roughness).save(self.project / "roughness.png")
        Image.fromarray(normal).save(self.project / "normal.png")
        material = {"id": "source-detail", "textures": {"base_color": "source.png", "roughness": "roughness.png", "normal": "normal.png"}, "fields": {"peel": {"amount": 0}}}
        result = bake_field_material(material, self.project, seed=1, resolution=(64, 16))
        out = np.asarray(Image.open(self.project / result["textures"]["base_color"]))
        self.assertEqual(out.shape, pixels.shape)
        self.assertTrue(np.array_equal(out, pixels))
        out_rough = np.asarray(Image.open(self.project / result["textures"]["roughness"]))
        self.assertTrue(np.array_equal(out_rough, roughness))
        out_normal = np.asarray(Image.open(self.project / result["textures"]["normal"]))
        self.assertGreater(float(out_normal[..., 0].mean()), 140)
        manifest = json.loads((self.project / result["field_manifest"]).read_text())
        self.assertEqual((manifest["width"], manifest["height"]), (4096, 32))
        self.assertTrue(manifest["normal"]["source_normal_preserved"])

    def test_procedural_chart_origin_maps_signed_mesh_uvs_to_actual_field_pixels(self):
        config = {"amount": 0.47, "scale_m": 0.2, "thickness_m": 0.002}
        material = {"id": "signed-uv-wall", "fields": {"peel": config}}
        result = bake_field_material(material, self.project, seed=17, resolution=64,
                                     size_m=(1, 1), origin=(-0.5, 0, 0))
        self.assertEqual(result["texture_scale"], [1.0, 1.0])
        self.assertEqual(result["texture_offset"], [0.5, 0.0])
        manifest = json.loads((self.project / result["field_manifest"]).read_text())
        pixels = np.asarray(Image.open(self.project / manifest["masks"]["peel"]))
        pixel_u = (np.arange(64)[None, :] + 0.5) / 64
        pixel_v = (np.arange(64)[:, None] + 0.5) / 64
        world_x = (pixel_u - result["texture_offset"][0]) / result["texture_scale"][0]
        world_y = (pixel_v - result["texture_offset"][1]) / result["texture_scale"][1]
        expected = sample_fields({"peel": config}, world_x, world_y, seed=17, size_m=(1, 1))["masks"]["peel"]
        self.assertTrue(np.array_equal(pixels, np.clip(np.rint(expected * 255), 0, 255).astype(np.uint8)))

    def test_sixteen_bit_source_roughness_is_not_requantized_to_eight_bit(self):
        values = np.linspace(20001, 59999, 1024, dtype=np.uint16)[None].repeat(16, axis=0)
        Image.fromarray(values).save(self.project / "rough16.png")
        material = {"id": "rough16", "textures": {"roughness": "rough16.png"}, "fields": {"wetness": {"amount": 0}}}
        result = bake_field_material(material, self.project, resolution=(64, 16))
        output = np.asarray(Image.open(self.project / result["textures"]["roughness"]))
        self.assertEqual(output.dtype, np.uint16)
        self.assertTrue(np.array_equal(output, values))

    def test_exr_float_channels_and_source_mapping(self):
        try:
            import mitsuba as mi
        except ImportError:
            self.skipTest("Native Mitsuba runtime is needed for EXR verification")
        normal = np.empty((32, 64, 3), dtype=np.float32)
        normal[:] = [0.51, 0.48, 0.999]
        rough = np.linspace(0.311, 0.322, 64, dtype=np.float32)[None].repeat(32, axis=0)
        mi.Bitmap(normal).write(str(self.project / "normal.exr"))
        mi.Bitmap(rough).write(str(self.project / "roughness.exr"))
        source = {"id": "native-exr", "base_color": [0.3, 0.2, 0.1], "texture_scale": [0.25, 0.4], "textures": {"normal": "normal.exr", "roughness": "roughness.exr"}, "fields": {"peel": {"amount": 0}}}
        material = bake_field_material(source, self.project, resolution=16)
        out = np.asarray(mi.Bitmap(str(self.project / material["textures"]["roughness"]["path"]))).squeeze()
        self.assertEqual(out.shape, rough.shape)
        self.assertTrue(np.allclose(out, rough, atol=0.000001))
        self.assertEqual(material["texture_scale"], source["texture_scale"])
        self.assertEqual(material["textures"]["base_color"]["color_space"], "linear")

    def test_metric_normal_conversion_retains_float_resolution_and_is_idempotent(self):
        try:
            import mitsuba as mi
        except ImportError:
            self.skipTest("Native Mitsuba runtime is needed for EXR verification")
        pixels = np.empty((32, 4096, 3), dtype=np.float32)
        pixels[..., 0] = 0.51123
        pixels[..., 1] = np.linspace(0.25, 0.75, 4096, dtype=np.float32)
        pixels[..., 2] = 0.95555
        mi.Bitmap(pixels).write(str(self.project / "normal_gl.exr"))
        original = np.asarray(mi.Bitmap(str(self.project / "normal_gl.exr"))).copy()
        result = normalize_metric_normal_texture("normal_gl.exr", self.project)
        actual = np.asarray(mi.Bitmap(str(self.project / result["path"])))
        self.assertEqual(actual.shape, pixels.shape)
        self.assertTrue(np.allclose(actual[..., [0, 2]], original[..., [0, 2]], atol=0.000001))
        self.assertTrue(np.allclose(actual[..., 1], 1-original[..., 1], atol=0.000001))
        self.assertEqual(normalize_metric_normal_texture(result, self.project), result)
        self.assertTrue(np.array_equal(np.asarray(mi.Bitmap(str(self.project / "normal_gl.exr"))), original))


if __name__ == "__main__":
    unittest.main()

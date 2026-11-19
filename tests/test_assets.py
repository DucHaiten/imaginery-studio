"""Source geometry, material fidelity, hierarchy and CPU animation proofs."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from imaginery.assets import _GLB, _png_bytes, _read_gltf, _read_ply, evaluate_imported_clip, export_glb, import_model


def fixture(path, animated=False):
    b = _GLB()
    positions = np.array([[0, 0, 0], [0.2, 0, 0], [0, 1, 0], [0.2, 1, 0]], dtype=np.float32)
    normals = np.tile([0, 0, 1], (4, 1))
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], dtype=np.float32)
    attrs = {"POSITION": b.accessor(positions, "VEC3", bounds=True), "NORMAL": b.accessor(normals, "VEC3"), "TEXCOORD_0": b.accessor(uv, "VEC2")}
    rgba = np.full((8, 8, 4), [180, 130, 70, 255], dtype=np.uint8)
    rgba[:, :4, 3] = 0
    base = b.image_texture(_png_bytes(Image.fromarray(rgba)), "RGBA")
    orm = b.image_texture(_png_bytes(Image.fromarray(np.full((8, 8, 3), [240, 150, 200], dtype=np.uint8))), "ORM")
    normal = b.image_texture(_png_bytes(Image.fromarray(np.full((8, 8, 3), [160, 128, 250], dtype=np.uint8))), "Normal")
    material = {"name": "Test Surface", "pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.9, 1, 1], "baseColorTexture": {"index": base}, "metallicRoughnessTexture": {"index": orm}, "roughnessFactor": 0.7, "metallicFactor": 0.25}, "normalTexture": {"index": normal, "scale": 0.4}, "doubleSided": True, "alphaMode": "MASK", "alphaCutoff": 0.5, "extensions": {"KHR_materials_clearcoat": {"clearcoatFactor": 0.4}, "KHR_materials_transmission": {"transmissionFactor": 0.2}}}
    b.doc["materials"].append(material)
    primitive = {"attributes": attrs, "indices": b.accessor([0, 1, 2, 1, 3, 2], "SCALAR", 5123), "material": 0}
    b.doc["meshes"].append({"name": "Test Mesh", "primitives": [primitive]})
    if animated:
        attrs["JOINTS_0"] = b.accessor([[0, 0, 0, 0], [0, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]], "VEC4", 5121)
        attrs["WEIGHTS_0"] = b.accessor([[1, 0, 0, 0]]*4, "VEC4")
        morph = np.array([[0, 0, 0], [0, 0, 0], [0, 0, 0.3], [0, 0, 0.3]])
        primitive["targets"] = [{"POSITION": b.accessor(morph, "VEC3")}]
        b.doc["meshes"][0]["weights"] = [0]
        b.doc["nodes"] = [{"mesh": 0, "skin": 0, "name": "Skinned Mesh"}, {"name": "Joint Root", "children": [2]}, {"name": "Joint Tip"}]
        b.doc["skins"] = [{"joints": [1, 2], "skeleton": 1, "inverseBindMatrices": b.accessor(np.tile(np.eye(4).T.ravel(), (2, 1)), "MAT4")}]
        times = b.accessor([0, 1], "SCALAR")
        rotations = b.accessor([[0, 0, 0, 1], [0, 0, np.sqrt(0.5), np.sqrt(0.5)]], "VEC4")
        weights = b.accessor([0, 1], "SCALAR")
        b.doc["animations"] = [{"name": "Bend and morph", "samplers": [{"input": times, "output": rotations, "interpolation": "LINEAR"}, {"input": times, "output": weights, "interpolation": "LINEAR"}], "channels": [{"sampler": 0, "target": {"node": 2, "path": "rotation"}}, {"sampler": 1, "target": {"node": 0, "path": "weights"}}]}]
        b.doc["scenes"][0]["nodes"] = [0, 1]
    else:
        b.doc["nodes"] = [{"name": "Parent", "translation": [2, 3, 4], "children": [1]}, {"name": "Child", "translation": [1, 0, 0], "scale": [2, 1, 1], "mesh": 0}]
        b.doc["scenes"][0]["nodes"] = [0]
    b.save(path)


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"

    def tearDown(self):
        self.temporary.cleanup()

    def test_nested_transforms_uv_normals_and_pbr_channels(self):
        source = self.root / "nested.glb"
        fixture(source)
        record = import_model(source, self.project, asset_id="test")
        entity = record["entities"][0]
        v, f, n, uv = _read_ply(self.project / entity["geometry"]["path"])
        self.assertTrue(np.allclose(v.min(axis=0), [3, -4, 3]))
        self.assertTrue(np.allclose(v.max(axis=0), [3.4, -4, 4]))
        self.assertTrue(np.allclose(n, [0, -1, 0]))
        self.assertTrue(np.allclose(uv, [[0, 0], [1, 0], [0, 1], [1, 1]]))
        self.assertEqual(len(f), 2)
        material = next(iter(record["materials"].values()))
        rough = np.asarray(Image.open(self.project / material["textures"]["roughness"]["path"])) / 65535
        metal = np.asarray(Image.open(self.project / material["textures"]["metallic"]["path"])) / 65535
        alpha = np.asarray(Image.open(self.project / material["textures"]["opacity"]["path"]))
        self.assertAlmostEqual(float(rough.mean()), 150/255*0.7, places=4)
        self.assertAlmostEqual(float(metal.mean()), 200/255*0.25, places=4)
        self.assertEqual(set(np.unique(alpha)), {0, 255})
        self.assertEqual(material["clearcoat"], 0.4)
        self.assertEqual(material["transmission"], 0.2)
        self.assertTrue(material["native"]["two_sided"])
        self.assertFalse(record["metadata"]["normalized"])
        for asset in record["assets"]:
            self.assertFalse(Path(asset["path"]).is_absolute())
            self.assertTrue((self.project / asset["path"]).is_file())

    def test_glb_roundtrip_geometry_and_material_textures(self):
        source = self.root / "source.glb"
        fixture(source)
        record = import_model(source, self.project, asset_id="roundtrip")
        output = self.root / "roundtrip.glb"
        report = export_glb({"revision": 7, "entities": record["entities"], "materials": record["materials"]}, self.project, output)
        self.assertGreater(report["bytes"], 1000)
        self.assertEqual(report["triangle_count_static"], 2)
        second = import_model(output, self.root / "reopened", asset_id="reopened")
        self.assertTrue(np.allclose(second["metadata"]["bounds"]["min"], record["metadata"]["bounds"]["min"]))
        self.assertTrue(np.allclose(second["metadata"]["bounds"]["max"], record["metadata"]["bounds"]["max"]))
        self.assertEqual(second["metadata"]["geometry"]["triangles"], 2)
        self.assertIn("opacity", next(iter(second["materials"].values()))["textures"])
        # Parse using the independent installed reference data library too.
        from pygltflib import GLTF2
        gltf = GLTF2().load(str(output))
        self.assertEqual(len(gltf.meshes), 1)
        self.assertGreater(len(gltf.images), 1)

    def test_cpu_skin_morph_clip_and_animation_export(self):
        source = self.root / "animated.glb"
        fixture(source, animated=True)
        record = import_model(source, self.project, asset_id="animated")
        original = copy.deepcopy(record)
        posed = evaluate_imported_clip(record, self.project, 1, clip="Bend and morph", loop=False)
        v, _, _, _ = _read_ply(self.project / posed["entities"][0]["geometry"]["path"])
        self.assertTrue(np.allclose(v[:2], [[0, 0, 0], [0.2, 0, 0]], atol=0.000001))
        self.assertTrue(np.all(v[2:, 0] < -0.9))
        self.assertTrue(np.all(v[2:, 1] < -0.29))
        self.assertEqual(posed["entities"][0]["id"], record["entities"][0]["id"])
        self.assertEqual(posed["metadata"]["geometry"]["skinned_primitives"], 1)
        self.assertEqual(posed["metadata"]["geometry"]["morph_primitives"], 1)
        self.assertEqual(record, original)
        output = self.root / "animation-export.glb"
        report = export_glb({"revision": 1, "entities": record["entities"], "materials": record["materials"]}, self.project, output)
        self.assertEqual(report["skins"], 1)
        self.assertEqual(report["animations"], 1)
        self.assertEqual(report["preserved_animation_assets"], ["animated"])
        second_project = self.root / "reopened"
        second = import_model(output, second_project, asset_id="second")
        second_pose = evaluate_imported_clip(second, second_project, 1, clip=0, loop=False)
        v2, _, _, _ = _read_ply(second_project / second_pose["entities"][0]["geometry"]["path"])
        self.assertTrue(np.allclose(v, v2, atol=0.000001))

    def test_obj_authored_uvs_and_explicit_axis(self):
        source = self.root / "test.obj"
        source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n")
        record = import_model(source, self.project, asset_id="obj", import_options={"source_up_axis": "Y"})
        v, f, n, uv = _read_ply(self.project / record["entities"][0]["geometry"]["path"])
        self.assertEqual(len(f), 1)
        self.assertAlmostEqual(float(v[:, 2].max()), 1)
        self.assertEqual(uv.shape, (3, 2))
        self.assertTrue(np.allclose(uv, [[0, 1], [1, 1], [0, 0]]))
        self.assertEqual(record["metadata"]["source_up_axis"], "Y")

    def test_actual_head_corner_uvs(self):
        source = Path(__file__).resolve().parents[1] / "assets/library/models/lee_perry_smith_original/head.OBJ"
        if not source.is_file():
            self.skipTest("Curated source head is not included in this checkout")
        record = import_model(source, self.project, asset_id="head-proof", import_options={"source_up_axis": "Y"})
        arrays = [_read_ply(self.project / e["geometry"]["path"]) for e in record["entities"]]
        uv = np.vstack([a[3] for a in arrays])
        self.assertEqual(sum(len(a[1]) for a in arrays), 17684)
        self.assertEqual(len(uv), 35368)
        self.assertGreater(float(np.ptp(uv[:, 0])), 0.98)
        self.assertGreater(float(np.ptp(uv[:, 1])), 0.98)
        self.assertGreater(len(np.unique(uv, axis=0)), 8000)
        self.assertTrue(all(e["geometry"]["uv_v_flipped"] for e in record["entities"]))
        self.assertTrue(record["metadata"]["importer_hash"])


if __name__ == "__main__":
    unittest.main()

"""Native correspondence tests using real geometry, cameras and material maps."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from imaginery import renderer as R
from imaginery.motion_guides import capture_guides


def plane_fixture():
    return {"schema_version": 1, "id": "guides-native", "revision": 1,
            "seed": 17, "units": "m", "up_axis": "Z",
            "entities": [{"id": "floor", "kind": "rectangle", "material": "floor",
                          "params": {"size": [20, 20]}}],
            "materials": {"floor": {"type": "diffuse", "base_color": [.2, .4, .7]}},
            "lights": [], "environment": {"type": "constant", "color": [.1, .1, .1]},
            "camera": {"position": [0, 0, 4], "target": [0, 0, 0], "up": [0, 1, 0],
                       "fov": 60, "near_clip": .5, "far_clip": 100},
            "render": {"width": 96, "height": 64, "spp": 2, "aov": True,
                       "backend": "mitsuba", "device": "cpu", "integrator": "path"}}


def object_number(guides, entity):
    return next(int(k) for k, v in guides["_meta"]["objects"].items() if v["entity_id"] == entity)


def write_plane(path):
    path.write_text("ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\nproperty float y\n"
                    "property float z\nelement face 2\nproperty list uchar int vertex_indices\n"
                    "end_header\n-2 -2 0\n2 -2 0\n2 2 0\n-2 2 0\n3 0 1 2\n3 0 2 3\n")


class MotionGuideTests(unittest.TestCase):
    def test_resolve_only_preserves_geometry_and_samples_mapped_roughness(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            Image.fromarray(np.full((8, 8), 170, np.uint8)).save(Path(tmp) / 'rough.png')
            source = plane_fixture()
            source['materials']['floor'] = {'type': 'principled', 'base_color': [.4, .5, .6],
                'roughness': .2, 'textures': {'roughness': {'path': 'rough.png', 'color_space': 'linear'}},
                'texture_factors': {'roughness': .5}}
            full = capture_guides(source, source, tmp, 48, 32)
            resolved = capture_guides(source, source, tmp, 48, 32, resolve_only=True)
            for key in ['world_position', 'prev_world_position', 'normal', 'prev_normal', 'depth',
                        'prev_depth', 'object_id', 'material_id', 'geometry_valid', 'motion_valid', 'prev_uv']:
                np.testing.assert_array_equal(full[key], resolved[key])
            np.testing.assert_allclose(resolved['roughness'], 170 / 255 * .5, atol=1e-6)
            self.assertEqual(resolved['_meta']['primary_intersections_per_pixel'], 1)
            self.assertFalse(resolved['albedo'].any())
            # The same final image must reconstruct identically whether guides
            # arrive with fresh beauty AOVs or from native-frame replay. Those
            # stochastic AOVs belong to raw history/denoise, not final R2TAA.
            from imaginery.temporal import TemporalResolve
            full['spatial_albedo'] = np.zeros_like(full['albedo'])
            full['spatial_normal'] = -full['normal']
            a, b = TemporalResolve(), TemporalResolve()
            rng = np.random.default_rng(14)
            for i in range(5):
                display = rng.uniform(.35, .65, (32, 48, 3)).astype(np.float32)
                image_a, _ = a.process(display, full, 'same-native-frame', i)
                image_b, _ = b.process(display, resolved, 'same-native-frame', i)
                np.testing.assert_array_equal(image_a, image_b)
            source['materials']['floor']['texture_factors']['roughness'] = .25
            changed = capture_guides(source, source, tmp, 48, 32, resolve_only=True)
            np.testing.assert_allclose(changed['roughness'], 170 / 255 * .25, atol=1e-6)

    def test_sky_direction_reprojection_ignores_translation_and_retains_zero_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = plane_fixture()
            previous['entities'][0]['params']['size'] = [1, 1]
            current = copy.deepcopy(previous)
            current['camera']['position'] = [1, 0, 4]
            current['camera']['target'] = [1, 0, 0]
            guides = capture_guides(current, previous, tmp, 48, 32, resolve_only=True)
            sky = guides['background_motion_valid']
            self.assertGreater(int(sky.sum()), 1000)
            y, x = np.indices((32, 48))
            expected = np.stack((x + .5, y + .5), axis=-1)
            np.testing.assert_allclose(guides['background_prev_uv'][sky], expected[sky], atol=1e-4)
            self.assertFalse(guides['world_position'][sky].any())
            self.assertFalse(guides['depth'][sky].any())
            self.assertFalse(guides['geometry_valid'][sky].any())
            self.assertFalse(guides['motion_valid'][sky].any())

    def test_vertical_fov_pixel_centres_and_camera_origin_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            for width, height in [(96, 64), (64, 96)]:
                source = plane_fixture()
                original = copy.deepcopy(source)
                guides = capture_guides(source, source, tmp, width, height)
                y, x = np.indices((height, width))
                tangent = np.tan(np.deg2rad(30))
                expected = np.stack(((x + .5 - width / 2) * 8 * tangent / height,
                                     -(y + .5 - height / 2) * 8 * tangent / height,
                                     np.zeros_like(x)), axis=-1)
                np.testing.assert_allclose(guides["world_position"], expected, atol=4e-6)
                depth = np.linalg.norm(expected - np.array([0, 0, 4]), axis=-1)
                np.testing.assert_allclose(guides["depth"], depth, atol=4e-6)
                valid = guides["motion_valid"]
                np.testing.assert_allclose(guides["prev_uv"][valid],
                                           np.stack((x + .5, y + .5), axis=-1)[valid], atol=8e-5)
                np.testing.assert_allclose(guides["prev_depth"][valid], depth[valid], atol=4e-6)
                self.assertEqual(source, original)
                self.assertTrue(guides["geometry_valid"].all())
                np.testing.assert_allclose(guides["albedo"][32, 32], [.2, .4, .7], atol=1e-6)
                json.dumps(guides["_meta"], allow_nan=False)

    def test_camera_motion_projects_back_to_actual_previous_native_rays(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = plane_fixture()
            source = copy.deepcopy(previous)
            source["camera"].update(position=[.3, -.2, 3.8], target=[.1, 0, 0])
            guides = capture_guides(source, previous, tmp, 96, 64)
            valid = guides["motion_valid"]
            self.assertGreater(float(np.mean(guides["motion_length"][valid])), 1)
            mi, _ = R._runtime()
            scene, _, _ = R._build(previous, tmp, {"width": 96, "height": 64})
            uv = guides["prev_uv"][valid]
            ray, _ = scene.sensors()[0].sample_ray(0, .5,
                mi.Point2f(mi.Float(uv[:, 0] / 96), mi.Float(uv[:, 1] / 64)), mi.Point2f(.5))
            hits = scene.ray_intersect(ray)
            self.assertTrue(np.asarray(hits.is_valid()).all())
            np.testing.assert_allclose(np.asarray(hits.p).T, guides["world_position"][valid], atol=1e-5)

    def test_clipped_background_has_no_fabricated_position_or_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            for clip in [{"far_clip": 3.9}, {"near_clip": 4.1}]:
                previous = plane_fixture()
                previous["camera"].update(clip)
                old = capture_guides(previous, None, tmp, 48, 32)
                self.assertFalse(old["geometry_valid"].any())
                self.assertFalse(old["motion_valid"].any())
                self.assertFalse(old["world_position"].any())
                self.assertFalse(old["depth"].any())
                self.assertFalse(old["object_id"].any())
                source = plane_fixture()
                current = capture_guides(source, previous, tmp, 48, 32)
                self.assertTrue(current["geometry_valid"].all())
                self.assertFalse(current["motion_valid"].any())

    def test_parent_affine_motion_and_previous_normal(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = plane_fixture()
            previous["camera"] = {"position": [0, -4, 2], "target": [0, 0, .8], "fov": 55}
            previous["entities"] += [
                {"id": "carrier", "kind": "box", "params": {"size": [.001, .001, .001]},
                 "position": [-.15, .1, 0], "rotation": [-5, 2, -15], "scale": [1, .95, 1.2]},
                {"id": "subject", "kind": "box", "parent": "carrier", "material": "floor",
                 "position": [.1, 0, .8], "rotation": [0, 12, 7], "params": {"size": [1.1, .6, .8]}}]
            source = copy.deepcopy(previous)
            source["entities"][1].update(position=[.2, 0, 0], rotation=[10, -12, 30], scale=[1.1, .9, 1.05])
            guides = capture_guides(source, previous, tmp, 128, 96)
            valid = guides["motion_valid"] & (guides["object_id"] == object_number(guides, "subject"))
            self.assertGreater(np.count_nonzero(valid), 100)
            mi, _ = R._runtime()
            now = np.asarray((R._transform(source["entities"][1]) @ R._transform(source["entities"][2])).matrix)
            before = np.asarray((R._transform(previous["entities"][1]) @ R._transform(previous["entities"][2])).matrix)
            affine = before @ np.linalg.inv(now)
            expected_p = guides["world_position"][valid] @ affine[:3, :3].T + affine[:3, 3]
            # A separate native previous scene verifies projection, parent
            # composition and geometric normal transport at visible surfaces.
            scene, _, _ = R._build(previous, tmp, {"width": 128, "height": 96})
            uv = guides["prev_uv"][valid]
            ray, _ = scene.sensors()[0].sample_ray(0, .5,
                mi.Point2f(mi.Float(uv[:, 0] / 128), mi.Float(uv[:, 1] / 96)), mi.Point2f(.5))
            hits = scene.ray_intersect(ray)
            error = np.linalg.norm(np.asarray(hits.p).T - expected_p, axis=1)
            visible = np.asarray(hits.is_valid()) & (error < 2e-4)
            self.assertGreater(np.count_nonzero(visible), 100)
            np.testing.assert_allclose(guides["prev_normal"][valid][visible], np.asarray(hits.n).T[visible], atol=3e-5)
            self.assertGreater(float(np.mean(guides["motion_length"][valid])), 1)

    def test_moving_sphere_exposes_previous_depth_occlusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = plane_fixture()
            previous["camera"] = {"position": [0, -5, 2], "target": [0, 0, .3], "fov": 50}
            previous["entities"].append({"id": "sphere", "kind": "sphere", "material": "floor",
                                         "position": [0, 0, .7], "params": {"radius": .7}})
            old = capture_guides(previous, None, tmp, 128, 96)
            source = copy.deepcopy(previous)
            source["entities"][1]["position"][0] = 1.4
            guides = capture_guides(source, previous, tmp, 128, 96)
            floor = object_number(guides, "floor")
            uv = guides["prev_uv"]
            x = np.clip(np.rint(uv[:, :, 0] - .5).astype(int), 0, 127)
            y = np.clip(np.rint(uv[:, :, 1] - .5).astype(int), 0, 95)
            exposed = (guides["object_id"] == floor) & guides["motion_valid"] & (old["object_id"][y, x] != floor)
            self.assertGreater(np.count_nonzero(exposed), 80)
            self.assertTrue(np.all(old["depth"][y, x][exposed] < guides["prev_depth"][exposed]))
            sphere = object_number(guides, "sphere")
            self.assertEqual(sphere, object_number(old, "sphere"))
            moving = (guides["object_id"] == sphere) & guides["motion_valid"]
            self.assertGreater(np.count_nonzero(moving), 20)
            self.assertGreater(float(np.mean(guides["motion_length"][moving])), 10)

    def test_geometry_change_rejects_and_unchanged_part_ids_stay_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.ply", Path(tmp) / "b.ply"
            write_plane(a); write_plane(b)
            previous = plane_fixture()
            previous["entities"] = [{"id": "panel", "kind": "mesh", "material": "floor",
                                      "geometry": {"parts": [{"id": "surface", "path": "a.ply"}]}}]
            old = capture_guides(previous, None, tmp, 48, 32)
            source = copy.deepcopy(previous)
            source["entities"][0]["geometry"]["parts"][0]["path"] = "b.ply"
            changed = capture_guides(source, previous, tmp, 48, 32)
            self.assertFalse(changed["motion_valid"].any())
            np.testing.assert_array_equal(changed["object_id"], old["object_id"])
            # Mutating the same path is detected against the previous capture,
            # not by comparing two fresh stats of the already mutated file.
            old = capture_guides(previous, None, tmp, 48, 32)
            a.write_text(a.read_text() + "\n")
            mutated = capture_guides(previous, previous, tmp, 48, 32)
            self.assertFalse(mutated["motion_valid"].any())

    def test_native_texture_roughness_alpha_and_thin_lens_radius(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            Image.fromarray(np.full((8, 8, 3), 128, dtype=np.uint8)).save(Path(tmp) / "rough.png")
            source = plane_fixture()
            source["materials"]["floor"] = {"type": "principled", "base_color": [.2, .4, .7],
                "roughness": .02, "opacity": .6, "textures": {"roughness": {"path": "rough.png", "color_space": "linear"}}}
            source["camera"].update(aperture_radius=.018, focus_distance=2)
            guides = capture_guides(source, source, tmp, 96, 64)
            valid = guides["geometry_valid"]
            np.testing.assert_allclose(guides["surface_opacity"][valid], .6, atol=1e-6)
            self.assertNotIn("alpha", guides)
            # A wrapper may not expose roughness; it must never falsely report
            # the untextured scalar as the exact texture value.
            rough = guides["roughness"][valid]
            self.assertTrue(np.all((np.abs(rough - 128 / 255) < 1e-5) | (rough == 0)))
            expected_radius = .018 * (64 / (2 * np.tan(np.deg2rad(30)))) * .25
            np.testing.assert_allclose(guides["coc_radius"][valid], expected_radius, atol=1e-6)
            self.assertTrue(np.isfinite(guides["world_position"]).all())

    def test_smooth_mesh_shading_normal_is_separate_from_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "smooth.ply"
            path.write_text("ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\n"
                "property float z\nproperty float nx\nproperty float ny\nproperty float nz\n"
                "element face 1\nproperty list uchar int vertex_indices\nend_header\n"
                "-2 -2 0 -0.5 0 1\n2 -2 0 0.5 0 1\n0 2 0 0 0.5 1\n3 0 1 2\n")
            source = plane_fixture()
            source["entities"] = [{"id": "smooth", "kind": "mesh", "material": "floor",
                                    "geometry": {"path": "smooth.ply"}}]
            guides = capture_guides(source, source, tmp, 64, 48)
            valid = guides["geometry_valid"]
            np.testing.assert_allclose(guides["normal"][valid], np.tile([0, 0, 1], (valid.sum(), 1)), atol=1e-6)
            self.assertGreater(float(np.max(np.linalg.norm(guides["shading_normal"][valid] - guides["normal"][valid], axis=1))), .2)
            np.testing.assert_allclose(np.linalg.norm(guides["shading_normal"][valid], axis=1), 1, atol=1e-6)

    def test_rotated_bump_and_normal_wrappers_match_real_native_beauty_aov(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            Image.fromarray(np.full((8, 8), 128, dtype=np.uint8)).save(Path(tmp) / "flat-bump.png")
            normal_map = np.zeros((8, 8, 3), dtype=np.uint8)
            normal_map[:] = [128, 128, 255]
            Image.fromarray(normal_map).save(Path(tmp) / "flat-normal.png")
            for channel, filename in [("bump", "flat-bump.png"), ("normal", "flat-normal.png")]:
                source = plane_fixture()
                source["entities"][0]["rotation"] = [30, 0, 0]
                source["camera"].update(position=[0, -4, 4], target=[0, 0, 0], up=[0, 0, 1])
                source["materials"]["floor"] = {"type": "principled", "roughness": .5,
                    "base_color": [.2, .4, .7], "textures": {channel: filename},
                    "native": {"bump_scale": .0002}}
                guides = capture_guides(source, source, tmp, 48, 32)
                frame = R.render_snapshot(source, tmp, Path(tmp) / channel,
                    {"width": 48, "height": 32, "spp": 4, "batch_spp": 4, "aov": True})
                mi, _ = R._runtime()
                bitmap = mi.Bitmap(frame["paths"]["aov_exr"])
                values = np.asarray(bitmap)
                names = [str(f.name) for f in bitmap.struct_()]
                beauty_normal = np.stack([values[:, :, names.index("normal." + axis)] for axis in "XYZ"], axis=-1)
                valid = guides["geometry_valid"]
                np.testing.assert_allclose(guides["shading_normal"][valid], beauty_normal[valid], atol=2e-5)
                expected_geometry = np.tile([0, -.5, np.sqrt(.75)], (valid.sum(), 1))
                np.testing.assert_allclose(guides["normal"][valid], expected_geometry, atol=2e-6)
                if channel == "bump":
                    # The installed native bump wrapper exposes a different
                    # AOV-frame normal even for constant height on a tilted
                    # plane. Match that existing contract, not a guessed frame.
                    self.assertGreater(float(np.mean(np.linalg.norm(guides["shading_normal"][valid]
                                                                    - guides["normal"][valid], axis=1))), .2)

    def test_sampling_seed_does_not_change_guides_or_rebuild_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = plane_fixture()
            first = capture_guides(source, source, tmp, 64, 48, {"spp": 2, "seed": 3})
            second = capture_guides(source, source, tmp, 64, 48, {"spp": 64, "seed": 9876})
            self.assertTrue(second["_meta"]["scene_cache"]["hit"])
            for key in first:
                if key != "_meta":
                    np.testing.assert_array_equal(first[key], second[key], err_msg=key)


if __name__ == "__main__":
    unittest.main()

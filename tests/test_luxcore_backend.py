"""Actual PATHCPU transport exercises the OpenCL scene adapter on CPU CI.

These tests do not claim to verify GPU kernel compilation or vendor drivers.
"""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from imaginery.renderer import UnsupportedFeature


def fixture():
    return {"id": "luxcore-fixture", "revision": 7, "seed": 29, "units": "m", "up_axis": "Z",
        "camera": {"position": [0, -5, 2], "target": [0, 0, .5], "up": [0, 0, 1],
                   "fov": 40, "profile": "neutral", "aperture_radius": .015, "focus_distance": 5.22},
        "entities": [{"id": "floor", "kind": "rectangle", "params": {"size": [8, 8]}, "material": "floor"},
                     {"id": "subject", "kind": "box", "params": {"size": [1, 1, 1]}, "position": [0, 0, .5], "material": "subject"}],
        "materials": {"floor": {"type": "diffuse", "base_color": [.3, .3, .3]},
                      "subject": {"type": "principled", "base_color": [.65, .12, .04], "metallic": .2, "roughness": .3}},
        "lights": [{"id": "key", "type": "area", "position": [-1, -1, 4], "rotation": [180, 0, 0],
                    "size": [2, 2], "intensity": 8, "color": [1, 1, 1]}],
        "environment": {"type": "constant", "color": [.05, .05, .05], "strength": 1}}


@unittest.skipUnless(importlib.util.find_spec("pyluxcore"), "pinned pyluxcore wheel is not installed")
class LuxCoreNativeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.settings = {"backend": "luxcore", "device": "cpu", "width": 48, "height": 32,
                         "spp": 4, "aov": True, "denoise": False}
        self.environment = patch.dict("os.environ", {"IMAGINERY_THREADS": "2"})
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def render(self, source=None, **settings):
        from imaginery.luxcore_backend import render_snapshot
        return render_snapshot(source or fixture(), self.root, self.root / "frame", {**self.settings, **settings})

    def test_native_radiance_optics_aovs_and_metadata(self):
        import mitsuba as mi
        result = self.render()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["renderer"]["engine"], "PATHCPU")
        self.assertEqual(result["renderer"]["device_selection"]["device_type"], "cpu")
        raw = np.asarray(mi.Bitmap(result["paths"]["linear_exr"]))
        self.assertEqual(raw.shape, (32, 48, 3))
        self.assertTrue(np.isfinite(raw).all())
        self.assertGreater(float(raw.std()), .01)
        self.assertGreater(float(raw[:, :, 0].mean()), float(raw[:, :, 2].mean()))
        self.assertEqual(mi.Bitmap(result["paths"]["aov_exr"]).channel_count(), 12)
        properties = Path(result["paths"]["native_scene"]).read_text(encoding="utf-8")
        self.assertIn("scene.camera.lensradius = 0.015", properties)
        self.assertIn("scene.camera.screenwindow = -1.5 1.5 -1 1", properties)
        self.assertEqual(result["aov"]["unavailable_channels"], ["primitive.I"])
        self.assertGreaterEqual(result["sampling"]["complete_pixel_samples"], 48 * 32 * 4)
        self.assertEqual(json.loads(Path(result["paths"]["metadata"]).read_text(encoding="utf-8"))["revision"], 7)

    def test_texture_uv_factors_normal_bump_and_volume_are_native(self):
        from PIL import Image
        source = fixture()
        Image.fromarray(np.full((4, 4, 3), [180, 95, 32], dtype=np.uint8)).save(self.root / "color.png")
        Image.fromarray(np.full((4, 4, 3), [128, 128, 255], dtype=np.uint8)).save(self.root / "normal.png")
        Image.fromarray(np.arange(16, dtype=np.uint8).reshape(4, 4) * 16).save(self.root / "bump.png")
        source["materials"]["subject"].update(textures={
            "base_color": {"path": "color.png", "uv_scale": [2, 3], "uv_offset": [.1, .2], "uv_rotation": 15},
            "normal": {"path": "normal.png", "color_space": "linear"},
            "bump": {"path": "bump.png", "color_space": "linear"}},
            texture_factors={"base_color": [.8, .7, .6]})
        source["materials"]["glass"] = {"type": "glass", "ior": 1.46, "roughness": .04,
            "medium": {"sigma_a": [.1, .4, .8], "sigma_s": [.1, .1, .1], "g": .1}}
        source["entities"].append({"id": "glass", "kind": "box", "params": {"size": [.7, .7, 1.3]},
                                   "position": [1.3, 0, .65], "material": "glass"})
        result = self.render(source)
        self.assertEqual(result["status"], "completed")
        self.assertIn("medium", result["scene_audit"]["materials"]["glass"])
        properties = Path(result["paths"]["native_scene"]).read_text(encoding="utf-8")
        self.assertIn(".multiscattering = 1", properties)
        self.assertIn(".mapping.rotation = -15", properties)
        self.assertIn('type = "normalmap"', properties)
        self.assertIn('type = "add"', properties)
        self.assertEqual(result["scene_audit"]["unique_linear_images"], 3)

    def test_cancellation_preflight_and_active_native_session(self):
        from imaginery.luxcore_backend import render_snapshot
        marker = self.root / "cancel"
        marker.touch()
        result = render_snapshot(fixture(), self.root, self.root / "before", self.settings, cancel_path=marker)
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(result["native_scene_constructed"])
        marker.unlink()
        def progress(event):
            if event["event"] == "render_started":
                marker.touch()
        result = render_snapshot(fixture(), self.root, self.root / "active", {**self.settings, "spp": 65536},
                                 cancel_path=marker, progress=progress)
        self.assertEqual(result["status"], "cancelled")
        self.assertLess(result["timing"]["total_seconds"], 15)

    def test_hair_rejected_and_gpu_mask_excludes_cpu(self):
        from imaginery.luxcore_backend import _configuration_values
        source = fixture()
        source["materials"]["subject"] = {"type": "hair"}
        with self.assertRaisesRegex(UnsupportedFeature, "hair BSDF"):
            self.render(source)
        from imaginery.renderer import _settings
        values = _configuration_values(_settings(source, self.settings),
            {"engine": "PATHOCL", "device_type": "opencl", "device_index": 2, "native_device_count": 4}, self.root)
        self.assertEqual(values["opencl.devices.select"], "0010")
        self.assertFalse(values["opencl.cpu.use"])
        self.assertEqual(values["opencl.native.threads.count"], 0)


if __name__ == "__main__":
    unittest.main()

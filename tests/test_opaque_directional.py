"""Native contract checks for the directional emitter's opaque scene bounds."""
import unittest

import numpy as np

from imaginery import renderer as R
from imaginery.opaque_directional import make_directional_emitter, bind_directional_emitters


class OpaqueDirectionalTests(unittest.TestCase):
    def setUp(self):
        self.mi, self.dr = R._runtime()
        self.description = {"type": "directional", "direction": [1.0, 2.0, -3.0],
                            "irradiance": {"type": "rgb", "value": [1.3, 2.1, .7]}}

    def equal(self, first, second):
        np.testing.assert_allclose(np.asarray(first), np.asarray(second),
                                   rtol=.000001, atol=.0000001, equal_nan=True)

    def sample_contract(self, native, adapter):
        mi, dr = self.mi, self.dr
        interaction = dr.zeros(mi.Interaction3f, 4)
        interaction.p = mi.Point3f([[0, 1, -40, 1000], [0, -2, 60, -1000], [0, 3, 80, 1000]])
        interaction.time = mi.Float([0, .25, .5, 1])
        active = mi.Bool([True, False, True, True])
        sample = mi.Point2f(.23, .76)
        expected, ew = native.sample_direction(interaction, sample, active)
        actual, aw = adapter.sample_direction(interaction, sample, active)
        for key in ("p", "n", "uv", "time", "pdf", "delta", "d", "dist"):
            self.equal(getattr(expected, key), getattr(actual, key))
        self.equal(ew, aw)
        self.assertTrue(bool(dr.all(actual.emitter == mi.EmitterPtr(adapter))))
        # Virtual dispatch masks inactive lanes; compare with the same native
        # dispatch form, rather than an unmasked direct call.
        expected, ew = mi.EmitterPtr(native).sample_direction(interaction, sample, active)
        actual, aw = mi.EmitterPtr(adapter).sample_direction(interaction, sample, active)
        self.equal(expected.p, actual.p)
        self.equal(ew, aw)
        self.equal(native.pdf_direction(interaction, expected, active),
                   adapter.pdf_direction(interaction, actual, active))
        self.equal(native.eval_direction(interaction, expected, active),
                   adapter.eval_direction(interaction, actual, active))
        for spatial_sample in [(0, 1), (.5, .5), (.13, .87)]:
            first, fw = native.sample_ray(interaction.time, mi.Float(.31), mi.Point2f(spatial_sample), sample, active)
            second, sw = adapter.sample_ray(interaction.time, mi.Float(.31), mi.Point2f(spatial_sample), sample, active)
            for key in ("o", "d", "time", "wavelengths"):
                self.equal(getattr(first, key), getattr(second, key))
            self.equal(fw, sw)
        first, fw = native.sample_position(mi.Float(0), sample, active)
        second, sw = adapter.sample_position(mi.Float(0), sample, active)
        self.equal(first.p, second.p)
        self.equal(fw, sw)
        si = dr.zeros(mi.SurfaceInteraction3f)
        self.equal(native.eval(si), adapter.eval(si))
        self.assertEqual(native.flags(), adapter.flags())
        self.assertEqual(native.needs_sample_2(), adapter.needs_sample_2())
        self.assertEqual(native.needs_sample_3(), adapter.needs_sample_3())

    def test_default_unit_sphere_and_empty_scene_match_native(self):
        mi = self.mi
        native = mi.load_dict(self.description)
        adapter = make_directional_emitter(self.description)
        self.sample_contract(native, adapter)
        scene = mi.load_dict({"type": "scene", "light": adapter})
        records = bind_directional_emitters(scene)
        native.set_scene(scene)
        self.assertFalse(records[0]["bbox_valid"])
        self.assertEqual(records[0]["radius"], mi.math.RayEpsilon)
        self.assertFalse(native.bbox().valid())
        self.assertFalse(adapter.bbox().valid())
        self.sample_contract(native, adapter)

    def test_rebinding_preserves_exact_native_bounds_and_sampling(self):
        mi, dr = self.mi, self.dr
        native = mi.load_dict(self.description)
        adapter = make_directional_emitter(self.description)
        centers = []
        for z in [3.188594, 3.188495]:
            scene = mi.load_dict({"type": "scene", "sphere": {"type": "sphere", "center": [10, 244.1, z], "radius": 2}})
            adapter.bind_scene(scene)
            native.set_scene(scene)
            self.sample_contract(native, adapter)
            centers.append(adapter.bound_record["center"])
            self.assertEqual(adapter.bound_center.x.state, dr.VarState.Evaluated)
            self.assertEqual(adapter.bound_center.y.state, dr.VarState.Evaluated)
            self.assertEqual(adapter.bound_center.z.state, dr.VarState.Evaluated)
            self.assertEqual(adapter.bound_radius.state, dr.VarState.Evaluated)
        self.assertNotEqual(centers[0][2], centers[1][2])

    def test_constructor_uses_native_validation_transform_and_flags(self):
        mi = self.mi
        description = {**self.description, "sampling_weight": .75}
        native = mi.load_dict(description)
        adapter = make_directional_emitter(description)
        self.assertEqual(native.sampling_weight(), adapter.sampling_weight())
        self.equal(native.world_transform().matrix, adapter.world_transform().matrix)
        self.equal(native.world_transform().inverse_transpose, adapter.world_transform().inverse_transpose)
        self.equal(native.world_transform().matrix, mi.Endpoint.world_transform(adapter).matrix)
        with self.assertRaises(RuntimeError):
            make_directional_emitter({**description, "to_world": mi.ScalarAffineTransform4f()})
        with self.assertRaises(RuntimeError):
            make_directional_emitter({"type": "directional", "irradiance": {"type": "checkerboard"}})

    def test_small_render_matches_native_for_both_poses(self):
        mi = self.mi

        def render(z, use_adapter):
            light = make_directional_emitter(self.description) if use_adapter else mi.load_dict(self.description)
            scene = mi.load_dict({"type": "scene", "integrator": {"type": "path", "max_depth": 4},
                                 "sensor": {"type": "perspective", "to_world": mi.ScalarAffineTransform4f.look_at([0, -5, 3], [0, 0, .5], [0, 0, 1]),
                                            "film": {"type": "hdrfilm", "width": 32, "height": 18,
                                                     "rfilter": {"type": "box"}},
                                            "sampler": {"type": "independent", "sample_count": 2}},
                                 "sphere": {"type": "sphere", "center": [0, 0, z], "radius": .5,
                                            "bsdf": {"type": "diffuse", "reflectance": {"type": "rgb", "value": [.3, .5, .2]}}},
                                 "ground": {"type": "rectangle", "to_world": mi.ScalarAffineTransform4f.scale([3, 3, 1])},
                                 "light": light, "environment": {"type": "constant", "radiance": .1}})
            if use_adapter:
                self.assertEqual(len(bind_directional_emitters(scene)), 1)
            return np.array(mi.render(scene, spp=2, seed=4723), dtype=np.float32, copy=True)

        for z in [.5, .5001]:
            expected = render(z, False)
            actual = render(z, True)
            self.assertTrue(np.isfinite(actual).all())
            self.equal(expected, actual)


if __name__ == "__main__":
    unittest.main()

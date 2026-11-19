"""Native transport and source-identity checks; no mocked renderer outputs."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from imaginery.renderer import (
    _material_native, _native_curve_backend, _runtime, _make_tile_sensor, _texture, build_scene, display_transform, pick,
    render_snapshot, UnsupportedFeature, RendererError,
)


def fixture():
    return {
        "schema_version": 1, "id": "renderer-fixture", "revision": 7,
        "units": "m", "up_axis": "Z", "seed": 23,
        "entities": [
            {"id": "ground", "kind": "rectangle", "params": {"size": [8, 8]}, "material": "floor"},
            {"id": "subject", "kind": "sphere", "position": [0, 0, .5], "params": {"radius": .5}, "material": "subject"},
        ],
        "materials": {
            "floor": {"type": "diffuse", "base_color": [.35, .35, .35]},
            "subject": {"type": "principled", "base_color": [.4, .12, .06], "roughness": .3, "clearcoat": .4},
        },
        "lights": [{"id": "key", "type": "area", "position": [-1, -1, 3],
                    "rotation": [180, 0, 0], "size": [1.5, 1.5], "color": [1, 1, 1], "intensity": 8}],
        "environment": {"type": "constant", "color": [.08, .09, .1], "strength": 1},
        "camera": {"position": [0, -3, 1.1], "target": [0, 0, .5], "up": [0, 0, 1], "fov": 42, "profile": "neutral"},
        "render": {"width": 96, "height": 64, "spp": 4, "batch_spp": 2, "tile_size": 48, "integrator": "volpath"},
    }


def write_plane(path):
    path.write_text("""ply
format ascii 1.0
element vertex 4
property float x
property float y
property float z
property float s
property float t
element face 2
property list uchar int vertex_indices
end_header
-1 -1 0 0 0
1 -1 0 2 0
1 1 0 2 2
-1 1 0 0 2
3 0 1 2
3 0 2 3
""")


class RendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mi, cls.dr = _runtime()

    def test_native_diffuse_eval_pdf_and_furnace(self):
        mi, dr = self.mi, self.dr
        albedo = np.array([.2, .5, .8])
        bsdf = mi.load_dict({"type": "diffuse", "reflectance": {"type": "rgb", "value": albedo.tolist()}})
        si = dr.zeros(mi.SurfaceInteraction3f)
        si.wi = mi.Vector3f(0, 0, 1)
        ctx = mi.BSDFContext()
        wo = mi.Vector3f(.6, 0, .8)
        # Mitsuba eval returns f*cos(theta), not unweighted f.
        value = np.array(bsdf.eval(ctx, si, wo)).reshape(3)
        pdf = float(bsdf.pdf(ctx, si, wo)[0])
        np.testing.assert_allclose(value, albedo * .8 / math.pi, rtol=2e-6)
        self.assertAlmostEqual(pdf, .8 / math.pi, places=6)
        # Integrate actual native BSDF evaluations under uniform white radiance.
        n = 32768
        z = (np.arange(n, dtype=np.float32) + .5) / n
        phi = np.mod(np.arange(n) * .61803398875, 1).astype(np.float32) * (2 * math.pi)
        radius = np.sqrt(1 - z * z)
        direction = mi.Vector3f(mi.Float(radius * np.cos(phi)), mi.Float(radius * np.sin(phi)), mi.Float(z))
        furnace = np.array(bsdf.eval(ctx, si, direction)).mean(axis=1) * (2 * math.pi)
        np.testing.assert_allclose(furnace, albedo, rtol=3e-5, atol=1e-6)
        sampled, weight = bsdf.sample(ctx, si, mi.Float(z), mi.Point2f(mi.Float(z), mi.Float(np.mod(z * 97.13, 1))))
        np.testing.assert_allclose(np.array(weight).mean(axis=1), albedo, rtol=3e-4)
        self.assertTrue(np.all(np.array(sampled.pdf) >= 0))

    def test_native_frame_tiling_exr_and_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = fixture()
            original = copy.deepcopy(source)
            result = render_snapshot(source, tmp, Path(tmp) / "render")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["revision"], 7)
            self.assertEqual(result["sampling"]["complete_pixel_samples"], 96 * 64 * 4)
            self.assertEqual(source, original)
            pixels = np.array(self.mi.Bitmap(result["paths"]["linear_exr"]))
            self.assertEqual(pixels.shape, (64, 96, 3))
            self.assertTrue(np.isfinite(pixels).all())
            self.assertGreater(float(np.max(pixels)), .01)
            aovs = self.mi.Bitmap(result["paths"]["aov_exr"])
            names = [str(f.name) for f in aovs.struct_()]
            self.assertIn("depth.T", names)
            self.assertIn("shape.I", names)
            self.assertGreater(result["timing"]["render_seconds_synchronized"], 0)

    def test_picking_source_identity_and_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = fixture()
            result = pick(source, tmp, 47.5, 31.5, 96, 64)
            self.assertTrue(result["hit"])
            self.assertEqual(result["entity_id"], "subject")
            self.assertEqual(result["material_id"], "subject")
            self.assertEqual(result["revision"], 7)
            self.assertLess(abs(np.linalg.norm(np.array(result["position"]) - [0, 0, .5]) - .5), .00001)
            source["camera"]["profile"] = "bodycam"
            self.assertEqual(pick(source, tmp, 47.5, 31.5, 96, 64)["entity_id"], "subject")

    def test_geometric_pick_keeps_alpha_surface_without_loading_maps(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=fixture()
            source['materials']['subject'].update(opacity=0,
                textures={'opacity':'intentionally-not-decoded-by-pick.png','normal':'also-not-decoded.exr'})
            before=copy.deepcopy(source)
            result=pick(source,tmp,47.5,31.5,96,64)
            self.assertEqual(result['entity_id'],'subject')
            self.assertEqual(result['material_id'],'subject')
            self.assertFalse(result['material_bitmaps_loaded'])
            self.assertIn('no alpha or transmission traversal',result['selection_model'])
            self.assertEqual(source,before)

    def test_mesh_parts_texture_uv_and_stable_part(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            write_plane(p / "plane.ply")
            checker = np.zeros((16, 16, 3), dtype=np.uint8)
            checker[:, :8] = [220, 60, 30]
            checker[:, 8:] = [30, 130, 200]
            Image.fromarray(checker).save(p / "color.png")
            source = fixture()
            source["entities"] = [{"id": "panel", "kind": "mesh", "material": "floor",
                "geometry": {"path": "plane.ply", "render_parts": True,
                             "parts": [{"id": "top", "path": "plane.ply", "material": "floor"}]}}]
            source["camera"].update(position=[0, -2, 2], target=[0, 0, 0])
            source["materials"]["floor"].update(textures={"base_color": "color.png"}, texture_scale=[.5, .5])
            result = pick(source, p, 47.5, 31.5, 96, 64)
            self.assertEqual(result["entity_id"], "panel")
            self.assertEqual(result["part_id"], "top")
            scene = build_scene(source, p)
            self.assertEqual(len(scene.shapes()), 2)  # one part and one emitter, no duplicate combined export
            rendered = render_snapshot(source, p, p / "render", {"spp": 2})
            self.assertEqual(rendered["status"], "completed")

    def test_volume_and_hair_are_native_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "hair.curves").write_text("-.1 0 1 .008\n0 0 1.2 .008\n.1 0 1.4 .008\n.2 0 1.45 .006\n")
            source = fixture()
            source["materials"]["subject"] = {"type": "skin", "roughness": .12, "ior": 1.4,
                "medium": {"sigma_a": [.4, 1.2, 3], "sigma_s": [5, 9, 12], "g": .2}}
            source["materials"]["fiber"] = {"type": "hair", "roughness": .3}
            source["entities"].append({"id": "fiber", "kind": "curves", "geometry": {"path": "hair.curves"}, "material": "fiber"})
            result = render_snapshot(source, p, p / "volume", {"spp": 8})
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["scene_audit"]["materials"]["subject"]["medium"]["model"], "homogeneous volume transport")
            self.assertIn("imaginery_bsplinecurve", [s["native_type"] for s in result["scene_audit"]["shapes"].values()])
            source["materials"]["subject"] = {"type": "glass", "roughness": .12, "ior": 1.4}
            without = render_snapshot(source, p, p / "without", {"spp": 8})
            a = np.asarray(self.mi.Bitmap(result["paths"]["linear_exr"]))
            b = np.asarray(self.mi.Bitmap(without["paths"]["linear_exr"]))
            self.assertGreater(float(np.mean(np.abs(a - b))), .001)

    def test_curve_endpoint_preserves_geometry_and_finite_derivatives(self):
        """Global v=1 must use the last segment and its endpoint, not index N."""
        mi, dr = self.mi, self.dr
        points = np.array([
            [-.3, 0, 0, .01], [-.2, .03, .1, .01], [-.1, .06, .2, .01], [0, .12, .3, .01],
            [.1, 0, 0, .01], [.2, .02, .1, .01], [.3, .08, .2, .01], [.4, .18, .3, .01],
        ], dtype=np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "endpoint.curves"
            lines = [" ".join(str(float(v)) for v in row) for row in points]
            path.write_text("\n".join(lines[:4]) + "\n\n" + "\n".join(lines[4:]) + "\n")
            backend = _native_curve_backend()
            shape = mi.load_dict({"type": backend["plugin"], "filename": str(path)})
            loaded = np.array(mi.traverse(shape)["control_points"]).reshape(-1, 4)
            np.testing.assert_array_equal(loaded, points)
            self.assertEqual(shape.primitive_count(), 2)
            flags = int(mi.RayFlags.All | mi.RayFlags.dNSdUV | mi.RayFlags.dNGdUV)
            si = shape.eval_parameterization(mi.Point2f(mi.Float([0, .2, .4, .8]), 1), flags)
            values = [si.p, si.n, si.dp_du, si.dp_dv, si.dn_du, si.dn_dv]
            dr.eval(*values)
            for value in values:
                self.assertTrue(np.isfinite(np.array(value)).all())
            self.assertTrue(np.all(np.array(si.prim_index) == 1))
            self.assertTrue(np.all(np.array(si.uv.y) == 1))
            center = (points[5, :3] + 4 * points[6, :3] + points[7, :3]) / 6
            distances = np.linalg.norm(np.array(si.p).T - center, axis=1)
            np.testing.assert_allclose(distances, .01, rtol=0, atol=.000001)
            np.testing.assert_allclose(np.linalg.norm(np.array(si.n), axis=0), 1, atol=.000001)

    def test_unsupported_layers_cancel_and_neutral_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = fixture()
            source["render"]["max_diffuse_bounces"] = 6
            with self.assertRaisesRegex(UnsupportedFeature, "max_diffuse_bounces"):
                build_scene(source, tmp)
            with self.assertRaisesRegex(UnsupportedFeature, "denoiser"):
                render_snapshot(fixture(), tmp, Path(tmp) / "unsupported-preset",
                                {"denoiser": "NRD_REBLUR"})
            source = fixture()
            source["materials"]["subject"]["fields"] = {"unbaked": {"type": "noise"}}
            with self.assertRaises(UnsupportedFeature):
                build_scene(source, tmp)
            source=fixture()
            source['entities']=[{'id':'uncompiled_wall','kind':'wall','params':{'width':5,'height':3,'thickness':.2},'material':'floor'}]
            with self.assertRaisesRegex(RendererError,'requires compiled geometry.path'):
                build_scene(source,tmp)
            source = fixture()
            source["materials"]["subject"]["textures"] = {"unimplemented_layer": "x.exr"}
            with self.assertRaises(UnsupportedFeature):
                build_scene(source, tmp)
            source = fixture()
            cancel = Path(tmp) / "cancel"
            cancel.touch()
            result = render_snapshot(source, tmp, Path(tmp) / "cancelled", cancel_path=cancel)
            self.assertEqual(result["status"], "cancelled")
            self.assertFalse(result["native_scene_constructed"])
            self.assertNotIn("linear_exr", result["paths"])
            image = np.full((4, 4, 3), .18, dtype=np.float32)
            a = display_transform(image, {"profile": "neutral", "grain": 1, "distortion": 1}, 1)
            b = display_transform(image, {"profile": "neutral"}, 2)
            np.testing.assert_array_equal(a, b)

    def test_affine_sphere_and_closed_cylinder_preserve_source_dimensions(self):
        for kind in ("sphere", "cylinder"):
            source = fixture()
            source["entities"] = [{"id": "affine", "kind": kind, "scale": [2, 1, .5]}]
            source["lights"] = []
            scene = build_scene(source, ".")
            bbox = scene.shapes()[0].bbox()
            np.testing.assert_allclose(np.array(bbox.min), [-1, -.5, -.25], atol=1e-6)
            np.testing.assert_allclose(np.array(bbox.max), [1, .5, .25], atol=1e-6)
            hit = scene.ray_intersect(self.mi.Ray3f([0, 0, 2], [0, 0, -1]))
            self.assertTrue(bool(hit.is_valid()[0]))
            self.assertAlmostEqual(float(hit.p.z[0]), .25, places=5)
            self.assertGreater(float(hit.n.z[0]), .99)

    def test_cpu_denoise_keeps_raw_radiance_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = fixture()
            raw = render_snapshot(source, tmp, Path(tmp) / "raw", {"spp": 2})
            denoised = render_snapshot(source, tmp, Path(tmp) / "denoised", {"spp": 2, "denoise": True})
            a = np.asarray(self.mi.Bitmap(raw["paths"]["linear_exr"]))
            b = np.asarray(self.mi.Bitmap(denoised["paths"]["linear_exr"]))
            c = np.asarray(self.mi.Bitmap(denoised["paths"]["denoised_exr"]))
            np.testing.assert_allclose(a, b, rtol=0, atol=0)
            self.assertTrue(np.isfinite(c).all())
            self.assertGreater(float(np.mean(np.abs(b - c))), 0)
            self.assertEqual(denoised["denoise"]["device"], "CPU")
            self.assertTrue(denoised["denoise"]["raw_linear_unchanged"])

    def test_release_native_before_postprocess_preserves_pixels_and_aovs(self):
        from imaginery.renderer import _RENDER_CACHE, _settings
        from PIL import Image
        self.assertEqual(_settings(fixture())['release_native_before_postprocess'],'auto')
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);source=fixture()
            kept=render_snapshot(source,p,p/'kept',{'spp':4,'denoise':True,'release_native_before_postprocess':False})
            self.assertTrue(_RENDER_CACHE)
            released=render_snapshot(source,p,p/'released',{'spp':4,'denoise':True,'release_native_before_postprocess':True})
            self.assertFalse(_RENDER_CACHE)
            self.assertTrue(released['memory']['released_before_postprocess'])
            for key in ['linear_exr','aov_exr','denoised_exr']:
                np.testing.assert_array_equal(np.asarray(self.mi.Bitmap(kept['paths'][key])),
                                              np.asarray(self.mi.Bitmap(released['paths'][key])))
            np.testing.assert_array_equal(np.asarray(Image.open(kept['paths']['png'])),
                                          np.asarray(Image.open(released['paths']['png'])))

    def test_hdr_emission_texture_is_actual_radiance(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            self.mi.Bitmap(np.full((4, 4, 3), [5, 2, 1], dtype=np.float32)).write(str(p / "emission.exr"))
            source = fixture()
            source["entities"] = [{"id": "panel", "kind": "rectangle", "params": {"size": [2, 2]}, "material": "surface"}]
            source["materials"] = {"surface": {"type": "principled", "base_color": [.1, .1, .1],
                "textures": {"emission": {"path": "emission.exr", "color_space": "linear"}}}}
            source["lights"] = []
            source["environment"] = {"type": "constant", "color": [0, 0, 0], "strength": 0}
            source["camera"] = {"position": [0, 0, 2], "target": [0, 0, 0], "up": [0, 1, 0], "fov": 40, "profile": "neutral"}
            result = render_snapshot(source, p, p / "emission", {"width": 32, "height": 32, "spp": 1})
            pixels = np.asarray(self.mi.Bitmap(result["paths"]["linear_exr"]))
            np.testing.assert_allclose(pixels[16, 16], [5, 2, 1], rtol=1e-5)

    def test_imported_transmission_and_double_sided_materials_construct(self):
        for kind in ("principled", "glass", "water", "skin", "leaf"):
            source = fixture()
            source["materials"]["subject"] = {"type": kind, "transmission": .8,
                                                "native": {"two_sided": True}}
            scene = build_scene(source, ".")
            self.assertGreater(len(scene.shapes()), 0)

    def test_opaque_tile_camera_matches_full_frame_rays_and_differentials(self):
        mi = self.mi
        for aperture in (0, .007):
            source = fixture()
            source["camera"].update(aperture_radius=aperture, focus_distance=3.0)
            source["render"].update(width=801, height=451)
            base = build_scene(source, ".").sensors()[0]
            for x,y,w,h in [(0,0,256,256),(256,0,256,256),(768,256,33,195)]:
                tile = _make_tile_sensor(base,801,451,w,h)
                tile.set_offset(x,y)
                self.assertEqual(tile.needs_aperture_sample(),base.needs_aperture_sample())
                for u,v in [(0,0),(.5,.5),(1,1),(.127,.913)]:
                    a,aw=tile.sample_ray_differential(0,.37,mi.Point2f(u,v),mi.Point2f(.23,.71))
                    b,bw=base.sample_ray_differential(0,.37,mi.Point2f((x+u*w)/801,(y+v*h)/451),mi.Point2f(.23,.71))
                    for field in ["o","d","o_x","o_y","d_x","d_y"]:
                        np.testing.assert_allclose(np.array(getattr(a,field)),np.array(getattr(b,field)),rtol=1e-5,atol=2e-6)
                    np.testing.assert_allclose(np.array(aw),np.array(bw),rtol=1e-6)

    def test_zero_emission_does_not_create_native_light(self):
        source=fixture()
        source["materials"]["subject"]["emission_color"]=[0,0,0]
        scene=build_scene(source,".")
        # One intentional area source and the environment only.
        self.assertEqual(len(scene.emitters()),2)

    def test_explicit_texture_factors_change_native_eval_and_render(self):
        mi,dr=self.mi,self.dr
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            mi.Bitmap(np.full((16,32,3),[.4,.3,.2],dtype=np.float32)).write(str(p/'color.exr'))
            mi.Bitmap(np.full((16,32),.32,dtype=np.float32)).write(str(p/'rough.exr'))
            source=fixture()
            material=source['materials']['subject']
            material.update(base_color=[.01,.01,.01],roughness=.9,
                textures={'base_color':{'path':'color.exr','color_space':'linear'},'roughness':'rough.exr'})
            si=dr.zeros(mi.SurfaceInteraction3f);si.uv=mi.Point2f(.37,.52)
            # Ordinary numeric controls remain fallbacks and do not multiply maps.
            np.testing.assert_allclose(np.array(_texture(material,'base_color',p,None).eval_3(si)).reshape(3),[.4,.3,.2],rtol=1e-5)
            raw=render_snapshot(source,p,p/'default',{'spp':8})
            material['texture_factors']={'base_color':[.25,1,1.5],'roughness':0}
            tex=_texture(material,'base_color',p,None)
            np.testing.assert_allclose(np.array(tex.eval_3(si)).reshape(3),[.1,.3,.3],rtol=1e-5)
            np.testing.assert_array_equal(np.array(tex.resolution()),[32,16])
            self.assertAlmostEqual(float(_texture(material,'roughness',p,None).eval_1(si)[0]),.001,places=6)
            changed=render_snapshot(source,p,p/'changed',{'spp':8})
            a=np.asarray(mi.Bitmap(raw['paths']['linear_exr']))
            b=np.asarray(mi.Bitmap(changed['paths']['linear_exr']))
            self.assertGreater(float(np.mean(np.abs(a-b))),.0001)

    def test_metric_normal_matches_native_bump_for_both_uv_handednesses(self):
        from imaginery.meshes import write_ply
        mi,dr=self.mi,self.dr
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            height=np.tile(np.linspace(0,1,64,dtype=np.float32)[:,None],(1,64))
            mi.Bitmap(height).write(str(p/'height.exr'))
            slope=.1*(64/63)/2
            normal=np.array([0,-slope,1]);normal/=np.linalg.norm(normal)
            mi.Bitmap(np.full((16,16,3),(normal+1)/2,dtype=np.float32)).write(str(p/'normal.exr'))
            for mirrored in (False,True):
                uv=[[0,0],[1,0],[1,1],[0,1]]
                if mirrored:uv=[[u,1-v] for u,v in uv]
                plane=p/('plane-'+str(mirrored)+'.ply')
                write_ply(plane,[[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0]],[[0,1,2],[0,2,3]],[[0,0,1]]*4,uv)
                mapped=_texture({'textures':{'normal':{'path':'normal.exr','color_space':'linear',
                    'normal_convention':'native_metric_uv','normal_source_sha256':'native-fixture'}}},'normal',p,None)
                directions=[]
                for bsdf in [{'type':'bumpmap','scale':.1,'texture':{'type':'bitmap','filename':str(p/'height.exr'),'raw':True}},
                             {'type':'normalmap','normalmap':mapped}]:
                    bsdf['bsdf']={'type':'conductor','material':'none'}
                    scene=mi.load_dict({'type':'scene','plane':{'type':'ply','filename':str(plane),'bsdf':bsdf}})
                    si=scene.ray_intersect(mi.Ray3f([0,0,2],[0,0,-1]))
                    sample,_=si.bsdf().sample(mi.BSDFContext(),si,.5,mi.Point2f(.3,.7))
                    directions.append(np.asarray(si.to_world(sample.wo)).reshape(3))
                np.testing.assert_allclose(directions[0],directions[1],rtol=2e-5,atol=2e-6)
                self.assertGreater(directions[1][1] if mirrored else -directions[1][1],0)


if __name__ == "__main__":
    unittest.main()

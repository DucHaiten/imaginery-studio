"""Actual import/export witnesses for the v0.4 asset-route audit repairs."""
from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.assets import (
    AssetError, _GLB, _accessor, _read_gltf, _read_ply, _to_linear,
    evaluate_imported_clip, export_glb, import_model,
)
from imaginery.store import empty_project
from test_assets import fixture


def rewrite_glb(path, mutate):
    doc, buffers, _ = _read_gltf(path)
    mutate(doc)
    builder = _GLB()
    builder.doc, builder.binary = doc, bytearray(buffers[0])
    builder.save(path)


def scene(material=None, kind="rectangle", **entity_values):
    result = empty_project("Asset acceptance fixture")
    result["entities"] = [{"id": "surface", "kind": kind, "name": "Surface", "material": "default",
                           "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1],
                           "params": {}, "geometry": {}, "visible": True, "parent": None, **entity_values}]
    if material is not None:
        result["materials"]["default"] = {"id": "default", "type": "principled", **material}
    return result


def read_export(tmp_path, source, **options):
    output = tmp_path / "output.glb"
    report = export_glb(source, tmp_path, output, **options)
    return report, _read_gltf(output)


def texture_pixels(doc, images, texture_info):
    image_index = doc["textures"][texture_info["index"]]["source"]
    with Image.open(io.BytesIO(images[image_index])) as image:
        return np.asarray(image.convert("RGBA"), dtype=float) / 255


def test_import_cache_rebuilds_missing_or_modified_derived_files(tmp_path):
    source = tmp_path / "source.glb"
    fixture(source)
    project = tmp_path / "project"
    original = import_model(source, project, asset_id="cache")
    path = project / original["entities"][0]["geometry"]["path"]
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    path.unlink()
    rebuilt = import_model(source, project, asset_id="cache")
    assert rebuilt["metadata"]["cache_key"] == original["metadata"]["cache_key"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected
    image_asset = next(a for a in original["assets"] if a["kind"] == "texture")
    texture = project / image_asset["path"]
    texture.write_bytes(b"not the texture")
    import_model(source, project, asset_id="cache")
    assert hashlib.sha256(texture.read_bytes()).hexdigest() == image_asset["sha256"]


def test_override_texture_bytes_participate_in_import_key(tmp_path):
    source = tmp_path / "source.glb"
    fixture(source)
    override = tmp_path / "override.png"
    Image.new("RGB", (8, 8), "red").save(override)
    options = {"*": {"textures": {"base_color": str(override)}}}
    first = import_model(source, tmp_path / "project", material_overrides=options)
    Image.new("RGB", (8, 8), "blue").save(override)
    second = import_model(source, tmp_path / "project", material_overrides=options)
    assert first["metadata"]["cache_key"] != second["metadata"]["cache_key"]


def make_builder(tmp_path, monkeypatch, animated=True):
    import imaginery.scene_builder as module
    library = tmp_path / "library"
    library.mkdir()
    path = library / "source.glb"
    fixture(path, animated=animated)
    catalog = {"test": {"kind": "model", "license": "CC0", "files": [{"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]}}
    (library / "manifest.json").write_text(json.dumps({"assets": catalog}))
    monkeypatch.setattr(module, "LIBRARY", library)
    return module.Builder("Builder fixture", tmp_path / "project"), path


def test_builder_cache_hashes_bytes_despite_stale_catalog(tmp_path, monkeypatch):
    builder, path = make_builder(tmp_path, monkeypatch, animated=False)
    first = builder.import_asset("test", instance="first")
    old_catalog = copy.deepcopy(builder.catalog)
    rewrite_glb(path, lambda d: d["nodes"][0].update(translation=[8, 3, 4]))
    second = builder.import_asset("test", instance="second")
    assert builder.catalog == old_catalog
    assert first["metadata"]["cache_key"] != second["metadata"]["cache_key"]
    assert second["metadata"]["bounds"]["min"][0] == 9
    catalog_record = next(a for a in builder.source["assets"] if a["id"] == "test")
    assert catalog_record["files"][0]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert catalog_record["files"][0]["catalog_sha256"] != catalog_record["files"][0]["sha256"]


def test_missing_uv_import_has_entity_material_mapping_diagnostic(tmp_path):
    source = tmp_path / "no-uv.glb"
    fixture(source)
    rewrite_glb(source, lambda d: d["meshes"][0]["primitives"][0]["attributes"].pop("TEXCOORD_0"))
    record = import_model(source, tmp_path / "project", asset_id="no-uv")
    entity = record["entities"][0]
    diagnostic = next(d for d in record["metadata"]["render_limitations"] if d["status"] == "mapping-required")
    assert diagnostic["entity"] == entity["id"]
    assert diagnostic["material"] == entity["material"]
    assert entity["geometry"]["has_authored_uv"] is False


def test_authored_constant_uv_is_not_mislabeled_missing(tmp_path):
    path = tmp_path / "constant.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt .25 .25\nf 1/1 2/1 3/1\n")
    record = import_model(path, tmp_path / "project")
    assert record["entities"][0]["geometry"]["has_authored_uv"] is True
    assert not record["metadata"]["render_limitations"]


@pytest.mark.parametrize("options,expected,status", [({"source_units": "mm"}, 1, "declared"), ({"source_units": "m"}, 1000, "declared"), ({}, 1000, "assumed")])
def test_obj_unit_conversion_and_assumption_evidence(tmp_path, options, expected, status):
    source = tmp_path / "units.obj"
    source.write_text("v 0 0 0\nv 1000 0 0\nv 0 1000 0\nf 1 2 3\n")
    record = import_model(source, tmp_path / "project", import_options=options)
    assert record["metadata"]["bounds"]["max"][0] == expected
    assert record["metadata"]["unit_conversion"]["status"] == status
    assert record["metadata"]["unit_conversion"]["conversion_applied_once"] is True


def test_obj_direct_geometry_exports_actual_triangle_and_uv(tmp_path):
    path = tmp_path / "direct.obj"
    path.write_text("v 0 0 0\nv 2 0 0\nv 0 3 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n")
    report, (doc, buffers, _) = read_export(tmp_path, scene(kind="mesh", geometry={"path": path.name}))
    primitive = doc["meshes"][0]["primitives"][0]
    positions = _accessor(doc, buffers, primitive["attributes"]["POSITION"])
    normals = _accessor(doc, buffers, primitive["attributes"]["NORMAL"])
    assert report["triangle_count_static"] == 1
    assert np.allclose(positions, [[0, 0, 0], [2, 0, 0], [0, 0, -3]])
    assert np.allclose(normals, [0, 1, 0])
    assert np.allclose(_accessor(doc, buffers, primitive["attributes"]["TEXCOORD_0"]), [[0, 1], [1, 1], [0, 0]])


def test_serialized_preflight_leaves_existing_output_intact(tmp_path):
    output = tmp_path / "keep.glb"
    output.write_bytes(b"previous candidate")
    with pytest.raises(AssetError, match="preflight: unsupported mesh format .serialized"):
        export_glb(scene(kind="mesh", geometry={"path": "unknown.serialized"}), tmp_path, output)
    assert output.read_bytes() == b"previous candidate"


@pytest.mark.parametrize("kind,params,extent", [("sphere", {}, [.5, .5, .5]), ("disk", {}, [.5, 0, .5]), ("cylinder", {"radius": .25, "height": 2, "capped": False}, [.25, 1, .25])])
def test_primitive_export_defaults_open_caps_and_normalized_uv(tmp_path, kind, params, extent):
    report, (doc, buffers, _) = read_export(tmp_path, scene(kind=kind, params=params))
    primitive = doc["meshes"][0]["primitives"][0]
    vertices = _accessor(doc, buffers, primitive["attributes"]["POSITION"])
    uv = _accessor(doc, buffers, primitive["attributes"]["TEXCOORD_0"])
    assert np.allclose(vertices.max(axis=0), extent, atol=.00001)
    assert uv.min() >= 0 and uv.max() <= 1
    if kind == "cylinder":
        normals = _accessor(doc, buffers, primitive["attributes"]["NORMAL"])
        assert report["triangle_count_static"] == 512
        assert np.allclose(normals[:, 1], 0)


def test_export_honors_render_parts_false(tmp_path):
    from imaginery.assets import _write_ply
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]])
    _write_ply(tmp_path / "main.ply", vertices, [[0, 1, 2]])
    _write_ply(tmp_path / "part.ply", vertices + [10, 0, 0], [[0, 1, 2]])
    source = scene(kind="mesh", geometry={"path": "main.ply", "parts": [{"path": "part.ply"}], "render_parts": False})
    _, (doc, buffers, _) = read_export(tmp_path, source)
    primitive = doc["meshes"][0]["primitives"][0]
    assert _accessor(doc, buffers, primitive["attributes"]["POSITION"])[:, 0].min() == 0


def test_texture_factors_linear_values_scalar_fallbacks_and_clamp(tmp_path):
    Image.new("RGB", (2, 2), (128, 128, 128)).save(tmp_path / "color.png")
    Image.new("L", (2, 2), 128).save(tmp_path / "scalar.png")
    source = scene({"base_color": [.9, .9, .9], "roughness": .9, "opacity": .1,
                    "textures": {"base_color": "color.png", "roughness": "scalar.png", "metallic": "scalar.png", "opacity": "scalar.png"},
                    "texture_factors": {"base_color": [.1, .2, .3], "roughness": .2, "metallic": 4, "opacity": .4}})
    _, (doc, _, images) = read_export(tmp_path, source)
    pbr = doc["materials"][0]["pbrMetallicRoughness"]
    base = texture_pixels(doc, images, pbr["baseColorTexture"])[0, 0]
    orm = texture_pixels(doc, images, pbr["metallicRoughnessTexture"])[0, 0]
    assert np.allclose(_to_linear(base[:3]), _to_linear(np.array([128/255]*3)) * [.1, .2, .3], atol=.002)
    assert abs(base[3] - 128/255*.4) <= .5/255
    assert abs(orm[1] - 128/255*.2) <= .5/255
    assert orm[2] == 1
    assert pbr["baseColorFactor"] == [1, 1, 1, 1]


@pytest.mark.parametrize("channel,slot", [("base_color", "baseColorTexture"), ("emission", "emissiveTexture")])
def test_declared_linear_png_color_encodes_once(tmp_path, channel, slot):
    Image.new("RGB", (1, 1), (128, 128, 128)).save(tmp_path / "gray.png")
    decoded = []
    for color_space in ("linear", "sRGB"):
        source = scene({"textures": {channel: {"path": "gray.png", "color_space": color_space}}})
        _, (doc, _, images) = read_export(tmp_path, source)
        info = doc["materials"][0]["pbrMetallicRoughness"].get(slot) if channel == "base_color" else doc["materials"][0][slot]
        decoded.append(_to_linear(texture_pixels(doc, images, info)[0, 0, :3]))
    assert np.allclose(decoded[0], 128/255, atol=.004)
    assert np.allclose(decoded[1], _to_linear(np.array(128/255)), atol=.001)
    assert not np.allclose(decoded[0], decoded[1])


@pytest.mark.parametrize("first,second", [("roughness", "metallic"), ("base_color", "opacity")])
def test_channel_transform_mismatch_is_blocked_before_writing(tmp_path, first, second):
    Image.new("RGB", (2, 2), "white").save(tmp_path / "map.png")
    source = scene({"textures": {first: "map.png", second: {"path": "map.png", "uv_scale": [2, 3]}}})
    with pytest.raises(AssetError, match="independent UV transforms"):
        export_glb(source, tmp_path, tmp_path / "blocked.glb")
    assert not (tmp_path / "blocked.glb").exists()


def test_specular_import_records_exact_unmapped_properties(tmp_path):
    path = tmp_path / "specular.glb"
    fixture(path)
    rewrite_glb(path, lambda d: d["materials"][0]["extensions"].update(KHR_materials_specular={"specularFactor": 0, "specularColorFactor": [.2, .4, .6]}))
    record = import_model(path, tmp_path / "project")
    losses = {r["feature"]: r for r in record["metadata"]["render_limitations"]}
    assert losses["KHR_materials_specular.specularFactor"]["value"] == 0
    assert losses["KHR_materials_specular.specularColorFactor"]["value"] == [.2, .4, .6]
    assert all("not mapped" in losses[key]["status"] for key in losses if key.startswith("KHR_materials_specular"))


def test_material_coverage_bump_plus_normal_and_strict_target(tmp_path):
    Image.new("RGB", (1, 1), (128, 128, 255)).save(tmp_path / "normal.png")
    Image.new("L", (1, 1), 128).save(tmp_path / "bump.png")
    source = scene({"anisotropic": .6, "sheen": .2, "native": {"specular": .7, "spec_tint": .3, "sheen_tint": .4}, "textures": {"bump": "bump.png", "normal": "normal.png"}})
    report, _ = read_export(tmp_path, source)
    features = {item["feature"] for item in report["limitations"]}
    assert {"anisotropic", "sheen", "native.specular", "native.spec_tint", "native.sheen_tint", "textures.bump"} <= features
    with pytest.raises(AssetError, match="Material fidelity preflight"):
        export_glb(source, tmp_path, tmp_path / "strict.glb", require_material_fidelity=True)
    assert not (tmp_path / "strict.glb").exists()
    skin_report, _ = read_export(tmp_path, scene({"type": "skin"}))
    assert "implicit_skin_medium" in {item["feature"] for item in skin_report["limitations"]}


def test_animated_material_reassignment_uses_current_primitive_material(tmp_path):
    path = tmp_path / "animated.glb"
    fixture(path, animated=True)
    project = tmp_path / "project"
    record = import_model(path, project, asset_id="animated")
    record["materials"]["replacement"] = {"id": "replacement", "name": "Replacement red", "base_color": [1, 0, 0]}
    record["entities"][0]["material"] = "replacement"
    output = tmp_path / "reassigned.glb"
    report = export_glb(record, project, output)
    doc, _, _ = _read_gltf(output)
    material = doc["materials"][doc["meshes"][0]["primitives"][0]["material"]]
    assert material["name"] == "Replacement red"
    assert material["pbrMetallicRoughness"]["baseColorFactor"][:3] == [1, 0, 0]
    assert report["animations"] == report["skins"] == 1


def test_builder_registers_clips_and_preserves_two_placed_instances(tmp_path, monkeypatch):
    builder, _ = make_builder(tmp_path, monkeypatch)
    first = builder.import_asset("test", instance="first", position=[2, 0, 0])
    second = builder.import_asset("test", instance="second", position=[-2, 0, 0])
    assert len(builder.source["timeline"]["clips"]) == 2
    assert first["clip_binding"]["entity_ids"] == first["ids"]
    assert second["clip_binding"]["entity_ids"] == second["ids"]
    from imaginery.snapshot import prepare_snapshot
    posed = prepare_snapshot(builder.source, builder.project_dir, time=.5)
    assert all("evaluated_clip" in e["geometry"] for e in posed["entities"])
    output = tmp_path / "instances.glb"
    report = export_glb(builder.source, builder.project_dir, output)
    doc, _, _ = _read_gltf(output)
    assert report['skins']==2 and report['animations']==1
    assert len(report['composed_animation'])==2
    wrappers = {node["name"]: node for node in doc["nodes"] if node.get("extras", {}).get("imaginery_composed_instance")}
    assert wrappers["first"]["translation"][0] == 2
    assert wrappers["second"]["translation"][0] == -2


def test_skin_and_morph_are_preserved_without_clips(tmp_path):
    path = tmp_path / "rig-only.glb"
    fixture(path, animated=True)
    rewrite_glb(path, lambda d: d.pop("animations"))
    project = tmp_path / "project"
    record = import_model(path, project, asset_id="rig")
    output = tmp_path / "rig-output.glb"
    report = export_glb(record, project, output)
    doc, _, _ = _read_gltf(output)
    assert report["skins"] == 1 and report["animations"] == 0
    assert len(doc["meshes"][0]["primitives"][0]["targets"]) == 1
    assert "JOINTS_0" in doc["meshes"][0]["primitives"][0]["attributes"]
    assert report["preserved_deformation_assets"] == ["rig"]


def test_native_translation_and_scale_tracks_have_correct_endpoints(tmp_path):
    source = scene(kind="box", position=[0, 0, 0], rotation=[10, 20, 30])
    source["timeline"]["tracks"] = [{"target": "surface", "property": "position", "interpolation": "linear", "keyframes": [{"time": 0, "value": [0, 0, 0]}, {"time": 1, "value": [1, 2, 3]}]}, {"target": "surface", "property": "scale", "interpolation": "step", "keyframes": [{"time": 0, "value": [1, 1, 1]}, {"time": 1, "value": [2, 3, 4]}]}]
    from imaginery.store import evaluate_timeline
    compiled = evaluate_timeline(source, .5)
    report, (doc, buffers, _) = read_export(tmp_path, compiled, source_snapshot=source, export_mode="animated")
    assert report["native_animation_tracks"] == 2
    animation = doc["animations"][0]
    for channel in animation["channels"]:
        sampler = animation["samplers"][channel["sampler"]]
        assert np.allclose(_accessor(doc, buffers, sampler["input"]).ravel(), [0, 1])
        output = _accessor(doc, buffers, sampler["output"])
        if channel["target"]["path"] == "translation":
            assert np.allclose(output, [[0, 0, 0], [1, 3, -2]])
        else:
            assert np.allclose(output, [[1, 1, 1], [2, 4, 3]])
            assert sampler["interpolation"] == "STEP"
    assert doc["nodes"][0]["translation"] == [0, 0, 0]


def test_native_rotation_exports_animation_and_static_remains_explicit(tmp_path):
    source = scene(kind="box")
    source["timeline"]["tracks"] = [{"target": "surface", "property": "rotation", "keyframes": [{"time": 0, "value": [0, 0, 0]}, {"time": 1, "value": [90, 0, 0]}]}]
    output = tmp_path / "rotation.glb"
    report=export_glb(source, tmp_path, output)
    doc,buffers,_=_read_gltf(output)
    assert report['native_animation_tracks']==1
    channel=doc['animations'][0]['channels'][0]
    assert channel['target']['path']=='rotation'
    values=_accessor(doc,buffers,doc['animations'][0]['samplers'][0]['output'])
    assert np.allclose(np.linalg.norm(values,axis=1),1)
    source["timeline"]["time"] = .75
    report, (doc, _, _) = read_export(tmp_path, source, export_mode="static_snapshot")
    assert report["export_mode"] == "static_snapshot" and report["pose_time"] == .75
    assert not doc.get("animations")


def test_required_secondary_uv_is_not_hidden_by_valid_uv0(tmp_path):
    path = tmp_path / "secondary.glb"
    fixture(path)
    rewrite_glb(path, lambda d: d["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"].update(texCoord=1))
    record = import_model(path, tmp_path / "project")
    diagnostics = record["metadata"]["render_limitations"]
    assert any(d["feature"] == "TEXCOORD_1" and d["status"] == "mapping-required" and d["entity"] == record["entities"][0]["id"] for d in diagnostics)


def test_native_animated_parent_child_roundtrip_evaluates_world_geometry(tmp_path):
    from imaginery.assets import _entity_matrix
    from imaginery.meshes import primitive_mesh_arrays
    from imaginery.store import evaluate_timeline
    source = scene(kind="box", position=[.3, .5, .8], rotation=[10, 20, 30], parent="parent")
    parent = {"id": "parent", "kind": "box", "position": [2, 1, -.2], "rotation": [0, 0, 35], "scale": [1, 1, 1], "material": "default"}
    source["entities"].append(parent)
    source["timeline"]["tracks"] = [{"target": "surface", "property": "position", "keyframes": [{"time": 0, "value": [.3, .5, .8]}, {"time": 1, "value": [1, 2, 3]}]}, {"target": "parent", "property": "scale", "keyframes": [{"time": 0, "value": [1, 1, 1]}, {"time": 1, "value": [2, 3, 4]}]}]
    output = tmp_path / "native.glb"
    export_glb(source, tmp_path, output, export_mode="animated")
    project = tmp_path / "reopened"
    record = import_model(output, project, asset_id="native-roundtrip")
    posed = evaluate_imported_clip(record, project, 1, loop=False)
    exported_child = next(e for e in posed["entities"] if e["name"] == "Surface")
    actual, _, _, _ = _read_ply(project / exported_child["geometry"]["path"])
    evaluated = evaluate_timeline(source, 1)
    child, parent = evaluated["entities"]
    matrix = _entity_matrix(parent) @ _entity_matrix(child)
    vertices, _, _, _ = primitive_mesh_arrays("box")
    expected = vertices @ matrix[:3, :3].T + matrix[:3, 3]
    assert np.allclose(actual, expected, atol=.00001)


def test_imported_source_dependency_tamper_cannot_replace_retained_geometry(tmp_path):
    path = tmp_path / "animated.glb"
    fixture(path, animated=True)
    project = tmp_path / "project"
    record = import_model(path, project)
    bundle = project / record["metadata"]["source_path"]
    doc = json.loads(bundle.read_text())
    doc["nodes"][0]["name"] = "changed after import"
    bundle.write_text(json.dumps(doc))
    output = tmp_path / "changed.glb"
    with pytest.raises(AssetError, match="source dependency changed"):
        export_glb(record, project, output)
    assert not output.exists()


def test_filter_then_clamp_noncommutativity_is_not_called_faithful(tmp_path):
    # Native at the halfway UV: clamp(mean(0, 1)*2) == 1. A clamped
    # 8-bit export interpolates mean(clamp(0), clamp(2)) == .5 instead.
    Image.fromarray(np.array([[0, 255], [0, 255]], dtype=np.uint8)).save(tmp_path / "rough.png")
    source = scene({"textures": {"roughness": "rough.png"}, "texture_factors": {"roughness": 2}})
    report, _ = read_export(tmp_path, source)
    assert any(item["feature"] == "texture_factors.roughness.post_filter_clamp" for item in report["limitations"])
    with pytest.raises(AssetError, match="post_filter_clamp"):
        export_glb(source, tmp_path, tmp_path / "faithful.glb", require_material_fidelity=True)
    assert not (tmp_path / "faithful.glb").exists()


def test_obj_cache_rebuilds_deleted_mesh(tmp_path):
    path = tmp_path / "cached.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    project = tmp_path / "project"
    record = import_model(path, project)
    mesh = project / record["entities"][0]["geometry"]["path"]
    expected = mesh.read_bytes()
    mesh.unlink()
    import_model(path, project)
    assert mesh.read_bytes() == expected


def test_changed_active_parts_cannot_bypass_deformation_preservation(tmp_path):
    from imaginery.assets import _write_ply
    path = tmp_path / "animated.glb"
    fixture(path, animated=True)
    project = tmp_path / "project"
    record = import_model(path, project)
    _write_ply(project / "replacement.ply", [[4, 0, 0], [5, 0, 0], [4, 1, 0]], [[0, 1, 2]])
    record["entities"][0]["geometry"].update(render_parts=True, parts=[{"path": "replacement.ply"}])
    with pytest.raises(AssetError, match="edited or incomplete instance"):
        export_glb(record, project, tmp_path / "wrong.glb")
    assert not (tmp_path / "wrong.glb").exists()


@pytest.mark.parametrize('flag', [None, False])
def test_primary_geometry_material_does_not_override_entity_assignment(tmp_path, flag):
    geometry = {'material': 'unused'}
    if flag is not None:
        geometry.update(render_parts=flag, parts=[{'path': 'inactive.ply', 'material': 'unused'}])
    source = scene({'base_color': [0, 0, 1]}, geometry=geometry)
    source['materials']['unused'] = {'id': 'unused', 'base_color': [1, 0, 0]}
    _, (doc, _, _) = read_export(tmp_path, source)
    primitive = doc['meshes'][0]['primitives'][0]
    material = doc['materials'][primitive['material']]
    assert material['extras']['imaginery_material_id'] == 'default'
    assert material['pbrMetallicRoughness']['baseColorFactor'][:3] == [0, 0, 1]

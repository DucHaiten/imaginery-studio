"""Actual producer and counterexample witnesses for v0.5 geometry routes."""
import copy
import json

import numpy as np
import pytest
import trimesh

from imaginery.geometry_v050 import (simplify_mesh, project_uv, uv_metrics,
    repair_mesh, surface_intersections, contact_measurement, solve_clearance,
    displace_field, refine_terrain_params, dispatch_geometry)
from imaginery.geometry import compile_entity, read_mesh_arrays
from imaginery.meshes import topology_report
from imaginery.snapshot import prepare_snapshot
from imaginery.store import empty_project, ProjectStore, RevisionConflict


def entity(eid, kind='box', params=None, position=None):
    return {'id': eid, 'kind': kind, 'params': params or {}, 'position': position or [0, 0, 0],
            'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True, 'material': 'default'}


def source(*entities):
    scene = empty_project('v0.5 geometry'); scene['entities'] = list(entities); return scene


def test_qem_runs_reduces_and_keeps_manifold_with_real_constraints():
    sphere = trimesh.creation.icosphere(subdivisions=2)
    reduced = simplify_mesh(sphere.vertices, sphere.faces, target_triangles=100)
    assert len(reduced['faces']) == 100
    assert reduced['report']['work']['collapsed'] > 0
    assert topology_report(reduced['vertices'], reduced['faces'])['closed']
    plane = simplify_mesh([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], [[0, 1, 2], [0, 2, 3]], target_triangles=1)
    assert plane['report']['status'] == 'constrained' and len(plane['faces']) == 2


def test_uv_generation_and_uv_aware_qem_preserve_orientation():
    sphere = trimesh.creation.icosphere(subdivisions=2)
    charts = project_uv(sphere.vertices, sphere.faces)
    assert charts['report']['charts'] == 6
    assert charts['report']['uv']['degenerate_triangles'] == 0
    reduced = simplify_mesh(charts['vertices'], charts['faces'], uv=charts['uv'], target_triangles=180)
    metric = uv_metrics(reduced['vertices'], reduced['faces'], reduced['uv'])
    assert len(reduced['faces']) < len(charts['faces'])
    assert metric['mirrored_triangles'] == 0 and metric['degenerate_triangles'] == 0


def test_explicit_hole_cap_duplicate_and_winding_repair():
    box = trimesh.creation.box()
    faces = np.concatenate((box.faces[:-2], box.faces[:1], [[0, 0, 1]]))
    faces[0] = faces[0, ::-1]
    repaired = repair_mesh(box.vertices, faces, fill_holes=True)
    assert repaired['report']['removed_degenerate'] == 1
    assert repaired['report']['removed_duplicates'] == 1
    assert repaired['report']['cap_triangles'] == 2
    assert repaired['report']['topology']['closed']
    opened = repair_mesh(box.vertices, box.faces[:-2], fill_holes=False)
    assert not opened['report']['topology']['closed']
    charted = project_uv(box.vertices, box.faces)
    cap = repair_mesh(charted['vertices'], charted['faces'][:-2], uv=charted['uv'], fill_holes=True)
    assert cap['report']['topology']['closed'] and len(cap['report']['cap_uv_charts']) == 1
    assert uv_metrics(cap['vertices'], cap['faces'], cap['uv'])['degenerate_triangles'] == 0


def test_triangle_intersection_detects_crossing_and_coplanar_overlap():
    triangles = np.array([[[-1, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, .2, -1], [0, .2, 1], [0, -.2, 0]]])
    assert surface_intersections(triangles.reshape(-1, 3), [[0, 1, 2], [3, 4, 5]])['intersections'] == 1
    triangles[1] = triangles[0] + [.1, .1, 0]
    assert surface_intersections(triangles.reshape(-1, 3), [[0, 1, 2], [3, 4, 5]])['intersections'] == 1
    box = trimesh.creation.box()
    assert surface_intersections(box.vertices, box.faces)['status'] == 'pass'
    assert surface_intersections(box.vertices, box.faces, max_pairs=1)['status'] == 'unknown'


def test_contact_clearance_solve_and_containment_are_actual_geometry():
    box = trimesh.creation.box()
    separated = contact_measurement(box.vertices, box.faces, box.vertices + [1.002, 0, 0], box.faces)
    assert separated['minimum_gap_m'] == pytest.approx(.002, abs=.000001)
    nested = contact_measurement(box.vertices * .5, box.faces, box.vertices, box.faces)
    assert not nested['surfaces_intersect'] and nested['a_component_inside_b'] and nested['solid_overlap']
    solved = solve_clearance(box.vertices, box.faces, box.vertices + [.75, 0, 0], box.faces,
                             direction=[-1, 0, 0], gap_m=.001, max_translation_m=1)
    assert solved['status'] == 'solved' and solved['after']['minimum_gap_m'] >= .001
    assert solved['translation'][0] == pytest.approx(-.251, abs=.000001)
    limited = solve_clearance(box.vertices, box.faces, box.vertices + [.75, 0, 0], box.faces,
                              direction=[-1, 0, 0], gap_m=.001, max_translation_m=.1)
    assert limited['status'] == 'constrained' and limited['translation'] == [0, 0, 0]


def test_terrain_refines_highest_octave_and_reports_unreachable_grid():
    params, report = refine_terrain_params({'size': [1, 1], 'resolution': 4, 'microdetail': {'amplitude': .01, 'wavelength': .1, 'octaves': 3}})
    assert params['resolution'] == [80, 80] and report['status'] == 'resolved'
    _, bounded = refine_terrain_params({'size': [100, 100], 'microdetail': {'amplitude': .01, 'wavelength': .01}})
    assert bounded['status'] == 'budget' and bounded['selected_grid'] == [512, 512]


def test_native_compiler_runs_qem_and_keeps_all_representations_current(tmp_path):
    rock = entity('rock', 'rock', {'size': [1, 1, 1], 'resolution': .15, 'simplify': {'targetTriangles': 400}})
    compiled = compile_entity(rock, tmp_path)
    report = compiled['features']['geometry_operations'][0]
    assert report['work']['collapsed'] > 0 and compiled['triangle_count'] <= 400
    arrays = read_mesh_arrays(compiled, tmp_path)
    assert len(arrays['indices']) == compiled['triangle_count']
    native = trimesh.load(tmp_path / compiled['path'], force='mesh', process=False)
    external = trimesh.load(tmp_path / compiled['glb_path'], force='mesh', process=False)
    assert len(native.faces) == len(external.faces) == compiled['triangle_count']
    assert compile_entity(rock, tmp_path)['cache_key'] == compiled['cache_key']


def test_normal_route_executes_operations_and_reuses_only_valid_outputs(tmp_path):
    scene = source(entity('box', params={'geometry_operations': [{'op': 'uv_atlas'}]}))
    first = prepare_snapshot(scene, tmp_path)
    assert first['geometry_operation_results'][0]['cache_hit'] is False
    second = prepare_snapshot(scene, tmp_path)
    assert second['geometry_operation_results'][0]['cache_hit'] is True
    output = tmp_path / second['entities'][0]['geometry']['path']; output.write_bytes(b'corrupted')
    rebuilt = prepare_snapshot(scene, tmp_path)
    assert rebuilt['geometry_operation_results'][0]['cache_hit'] is False
    assert trimesh.load(tmp_path / rebuilt['entities'][0]['geometry']['path'], force='mesh').faces.shape[0] == 12


def test_normal_route_refines_required_sampling_and_measures_intersections(tmp_path):
    terrain = entity('ground', 'terrain', {'size': [1, 1], 'resolution': 4, 'microdetail': {'amplitude': .01, 'wavelength': .1, 'octaves': 1}})
    scene = source(terrain); scene['geometry_requirements'] = {'entities': {'ground': {'sampling_sufficient': True, 'self_intersection': False}}}
    compiled = prepare_snapshot(scene, tmp_path)
    assert compiled['geometry_requirements_status'] == 'pass'
    assert compiled['entities'][0]['geometry']['features']['grid'] == [20, 20]
    assert scene['entities'][0]['params']['resolution'] == 4


def test_material_field_binding_changes_geometry_and_avoids_double_normal(tmp_path):
    from PIL import Image
    from imaginery.fields import validate_baked_field_material
    mesh = trimesh.creation.icosphere(subdivisions=1)
    scene = source(entity('mesh', 'mesh', {'source_mesh': {'vertices': mesh.vertices.tolist(), 'faces': mesh.faces.tolist()},
        'geometry_operations': [{'op': 'uv_atlas'}, {'op': 'field_displace', 'material_id': 'default'}]}))
    scene['materials']['default'].update(fields={'peel': {'amount': .4, 'scale_m': .3, 'thickness_m': .005}}, field_resolution=32)
    first = prepare_snapshot(scene, tmp_path); geometry = first['entities'][0]['geometry']
    material = first['materials'][first['entities'][0]['material']]
    manifest = validate_baked_field_material(material, tmp_path)
    assert manifest['geometry_displaced'] and manifest['normal']['excluded_geometry_fields'] == ['peel']
    texture = material['textures']['normal']; path = texture['path'] if isinstance(texture, dict) else texture
    assert np.all(np.asarray(Image.open(tmp_path / path)) == [128, 128, 255])
    scene['seed'] += 1
    second = prepare_snapshot(scene, tmp_path)
    assert geometry['operation_identity'] != second['entities'][0]['geometry']['operation_identity']
    assert first['entities'][0]['material'] != second['entities'][0]['material']


def test_service_geometry_transaction_has_undo_and_rejects_stale_revision(tmp_path):
    from types import SimpleNamespace
    store = ProjectStore(tmp_path, source(entity('box'))); store.save()
    service = SimpleNamespace(store=store)
    revision = store.source['revision']
    result = dispatch_geometry(service, 'geometry.uv', {'entity_id': 'box', 'expected_revision': revision})
    assert result['revision'] == revision + 1
    assert store.source['entities'][0]['params']['geometry_operations'] == [{'op': 'uv_atlas'}]
    with pytest.raises(RevisionConflict):
        dispatch_geometry(service, 'geometry.repair', {'entity_id': 'box', 'expected_revision': revision})
    store.undo()
    assert not store.source['entities'][0]['params'].get('geometry_operations')

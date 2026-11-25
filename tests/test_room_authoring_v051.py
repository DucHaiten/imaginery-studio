"""Real room recipe geometry, retained edit correspondence and shared variants.

These checks establish source/geometry contracts. They do not substitute for the
native image review and product quality gates driven through StudioService.
"""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read, apply_mesh_edits
from imaginery.meshes import topology_report
from imaginery.physics import entity_meshes, scene_transforms
from imaginery.provenance import freeze_source, verify_retained
from imaginery.room_authoring import build_plan, execute_chunk
from imaginery.store import digest, empty_project, validate_source


def entity(source, identity):
    return next(e for e in source['entities'] if e['id'] == identity)


def arrays(source, root, identity):
    return _read(entity(source, identity)['geometry'], root)


@pytest.fixture
def blockout(tmp_path):
    source = empty_project('Shared room recipe')
    source['entities'].append({'id': 'unrelated', 'kind': 'box', 'name': 'Existing asset', 'visible': True,
                               'position': [12, 0, .5], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
                               'parent': None, 'material': 'default', 'params': {'size': [1, 1, 1]}, 'geometry': {}, 'tags': []})
    plan = build_plan({'recipe': 'room'}, source)
    result = execute_chunk(plan['chunks'][0], source, tmp_path)
    return source, plan, result['source']


def test_plan_is_deterministic_has_complete_ownership_and_does_not_change_source():
    source = empty_project('Planning only'); before = copy.deepcopy(source)
    first = build_plan({}, source)
    second = build_plan({'recipe': 'room'}, source)
    assert first == second and source == before
    assert [chunk['id'] for chunk in first['chunks']] == ['room:blockout', 'room:structure', 'room:detail']
    assert len(first['owned_entity_ids']) == len(set(first['owned_entity_ids'])) == 37
    assert set().union(*(set(c['writes']) for c in first['chunks'])) == set(first['owned_entity_ids'])
    assert first['owned_light_ids'] == ['room-lamp-light']
    rule = first['initial_relations'][0]
    assert rule['kind'] == 'swept_clearance' and rule['min_m'] == .01
    assert rule['a']['entity_id'] == 'room-door-leaf' and rule['motion']['to_degrees'] == 95
    assert first['initial_relations'][1] == {'id': 'room-curtain-window-sill', 'kind': 'clearance',
                                            'a': {'entity_id': 'room-curtain'},
                                            'b': {'entity_id': 'room-window-sill'}, 'min_m': .01}
    assert len(first['chunks'][0]['writes']) == 12
    assert 'room-window-sill' in first['chunks'][0]['writes']
    assert 'room-window-sill' in first['chunks'][1]['writes']
    # Subdivision is a later authoring stage, not an input to earlier support
    # construction, so it cannot create an automatic structure/detail cycle.
    assert '/entities/room-curtain' not in first['chunks'][1]['reads']
    assert '/entities/room-door-leaf' in first['chunks'][1]['reads']


@pytest.mark.parametrize('args', [
    {'prefix': '../bad'}, {'room': {'width_m': float('nan')}}, {'door': {'width_m': 9}},
    {'table': {'size_m': [1, 1, -.5]}}, {'chair': {'leg_width_m': 1}},
    {'curtain': {'thickness_m': .5}}, {'lamp': {'height_m': .1}}, {'unsupported': True},
])
def test_invalid_room_dimensions_fail_before_any_assets_exist(tmp_path, args):
    with pytest.raises(ValueError):
        build_plan(args, empty_project())
    assert not list(tmp_path.iterdir())


def _ray_hits(triangles, origin, direction):
    """Independent triangle intersection query, with no renderer snapshot mock."""
    triangles = np.asarray(triangles, dtype=float)
    edge1 = triangles[:, 1] - triangles[:, 0]; edge2 = triangles[:, 2] - triangles[:, 0]
    h = np.cross(np.broadcast_to(direction, edge2.shape), edge2)
    determinant = np.einsum('ij,ij->i', edge1, h)
    usable = np.abs(determinant) > .00000001
    inverse = np.zeros(len(determinant)); inverse[usable] = 1 / determinant[usable]
    s = np.asarray(origin) - triangles[:, 0]
    u = inverse * np.einsum('ij,ij->i', s, h)
    q = np.cross(s, edge1)
    v = inverse * np.einsum('ij,j->i', q, np.asarray(direction))
    t = inverse * np.einsum('ij,ij->i', edge2, q)
    return np.flatnonzero(usable & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0))


def test_blockout_is_editable_geometry_with_a_real_aperture_and_hinge(tmp_path, blockout):
    original, plan, source = blockout
    wall = entity(source, 'room-wall-front')
    assert wall['kind'] == 'wall' and wall['geometry']['parts']
    meshes, unsupported = entity_meshes(wall, tmp_path)
    assert unsupported is None
    triangles = np.vstack([m['vertices'][m['faces']] for m in meshes])
    assert not len(_ray_hits(triangles, [-1.1, -1, 1.0], [0, 1, 0]))
    assert len(_ray_hits(triangles, [.7, -1, 1.0], [0, 1, 0])) > 0
    leaf = entity(source, 'room-door-leaf'); mesh = arrays(source, tmp_path, leaf['id'])
    assert leaf['geometry']['id'] == 'door_leaf'
    assert mesh['vertices'][:, 0].min() == 0
    assert mesh['vertices'][:, 0].max() == pytest.approx(.926)
    assert leaf['params']['room_authoring']['hinge']['pivot_local'] == [0, 0, 0]
    closed = scene_transforms(source)[0][leaf['id']]
    rotated = copy.deepcopy(source); entity(rotated, leaf['id'])['rotation'][2] = 90
    opened = scene_transforms(rotated)[0][leaf['id']]
    assert np.array_equal(closed[:3, 3], opened[:3, 3])
    tip = np.array([.926, 0, 1, 1])
    assert (opened @ tip)[1] > (closed @ tip)[1] + .9
    for identity in ('room-table-top', 'room-chair-seat', 'room-door-leaf', 'room-curtain'):
        obj = entity(source, identity)
        assert obj['kind'] == 'mesh' and obj['geometry']['path'].endswith('.ply')
        assert (tmp_path / obj['params']['room_authoring']['baseline']['path']).is_file()
    assert entity(source, 'unrelated') == entity(original, 'unrelated')
    assert source['camera'] == original['camera']
    assert validate_source(source)


def test_edit_then_continue_preserves_exact_table_bytes_and_consumes_live_bounds(tmp_path, blockout):
    original, plan, source = blockout
    before = arrays(source, tmp_path, 'room-table-top')
    top_corner = before['vertices'].max(axis=0)
    chosen = np.flatnonzero(np.all(before['vertices'] == top_corner, axis=1)).tolist()
    assert len(chosen) == 3
    edited = apply_mesh_edits(source, tmp_path, [{'entity_id': 'room-table-top', 'part_id': 'table_top',
                                               'vertex_indices': chosen, 'displacement_m': [.025, 0, .008]}])['source']
    table = entity(edited, 'room-table-top')
    table['position'] = [.8, .6, 0]; table['rotation'] = [0, 0, 12]
    edited['materials']['room-material-wood']['roughness'] = .31
    retained = copy.deepcopy(table); edited_before = copy.deepcopy(edited)
    payload = (tmp_path / table['geometry']['path']).read_bytes()
    structure = execute_chunk(plan['chunks'][1], edited, tmp_path)
    assert edited == edited_before
    completed = execute_chunk(plan['chunks'][2], structure['source'], tmp_path)
    result = completed['source']
    assert entity(result, 'room-table-top') == retained
    assert (tmp_path / retained['geometry']['path']).read_bytes() == payload
    assert 'room-table-top' in completed['measurements']['preserved_edit_ids']
    assert entity(result, 'room-table-leg-1')['position'][0] == pytest.approx(float(top_corner[0]) + .025 - .065)
    # The lamp support follows the actual raised top, while the table itself
    # and every unrelated source region remain authoritative.
    assert entity(result, 'room-lamp-base')['position'][2] == pytest.approx(float(top_corner[2]) + .008 + .02)
    assert result['materials']['room-material-wood']['roughness'] == .31
    assert entity(result, 'unrelated') == entity(original, 'unrelated')
    after = arrays(result, tmp_path, 'room-table-top')
    assert np.array_equal(before['faces'], after['faces']) and np.array_equal(before['uv'], after['uv'])
    unselected = np.setdiff1d(np.arange(len(before['vertices'])), chosen)
    assert np.array_equal(before['vertices'][unselected], after['vertices'][unselected])
    assert topology_report(after['vertices'], after['faces'])['closed']


def test_public_structure_rebuild_preserves_manual_part_material_and_normals(tmp_path, monkeypatch):
    from pygltflib import GLTF2
    from imaginery.meshes import active_geometry_parts, effective_material_id
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore

    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    project = tmp_path / 'project'
    service = StudioService(ProjectStore.create(project))
    leg_id = 'room-table-leg-0'
    table_id = 'room-table-top'

    def request(state, action):
        return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
                'expected_checkpoint': state['checkpoint_id'], 'action_id': action}

    def reviewed_advance(state, stage):
        observed = service.call('authoring.observe', {**request(state, 'observe-' + stage),
            'settings': {'width': 64, 'height': 64, 'spp': 1, 'backend': 'mitsuba', 'device': 'cpu'}})
        assert Path(observed['image_path']).is_file()
        reviewed = service.call('authoring.review', {**request(observed, 'review-' + stage),
            'observation_ids': [observed['observation']['id']], 'reviewer': 'automated regression fixture',
            'notes': 'Current native observation used to exercise the procedural commit path.', 'decision': 'advance'})
        result = service.call('authoring.advance', request(reviewed, 'advance-' + stage))
        assert result['status'] != 'stage_failed', result.get('stage_error')
        assert result['base_revision'] == state['base_revision'] + 1
        return result

    try:
        state = service.call('authoring.create', {'producer': 'procedural', 'producer_args': {'recipe': 'room'},
            'base_revision': service.store.source['revision'], 'action_id': 'create-room'})
        state = service.call('authoring.advance', request(state, 'blockout'))
        state = reviewed_advance(state, 'structure')
        source = service.store.snapshot()
        leg = copy.deepcopy(entity(source, leg_id)['geometry'])
        leg.update(material='default', face_normals=True)
        tabletop_vertices = arrays(source, project, table_id)['vertices']
        edited = service.call('authoring.edit', {**request(state, 'author-leg-and-raise-tabletop'),
            'patches': [{'target': 'entity:' + leg_id, 'patch': {'geometry': {'parts': [leg], 'render_parts': True}}}],
            'geometry_edits': [{'entity_id': table_id, 'part_id': 'table_top',
                                'vertex_indices': list(range(len(tabletop_vertices))), 'displacement_m': [0, 0, .04]}]})
        assert edited['next_stage'] == 'room:structure'
        before = service.store.snapshot()
        regenerated = reviewed_advance(edited, 'regenerate-structure')
        after = ProjectStore.open(project).snapshot()
        assert after['revision'] == regenerated['base_revision']
        assert entity(after, table_id) == entity(before, table_id)
        assert entity(after, 'room-chair-leg-0') == entity(before, 'room-chair-leg-0')
        assert after['materials'] == before['materials']
        regenerated_leg = entity(after, leg_id)
        new_part, = active_geometry_parts(regenerated_leg)
        assert new_part['id'] == leg['id']
        assert effective_material_id(regenerated_leg, new_part) == 'default'
        assert new_part['face_normals'] is True
        assert new_part['artifact_sha256'] != leg['artifact_sha256']
        old_mesh, new_mesh = _read(leg, project), _read(new_part, project)
        assert np.ptp(new_mesh['vertices'][:, 2]) - np.ptp(old_mesh['vertices'][:, 2]) == pytest.approx(.04)
        np.testing.assert_array_equal(old_mesh['faces'], new_mesh['faces'])
        np.testing.assert_array_equal(old_mesh['uv'], new_mesh['uv'])

        exported = service.call('export.glb', {'path': str(tmp_path / 'regenerated.glb'),
            'export_mode': 'static_snapshot', 'require_material_fidelity': True})
        gltf = GLTF2().load(exported['path'])
        primitive, = [p for mesh in gltf.meshes for p in mesh.primitives
                      if (p.extras or {}).get('source_entity_id') == leg_id]
        assert primitive.extras['source_part_id'] == leg['id']
        material = gltf.materials[primitive.material]
        assert material.extras['imaginery_material_id'] == 'default'
        assert material.pbrMetallicRoughness.roughnessFactor == pytest.approx(.65)
        assert gltf.accessors[primitive.attributes.NORMAL].count == len(new_mesh['faces']) * 3
    finally:
        service.manager.close()


def test_curtain_has_thickness_support_and_preserves_every_edited_coarse_sample(tmp_path, blockout):
    _, plan, source = blockout
    initial = arrays(source, tmp_path, 'room-curtain')
    n = len(initial['vertices']) // 2
    assert topology_report(initial['vertices'], initial['faces'])['closed']
    assert np.allclose(initial['vertices'][:n, 1] - initial['vertices'][n:, 1], .003, atol=.0000001)
    assert np.ptp(initial['vertices'][:n, 1]) > .08
    support = entity(source, 'room-curtain')['params']['room_authoring']['support']
    assert support['entity_id'] == 'room-curtain-rod'
    assert np.all(initial['vertices'][support['top_front_vertex_indices'], 2] == 0)
    rod = entity(source, support['entity_id'])
    assert rod['parent'] == 'room-curtain' and rod['position'][2] == pytest.approx(.02)
    center = 8 * 13 + 6
    edited = apply_mesh_edits(source, tmp_path, [{'entity_id': 'room-curtain', 'vertex_indices': [center, n + center],
                                                'displacement_m': [.012, .006, 0]}])['source']
    current = arrays(edited, tmp_path, 'room-curtain')
    structured = execute_chunk(plan['chunks'][1], edited, tmp_path)['source']
    completed = execute_chunk(plan['chunks'][2], structured, tmp_path)
    after = arrays(completed['source'], tmp_path, 'room-curtain')
    meta = entity(completed['source'], 'room-curtain')['params']['room_authoring']
    correspondence = meta['refinement']['coarse_to_fine']
    assert meta['grid'] == [48, 64] and len(after['vertices']) > len(current['vertices']) * 10
    assert np.array_equal(after['vertices'][correspondence], current['vertices'])
    assert topology_report(after['vertices'], after['faces'])['closed']
    measurement = completed['measurements']['curtain_refinement']
    assert measurement['preserved_samples_max_error_m'] == 0
    assert measurement['edited_coarse_indices'] == [center, n + center]


def test_retained_checkpoint_contains_real_ply_and_npz_assets(tmp_path, blockout):
    _, plan, source = blockout
    source = execute_chunk(plan['chunks'][1], source, tmp_path)['source']
    source = execute_chunk(plan['chunks'][2], source, tmp_path)['source']
    frozen = freeze_source(source, tmp_path, tmp_path / 'retained-room')
    assert verify_retained(frozen['manifest_path']) == frozen['basis']
    manifest = json.loads((tmp_path / 'retained-room' / 'closure.json').read_text())
    assert any(item['path'].endswith('.npz') for item in manifest['files'])
    assert any(item['path'].endswith('.ply') for item in manifest['files'])
    for original, retained in zip(source['entities'], frozen['source']['entities']):
        if original['kind'] == 'mesh':
            spec = retained['params']['room_authoring']['baseline']
            assert hashlib.sha256(Path(spec['path']).read_bytes()).hexdigest() == spec['sha256']
            assert spec['path'] != original['params']['room_authoring']['baseline']['path']


def test_shared_desk_variant_changes_dimensions_pose_and_keeps_other_instance(tmp_path):
    source = empty_project('Two layout instances')
    room_plan = build_plan({}, source)
    source = execute_chunk(room_plan['chunks'][0], source, tmp_path)['source']
    existing = copy.deepcopy(source)
    args = {'variant': 'desk', 'prefix': 'second', 'room': {'position_m': [7, 0, 0], 'rotation_deg': [0, 0, 20]},
            'table': {'size_m': [1.25, .62, .73], 'position_m': [.25, .7, 0], 'rotation_deg': [0, 0, -10]}}
    plan = build_plan(args, source)
    for chunk in plan['chunks']:
        source = execute_chunk(chunk, source, tmp_path)['source']
    for obj in existing['entities']:
        assert entity(source, obj['id']) == obj
    desk = arrays(source, tmp_path, 'second-table-top')
    assert np.allclose(np.ptp(desk['vertices'], axis=0), [1.25, .62, .045])
    assert entity(source, 'second-table-top')['position'] == [.25, .7, 0]
    transforms, _ = scene_transforms(source)
    assert transforms['second-table-top'][0, 3] > 6
    assert len(source['lights']) == 2
    with pytest.raises(ValueError, match='already exist'):
        build_plan(args, source)


def test_repeated_chunks_are_idempotent_and_keep_a_later_detail_edit(tmp_path, blockout):
    _, plan, source = blockout
    for chunk in plan['chunks'][1:]:
        source = execute_chunk(chunk, source, tmp_path)['source']
    baseline = digest(source)
    for chunk in plan['chunks']:
        source = execute_chunk(chunk, source, tmp_path)['source']
    assert digest(source) == baseline
    changed = copy.deepcopy(source)
    entity(changed, 'room-table-leg-0')['position'][0] += .012
    before = entity(changed, 'room-table-leg-0')['position'][:]
    repeated = execute_chunk(plan['chunks'][1], changed, tmp_path)['source']
    assert entity(repeated, 'room-table-leg-0')['position'] == before
    high = arrays(repeated, tmp_path, 'room-curtain')
    middle = 32 * 49 + 24; side_count = len(high['vertices']) // 2
    handcrafted = apply_mesh_edits(repeated, tmp_path, [{'entity_id': 'room-curtain',
                                   'vertex_indices': [middle, side_count + middle],
                                   'displacement_m': [0, .001, 0]}])['source']
    retained = copy.deepcopy(entity(handcrafted, 'room-curtain'))
    final = execute_chunk(plan['chunks'][2], handcrafted, tmp_path)['source']
    assert entity(final, 'room-curtain') == retained


def test_hollow_shade_native_and_delivered_normals_follow_its_faces(tmp_path, blockout):
    from imaginery import renderer
    from imaginery.assets import export_glb
    import consume_asset_exports_v051 as consumer

    _, plan, source = blockout
    source = execute_chunk(plan['chunks'][1], source, tmp_path)['source']
    shade = entity(source, 'room-lamp-shade')
    mesh = arrays(source, tmp_path, shade['id'])
    payload = (tmp_path / shade['geometry']['path']).read_bytes()
    triangles = mesh['vertices'][mesh['faces']].astype(float)
    expected = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    expected /= np.linalg.norm(expected, axis=1)[:, None]

    isolated = copy.deepcopy(source)
    isolated['entities'] = [copy.deepcopy(shade)]
    isolated['entities'][0].update(parent=None, position=[0, 0, 0], rotation=[0, 0, 0], scale=[1, 1, 1])
    scene, _, _ = renderer._build(isolated, tmp_path, {'width': 32, 'height': 32, 'spp': 1, 'threads': 2})
    mi, _ = renderer._runtime()
    origins = triangles.mean(axis=1) + expected * .0001
    hits = scene.ray_intersect(mi.Ray3f(mi.Point3f(origins.T), mi.Vector3f(-expected.T)))
    assert np.asarray(hits.is_valid()).all()
    np.testing.assert_array_equal(np.asarray(hits.prim_index), np.arange(len(mesh['faces'])))
    np.testing.assert_allclose(np.asarray(hits.sh_frame.n).T, expected, rtol=0, atol=.000001)
    np.testing.assert_allclose(np.asarray(hits.n).T, expected, rtol=0, atol=.000001)

    output = tmp_path / 'room-shade.glb'
    export_glb(isolated, tmp_path, output, export_mode='source', source_snapshot=isolated)
    report = consumer.compare_glb(isolated, tmp_path, output)
    assert report['passed'], report
    assert report['parts'][0]['checks']['raw_world_normals']
    assert report['parts'][0]['checks']['independent_trimesh_instance']
    assert (tmp_path / shade['geometry']['path']).read_bytes() == payload
    repeated = execute_chunk(plan['chunks'][1], source, tmp_path)['source']
    assert entity(repeated, 'room-lamp-shade') == shade
    assert entity(repeated, 'room-curtain') == entity(source, 'room-curtain')
    # A retained authored policy remains authoritative on recipe replay.
    entity(repeated, 'room-lamp-shade')['geometry']['face_normals'] = False
    retained = copy.deepcopy(entity(repeated, 'room-lamp-shade'))
    continued = execute_chunk(plan['chunks'][1], repeated, tmp_path)['source']
    assert entity(continued, 'room-lamp-shade') == retained


def test_baseline_tampering_is_rejected_without_mutating_the_current_source(tmp_path, blockout):
    _, plan, source = blockout
    source = execute_chunk(plan['chunks'][1], source, tmp_path)['source']
    before = copy.deepcopy(source)
    spec = entity(source, 'room-curtain')['params']['room_authoring']['baseline']
    path = tmp_path / spec['path']; path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='baseline identity'):
        execute_chunk(plan['chunks'][2], source, tmp_path)
    assert source == before


def test_default_room_and_alternative_desk_pass_both_relations_at_every_geometry_stage(tmp_path):
    from imaginery.authoring_relations import evaluate_relations
    for variant in ('room', 'desk'):
        source = empty_project(variant)
        plan = build_plan({'variant': variant}, source)
        for chunk in plan['chunks']:
            source = execute_chunk(chunk, source, tmp_path / variant)['source']
            report = evaluate_relations(source, tmp_path / variant, plan['initial_relations'])
            assert report['status'] == 'pass', report
            assert len(report['checks']) == 2
            assert all(row['relation']['min_m'] == .01 for row in report['checks'])
            curtain = next(row for row in report['checks'] if row['id'] == 'room-curtain-window-sill')
            assert not curtain['measurement']['surfaces_intersect']
            assert not curtain['measurement']['solid_overlap']
            assert curtain['measurement']['gap_interval_m'][0] >= .01


def test_old_160_mm_curtain_offset_is_rejected_before_public_blockout_publication(tmp_path, monkeypatch):
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        before = service.store.snapshot()
        state = service.call('authoring.create', {
            'producer': 'procedural', 'producer_args': {'recipe': 'room', 'curtain': {'position_m': [.55, 2.05, 2.68]}},
            'base_revision': before['revision'], 'action_id': 'old-curtain-offset-create'})
        checkpoint = state['checkpoint_id']
        result = service.call('authoring.advance', {'session_id': state['session_id'], 'base_revision': state['base_revision'],
                              'expected_checkpoint': checkpoint, 'action_id': 'old-curtain-offset-build'})
        assert result['status'] == 'stage_failed'
        assert result['stage_error']['type'] == 'AuthoringRelationViolation'
        assert 'room-curtain-window-sill' in result['stage_error']['message']
        assert result['checkpoint_id'] == checkpoint
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


@pytest.mark.parametrize('variant', ['room', 'desk'])
def test_rod_brackets_contact_the_actual_wall_and_rod_under_changed_parent_poses(tmp_path, variant):
    from imaginery.physics import CollisionWorld
    source = empty_project('Measured curtain mounting')
    plan = build_plan({'variant': variant, 'room': {'position_m': [4, -3, .2], 'rotation_deg': [0, 0, 31]},
                       'curtain': {'position_m': [.55, 1.75, 2.68], 'rotation_deg': [0, 0, 9]}}, source)
    for chunk in plan['chunks'][:2]:
        source = execute_chunk(chunk, source, tmp_path)['source']
    world = CollisionWorld(source, tmp_path)
    assert world.coverage['complete']
    transforms, _ = scene_transforms(source)
    wall = entity(source, 'room-wall-back'); world_to_wall = np.linalg.inv(transforms[wall['id']])
    inner_face_y = -wall['params']['thickness'] / 2
    for side in ('left', 'right'):
        identity = 'room-curtain-bracket-' + side
        assert world.minimum_distance(identity, 'room-wall-back') == 0
        assert world.minimum_distance(identity, 'room-curtain-rod') == 0
        bracket = arrays(source, tmp_path, identity)
        transform = world_to_wall @ transforms[identity]
        wall_coordinates = bracket['vertices'] @ transform[:3, :3].T + transform[:3, 3]
        assert wall_coordinates[:, 1].min() < inner_face_y - .1
        assert wall_coordinates[:, 1].max() >= inner_face_y + .0029

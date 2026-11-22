"""Real retained meshes, source-parameter regeneration and exported consumers."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery import asset_authoring, procedural_progress
from imaginery.authoring_geometry import _persist, _read, apply_mesh_edits
from imaginery.meshes import validate_mesh_arrays
from imaginery.physics import scene_transforms
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project


def request():
    return {'recipe': 'asset', 'prefix': 'fixture', 'materials': {'paint': {'base_color': [.1, .2, .3]}},
        'parts': [
            {'id': 'base', 'stage': 'blockout', 'shape': {'kind': 'box', 'size_m': [1, 1, .2]},
             'material': 'paint', 'position_m': [0, 0, .1]},
            {'id': 'post', 'stage': 'structure', 'shape': {'kind': 'box', 'size_m': [.2, .2, .4]},
             'attach': {'part': 'base', 'anchor': [1, 0, 1], 'self_anchor': [0, 0, -1]}},
            {'id': 'cap', 'stage': 'detail', 'shape': {'kind': 'box', 'size_m': [.3, .3, .04]},
             'attach': {'part': 'post', 'anchor': [0, 0, 1], 'self_anchor': [0, 0, -1]}},
            {'id': 'independent', 'stage': 'detail', 'shape': {'kind': 'cylinder', 'radius_m': .08, 'length_m': .1},
             'position_m': [-.3, 0, .1]}],
        'lights': [{'id': 'key', 'type': 'point', 'position_m': [0, -2, 3], 'intensity': 10}]}


def entity(source, name):
    return next(e for e in source['entities'] if e['id'] == name)


def step(result, root):
    state = result['result']
    return procedural_progress.advance(state['progress_id'], result['source'], root,
                                       expected_checkpoint=state['checkpoint_id'])


def complete(root, args=None):
    result = procedural_progress.begin(args or request(), empty_project(), root)
    for _ in range(3):
        result = step(result, root)
    assert result['result']['complete']
    return result


def reconcile(result, source, root):
    state = result['result']
    return procedural_progress.reconcile(state['progress_id'], source, root, expected_checkpoint=state['checkpoint_id'])


def edit_vertices(source, root, name, predicate, delta):
    part = entity(source, name)['geometry'];arrays = _read(part, root)
    indices = np.flatnonzero(predicate(arrays['vertices'])).tolist()
    return apply_mesh_edits(source, root, [{'entity_id': name, 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': indices, 'displacement_m': delta}])['source']


@pytest.mark.parametrize('shape', [
    {'kind': 'box', 'size_m': [.4, .3, .1]},
    {'kind': 'rounded_box', 'size_m': [.4, .3, .1], 'radius_m': .012},
    {'kind': 'sphere', 'radius_m': .12, 'segments': 16, 'rings': 8},
    {'kind': 'cylinder', 'radius_m': .08, 'length_m': .3, 'segments': 16},
    {'kind': 'lathe', 'profile_m': [[.06, -.12], [.08, -.1], [.04, .1], [.05, .12]], 'segments': 24},
    {'kind': 'lathe', 'closed_profile': True, 'profile_m': [[.04, -.1], [.08, -.1], [.08, .1], [.04, .1]], 'segments': 24},
])
def test_shapes_are_closed_real_meshes_with_uv(shape):
    arrays = asset_authoring._arrays(asset_authoring._shape(shape))
    assert arrays['report']['topology']['closed']
    assert arrays['report']['degenerate_triangles'] == 0
    assert np.isfinite(arrays['uv']).all() and len(arrays['uv']) == len(arrays['vertices'])
    assert np.isfinite(arrays['normals']).all()
    if shape['kind'] == 'lathe' and shape.get('closed_profile'):
        # The collar has an actual bore, not a dark cap covering its axis.
        radius = np.linalg.norm(arrays['vertices'][:, :2], axis=1)
        assert radius.min() == pytest.approx(.04)
        assert radius.max() == pytest.approx(.08)


@pytest.mark.parametrize('mutate', [
    lambda x: x.update(prefix='../bad'),
    lambda x: x.update(recipe='unregistered'),
    lambda x: x.update(lights=None),
    lambda x: x['parts'][0]['shape'].update(size_m=[1, 0, 1]),
    lambda x: x['parts'][0]['shape'].update(code='arbitrary body'),
    lambda x: x['parts'][1]['attach'].update(part='cap'),
    lambda x: x['parts'][1]['attach'].update(anchor=[2, 0, 0]),
    lambda x: x['materials']['paint'].update(base_color=[1, float('nan'), 0]),
    lambda x: x['parts'][0].update(shape={'kind': 'lathe', 'closed_profile': True,
        'profile_m': [[.05, 0], [.1, .2], [.05, .2], [.1, 0]]}),
])
def test_invalid_specs_fail_without_writing_assets(tmp_path, mutate):
    args = request();mutate(args)
    with pytest.raises(ValueError):
        procedural_progress.begin(args, empty_project(), tmp_path)
    assert not list(tmp_path.iterdir())


def test_registered_plan_has_explicit_stage_reads_ownership_and_no_source_mutation():
    source = empty_project();before = copy.deepcopy(source)
    plan = procedural_progress.prepare_plan(request(), source)
    assert source == before
    assert [c['id'] for c in plan['chunks']] == ['fixture:blockout', 'fixture:structure', 'fixture:detail']
    assert plan['owned_light_ids'] == ['fixture-key']
    assert set().union(*(set(c['writes']) for c in plan['chunks'])) == set(plan['owned_entity_ids'])
    assert '/entities/fixture-base/geometry' in plan['chunks'][1]['reads']
    assert '/entities/fixture-base/params/asset_authoring/shape' in plan['chunks'][0]['reads']
    assert not any('/materials/' in read or '/camera' in read for c in plan['chunks'] for read in c['reads'])
    assert Path(asset_authoring.__file__).resolve().as_posix() in procedural_progress.recipe_implementation_paths('asset')


def test_parent_mesh_and_local_edits_survive_affected_stage_regeneration(tmp_path):
    result = complete(tmp_path);source = result['source'];original = copy.deepcopy(source)
    source = edit_vertices(source, tmp_path, 'fixture-base', lambda v: v[:, 0] > 0, [.08, 0, 0])
    source = edit_vertices(source, tmp_path, 'fixture-post', lambda v: v[:, 2] > 0, [0, 0, .025])
    entity(source, 'fixture-cap')['position'][1] += .015
    edited_base = copy.deepcopy(entity(source, 'fixture-base'))
    edited_post_geometry = copy.deepcopy(entity(source, 'fixture-post')['geometry'])
    result = reconcile(result, source, tmp_path)
    assert result['result']['dirty_chunk_ids'] == ['fixture:structure', 'fixture:detail']
    result = step(result, tmp_path);result = step(result, tmp_path)
    after = result['source'];assert result['result']['complete']
    assert entity(after, 'fixture-base') == edited_base
    assert entity(after, 'fixture-post')['geometry'] == edited_post_geometry
    assert entity(after, 'fixture-post')['position'][0] == pytest.approx(.58)
    assert entity(after, 'fixture-cap')['position'][2] == pytest.approx(.245)
    assert entity(after, 'fixture-cap')['position'][1] == pytest.approx(.015)
    assert entity(after, 'fixture-independent') == entity(original, 'fixture-independent')
    assert result['result']['chunks'][0]['execution_count'] == 1


def test_shape_dimensions_rebuild_from_live_source_and_preserve_vertex_uv_deltas(tmp_path):
    result = complete(tmp_path);source = result['source']
    source = edit_vertices(source, tmp_path, 'fixture-base', lambda v: v[:, 0] > 0, [.04, 0, 0])
    base = entity(source, 'fixture-base');before = _read(base['geometry'], tmp_path)
    uv_delta = np.array([.125, -.0625], dtype=np.float32)
    changed = validate_mesh_arrays(before['vertices'], before['faces'], before['normals'], before['uv'] + uv_delta, require_closed=True)
    path, sha = _persist(changed, tmp_path);base['geometry'].update(path=path, artifact_sha256=sha)
    base['params']['asset_authoring']['shape']['size_m'][0] = 1.2
    result = reconcile(result, source, tmp_path)
    assert result['result']['dirty_chunk_ids'][0] == 'fixture:blockout'
    result = step(result, tmp_path);result = step(result, tmp_path);result = step(result, tmp_path)
    after = _read(entity(result['source'], 'fixture-base')['geometry'], tmp_path)
    expected = asset_authoring._arrays(asset_authoring._shape({'kind': 'box', 'size_m': [1.2, 1, .2]}))
    expected_vertices = expected['vertices'].copy();expected_vertices[expected_vertices[:, 0] > 0, 0] += .04
    assert np.allclose(after['vertices'], expected_vertices, atol=.0000001)
    assert np.array_equal(after['faces'], before['faces'])
    assert np.array_equal(after['uv'], expected['uv'] + uv_delta)
    assert entity(result['source'], 'fixture-post')['position'][0] == pytest.approx(.64)


def test_topology_change_is_allowed_only_without_unmapped_manual_mesh_data(tmp_path):
    result = complete(tmp_path);source = result['source']
    entity(source, 'fixture-base')['params']['asset_authoring']['shape'] = {'kind': 'cylinder', 'radius_m': .5, 'length_m': .2, 'segments': 16}
    result = reconcile(result, source, tmp_path);result = step(result, tmp_path)
    assert len(_read(entity(result['source'], 'fixture-base')['geometry'], tmp_path)['vertices']) != 24
    result = step(result, tmp_path);result = step(result, tmp_path)
    source = edit_vertices(result['source'], tmp_path, 'fixture-base', lambda v: v[:, 2] > 0, [0, 0, .01])
    entity(source, 'fixture-base')['params']['asset_authoring']['shape']['segments'] = 24
    before = copy.deepcopy(source);result = reconcile(result, source, tmp_path)
    with pytest.raises(procedural_progress.ProceduralProgressError, match='topology correspondence') as failure:
        step(result, tmp_path)
    assert source == before and Path(failure.value.failure_path).is_file()


def test_material_light_camera_edits_reuse_all_geometry_and_reopen_checkpoint(tmp_path):
    result = complete(tmp_path);state = result['result'];source = result['source']
    old_meshes = {e['id']: copy.deepcopy(e['geometry']) for e in source['entities']}
    source['camera']['position'] = [3, -3, 2]
    source['materials']['fixture-material-paint']['roughness'] = .8
    source['lights'][0]['intensity'] = 8
    result = reconcile(result, source, tmp_path)
    assert result['result']['complete'] and result['result']['dirty_chunk_ids'] == []
    assert len(result['result']['reused_chunk_ids']) == 3
    assert {e['id']: e['geometry'] for e in result['source']['entities']} == old_meshes
    assert procedural_progress.inspect(state['progress_id'], tmp_path, checkpoint_id=state['checkpoint_id']) == state


def _accessor(gltf, index):
    item = gltf.accessors[index];view = gltf.bufferViews[item.bufferView]
    width = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3}[item.type]
    dtype = {5126: '<f4', 5125: '<u4', 5123: '<u2'}[item.componentType]
    assert not item.sparse and not view.byteStride
    return np.frombuffer(gltf.binary_blob(), dtype=dtype, count=item.count * width,
                         offset=(view.byteOffset or 0) + (item.byteOffset or 0)).reshape(item.count, width)


def test_bench_vise_exports_all_twenty_parts_with_exact_faces_uv_and_world_positions(tmp_path, monkeypatch):
    from pygltflib import GLTF2
    import trimesh
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    args = json.loads((Path(__file__).resolve().parents[1] / 'examples/structured_assets/bench_vise.json').read_text())
    result = complete(tmp_path / 'project', args)
    source = result['source'];world, _ = scene_transforms(source)
    from imaginery.authoring_relations import evaluate_relations
    plan = procedural_progress.prepare_plan(args, empty_project())
    assert len(plan['initial_relations']) == 3
    measured = evaluate_relations(source, tmp_path / 'project', plan['initial_relations'])
    assert measured['status'] == 'pass'
    service = StudioService(ProjectStore.create(tmp_path / 'project', source=source))
    try:
        exported = service.call('export.glb', {'path': str(tmp_path / 'vise.glb'), 'candidate_only': True, 'mode': 'static_snapshot'})
        gltf = GLTF2().load(exported['path']);basis = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
        primitives = [p for mesh in gltf.meshes for p in mesh.primitives]
        assert len(primitives) == len(args['parts']) == 20
        for primitive in primitives:
            eid = primitive.extras['source_entity_id'];arrays = _read(entity(source, eid)['geometry'], service.store.project_dir)
            expected = (arrays['vertices'] @ world[eid][:3, :3].T + world[eid][:3, 3]) @ basis.T
            actual = _accessor(gltf, primitive.attributes.POSITION)
            assert np.max(np.linalg.norm(actual - expected, axis=1)) <= .000002
            assert np.array_equal(_accessor(gltf, primitive.indices).reshape(-1, 3), arrays['faces'])
            assert np.array_equal(_accessor(gltf, primitive.attributes.TEXCOORD_0), arrays['uv'])
        decoded = trimesh.load(exported['path'], force='scene', process=False)
        assert len(decoded.geometry) == 20 and all(np.isfinite(mesh.vertices).all() for mesh in decoded.geometry.values())
        assert service.store.snapshot() == source
    finally:
        service.manager.close()


@pytest.mark.parametrize('valid', [True, False])
def test_real_authoring_session_defers_only_future_stage_relations(tmp_path, monkeypatch, valid):
    from test_authoring_session_v051 import observe, review, request as owned_request
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    args = request()
    args['spatial_relations'] = [
        {'id': 'post-contact', 'kind': 'surface_gap',
         'a': {'entity_id': 'fixture-post'}, 'b': {'entity_id': 'fixture-base'}, 'max_m': .001},
        {'id': 'cap-contact', 'kind': 'surface_gap',
         'a': {'entity_id': 'fixture-cap'}, 'b': {'entity_id': 'fixture-post'}, 'max_m': .001}]
    if not valid:
        args['spatial_relations'][0] = {
            'id': 'post-contact', 'kind': 'clearance',
            'a': {'entity_id': 'fixture-post'}, 'b': {'entity_id': 'fixture-base'}, 'min_m': 1}
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        envelope = service.call('authoring.produce', {'producer': 'procedural', 'producer_args': args})
        state = envelope['authoring']
        assert state['has_geometry'] and state['stage'] == 'fixture:blockout'
        assert state['spatial_report']['status'] == 'deferred'
        before = service.store.snapshot()
        observed = observe(service, state, 'observe-blockout')
        review(service, observed, 'stage-control-only-blockout')
        state = service.call('authoring.resume', {'session_id': state['session_id']})['authoring']
        if not valid:
            assert state['status'] == 'stage_failed'
            assert state['stage_error']['type'] == 'AuthoringRelationViolation'
            assert service.store.snapshot() == before
            return
        assert state['stage'] == 'fixture:structure'
        assert [row['status'] for row in state['spatial_report']['checks']] == ['pass', 'deferred']
        observed = observe(service, state, 'observe-structure')
        review(service, observed, 'stage-control-only-structure')
        state = service.call('authoring.resume', {'session_id': state['session_id']})['authoring']
        assert state['producer_complete'] and state['spatial_report']['status'] == 'pass'
        assert all(row['status'] == 'pass' for row in state['spatial_report']['checks'])

        # A completed chunk's deleted endpoint cannot be relabelled as a
        # future write by an adoption of externally changed source.
        changed = service.store.snapshot()
        changed['entities'] = [e for e in changed['entities'] if e['id'] != 'fixture-cap']
        service.store.execute('source.replace', {'source': changed, 'script': 'test-deletion'}, changed['revision'])
        state = service.call('authoring.read', {'session_id': state['session_id']})
        with pytest.raises(ValueError, match='spatial relations did not pass'):
            service.call('authoring.edit', owned_request(state, 'adopt-missing-built-part', adopt_current=True))
    finally:
        service.manager.close()

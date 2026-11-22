"""Mixed retained surface operations on actual editable producer outputs."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery import geometry_v050, procedural_progress
from imaginery.authoring_geometry import AuthoringMeshError, _read, apply_mesh_edits
from imaginery.authoring_topology import (SCHEMA, VERSION, apply_topology_refinements,
    refinement_history, topology_operation_sources)
from imaginery.authoring_uv import apply_uv_atlas, apply_uv_edits, atlas_arrays
from imaginery.meshes import validate_mesh_arrays
from imaginery.provenance import freeze_source
from imaginery.store import empty_project


def entity(source):
    return next(row for row in source['entities'] if row['id'] == 'fixture-base')


def advance(result, root):
    state = result['result']
    return procedural_progress.advance(state['progress_id'], result['source'], root,
                                       expected_checkpoint=state['checkpoint_id'])


def complete(root):
    spec = {'recipe': 'asset', 'prefix': 'fixture', 'parts': [
        {'id': 'base', 'stage': 'blockout', 'shape': {'kind': 'box', 'size_m': [1, 1, .2]}},
        {'id': 'other', 'stage': 'structure', 'shape': {'kind': 'box', 'size_m': [.2, .2, .1]},
         'position_m': [0, 2, 0]}]}
    result = procedural_progress.begin(spec, empty_project(), root)
    while not result['result']['complete']:
        result = advance(result, root)
    return result


def regenerate(result, source, root):
    state = result['result']
    result = procedural_progress.reconcile(state['progress_id'], source, root,
                                          expected_checkpoint=state['checkpoint_id'])
    while not result['result']['complete']:
        result = advance(result, root)
    return result


def split(source, root):
    part = entity(source)['geometry']; arrays = _read(part, root)
    face = int(np.argmax(arrays['vertices'][arrays['faces'], 2].mean(axis=1)))
    result = apply_topology_refinements(source, root, [{'entity_id': 'fixture-base',
        'part_id': part['id'], 'expected_mesh_sha256': part['artifact_sha256'],
        'face_indices': [face], 'max_surface_error_m': .000001}])
    return result['source']


def atlas(source, root):
    part = entity(source)['geometry']
    return apply_uv_atlas(source, root, [{'entity_id': 'fixture-base', 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'padding': .02}])['source']


def edit_uv(source, root, index):
    part = entity(source)['geometry']; arrays = _read(part, root)
    return apply_uv_edits(source, root, [{'entity_id': 'fixture-base', 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [index],
        'uv': (arrays['uv'][[index]] + [.001, .0005]).tolist()}])['source']


def baseline_positions(arrays, history):
    """Independent index/mean evaluation, without atlas or replay implementation."""
    positions = arrays['vertices'].copy()
    for item in history:
        mapping = item['record']['mapping']
        if 'vertex_sources' in mapping:
            positions = positions[mapping['vertex_sources']]
        else:
            centres = [positions[rows].astype(float).sum(axis=0) / 3
                       for rows in mapping['appended_vertex_sources']]
            positions = np.vstack((positions, np.asarray(centres, dtype=np.float32)))
    return positions


@pytest.mark.parametrize('sequence', [
    ('atlas', 'split', 'split'), ('split', 'atlas', 'split'),
    ('split', 'split', 'atlas'), ('atlas', 'split', 'atlas', 'split'),
])
def test_mixed_history_preserves_authored_geometry_and_uv_over_two_producer_regenerations(tmp_path, sequence):
    result = complete(tmp_path); source = result['source']
    untouched = copy.deepcopy(next(row for row in source['entities'] if row['id'] == 'fixture-other'))
    for operation in sequence:
        if operation == 'atlas':
            source = atlas(source, tmp_path)
            source = edit_uv(source, tmp_path, 0)
        else:
            source = split(source, tmp_path)
            part = entity(source)['geometry']; inserted = len(_read(part, tmp_path)['vertices']) - 1
            source = apply_mesh_edits(source, tmp_path, [{'entity_id': 'fixture-base', 'part_id': part['id'],
                'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [inserted],
                'displacement_m': [0, 0, .01]}])['source']
            source = edit_uv(source, tmp_path, inserted)
    part = entity(source)['geometry']
    history = refinement_history(part, tmp_path, entity_id='fixture-base')
    assert [item['record']['operation'] for item in history] == [
        'uv_atlas' if op == 'atlas' else 'triangle_centroid_split' for op in sequence]
    retained = {item['reference']['path']: (tmp_path / item['reference']['path']).read_bytes() for item in history}
    for dimensions in ([1.2, .9, .3], [.8, 1.3, .25]):
        before = _read(entity(source)['geometry'], tmp_path)
        old = _read(entity(source)['params']['asset_authoring']['baseline_geometry'], tmp_path)
        delta = before['vertices'].astype(float) - baseline_positions(old, history).astype(float)
        assert np.max(np.abs(delta)) > .005
        entity(source)['params']['asset_authoring']['shape']['size_m'] = list(dimensions)
        result = regenerate(result, source, tmp_path); source = result['source']
        fresh = _read(entity(source)['params']['asset_authoring']['baseline_geometry'], tmp_path)
        current = _read(entity(source)['geometry'], tmp_path)
        expected = (baseline_positions(fresh, history).astype(float) + delta).astype(np.float32)
        assert np.array_equal(current['vertices'], expected)
        assert np.array_equal(current['uv'], before['uv'])
        assert np.array_equal(current['faces'], before['faces'])
        assert len(refinement_history(entity(source)['geometry'], tmp_path, entity_id='fixture-base')) == len(sequence)
        assert next(row for row in source['entities'] if row['id'] == 'fixture-other') == untouched
        assert entity(source)['geometry']['authoring']['topology_replay']['operations'] == [
            'uv_atlas' if op == 'atlas' else 'triangle_centroid_split' for op in sequence]
    assert all((tmp_path / path).read_bytes() == payload for path, payload in retained.items())
    moved = freeze_source(source, tmp_path, tmp_path / 'relocated')
    reopened = json.loads(json.dumps(moved['source']))
    assert len(refinement_history(entity(reopened)['geometry'], tmp_path / 'relocated',
                                  entity_id='fixture-base')) == len(sequence)
    assert np.array_equal(_read(entity(reopened)['geometry'], tmp_path / 'relocated')['uv'], current['uv'])


def test_historical_v1_centroid_witness_remains_intact_inside_a_mixed_chain(tmp_path):
    result = complete(tmp_path); source = split(result['source'], tmp_path)
    part = entity(source)['geometry']; original_head = part['authoring']['topology_refinement']
    document = json.loads((tmp_path / original_head['witness']['path']).read_text())
    document.update(schema=SCHEMA, version=VERSION); document.pop('operation')
    payload = (json.dumps(document, sort_keys=True, separators=(',', ':')) + '\n').encode()
    path = tmp_path / 'historical-v1.json'; path.write_bytes(payload)
    reference = {'path': path.name, 'sha256': hashlib.sha256(payload).hexdigest(), 'immutable': True}
    part['authoring']['topology_refinement'] = {'schema': SCHEMA, 'version': VERSION,
                                               'witness': reference, 'depth': 1}
    assert len(refinement_history(part, tmp_path, entity_id='fixture-base')) == 1
    source = split(atlas(source, tmp_path), tmp_path)
    history = refinement_history(entity(source)['geometry'], tmp_path, entity_id='fixture-base')
    assert len(history) == 3 and history[0]['record']['version'] == 1
    assert history[1]['record']['previous'] == reference
    assert path.read_bytes() == payload
    entity(source)['params']['asset_authoring']['shape']['size_m'] = [1.1, .9, .3]
    regenerated = regenerate(result, source, tmp_path)['source']
    assert len(refinement_history(entity(regenerated)['geometry'], tmp_path, entity_id='fixture-base')) == 3
    assert path.read_bytes() == payload


@pytest.mark.parametrize('field', ['vertex_sources', 'corner_sources', 'face_sources', 'numeric_type'])
def test_rehashed_atlas_mapping_changes_are_rejected_without_publishing_candidate(tmp_path, field):
    result = complete(tmp_path); source = atlas(result['source'], tmp_path)
    part = entity(source)['geometry']; reference = part['authoring']['topology_refinement']['witness']
    path = tmp_path / reference['path']; document = json.loads(path.read_text())
    if field == 'numeric_type':
        document['mapping']['input_vertices'] = float(document['mapping']['input_vertices'])
    elif field == 'corner_sources':
        document['mapping'][field][0] = [1, 2, 0]
    else:
        document['mapping'][field][0] = document['mapping'][field][1]
    path.write_text(json.dumps(document)); reference['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    before = copy.deepcopy(source)
    files = {str(p): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises(AuthoringMeshError, match='witness does not reproduce'):
        split(source, tmp_path)
    assert source == before
    assert {str(p): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()} == files


def test_mixed_correspondence_rejects_changed_producer_topology(tmp_path):
    result = complete(tmp_path); source = split(atlas(result['source'], tmp_path), tmp_path)
    entity(source)['params']['asset_authoring']['shape'] = {
        'kind': 'rounded_box', 'size_m': [1, 1, .2], 'radius_m': .02, 'segments': 3}
    before = copy.deepcopy(source)
    with pytest.raises(procedural_progress.ProceduralProgressError,
                       match='baseline topology is incompatible') as failure:
        regenerate(result, source, tmp_path)
    assert isinstance(failure.value.__cause__, AuthoringMeshError)
    assert json.loads(Path(failure.value.failure_path).read_text())['source_published'] is False
    assert source == before


def test_atlas_sources_follow_real_reindexed_output_and_cyclic_corner_order(monkeypatch):
    import trimesh
    mesh = trimesh.creation.box()
    original = validate_mesh_arrays(mesh.vertices, mesh.faces, mesh.vertex_normals)
    result = geometry_v050.project_uv(original['vertices'], original['faces'], original['normals'])
    vertex_order = np.roll(np.arange(len(result['vertices']))[::-1], 3)
    inverse = np.argsort(vertex_order)
    permuted = copy.deepcopy(result)
    for key in ('vertices', 'normals', 'uv'):
        permuted[key] = result[key][vertex_order]
    permuted['faces'] = inverse[result['faces'][::-1]][:, [1, 2, 0]]
    permuted['face_sources'] = result['face_sources'][::-1]
    monkeypatch.setattr(geometry_v050, 'project_uv', lambda *args, **kwargs: permuted)
    mapped = atlas_arrays(original)
    mapping = mapped['mapping']; arrays = mapped['arrays']
    assert all(corners == [1, 2, 0] for corners in mapping['corner_sources'])
    assert np.array_equal(arrays['vertices'], original['vertices'][mapping['vertex_sources']])
    assert np.array_equal(np.asarray(mapping['vertex_sources'])[arrays['faces']],
                          original['faces'][mapping['face_sources']][:, [1, 2, 0]])


def test_coincident_input_rows_cannot_be_welded_under_an_exact_surface_claim(monkeypatch):
    points = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    original = validate_mesh_arrays(points + points, [[0, 1, 2], [3, 4, 5]], [[0, 0, 1]] * 6)
    result = geometry_v050.project_uv(original['vertices'], original['faces'], original['normals'])
    assert len(result['vertices']) == 6
    # Every geometric corner is still exact, but distinct source rows were
    # merged. A coordinate-only surface check would lose their authored fields.
    merged = copy.deepcopy(result)
    for key in ('vertices', 'normals', 'uv'):
        merged[key] = result[key][:3]
    merged['faces'] = np.array([[0, 1, 2], [0, 1, 2]], dtype=np.int32)
    monkeypatch.setattr(geometry_v050, 'project_uv', lambda *args, **kwargs: merged)
    with pytest.raises(AuthoringMeshError, match='ambiguous'):
        atlas_arrays(original)


def test_surface_field_ancestry_has_exact_centroid_weights_and_face_parents(tmp_path):
    result = complete(tmp_path); source = split(atlas(result['source'], tmp_path), tmp_path)
    history = refinement_history(entity(source)['geometry'], tmp_path, entity_id='fixture-base')
    for item in history:
        record = item['record']; mapping = record['mapping']
        ancestry = topology_operation_sources(mapping, record['operation'])
        assert len(ancestry['vertex_sources']) == len(item['produced']['vertices'])
        assert len(ancestry['face_sources']) == len(item['produced']['faces'])
        if record['operation'] == 'uv_atlas':
            assert ancestry['vertex_sources'] == mapping['vertex_sources']
        else:
            for parent, children in zip(mapping['selected_face_indices'], mapping['selected_face_children']):
                assert [ancestry['face_sources'][child] for child in children] == [parent] * 3
            for index, weights in ancestry['barycentric_sources'].items():
                assert ancestry['vertex_sources'][int(index)] == -1
                assert weights['weight_numerators'] == [1, 1, 1] and weights['weight_denominator'] == 3


def bind_domain(source, root):
    from imaginery.surface_domain import bind_surface_domain
    part = entity(source)['geometry']
    part['surface_domain'] = bind_surface_domain(root, part, entity_id='fixture-base', part_id=part['id'],
                                                uv_units='metres', metre_scale=[1, 1])


def read_domain(source, root):
    from imaginery.surface_domain import read_surface_domain
    part = entity(source)['geometry']
    return read_surface_domain(root, part['surface_domain'], entity_id='fixture-base',
                               part_id=part['id'], mesh_ref=part)


def test_metric_domain_travels_through_mixed_operations_and_regeneration_independently_of_uv(tmp_path):
    result = complete(tmp_path); source = result['source']; bind_domain(source, tmp_path)
    domain_id = read_domain(source, tmp_path)['domain_id']
    for operation in ('split', 'atlas', 'split', 'atlas'):
        old_domain = read_domain(source, tmp_path); old_uv_m = np.asarray(old_domain['uv_m'], dtype=np.float32)
        source = split(source, tmp_path) if operation == 'split' else atlas(source, tmp_path)
        part = entity(source)['geometry']
        record = refinement_history(part, tmp_path, entity_id='fixture-base')[-1]['record']
        mapping = record['mapping']; current_domain = read_domain(source, tmp_path)
        if operation == 'atlas':
            expected = old_uv_m[mapping['vertex_sources']]
        else:
            means = old_uv_m[mapping['appended_vertex_sources']].astype(float).mean(axis=1).astype(np.float32)
            expected = np.vstack((old_uv_m, means))
        assert current_domain['domain_id'] == domain_id
        assert np.array_equal(np.asarray(current_domain['uv_m'], dtype=np.float32), expected)
        ancestry = topology_operation_sources(mapping, record['operation'])
        assert current_domain['face_chart_ids'] == [old_domain['face_chart_ids'][i]
                                                     for i in ancestry['face_sources']]
        bound = copy.deepcopy(part['surface_domain'])
        edit_index = len(expected) - 1 if operation == 'split' else 0
        source = edit_uv(source, tmp_path, edit_index)
        if operation == 'split':
            part = entity(source)['geometry']
            source = apply_mesh_edits(source, tmp_path, [{'entity_id': 'fixture-base', 'part_id': part['id'],
                'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': [edit_index],
                'displacement_m': [0, 0, .01]}])['source']
        assert entity(source)['geometry']['surface_domain'] == bound
        assert read_domain(source, tmp_path)['uv_m'] == current_domain['uv_m']
    bound = copy.deepcopy(entity(source)['geometry']['surface_domain'])
    domain_before = read_domain(source, tmp_path)
    uv_before = _read(entity(source)['geometry'], tmp_path)['uv'].copy()
    entity(source)['params']['asset_authoring']['shape']['size_m'] = [1.1, 1.2, .3]
    source = regenerate(result, source, tmp_path)['source']
    assert entity(source)['geometry']['surface_domain'] == bound
    assert read_domain(source, tmp_path)['uv_m'] == domain_before['uv_m']
    assert np.array_equal(_read(entity(source)['geometry'], tmp_path)['uv'], uv_before)
    moved = freeze_source(source, tmp_path, tmp_path / 'relocated')
    reread = read_domain(moved['source'], tmp_path / 'relocated')
    assert reread['domain_id'] == domain_id and reread['uv_m'] == domain_before['uv_m']


def test_bound_unedited_baseline_rejects_incompatible_regeneration_without_losing_domain(tmp_path):
    result = complete(tmp_path); source = result['source']; bind_domain(source, tmp_path)
    original_domain = read_domain(source, tmp_path)
    entity(source)['params']['asset_authoring']['shape'] = {
        'kind': 'rounded_box', 'size_m': [1, 1, .2], 'radius_m': .02, 'segments': 3}
    before = copy.deepcopy(source)
    with pytest.raises(procedural_progress.ProceduralProgressError) as failure:
        regenerate(result, source, tmp_path)
    assert source == before
    assert read_domain(source, tmp_path)['domain_id'] == original_domain['domain_id']
    assert json.loads(Path(failure.value.failure_path).read_text())['source_published'] is False


def test_producer_implementation_identity_includes_the_metric_domain_body():
    assert any(path.endswith('/surface_domain.py')
               for path in procedural_progress.recipe_implementation_paths('asset'))

"""Owned metric detail reaches real snapshot/export consumers after UV edits."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256, freeze_source
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict, empty_project


def scene(root, *, inline=False, multipart=False):
    root.mkdir(parents=True, exist_ok=True)
    mesh = {'vertices': [[0, 0, 0], [.4, 0, 0], [.4, 0, .3], [0, 0, .3]],
            'faces': [[0, 1, 2], [0, 2, 3]], 'normals': [[0, -1, 0]] * 4,
            'uv': [[0, 0], [.4, 0], [.4, .3], [0, .3]]}
    write_ply(root / 'panel.ply', mesh['vertices'], mesh['faces'], mesh['normals'], mesh['uv'])
    part = {'id': 'panel', 'path': 'panel.ply', 'format': 'ply',
            'artifact_sha256': file_sha256(root / 'panel.ply')}
    geometry = {'parts': [part, {**part, 'id': 'second'}], 'render_parts': True} if multipart else part
    source = empty_project('Metric instrument panel')
    source['entities'] = [{'id': 'instrument', 'kind': 'mesh', 'name': 'Instrument',
        'material': 'default', 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {'source_mesh': mesh} if inline else {}, 'geometry': geometry}]
    return source


def bind_request(source, **overrides):
    geometry = source['entities'][0]['geometry']
    part = geometry.get('parts', [geometry])[0]
    return {'entity_id': 'instrument', 'part_id': 'panel',
            'expected_mesh_sha256': part['artifact_sha256'], 'uv_units': 'metres',
            'metre_scale': [1, 1], **overrides}


def edit(service, state, action, **kwargs):
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, **kwargs})


def session(service):
    return service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['instrument'],
        'base_revision': service.store.source['revision'], 'action_id': 'surface-session'})


def test_owned_bind_is_idempotent_rejects_other_owner_and_stale_checkpoint(tmp_path):
    source = scene(tmp_path)
    other = copy.deepcopy(source['entities'][0]); other['id'] = 'other'; source['entities'].append(other)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        original = service.store.snapshot()
        with pytest.raises(ValueError, match='unrelated'):
            edit(service, state, 'wrong-owner', surface_domains=[bind_request(original, entity_id='other')])
        assert service.store.snapshot() == original
        result = edit(service, state, 'bind', surface_domains=[bind_request(original)])
        assert result['surface_measurements'][0]['geometry_unchanged']
        assert edit(service, state, 'bind', surface_domains=[bind_request(original)])['checkpoint_id'] == result['checkpoint_id']
        with pytest.raises(RevisionConflict, match='checkpoint|revision|stale'):
            edit(service, state, 'stale-bind', surface_domains=[bind_request(original)])
        current = service.store.snapshot()['entities'][0]['geometry']
        assert current['path'] == original['entities'][0]['geometry']['path']
        assert current['artifact_sha256'] == original['entities'][0]['geometry']['artifact_sha256']
    finally:
        service.manager.close()


@pytest.mark.parametrize('inline', [False, True])
def test_snapshot_uses_metric_domain_after_owned_atlas_without_mutating_source(tmp_path, inline):
    source = scene(tmp_path, inline=inline)
    original = _read(source['entities'][0]['geometry'], tmp_path)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        state = edit(service, state, 'bind', surface_domains=[bind_request(service.store.snapshot())])
        state = edit(service, state, 'atlas', uv_atlas=[{'entity_id': 'instrument', 'part_id': 'panel',
            'expected_mesh_sha256': original['sha256'], 'padding': .02}])
        authored = service.store.snapshot(); unchanged = copy.deepcopy(authored)
        source_arrays = _read(authored['entities'][0]['geometry'], tmp_path)
        assert not np.array_equal(source_arrays['uv'], original['uv'])
        snapshot = prepare_snapshot(authored, tmp_path)
        consumer = _read(snapshot['entities'][0]['geometry'], tmp_path)
        assert np.array_equal(consumer['uv'], original['uv'])
        for key in ('vertices', 'faces', 'normals'):
            assert np.array_equal(consumer[key], source_arrays[key])
        assert authored == unchanged and service.store.snapshot() == unchanged
        assert any(item['type'] == 'surface_domain' for item in snapshot['geometry_diagnostics'])
        page = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
            'entity_id': 'instrument', 'part_id': 'panel', 'offset': 1, 'limit': 2,
            'include_uv': True, 'include_surface_domain': True}})
        geometry = page['geometry']
        assert geometry['surface_domain']['vertex_indices'] == [1, 2]
        assert np.array_equal(geometry['surface_domain']['uv_m'], original['uv'][[1, 2]])
        assert geometry['uv'] != geometry['surface_domain']['uv_m']
    finally:
        service.manager.close()


def test_failed_later_binding_writes_no_domain_candidates(tmp_path):
    source = scene(tmp_path, multipart=True)
    with pytest.raises(ValueError, match='scale|positive'):
        apply_surface_domains(source, tmp_path, [bind_request(source),
            bind_request(source, part_id='second', metre_scale=[-1, 1], uv_units='scaled')])
    assert list(tmp_path.rglob('*.json')) == []
    assert all('surface_domain' not in part for part in source['entities'][0]['geometry']['parts'])


def test_unselected_part_and_portable_compile_keep_their_own_material_coordinates(tmp_path):
    root = tmp_path / 'project'; source = scene(root, multipart=True)
    before = copy.deepcopy(source['entities'][0]['geometry']['parts'][1])
    bound = apply_surface_domains(source, root, [bind_request(source, uv_units='scaled', metre_scale=[2, 3])])['source']
    assert bound['entities'][0]['geometry']['parts'][1] == before
    captured = freeze_source(bound, root, tmp_path / 'retained')
    relocated = captured['source']
    # freeze_source paths are absolute, and live below the retained input root.
    destination = Path(captured['manifest_path']).parent
    snapshot = prepare_snapshot(relocated, destination)
    parts = snapshot['entities'][0]['geometry']['parts']
    first = _read(parts[0], destination); second = _read(parts[1], destination)
    assert np.array_equal(first['uv'], second['uv'] * np.asarray([2, 3], dtype=np.float32))
    assert bound['entities'][0]['geometry']['parts'][1] == before


def test_surface_binding_is_in_cli_mcp_and_compound_step_contract():
    from imaginery.authoring_requests import validate_edit_request
    from imaginery.authoring_step import _request
    from imaginery.tool_schemas_v050 import schemas
    args = {'session_id': 's', 'base_revision': 1, 'expected_checkpoint': 'c', 'action_id': 'a',
            'surface_domains': [{'entity_id': 'instrument', 'expected_mesh_sha256': 'a' * 64,
                                 'uv_units': 'metres', 'metre_scale': [1, 1]}]}
    validate_edit_request(args); _request(args)
    for name in ('authoring.edit', 'authoring.step'):
        assert 'surface_domains' in schemas()[name][0]
    with pytest.raises(ValueError, match='Choose one'):
        validate_edit_request({**args, 'uv_atlas': [{'entity_id': 'instrument'}]})


@pytest.mark.parametrize('changes', [
    {'uv_units': 'pixels'}, {'metre_scale': [True, 1]}, {'metre_scale': [1, 0]},
    {'metre_scale': [2, 1]}, {'expected_mesh_sha256': 'old'},
])
def test_invalid_domain_envelope_is_rejected_before_owned_dispatch(changes):
    from imaginery.authoring_requests import AuthoringRequestRejected, validate_edit_request
    with pytest.raises(AuthoringRequestRejected):
        validate_edit_request({'session_id': 's', 'base_revision': 1, 'expected_checkpoint': 'c', 'action_id': 'a',
            'surface_domains': [{'entity_id': 'instrument', 'expected_mesh_sha256': 'a' * 64,
                                 'uv_units': 'metres', 'metre_scale': [1, 1], **changes}]})


def test_non_json_surface_request_cannot_receive_an_action_identity():
    from imaginery.authoring_requests import validate_edit_request
    with pytest.raises(ValueError, match='JSON compliant'):
        validate_edit_request({'session_id': 's', 'base_revision': 1, 'expected_checkpoint': 'c', 'action_id': 'a',
            'surface_domains': [{'entity_id': 'instrument', 'expected_mesh_sha256': 'a' * 64,
                'uv_units': 'scaled', 'metre_scale': [1, float('nan')]}]})

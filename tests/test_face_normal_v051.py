"""Explicit endpoint normal ownership and continuous clock admission."""
import copy

import numpy as np
import pytest

from imaginery.actors import deform_mesh
from imaginery.assets import export_glb
from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.face_body_composition import (
    _normal_blend_minimum, _read as read_composition, author_actor_face_clip,
    compose_actor_rest, target_normal_basis,
)
from imaginery.geometry_v050 import _normals
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore
from test_actor_surface_v051 import paint, ribbon_scene


def composed_scene(root, *, policy=None, non_unit=False):
    source = ribbon_scene(root, multipart=True)
    if non_unit:
        part = active_geometry_parts(source['entities'][0])[0]
        arrays = _read(part, root); path = root / 'authored-normal.ply'
        write_ply(path, arrays['vertices'], arrays['faces'], arrays['normals'] * 2,
                  arrays['uv'])
        part.update(path=path.name, artifact_sha256=file_sha256(path)); part.pop('surface_domain')
        source = apply_surface_domains(source, root, [{'entity_id': 'ribbon', 'part_id': 'fabric',
            'expected_mesh_sha256': part['artifact_sha256'], 'uv_units': 'scaled',
            'metre_scale': [.16, 1.2]}])['source']
    service = StudioService(ProjectStore.create(root, source=source))
    service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                             'body_plan': 'chain', 'joint_count': 2})
    paint(service)
    service.call('actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
        'motion_id': 'bend', 'frames': [{'time': 0, 'pose': {}},
            {'time': 1, 'pose': {'joint_0': {'euler_deg': [5, 3, -8]},
                               'joint_1': {'euler_deg': [12, 7, 25]}}},
            {'time': 2, 'pose': {}}]})
    source = service.store.snapshot(); actor = source['actors']['ribbon-actor']
    rest = actor['rest_mesh']; vertices = np.asarray(rest['vertices']); faces = np.asarray(rest['faces'])
    active = np.arange(len(vertices)) < rest['parts'][0]['vertex_count']
    active &= vertices[:, 2] > .35
    basis = np.zeros((2, len(vertices), 3))
    moved = active & (vertices[:, 2] < .9)
    basis[0, moved, 1] = .06 * np.sin(np.pi * (vertices[moved, 2] - .3) / .6)
    target = {'entity_id': 'ribbon', 'vertices': vertices, 'faces': faces, 'active': active,
              'parts': rest['parts'], 'world_transform': np.eye(4), 'inferred_anchors': []}
    args = {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend'}
    if policy is not None:
        args['normal_policy'] = policy
    result = author_actor_face_clip(source, target, np.array([0., 1., 2.]), basis,
        np.array([[0., 0.], [1., .5], [0., .2]]), ['local-flex', 'zero-morph'], root,
        {'kind': 'authored-local-normal-mechanism'}, args)
    return service, result['source'], target, basis


@pytest.mark.parametrize('policy', [None, 'geometry'])
def test_existing_geometry_normal_behavior_is_unchanged(tmp_path, policy):
    service, source, _, _ = composed_scene(tmp_path, policy=policy)
    try:
        actor = source['actors']['ribbon-actor']
        for time in (0., .43, 1., 1.67):
            staged = copy.deepcopy(source); staged['timeline']['time'] = time
            rest, receipt = compose_actor_rest(actor, staged, tmp_path)
            expected = _normals(np.asarray(rest['vertices']), np.asarray(rest['faces']))
            assert np.array_equal(np.asarray(rest['normals']), expected)
            assert receipt['normal_policy'] == 'geometry'
            snapshot = prepare_snapshot(source, tmp_path, time=time)
            with pytest.raises(ValueError, match='recomputed facial normals'):
                export_glb(snapshot, tmp_path, tmp_path / 'unsupported.glb',
                           export_mode='animated', source_snapshot=source)
        assert not (tmp_path / 'unsupported.glb').exists()
    finally:
        service.manager.close()


def test_target_basis_canonicalizes_authored_normals_and_preserves_owned_support(tmp_path):
    service, source, target, basis = composed_scene(tmp_path, policy='target_linear', non_unit=True)
    try:
        original = copy.deepcopy(source); actor = source['actors']['ribbon-actor']
        binding, arrays = read_composition(actor, tmp_path); normals = arrays['target_normals']
        assert normals['base'].dtype == np.dtype('<f4') and normals['deltas'].dtype == np.dtype('<f4')
        assert np.all(normals['base'] == [0, -1, 0])
        assert np.all(normals['deltas'][:, ~target['active']] == 0)
        assert np.all(normals['deltas'][1] == 0)
        assert np.all(normals['deltas'][~normals['support']] == 0)
        assert np.any(normals['deltas'][0] != 0)
        # A protected vertex adjacent to a moved triangle would acquire a
        # recalculated geometric normal; the declared shading owner pins it.
        endpoint = _normals(target['vertices'] + basis[0], target['faces'])
        assert np.any(np.abs(endpoint[~target['active']] - normals['base'][~target['active']]) > .001)
        assert binding['normal_basis'] == normals['identity']
        for time in (0., .17, .43, .79, 1., 1.67, 2.):
            snapshot = prepare_snapshot(source, tmp_path, time=time)
            part = active_geometry_parts(snapshot['entities'][0])[0]
            actual = _read(part, tmp_path); rest, receipt = compose_actor_rest(actor, snapshot, tmp_path)
            sample = receipt['body_sample']
            body = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'],
                sample['pose'], normals=normals['base'], root_translation=sample['root_translation'])
            corners = np.asarray(part['actor_surface']['rest_vertex_indices'])
            protected = ~target['active'][corners]
            assert np.array_equal(actual['vertices'][protected], np.asarray(body['vertices'], dtype=np.float32)[corners][protected])
            assert np.array_equal(actual['normals'][protected], np.asarray(body['normals'], dtype=np.float32)[corners][protected])
            assert receipt['protected_facial_normal_delta_max'] == 0
        assert source == original
    finally:
        service.manager.close()


def test_singular_linear_interval_rejects_valid_endpoints_and_signed_valid_weights_remain_supported():
    base = np.array([[0., 0., 1.]], dtype=np.float32)
    opposite = np.array([[[0., 0., -2.]]], dtype=np.float32)
    with pytest.raises(ValueError, match='within its linear clock'):
        _normal_blend_minimum(base, opposite, [[0.], [1.]])
    assert _normal_blend_minimum(base, opposite, [[1.], [1.]]) == 1
    with pytest.raises(ValueError, match='within its linear clock'):
        _normal_blend_minimum(base, opposite, [[1.], [1.]], include_lead_in=True)
    valid = np.array([[[1., 0., -1.]]], dtype=np.float32)
    assert _normal_blend_minimum(base, valid, [[-.2], [.3], [1.2]]) > .7


@pytest.mark.parametrize('tamper', ['basis_hash', 'missing_basis', 'policy', 'geometry_override', 'gpu_override'])
def test_normal_representation_requires_exact_policy_basis_and_native_owner(tmp_path, tamper):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        actor = source['actors']['ribbon-actor']; binding = actor['facial_composition']
        record = source['face_performances'][binding['performance_id']]
        if tamper == 'basis_hash':
            binding['normal_basis']['base_sha256'] = '0' * 64
            record['normal_basis'] = copy.deepcopy(binding['normal_basis'])
        elif tamper == 'missing_basis':
            binding.pop('normal_basis'); record.pop('normal_basis')
        elif tamper == 'policy':
            binding['normal_policy'] = record['normal_policy'] = 'unspecified_alias'
        else:
            actor['deformation'] = {'backend': 'cpu' if tamper == 'geometry_override' else 'd3d12',
                                    'normal_policy': 'geometry' if tamper == 'geometry_override' else 'skin'}
        with pytest.raises(ValueError, match='normal|CPU'):
            prepare_snapshot(source, tmp_path, time=.43)
    finally:
        service.manager.close()


def test_ordinary_compose_route_admits_and_persists_explicit_normal_policy(tmp_path):
    service, source, _, _ = composed_scene(tmp_path)
    try:
        service.call('source.replace', {'source': source})
        before = service.store.snapshot(); actor = before['actors']['ribbon-actor']
        old_performance = actor['facial_composition']['performance_id']
        with pytest.raises(ValueError, match='normal_policy'):
            service.call('face.compose_body', {'actor_id': 'ribbon-actor', 'performance_id': old_performance,
                         'normal_policy': 'invalid', 'expected_revision': before['revision']})
        assert service.store.snapshot() == before
        result = service.call('face.compose_body', {'actor_id': 'ribbon-actor', 'performance_id': old_performance,
            'body_motion_id': 'bend', 'normal_policy': 'target_linear', 'expected_revision': before['revision']})
        current = service.store.snapshot(); binding = current['actors']['ribbon-actor']['facial_composition']
        assert binding['normal_policy'] == 'target_linear'
        assert binding['normal_basis']['policy'] == 'target_linear'
        assert current['face_performances'][old_performance] == before['face_performances'][old_performance]
        outcome = service.call('export.glb', {'path': str(tmp_path / 'composed.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        assert outcome['result']['native_actor_bindings'][0]['facial_composition']['normal_policy'] == 'target_linear'
        from imaginery.service import tool_definitions
        tools = {row['name']: row for row in tool_definitions()}
        for name in ('face_compose_body', 'face_from_audio', 'face_from_video'):
            assert tools[name]['inputSchema']['properties']['normal_policy']['enum'] == ['geometry', 'target_linear']
    finally:
        service.manager.close()

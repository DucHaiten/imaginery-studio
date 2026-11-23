"""Reuse one completed face admission without changing its independent consumers."""
import copy

import numpy as np
import pytest

from imaginery import actor_normal_correction as correction
from imaginery import face_body_composition as face
from imaginery.actor_surface import evaluate_actor
from imaginery.actors import deform_mesh
from imaginery.authoring_geometry import _read as read_mesh
from imaginery.meshes import active_geometry_parts
from imaginery.snapshot import prepare_snapshot
from test_face_normal_v051 import composed_scene


@pytest.fixture
def scene(tmp_path):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        actor = source['actors']['ribbon-actor']
        binding, _ = correction.bake(actor, source, tmp_path, {
            'actor_id': 'ribbon-actor', 'part_ids': ['fabric'],
            'max_angle_error_degrees': .3})
        actor['normal_correction'] = binding
        source['timeline']['time'] = .437
        yield source, tmp_path
    finally:
        service.manager.close()


def _uncorrected(source, root):
    original = copy.deepcopy(source)
    original['actors']['ribbon-actor'].pop('normal_correction')
    return face.compose_actor_rest(original['actors']['ribbon-actor'], original, root)


def _deform(actor, rest, receipt):
    body = receipt.get('body_sample', {})
    original = actor['rest_mesh']
    return deform_mesh(original['vertices'], original['faces'], actor['rig'], actor['skin'],
        body.get('pose', actor.get('pose')), normals=rest['normals'],
        root_translation=body.get('root_translation', actor.get('root_translation', [0, 0, 0])),
        morph_offsets=np.asarray(rest['vertices']) - np.asarray(original['vertices']))


def _spy_reads(monkeypatch):
    original = face._read
    calls = []

    def counted(*args, **kwargs):
        calls.append((args[0], kwargs.get('_capture_admission', False)))
        return original(*args, **kwargs)

    monkeypatch.setattr(face, '_read', counted)
    return calls


def test_one_face_read_matches_full_validation_path_at_keys_and_interiors(scene, monkeypatch):
    source, root = scene
    calls = _spy_reads(monkeypatch)
    untouched = copy.deepcopy(source)
    for seconds in (0., .173, .437, 1., 1.669, 2., 2.4):
        staged = copy.deepcopy(source)
        staged['timeline']['time'] = seconds
        actor = staged['actors']['ribbon-actor']
        calls.clear()
        before, before_receipt = _uncorrected(staged, root)
        expected, expected_receipt = correction.apply(actor, before, staged, root)
        assert len(calls) == 2 and not any(capture for _, capture in calls)
        calls.clear()
        actual, receipt = face.compose_actor_rest(actor, staged, root)
        assert len(calls) == 1 and calls[0] == (actor, True)
        assert actual == expected
        assert np.asarray(actual['normals']).tobytes() == np.asarray(expected['normals']).tobytes()
        assert receipt['normal_correction'] == expected_receipt
        assert receipt['body_sample'] == before_receipt['body_sample']
        assert _deform(actor, actual, receipt) == _deform(actor, expected, before_receipt)
    assert source == untouched


def test_surface_consumer_keeps_its_own_admission_and_exact_prepared_arrays(scene, monkeypatch):
    source, root = scene
    actor = source['actors']['ribbon-actor']
    before, body = _uncorrected(source, root)
    expected, _ = correction.apply(actor, before, source, root)
    posed = _deform(actor, expected, body)
    calls = _spy_reads(monkeypatch)
    prepared = prepare_snapshot(source, root, time=source['timeline']['time'])
    # The actor producer and independent material-surface consumer each admit
    # the face once. There is no cross-call or persistent admission cache.
    assert len(calls) == 2 and all(capture for _, capture in calls)
    entity = next(row for row in prepared['entities'] if row['id'] == actor['entity_id'])
    for part in active_geometry_parts(entity):
        arrays = read_mesh(part, root)
        corners = np.asarray(part['actor_surface']['rest_vertex_indices'])
        for name in ('vertices', 'normals'):
            expected_rows = np.asarray(posed[name], dtype=np.float32)[corners]
            assert arrays[name].tobytes() == expected_rows.tobytes()
    calls.clear()
    assert evaluate_actor(actor, source, root) == posed
    assert len(calls) == 1 and calls[0] == (actor, True)


@pytest.mark.parametrize('tamper', [
    'missing', 'actor_copy', 'binding_copy', 'arrays_copy', 'changed_array',
    'changed_normal_array', 'replaced_array', 'changed_actor', 'root', 'face_bytes',
])
def test_admission_cannot_authorize_foreign_changed_or_unvalidated_inputs(scene, tamper):
    source, root = scene
    actor = source['actors']['ribbon-actor']
    rest, _ = _uncorrected(source, root)
    binding, arrays, admission = face._read(actor, root, _capture_admission=True)
    if tamper == 'missing':
        admission = None
    elif tamper == 'actor_copy':
        actor = copy.deepcopy(actor)
    elif tamper == 'binding_copy':
        binding = copy.deepcopy(binding)
    elif tamper == 'arrays_copy':
        arrays = copy.deepcopy(arrays)
    elif tamper == 'changed_array':
        arrays['weights'][1, 0] += .01
    elif tamper == 'changed_normal_array':
        arrays['target_normals']['deltas'][0, 0, 0] += .01
    elif tamper == 'replaced_array':
        arrays['weights'] = arrays['weights'].copy()
    elif tamper == 'changed_actor':
        actor['pose'] = {'joint_0': {'euler_deg': [1., 0., 0.]}}
    elif tamper == 'root':
        root = root / 'different-project'
    elif tamper == 'face_bytes':
        path = root / binding['deformation']['path']
        path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='Facial admission'):
        correction._apply_admitted(actor, rest, source, root, binding, arrays, admission)


def test_admission_is_one_use_and_issued_only_after_successful_read(scene):
    source, root = scene
    actor = source['actors']['ribbon-actor']
    rest, _ = _uncorrected(source, root)
    binding, arrays, admission = face._read(actor, root, _capture_admission=True)
    with pytest.raises(ValueError, match='only be issued'):
        face._FaceReadAdmission(object(), actor, binding, arrays, root)
    expected, _ = correction.apply(actor, rest, source, root)
    actual, _ = correction._apply_admitted(actor, rest, source, root, binding, arrays, admission)
    assert actual == expected
    with pytest.raises(ValueError, match='already consumed'):
        correction._apply_admitted(actor, rest, source, root, binding, arrays, admission)


@pytest.mark.parametrize('tamper,match', [
    ('binding', 'binding identity changed'),
    ('source', 'source inputs changed'),
    ('face_binding', 'normal basis'),
    ('face_payload', 'deformation bytes changed'),
    ('correction_payload', 'payload.*bytes changed'),
])
def test_full_read_apply_and_compose_keep_dependency_and_payload_rejection(scene, tamper, match):
    source, root = scene
    actor = source['actors']['ribbon-actor']
    rest, _ = _uncorrected(source, root)
    if tamper == 'binding':
        actor['normal_correction']['sample_count'] += 1
    elif tamper == 'source':
        actor['pose'] = {'joint_0': {'euler_deg': [1., 0., 0.]}}
    elif tamper == 'face_binding':
        actor['facial_composition']['normal_basis']['base_sha256'] = '0' * 64
    else:
        key = 'facial_composition' if tamper == 'face_payload' else 'normal_correction'
        path = root / actor[key]['deformation']['path']
        path.write_bytes(path.read_bytes() + b'changed')
    for operation in (
        lambda: correction.read(actor, root),
        lambda: correction.apply(actor, rest, source, root),
        lambda: face.compose_actor_rest(actor, source, root),
    ):
        with pytest.raises(ValueError, match=match):
            operation()

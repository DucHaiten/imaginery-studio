"""Posed surface directions, preserved ownership and rejected stale tracks."""
import copy
import hashlib
from pathlib import Path

import numpy as np
import pytest

from imaginery.actor_normal_correction import (
    _binding_identity, _solve, apply, bake, read,
)
from imaginery.actors import deform_mesh
from imaginery.face_body_composition import compose_actor_rest
from imaginery.provenance import freeze_source
from test_face_normal_v051 import composed_scene


def _posed(source, root, seconds):
    staged = copy.deepcopy(source); staged['timeline']['time'] = seconds
    actor = staged['actors']['ribbon-actor']
    rest, receipt = compose_actor_rest(actor, staged, root)
    body = receipt.get('body_sample', {})
    observed = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'],
        actor['rig'], actor['skin'], body.get('pose', actor.get('pose')),
        normals=rest['normals'], root_translation=body.get('root_translation', [0, 0, 0]),
        morph_offsets=np.asarray(rest['vertices']) - np.asarray(actor['rest_mesh']['vertices']))
    return rest, receipt, observed


def _area(vertices, faces):
    v = np.asarray(vertices); f = np.asarray(faces)
    tri = v[f]; weighted = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal = np.zeros_like(v)
    for row, vector in zip(f, weighted):
        for index in row:
            normal[index] += vector
    return normal / np.linalg.norm(normal, axis=1, keepdims=True)


def _angular(a, b):
    a = np.asarray(a); b = np.asarray(b)
    return np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b), axis=-1),
                                np.einsum('...i,...i->...', a, b)))


@pytest.fixture
def scene(tmp_path):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        yield service, source, tmp_path
    finally:
        service.manager.close()


def _baked(source, root, **options):
    actor = source['actors']['ribbon-actor']
    return bake(actor, source, root, {'actor_id': 'ribbon-actor', 'part_ids': ['fabric'], **options})


def test_adaptive_track_corrects_variable_skin_surface_and_preserves_other_parts(scene):
    _, source, root = scene; original = copy.deepcopy(source)
    binding, report = _baked(source, root, max_angle_error_degrees=.3)
    assert source == original
    assert report['source_mutated'] is False and report['continuous_time_proven'] is False
    assert report['sample_count'] > 3
    source['actors']['ribbon-actor']['normal_correction'] = binding
    retained, arrays = read(source['actors']['ribbon-actor'], root)
    assert retained == binding
    assert np.all(arrays['deltas'][:, ~arrays['owned']] == 0)
    original_error = 0.
    # Independent times differ from the baker's quarter/mid/three-quarter
    # observations and exercise the consumer path, not only saved metadata.
    for time in (0., .173, .437, .789, 1., 1.277, 1.669, 2., 2.4):
        prior, _, baseline = _posed(original, root, time)
        current, receipt, observed = _posed(source, root, time)
        assert {key: value for key, value in current.items() if key != 'normals'} == {
            key: value for key, value in prior.items() if key != 'normals'}
        assert observed['vertices'] == baseline['vertices']
        assert observed['faces'] == baseline['faces']
        owned = arrays['owned']; normals = np.asarray(observed['normals'])
        assert np.array_equal(normals[~owned], np.asarray(baseline['normals'])[~owned])
        target = _area(observed['vertices'], observed['faces'])
        assert _angular(normals[owned], target[owned]).max() <= .3
        original_error = max(original_error, float(_angular(np.asarray(baseline['normals'])[owned], target[owned]).max()))
        assert receipt['normal_correction']['protected_normal_delta_max'] == 0
    assert original_error > 2
    assert source['actors']['ribbon-actor']['rest_mesh'] == original['actors']['ribbon-actor']['rest_mesh']


def test_body_clock_can_continue_after_facial_end(scene):
    _, source, root = scene
    actor = source['actors']['ribbon-actor']; motion = actor['motions']['bend']
    motion['frames'][-1]['time'] = 3.
    binding, report = _baked(source, root)
    assert binding['end_seconds'] == 3.
    assert 2. in report['source_clock_seconds'] and 3. in report['source_clock_seconds']
    actor['normal_correction'] = binding
    _, arrays = read(actor, root)
    for time in (2.1, 2.47, 2.9, 3.3):
        _, _, actual = _posed(source, root, time)
        target = _area(actual['vertices'], actual['faces'])
        assert _angular(np.asarray(actual['normals'])[arrays['owned']], target[arrays['owned']]).max() <= .5


def test_failed_sample_cap_keeps_source_and_creates_no_track(scene):
    _, source, root = scene; original = copy.deepcopy(source)
    with pytest.raises(ValueError, match='max_samples'):
        _baked(source, root, max_angle_error_degrees=.0001, max_samples=3)
    assert source == original
    assert not (root / 'geometry' / 'actor_normal_correction').exists()


@pytest.mark.parametrize('kind', ['skin', 'static_pose', 'root_translation', 'motion', 'source_normal'])
def test_source_changes_require_an_explicit_rebake(scene, kind):
    _, source, root = scene
    binding, _ = _baked(source, root); actor = source['actors']['ribbon-actor']
    actor['normal_correction'] = binding
    if kind == 'skin':
        actor['skin']['weights'][0] = [.5, .5, 0., 0.]
    elif kind == 'static_pose':
        actor['pose'] = {'joint_0': {'euler_deg': [1., 0., 0.]}}
    elif kind == 'root_translation':
        actor['root_translation'] = [0., .02, 0.]
    elif kind == 'motion':
        actor['motions']['bend']['frames'][1]['pose']['joint_0']['euler_deg'][0] += 1
    else:
        actor['rest_mesh']['normals'][0] = [.1, -.9, 0.]
    with pytest.raises(ValueError, match='changed|stale|normal'):
        read(actor, root)


def test_payload_corruption_and_rehashed_outside_ownership_are_rejected(scene):
    _, source, root = scene
    binding, _ = _baked(source, root); actor = source['actors']['ribbon-actor']; actor['normal_correction'] = binding
    _, arrays = read(actor, root); path = root / binding['deformation']['path']; original = path.read_bytes()
    path.write_bytes(original + b'corrupt')
    with pytest.raises(ValueError, match='bytes changed'):
        read(actor, root)
    path.write_bytes(original)
    unowned = int(np.flatnonzero(~arrays['owned'])[0]); arrays['deltas'][0, unowned, 0] = .01
    forged = root / 'forged-correction.npz'; np.savez_compressed(forged, **arrays)
    binding['deformation'] = {'path': forged.name, 'sha256': hashlib.sha256(forged.read_bytes()).hexdigest()}
    binding['identity'] = _binding_identity(binding)
    with pytest.raises(ValueError, match='protected ownership'):
        read(actor, root)


def test_ownership_cannot_be_relabelled_without_matching_support(scene):
    _, source, root = scene
    binding, _ = _baked(source, root); actor = source['actors']['ribbon-actor']; actor['normal_correction'] = binding
    binding['part_ids'] = ['unpainted-trim']; binding['identity'] = _binding_identity(binding)
    with pytest.raises(ValueError, match='protected ownership'):
        read(actor, root)


def test_portable_relocation_keeps_semantic_binding_and_actual_normal_replay(scene):
    _, source, root = scene
    binding, _ = _baked(source, root); source['actors']['ribbon-actor']['normal_correction'] = binding
    _, before = read(source['actors']['ribbon-actor'], root)
    destination = root / 'relocated'; captured = freeze_source(source, root, destination / 'input')
    actor = captured['source']['actors']['ribbon-actor']; changed, after = read(actor, destination)
    assert changed['identity'] == binding['identity']
    assert changed['deformation']['path'] != binding['deformation']['path']
    for key in before:
        assert np.array_equal(before[key], after[key])
    for time in (.43, 1.37):
        a, _, _ = _posed(source, root, time)
        b, _, _ = _posed(captured['source'], destination, time)
        assert a == b


@pytest.mark.parametrize('field,value,match', [
    ('loop', True, 'looping'), ('start_seconds', .1, 'start_seconds'),
    ('normal_policy', 'geometry', 'target_linear'),
])
def test_unsupported_clock_and_normal_representation_are_explicit(scene, field, value, match):
    _, source, root = scene
    source['actors']['ribbon-actor']['facial_composition'][field] = value
    with pytest.raises(ValueError, match=match):
        _baked(source, root)


def test_nonfinite_and_singular_skin_direction_solves_are_rejected():
    normals = np.array([[0., 0., 1.]])
    for matrix in [np.zeros((1, 3, 3)), np.array([np.diag([1., 1., .00000001])])]:
        with pytest.raises(ValueError, match='singular'):
            _solve(matrix, normals, normals)
    with pytest.raises(ValueError, match='nonfinite|zero'):
        _solve(np.eye(3)[None], normals, np.zeros_like(normals))


def test_apply_rejects_negative_or_nonfinite_time(scene):
    _, source, root = scene
    binding, _ = _baked(source, root); actor = source['actors']['ribbon-actor']; actor['normal_correction'] = binding
    for time in (-.1, float('nan'), float('inf')):
        with pytest.raises(ValueError, match='finite nonnegative'):
            apply(actor, actor['rest_mesh'], {'timeline': {'time': time}}, root)

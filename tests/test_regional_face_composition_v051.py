"""Regional backend integration on real retained oral/body composition.

The ocular backend is a dispatch spy here, not an anatomical eye fixture.
Its geometry, articulation and exported motion have separate native checks.
"""
import copy
import sys
import types

import numpy as np
import pytest

from imaginery.assets import export_glb
from imaginery.face_body_composition import (
    _read as read_composition, _sample, author_actor_face_clip, compose_actor_rest,
)
from imaginery.oral_region import VISEMES, validate_oral_binding
from imaginery.snapshot import prepare_snapshot
from test_oral_region_v051 import oral_scene


@pytest.fixture
def regional_scene(tmp_path, monkeypatch):
    service, _, original, _ = oral_scene(tmp_path)
    source = copy.deepcopy(original); actor = source['actors']['ribbon-actor']
    _, arrays = read_composition(actor, tmp_path)
    actor['ocular_region'] = {'id': 'ocular-dispatch-spy-v1', 'channel_names': ['blink_left_01']}
    calls = {'validation': [], 'application': [], 'export': []}
    backend = types.ModuleType('imaginery.ocular_region')

    def validate_ocular_binding(actor, root):
        binding = actor['ocular_region']
        calls['validation'].append(binding['id'])
        if binding.get('invalid'):
            raise ValueError('Ocular dispatch source is invalid')
        return binding, {}

    def control_binding(actor, root, names, basis):
        binding, _ = validate_ocular_binding(actor, root)
        if any(name not in VISEMES and name not in binding['channel_names'] for name in names):
            raise ValueError('Ocular channel is not declared by the retained source')
        if not set(names).intersection(binding['channel_names']):
            return None
        return {'schema': 'imaginery.test-ocular-dispatch.v1', 'ocular_binding_id': binding['id'],
                'names': list(names), 'channel_names': list(binding['channel_names'])}

    def validate_control(actor, root, control, arrays):
        if control != control_binding(actor, root, control['names'], arrays['basis']):
            raise ValueError('Ocular dispatch control changed')
        return control

    def apply_control(actor, control, weights, body_sample=None):
        sample = copy.deepcopy(body_sample or {'pose': actor.get('pose', {}),
                                               'root_translation': actor.get('root_translation', [0, 0, 0])})
        calls['application'].append({'weights': np.asarray(weights).copy(), 'sample': copy.deepcopy(sample)})
        angle = float(weights[control['names'].index('blink_left_01')]) * 12.
        return sample, {'dispatch_probe_deg': angle}

    def export_control(builder, actor, animation, mesh_node_index, conversion, times, weights):
        # The spy confirms that export receives the same actual clip and clock
        # after oral articulation has been attached to the animated GLB.
        calls['export'].append({'times': np.asarray(times).copy(), 'weights': np.asarray(weights).copy(),
                                'has_oral_control': 'imaginery_oral_control' in animation.get('extras', {})})
        animation.setdefault('extras', {})['ocular_dispatch_probe'] = True

    backend.validate_ocular_binding = validate_ocular_binding
    backend.control_binding = control_binding
    backend.validate_control = validate_control
    backend.apply_control = apply_control
    backend.export_control = export_control
    monkeypatch.setitem(sys.modules, backend.__name__, backend)
    names = ['open', 'round', 'blink_left_01']
    basis = np.concatenate([arrays['basis'], np.zeros_like(arrays['basis'][:1])])
    weights = np.column_stack([arrays['weights'], [0., 1., .25, 0.]])

    def author(selected=None, selected_names=None):
        selected = source if selected is None else selected
        current = selected['actors']['ribbon-actor']; rest = current['rest_mesh']
        rig = {'entity_id': current['entity_id'], 'vertices': np.asarray(rest['vertices']),
               'faces': np.asarray(rest['faces']), 'active': arrays['active'], 'parts': rest['parts'],
               'world_transform': np.eye(4), 'inferred_anchors': [],
               'oral_region': validate_oral_binding(current, tmp_path),
               'ocular_region': (current['ocular_region'], {})}
        return author_actor_face_clip(selected, rig, arrays['times'], basis, weights,
            names if selected_names is None else selected_names, tmp_path,
            {'method': 'regional dispatch fixture; no anatomical qualification'},
            {'actor_id': 'ribbon-actor', 'body_motion_id': 'bend', 'normal_policy': 'target_linear'})

    try:
        yield tmp_path, service, source, arrays, author, calls
    finally:
        service.manager.close()


def test_authoring_native_sampling_and_glb_export_keep_both_regional_owners(regional_scene):
    root, service, before, original_arrays, author, calls = regional_scene
    unchanged = copy.deepcopy(before)
    result = author(); source = result['source']; actor = source['actors']['ribbon-actor']
    binding, arrays = read_composition(actor, root)
    assert binding['ocular_control'] == result['result']['ocular_control']
    assert binding['oral_control']['angles_deg'] == [18., 9., 0.]
    assert binding['oral_control']['channel_owners'] == {
        'open': 'oral', 'round': 'oral', 'blink_left_01': 'ocular'}
    assert binding['oral_control']['ocular_binding_id'] == actor['ocular_region']['id']
    for time in (.17, .43, .7, .91, 1.3, 1.69):
        staged = copy.deepcopy(source); staged['timeline']['time'] = time
        _, receipt = compose_actor_rest(actor, staged, root)
        expected, local = _sample(binding, arrays, time)
        assert np.array_equal(calls['application'][-1]['weights'], expected)
        assert calls['application'][-1]['sample'] == receipt['body_sample']
        assert receipt['body_sample']['pose']['test-jaw']['euler_deg'] == [receipt['oral_control']['angle_deg'], 0., 0.]
        assert 'joint_0' in receipt['body_sample']['pose']
        assert receipt['local_time_seconds'] == local
        prior, _ = _sample(binding, original_arrays, time)
        assert receipt['oral_control']['angle_deg'] == float(np.dot(prior, [18., 9.]))
        assert receipt['ocular_control']['angles_deg']['dispatch_probe_deg'] == float(expected[2]) * 12.
    snapshot = prepare_snapshot(source, root, time=.43)
    output = root / 'regional-dispatch.glb'
    export_glb(snapshot, root, output, export_mode='animated', source_snapshot=source)
    assert output.is_file() and output.stat().st_size > 0
    assert len(calls['export']) == 1
    assert calls['export'][0]['has_oral_control'] is True
    assert np.array_equal(calls['export'][0]['times'], arrays['times'])
    assert np.array_equal(calls['export'][0]['weights'], arrays['weights'])
    assert before == unchanged
    assert 'ocular_region' not in service.store.snapshot()['actors']['ribbon-actor']


def test_orphaned_ocular_control_is_rejected_before_sampling(regional_scene):
    root, _, _, _, author, _ = regional_scene
    source = author()['source']; actor = source['actors']['ribbon-actor']
    actor.pop('ocular_region')
    with pytest.raises(ValueError, match='ocular control lost its retained ocular owner'):
        read_composition(actor, root)


@pytest.mark.parametrize('removed', ['ocular_control', 'oral_control'])
def test_a_mixed_clip_cannot_silently_drop_one_regional_controller(regional_scene, removed):
    root, _, _, _, author, _ = regional_scene
    source = author()['source']; actor = source['actors']['ribbon-actor']
    binding = actor['facial_composition']; record = source['face_performances'][binding['performance_id']]
    binding.pop(removed); record.pop(removed)
    with pytest.raises(ValueError, match='Regional facial composition lost its retained'):
        prepare_snapshot(source, root, time=.43)


def test_invalid_ocular_source_is_rejected_before_oral_control_validation(regional_scene, monkeypatch):
    root, _, _, _, author, _ = regional_scene
    source = author()['source']; actor = source['actors']['ribbon-actor']
    actor['ocular_region']['invalid'] = True
    import imaginery.oral_region as oral
    called = []
    def unexpected_oral_validation(*args, **kwargs):
        called.append(True)
        raise AssertionError('Oral validation ran before the invalid ocular owner was rejected')
    monkeypatch.setattr(oral, 'validate_control', unexpected_oral_validation)
    with pytest.raises(ValueError, match='Ocular dispatch source is invalid'):
        read_composition(actor, root)
    assert not called


def test_changed_ocular_owner_gets_a_new_performance_identity_and_keeps_prior_record(regional_scene):
    _, _, _, _, author, _ = regional_scene
    first = author(); first_id = first['result']['id']
    selected = copy.deepcopy(first['source']); previous = copy.deepcopy(selected['face_performances'][first_id])
    selected['actors']['ribbon-actor']['ocular_region']['id'] = 'ocular-dispatch-spy-v2'
    second = author(selected)
    assert second['result']['id'] != first_id
    assert second['source']['face_performances'][first_id] == previous
    assert first['source']['actors']['ribbon-actor']['ocular_region']['id'] == 'ocular-dispatch-spy-v1'


def test_unknown_regional_channel_rejects_before_deformation_storage(regional_scene):
    root, service, before, _, author, _ = regional_scene
    folder = root / 'geometry' / 'face_body_composition'
    children = sorted(path.name for path in folder.iterdir())
    current = service.store.snapshot(); original = copy.deepcopy(before)
    with pytest.raises(ValueError, match='not declared by the retained source'):
        author(selected_names=['open', 'round', 'unowned_blink'])
    assert sorted(path.name for path in folder.iterdir()) == children
    assert before == original
    assert service.store.snapshot() == current

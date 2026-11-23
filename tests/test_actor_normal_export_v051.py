"""Owned normal-only tracks retain real skin/morph geometry and GLB consumers."""
import copy

import numpy as np
import pytest
from pygltflib import GLTF2

from imaginery.assets import export_glb
from imaginery.snapshot import prepare_snapshot
from test_face_normal_v051 import composed_scene
from test_face_normal_consumer_v051 import consumer, _replace_accessor


@pytest.fixture(scope='module')
def corrected(tmp_path_factory):
    from imaginery.actor_normal_correction import bake, read
    root = tmp_path_factory.mktemp('actor-normal-export')
    service, original, _, _ = composed_scene(root, policy='target_linear')
    try:
        source = copy.deepcopy(original); actor = source['actors']['ribbon-actor']
        binding, measurement = bake(actor, source, root,
            {'part_ids': ['fabric'], 'max_angle_error_degrees': .25, 'max_samples': 128})
        actor['normal_correction'] = binding
        _, arrays = read(actor, root)
        times = sorted(set([0., .173, .317, .843, 1., 1.37, 1.891, 2.,
                            *[float(t) for t in arrays['times']]]))
        samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(source, root, time=time)} for time in times]
        original_samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(original, root, time=time)} for time in times]
        before_path = root / 'original.glb'; path = root / 'corrected.glb'
        export_glb(original_samples[0]['snapshot'], root, before_path, export_mode='animated', source_snapshot=original)
        export_glb(samples[0]['snapshot'], root, path, export_mode='animated', source_snapshot=source)
        assert {key: value for key, value in actor.items() if key != 'normal_correction'} == original['actors']['ribbon-actor']
        assert {key: value for key, value in source.items() if key != 'actors'} == {key: value for key, value in original.items() if key != 'actors'}
        return {'root': root, 'source': source, 'original': original, 'samples': samples,
                'original_samples': original_samples, 'path': path, 'before_path': before_path,
                'arrays': arrays, 'binding': binding, 'measurement': measurement}
    finally:
        service.manager.close()


def _actor_mesh(gltf):
    index = next(i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_entity_id') == 'ribbon')
    return index, gltf.meshes[gltf.nodes[index].mesh]


def _facial_count(corrected):
    binding = corrected['source']['actors']['ribbon-actor']['facial_composition']
    with np.load(corrected['root'] / binding['deformation']['path'], allow_pickle=False) as data:
        return len(data['basis'])


def _write_report(corrected, gltf, path):
    gltf.save_binary(str(path))
    return consumer.compare_glb(corrected['source'], corrected['samples'], corrected['root'], path)


def test_correction_glb_matches_actual_native_keys_and_interval_interiors(corrected):
    report = consumer.compare_glb(corrected['source'], corrected['samples'], corrected['root'], corrected['path'])
    assert report['passed'], report
    assert all(report['checks'][key] for key in ('endpoint_samples', 'off_key_samples',
        'normal_correction_source_support', 'normal_correction_shared_clock_exact',
        'normal_correction_target_bytes_exact', 'protected_correction_deltas_exact',
        'protected_morph_deltas_exact', 'all_sampled_corners'))
    assert report['normal_correction']['normal_only_targets'] == len(corrected['arrays']['times'])
    assert max(part['normal_component_max'] for sample in report['samples'] for part in sample['parts']) <= .000002
    assert max(part['position_max_m'] for sample in report['samples'] for part in sample['parts']) <= .000001


def test_original_geometry_skin_uv_morphs_and_joint_sampler_bytes_stay_exact(corrected):
    before, after = [GLTF2().load(str(corrected[key])) for key in ('before_path', 'path')]
    _, old_mesh = _actor_mesh(before); _, new_mesh = _actor_mesh(after)
    for old, new in zip(old_mesh.primitives, new_mesh.primitives):
        assert old.extras == new.extras
        for semantic in ('POSITION', 'NORMAL', 'TEXCOORD_0', 'JOINTS_0', 'WEIGHTS_0'):
            assert np.array_equal(consumer._accessor(before, consumer._attribute(old.attributes, semantic)),
                                  consumer._accessor(after, consumer._attribute(new.attributes, semantic)))
        assert np.array_equal(consumer._accessor(before, old.indices), consumer._accessor(after, new.indices))
        for old_target, new_target in zip(old.targets, new.targets):
            for semantic in ('POSITION', 'NORMAL'):
                assert np.array_equal(consumer._accessor(before, consumer._attribute(old_target, semantic)),
                                      consumer._accessor(after, consumer._attribute(new_target, semantic)))
        assert all({key for key, value in target.items() if value is not None} == {'NORMAL'}
                   for target in new.targets[len(old.targets):])
    old_channels = [channel for channel in before.animations[0].channels if channel.target.path != 'weights']
    new_channels = [channel for channel in after.animations[0].channels if channel.target.path != 'weights']
    assert len(old_channels) == len(new_channels)
    for old, new in zip(old_channels, new_channels):
        assert old.target == new.target
        a = before.animations[0].samplers[old.sampler]; b = after.animations[0].samplers[new.sampler]
        assert a.interpolation == b.interpolation
        assert np.array_equal(consumer._accessor(before, a.input), consumer._accessor(after, b.input))
        assert np.array_equal(consumer._accessor(before, a.output), consumer._accessor(after, b.output))


def test_actual_native_geometry_and_unowned_manual_normals_are_unchanged(corrected):
    changed = False
    for old_sample, new_sample in zip(corrected['original_samples'], corrected['samples']):
        old = next(e for e in old_sample['snapshot']['entities'] if e['id'] == 'ribbon')
        new = next(e for e in new_sample['snapshot']['entities'] if e['id'] == 'ribbon')
        for before, after in zip(consumer._parts(old), consumer._parts(new)):
            op, of, on, ouv = consumer._native_arrays(before, corrected['root'])
            np_, nf, nn, nuv = consumer._native_arrays(after, corrected['root'])
            assert np.array_equal(op, np_) and np.array_equal(of, nf) and np.array_equal(ouv, nuv)
            if after['id'] == 'unpainted-trim':
                assert np.array_equal(on, nn)
            else:
                changed |= bool(np.max(np.abs(on - nn)) > .001)
    assert changed


def test_correction_spans_longer_body_clock_while_facial_weights_hold(corrected, tmp_path):
    from imaginery.actor_normal_correction import bake
    source = copy.deepcopy(corrected['original']); actor = source['actors']['ribbon-actor']
    actor['motions']['bend']['frames'].append({'time': 3., 'pose': {
        'joint_0': {'euler_deg': [3, 5, 6]}, 'joint_1': {'euler_deg': [8, -4, 12]}},
        'root_translation': [.01, .02, 0.]})
    binding, _ = bake(actor, source, corrected['root'],
        {'part_ids': ['fabric'], 'max_angle_error_degrees': .25, 'max_samples': 128})
    actor['normal_correction'] = binding
    assert binding['end_seconds'] == 3.
    samples = [{'time_seconds': time, 'snapshot': prepare_snapshot(source, corrected['root'], time=time)}
               for time in (0., .317, 1., 1.891, 2., 2.371, 3.)]
    path = tmp_path / 'longer-body.glb'
    export_glb(samples[2]['snapshot'], corrected['root'], path, export_mode='animated', source_snapshot=source)
    report = consumer.compare_glb(source, samples, corrected['root'], path)
    assert report['passed'], report
    gltf = GLTF2().load(str(path)); node_index, mesh = _actor_mesh(gltf)
    channels = consumer._channels(gltf, node_index, len(mesh.weights))
    _, _, times, values = next(row for row in channels if row[1] == 'weights')
    facial_count = _facial_count(corrected)
    last_facial = values[np.flatnonzero(times == 2.)[0], :facial_count]
    assert np.all(values[times >= 2., :facial_count] == last_facial)


@pytest.mark.parametrize('corruption', ['owned_delta', 'protected_delta', 'position_attribute', 'clock', 'ownership'])
def test_correction_corruption_is_rejected_independently(corrected, tmp_path, corruption):
    gltf = GLTF2().load(str(corrected['path'])); node_index, mesh = _actor_mesh(gltf)
    count = _facial_count(corrected)
    if corruption in ('owned_delta', 'protected_delta'):
        primitive = mesh.primitives[0 if corruption == 'owned_delta' else 1]
        index = consumer._attribute(primitive.targets[count], 'NORMAL')
        values = consumer._accessor(gltf, index); values[0, 0] += .1
        _replace_accessor(gltf, index, values)
    elif corruption == 'position_attribute':
        target = mesh.primitives[0].targets[count]
        target['POSITION'] = target['NORMAL']
    elif corruption == 'clock':
        animation = gltf.animations[0]
        channel = next(channel for channel in animation.channels if channel.target.path == 'weights')
        sampler = animation.samplers[channel.sampler]
        values = consumer._accessor(gltf, sampler.output)
        values[count, 0] += .125
        _replace_accessor(gltf, sampler.output, values)
    else:
        mesh.extras['imaginery_normal_correction']['part_ids'] = ['unpainted-trim']
    report = _write_report(corrected, gltf, tmp_path / (corruption + '.glb'))
    assert not report['passed'] and not report['samples'], report
    assert any('normal correction' in failure['reason'] for failure in report['failures'])

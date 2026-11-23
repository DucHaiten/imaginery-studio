"""A declared ocular channel must not change the retained oral clock or owner.

These tests exercise the oral side of regional composition. The small ocular
owner record supplies this layer's identity and channel-name contract; full
ocular geometry validation belongs to the composed caller.
"""
import copy

import numpy as np
import pytest

from imaginery.assets import _GLB
from imaginery.face_body_composition import _read as read_composition, _sample
from imaginery.oral_region import (
    CONTROL_SCHEMA, apply_control, control_binding, export_control, validate_control,
)
from test_oral_region_v051 import oral_scene


@pytest.fixture
def oral_clock(tmp_path):
    service, _, source, _ = oral_scene(tmp_path)
    try:
        actor = source['actors']['ribbon-actor']
        binding, arrays = read_composition(actor, tmp_path)
        yield tmp_path, actor, binding, arrays
    finally:
        service.manager.close()


def regional_clock(actor, arrays):
    actor = copy.deepcopy(actor)
    actor['ocular_region'] = {'id': 'retained-ocular-test-owner',
                             'channel_names': ['blink_left', 'look_right']}
    names = ['open', 'blink_left', 'round', 'look_right']
    owners = dict(zip(names, ['oral', 'ocular', 'oral', 'ocular']))
    # Ocular motion lives outside the rigid oral parts. Geometry and full eye
    # binding are verified elsewhere; this fixture isolates the shared clock.
    basis = np.zeros((4, *arrays['basis'].shape[1:]))
    basis[[0, 2]] = arrays['basis']
    vertex = int(np.flatnonzero(arrays['active'])[0])
    basis[1, vertex, 0] = .002
    basis[3, vertex, 1] = .001
    weights = np.zeros((len(arrays['times']), 4))
    weights[:, [0, 2]] = arrays['weights']
    weights[:, 1] = [0., 1., .25, 0.]
    weights[:, 3] = [0., -.7, .8, 0.]
    mixed = {**arrays, 'basis': basis, 'weights': weights}
    return actor, names, owners, mixed


def exported_jaw(actor, control, times, weights):
    builder = _GLB()
    builder.doc['nodes'] = [{'skin': 0}, {'extras': {'imaginery_joint_id': control['joint_id']}}]
    builder.doc['skins'] = [{'joints': [1]}]
    animation = {'channels': [], 'samplers': []}
    actor = copy.deepcopy(actor)
    actor['facial_composition']['oral_control'] = control
    export_control(builder, actor, animation, 0, np.eye(3), times, weights)
    return builder, animation


def test_legacy_viseme_control_and_arithmetic_are_unchanged(oral_clock):
    root, actor, binding, arrays = oral_clock
    actual = control_binding(actor, root, ['open', 'round'], arrays['basis'])
    assert actual == {'schema': CONTROL_SCHEMA, 'oral_binding_id': actor['oral_region']['id'],
                     'joint_id': 'test-jaw', 'names': ['open', 'round'], 'angles_deg': [18., 9.]}
    assert validate_control(actor, root, actual, arrays) == binding['oral_control']
    for weights in arrays['weights']:
        _, angle = apply_control(actor, actual, weights)
        assert angle == float(np.dot(weights, [18., 9.]))


def test_explicit_regional_clock_preserves_exact_jaw_samples_and_exported_bytes(oral_clock):
    root, original, binding, arrays = oral_clock
    before = copy.deepcopy(original)
    actor, names, owners, mixed = regional_clock(original, arrays)
    old = binding['oral_control']
    control = control_binding(actor, root, names, mixed['basis'], channel_owners=owners)
    assert control['angles_deg'] == [18., 0., 9., 0.]
    assert control['channel_owners'] == owners
    assert control['ocular_binding_id'] == actor['ocular_region']['id']
    assert validate_control(actor, root, control, mixed) == control
    for time in [-.3, 0., .17, .43, .7, .91, 1.3, 1.69, 2., 2.2]:
        prior, old_local = _sample(binding, arrays, time)
        current, new_local = _sample(binding, mixed, time)
        assert old_local == new_local
        assert np.array_equal(current[[0, 2]], prior)
        body = {'pose': {'joint_0': {'euler_deg': [3., 0., 0.]}},
                'root_translation': [.1, 0., 0.]}
        assert apply_control(actor, control, current, body) == apply_control(original, old, prior, body)
    old_builder, old_animation = exported_jaw(original, old, arrays['times'], arrays['weights'])
    new_builder, new_animation = exported_jaw(actor, control, mixed['times'], mixed['weights'])
    assert bytes(old_builder.binary) == bytes(new_builder.binary)
    assert old_builder.doc['accessors'] == new_builder.doc['accessors']
    assert old_animation['channels'] == new_animation['channels']
    assert old_animation['samplers'] == new_animation['samplers']
    assert new_animation['extras']['imaginery_oral_control'] == control
    assert original == before


def test_unowned_names_do_not_acquire_oral_or_ocular_authority(oral_clock):
    root, original, _, arrays = oral_clock
    actor, names, owners, mixed = regional_clock(original, arrays)
    # An old generic clip still has no oral binding without an explicit map.
    assert control_binding(actor, root, names, mixed['basis']) is None
    names[-1] = 'undeclared_look'; owners.pop('look_right'); owners[names[-1]] = 'ocular'
    with pytest.raises(ValueError, match='matching retained regional owner'):
        control_binding(actor, root, names, mixed['basis'], channel_owners=owners)


@pytest.mark.parametrize('change', ['missing', 'extra', 'unknown_owner', 'oral_claim', 'ocular_claim', 'duplicate'])
def test_regional_map_rejects_missing_ambiguous_and_conflicting_channels(oral_clock, change):
    root, original, _, arrays = oral_clock
    actor, names, owners, mixed = regional_clock(original, arrays)
    if change == 'missing':
        owners.pop('blink_left')
    elif change == 'extra':
        owners['undeclared'] = 'ocular'
    elif change == 'unknown_owner':
        owners['blink_left'] = 'brow'
    elif change == 'oral_claim':
        owners['blink_left'] = 'oral'
    elif change == 'ocular_claim':
        owners['open'] = 'ocular'
    else:
        names[1] = names[0]
    with pytest.raises(ValueError, match='ownership|owner'):
        control_binding(actor, root, names, mixed['basis'], channel_owners=owners)


@pytest.mark.parametrize('change', ['absent', 'new_identity', 'lost_channel', 'empty_identity', 'ambiguous_channels'])
def test_retained_oral_control_rejects_lost_or_changed_ocular_authority(oral_clock, change):
    root, original, _, arrays = oral_clock
    actor, names, owners, mixed = regional_clock(original, arrays)
    control = control_binding(actor, root, names, mixed['basis'], channel_owners=owners)
    if change == 'absent':
        actor.pop('ocular_region')
    elif change == 'new_identity':
        actor['ocular_region']['id'] = 'different-owner'
    elif change == 'lost_channel':
        actor['ocular_region']['channel_names'].remove('blink_left')
    elif change == 'empty_identity':
        actor['ocular_region']['id'] = ''
    else:
        actor['ocular_region']['channel_names'].append('blink_left')
    with pytest.raises(ValueError, match='regional owner|retained oral binding'):
        validate_control(actor, root, control, mixed)


@pytest.mark.parametrize('channel', ['open', 'blink_left', 'look_right'])
def test_all_regional_targets_preserve_rigid_dental_shells(oral_clock, channel):
    root, original, _, arrays = oral_clock
    actor, names, owners, mixed = regional_clock(original, arrays)
    part = next(row for row in actor['rest_mesh']['parts'] if row['id'] == 'oral-upper')
    mixed['basis'][names.index(channel), part['vertex_start'], 0] = .001
    with pytest.raises(ValueError, match='dental shells'):
        control_binding(actor, root, names, mixed['basis'], channel_owners=owners)


@pytest.mark.parametrize('change', ['oral_angle', 'ocular_angle', 'owner_map', 'owner_id'])
def test_changed_regional_control_record_is_rejected(oral_clock, change):
    root, original, _, arrays = oral_clock
    actor, names, owners, mixed = regional_clock(original, arrays)
    control = control_binding(actor, root, names, mixed['basis'], channel_owners=owners)
    if change == 'oral_angle':
        control['angles_deg'][0] = 19.
    elif change == 'ocular_angle':
        control['angles_deg'][1] = .1
    elif change == 'owner_map':
        control['channel_owners']['blink_left'] = 'oral'
    else:
        control['ocular_binding_id'] = 'different-owner'
    with pytest.raises(ValueError, match='ownership|retained oral binding'):
        validate_control(actor, root, control, mixed)

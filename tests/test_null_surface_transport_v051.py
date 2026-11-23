"""Actual point-light transmission through a mask outside the camera ray."""
import copy
import json

import mitsuba as mi
import numpy as np
from PIL import Image
import pytest

from imaginery.renderer import render_snapshot


def fixture():
    return {'schema_version': 1, 'id': 'null-shadow', 'revision': 0,
        'units': 'm', 'up_axis': 'Z', 'seed': 193,
        'entities': [{'id': 'floor', 'kind': 'rectangle', 'params': {'size': [10, 10]}, 'material': 'floor'}],
        'materials': {'floor': {'type': 'diffuse', 'base_color': [.5, .5, .5]},
                      'mask': {'type': 'diffuse', 'base_color': [0, 0, 0], 'opacity': 0}},
        'lights': [{'id': 'point', 'type': 'point', 'position': [0, 0, 2],
                    'color': [1, 1, 1], 'intensity': 3}],
        'environment': {'type': 'constant', 'color': [0, 0, 0], 'strength': 0},
        'camera': {'position': [0, -3, 2], 'target': [0, 0, 0],
                   'up': [0, 0, 1], 'fov': 20, 'profile': 'neutral'},
        'render': {'integrator': 'volpath'}}


def observe(source, root, name, **settings):
    before = copy.deepcopy(source)
    frame = render_snapshot(source, root, root/name,
        {'width': 24, 'height': 24, 'spp': 4, 'batch_spp': 1,
         'max_depth': 2, 'aov': False, 'denoise': False, 'threads': 2, **settings})
    assert source == before
    linear = np.asarray(mi.Bitmap(frame['paths']['linear_exr']))
    assert np.isfinite(linear).all()
    return frame, linear[8:16, 8:16, :3]


def card(source):
    source['entities'].append({'id': 'shadow-card', 'kind': 'rectangle',
        'position': [0, 0, 1], 'params': {'size': [1.5, 1.5]}, 'material': 'mask'})


@pytest.mark.parametrize('mode', ['scalar_zero', 'scalar_half', 'texture_half'])
def test_null_surface_keeps_point_light_visibility_without_any_medium(tmp_path, mode):
    source = fixture()
    # Use the same native integrator and random stream for the radiometric
    # reference. This mask is off all camera/light paths; it is not a blocker.
    source['materials']['offscreen-null'] = {'type': 'diffuse', 'base_color': [0, 0, 0], 'opacity': 0}
    source['entities'].append({'id': 'offscreen-null', 'kind': 'rectangle',
        'position': [100, 100, 1], 'params': {'size': [.01, .01]}, 'material': 'offscreen-null'})
    clear_frame, clear = observe(source, tmp_path, 'clear')
    assert float(clear.mean()) > .05
    card(source)
    if mode == 'texture_half':
        path = tmp_path/'opacity.png'; Image.new('L', (8, 8), 128).save(path)
        source['materials']['mask'].update(opacity=1, textures={'opacity': {
            'path': str(path), 'color_space': 'linear', 'wrap': 'clamp', 'filter': 'bilinear'}})
        transmission = 1-128/255
    else:
        opacity = 0 if mode == 'scalar_zero' else .5
        source['materials']['mask']['opacity'] = opacity
        transmission = 1-opacity
    frame, masked = observe(source, tmp_path, mode)
    report = {'clear_mean': float(clear.mean()), 'masked_mean': float(masked.mean()),
              'expected_transmission': transmission, 'observed_ratio': float(masked.mean()/clear.mean()),
              'clear_selection': clear_frame['scene_audit']['integrator_selection'],
              'mask_selection': frame['scene_audit']['integrator_selection']}
    (tmp_path/'visibility-measurement.json').write_text(json.dumps(report, indent=2)+'\n')
    np.testing.assert_allclose(masked, clear*transmission, rtol=.001, atol=.000001)
    policy = frame['scene_audit']['integrator_selection']
    assert policy['requested'] == policy['native'] == 'volpath'
    assert policy['has_participating_media'] is False
    assert policy['has_null_surfaces'] is True
    assert 'mask' in policy['null_surface_material_ids']


def test_opaque_scene_keeps_existing_fast_path_and_opaque_occlusion(tmp_path):
    source = fixture()
    frame, clear = observe(source, tmp_path, 'unused-mask')
    policy = frame['scene_audit']['integrator_selection']
    assert policy['native'] == 'path' and policy['has_null_surfaces'] is False
    card(source); source['materials']['mask']['opacity'] = 1
    frame, opaque = observe(source, tmp_path, 'opaque-card')
    assert float(opaque.max()) == 0 and float(clear.mean()) > .05
    assert frame['scene_audit']['integrator_selection']['native'] == 'path'


def test_explicit_surface_path_request_is_reported_without_equivalence_claim(tmp_path):
    source = fixture(); card(source)
    frame, _ = observe(source, tmp_path, 'explicit-path', integrator='path')
    policy = frame['scene_audit']['integrator_selection']
    assert policy['requested'] == policy['native'] == 'path'
    assert policy['has_null_surfaces'] is True
    assert 'equivalent' not in policy['reason']


@pytest.mark.parametrize('gap_m', [0.000026, 0.00005, 0.000075])
@pytest.mark.parametrize('receiver', ['rectangle', 'triangle_mesh'])
def test_transparent_contact_layer_keeps_the_real_receiver(tmp_path, gap_m, receiver):
    """Real camera rays must not step through the skin behind a masked card.

    These separations precede the fix and were independently measured on the
    failing character. The control is the same source without the contact card.
    The assertion compares raw physical radiance, not a display-pixel patch.
    """
    source = fixture()
    source['entities'][0]['params']['size'] = [.2, .2]
    source['camera'].update(position=[0, -.03, .2], target=[0, 0, 0], fov=15)
    # A constant emitting receiver makes this an exact camera-hit check;
    # stochastic emitter selection cannot masquerade as a geometry failure.
    source['materials']['floor'] = {'type': 'emissive', 'base_color': [.4, .3, .2]}
    source['lights'] = []
    if receiver == 'triangle_mesh':
        path = tmp_path/'receiver.ply'
        path.write_text('ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\n'
                        'property float y\nproperty float z\nelement face 2\n'
                        'property list uchar int vertex_indices\nend_header\n'
                        '-.1 -.1 0\n.1 -.1 0\n.1 .1 0\n-.1 .1 0\n3 0 1 2\n3 0 2 3\n')
        source['entities'][0].update(kind='mesh', geometry={'path': str(path)})
    source['entities'].append({'id': 'offscreen-null', 'kind': 'rectangle',
        'position': [1, 1, .1], 'params': {'size': [.01, .01]}, 'material': 'mask'})
    clear_frame, clear = observe(source, tmp_path, 'contact-clear')
    source['entities'].append({'id': 'contact-card', 'kind': 'rectangle',
        'position': [0, 0, gap_m], 'params': {'size': [.2, .2]}, 'material': 'mask'})
    masked_frame, masked = observe(source, tmp_path, 'contact-masked')
    assert float(clear.mean()) > .1
    np.testing.assert_allclose(masked, clear, rtol=.0001, atol=.000001)
    audit = masked_frame['scene_audit']
    assert audit['native_null_surface_backend']['surface_offset_unit_roundoffs'] == 16
    assert audit['integrator_selection']['native_plugin'] == 'imaginery_null_volpath'
    (tmp_path/'contact-layer-measurement.json').write_text(json.dumps({
        'gap_m': gap_m, 'receiver': receiver, 'clear_mean': float(clear.mean()),
        'masked_mean': float(masked.mean()), 'maximum_absolute_error': float(np.abs(masked-clear).max()),
        'native_backend': audit['native_null_surface_backend']}, indent=2)+'\n')


def test_near_contact_shadow_mask_still_attenuates_light(tmp_path):
    """The smaller offset must retain opacity on outgoing visibility rays too."""
    from imaginery import renderer
    renderer._native_null_surface_backend()
    # The target is 26 micrometres above the diffuse plane.
    source = fixture()
    source['entities'][0]['params']['size'] = [.2, .2]
    source['camera'].update(position=[0, -.03, .2], target=[0, 0, 0], fov=15)
    source['lights'][0].update(position=[.01, -.02, .15], intensity=.03)
    source['materials']['mask']['opacity'] = .5
    # Offscreen null loads the same native integrator for the unoccluded case.
    source['entities'].append({'id': 'offscreen-null', 'kind': 'rectangle',
        'position': [1, 1, .1], 'params': {'size': [.01, .01]}, 'material': 'mask'})
    # The same card intercepts the camera and direct-light paths. Checking the
    # resulting quarter transmission detects skipping it on either leg.
    source['entities'].append({'id': 'contact-card', 'kind': 'rectangle',
        'position': [0, 0, .000026], 'params': {'size': [.2, .2]}, 'material': 'mask'})
    frame, half = observe(source, tmp_path, 'half-contact', spp=1024)
    source['materials']['mask']['opacity'] = 0
    _, clear = observe(source, tmp_path, 'zero-contact', spp=1024)
    # Two passes through a 50% card: camera->surface and surface->point light.
    ratio = float(half.mean()/clear.mean())
    assert .22 < ratio < .28, ratio
    (tmp_path/'contact-shadow-measurement.json').write_text(json.dumps({
        'gap_m': .000026, 'expected_ratio': .25, 'observed_ratio': ratio,
        'native_backend': frame['scene_audit']['native_null_surface_backend']}, indent=2)+'\n')

"""Independent material charts preserve geometric and metric-paint ownership."""
import copy
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.material_coordinates import (apply_material_coordinates, part_coordinates,
    raster_stroke_masks)
from imaginery.meshes import active_geometry_parts, effective_material_id
from imaginery.provenance import file_sha256, freeze_source
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict
from test_surface_paint_integration_v051 import bound_scene, request as paint_request


def setup_source(root, painted=True):
    source = bound_scene(root, textured=True)
    for texture in source['materials']['default']['textures'].values():
        texture.update(uv_scale=[1, 1], uv_offset=[0, 0], wrap='clamp')
    if painted:
        source = apply_surface_strokes(source, root, [paint_request(source, root)])['source']
    part = active_geometry_parts(source['entities'][0])[0]
    mesh = _read(part, root)
    # A 90-degree rotation and an inset make shader coordinates observably
    # independent of both the geometric positions and original metric UVs.
    metric = np.asarray(mesh['uv'], dtype=float)
    uv = np.column_stack((.1 + .8 * metric[:, 1] / .3,
                          .1 + .8 * (1 - metric[:, 0] / .4)))
    path = root / 'new-material-coordinates.npz'
    np.savez_compressed(path, uv_corners=np.asarray(uv[mesh['faces']], dtype='<f4'))
    operation = {'entity_id': 'instrument', 'part_id': 'panel',
        'expected_mesh_sha256': part['artifact_sha256'],
        'coordinate_file': {'path': path.name, 'sha256': file_sha256(path)}}
    return source, operation


def owned_edit(service, state, action, operations):
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, 'material_coordinates': operations})


def test_public_coordinate_edit_is_owned_idempotent_and_preserves_source(tmp_path):
    source, operation = setup_source(tmp_path)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        before = service.store.snapshot()
        state = service.call('authoring.create', {'producer': 'manual',
            'owned_entity_ids': ['instrument'], 'base_revision': before['revision'], 'action_id': 'coordinate-owner'})
        result = owned_edit(service, state, 'bind-coordinates', [operation])
        assert result['material_coordinate_measurements'][0]['geometry_rig_skin_domain_and_paint_unchanged']
        assert owned_edit(service, state, 'bind-coordinates', [operation])['checkpoint_id'] == result['checkpoint_id']
        with pytest.raises(RevisionConflict):
            owned_edit(service, state, 'stale-change', [operation])
        after = service.store.snapshot()
        assert after['entities'][0]['params'] == before['entities'][0]['params']
        assert after['materials'] == before['materials']
        original_geometry = copy.deepcopy(after['entities'][0]['geometry'])
        original_geometry.pop('material_coordinates')
        assert original_geometry == before['entities'][0]['geometry']
        assert after['entities'][1:] == before['entities'][1:]
        for key in set(before) - {'entities', 'revision'}:
            assert after[key] == before[key]
    finally:
        service.manager.close()


def test_shader_rotation_keeps_mesh_and_metric_stroke_in_place(tmp_path):
    source, operation = setup_source(tmp_path)
    original = _read(active_geometry_parts(source['entities'][0])[0], tmp_path)
    updated = apply_material_coordinates(source, tmp_path, [operation])['source']
    snapshot = prepare_snapshot(updated, tmp_path)
    entity = snapshot['entities'][0]
    part = active_geometry_parts(entity)[0]
    actual = _read(part, tmp_path)
    corners = original['faces'].reshape(-1)
    assert np.array_equal(actual['vertices'], original['vertices'][corners])
    assert np.array_equal(actual['normals'], original['normals'][corners])
    assert np.array_equal(actual['uv'], part_coordinates(updated, tmp_path, 'instrument', 'panel')['uv_corners'].reshape(-1, 2))
    material = snapshot['materials'][effective_material_id(entity, part)]
    rgb = np.asarray(Image.open(tmp_path / material['textures']['base_color']['path']))
    original_rgb = np.asarray(Image.open(tmp_path / 'albedo.png'))
    height, width = rgb.shape[:2]
    y, x = np.mgrid[:height, :width]
    tex_u, tex_v = (x + .5) / width, (y + .5) / height
    # Independent inverse mapping and round-ended polyline distance.
    u = .4 * (1 - (tex_v - .1) / .8)
    v = .3 * (tex_u - .1) / .8
    distance = np.sqrt((u - np.clip(u, .15, .25)) ** 2 + (v - .15) ** 2)
    alpha = np.clip(1 - distance / .025, 0, 1)
    alpha = alpha * alpha * (3 - 2 * alpha)
    expected_mask = alpha > 0
    assert expected_mask.any()
    assert np.array_equal(rgb[~expected_mask], original_rgb[~expected_mask])
    srgb = original_rgb / 255.
    linear = np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)
    blend = linear * (1 - alpha[..., None]) + np.asarray([.9, .02, .01]) * alpha[..., None]
    encoded = np.where(blend <= .0031308, blend * 12.92, 1.055 * blend ** (1 / 2.4) - .055)
    expected = np.clip(np.rint(encoded * 255), 0, 255).astype(np.uint8)
    assert np.max(np.abs(rgb.astype(int) - expected.astype(int))) <= 1
    assert updated['entities'][0]['params'] == source['entities'][0]['params']


def test_conflicting_material_overlap_is_rejected_instead_of_choosing_a_surface():
    uv = np.array([[[.1, .1], [.9, .1], [.1, .9]]] * 2)
    metric = uv.copy(); metric[1, :, 0] += 2
    mapping = {'matrix': [[1, 0], [0, 1]], 'offset': [0, 0], 'tile': [0, 0], 'wrap': 'clamp'}
    stroke = {'stroke_id': 'one-surface', 'uv_path_m': [[.3, .3]], 'radius_m': .15,
              'opacity': 1., 'falloff': 'smoothstep', 'base_color': [1, 0, 0]}
    with pytest.raises(ValueError, match='conflicting paint'):
        raster_stroke_masks({'uv_corners': uv, 'domain_uv_corners': metric}, mapping, [64, 64], [stroke])
    # Repeated ownership of the same surface is representable and does not
    # accumulate a stroke's opacity.
    one = raster_stroke_masks({'uv_corners': uv[:1], 'domain_uv_corners': uv[:1]}, mapping, [64, 64], [stroke])
    two = raster_stroke_masks({'uv_corners': uv, 'domain_uv_corners': uv}, mapping, [64, 64], [stroke])
    assert np.array_equal(one['masks']['one-surface'], two['masks']['one-surface'])


def test_collapsed_chart_rejects_paint_wholly_inside_metric_triangle():
    mapping = {'matrix': [[1, 0], [0, 1]], 'offset': [0, 0], 'tile': [0, 0], 'wrap': 'clamp'}
    stroke = {'stroke_id': 'interior', 'uv_path_m': [[.25, .25]], 'radius_m': .05,
              'opacity': 1., 'falloff': 'smoothstep', 'base_color': [1, 0, 0]}
    coordinate_map = {'uv_corners': np.zeros((1, 3, 2)),
                      'domain_uv_corners': np.array([[[0, 0], [1, 0], [0, 1]]])}
    with pytest.raises(ValueError, match='collapsed material chart'):
        raster_stroke_masks(coordinate_map, mapping, [64, 64], [stroke])


def test_bilinear_filter_cannot_leak_between_distinct_chart_islands():
    # No texel centre is shared, but the two islands are only .2 texels apart.
    quads = [np.array([[a, 0], [b, 0], [b, 7], [a, 7]], dtype=float)
             for a, b in [(0, 3.4), (3.6, 7)]]
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    uv = np.concatenate([(quad[faces] + .5) / 8 for quad in quads])
    metric = np.concatenate([np.array([[0, 0], [1, 0], [1, 1], [0, 1]])[faces],
                             np.array([[3, 0], [4, 0], [4, 1], [3, 1]])[faces]])
    mapping = {'matrix': [[1, 0], [0, 1]], 'offset': [0, 0], 'tile': [0, 0],
               'wrap': 'clamp', 'filter': 'bilinear'}
    stroke = {'stroke_id': 'first-island', 'uv_path_m': [[.5, .5]], 'radius_m': 1.5,
              'opacity': 1., 'falloff': 'smoothstep', 'base_color': [1, 0, 0]}
    with pytest.raises(ValueError, match='filter footprint collision'):
        raster_stroke_masks({'uv_corners': uv, 'domain_uv_corners': metric}, mapping, [8, 8], [stroke])


def test_relocated_coordinate_dependencies_rebuild_identical_shader_and_paint(tmp_path):
    root = tmp_path / 'source'; root.mkdir()
    source, operation = setup_source(root)
    source = apply_material_coordinates(source, root, [operation])['source']
    original = prepare_snapshot(source, root)
    target = tmp_path / 'fresh'; target.mkdir()
    capture = freeze_source(source, root, target / 'input')
    moved = capture['source']
    observed = prepare_snapshot(moved, target)
    assert part_coordinates(source, root, 'instrument', 'panel')['identity'] == part_coordinates(moved, target, 'instrument', 'panel')['identity']
    for snapshot, folder in [(original, root), (observed, target)]:
        part = active_geometry_parts(snapshot['entities'][0])[0]
        material = snapshot['materials'][effective_material_id(snapshot['entities'][0], part)]
        arrays = _read(part, folder)
        pixels = np.asarray(Image.open(folder / material['textures']['base_color']['path']))
        if snapshot is original:
            first_arrays, first_pixels = arrays, pixels
        else:
            for name in ('vertices', 'faces', 'normals', 'uv'):
                assert np.array_equal(first_arrays[name], arrays[name])
            assert np.array_equal(first_pixels, pixels)


@pytest.mark.parametrize('corruption', ['bytes', 'stale_mesh', 'wrong_shape'])
def test_coordinate_admission_rejects_changed_inputs_without_source_changes(tmp_path, corruption):
    source, operation = setup_source(tmp_path, painted=False)
    before = copy.deepcopy(source)
    path = tmp_path / operation['coordinate_file']['path']
    if corruption == 'bytes':
        path.write_bytes(path.read_bytes() + b'changed')
    elif corruption == 'stale_mesh':
        operation['expected_mesh_sha256'] = '0' * 64
    else:
        np.savez_compressed(path, uv_corners=np.zeros((1, 3, 2), dtype=np.float32))
        operation['coordinate_file']['sha256'] = file_sha256(path)
    with pytest.raises(ValueError):
        apply_material_coordinates(source, tmp_path, [operation])
    assert source == before
    assert not (tmp_path / 'geometry' / 'material_coordinates').exists()

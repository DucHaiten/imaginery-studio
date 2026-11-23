"""Measured native correspondence for supported actor-deformed mesh parts."""
import copy
import os
from pathlib import Path

import numpy as np
import pytest

from imaginery import renderer as R
from imaginery.motion_guides import capture_guides
from imaginery.temporal import TemporalReconstructor


def write_mesh(path, height=0, reorder=False):
    vertices = [(-2, -2, 0), (2, -2, 0), (2, 2, height), (-2, 2, 0)]
    faces = [(0, 1, 2), (0, 2, 3)]
    if reorder:
        faces = faces[::-1]
    path.write_text('ply\nformat ascii 1.0\nelement vertex 4\nproperty float x\n'
                    'property float y\nproperty float z\nelement face 2\n'
                    'property list uchar int vertex_indices\nend_header\n' +
                    ''.join(f'{x:.4f} {y:.4f} {z:.4f}\n' for x, y, z in vertices) +
                    ''.join(f'3 {a} {b} {c}\n' for a, b, c in faces))


def fixture(path):
    return {'schema_version': 1, 'id': 'deforming-actor', 'revision': 1,
            'seed': 17, 'units': 'm', 'up_axis': 'Z',
            'entities': [{'id': 'actor', 'kind': 'mesh', 'material': 'surface',
                          'geometry': {'source_entity_id': 'actor',
                                       'deformation': {'backend': 'cpu', 'normal_policy': 'recompute'},
                                       'facial_composition': {'owner': 'native_actor',
                                           'rest_mesh_identity': 'a' * 64, 'rig_identity': 'b' * 64,
                                           'performance_id': 'performance', 'deformation_sha256': 'c' * 64,
                                           'implementation_sha256': 'd' * 64},
                                       'features': {'geometry_operations': [{'operation': 'actor_pose',
                                           'actor_id': 'actor-rig', 'rig_identity': 'b' * 64,
                                           'method': 'linear blend skinning'}]},
                                       'parts': [{'id': 'surface', 'path': str(path),
                                                  'vertex_count': 4, 'triangle_count': 2}]}}],
            'materials': {'surface': {'type': 'diffuse', 'base_color': [.3, .4, .5]}},
            'lights': [], 'environment': {'type': 'constant', 'color': [.2, .2, .2]},
            'camera': {'position': [0, 0, 4], 'target': [0, 0, 0], 'up': [0, 1, 0],
                       'fov': 60, 'near_clip': .1, 'far_clip': 100},
            'render': {'width': 64, 'height': 48, 'spp': 1, 'backend': 'mitsuba',
                       'device': 'cpu', 'integrator': 'path'}}


def pair(tmp_path):
    old, current = tmp_path / 'old.ply', tmp_path / 'current.ply'
    write_mesh(old, 0)
    write_mesh(current, .5)
    return fixture(old), fixture(current)


def test_non_affine_deformation_maps_to_actual_previous_native_surface(tmp_path):
    previous, current = pair(tmp_path)
    saved = copy.deepcopy(current)
    old = capture_guides(previous, None, tmp_path, 64, 48)
    result = capture_guides(current, previous, tmp_path, 64, 48)
    valid = result['motion_valid']
    assert np.count_nonzero(valid) > 1500
    assert len(result['_meta']['deforming_correspondences']) == 1
    mi, _ = R._runtime()
    scene, _, _ = R._build(previous, tmp_path, {'width': 64, 'height': 48})
    uv = result['prev_uv'][valid]
    ray, _ = scene.sensors()[0].sample_ray(0, .5,
        mi.Point2f(mi.Float(uv[:, 0] / 64), mi.Float(uv[:, 1] / 48)), mi.Point2f(.5))
    hits = scene.ray_intersect(ray)
    assert np.asarray(hits.is_valid()).all()
    points = np.asarray(hits.p).T
    np.testing.assert_allclose(np.linalg.norm(points - [0, 0, 4], axis=1), result['prev_depth'][valid], atol=.00001)
    np.testing.assert_allclose(np.asarray(hits.n).T, result['prev_normal'][valid], atol=.00001)
    assert np.max(result['motion_length'][valid]) > 2
    assert np.max(np.abs(result['normal'][valid] - result['prev_normal'][valid])) > .1
    assert current == saved
    assert not old['motion_valid'].any()


def test_deforming_child_parent_rotation_and_scale_use_previous_world_normal(tmp_path):
    previous, current = pair(tmp_path)
    for scene, rotation, scale in [(previous, [15, 0, 8], [1, .9, 1.2]),
                                   (current, [-10, 8, -12], [1.1, .85, 1])]:
        scene['entities'][0]['parent'] = 'carrier'
        scene['entities'].append({'id': 'carrier', 'kind': 'box',
                                  'params': {'size': [.0001, .0001, .0001]},
                                  'position': [.1, -.1, 0], 'rotation': rotation, 'scale': scale})
    capture_guides(previous, None, tmp_path, 64, 48)
    result = capture_guides(current, previous, tmp_path, 64, 48)
    actor_id = next(int(k) for k, v in result['_meta']['objects'].items() if v['entity_id'] == 'actor')
    valid = result['motion_valid'] & (result['object_id'] == actor_id)
    assert np.count_nonzero(valid) > 1000
    mi, _ = R._runtime()
    scene, _, _ = R._build(previous, tmp_path, {'width': 64, 'height': 48})
    uv = result['prev_uv'][valid]
    ray, _ = scene.sensors()[0].sample_ray(0, .5,
        mi.Point2f(mi.Float(uv[:, 0] / 64), mi.Float(uv[:, 1] / 48)), mi.Point2f(.5))
    hits = scene.ray_intersect(ray)
    points = np.asarray(hits.p).T
    distance = np.linalg.norm(points - [0, 0, 4], axis=1)
    visible = np.asarray(hits.is_valid()) & (np.abs(distance - result['prev_depth'][valid]) < .00001)
    assert np.count_nonzero(visible) > 1000
    np.testing.assert_allclose(result['prev_normal'][valid][visible], np.asarray(hits.n).T[visible], atol=.00001)


@pytest.mark.parametrize('change', ['owner', 'rest', 'rig', 'performance', 'producer', 'topology', 'binding', 'material'])
def test_changed_lineage_or_topology_never_reuses_history(tmp_path, change):
    previous, current = pair(tmp_path)
    capture_guides(previous, None, tmp_path, 32, 24)
    geometry = current['entities'][0]['geometry']
    if change == 'owner':
        geometry['facial_composition']['owner'] = 'unqualified'
    elif change in {'rest', 'rig', 'performance', 'producer'}:
        key = {'rest': 'rest_mesh_identity', 'rig': 'rig_identity',
               'performance': 'performance_id', 'producer': 'implementation_sha256'}[change]
        geometry['facial_composition'][key] = 'changed'
    elif change == 'topology':
        write_mesh(tmp_path / 'current.ply', .5, reorder=True)
    elif change == 'binding':
        geometry['parts'][0]['actor_surface'] = {'binding_identity': 'different'}
    elif change == 'material':
        current['materials']['new'] = current['materials']['surface'].copy()
        geometry['parts'][0]['material'] = 'new'
    result = capture_guides(current, previous, tmp_path, 32, 24)
    assert result['geometry_valid'].any()
    assert not result['motion_valid'].any()
    assert result['_meta']['rejected_correspondences']


def test_mutated_previous_bytes_reject_even_with_preserved_file_stats(tmp_path):
    previous, current = pair(tmp_path)
    capture_guides(previous, None, tmp_path, 32, 24)
    path = tmp_path / 'old.ply'
    stat = path.stat()
    write_mesh(path, .2)
    assert path.stat().st_size == stat.st_size
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    result = capture_guides(current, previous, tmp_path, 32, 24)
    assert not result['motion_valid'].any()
    assert any('previously captured' in reason for reason in result['_meta']['rejected_correspondences'].values())


def test_mutated_current_bytes_cannot_inherit_stale_native_geometry(tmp_path):
    previous, current = pair(tmp_path)
    capture_guides(previous, None, tmp_path, 32, 24)
    first = capture_guides(current, previous, tmp_path, 32, 24)
    assert first['motion_valid'].any()
    path = tmp_path / 'current.ply'
    stat = path.stat()
    write_mesh(path, .8)
    assert path.stat().st_size == stat.st_size
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    result = capture_guides(current, previous, tmp_path, 32, 24)
    assert result['_meta']['scene_cache']['hit']
    assert not result['motion_valid'].any()
    assert any('native geometry' in reason for reason in result['_meta']['rejected_correspondences'].values())


def test_first_capture_cannot_seed_history_from_stale_native_geometry(tmp_path):
    previous, current = pair(tmp_path)
    capture_guides(previous, None, tmp_path, 32, 24)
    path = tmp_path / 'old.ply'
    stat = path.stat()
    write_mesh(path, .2)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    stale_first = capture_guides(previous, None, tmp_path, 32, 24)
    assert stale_first['_meta']['scene_cache']['hit']
    assert any('native geometry' in reason for reason in stale_first['_meta']['rejected_correspondences'].values())
    result = capture_guides(current, previous, tmp_path, 32, 24)
    assert not result['motion_valid'].any()
    assert any('previously captured' in reason for reason in result['_meta']['rejected_correspondences'].values())


def test_temporal_consumer_rejects_disoccluded_deforming_surface(tmp_path):
    previous, current = pair(tmp_path)
    previous['entities'].append({'id': 'occluder', 'kind': 'box', 'material': 'surface',
                                 'params': {'size': [1.8, 4, .2]}, 'position': [-.8, 0, .8]})
    current['entities'].append({'id': 'occluder', 'kind': 'box', 'material': 'surface',
                                'params': {'size': [1.8, 4, .2]}, 'position': [-6, 0, .8]})
    old = capture_guides(previous, None, tmp_path, 64, 48)
    now = capture_guides(current, previous, tmp_path, 64, 48)
    actor_id = next(int(k) for k, v in now['_meta']['objects'].items() if v['entity_id'] == 'actor')
    uv = now['prev_uv']
    x = np.clip(np.rint(uv[:, :, 0] - .5).astype(int), 0, 63)
    y = np.clip(np.rint(uv[:, :, 1] - .5).astype(int), 0, 47)
    exposed = ((now['object_id'] == actor_id) & now['motion_valid'] &
               (old['object_id'][y, x] != actor_id))
    assert np.count_nonzero(exposed) > 400
    reconstructor = TemporalReconstructor({'spatial_iterations': 0})
    old_color = np.full((48, 64, 3), .5, dtype=np.float32)
    new_color = np.full((48, 64, 3), .55, dtype=np.float32)
    reconstructor.process(old_color, old, history_key='same-source', frame_index=0)
    # Exercise the actual temporal consumer with current deformation guides.
    filtered, metadata = reconstructor.process(new_color, now, history_key='same-source', frame_index=1)
    # Only inspect exposed pixels whose entire bilinear footprint was occluded.
    inner = exposed.copy()
    inner[1:-1, 1:-1] &= (exposed[:-2, 1:-1] & exposed[2:, 1:-1] &
                         exposed[1:-1, :-2] & exposed[1:-1, 2:])
    assert np.count_nonzero(inner) > 300
    np.testing.assert_array_equal(filtered[inner], new_color[inner])
    assert metadata['temporal']['tap_rejection']['identity_rejected_taps'] > 0


def test_temporal_consumer_depth_rejects_same_part_disocclusion(tmp_path):
    previous, current = pair(tmp_path)
    for scene, shift in [(previous, 0), (current, 6)]:
        path = Path(scene['entities'][0]['geometry']['parts'][0]['path'])
        vertices = [(-2, -2, 0), (2, -2, 0), (2, 2, .1), (-2, 2, 0),
                    (-2 + shift, -2, .7), (shift, -2, .7),
                    (shift, 2, .7), (-2 + shift, 2, .7)]
        faces = [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)]
        path.write_text('ply\nformat ascii 1.0\nelement vertex 8\nproperty float x\n'
                        'property float y\nproperty float z\nelement face 4\n'
                        'property list uchar int vertex_indices\nend_header\n' +
                        ''.join(f'{x:.4f} {y:.4f} {z:.4f}\n' for x, y, z in vertices) +
                        ''.join(f'3 {a} {b} {c}\n' for a, b, c in faces))
        scene['entities'][0]['geometry']['parts'][0].update(vertex_count=8, triangle_count=4)
    old = capture_guides(previous, None, tmp_path, 64, 48)
    now = capture_guides(current, previous, tmp_path, 64, 48)
    uv = now['prev_uv']
    x = np.clip(np.rint(uv[:, :, 0] - .5).astype(int), 0, 63)
    y = np.clip(np.rint(uv[:, :, 1] - .5).astype(int), 0, 47)
    exposed = (now['motion_valid'] & old['geometry_valid'][y, x] &
               (old['object_id'][y, x] == now['object_id']) &
               (old['depth'][y, x] < now['prev_depth'] - .3))
    assert np.count_nonzero(exposed) > 500
    reconstructor = TemporalReconstructor({'spatial_iterations': 0})
    color = np.full((48, 64, 3), .5, dtype=np.float32)
    reconstructor.process(color, old, history_key='same-source', frame_index=0)
    _, metadata = reconstructor.process(color, now, history_key='same-source', frame_index=1)
    inner = exposed.copy()
    inner[1:-1, 1:-1] &= (exposed[:-2, 1:-1] & exposed[2:, 1:-1] &
                         exposed[1:-1, :-2] & exposed[1:-1, 2:])
    assert np.count_nonzero(inner) > 400
    assert np.all(reconstructor._state['length'][inner] == 1)
    assert metadata['temporal']['tap_rejection']['depth_rejected_taps'] > 1000

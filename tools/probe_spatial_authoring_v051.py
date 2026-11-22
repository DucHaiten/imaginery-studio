"""Retain a real chair edit through public authoring operations and audit it.

Run `create`, inspect the retained native images, then run `edit`, inspect them,
and finally run `resume`. This probe never invents a host review or acceptance.
All geometry is authored here without external image generation or assets.
`audit` compares the retained native/GLB bytes without advancing the session;
`audit_checks` verifies rejection of corrupted temporary GLB copies.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.authoring_session import AuthoringSession
from imaginery.provenance import implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest, empty_project


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(state, action_id, **extra):
    return dict(session_id=state['session_id'], base_revision=state['base_revision'],
                expected_checkpoint=state['checkpoint_id'], action_id=action_id, **extra)


def box(identity_, position, size, material='frame'):
    return dict(id=identity_, name=identity_.replace('_', ' '), kind='box',
                position=position, rotation=[0, 0, 0], scale=[1, 1, 1],
                material=material, visible=True, parent=None, tags=[], params={'size': size})


def cushion_mesh(segments=20):
    """Welded cube-sphere with a rounded rectangular superellipsoid profile."""
    lattice = {}; points = []; faces = []

    def index(key):
        key = tuple(key)
        if key not in lattice:
            lattice[key] = len(points)
            p = np.asarray(key, dtype=float) * (2. / segments) - 1.
            p /= np.sum(np.abs(p) ** 8) ** (1. / 8.)
            points.append(p * [.256, .236, .044])
        return lattice[key]

    for axis in range(3):
        u, v = [k for k in range(3) if k != axis]
        for side in (0, segments):
            for row in range(segments):
                for col in range(segments):
                    corners = []
                    for a, b in ((col, row), (col + 1, row), (col + 1, row + 1), (col, row + 1)):
                        key = [0, 0, 0]; key[axis] = side; key[u] = a; key[v] = b
                        corners.append(index(key))
                    for tri in ((corners[0], corners[1], corners[2]), (corners[0], corners[2], corners[3])):
                        coordinates = np.asarray([points[k] for k in tri])
                        normal = np.cross(coordinates[1] - coordinates[0], coordinates[2] - coordinates[0])
                        if np.dot(normal, coordinates.mean(axis=0)) < 0:
                            tri = (tri[0], tri[2], tri[1])
                        faces.append(tri)
    vertices = np.asarray(points)
    uv = (vertices[:, :2] / [.512, .472]) + .5
    return vertices, np.asarray(faces), uv


HERO = {'position': [1.25, -1.65, 1.12], 'target': [0, 0, .49], 'up': [0, 0, 1], 'fov': 38}
DETAIL = {'position': [.72, -.85, 1.02], 'target': [.015, -.005, .505], 'up': [0, 0, 1], 'fov': 31}
SETTINGS = {'width': 512, 'height': 512, 'spp': 96, 'batch_spp': 16, 'seed': 71,
            'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 6, 'denoise': False, 'aov': False}


def save_frame(output, name, result):
    atomic_json(output / (name + '.json'), result)
    shutil.copy2(result['image_path'], output / (name + '.png'))
    return {'path': str(output / (name + '.png')), 'sha256': sha(output / (name + '.png')),
            'checkpoint_id': result['checkpoint_id'], 'revision': result['base_revision'],
            'job_id': result['job_id'], 'observation_id': result['observation']['id']}


def geometry(service):
    source = service.store.snapshot()
    entity = next(row for row in source['entities'] if row['id'] == 'seat_cushion')
    return _read(entity['geometry'], service.store.project_dir)


def _glb_accessor(gltf, index):
    """Decode retained GLB bytes without the Studio export/consumer adapters.

    This fixture requires ordinary, unnormalized binary-buffer accessors.
    Unsupported encodings fail explicitly instead of being treated as empty.
    """
    if index is None:
        raise AssertionError('Expected GLB attribute is missing')
    accessor = gltf.accessors[index]
    if accessor.sparse is not None or accessor.normalized:
        raise AssertionError('The probe does not decode sparse or normalized GLB accessors')
    view = gltf.bufferViews[accessor.bufferView]
    if view.buffer != 0 or gltf.buffers[0].uri is not None:
        raise AssertionError('The probe requires the retained binary GLB buffer')
    components = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[accessor.type]
    dtype = np.dtype({5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2',
                      5125: '<u4', 5126: '<f4'}[accessor.componentType])
    item_bytes = dtype.itemsize * components
    stride = view.byteStride or item_bytes
    offset = (view.byteOffset or 0) + (accessor.byteOffset or 0)
    end = offset + (accessor.count - 1) * stride + item_bytes
    payload = gltf.binary_blob()
    if (accessor.count <= 0 or stride < item_bytes or offset < (view.byteOffset or 0) or
            end > (view.byteOffset or 0) + view.byteLength or end > len(payload)):
        raise AssertionError('GLB accessor is outside its declared buffer view')
    return np.ndarray((accessor.count, components), dtype=dtype, buffer=payload,
                      offset=offset, strides=(stride, dtype.itemsize)).copy()


def _source_world(source, entity_id):
    """Independent source-transform evaluation for the exported target."""
    from trimesh.transformations import euler_matrix
    entities = {row['id']: row for row in source['entities']}

    def world(identity_, stack=()):
        if identity_ in stack:
            raise AssertionError('Source transform hierarchy contains a cycle')
        entity = entities[identity_]
        local = euler_matrix(*np.radians(entity.get('rotation', [0, 0, 0])), axes='sxyz')
        local[:3, :3] *= np.asarray(entity.get('scale', [1, 1, 1]))[None, :]
        local[:3, 3] = entity.get('position', [0, 0, 0])
        return world(entity['parent'], (*stack, identity_)) @ local if entity.get('parent') else local

    return world(entity_id)


def _glb_instances(gltf):
    """Return active node/mesh instances with glTF world transforms."""
    from trimesh.transformations import quaternion_matrix
    instances = []

    def visit(index, parent, stack=()):
        if index in stack:
            raise AssertionError('GLB node hierarchy contains a cycle')
        node = gltf.nodes[index]
        if node.matrix:
            local = np.asarray(node.matrix, dtype=float).reshape(4, 4, order='F')
        else:
            q = node.rotation or [0, 0, 0, 1]
            local = quaternion_matrix([q[3], *q[:3]])
            local[:3, :3] *= np.asarray(node.scale or [1, 1, 1])[None, :]
            local[:3, 3] = node.translation or [0, 0, 0]
        world = parent @ local
        if node.mesh is not None:
            instances.append((index, node.mesh, world))
        for child in node.children or []:
            visit(child, world, (*stack, index))

    for root in gltf.scenes[gltf.scene or 0].nodes:
        visit(root, np.eye(4))
    return instances


def compare_export(output, export):
    """Assert the actual exported cushion survives independent static decoding.

    Native source and raw GLB UV values use the same numerical coordinates.
    Trimesh presents glTF UV with V replaced by 1 - V. Its visual UV therefore
    needs that inverse convention before comparison; UV errors are unitless.
    """
    from pygltflib import GLTF2
    import trimesh
    source = json.loads((output / 'after-source.json').read_text())
    with np.load(output / 'after-arrays.npz') as arrays:
        after = {key: arrays[key] for key in arrays.files}
    with np.load(output / 'before-arrays.npz') as arrays:
        before = {key: arrays[key] for key in arrays.files}
    path = Path(export['path'])
    gltf = GLTF2().load(path)
    if gltf.animations or gltf.skins:
        raise AssertionError('The static consumer comparison cannot approve animation or skinning')
    selected = [(node, mesh, matrix, primitive) for node, mesh, matrix in _glb_instances(gltf)
                for primitive in gltf.meshes[mesh].primitives
                if (primitive.extras or {}).get('source_entity_id') == 'seat_cushion']
    if len(selected) != 1:
        raise AssertionError('Exactly one active exported cushion primitive is required')
    node_index, _, matrix, primitive = selected[0]
    if primitive.mode not in (None, 4):
        raise AssertionError('The exported cushion must contain triangles')
    positions = _glb_accessor(gltf, primitive.attributes.POSITION)
    faces = _glb_accessor(gltf, primitive.indices).reshape(-1, 3)
    uv = _glb_accessor(gltf, primitive.attributes.TEXCOORD_0)
    source_matrix = _source_world(source, 'seat_cushion')
    z_to_y = np.asarray([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)

    def expected_world(vertices):
        return (vertices @ source_matrix[:3, :3].T + source_matrix[:3, 3]) @ z_to_y.T

    observed = positions @ matrix[:3, :3].T + matrix[:3, 3]
    expected = expected_world(after['vertices'])
    if observed.shape != expected.shape or uv.shape != after['uv'].shape:
        raise AssertionError('Independent GLB attribute counts differ from the edited source')
    error = float(np.max(np.linalg.norm(observed - expected, axis=1)))
    difference_from_before = np.linalg.norm(observed - expected_world(before['vertices']), axis=1)
    recorded_displacement = np.linalg.norm(expected - expected_world(before['vertices']), axis=1)
    loaded = trimesh.load(path, force='scene', process=False)
    node_name = gltf.nodes[node_index].name
    if sum(node.name == node_name for node in gltf.nodes) != 1:
        raise AssertionError('Trimesh comparison needs an unambiguous exported node name')
    consumer_matrix, geometry_name = loaded.graph[node_name]
    consumer_mesh = loaded.geometry[geometry_name]
    consumer_positions = (np.asarray(consumer_mesh.vertices) @ consumer_matrix[:3, :3].T +
                          consumer_matrix[:3, 3])
    consumer_uv = np.asarray(consumer_mesh.visual.uv).copy()
    unconverted_uv_error = float(np.max(abs(consumer_uv - after['uv'])))
    consumer_uv[:, 1] = 1 - consumer_uv[:, 1]
    consumer_uv_error = float(np.max(abs(consumer_uv - after['uv'])))
    checks = {
        'one_active_source_primitive': True,
        'all_exported_positions_finite': bool(np.isfinite(observed).all()),
        'positions_match_edited_source_within_100nm': error <= .0000001,
        'faces_bitwise_equal': bool(np.array_equal(faces, after['faces'])),
        'raw_glb_uv_bitwise_equal': bool(np.array_equal(uv, after['uv'])),
        'differs_from_before_by_recorded_deformation': bool(
            recorded_displacement.max() > .001 and
            np.max(abs(difference_from_before - recorded_displacement)) <= .0000001),
        'trimesh_world_positions_match_within_100nm': bool(
            consumer_positions.shape == expected.shape and
            np.max(np.linalg.norm(consumer_positions - expected, axis=1)) <= .0000001),
        'trimesh_faces_bitwise_equal': bool(np.array_equal(consumer_mesh.faces, after['faces'])),
        'trimesh_uv_after_v_conversion_matches': consumer_uv_error <= .0000001,
    }
    result = {
        'schema': 'imaginery.spatial-authoring-independent-consumer.v051',
        'consumer': 'pygltflib metadata with independent NumPy binary accessors; Trimesh scene decode',
        'file': str(path), 'sha256': sha(path), 'checks': checks,
        'vertices': len(positions), 'triangles': len(faces),
        'max_position_error_m': error,
        'max_difference_from_unedited_source_m': float(difference_from_before.max()),
        'max_raw_glb_uv_error_unitless': float(np.max(abs(uv - after['uv']))),
        'max_trimesh_uv_error_after_v_conversion_unitless': consumer_uv_error,
        'max_trimesh_uv_error_without_v_conversion_unitless': unconverted_uv_error,
        'axis_conversion': 'source Z up to glTF Y up: [x,z,-y]; both world transforms are evaluated',
        'uv_convention': 'raw GLB TEXCOORD_0 equals native authored UV; Trimesh visual UV uses [u,1-v]',
        'consumer_summary': {
            'meshes': len(loaded.geometry),
            'vertices': sum(len(mesh.vertices) for mesh in loaded.geometry.values()),
            'triangles': sum(len(mesh.faces) for mesh in loaded.geometry.values()),
            'bounds_m': loaded.bounds.tolist(),
            'all_vertices_finite': all(np.isfinite(mesh.vertices).all() for mesh in loaded.geometry.values()),
        },
        'material_fidelity_claimed': False,
        'visual_acceptance_claimed': False,
    }
    if not all(checks.values()):
        raise AssertionError(result)
    return result


def compare_native_observations(output):
    """Compare frozen render inputs and actual image bytes without rendering."""
    from PIL import Image
    from trimesh.exchange.ply import load_ply
    views = {}
    for view in ('hero', 'detail'):
        frames = {}
        images = {}
        settings = {}
        cameras = {}
        for phase in ('before', 'after'):
            name = phase + '-' + view
            receipt = json.loads((output / (name + '.json')).read_text())
            render_dir = output / 'project' / 'renders' / receipt['job_id']
            snapshot = json.loads((render_dir / 'snapshot.json').read_text())
            job = json.loads((render_dir / 'job.json').read_text())
            entity = next(row for row in snapshot['entities'] if row['id'] == 'seat_cushion')
            geometry_path = Path(entity['geometry']['path'])
            raw = load_ply(io.BytesIO(geometry_path.read_bytes()), fix_texture=False, skip_materials=True)
            vertex = raw['metadata']['_ply_raw']['vertex']['data']
            uv = np.column_stack([vertex['u'], vertex['v']])
            with np.load(output / (phase + '-arrays.npz')) as expected:
                checks = {
                    'vertices_bitwise_equal': bool(np.array_equal(raw['vertices'], expected['vertices'])),
                    'faces_bitwise_equal': bool(np.array_equal(raw['faces'], expected['faces'])),
                    'uv_bitwise_equal': bool(np.array_equal(uv, expected['uv'])),
                    'retained_native_mesh_hash_matches': sha(geometry_path) == entity['geometry']['artifact_sha256'],
                    'image_matches_retained_observation': sha(output / (name + '.png')) == receipt['observation']['image_sha256'],
                    'image_matches_render_output': sha(output / (name + '.png')) == sha(render_dir / 'frame.png'),
                    'snapshot_revision_matches_observation': snapshot['revision'] == receipt['base_revision'],
                }
            if not all(checks.values()):
                raise AssertionError({'view': name, 'checks': checks})
            frames[phase] = {'checks': checks, 'revision': snapshot['revision'],
                             'checkpoint_id': receipt['checkpoint_id'], 'job_id': receipt['job_id'],
                             'mesh_sha256': sha(geometry_path), 'image_sha256': sha(output / (name + '.png'))}
            images[phase] = np.asarray(Image.open(output / (name + '.png')))
            settings[phase] = job['settings']
            cameras[phase] = snapshot['camera']
        delta = abs(images['before'].astype(int) - images['after'].astype(int))
        changed = np.any(delta != 0, axis=-1)
        y, x = np.where(changed)
        pair_checks = {'same_camera': cameras['before'] == cameras['after'],
                       'same_render_settings': settings['before'] == settings['after'],
                       'native_image_changes_after_geometry_edit': bool(changed.any())}
        if not all(pair_checks.values()):
            raise AssertionError({'view': view, 'checks': pair_checks})
        views[view] = {'frames': frames, 'checks': pair_checks,
                       'changed_pixels': int(changed.sum()), 'total_pixels': int(changed.size),
                       'maximum_channel_delta': int(delta.max()),
                       'mean_absolute_channel_delta': float(delta.mean()),
                       'changed_pixel_bounds_xy': [int(x.min()), int(y.min()), int(x.max()), int(y.max())]}
    return {'schema': 'imaginery.spatial-authoring-native-consumer-comparison.v051', 'views': views,
            'scope': 'Retained native render inputs and image differences; image differences include indirect light and sampling effects.',
            'visual_acceptance_claimed': False}


def audit(output):
    """Recheck retained data independently; never mutate the source or review."""
    export = json.loads((output / 'export-result.json').read_text())
    export_check = compare_export(output, export)
    native_check = compare_native_observations(output)
    old_path = output / 'independent-export-check.json'
    if old_path.exists():
        old = json.loads(old_path.read_text())
        if old.get('checks', {}).get('uv_match_within_float32_precision') is False:
            historical = output / 'independent-export-check-superseded-uncorrected-uv.json'
            if historical.exists() and sha(historical) != sha(old_path):
                raise AssertionError('A different superseded audit already exists')
            if not historical.exists():
                shutil.copy2(old_path, historical)
            export_check['superseded_receipt'] = {
                'path': historical.name, 'sha256': sha(historical),
                'reason': 'The earlier probe compared Trimesh visual UV directly with native UV. Trimesh changes V to 1 - V on GLB import; raw GLB UV is unchanged.'}
        elif old.get('superseded_receipt'):
            export_check['superseded_receipt'] = old['superseded_receipt']
    atomic_json(old_path, export_check)
    atomic_json(output / 'native-consumer-comparison.json', native_check)
    result = {'phase': 'audited-retained-native-consumers',
              'probe_sha256': sha(Path(__file__)),
              'export_comparison': 'independent-export-check.json',
              'native_comparison': 'native-consumer-comparison.json',
              'checks': {'independent_export_correspondence': all(export_check['checks'].values()),
                         'native_inputs_and_observation_identity': True},
              'host_review_supplied': False, 'final_acceptance_supplied': False}
    atomic_json(output / 'audit-summary.json', result)
    return result


def audit_checks(output):
    """Prove the consumer comparison rejects real byte-level corruption.

    Each case mutates a separate temporary GLB. The retained scene, meshes,
    images, export and host review are never changed by these negative cases.
    """
    from pygltflib import GLTF2
    export = json.loads((output / 'export-result.json').read_text())
    original = Path(export['path'])
    original_hash = sha(original)
    baseline = compare_export(output, export)
    cases = []
    for attribute, failure_check, delta in (
            ('POSITION', 'positions_match_edited_source_within_100nm', .01),
            ('TEXCOORD_0', 'raw_glb_uv_bitwise_equal', .25),
            ('indices', 'faces_bitwise_equal', None)):
        gltf = GLTF2().load(original)
        primitives = [p for mesh in gltf.meshes for p in mesh.primitives
                      if (p.extras or {}).get('source_entity_id') == 'seat_cushion']
        if len(primitives) != 1:
            raise AssertionError('Negative cases need one unambiguous cushion primitive')
        primitive = primitives[0]
        index = primitive.indices if attribute == 'indices' else getattr(primitive.attributes, attribute)
        accessor = gltf.accessors[index]
        view = gltf.bufferViews[accessor.bufferView]
        payload = bytearray(gltf.binary_blob())
        offset = (view.byteOffset or 0) + (accessor.byteOffset or 0)
        dtype = {5123: '<u2', 5125: '<u4', 5126: '<f4'}[accessor.componentType]
        value = np.frombuffer(payload, dtype=dtype, count=1, offset=offset)
        if attribute == 'indices':
            value[0] = (int(value[0]) + 1) % len(_glb_accessor(gltf, primitive.attributes.POSITION))
        else:
            value[0] += delta
        gltf.set_binary_blob(bytes(payload))
        with tempfile.TemporaryDirectory(prefix='imaginery-consumer-negative-') as temporary:
            changed = Path(temporary) / 'changed.glb'
            gltf.save_binary(changed)
            try:
                compare_export(output, {**export, 'path': str(changed)})
            except AssertionError as exc:
                observed = exc.args[0] if exc.args and isinstance(exc.args[0], dict) else {}
                if observed.get('checks', {}).get(failure_check) is not False:
                    raise AssertionError('Negative case did not reach its intended failed correspondence check') from exc
                cases.append({'attribute': attribute, 'expected_failed_check': failure_check,
                              'detected': True, 'mutated_glb_sha256': sha(changed),
                              'observed_failed_checks': [key for key, passed in observed['checks'].items() if not passed]})
            else:
                raise AssertionError('The consumer comparison accepted corrupted ' + attribute)
    if sha(original) != original_hash:
        raise AssertionError('Negative consumer checks changed the retained export')
    result = {'phase': 'audited-consumer-failure-detection', 'probe_sha256': sha(Path(__file__)),
              'original_glb_sha256': original_hash, 'original_glb_unchanged': True,
              'baseline_checks_pass': all(baseline['checks'].values()), 'cases': cases,
              'host_review_supplied': False, 'final_acceptance_supplied': False}
    atomic_json(output / 'consumer-adversarial-checks.json', result)
    return result


def create(output):
    if (output / 'project' / 'project.json').exists():
        raise ValueError('Use a new evidence directory; existing native evidence is retained')
    source = empty_project('Chair: spatially constrained editable cushion')
    source['materials'].update({
        'frame': dict(id='frame', type='principled', base_color=[.055, .075, .068], roughness=.34, metallic=.7),
        'support': dict(id='support', type='principled', base_color=[.14, .073, .032], roughness=.5, metallic=0),
        'fabric': dict(id='fabric', type='principled', base_color=[.51, .19, .05], roughness=.79, metallic=0, sheen=.2),
        'floor': dict(id='floor', type='principled', base_color=[.22, .25, .29], roughness=.8, metallic=0),
    })
    source['entities'] = [box('ground', [0, 0, -.025], [5, 5, .05], 'floor'),
                          box('seat_support', [0, 0, .435], [.52, .48, .04], 'support')]
    for i, x in enumerate((-.232, .232)):
        for j, y in enumerate((-.212, .212)):
            source['entities'].append(box(f'leg_{i}_{j}', [x, y, .2175], [.028, .028, .435]))
        source['entities'].append(box(f'back_post_{i}', [x, .244, .727], [.028, .028, .544]))
    for j, z in enumerate((.68, .82, .96)):
        source['entities'].append(box(f'back_rail_{j}', [0, .244, z], [.464, .024, .027]))
    for i, x in enumerate((-.255, .255)):
        source['entities'].append(box(f'side_rail_{i}', [x, 0, .422], [.025, .47, .038]))
    source['camera'].update(HERO)
    source['environment'] = {'type': 'constant', 'color': [.7, .8, 1], 'strength': .2}
    source['lights'] = [
        {'id': 'softbox', 'type': 'area', 'position': [-1.2, -1.1, 2.4], 'rotation': [180, 0, 0],
         'scale': [1, 1, 1], 'size': [1.5, 1.5], 'color': [1, .87, .72], 'intensity': 4},
        {'id': 'fill', 'type': 'point', 'position': [1.4, -.8, 1.6], 'color': [.7, .83, 1], 'intensity': .65},
    ]
    store = ProjectStore.create(output / 'project', source=source)
    service = StudioService(store)
    try:
        vertices, faces, uv = cushion_mesh()
        service.call('mesh.create', {'id': 'seat_cushion', 'name': 'Editable upholstered cushion',
            'vertices': vertices.tolist(), 'faces': faces.tolist(), 'uv': uv.tolist(),
            'material': 'fabric', 'position': [0, -.008, .503]})
        service.call('workflow.configure', {'goal': {
            'intent': 'Edit a chair cushion in the same 3D project while retaining the frame, lower cushion support, UV and mesh correspondence.',
            'required_parts': ['seat_cushion', 'seat_support', 'back_post_0', 'back_post_1'],
        }})
        relations = [
            {'id': 'cushion-above-support', 'kind': 'clearance', 'a': {'entity_id': 'seat_cushion'},
             'b': {'entity_id': 'seat_support'}, 'min_m': .003},
            {'id': 'cushion-near-support', 'kind': 'surface_gap', 'a': {'entity_id': 'seat_cushion'},
             'b': {'entity_id': 'seat_support'}, 'max_m': .006},
            *[{'id': f'cushion-clear-back-post-{i}', 'kind': 'clearance', 'a': {'entity_id': 'seat_cushion'},
               'b': {'entity_id': f'back_post_{i}'}, 'min_m': .005} for i in range(2)],
        ]
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['seat_cushion'],
            'base_revision': store.source['revision'], 'action_id': 'chair-create',
            'spatial_relations': relations})
        if state['spatial_report']['status'] != 'pass':
            atomic_json(output / 'initial-failure.json', state)
            raise ValueError('The initial chair must satisfy the original relation contract')
        atomic_json(output / 'state.json', state)
        atomic_json(output / 'before-source.json', store.snapshot())
        before = geometry(service)
        np.savez(output / 'before-arrays.npz', **{k:v for k,v in before.items() if isinstance(v,np.ndarray)})
        frames = {}
        for name, camera in (('before-hero', HERO), ('before-detail', DETAIL)):
            result = service.call('authoring.observe', identity(state, name, settings=SETTINGS, camera=camera, timeout_seconds=180))
            frames[name] = save_frame(output, name, result)
            state = result
        atomic_json(output / 'state.json', state)
        result = {'phase': 'created-and-observed', 'frames': frames, 'spatial_report': state['spatial_report'],
                  'implementation_hash': implementation_hash(), 'source_basis': source_basis(store.snapshot(), store.project_dir),
                  'vertices': len(before['vertices']), 'triangles': len(before['faces']),
                  'host_review_supplied': False, 'final_acceptance_supplied': False}
        atomic_json(output / 'create-summary.json', result)
        return result
    finally:
        service.manager.close()


def edit(output):
    state = json.loads((output / 'state.json').read_text())
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = service.call('authoring.read', {'session_id': state['session_id']})
        before_source = service.store.snapshot()
        session_before = AuthoringSession(service)._load(state['session_id'])
        before = geometry(service)
        bad = identity(state, 'chair-reject-overlap', patches=[{'target': 'entity:seat_cushion',
            'patch': {'position': [0, -.008, .483]}}], observation={'settings': SETTINGS, 'camera': DETAIL, 'timeout_seconds': 180})
        rejected = service.call('authoring.step', bad)
        atomic_json(output / 'rejected-overlap.json', rejected)
        if rejected.get('edit_committed') or rejected['status'] != 'edit_rejected':
            raise AssertionError('An intersecting cushion must not be published')
        if service.store.snapshot() != before_source or AuthoringSession(service)._load(state['session_id']) != session_before:
            raise AssertionError('Rejected candidate changed authoritative source or session')
        protected = np.flatnonzero(before['vertices'][:, 2] <= 0).tolist()
        request = identity(state, 'chair-local-seat-edit', geometry_brushes=[{
            'entity_id': 'seat_cushion', 'center_m': [.065, -.025, .547], 'radius_m': .185,
            'displacement_m': [0, 0, -.024], 'falloff': 'smoothstep', 'space': 'world',
            'protected_vertex_indices': protected}],
            observation={'settings': SETTINGS, 'camera': DETAIL, 'timeout_seconds': 180})
        atomic_json(output / 'edit-request.json', request)
        accepted = service.call('authoring.step', request)
        atomic_json(output / 'edit-result.json', accepted)
        if not accepted.get('edit_committed') or accepted.get('step', {}).get('phase') != 'observed':
            raise AssertionError('Valid chair edit did not reach native observation')
        frames = {'after-detail': save_frame(output, 'after-detail', accepted)}
        after_source = service.store.snapshot()
        after = geometry(service)
        changed = np.flatnonzero(np.any(before['vertices'] != after['vertices'], axis=1))
        unchanged = np.setdiff1d(np.arange(len(before['vertices'])), changed)
        delta = np.linalg.norm(after['vertices'].astype(float) - before['vertices'].astype(float), axis=1)
        old_others = [row for row in before_source['entities'] if row['id'] != 'seat_cushion']
        new_others = [row for row in after_source['entities'] if row['id'] != 'seat_cushion']
        checks = {'unselected_vertices_bitwise_equal': np.array_equal(before['vertices'][unchanged], after['vertices'][unchanged]),
                  'protected_vertices_bitwise_equal': np.array_equal(before['vertices'][protected], after['vertices'][protected]),
                  'faces_bitwise_equal': np.array_equal(before['faces'], after['faces']),
                  'uv_bitwise_equal': np.array_equal(before['uv'], after['uv']),
                  'unowned_entities_identical': old_others == new_others,
                  'original_workflow_identical': before_source['workflow'] == after_source['workflow'],
                  'original_materials_identical': before_source['materials'] == after_source['materials'],
                  'relation_contract_identical': state['spatial_relations'] == accepted['spatial_relations'],
                  'spatial_relations_pass': accepted['spatial_report']['status'] == 'pass',
                  'one_revision': accepted['base_revision'] == state['base_revision'] + 1}
        if not all(checks.values()):
            raise AssertionError(checks)
        result = service.call('authoring.observe', identity(accepted, 'after-hero', settings=SETTINGS, camera=HERO, timeout_seconds=180))
        frames['after-hero'] = save_frame(output, 'after-hero', result)
        atomic_json(output / 'state.json', result)
        atomic_json(output / 'after-source.json', after_source)
        np.savez(output / 'after-arrays.npz', **{k:v for k,v in after.items() if isinstance(v,np.ndarray)})
        summary = {'phase': 'edited-and-observed', 'checks': checks, 'changed_vertices': len(changed),
                   'unchanged_vertices': len(unchanged), 'protected_vertices': len(protected),
                   'max_displacement_m': float(delta.max()), 'frames': frames,
                   'spatial_report': accepted['spatial_report'], 'brush_measurements': accepted['edit']['brush_measurements'],
                   'revision_before': state['base_revision'], 'revision_after': accepted['base_revision'],
                   'implementation_hash': implementation_hash(), 'host_review_supplied': False,
                   'final_acceptance_supplied': False}
        atomic_json(output / 'edit-summary.json', summary)
        return summary
    finally:
        service.manager.close()


def resume(output):
    saved = json.loads((output / 'state.json').read_text())
    request = json.loads((output / 'edit-request.json').read_text())
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        current = service.call('authoring.read', {'session_id': saved['session_id']})
        before = digest(service.store.snapshot())
        jobs_before = sorted(str(p) for p in (output / 'project' / 'renders').glob('render_*/job.json'))
        replay = service.call('authoring.step', request)
        checks = {'checkpoint_retained': current['checkpoint_id'] == saved['checkpoint_id'],
                  'basis_matches': current['current']['matches_checkpoint'],
                  'source_unchanged_by_replay': digest(service.store.snapshot()) == before,
                  'replay_identified': replay.get('replayed') is True,
                  'replay_same_checkpoint': replay['checkpoint_id'] == saved['checkpoint_id'],
                  'replay_same_native_image': sha(replay['image_path']) == replay['observation']['image_sha256'],
                  'no_new_render_for_replay': jobs_before == sorted(str(p) for p in (output / 'project' / 'renders').glob('render_*/job.json'))}
        if not all(checks.values()):
            raise AssertionError(checks)
        atomic_json(output / 'resume-replay.json', replay)
        export = service.call('export.glb', {'path': str(output / 'chair-edited.glb'), 'candidate_only': True})
        atomic_json(output / 'export-result.json', export)
        import trimesh
        loaded = trimesh.load(export['path'], force='scene', process=False)
        consumer = {'file': export['path'], 'sha256': sha(export['path']), 'meshes': len(loaded.geometry),
                    'vertices': sum(len(mesh.vertices) for mesh in loaded.geometry.values()),
                    'triangles': sum(len(mesh.faces) for mesh in loaded.geometry.values()),
                    'bounds_m': loaded.bounds.tolist(),
                    'all_vertices_finite': all(np.isfinite(mesh.vertices).all() for mesh in loaded.geometry.values())}
        if not consumer['meshes'] or not consumer['all_vertices_finite']:
            raise AssertionError('Independent consumer did not recover finite scene geometry')
        consumer_audit = audit(output)
        result = {'phase': 'reopened-replayed-exported', 'checks': checks, 'consumer': consumer,
                  'consumer_audit': consumer_audit,
                  'export_status': export['status'], 'export_acceptance': export['acceptance'],
                  'implementation_hash': implementation_hash(), 'final_acceptance_supplied': False}
        atomic_json(output / 'resume-summary.json', result)
        return result
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=['create', 'edit', 'resume', 'audit', 'audit_checks'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve(); output.mkdir(parents=True, exist_ok=True)
    os.environ['IMAGINERY_RESOURCE_STATE'] = str(output / 'resources')
    started = time.monotonic()
    result = globals()[args.phase](output)
    summary = 'consumer-adversarial-checks.json' if args.phase == 'audit_checks' else args.phase + '-summary.json'
    print(json.dumps({'phase': result['phase'], 'elapsed_seconds': time.monotonic() - started,
                      'output': str(output), 'summary': str(output / summary)}))


if __name__ == '__main__':
    main()

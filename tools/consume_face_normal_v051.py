"""Independently consume a native actor's continuous GLB morph/skin output.

The bounded profile is one native actor, one composed clip, triangle parts,
float morph POSITION/NORMAL targets and explicitly bound NORMAL-only correction
targets, four skin influences, LINEAR weights and
translations, and quaternion SLERP rotations. Native PLY packets are observed
inputs, not evaluated by this consumer. No Studio normal or deformation helper
is used to evaluate GLB data. Material appearance is outside this numeric check.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import io
from pathlib import Path

import numpy as np


SCHEMA = 'imaginery.independent-face-normal-consumer.v051'
LIMITS = {'position_m': .000001, 'normal_component': .000002}
CONVERSION = np.asarray([[1., 0, 0], [0, 0, 1], [0, -1, 0]])


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _attribute(value, key):
    return value.get(key) if isinstance(value, dict) else getattr(value, key, None)


def _accessor(gltf, index, kind=None):
    if type(index) is not int or not 0 <= index < len(gltf.accessors):
        raise ValueError('A required accessor is absent or outside the GLB')
    value = gltf.accessors[index]
    if value.sparse is not None or value.normalized or value.bufferView is None:
        raise ValueError('Sparse, normalized or accessor-only data is outside this consumer profile')
    if kind is not None and value.type != kind:
        raise ValueError('Accessor has a different declared component shape')
    components = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}.get(value.type)
    dtype = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}.get(value.componentType)
    if components is None or dtype is None or value.type == 'MAT4' and value.componentType != 5126:
        raise ValueError('Unsupported accessor component encoding')
    if not 0 <= value.bufferView < len(gltf.bufferViews):
        raise ValueError('Accessor has an invalid buffer view')
    view = gltf.bufferViews[value.bufferView]
    if view.buffer != 0 or len(gltf.buffers) != 1 or gltf.buffers[0].uri is not None:
        raise ValueError('Consumer requires one embedded GLB binary buffer')
    dtype = np.dtype(dtype); size = components * dtype.itemsize
    stride = view.byteStride or size
    start = view.byteOffset or 0; offset = start + (value.byteOffset or 0)
    end = offset + (value.count - 1) * stride + size
    binary = gltf.binary_blob()
    if (value.count <= 0 or stride < size or stride % dtype.itemsize or offset % dtype.itemsize
            or start < 0 or offset < start or end > start + view.byteLength
            or end > len(binary) or end > gltf.buffers[0].byteLength):
        raise ValueError('Accessor exceeds its declared binary buffer view')
    array = np.ndarray((value.count, components), dtype=dtype, buffer=binary,
                       offset=offset, strides=(stride, dtype.itemsize)).copy()
    if not np.isfinite(array).all():
        raise ValueError('Accessor contains nonfinite values')
    return array


def _float_array(gltf, index, kind):
    value = _accessor(gltf, index, kind)
    if value.dtype.kind != 'f':
        raise ValueError('This attribute must use float components')
    return value.astype(np.float64)


def _unit(vectors):
    value = np.asarray(vectors, dtype=np.float64)
    lengths = np.linalg.norm(value, axis=-1, keepdims=True)
    if not np.isfinite(value).all() or np.any(lengths == 0):
        raise ValueError('A normal or quaternion has no finite nonzero direction')
    return value / lengths


def _quat(value):
    value = np.asarray(value, dtype=float)
    if value.shape != (4,) or abs(np.linalg.norm(value) - 1) > .000002:
        raise ValueError('GLB rotation is not a unit quaternion')
    return _unit(value)


def _rotation(quaternion):
    x, y, z, w = _quat(quaternion)
    return np.asarray([[1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w)],
                       [2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w)],
                       [2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y)]])


def _slerp(a, b, t):
    a, b = _quat(a), _quat(b)
    cosine = float(a @ b)
    if cosine < 0:
        b, cosine = -b, -cosine
    cosine = float(np.clip(cosine, -1, 1))
    if cosine > .999999999999:
        return _unit(a + t * (b - a))
    angle = np.arccos(cosine)
    return _unit((np.sin((1 - t) * angle) * a + np.sin(t * angle) * b) / np.sin(angle))


def _matrix(node):
    if node.matrix:
        if node.translation or node.rotation or node.scale:
            raise ValueError('Node declares both matrix and TRS transforms')
        matrix = np.asarray(node.matrix, dtype=float).reshape(4, 4, order='F')
    else:
        matrix = np.eye(4)
        matrix[:3, :3] = _rotation(node.rotation or [0, 0, 0, 1])
        matrix[:3, :3] *= np.asarray(node.scale or [1, 1, 1])[None, :]
        matrix[:3, 3] = node.translation or [0, 0, 0]
    if (not np.isfinite(matrix).all() or not np.array_equal(matrix[3], [0, 0, 0, 1])
            or abs(np.linalg.det(matrix[:3, :3])) <= .000000000001):
        raise ValueError('A node has a nonfinite or singular affine transform')
    return matrix


def _worlds(gltf, nodes):
    if len(gltf.scenes) != 1 or gltf.scene not in (None, 0):
        raise ValueError('Consumer requires one active scene')
    worlds = {}

    def visit(index, parent):
        if type(index) is not int or not 0 <= index < len(nodes) or index in worlds:
            raise ValueError('GLB hierarchy repeats a node, cycles, or escapes its node list')
        worlds[index] = parent @ _matrix(nodes[index])
        for child in nodes[index].children or []:
            visit(child, worlds[index])

    for index in gltf.scenes[0].nodes:
        visit(index, np.eye(4))
    if set(worlds) != set(range(len(nodes))):
        raise ValueError('GLB contains nodes outside the active scene')
    return worlds


def _channels(gltf, actor_node, target_count):
    if len(gltf.animations) != 1:
        raise ValueError('Consumer requires exactly one composed animation clip')
    channels, used = [], set()
    for channel in gltf.animations[0].channels:
        target = channel.target; path = target.path
        if path not in ('translation', 'rotation', 'weights'):
            raise ValueError('Unsupported animation path: ' + str(path))
        if target.node is None or not 0 <= target.node < len(gltf.nodes):
            raise ValueError('Animation target is outside the node list')
        identity = (target.node, path)
        if identity in used:
            raise ValueError('Multiple animation channels write the same node property')
        used.add(identity)
        if not 0 <= channel.sampler < len(gltf.animations[0].samplers):
            raise ValueError('Animation channel has an invalid sampler')
        sampler = gltf.animations[0].samplers[channel.sampler]
        if sampler.interpolation not in (None, 'LINEAR'):
            raise ValueError('Unsupported animation interpolation: ' + str(sampler.interpolation))
        times = _float_array(gltf, sampler.input, 'SCALAR').ravel()
        if len(times) < 2 or np.any(np.diff(times) <= 0):
            raise ValueError('Animation needs a strictly increasing seconds clock')
        if gltf.nodes[target.node].matrix:
            raise ValueError('Animated TRS cannot target a node matrix')
        if path == 'weights':
            if target.node != actor_node:
                raise ValueError('This profile allows morph weights only on its native actor')
            flat = _float_array(gltf, sampler.output, 'SCALAR')
            if flat.size != len(times) * target_count:
                raise ValueError('Morph animation dimensions do not match target count')
            values = flat.reshape(len(times), target_count)
        else:
            values = _float_array(gltf, sampler.output, 'VEC4' if path == 'rotation' else 'VEC3')
            if len(values) != len(times):
                raise ValueError('Animation times and values have different counts')
            if path == 'rotation':
                for value in values:
                    _quat(value)
        channels.append((target.node, path, times, values))
    if (actor_node, 'weights') not in used:
        raise ValueError('Composed clip has no actor morph weight channel')
    return channels


def _sample_nodes(gltf, channels, seconds):
    nodes = copy.deepcopy(gltf.nodes)
    for index, path, times, values in channels:
        if seconds <= times[0]:
            value = values[0]
        elif seconds >= times[-1]:
            value = values[-1]
        else:
            end = int(np.searchsorted(times, seconds, side='right')); begin = end - 1
            t = float((seconds - times[begin]) / (times[end] - times[begin]))
            value = (_slerp(values[begin], values[end], t) if path == 'rotation'
                     else values[begin] + t * (values[end] - values[begin]))
        setattr(nodes[index], path, value.tolist())
    return nodes


def _parts(entity):
    geometry = entity.get('geometry') or {}
    return geometry['parts'] if geometry.get('parts') and geometry.get('render_parts') is not False else [geometry]


def _native_world(snapshot, entity_id):
    entities = {entity['id']: entity for entity in snapshot['entities']}
    if len(entities) != len(snapshot['entities']):
        raise ValueError('Native snapshot contains duplicate entity identities')
    visited = set()

    def world(identity):
        if identity not in entities or identity in visited:
            raise ValueError('Native snapshot has a missing or cyclic parent')
        visited.add(identity); entity = entities[identity]
        rx, ry, rz = np.radians(entity.get('rotation', [0, 0, 0]))
        cx, cy, cz = np.cos([rx, ry, rz]); sx, sy, sz = np.sin([rx, ry, rz])
        x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
        y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
        local = np.eye(4); local[:3, :3] = z @ y @ x
        local[:3, :3] *= np.asarray(entity.get('scale', [1, 1, 1]))[None, :]
        local[:3, 3] = entity.get('position', [0, 0, 0])
        return world(entity['parent']) @ local if entity.get('parent') else local

    result = world(entity_id)
    if not np.isfinite(result).all() or abs(np.linalg.det(result[:3, :3])) <= .000000000001:
        raise ValueError('Native snapshot has a nonfinite or singular placement')
    return result


def _native_arrays(part, project):
    from trimesh.exchange.ply import load_ply
    path = (project / part['path']).resolve()
    if not path.is_relative_to(project) or path.suffix.lower() != '.ply' or not path.is_file():
        raise ValueError('Native observed part must be a retained PLY inside its project')
    payload = path.read_bytes(); declared = part.get('artifact_sha256') or part.get('sha256')
    if declared is not None and hashlib.sha256(payload).hexdigest() != declared:
        raise ValueError('Native observed PLY differs from its declared bytes')
    decoded = load_ply(io.BytesIO(payload), fix_texture=False, skip_materials=True)
    raw = decoded['metadata']['_ply_raw']['vertex']; fields = set(raw['properties'])
    if not {'nx', 'ny', 'nz'} <= fields:
        raise ValueError('Native observed PLY has no explicit normals')
    uv = None
    for u, v in (('u', 'v'), ('s', 't'), ('texture_u', 'texture_v')):
        if {u, v} <= fields:
            uv = np.column_stack((raw['data'][u], raw['data'][v])); break
    vertices = np.asarray(decoded['vertices']); faces = np.asarray(decoded['faces'])
    normals = np.column_stack([raw['data'][key] for key in ('nx', 'ny', 'nz')])
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or normals.shape != vertices.shape
            or faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu'
            or not len(faces) or faces.min() < 0 or faces.max() >= len(vertices)
            or uv is None or uv.shape != (len(vertices), 2)
            or not all(np.isfinite(value).all() for value in (vertices, normals, uv))):
        raise ValueError('Native observed part has invalid triangle/normal/UV arrays')
    return vertices, faces, normals, uv


def _normal_correction_input(actor, project, facial_times):
    """Decode the pinned correction data without calling its producer/evaluator."""
    binding = actor.get('normal_correction')
    if binding is None:
        return None
    if (not isinstance(binding, dict) or binding.get('schema') != 'imaginery.actor-normal-correction.v1'
            or binding.get('method') != 'posed_area_pre_skin' or not binding.get('identity')
            or actor['facial_composition'].get('loop')
            or actor['facial_composition'].get('start_seconds', 0) != 0):
        raise ValueError('Unsupported source normal correction policy or clock')
    dependency = binding.get('deformation') or {}
    path = (project / dependency['path']).resolve()
    if not path.is_relative_to(project) or _sha(path) != dependency.get('sha256'):
        raise ValueError('Source normal correction dependency changed or escaped its project')
    with np.load(path, allow_pickle=False) as data:
        times, deltas, owned = (data[key].copy() for key in ('times', 'deltas', 'owned'))
    rest = actor['rest_mesh']; vertex_count = len(rest['vertices'])
    if (times.dtype != np.dtype('<f4') or deltas.dtype != np.dtype('<f4') or owned.dtype != bool
            or times.ndim != 1 or len(times) < 2 or np.any(np.diff(times) <= 0)
            or not np.isfinite(times).all() or not np.isfinite(deltas).all()
            or deltas.shape != (len(times), vertex_count, 3) or owned.shape != (vertex_count,)
            or binding.get('vertex_count') != vertex_count or binding.get('sample_count') != len(times)
            or times[0] != np.float32(facial_times[0]) or times[-1] < np.float32(facial_times[-1])):
        raise ValueError('Source normal correction has invalid Float32 arrays or clip span')
    part_ids = binding.get('part_ids'); parts = {row['id']: row for row in rest['parts']}
    if (not isinstance(part_ids, list) or not part_ids or len(set(part_ids)) != len(part_ids)
            or any(part_id not in parts for part_id in part_ids)):
        raise ValueError('Source normal correction has invalid part ownership')
    expected_owned = np.zeros(vertex_count, dtype=bool); faces = np.asarray(rest['faces'])
    for part_id in part_ids:
        part = parts[part_id]
        expected_owned[np.unique(faces[part['face_start']:part['face_start'] + part['face_count']])] = True
    if not np.array_equal(owned, expected_owned) or np.any(deltas[:, ~owned] != 0):
        raise ValueError('Source normal correction changes protected normals or its part ownership')
    return {'binding': binding, 'times': times.astype(np.float64), 'deltas': deltas, 'owned': owned}


def compare_glb(source, samples, project_dir, glb_path):
    """Return a closed numeric report for actual endpoints and off-key samples."""
    from pygltflib import GLTF2
    path = Path(glb_path).resolve(); project = Path(project_dir).resolve()
    report = {'schema': SCHEMA, 'passed': False, 'artifact': {'path': str(path)},
              'limits': dict(LIMITS), 'checks': {}, 'samples': [], 'failures': [],
              'visual_acceptance_claimed': False, 'material_appearance_claimed': False,
              'scope': 'Actual native PLY corners versus independently decoded GLB morph/skin at declared times'}
    try:
        report['artifact'].update(sha256=_sha(path), bytes=path.stat().st_size)
        if source.get('units') != 'm' or source.get('up_axis') != 'Z' or len(source.get('actors', {})) != 1:
            raise ValueError('Consumer requires one native actor in the metre, Z-up source profile')
        if not samples or any(not np.isfinite(row['time_seconds']) for row in samples):
            raise ValueError('Consumer needs finite declared native samples')
        actor_id, actor = next(iter(source['actors'].items())); entity_id = actor['entity_id']
        report['actor_id'] = actor_id; report['entity_id'] = entity_id
        entity = next(row for row in source['entities'] if row['id'] == entity_id)
        expected_parts = {part.get('id'): part for part in _parts(entity)}
        if len(expected_parts) != len(_parts(entity)):
            raise ValueError('Source actor parts do not have unique identities')
        rest = actor['rest_mesh']; rest_parts = {part['id']: part for part in rest['parts']}
        if set(expected_parts) != set(rest_parts):
            raise ValueError('Source actor part ownership differs from its retained rest ranges')
        binding = actor.get('facial_composition') or {}
        if binding.get('normal_policy') != 'target_linear':
            raise ValueError('Continuous normal consumer requires explicit target_linear facial policy')
        deformation = binding['deformation']; dependency = (project / deformation['path']).resolve()
        if not dependency.is_relative_to(project) or _sha(dependency) != deformation['sha256']:
            raise ValueError('Source facial protection dependency changed or escaped its project')
        with np.load(dependency, allow_pickle=False) as data:
            active = data['active'].copy(); facial_target_count = len(data['basis'])
            facial_times = data['times'].copy(); facial_weights = data['weights'].copy()
        if active.dtype != bool or active.shape != (len(rest['vertices']),) or facial_target_count < 1:
            raise ValueError('Source facial protection mask or target count is invalid')
        correction = _normal_correction_input(actor, project, facial_times)
        correction_count = 0 if correction is None else len(correction['times'])
        target_count = facial_target_count + correction_count
        gltf = GLTF2().load(str(path))
        if (gltf.extras or {}).get('export_mode') not in ('source', 'animated') or len(gltf.skins) != 1:
            raise ValueError('Consumer requires a source/animated GLB with one native skin')
        actor_nodes = [i for i, node in enumerate(gltf.nodes)
                       if (node.extras or {}).get('imaginery_entity_id') == entity_id]
        if len(actor_nodes) != 1:
            raise ValueError('GLB does not retain exactly one native actor mesh node')
        actor_node = actor_nodes[0]; node = gltf.nodes[actor_node]
        if node.mesh is None or node.skin != 0:
            raise ValueError('Native actor node lost its mesh or skin ownership')
        if any(n.skin is not None and i != actor_node for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another node shares the native actor skin')
        if any(i != actor_node and n.mesh == node.mesh for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another node duplicates the owned native actor mesh')
        if any(i != actor_node and n.mesh is not None
               and any((p.extras or {}).get('source_entity_id') == entity_id
                       for p in gltf.meshes[n.mesh].primitives)
               for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another mesh claims an owned native actor primitive')
        skin = gltf.skins[0]
        if len(skin.joints) != len(set(skin.joints)) or len(skin.joints) != len(actor['rig']['joints']):
            raise ValueError('GLB joint order or count changed')
        if any((gltf.nodes[index].extras or {}).get('imaginery_joint_id') != joint['id']
               for index, joint in zip(skin.joints, actor['rig']['joints'])):
            raise ValueError('GLB joint identities differ from the retained native rig')
        inverse = _float_array(gltf, skin.inverseBindMatrices, 'MAT4').reshape(-1, 4, 4).transpose(0, 2, 1)
        if len(inverse) != len(skin.joints) or not np.all(inverse[:, 3] == [0, 0, 0, 1]):
            raise ValueError('Inverse bind array has a different count or nonaffine matrices')
        channels = _channels(gltf, actor_node, target_count)
        _, _, weight_times, exported_weights = next(row for row in channels if row[1] == 'weights')
        times = np.asarray([row['time_seconds'] for row in samples], dtype=float)
        # glTF's clock is Float32. An authored decimal endpoint such as 2.6
        # must count as that endpoint, rather than be mistaken for an off-key
        # observation because its decoded binary clock differs slightly.
        clock_times = times.astype(np.float32).astype(np.float64)
        checks = report['checks']
        checks['endpoint_samples'] = bool(np.any(clock_times == weight_times[0]) and np.any(clock_times == weight_times[-1]))
        checks['off_key_samples'] = bool(any(weight_times[0] < t < weight_times[-1]
            and not np.any(t == weight_times) for t in clock_times))
        mesh = gltf.meshes[node.mesh]; primitives = {}
        if correction is not None:
            exported_correction = (mesh.extras or {}).get('imaginery_normal_correction') or {}
            correction_binding = correction['binding']
            for key in ('schema', 'method', 'identity', 'source_input_identity', 'part_ids', 'vertex_count', 'sample_count'):
                if exported_correction.get(key) != correction_binding.get(key):
                    raise ValueError('GLB normal correction ownership differs from its source binding')
            if (exported_correction.get('deformation') or {}).get('sha256') != correction_binding['deformation']['sha256']:
                raise ValueError('GLB normal correction refers to different source bytes')
            face_clock = np.asarray(facial_times, dtype='<f4').astype(np.float64)
            face_values = np.asarray(facial_weights, dtype='<f4').astype(np.float64)
            if np.any(np.diff(face_clock) <= 0):
                raise ValueError('Source normal correction has colliding facial Float32 clock keys')
            expected_times = np.union1d(face_clock, correction['times'])
            expected_facial_weights = np.column_stack([np.interp(expected_times, face_clock, face_values[:, i])
                                                        for i in range(facial_target_count)])
            hats = np.eye(correction_count, dtype=np.float64)
            expected_correction_weights = np.column_stack([np.interp(expected_times, correction['times'], hats[:, i])
                                                            for i in range(correction_count)])
            expected_weights = np.column_stack((expected_facial_weights, expected_correction_weights)).astype(np.float32)
            if (not np.array_equal(weight_times, expected_times)
                    or not np.array_equal(exported_weights, expected_weights)
                    or not np.array_equal(mesh.weights, np.zeros(target_count))
                    or getattr(node, 'weights', None) is not None
                    and not np.array_equal(node.weights, np.zeros(target_count))):
                raise ValueError('GLB normal correction or original facial weight clock differs from its source')
            checks['normal_correction_source_support'] = True
            checks['normal_correction_shared_clock_exact'] = True
            report['normal_correction'] = {'identity': correction_binding['identity'],
                'facial_targets': facial_target_count, 'normal_only_targets': correction_count,
                'owned_vertices': int(correction['owned'].sum()), 'source_normals_rewritten': False}
        elif (mesh.extras or {}).get('imaginery_normal_correction') is not None:
            raise ValueError('GLB declares a normal correction absent from the authoritative source')
        for primitive in mesh.primitives:
            extra = primitive.extras or {}; part_id = extra.get('source_part_id')
            if (extra.get('source_entity_id') != entity_id or part_id not in expected_parts
                    or part_id in primitives or primitive.mode not in (None, 4)):
                raise ValueError('GLB triangle primitive has missing, duplicate or foreign part ownership')
            r = rest_parts[part_id]; start, end = r['vertex_start'], r['vertex_start'] + r['vertex_count']
            a = primitive.attributes
            if _attribute(a, 'JOINTS_1') is not None or _attribute(a, 'WEIGHTS_1') is not None:
                raise ValueError('More than four skin influences needs another consumer profile')
            positions = _float_array(gltf, _attribute(a, 'POSITION'), 'VEC3')
            normals = _float_array(gltf, _attribute(a, 'NORMAL'), 'VEC3')
            uv = _float_array(gltf, _attribute(a, 'TEXCOORD_0'), 'VEC2')
            indices = _accessor(gltf, primitive.indices, 'SCALAR')
            joints = _accessor(gltf, _attribute(a, 'JOINTS_0'), 'VEC4')
            weights = _float_array(gltf, _attribute(a, 'WEIGHTS_0'), 'VEC4')
            if (len(positions) != r['vertex_count'] or normals.shape != positions.shape or len(uv) != len(positions)
                    or indices.dtype.kind != 'u' or indices.size % 3 or indices.min() < 0 or indices.max() >= len(positions)
                    or joints.shape != weights.shape or weights.shape != (len(positions), 4)
                    or joints.dtype.kind != 'u' or joints.max() >= len(skin.joints) or np.any(weights < 0)
                    or not np.allclose(weights.sum(axis=1), 1, rtol=0, atol=.000001)):
                raise ValueError('GLB actor part has invalid arrays, skin dimensions or triangle indices')
            faces = indices.reshape(-1, 3)
            wanted_faces = np.asarray(rest['faces'])[r['face_start']:r['face_start'] + r['face_count']] - start
            wanted_positions = (np.asarray(rest['vertices'])[start:end] @ CONVERSION.T).astype(np.float32)
            if (not np.array_equal(faces, wanted_faces) or not np.array_equal(positions, wanted_positions)
                    or not np.array_equal(joints, np.asarray(actor['skin']['joint_indices'])[start:end])
                    or not np.array_equal(weights, np.asarray(actor['skin']['weights'], dtype=np.float32)[start:end])):
                raise ValueError('GLB changed retained rest vertices, face order or skin correspondence')
            if len(primitive.targets or []) != target_count:
                raise ValueError('GLB morph target count differs from authoritative source')
            p_deltas, n_deltas = [], []
            for target_index, target in enumerate(primitive.targets):
                supplied = {key for key, value in (target.items() if isinstance(target, dict) else vars(target).items()) if value is not None}
                nd = _float_array(gltf, _attribute(target, 'NORMAL'), 'VEC3')
                if target_index < facial_target_count:
                    if supplied != {'POSITION', 'NORMAL'}:
                        raise ValueError('This profile requires original facial morph POSITION/NORMAL only')
                    pd = _float_array(gltf, _attribute(target, 'POSITION'), 'VEC3')
                    if np.any(pd[~active[start:end]] != 0) or np.any(nd[~active[start:end]] != 0):
                        raise ValueError('GLB morph target changes a protected position or normal')
                else:
                    if supplied != {'NORMAL'}:
                        raise ValueError('Bound normal correction targets must contain NORMAL only')
                    pd = np.zeros_like(positions)
                    wanted = (correction['deltas'][target_index - facial_target_count, start:end].astype(np.float64)
                              @ CONVERSION.T).astype(np.float32)
                    if np.any(nd[~correction['owned'][start:end]] != 0):
                        raise ValueError('GLB normal correction target changes a protected normal')
                    if not np.array_equal(nd, wanted):
                        raise ValueError('GLB normal correction target differs from its pinned source bytes')
                if pd.shape != positions.shape or nd.shape != normals.shape:
                    raise ValueError('GLB morph arrays differ from retained vertex count')
                p_deltas.append(pd); n_deltas.append(nd)
            primitives[part_id] = {'positions': positions, 'normals': normals, 'uv': uv, 'faces': faces,
                'joints': joints, 'weights': weights, 'position_deltas': np.asarray(p_deltas),
                'normal_deltas': np.asarray(n_deltas)}
        checks['exact_part_ownership'] = set(primitives) == set(expected_parts)
        checks['protected_morph_deltas_exact'] = True
        if correction is not None:
            checks['normal_correction_target_bytes_exact'] = True
            checks['protected_correction_deltas_exact'] = True
        if not checks['exact_part_ownership']:
            raise ValueError('GLB is missing an owned actor part')
        for sample in samples:
            seconds = float(sample['time_seconds']); snapshot = sample['snapshot']
            observed_time = snapshot.get('timeline', {}).get('time')
            if observed_time != seconds:
                raise ValueError('Native observed snapshot has a different declared sample time')
            matches = [row for row in snapshot['entities'] if row['id'] == entity_id]
            if len(matches) != 1:
                raise ValueError('Native observed snapshot lost the actor entity')
            native = {part.get('id'): part for part in _parts(matches[0])}
            if len(native) != len(_parts(matches[0])) or set(native) != set(expected_parts):
                raise ValueError('Native observed snapshot changed actor part ownership')
            nodes = _sample_nodes(gltf, channels, seconds); worlds = _worlds(gltf, nodes)
            mesh_world = worlds[actor_node]; inverse_mesh = np.linalg.inv(mesh_world)
            palette = np.asarray([inverse_mesh @ worlds[index] @ inverse[i] for i, index in enumerate(skin.joints)])
            morph_weights = np.asarray(nodes[actor_node].weights if nodes[actor_node].weights is not None else mesh.weights, dtype=float)
            if morph_weights.shape != (target_count,) or not np.isfinite(morph_weights).all():
                raise ValueError('Evaluated GLB morph weights have invalid dimensions')
            native_world = _native_world(snapshot, entity_id)
            row = {'time_seconds': seconds, 'parts': []}; report['samples'].append(row)
            for part_id, part in primitives.items():
                position = part['positions'] + np.einsum('k,knj->nj', morph_weights, part['position_deltas'])
                normal = part['normals'] + np.einsum('k,knj->nj', morph_weights, part['normal_deltas'])
                _unit(normal)
                local_p = np.einsum('nk,nkij,nj->ni', part['weights'], palette[part['joints']],
                    np.column_stack((position, np.ones(len(position)))))[:, :3]
                local_n = np.einsum('nk,nkij,nj->ni', part['weights'], palette[part['joints'], :3, :3], normal)
                world_p = local_p @ mesh_world[:3, :3].T + mesh_world[:3, 3]
                world_n = _unit(local_n @ np.linalg.inv(mesh_world[:3, :3]))
                corners = part['faces'].ravel(); actual_p, actual_n = world_p[corners], world_n[corners]
                p, f, n, uv = _native_arrays(native[part_id], project); native_corners = f.ravel()
                expected_p = (p @ native_world[:3, :3].T + native_world[:3, 3]) @ CONVERSION.T
                expected_n = _unit(n @ np.linalg.inv(native_world[:3, :3])) @ CONVERSION.T
                if actual_p.shape != expected_p[native_corners].shape:
                    raise ValueError('Native and exported triangle corner counts differ')
                position_error = float(np.max(np.linalg.norm(actual_p - expected_p[native_corners], axis=1)))
                normal_error = float(np.max(np.abs(actual_n - expected_n[native_corners])))
                uv_exact = bool(np.array_equal(part['uv'][corners], uv[native_corners]))
                part_checks = {'position': position_error <= LIMITS['position_m'],
                    'normal': normal_error <= LIMITS['normal_component'], 'metric_uv': uv_exact}
                part_result = {'entity_id': entity_id, 'part_id': part_id, 'corner_count': len(corners),
                    'position_max_m': position_error, 'normal_component_max': normal_error,
                    'uv_exact': uv_exact, 'checks': part_checks}
                row['parts'].append(part_result)
                if not all(part_checks.values()):
                    report['failures'].append({'scope': {'time_seconds': seconds, 'part_id': part_id},
                        'reason': 'Decoded GLB corners differ from actual native position, normal or metric UV',
                        'checks': part_checks})
        checks['all_sampled_corners'] = not report['failures']
        report['passed'] = bool(all(checks.values()) and not report['failures'])
    except (ValueError, TypeError, KeyError, IndexError, OSError, StopIteration) as error:
        report['failures'].append({'scope': 'preflight_or_sample', 'reason': str(error), 'type': type(error).__name__})
    return report


def compare_materials(source, snapshot, project_dir, glb_path):
    """Check stable assignments and one painted part's actual channel values.

    The admitted image profile has existing base/roughness/normal PNG maps,
    common unrotated clamp/bilinear sampling, opaque output and no active field
    producer or additional image channel. Source and compiled material paths
    may differ after export capture. Private cache IDs are never equated.
    """
    from PIL import Image
    from pygltflib import GLTF2
    project = Path(project_dir).resolve(); path = Path(glb_path).resolve()
    helper_path = Path(__file__).with_name('qualify_surface_paint_v051.py')
    report = {'schema': 'imaginery.independent-face-material-consumer.v051', 'passed': False,
        'artifact': {'path': str(path)}, 'checks': {}, 'assignments': [], 'channels': {}, 'failures': [],
        'visual_acceptance_claimed': False,
        'scope': 'All visible source part assignments; one painted part original-map stroke equation, actual native and GLB channels/sampling; no cross-renderer appearance equivalence'}
    try:
        spec = importlib.util.spec_from_file_location('_face_normal_material_equation', helper_path)
        helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
        report['helper'] = {'path': str(helper_path), 'sha256': _sha(helper_path)}
        report['artifact'].update(sha256=_sha(path), bytes=path.stat().st_size)
        report['limits'] = {key: helper.LIMITS[key] for key in
            ('compiled_channel_maximum_error', 'glb_linear_base_maximum_error', 'glb_linear_roughness_maximum_error')}

        def inventory(scene):
            entities = {row['id']: row for row in scene['entities']}
            if len(entities) != len(scene['entities']):
                raise ValueError('Material source has duplicate entity ownership')

            def visible(identity, seen=()):
                if identity not in entities or identity in seen:
                    raise ValueError('Material source has invalid ancestry')
                entity = entities[identity]
                return bool(entity.get('visible', True)) and (not entity.get('parent') or visible(entity['parent'], (*seen, identity)))

            result = {}
            for entity in entities.values():
                if not visible(entity['id']):
                    continue
                geometry = entity.get('geometry') or {}
                multipart = bool(geometry.get('parts')) and geometry.get('render_parts') is not False
                for part in _parts(entity):
                    key = (entity['id'], part.get('id'))
                    if key in result:
                        raise ValueError('Material source has duplicate part ownership')
                    material = (part.get('material') if multipart else None) or entity.get('material') or 'default'
                    result[key] = {'entity': entity, 'part': part, 'material_id': material}
            return result

        original_parts, compiled_parts = inventory(source), inventory(snapshot)
        if set(original_parts) != set(compiled_parts):
            raise ValueError('Compiled snapshot changed visible source part ownership')
        paint_bindings = {}
        for entity in source['entities']:
            for binding in entity.get('params', {}).get('surface_paint', {}).get('parts', []):
                key = (entity['id'], binding['part_id'])
                if key not in original_parts or key in paint_bindings or not binding.get('strokes'):
                    raise ValueError('Paint stack has missing or duplicate visible part ownership')
                paint_bindings[key] = binding
        if len(paint_bindings) != 1:
            raise ValueError('This material consumer requires exactly one painted visible part')
        painted_key, binding = next(iter(paint_bindings.items()))
        gltf = GLTF2().load(str(path)); _worlds(gltf, gltf.nodes)
        primitives = {}
        for node in gltf.nodes:
            if node.mesh is None:
                continue
            for primitive in gltf.meshes[node.mesh].primitives:
                extra = primitive.extras or {}
                key = (extra.get('source_entity_id'), extra.get('source_part_id'))
                if key not in original_parts or key in primitives or (node.extras or {}).get('imaginery_entity_id') != key[0]:
                    raise ValueError('GLB changed or duplicated source material part ownership')
                if primitive.material is None or not 0 <= primitive.material < len(gltf.materials):
                    raise ValueError('GLB primitive lost its material assignment')
                primitives[key] = primitive
        if set(primitives) != set(original_parts):
            raise ValueError('GLB lost visible source material part ownership')
        checks = report['checks']; checks['exact_visible_part_ownership'] = True
        for key, row in original_parts.items():
            material = gltf.materials[primitives[key].material]
            observed_id = (material.extras or {}).get('imaginery_material_id')
            compiled_id = compiled_parts[key]['material_id']
            painted = key == painted_key
            okay = (isinstance(observed_id, str) and observed_id != row['material_id'] and compiled_id != row['material_id']
                    if painted else observed_id == row['material_id'] == compiled_id)
            checks['assignment:' + str(key)] = okay
            report['assignments'].append({'entity_id': key[0], 'part_id': key[1], 'painted': painted,
                'source_material_id': row['material_id'], 'compiled_material_id': compiled_id,
                'glb_material_id': observed_id, 'passed': okay})
        original = source['materials'][original_parts[painted_key]['material_id']]
        compiled = snapshot['materials'][compiled_parts[painted_key]['material_id']]
        strokes = binding['strokes']
        if (original.get('fields') or set(key for key, value in original.get('textures', {}).items() if value)
                != {'base_color', 'roughness', 'normal'} or float(original.get('opacity', 1)) != 1):
            raise ValueError('Painted material is outside the three existing opaque map profile')
        if any(stroke.get('falloff', 'smoothstep') != 'smoothstep' for stroke in strokes):
            raise ValueError('Unsupported authored stroke falloff')
        transforms = []
        for channel in ('base_color', 'roughness', 'normal'):
            texture = helper.texture_spec(original, channel)
            input_path = (project / texture['path']).resolve()
            if not input_path.is_relative_to(project) or input_path.suffix.lower() != '.png':
                raise ValueError('Source material needs retained PNG maps inside its project')
            if texture.get('sha256') and _sha(input_path) != texture['sha256']:
                raise ValueError('Source material PNG bytes changed')
            if helper.spec_sampling(texture) != {'wrap': 'clamp', 'filter': 'bilinear'}:
                raise ValueError('This material consumer admits common clamp/bilinear sampling')
            if channel in ('roughness', 'normal') and str(texture.get('color_space', 'linear')).lower() != 'linear':
                raise ValueError('Scalar and normal channels require linear source encoding')
            with Image.open(input_path) as image:
                if image.width * image.height > 16000000:
                    raise ValueError('Source image exceeds the retained 16 megapixel paint profile')
                if 'A' in image.getbands() and np.any(np.asarray(image.getchannel('A')) != 255):
                    raise ValueError('Nonopaque source map needs an alpha-aware consumer')
            transforms.append(helper.spec_transform(texture, original))
        if any(value != transforms[0] for value in transforms[1:]):
            raise ValueError('This material consumer requires one common map transform')
        material = gltf.materials[primitives[painted_key].material]; pbr = material.pbrMetallicRoughness
        if pbr is None or pbr.baseColorTexture is None or pbr.metallicRoughnessTexture is None or material.normalTexture is None:
            raise ValueError('GLB painted part lost required material channels')
        base_factor = np.asarray(pbr.baseColorFactor if pbr.baseColorFactor is not None else [1, 1, 1, 1], dtype=float)
        rough_factor = 1. if pbr.roughnessFactor is None else float(pbr.roughnessFactor)
        if base_factor.shape != (4,) or not np.isfinite(base_factor).all() or not np.isfinite(rough_factor):
            raise ValueError('GLB contains invalid material factors')
        checks['opaque_base_factor'] = base_factor[3] == 1 and material.alphaMode in (None, 'OPAQUE')
        packed = None
        for channel, info, component, factor in (
                ('base_color', pbr.baseColorTexture, None, base_factor[:3]),
                ('roughness', pbr.metallicRoughnessTexture, 1, rough_factor)):
            expected = helper.expected_channel(project, original, strokes, channel)
            native = helper.original_pixels(project, compiled, channel)
            equal_shape = native.shape == expected['linear'].shape
            native_error = float(np.max(np.abs(native - expected['linear']))) if equal_shape else None
            checks[channel + '_native_dimensions'] = equal_shape
            checks[channel + '_native_equation'] = native_error is not None and native_error <= helper.LIMITS['compiled_channel_maximum_error']
            unchanged = ~expected['affected']
            checks[channel + '_native_outside_strokes'] = bool(np.array_equal(native[unchanged], expected['original'][unchanged])) if equal_shape else False
            native_spec = helper.texture_spec(compiled, channel)
            checks[channel + '_native_sampling'] = helper.spec_sampling(native_spec) == helper.spec_sampling(expected['spec'])
            checks[channel + '_native_transform'] = helper.spec_transform(native_spec, compiled) == helper.spec_transform(expected['spec'], original)
            checks[channel + '_native_factor'] = compiled.get('texture_factors', {}).get(channel) == original.get('texture_factors', {}).get(channel)
            pixels, payload = helper.image_from_gltf(gltf, info)
            if channel == 'roughness':
                packed = pixels
            actual = helper.to_linear(pixels) * factor if component is None else pixels[..., component] * factor
            wanted = np.clip(expected['linear'] * np.asarray(original.get('texture_factors', {}).get(channel, 1)),
                             .001 if channel == 'roughness' else 0, 1)
            equal_shape = actual.shape == wanted.shape
            error = float(np.max(np.abs(actual - wanted))) if equal_shape else None
            checks[channel + '_glb_dimensions'] = equal_shape
            limit = helper.LIMITS['glb_linear_' + ('base' if channel == 'base_color' else 'roughness') + '_maximum_error']
            checks[channel + '_glb_equation_and_factor'] = error is not None and error <= limit
            sampling, observed_sampling = helper.gltf_sampling_checks(gltf, info, expected['spec'])
            checks.update({channel + '_glb_' + name: value for name, value in sampling.items()})
            extension = (info.extensions or {}).get('KHR_texture_transform', {})
            transform = {key: extension.get(key, default) for key, default in
                         (('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.0))}
            checks[channel + '_glb_transform'] = transform == helper.spec_transform(expected['spec'], original)
            report['channels'][channel] = {'native_maximum_linear_error': native_error, 'glb_maximum_linear_error': error,
                'dimensions': [expected['width'], expected['height']], 'affected_texels': int(expected['affected'].sum()),
                'embedded_image_sha256': hashlib.sha256(payload).hexdigest(), 'transform': transform,
                'sampling': observed_sampling, 'glb_factor': factor.tolist() if isinstance(factor, np.ndarray) else factor}
        before_normal = helper.texture_spec(original, 'normal'); after_normal = helper.texture_spec(compiled, 'normal')
        expected_normal = np.asarray(Image.open(project / before_normal['path']).convert('RGB'), dtype=float) / 255
        normal, payload = helper.image_from_gltf(gltf, material.normalTexture)
        checks['normal_native_bytes'] = _sha(project / before_normal['path']) == _sha(project / after_normal['path'])
        checks['normal_native_transform'] = helper.spec_transform(before_normal, original) == helper.spec_transform(after_normal, compiled)
        checks['normal_native_sampling'] = helper.spec_sampling(before_normal) == helper.spec_sampling(after_normal)
        checks['normal_glb_dimensions_and_texels'] = bool(np.array_equal(normal, expected_normal))
        normal_sampling, observed_sampling = helper.gltf_sampling_checks(gltf, material.normalTexture, before_normal)
        checks.update({'normal_glb_' + name: value for name, value in normal_sampling.items()})
        extension = (material.normalTexture.extensions or {}).get('KHR_texture_transform', {})
        transform = {key: extension.get(key, default) for key, default in
                     (('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.0))}
        checks['normal_glb_transform'] = transform == helper.spec_transform(before_normal, original)
        checks['normal_glb_strength'] = material.normalTexture.scale in (None, 1)
        metallic = float(original.get('metallic', 1 if original.get('type') == 'metal' else 0))
        metallic_factor = 1. if pbr.metallicFactor is None else float(pbr.metallicFactor)
        checks['packed_scalar_metallic'] = bool(np.max(np.abs(packed[..., 2] * metallic_factor - np.clip(metallic, 0, 1))) <= .0045)
        report['channels']['normal'] = {'dimensions': [normal.shape[1], normal.shape[0]],
            'embedded_image_sha256': hashlib.sha256(payload).hexdigest(), 'transform': transform, 'sampling': observed_sampling}
        report['painted_part'] = {'entity_id': painted_key[0], 'part_id': painted_key[1],
            'stroke_ids': [stroke['stroke_id'] for stroke in strokes]}
        report['passed'] = bool(all(checks.values()))
        if not report['passed']:
            report['failures'].append({'scope': 'material_equations_or_assignment',
                'failed_checks': [key for key, value in checks.items() if not value]})
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, StopIteration) as error:
        report['failures'].append({'scope': 'material_preflight', 'reason': str(error), 'type': type(error).__name__})
    return report

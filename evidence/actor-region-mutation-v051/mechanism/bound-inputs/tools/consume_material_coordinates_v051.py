"""Independent delivery consumer for per-corner actor material coordinates.

The source actor remains indexed in its original vertex space. Delivery seams
are proved against ordered source triangle corners and raw POSITION bytes,
then every skin and facial/normal-correction payload is gathered through that
independently recovered correspondence. Native PLY comparisons use triangle
corners, never an assumption of equal source and delivery vertex counts.

Only GLB decoding, interpolation, skin evaluation and PLY parsing are reused
from the existing independent consumer. No Studio coordinate, normal-basis,
deformation or exporter function is used to produce expected delivery arrays.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path

import numpy as np


SCHEMA = 'imaginery.independent-material-coordinate-consumer.v051'
LIMITS = {'position_m': .000001, 'normal_component': .000002,
          'base_color_linear': .009, 'scalar_channel': .0045}
CONVERSION = np.asarray([[1., 0, 0], [0, 0, 1], [0, -1, 0]])
_HELPER_PATH = Path(__file__).with_name('consume_face_normal_v051.py')
_SPEC = importlib.util.spec_from_file_location('_material_coordinate_glb_decoder', _HELPER_PATH)
_HELPER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HELPER)
_sha, _attribute, _accessor, _float_array = (_HELPER._sha, _HELPER._attribute,
                                         _HELPER._accessor, _HELPER._float_array)
_unit, _worlds, _channels, _sample_nodes = (_HELPER._unit, _HELPER._worlds,
                                         _HELPER._channels, _HELPER._sample_nodes)
_parts, _native_world, _native_arrays = (_HELPER._parts, _HELPER._native_world,
                                       _HELPER._native_arrays)
_normal_correction_input = _HELPER._normal_correction_input


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def _array_sha(value):
    return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()


def _f32_exact(actual, expected):
    a, b = np.asarray(actual), np.asarray(expected)
    return (a.shape == b.shape and np.isfinite(a).all() and np.isfinite(b).all()
            and np.ascontiguousarray(a, dtype='<f4').tobytes()
            == np.ascontiguousarray(b, dtype='<f4').tobytes())


def _pinned(root, reference, dependencies):
    if (not isinstance(reference, dict) or not isinstance(reference.get('path'), str)
            or not isinstance(reference.get('sha256'), str) or len(reference['sha256']) != 64):
        raise ValueError('Consumer requires a pinned source reference')
    path = (root / reference['path']).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Pinned source is absent or outside its project')
    payload = path.read_bytes()
    sha = hashlib.sha256(payload).hexdigest()
    if sha != reference['sha256']:
        raise ValueError('Pinned source bytes changed: ' + str(path))
    dependencies[str(path)] = sha
    return path, payload


def _area_normals(vertices, triangles):
    """Independently sum oriented triangle area vectors in source face order."""
    vertices = np.asarray(vertices, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    area = np.cross(vertices[triangles[:, 1]] - vertices[triangles[:, 0]],
                    vertices[triangles[:, 2]] - vertices[triangles[:, 0]])
    result = np.zeros(vertices.shape, dtype=np.float64)
    for corner in range(3):
        np.add.at(result, triangles[:, corner], area)
    lengths = np.linalg.norm(result, axis=1)
    valid = lengths > 0
    result[valid] /= lengths[valid, None]
    result[~valid] = [0, 0, 1]
    return result


def _face_source(actor, project, dependencies):
    binding = actor['facial_composition']
    if binding.get('normal_policy') != 'target_linear':
        raise ValueError('Consumer requires the retained target_linear normal policy')
    if binding.get('loop') or binding.get('start_seconds', 0) != 0:
        raise ValueError('This consumer profile requires an undelayed, nonlooping composed clip')
    _, payload = _pinned(project, binding['deformation'], dependencies)
    with np.load(io.BytesIO(payload), allow_pickle=False) as data:
        arrays = {key: data[key].copy() for key in ('rest', 'faces', 'basis', 'weights', 'times', 'active')}
    rest = actor['rest_mesh']; vertices = np.asarray(rest['vertices'], dtype=np.float64)
    faces = np.asarray(rest['faces'])
    basis, weights, times, active = (arrays[key] for key in ('basis', 'weights', 'times', 'active'))
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices)
            or faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu'
            or not len(faces) or faces.min() < 0 or faces.max() >= len(vertices)
            or arrays['rest'].shape != vertices.shape
            or not np.allclose(arrays['rest'], vertices, rtol=0, atol=.0000001)
            or not np.array_equal(arrays['faces'], faces)
            or basis.ndim != 3 or basis.shape[1:] != vertices.shape or len(basis) < 1
            or times.ndim != 1 or len(times) < 2 or times[0] != 0 or np.any(np.diff(times) <= 0)
            or weights.shape != (len(times), len(basis)) or active.dtype != bool
            or active.shape != (len(vertices),)
            or not all(np.isfinite(value).all() for value in (vertices, arrays['rest'], basis, weights, times))
            or np.any(basis[:, ~active] != 0)):
        raise ValueError('Pinned face arrays differ from their current rest owner or clock')
    raw = np.asarray(rest['normals'], dtype=np.float64)
    if raw.shape != vertices.shape:
        raise ValueError('Source actor has no complete authored rest normals')
    base = np.asarray(_unit(raw), dtype='<f4')
    deltas = np.zeros(basis.shape, dtype='<f4')
    support = np.zeros(basis.shape[:2], dtype=bool)
    for index, displacement in enumerate(np.asarray(basis, dtype=np.float64)):
        moved = np.any(displacement != 0, axis=1)
        touched = np.any(moved[faces], axis=1)
        support[index, faces[touched].reshape(-1)] = True
        support[index] &= active
        endpoint = np.asarray(_area_normals(arrays['rest'] + displacement, faces), dtype='<f4')
        owned = support[index]
        deltas[index, owned] = np.asarray(endpoint[owned].astype(np.float64)
                                          - base[owned].astype(np.float64), dtype='<f4')
    identity = binding.get('normal_basis') or {}
    expected = {'base_sha256': _array_sha(base), 'target_deltas_sha256': _array_sha(deltas),
                'active_sha256': _array_sha(active), 'support_sha256': _array_sha(support),
                'vertices': len(vertices), 'targets': len(basis), 'component_type': 'Float32',
                'policy': 'target_linear'}
    if any(identity.get(key) != value for key, value in expected.items()):
        raise ValueError('Independently reconstructed source normal basis differs from its pinned identity')
    arrays.update(normal_base=base, normal_deltas=deltas, normal_support=support)
    return arrays


def _source_coordinates(source, project, entity_id, part, rest_part, rest, dependencies):
    """Read original PLY and NPZ directly, including complete source ownership."""
    vertices, faces, normals, uv = _native_arrays(part, project)
    source_path = (project / part['path']).resolve()
    source_sha = _sha(source_path); dependencies[str(source_path)] = source_sha
    start = rest_part['vertex_start']; end = start + rest_part['vertex_count']
    first = rest_part['face_start']; last = first + rest_part['face_count']
    if (not np.array_equal(vertices, np.asarray(rest['vertices'])[start:end])
            or not np.array_equal(normals, np.asarray(rest['normals'])[start:end])
            or not np.array_equal(uv, np.asarray(rest['uv'])[start:end])
            or not np.array_equal(faces, np.asarray(rest['faces'])[first:last] - start)):
        raise ValueError('Authored source part changed its original actor arrays')
    reference = part.get('material_coordinates')
    result = {'uv_corners': np.asarray(uv[faces], dtype='<f4'), 'overlay': False,
              'source_mesh_sha256': source_sha, 'source_path': str(source_path)}
    if reference is None:
        return result
    document_path, payload = _pinned(project, reference, dependencies)
    document = json.loads(payload)
    owner = {'entity_id': entity_id, 'part_id': part.get('id')}
    if (document.get('schema') != 'imaginery.material-coordinates.v051'
            or document.get('owner') != owner or document.get('coordinate_space') != 'shader_uv'
            or document.get('triangle_count') != len(faces)
            or document.get('source_mesh', {}).get('sha256') != source_sha):
        raise ValueError('Material coordinate document changed original source part ownership')
    _pinned(project, document['source_mesh'], dependencies)
    coordinate_path, coordinate_payload = _pinned(project, document['coordinate_file'], dependencies)
    with np.load(io.BytesIO(coordinate_payload), allow_pickle=False) as data:
        if set(data.files) != {'uv_corners'}:
            raise ValueError('Coordinate NPZ must contain only uv_corners')
        corners = data['uv_corners'].copy()
    if (corners.dtype != np.dtype('<f4') or corners.shape != (len(faces), 3, 2)
            or not np.isfinite(corners).all() or np.max(np.abs(corners)) > 1000000000):
        raise ValueError('Pinned material coordinates are not finite Float32 triangle corners')
    corner_sha = _array_sha(corners)
    identity = _digest({'schema': 'imaginery.material-coordinates.v051', 'owner': owner,
                        'source_mesh_sha256': source_sha, 'triangle_count': len(corners),
                        'corner_uv_sha256': corner_sha})
    if document.get('corner_uv_sha256') != corner_sha or document.get('identity') != identity:
        raise ValueError('Coordinate document identity differs from independently decoded UV bytes')
    result.update(uv_corners=corners, overlay=True, identity=identity,
                  coordinate_file_sha256=document['coordinate_file']['sha256'],
                  coordinate_path=str(coordinate_path), document_path=str(document_path),
                  corner_uv_sha256=corner_sha)
    return result


def _delivery_mapping(extra, positions, faces, uv, rest_part, rest, coordinates):
    start = rest_part['vertex_start']; end = start + rest_part['vertex_count']
    first = rest_part['face_start']; last = first + rest_part['face_count']
    original = np.asarray(rest['faces'], dtype=np.int64)[first:last]
    if faces.shape != original.shape:
        raise ValueError('Delivered and original part triangle counts differ')
    if np.any(original < start) or np.any(original >= end):
        raise ValueError('Source triangle exceeds its original vertex owner')
    supplied = extra.get('imaginery_actor_vertex_indices')
    if coordinates['overlay']:
        if extra.get('imaginery_actor_vertex_start') != start:
            raise ValueError('Seam delivery lost its original part range')
        mapping = np.full(len(positions), -1, dtype=np.int64)
        for delivered, source_index in zip(faces.reshape(-1), original.reshape(-1)):
            previous = mapping[delivered]
            if previous != -1 and previous != source_index:
                raise ValueError('One delivered vertex merges different original source indices')
            mapping[delivered] = source_index
        if np.any(mapping < 0):
            raise ValueError('Seam delivery has vertices outside the original triangle-corner correspondence')
        if (not isinstance(supplied, list) or len(supplied) != len(mapping)
                or any(type(value) is not int for value in supplied)
                or not np.array_equal(mapping, supplied)):
            raise ValueError('GLB mapping extras differ from independently recovered original corners')
        if extra.get('imaginery_material_coordinates_identity') != coordinates['identity']:
            raise ValueError('GLB coordinate identity differs from the current pinned source')
        tuples = {(int(index), np.asarray(pair, dtype='<f4').tobytes()) for index, pair in zip(mapping, uv)}
        if len(tuples) != len(mapping):
            raise ValueError('Seam delivery duplicated a source vertex without a UV seam')
    else:
        if supplied is not None or extra.get('imaginery_material_coordinates_identity') is not None:
            raise ValueError('GLB declares an overlay absent from the current source part')
        if len(positions) != end - start or not np.array_equal(faces, original - start):
            raise ValueError('Unchanged part lost its original contiguous correspondence')
        mapping = np.arange(start, end, dtype=np.int64)
    wanted_positions = np.asarray(rest['vertices'], dtype=np.float64)[mapping] @ CONVERSION.T
    if not _f32_exact(positions, wanted_positions):
        raise ValueError('Delivered POSITION bytes differ from their independently mapped original vertices')
    if not np.array_equal(mapping[faces], original):
        raise ValueError('Delivered triangle corners differ from the original source triangles')
    if coordinates['overlay'] and not _f32_exact(uv[faces], coordinates['uv_corners']):
        raise ValueError('Delivered TEXCOORD_0 differs from pinned original coordinate corners')
    return mapping


def _admit_attachment_nodes(source, project, gltf, actor_id, actor_node, dependencies):
    """Admit only source-pinned child owners, without claiming their geometry."""
    references = source.get('actor_attachments')
    if not isinstance(references, dict) or not references:
        raise ValueError('Attachment parent scope requires declared source attachment bindings')
    entities = {entity['id']: entity for entity in source['entities']}
    if len(entities) != len(source['entities']):
        raise ValueError('Source repeats an entity owner')
    actor = source['actors'][actor_id]; parent_id = actor['entity_id']
    _worlds(gltf, gltf.nodes)
    parents = {child: index for index, node in enumerate(gltf.nodes) for child in node.children or []}
    admitted, child_ids, skin_ids = [], set(), {gltf.nodes[actor_node].skin}
    for attachment_id, reference in sorted(references.items()):
        # Portable JSON references carry their exact current byte hash and a
        # relocation identity, rather than the binary-reference immutable flag.
        document_path, payload = _pinned(project, reference, dependencies)
        document = json.loads(payload)
        entity_id = document.get('entity_id')
        if ((document.get('schema'), document.get('profile')) not in {
                ('imaginery.actor-vertex-attachment.v1', 'vertex_lbs'),
                ('imaginery.actor-surface-weight-attachment.v1', 'surface_weight_lbs')}
                or document.get('attachment_id') != attachment_id
                or document.get('parent_actor_id') != actor_id
                or document.get('parent_entity_id') != parent_id
                or sum(part['id'] == document.get('parent_part_id') for part in actor['rest_mesh']['parts']) != 1
                or entity_id not in entities or entity_id == parent_id or entity_id in child_ids):
            raise ValueError('Pinned attachment changed its unique parent or child ownership')
        child = entities[entity_id]
        if (child.get('parent') != parent_id or any(child.get(key) != expected for key, expected in
                [('position', [0, 0, 0]), ('rotation', [0, 0, 0]), ('scale', [1, 1, 1])])):
            raise ValueError('Source attachment child changed its declared parent or identity transform')
        coordinate_path, _ = _pinned(project, document['coordinates'], dependencies)
        matches = [index for index, node in enumerate(gltf.nodes)
                   if (node.extras or {}).get('imaginery_entity_id') == entity_id]
        if len(matches) != 1:
            raise ValueError('Declared attachment has missing or duplicate GLB node ownership')
        index = matches[0]; node = gltf.nodes[index]
        if (type(node.mesh) is not int or not 0 <= node.mesh < len(gltf.meshes)
                or type(node.skin) is not int or not 0 <= node.skin < len(gltf.skins)
                or node.skin in skin_ids or parents.get(index) != actor_node):
            raise ValueError('Declared attachment lost its own mesh, skin or direct parent node')
        if any(other != index and candidate.mesh == node.mesh for other, candidate in enumerate(gltf.nodes)):
            raise ValueError('Another GLB node shares a declared attachment mesh')
        expected_parts = [part.get('id') for part in _parts(child)]
        primitives = gltf.meshes[node.mesh].primitives
        actual_parts = [(primitive.extras or {}).get('source_part_id') for primitive in primitives]
        if (len(set(expected_parts)) != len(expected_parts) or len(actual_parts) != len(expected_parts)
                or set(actual_parts) != set(expected_parts)
                or any((primitive.extras or {}).get('source_entity_id') != entity_id
                       or primitive.mode not in (None, 4) for primitive in primitives)):
            raise ValueError('Declared attachment GLB primitive ownership differs from source')
        child_ids.add(entity_id); skin_ids.add(node.skin)
        admitted.append({'attachment_id': attachment_id, 'entity_id': entity_id,
                         'node_index': index, 'skin_index': node.skin,
                         'binding_path': str(document_path), 'binding_sha256': reference['sha256'],
                         'coordinate_path': str(coordinate_path),
                         'coordinate_sha256': document['coordinates']['sha256'],
                         'geometry_checked_here': False})
    expected_nodes = {actor_node, *(row['node_index'] for row in admitted)}
    if {index for index, node in enumerate(gltf.nodes) if node.skin is not None} != expected_nodes:
        raise ValueError('GLB contains an undeclared extra skinned node or lost a declared owner')
    if skin_ids != set(range(len(gltf.skins))):
        raise ValueError('GLB contains an undeclared extra skin or shared skin ownership')
    entity_nodes, joint_nodes = {}, set()
    for skin in gltf.skins:
        if (len(skin.joints) != len(actor['rig']['joints']) or len(set(skin.joints)) != len(skin.joints)
                or any(type(index) is not int or not 0 <= index < len(gltf.nodes) for index in skin.joints)
                or joint_nodes.intersection(skin.joints)):
            raise ValueError('Declared skin has invalid or shared joint-node ownership')
        joint_nodes.update(skin.joints)
    for index, node in enumerate(gltf.nodes):
        identity = (node.extras or {}).get('imaginery_entity_id')
        if identity is not None:
            if identity not in entities or identity in entity_nodes or index in joint_nodes:
                raise ValueError('GLB has an unknown or duplicate source entity node')
            entity_nodes[identity] = index
        elif index not in joint_nodes:
            raise ValueError('GLB contains an undeclared extra node')
        if node.mesh is not None and identity not in entities:
            raise ValueError('GLB mesh has no declared source entity owner')
    return admitted


def compare_glb(source, samples, root, glb_path, *, scope='complete_single_actor'):
    """Compare actual native samples and the current original actor with a GLB.

    Sampling coverage is reported explicitly. Both clip endpoints and at least
    one off-key sample are required for this continuous-animation profile.
    The opt-in parent_geometry_with_attachments scope validates the parent and
    source-pinned child ownership only. Callers must separately require the
    attachment geometry and strict material consumers; both omissions are
    explicit in its report. The existing complete single-actor default stays
    unchanged.
    """
    from pygltflib import GLTF2
    path = Path(glb_path).resolve(); project = Path(root).resolve()
    report = {'schema': SCHEMA, 'passed': False, 'artifact': {'path': str(path)},
              'limits': dict(LIMITS), 'checks': {}, 'samples': [], 'parts': [], 'failures': [],
              'visual_acceptance_claimed': False,
              'scope': 'Pinned original triangle corners, skin and morph bytes; evaluated native PLY corners; decoded compiled material pixels'}
    dependencies = {}; original_source = _digest(source)
    try:
        if scope not in {'complete_single_actor', 'parent_geometry_with_attachments'}:
            raise ValueError('Unknown independent actor consumer scope')
        report['consumer_scope'] = scope
        parent_only = scope == 'parent_geometry_with_attachments'
        if parent_only:
            report.update(scope='Original parent actor geometry and declared attachment ownership only',
                child_geometry_checked=False, material_pixels_checked=False,
                required_companion_consumers=['qualify_character_hair_v051.compare_attachments',
                                             'qualify_character_hair_v051.compare_card_materials'])
        report['artifact'].update(sha256=_sha(path), bytes=path.stat().st_size)
        if source.get('units') != 'm' or source.get('up_axis') != 'Z' or len(source.get('actors', {})) != 1:
            raise ValueError('Consumer requires one native actor in the metre, Z-up source profile')
        if not samples or any(not np.isfinite(row['time_seconds']) for row in samples):
            raise ValueError('Consumer needs finite declared native samples')
        actor_id, actor = next(iter(source['actors'].items())); entity_id = actor['entity_id']
        report.update(actor_id=actor_id, entity_id=entity_id)
        entities = [row for row in source['entities'] if row['id'] == entity_id]
        if len(entities) != 1:
            raise ValueError('Current source does not retain one owned actor entity')
        entity = entities[0]; expected_parts = {part.get('id'): part for part in _parts(entity)}
        rest = actor['rest_mesh']; rest_parts = {part['id']: part for part in rest['parts']}
        if (len(expected_parts) != len(_parts(entity)) or len(rest_parts) != len(rest['parts'])
                or set(expected_parts) != set(rest_parts)):
            raise ValueError('Source actor parts differ from their unique retained rest ranges')
        vertex_cursor = face_cursor = 0
        for part in rest['parts']:
            if (part['vertex_start'] != vertex_cursor or part['face_start'] != face_cursor
                    or type(part['vertex_count']) is not int or type(part['face_count']) is not int
                    or part['vertex_count'] < 1 or part['face_count'] < 1):
                raise ValueError('Actor rest part ranges are incomplete or overlapping')
            vertex_cursor += part['vertex_count']; face_cursor += part['face_count']
        if vertex_cursor != len(rest['vertices']) or face_cursor != len(rest['faces']):
            raise ValueError('Actor original parts do not cover the retained rest arrays')
        face_data = _face_source(actor, project, dependencies)
        active = face_data['active']; facial_target_count = len(face_data['basis'])
        facial_times, facial_weights = face_data['times'], face_data['weights']
        coordinates = {part_id: _source_coordinates(source, project, entity_id, part,
                           rest_parts[part_id], rest, dependencies)
                       for part_id, part in expected_parts.items()}
        correction = _normal_correction_input(actor, project, facial_times)
        if correction is not None:
            _pinned(project, correction['binding']['deformation'], dependencies)
        correction_count = 0 if correction is None else len(correction['times'])
        target_count = facial_target_count + correction_count
        gltf = GLTF2().load(str(path))
        if ((gltf.extras or {}).get('export_mode') not in ('source', 'animated')
                or (not parent_only and len(gltf.skins) != 1)):
            raise ValueError('Consumer requires a source/animated GLB with one native skin')
        actor_nodes = [i for i, node in enumerate(gltf.nodes)
                       if (node.extras or {}).get('imaginery_entity_id') == entity_id]
        if len(actor_nodes) != 1:
            raise ValueError('GLB does not retain exactly one native actor mesh node')
        actor_node = actor_nodes[0]; node = gltf.nodes[actor_node]
        if (type(node.mesh) is not int or not 0 <= node.mesh < len(gltf.meshes)
                or type(node.skin) is not int or not 0 <= node.skin < len(gltf.skins)
                or (not parent_only and node.skin != 0)):
            raise ValueError('Native actor node lost its mesh or skin ownership')
        admitted = (_admit_attachment_nodes(source, project, gltf, actor_id, actor_node, dependencies)
                    if parent_only else [])
        if not parent_only and any(n.skin is not None and i != actor_node for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another node shares the native actor skin')
        if any(i != actor_node and n.mesh == node.mesh for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another node duplicates the owned native actor mesh')
        if any(i != actor_node and n.mesh is not None
               and any((p.extras or {}).get('source_entity_id') == entity_id
                       for p in gltf.meshes[n.mesh].primitives)
               for i, n in enumerate(gltf.nodes)):
            raise ValueError('Another mesh claims an owned native actor primitive')
        skin = gltf.skins[node.skin]
        if (len(skin.joints) != len(set(skin.joints))
                or len(skin.joints) != len(actor['rig']['joints'])
                or any(type(index) is not int or not 0 <= index < len(gltf.nodes) for index in skin.joints)):
            raise ValueError('GLB joint order or count changed')
        if any((gltf.nodes[index].extras or {}).get('imaginery_joint_id') != joint['id']
               for index, joint in zip(skin.joints, actor['rig']['joints'])):
            raise ValueError('GLB joint identities differ from the retained native rig')
        inverse = _float_array(gltf, skin.inverseBindMatrices, 'MAT4').reshape(-1, 4, 4).transpose(0, 2, 1)
        conversion4 = np.eye(4); conversion4[:3, :3] = CONVERSION
        wanted_inverse = np.asarray([conversion4 @ np.asarray(joint['inverse_bind_matrix'])
                                     @ conversion4.T for joint in actor['rig']['joints']])
        if (len(inverse) != len(skin.joints) or not np.all(inverse[:, 3] == [0, 0, 0, 1])
                or not _f32_exact(inverse, wanted_inverse)):
            raise ValueError('Inverse bind bytes differ from the unchanged original rig')
        selected = gltf
        if parent_only:
            child_nodes = {row['node_index'] for row in admitted}
            if len(gltf.animations) != 1:
                raise ValueError('Consumer requires exactly one composed animation clip')
            targets = [(channel.target.node, channel.target.path) for channel in gltf.animations[0].channels]
            if len(targets) != len(set(targets)):
                raise ValueError('Multiple animation channels write the same node property')
            selected = copy.copy(gltf)
            animation = copy.copy(gltf.animations[0])
            animation.channels = [channel for channel in gltf.animations[0].channels
                if channel.target.path != 'weights' or channel.target.node not in child_nodes]
            selected.animations = [animation]
            report['attachment_ownership'] = admitted
            report['delegated_child_weight_channels'] = len(targets) - len(animation.channels)
            report['checks']['declared_attachment_ownership'] = True
        channels = _channels(selected, actor_node, target_count)
        _, _, weight_times, exported_weights = next(row for row in channels if row[1] == 'weights')
        times = np.asarray([row['time_seconds'] for row in samples], dtype=float)
        clock_times = times.astype(np.float32).astype(np.float64)
        checks = report['checks']
        checks['endpoint_samples'] = bool(np.any(clock_times == weight_times[0]) and np.any(clock_times == weight_times[-1]))
        checks['off_key_samples'] = bool(any(weight_times[0] < t < weight_times[-1]
            and not np.any(t == weight_times) for t in clock_times))
        if np.any(clock_times < weight_times[0]) or np.any(clock_times > weight_times[-1]):
            raise ValueError('Declared sample is outside the current original facial clip')
        mesh = gltf.meshes[node.mesh]; primitives = {}
        face_clock = np.asarray(facial_times, dtype='<f4').astype(np.float64)
        face_values = np.asarray(facial_weights, dtype='<f4').astype(np.float64)
        if np.any(np.diff(face_clock) <= 0):
            raise ValueError('Source has colliding facial Float32 clock keys')
        expected_times, expected_weights = face_clock, face_values
        if correction is not None:
            exported_correction = (mesh.extras or {}).get('imaginery_normal_correction') or {}
            correction_binding = correction['binding']
            for key in ('schema', 'method', 'identity', 'source_input_identity', 'part_ids', 'vertex_count', 'sample_count'):
                if exported_correction.get(key) != correction_binding.get(key):
                    raise ValueError('GLB normal correction ownership differs from its source binding')
            if (exported_correction.get('deformation') or {}).get('sha256') != correction_binding['deformation']['sha256']:
                raise ValueError('GLB normal correction refers to different source bytes')
            expected_times = np.union1d(face_clock, correction['times'])
            expected_facial_weights = np.column_stack([np.interp(expected_times, face_clock, face_values[:, i])
                                                       for i in range(facial_target_count)])
            hats = np.eye(correction_count, dtype=np.float64)
            expected_correction_weights = np.column_stack([np.interp(expected_times, correction['times'], hats[:, i])
                                                           for i in range(correction_count)])
            expected_weights = np.column_stack((expected_facial_weights, expected_correction_weights)).astype(np.float32)
            checks['normal_correction_source_support'] = True
            report['normal_correction'] = {'identity': correction_binding['identity'],
                'facial_targets': facial_target_count, 'normal_only_targets': correction_count,
                'owned_vertices': int(correction['owned'].sum()), 'source_normals_rewritten': False}
        elif (mesh.extras or {}).get('imaginery_normal_correction') is not None:
            raise ValueError('GLB declares a normal correction absent from the authoritative source')
        if (not np.array_equal(weight_times, expected_times)
                or not _f32_exact(exported_weights, expected_weights)
                or not np.array_equal(mesh.weights, np.zeros(target_count))
                or getattr(node, 'weights', None) is not None
                and not np.array_equal(node.weights, np.zeros(target_count))):
            raise ValueError('GLB original facial/correction weight clock differs from its pinned source')
        checks['morph_shared_clock_exact'] = True
        for primitive in mesh.primitives:
            extra = primitive.extras or {}; part_id = extra.get('source_part_id')
            if (extra.get('source_entity_id') != entity_id or part_id not in expected_parts
                    or part_id in primitives or primitive.mode not in (None, 4)):
                raise ValueError('GLB triangle primitive has missing, duplicate or foreign part ownership')
            r = rest_parts[part_id]; a = primitive.attributes
            if _attribute(a, 'JOINTS_1') is not None or _attribute(a, 'WEIGHTS_1') is not None:
                raise ValueError('More than four skin influences needs another consumer profile')
            positions = _float_array(gltf, _attribute(a, 'POSITION'), 'VEC3')
            normals = _float_array(gltf, _attribute(a, 'NORMAL'), 'VEC3')
            uv = _float_array(gltf, _attribute(a, 'TEXCOORD_0'), 'VEC2')
            indices = _accessor(gltf, primitive.indices, 'SCALAR')
            joints = _accessor(gltf, _attribute(a, 'JOINTS_0'), 'VEC4')
            weights = _float_array(gltf, _attribute(a, 'WEIGHTS_0'), 'VEC4')
            if (not len(positions) or normals.shape != positions.shape or uv.shape != (len(positions), 2)
                    or indices.dtype.kind != 'u' or not indices.size or indices.size % 3
                    or indices.max() >= len(positions) or joints.shape != weights.shape
                    or weights.shape != (len(positions), 4) or joints.dtype.kind != 'u'
                    or joints.max() >= len(skin.joints) or np.any(weights < 0)
                    or not np.allclose(weights.sum(axis=1), 1, rtol=0, atol=.000001)):
                raise ValueError('GLB actor part has invalid arrays, skin dimensions or triangle indices')
            faces = indices.reshape(-1, 3)
            mapping = _delivery_mapping(extra, positions, faces, uv, r, rest, coordinates[part_id])
            if (not np.array_equal(joints, np.asarray(actor['skin']['joint_indices'])[mapping])
                    or not _f32_exact(weights, np.asarray(actor['skin']['weights'])[mapping])
                    or not _f32_exact(normals, face_data['normal_base'][mapping].astype(np.float64) @ CONVERSION.T)):
                raise ValueError('GLB skin or base normal bytes differ from the unchanged mapped originals')
            if len(primitive.targets or []) != target_count:
                raise ValueError('GLB morph target count differs from authoritative source')
            p_deltas, n_deltas = [], []
            for target_index, target in enumerate(primitive.targets):
                supplied = {key for key, value in (target.items() if isinstance(target, dict) else vars(target).items()) if value is not None}
                nd = _float_array(gltf, _attribute(target, 'NORMAL'), 'VEC3')
                if target_index < facial_target_count:
                    if supplied != {'POSITION', 'NORMAL'}:
                        raise ValueError('Original facial targets must contain POSITION and NORMAL only')
                    pd = _float_array(gltf, _attribute(target, 'POSITION'), 'VEC3')
                    wanted_p = face_data['basis'][target_index, mapping].astype(np.float64) @ CONVERSION.T
                    wanted_n = face_data['normal_deltas'][target_index, mapping].astype(np.float64) @ CONVERSION.T
                    if not _f32_exact(pd, wanted_p) or not _f32_exact(nd, wanted_n):
                        raise ValueError('GLB facial target bytes differ from independently gathered original arrays')
                    if np.any(pd[~active[mapping]] != 0) or np.any(nd[~active[mapping]] != 0):
                        raise ValueError('GLB facial target changes a protected position or normal')
                else:
                    if supplied != {'NORMAL'}:
                        raise ValueError('Bound normal correction targets must contain NORMAL only')
                    pd = np.zeros_like(positions)
                    wanted_n = correction['deltas'][target_index - facial_target_count, mapping].astype(np.float64) @ CONVERSION.T
                    if (not _f32_exact(nd, wanted_n) or np.any(nd[~correction['owned'][mapping]] != 0)):
                        raise ValueError('GLB normal correction bytes differ from the unchanged mapped originals')
                if pd.shape != positions.shape or nd.shape != normals.shape:
                    raise ValueError('GLB morph array dimensions differ from delivery vertices')
                p_deltas.append(pd); n_deltas.append(nd)
            primitives[part_id] = {'positions': positions, 'normals': normals, 'uv': uv, 'faces': faces,
                'joints': joints, 'weights': weights, 'mapping': mapping,
                'position_deltas': np.asarray(p_deltas), 'normal_deltas': np.asarray(n_deltas)}
            report['parts'].append({'part_id': part_id, 'original_vertices': r['vertex_count'],
                'delivery_vertices': len(positions), 'original_triangles': len(faces),
                'coordinate_overlay': coordinates[part_id]['overlay'],
                'coordinate_identity': coordinates[part_id].get('identity'),
                'original_index_mapping_sha256': _array_sha(mapping.astype('<i8')),
                'pinned_uv_corner_sha256': (_array_sha(coordinates[part_id]['uv_corners'])
                                            if coordinates[part_id]['overlay'] else None),
                'exact_position_skin_base_normal_and_all_target_bytes': True})
        if set(primitives) != set(expected_parts):
            raise ValueError('GLB is missing an owned actor part')
        checks.update(exact_part_ownership=True, independently_recovered_corner_mapping=True,
            original_position_skin_and_normal_bytes=True, all_original_facial_target_bytes=True,
            protected_morph_deltas_exact=True, pinned_original_coordinate_corner_bytes=True)
        if correction is not None:
            checks.update(normal_correction_target_bytes_exact=True, protected_correction_deltas_exact=True)
        for sample in samples:
            seconds = float(sample['time_seconds']); snapshot = sample['snapshot']
            if snapshot.get('timeline', {}).get('time') != seconds:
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
                native_path = (project / native[part_id]['path']).resolve()
                native_sha = _sha(native_path); dependencies[str(native_path)] = native_sha
                expected_p = (p @ native_world[:3, :3].T + native_world[:3, 3]) @ CONVERSION.T
                expected_n = _unit(n @ np.linalg.inv(native_world[:3, :3])) @ CONVERSION.T
                if actual_p.shape != expected_p[native_corners].shape:
                    raise ValueError('Native and exported triangle corner counts differ')
                position_error = float(np.max(np.linalg.norm(actual_p - expected_p[native_corners], axis=1)))
                normal_error = float(np.max(np.abs(actual_n - expected_n[native_corners])))
                # An untouched part may already have a compiled metric paint
                # domain. Its current native shader coordinates, not its rest
                # mesh's former UVs, are the delivery contract. Only an owned
                # overlay must equal the independent pinned coordinate NPZ.
                wanted_uv = (coordinates[part_id]['uv_corners'].reshape(-1, 2)
                             if coordinates[part_id]['overlay'] else uv[native_corners])
                native_uv_exact = _f32_exact(uv[native_corners], wanted_uv)
                glb_uv_exact = _f32_exact(part['uv'][corners], wanted_uv)
                transport = native[part_id].get('material_coordinate_transport')
                if coordinates[part_id]['overlay']:
                    expected_transport = {'schema': 'imaginery.material-coordinate-transport.v051',
                        'binding_identity': coordinates[part_id]['identity'],
                        'source_mesh_sha256': coordinates[part_id]['source_mesh_sha256'],
                        'source_triangle_count': len(part['faces']), 'compiled_mesh_sha256': native_sha}
                    if not isinstance(transport, dict) or any(transport.get(k) != v for k, v in expected_transport.items()):
                        raise ValueError('Native material coordinate transport differs from pinned input or actual PLY bytes')
                elif transport is not None:
                    raise ValueError('Native part declares a coordinate transport absent from current source')
                part_checks = {'position': position_error <= LIMITS['position_m'],
                    'normal': normal_error <= LIMITS['normal_component'], 'uv': glb_uv_exact}
                if coordinates[part_id]['overlay']:
                    part_checks['native_uv_against_pinned_original_corners'] = native_uv_exact
                    part_checks['glb_uv_against_pinned_original_corners'] = glb_uv_exact
                row['parts'].append({'entity_id': entity_id, 'part_id': part_id,
                    'corner_count': len(corners), 'native_vertices': len(p), 'delivery_vertices': len(part['positions']),
                    'native_mesh_sha256': native_sha, 'position_max_m': position_error,
                    'uv_reference': 'pinned_original_coordinate_npz' if coordinates[part_id]['overlay'] else 'current_native_shader_uv',
                    'normal_component_max': normal_error, 'checks': part_checks})
                if not all(part_checks.values()):
                    report['failures'].append({'scope': {'time_seconds': seconds, 'part_id': part_id},
                        'reason': 'Actual native and GLB triangle corners differ from each other or pinned UV corners',
                        'checks': part_checks})
        checks['all_sampled_corners'] = not report['failures']
        if parent_only:
            report['materials'] = {'status': 'requires_separate_consumer', 'checked_here': False,
                'consumer': 'qualify_character_hair_v051.compare_card_materials',
                'reason': 'Native attachment part aliases require the source-pinned strict alias adapter'}
        else:
            report['materials'] = compare_materials(source, samples[0]['snapshot'], project, path)
            checks['decoded_compiled_materials'] = report['materials']['passed']
            if not checks['decoded_compiled_materials']:
                report['failures'].append({'scope': 'materials', 'reason': 'Decoded GLB material channels differ from native compiled snapshot'})
        checks['source_input_unchanged'] = original_source == _digest(source)
        checks['pinned_and_observed_dependencies_unchanged'] = all(_sha(Path(p)) == sha for p, sha in dependencies.items())
        checks['glb_unchanged_during_consumption'] = _sha(path) == report['artifact']['sha256']
        report['dependencies'] = [{'path': p, 'sha256': sha} for p, sha in sorted(dependencies.items())]
        report['source_sha256'] = original_source
        report['passed'] = bool(all(checks.values()) and not report['failures'])
    except (ValueError, TypeError, KeyError, IndexError, OSError, StopIteration, AttributeError, np.linalg.LinAlgError) as error:
        report['failures'].append({'scope': 'preflight_or_sample', 'reason': str(error), 'type': type(error).__name__})
    return report


def _material_inventory(scene):
    entities = {row['id']: row for row in scene['entities']}
    if len(entities) != len(scene['entities']):
        raise ValueError('Material source has duplicate entity ownership')

    def visible(identity, seen=()):
        if identity not in entities or identity in seen:
            raise ValueError('Material source has invalid ancestry')
        entity = entities[identity]
        return bool(entity.get('visible', True)) and (not entity.get('parent')
                or visible(entity['parent'], (*seen, identity)))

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


def _texture_spec(material, channel):
    value = material.get('textures', {}).get(channel)
    if value is None:
        return None
    if isinstance(value, str):
        return {'path': value}
    if not isinstance(value, dict) or not isinstance(value.get('path'), str):
        raise ValueError('Compiled texture lacks its actual image path')
    return value


def _linear(value):
    value = np.asarray(value, dtype=np.float64)
    return np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4)


def _native_pixels(project, spec, channel, dependencies):
    from PIL import Image
    path = (project / spec['path']).resolve()
    if not path.is_relative_to(project) or not path.is_file():
        raise ValueError('Compiled material image is absent or outside its project')
    sha = _sha(path)
    if spec.get('sha256') is not None and spec['sha256'] != sha:
        raise ValueError('Compiled material image differs from its pinned bytes')
    dependencies[str(path)] = sha
    high_range = path.suffix.lower() in {'.exr', '.hdr', '.pfm'}
    if high_range:
        import mitsuba as mi
        raw = np.asarray(mi.Bitmap(str(path)), dtype=np.float64)
        if raw.ndim == 2:
            raw = raw[..., None]
        values = np.repeat(raw, 3, axis=2) if raw.shape[2] == 1 else raw[..., :3]
    else:
        with Image.open(path) as image:
            if image.width * image.height > 16777216:
                raise ValueError('Image exceeds the bounded 16 megapixel consumer profile')
            if channel in ('base_color', 'normal'):
                values = np.asarray(image.convert('RGB'), dtype=np.float64) / 255
            else:
                raw = np.asarray(image)
                divisor = (1 if image.mode == 'F' else 65535 if image.mode.startswith('I;16')
                           or image.mode == 'I' and raw.max(initial=0) > 255 else 255)
                values = raw[..., :3].astype(np.float64).mean(axis=2) / divisor if raw.ndim == 3 else raw.astype(np.float64) / divisor
    if high_range and channel not in ('base_color', 'normal'):
        values = values.mean(axis=2)
    if (not np.isfinite(values).all() or values.size == 0 or values.shape[0] * values.shape[1] > 16777216):
        raise ValueError('Compiled image has invalid dimensions or nonfinite pixels')
    space = str(spec.get('color_space', 'linear' if channel != 'base_color' or high_range else 'srgb')).lower()
    if space not in ('linear', 'srgb') or channel != 'base_color' and space != 'linear':
        raise ValueError('Compiled image encoding differs from its channel semantics')
    return _linear(values) if space == 'srgb' else values


def _embedded_pixels(gltf, info, cache):
    from PIL import Image
    if info is None or type(info.index) is not int or not 0 <= info.index < len(gltf.textures):
        raise ValueError('GLB material has no valid texture index')
    texture = gltf.textures[info.index]
    if texture.extensions or type(texture.source) is not int or not 0 <= texture.source < len(gltf.images):
        raise ValueError('GLB texture needs a direct embedded image source')
    if texture.source not in cache:
        image = gltf.images[texture.source]
        if (image.uri is not None or image.mimeType not in ('image/png', 'image/jpeg')
                or type(image.bufferView) is not int or not 0 <= image.bufferView < len(gltf.bufferViews)):
            raise ValueError('GLB material image must be an embedded PNG or JPEG')
        view = gltf.bufferViews[image.bufferView]
        blob = gltf.binary_blob(); offset = view.byteOffset or 0
        if (len(gltf.buffers) != 1 or gltf.buffers[0].uri is not None or view.buffer != 0
                or offset < 0 or view.byteLength <= 0 or offset + view.byteLength > len(blob)
                or offset + view.byteLength > gltf.buffers[0].byteLength or view.byteStride is not None):
            raise ValueError('Embedded material image exceeds its actual GLB buffer')
        payload = blob[offset:offset + view.byteLength]
        with Image.open(io.BytesIO(payload)) as decoded:
            if decoded.width * decoded.height > 16777216:
                raise ValueError('Embedded image exceeds the bounded consumer profile')
            values = np.asarray(decoded.convert('RGBA'), dtype=np.float64) / 255
        cache[texture.source] = (values, hashlib.sha256(payload).hexdigest())
    return cache[texture.source]


def _sampling(gltf, info, spec, material):
    if info is None:
        raise ValueError('GLB lost a native material image channel')
    texture = gltf.textures[info.index]
    if type(texture.sampler) is not int or not 0 <= texture.sampler < len(gltf.samplers):
        raise ValueError('GLB texture needs its explicit observed sampler')
    sampler = gltf.samplers[texture.sampler]
    wrap = {'repeat': 10497, 'clamp': 33071, 'mirror': 33648}.get(spec.get('wrap', 'repeat'))
    filtering = spec.get('filter', 'bilinear')
    if wrap is None or filtering not in ('nearest', 'bilinear'):
        raise ValueError('Native texture has unsupported sampling')
    extension = (info.extensions or {}).get('KHR_texture_transform', {})
    if set(info.extensions or {}) - {'KHR_texture_transform'}:
        raise ValueError('GLB material texture has an unconsumed extension')
    if extension and 'KHR_texture_transform' not in (gltf.extensionsUsed or []):
        raise ValueError('GLB omits its used texture transform declaration')
    transform = {'scale': extension.get('scale', [1, 1]), 'offset': extension.get('offset', [0, 0]),
                 'rotation': extension.get('rotation', 0)}
    expected = {'scale': spec.get('uv_scale', material.get('texture_scale', [1, 1])),
                'offset': spec.get('uv_offset', material.get('texture_offset', [0, 0])),
                'rotation': np.deg2rad(spec.get('uv_rotation', 0)).item()}
    checks = {'texcoord_0': extension.get('texCoord', info.texCoord or 0) == 0,
        'wrap': sampler.wrapS == wrap and sampler.wrapT == wrap,
        'filter': (sampler.magFilter == 9728 and sampler.minFilter in (9728, 9984, 9986)
                   if filtering == 'nearest' else sampler.magFilter == 9729 and sampler.minFilter in (9729, 9985, 9987)),
        'transform': all(np.array_equal(transform[key], expected[key]) for key in expected)}
    return checks, {'wrap': spec.get('wrap', 'repeat'), 'filter': filtering, 'transform': transform}


def compare_materials(source, snapshot, root, glb_path):
    """Consume all visible compiled material channels and embedded GLB pixels.

    This verifies the renderer's actual compiled inputs against delivery. It
    does not treat a private cache ID as an equation proof, or claim that a
    renderer's BRDF is identical to glTF. Mapped-paint equation admission is
    a separate source authoring check; chart corners are proved by compare_glb.
    """
    from pygltflib import GLTF2
    project = Path(root).resolve(); path = Path(glb_path).resolve()
    report = {'schema': 'imaginery.independent-material-coordinate-pixels.v051', 'passed': False,
        'artifact': {'path': str(path)}, 'checks': {}, 'assignments': [], 'materials': [], 'failures': [],
        'visual_acceptance_claimed': False, 'mapped_paint_source_equation_claimed': False,
        'scope': 'Actual compiled native material channels versus independently decoded GLB images, factors and sampling'}
    dependencies = {}; before = _digest(source); snapshot_before = _digest(snapshot)
    try:
        report['artifact'].update(sha256=_sha(path), bytes=path.stat().st_size)
        original_parts, compiled_parts = _material_inventory(source), _material_inventory(snapshot)
        if set(original_parts) != set(compiled_parts):
            raise ValueError('Compiled snapshot changed visible source part ownership')
        painted = set()
        for entity in source['entities']:
            for binding in entity.get('params', {}).get('surface_paint', {}).get('parts', []):
                key = (entity['id'], binding['part_id'])
                if key not in original_parts or key in painted or not binding.get('strokes'):
                    raise ValueError('Paint stack has missing or duplicate visible part ownership')
                painted.add(key)
        gltf = GLTF2().load(str(path)); _worlds(gltf, gltf.nodes)
        primitives = {}; decoded_cache = {}; visited = set()
        for node in gltf.nodes:
            if node.mesh is None:
                continue
            for primitive in gltf.meshes[node.mesh].primitives:
                extra = primitive.extras or {}
                key = (extra.get('source_entity_id'), extra.get('source_part_id'))
                if (key not in original_parts or key in primitives
                        or (node.extras or {}).get('imaginery_entity_id') != key[0]
                        or type(primitive.material) is not int or not 0 <= primitive.material < len(gltf.materials)):
                    raise ValueError('GLB changed or duplicated visible source material part ownership')
                primitives[key] = primitive
        if set(primitives) != set(original_parts):
            raise ValueError('GLB lost visible source material part ownership')
        checks = report['checks']; checks['exact_visible_part_ownership'] = True
        for key, original in original_parts.items():
            material_index = primitives[key].material; delivered = gltf.materials[material_index]
            observed_id = (delivered.extras or {}).get('imaginery_material_id')
            compiled_id = compiled_parts[key]['material_id']
            okay = (isinstance(observed_id, str) and observed_id != original['material_id']
                    and compiled_id != original['material_id'] if key in painted
                    else observed_id == original['material_id'] == compiled_id)
            checks['assignment:' + str(key)] = okay
            report['assignments'].append({'entity_id': key[0], 'part_id': key[1], 'painted': key in painted,
                'source_material_id': original['material_id'], 'compiled_material_id': compiled_id,
                'glb_material_id': observed_id, 'passed': okay})
            cache_key = (compiled_id, material_index)
            if cache_key in visited:
                continue
            visited.add(cache_key); native = snapshot['materials'][compiled_id]
            kind = native.get('type', 'principled')
            if kind not in ('principled', 'diffuse', 'metal'):
                raise ValueError('Compiled material is outside the admitted opaque/alpha surface profile')
            if (set(k for k, v in native.get('textures', {}).items() if v) - {'base_color', 'roughness', 'metallic', 'opacity', 'normal'}
                    or native.get('fields') or native.get('layers') or native.get('displacement')):
                raise ValueError('Compiled material has an unconsumed channel or producer')
            pbr = delivered.pbrMetallicRoughness
            if pbr is None or delivered.occlusionTexture is not None or delivered.emissiveTexture is not None:
                raise ValueError('GLB has missing PBR or an unconsumed image channel')
            if np.any(np.asarray(delivered.emissiveFactor or [0, 0, 0]) != 0) or np.any(np.asarray(native.get('emission_color', [0, 0, 0])) != 0):
                raise ValueError('Emissive material needs a radiance consumer profile')
            factors = np.asarray(pbr.baseColorFactor if pbr.baseColorFactor is not None else [1, 1, 1, 1], dtype=float)
            rough_factor = 1. if pbr.roughnessFactor is None else float(pbr.roughnessFactor)
            metal_factor = 1. if pbr.metallicFactor is None else float(pbr.metallicFactor)
            if factors.shape != (4,) or not np.isfinite(factors).all() or not np.isfinite([rough_factor, metal_factor]).all():
                raise ValueError('GLB has nonfinite or invalid material factors')
            specs = {c: _texture_spec(native, c) for c in ('base_color', 'roughness', 'metallic', 'opacity', 'normal')}
            defaults = {'base_color': np.asarray(native.get('base_color', [.5, .5, .5])),
                        'roughness': max(.001, float(native.get('roughness', .4))),
                        'metallic': float(native.get('metallic', 1 if kind == 'metal' else 0)),
                        'opacity': float(native.get('opacity', 1))}
            expected = {}
            for channel, spec in specs.items():
                if spec is None:
                    if channel != 'normal':
                        expected[channel] = defaults[channel]
                    continue
                pixels = _native_pixels(project, spec, channel, dependencies)
                if channel == 'normal':
                    expected[channel] = pixels
                else:
                    factor = np.asarray(native.get('texture_factors', {}).get(channel, 1), dtype=float)
                    if (not np.isfinite(factor).all() or np.any(factor < 0) or factor.ndim > 1
                            or factor.size not in ({1, 3} if channel == 'base_color' else {1})):
                        raise ValueError('Compiled material contains an invalid channel factor')
                    expected[channel] = np.clip(pixels * factor, .001 if channel == 'roughness' else 0, 1)
            local_checks = {}; channel_reports = {}
            base_info, orm_info = pbr.baseColorTexture, pbr.metallicRoughnessTexture
            if bool(base_info is not None) != bool(specs['base_color'] or specs['opacity']):
                raise ValueError('GLB added or lost the compiled base/opacity texture')
            if bool(orm_info is not None) != bool(specs['roughness'] or specs['metallic']):
                raise ValueError('GLB added or lost the compiled scalar textures')
            if bool(delivered.normalTexture is not None) != bool(specs['normal']):
                raise ValueError('GLB added or lost the compiled normal texture')
            base_pixels = _embedded_pixels(gltf, base_info, decoded_cache) if base_info else None
            orm_pixels = _embedded_pixels(gltf, orm_info, decoded_cache) if orm_info else None
            channels = [('base_color', base_info, _linear(base_pixels[0][..., :3]) * factors[:3] if base_pixels else factors[:3]),
                        ('opacity', base_info, base_pixels[0][..., 3] * factors[3] if base_pixels else factors[3]),
                        ('roughness', orm_info, orm_pixels[0][..., 1] * rough_factor if orm_pixels else rough_factor),
                        ('metallic', orm_info, orm_pixels[0][..., 2] * metal_factor if orm_pixels else metal_factor)]
            if specs['normal']:
                normal_pixels = _embedded_pixels(gltf, delivered.normalTexture, decoded_cache)
                channels.append(('normal', delivered.normalTexture, normal_pixels[0][..., :3]))
                local_checks['normal_strength'] = delivered.normalTexture.scale in (None, 1)
            for channel, info, actual in channels:
                wanted = np.asarray(expected[channel]); actual = np.asarray(actual)
                if specs[channel] is not None and actual.shape != wanted.shape:
                    raise ValueError('GLB texture dimensions differ from compiled channel ' + channel)
                try:
                    error = float(np.max(np.abs(actual - wanted)))
                except ValueError as cause:
                    raise ValueError('GLB packed texture has incompatible channel dimensions') from cause
                limit = LIMITS['base_color_linear'] if channel == 'base_color' else LIMITS['scalar_channel']
                if info is None:
                    limit = .0000001
                local_checks[channel + '_pixels_and_factor'] = bool(error <= limit)
                channel_reports[channel] = {'maximum_error': error, 'limit': limit,
                    'dimensions': [actual.shape[1], actual.shape[0]] if actual.ndim >= 2 else None}
                if info is not None:
                    spec = (specs[channel] or specs['base_color'] or specs['opacity'] if channel in ('base_color', 'opacity')
                            else specs[channel] or specs['roughness'] or specs['metallic'])
                    sampling_checks, sampling = _sampling(gltf, info, spec, native)
                    local_checks.update({channel + '_' + name: value for name, value in sampling_checks.items()})
                    channel_reports[channel].update(sampling=sampling,
                        embedded_image_sha256=_embedded_pixels(gltf, info, decoded_cache)[1])
            alpha = 'OPAQUE'
            if specs['opacity'] or defaults['opacity'] < 1:
                alpha = 'MASK' if (specs['opacity'] and str(native.get('alpha_mode', '')).lower() == 'mask'
                                  and np.all(np.isin(expected['opacity'], [0, 1]))) else 'BLEND'
            local_checks['alpha_mode'] = (delivered.alphaMode or 'OPAQUE') == alpha
            if alpha == 'MASK':
                local_checks['alpha_cutoff'] = delivered.alphaCutoff == float(native.get('alpha_cutoff', .5))
            local_checks['double_sided'] = bool(delivered.doubleSided) == bool(native.get('native', {}).get('two_sided', native.get('two_sided', kind == 'diffuse')))
            extensions = delivered.extensions or {}
            known_extensions = {'KHR_materials_ior', 'KHR_materials_specular', 'KHR_materials_clearcoat', 'KHR_materials_transmission'}
            if set(extensions) - known_extensions:
                raise ValueError('GLB material contains an unconsumed extension')
            if any(name not in (gltf.extensionsUsed or []) for name in extensions):
                raise ValueError('GLB material omits an extension declaration')
            local_checks['ior'] = extensions.get('KHR_materials_ior', {}).get('ior', 1.5) == float(native.get('ior', 1.5))
            local_checks['specular'] = extensions.get('KHR_materials_specular', {}).get('specularFactor', 1) == (0 if kind == 'diffuse' else 1)
            clearcoat = float(native.get('clearcoat', 0))
            local_checks['clearcoat'] = extensions.get('KHR_materials_clearcoat', {}).get('clearcoatFactor', 0) == clearcoat
            if clearcoat:
                local_checks['clearcoat_roughness'] = extensions.get('KHR_materials_clearcoat', {}).get('clearcoatRoughnessFactor', 0) == 1 - float(native.get('native', {}).get('clearcoat_gloss', .8))
            local_checks['transmission'] = extensions.get('KHR_materials_transmission', {}).get('transmissionFactor', 0) == float(native.get('transmission', 0))
            item = {'compiled_material_id': compiled_id, 'glb_material_id': observed_id,
                    'channels': channel_reports, 'checks': local_checks, 'passed': bool(all(local_checks.values()))}
            report['materials'].append(item)
            checks['material:' + compiled_id + ':' + str(material_index)] = item['passed']
        checks['inputs_unchanged'] = before == _digest(source) and snapshot_before == _digest(snapshot)
        checks['observed_images_unchanged'] = all(_sha(Path(p)) == sha for p, sha in dependencies.items())
        checks['glb_unchanged_during_consumption'] = _sha(path) == report['artifact']['sha256']
        report['dependencies'] = [{'path': p, 'sha256': sha} for p, sha in sorted(dependencies.items())]
        report['passed'] = bool(all(checks.values()))
        if not report['passed']:
            report['failures'].append({'scope': 'material_channels_or_assignments',
                'failed_checks': [key for key, value in checks.items() if not value]})
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, StopIteration) as error:
        report['failures'].append({'scope': 'material_preflight', 'reason': str(error), 'type': type(error).__name__})
    return report

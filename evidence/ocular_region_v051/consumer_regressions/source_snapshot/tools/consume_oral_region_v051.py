"""Consume actual oral GLB data against retained source and native PLY samples.

The independent .5 decoder supplies morph/skin corner comparison. This module
adds source jaw-clock equations, rigid dental shape checks, oral materials,
and original OBJ/MHCLO corner correspondence for the MakeHuman profile. It
does not call a Studio deformation, oral binding, proxy, or material evaluator.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path

import numpy as np


HELPER_PATH = Path(__file__).with_name('consume_face_normal_v051.py')
_SPEC = importlib.util.spec_from_file_location('_oral_independent_face_consumer', HELPER_PATH)
face = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(face)
SCHEMA = 'imaginery.independent-oral-region-consumer.v051'
LIMITS = {'position_m': .000001, 'rigidity_m': .000001,
          'rotation_component': .000002, 'source_corner_m': .0000001}
ROLES = {'upper_teeth', 'lower_teeth', 'lining', 'tongue'}


def _dependency(reference, project):
    path = (project / reference['path']).resolve()
    if (not path.is_relative_to(project) or not path.is_file()
            or face._sha(path) != reference.get('sha256')):
        raise ValueError('Oral source dependency is missing, changed, or outside its project')
    return path


def _arrays(reference, project):
    with np.load(_dependency(reference, project), allow_pickle=False) as data:
        return {name: data[name].copy() for name in data.files}


def _semantic_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _skin_transfer(actor, binding, support, project):
    """Reconstruct old vertex rows from the retained pre-bind skin, not flags."""
    mode = binding.get('skin_transfer', 'parent_fraction')
    if mode not in ('parent_fraction', 'source_total_fraction'):
        raise ValueError('Oral source declares an unsupported skin-transfer policy')
    previous = json.loads(_dependency(binding['rebind']['previous_skin'], project).read_text())
    old_indices = np.asarray(previous['joint_indices']); old_weights = np.asarray(previous['weights'], dtype=float)
    count = binding['old_vertex_count']; fraction = support['jaw_fraction']
    joints = [row['id'] for row in actor['rig']['joints']]
    jaw = joints.index(binding['jaw']['joint_id']); parent = joints.index(binding['jaw']['parent_joint_id'])
    indices = np.asarray(actor['skin']['joint_indices'])[:count]
    weights = np.asarray(actor['skin']['weights'], dtype=float)[:count]
    if (old_indices.shape != (count, 4) or old_weights.shape != old_indices.shape
            or indices.shape != old_indices.shape or weights.shape != old_weights.shape
            or old_indices.dtype.kind not in 'iu' or indices.dtype.kind not in 'iu'
            or old_indices.min() < 0 or old_indices.max() >= jaw
            or indices.min() < 0 or indices.max() >= len(joints)
            or not np.isfinite(old_weights).all() or not np.isfinite(weights).all()
            or np.any(old_weights < 0) or np.any(weights < 0)
            or fraction.shape != (count,) or not np.isfinite(fraction).all()
            or np.any(fraction < 0) or np.any(fraction > 1)):
        raise ValueError('Retained prior oral skin or current rows are malformed')
    original = np.zeros((count, len(joints))); current = np.zeros_like(original)
    for column in range(4):
        original[np.arange(count), old_indices[:, column]] += old_weights[:, column]
        current[np.arange(count), indices[:, column]] += weights[:, column]
    expected = original.copy()
    if mode == 'source_total_fraction':
        expected *= 1 - fraction[:, None]
        expected[:, jaw] = original.sum(1) * fraction
    else:
        expected[:, jaw] = original[:, parent] * fraction
        expected[:, parent] = original[:, parent] - expected[:, jaw]
    zero = fraction == 0
    # The source uses Float64 arithmetic. Summation order may differ after
    # duplicate joint columns are combined; this bound is floating precision.
    bound = float(16 * np.finfo(np.float64).eps * max(1., float(np.abs(original).sum(1).max())))
    checks = {
        'prior_skin_semantic_digest': _semantic_hash(previous) == binding['rebind']['previous_skin_sha256'],
        'prior_skin_rest_identity': previous['mesh_identity'] == binding['rebind']['previous_rest_identity'],
        'prior_skin_rig_identity': previous['rig_identity'] == binding['rebind']['previous_rig_identity'],
        'old_joint_order': jaw == len(joints) - 1 and previous['joint_order'] == joints[:jaw]
                           and actor['skin']['joint_order'] == joints,
        'zero_support_rows_exact': np.array_equal(indices[zero], old_indices[zero]) and np.array_equal(weights[zero], old_weights[zero]),
        'jaw_share_matches_policy': bool(np.max(np.abs(current[:, jaw] - expected[:, jaw])) <= bound),
        'old_influence_transfer_matches_policy': bool(np.max(np.abs(current[:, :jaw] - expected[:, :jaw])) <= bound),
        'neutral_body_rebind_declared': binding['rebind'].get('body_motion_inside_jaw_support_rebound') is (mode == 'source_total_fraction'),
    }
    return {'mode': mode, 'checks': checks, 'old_vertices': count,
            'positive_source_support_vertices': int(np.count_nonzero(fraction)),
            'zero_source_support_vertices': int(zero.sum()),
            'source_weight_component_bound': bound,
            'jaw_weight_max_error': float(np.max(np.abs(current[:, jaw] - expected[:, jaw]))),
            'old_influence_max_error': float(np.max(np.abs(current[:, :jaw] - expected[:, :jaw]))),
            'previous_skin_file_sha256': binding['rebind']['previous_skin']['sha256'],
            'passed': all(checks.values())}


def _normalised_original_weights(document, vertex_count):
    """Independent original MHW accumulation in its authored Float32 order."""
    rows = []
    total = np.zeros(vertex_count, dtype=np.float32)
    for name, entries in document['weights'].items():
        indices = np.asarray([entry[0] for entry in entries], dtype=np.int64)
        values = np.asarray([entry[1] for entry in entries], dtype=np.float32)
        if (indices.size and (indices.min() < 0 or indices.max() >= vertex_count)
                or not np.isfinite(values).all() or np.any(values < 0)):
            raise ValueError('Original MakeHuman weights contain invalid source ownership')
        np.add.at(total, indices, values)
        rows.append((name, indices, values))
    result = np.zeros((len(rows), vertex_count), dtype=np.float32)
    for row, (_, indices, values) in enumerate(rows):
        if np.any(total[indices] == 0):
            raise ValueError('Original MakeHuman weighted vertex has no normalization total')
        np.add.at(result[row], indices, values / total[indices])
    result[result <= np.float32(.0001)] = 0
    names = [row[0] for row in rows]
    if np.any(total == 0):
        if 'root' not in names:
            raise ValueError('Original unweighted MakeHuman vertices have no declared root')
        result[names.index('root'), total == 0] = 1
    return names, result, total


def _makehuman_jaw_ownership(actor, binding, base, source_indices, source_rig, project):
    weights_refs = [row for row in binding['sources'] if row.get('sha256') ==
                    '0f3641d651ae3d00ad6b4ccee43142edb109d3bd909d27d9e4139ef1beed8625']
    if len(weights_refs) != 1:
        raise ValueError('MakeHuman consumer lost its exact original authored weights')
    names, normalized, total = _normalised_original_weights(
        json.loads(_dependency(weights_refs[0], project).read_text()), len(base))
    descendants = set()
    for name in source_rig['bones']:
        chain = set(); current = name
        while current is not None:
            if current in chain or current not in source_rig['bones']:
                raise ValueError('Original jaw ancestry is cyclic or missing')
            chain.add(current)
            if current == 'jaw':
                descendants.add(name); break
            current = source_rig['bones'][current].get('parent')
    selected = [i for i, name in enumerate(names) if name in descendants]
    source_fraction = normalized[selected].sum(axis=0, dtype=np.float64)[source_indices]
    trace = _arrays(binding['source_provenance']['derived_source_arrays'], project)
    active = trace['retained_active_ownership']
    part = next(row for row in actor['rest_mesh']['parts'] if row['id'] == binding['skin_part_id'])
    start, end = part['vertex_start'], part['vertex_start'] + part['vertex_count']
    if active.shape != source_fraction.shape or active.dtype.kind != 'b':
        raise ValueError('Retained MakeHuman oral ownership has invalid source dimensions')
    deformation = _arrays(actor['facial_composition']['deformation'], project)
    support = _arrays(binding['support'], project)
    expected = np.zeros(binding['old_vertex_count'])
    expected[start:end] = np.where(active, source_fraction, 0)
    checks = {
        'source_total_policy_declared': binding.get('skin_transfer') == 'source_total_fraction',
        'original_bone_order': names == binding['source_provenance']['bone_order'],
        'original_jaw_descendants': sorted(descendants) == sorted(binding['source_provenance']['jaw_descendants']),
        'source_vertex_correspondence': np.array_equal(trace['source_vertex_indices'], source_indices),
        'original_float32_totals': np.array_equal(trace['raw_weight_total_float32'], total),
        'original_normalized_float32_weights': np.array_equal(trace['normalized_bone_weights_float32'], normalized),
        'original_jaw_fraction': np.array_equal(trace['jaw_source_fraction'], source_fraction),
        'retained_face_ownership': np.array_equal(active, deformation['active'][start:end]),
        'source_fraction_on_owned_support': np.array_equal(support['jaw_fraction'], expected),
    }
    return {'original_weights_sha256': weights_refs[0]['sha256'], 'checks': checks,
            'weighted_jaw_descendants': [names[i] for i in selected],
            'owned_source_jaw_vertices': int(np.count_nonzero(expected)),
            'passed': all(checks.values())}


def _axis_rotation(axis, angle_deg):
    axis = np.asarray(axis, dtype=float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or abs(np.linalg.norm(axis) - 1) > .000001:
        raise ValueError('Source oral hinge axis is not a unit vector')
    x, y, z = axis
    skew = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    angle = np.radians(angle_deg)
    return np.eye(3) + np.sin(angle) * skew + (1 - np.cos(angle)) * (skew @ skew)


def _source_weights(binding, data, seconds):
    local = float(seconds) - float(binding['start_seconds'])
    if local < data['times'][0]:
        return np.zeros(data['weights'].shape[1])
    if binding.get('loop'):
        local = data['times'][0] + (local - data['times'][0]) % (data['times'][-1] - data['times'][0])
    return np.array([np.interp(local, data['times'], row) for row in data['weights'].T])


def _export_clock(binding, data):
    times = np.asarray(data['times'], dtype=float) + float(binding['start_seconds'])
    weights = np.asarray(data['weights'], dtype=float)
    if times[0] > 0:
        before = float(np.nextafter(np.float32(times[0]), np.float32(-np.inf)))
        prefix = [0., before] if before > 0 else [0.]
        times = np.r_[prefix, times]
        weights = np.vstack([np.zeros((len(prefix), weights.shape[1])), weights])
    return times.astype(np.float32).astype(float), weights.astype(np.float32).astype(float)


def _rigidity(rest, actual, triangles):
    """Fit one orientation-preserving rigid transform to every decoded vertex."""
    origin, centre = rest.mean(0), actual.mean(0)
    u, _, vt = np.linalg.svd((rest - origin).T @ (actual - centre))
    correction = np.eye(3); correction[-1, -1] = np.linalg.det(u @ vt)
    rotation = u @ correction @ vt
    reconstructed = (rest - origin) @ rotation + centre
    error = float(np.linalg.norm(reconstructed - actual, axis=1).max())
    edges = np.vstack([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    lengths = np.linalg.norm(rest[edges[:, 0]] - rest[edges[:, 1]], axis=1)
    changed = np.linalg.norm(actual[edges[:, 0]] - actual[edges[:, 1]], axis=1)
    edge_error = float(np.max(np.abs(changed - lengths)))
    return {'rigid_fit_max_m': error, 'edge_length_max_m': edge_error,
            'passed': error <= LIMITS['rigidity_m'] and edge_error <= LIMITS['rigidity_m']}


def _embedded_image(gltf, info):
    from PIL import Image
    if info.texCoord not in (None, 0) or not 0 <= info.index < len(gltf.textures):
        raise ValueError('Oral diffuse texture has invalid UV or texture ownership')
    texture = gltf.textures[info.index]
    if texture.source is None or not 0 <= texture.source < len(gltf.images):
        raise ValueError('Oral texture has no embedded image')
    image = gltf.images[texture.source]
    if image.uri is not None or image.mimeType != 'image/png' or image.bufferView is None:
        raise ValueError('Oral material consumer requires an embedded PNG')
    view = gltf.bufferViews[image.bufferView]; start = view.byteOffset or 0
    payload = gltf.binary_blob()[start:start + view.byteLength]
    if view.buffer != 0 or len(payload) != view.byteLength:
        raise ValueError('Embedded oral image exceeds its buffer')
    with Image.open(io.BytesIO(payload)) as decoded:
        rgba = np.asarray(decoded.convert('RGBA'))
    return rgba, payload, texture


def _materials(source, samples, project, gltf, primitives, entity_id, components):
    from PIL import Image
    entity = next(row for row in source['entities'] if row['id'] == entity_id)
    parts = {part['id']: part for part in face._parts(entity)}
    rows = []
    for component in components.values():
        part_id = component['part_id']; primitive = primitives[part_id]['primitive']
        material_id = parts[part_id].get('material') or entity.get('material') or 'default'
        material = source['materials'][material_id]
        if primitive.material is None or not 0 <= primitive.material < len(gltf.materials):
            raise ValueError('Oral primitive lost its actual material index')
        actual = gltf.materials[primitive.material]; pbr = actual.pbrMetallicRoughness
        if pbr is None or material.get('fields') or material.get('layers'):
            raise ValueError('Oral material is outside the direct diffuse PBR consumer profile')
        channels = {key for key, value in material.get('textures', {}).items() if value}
        if channels - {'base_color'} or float(material.get('opacity', 1)) != 1:
            raise ValueError('Oral material requires opaque scalar PBR with optional diffuse map')
        checks = {'actual_assignment': (actual.extras or {}).get('imaginery_material_id') == material_id,
                  'opaque': actual.alphaMode in (None, 'OPAQUE'),
                  'roughness': abs(float(pbr.roughnessFactor if pbr.roughnessFactor is not None else 1) -
                                   max(.001, float(material.get('roughness', .4)))) <= .000000001,
                  'metallic': abs(float(pbr.metallicFactor if pbr.metallicFactor is not None else 1) -
                                  float(material.get('metallic', 0))) <= .000000001,
                  'sidedness': bool(actual.doubleSided) == bool(material.get('native', {}).get('two_sided', material.get('two_sided', False))),
                  'no_extra_texture_channels': pbr.metallicRoughnessTexture is None and actual.normalTexture is None}
        native_ids = []
        for sample in samples:
            native = next(row for row in sample['snapshot']['entities'] if row['id'] == entity_id)
            part = next(row for row in face._parts(native) if row['id'] == part_id)
            native_ids.append(part.get('material') or native.get('material') or 'default')
        checks['native_assignment'] = all(value == material_id for value in native_ids)
        factor = np.asarray(pbr.baseColorFactor if pbr.baseColorFactor is not None else [1., 1., 1., 1.])
        row = {'part_id': part_id, 'role': component['role'], 'source_material_id': material_id,
               'actual_material_index': primitive.material, 'checks': checks}
        if 'base_color' in channels:
            spec = material['textures']['base_color']
            if not isinstance(spec, dict) or not spec.get('sha256'):
                raise ValueError('Oral diffuse map requires retained byte identity')
            source_path = _dependency(spec, project)
            with Image.open(source_path) as decoded:
                original = np.asarray(decoded.convert('RGB'), dtype=float) / 255
            if str(spec.get('color_space', 'sRGB')).lower() != 'srgb':
                raise ValueError('This oral diffuse profile consumes original sRGB PNG maps')
            texture_factor = np.asarray(material.get('texture_factors', {}).get('base_color', 1), dtype=float)
            if np.any(texture_factor != 1):
                raise ValueError('This oral source profile retains neutral diffuse texture factors')
            if pbr.baseColorTexture is None:
                raise ValueError('Oral material lost its original diffuse texture')
            pixels, payload, texture = _embedded_image(gltf, pbr.baseColorTexture)
            checks['base_factor'] = np.array_equal(factor, [1., 1., 1., 1.])
            checks['diffuse_pixels'] = pixels.shape[:2] == original.shape[:2] and np.array_equal(pixels[..., :3], np.rint(original * 255).astype(np.uint8))
            checks['opaque_map'] = bool(np.all(pixels[..., 3] == 255))
            expected_transform = {'scale': list(spec.get('uv_scale', material.get('texture_scale', [1, 1]))),
                                  'offset': list(spec.get('uv_offset', material.get('texture_offset', [0, 0]))),
                                  'rotation': float(np.radians(spec.get('uv_rotation', 0)))}
            transform = (pbr.baseColorTexture.extensions or {}).get('KHR_texture_transform', {})
            checks['texture_transform'] = all(transform.get(key, default) == expected_transform[key]
                for key, default in [('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.)]) and transform.get('texCoord', 0) == 0
            if texture.sampler is None:
                raise ValueError('Oral texture lost explicit sampling ownership')
            sampler = gltf.samplers[texture.sampler]
            wrap = {'repeat': 10497, 'clamp': 33071, 'mirror': 33648}[spec.get('wrap', 'repeat')]
            filtering = 9728 if spec.get('filter') == 'nearest' else 9729
            minimum_filters = (9728, 9984, 9986) if filtering == 9728 else (9729, 9985, 9987)
            checks['texture_sampling'] = sampler.wrapS == wrap and sampler.wrapT == wrap and sampler.minFilter in minimum_filters and sampler.magFilter == filtering
            checks['transform_extension_declared'] = not transform or 'KHR_texture_transform' in (gltf.extensionsUsed or [])
            row.update(source_image_sha256=face._sha(source_path), embedded_image_sha256=hashlib.sha256(payload).hexdigest(),
                       dimensions=[pixels.shape[1], pixels.shape[0]],
                       sampling_scope='UV transform, wrap and texel-filter family; mip-level appearance is not asserted')
        else:
            checks['base_factor'] = np.array_equal(factor, list(material.get('base_color', [.5, .5, .5])) + [1.])
            checks['no_unowned_diffuse_map'] = pbr.baseColorTexture is None
        row['passed'] = all(checks.values()); rows.append(row)
    return rows


def _obj(path):
    positions, uv, faces, charts, groups = [], [], [], [], []
    current = ''
    for line in path.read_text().splitlines():
        row = line.split()
        if not row:
            continue
        if row[0] == 'v': positions.append([float(x) for x in row[1:4]])
        elif row[0] == 'vt': uv.append([float(x) for x in row[1:3]])
        elif row[0] == 'g': current = ' '.join(row[1:])
        elif row[0] == 'f':
            polygon = [item.split('/') for item in row[1:]]
            for i in range(1, len(polygon) - 1):
                triangle = [polygon[0], polygon[i], polygon[i + 1]]
                faces.append([int(c[0]) - 1 for c in triangle]); charts.append([int(c[1]) - 1 for c in triangle]); groups.append(current)
    return np.asarray(positions), np.asarray(uv), np.asarray(faces), np.asarray(charts), groups


def _mapped_source(path, base):
    header, rows, vertices = {}, [], False
    for line in path.read_text().splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        if fields[0] == 'verts': vertices = True
        elif vertices: rows.append(fields)
        else: header[fields[0]] = fields[1:]
    scale = np.array([abs(base[int(header[axis + '_scale'][0]), i] - base[int(header[axis + '_scale'][1]), i]) /
                      float(header[axis + '_scale'][2]) for i, axis in enumerate('xyz')])
    result, references = [], []
    for fields in rows:
        if len(fields) == 1:
            indices = [int(fields[0])] * 3; weights = [1., 0., 0.]; offset = np.zeros(3)
        elif len(fields) == 9:
            indices = [int(x) for x in fields[:3]]; weights = [float(x) for x in fields[3:6]]; offset = np.asarray(fields[6:9], dtype=float)
        else:
            raise ValueError('Original oral source has an unsupported MHCLO row')
        result.append((base[indices] * np.asarray(weights)[:, None]).sum(0) + offset * scale)
        references.append(indices)
    return np.asarray(result), np.asarray(references)


def _original_corner_uvs(primitive, raw_uv, charts, face_indices, trace, declaration):
    """Compare against original OBJ corners, not agreement among derived files."""
    expected = np.asarray(raw_uv)[charts[face_indices].ravel()].copy()
    expected[:, 1] = 1 - expected[:, 1]
    actual = primitive['uv'][primitive['faces'].ravel()]
    converted_exact = np.array_equal(actual, expected.astype(np.float32))
    indices = trace.get('source_uv_indices', np.array([], dtype=int))
    valid_indices = (indices.dtype.kind in 'iu' and indices.ndim == 1 and len(indices) > 0
                     and indices.min() >= 0 and indices.max() < len(raw_uv))
    source_trace_exact = bool(valid_indices and np.array_equal(trace.get('source_uv'), raw_uv[indices])
                              and np.array_equal(trace.get('source_triangle_uv_indices'), charts[face_indices]))
    declared = declaration == {'source_convention': 'OBJ bottom-origin V',
        'retained_convention': 'native bitmap/PLY and glTF top-origin V',
        'operation': 'v = 1 - source_v', 'source_uv_preserved': True}
    return {'corner_uv_exact': converted_exact, 'source_uv_trace_exact': source_trace_exact,
            'uv_conversion_declared': declared,
            'passed': converted_exact and source_trace_exact and declared}


def _source_corners(actor, binding, components, primitives, project):
    """Check original source faces once each, without trusting fitted-array receipts."""
    if binding.get('profile') != 'makehuman_hm08':
        return {'profile': 'explicit', 'scope': 'Retained component PLY corners are checked; no MakeHuman source is asserted.', 'passed': True}
    base_refs = [row for row in binding['sources'] if row.get('sha256') == '8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c']
    if len(base_refs) != 1:
        raise ValueError('MakeHuman consumer lost its exact original base mesh')
    base, _, base_faces, _, groups = _obj(_dependency(base_refs[0], project))
    maps = []
    for reference in binding['sources']:
        path = _dependency(reference, project)
        if path.suffix == '.npz':
            with np.load(path, allow_pickle=False) as data:
                if 'template_vertex_indices' in data.files:
                    maps.append(data['template_vertex_indices'].copy())
    if len(maps) != 1:
        raise ValueError('MakeHuman consumer needs one original head-crop correspondence')
    rest_parts = {row['id']: row for row in actor['rest_mesh']['parts']}
    skin = rest_parts[binding['skin_part_id']]; begin = skin['vertex_start']; end = begin + skin['vertex_count']
    source_indices = maps[0]; target = np.asarray(actor['rest_mesh']['vertices'])[begin:end]
    if source_indices.shape != (len(target),) or source_indices.dtype.kind not in 'iu' or source_indices.min() < 0 or source_indices.max() >= len(base):
        raise ValueError('Original anatomy correspondence has different source vertex ownership')
    design = np.c_[base[source_indices], np.ones(len(target))]
    affine = np.linalg.lstsq(design, target, rcond=None)[0]
    if np.max(np.abs(design @ affine - target)) > LIMITS['source_corner_m']:
        raise ValueError('Retained head is outside the source affine correspondence profile')
    rig_refs = [row for row in binding['sources'] if row.get('sha256') == '99f179bce0aa850b45d4191a1d0d234c5851f881c057439470ded3bddf729a24']
    if len(rig_refs) != 1:
        raise ValueError('MakeHuman consumer lost its original authored jaw skeleton')
    source_rig = json.loads(_dependency(rig_refs[0], project).read_text()); source_jaw = source_rig['bones']['jaw']
    source_ownership = _makehuman_jaw_ownership(actor, binding, base, source_indices, source_rig, project)
    def original_joint(name):
        return np.r_[base[source_rig['joints'][name]].mean(0), 1.] @ affine
    hinge = original_joint(source_jaw['head']); tail = original_joint(source_jaw['tail'])
    plane = np.array([original_joint(name) for name in source_rig['planes'][source_jaw['rotation_plane']]])
    axis = np.cross(plane[1] - plane[0], plane[2] - plane[0]); axis /= np.linalg.norm(axis)
    if np.dot(axis, affine[0]) < 0: axis = -axis
    direction = tail - hinge; direction /= np.linalg.norm(direction)
    joint_ids = [row['id'] for row in actor['rig']['joints']]
    jaw_index = joint_ids.index(binding['jaw']['joint_id']); parent_index = joint_ids.index(binding['jaw']['parent_joint_id'])
    joint = actor['rig']['joints'][jaw_index]
    frame_checks = {'pivot': np.max(np.abs(np.asarray(binding['jaw']['pivot_m']) - hinge)) <= LIMITS['source_corner_m'],
                    'rest_origin': np.max(np.abs(np.asarray(joint['rest_world_matrix'])[:3, 3] - hinge)) <= LIMITS['source_corner_m'],
                    'axis': np.max(np.abs(np.asarray(binding['jaw']['axis']) - axis)) <= LIMITS['rotation_component'],
                    'direction': np.max(np.abs(np.asarray(binding['jaw']['direction']) - direction)) <= LIMITS['rotation_component']}
    frame_checks = {name: bool(value) for name, value in frame_checks.items()}
    helper = {name: set(base_faces[np.asarray(groups) == name].ravel())
              for name in ('helper-upper-teeth', 'helper-lower-teeth')}
    cache, selected_by_asset, rows = {}, {}, []
    for part_id, component in components.items():
        source = component['source']; asset = source['asset']
        if asset not in ('teeth', 'tongue'):
            raise ValueError('MakeHuman oral component has an unknown raw asset owner')
        if asset not in cache:
            original_path = _dependency(source['obj'], project)
            raw, uv, triangles, charts, _ = _obj(original_path)
            mapped, references = _mapped_source(_dependency(source['mapping'], project), base)
            if mapped.shape != raw.shape:
                raise ValueError('Original OBJ and MHCLO vertex counts disagree')
            parent = np.arange(len(raw))
            def find(index):
                while parent[index] != index:
                    parent[index] = parent[parent[index]]; index = parent[index]
                return index
            for triangle in triangles:
                for vertex in triangle[1:]: parent[find(vertex)] = find(triangle[0])
            roots = np.array([find(i) for i in range(len(raw))]); ids, counts = np.unique(roots, return_counts=True)
            lining = ids[int(np.argmax(counts))]
            fraction = np.ones(len(raw)) if asset == 'tongue' else np.array([
                0. if set(ref) <= helper['helper-upper-teeth'] else 1. if set(ref) <= helper['helper-lower-teeth'] else np.nan for ref in references])
            if not np.isfinite(fraction).all():
                raise ValueError('Original dental mapping mixes unknown helper ownership')
            roles = np.array(['tongue'] * len(triangles)) if asset == 'tongue' else np.array([
                'lining' if roots[triangle[0]] == lining else 'upper_teeth' if np.all(fraction[triangle] == 0) else
                'lower_teeth' if np.all(fraction[triangle] == 1) else 'invalid' for triangle in triangles])
            fitted = (np.c_[mapped, np.ones(len(mapped))] @ affine).astype(np.float32)
            cache[asset] = {'uv': uv, 'faces': triangles, 'charts': charts, 'fitted': fitted,
                            'roles': roles, 'fraction': fraction, 'obj_sha256': face._sha(original_path),
                            'mapping_sha256': source['mapping']['sha256']}
            selected_by_asset[asset] = []
        data = cache[asset]; trace = _arrays(source['correspondence'], project)
        if (face._sha(_dependency(source['obj'], project)) != data['obj_sha256']
                or face._sha(_dependency(source['mapping'], project)) != data['mapping_sha256']):
            raise ValueError('One oral source asset is claimed by incompatible raw OBJ or MHCLO bytes')
        indices = trace['source_face_indices']
        if indices.dtype.kind not in 'iu' or indices.ndim != 1 or indices.min() < 0 or indices.max() >= len(data['faces']):
            raise ValueError('Oral part source face indices are invalid')
        primitive = primitives[part_id]; corners = primitive['faces'].ravel()
        expected = data['fitted'][data['faces'][indices].ravel()] @ face.CONVERSION.T
        actual = primitive['positions'][corners]
        if actual.shape != expected.shape:
            raise ValueError('Oral primitive has a different original triangle corner count')
        position_error = float(np.linalg.norm(actual - expected, axis=1).max())
        uv_check = _original_corner_uvs(primitive, data['uv'], data['charts'], indices, trace, source.get('uv_conversion'))
        ownership = bool(np.all(data['roles'][indices] == component['role']))
        jaw_fraction = np.where(primitive['joints'] == jaw_index, primitive['weights'], 0).sum(1)
        source_fraction = data['fraction'][data['faces'][indices].ravel()]
        fraction_exact = np.array_equal(jaw_fraction[corners], source_fraction)
        declared_joints = bool(np.all(primitive['weights'][~np.isin(primitive['joints'], [jaw_index, parent_index])] == 0))
        selected_by_asset[asset].extend(indices.tolist())
        rows.append({'part_id': part_id, 'asset': asset, 'source_obj_sha256': data['obj_sha256'],
                     'original_faces': len(indices), 'position_max_m': position_error,
                     **{key: value for key, value in uv_check.items() if key != 'passed'}, 'source_role_exact': ownership,
                     'source_jaw_fraction_exact': fraction_exact, 'only_declared_oral_joints': declared_joints,
                     'passed': position_error <= LIMITS['source_corner_m'] and uv_check['passed'] and ownership and fraction_exact and declared_joints})
    coverage = {asset: sorted(indices) == list(range(len(cache[asset]['faces']))) for asset, indices in selected_by_asset.items()}
    return {'profile': 'makehuman_hm08', 'parts': rows, 'all_original_faces_once': coverage,
            'source_jaw_ownership': source_ownership,
            'authored_source_frame': {'checks': frame_checks, 'pivot_m': hinge.tolist(),
                                     'tail_m': tail.tolist(), 'transverse_axis': axis.tolist()},
            'passed': source_ownership['passed'] and set(coverage) == {'teeth', 'tongue'} and all(coverage.values())
                      and all(frame_checks.values()) and all(row['passed'] for row in rows)}


def compare_glb(source, samples, project_dir, glb_path):
    """Check sampled native output and the independently decoded oral animation."""
    from pygltflib import GLTF2
    project = Path(project_dir).resolve(); path = Path(glb_path).resolve()
    report = {'schema': SCHEMA, 'passed': False, 'artifact': {'path': str(path)}, 'limits': dict(LIMITS),
              'checks': {}, 'samples': [], 'jaw_clock': [], 'materials': [], 'failures': [],
              'visual_acceptance_claimed': False,
              'scope': 'Actual native/GLB oral corners, source jaw clock, rigid teeth, source materials and retained original geometry'}
    try:
        report['artifact'].update(sha256=face._sha(path), bytes=path.stat().st_size)
        report['helper'] = {'path': str(HELPER_PATH), 'sha256': face._sha(HELPER_PATH)}
        base_report = face.compare_glb(source, samples, project, path)
        report['native_glb_geometry'] = base_report
        checks = report['checks']; checks['native_glb_geometry'] = base_report['passed']
        if len(source.get('actors', {})) != 1:
            raise ValueError('Oral consumer requires one native actor')
        actor_id, actor = next(iter(source['actors'].items())); entity_id = actor['entity_id']
        binding = actor['oral_region']; facial = actor['facial_composition']; control = facial['oral_control']
        report.update(actor_id=actor_id, entity_id=entity_id, oral_binding_id=binding['id'])
        if binding.get('schema') != 'imaginery.oral-region.v1' or control.get('schema') != 'imaginery.oral-jaw-control.v1':
            raise ValueError('Oral source binding or control schema is unsupported')
        components = {row['part_id']: row for row in binding['components']}
        if len(components) != len(binding['components']) or {row['role'] for row in components.values()} != ROLES:
            raise ValueError('Oral binding needs unique upper, lower, lining and tongue part ownership')
        deformation = _arrays(facial['deformation'], project); support = _arrays(binding['support'], project)
        report['skin_transfer'] = _skin_transfer(actor, binding, support, project)
        checks['prior_skin_transfer_policy'] = report['skin_transfer']['passed']
        times, weights, basis = deformation['times'], deformation['weights'], deformation['basis']
        if (times.ndim != 1 or len(times) < 2 or np.any(np.diff(times) <= 0) or weights.ndim != 2
                or len(weights) != len(times) or len(basis) != weights.shape[1]
                or not all(np.isfinite(value).all() for value in (times, weights, basis))):
            raise ValueError('Source oral performance has invalid key/basis dimensions')
        names = control['names']; angles = np.asarray(control['angles_deg'], dtype=float)
        if (control['oral_binding_id'] != binding['id'] or control['joint_id'] != binding['jaw']['joint_id']
                or len(names) != weights.shape[1] or angles.shape != (len(names),)
                or not np.array_equal(angles, [binding['jaw']['viseme_angles_deg'][name] for name in names])):
            raise ValueError('Source oral control no longer matches its binding and morph names')
        if facial['start_seconds'] > 0 and np.any(weights[0] != 0):
            raise ValueError('Delayed oral control requires zero initial source weights')
        lower_angle, upper_angle = binding['jaw']['angle_limits_deg']
        checks['source_jaw_angle_limits'] = bool(np.all(weights @ angles >= lower_angle) and np.all(weights @ angles <= upper_angle))
        joint_ids = [row['id'] for row in actor['rig']['joints']]
        jaw_index = joint_ids.index(binding['jaw']['joint_id']); parent_index = joint_ids.index(binding['jaw']['parent_joint_id'])
        jaw = actor['rig']['joints'][jaw_index]
        if jaw['parent'] != joint_ids[parent_index]:
            raise ValueError('Source jaw has a different retained parent')
        gltf = GLTF2().load(str(path))
        nodes = [i for i, node in enumerate(gltf.nodes) if (node.extras or {}).get('imaginery_entity_id') == entity_id]
        if len(nodes) != 1:
            raise ValueError('Actual GLB has ambiguous oral actor ownership')
        actor_node = nodes[0]; node = gltf.nodes[actor_node]
        skin = gltf.skins[node.skin]; jaw_node = skin.joints[jaw_index]; parent_node = skin.joints[parent_index]
        if ((gltf.nodes[jaw_node].extras or {}).get('imaginery_joint_id') != joint_ids[jaw_index]
                or jaw_node not in (gltf.nodes[parent_node].children or [])):
            raise ValueError('Actual oral jaw node lost its source joint or parent identity')
        channels = face._channels(gltf, actor_node, len(names))
        jaw_channels = [row for row in channels if row[:2] == (jaw_node, 'rotation')]
        if len(jaw_channels) != 1:
            raise ValueError('Actual GLB needs exactly one jaw rotation channel')
        _, _, actual_times, actual_rotations = jaw_channels[0]
        expected_times, expected_weights = _export_clock(facial, deformation)
        weight_channel = next(row for row in channels if row[:2] == (actor_node, 'weights'))
        checks['jaw_clock_keys'] = np.array_equal(actual_times, expected_times)
        checks['source_morph_clock_and_values'] = np.array_equal(weight_channel[2], expected_times) and np.array_equal(weight_channel[3], expected_weights)
        checks['control_metadata'] = (gltf.animations[0].extras or {}).get('imaginery_oral_control') == control
        report['clock_scope'] = {'start_seconds': facial['start_seconds'], 'loop': facial.get('loop', False),
                                 'source_local_times': times.tolist(), 'exported_times': actual_times.tolist(),
                                 'meaning': 'One composed clip cycle. The player selects loop playback.'}
        expected_rest_rotation = face._rotation(jaw['rest_local_rotation'])
        def expected_rotation(seconds):
            angle = float(_source_weights(facial, deformation, seconds) @ angles)
            matrix = face.CONVERSION @ expected_rest_rotation @ _axis_rotation(binding['jaw']['axis_local'], angle) @ face.CONVERSION.T
            return matrix, angle
        clock_samples = sorted(set(expected_times.tolist() + actual_times.tolist() +
                                   ((actual_times[1:] + actual_times[:-1]) * .5).tolist() +
                                   [float(row['time_seconds']) for row in samples]))
        for seconds in clock_samples:
            sampled = face._sample_nodes(gltf, channels, seconds)
            actual = face._rotation(sampled[jaw_node].rotation)
            expected, angle = expected_rotation(seconds)
            error = float(np.max(np.abs(actual - expected)))
            report['jaw_clock'].append({'time_seconds': seconds, 'source_angle_deg': angle,
                'rotation_component_max': error, 'passed': error <= LIMITS['rotation_component']})
        checks['jaw_rotation_source_equation'] = all(row['passed'] for row in report['jaw_clock'])
        rest_parts = {row['id']: row for row in actor['rest_mesh']['parts']}; primitives = {}
        prior_parts = {part_id: row for part_id, row in rest_parts.items()
                       if row['vertex_start'] + row['vertex_count'] <= binding['old_vertex_count']}
        prior_skin_rows = {}
        for primitive in gltf.meshes[node.mesh].primitives:
            extra = primitive.extras or {}; part_id = extra.get('source_part_id')
            if part_id in prior_parts:
                if part_id in prior_skin_rows or extra.get('source_entity_id') != entity_id:
                    raise ValueError('Actual GLB repeats or changes prior skin-part ownership')
                part = prior_parts[part_id]
                exported_faces = face._accessor(gltf, primitive.indices, 'SCALAR').ravel()
                actual_indices = face._accessor(gltf, primitive.attributes.JOINTS_0, 'VEC4')[exported_faces]
                actual_weights = face._float_array(gltf, primitive.attributes.WEIGHTS_0, 'VEC4')[exported_faces]
                first, end = part['face_start'], part['face_start'] + part['face_count']
                original_corners = np.asarray(actor['rest_mesh']['faces'])[first:end].ravel()
                expected_indices = np.asarray(actor['skin']['joint_indices'])[original_corners]
                expected_weights = np.asarray(actor['skin']['weights'])[original_corners].astype(np.float32)
                prior_skin_rows[part_id] = {
                    'source_corner_count': len(original_corners),
                    'joint_indices_exact': np.array_equal(actual_indices, expected_indices),
                    'float32_weights_exact': np.array_equal(actual_weights, expected_weights)}
            if part_id not in components:
                continue
            if extra.get('source_entity_id') != entity_id or part_id in primitives:
                raise ValueError('Actual GLB repeats or changes oral part ownership')
            positions = face._float_array(gltf, primitive.attributes.POSITION, 'VEC3')
            faces = face._accessor(gltf, primitive.indices, 'SCALAR').reshape(-1, 3)
            joints = face._accessor(gltf, primitive.attributes.JOINTS_0, 'VEC4')
            skin_weights = face._float_array(gltf, primitive.attributes.WEIGHTS_0, 'VEC4')
            deltas = np.array([face._float_array(gltf, face._attribute(target, 'POSITION'), 'VEC3') for target in primitive.targets])
            normal_deltas = np.array([face._float_array(gltf, face._attribute(target, 'NORMAL'), 'VEC3') for target in primitive.targets])
            component = components[part_id]; r = rest_parts[part_id]; start = r['vertex_start']; end = start + r['vertex_count']
            original = {'path': component['source_mesh']['path'], 'artifact_sha256': component['source_mesh']['sha256']}
            retained_p, retained_f, _, retained_uv = face._native_arrays(original, project)
            if (not np.array_equal(positions, (retained_p @ face.CONVERSION.T).astype(np.float32))
                    or not np.array_equal(faces, retained_f)
                    or not np.array_equal(face._float_array(gltf, primitive.attributes.TEXCOORD_0, 'VEC2'), retained_uv)):
                raise ValueError('Actual oral GLB lost retained component PLY source corners')
            rigid = component['role'] in ('upper_teeth', 'lower_teeth')
            if component['rigid'] != rigid:
                raise ValueError('Source dental component has inconsistent rigid ownership')
            if rigid:
                owner = parent_index if component['role'] == 'upper_teeth' else jaw_index
                if (component['joint_id'] != joint_ids[owner] or np.any(skin_weights[joints != owner] != 0)
                        or np.any(np.count_nonzero(skin_weights, axis=1) != 1)
                        or np.any(skin_weights.max(axis=1) != 1)):
                    raise ValueError('Actual dental shell is not rigidly owned by its declared joint')
                if np.any(deltas != 0) or np.any(normal_deltas != 0) or np.any(basis[:, start:end] != 0):
                    raise ValueError('A rigid dental shell contains a morph offset')
            jaw_fraction = np.where(joints == jaw_index, skin_weights, 0).sum(1)
            transition_faces = np.flatnonzero(np.ptp(jaw_fraction[faces], axis=1) > 0)
            if not np.array_equal(transition_faces, component['transition_faces']):
                raise ValueError('Actual oral part changed retained upper/lower transition faces')
            primitives[part_id] = {'primitive': primitive, 'positions': positions, 'faces': faces,
                'uv': face._float_array(gltf, primitive.attributes.TEXCOORD_0, 'VEC2'),
                'joints': joints, 'weights': skin_weights, 'deltas': deltas, 'rigid': rigid}
        if set(primitives) != set(components):
            raise ValueError('Actual GLB is missing a retained oral part')
        report['exported_prior_skin'] = prior_skin_rows
        checks['exported_prior_skin_matches_source'] = (set(prior_skin_rows) == set(prior_parts)
            and all(row['joint_indices_exact'] and row['float32_weights_exact'] for row in prior_skin_rows.values()))
        checks['oral_part_and_joint_ownership'] = True; checks['zero_dental_morph_deltas'] = True
        checks['lining_transition_faces'] = True
        report['materials'] = _materials(source, samples, project, gltf, primitives, entity_id, components)
        checks['oral_materials'] = all(row['passed'] for row in report['materials'])
        report['original_source'] = _source_corners(actor, binding, components, primitives, project)
        checks['original_source_corners'] = report['original_source']['passed']
        inverse = face._float_array(gltf, skin.inverseBindMatrices, 'MAT4').reshape(-1, 4, 4).transpose(0, 2, 1)
        for sample in samples:
            seconds = float(sample['time_seconds']); snapshot = sample['snapshot']
            sampled = face._sample_nodes(gltf, channels, seconds); worlds = face._worlds(gltf, sampled)
            inverse_mesh = np.linalg.inv(worlds[actor_node])
            palette = np.array([inverse_mesh @ worlds[index] @ inverse[i] for i, index in enumerate(skin.joints)])
            morph_weights = np.asarray(sampled[actor_node].weights)
            native_entity = next(row for row in snapshot['entities'] if row['id'] == entity_id)
            native = {row['id']: row for row in face._parts(native_entity)}
            row = {'time_seconds': seconds, 'rigid_parts': []}
            report['samples'].append(row)
            for part_id, part in primitives.items():
                if not part['rigid']:
                    continue
                position = part['positions'] + np.einsum('k,knj->nj', morph_weights, part['deltas'])
                actual = np.einsum('nk,nkij,nj->ni', part['weights'], palette[part['joints']],
                                   np.column_stack((position, np.ones(len(position)))))[:, :3]
                observed, observed_faces, _, _ = face._native_arrays(native[part_id], project)
                original_corners = part['positions'][part['faces'].ravel()]
                native_corners = (observed @ face.CONVERSION.T)[observed_faces.ravel()]
                corner_faces = np.arange(len(original_corners)).reshape(-1, 3)
                result = {'part_id': part_id, 'role': components[part_id]['role'],
                          'glb': _rigidity(part['positions'], actual, part['faces']),
                          'native': _rigidity(original_corners, native_corners, corner_faces)}
                result['passed'] = result['glb']['passed'] and result['native']['passed']
                row['rigid_parts'].append(result)
            skin_part = rest_parts[binding['skin_part_id']]
            observed, native_faces, _, _ = face._native_arrays(native[binding['skin_part_id']], project)
            face_start = skin_part['face_start']; face_end = face_start + skin_part['face_count']
            source_faces = np.asarray(actor['rest_mesh']['faces'])[face_start:face_end] - skin_part['vertex_start']
            native_vertices = np.full((skin_part['vertex_count'], 3), np.nan)
            native_vertices[source_faces.ravel()] = observed[native_faces.ravel()]
            upper = support['upper_rim'] - skin_part['vertex_start']; lower = support['lower_rim'] - skin_part['vertex_start']
            if not np.isfinite(native_vertices[np.r_[upper, lower]]).all():
                raise ValueError('Native lip rim is absent from actual source-corresponding corners')
            row['native_rim_measurements'] = {
                'centroid_separation_m': float(np.linalg.norm(native_vertices[upper].mean(0) - native_vertices[lower].mean(0))),
                'minimum_pair_distance_m': float(np.linalg.norm(native_vertices[upper, None] - native_vertices[None, lower], axis=2).min()),
                'visible_aperture_claimed': False}
        checks['dental_rigidity_native_and_glb'] = bool(report['samples']) and all(
            row['passed'] for sample in report['samples'] for row in sample['rigid_parts'])
        checks['sampled_keys_and_interiors'] = all(base_report.get('checks', {}).get(name, False)
                                                  for name in ('endpoint_samples', 'off_key_samples'))
        report['passed'] = all(checks.values())
        if not report['passed']:
            report['failures'].append({'scope': 'measured_checks', 'failed_checks': [name for name, passed in checks.items() if not passed]})
    except (ValueError, TypeError, KeyError, IndexError, OSError, StopIteration, np.linalg.LinAlgError) as error:
        report['failures'].append({'scope': 'preflight_or_sample', 'reason': str(error), 'type': type(error).__name__})
    return report

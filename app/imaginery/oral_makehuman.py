"""Pinned CC0 hm08 oral sources, mapped onto retained canonical correspondence.

OBJ helpers are only correspondence references. The actual dental shells,
lining, tongue and texture corners are read from the official source assets.
The generic oral binding remains independent of this specific human adapter.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np

from .oral_region import _checked_reference, _store_arrays


PINNED = {
    'base': '8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c',
    'rig': '99f179bce0aa850b45d4191a1d0d234c5851f881c057439470ded3bddf729a24',
    'weights': '0f3641d651ae3d00ad6b4ccee43142edb109d3bd909d27d9e4139ef1beed8625',
    'teeth.obj': 'f55198069e55d360c4b4cc7ecb1cc292b2c7665753ab8b65eabf46a8783f2875',
    'teeth.mhclo': '9edc3deff3bb97a95c791878064dd069a74a38f95ea6d9707a9ba68d888b3b5c',
    'teeth.material': '3baeff72d9eb06ca16c3cff7ca2ab304216717dee247e0d88f1dc33037c8320e',
    'teeth.texture': 'd0afb57869c6fbb56b98f5efc4aec629ee7593e70d8dd2bfb9de923acfb65f43',
    'tongue.obj': '12f4a6a9f85abae2ce3b4aa42d8119e1f679a437e0e89cb928ec68b29a7a1587',
    'tongue.mhclo': '61d825899cd78ff3146fa1324118060cb44b095fae1427d408c199ade74e3c9e',
    'tongue.material': '7769df66c69b8c09a0ec713d70d8381abbb08ac82207369f5413970495cd4340',
    'tongue.texture': '3150be398e48e8ba1feac164c3143c16c0b2e959d9ffb6155f0171f59cfb4ea9',
}


def _obj(path):
    vertices = []; uv = []; polygons = []; groups = []; group = ''
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        row = line.split()
        if not row:
            continue
        if row[0] == 'v':
            vertices.append([float(value) for value in row[1:4]])
        elif row[0] == 'vt':
            uv.append([float(value) for value in row[1:3]])
        elif row[0] == 'g':
            group = ' '.join(row[1:])
        elif row[0] == 'f':
            polygon = []
            for item in row[1:]:
                fields = item.split('/')
                if len(fields) < 2 or not fields[1]:
                    raise ValueError('MakeHuman oral source requires explicit OBJ corner UVs')
                polygon.append([int(fields[0]) - 1, int(fields[1]) - 1])
            polygons.append(polygon); groups.append(group)
    return np.asarray(vertices), np.asarray(uv), polygons, groups


def _proxy(path, base, count):
    header = {}; rows = []; in_vertices = False
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        row = line.split()
        if not row or row[0].startswith('#'):
            continue
        if row[0] == 'verts':
            if row[1:] not in ([], ['0']):
                raise ValueError('Unsupported MakeHuman oral vertex offset')
            in_vertices = True
        elif in_vertices:
            if len(row) == 1:
                rows.append(([int(row[0])] * 3, [1., 0., 0.], [0., 0., 0.]))
            elif len(row) == 9:
                rows.append(([int(value) for value in row[:3]], [float(value) for value in row[3:6]],
                             [float(value) for value in row[6:9]]))
            else:
                raise ValueError('Unsupported MakeHuman oral proxy row')
        else:
            header[row[0]] = row[1:]
    if len(rows) != count:
        raise ValueError('MakeHuman oral proxy and OBJ vertex counts disagree')
    scale = []
    for axis, name in enumerate(('x_scale', 'y_scale', 'z_scale')):
        a, b, divisor = header[name]
        scale.append(abs(base[int(a), axis] - base[int(b), axis]) / float(divisor))
    refs = np.asarray([row[0] for row in rows], dtype=np.int64)
    weights = np.asarray([row[1] for row in rows]); offsets = np.asarray([row[2] for row in rows])
    # Source MHCLO weights are signed affine coefficients, not skin weights.
    # Their decimal row sums and negative entries are deliberately retained.
    mapped = np.einsum('ni,nij->nj', weights, base[refs]) + offsets * np.asarray(scale)
    return mapped, refs, weights, offsets, np.asarray(scale), header


def _normalised_source_weights(document, vertex_count):
    names = list(document['weights']); total = np.zeros(vertex_count, dtype=np.float32)
    for name in names:
        for vertex, weight in document['weights'][name]:
            total[int(vertex)] += float(weight)
    result = np.zeros((len(names), vertex_count), dtype=np.float32)
    for index, name in enumerate(names):
        combined = {}
        for vertex, weight in document['weights'][name]:
            vertex = int(vertex)
            if total[vertex] == 0:
                raise ValueError('MakeHuman oral weight row has an unweighted source vertex')
            combined[vertex] = np.float32(combined.get(vertex, 0.)) + np.float32(weight) / total[vertex]
        for vertex, weight in combined.items():
            value = np.float32(weight)
            if value > .0001:
                result[index, vertex] = value
    if np.any(total == 0):
        if 'root' not in names:
            raise ValueError('Unweighted MakeHuman source requires its declared root')
        result[names.index('root'), total == 0] = 1.
    return names, result, total


def _edge_loop(polygons, first, second):
    adjacent = {}; incident = {}
    for number, polygon in enumerate(polygons):
        for a, b in zip(polygon, np.roll(polygon, 1)):
            adjacent.setdefault(int(a), set()).add(int(b)); adjacent.setdefault(int(b), set()).add(int(a))
        for vertex in polygon:
            incident.setdefault(int(vertex), []).append(number)
    loop = [first, second]
    for _ in range(len(adjacent)):
        previous, current = loop[-2:]; side = {previous}
        for number in incident[current]:
            face = polygons[number]
            if previous in face:
                index = face.index(current)
                side.update((face[(index - 1) % len(face)], face[(index + 1) % len(face)]))
        remaining = adjacent[current] - side
        if len(remaining) != 1:
            raise ValueError('Pinned MakeHuman lip fold lost its unambiguous quad loop')
        following = remaining.pop()
        if following == first:
            return np.asarray(loop, dtype=np.int64)
        if following in loop:
            break
        loop.append(following)
    raise ValueError('Pinned MakeHuman lip fold no longer closes')


def _component_ids(triangles, count):
    parent = np.arange(count)
    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]; index = parent[index]
        return index
    for face in triangles:
        for vertex in face[1:]:
            parent[find(int(vertex))] = find(int(face[0]))
    roots = [find(index) for index in range(count)]; mapping = {}
    return np.asarray([mapping.setdefault(root, len(mapping)) for root in roots], dtype=np.int32)


def _part(label, role, vertices, normals, uv, faces, uv_faces, selected, jaw_weights, material, root, metadata):
    pairs = []; lookup = {}; packed_faces = []
    for face, chart in zip(faces[selected], uv_faces[selected]):
        packed = []
        for vertex, texcoord in zip(face, chart):
            pair = (int(vertex), int(texcoord))
            if pair not in lookup:
                lookup[pair] = len(pairs); pairs.append(pair)
            packed.append(lookup[pair])
        packed_faces.append(packed)
    pairs = np.asarray(pairs, dtype=np.int64); selected_faces = np.flatnonzero(selected)
    source_uv = uv[pairs[:, 1]].copy()
    retained_uv = source_uv.copy()
    # This is the same convention conversion as the ordinary OBJ importer:
    # source vt uses bottom-origin V; native bitmap/PLY and glTF use top-origin V.
    # Preserve source corner tuples and original coordinates in the trace.
    retained_uv[:, 1] = 1. - retained_uv[:, 1]
    trace = _store_arrays(root, label + '-correspondence', {'source_vertex_indices': pairs[:, 0],
        'source_uv_indices': pairs[:, 1], 'source_face_indices': selected_faces,
        'source_triangle_vertices': faces[selected], 'source_triangle_uv_indices': uv_faces[selected],
        'source_uv': source_uv})
    return {'part_id': label, 'role': role, 'material_id': material['id'], 'material': material,
        'geometry': {'vertices': vertices[pairs[:, 0]], 'faces': np.asarray(packed_faces),
            'normals': normals[pairs[:, 0]], 'uv': retained_uv},
        'jaw_weights': jaw_weights[pairs[:, 0]], 'source': {**metadata, 'correspondence': trace,
            'uv_conversion': {'source_convention': 'OBJ bottom-origin V',
                'retained_convention': 'native bitmap/PLY and glTF top-origin V',
                'operation': 'v = 1 - source_v', 'source_uv_preserved': True}}}


def _pbr_material(kind, reference):
    # Source receipts may include byte counts, source IDs or license metadata.
    # The renderer accepts only its declared texture descriptor; provenance is
    # retained separately and must not become an unknown rendering property.
    texture = {key: reference[key] for key in ('path', 'sha256')}
    texture.update(uv_scale=[1., 1.], uv_offset=[0., 0.], wrap='clamp', filter='bilinear', color_space='sRGB')
    return {'id': 'oral-' + kind, 'type': 'principled', 'base_color': [1., 1., 1.],
        'roughness': .28 if kind == 'teeth' else .42, 'metallic': 0.,
        'textures': {'base_color': texture}, 'fields': {}, 'native': {}}


def makehuman_definition(source, root, args):
    from .authoring_geometry import _read, _target
    from .face_performance import _target as facial_target
    from .geometry_v050 import _normals
    actor = source['actors'][args['actor_id']]; inputs = copy.deepcopy(args['source'])
    references = {}; paths = {}
    for key, checksum in PINNED.items():
        pieces = key.split('.'); value = inputs[pieces[0]]
        if len(pieces) == 2:
            value = value[pieces[1]]
        path = _checked_reference(value, root)
        if value['sha256'] != checksum:
            raise ValueError('MakeHuman oral profile requires its pinned CC0 ' + key + ' source')
        references[key] = copy.deepcopy(value); paths[key] = path
    mapping_path = _checked_reference(inputs['mapping'], root)
    skin_part = args.get('skin_part_id', 'anatomy'); _, part = _target(source, actor['entity_id'], skin_part)
    target = _read(part, root); base, _, polygons, groups = _obj(paths['base'])
    with np.load(mapping_path, allow_pickle=False) as trace:
        source_indices = trace['template_vertex_indices'].copy()
    if (source_indices.dtype.kind not in 'iu' or source_indices.shape != (len(target['vertices']),) or
            np.any(source_indices < 0) or np.any(source_indices >= len(base))):
        raise ValueError('MakeHuman oral source mapping lost its retained anatomy vertices')
    original = base[source_indices]
    affine = np.linalg.lstsq(np.c_[original, np.ones(len(original))], target['vertices'], rcond=None)[0]
    residual = np.max(np.abs(np.c_[original, np.ones(len(original))] @ affine - target['vertices']))
    # Source PLY is Float32. A canonical affine must reproduce its packed
    # coordinates within one tenth micrometre, not a fresh visual alignment.
    if residual > .0000001 or np.linalg.det(affine[:3]) <= 0:
        raise ValueError('MakeHuman oral adapter requires the retained canonical affine correspondence')
    def local(points):
        return np.c_[np.asarray(points), np.ones(len(points))] @ affine
    rig = json.loads(paths['rig'].read_text()); weight_document = json.loads(paths['weights'].read_text())
    if rig['license'] != 'CC0' or weight_document['license'] != 'CC0':
        raise ValueError('Pinned MakeHuman oral rig source license changed')
    names, bone_weights, total = _normalised_source_weights(weight_document, len(base))
    descendants = {'jaw'}
    while True:
        children = {name for name, bone in rig['bones'].items() if bone.get('parent') in descendants}
        if children <= descendants:
            break
        descendants |= children
    jaw_weight = bone_weights[[index for index, name in enumerate(names) if name in descendants]].sum(0, dtype=np.float64)
    soft_weight = bone_weights[[index for index, name in enumerate(names) if name.startswith('oris')]].sum(0, dtype=np.float64)
    target_rig = facial_target(source, {'entity_id': actor['entity_id']}, root)
    part_range = next(row for row in actor['rest_mesh']['parts'] if row['id'] == skin_part)
    offset = part_range['vertex_start']; count = part_range['vertex_count']
    active = target_rig['active'][offset:offset + count].copy()
    if actor.get('facial_composition'):
        from .face_body_composition import _read as read_face
        _, prior = read_face(actor, root)
        active &= prior['active'][offset:offset + count]
    retained_jaw = jaw_weight[source_indices].copy(); retained_soft = soft_weight[source_indices].copy()
    retained_jaw[~active] = 0.; retained_soft[~active] = 0.
    body_quads = [[corner[0] for corner in polygon] for polygon, group in zip(polygons, groups) if group == 'body']
    ring = _edge_loop(body_quads, 474, 473)
    if 493 not in ring:
        raise ValueError('MakeHuman lip loop lost its lower fold correspondence')
    corner_a = int(np.argmin(base[ring, 0])); corner_b = int(np.argmax(base[ring, 0]))
    first, last = sorted((corner_a, corner_b))
    arcs = [ring[first + 1:last], np.r_[ring[last + 1:], ring[:first]]]
    upper = next(arc for arc in arcs if 474 in arc); lower = next(arc for arc in arcs if 493 in arc)
    ancestry = {}
    for index, ancestor in enumerate(source_indices):
        ancestry.setdefault(int(ancestor), index)
    if any(int(vertex) not in ancestry for vertex in ring):
        raise ValueError('MakeHuman oral profile requires the complete retained lip fold')
    upper_local = [ancestry[int(vertex)] for vertex in upper]; lower_local = [ancestry[int(vertex)] for vertex in lower]
    jaw_bone = rig['bones']['jaw']
    def joint(name):
        return base[rig['joints'][name]].mean(0)
    hinge, tail = local([joint(jaw_bone['head']), joint(jaw_bone['tail'])])
    plane = local([joint(name) for name in rig['planes'][jaw_bone['rotation_plane']]])
    axis = np.cross(plane[1] - plane[0], plane[2] - plane[0]); axis /= np.linalg.norm(axis)
    right = affine[0] / np.linalg.norm(affine[0])
    if np.dot(axis, right) < 0:
        axis = -axis
    components = []; derived = []
    for kind in ('teeth', 'tongue'):
        raw, uv, polys, _ = _obj(paths[kind + '.obj'])
        mapped, refs, coefficients, offsets, scales, header = _proxy(paths[kind + '.mhclo'], base, len(raw))
        faces = []; uv_faces = []
        for polygon in polys:
            for index in range(1, len(polygon) - 1):
                tri = [polygon[0], polygon[index], polygon[index + 1]]
                faces.append([corner[0] for corner in tri]); uv_faces.append([corner[1] for corner in tri])
        faces = np.asarray(faces, dtype=np.int64); uv_faces = np.asarray(uv_faces, dtype=np.int64)
        vertices = local(mapped); normals = _normals(vertices, faces)
        component_ids = _component_ids(faces, len(vertices))
        material = _pbr_material(kind, references[kind + '.texture'])
        if kind == 'teeth':
            lower_refs = set(range(14992, 15060)); upper_refs = set(range(15060, 15128))
            fraction = np.array([1. if set(row) <= lower_refs else 0. if set(row) <= upper_refs else np.nan for row in refs])
            if not np.isfinite(fraction).all():
                raise ValueError('Teeth proxy lost explicit upper/lower source helper ownership')
            counts = np.bincount(component_ids); lining = int(np.argmax(counts))
            labels = [('oral-upper-teeth', 'upper_teeth', np.all(fraction[faces] == 0, axis=1) & (component_ids[faces[:, 0]] != lining)),
                      ('oral-lower-teeth', 'lower_teeth', np.all(fraction[faces] == 1, axis=1) & (component_ids[faces[:, 0]] != lining)),
                      ('oral-lining', 'lining', component_ids[faces[:, 0]] == lining)]
            if sum(int(selected.sum()) for _, _, selected in labels) != len(faces):
                raise ValueError('Dental source partition does not preserve every source face exactly once')
        else:
            fraction = np.ones(len(vertices)); labels = [('oral-tongue', 'tongue', np.ones(len(faces), dtype=bool))]
        trace = _store_arrays(root, kind + '-source', {'ref_vertices': refs, 'coefficients': coefficients,
            'offsets': offsets, 'scale_factors': scales, 'mapped_source_vertices': mapped,
            'component_ids': component_ids, 'jaw_fraction': fraction})
        derived.append(trace)
        metadata = {'asset': kind, 'obj': references[kind + '.obj'], 'mapping': references[kind + '.mhclo'],
            'material': references[kind + '.material'], 'texture': references[kind + '.texture'], 'derived_mapping': trace,
            'license': 'CC0', 'normals': 'generated smooth source-vertex normals before UV corner duplication',
            'material_conversion': 'source diffuse texture; authored principled roughness and neutral diffuse factor',
            'source_component_count': int(component_ids.max()) + 1}
        for label, role, selected in labels:
            components.append(_part(label, role, vertices, normals, uv, faces, uv_faces, selected, fraction,
                material, root, metadata))
    trace = _store_arrays(root, 'source-ownership', {'source_vertex_indices': source_indices,
        'raw_weight_total_float32': total, 'normalized_bone_weights_float32': bone_weights,
        'jaw_source_fraction': jaw_weight[source_indices], 'soft_source_weight': soft_weight[source_indices],
        'retained_active_ownership': active, 'source_lip_ring': ring, 'source_upper_rim': upper,
        'source_lower_rim': lower, 'source_lip_corners': ring[[corner_a, corner_b]], 'source_to_local_affine': affine})
    return {'skin_part_id': skin_part, 'skin_transfer': 'source_total_fraction',
        'jaw_weights': retained_jaw, 'soft_weights': retained_soft,
        'lip_rims': {'upper': upper_local, 'lower': lower_local},
        'jaw': {'joint_id': args.get('jaw_joint_id', args['actor_id'] + '/oral/jaw'),
            'parent_joint_id': args['jaw_parent_joint_id'], 'pivot_m': hinge, 'axis': axis, 'direction': tail - hinge,
            'angle_limits_deg': [0., 30.],
            'viseme_angles_deg': {'open': 18., 'round': 9., 'wide': 4., 'teeth': 3., 'closed': 0.}},
        'components': components,
        'sources': [*references.values(), copy.deepcopy(inputs['mapping']), trace, *derived,
                    *[copy.deepcopy(reference) for reference in inputs.get('references', [])]],
        'provenance': {'profile': 'MakeHuman hm08 retained canonical affine', 'license': 'CC0',
            'asset_source': 'official makehuman_system_assets pack; inspected mirror simgine/simgine@86fcd2ee908326a280e93f6e4142ccc3c41a948c',
            'rig_source': 'makehumancommunity/makehuman@a8bc2d54ff0ac92e78ff71431b1023eda42bf482',
            'affine_max_component_error_m': float(residual), 'bone_order': names,
            'jaw_descendants': sorted(descendants),
            'weight_transfer': 'official Float32 normalization and threshold; sum jaw descendants, intersect retained facial ownership, reserve that source fraction of total skin weight for jaw and scale prior influences by its complement',
            'soft_transfer': 'sum official normalized oris bone influences, intersect retained facial ownership',
            'raw_source_jaw_vertices': int(np.count_nonzero(jaw_weight[source_indices])),
            'owned_jaw_vertices': int(np.count_nonzero(retained_jaw)),
            'protected_source_jaw_vertices': int(np.count_nonzero(jaw_weight[source_indices][~active])),
            'source_lip_ring_vertices': len(ring), 'derived_source_arrays': trace}}

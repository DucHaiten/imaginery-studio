"""Continue a cropped actor with retained source triangles and an owned seam.

The source mesh is never rebuilt: one new part is appended, and all previous
vertex, triangle, UV, normal and skin rows keep their exact ordering and values.
This operation extends an existing articulated crop. It does not create joints
or claim a complete body rig. A retained full source, original crop membership
and exact vertex correspondence are required; no cap or cover is synthesized.

The explicit profile takes definition.source as a pinned NPZ reference. Its
vertices/faces/uv_corners describe the full source in the actor rest frame;
part_vertex_indices maps each old source-part row to a full-source vertex;
original_triangle_indices reserves the whole original crop, including triangles
removed by later regional work. The MakeHuman adapter produces this same form.
"""
from __future__ import annotations

import copy
import json
import math
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve

from .store import digest
from .oral_region import (_checked_reference, _identity, _save_component,
                          _store_arrays)

SCHEMA = 'imaginery.actor-region-extension.v1'
SOURCE_KEYS = {'vertices', 'faces', 'uv_corners', 'original_triangle_indices',
               'part_vertex_indices'}


def _document(root, label, value):
    from .ocular_region import _json_input
    return _json_input(root, 'region-extension-' + label, value)


def _arrays(reference, root):
    with np.load(_checked_reference(reference, root), allow_pickle=False) as archive:
        return {key: archive[key].copy() for key in archive.files}


def _part(actor, name):
    matches = [part for part in actor['rest_mesh']['parts'] if part['id'] == name]
    if len(matches) != 1:
        raise ValueError('Region extension requires one retained source part')
    return matches[0]


def _edges(faces):
    result = defaultdict(list)
    for index, face in enumerate(faces):
        for first, last in zip(face, np.roll(face, -1)):
            result[tuple(sorted((int(first), int(last))))].append((index, int(first), int(last)))
    return result


def _makehuman_source(actor, root):
    from .appearance_makehuman import _source_context, _obj_corners, PINNED_BASE_SHA256
    context = _source_context(actor, root)
    base = next(ref for ref in context['dependencies'] if ref['sha256'] == PINNED_BASE_SHA256)
    body = _obj_corners(_checked_reference(base, root))
    part = context['skin']; mapping = context['mapping']['template_vertex_indices']
    start, count = part['vertex_start'], part['vertex_count']
    old = context['positions'][start:start + count]
    transform = np.linalg.lstsq(np.c_[body[0][mapping], np.ones(count)], old, rcond=None)[0]
    canonical = np.c_[body[0], np.ones(len(body[0]))] @ transform
    # The affine is recovered from Float32 PLY rows. Pin corresponding rows to
    # those same retained values, bounded by the measured source-fit tolerance.
    for index, source_id in enumerate(mapping):
        canonical[source_id] = old[index]
    arrays = {'vertices': canonical, 'faces': body[2],
        'uv_corners': body[1][body[3]].astype('<f4'),
        'original_triangle_indices': context['old_source_ids'],
        'part_vertex_indices': mapping}
    reference = _store_arrays(root, 'region-full-source', arrays)
    return arrays, {'source': reference, 'source_part_id': context['skin_id'],
        'source_references': context['dependencies'], 'source_mapping': context['source_mapping'],
        'canonical_affine': transform.tolist(),
        'source_affine_max_component_error_m': context['affine_max_component_error_m'],
        'method': 'retained hm08 body triangles in the existing canonical frame; original crop triangles reserved'}


def _source_check(data, actor, source_part_id):
    if set(data) != SOURCE_KEYS:
        raise ValueError('Region full source arrays are missing or unknown')
    positions, faces, uv, original, mapping = (data[key] for key in
        ('vertices', 'faces', 'uv_corners', 'original_triangle_indices', 'part_vertex_indices'))
    part = _part(actor, source_part_id); start, count = part['vertex_start'], part['vertex_count']
    if (positions.ndim != 2 or positions.shape[1] != 3 or positions.dtype.kind not in 'fiu'
            or not 3 <= len(positions) <= 100000
            or not np.isfinite(positions).all() or faces.ndim != 2 or faces.shape[1] != 3
            or faces.dtype.kind not in 'iu' or not 1 <= len(faces) <= 200000
            or np.any(faces < 0) or np.any(faces >= len(positions))
            or uv.shape != (len(faces), 3, 2) or uv.dtype.kind not in 'fiu' or not np.isfinite(uv).all()
            or original.ndim != 1 or original.dtype.kind not in 'iu'
            or len(set(original.tolist())) != len(original) or np.any(original < 0) or np.any(original >= len(faces))
            or mapping.shape != (count,) or mapping.dtype.kind not in 'iu'
            or np.any(mapping < 0) or np.any(mapping >= len(positions))):
        raise ValueError('Region full source dimensions, indices or finite coordinates are invalid')
    old = np.asarray(actor['rest_mesh']['vertices'])[start:start + count]
    if not np.array_equal(positions[mapping].astype('<f4'), old.astype('<f4')):
        raise ValueError('Region source correspondence changes retained positions')
    local_faces = np.asarray(actor['rest_mesh']['faces'])[part['face_start']:part['face_start'] + part['face_count']] - start
    if np.any(local_faces < 0) or np.any(local_faces >= count):
        raise ValueError('Region retained faces exceed their owned source part')
    lookup = {}
    for index, face in enumerate(faces):
        key = tuple(sorted(map(int, face)))
        if len(set(key)) != 3 or key in lookup:
            raise ValueError('Region full source has collapsed or duplicate triangle correspondence')
        lookup[key] = index
    actual_ids = []
    for face in mapping[local_faces]:
        index = lookup.get(tuple(sorted(map(int, face))))
        if index is None or not any(np.array_equal(face, np.roll(faces[index], offset)) for offset in range(3)):
            raise ValueError('Region retained face lost exact oriented full source correspondence')
        actual_ids.append(index)
    if not set(actual_ids) <= set(original.tolist()):
        raise ValueError('Region full source does not reserve the complete original crop')
    return part, np.asarray(actual_ids, dtype=np.int64)


def _selection(data, actor, source_part_id, bottom):
    part, current_ids = _source_check(data, actor, source_part_id)
    v, f = data['vertices'], data['faces']
    if isinstance(bottom, bool) or not isinstance(bottom, (int, float)) or not math.isfinite(bottom):
        raise ValueError('Region bottom_z_m must be a finite source-frame coordinate')
    if bottom >= float(v[data['part_vertex_indices'], 2].min()):
        raise ValueError('Region bottom_z_m must extend below the retained crop')
    mask = v[f, 2].min(axis=1) >= bottom
    mask[data['original_triangle_indices']] = False
    possible = np.flatnonzero(mask)
    if not len(possible):
        raise ValueError('Region crop contains no new source triangles')
    prior_edges = _edges(f[current_ids]); candidate_edges = _edges(f[possible])
    shared = set(prior_edges) & set(candidate_edges)
    if not shared:
        raise ValueError('Region source has no exact shared boundary edge')
    adjacency = [[] for _ in possible]
    for rows in candidate_edges.values():
        if len(rows) > 2:
            raise ValueError('Region source contains a nonmanifold edge')
        if len(rows) == 2:
            if rows[0][1:] != rows[1][1:][::-1]:
                raise ValueError('Region source has inconsistent adjacent triangle winding')
            a, b = rows[0][0], rows[1][0]; adjacency[a].append(b); adjacency[b].append(a)
    reached = {row[0] for edge in shared for row in candidate_edges[edge]}
    queue = deque(sorted(reached))
    while queue:
        for neighbour in adjacency[queue.popleft()]:
            if neighbour not in reached:
                reached.add(neighbour); queue.append(neighbour)
    selected = possible[sorted(reached)]
    selected_edges = _edges(f[selected]); shared = set(prior_edges) & set(selected_edges)
    for edge in shared:
        a, b = prior_edges[edge], selected_edges[edge]
        if len(a) != 1 or len(b) != 1 or a[0][1:] != b[0][1:][::-1]:
            raise ValueError('Region continuation must join oppositely oriented owned boundary edges')
    # Every vertex shared with the old part belongs to an actual joined edge.
    # This excludes point contacts that cannot define a continuous surface.
    seam = sorted({vertex for edge in shared for vertex in edge})
    common = np.intersect1d(np.unique(f[selected]), data['part_vertex_indices'])
    if not np.array_equal(common, seam):
        raise ValueError('Region continuation contains an unowned point-only seam')
    boundary = {vertex for edge, rows in selected_edges.items() if len(rows) == 1 and edge not in shared for vertex in edge}
    base = sorted(boundary - set(seam))
    if not base:
        raise ValueError('Region continuation requires an open lower boundary for its declared base joint')
    return part, selected, np.asarray(seam, np.int64), np.asarray(base, np.int64), sorted(shared)


def _fields(data, selected, seam, base, part, actor, face_arrays, base_joint):
    """Uniform graph harmonic fields, pinned exactly at both owned boundaries."""
    physical = np.unique(data['faces'][selected]); compact = {int(key): i for i, key in enumerate(physical)}
    edges = np.asarray(list(_edges(data['faces'][selected])), dtype=np.int64)
    compact_edges = np.array([[compact[int(a)], compact[int(b)]] for a, b in edges], np.int64)
    rows = np.r_[compact_edges[:, 0], compact_edges[:, 1]]
    columns = np.r_[compact_edges[:, 1], compact_edges[:, 0]]
    matrix = coo_matrix((np.ones(len(rows)), (rows, columns)), shape=(len(physical), len(physical))).tocsr()
    laplacian = diags(np.asarray(matrix.sum(axis=1)).ravel()) - matrix
    joints = actor['skin']['joint_order']
    if base_joint not in joints:
        raise ValueError('Region base_joint_id must name an existing actor joint')
    old_indices = np.asarray(actor['skin']['joint_indices'], int); old_weights = np.asarray(actor['skin']['weights'], float)
    old_basis = face_arrays['basis']; targets = len(old_basis)
    fields = np.zeros((len(physical), len(joints) + targets * 3), float)
    first_old = {}; aliases = defaultdict(list)
    for local, source_id in enumerate(data['part_vertex_indices']):
        aliases[int(source_id)].append(part['vertex_start'] + local)
    for source_id in seam:
        old = aliases[int(source_id)]; first_old[int(source_id)] = old[0]
        if (not all(np.array_equal(old_indices[i], old_indices[old[0]]) and np.array_equal(old_weights[i], old_weights[old[0]]) for i in old)
                or not all(np.array_equal(old_basis[:, i], old_basis[:, old[0]]) for i in old)):
            raise ValueError('Region seam aliases disagree on retained skin or facial controls')
        row = fields[compact[int(source_id)]]
        np.add.at(row, old_indices[old[0]], old_weights[old[0]])
        row[len(joints):] = old_basis[:, old[0]].ravel()
    for source_id in base:
        fields[compact[int(source_id)], joints.index(base_joint)] = 1.
    fixed = np.array(sorted({compact[int(key)] for key in np.r_[seam, base]}), int)
    free = np.setdiff1d(np.arange(len(physical)), fixed)
    if len(free):
        fields[free] = spsolve(laplacian[free][:, free].tocsc(), -laplacian[free][:, fixed] @ fields[fixed])
    if not np.isfinite(fields).all() or np.any(fields[:, :len(joints)] < -.000000000001):
        raise ValueError('Region harmonic skin solve is singular or outside its convex boundary')
    dense = np.maximum(fields[:, :len(joints)], 0)
    dense /= dense.sum(axis=1)[:, None]
    indices = np.zeros((len(physical), 4), int); weights = np.zeros_like(indices, dtype=float)
    for index, row in enumerate(dense):
        active = np.flatnonzero(row > 0)
        if len(active) > 4:
            raise ValueError('Region continuation exceeds four skin influences; no influence was discarded')
        indices[index, :len(active)] = active; weights[index, :len(active)] = row[active]
    basis = fields[:, len(joints):].reshape(len(physical), targets, 3).transpose(1, 0, 2)
    # Exact source rows, including their influence ordering and zero entries.
    for source_id, old in first_old.items():
        row = compact[source_id]; indices[row] = old_indices[old]; weights[row] = old_weights[old]
        basis[:, row] = old_basis[:, old]
    return physical, indices, weights, basis, aliases


def _mesh(data, selected, physical):
    vertices, uv, vertex_sources, faces, lookup = [], [], [], [], {}
    for source_face, corners in zip(data['faces'][selected], data['uv_corners'][selected]):
        face = []
        for source_id, coordinate in zip(source_face, corners):
            key = (int(source_id), *map(float, coordinate))
            if key not in lookup:
                lookup[key] = len(vertices); vertices.append(data['vertices'][source_id]); uv.append(coordinate)
                vertex_sources.append(int(source_id))
            face.append(lookup[key])
        faces.append(face)
    source_triangles = data['vertices'][data['faces'][selected]].astype('<f4').astype(np.float64)
    areas = np.cross(source_triangles[:, 1] - source_triangles[:, 0], source_triangles[:, 2] - source_triangles[:, 0])
    if not np.isfinite(source_triangles).all() or np.any(np.linalg.norm(areas, axis=1) == 0):
        raise ValueError('Region source extension has a collapsed Float32 triangle')
    gathered = np.zeros((len(data['vertices']), 3), dtype=np.float64)
    for column in range(3):
        np.add.at(gathered, data['faces'][selected, column], areas)
    normals = gathered[vertex_sources]; length = np.linalg.norm(normals, axis=1)
    if np.any(length <= 0) or not np.isfinite(normals).all():
        raise ValueError('Region source extension has degenerate surface directions')
    compact = {int(key): i for i, key in enumerate(physical)}
    rows = np.array([compact[key] for key in vertex_sources], int)
    return {'vertices': np.asarray(vertices, '<f4'), 'faces': np.asarray(faces, np.int32),
        'normals': np.asarray(normals / length[:, None], '<f4'), 'uv': np.asarray(uv, '<f4')}, np.asarray(vertex_sources, np.int64), rows


def _appearance(proposal, root, actor, source_part, new_part_id, args):
    profile = args.get('profile', 'explicit')
    if profile == 'explicit':
        material_id = args.get('material_id', source_part['material'])
        if material_id not in proposal['materials']:
            raise ValueError('Region material_id does not exist')
        return material_id, {'method': 'explicit source-coordinate material', 'material_id': material_id}
    entity = next(e for e in proposal['entities'] if e['id'] == actor['entity_id'])
    inputs = entity.get('params', {}).get('appearance_source', {}).get('inputs', {})
    diffuse, packed, packing = (inputs.get(key) for key in ('skin_diffuse', 'skin_atlas', 'atlas_packing'))
    if not all(isinstance(ref, dict) for ref in (diffuse, packed, packing)):
        raise ValueError('MakeHuman extension needs the retained full skin diffuse and original atlas packing receipt')
    for reference in (diffuse, packed, packing):
        _checked_reference(reference, root)
    receipt = json.loads(_checked_reference(packing, root).read_text())
    source_material = proposal['materials'][source_part['material']]
    textures = source_material.get('textures', {})
    if not isinstance(textures, dict):
        raise ValueError('MakeHuman extension needs declared diffuse texture coordinates')
    texture = textures.get('base_color')
    # Only the diffuse has an exact retained atlas-to-full-source mapping.
    # Copying other atlas channels or procedural coordinates onto the full
    # source UVs would silently reinterpret their authored surface positions.
    if (not isinstance(texture, dict) or source_material.get('fields')
            or any(value is not None for key, value in textures.items() if key != 'base_color')
            or texture.get('uv_scale', [1., 1.]) != [1., 1.]
            or texture.get('uv_offset', [0., 0.]) != [0., 0.]):
        raise ValueError('MakeHuman extension cannot remap additional atlas textures, fields or a transformed diffuse')
    _checked_reference(texture, root)
    if (receipt.get('source_sha256') != diffuse['sha256'] or receipt.get('output_sha256') != packed['sha256']
            or texture.get('sha256') != packed['sha256'] or receipt.get('source_rgb_crops_exact') is not True):
        raise ValueError('MakeHuman extension diffuse no longer corresponds to the retained anatomy atlas')
    material_id = args.get('material_id', new_part_id + '-skin')
    if material_id in proposal['materials']:
        raise ValueError('MakeHuman extension needs a new material identity for full source UV coordinates')
    material = copy.deepcopy(source_material)
    material.update(id=material_id, name='Retained upper torso skin')
    material['textures']['base_color'].update(path=diffuse['path'], sha256=diffuse['sha256'], uv_scale=[1., 1.], uv_offset=[0., 0.])
    proposal['materials'][material_id] = material
    return material_id, {'method': 'exact full source OBJ corners with the retained original diffuse',
        'material_id': material_id, 'skin_diffuse': diffuse, 'anatomy_atlas': packed,
        'atlas_packing': packing, 'previous_material_id': source_part['material'],
        'source_rgb_crops_exact': True, 'previous_material_and_paint_unchanged': True}


def _regional_support(updated, old, root, extra):
    from .actors import mesh_identity
    from .oral_region import validate_oral_binding
    from .ocular_region import validate_ocular_binding
    for name, validator in [('oral_region', validate_oral_binding), ('ocular_region', validate_ocular_binding)]:
        if not old.get(name):
            continue
        binding, arrays = validator(old, root); binding = copy.deepcopy(binding)
        if name == 'oral_region':
            arrays['soft_weights'] = np.pad(arrays['soft_weights'], (0, extra))
        else:
            arrays['basis'] = np.pad(arrays['basis'], ((0, 0), (0, extra), (0, 0)))
            arrays['active'] = np.pad(arrays['active'], (0, extra))
        binding['support'] = _store_arrays(root, 'region-extended-' + name, arrays)
        if name == 'ocular_region':
            binding['rebind']['source_face_partition'] = binding['support']
        binding.update(rest_mesh_identity=mesh_identity(updated['rest_mesh']['vertices'], updated['rest_mesh']['faces']),
            rest_mesh_sha256=digest(updated['rest_mesh']), rig_identity=updated['rig']['identity'], skin_sha256=digest(updated['skin']))
        binding['id'] = _identity(binding); updated[name] = binding
        validator(updated, root)


def extend_region(source, root, args):
    from .actor_surface import native_owner, attach_binding, validate_binding
    from .actors import _rest_from_entity, mesh_identity
    from .face_body_composition import _read as read_face, author_actor_face_clip
    from .actor_normal_correction import _admit_profile, bake
    from .meshes import active_geometry_parts
    actor_id = args['actor_id']; actor = source.get('actors', {}).get(actor_id)
    owner = native_owner(source, actor['entity_id']) if actor is not None else None
    if actor is None or owner is None or owner[0] != actor_id:
        raise ValueError('Region extension requires one authored native actor owner')
    if actor.get('region_extension'):
        raise ValueError('This actor already has an owned region extension')
    current = _rest_from_entity(source, root, actor['entity_id'])
    if current != actor['rest_mesh']:
        raise ValueError('Region extension requires unchanged retained rest parts')
    if args.get('expected_rest_mesh_identity', actor['skin']['mesh_identity']) != mesh_identity(current['vertices'], current['faces']):
        raise ValueError('Region extension has a stale expected rest identity')
    if args.get('rebind_existing_performance') is not True:
        raise ValueError('Region extension requires explicit rebind_existing_performance=true')
    _admit_profile(actor)
    old_face, face_arrays = read_face(actor, root)
    if actor.get('surface_binding'):
        validate_binding(source, root, actor['entity_id'])
    profile = args.get('profile', 'explicit')
    if profile == 'makehuman_hm08':
        data, definition = _makehuman_source(actor, root)
        if args.get('source_part_id', definition['source_part_id']) != definition['source_part_id']:
            raise ValueError('MakeHuman extension must own its retained anatomy source part')
    elif profile == 'explicit':
        definition = copy.deepcopy(args.get('definition', {}))
        if (not isinstance(definition, dict) or not isinstance(definition.get('source'), dict)
                or not isinstance(args.get('source_part_id'), str)):
            raise ValueError('Explicit region extension requires source_part_id and a pinned definition.source NPZ')
        definition['source_part_id'] = args['source_part_id']
        data = _arrays(definition['source'], root)
    else:
        raise ValueError('Unknown region extension profile')
    bottom = args['bottom_z_m']; source_part_id = definition['source_part_id']
    part, selected, seam, base, seam_edges = _selection(data, actor, source_part_id, bottom)
    base_joint = args['base_joint_id']
    physical, indices, weights, basis, aliases = _fields(data, selected, seam, base, part, actor, face_arrays, base_joint)
    geometry, vertex_sources, rows = _mesh(data, selected, physical)
    part_id = args.get('part_id', source_part_id + '-extension')
    if not isinstance(part_id, str) or not part_id or part_id in {p['id'] for p in current['parts']}:
        raise ValueError('Region extension requires a new nonempty part_id')
    proposal = copy.deepcopy(source)
    material_id, appearance = _appearance(proposal, root, actor, part, part_id, args)
    new_part, saved = _save_component({'part_id': part_id, 'material_id': material_id, 'geometry': geometry}, root)
    entity = next(e for e in proposal['entities'] if e['id'] == actor['entity_id'])
    old_parts = copy.deepcopy(active_geometry_parts(entity))
    entity['geometry']['parts'] = old_parts + [new_part]
    entity['geometry']['render_parts'] = True
    updated = proposal['actors'][actor_id]; updated.pop('normal_correction', None)
    updated['rest_mesh'] = _rest_from_entity(proposal, root, actor['entity_id'])
    rest = updated['rest_mesh']; old_count = len(current['vertices']); extra = len(saved['vertices'])
    updated['skin']['mesh_identity'] = mesh_identity(rest['vertices'], rest['faces'])
    updated['skin']['joint_indices'] += indices[rows].tolist(); updated['skin']['weights'] += weights[rows].tolist()
    _regional_support(updated, actor, root, extra)
    if actor.get('surface_binding'):
        attach_binding(proposal, root, actor_id)
    old_record = source['face_performances'][old_face['performance_id']]
    expanded = np.concatenate((face_arrays['basis'], basis[:, rows].astype(face_arrays['basis'].dtype)), axis=1)
    active = np.r_[face_arrays['active'], np.any(basis[:, rows] != 0, axis=(0, 2))]
    rig = {'entity_id': actor['entity_id'], 'vertices': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces']),
        'active': active, 'parts': copy.deepcopy(rest['parts']), 'world_transform': np.asarray(old_record['world_transform']),
        'inferred_anchors': copy.deepcopy(old_record.get('inferred_anchors', []))}
    if updated.get('oral_region'):
        from .oral_region import validate_oral_binding
        rig['oral_region'] = validate_oral_binding(updated, root)
    if updated.get('ocular_region'):
        from .ocular_region import validate_ocular_binding
        rig['ocular_region'] = validate_ocular_binding(updated, root)
    rebound = author_actor_face_clip(proposal, rig, face_arrays['times'], expanded, face_arrays['weights'], old_record['names'], root,
        {'method': 'retained source region extension with exact prior controls and a pinned harmonic seam',
         'origin_performance_id': old_face['performance_id'], 'prior_producer': old_record['producer']},
        {'actor_id': actor_id, **{key: old_face[key] for key in ('body_motion_id', 'normal_policy', 'start_seconds', 'loop') if key in old_face}})
    proposal = rebound['source']; updated = proposal['actors'][actor_id]
    # Authoring a new clip enables timeline evaluation by default. This is a
    # topology migration of the existing clip, so its previous playback state,
    # duration, tracks and current editor time remain owned by the old scene.
    proposal['timeline'] = copy.deepcopy(source['timeline'])
    seam_groups = []
    for source_id in physical:
        joined = (aliases[int(source_id)] if int(source_id) in set(seam.tolist()) else [])
        joined = joined + (old_count + np.flatnonzero(vertex_sources == source_id)).tolist()
        if len(joined) > 1:
            seam_groups.append(joined)
    witness = _store_arrays(root, 'region-correspondence', {'source_triangle_indices': selected,
        'source_vertex_indices': vertex_sources, 'seam_source_vertices': seam,
        'base_source_vertices': base, 'seam_source_edges': np.asarray(seam_edges, np.int64)})
    binding = {'schema': SCHEMA, 'actor_id': actor_id, 'entity_id': actor['entity_id'], 'profile': profile,
        'source_part_id': source_part_id, 'part_id': part_id, 'definition': definition, 'correspondence': witness,
        'previous_actor': _document(root, 'previous-actor', actor), 'old_vertex_count': old_count,
        'old_face_count': len(current['faces']), 'bottom_z_m': float(bottom), 'base_joint_id': base_joint,
        'seam_groups': seam_groups, 'appearance': appearance,
        'skin_rule': 'uniform graph harmonic extension; retained seam rows and lower base joint pinned; no influence reduction',
        'scope': 'source upper region continuation on existing joints; no complete body rig',
        'prior_rest_skin_controls_and_surface_paint_preserved': True}
    binding['id'] = _identity(binding); updated['region_extension'] = binding
    validate_extension(updated, root)
    normal_parts = sorted(set([source_part_id, part_id] + actor.get('normal_correction', {}).get('part_ids', [])))
    correction, normal_report = bake(updated, proposal, root, {'part_ids': normal_parts,
        'max_angle_error_degrees': args.get('max_angle_error_degrees', .5),
        'max_samples': args.get('normal_correction_max_samples', 512)})
    updated['normal_correction'] = correction
    return proposal, {'actor_id': actor_id, 'part_id': part_id, 'region_extension_id': binding['id'],
        'added_vertices': extra, 'added_triangles': len(selected), 'joined_source_edges': len(seam_edges),
        'source_boundary_vertices': len(seam), 'old_vertices_preserved': old_count,
        'rebound_performance_id': rebound['result']['id'], 'normal_correction': normal_report,
        'appearance': appearance, 'scope': binding['scope']}


def validate_extension(actor, root, face_arrays=None):
    """Read exact source witnesses before seam-aware normal consumption."""
    binding = actor.get('region_extension')
    if (not binding or binding.get('schema') != SCHEMA or binding.get('id') != _identity(binding)
            or binding.get('entity_id') != actor['entity_id']):
        raise ValueError('Region extension ownership is absent, stale or changed')
    previous = json.loads(_checked_reference(binding['previous_actor'], root).read_text())
    old, rest = previous['rest_mesh'], actor['rest_mesh']; n, m = len(old['vertices']), len(old['faces'])
    if binding['old_vertex_count'] != n or binding['old_face_count'] != m or actor['rig'] != previous['rig']:
        raise ValueError('Region extension changed retained counts or rig')
    for key in ('vertices', 'normals', 'uv'):
        if not np.array_equal(rest[key][:n], old[key]):
            raise ValueError('Region extension changed retained source ' + key)
    if rest['faces'][:m] != old['faces'] or rest['parts'][:-1] != old['parts'] or rest['parts'][-1]['id'] != binding['part_id']:
        raise ValueError('Region extension changed retained topology or part ownership')
    for key in ('joint_indices', 'weights'):
        if actor['skin'][key][:n] != previous['skin'][key]:
            raise ValueError('Region extension changed retained skin ' + key)
    if any(actor.get(key) != previous.get(key) for key in ('motions', 'pose', 'root_translation', 'deformation')):
        raise ValueError('Region extension changed retained motion or deformation controls')
    if any(actor['facial_composition'].get(key) != previous['facial_composition'].get(key)
           for key in ('body_motion_id', 'normal_policy', 'start_seconds', 'loop')):
        raise ValueError('Region extension changed the retained facial clock or body composition')
    data = _arrays(binding['definition']['source'], root)
    # Pinned reference records must not use the path-only ``dependencies``
    # collection: its closure treats every string member as a filename.
    # Authenticate that earlier binding form too when reading retained work.
    for reference in (binding['definition'].get('source_references', []) +
                      binding['definition'].get('dependencies', [])):
        _checked_reference(reference, root)
    _, selected, seam, base, edges = _selection(data, previous, binding['source_part_id'], binding['bottom_z_m'])
    witness = _arrays(binding['correspondence'], root)
    for key, expected in [('source_triangle_indices', selected), ('seam_source_vertices', seam),
                           ('base_source_vertices', base), ('seam_source_edges', edges)]:
        if not np.array_equal(witness.get(key), expected):
            raise ValueError('Region extension source triangle or seam correspondence changed')
    source_ids = witness['source_vertex_indices']; new_faces = np.asarray(rest['faces'][m:]) - n
    if (source_ids.shape != (len(rest['vertices']) - n,) or source_ids.dtype.kind not in 'iu'
            or np.any(source_ids < 0) or np.any(source_ids >= len(data['vertices']))
            or np.any(new_faces < 0) or np.any(new_faces >= len(source_ids))
            or not np.array_equal(source_ids[new_faces], data['faces'][selected])
            or not np.array_equal(np.asarray(rest['vertices'][n:], '<f4'), data['vertices'][source_ids].astype('<f4'))
            or not np.array_equal(np.asarray(rest['uv'][n:], '<f4')[new_faces], data['uv_corners'][selected].astype('<f4'))):
        raise ValueError('Region extension no longer consists of the exact retained source triangles and UVs')
    if face_arrays is None:
        from .face_body_composition import _read as read_face
        _, face_arrays = read_face(actor, root)
    old_face = _arrays(previous['facial_composition']['deformation'], root)
    if (not np.array_equal(face_arrays['basis'][:, :n], old_face['basis'])
            or any(not np.array_equal(face_arrays[key], old_face[key]) for key in ('weights', 'times'))
            or not np.array_equal(face_arrays['active'][:n], old_face['active'])):
        raise ValueError('Region extension changed retained facial basis, coefficients or clock')
    aliases = defaultdict(list)
    source_part = _part(previous, binding['source_part_id'])
    for local, key in enumerate(data['part_vertex_indices']):
        if int(key) in set(seam.tolist()):
            aliases[int(key)].append(source_part['vertex_start'] + local)
    for local, key in enumerate(source_ids):
        aliases[int(key)].append(n + local)
    expected_groups = [aliases[key] for key in sorted(aliases) if len(aliases[key]) > 1]
    if binding['seam_groups'] != expected_groups:
        raise ValueError('Region extension seam groups differ from physical source correspondence')
    skin_indices, skin_weights = np.asarray(actor['skin']['joint_indices']), np.asarray(actor['skin']['weights'])
    for group in expected_groups:
        if (not np.all(skin_indices[group] == skin_indices[group[0]])
                or not np.all(skin_weights[group] == skin_weights[group[0]])
                or not np.all(face_arrays['basis'][:, group] == face_arrays['basis'][:, group[0], None])):
            raise ValueError('Region extension seam skin or facial controls diverge')
    return [np.asarray(group, np.int64) for group in expected_groups]


def dispatch_extension(service, args):
    source = service.store.snapshot(); revision = source['revision']
    if args.get('expected_revision', revision) != revision:
        from .store import RevisionConflict
        raise RevisionConflict('Region extension has a stale source revision')
    proposal, result = extend_region(source, service.store.project_dir, args)
    commit = service.store.execute('source.replace', {'source': proposal, 'script': 'native:actor.extend_region'}, revision)
    return {**result, 'revision': commit['revision'], 'effects': commit['effects']}

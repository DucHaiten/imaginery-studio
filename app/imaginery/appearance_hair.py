"""Editable surface cards with an explicit, live single-vertex skin owner.

MakeHuman's signed MHCLO coefficients fit the rest geometry only. Deformation
is a different authored rule: each child vertex copies one parent's exact
four skin influences and facial displacement, with a retained rest offset.
No averaged cage weights, inferred rigid joint or sampled animation replaces
that rule. The parent remains the sole owner of its rig, skin and clocks.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re

import numpy as np

from .store import atomic_json, digest


SCHEMA = 'imaginery.actor-vertex-attachment.v1'
PROFILE = 'vertex_lbs'
_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _reference(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('Attachment inputs must be retained inside the project')
    return {'path': path.relative_to(root).as_posix(), 'sha256': _sha(path), 'immutable': True}


def _checked(reference, root):
    from .oral_region import _checked_reference
    return _checked_reference(reference, root)


def _arrays(root, label, arrays):
    from .file_io import atomic_output
    from .file_lock import exclusive_file_lock
    content = {name: {'dtype': value.dtype.str, 'shape': list(value.shape),
        'sha256': hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()}
        for name, value in arrays.items()}
    folder = Path(root) / 'geometry' / 'actor_attachments' / digest(content)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (label + '.npz')
    with exclusive_file_lock(folder / (label + '.lock')):
        if path.exists():
            with np.load(path, allow_pickle=False) as old:
                if set(old.files) != set(arrays) or any(not np.array_equal(old[name], value)
                                                       for name, value in arrays.items()):
                    raise ValueError('Immutable attachment arrays changed')
        else:
            with atomic_output(path) as temporary:
                with temporary.open('wb') as stream:
                    np.savez_compressed(stream, **arrays)
    return _reference(path, root)


def _document(root, label, document):
    from .oral_region import _json_reference
    folder = Path(root) / 'geometry' / 'actor_attachments' / digest(document)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (label + '.json')
    if path.exists():
        if json.loads(path.read_text()) != document:
            raise ValueError('Immutable attachment document changed')
    else:
        atomic_json(path, document)
    return _json_reference(path, root)


def _binding_identity(document):
    def normalize(value):
        if isinstance(value, dict):
            ignored = set()
            if 'path' in value and 'sha256' in value:
                ignored = {'path', 'bytes'}
                if 'content_identity' in value:
                    ignored.add('sha256')
            return {key: normalize(item) for key, item in value.items() if key not in ignored}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value
    return digest(normalize({key: value for key, value in document.items() if key != 'identity'}))


def _topology(vertices, faces):
    faces = np.asarray(faces, dtype='<i8')
    return digest({'vertices': len(vertices), 'faces': list(faces.shape),
                   'sha256': hashlib.sha256(faces.tobytes()).hexdigest()})


def _id(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(label + ' requires a stable simple identifier')
    return value


def _parent(source, actor_id, part_id):
    from .actors import validate_rig
    from .gpu_actor_adapter import deformation_options
    actor = source.get('actors', {}).get(actor_id)
    if actor is None or actor.get('attachment_derived'):
        raise ValueError('Attachment requires an original native parent actor')
    if sum(a['entity_id'] == actor['entity_id'] for a in source['actors'].values()) != 1:
        raise ValueError('Attachment parent must have one native actor owner')
    validate_rig(actor['rig'])
    options = deformation_options(actor.get('deformation'))
    if options != {'backend': 'cpu', 'normal_policy': 'skin'}:
        raise ValueError('Vertex attachment supports the native CPU LBS skin profile')
    parts = [p for p in actor['rest_mesh'].get('parts', []) if p['id'] == part_id]
    if len(parts) != 1:
        raise ValueError('Attachment requires one stable original parent part')
    part = parts[0]; start, count = part['vertex_start'], part['vertex_count']
    vertices = np.asarray(actor['rest_mesh']['vertices'], dtype=float)[start:start + count]
    faces = np.asarray(actor['rest_mesh']['faces'], dtype=np.int64)[
        part['face_start']:part['face_start'] + part['face_count']] - start
    if not len(vertices) or not len(faces) or np.any(faces < 0) or np.any(faces >= count):
        raise ValueError('Attachment parent part has invalid vertex correspondence')
    return actor, part, vertices, faces


def _skin_rows(actor, indices):
    joint_indices = np.asarray(actor['skin']['joint_indices'])
    weights = np.asarray(actor['skin']['weights'], dtype=float)
    order = [j['id'] for j in actor['rig']['joints']]
    if (joint_indices.shape != (len(actor['rest_mesh']['vertices']), 4)
            or joint_indices.dtype.kind not in 'iu' or weights.shape != joint_indices.shape
            or np.any(joint_indices < 0) or np.any(joint_indices >= len(order))
            or not np.isfinite(weights).all() or np.any(weights < 0)
            or not np.allclose(weights.sum(axis=1), 1., rtol=0, atol=.000001)
            or actor['skin'].get('joint_order') != order
            or actor['skin'].get('rig_identity') != actor['rig']['identity']):
        raise ValueError('Attachment parent has invalid skin influences')
    return joint_indices[indices].copy(), weights[indices].copy()


def _eligible(actor, part, faces, excluded_joint_ids):
    order = actor['skin']['joint_order']
    if (not isinstance(excluded_joint_ids, list) or len(set(excluded_joint_ids)) != len(excluded_joint_ids)
            or any(name not in order for name in excluded_joint_ids)):
        raise ValueError('Attachment exclusion policy names unknown or duplicate joints')
    # An excluded joint's descendants also belong to that articulated region.
    excluded = set(excluded_joint_ids)
    for joint in actor['rig']['joints']:
        if joint.get('parent') in excluded:
            excluded.add(joint['id'])
    local = np.arange(part['vertex_count'], dtype=np.int64)
    joint_indices, weights = _skin_rows(actor, local + part['vertex_start'])
    denied = np.isin(joint_indices, [order.index(name) for name in excluded]) & (weights > 0)
    mask = np.zeros(len(local), dtype=bool); mask[np.unique(faces)] = True
    mask &= ~np.any(denied, axis=1)
    if not mask.any():
        raise ValueError('Attachment anatomy policy has no eligible source vertices')
    return mask, sorted(excluded)


def _nearest(vertices, parent_vertices, eligible):
    candidates = np.flatnonzero(eligible)
    indices, distances = [], []
    # Deterministic first-index tie breaking also handles geometric UV seams.
    for first in range(0, len(vertices), 128):
        delta = vertices[first:first + 128, None, :] - parent_vertices[candidates][None, :, :]
        squared = np.einsum('nij,nij->ni', delta, delta)
        chosen = np.argmin(squared, axis=1)
        indices.extend(candidates[chosen])
        distances.extend(np.sqrt(squared[np.arange(len(chosen)), chosen]))
    return np.asarray(indices, dtype=np.int64), np.asarray(distances)


def _mesh(root, label, vertices, faces, normals, uv):
    from .meshes import write_ply
    from .assets import _read_mesh_source
    arrays = [np.asarray(v) for v in (vertices, faces, normals, uv) if v is not None]
    key = digest([{'shape': list(a.shape), 'dtype': a.dtype.str,
                   'sha256': hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()} for a in arrays])
    folder = Path(root) / 'geometry' / 'actor_attachments' / key
    folder.mkdir(parents=True, exist_ok=True); path = folder / (label + '.ply')
    if not path.exists():
        write_ply(path, vertices, faces, normals, uv)
    else:
        stored = _read_mesh_source(path)
        expected = (vertices, faces, normals, uv)
        for index, (actual, intended) in enumerate(zip(stored, expected)):
            if intended is not None and (actual is None or not np.array_equal(
                    actual, np.asarray(intended, dtype=np.int64 if index == 1 else '<f4'))):
                raise ValueError('Immutable attachment mesh bytes changed')
    return {'id': label, 'path': path.relative_to(root).as_posix(), 'format': 'ply',
            'artifact_sha256': _sha(path), 'vertex_count': len(vertices), 'triangle_count': len(faces)}


def _makehuman_cards(source, root, args):
    """Fit real hm08 card vertices; never interpret fit coefficients as skin."""
    from PIL import Image
    from .appearance_makehuman import _source_context, PINNED_BASE_SHA256
    from .oral_makehuman import _obj, _proxy
    from .geometry_v050 import _normals
    actor, part, parent_vertices, faces = _parent(source, args['actor_id'], args['parent_part_id'])
    context = _source_context(actor, root)
    if context['skin_id'] != args['parent_part_id']:
        raise ValueError('MakeHuman cards require their retained original anatomy part')
    sources = args.get('sources', {})
    required = {'obj', 'mhclo', 'material', 'diffuse', 'license'}
    if not required <= set(sources) or set(sources) - required - {'normal'}:
        raise ValueError('MakeHuman cards require pinned OBJ, MHCLO, material, diffuse and license inputs')
    paths = {name: _checked(value, root) for name, value in sources.items()}
    base_ref = next(ref for ref in context['dependencies'] if ref['sha256'] == PINNED_BASE_SHA256)
    base = _obj(_checked(base_ref, root))[0]
    raw_vertices, raw_uv, polygons, _ = _obj(paths['obj'])
    if not len(raw_vertices) or not len(raw_uv) or not polygons:
        raise ValueError('MakeHuman card source is empty')
    mapped, refs, coefficients, offsets, scale, header = _proxy(paths['mhclo'], base, len(raw_vertices))
    if (header.get('basemesh') != ['hm08'] or not np.isfinite(mapped).all()
            or np.any(refs < 0) or np.any(refs >= len(base))
            or not np.isfinite(coefficients).all() or not np.isfinite(offsets).all()):
        raise ValueError('MakeHuman card fitting inputs are invalid')
    template = context['mapping']['template_vertex_indices']
    transform = np.linalg.lstsq(np.c_[base[template], np.ones(len(template))], parent_vertices, rcond=None)[0]
    fitted = np.c_[mapped, np.ones(len(mapped))] @ transform
    pairs, lookup, triangles, source_triangles = [], {}, [], []
    for polygon in polygons:
        if len(polygon) < 3:
            raise ValueError('MakeHuman card polygon has fewer than three corners')
        for index in range(1, len(polygon) - 1):
            triangle, original = [], []
            for vertex, texture in (polygon[0], polygon[index], polygon[index + 1]):
                if not 0 <= vertex < len(fitted) or not 0 <= texture < len(raw_uv):
                    raise ValueError('MakeHuman card corner is outside its pinned OBJ')
                key = (vertex, texture)
                if key not in lookup:
                    lookup[key] = len(pairs); pairs.append(key)
                triangle.append(lookup[key]); original.append(vertex)
            triangles.append(triangle); source_triangles.append(original)
    pairs = np.asarray(pairs, np.int64); triangles = np.asarray(triangles, np.int64)
    vertices = np.asarray(fitted[pairs[:, 0]], dtype='<f4').astype(float)
    uv = raw_uv[pairs[:, 1]].copy(); uv[:, 1] = 1 - uv[:, 1]
    uv = np.asarray(uv, dtype='<f4')
    if not np.isfinite(uv).all():
        raise ValueError('MakeHuman card UV is nonfinite')
    normals = _normals(np.asarray(fitted, dtype='<f4').astype(float),
                       np.asarray(source_triangles, np.int64))[pairs[:, 0]]
    eid = _id(args['entity_id'], 'Attachment entity')
    mid = _id(args.get('material_id', eid + '-material'), 'Attachment material')
    if any(e['id'] == eid for e in source['entities']) or mid in source['materials']:
        raise ValueError('New card identity would replace existing editable source')
    material_text = paths['material'].read_text(encoding='utf-8')
    if 'CC0' not in material_text or 'CC0' not in paths['mhclo'].read_text(encoding='utf-8'):
        raise ValueError('This MakeHuman adapter requires the explicitly CC0 source asset declarations')
    with Image.open(paths['diffuse']) as image:
        if image.mode != 'RGBA':
            raise ValueError('MakeHuman cards require the original RGBA diffuse and coverage image')
        rgba = np.asarray(image)
    alpha = rgba[:, :, 3].copy()
    folder = Path(root) / 'textures' / 'actor_attachments' / sources['diffuse']['sha256']
    folder.mkdir(parents=True, exist_ok=True); alpha_path = folder / 'opacity.png'
    if alpha_path.exists():
        with Image.open(alpha_path) as image:
            if not np.array_equal(np.asarray(image), alpha):
                raise ValueError('Immutable source alpha extraction changed')
    else:
        Image.fromarray(alpha, 'L').save(alpha_path)
    common = {'uv_scale': [1., 1.], 'uv_offset': [0., 0.], 'wrap': 'clamp', 'filter': 'bilinear'}
    color = {**common, 'path': sources['diffuse']['path'], 'sha256': sources['diffuse']['sha256'], 'color_space': 'sRGB'}
    opacity = {**common, **{k: v for k, v in _reference(alpha_path, root).items() if k != 'immutable'}, 'color_space': 'linear'}
    material = {'id': mid, 'name': eid + ' source cards', 'type': 'principled',
        'base_color': [1., 1., 1.], 'roughness': float(args.get('roughness', .62)),
        'metallic': 0., 'ior': 1.55, 'opacity': 1., 'native': {'two_sided': True},
        'textures': {'base_color': color, 'opacity': opacity}, 'fields': {}}
    if not np.isfinite(material['roughness']) or not 0 <= material['roughness'] <= 1:
        raise ValueError('Card roughness must be in 0..1')
    mesh = _mesh(root, 'cards', vertices, triangles, normals, uv); mesh['material'] = mid
    entity = {'id': eid, 'name': args.get('name', eid), 'kind': 'mesh', 'material': mid,
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'visible': True, 'parent': actor['entity_id'], 'params': {}, 'geometry': {'parts': [mesh]}}
    trace = _arrays(root, 'makehuman-card-correspondence', {
        'obj_vertex_indices': pairs[:, 0], 'obj_uv_indices': pairs[:, 1],
        'obj_uv': np.asarray(raw_uv[pairs[:, 1]]), 'obj_triangle_vertices': np.asarray(source_triangles, np.int64),
        'mhclo_vertex_indices': refs, 'mhclo_coefficients': coefficients,
        'mhclo_offsets': offsets, 'mhclo_scale': scale, 'canonical_transform': transform})
    recipe = {'profile': 'makehuman_hm08_cards', 'sources': copy.deepcopy(sources),
        'parent_sources': copy.deepcopy(context['dependencies']), 'correspondence': trace,
        'fit': 'original signed MHCLO affine coefficients plus source-scaled offsets, then canonical affine transform',
        'deformation': 'separate explicit vertex_lbs attachment; MHCLO coefficients never become skin weights',
        'source_vertices': len(raw_vertices), 'source_polygons': len(polygons),
        'delivered_vertices': len(vertices), 'triangles': len(triangles),
        'uv_conversion': 'native V = 1 - original OBJ V; every original corner retained',
        'alpha': {'source_sha256': sources['diffuse']['sha256'], 'extracted': _reference(alpha_path, root),
                  'width': int(alpha.shape[1]), 'height': int(alpha.shape[0]), 'byte_values_exact': True,
                  'mode': 'continuous coverage, no threshold'},
        'material_scope': 'principled double-sided textured cards; no native strand BSDF or legacy litsphere equivalence',
        'source_material_metadata_preserved': True, 'normal_candidate_used': False}
    return entity, material, recipe


def bind_attachment(source, root, args):
    """Create or explicitly replace one editable attachment binding."""
    from .actors import _rest_from_entity
    root = Path(root).resolve(); proposal = copy.deepcopy(source)
    actor_id = args['actor_id']; part_id = args['parent_part_id']
    from . import appearance_surface_attachment as surface
    deformation_profile = args.get('deformation_profile', PROFILE)
    if deformation_profile not in (PROFILE, surface.PROFILE):
        raise ValueError('Unknown surface attachment deformation profile')
    parent, part, parent_vertices, parent_faces = _parent(source, actor_id, part_id)
    attachment_id = _id(args.get('attachment_id', args['entity_id']), 'Attachment')
    eid = _id(args['entity_id'], 'Attachment entity')
    existing = source.get('actor_attachments', {}).get(attachment_id)
    if existing:
        old = json.loads(_checked(existing, root).read_text())
        if args.get('replace_identity') != old['identity'] or old['entity_id'] != eid:
            raise ValueError('Attachment replacement needs its exact previous identity and entity')
    elif args.get('replace_identity') is not None:
        raise ValueError('Attachment replacement has no previous owner')
    if any(a['entity_id'] == eid for a in source.get('actors', {}).values()):
        raise ValueError('Attachment child already has an independent native actor owner')
    for key, reference in source.get('actor_attachments', {}).items():
        if key != attachment_id and json.loads(_checked(reference, root).read_text())['entity_id'] == eid:
            raise ValueError('Attachment child already has a different attachment owner')
    profile = args.get('profile', 'explicit')
    if profile == 'makehuman_hm08_cards':
        if existing:
            raise ValueError('Rebind existing editable cards with profile explicit; do not replace their geometry')
        entity, material, recipe = _makehuman_cards(proposal, root, args)
        proposal['entities'].append(entity); proposal['materials'][material['id']] = material
    elif profile == 'explicit':
        recipe = {'profile': 'explicit', 'deformation': deformation_profile}
    else:
        raise ValueError('Unknown attachment input profile')
    entity = next((e for e in proposal['entities'] if e['id'] == eid), None)
    if entity is None or eid == parent['entity_id']:
        raise ValueError('Attachment requires a separate existing or generated child entity')
    if entity.get('parent') != parent['entity_id'] or any(entity.get(key) != value for key, value in
            [('position', [0, 0, 0]), ('rotation', [0, 0, 0]), ('scale', [1, 1, 1])]):
        raise ValueError('Attachment child must have an identity local transform under its parent actor entity')
    current = _rest_from_entity(proposal, root, eid)
    vertices = np.asarray(current['vertices'], dtype=float)
    excluded = args.get('exclude_joint_ids', [])
    eligible, excluded = _eligible(parent, part, parent_faces, excluded)
    if deformation_profile == surface.PROFILE:
        if 'anchor_vertex_indices' in args:
            raise ValueError('Surface weight transfer uses triangle coordinates, not vertex anchors')
        arrays, distances = surface.bind_coordinates(vertices, parent_vertices, parent_faces, eligible)
        anchors = arrays['anchor_vertex_indices']
        surface.skin_rows(parent, anchors + part['vertex_start'], arrays['anchor_barycentric_weights'])
        selection = 'closest fully eligible parent triangle; exact convex barycentric coordinates; lowest-face tie break'
        recipe['deformation'] = 'surface_weight_lbs; current convex parent skin and morph field transfer, then child LBS'
    elif 'anchor_vertex_indices' in args:
        anchors = np.asarray(args['anchor_vertex_indices'])
        if (anchors.dtype.kind not in 'iu' or anchors.shape != (len(vertices),)
                or np.any(anchors < 0) or np.any(anchors >= len(parent_vertices))):
            raise ValueError('Attachment needs one valid original parent-part vertex anchor per child vertex')
        anchors = anchors.astype(np.int64)
        if not eligible[anchors].all():
            raise ValueError('Attachment anchor violates the declared anatomy ownership policy')
        distances = np.linalg.norm(vertices - parent_vertices[anchors], axis=1)
        selection = 'explicit original part-local vertex indices'
    else:
        anchors, distances = _nearest(vertices, parent_vertices, eligible)
        selection = 'nearest eligible original anatomy vertex; deterministic lowest-index tie break'
    if deformation_profile == PROFILE:
        arrays = {'anchor_vertex_indices': anchors, 'anchor_rest_positions': parent_vertices[anchors].copy(),
                  'child_rest_positions': vertices.copy(), 'rest_offsets': vertices - parent_vertices[anchors],
                  'eligible_parent_vertices': eligible}
    reference = _arrays(root, 'vertex-attachment', arrays)
    document = {'schema': SCHEMA if deformation_profile == PROFILE else surface.SCHEMA,
        'profile': deformation_profile, 'attachment_id': attachment_id,
        'entity_id': eid, 'parent_actor_id': actor_id, 'parent_entity_id': parent['entity_id'],
        'parent_part_id': part_id, 'parent_topology': _topology(parent_vertices, parent_faces),
        'child_topology': _topology(vertices, current['faces']), 'coordinates': reference,
        'ownership_policy': {'excluded_joint_ids': excluded,
            'candidate_scope': 'original parent-part vertices incident to its current source triangles',
            'selection': selection, 'excluded_support_must_remain_zero': True},
        'recipe': recipe, 'child_vertices': len(vertices),
        'rest_offset_distance_m': {'minimum': float(distances.min()), 'median': float(np.median(distances)),
                                   'maximum': float(distances.max())},
        'source_edit_rule': 'same vertex/triangle correspondence retains anchors; child vertex edits change offsets; parent rest edits translate the anchored rest position; current skin, rig, morphs and clocks are read live',
        'runtime_rule': 'parent-anchor morph displacement followed by that anchor exact four-influence LBS; the rest offset receives the same weighted linear transform',
        'export_rule': 'standard skin and morph arrays plus parent joint channels; no animation frame bake'}
    if deformation_profile == surface.PROFILE:
        document['source_edit_rule'] = 'same parent/child topology retains triangle coordinates; child edits change offsets; parent rest edits shift the barycentric rest point; current rig, skin, morphs and clocks are read live'
        document['runtime_rule'] = 'convex interpolation of parent morph and skin fields, then ordinary four-influence child LBS; this is not interpolation of already-skinned parent triangle positions'
        document['ownership_policy']['candidate_scope'] = 'parent-part triangles whose three vertices satisfy the excluded-joint policy'
        document['ownership_policy']['skin_support'] = 'at most four distinct positive joint influences after convex aggregation; reject rather than truncate'
    if existing:
        document['previous_binding'] = copy.deepcopy(existing)
    # All identity-bearing references above point to immutable binary arrays or
    # raw sources. The portable JSON reference separately validates relocation.
    document['identity'] = _binding_identity(document)
    proposal.setdefault('actor_attachments', {})[attachment_id] = _document(root, 'binding', document)
    return proposal, {'attachment_id': attachment_id, 'entity_id': eid, 'parent_actor_id': actor_id,
        'binding': copy.deepcopy(proposal['actor_attachments'][attachment_id]),
        'identity': document['identity'], 'profile': deformation_profile, 'vertices': len(vertices),
        'rest_offset_distance_m': document['rest_offset_distance_m'], 'ownership_policy': document['ownership_policy'],
        'parent_source_unchanged': proposal['actors'][actor_id] == source['actors'][actor_id],
        'visual_quality_accepted': False}


def _read_binding(source, root, reference):
    from .actors import _rest_from_entity
    from . import appearance_surface_attachment as surface
    document = json.loads(_checked(reference, root).read_text())
    if (document.get('schema'), document.get('profile')) not in (
            (SCHEMA, PROFILE), (surface.SCHEMA, surface.PROFILE)):
        raise ValueError('Unsupported actor attachment binding')
    if document.get('identity') != _binding_identity(document):
        raise ValueError('Attachment binding identity changed')
    parent, part, parent_vertices, parent_faces = _parent(source, document['parent_actor_id'], document['parent_part_id'])
    if (parent['entity_id'] != document['parent_entity_id']
            or _topology(parent_vertices, parent_faces) != document['parent_topology']):
        raise ValueError('Attachment parent vertex correspondence changed; explicitly rebind')
    entities = [e for e in source['entities'] if e['id'] == document['entity_id']]
    if len(entities) != 1:
        raise ValueError('Attachment lost its child entity')
    entity = entities[0]
    if (entity.get('parent') != parent['entity_id'] or any(entity.get(key) != value for key, value in
            [('position', [0, 0, 0]), ('rotation', [0, 0, 0]), ('scale', [1, 1, 1])])):
        raise ValueError('Attachment child transform or parent ownership changed')
    if any(a['entity_id'] == entity['id'] for a in source.get('actors', {}).values()):
        raise ValueError('Attachment child has a second native deformation owner')
    current = _rest_from_entity(source, root, entity['id'])
    if _topology(current['vertices'], current['faces']) != document['child_topology']:
        raise ValueError('Attachment child vertex correspondence changed; explicitly rebind')
    with np.load(_checked(document['coordinates'], root), allow_pickle=False) as archive:
        expected = (surface.FIELDS if document['profile'] == surface.PROFILE else
            {'anchor_vertex_indices', 'anchor_rest_positions', 'child_rest_positions',
             'rest_offsets', 'eligible_parent_vertices'})
        if set(archive.files) != expected:
            raise ValueError('Attachment coordinate fields differ from their schema')
        arrays = {name: archive[name].copy() for name in archive.files}
    anchors = arrays['anchor_vertex_indices']; count = len(current['vertices'])
    if document['profile'] == surface.PROFILE:
        surface.validate_coordinates(arrays, count, parent_vertices, parent_faces)
    elif (anchors.dtype.kind not in 'iu' or anchors.shape != (count,)
            or np.any(anchors < 0) or np.any(anchors >= len(parent_vertices))
            or any(arrays[name].shape != (count, 3) or not np.isfinite(arrays[name]).all()
                   for name in ('anchor_rest_positions', 'child_rest_positions', 'rest_offsets'))
            or not np.array_equal(arrays['rest_offsets'], arrays['child_rest_positions'] - arrays['anchor_rest_positions'])):
        raise ValueError('Attachment coordinate dimensions or offset identity changed')
    eligible, excluded = _eligible(parent, part, parent_faces, document['ownership_policy']['excluded_joint_ids'])
    if (arrays['eligible_parent_vertices'].dtype != bool
            or arrays['eligible_parent_vertices'].shape != eligible.shape
            or not arrays['eligible_parent_vertices'][anchors].all() or not eligible[anchors].all()
            or excluded != document['ownership_policy']['excluded_joint_ids']):
        raise ValueError('Attachment current skin violates its declared anatomy ownership policy')
    global_indices = anchors.astype(np.int64) + part['vertex_start']
    if document['profile'] == surface.PROFILE:
        surface.skin_rows(parent, global_indices, arrays['anchor_barycentric_weights'])
    return document, parent, entity, current, arrays, global_indices


def _parent_clock(parent, root, time):
    """Use the existing current facial and joint-control readers directly."""
    if not parent.get('facial_composition'):
        return None, None, {'pose': copy.deepcopy(parent.get('pose', {})),
                            'root_translation': copy.deepcopy(parent.get('root_translation', [0, 0, 0]))}
    from .face_body_composition import _read, _sample
    from .actors import sample_motion
    binding, arrays = _read(parent, root)
    weights, local = _sample(binding, arrays, time)
    effective = {'pose': copy.deepcopy(parent.get('pose', {})),
                 'root_translation': copy.deepcopy(parent.get('root_translation', [0, 0, 0]))}
    if binding.get('body_motion_id') and local >= arrays['times'][0]:
        effective = sample_motion(parent['motions'][binding['body_motion_id']], parent['rig'], local,
                                  loop=binding.get('loop', False))
    if binding.get('oral_control'):
        from .oral_region import apply_control
        effective, _ = apply_control(parent, binding['oral_control'], weights, effective)
    if binding.get('ocular_control'):
        from .ocular_region import apply_control
        effective, _ = apply_control(parent, binding['ocular_control'], weights, effective)
    return binding, arrays, effective


def resolve_attachments(source, root, *, for_export=False):
    """Expand live bindings into the ordinary actor path on a private snapshot.

The returned derivative is never committed as authored source. Its NPZ/PLY
files are content-addressed compiler products and remain ordinary retained
dependencies of the resulting snapshot.
"""
    if not source.get('actor_attachments'):
        return source
    from .actors import _rest_from_entity, mesh_identity
    from .face_body_composition import target_normal_basis
    from . import appearance_surface_attachment as surface
    result = copy.deepcopy(source); root = Path(root).resolve(); clocks = {}; reports = []; owned_entities = set()
    for attachment_id, reference in source['actor_attachments'].items():
        doc, parent, original_entity, current, data, anchors = _read_binding(source, root, reference)
        if doc['attachment_id'] != attachment_id:
            raise ValueError('Attachment source key differs from its retained identity')
        if doc['entity_id'] in owned_entities:
            raise ValueError('Attachment child has two live attachment owners')
        owned_entities.add(doc['entity_id'])
        aid = 'attachment:' + attachment_id
        if aid in result.get('actors', {}):
            raise ValueError('Attachment derived actor identity is already owned')
        parent_id = doc['parent_actor_id']
        if parent_id not in clocks:
            clocks[parent_id] = _parent_clock(parent, root, source.get('timeline', {}).get('time', 0))
        parent_face, parent_arrays, effective = clocks[parent_id]
        parent_points = np.asarray(parent['rest_mesh']['vertices'])[anchors]
        surface_weights = data.get('anchor_barycentric_weights')
        if surface_weights is not None:
            parent_points = np.einsum('ni,nij->nj', surface_weights, parent_points)
        vertices = (np.asarray(current['vertices']) + parent_points
                    - data['anchor_rest_positions'])
        entity = next(e for e in result['entities'] if e['id'] == doc['entity_id'])
        # Preserve authored normals and UV while quantizing the new rest PLY
        # through the same Float32 mesh writer used by ordinary source parts.
        parts = []
        for part in current['parts']:
            first, end = part['vertex_start'], part['vertex_start'] + part['vertex_count']
            f0, f1 = part['face_start'], part['face_start'] + part['face_count']
            mesh = _mesh(root, part['id'], vertices[first:end],
                np.asarray(current['faces'])[f0:f1] - first,
                None if current.get('normals') is None else np.asarray(current['normals'])[first:end],
                None if current.get('uv') is None else np.asarray(current['uv'])[first:end])
            mesh['material'] = part['material']; parts.append(mesh)
        entity['geometry'] = {'parts': parts}; entity['params'] = {}
        rest = _rest_from_entity(result, root, doc['entity_id'])
        indices, weights = (_skin_rows(parent, anchors) if surface_weights is None else
            surface.skin_rows(parent, anchors, surface_weights))
        skin = {'schema': 'imaginery.skin.v1', 'joint_indices': indices.tolist(), 'weights': weights.tolist(),
            'joint_order': copy.deepcopy(parent['skin']['joint_order']), 'rig_identity': parent['rig']['identity'],
            'mesh_identity': mesh_identity(rest['vertices'], rest['faces']),
            'method': 'exact_single_parent_vertex' if surface_weights is None else 'convex_parent_surface_field',
            'influences': 4, 'normalization_max_error': float(np.abs(weights.sum(axis=1) - 1).max())}
        actor = {'schema': 'imaginery.actor.v1', 'entity_id': doc['entity_id'],
            'rest_mesh': rest, 'rig': copy.deepcopy(parent['rig']), 'skin': skin,
            'pose': copy.deepcopy(parent.get('pose', {}) if for_export else effective.get('pose', {})),
            'root_translation': copy.deepcopy(parent.get('root_translation', [0, 0, 0]) if for_export else effective.get('root_translation', [0, 0, 0])),
            'motions': {}, 'attachment_derived': {'schema': doc['schema'], 'binding': copy.deepcopy(reference),
                'binding_identity': doc['identity'], 'parent_actor_id': parent_id,
                'parent_entity_id': parent['entity_id'], 'anchor_global_indices': anchors.tolist(),
                'parent_skin_sha256': digest(parent['skin']), 'parent_rig_identity': parent['rig']['identity']}}
        if surface_weights is not None:
            actor['attachment_derived']['anchor_barycentric_weights'] = surface_weights.tolist()
        if parent_face:
            basis = parent_arrays['basis'][:, anchors].copy()
            if surface_weights is not None:
                basis = np.einsum('ni,knij->knj', surface_weights, basis)
            active = np.any(basis != 0, axis=(0, 2))
            arrays = {'rest': np.asarray(rest['vertices']), 'faces': np.asarray(rest['faces'], dtype=np.int64),
                'basis': basis, 'times': parent_arrays['times'].copy(),
                'weights': parent_arrays['weights'].copy(), 'active': active}
            deformation = _arrays(root, 'derived-facial-deformation', arrays)
            face_id = digest({'attachment': doc['identity'], 'deformation': deformation['sha256'],
                              'parent': parent_face, 'rest': skin['mesh_identity']})[:24]
            binding = {'performance_id': face_id, 'entity_id': actor['entity_id'], 'actor_id': aid,
                'deformation': deformation, 'rest_mesh_identity': skin['mesh_identity'],
                'rig_identity': parent['rig']['identity'], 'start_seconds': parent_face['start_seconds'],
                'loop': parent_face.get('loop', False), 'body_motion_id': None,
                'normal_policy': 'target_linear'}
            actor['facial_composition'] = binding
            binding['normal_basis'] = target_normal_basis(actor, arrays)['identity']
            result.setdefault('face_performances', {})[face_id] = {**copy.deepcopy(binding),
                'id': face_id, 'owner': 'native_actor', 'entity_ids': [actor['entity_id']],
                'names': copy.deepcopy(source['face_performances'][parent_face['performance_id']]['names']),
                'duration_seconds': float(arrays['times'][-1] - arrays['times'][0]),
                'morph_targets': len(basis), 'keyframes': len(arrays['times']),
                'parent_performance_id': parent_face['performance_id'],
                'live_parent_deformation': copy.deepcopy(parent_face['deformation'])}
            actor['attachment_derived']['parent_facial_deformation'] = copy.deepcopy(parent_face['deformation'])
        result.setdefault('actors', {})[aid] = actor
        reports.append({'attachment_id': attachment_id, 'entity_id': actor['entity_id'],
            'parent_actor_id': parent_id, 'profile': doc['profile'], 'vertices': len(rest['vertices']),
            'binding_identity': doc['identity'], 'parent_skin_sha256': digest(parent['skin']),
            'parent_rig_identity': parent['rig']['identity'],
            'source_clock_seconds': float(source.get('timeline', {}).get('time', 0)),
            'face_dependency_consumed': parent_face is not None,
            'parent_source_unchanged': result['actors'][parent_id] == source['actors'][parent_id]})
    result['actor_attachment_results'] = reports
    return result


def export_attachment_channels(builder, authored, reports):
    """Reuse the parent's actual exported joint samplers, including controls."""
    by_entity = {record['entity_id']: record for record in reports}
    for actor in authored.get('actors', {}).values():
        derived = actor.get('attachment_derived')
        if not derived:
            continue
        parent = by_entity.get(derived['parent_entity_id']); child = by_entity.get(actor['entity_id'])
        if parent is None or child is None:
            raise ValueError('Attachment export lost its parent or child native skin')
        if set(parent['joint_nodes']) != set(child['joint_nodes']):
            raise ValueError('Attachment export joint ownership differs from its parent')
        mapping = {parent['joint_nodes'][name]: child['joint_nodes'][name] for name in parent['joint_nodes']}
        for animation in builder.doc.get('animations', []):
            additions = []
            for channel in list(animation['channels']):
                target = channel['target']
                if target['node'] in mapping:
                    if target['path'] not in {'rotation', 'translation', 'scale'}:
                        raise ValueError('Unsupported parent joint animation channel')
                    additions.append({**copy.deepcopy(channel), 'target': {**target, 'node': mapping[target['node']]}})
            animation['channels'].extend(additions)
        child['source_attachment'] = copy.deepcopy(derived)
    return reports


def dispatch_attachment(service, args):
    source = service.store.snapshot(); revision = source['revision']
    if args.get('expected_revision', revision) != revision:
        from .store import RevisionConflict
        raise RevisionConflict('Attachment operation has a stale source revision')
    proposal, result = bind_attachment(source, service.store.project_dir, args)
    # Exercise the same current source reader before committing an owner.
    _read_binding(proposal, service.store.project_dir, proposal['actor_attachments'][result['attachment_id']])
    commit = service.store.execute('source.replace', {'source': proposal, 'script': 'native:actor.attach_surface'}, revision)
    return {**result, 'revision': commit['revision'], 'effects': commit['effects']}

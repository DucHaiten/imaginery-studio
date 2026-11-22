"""Owned atlas/refinement operations and replayable surface correspondence.

One selected triangle becomes three triangles around its rounded centroid.
Original vertex/attribute rows and every unselected face retain their indices.
The immutable witness describes the exact canonical barycentric partition;
its two directed surface bounds apply to all points of each triangle, not
only to sampled vertices. Source publication belongs to AuthoringSession.
"""
from __future__ import annotations

import copy
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

import numpy as np

from .authoring_geometry import AuthoringMeshError, _affected_intersections, _indices, _read
from .authoring_uv import _finish, _stable_input, atlas_arrays, retained_surface
from .meshes import topology_report, validate_mesh_arrays


SCHEMA = 'imaginery.triangle-centroid-refinement.v051'
VERSION = 1
CORRESPONDENCE_SCHEMA = 'imaginery.surface-topology-correspondence.v051'
CORRESPONDENCE_VERSION = 2
MAX_SELECTED_FACES = 4096
MAX_VERTICES = 200000
MAX_FACES = 400000
MAX_HISTORY = 32
_REF_KEYS = {'path', 'sha256', 'immutable'}


def _sha(value):
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{64}', value) is None:
        raise AuthoringMeshError('expected_mesh_sha256 must be an exact lowercase SHA256')
    return value


def _tolerance(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise AuthoringMeshError('max_surface_error_m must be an explicit finite nonnegative distance')
    return float(value)


def _ref(path, sha):
    return {'path': str(path), 'sha256': sha, 'immutable': True}


def _upper_float(value):
    """Round an exact nonnegative rational upward to a binary64 report value."""
    result = float(value)
    if Fraction.from_float(result) < value:
        result = math.nextafter(result, math.inf)
    return result


def _centroid_error_bound(source_rows, rounded):
    # Float32 inputs and outputs are exact binary rationals. Their arithmetic
    # mean has denominator three. The L1 residual bounds Euclidean distance
    # without an unproved square-root rounding step.
    errors = []
    for corners, point in zip(source_rows, rounded):
        residual = Fraction(0)
        for column, stored in zip(corners.T, point):
            exact = sum((Fraction.from_float(float(x)) for x in column), Fraction(0)) / 3
            residual += abs(Fraction.from_float(float(stored)) - exact)
        errors.append(_upper_float(residual))
    return errors


def _normal_report(source_rows, rounded):
    """Bound the ideal normalize-on-load normal field, separately from shape.

    Mitsuba's PLY loader normalizes each input normal. On a child face, its
    unnormalized interpolant differs from the parent's by at most ||c-m||,
    where m is the mean of the three loaded parent normals and c is the loaded
    new normal. A common positive hemisphere lower-bounds both interpolant
    lengths by mu; normalization is 2/mu Lipschitz. Without that hemisphere
    the universal pi bound is retained. Native floating-point evaluation and
    radiance are measured independently, not claimed to be bit-identical.
    """
    rows = source_rows.astype(float)
    unit = rows / np.linalg.norm(rows, axis=2, keepdims=True)
    centres = rounded.astype(float)
    centres /= np.linalg.norm(centres, axis=1, keepdims=True)
    mean = unit.mean(axis=1)
    difference = np.linalg.norm(centres - mean, axis=1)
    hemisphere = np.min(np.einsum('nkj,nj->nk', unit, centres), axis=1)
    margin = 64 * np.finfo(float).eps
    bounds = []
    for error, minimum in zip(difference, hemisphere):
        lower = float(minimum) - margin
        upper = float(error) + margin
        bounds.append(math.pi if lower <= 0 else min(math.pi, 2 * math.asin(min(1., upper / lower))))
    constant = np.all(source_rows == source_rows[:, :1], axis=(1, 2))
    for index in np.flatnonzero(constant):
        if np.array_equal(rounded[index], source_rows[index, 0]):
            bounds[index] = 0.
    return {'stored_convention': 'Float32 arithmetic mean of the three authored normal rows; no pre-normalization',
            'native_ply_convention': 'Mitsuba normalizes each loaded vertex normal before barycentric shading interpolation',
            'ideal_normal_field_angle_bound_rad': max(bounds, default=0.),
            'per_selected_face_ideal_angle_bound_rad': bounds,
            'bound_scope': 'Real-arithmetic normalize-on-load model; native Float32 interpolation and radiance require separate observations',
            'radiance_bit_identical': False,
            'old_normal_rows_unchanged': True}


def centroid_refine_arrays(original, face_indices, max_surface_error_m):
    """Pure deterministic refinement with a whole-surface correspondence bound."""
    limit = _tolerance(max_surface_error_m)
    source = validate_mesh_arrays(*(original[name] for name in ('vertices', 'faces', 'normals', 'uv')))
    vertices, faces, normals, uv = (source[name] for name in ('vertices', 'faces', 'normals', 'uv'))
    if normals is None or uv is None:
        raise AuthoringMeshError('Centroid refinement requires retained per-vertex normals and UV coordinates')
    selected = np.sort(_indices(face_indices, len(faces), 'face_indices'))
    if len(selected) > MAX_SELECTED_FACES:
        raise AuthoringMeshError('A refinement cannot select more than 4096 faces')
    if len(vertices) + len(selected) > MAX_VERTICES or len(faces) + 2 * len(selected) > MAX_FACES:
        raise AuthoringMeshError('Refined output exceeds 200000 vertices or 400000 triangles')
    parents = faces[selected]
    centres = vertices[parents].astype(float).mean(axis=1).astype('<f4')
    centre_normals = normals[parents].astype(float).mean(axis=1).astype('<f4')
    centre_uv = uv[parents].astype(float).mean(axis=1).astype('<f4')
    # The native PLY consumer normalizes in Float32. A finite nonzero stored
    # vector is insufficient: cancellation can underflow its squared length,
    # and a large authored vector can overflow it, producing NaN/Inf normals.
    with np.errstate(over='ignore', under='ignore', invalid='ignore'):
        normal_lengths2 = np.sum(normals * normals, axis=1, dtype=np.float32)
        centre_lengths2 = np.sum(centre_normals * centre_normals, axis=1, dtype=np.float32)
    if (not np.isfinite(normal_lengths2).all() or np.any(normal_lengths2 <= 0) or
            not np.isfinite(centre_lengths2).all() or np.any(centre_lengths2 <= 0)):
        raise AuthoringMeshError('Normals must remain nonzero and finite under native Float32 normalization')
    appended = np.arange(len(vertices), len(vertices) + len(selected), dtype=np.int32)
    output_faces = np.concatenate((faces.copy(), np.empty((2 * len(selected), 3), dtype=np.int32)))
    output_faces[selected] = np.column_stack((parents[:, 0], parents[:, 1], appended))
    output_faces[len(faces)::2] = np.column_stack((parents[:, 1], parents[:, 2], appended))
    output_faces[len(faces) + 1::2] = np.column_stack((parents[:, 2], parents[:, 0], appended))
    arrays = validate_mesh_arrays(np.vstack((vertices, centres)), output_faces,
                                  np.vstack((normals, centre_normals)), np.vstack((uv, centre_uv)))
    children = np.column_stack((selected, np.arange(len(faces), len(output_faces), 2),
                                np.arange(len(faces) + 1, len(output_faces), 2)))
    old_tri = vertices[parents].astype(float)
    reference = np.cross(old_tri[:, 1] - old_tri[:, 0], old_tri[:, 2] - old_tri[:, 0])
    tri = arrays['vertices'][output_faces[children]].astype(float)
    cross = np.cross(tri[:, :, 1] - tri[:, :, 0], tri[:, :, 2] - tri[:, :, 0])
    if np.any(np.einsum('nkj,nj->nk', cross, reference) <= 0):
        raise AuthoringMeshError('Rounded centroid changes a child triangle orientation')
    old_uv = uv[parents].astype(float)
    new_uv = arrays['uv'][output_faces[children]].astype(float)
    det = lambda p: (p[..., 1, 0] - p[..., 0, 0]) * (p[..., 2, 1] - p[..., 0, 1]) - (p[..., 1, 1] - p[..., 0, 1]) * (p[..., 2, 0] - p[..., 0, 0])
    old_sign, child_sign = det(old_uv), det(new_uv)
    if np.any((old_sign[:, None] != 0) & (old_sign[:, None] * child_sign <= 0)):
        raise AuthoringMeshError('Rounded centroid collapses or flips an authored UV triangle')
    errors = _centroid_error_bound(vertices[parents], centres)
    bound = max(errors, default=0.)
    if bound > limit:
        raise AuthoringMeshError('Rounded centroid exceeds max_surface_error_m: ' + str(bound))
    uv_errors = _centroid_error_bound(uv[parents], centre_uv)
    witness = {
        'input_vertices': len(vertices), 'input_faces': len(faces),
        'selected_face_indices': selected.tolist(), 'appended_vertex_indices': appended.tolist(),
        'appended_vertex_sources': parents.tolist(), 'weight_numerators': [1, 1, 1], 'weight_denominator': 3,
        'selected_face_children': children.tolist(),
        'child_corner_barycentric_numerators': [[[3, 0, 0], [0, 3, 0], [1, 1, 1]],
                                               [[0, 3, 0], [0, 0, 3], [1, 1, 1]],
                                               [[0, 0, 3], [3, 0, 0], [1, 1, 1]]],
        'unselected_face_mapping': 'identity', 'original_vertex_mapping': 'identity',
    }
    measurement = {
        'operation': 'triangle_centroid_split', 'selected_face_indices': selected.tolist(),
        'new_vertex_indices': appended.tolist(), 'selected_face_children': children.tolist(),
        'input_vertices': len(vertices), 'output_vertices': len(arrays['vertices']),
        'input_triangles': len(faces), 'output_triangles': len(output_faces),
        'old_positions_unchanged': True, 'old_uv_unchanged': True, 'old_normals_unchanged': True,
        'unselected_faces_unchanged': True, 'boundary_edges_unchanged': True,
        'surface_error': {
            'coordinate_space': 'entity_local_m',
            'source_to_output_m_upper': bound, 'output_to_source_m_upper': bound,
            'max_surface_error_m': limit, 'per_new_vertex_l1_error_m_upper': errors,
            'method': 'Exact-rational Float32 centroid residual and piecewise-linear barycentric correspondence',
            'proof': 'Three canonical barycentric child domains partition each parent. On either mapped triangle, displacement is the centroid residual times its barycentric coefficient in [0,1]. The maximum L1 residual therefore bounds both directed whole-surface distances.',
            'surface_scope': 'All points on every serialized triangle; unchanged triangles have zero displacement',
        },
        'uv_interpolation_l1_error_upper': max(uv_errors, default=0.),
        'normal_interpolation': _normal_report(normals[parents], centre_normals),
        'validation': {'status': 'pass', 'precision': 'Float32 positions, normals and UV',
                       'degenerate_triangles': 0, 'orientation_preserved': True,
                       'final_quality': 'not_assessed'},
    }
    return {'arrays': arrays, 'mapping': witness, 'measurement': measurement}


def _same_topology(first, second):
    return len(first['vertices']) == len(second['vertices']) and np.array_equal(first['faces'], second['faces'])


def _read_ref(reference, root):
    if not isinstance(reference, dict) or set(reference) != _REF_KEYS or reference.get('immutable') is not True:
        raise AuthoringMeshError('Topology correspondence requires an immutable path/SHA256 reference')
    _sha(reference.get('sha256'))
    path = (Path(root).resolve() / str(reference.get('path', ''))).resolve()
    if not path.is_relative_to(Path(root).resolve()) or not path.is_file():
        raise AuthoringMeshError('Topology correspondence dependency is outside or missing from the project')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != reference['sha256']:
        raise AuthoringMeshError('Topology correspondence dependency bytes changed')
    return path, data


def _operation(record):
    return 'triangle_centroid_split' if record['schema'] == SCHEMA else record['operation']


def _reproduce_operation(original, record):
    operation = _operation(record)
    if operation == 'triangle_centroid_split':
        return centroid_refine_arrays(original, record['mapping']['selected_face_indices'],
                                      record['measurement']['surface_error']['max_surface_error_m'])
    if operation == 'uv_atlas':
        return atlas_arrays(original, padding=record['measurement']['padding'])
    raise AuthoringMeshError('Unknown retained surface operation')


def _same_witness_document(actual, expected):
    # Python equality alone treats True, 1 and 1.0 as the same map entry.
    # Retained witnesses must reproduce both their values and their JSON types.
    try:
        return (json.dumps(actual, sort_keys=True, separators=(',', ':'), allow_nan=False) ==
                json.dumps(expected, sort_keys=True, separators=(',', ':'), allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise AuthoringMeshError('Topology correspondence contains noncanonical witness data') from exc


def refinement_history(part, root, *, entity_id=None):
    """Validate mixed operations, including unchanged historical v1 witnesses.

    The public name and geometry head remain compatible with centroid callers.
    Geometry/UV edits between retained steps may change attributes but cannot
    change index correspondence without another validated operation record.
    """
    head = part.get('authoring', {}).get('topology_refinement')
    if head is None:
        return []
    if (not isinstance(head, dict) or set(head) != {'schema', 'version', 'witness', 'depth'} or
            (head.get('schema'), head.get('version')) not in (
                (SCHEMA, VERSION), (CORRESPONDENCE_SCHEMA, CORRESPONDENCE_VERSION)) or
            type(head.get('version')) is not int or
            type(head.get('depth')) is not int or not 1 <= head['depth'] <= MAX_HISTORY):
        raise AuthoringMeshError('Unknown topology correspondence head')
    reference, records, seen = head['witness'], [], set()
    while reference is not None:
        path, data = _read_ref(reference, root)
        if path in seen or len(records) >= MAX_HISTORY:
            raise AuthoringMeshError('Topology correspondence history is cyclic or exceeds its admitted depth')
        seen.add(path)
        try:
            record = json.loads(data)
        except (ValueError, UnicodeDecodeError) as exc:
            raise AuthoringMeshError('Topology correspondence is not valid JSON') from exc
        legacy = isinstance(record, dict) and record.get('schema') == SCHEMA
        expected_keys = {'schema', 'version', 'entity_id', 'part_id', 'input_mesh',
                         'output_mesh', 'previous', 'mapping', 'measurement'}
        if not legacy:
            expected_keys.add('operation')
        if (not isinstance(record, dict) or set(record) != expected_keys or
                (record.get('schema'), record.get('version')) not in (
                    (SCHEMA, VERSION), (CORRESPONDENCE_SCHEMA, CORRESPONDENCE_VERSION)) or
                type(record.get('version')) is not int or
                record.get('part_id') != part.get('id') or
                entity_id is not None and record.get('entity_id') != entity_id):
            raise AuthoringMeshError('Topology correspondence does not match its source owner')
        for key in ('input_mesh', 'output_mesh'):
            _read_ref(record[key], root)
        original, produced = _read(record['input_mesh'], root), _read(record['output_mesh'], root)
        try:
            expected = _reproduce_operation(original, record)
        except (KeyError, TypeError) as exc:
            raise AuthoringMeshError('Topology correspondence has incomplete witness data') from exc
        if (not _same_witness_document(record['mapping'], expected['mapping']) or
                not _same_witness_document(record['measurement'], expected['measurement'])):
            raise AuthoringMeshError('Topology correspondence witness does not reproduce the declared operation')
        if any(not np.array_equal(produced[key], expected['arrays'][key]) for key in ('vertices', 'faces', 'normals', 'uv')):
            raise AuthoringMeshError('Topology correspondence output differs from its real surface construction')
        records.append({'reference': copy.deepcopy(reference), 'record': record,
                        'original': original, 'produced': produced})
        reference = record['previous']
    records.reverse()
    if len(records) != head['depth']:
        raise AuthoringMeshError('Topology correspondence depth differs from the retained chain')
    if ((records[-1]['record']['schema'], records[-1]['record']['version']) !=
            (head['schema'], head['version']) or
            head['schema'] == SCHEMA and any(item['record']['schema'] != SCHEMA for item in records)):
        raise AuthoringMeshError('Topology correspondence head differs from its retained operation version')
    for previous, following in zip(records, records[1:]):
        if not _same_topology(previous['produced'], following['original']):
            raise AuthoringMeshError('Sequential surface operations have no compatible topology correspondence')
    current = _read(part, root)
    if not _same_topology(records[-1]['produced'], current):
        raise AuthoringMeshError('Current topology changed outside the retained refinement correspondence')
    return records


def _persist_witness(root, document):
    payload = (json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
    signature = hashlib.sha256(payload).hexdigest()
    directory = Path(root).resolve() / 'geometry' / 'authoring' / 'topology'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('refinement-' + signature + '.json')
    if path.exists():
        if path.read_bytes() != payload:
            raise AuthoringMeshError('An immutable topology witness was modified')
        return _ref(path.relative_to(Path(root).resolve()).as_posix(), signature)
    fd, name = tempfile.mkstemp(prefix='.candidate-', suffix='.json', dir=directory)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_bytes() != payload:
                raise AuthoringMeshError('An immutable topology witness was modified')
    finally:
        temporary.unlink(missing_ok=True)
    return _ref(path.relative_to(Path(root).resolve()).as_posix(), signature)


def topology_operation_sources(mapping, operation):
    """Return exact vertex and face ancestry for an independent surface field."""
    if operation == 'uv_atlas':
        return {'vertex_sources': copy.deepcopy(mapping['vertex_sources']),
                'barycentric_sources': None, 'face_sources': copy.deepcopy(mapping['face_sources'])}
    if operation != 'triangle_centroid_split':
        raise AuthoringMeshError('Unknown surface-domain correspondence operation')
    vertices = list(range(mapping['input_vertices'])) + [-1] * len(mapping['appended_vertex_indices'])
    barycentric = {str(index): {'vertices': copy.deepcopy(sources),
                               'weight_numerators': copy.deepcopy(mapping['weight_numerators']),
                               'weight_denominator': mapping['weight_denominator']}
                   for index, sources in zip(mapping['appended_vertex_indices'], mapping['appended_vertex_sources'])}
    faces = list(range(mapping['input_faces']))
    for parent in mapping['selected_face_indices']:
        faces.extend([parent, parent])
    return {'vertex_sources': vertices, 'barycentric_sources': barycentric, 'face_sources': faces}


def validate_surface_domain_input(root, entity, part, original):
    if 'surface_domain' in part:
        from .surface_domain import read_surface_domain
        read_surface_domain(root, part['surface_domain'], entity_id=entity['id'],
                            part_id=part.get('id'), mesh_ref=_ref(original['path'], original['sha256']))


def append_correspondence(group, root, *, operation):
    """Retain a checked operation and transport any separately bound domain."""
    receipt, part, history = group['receipt'], group['part'], group['history']
    before = _ref(receipt['before_path'], receipt['before_sha256'])
    after = _ref(receipt['after_path'], receipt['after_sha256'])
    document = {'schema': CORRESPONDENCE_SCHEMA, 'version': CORRESPONDENCE_VERSION,
                'operation': operation, 'entity_id': group['entity']['id'], 'part_id': part.get('id'),
                'input_mesh': before, 'output_mesh': after,
                'previous': copy.deepcopy(history[-1]['reference']) if history else None,
                'mapping': group['refined']['mapping'], 'measurement': group['refined']['measurement']}
    reference = _persist_witness(root, document)
    part.setdefault('authoring', {})['topology_refinement'] = {
        'schema': CORRESPONDENCE_SCHEMA, 'version': CORRESPONDENCE_VERSION,
        'witness': reference, 'depth': len(history) + 1}
    if 'surface_domain' in part:
        from .surface_domain import remap_surface_domain
        part['surface_domain'] = remap_surface_domain(root, part['surface_domain'], before, after,
            entity_id=group['entity']['id'], part_id=part.get('id'),
            **topology_operation_sources(group['refined']['mapping'], operation))
        receipt['surface_domain'] = copy.deepcopy(part['surface_domain'])
    receipt['correspondence'] = copy.deepcopy(reference)
    part['authoring']['surface_edit'] = copy.deepcopy(receipt)


def apply_topology_refinements(source, root, refinements):
    if not isinstance(refinements, list) or not refinements:
        raise AuthoringMeshError('topology_refinements must be a nonempty list')
    proposal = copy.deepcopy(source)
    groups, seen, total = [], set(), 0
    allowed = {'entity_id', 'part_id', 'expected_mesh_sha256', 'face_indices', 'max_surface_error_m'}
    for request in refinements:
        if not isinstance(request, dict) or set(request) - allowed:
            raise AuthoringMeshError('Unknown topology refinement fields')
        expected = _sha(request.get('expected_mesh_sha256'))
        limit = _tolerance(request.get('max_surface_error_m'))
        entity, part, original = retained_surface(proposal, root, request.get('entity_id'), request.get('part_id'), expected)
        key = (entity['id'], part.get('id'))
        if key in seen:
            raise AuthoringMeshError('Select a part only once per refinement transaction')
        seen.add(key)
        history = refinement_history(part, root, entity_id=entity['id'])
        if len(history) >= MAX_HISTORY:
            raise AuthoringMeshError('Topology refinement history reached its admitted depth of 32')
        validate_surface_domain_input(root, entity, part, original)
        refined = centroid_refine_arrays(original, request.get('face_indices'), limit)
        total += len(refined['mapping']['selected_face_indices'])
        if total > MAX_SELECTED_FACES:
            raise AuthoringMeshError('A refinement transaction cannot select more than 4096 faces')
        arrays = refined['arrays']
        affected = np.asarray(refined['mapping']['selected_face_children']).reshape(-1)
        hits, pairs = _affected_intersections(arrays['vertices'], arrays['faces'], affected)
        if len(hits):
            raise AuthoringMeshError('Refined triangle neighbourhood self-intersects: ' + str(hits[:8].tolist()))
        before_topology = topology_report(original['vertices'], original['faces'])
        after_topology = topology_report(arrays['vertices'], arrays['faces'])
        if before_topology['closed'] and not after_topology['closed']:
            raise AuthoringMeshError('Centroid refinement opened a declared closed surface')
        receipt = copy.deepcopy(refined['measurement'])
        receipt.update(entity_id=entity['id'], part_id=part.get('id'),
                       before_path=original['path'], before_sha256=original['sha256'],
                       topology_before=before_topology, topology_after=after_topology,
                       collision_validation={'self_intersections': 0, 'candidate_pairs_tested': pairs,
                                             'scope': 'Every child triangle against the entire edited part'})
        groups.append({'entity': entity, 'part': part, 'original': original, 'arrays': arrays,
                       'receipt': receipt, 'refined': refined, 'history': history})
    # Every request and every witness is checked before any output is written.
    for group in groups:
        _stable_input(root, group['original'])
    result = _finish(proposal, groups, root)
    for group in groups:
        append_correspondence(group, root, operation='triangle_centroid_split')
    return result


def _replay_operation(arrays, item):
    record = item['record']
    if not _same_topology(arrays, item['original']):
        raise AuthoringMeshError('Replay input topology differs from the retained surface correspondence')
    if _operation(record) == 'triangle_centroid_split':
        return centroid_refine_arrays(arrays, record['mapping']['selected_face_indices'],
                                      record['measurement']['surface_error']['max_surface_error_m'])
    # Atlas UVs are authored layout, not a request to classify a new dominant
    # axis on every regeneration. Reuse its verified index map and UV rows;
    # producer positions/normals travel through the exact seam vertex sources.
    from .geometry_v050 import _normals
    indices = np.asarray(record['mapping']['vertex_sources'], dtype=np.int64)
    normals = arrays['normals']
    if normals is None:
        normals = _normals(arrays['vertices'].astype(float), arrays['faces'])
    produced = item['produced']
    output = validate_mesh_arrays(arrays['vertices'][indices], produced['faces'],
                                  normals[indices], produced['uv'])
    return {'arrays': output, 'measurement': {'operation': 'replay_retained_uv_atlas',
            'vertex_mapping': 'verified output-to-input source indices',
            'uv_layout': 'retained authored atlas rows; no reprojection or chart reassignment',
            'input_vertices': len(arrays['vertices']), 'output_vertices': len(output['vertices'])}}


def replay_refinement_deltas(existing, old_baseline, new_baseline, root):
    """Transfer edited positions/UV through a verified topology operation chain.

    Replaying the chain on both producer baselines supplies the correspondence.
    Current minus replayed-old is the retained local edit, including edits to
    inserted vertices. It is added to replayed-new before normal validation.
    """
    part = existing['geometry']
    history = refinement_history(part, root, entity_id=existing['id'])
    if not history:
        raise AuthoringMeshError('Edited topology requires an explicit retained refinement witness')
    old, fresh, current = _read(old_baseline, root), _read(new_baseline, root), _read(part, root)
    if not _same_topology(old, fresh) or not _same_topology(old, history[0]['original']):
        raise AuthoringMeshError('Procedural baseline topology is incompatible with the retained refinement correspondence')
    old_refined, fresh_refined = old, fresh
    bounds, operations = [], []
    for item in history:
        record = item['record']
        a = _replay_operation(old_refined, item)
        b = _replay_operation(fresh_refined, item)
        old_refined, fresh_refined = a['arrays'], b['arrays']
        operations.append(_operation(record))
        if _operation(record) == 'triangle_centroid_split':
            bounds.append({'old': a['measurement']['surface_error'], 'new': b['measurement']['surface_error']})
    if not _same_topology(current, old_refined):
        raise AuthoringMeshError('Edited source no longer matches the replayed refinement topology')
    delta = current['vertices'].astype(float) - old_refined['vertices'].astype(float)
    delta_uv = current['uv'].astype(float) - old_refined['uv'].astype(float)
    positions = fresh_refined['vertices'].astype(float) + delta
    uv = fresh_refined['uv'].astype(float) + delta_uv
    from .geometry_v050 import _normals
    with np.errstate(over='ignore', invalid='ignore'):
        rounded_positions = positions.astype('<f4')
    if not np.isfinite(rounded_positions).all():
        raise AuthoringMeshError('Transferred refinement positions exceed the Float32 range')
    arrays = validate_mesh_arrays(rounded_positions, current['faces'],
                                  _normals(rounded_positions.astype(float), current['faces']), uv, require_closed=True)
    old_tri = fresh_refined['vertices'][current['faces']].astype(float)
    new_tri = arrays['vertices'][current['faces']].astype(float)
    old_cross = np.cross(old_tri[:, 1] - old_tri[:, 0], old_tri[:, 2] - old_tri[:, 0])
    new_cross = np.cross(new_tri[:, 1] - new_tri[:, 0], new_tri[:, 2] - new_tri[:, 0])
    if np.any(np.einsum('ij,ij->i', old_cross, new_cross) <= 0):
        raise AuthoringMeshError('Transferred refinement edits reverse a regenerated triangle')
    changed = np.flatnonzero(np.any(arrays['vertices'] != fresh_refined['vertices'], axis=1))
    affected = np.flatnonzero(np.isin(arrays['faces'], changed).any(axis=1))
    hits, pairs = _affected_intersections(arrays['vertices'], arrays['faces'], affected)
    if len(hits):
        raise AuthoringMeshError('Transferred refinement edits self-intersect regenerated geometry')
    for original in (old, fresh, current):
        _stable_input(root, original)
    return {'arrays': arrays, 'authoring': copy.deepcopy(part.get('authoring', {})),
            'measurement': {'operation': ('replay_centroid_refinement_deltas' if 'uv_atlas' not in operations
                                           else 'replay_surface_correspondence_deltas'),
                'entity_id': existing['id'], 'operations': operations,
                'part_id': part.get('id'), 'steps': len(history),
                'coordinate_space': 'entity_local_m',
                'old_baseline': _ref(old['path'], old['sha256']),
                'new_baseline': _ref(fresh['path'], fresh['sha256']),
                'edited_input': _ref(current['path'], current['sha256']),
                'correspondence': copy.deepcopy(history[-1]['reference']),
                'changed_vertex_indices': changed.tolist(), 'topology_unchanged_from_edited_input': True,
                'transferred_position_rounding_m_max': float(np.linalg.norm(arrays['vertices'].astype(float) - positions, axis=1).max()),
                'transferred_uv_rounding_max': float(np.abs(arrays['uv'].astype(float) - uv).max()),
                'baseline_refinement_bounds': bounds, 'normals': 'recomputed from regenerated edited geometry',
                'self_intersections': 0, 'candidate_pairs_tested': pairs}}

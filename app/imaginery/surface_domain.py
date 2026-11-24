"""Persistent metric material coordinates for a retained rigid triangle part.

The source PLY keeps its presentation UVs. This module retains a separate metric
chart, reconstructs each supported correspondence, and produces the PLY actually
consumed by materials. Ownership, transactions and scene publication stay with
the caller. Domain identity is independent of dependency paths and relocation.
"""
from __future__ import annotations

import copy
from fractions import Fraction
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile

import numpy as np

from .meshes import validate_mesh_arrays


SCHEMA = 'imaginery.surface-domain.v051'
MAX_VERTICES = 200000
MAX_FACES = 400000
MAX_GENERATIONS = 64
MAX_BARYCENTRIC_VERTICES = 4096
_REF_KEYS = {'path', 'sha256', 'immutable'}
_DOC_KEYS = {'schema', 'domain_id', 'owner', 'source_uv_units', 'metre_scale',
             'uv_m', 'face_chart_ids', 'chart_ids', 'generation', 'mesh',
             'root', 'parent', 'mapping'}


class SurfaceDomainError(ValueError):
    """A metric domain cannot be reconstructed for its declared source owner."""


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'),
                       ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')


def _same_witness_value(value, expected):
    """Compare JSON types as well as values, including nested numeric arrays."""
    try:
        return _json_bytes(value) == _json_bytes(expected)
    except (TypeError, ValueError, OverflowError):
        return False


def _owner(entity_id, part_id):
    if not isinstance(entity_id, str) or not entity_id or len(entity_id) > 256:
        raise SurfaceDomainError('Surface domain requires an explicit entity owner')
    if part_id is not None and (not isinstance(part_id, str) or not part_id or len(part_id) > 256):
        raise SurfaceDomainError('Surface domain part owner must be a nonempty ID or null')
    return {'entity_id': entity_id, 'part_id': part_id}


def _units(uv_units, metre_scale):
    if not isinstance(uv_units, str) or uv_units not in ('metres', 'scaled'):
        raise SurfaceDomainError('Declare existing UV units as metres or scaled')
    try:
        valid = (isinstance(metre_scale, (list, tuple)) and len(metre_scale) == 2 and
            all(not isinstance(x, (bool, np.bool_)) and isinstance(x, (int, float, np.integer, np.floating))
                and math.isfinite(float(x)) and float(x) > 0 for x in metre_scale))
    except (TypeError, ValueError, OverflowError):
        valid = False
    if not valid:
        raise SurfaceDomainError('metre_scale requires two positive finite metres-per-UV-unit values')
    scale = [float(x) for x in metre_scale]
    if uv_units == 'metres' and scale != [1., 1.]:
        raise SurfaceDomainError('metres requires metre_scale [1, 1]')
    return scale


def _integer(value, label, *, minimum=0, maximum=None):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise SurfaceDomainError(label + ' must be an integer')
    value = int(value)
    if value < minimum or (maximum is not None and value > maximum):
        raise SurfaceDomainError(label + ' is outside the admitted range')
    return value


def _indices(values, size, length, label, *, minimum=0):
    if (not isinstance(values, (list, tuple, np.ndarray)) or
            (isinstance(values, np.ndarray) and values.ndim != 1) or len(values) != length):
        raise SurfaceDomainError(label + ' must have one index per output element')
    return np.asarray([_integer(x, label, minimum=minimum, maximum=size - 1)
                       for x in values], dtype=np.int64)


def _uv(values, count):
    try:
        original = np.asarray(values)
        if original.shape != (count, 2) or original.dtype.kind not in 'fiu':
            raise SurfaceDomainError('Surface coordinates must be a numeric Nx2 array')
        if any(isinstance(x, (bool, np.bool_)) for x in np.asarray(values, dtype=object).flat):
            raise SurfaceDomainError('Surface coordinates cannot contain booleans')
        with np.errstate(over='ignore', invalid='ignore'):
            result = original.astype('<f4')
        if not np.isfinite(result).all():
            raise SurfaceDomainError('Surface coordinates must fit finite Float32 metres')
        return result
    except (TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, SurfaceDomainError):
            raise
        raise SurfaceDomainError('Invalid surface coordinate array') from exc


class _Reader:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.payloads = {}
        self.meshes = {}

    def pinned(self, reference, *, domain=False):
        if not isinstance(reference, dict) or not isinstance(reference.get('path'), str):
            raise SurfaceDomainError('A retained path and SHA256 are required')
        if domain and (set(reference) != _REF_KEYS or reference.get('immutable') is not True):
            raise SurfaceDomainError('Surface domain requires an immutable path/SHA256 reference')
        sha = reference.get('sha256') or reference.get('artifact_sha256')
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
            raise SurfaceDomainError('A retained reference requires an exact SHA256')
        if reference.get('sha256') and reference.get('artifact_sha256') and reference['sha256'] != reference['artifact_sha256']:
            raise SurfaceDomainError('Retained mesh identities disagree')
        path = (self.root / reference['path']).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise SurfaceDomainError('Surface dependency is outside or missing from the project')
        if path.stat().st_size > 64000000:
            raise SurfaceDomainError('Surface dependency exceeds the bounded retained-file profile')
        if path not in self.payloads:
            payload = path.read_bytes()
            self.payloads[path] = (hashlib.sha256(payload).hexdigest(), payload)
        observed, _ = self.payloads[path]
        if observed != sha:
            raise SurfaceDomainError('Retained surface dependency bytes differ from their SHA256')
        from .operation_reads import note_validation_read
        note_validation_read(self.root, reference['path'], path, observed)
        return {'path': path.relative_to(self.root).as_posix(), 'sha256': sha, 'immutable': True}

    def document(self, reference):
        ref = self.pinned(reference, domain=True)
        try:
            document = json.loads(self.payloads[self.root / ref['path']][1])
        except (ValueError, UnicodeError) as exc:
            raise SurfaceDomainError('Surface domain is not valid JSON') from exc
        return ref, document

    def mesh(self, reference):
        ref = self.pinned(reference)
        path = self.root / ref['path']
        if path.suffix.lower() != '.ply':
            raise SurfaceDomainError('Surface domain requires retained triangle PLY geometry')
        if path in self.meshes:
            return self.meshes[path]
        from trimesh.exchange.ply import load_ply
        raw = load_ply(io.BytesIO(self.payloads[path][1]), fix_texture=False, skip_materials=True)
        elements = raw.get('metadata', {}).get('_ply_raw', {})
        vertex = elements.get('vertex', {})
        names = set(vertex.get('properties', {}))
        if names - {'x', 'y', 'z', 'nx', 'ny', 'nz', 'u', 'v', 's', 't', 'texture_u', 'texture_v'}:
            raise SurfaceDomainError('PLY attributes exceed the rigid position/normal/UV profile')
        if set(elements.get('face', {}).get('properties', {})) - {'vertex_index', 'vertex_indices'}:
            raise SurfaceDomainError('Per-face PLY attributes need their own correspondence')
        if names & {'nx', 'ny', 'nz'} and not {'nx', 'ny', 'nz'} <= names:
            raise SurfaceDomainError('PLY normals require all three components')
        uv = None
        for a, b in [('u', 'v'), ('texture_u', 'texture_v'), ('s', 't')]:
            if a in names or b in names:
                if not {a, b} <= names:
                    raise SurfaceDomainError('PLY UV requires both components')
                uv = np.column_stack((vertex['data'][a], vertex['data'][b]))
                break
        arrays = validate_mesh_arrays(raw.get('vertices'), raw.get('faces'), raw.get('vertex_normals'), uv)
        if (len(arrays['vertices']) > MAX_VERTICES or len(arrays['faces']) > MAX_FACES or
                len(arrays['faces']) != elements.get('face', {}).get('length')):
            raise SurfaceDomainError('Surface mesh exceeds the bounded triangle profile')
        arrays['reference'] = ref
        self.meshes[path] = arrays
        return arrays

    def stable(self):
        for path, (sha, _) in self.payloads.items():
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise SurfaceDomainError('Surface dependency changed during preparation')


def _same_topology(a, b):
    if len(a['vertices']) != len(b['vertices']) or not np.array_equal(a['faces'], b['faces']):
        raise SurfaceDomainError('Current mesh topology has no retained surface-domain correspondence')


def _chart_components(faces):
    """Exact indexed-edge components preserve the authored UV seam topology."""
    parents = list(range(len(faces)))
    def find(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    edges = {}
    for i, face in enumerate(faces.tolist()):
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            edge = (min(a, b), max(a, b))
            if edge in edges:
                left, right = find(i), find(edges[edge])
                parents[max(left, right)] = min(left, right)
            else:
                edges[edge] = i
    labels = {}
    return [labels.setdefault(find(i), len(labels)) for i in range(len(faces))]


def _domain_triangles(mesh, uv):
    t = uv[mesh['faces']].astype(float)
    d = np.stack((t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=2)
    det = d[:, 0, 0] * d[:, 1, 1] - d[:, 0, 1] * d[:, 1, 0]
    if np.any(det == 0) or not np.isfinite(det).all():
        raise SurfaceDomainError('Metric domain contains degenerate triangle coordinates')
    return d, det


def _initial_document(mesh, owner, uv_units, scale):
    if mesh['uv'] is None:
        raise SurfaceDomainError('Binding requires existing authored UV coordinates and declared units')
    uv = _uv(mesh['uv'].astype(float) * scale, len(mesh['vertices']))
    _domain_triangles(mesh, uv)
    identity = {'schema': SCHEMA, 'owner': owner, 'source_mesh_sha256': mesh['reference']['sha256'],
                'source_uv_units': uv_units, 'metre_scale': scale}
    domain_id = 'surface-' + hashlib.sha256(_json_bytes(identity)).hexdigest()
    charts = _chart_components(mesh['faces'])
    return {'schema': SCHEMA, 'domain_id': domain_id, 'owner': owner,
            'source_uv_units': uv_units, 'metre_scale': scale, 'uv_m': uv.tolist(),
            'face_chart_ids': charts,
            'chart_ids': [domain_id + ':chart:' + str(i) for i in range(max(charts) + 1)],
            'generation': 0, 'mesh': mesh['reference'], 'root': None, 'parent': None, 'mapping': None}


def prepare_surface_domain_binding(root, mesh_ref, *, entity_id, part_id=None, uv_units, metre_scale):
    """Validate an initial metric binding, returning a document without writes."""
    owner, scale = _owner(entity_id, part_id), _units(uv_units, metre_scale)
    reader = _Reader(root)
    document = _initial_document(reader.mesh(mesh_ref), owner, uv_units, scale)
    reader.stable()
    return document


def _rounded_fraction(value):
    """Nearest Float32, ties to even, from an exact rational interpolation."""
    with np.errstate(over='ignore', invalid='ignore', under='ignore'):
        middle = np.float32(float(value))
        choices = [middle, np.nextafter(middle, np.float32(-np.inf)),
                   np.nextafter(middle, np.float32(np.inf))]
    finite = [x for x in choices if np.isfinite(x)]
    if not finite:
        raise SurfaceDomainError('Interpolated metric coordinate exceeds Float32')
    return min(finite, key=lambda x: (abs(Fraction.from_float(float(x)) - value),
                                     int(np.asarray(x).view(np.uint32)) & 1))


def _mapped_document(reader, parent, parent_ref, input_ref, output_ref,
                     vertex_sources, barycentric_sources, face_sources):
    original, output = reader.mesh(input_ref), reader.mesh(output_ref)
    _same_topology(reader.mesh(parent['mesh']), original)
    sources = _indices(vertex_sources, len(original['vertices']), len(output['vertices']), 'vertex_sources', minimum=-1)
    faces = _indices(face_sources, len(original['faces']), len(output['faces']), 'face_sources')
    barycentric_sources = {} if barycentric_sources is None else barycentric_sources
    if not isinstance(barycentric_sources, dict):
        raise SurfaceDomainError('barycentric_sources must be an output-index dictionary')
    missing = np.flatnonzero(sources < 0).tolist()
    if len(missing) > MAX_BARYCENTRIC_VERTICES or set(barycentric_sources) != {str(i) for i in missing}:
        raise SurfaceDomainError('Each new vertex requires exactly one bounded barycentric source')
    parent_uv = _uv(parent['uv_m'], len(original['vertices']))
    uv = np.empty((len(sources), 2), dtype='<f4')
    copied = sources >= 0
    uv[copied] = parent_uv[sources[copied]]
    if not np.array_equal(output['vertices'][copied], original['vertices'][sources[copied]]):
        raise SurfaceDomainError('Vertex correspondence does not reproduce exact retained positions')
    bary = {}
    weights = {}
    for index in missing:
        value = barycentric_sources[str(index)]
        if not isinstance(value, dict) or set(value) != {'vertices', 'weight_numerators', 'weight_denominator'}:
            raise SurfaceDomainError('Barycentric mapping requires vertices and exact rational weights')
        vertices = _indices(value['vertices'], len(original['vertices']), 3, 'barycentric vertices')
        if len(set(vertices.tolist())) != 3:
            raise SurfaceDomainError('Barycentric vertices must be three distinct source corners')
        denominator = _integer(value['weight_denominator'], 'weight_denominator', minimum=1, maximum=9007199254740991)
        numerators = _indices(value['weight_numerators'], denominator + 1, 3, 'weight_numerators').tolist()
        if sum(numerators) != denominator:
            raise SurfaceDomainError('Barycentric weights must be nonnegative and sum exactly to one')
        row_weights = [Fraction(x, denominator) for x in numerators]
        for axis in range(2):
            value_uv = sum((Fraction.from_float(float(parent_uv[v, axis])) * w
                            for v, w in zip(vertices, row_weights)), Fraction(0))
            uv[index, axis] = _rounded_fraction(value_uv)
        # The supported producer stores Float32 interpolated source positions.
        expected = (original['vertices'][vertices].astype(float) * np.asarray(numerators)[:, None]).sum(axis=0) / denominator
        if not np.array_equal(output['vertices'][index], expected.astype('<f4')):
            raise SurfaceDomainError('Barycentric correspondence does not reproduce the output position')
        bary[str(index)] = {'vertices': vertices.tolist(), 'weight_numerators': numerators,
                            'weight_denominator': denominator}
        weights[index] = dict(zip(vertices.tolist(), row_weights))
    # Prove the admitted face partitions in the parent's exact barycentric plane:
    # either a copied triangle or its three-face fan around one interior point.
    groups = [[] for _ in original['faces']]
    unit = [(Fraction(1), Fraction(0), Fraction(0)),
            (Fraction(0), Fraction(1), Fraction(0)),
            (Fraction(0), Fraction(0), Fraction(1))]
    for face_index, input_face_index in enumerate(faces.tolist()):
        source_face = original['faces'][input_face_index].tolist()
        corners = []
        for index in output['faces'][face_index].tolist():
            row = {int(sources[index]): Fraction(1)} if sources[index] >= 0 else weights[index]
            if set(row) - set(source_face):
                raise SurfaceDomainError('Face correspondence crosses a source chart triangle')
            corners.append(tuple(row.get(v, Fraction(0)) for v in source_face))
        a, b, c = corners
        area = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
        if area <= 0:
            raise SurfaceDomainError('Face correspondence reverses or collapses a source triangle')
        groups[input_face_index].append((corners, area))
    for group in groups:
        if len(group) == 1:
            if set(group[0][0]) != set(unit):
                raise SurfaceDomainError('Copied source face does not retain its complete domain')
        elif len(group) == 3:
            centres, edges = set(), set()
            for corners, _ in group:
                original_corners = [unit.index(x) for x in corners if x in unit]
                interior = [x for x in corners if x not in unit]
                if len(original_corners) != 2 or len(interior) != 1 or any(x <= 0 for x in interior[0]):
                    raise SurfaceDomainError('Surface refinement requires a complete interior triangle fan')
                centres.add(interior[0]); edges.add(tuple(sorted(original_corners)))
            if len(centres) != 1 or edges != {(0, 1), (1, 2), (0, 2)}:
                raise SurfaceDomainError('Surface refinement fan leaves overlap or missing source area')
        else:
            raise SurfaceDomainError('Only exact seam copies and complete interior triangle fans are supported')
        if sum((area for _, area in group), Fraction(0)) != 1:
            raise SurfaceDomainError('Surface correspondence does not cover its original domain exactly')
    _domain_triangles(output, uv)
    generation = _integer(parent['generation'], 'generation', maximum=MAX_GENERATIONS - 2) + 1
    return {'schema': SCHEMA, 'domain_id': parent['domain_id'], 'owner': copy.deepcopy(parent['owner']),
            'source_uv_units': parent['source_uv_units'], 'metre_scale': list(parent['metre_scale']),
            'uv_m': uv.tolist(), 'face_chart_ids': [parent['face_chart_ids'][i] for i in faces],
            'chart_ids': list(parent['chart_ids']), 'generation': generation, 'mesh': output['reference'],
            'root': reader.pinned(parent['root'], domain=True) if parent['root'] else parent_ref,
            'parent': parent_ref, 'mapping': {'input_mesh': original['reference'],
                'vertex_sources': sources.tolist(), 'barycentric_sources': bary, 'face_sources': faces.tolist()}}


def _subset_document(reader, parent, parent_ref, input_ref, output_ref,
                     face_sources, removed_faces):
    """Reconstruct an explicitly declared removal without repacking vertices."""
    original, output = reader.mesh(input_ref), reader.mesh(output_ref)
    _same_topology(reader.mesh(parent['mesh']), original)
    original_count, output_count = len(original['faces']), len(output['faces'])
    if not 0 < output_count < original_count:
        raise SurfaceDomainError('Face subset requires at least one retained and one removed face')
    if not np.array_equal(output['vertices'], original['vertices']):
        raise SurfaceDomainError('Face subset must retain every original vertex and its exact position')
    faces = _indices(face_sources, original_count, output_count, 'face_sources')
    removed = _indices(removed_faces, original_count, original_count - output_count, 'removed_faces')
    partition = np.r_[faces, removed]
    if not np.array_equal(np.sort(partition), np.arange(original_count)):
        raise SurfaceDomainError('Retained and removed faces must partition every original face exactly once')
    if not np.array_equal(output['faces'], original['faces'][faces]):
        raise SurfaceDomainError('Face subset does not reproduce the declared original triangles in order')
    uv = _uv(parent['uv_m'], len(original['vertices']))
    _domain_triangles(output, uv)
    generation = _integer(parent['generation'], 'generation', maximum=MAX_GENERATIONS - 2) + 1
    return {'schema': SCHEMA, 'domain_id': parent['domain_id'], 'owner': copy.deepcopy(parent['owner']),
            'source_uv_units': parent['source_uv_units'], 'metre_scale': list(parent['metre_scale']),
            'uv_m': copy.deepcopy(parent['uv_m']),
            'face_chart_ids': [parent['face_chart_ids'][i] for i in faces],
            'chart_ids': list(parent['chart_ids']), 'generation': generation, 'mesh': output['reference'],
            'root': reader.pinned(parent['root'], domain=True) if parent['root'] else parent_ref,
            'parent': parent_ref, 'mapping': {'operation': 'face_subset',
                'input_mesh': original['reference'], 'face_sources': faces.tolist(),
                'removed_faces': removed.tolist()}}


def preflight_cloth_grid_surface_domain(parent, original, output, *, old_grid, new_grid, chart_layout):
    """Reconstruct a bounded cloth's metric charts before any producer write.

    A cloth chart is a retained rectangular parameter field. The producer
    interpolates its main grids bilinearly and its four thin edge strips
    linearly, using exact rational weights and Float32 ties-to-even rounding.
    This is deliberately separate from generic triangle-fan refinement.
    """
    from .room_authoring import _cloth_grid_stencils, _interpolate_cloth_grid
    try:
        stencils = _cloth_grid_stencils(old_grid, new_grid, chart_layout)
    except (TypeError, ValueError) as exc:
        raise SurfaceDomainError(str(exc)) from exc
    parent_uv = _uv(parent['uv_m'], len(original['vertices']))
    source_labels = _chart_components(original['faces'])
    output_labels = _chart_components(output['faces'])
    if (len(parent['chart_ids']) != 6 or parent['face_chart_ids'] != source_labels or
            max(source_labels, default=-1) != 5 or max(output_labels, default=-1) != 5):
        raise SurfaceDomainError('Cloth grid correspondence requires its six complete retained charts')
    uv = _interpolate_cloth_grid(parent_uv, stencils, exact=True)
    if len(uv) != len(output['vertices']):
        raise SurfaceDomainError('Cloth grid coordinates do not match the output mesh')
    _domain_triangles(output, uv)
    if not np.array_equal(uv[stencils[3]], parent_uv):
        raise SurfaceDomainError('Cloth grid correspondence lost an authored metric sample')
    return uv, output_labels, stencils[3]


def _cloth_grid_document(reader, parent, parent_ref, input_ref, output_ref, *,
                         input_baseline, cloth, from_grid, to_grid, chart_layout):
    from .room_authoring import _refined_cloth_arrays
    parameters = {'width_m', 'height_m', 'thickness_m', 'fold_depth_m', 'fold_count'}
    if not isinstance(cloth, dict) or set(cloth) != parameters:
        raise SurfaceDomainError('Cloth grid witness requires its exact five generating parameters')
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or
           not math.isfinite(value) or value <= 0 for value in cloth.values()):
        raise SurfaceDomainError('Cloth grid generating parameters must be positive finite numbers')
    for grid in (from_grid, to_grid):
        if not isinstance(grid, (list, tuple)) or len(grid) != 2:
            raise SurfaceDomainError('Cloth grid witness requires two integer dimensions')
        for size in grid:
            _integer(size, 'cloth grid dimension', minimum=1, maximum=64)
    original, output = reader.mesh(input_ref), reader.mesh(output_ref)
    _same_topology(reader.mesh(parent['mesh']), original)
    baseline_ref = reader.pinned(input_baseline, domain=True)
    try:
        with np.load(io.BytesIO(reader.payloads[reader.root / baseline_ref['path']][1]), allow_pickle=False) as retained:
            if set(retained.files) != {'vertices', 'faces', 'uv'}:
                raise SurfaceDomainError('Cloth input baseline has an unsupported channel closure')
            baseline = {key: retained[key].copy() for key in retained.files}
        expected, _, _ = _refined_cloth_arrays(original, baseline, cloth, tuple(from_grid),
                                             tuple(to_grid), chart_layout)
    except (TypeError, ValueError, OSError, KeyError) as exc:
        if isinstance(exc, SurfaceDomainError):
            raise
        raise SurfaceDomainError('Cloth producer correspondence failed: ' + str(exc)) from exc
    for key in ('vertices', 'faces', 'uv'):
        if not np.array_equal(output[key], expected[key]):
            raise SurfaceDomainError('Cloth producer correspondence does not reconstruct output ' + key)
    uv, labels, coarse_to_fine = preflight_cloth_grid_surface_domain(parent, original, output,
        old_grid=from_grid, new_grid=to_grid, chart_layout=chart_layout)
    generation = _integer(parent['generation'], 'generation', maximum=MAX_GENERATIONS - 2) + 1
    return {'schema': SCHEMA, 'domain_id': parent['domain_id'], 'owner': copy.deepcopy(parent['owner']),
            'source_uv_units': parent['source_uv_units'], 'metre_scale': list(parent['metre_scale']),
            'uv_m': uv.tolist(), 'face_chart_ids': labels, 'chart_ids': list(parent['chart_ids']),
            'generation': generation, 'mesh': output['reference'],
            'root': reader.pinned(parent['root'], domain=True) if parent['root'] else parent_ref,
            'parent': parent_ref, 'mapping': {'operation': 'room_cloth_grid_v1',
                'input_mesh': original['reference'], 'input_baseline': baseline_ref,
                'cloth': {key: float(cloth[key]) for key in sorted(parameters)},
                'from_grid': list(from_grid), 'to_grid': list(to_grid), 'chart_layout': chart_layout,
                'coarse_to_fine': coarse_to_fine.tolist()}}


def _cloth_normal_document(reader, parent, parent_ref, input_ref, output_ref, *,
                           input_baseline, cloth, from_grid, to_grid, normal_policy):
    """Reconstruct a stored curved surface and its view-independent normals."""
    from .cloth_normals import PARAMETERS, POLICY, preflight_domain, refine_arrays
    if (normal_policy != POLICY or not isinstance(cloth, dict) or set(cloth) != set(PARAMETERS) or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                not math.isfinite(v) or v <= 0 for v in cloth.values())):
        raise SurfaceDomainError('Cloth normal witness requires its exact policy and generating parameters')
    original, output = reader.mesh(input_ref), reader.mesh(output_ref)
    _same_topology(reader.mesh(parent['mesh']), original)
    baseline_ref = reader.pinned(input_baseline, domain=True)
    try:
        with np.load(io.BytesIO(reader.payloads[reader.root / baseline_ref['path']][1]), allow_pickle=False) as archive:
            if set(archive.files) != {'vertices', 'faces', 'uv'}:
                raise SurfaceDomainError('Cloth normal baseline has an unsupported channel closure')
            baseline = {key: archive[key].copy() for key in archive.files}
        expected, _, _ = refine_arrays(original, baseline, cloth, from_grid, to_grid)
        for key in ('vertices', 'faces', 'normals', 'uv'):
            if not np.array_equal(output[key], expected[key]):
                raise SurfaceDomainError('Cloth normal correspondence does not reconstruct output ' + key)
        uv, labels, retained = preflight_domain(parent, original, output, from_grid, to_grid)
    except (ValueError, TypeError, OSError, KeyError) as exc:
        if isinstance(exc, SurfaceDomainError):
            raise
        raise SurfaceDomainError('Cloth normal correspondence failed: ' + str(exc)) from exc
    generation = _integer(parent['generation'], 'generation', maximum=MAX_GENERATIONS - 2) + 1
    return {'schema': SCHEMA, 'domain_id': parent['domain_id'], 'owner': copy.deepcopy(parent['owner']),
            'source_uv_units': parent['source_uv_units'], 'metre_scale': list(parent['metre_scale']),
            'uv_m': uv.tolist(), 'face_chart_ids': labels, 'chart_ids': list(parent['chart_ids']),
            'generation': generation, 'mesh': output['reference'],
            'root': reader.pinned(parent['root'], domain=True) if parent['root'] else parent_ref,
            'parent': parent_ref, 'mapping': {'operation': 'room_cloth_normal_grid_v1',
                'input_mesh': original['reference'], 'input_baseline': baseline_ref,
                'cloth': {key: float(cloth[key]) for key in sorted(PARAMETERS)},
                'from_grid': list(from_grid), 'to_grid': list(to_grid), 'normal_policy': normal_policy,
                'coarse_to_fine': retained.tolist()}}


def _validate(reader, reference=None, *, document=None, owner=None, mesh_ref=None):
    chain, seen = [], set()
    ref = None
    if document is None:
        ref, document = reader.document(reference)
    while True:
        if not isinstance(document, dict) or set(document) != _DOC_KEYS or document.get('schema') != SCHEMA:
            raise SurfaceDomainError('Unsupported or incomplete surface-domain document')
        if len(chain) >= MAX_GENERATIONS:
            raise SurfaceDomainError('Surface-domain ancestry exceeds its bounded depth')
        if ref:
            if ref['path'] in seen:
                raise SurfaceDomainError('Cyclic surface-domain ancestry')
            seen.add(ref['path'])
        chain.append((ref, document))
        if document['parent'] is None:
            break
        ref, document = reader.document(document['parent'])
    previous = previous_ref = None
    for ref, doc in reversed(chain):
        doc_owner = _owner(doc['owner'].get('entity_id'), doc['owner'].get('part_id')) if isinstance(doc['owner'], dict) else None
        if doc_owner is None or doc['owner'] != doc_owner or (owner is not None and doc_owner != owner):
            raise SurfaceDomainError('Surface domain does not match its entity and part owner')
        scale = _units(doc['source_uv_units'], doc['metre_scale'])
        mesh = reader.mesh(doc['mesh'])
        if previous is None:
            expected = _initial_document(mesh, doc_owner, doc['source_uv_units'], scale)
        else:
            mapping = doc['mapping']
            if not isinstance(mapping, dict):
                raise SurfaceDomainError('Derived domain has incomplete correspondence data')
            if set(mapping) == {'input_mesh', 'vertex_sources', 'barycentric_sources', 'face_sources'}:
                expected = _mapped_document(reader, previous, previous_ref, mapping['input_mesh'], doc['mesh'],
                    mapping['vertex_sources'], mapping['barycentric_sources'], mapping['face_sources'])
            elif (set(mapping) == {'operation', 'input_mesh', 'face_sources', 'removed_faces'}
                  and mapping['operation'] == 'face_subset'):
                expected = _subset_document(reader, previous, previous_ref, mapping['input_mesh'], doc['mesh'],
                    mapping['face_sources'], mapping['removed_faces'])
            elif (set(mapping) == {'operation', 'input_mesh', 'input_baseline', 'cloth', 'from_grid',
                                  'to_grid', 'chart_layout', 'coarse_to_fine'}
                  and mapping['operation'] == 'room_cloth_grid_v1'):
                expected = _cloth_grid_document(reader, previous, previous_ref, mapping['input_mesh'], doc['mesh'],
                    input_baseline=mapping['input_baseline'], cloth=mapping['cloth'],
                    from_grid=mapping['from_grid'], to_grid=mapping['to_grid'], chart_layout=mapping['chart_layout'])
            elif (set(mapping) == {'operation', 'input_mesh', 'input_baseline', 'cloth', 'from_grid',
                                  'to_grid', 'normal_policy', 'coarse_to_fine'}
                  and mapping['operation'] == 'room_cloth_normal_grid_v1'):
                expected = _cloth_normal_document(reader, previous, previous_ref, mapping['input_mesh'], doc['mesh'],
                    input_baseline=mapping['input_baseline'], cloth=mapping['cloth'],
                    from_grid=mapping['from_grid'], to_grid=mapping['to_grid'], normal_policy=mapping['normal_policy'])
            else:
                raise SurfaceDomainError('Derived domain has incomplete or unsupported correspondence data')
        for key in _DOC_KEYS - {'mesh', 'root', 'parent', 'mapping'}:
            if not _same_witness_value(doc[key], expected[key]):
                raise SurfaceDomainError('Surface-domain witness does not reconstruct ' + key)
        for key in ('mesh', 'root', 'parent'):
            value = reader.pinned(doc[key], domain=True) if doc[key] is not None else None
            if not _same_witness_value(value, expected[key]):
                raise SurfaceDomainError('Surface-domain root or ancestry reference differs')
        if expected['mapping'] is None:
            if doc['mapping'] is not None:
                raise SurfaceDomainError('Initial domain cannot contain a derived mapping')
        elif doc['mapping'] is not None:
            actual = copy.deepcopy(doc['mapping'])
            actual['input_mesh'] = reader.pinned(actual['input_mesh'], domain=True)
            if actual.get('operation') in {'room_cloth_grid_v1', 'room_cloth_normal_grid_v1'}:
                actual['input_baseline'] = reader.pinned(actual['input_baseline'], domain=True)
            if not _same_witness_value(actual, expected['mapping']):
                raise SurfaceDomainError('Surface-domain mapping differs from its retained reconstruction')
        else:
            raise SurfaceDomainError('Derived domain has no retained mapping')
        previous, previous_ref = expected, ref
    if mesh_ref is not None:
        _same_topology(reader.mesh(previous['mesh']), reader.mesh(mesh_ref))
    return previous


def _persist_bytes(root, prefix, suffix, payload):
    root = Path(root).resolve()
    sha = hashlib.sha256(payload).hexdigest()
    directory = root / 'geometry' / 'surface_domains'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (prefix + sha + suffix)
    if path.exists():
        if path.read_bytes() != payload:
            raise SurfaceDomainError('Immutable surface destination contains different bytes')
        return {'path': path.relative_to(root).as_posix(), 'sha256': sha, 'immutable': True}
    fd, temporary = tempfile.mkstemp(prefix='.surface-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_bytes() != payload:
                raise SurfaceDomainError('Immutable surface destination contains different bytes')
    finally:
        os.unlink(temporary)
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha, 'immutable': True}


def persist_surface_domain(root, document):
    """Revalidate a prepared document and atomically retain its exact bytes."""
    reader = _Reader(root)
    validated = _validate(reader, document=document)
    reader.stable()
    return _persist_bytes(root, 'domain-', '.json', _json_bytes(validated))


def bind_surface_domain(root, mesh_ref, *, entity_id, part_id=None, uv_units, metre_scale):
    document = prepare_surface_domain_binding(root, mesh_ref, entity_id=entity_id, part_id=part_id,
                                              uv_units=uv_units, metre_scale=metre_scale)
    return persist_surface_domain(root, document)


def read_surface_domain(root, domain_ref, *, entity_id, part_id=None, mesh_ref=None):
    """Reconstruct all domain generations, then check the current indexed mesh.

    Position, normal and presentation-UV edits are admitted with unchanged vertex
    indexing and triangle indices. A topology change requires an explicit remap.
    """
    reader = _Reader(root)
    document = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=mesh_ref)
    reader.stable()
    return copy.deepcopy(document)


def remap_surface_domain(root, domain_ref, input_mesh_ref, output_mesh_ref, *, entity_id,
                         part_id=None, vertex_sources=None, barycentric_sources=None, face_sources=None):
    """Retain exact seam copies or rational interior-fan refinement coordinates.

    vertex_sources has one input index per output vertex, or -1 for a new row.
    Each new row has a string-keyed barycentric_sources entry containing three
    vertices, integer weight_numerators and a positive weight_denominator.
    face_sources names one original face per output face. The original source
    faces must be covered exactly by copied triangles or complete interior fans.
    """
    reader = _Reader(root)
    parent = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=input_mesh_ref)
    reference = reader.pinned(domain_ref, domain=True)
    document = _mapped_document(reader, parent, reference, input_mesh_ref, output_mesh_ref,
                                vertex_sources, barycentric_sources, face_sources)
    reader.stable()
    return _persist_bytes(root, 'domain-', '.json', _json_bytes(document))


def remap_surface_domain_cloth_grid(root, domain_ref, input_mesh_ref, output_mesh_ref, *,
                                    entity_id, part_id=None, input_baseline, cloth,
                                    from_grid, to_grid, chart_layout):
    """Retain the existing room producer's complete six-chart refinement.

    The sealed input baseline and generating parameters reconstruct the exact
    geometry and presentation UV, including all authored coarse displacement
    and UV samples. The metric field is derived independently from the parent
    domain; existing paint therefore keeps its stable domain identity.
    """
    reader = _Reader(root)
    parent = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=input_mesh_ref)
    reference = reader.pinned(domain_ref, domain=True)
    parameters = {key: cloth[key] for key in ('width_m', 'height_m', 'thickness_m', 'fold_depth_m', 'fold_count')}
    document = _cloth_grid_document(reader, parent, reference, input_mesh_ref, output_mesh_ref,
        input_baseline=input_baseline, cloth=parameters, from_grid=from_grid, to_grid=to_grid,
        chart_layout=chart_layout)
    reader.stable()
    return _persist_bytes(root, 'domain-', '.json', _json_bytes(document))


def remap_surface_domain_cloth_normals(root, domain_ref, input_mesh_ref, output_mesh_ref, *,
                                       entity_id, part_id=None, input_baseline, cloth,
                                       from_grid, to_grid, normal_policy):
    reader = _Reader(root)
    parent = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=input_mesh_ref)
    parent_ref = reader.pinned(domain_ref, domain=True)
    document = _cloth_normal_document(reader, parent, parent_ref, input_mesh_ref, output_mesh_ref,
        input_baseline=input_baseline, cloth=cloth, from_grid=from_grid, to_grid=to_grid,
        normal_policy=normal_policy)
    reader.stable()
    return _persist_bytes(root, 'domain-', '.json', _json_bytes(document))


def subset_surface_domain(root, domain_ref, input_mesh_ref, output_mesh_ref, *, entity_id,
                          part_id=None, face_sources, removed_faces):
    """Retain metric coordinates through an exact declared source-face subset.

    Every original vertex and its position remains in the output, including
    vertices that become unreferenced. face_sources gives the original face for
    each output triangle in its exact order. Together with removed_faces it must
    partition all input faces without duplicates or omissions. The complete
    coordinate array, stable domain identity and chart identities are retained;
    normals and presentation UV remain independent authored mesh channels.
    """
    reader = _Reader(root)
    parent = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=input_mesh_ref)
    reference = reader.pinned(domain_ref, domain=True)
    document = _subset_document(reader, parent, reference, input_mesh_ref, output_mesh_ref,
                               face_sources, removed_faces)
    reader.stable()
    return _persist_bytes(root, 'domain-', '.json', _json_bytes(document))


def _measure(document, mesh):
    uv = _uv(document['uv_m'], len(mesh['vertices']))
    d, determinant = _domain_triangles(mesh, uv)
    tri = mesh['vertices'][mesh['faces']].astype(float)
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    lengths = np.linalg.norm(e1, axis=1)
    cross_lengths = np.linalg.norm(np.cross(e1, e2), axis=1)
    basis = np.zeros((len(tri), 2, 2))
    basis[:, 0, 0] = lengths
    basis[:, 0, 1] = np.einsum('ij,ij->i', e1, e2) / lengths
    basis[:, 1, 1] = cross_lengths / lengths
    singular = np.linalg.svd(d @ np.linalg.inv(basis), compute_uv=False)
    area = float(cross_lengths.sum() / 2)
    domain_area = float(np.abs(determinant).sum() / 2)
    return {'schema': 'imaginery.surface-domain-measurement.v051', 'status': 'measured',
            'domain_id': document['domain_id'], 'coordinate_space': 'entity_local_m',
            'mesh_sha256': mesh['reference']['sha256'], 'vertices': len(mesh['vertices']),
            'triangles': len(mesh['faces']), 'charts': len(document['chart_ids']),
            'surface_area_m2': area, 'domain_area_m2': domain_area,
            'triangles_per_surface_m2': len(mesh['faces']) / area,
            'stored_vertices_per_surface_m2': len(mesh['vertices']) / area,
            'unique_positions_per_surface_m2': len(np.unique(mesh['vertices'], axis=0)) / area,
            'domain_area_per_surface_area': domain_area / area,
            'domain_metres_per_surface_metre_min': float(singular[:, 1].min()),
            'domain_metres_per_surface_metre_max': float(singular[:, 0].max()),
            'max_anisotropy': None if np.any(singular[:, 1] == 0) else float((singular[:, 0] / singular[:, 1]).max()),
            'mirrored_triangles': int(np.count_nonzero(determinant < 0)),
            'degenerate_domain_triangles': 0, 'texture_texel_density': None,
            'scope': 'Actual local metric area, stored geometry density and chart Jacobians; world transforms, texture sampling density and visual quality are separate consumer measurements.'}


def measure_surface_domain(root, domain_ref, mesh_ref, *, entity_id, part_id=None):
    reader = _Reader(root)
    document = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=mesh_ref)
    result = _measure(document, reader.mesh(mesh_ref))
    reader.stable()
    return result


def material_consumer_mesh(root, domain_ref, mesh_ref, *, entity_id, part_id=None):
    """Return an immutable native PLY with metric material UV and exact geometry."""
    reader = _Reader(root)
    document = _validate(reader, domain_ref, owner=_owner(entity_id, part_id), mesh_ref=mesh_ref)
    mesh = reader.mesh(mesh_ref)
    uv = _uv(document['uv_m'], len(mesh['vertices']))
    columns = [mesh['vertices']]
    properties = ['x', 'y', 'z']
    if mesh['normals'] is not None:
        columns.append(mesh['normals']); properties.extend(['nx', 'ny', 'nz'])
    columns.append(uv); properties.extend(['u', 'v'])
    rows = np.concatenate(columns, axis=1).astype('<f4')
    triangles = np.empty(len(mesh['faces']), dtype=[('count', 'u1'), ('indices', '<i4', (3,))])
    triangles['count'] = 3; triangles['indices'] = mesh['faces']
    header = ('ply\nformat binary_little_endian 1.0\ncomment Imaginery metric surface material consumer\n'
              + 'element vertex ' + str(len(rows)) + '\n'
              + ''.join('property float ' + name + '\n' for name in properties)
              + 'element face ' + str(len(triangles)) + '\nproperty list uchar int vertex_indices\nend_header\n')
    payload = header.encode() + rows.tobytes() + triangles.tobytes()
    measurement = _measure(document, mesh)
    reader.stable()
    reference = _persist_bytes(root, 'material-', '.ply', payload)
    # Decode the actual returned PLY instead of assuming that serialization kept
    # the promised channels. This is also the path used by snapshot consumers.
    decoded = _Reader(root).mesh(reference)
    preserved = {name + '_exact': (np.array_equal(decoded[name], mesh[name])
                 if mesh[name] is not None else decoded[name] is None)
                 for name in ('vertices', 'faces', 'normals')}
    preserved['metric_uv_exact'] = np.array_equal(decoded['uv'], uv)
    if not all(preserved.values()):
        raise SurfaceDomainError('Material consumer serialization changed retained geometry or domain UV')
    reader.stable()
    return {**reference, 'domain_id': document['domain_id'], 'source_mesh': mesh['reference'],
            'surface_domain': reader.pinned(domain_ref, domain=True), 'uv_units': 'metres',
            'geometry_preservation': preserved, 'measurement': measurement}

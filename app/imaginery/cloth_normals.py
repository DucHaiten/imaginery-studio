"""Retained curved-cloth refinement through the ordinary owned edit path.

This producer samples the original fold surface, transports the displacement
authored on the current grid, and preserves every existing position and material
sample. Its view-independent normals are stored in the resulting source PLY.
It does not change a camera, material, light, renderer, or ray-dependent normal.
"""
from __future__ import annotations

import copy
import hashlib
import re
from pathlib import Path

import numpy as np

from .authoring_geometry import AuthoringMeshError, _owner_check, _persist, _read, _target
from .meshes import active_geometry_parts, validate_mesh_arrays


SCHEMA = 'imaginery.cloth-normal-refinement.v1'
POLICY = 'angle_weighted_actual_mesh_v1'
GRIDS = ((48, 64), (192, 64), (384, 64))
TRANSITIONS = {((48, 64), (192, 64)), ((48, 64), (384, 64)), ((192, 64), (384, 64))}
PARAMETERS = ('width_m', 'height_m', 'thickness_m', 'fold_depth_m', 'fold_count')


def _grid(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2 or
            any(type(v) is not int for v in value) or tuple(value) not in GRIDS):
        raise AuthoringMeshError('Cloth normal refinement requires a supported integer grid')
    return tuple(value)


def validate_requests(requests):
    if not isinstance(requests, list) or not requests or len(requests) > 16:
        raise AuthoringMeshError('cloth_refinements requires one to sixteen explicit requests')
    keys = {'entity_id', 'part_id', 'expected_mesh_sha256', 'expected_domain_sha256', 'to_grid'}
    seen = set()
    for request in requests:
        if (not isinstance(request, dict) or set(request) - keys or
                not keys - {'part_id'} <= set(request) or
                not isinstance(request['entity_id'], str) or not request['entity_id'] or
                ('part_id' in request and (not isinstance(request['part_id'], str) or not request['part_id']))):
            raise AuthoringMeshError('Cloth refinement needs an owner, pinned mesh/domain and destination grid')
        for field in ('expected_mesh_sha256', 'expected_domain_sha256'):
            if not isinstance(request[field], str) or not re.fullmatch('[0-9a-f]{64}', request[field]):
                raise AuthoringMeshError('Cloth refinement requires exact SHA256 mesh and domain identities')
        if _grid(request['to_grid']) == GRIDS[0]:
            raise AuthoringMeshError('Cloth normal refinement cannot reduce the original detail grid')
        owner = (request['entity_id'], request.get('part_id'))
        if owner in seen:
            raise AuthoringMeshError('One cloth part cannot be refined twice in a transaction')
        seen.add(owner)


def grid_stencils(old_grid, new_grid):
    """Exact integer tensor weights and seam aliases for admitted grid pairs."""
    old_grid, new_grid = _grid(old_grid), _grid(new_grid)
    if (old_grid, new_grid) not in TRANSITIONS:
        raise AuthoringMeshError('Unsupported cloth normal refinement transition')
    from .room_authoring import _cloth_half_count, _CLOTH_CHART_LAYOUT
    nu, nv = old_grid
    du, dv = new_grid
    ru, rv = du // nu, dv // nv
    denominator = ru * rv
    old_half = _cloth_half_count(old_grid, _CLOTH_CHART_LAYOUT)
    new_half = _cloth_half_count(new_grid, _CLOTH_CHART_LAYOUT)
    indices, numerators, retained = [], [], []
    for side in range(2):
        for j in range(dv + 1):
            v = min(j // rv, nv - 1)
            vf = j - v * rv
            for i in range(du + 1):
                u = min(i // ru, nu - 1)
                uf = i - u * ru
                a = side * old_half + v * (nu + 1) + u
                indices.append([a, a + 1, a + nu + 1, a + nu + 2])
                numerators.append([(ru - uf) * (rv - vf), uf * (rv - vf), (ru - uf) * vf, uf * vf])
        retained.extend(side * new_half + j * rv * (du + 1) + i * ru
                        for j in range(nv + 1) for i in range(nu + 1))
        old_offset = (nu + 1) * (nv + 1)
        new_offset = (du + 1) * (dv + 1)
        for edge in range(4):
            old_segments, new_segments = (nu, du) if edge % 2 == 0 else (nv, dv)
            ratio = new_segments // old_segments
            for i in range(new_segments + 1):
                u = min(i // ratio, old_segments - 1)
                uf = i - u * ratio
                a = side * old_half + old_offset + u
                indices.append([a, a + 1, a, a])
                numerators.append([(ratio - uf) * denominator // ratio,
                                   uf * denominator // ratio, 0, 0])
            retained.extend(side * new_half + new_offset + i * ratio for i in range(old_segments + 1))
            old_offset += old_segments + 1
            new_offset += new_segments + 1
    return (np.asarray(indices, dtype=np.int64), np.asarray(numerators, dtype=np.int64),
            denominator, np.asarray(retained, dtype=np.int64))


def mesh_normals(vertices, faces):
    """The explicit source field, with independent UV/thickness edge aliases."""
    import trimesh
    return np.asarray(trimesh.Trimesh(vertices, faces, process=False).vertex_normals, dtype='<f4')


def refine_arrays(current, baseline, cloth, old_grid, new_grid):
    from .room_authoring import _cloth_arrays, _interpolate_cloth_grid
    stencils = grid_stencils(old_grid, new_grid)
    expected = _cloth_arrays(cloth, old_grid)
    for key, value in (('vertices', expected[0]), ('faces', expected[1]), ('uv', expected[3])):
        if not np.array_equal(baseline.get(key), value):
            raise AuthoringMeshError('Cloth normal baseline differs from its declared fold parameters')
    if (len(current['vertices']) != len(expected[0]) or
            not np.array_equal(current['faces'], expected[1]) or current['uv'] is None):
        raise AuthoringMeshError('Cloth normal source no longer has its declared grid topology')
    validate_mesh_arrays(current['vertices'], current['faces'], current['normals'],
                         current['uv'], require_closed=True)
    fresh = _cloth_arrays(cloth, new_grid)
    delta = current['vertices'].astype(float) - baseline['vertices'].astype(float)
    vertices = np.asarray(fresh[0], dtype=float) + _interpolate_cloth_grid(delta, stencils)
    vertices[stencils[3]] = current['vertices']
    uv = _interpolate_cloth_grid(current['uv'], stencils, exact=True)
    # Compute normals on exactly the Float32 geometry actually stored, not the
    # intermediate double-precision analytic surface.
    vertices = vertices.astype('<f4')
    normals = mesh_normals(vertices, fresh[1])
    arrays = validate_mesh_arrays(vertices, fresh[1], normals, uv, require_closed=True)
    return arrays, fresh, stencils


def preflight_domain(parent, original, output, old_grid, new_grid):
    from .room_authoring import _interpolate_cloth_grid
    from .surface_domain import SurfaceDomainError, _chart_components, _domain_triangles, _uv
    stencils = grid_stencils(old_grid, new_grid)
    old_labels = _chart_components(original['faces'])
    labels = _chart_components(output['faces'])
    if (len(parent['chart_ids']) != 6 or parent['face_chart_ids'] != old_labels or
            max(old_labels, default=-1) != 5 or max(labels, default=-1) != 5):
        raise SurfaceDomainError('Cloth normal refinement requires its six retained charts')
    parent_uv = _uv(parent['uv_m'], len(original['vertices']))
    uv = _interpolate_cloth_grid(parent_uv, stencils, exact=True)
    _domain_triangles(output, uv)
    if not np.array_equal(uv[stencils[3]], parent_uv):
        raise SurfaceDomainError('Cloth normal refinement lost an authored material sample')
    return uv, labels, stencils[3]


def validate_retained_policy(entity, current, root):
    """Check a continued producer without replacing later authored mesh edits."""
    from .room_authoring import _cloth_arrays, _baseline
    meta = entity['params']['room_authoring']
    receipt = meta.get('normal_refinement')
    grid = _grid(meta['grid'])
    if (grid == GRIDS[0] or not isinstance(receipt, dict) or
            receipt.get('schema') != SCHEMA or receipt.get('normal_policy') != POLICY or
            receipt.get('to_grid') != list(grid)):
        raise AuthoringMeshError('Retained cloth normal policy does not match its detail grid')
    baseline = _baseline(meta, root)
    expected = _cloth_arrays(meta['cloth'], grid)
    if any(not np.array_equal(baseline.get(key), arr) for key, arr in
           (('vertices', expected[0]), ('faces', expected[1]), ('uv', expected[3]))):
        raise AuthoringMeshError('Retained refined cloth baseline has changed')
    if (not np.array_equal(current['faces'], expected[1]) or
            len(current['vertices']) != len(expected[0]) or
            not np.array_equal(current['normals'], mesh_normals(current['vertices'], current['faces']))):
        raise AuthoringMeshError('Retained cloth topology or stored normal policy differs')
    validate_mesh_arrays(current['vertices'], current['faces'], current['normals'],
                         current['uv'], require_closed=True)
    return True


def apply_cloth_refinements(source, root, requests):
    """Prepare all owners before retaining any new geometry or domain file."""
    validate_requests(requests)
    from .authoring_surface_paint import _bindings
    from .room_authoring import _baseline, _npz_asset, _cloth_half_count, _CLOTH_CHART_LAYOUT
    from .surface_domain import read_surface_domain, remap_surface_domain_cloth_normals
    proposal = copy.deepcopy(source)
    groups = []
    for request in requests:
        entity, part = _target(proposal, request['entity_id'], request.get('part_id'))
        _owner_check(proposal, entity)
        meta = entity.get('params', {}).get('room_authoring', {})
        if (meta.get('cloth_chart_layout') != _CLOTH_CHART_LAYOUT or
                part is not entity['geometry'] or len(active_geometry_parts(entity)) != 1 or
                part.get('face_normals', False)):
            raise AuthoringMeshError('Cloth refinement requires one smooth six-chart room source')
        current = _read(part, root)
        if current['sha256'] != request['expected_mesh_sha256']:
            raise AuthoringMeshError('Cloth normal source mesh identity changed')
        domain_ref = part.get('surface_domain')
        if not domain_ref or domain_ref.get('sha256') != request['expected_domain_sha256']:
            raise AuthoringMeshError('Cloth normal source domain identity changed')
        domain = read_surface_domain(root, domain_ref, entity_id=entity['id'],
                                     part_id=part.get('id'), mesh_ref=part)
        for binding in _bindings(entity):
            if binding['part_id'] != part.get('id') or binding['domain_id'] != domain['domain_id']:
                raise AuthoringMeshError('Cloth paint belongs to a different surface domain')
        old_grid, new_grid = _grid(meta.get('grid')), _grid(request['to_grid'])
        if meta.get('normal_refinement') is not None:
            validate_retained_policy(entity, current, root)
        elif old_grid != GRIDS[0]:
            raise AuthoringMeshError('Cloth refined grid has no retained normal policy')
        baseline = _baseline(meta, root)
        if old_grid == new_grid:
            groups.append({'entity': entity, 'part': part, 'unchanged': True,
                           'current': current, 'new_grid': new_grid})
            continue
        arrays, fresh, stencils = refine_arrays(current, baseline, meta['cloth'], old_grid, new_grid)
        preflight_domain(domain, current, arrays, old_grid, new_grid)
        groups.append({'entity': entity, 'part': part, 'current': current, 'arrays': arrays,
                       'fresh': fresh, 'stencils': stencils, 'domain': domain,
                       'domain_ref': copy.deepcopy(domain_ref), 'old_grid': old_grid, 'new_grid': new_grid,
                       'baseline_ref': copy.deepcopy(meta['baseline'])})
    for group in groups:
        current = group['current']
        if hashlib.sha256((Path(root) / current['path']).read_bytes()).hexdigest() != current['sha256']:
            raise AuthoringMeshError('Cloth source changed while refinement was prepared')
    measurements = []
    for group in groups:
        entity, part = group['entity'], group['part']
        meta = entity['params']['room_authoring']
        current = group['current']
        if group.get('unchanged'):
            measurements.append({'entity_id': entity['id'], 'part_id': part.get('id'),
                'normal_policy': POLICY, 'to_grid': list(group['new_grid']),
                'unchanged': True, 'mesh_sha256': current['sha256']})
            continue
        arrays = group['arrays']
        path, sha = _persist(arrays, root)
        before_ref = {'path': current['path'], 'sha256': current['sha256'], 'immutable': True}
        after_ref = {'path': path, 'sha256': sha, 'immutable': True}
        new_domain = remap_surface_domain_cloth_normals(root, group['domain_ref'], before_ref, after_ref,
            entity_id=entity['id'], part_id=part.get('id'), input_baseline=group['baseline_ref'],
            cloth={key: meta['cloth'][key] for key in PARAMETERS}, from_grid=list(group['old_grid']),
            to_grid=list(group['new_grid']), normal_policy=POLICY)
        fresh = group['fresh']
        baseline_ref = _npz_asset(root, vertices=fresh[0], faces=fresh[1], uv=fresh[3])
        baseline_arrays = validate_mesh_arrays(fresh[0], fresh[1], uv=fresh[3])
        _, baseline_sha = _persist(baseline_arrays, root)
        retained = group['stencils'][3]
        receipt = {'schema': SCHEMA, 'entity_id': entity['id'], 'part_id': part.get('id'),
            'normal_policy': POLICY, 'from_grid': list(group['old_grid']), 'to_grid': list(group['new_grid']),
            'input_mesh': before_ref, 'output_mesh': after_ref, 'input_baseline': group['baseline_ref'],
            'output_baseline': baseline_ref, 'input_domain': group['domain_ref'], 'output_domain': new_domain,
            'coarse_to_fine': retained.tolist(), 'preserved_samples': len(retained),
            'preserved_positions_exact': bool(np.array_equal(arrays['vertices'][retained], current['vertices'])),
            'preserved_uv_exact': bool(np.array_equal(arrays['uv'][retained], current['uv'])),
            'domain_id': group['domain']['domain_id'], 'vertices': len(arrays['vertices']),
            'triangles': len(arrays['faces']), 'source_deformation_rule': 'retained_parametric_fold_plus_bilinear_authored_delta',
            'camera_dependent': False, 'visual_acceptance': 'requires_current_observations'}
        part.update(path=path, artifact_sha256=sha, vertices=len(arrays['vertices']),
                    triangles=len(arrays['faces']), bounds=arrays['report']['bounds'], surface_domain=new_domain)
        if 'sha256' in part:
            part['sha256'] = sha
        meta.update(grid=list(group['new_grid']), baseline=baseline_ref,
                    baseline_artifact_sha256=baseline_sha, normal_refinement=copy.deepcopy(receipt))
        half = _cloth_half_count(group['new_grid'], _CLOTH_CHART_LAYOUT)
        du, _ = group['new_grid']
        meta['support']['top_front_vertex_indices'] = list(range(du + 1))
        meta['support']['top_back_vertex_indices'] = list(range(half, half + du + 1))
        measurements.append(receipt)
    return {'source': proposal, 'measurements': measurements}

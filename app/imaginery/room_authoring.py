"""A staged room recipe over the ordinary editable Studio source.

The caller owns transactions, observations, dirty-chunk scheduling and checkpoints.
This module only returns source proposals and writes immutable geometry assets.
Its initial meshes are the meshes later edited and rendered, not preview proxies.
Dimensions are metres, rotations are degrees, and the floor surface is local Z=0.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
from pathlib import Path
import re
import tempfile

import numpy as np

from .authoring_geometry import _persist, _read
from .geometry import compile_entity
from .meshes import active_geometry_parts, primitive_mesh_arrays, validate_mesh_arrays
from .physics import scene_transforms
from .store import digest, validate_source


SCHEMA = 'imaginery.room-authoring.v051'
VERSION = 3
# Procedural checkpoints and production contracts share this body registry.
# Include the cloth witness/paint validators and their invoked helpers so a
# resumed producer cannot consume changed code under an earlier identity.
IMPLEMENTATION_MODULES = ('authoring_geometry', 'authoring_surface_paint',
                          'surface_domain', 'surface_paint', 'cloth_normals', 'geometry',
                          'geometry_v050', 'meshes', 'physics', 'store',
                          'workflow', 'cps', 'narrative', 'operation_reads')
_COARSE_GRID = (12, 16)
_DETAIL_GRID = (48, 64)
_CLOTH_CHART_LAYOUT = 'closed_six_chart_v1'


def _number(value, name, *, positive=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + ' must be a finite number')
    if positive and value <= 0:
        raise ValueError(name + ' must be positive')
    return float(value)


def _vector(value, name, *, positive=False):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(name + ' must contain three numbers')
    return [_number(v, name, positive=positive) for v in value]


def _section(args, name, defaults):
    supplied = args.get(name, {})
    if not isinstance(supplied, dict) or set(supplied) - set(defaults):
        raise ValueError('Unknown ' + name + ' recipe parameters')
    return {**copy.deepcopy(defaults), **copy.deepcopy(supplied)}


def _configuration(args):
    if not isinstance(args, dict):
        raise ValueError('Room recipe arguments must be an object')
    allowed = {'recipe', 'prefix', 'variant', 'room', 'door', 'table', 'chair', 'lamp', 'curtain'}
    if set(args) - allowed or args.get('recipe', 'room') != 'room':
        raise ValueError('Unknown room recipe arguments')
    prefix = args.get('prefix', 'room')
    if not isinstance(prefix, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', prefix):
        raise ValueError('Room prefix must be a stable identifier')
    variant = args.get('variant', 'room')
    if variant not in {'room', 'desk'}:
        raise ValueError('Room variant must be room or desk')
    room = _section(args, 'room', {
        'width_m': 4.8 if variant == 'room' else 3.8, 'depth_m': 4.6,
        'height_m': 2.9, 'wall_thickness_m': .18, 'floor_thickness_m': .16,
        'position_m': [0, 0, 0], 'rotation_deg': [0, 0, 0]})
    for key in ('width_m', 'depth_m', 'height_m', 'wall_thickness_m', 'floor_thickness_m'):
        room[key] = _number(room[key], 'room.' + key)
    room['position_m'] = _vector(room['position_m'], 'room.position_m')
    room['rotation_deg'] = _vector(room['rotation_deg'], 'room.rotation_deg')
    door = _section(args, 'door', {'center_x_m': -1.1 if variant == 'room' else -.85,
                                  'width_m': .95, 'height_m': 2.15, 'thickness_m': .04,
                                  'gap_m': .012, 'angle_deg': 0, 'swing_deg': 95})
    for key in door:
        door[key] = _number(door[key], 'door.' + key,
                            positive=key not in {'center_x_m', 'angle_deg'})
    if abs(door['center_x_m']) + door['width_m'] / 2 >= room['width_m'] / 2:
        raise ValueError('Door aperture must fit inside the front wall')
    if door['height_m'] >= room['height_m'] or door['gap_m'] * 2 >= min(door['width_m'], door['height_m']):
        raise ValueError('Door dimensions must leave a positive leaf and wall lintel')
    table = _section(args, 'table', {
        'size_m': [1.6, .8, .76] if variant == 'room' else [1.4, .68, .74],
        'top_thickness_m': .045, 'leg_width_m': .065,
        'position_m': [.65, .55, 0] if variant == 'room' else [.45, .8, 0],
        'rotation_deg': [0, 0, 0] if variant == 'room' else [0, 0, 15]})
    chair = _section(args, 'chair', {
        'size_m': [.48, .48, .46], 'seat_thickness_m': .045,
        'back_height_m': .47, 'leg_width_m': .045,
        'position_m': [.65, -.25, 0], 'rotation_deg': [0, 0, 0]})
    for name, section, thickness in (('table', table, 'top_thickness_m'), ('chair', chair, 'seat_thickness_m')):
        section['size_m'] = _vector(section['size_m'], name + '.size_m', positive=True)
        section['position_m'] = _vector(section['position_m'], name + '.position_m')
        section['rotation_deg'] = _vector(section['rotation_deg'], name + '.rotation_deg')
        for key in set(section) - {'size_m', 'position_m', 'rotation_deg'}:
            section[key] = _number(section[key], name + '.' + key)
        if section[thickness] >= section['size_m'][2] or section['leg_width_m'] * 3 >= min(section['size_m'][:2]):
            raise ValueError(name + ' dimensions leave no supported seat/top and legs')
    lamp = _section(args, 'lamp', {'height_m': .52, 'base_radius_m': .105,
                                  'shade_radius_m': .18, 'intensity': 4.0,
                                  'position_m': [.4, .16, 0], 'rotation_deg': [0, 0, 0],
                                  'color': [1.0, .78, .51]})
    for key in ('height_m', 'base_radius_m', 'shade_radius_m', 'intensity'):
        lamp[key] = _number(lamp[key], 'lamp.' + key)
    if lamp['height_m'] <= .24:
        raise ValueError('Lamp height must leave space for its stem and hollow shade')
    for key in ('position_m', 'rotation_deg', 'color'):
        lamp[key] = _vector(lamp[key], 'lamp.' + key, positive=key == 'color')
    curtain = _section(args, 'curtain', {
        'width_m': 1.65, 'height_m': 2.25, 'thickness_m': .003,
        'fold_depth_m': .055, 'fold_count': 5,
        'position_m': [.55, room['depth_m'] / 2 - room['wall_thickness_m'] / 2 - .22, room['height_m'] - .22],
        'rotation_deg': [0, 0, 0]})
    for key in ('width_m', 'height_m', 'thickness_m', 'fold_depth_m', 'fold_count'):
        curtain[key] = _number(curtain[key], 'curtain.' + key)
    for key in ('position_m', 'rotation_deg'):
        curtain[key] = _vector(curtain[key], 'curtain.' + key)
    if curtain['thickness_m'] >= min(curtain['width_m'], curtain['height_m']) / 10:
        raise ValueError('Curtain thickness must fit its surface dimensions')
    if curtain['position_m'][2] - curtain['height_m'] < 0:
        raise ValueError('Curtain hem must remain above the authored floor')
    # The opening is parameterized from the same cloth dimensions, leaving an
    # uncovered strip beside it through which the rear window remains visible.
    window = {'x': curtain['position_m'][0], 'z': max(.4, room['height_m'] - 2.15),
              'width': curtain['width_m'] + .35, 'height': min(1.75, room['height_m'] - .9)}
    if abs(window['x']) + window['width'] / 2 >= room['width_m'] / 2:
        raise ValueError('Curtain/window dimensions must fit inside the rear wall')
    if window['height'] <= 0 or window['z'] + window['height'] >= room['height_m']:
        raise ValueError('Rear window must leave positive wall below and above it')
    return {'prefix': prefix, 'variant': variant, 'room': room, 'door': door,
            'table': table, 'chair': chair, 'lamp': lamp, 'curtain': curtain, 'window': window}


_BLOCKOUT = ('floor', 'wall-front', 'wall-back', 'wall-left', 'wall-right', 'window-sill',
             'door-leaf', 'table-top', 'chair-seat', 'lamp-base', 'curtain', 'curtain-rod')
_STRUCTURE = ('door-frame', 'hinge-low', 'hinge-high', 'window-frame',
              'table-leg-0', 'table-leg-1', 'table-leg-2', 'table-leg-3',
              'table-apron-front', 'table-apron-back', 'table-apron-left', 'table-apron-right',
              'chair-leg-0', 'chair-leg-1', 'chair-leg-2', 'chair-leg-3', 'chair-back',
              'lamp-stem', 'lamp-shade', 'curtain-bracket-left', 'curtain-bracket-right')
_DETAIL = ('door-handle', 'table-drawer', 'table-pull', 'lamp-bulb')


def build_plan(args, source):
    """Return a deterministic three-chunk plan without touching the filesystem.

    The ``desk`` variant is an alternative parameter set for this same recipe.
    A separate prefix lets another instance be added to the same project.
    """
    config = _configuration(args)
    p = config['prefix']
    eid = lambda suffix: p + '-' + suffix
    owned = [eid(s) for s in _BLOCKOUT + _STRUCTURE + _DETAIL]
    light_ids = [eid('lamp-light')]
    existing = {e['id'] for e in source.get('entities', [])} | {l['id'] for l in source.get('lights', [])}
    overlap = existing & set(owned + light_ids)
    if overlap:
        raise ValueError('Room instance IDs already exist: ' + ', '.join(sorted(overlap)))
    materials = [eid('material-' + name) for name in ('plaster', 'floor', 'wood', 'metal', 'cloth', 'shade', 'bulb')]
    if set(materials) & set(source.get('materials', {})):
        raise ValueError('Room material IDs already exist; use a distinct prefix')
    reads = lambda names: ['/entities/' + eid(name) for name in names]
    # Blockout is the initial creation, so the remaining chunks read the live
    # source objects whose edits they consume instead of a cached scene copy.
    chunks = [
        {'id': p + ':blockout', 'depends_on': [], 'reads': [], 'writes': [eid(s) for s in _BLOCKOUT],
         'light_writes': light_ids, 'payload': {'stage': 'blockout', 'config': config}},
        {'id': p + ':structure', 'depends_on': [p + ':blockout'],
         'reads': reads(('floor', 'wall-front', 'wall-back', 'door-leaf', 'table-top', 'chair-seat', 'lamp-base', 'curtain-rod')) +
                  ['/entities/' + eid('curtain') + '/' + field for field in ('position', 'rotation', 'scale')],
         'writes': [eid(s) for s in _STRUCTURE] + [eid('lamp-base'), eid('window-sill')], 'light_writes': light_ids,
         'payload': {'stage': 'structure', 'config': config}},
        {'id': p + ':detail', 'depends_on': [p + ':structure'],
         'reads': reads(('floor', 'table-top', 'door-leaf', 'lamp-base', 'lamp-stem', 'curtain')),
         'writes': [eid(s) for s in _DETAIL] + [eid('curtain')], 'light_writes': light_ids,
         'payload': {'stage': 'detail', 'config': config}},
    ]
    from .physics import matrix
    room_axis = matrix({'rotation': config['room']['rotation_deg']})[:3, 2].tolist()
    relation = {'id': eid('door-table'), 'kind': 'swept_clearance',
                'a': {'entity_id': eid('door-leaf')}, 'b': {'entity_id': eid('table-top')}, 'min_m': .01,
                'motion': {'axis_world': room_axis, 'pivot_local': [0, 0, 0],
                           'from_degrees': 0, 'to_degrees': config['door']['swing_deg'],
                           'max_step_degrees': 10, 'max_samples': 256}}
    curtain_clearance = {'id': eid('curtain-window-sill'), 'kind': 'clearance',
                         'a': {'entity_id': eid('curtain')}, 'b': {'entity_id': eid('window-sill')}, 'min_m': .01}
    return {'id': p + ':room-recipe', 'schema': SCHEMA, 'version': VERSION,
            'owned_entity_ids': owned, 'owned_light_ids': light_ids,
            'material_ids': materials, 'initial_relations': [relation, curtain_clearance], 'chunks': chunks}


def _npz_asset(root, **arrays):
    directory = Path(root).resolve() / 'geometry' / 'room-authoring'
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.baseline-', suffix='.npz', dir=directory)
    os.close(fd)
    temporary = Path(name)
    try:
        np.savez(temporary, **arrays)
        sha = hashlib.sha256(temporary.read_bytes()).hexdigest()
        path = directory / ('baseline-' + sha + '.npz')
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise ValueError('An immutable room baseline was modified')
        else:
            os.link(temporary, path)
        return {'path': path.relative_to(Path(root).resolve()).as_posix(), 'sha256': sha, 'immutable': True}
    finally:
        temporary.unlink(missing_ok=True)


def _baseline(meta, root):
    record = meta.get('baseline')
    if not isinstance(record, dict):
        raise ValueError('Room mesh is missing its retained baseline')
    path = (Path(root).resolve() / record['path']).resolve()
    if not path.is_relative_to(Path(root).resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('Retained room baseline identity differs')
    with np.load(path, allow_pickle=False) as archive:
        return {k: archive[k].copy() for k in archive.files}


def _mesh(root, entity_id, part_id, arrays, material, *, position=(0, 0, 0), rotation=(0, 0, 0), parent=None, meta=None):
    vertices, faces, normals, uv = arrays
    checked = validate_mesh_arrays(vertices, faces, normals, uv)
    path, sha = _persist(checked, root)
    baseline = _npz_asset(root, vertices=checked['vertices'], faces=checked['faces'],
                          uv=checked['uv'] if checked['uv'] is not None else np.zeros((len(vertices), 2), dtype=np.float32))
    generated = {'position': list(position), 'rotation': list(rotation), 'scale': [1, 1, 1], 'parent': parent}
    info = {'schema': SCHEMA, 'version': VERSION, 'part_id': part_id, 'baseline': baseline,
            'baseline_artifact_sha256': sha, 'generated_transform': generated, **(meta or {})}
    return {'id': entity_id, 'name': entity_id.replace('-', ' ').title(), 'kind': 'mesh',
            'visible': True, **copy.deepcopy(generated), 'material': material, 'tags': [],
            'params': {'room_authoring': info},
            'geometry': {'id': part_id, 'path': path, 'format': 'ply', 'artifact_sha256': sha,
                         'source_entity_id': entity_id, 'vertices': len(checked['vertices']),
                         'triangles': len(checked['faces']), 'bounds': checked['report']['bounds']}}


def _box(root, entity_id, part_id, size, material, *, center=(0, 0, 0), **kwargs):
    vertices, faces, normals, uv = primitive_mesh_arrays('box', {'size': list(size)})
    # Quantize the centre in the same storage domain as the generated vertices.
    # A hinge-aligned minimum and the top of a floor then remain exactly zero.
    return _mesh(root, entity_id, part_id, (vertices + np.asarray(center, dtype=np.float32), faces, normals, uv), material, **kwargs)


def _cylinder(root, entity_id, part_id, radius, length, material, **kwargs):
    arrays = primitive_mesh_arrays('cylinder', {'radius': radius, 'length': length}, segments=32, rings=8)
    return _mesh(root, entity_id, part_id, arrays, material, **kwargs)


def _cloth_edge_chains(grid):
    nu, nv = grid
    return [list(range(nu + 1)),
            [j * (nu + 1) + nu for j in range(nv + 1)],
            [nv * (nu + 1) + i for i in range(nu, -1, -1)],
            [j * (nu + 1) for j in range(nv, -1, -1)]]


def _cloth_half_count(grid, chart_layout):
    nu, nv = grid
    return (nu + 1) * (nv + 1) + (2 * nu + 2 * nv + 4 if chart_layout else 0)


def _cloth_arrays(config, grid, *, chart_layout=_CLOTH_CHART_LAYOUT):
    if chart_layout not in (None, _CLOTH_CHART_LAYOUT):
        raise ValueError('Unsupported retained cloth chart layout')
    nu, nv = grid
    u, v = np.meshgrid(np.linspace(0, 1, nu + 1), np.linspace(0, 1, nv + 1))
    phase = math.tau * config['fold_count'] * u + .16 * np.sin(v * math.pi)
    amplitude = config['fold_depth_m'] * np.sin(v * math.pi / 2)
    x = config['width_m'] * (u - .5) * (1 + .025 * v)
    y = amplitude * np.cos(phase)
    z = -config['height_m'] * v + .009 * v * v * (np.cos(phase) + 1)
    # Two actual surfaces joined along their four boundaries. The top edge is
    # straight and rests on the bottom of the rod, including at the coarse stage.
    front = np.column_stack([x.ravel(), (y + config['thickness_m'] / 2).ravel(), z.ravel()])
    back = np.column_stack([x.ravel(), (y - config['thickness_m'] / 2).ravel(), z.ravel()])
    if chart_layout:
        # Preserve the primary grid indexing, with explicit seam aliases at the
        # end of each half. Corresponding front/back indices still pair exactly.
        aliases = np.concatenate([np.arange(len(front)), *[np.asarray(row) for row in _cloth_edge_chains(grid)]])
        front, back = front[aliases], back[aliases]
    vertices = np.vstack([front, back])
    n = len(front)
    faces = []
    for j in range(nv):
        for i in range(nu):
            a = j * (nu + 1) + i; b = a + 1; c = a + nu + 1; d = c + 1
            faces.extend([[a, b, c], [b, d, c], [n + a, n + c, n + b], [n + b, n + c, n + d]])
    primary_uv = np.column_stack([u.ravel() * config['width_m'], v.ravel() * config['height_m']])
    if chart_layout:
        front_uv, back_uv = [primary_uv], [primary_uv + [config['width_m'] + .05, 0]]
        offset = len(primary_uv)
        for edge, chain in enumerate(_cloth_edge_chains(grid)):
            for i in range(len(chain) - 1):
                a, b = offset + i, offset + i + 1
                faces.extend([[a, n + a, b], [b, n + a, n + b]])
            length = config['width_m'] if edge % 2 == 0 else config['height_m']
            along = np.linspace(0, length, len(chain))
            row = config['height_m'] + .05 + edge * (config['thickness_m'] + .02)
            front_uv.append(np.column_stack([along, np.full(len(chain), row)]))
            back_uv.append(np.column_stack([along, np.full(len(chain), row + config['thickness_m'])]))
            offset += len(chain)
        uv = np.vstack([*front_uv, *back_uv])
    else:
        # Legacy v2 retained sources have one shared perimeter and remain
        # consumable without silently rewriting their authored chart or mesh.
        perimeter = (list(range(nu + 1)) + [j * (nu + 1) + nu for j in range(1, nv + 1)] +
                     [nv * (nu + 1) + i for i in range(nu - 1, -1, -1)] + [j * (nu + 1) for j in range(nv - 1, 0, -1)])
        for a, b in zip(perimeter, perimeter[1:] + perimeter[:1]):
            faces.extend([[a, n + a, b], [b, n + a, n + b]])
        uv = np.tile(primary_uv, (2, 1))
    checked = validate_mesh_arrays(vertices, faces, uv=uv, require_closed=True)
    return tuple(checked[k] for k in ('vertices', 'faces', 'normals', 'uv'))


def _cloth_grid_stencils(old_grid, new_grid, chart_layout):
    """Exact bounded grid weights, including the four independent edge charts."""
    if (tuple(old_grid) != _COARSE_GRID or tuple(new_grid) != _DETAIL_GRID or
            chart_layout != _CLOTH_CHART_LAYOUT):
        raise ValueError('Cloth correspondence requires the retained six-chart 12x16 to 48x64 grids')
    nu, nv = old_grid; du, dv = new_grid
    ru, rv = du // nu, dv // nv; denominator = ru * rv
    old_half, new_half = _cloth_half_count(old_grid, chart_layout), _cloth_half_count(new_grid, chart_layout)
    indices, numerators = [], []
    coarse_to_fine = []
    for side in range(2):
        for j in range(dv + 1):
            v = min(j // rv, nv - 1); vf = j - v * rv
            for i in range(du + 1):
                u = min(i // ru, nu - 1); uf = i - u * ru
                a = side * old_half + v * (nu + 1) + u
                indices.append([a, a + 1, a + nu + 1, a + nu + 2])
                numerators.append([(ru - uf) * (rv - vf), uf * (rv - vf), (ru - uf) * vf, uf * vf])
        for j in range(nv + 1):
            for i in range(nu + 1):
                coarse_to_fine.append(side * new_half + j * rv * (du + 1) + i * ru)
        old_offset, new_offset = (nu + 1) * (nv + 1), (du + 1) * (dv + 1)
        for edge in range(4):
            old_segments, new_segments = (nu, du) if edge % 2 == 0 else (nv, dv)
            ratio = new_segments // old_segments
            for i in range(new_segments + 1):
                u = min(i // ratio, old_segments - 1); uf = i - u * ratio
                a = side * old_half + old_offset + u
                indices.append([a, a + 1, a, a])
                numerators.append([(ratio - uf) * denominator // ratio, uf * denominator // ratio, 0, 0])
            coarse_to_fine.extend(side * new_half + new_offset + i * ratio for i in range(old_segments + 1))
            old_offset += old_segments + 1; new_offset += new_segments + 1
    return (np.asarray(indices, dtype=np.int64), np.asarray(numerators, dtype=np.int64),
            denominator, np.asarray(coarse_to_fine, dtype=np.int64))


def _interpolate_cloth_grid(values, stencils, *, exact=False):
    indices, numerators, denominator, coarse_to_fine = stencils
    values = np.asarray(values)
    if exact:
        from fractions import Fraction
        from .surface_domain import _rounded_fraction
        # Memoize repeated stencils/coordinates: regular chart axes repeat many
        # times, while the witness still derives every value from source bytes.
        memo = {}
        output = np.empty((len(indices), values.shape[1]), dtype='<f4')
        for index, (vertices, weights) in enumerate(zip(indices, numerators)):
            for axis in range(values.shape[1]):
                key = tuple((float(values[v, axis]), int(w)) for v, w in zip(vertices, weights) if w)
                if key not in memo:
                    total = sum((Fraction.from_float(v) * w for v, w in key), Fraction(0)) / denominator
                    memo[key] = _rounded_fraction(total)
                output[index, axis] = memo[key]
    else:
        output = (values[indices].astype(float) * numerators[:, :, None]).sum(axis=1) / denominator
    output[coarse_to_fine] = values
    return output


def _refined_cloth_arrays(current, baseline, cloth, old_grid, new_grid, chart_layout):
    """Reconstruct this producer's explicit, bounded parameter correspondence."""
    stencils = _cloth_grid_stencils(old_grid, new_grid, chart_layout)
    expected = _cloth_arrays(cloth, old_grid, chart_layout=chart_layout)
    for key, array in [('vertices', expected[0]), ('faces', expected[1]), ('uv', expected[3])]:
        if not np.array_equal(baseline.get(key), array):
            raise ValueError('Retained cloth baseline differs from its declared producer inputs')
    if (len(current['vertices']) != len(expected[0]) or
            not np.array_equal(current['faces'], expected[1]) or current['uv'] is None):
        raise ValueError('Cloth topology has changed without its exact grid correspondence')
    # In particular, moving only one side of a UV seam must not silently tear
    # the closed shell. The editable vertex operation itself remains generic.
    validate_mesh_arrays(current['vertices'], current['faces'], uv=current['uv'], require_closed=True)
    fresh = _cloth_arrays(cloth, new_grid, chart_layout=chart_layout)
    delta = current['vertices'].astype(float) - baseline['vertices'].astype(float)
    vertices = fresh[0].astype(float) + _interpolate_cloth_grid(delta, stencils)
    vertices[stencils[3]] = current['vertices']
    uv = _interpolate_cloth_grid(current['uv'], stencils, exact=True)
    arrays = validate_mesh_arrays(vertices, fresh[1], uv=uv, require_closed=True)
    return arrays, fresh, stencils


def _materials(proposal, config):
    p = config['prefix']
    palette = {'plaster': ([.64, .62, .53], .82, 0), 'floor': ([.22, .13, .065], .52, 0),
               'wood': ([.31, .17, .065], .42, 0), 'metal': ([.12, .13, .14], .3, .72),
               'cloth': ([.17, .32, .34], .92, 0), 'shade': ([.78, .62, .36], .75, 0),
               'bulb': ([.9, .81, .6], .25, 0)}
    ids = []
    for name, (color, roughness, metallic) in palette.items():
        mid = p + '-material-' + name
        if mid not in proposal['materials']:
            material = copy.deepcopy(proposal['materials'].get('default', {}))
            material.update(id=mid, name='Room ' + name, type='principled', base_color=color,
                            roughness=roughness, metallic=metallic, textures={}, fields={})
            if name == 'bulb':
                material.update(emission_color=config['lamp']['color'], emission_strength=2.0)
            proposal['materials'][mid] = material
            ids.append(mid)
    return ids


def _lookup(source, entity_id):
    matches = [e for e in source['entities'] if e['id'] == entity_id]
    if len(matches) != 1:
        raise ValueError('Room stage requires one source entity: ' + entity_id)
    return matches[0]


def _bounds(entity, root):
    part = active_geometry_parts(entity)
    if len(part) != 1:
        raise ValueError('Room support dimensions require one editable mesh part')
    vertices = _read(part[0], root)['vertices']
    return vertices.min(axis=0).astype(float), vertices.max(axis=0).astype(float)


def _put(proposal, candidate, root, *, refine=False):
    """Merge generated dependent parts while retaining user deltas and identity."""
    index = next((i for i, e in enumerate(proposal['entities']) if e['id'] == candidate['id']), None)
    if index is None:
        proposal['entities'].append(candidate)
        return candidate['id']
    existing = proposal['entities'][index]
    if not refine:
        return None
    old = existing.get('params', {}).get('room_authoring', {})
    new = candidate.get('params', {}).get('room_authoring', {})
    if old.get('schema') != SCHEMA or new.get('schema') != SCHEMA:
        raise ValueError('Cannot replace an entity owned by another source recipe')
    fresh_part = candidate['geometry']
    geometry = copy.deepcopy(existing['geometry'])
    candidate['geometry'] = geometry
    if old.get('baseline_artifact_sha256') != new.get('baseline_artifact_sha256'):
        parts = active_geometry_parts(candidate)
        authored = [part for part in parts if part.get('id') == old.get('part_id')]
        if len(authored) != 1:
            raise ValueError('Dependent room geometry needs one retained part with its generated ID')
        part = authored[0]
        baseline = _baseline(old, root)
        current = _read(part, root)
        fresh = _read(fresh_part, root)
        if (current['vertices'].shape != baseline['vertices'].shape or
                fresh['vertices'].shape != baseline['vertices'].shape or
                not np.array_equal(current['faces'], baseline['faces']) or
                not np.array_equal(fresh['faces'], baseline['faces'])):
            raise ValueError('Dependent room part needs an explicit topology correspondence')
        vertices = fresh['vertices'].astype(float) + current['vertices'].astype(float) - baseline['vertices'].astype(float)
        arrays = validate_mesh_arrays(vertices, fresh['faces'], uv=current['uv'])
        path, sha = _persist(arrays, root)
        # A wrapper may retain the same PLY as a fallback. Refresh both views
        # of that mesh while keeping active part attributes and other parts.
        descriptors = [part]
        if part is not geometry and geometry.get('path') == part['path']:
            descriptors.append(geometry)
        for descriptor in descriptors:
            descriptor.update(path=path, artifact_sha256=sha, bounds=arrays['report']['bounds'])
            if 'sha256' in descriptor:
                descriptor['sha256'] = sha
            if 'mesh_validation' in descriptor:
                descriptor['mesh_validation'] = arrays['report']
        if part is not geometry:
            bounds = np.asarray([item['bounds'] if item is part else _read(item, root)['report']['bounds']
                                 for item in parts])
            geometry['bounds'] = [bounds[:, 0].min(axis=0).tolist(), bounds[:, 1].max(axis=0).tolist()]
    generated = old.get('generated_transform', {})
    for field in ('position', 'rotation'):
        candidate[field] = (np.asarray(candidate[field]) + np.asarray(existing[field]) - np.asarray(generated.get(field, existing[field]))).tolist()
    candidate['scale'] = (np.asarray(candidate['scale']) * np.asarray(existing['scale']) / np.asarray(generated.get('scale', existing['scale']))).tolist()
    if existing.get('parent') != generated.get('parent'):
        candidate['parent'] = existing.get('parent')
    for field in ('name', 'visible', 'material', 'tags'):
        if field in existing:
            candidate[field] = copy.deepcopy(existing[field])
    for key, value in existing.get('params', {}).items():
        if key != 'room_authoring':
            candidate['params'][key] = copy.deepcopy(value)
    if candidate == existing:
        return None
    proposal['entities'][index] = candidate
    return candidate['id']


def _compiled(entity_id, kind, params, material, root, *, parent, position=(0, 0, 0), rotation=(0, 0, 0), seed=0):
    entity = {'id': entity_id, 'name': entity_id.replace('-', ' ').title(), 'kind': kind,
              'material': material, 'visible': True, 'position': list(position), 'rotation': list(rotation),
              'scale': [1, 1, 1], 'parent': parent, 'tags': [], 'params': copy.deepcopy(params)}
    entity['geometry'] = compile_entity(entity, root, seed)
    return entity


def _window_sill(root, entity_id, wall, opening, material):
    return _box(root, entity_id, 'window_sill', [opening['width'] + .16, wall['params']['thickness'] + .16, .045], material,
                parent=wall['id'], position=[opening['x'], -.035, opening['z'] - .025])


def _curtain_brackets(proposal, config, root, material):
    """Join actual rod endpoints to the inside surface of the current rear wall."""
    p = config['prefix']; wall = _lookup(proposal, p + '-wall-back')
    curtain = _lookup(proposal, p + '-curtain'); rod = _lookup(proposal, p + '-curtain-rod')
    transforms, _ = scene_transforms(proposal)
    wall_matrix = transforms[wall['id']]; curtain_matrix = transforms[curtain['id']]
    world_to_wall = np.linalg.inv(wall_matrix); world_to_curtain = np.linalg.inv(curtain_matrix)
    normal = np.linalg.inv(wall_matrix[:3, :3]).T @ np.array([0., 1., 0.])
    normal /= np.linalg.norm(normal)
    lo, hi = _bounds(rod, root); wall_params = wall['params']; inside_y = -wall_params['thickness'] / 2
    embed = .003; output = []
    for side, z in (('left', lo[2] + .04), ('right', hi[2] - .04)):
        rod_point = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, z, 1.])
        start_world = transforms[rod['id']] @ rod_point
        wall_point = world_to_wall @ start_world
        wall_point[1] = inside_y
        if not (-wall_params['width'] / 2 + .023 < wall_point[0] < wall_params['width'] / 2 - .023 and
                .023 < wall_point[2] < wall_params['height'] - .023):
            raise ValueError('Curtain bracket anchor must lie on the retained rear wall')
        for opening in wall_params.get('openings', []):
            if (abs(wall_point[0] - opening.get('x', 0)) < opening['width'] / 2 + .023 and
                    opening.get('z', 0) - .023 < wall_point[2] < opening.get('z', 0) + opening['height'] + .023):
                raise ValueError('Curtain bracket anchor lies inside the wall aperture')
        surface_world = wall_matrix @ wall_point
        end_world = surface_world.copy(); end_world[:3] += normal * embed
        start = (world_to_curtain @ start_world)[:3]; end = (world_to_curtain @ end_world)[:3]
        vector = end - start; length = float(np.linalg.norm(vector))
        if not math.isfinite(length) or length <= .001:
            raise ValueError('Curtain bracket needs a positive support span')
        # Rz(yaw) Rx(pitch) maps a box's local +Y along the measured span.
        pitch = math.degrees(math.atan2(vector[2], math.hypot(vector[0], vector[1])))
        yaw = math.degrees(math.atan2(-vector[0], vector[1]))
        output.append(_box(root, p + '-curtain-bracket-' + side, 'curtain_bracket_' + side,
                           [.045, length, .045], material, position=((start + end) / 2).tolist(),
                           rotation=[pitch, 0, yaw], parent=curtain['id'],
                           meta={'support': {'rod_entity_id': rod['id'], 'wall_entity_id': wall['id'],
                                             'wall_surface_world_m': surface_world[:3].tolist(), 'wall_embed_m': embed}}))
    return output


def _blockout(proposal, config, root):
    p = config['prefix']; r = config['room']; d = config['door']
    eid = lambda suffix: p + '-' + suffix
    mat = lambda suffix: eid('material-' + suffix)
    add = lambda entity: _put(proposal, entity, root)
    changes = [add(_box(root, eid('floor'), 'floor', [r['width_m'], r['depth_m'], r['floor_thickness_m']], mat('floor'),
                        center=[0, 0, -r['floor_thickness_m'] / 2], position=r['position_m'], rotation=r['rotation_deg']))]
    for side, width, position, rotation, openings in (
            ('front', r['width_m'], [0, -r['depth_m'] / 2, 0], [0, 0, 0],
             [{'id': eid('entry'), 'kind': 'door', 'x': d['center_x_m'], 'width': d['width_m'], 'height': d['height_m']}]),
            ('back', r['width_m'], [0, r['depth_m'] / 2, 0], [0, 0, 0],
             [{'id': eid('window'), 'kind': 'window', **config['window']}]),
            ('left', r['depth_m'] - r['wall_thickness_m'], [-r['width_m'] / 2, 0, 0], [0, 0, 90], []),
            ('right', r['depth_m'] - r['wall_thickness_m'], [r['width_m'] / 2, 0, 0], [0, 0, 90], [])):
        changes.append(add(_compiled(eid('wall-' + side), 'wall', {'width': width, 'height': r['height_m'],
                           'thickness': r['wall_thickness_m'], 'openings': openings}, mat('plaster'), root,
                           parent=eid('floor'), position=position, rotation=rotation, seed=proposal.get('seed', 0))))
    back_wall = _lookup(proposal, eid('wall-back'))
    back_opening = next(o for o in back_wall['params']['openings'] if o['id'] == eid('window'))
    changes.append(add(_window_sill(root, eid('window-sill'), back_wall, back_opening, mat('wood'))))
    leaf_width = d['width_m'] - 2 * d['gap_m']
    leaf_height = d['height_m'] - 2 * d['gap_m']
    hinge = [d['center_x_m'] - d['width_m'] / 2 + d['gap_m'], -r['depth_m'] / 2 + r['wall_thickness_m'] / 2, d['gap_m']]
    changes.append(add(_box(root, eid('door-leaf'), 'door_leaf', [leaf_width, d['thickness_m'], leaf_height], mat('wood'),
                       center=[leaf_width / 2, 0, leaf_height / 2], position=hinge, rotation=[0, 0, d['angle_deg']], parent=eid('floor'),
                       meta={'hinge': {'axis_local': [0, 0, 1], 'pivot_local': [0, 0, 0], 'closed_rotation': [0, 0, 0],
                                        'swing_deg': d['swing_deg'], 'opening_entity_id': eid('wall-front'), 'opening_id': eid('entry')}})))
    for name, top, thick in (('table', 'top', 'top_thickness_m'), ('chair', 'seat', 'seat_thickness_m')):
        spec = config[name]; sx, sy, height = spec['size_m']
        changes.append(add(_box(root, eid(name + '-' + top), name + '_' + top, [sx, sy, spec[thick]], mat('wood'),
                           center=[0, 0, height - spec[thick] / 2], position=spec['position_m'], rotation=spec['rotation_deg'], parent=eid('floor'),
                           meta={'dimensions_m': spec['size_m'], 'support_local_z_m': 0})))
    table = _lookup(proposal, eid('table-top')); lo, hi = _bounds(table, root)
    lamp = config['lamp']; lamp_position = list(lamp['position_m']); lamp_position[2] += float(hi[2]) + .02
    changes.append(add(_cylinder(root, eid('lamp-base'), 'lamp_base', lamp['base_radius_m'], .04, mat('metal'),
                                 position=lamp_position, rotation=lamp['rotation_deg'], parent=table['id'])))
    curtain = config['curtain']
    cloth_half = _cloth_half_count(_COARSE_GRID, _CLOTH_CHART_LAYOUT)
    changes.append(add(_mesh(root, eid('curtain'), 'curtain', _cloth_arrays(curtain, _COARSE_GRID), mat('cloth'),
                             position=curtain['position_m'], rotation=curtain['rotation_deg'], parent=eid('floor'),
                             meta={'grid': list(_COARSE_GRID), 'cloth': curtain,
                                   'cloth_chart_layout': _CLOTH_CHART_LAYOUT,
                                   'cloth_chart_units': 'metres',
                                   'support': {'entity_id': eid('curtain-rod'), 'surface': 'cylinder_bottom',
                                               'top_front_vertex_indices': list(range(_COARSE_GRID[0] + 1)),
                                               'top_back_vertex_indices': list(range(cloth_half, cloth_half + _COARSE_GRID[0] + 1))}})))
    changes.append(add(_cylinder(root, eid('curtain-rod'), 'curtain_rod', .02, curtain['width_m'] + .22, mat('metal'),
                                 position=[0, 0, .02], rotation=[0, 90, 0], parent=eid('curtain'))))
    return [c for c in changes if c]


def _structure(proposal, config, root):
    p = config['prefix']; eid = lambda suffix: p + '-' + suffix
    mat = lambda suffix: eid('material-' + suffix)
    changes = []
    def add(entity):
        changed = _put(proposal, entity, root, refine=entity['kind'] == 'mesh')
        if changed: changes.append(changed)
    for wall_suffix, opening_id, frame_suffix in (('wall-front', eid('entry'), 'door-frame'), ('wall-back', eid('window'), 'window-frame')):
        wall = _lookup(proposal, eid(wall_suffix))
        opening = next((o for o in wall['params']['openings'] if o['id'] == opening_id), None)
        if not opening:
            raise ValueError('Room structure requires its retained wall aperture')
        door = opening.get('kind') == 'door'; border = .055
        add(_compiled(eid(frame_suffix), 'frame', {'width': opening['width'] + 2 * border,
                      'height': opening['height'] + border * (1 if door else 2), 'border': border,
                      'depth': .1, 'open_bottom': door,
                      'opening_binding': {'wall_id': wall['id'], 'opening_id': opening_id,
                                          'role': 'frame', 'border': border, 'depth': .1, 'offset_y': 0}},
                      mat('wood'), root, parent=wall['id'],
                      position=[opening.get('x', 0), 0, opening.get('z', 0) - (0 if door else border)], seed=proposal.get('seed', 0)))
        if not door:
            add(_window_sill(root, eid('window-sill'), wall, opening, mat('wood')))
    door = _lookup(proposal, eid('door-leaf')); lo, hi = _bounds(door, root)
    for name, z in (('low', lo[2] + .22), ('high', hi[2] - .22)):
        add(_cylinder(root, eid('hinge-' + name), 'hinge_' + name, .016, .11, mat('metal'), parent=door['id'], position=[0, 0, z]))
    for name, top, thickness in (('table', 'top', 'top_thickness_m'), ('chair', 'seat', 'seat_thickness_m')):
        entity = _lookup(proposal, eid(name + '-' + top)); lo, hi = _bounds(entity, root)
        leg = config[name]['leg_width_m']; height = float(lo[2])
        if height <= .04 or min(hi[:2] - lo[:2]) <= 3 * leg:
            raise ValueError('Edited ' + name + ' no longer leaves a supported leg volume')
        for i, (xs, ys) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
            x = lo[0] + leg if xs < 0 else hi[0] - leg
            y = lo[1] + leg if ys < 0 else hi[1] - leg
            add(_box(root, eid(name + '-leg-' + str(i)), name + '_leg_' + str(i), [leg, leg, height], mat('wood'),
                     position=[x, y, height / 2], parent=entity['id']))
        if name == 'table':
            apron_height = min(.11, height / 3); z = height - apron_height / 2
            for side, size, center in (
                    ('front', [hi[0] - lo[0] - 2 * leg, leg * .55, apron_height], [(hi[0] + lo[0]) / 2, lo[1] + leg, z]),
                    ('back', [hi[0] - lo[0] - 2 * leg, leg * .55, apron_height], [(hi[0] + lo[0]) / 2, hi[1] - leg, z]),
                    ('left', [leg * .55, hi[1] - lo[1] - 2 * leg, apron_height], [lo[0] + leg, (hi[1] + lo[1]) / 2, z]),
                    ('right', [leg * .55, hi[1] - lo[1] - 2 * leg, apron_height], [hi[0] - leg, (hi[1] + lo[1]) / 2, z])):
                add(_box(root, eid('table-apron-' + side), 'table_apron_' + side, size, mat('wood'), position=center, parent=entity['id']))
        else:
            back_height = config['chair']['back_height_m']
            add(_box(root, eid('chair-back'), 'chair_back', [hi[0] - lo[0], .04, back_height], mat('wood'),
                     position=[(hi[0] + lo[0]) / 2, lo[1] + .02, hi[2] + back_height / 2], parent=entity['id']))
    lamp = config['lamp']; table = _lookup(proposal, eid('table-top')); _, table_hi = _bounds(table, root)
    lamp_position = list(lamp['position_m']); lamp_position[2] += float(table_hi[2]) + .02
    add(_cylinder(root, eid('lamp-base'), 'lamp_base', lamp['base_radius_m'], .04, mat('metal'),
                  position=lamp_position, rotation=lamp['rotation_deg'], parent=table['id']))
    base = _lookup(proposal, eid('lamp-base'))
    lo, hi = _bounds(base, root); stem = lamp['height_m'] - .16
    add(_cylinder(root, eid('lamp-stem'), 'lamp_stem', .013, stem, mat('metal'), parent=base['id'], position=[0, 0, hi[2] + stem / 2]))
    # Closed radial cross-section: outer wall, rim, inner wall, second rim.
    radius = lamp['shade_radius_m']; bottom = lamp['height_m'] - .2; top = lamp['height_m']
    wall = min(.006, radius * .08)
    profile = [(radius, bottom), (radius * .62, top), (radius * .62 - wall, top), (radius - wall, bottom)]
    vertices, faces, uv = [], [], []
    segments = 48
    for rr, z in profile:
        for i in range(segments):
            angle = math.tau * i / segments
            vertices.append([rr * math.cos(angle), rr * math.sin(angle), z]); uv.append([i / segments, z / lamp['height_m']])
    for j in range(4):
        for i in range(segments):
            a = j * segments + i; b = j * segments + (i + 1) % segments
            c = ((j + 1) % 4) * segments + i; d = ((j + 1) % 4) * segments + (i + 1) % segments
            faces.extend([[a, b, c], [b, d, c]])
    shade = _mesh(root, eid('lamp-shade'), 'lamp_shade', (vertices, faces, None, uv), mat('shade'), parent=base['id'])
    # The closed shade has hard outer/rim/inner boundaries. Retain the rigid
    # geometric face policy rather than averaging normals across those turns.
    shade['geometry']['face_normals'] = True
    add(shade)
    # Rod and wall reads already belong to this chunk. Subdividing the cloth
    # does not change either support and cannot dirty an earlier chunk.
    for bracket in _curtain_brackets(proposal, config, root, mat('metal')):
        add(bracket)
    return changes


def _refine_curtain(proposal, config, root):
    entity = _lookup(proposal, config['prefix'] + '-curtain')
    meta = entity['params']['room_authoring']
    if meta.get('cloth_chart_layout') is None:
        return _refine_curtain_legacy(proposal, config, root)
    if meta['cloth_chart_layout'] != _CLOTH_CHART_LAYOUT:
        raise ValueError('Unsupported retained cloth chart layout')
    part = active_geometry_parts(entity)[0]
    if part is not entity['geometry'] or len(active_geometry_parts(entity)) != 1:
        raise ValueError('Cloth refinement requires its one retained primary mesh')
    current = _read(part, root)
    domain_ref = part.get('surface_domain')
    domain = None
    if domain_ref is not None:
        from .surface_domain import read_surface_domain
        domain = read_surface_domain(root, domain_ref, entity_id=entity['id'], part_id=part.get('id'),
                                     mesh_ref={'path': current['path'], 'sha256': current['sha256'], 'immutable': True})
    # Validate a retained paint owner even on a replay that no longer changes
    # geometry. A mismatched domain must never ride through a producer write.
    from .authoring_surface_paint import _bindings
    for binding in _bindings(entity):
        if (domain is None or binding['part_id'] != part.get('id') or
                binding['domain_id'] != domain['domain_id']):
            raise ValueError('Retained cloth paint belongs to a different surface domain')
    old_grid = tuple(meta['grid'])
    if meta.get('normal_refinement') is not None:
        from .cloth_normals import validate_retained_policy
        validate_retained_policy(entity, current, root)
        return None, {'mode': 'retained_smooth_cloth_refinement', 'edited_mesh_preserved': True,
                      'normal_policy': meta['normal_refinement']['normal_policy']}
    if old_grid == _DETAIL_GRID:
        return None, {'mode': 'already_refined', 'edited_mesh_preserved': True}
    baseline = _baseline(meta, root)
    arrays, fresh, stencils = _refined_cloth_arrays(current, baseline, meta['cloth'], old_grid,
                                                  _DETAIL_GRID, meta['cloth_chart_layout'])
    # Do not retain a new mesh until the entire current ancestry and proposed
    # coordinate interpolation have passed their in-memory preflight.
    if domain is not None:
        from .surface_domain import preflight_cloth_grid_surface_domain
        preflight_cloth_grid_surface_domain(domain, current, arrays, old_grid=old_grid,
                                           new_grid=_DETAIL_GRID, chart_layout=meta['cloth_chart_layout'])
    path, sha = _persist(arrays, root)
    output_ref = {'path': path, 'sha256': sha, 'immutable': True}
    new_domain_ref = None
    if domain is not None:
        from .surface_domain import remap_surface_domain_cloth_grid
        new_domain_ref = remap_surface_domain_cloth_grid(root, domain_ref,
            {'path': current['path'], 'sha256': current['sha256'], 'immutable': True}, output_ref,
            entity_id=entity['id'], part_id=part.get('id'), input_baseline=meta['baseline'],
            cloth=meta['cloth'], from_grid=list(old_grid), to_grid=list(_DETAIL_GRID),
            chart_layout=meta['cloth_chart_layout'])
    baseline_asset = _npz_asset(root, vertices=fresh[0], faces=fresh[1], uv=fresh[3])
    baseline_arrays = validate_mesh_arrays(fresh[0], fresh[1], uv=fresh[3], require_closed=True)
    _, baseline_sha = _persist(baseline_arrays, root)
    previous_asset = copy.deepcopy(meta['baseline'])
    coarse_to_fine = stencils[3].tolist()
    part.update(path=path, artifact_sha256=sha, vertices=len(arrays['vertices']),
                triangles=len(arrays['faces']), bounds=arrays['report']['bounds'])
    if new_domain_ref is not None:
        part['surface_domain'] = new_domain_ref
    meta.update(grid=list(_DETAIL_GRID), baseline=baseline_asset, baseline_artifact_sha256=baseline_sha,
                coarse_baseline=previous_asset,
                refinement={'from_grid': list(old_grid), 'to_grid': list(_DETAIL_GRID),
                            'coarse_to_fine': coarse_to_fine, 'consumed_mesh_sha256': current['sha256'],
                            'preserved_samples': len(coarse_to_fine),
                            'chart_layout': meta['cloth_chart_layout'],
                            'uv_rule': 'exact_rational_bilinear_grid_and_linear_edge_interpolation',
                            'input_surface_domain': copy.deepcopy(domain_ref),
                            'output_surface_domain': copy.deepcopy(new_domain_ref)})
    du, dv = _DETAIL_GRID
    half = _cloth_half_count(_DETAIL_GRID, _CLOTH_CHART_LAYOUT)
    meta['support']['top_front_vertex_indices'] = list(range(du + 1))
    meta['support']['top_back_vertex_indices'] = list(range(half, half + du + 1))
    return entity['id'], {'mode': 'bilinear_authored_displacement_with_retained_metric_charts',
        'coarse_vertices': len(current['vertices']), 'detail_vertices': len(arrays['vertices']),
        'preserved_samples': len(coarse_to_fine),
        'preserved_samples_max_error_m': float(np.max(np.abs(arrays['vertices'][coarse_to_fine] - current['vertices']))),
        'preserved_presentation_uv_samples_exact': bool(np.array_equal(arrays['uv'][coarse_to_fine], current['uv'])),
        'edited_coarse_indices': np.flatnonzero(np.any(current['vertices'] != baseline['vertices'], axis=1)).tolist(),
        'surface_domain_id': domain['domain_id'] if domain is not None else None,
        'surface_domain_remapped': new_domain_ref is not None,
        'paint_bindings_preserved': len(_bindings(entity)), 'chart_count': 6}


def _refine_curtain_legacy(proposal, config, root):
    """Consume old v2 source without applying a hidden seam/chart migration."""
    entity = _lookup(proposal, config['prefix'] + '-curtain')
    meta = entity['params']['room_authoring']; old_grid = tuple(meta['grid'])
    if old_grid == _DETAIL_GRID:
        return None, {'mode': 'already_refined', 'edited_mesh_preserved': True}
    if old_grid != _COARSE_GRID:
        raise ValueError('Curtain refinement requires its retained coarse parameter grid')
    current = _read(active_geometry_parts(entity)[0], root); baseline = _baseline(meta, root)
    if not np.array_equal(current['faces'], baseline['faces']) or len(current['vertices']) != len(baseline['vertices']):
        raise ValueError('Curtain topology has changed without a refinement correspondence')
    nu, nv = old_grid; du, dv = _DETAIL_GRID; n = (nu + 1) * (nv + 1)
    if entity['geometry'].get('surface_domain') is not None or entity.get('params', {}).get('surface_paint') is not None:
        raise ValueError('Legacy cloth requires an explicit source-chart migration before domain refinement')
    fresh = _cloth_arrays(meta['cloth'], _DETAIL_GRID, chart_layout=None)
    vertices = fresh[0].astype(float)
    displacement = (current['vertices'].astype(float) - baseline['vertices'].astype(float)).reshape(2, nv + 1, nu + 1, 3)
    target_u = np.linspace(0, nu, du + 1); target_v = np.linspace(0, nv, dv + 1)
    ui = np.minimum(np.floor(target_u).astype(int), nu - 1); vi = np.minimum(np.floor(target_v).astype(int), nv - 1)
    uf = (target_u - ui)[None, :, None]; vf = (target_v - vi)[:, None, None]
    mapped = []
    for side in range(2):
        delta = displacement[side]
        low = delta[vi[:, None], ui[None, :]] * (1 - uf) + delta[vi[:, None], ui[None, :] + 1] * uf
        high = delta[vi[:, None] + 1, ui[None, :]] * (1 - uf) + delta[vi[:, None] + 1, ui[None, :] + 1] * uf
        mapped.append((low * (1 - vf) + high * vf).reshape(-1, 3))
    vertices += np.vstack(mapped)
    # Existing authored samples have exact correspondence, including arbitrary
    # coarse vertex edits. Fine-only samples add resolution between those points.
    dn = (du + 1) * (dv + 1); coarse_to_fine = []
    for side in range(2):
        for j in range(nv + 1):
            for i in range(nu + 1):
                coarse_to_fine.append(side * dn + (j * (dv // nv)) * (du + 1) + i * (du // nu))
    vertices[np.asarray(coarse_to_fine)] = current['vertices']
    # Preserve UV edits through the same coarse correspondence instead of
    # silently restoring the generated chart.
    if not np.array_equal(current['uv'], baseline['uv']):
        raise ValueError('Curtain UV edits require an explicit chart refinement adapter')
    arrays = validate_mesh_arrays(vertices, fresh[1], uv=fresh[3], require_closed=True)
    path, sha = _persist(arrays, root)
    baseline_asset = _npz_asset(root, vertices=fresh[0], faces=fresh[1], uv=fresh[3])
    baseline_arrays = validate_mesh_arrays(fresh[0], fresh[1], uv=fresh[3], require_closed=True)
    _, baseline_sha = _persist(baseline_arrays, root)
    previous_asset = copy.deepcopy(meta['baseline'])
    entity['geometry'].update(path=path, artifact_sha256=sha, vertices=len(vertices), triangles=len(fresh[1]), bounds=arrays['report']['bounds'])
    meta.update(grid=list(_DETAIL_GRID), baseline=baseline_asset, baseline_artifact_sha256=baseline_sha,
                coarse_baseline=previous_asset,
                refinement={'from_grid': list(old_grid), 'to_grid': list(_DETAIL_GRID), 'coarse_to_fine': coarse_to_fine,
                            'consumed_mesh_sha256': current['sha256'], 'preserved_samples': len(coarse_to_fine)})
    meta['support']['top_front_vertex_indices'] = list(range(du + 1))
    meta['support']['top_back_vertex_indices'] = list(range(dn, dn + du + 1))
    return entity['id'], {'mode': 'bilinear_authored_displacement', 'coarse_vertices': len(current['vertices']),
                          'detail_vertices': len(vertices), 'preserved_samples': len(coarse_to_fine),
                          'preserved_samples_max_error_m': float(np.max(np.abs(arrays['vertices'][coarse_to_fine] - current['vertices']))),
                          'edited_coarse_indices': np.flatnonzero(np.any(current['vertices'] != baseline['vertices'], axis=1)).tolist()}


def _detail(proposal, config, root):
    p = config['prefix']; eid = lambda suffix: p + '-' + suffix
    mat = lambda suffix: eid('material-' + suffix); changes = []
    def add(entity):
        changed = _put(proposal, entity, root, refine=True)
        if changed: changes.append(changed)
    door = _lookup(proposal, eid('door-leaf')); lo, hi = _bounds(door, root)
    add(_box(root, eid('door-handle'), 'door_handle', [.13, .025, .025], mat('metal'),
             position=[hi[0] - .11, hi[1] + .025, (lo[2] + hi[2]) * .47], parent=door['id']))
    table = _lookup(proposal, eid('table-top')); lo, hi = _bounds(table, root)
    width = (hi[0] - lo[0]) * .55
    add(_box(root, eid('table-drawer'), 'table_drawer', [width, .025, .085], mat('wood'),
             position=[(lo[0] + hi[0]) / 2, lo[1] - .008, lo[2] - .065], parent=table['id']))
    add(_box(root, eid('table-pull'), 'table_pull', [.15, .022, .016], mat('metal'),
             position=[0, -.025, 0], parent=eid('table-drawer')))
    lamp = config['lamp']
    arrays = primitive_mesh_arrays('sphere', {'radius': .035}, segments=24, rings=12)
    add(_mesh(root, eid('lamp-bulb'), 'lamp_bulb', arrays, mat('bulb'),
              position=[0, 0, lamp['height_m'] - .13], parent=eid('lamp-base')))
    curtain, measurement = _refine_curtain(proposal, config, root)
    if curtain: changes.append(curtain)
    return changes, measurement


def _light(proposal, config):
    eid = config['prefix'] + '-lamp-light'; base_id = config['prefix'] + '-lamp-base'
    transforms, _ = scene_transforms(proposal)
    # Keep the explicit point emitter below the opaque luminous bulb and inside
    # the hollow shade opening, so its rays reach the actual room surfaces.
    position = (transforms[base_id] @ np.array([0, 0, config['lamp']['height_m'] - .18, 1]))[:3].tolist()
    generated = {'id': eid, 'name': 'Room lamp', 'type': 'point', 'enabled': True,
                 'position': position, 'rotation': [0, 0, 0], 'color': config['lamp']['color'],
                 'intensity': config['lamp']['intensity'], 'room_authoring': {'entity_id': base_id, 'generated_position': position}}
    index = next((i for i, light in enumerate(proposal.get('lights', [])) if light['id'] == eid), None)
    if index is None:
        proposal.setdefault('lights', []).append(generated)
    else:
        current = proposal['lights'][index]
        previous = current.get('room_authoring', {}).get('generated_position', current['position'])
        updated = copy.deepcopy(current)
        updated['position'] = (np.asarray(position) + np.asarray(current['position']) - np.asarray(previous)).tolist()
        updated['room_authoring'] = generated['room_authoring']
        proposal['lights'][index] = updated
    return eid


def execute_chunk(chunk, source, root):
    """Execute one planned chunk against the current, possibly edited source."""
    if not isinstance(chunk, dict) or not isinstance(chunk.get('payload'), dict):
        raise ValueError('Room chunk requires a planned payload')
    payload = chunk['payload']; config = payload.get('config'); stage = payload.get('stage')
    if not isinstance(config, dict) or stage not in {'blockout', 'structure', 'detail'}:
        raise ValueError('Unknown room chunk stage')
    proposal = copy.deepcopy(source)
    material_ids = _materials(proposal, config)
    previous = {e['id']: digest(e) for e in source.get('entities', [])}
    edited = []
    for entity in source.get('entities', []):
        meta = entity.get('params', {}).get('room_authoring', {})
        if meta.get('schema') == SCHEMA and entity.get('geometry', {}).get('artifact_sha256') != meta.get('baseline_artifact_sha256'):
            edited.append(entity['id'])
    cloth = None
    if stage == 'blockout':
        changes = _blockout(proposal, config, root)
    elif stage == 'structure':
        changes = _structure(proposal, config, root)
    else:
        changes, cloth = _detail(proposal, config, root)
    light_id = _light(proposal, config)
    validate_source(proposal)
    preserved = [e['id'] for e in proposal['entities'] if e['id'] in previous and digest(e) == previous[e['id']]]
    geometry = [{'entity_id': e['id'], 'kind': e['kind'], 'geometry': copy.deepcopy(e.get('geometry', {}))}
                for e in proposal['entities'] if e['id'] in changes]
    r = config['room']
    camera = {'position': [r['width_m'] * .35, -r['depth_m'] * .32, 1.65],
              'target': [0, .55, 1.1], 'fov': 66}
    room_matrix = scene_transforms(proposal)[0][config['prefix'] + '-floor']
    for key in ('position', 'target'):
        camera[key] = (room_matrix @ np.array(camera[key] + [1]))[:3].tolist()
    return {'source': proposal, 'material_ids': material_ids, 'owned_light_ids': [light_id],
            'measurements': {'schema': SCHEMA, 'stage': stage, 'changed_entity_ids': changes,
                             'preserved_entity_ids': preserved, 'preserved_edit_ids': sorted(set(edited) & set(preserved)),
                             'curtain_refinement': cloth, 'compiled_geometry': geometry, 'suggested_camera': camera,
                             'scope': 'Editable retained geometry and staged source preservation; final visual quality is not assessed'}}

"""Constraint-produced functional rooms, observed plans and native portal checks."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from collections import deque
from pathlib import Path

import numpy as np


def _id(*items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]


def _rect(value):
    a = np.asarray(value, dtype=float)
    if a.shape != (4,) or not np.isfinite(a).all() or min(a[2:]) <= 0:
        raise ValueError('Room rectangle requires finite x, y and positive width, height')
    return a


def _overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > .0000001 and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > .0000001


def _shared(a, b):
    for axis in (0, 1):
        other = 1 - axis
        for end_a, end_b in ((a[axis] + a[axis + 2], b[axis]), (a[axis], b[axis] + b[axis + 2])):
            if abs(end_a - end_b) < .000001:
                lo = max(a[other], b[other]); hi = min(a[other] + a[other + 2], b[other] + b[other + 2])
                if hi > lo + .000001:
                    return {'axis': other, 'constant': float((end_a + end_b) / 2), 'start': float(lo), 'end': float(hi)}
    return None


def solve_rooms(programme, *, bounds=None, adjacency=None, door_width_m=.9,
                wall_thickness_m=.15, max_states=50000, fixed=None):
    """Backtrack metric rectangles with real boundary adjacency and non-overlap."""
    if not programme or len(programme) > 64 or type(max_states) is not int or max_states < 1:
        raise ValueError('Room programme requires 1..64 rooms and a positive search budget')
    requirements = []; seen = set(); area = 0.
    for item in programme:
        rid = item.get('id')
        if not isinstance(rid, str) or not rid or rid in seen:
            raise ValueError('Room IDs must be unique nonempty strings')
        seen.add(rid)
        if 'size' in item:
            w, h = np.asarray(item['size'], dtype=float)
        else:
            target = float(item.get('area_m2', 12)); aspect = float(item.get('aspect_ratio', 1.2))
            if min(target, aspect) <= 0:
                raise ValueError('Room area and aspect ratio must be positive')
            w = math.sqrt(target * aspect); h = target / w
        if not np.isfinite([w, h]).all() or min(w, h) <= wall_thickness_m + door_width_m:
            raise ValueError('Room is too small for its declared doorway and wall thickness')
        if 'min_area_m2' in item and w * h < item['min_area_m2'] - .000001 or 'max_area_m2' in item and w * h > item['max_area_m2'] + .000001:
            raise ValueError('Room dimensions violate its declared area bounds')
        requirements.append({**copy.deepcopy(item), 'size': [float(w), float(h)]}); area += w * h
    if bounds is None:
        # This is a documented creative site reserve, not an inferred dimension.
        width = max(math.sqrt(area) * 1.35, max(r['size'][0] for r in requirements))
        height = max(area / width * 1.8, max(r['size'][1] for r in requirements))
        bounds = [0, 0, width, height]
    bounds = _rect(bounds); required = set()
    for pair in adjacency or []:
        a, b = pair if isinstance(pair, (list, tuple)) else (pair['a'], pair['b'])
        if a == b or a not in seen or b not in seen:
            raise ValueError('Adjacency must reference two distinct programme rooms')
        required.add(tuple(sorted((a, b))))
    order = sorted(requirements, key=lambda r: (-sum(r['id'] in e for e in required), -np.prod(r['size']), r['id']))
    fixed = fixed or {}; placements = {}; states = 0; minimum_interface = door_width_m + 2 * wall_thickness_m
    anchors = []
    for axis in (0, 1):
        reachable = {0.}
        for item in requirements:
            lengths = item['size'] if item.get('allow_rotation', True) else [item['size'][axis]]
            additions = {round(x + length, 7) for x in reachable for length in lengths if x + length <= bounds[axis + 2] + .000001}
            reachable.update(additions)
            if len(reachable) > 512:
                # Finite candidate reserve; exhausting it remains a budget result.
                reachable = set(sorted(reachable)[:512])
        anchors.append(reachable)
    for rid, rect in fixed.items():
        if rid not in seen:
            raise ValueError('Fixed placement references an unknown room')
        placements[rid] = _rect(rect)
    def valid(rid, rectangle):
        if rectangle[0] < bounds[0] - .000001 or rectangle[1] < bounds[1] - .000001 or rectangle[0] + rectangle[2] > bounds[0] + bounds[2] + .000001 or rectangle[1] + rectangle[3] > bounds[1] + bounds[3] + .000001:
            return False
        for other, candidate in placements.items():
            if other == rid:
                continue
            if _overlap(rectangle, candidate):
                return False
            if tuple(sorted((rid, other))) in required:
                edge = _shared(rectangle, candidate)
                if edge is None or edge['end'] - edge['start'] < minimum_interface:
                    return False
        return True
    for rid, rectangle in placements.items():
        if not valid(rid, rectangle):
            return {'status': 'unsolved', 'reason': 'Fixed rooms violate bounds, overlap or required boundary access', 'states': 0}
    def connected():
        graph = {rid: set() for rid in placements}
        for i, (rid, r) in enumerate(placements.items()):
            for oid, o in list(placements.items())[i + 1:]:
                edge = _shared(r, o)
                if edge and edge['end'] - edge['start'] >= minimum_interface:
                    graph[rid].add(oid); graph[oid].add(rid)
        reached = {next(iter(graph))}; queue = list(reached)
        for rid in queue:
            for other in graph[rid] - reached:
                reached.add(other); queue.append(other)
        return len(reached) == len(graph)
    def search(index):
        nonlocal states
        if states >= max_states:
            return False
        if index == len(order):
            return connected()
        item = order[index]; rid = item['id']
        if rid in placements:
            return search(index + 1)
        sizes = [item['size']]
        if item.get('allow_rotation', True) and abs(item['size'][0] - item['size'][1]) > .000001:
            sizes.append(item['size'][::-1])
        candidates = []
        for w, h in sizes:
            xs = {bounds[0] + x for x in anchors[0] if x + w <= bounds[2] + .000001}
            ys = {bounds[1] + y for y in anchors[1] if y + h <= bounds[3] + .000001}
            xs.add(bounds[0] + bounds[2] - w); ys.add(bounds[1] + bounds[3] - h)
            for r in placements.values():
                xs.update((r[0], r[0] + r[2], r[0] - w, r[0] + r[2] - w))
                ys.update((r[1], r[1] + r[3], r[1] - h, r[1] + r[3] - h))
            candidates.extend(np.array([x, y, w, h]) for y in sorted(ys) for x in sorted(xs))
        candidates.sort(key=lambda r: (r[1], r[0], r[2]))
        for r in candidates:
            states += 1
            if states > max_states:
                break
            if valid(rid, r):
                placements[rid] = r
                if search(index + 1):
                    return True
                placements.pop(rid)
        return False
    if not search(0):
        return {'status': 'budget' if states >= max_states else 'unsolved', 'states': states,
            'reason': 'No connected rectangle allocation satisfies the declared bounds, dimensions and door interfaces', 'bounds': bounds.tolist()}
    rooms = [{**item, 'rect': placements[item['id']].tolist()} for item in requirements]
    return {'status': 'solved', 'rooms': rooms, 'bounds': bounds.tolist(), 'states': states,
            'required_adjacency': [list(edge) for edge in sorted(required)], 'area_m2': area,
            'site_reserve_m2': float(bounds[2] * bounds[3] - area), 'method': 'metric rectangle CSP with actual shared-boundary doorway constraints'}


def _boundaries(rooms):
    lines = {}
    for room in rooms:
        x, y, w, h = room['rect']
        for axis, constant, lo, hi, side in [(0, y, x, x + w, 'south'), (0, y + h, x, x + w, 'north'),
                                           (1, x, y, y + h, 'west'), (1, x + w, y, y + h, 'east')]:
            lines.setdefault((axis, round(constant, 7)), []).append((lo, hi, room['id'], side))
    output = []
    for (axis, constant), intervals in sorted(lines.items()):
        cuts = sorted({round(t, 7) for lo, hi, _, _ in intervals for t in (lo, hi)})
        for start, end in zip(cuts, cuts[1:]):
            middle = (start + end) / 2; owners = [(rid, side) for lo, hi, rid, side in intervals if lo - .000001 < middle < hi + .000001]
            if owners:
                output.append({'axis': axis, 'constant': constant, 'start': start, 'end': end, 'owners': owners})
    return output


def _portals(rooms, edges, *, width, height, thickness, required=None, observed=None, entrances=None):
    by_id = {r['id']: r for r in rooms}; graph = {rid: [] for rid in by_id}; available = []
    for index, edge in enumerate(edges):
        if len(edge['owners']) == 2 and edge['end'] - edge['start'] >= width + 2 * thickness:
            a, b = sorted(r for r, _ in edge['owners']); available.append((a, b, index)); graph[a].append((b, index)); graph[b].append((a, index))
    selected = {}; required = {tuple(sorted(pair)) for pair in required or []}
    if observed is None:
        reached = {next(iter(by_id))}; queue = list(reached)
        for a in queue:
            for b, index in sorted(graph[a]):
                pair = tuple(sorted((a, b)))
                if b not in reached:
                    reached.add(b); queue.append(b); selected[index] = {'width_m': width, 'height_m': height}
                if pair in required:
                    selected[index] = {'width_m': width, 'height_m': height}
        if len(reached) != len(rooms) or required - {tuple(sorted(r for r, _ in edges[i]['owners'])) for i in selected}:
            raise ValueError('Room allocation has no feasible connected doorway graph')
        requests = entrances or [{'room_id': next(iter(by_id))}]
        for request in requests:
            choices = [(i, e) for i, e in enumerate(edges) if len(e['owners']) == 1 and e['owners'][0][0] == request['room_id']
                       and (not request.get('side') or request['side'] == e['owners'][0][1]) and e['end'] - e['start'] >= width + 2 * thickness]
            if not choices:
                raise ValueError('Requested entrance room lacks a feasible exterior interface')
            index, edge = max(choices, key=lambda x: (x[1]['end'] - x[1]['start'], -x[0])); selected[index] = {'width_m': request.get('width_m', width), 'height_m': height}
    else:
        for portal in observed:
            index = portal['boundary_index']; selected[index] = copy.deepcopy(portal)
    result = []
    for index, dimensions in sorted(selected.items()):
        edge = edges[index]; owners = sorted(r for r, _ in edge['owners']); position = float(dimensions.get('along', (edge['start'] + edge['end']) / 2))
        opening_width = float(dimensions.get('width_m', width)); opening_height = float(dimensions.get('height_m', height))
        if min(opening_width, opening_height) <= 0 or position - opening_width / 2 < edge['start'] + thickness - .000001 or position + opening_width / 2 > edge['end'] - thickness + .000001:
            raise ValueError('Portal does not fit the actual wall interface with its corner reserve')
        result.append({'id': 'portal_' + _id(owners, edge['axis'], len(result)), 'room_a': owners[0], 'room_b': owners[1] if len(owners) == 2 else None,
            'boundary_index': index, 'axis': edge['axis'], 'along': position, 'width_m': opening_width, 'height_m': opening_height,
            'provenance': dimensions.get('provenance', 'generated feasible interface')})
    return result


def build_layout(layout_id, rooms, *, bounds, floor_z=0., floor_id=None, wall_height_m=2.8,
                 wall_thickness_m=.15, floor_thickness_m=.15, door_width_m=.9,
                 door_height_m=2.1, adjacency=None, observed_portals=None, entrances=None,
                 actor_radius_m=.22, actor_height_m=1.75, provenance=None, add_site_ground=True):
    """Produce editable native floors and unique walls with real door holes."""
    if min(wall_thickness_m, floor_thickness_m, wall_height_m, actor_radius_m) <= 0 or actor_height_m < 2 * actor_radius_m:
        raise ValueError('Layout dimensions and actor clearance profile are invalid')
    if door_height_m > wall_height_m or door_width_m <= actor_radius_m * 2:
        raise ValueError('Door dimensions do not fit the wall and actor profile')
    rooms = copy.deepcopy(rooms); bounds = _rect(bounds).tolist(); floor_id = floor_id or layout_id + ':floor:0'
    for room in rooms:
        room['rect'] = _rect(room['rect']).tolist(); room['floor_id'] = floor_id; room['floor_z'] = floor_z
        x, y, w, h = room['rect']
        if x < bounds[0] - .000001 or y < bounds[1] - .000001 or x + w > bounds[0] + bounds[2] + .000001 or y + h > bounds[1] + bounds[3] + .000001:
            raise ValueError('Room region exceeds its parent allocation')
    for i, room in enumerate(rooms):
        if any(_overlap(room['rect'], r['rect']) for r in rooms[i + 1:]):
            raise ValueError('Room regions overlap')
    boundaries = _boundaries(rooms); portals = _portals(rooms, boundaries, width=door_width_m, height=door_height_m,
        thickness=wall_thickness_m, required=adjacency, observed=observed_portals, entrances=entrances)
    entities = []; lookup = {r['id']: r for r in rooms}
    def entity(eid, kind, position, params, rotation=None, material='default'):
        value = {'id': eid, 'kind': kind, 'name': eid, 'position': position, 'rotation': rotation or [0, 0, 0],
            'scale': [1, 1, 1], 'visible': True, 'material': material, 'params': params, 'tags': ['space:' + layout_id]}
        entities.append(value); return value
    if add_site_ground:
        x, y, w, h = bounds; apron = max(1., actor_radius_m * 3 + wall_thickness_m)
        ground = entity(layout_id + ':site:ground', 'box', [x + w / 2, y + h / 2, floor_z - floor_thickness_m / 2],
            {'size': [w + 2 * apron, h + 2 * apron, floor_thickness_m]})
        ground['tags'].append('walk_support')
    for room in rooms:
        x, y, w, h = room['rect']; eid = layout_id + ':floor:' + room['id']; room['floor_entity_id'] = eid; room['wall_entity_ids'] = []
        floor = entity(eid, 'box', [x + w / 2, y + h / 2, floor_z - floor_thickness_m / 2], {'size': [w, h, floor_thickness_m]}, material=room.get('floor_material', 'default'))
        floor['tags'].append('walk_support')
    counter = {}
    for index, edge in enumerate(boundaries):
        owners = sorted(r for r, _ in edge['owners']); key = (tuple(owners), edge['axis']); ordinal = counter.get(key, 0); counter[key] = ordinal + 1
        eid = layout_id + ':wall:' + _id(owners, edge['axis'], ordinal); edge['entity_id'] = eid; length = edge['end'] - edge['start']; middle = (edge['end'] + edge['start']) / 2
        pos = [middle, edge['constant'], floor_z] if edge['axis'] == 0 else [edge['constant'], middle, floor_z]
        openings = []
        for portal in portals:
            if portal['boundary_index'] != index:
                continue
            portal['wall_entity_id'] = eid; portal['center'] = [portal['along'], edge['constant'], floor_z] if edge['axis'] == 0 else [edge['constant'], portal['along'], floor_z]
            openings.append({'id': portal['id'], 'kind': 'door', 'width': portal['width_m'], 'height': portal['height_m'], 'x': portal['along'] - middle, 'z': 0})
        entity(eid, 'wall', pos, {'width': length, 'height': wall_height_m, 'thickness': wall_thickness_m, 'openings': openings}, [0, 0, 90 if edge['axis'] else 0])
        for owner in owners:
            lookup[owner]['wall_entity_ids'].append(eid)
    hierarchy = {'site': {'id': layout_id + ':site', 'bounds': bounds, 'regions': [layout_id + ':region']},
        'regions': [{'id': layout_id + ':region', 'parent': layout_id + ':site', 'buildings': [layout_id + ':building']}],
        'buildings': [{'id': layout_id + ':building', 'parent': layout_id + ':region', 'floors': [floor_id]}],
        'floors': [{'id': floor_id, 'parent': layout_id + ':building', 'z': floor_z, 'rooms': list(lookup)}]}
    layout = {'schema': 'imaginery.space.v1', 'id': layout_id, 'rooms': rooms, 'portals': portals, 'boundaries': boundaries,
        'entity_ids': [e['id'] for e in entities], 'hierarchy': hierarchy, 'bounds': bounds,
        'constraints': {'wall_height_m': wall_height_m, 'wall_thickness_m': wall_thickness_m, 'floor_thickness_m': floor_thickness_m,
            'door_width_m': door_width_m, 'door_height_m': door_height_m, 'actor_radius_m': actor_radius_m, 'actor_height_m': actor_height_m,
            'required_adjacency': adjacency or [], 'floor_z': floor_z}, 'provenance': provenance or {'mode': 'structured_programme'}}
    return {'layout': layout, 'entities': entities}


def build_site(layout_id, buildings, *, site_bounds=None, road_width_m=4., building_gap_m=2.,
               floor_height_m=3.1, ramp_slope=.2, **options):
    """Allocate real building/floor/room hierarchies around a connected frontage.

    Upper floors receive separate exterior ramp lanes and landings, reserving
    their metric length and width at the site level before child publication.
    """
    if not buildings or len(buildings) > 32 or min(road_width_m, building_gap_m, floor_height_m, ramp_slope) <= 0 or ramp_slope > .3:
        raise ValueError('Site programme or road, separation, floor and ramp dimensions are outside this allocator domain')
    specs = []; seen = set(); max_rise = 0.; radius = options.get('actor_radius_m', .22); wall = options.get('wall_thickness_m', .15)
    door = options.get('door_width_m', .9); ramp_width = max(door + 2 * radius, radius * 4 + .2); landing = max(.8, radius * 3 + wall)
    for building in buildings:
        bid = building.get('id')
        if not isinstance(bid, str) or not bid or bid in seen:
            raise ValueError('Building IDs must be unique nonempty strings')
        seen.add(bid); floors = building.get('floors')
        if floors is None:
            count = building.get('floor_count', 1)
            if type(count) is not int or not 1 <= count <= 12:
                raise ValueError('Building floor_count must be 1..12')
            floors = [{'programme': building['programme'], 'adjacency': building.get('adjacency', [])} for _ in range(count)]
        if not floors:
            raise ValueError('A building must contain at least one floor programme')
        solutions = []; shared_bounds = building.get('bounds')
        if shared_bounds is None and building.get('size'):
            shared_bounds = [0, 0, *building['size']]
        for i, floor in enumerate(floors):
            solved = solve_rooms(floor['programme'], bounds=floor.get('bounds', shared_bounds), adjacency=floor.get('adjacency'),
                door_width_m=door, wall_thickness_m=wall, max_states=building.get('max_states', 50000))
            if solved['status'] != 'solved':
                raise ValueError('Building ' + bid + ' floor ' + str(i) + ' has no feasible room allocation: ' + solved['reason'])
            if shared_bounds is None:
                shared_bounds = solved['bounds']
            solutions.append(solved)
        width = max(s['bounds'][2] for s in solutions); depth = max(s['bounds'][3] for s in solutions)
        if len(solutions) > 1 and width < len(solutions) * (ramp_width + .1):
            raise ValueError('Building frontage cannot fit independent floor access lanes; enlarge parent allocation')
        max_rise = max(max_rise, (len(solutions) - 1) * floor_height_m)
        specs.append({'id': bid, 'solutions': solutions, 'width': width, 'depth': depth})
    run_reserve = max_rise / ramp_slope; required_width = sum(s['width'] for s in specs) + building_gap_m * (len(specs) + 1)
    required_depth = road_width_m + run_reserve + landing + building_gap_m * 2 + max(s['depth'] for s in specs)
    bounds = _rect(site_bounds or [0, 0, required_width, required_depth])
    if bounds[2] < required_width - .000001 or bounds[3] < required_depth - .000001:
        raise ValueError('Site parent reserve cannot fit road, building footprints and actual ramp access geometry')
    road_y = bounds[1] + road_width_m / 2; building_y = bounds[1] + road_width_m + run_reserve + landing + building_gap_m
    cursor = bounds[0] + building_gap_m; entities = []; rooms = []; portals = []; boundaries = []; floor_records = []; building_records = []; parcel_records = []
    material = options.get('material', 'default'); thickness = options.get('floor_thickness_m', .15)
    ground = {'id': layout_id + ':site:ground', 'kind': 'box', 'name': 'Site and street support',
        'position': [bounds[0] + bounds[2] / 2, bounds[1] + bounds[3] / 2, -thickness / 2], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'visible': True, 'material': material, 'params': {'size': [bounds[2], bounds[3], thickness]}, 'tags': ['space:' + layout_id, 'walk_support']}
    entities.append(ground)
    def box(eid, center, size):
        value = {**copy.deepcopy(ground), 'id': eid, 'name': eid, 'position': center, 'params': {'size': size}}; entities.append(value); return value
    for spec in specs:
        bid = layout_id + ':building:' + spec['id']; parcel = layout_id + ':parcel:' + spec['id']; owned_floors = []
        footprint = [float(cursor), float(building_y), spec['width'], spec['depth']]
        for level, solved in enumerate(spec['solutions']):
            fid = bid + ':floor:' + str(level); owned_floors.append(fid); local = copy.deepcopy(solved['rooms']); ids = {}
            for room in local:
                original = room['id']; room['id'] = fid + ':' + original; ids[original] = room['id']
                room['programme_id'] = original; room['building_programme_id'] = spec['id']; room['floor_index'] = level
                room['rect'][0] += cursor - solved['bounds'][0]; room['rect'][1] += building_y - solved['bounds'][1]
            available = [r for r in local if abs(r['rect'][1] - building_y) < .000001]
            lane_x = cursor + spec['width'] * (level + .5) / len(spec['solutions'])
            fit = [(r, max(r['rect'][0] + door / 2 + wall, min(lane_x, r['rect'][0] + r['rect'][2] - door / 2 - wall))) for r in available if r['rect'][2] >= door + 2 * wall]
            if not fit:
                raise ValueError('Floor has no real south boundary for its allocated street/ramp interface')
            entry_room, entry_x = min(fit, key=lambda item: abs(item[1] - lane_x))
            if abs(entry_x - lane_x) > max(.05, (spec['width'] / len(spec['solutions']) - ramp_width) / 2):
                raise ValueError('Child floor portal conflicts with its parent access lane allocation')
            adjacency = [[ids[a], ids[b]] for a, b in solved['required_adjacency']]
            allowed = {k: v for k, v in options.items() if k in ('wall_height_m', 'wall_thickness_m', 'floor_thickness_m', 'door_width_m', 'door_height_m', 'actor_radius_m', 'actor_height_m')}
            if allowed.get('wall_height_m', 2.8) + thickness > floor_height_m:
                raise ValueError('Floor height does not reserve the wall and slab volume')
            child = build_layout(fid, local, bounds=footprint, floor_z=level * floor_height_m, floor_id=fid,
                adjacency=adjacency, entrances=[{'room_id': entry_room['id'], 'side': 'south'}], add_site_ground=False, **allowed)
            external = next(p for p in child['layout']['portals'] if p['room_b'] is None)
            wall_entity = next(e for e in child['entities'] if e['id'] == external['wall_entity_id'])
            external['along'] = float(entry_x); external['center'][0] = float(entry_x)
            opening = next(o for o in wall_entity['params']['openings'] if o['id'] == external['id']); opening['x'] = float(entry_x - wall_entity['position'][0])
            elevation = level * floor_height_m; checks = []
            if level:
                ramp_end = building_y - landing; ramp_start = ramp_end - elevation / ramp_slope
                box(fid + ':landing', [float(entry_x), float(building_y - landing / 2), elevation - thickness / 2], [ramp_width, landing, thickness])
                x0, x1 = entry_x - ramp_width / 2, entry_x + ramp_width / 2
                bottom = [[x0, ramp_start, -thickness], [x1, ramp_start, -thickness], [x1, ramp_end, elevation - thickness], [x0, ramp_end, elevation - thickness]]
                top = [[x0, ramp_start, 0], [x1, ramp_start, 0], [x1, ramp_end, elevation], [x0, ramp_end, elevation]]
                faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
                ramp = {**copy.deepcopy(ground), 'id': fid + ':ramp', 'name': 'Reserved floor access ramp', 'kind': 'mesh', 'position': [0, 0, 0],
                    'params': {'source_mesh': {'vertices': bottom + top, 'faces': faces}}}; entities.append(ramp)
                external['outside_route_points'] = [[float(entry_x), float(ramp_end), elevation + .015], [float(entry_x), float(ramp_start), .015],
                    [float(entry_x), float(road_y), .003], [float(bounds[0] + bounds[2] / 2), float(road_y), .003]]
                external['vertical_access'] = {'kind': 'native_ramp_and_landing', 'ramp_entity_id': ramp['id'], 'landing_entity_id': fid + ':landing',
                    'rise_m': elevation, 'run_m': elevation / ramp_slope, 'slope': ramp_slope, 'width_m': ramp_width}
            else:
                external['outside_route_points'] = [[float(entry_x), float(road_y), .003], [float(bounds[0] + bounds[2] / 2), float(road_y), .003]]
            rooms.extend(child['layout']['rooms']); portals.extend(child['layout']['portals']); boundaries.extend(child['layout']['boundaries']); entities.extend(child['entities'])
            floor_records.append({'id': fid, 'parent': bid, 'z': elevation, 'rooms': [r['id'] for r in local], 'entrance_portal_id': external['id'],
                'room_count': len(local), 'room_area_m2': sum(r['rect'][2] * r['rect'][3] for r in local), 'allocation': solved['method']})
        parcel_records.append({'id': parcel, 'parent': layout_id + ':region', 'rect': footprint, 'building_id': bid})
        building_records.append({'id': bid, 'parent': parcel, 'rect': footprint, 'floors': owned_floors}); cursor += spec['width'] + building_gap_m
    hierarchy = {'site': {'id': layout_id + ':site', 'bounds': bounds.tolist(), 'regions': [layout_id + ':region'], 'street_width_m': road_width_m,
        'street_center_y': road_y, 'reserved_ramp_run_m': run_reserve, 'required_footprint': [required_width, required_depth]},
        'regions': [{'id': layout_id + ':region', 'parent': layout_id + ':site', 'parcels': [p['id'] for p in parcel_records]}],
        'parcels': parcel_records, 'buildings': building_records, 'floors': floor_records}
    layout = {'schema': 'imaginery.space.v1', 'id': layout_id, 'rooms': rooms, 'portals': portals, 'boundaries': boundaries,
        'bounds': bounds.tolist(), 'hierarchy': hierarchy, 'entity_ids': [e['id'] for e in entities],
        'constraints': {'actor_radius_m': radius, 'actor_height_m': options.get('actor_height_m', 1.75), 'wall_thickness_m': wall,
            'door_width_m': door, 'door_height_m': options.get('door_height_m', 2.1), 'floor_thickness_m': thickness,
            'wall_height_m': options.get('wall_height_m', 2.8), 'required_adjacency': [], 'floor_z': 0.},
        'provenance': {'mode': 'hierarchical_structured_programme', 'buildings': copy.deepcopy(buildings),
            'allocation_options': {'site_bounds': None if site_bounds is None else list(site_bounds), 'road_width_m': road_width_m, 'building_gap_m': building_gap_m,
                'floor_height_m': floor_height_m, 'ramp_slope': ramp_slope, **options},
            'parent_reserve_method': 'frontage, road and actual height-over-slope access reserve before floor publication'}}
    base_z = float(options.get('floor_z', 0.))
    if not math.isfinite(base_z):
        raise ValueError('Site base elevation must be finite')
    if base_z:
        for entity in entities: entity['position'][2] += base_z
        for room in rooms: room['floor_z'] += base_z
        for floor in floor_records: floor['z'] += base_z
        for portal in portals:
            portal['center'][2] += base_z
            for point in portal.get('outside_route_points', []): point[2] += base_z
        layout['constraints']['floor_z'] = base_z
    return {'layout': layout, 'entities': entities}


def _edit_portals(product, changes):
    layout = product['layout']; by_id = {p['id']: p for p in layout['portals']}; entities = {e['id']: e for e in product['entities']}
    if set(changes) - set(by_id):
        raise ValueError('Spatial edit references a missing portal')
    for pid, edit in changes.items():
        if set(edit) - {'width_m', 'height_m', 'along'}:
            raise ValueError('Portal edit accepts width_m, height_m and along coordinates')
        portal = by_id[pid]; wall = entities[portal['wall_entity_id']]; old_along = portal['along']; portal.update(edit)
        width, height, along = float(portal['width_m']), float(portal['height_m']), float(portal['along']); midpoint = wall['position'][portal['axis']]
        reserve = layout['constraints']['wall_thickness_m']
        if not np.isfinite([width, height, along]).all() or min(width, height) <= 0 or height > wall['params']['height'] or abs(along - midpoint) + width / 2 + reserve > wall['params']['width'] / 2 + .000001:
            raise ValueError('Edited portal exceeds its actual wall dimensions and corner reserve')
        opening = next(o for o in wall['params']['openings'] if o['id'] == pid); opening.update(width=width, height=height, x=along - midpoint)
        delta = along - old_along; axis = portal['axis']; portal['center'][axis] += delta
        for point in portal.get('outside_route_points', [])[:-1]:
            point[axis] += delta
        if portal.get('vertical_access'):
            link = portal['vertical_access']; entities[link['landing_entity_id']]['position'][axis] += delta
            ramp = entities[link['ramp_entity_id']]
            for vertex in ramp['params']['source_mesh']['vertices']:
                vertex[axis] += delta


def measure_connectivity(snapshot, layout, project_dir):
    """Check generated graph edges by actual capsule sweeps through native holes."""
    from .physics import CollisionWorld, entity_meshes, scene_transforms
    world = CollisionWorld(snapshot, project_dir); rooms = {r['id']: r for r in layout['rooms']}; profile = layout['constraints']
    radius, height = profile['actor_radius_m'], profile['actor_height_m']; thickness = profile['wall_thickness_m']; checks = []; graph = {rid: [] for rid in rooms}; graph['outside'] = []
    epsilon = .003
    transforms, visibility = scene_transforms(snapshot); support = []
    for entity in snapshot['entities']:
        if 'walk_support' not in entity.get('tags', []) or not visibility[entity['id']]:
            continue
        meshes, missing = entity_meshes(entity, project_dir)
        if missing:
            continue
        matrix = transforms[entity['id']]
        for mesh in meshes:
            vertices = np.asarray(mesh['vertices']) @ matrix[:3, :3].T + matrix[:3, 3]; triangles = vertices[mesh['faces']]
            normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
            support.extend(triangles[normals[:, 2] > .000000001])
    support = np.asarray(support)
    def supported(point):
        if not len(support):
            return False
        a = support[:, 0, :2]; u = support[:, 1, :2] - a; v = support[:, 2, :2] - a; q = np.asarray(point)[:2] - a
        det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]; safe = np.where(abs(det) > .000000001, det, 1.)
        s = (q[:, 0] * v[:, 1] - q[:, 1] * v[:, 0]) / safe; t = (u[:, 0] * q[:, 1] - u[:, 1] * q[:, 0]) / safe
        z = support[:, 0, 2] * (1 - s - t) + support[:, 1, 2] * s + support[:, 2, 2] * t
        return bool(np.any((abs(det) > .000000001) & (s >= -.000001) & (t >= -.000001) & (s + t <= 1.000001) & (z <= point[2] + .000001) & (point[2] - z <= .04)))
    for portal in layout['portals']:
        center = np.asarray(portal['center'], dtype=float); axis = 1 - portal['axis']; a, b = portal['room_a'], portal['room_b']; room = rooms[a]
        x, y, w, h = room['rect']; middle_a = np.array([x + w / 2, y + h / 2, room['floor_z'] + epsilon])
        sign_a = np.sign(middle_a[axis] - center[axis]); normal = np.eye(3)[axis]; approach = radius + thickness + .05
        first = center + normal * sign_a * approach; first[2] += epsilon
        last = center - normal * sign_a * approach; last[2] += epsilon
        points = [middle_a, first, last]
        if b:
            x, y, w, h = rooms[b]['rect']; points.append(np.array([x + w / 2, y + h / 2, rooms[b]['floor_z'] + epsilon]))
        elif portal.get('outside_route_points'):
            points.extend(np.asarray(p, dtype=float) for p in portal['outside_route_points'])
        blocked = []; sample_count = 0; unsupported = []
        for start, end in zip(points, points[1:]):
            measurement = world.sweep_capsule(start, end, radius=radius, height=height, max_step=min(.025, radius / 3))
            sample_count += measurement['steps']
            if measurement['blocked']:
                blocked.extend(measurement['hits']); break
            samples = max(1, math.ceil(np.linalg.norm(end - start) / .025))
            for t in np.linspace(0, 1, samples + 1):
                point = start * (1 - t) + end * t
                if not supported(point):
                    unsupported.append(point.tolist()); break
            if unsupported:
                break
        passed = not blocked and not unsupported and world.coverage['complete']
        checks.append({'portal_id': portal['id'], 'status': 'pass' if passed else 'blocked' if blocked else 'unknown',
            'from_room': a, 'to_room': b, 'path': [p.tolist() for p in points], 'samples': sample_count, 'hits': blocked,
            'unsupported_samples': unsupported, 'method': 'native compiled triangle BVHs, support triangles and bounded capsule sweeps'})
        if passed:
            target = b or 'outside'; graph[a].append(target); graph[target].append(a)
    reached = {'outside'}; queue = ['outside']
    for current in queue:
        for nxt in graph[current]:
            if nxt not in reached:
                reached.add(nxt); queue.append(nxt)
    missing = sorted(set(rooms) - reached)
    return {'status': 'pass' if not missing and all(c['status'] == 'pass' for c in checks) and world.coverage['complete'] else 'fail',
        'unreachable_rooms': missing, 'portal_checks': checks, 'room_count': len(rooms), 'reachable_room_count': len(rooms) - len(missing),
        'collider_coverage': world.coverage, 'source_revision': snapshot['revision'], 'clearance_profile': {'radius_m': radius, 'height_m': height}}


def infer_floorplan(image, *, meters_per_pixel=None, calibration=None, wall_threshold=160,
                    max_door_gap_px=30, min_room_area_px=200, min_line_length_px=12):
    """Extract metric room and doorway hypotheses from actual raster wall evidence."""
    import cv2
    from PIL import Image
    from scipy import ndimage
    path = Path(image); grayscale = np.asarray(Image.open(path).convert('L')); ink = (grayscale < int(wall_threshold)).astype(np.uint8)
    if calibration is not None:
        pair = np.asarray(calibration['pixels'], dtype=float); distance = float(calibration['distance_m'])
        if pair.shape != (2, 2) or not np.isfinite(pair).all() or distance <= 0 or np.linalg.norm(pair[1] - pair[0]) == 0:
            raise ValueError('Floorplan calibration requires two distinct pixel points and positive metric distance')
        meters_per_pixel = distance / np.linalg.norm(pair[1] - pair[0]); scale_basis = {'kind': 'supplied_distance_calibration', **calibration}
    elif meters_per_pixel is not None:
        scale_basis = {'kind': 'supplied_metric_scale', 'meters_per_pixel': meters_per_pixel}
    else:
        raise ValueError('Observed floorplan requires a metric scale or distance calibration before a metric scene can be committed')
    scale = float(meters_per_pixel)
    if not math.isfinite(scale) or scale <= 0 or max_door_gap_px < 1 or min_line_length_px < 2:
        raise ValueError('Floorplan scale and extraction dimensions must be positive')
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, min_line_length_px), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((min_line_length_px, 1), np.uint8))
    walls = np.maximum(horizontal, vertical)
    closed = np.maximum(cv2.morphologyEx(horizontal, cv2.MORPH_CLOSE, np.ones((1, max_door_gap_px + 1), np.uint8)),
                        cv2.morphologyEx(vertical, cv2.MORPH_CLOSE, np.ones((max_door_gap_px + 1, 1), np.uint8)))
    labels, count = ndimage.label(closed == 0); border = set(np.unique(np.r_[labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    candidates = []
    for label in range(1, count + 1):
        if label in border:
            continue
        ys, xs = np.where(labels == label)
        if len(xs) < min_room_area_px:
            continue
        box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]; fill = len(xs) / ((box[2] - box[0]) * (box[3] - box[1]))
        if fill < .94:
            raise ValueError('Observed room is outside the rectangular floorplan inference domain; preserve its unresolved polygon instead of filling the bounding box')
        candidates.append({'pixel_box': box, 'pixel_area': int(len(xs)), 'rectangular_coverage': fill})
    if not candidates:
        raise ValueError('No closed interior room regions were recovered from the raw plan')
    # Use actual wall run widths to place room borders on shared center lines.
    thickness_samples = []
    for item in candidates:
        x0, y0, x1, y1 = item['pixel_box']
        for axis, constant, lo, hi in [(0, y0, x0, x1), (0, y1 - 1, x0, x1), (1, x0, y0, y1), (1, x1 - 1, y0, y1)]:
            mid = (lo + hi) // 2; probe = walls[:, mid] if axis == 0 else walls[mid, :]
            near = np.flatnonzero(probe[max(0, constant - max_door_gap_px):min(len(probe), constant + max_door_gap_px + 1)]) + max(0, constant - max_door_gap_px)
            if not len(near):
                continue
            nearest = near[np.argmin(abs(near - constant))]; a = b = int(nearest)
            while a > 0 and probe[a - 1]: a -= 1
            while b + 1 < len(probe) and probe[b + 1]: b += 1
            thickness_samples.append(b - a + 1)
    thickness_px = max(1., float(np.median(thickness_samples))) if thickness_samples else 1.
    rooms = []; pixel_height = grayscale.shape[0]
    for index, item in enumerate(sorted(candidates, key=lambda x: (x['pixel_box'][1], x['pixel_box'][0]))):
        x0, y0, x1, y1 = item['pixel_box']; half = thickness_px / 2
        rect = [(x0 - half) * scale, (pixel_height - y1 - half) * scale, (x1 - x0 + thickness_px) * scale, (y1 - y0 + thickness_px) * scale]
        rooms.append({'id': 'room_' + str(index + 1), 'rect': rect, 'source_region': item})
    boundaries = _boundaries(rooms); portals = []
    for index, edge in enumerate(boundaries):
        lo = int(round(edge['start'] / scale)); hi = int(round(edge['end'] / scale)); constant = int(round(edge['constant'] / scale))
        if edge['axis'] == 0:
            row = pixel_height - constant; strip = walls[max(0, row - int(thickness_px)):min(pixel_height, row + int(thickness_px) + 1), max(0, lo):min(walls.shape[1], hi)]
            occupied = np.any(strip, axis=0)
        else:
            col = constant; strip = walls[max(0, pixel_height - hi):min(pixel_height, pixel_height - lo), max(0, col - int(thickness_px)):min(walls.shape[1], col + int(thickness_px) + 1)]
            occupied = np.any(strip, axis=1)[::-1]
        vacant = ~occupied; starts = np.flatnonzero(np.diff(np.r_[False, vacant, False].astype(int)) == 1); ends = np.flatnonzero(np.diff(np.r_[False, vacant, False].astype(int)) == -1)
        for start, end in zip(starts, ends):
            if end - start < 3 or end - start > max_door_gap_px + 1 or start < thickness_px or end > len(vacant) - thickness_px:
                continue
            portals.append({'boundary_index': index, 'along': (lo + (start + end) / 2) * scale, 'width_m': (end - start) * scale,
                'provenance': {'kind': 'observed_wall_gap', 'pixel_interval': [int(lo + start), int(lo + end)], 'source_image_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}})
    bounds = [min(r['rect'][0] for r in rooms), min(r['rect'][1] for r in rooms), 0, 0]
    bounds[2] = max(r['rect'][0] + r['rect'][2] for r in rooms) - bounds[0]; bounds[3] = max(r['rect'][1] + r['rect'][3] for r in rooms) - bounds[1]
    return {'rooms': rooms, 'observed_portals': portals, 'bounds': bounds, 'wall_thickness_m': thickness_px * scale,
        'provenance': {'mode': 'raw_floorplan_inference', 'image_path': str(path.resolve()), 'image_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'scale': scale_basis, 'wall_threshold': wall_threshold, 'max_door_gap_px': max_door_gap_px,
            'room_extraction': 'morphological orthogonal wall runs, bounded gap closure and interior connected regions',
            'uncertainty': 'wall-gap candidates do not infer door swing, glazing, labels, stories or hidden structure'}}


def dispatch_space(service, name, args):
    from .snapshot import prepare_snapshot
    from .store import RevisionConflict
    source = service.store.snapshot(); revision = source['revision']
    if args.get('expected_revision', revision) != revision:
        raise RevisionConflict('Spatial operation has a stale source revision')
    layout_id = args.get('layout_id', 'layout'); old = source.get('spaces', {}).get(layout_id)
    options = {key: args[key] for key in ('floor_z', 'floor_id', 'wall_height_m', 'wall_thickness_m', 'floor_thickness_m', 'door_width_m', 'door_height_m', 'actor_radius_m', 'actor_height_m', 'entrances') if key in args}
    if name == 'space.generate':
        if args.get('buildings'):
            product = build_site(layout_id, args['buildings'], **{k: args[k] for k in ('site_bounds', 'road_width_m', 'building_gap_m', 'floor_height_m', 'ramp_slope') if k in args}, **options)
        else:
            solved = solve_rooms(args['programme'], bounds=args.get('bounds'), adjacency=args.get('adjacency'),
                door_width_m=args.get('door_width_m', .9), wall_thickness_m=args.get('wall_thickness_m', .15), max_states=args.get('max_states', 50000), fixed=args.get('fixed'))
            if solved['status'] != 'solved':
                return {**solved, 'committed': False, 'revision': revision}
            product = build_layout(layout_id, solved['rooms'], bounds=solved['bounds'], adjacency=solved['required_adjacency'],
                provenance={'mode': 'structured_programme', 'solver': {k: v for k, v in solved.items() if k != 'rooms'}, 'programme': copy.deepcopy(args['programme'])}, **options)
    elif name == 'space.from_floorplan':
        image = Path(args['image']); image = image if image.is_absolute() else service.store.project_dir / image
        inferred = infer_floorplan(image, **{k: args[k] for k in ('meters_per_pixel', 'calibration', 'wall_threshold', 'max_door_gap_px', 'min_room_area_px', 'min_line_length_px') if k in args})
        options.setdefault('wall_thickness_m', inferred['wall_thickness_m'])
        product = build_layout(layout_id, inferred['rooms'], bounds=inferred['bounds'], observed_portals=inferred['observed_portals'], provenance=inferred['provenance'], **options)
    elif name == 'space.edit':
        if old is None:
            raise ValueError('Spatial edit requires an existing editable layout')
        if old['provenance']['mode'] == 'hierarchical_structured_programme':
            changed_structure = any(k in args for k in ('buildings', 'rooms', 'site_bounds', 'road_width_m', 'building_gap_m', 'floor_height_m', 'ramp_slope')) or bool(options)
            if changed_structure:
                buildings = copy.deepcopy(args.get('buildings', old['provenance']['buildings'])); by_building = {b['id']: b for b in buildings}; old_rooms = {r['id']: r for r in old['rooms']}
                for rid, update in args.get('rooms', {}).items():
                    if rid not in old_rooms or set(update) - {'size', 'area_m2', 'aspect_ratio', 'min_area_m2', 'max_area_m2', 'allow_rotation'}:
                        raise ValueError('Hierarchical room edit requires current room ID and programme dimension fields')
                    room = old_rooms[rid]; building = by_building[room['building_programme_id']]
                    if 'floors' not in building:
                        building['floors'] = [{'programme': copy.deepcopy(building['programme']), 'adjacency': building.get('adjacency', [])} for _ in range(building.get('floor_count', 1))]
                    item = next(p for p in building['floors'][room['floor_index']]['programme'] if p['id'] == room['programme_id']); item.update(update)
                    if 'area_m2' in update and 'size' not in update: item.pop('size', None)
                allocation = copy.deepcopy(old['provenance']['allocation_options']); allocation.update(options)
                allocation.update({k: args[k] for k in ('site_bounds', 'road_width_m', 'building_gap_m', 'floor_height_m', 'ramp_slope') if k in args})
                product = build_site(layout_id, buildings, **allocation)
            else:
                product = {'layout': copy.deepcopy(old), 'entities': [copy.deepcopy(e) for e in source['entities'] if e['id'] in set(old['entity_ids'])]}
            _edit_portals(product, args.get('portals', {})); product['layout']['provenance']['edited_from_revision'] = revision
        else:
            rooms = copy.deepcopy(old['rooms']); updates = args.get('rooms', {})
            if set(updates) - {r['id'] for r in rooms}:
                raise ValueError('Spatial edit references a missing room')
            for room in rooms:
                if room['id'] in updates:
                    room.update(updates[room['id']])
            merged = {k: v for k, v in old['constraints'].items() if k not in ('required_adjacency',)}; merged.update(options)
            # A relocated boundary is regenerated from its new owning regions.
            product = build_layout(layout_id, rooms, bounds=args.get('bounds', old['bounds']), adjacency=old['constraints']['required_adjacency'],
                observed_portals=None if updates else old['portals'], provenance={**old['provenance'], 'edited_from_revision': revision}, **merged)
            _edit_portals(product, args.get('portals', {}))
    elif name == 'space.validate':
        if old is None:
            raise ValueError('No layout exists for validation')
        return measure_connectivity(prepare_snapshot(source, service.store.project_dir), old, service.store.project_dir)
    else:
        raise ValueError('Unknown spatial operation: ' + name)
    if old:
        old_ids = set(old['entity_ids']); source['entities'] = [e for e in source['entities'] if e['id'] not in old_ids]
    collisions = {e['id'] for e in source['entities']} & set(product['layout']['entity_ids'])
    if collisions:
        raise ValueError('Layout entity IDs collide with unrelated source entities')
    source['entities'].extend(product['entities']); source.setdefault('spaces', {})[layout_id] = product['layout']
    candidate = copy.deepcopy(source); candidate['revision'] = revision + 1
    measured = measure_connectivity(prepare_snapshot(candidate, service.store.project_dir), product['layout'], service.store.project_dir)
    if measured['status'] != 'pass' and not args.get('accept_incomplete', False):
        return {'status': 'unresolved', 'committed': False, 'revision': revision, 'candidate': product['layout'], 'connectivity': measured}
    product['layout']['connectivity'] = measured
    commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + name}, revision)
    return {'status': 'created' if measured['status'] == 'pass' else 'incomplete', 'layout_id': layout_id,
        'layout': product['layout'], 'revision': commit['revision'], 'effects': commit['effects'], 'committed': True}

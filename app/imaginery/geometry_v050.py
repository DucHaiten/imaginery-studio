"""Reusable geometry producers, topology repair and measured assembly constraints.

All coordinates are metres in the authored local frame.  These functions produce
geometry; their reports retain actual limits instead of converting a constrained
operation into a success.  The QEM body is the pinned Ink implementation.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from .meshes import validate_mesh_arrays, topology_report, write_ply


def _cross2(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _positive(value, name, *, zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (not zero and value == 0):
        raise ValueError(f"{name} must be finite and {'nonnegative' if zero else 'positive'}")
    return float(value)


def _normals(v, f):
    n = np.zeros_like(v, dtype=float)
    area = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    for c in range(3):
        np.add.at(n, f[:, c], area)
    length = np.linalg.norm(n, axis=1)
    n[length > 0] /= length[length > 0, None]
    n[length == 0] = [0, 0, 1]
    return n


def _result(v, f, n=None, uv=None, report=None, **extra):
    used, inverse = np.unique(np.asarray(f).reshape(-1), return_inverse=True)
    v = np.asarray(v)[used]
    f = inverse.reshape(-1, 3)
    n = _normals(v, f) if n is None else np.asarray(n)[used]
    uv = None if uv is None else np.asarray(uv)[used]
    checked = validate_mesh_arrays(v, f, n, uv)
    return {k: checked[k] for k in ('vertices', 'faces', 'normals', 'uv')} | {'report': report or {}, **extra}


def _weld(v, f, n=None, uv=None, tolerance_m=0, preserve_normals=False):
    _positive(tolerance_m, 'weld tolerance', zero=True)
    coordinate = np.round(v / tolerance_m) if tolerance_m else v
    keys = [coordinate]
    if uv is not None:
        keys.append(uv)
    if preserve_normals and n is not None:
        keys.append(n)
    _, first, inverse = np.unique(np.column_stack(keys), axis=0, return_index=True, return_inverse=True)
    return v[first], inverse[f], None if n is None else n[first], None if uv is None else uv[first], inverse


def uv_metrics(vertices, faces, uv):
    checked = validate_mesh_arrays(vertices, faces, uv=uv)
    if checked['uv'] is None:
        return {'status': 'missing', 'triangles': len(faces)}
    p, t = checked['vertices'][checked['faces']].astype(float), checked['uv'][checked['faces']].astype(float)
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    lengths = np.linalg.norm(e1, axis=1)
    x = np.einsum('ij,ij->i', e1, e2) / lengths
    y = np.linalg.norm(np.cross(e1, e2), axis=1) / lengths
    basis = np.zeros((len(p), 2, 2)); basis[:, 0, 0] = lengths; basis[:, 0, 1] = x; basis[:, 1, 1] = y
    d = np.stack((t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=2)
    singular = np.linalg.svd(d @ np.linalg.inv(basis), compute_uv=False)
    determinant = np.linalg.det(d)
    degenerate = np.abs(determinant) <= np.finfo(float).eps
    return {'status': 'fail' if np.any(degenerate) else 'pass', 'triangles': len(p),
            'degenerate_triangles': int(degenerate.sum()), 'mirrored_triangles': int(np.count_nonzero(determinant < 0)),
            'max_anisotropy': None if np.any(singular[:, 1] == 0) else float(np.max(singular[:, 0] / singular[:, 1])),
            'method': 'per-triangle UV Jacobian singular values in the metric tangent frame'}


def project_uv(vertices, faces, normals=None, *, padding=0.01):
    """Create six deterministic planar charts with real seam vertices and UVs."""
    checked = validate_mesh_arrays(vertices, faces, normals)
    v, f = checked['vertices'].astype(float), checked['faces']
    padding = _positive(padding, 'atlas padding', zero=True)
    if padding >= 0.15:
        raise ValueError('atlas padding must be below 0.15')
    cross = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    dominant = np.argmax(np.abs(cross), axis=1)
    charts = dominant * 2 + (cross[np.arange(len(f)), dominant] < 0)
    # Each basis has u x v equal to its outward chart normal.
    bases = [(1, 2, 1), (1, 2, -1), (2, 0, 1), (2, 0, -1), (0, 1, 1), (0, 1, -1)]
    points, tex, ns, triangles, provenance = [], [], [], [], []
    source_normals = checked['normals'] if checked['normals'] is not None else _normals(v, f)
    for chart in range(6):
        face_ids = np.where(charts == chart)[0]
        if not len(face_ids):
            continue
        used, remap = np.unique(f[face_ids].reshape(-1), return_inverse=True)
        a, b, sign = bases[chart]
        coords = v[used][:, [a, b]].copy(); coords[:, 1] *= sign
        lo = coords.min(axis=0); span = coords.max(axis=0) - lo
        cell = np.array([1 / 3, 1 / 2]); room = cell - 2 * padding
        scale = np.min(room / np.maximum(span, np.finfo(float).eps))
        mapped = (coords - lo) * scale + (room - span * scale) / 2 + padding + [chart % 3 / 3, chart // 3 / 2]
        offset = len(points); points.extend(v[used]); tex.extend(mapped); ns.extend(source_normals[used])
        triangles.extend(remap.reshape(-1, 3) + offset); provenance.extend(face_ids.tolist())
    result = _result(points, triangles, ns, tex, {'operation': 'uv_atlas', 'charts': int(len(np.unique(charts))), 'padding': padding}, face_sources=provenance)
    result['report']['uv'] = uv_metrics(result['vertices'], result['faces'], result['uv'])
    return result


def simplify_mesh(vertices, faces, normals=None, uv=None, *, target_triangles,
                  face_groups=None, preserve_boundary=True, preserve_seams=True,
                  preserve_normals=False, max_error_m=None, max_pairs=1700000):
    """Run pinned QEM, preserve group/UV seams, and keep constrained/budget status."""
    checked = validate_mesh_arrays(vertices, faces, normals, uv)
    v, f, n, tex = [checked[k] for k in ('vertices', 'faces', 'normals', 'uv')]
    if type(target_triangles) is not int or not 1 <= target_triangles <= len(f):
        raise ValueError('target_triangles must be in the inclusive range 1..input triangles')
    if type(max_pairs) is not int or not 1 <= max_pairs <= 8000000:
        raise ValueError('max_pairs must be an integer in 1..8000000')
    if max_error_m is not None:
        _positive(max_error_m, 'max_error_m', zero=True)
    groups = face_groups or [{} for _ in f]
    if len(groups) != len(f):
        raise ValueError('face_groups must match face count')
    v, f, n, tex, point_alias = _weld(v, f, n, tex, preserve_normals=preserve_normals)
    groups = [{**(g if isinstance(g, dict) else {'material': str(g)}), '_source_face': i} for i, g in enumerate(groups)]
    from .geometry import compiler_identity
    identity = compiler_identity()
    vendor = Path(__file__).resolve().parents[2] / 'vendor' / 'ink'
    script = "const fs=require('node:fs'), ink=require(process.argv[1]), q=JSON.parse(fs.readFileSync(0,'utf8'));const r=ink.load().KIT.procedural.geometry.simplifyQEM(q.mesh,q.options);process.stdout.write(JSON.stringify(r));"
    options = {'target': target_triangles, 'preserveBoundary': bool(preserve_boundary), 'preserveSeams': bool(preserve_seams), 'maxPairs': max_pairs, 'groups': groups}
    if max_error_m is not None:
        options['maxError'] = max_error_m
    mesh_input = {'points': v.tolist(), 'triangles': f.tolist()}
    if tex is not None:
        mesh_input['uv'] = tex.tolist()
    options['preserveUV'] = bool(preserve_seams)
    completed = subprocess.run([identity['node'], '-e', script, str(vendor / 'index.js')], input=json.dumps({'mesh': mesh_input, 'options': options}, allow_nan=False), capture_output=True, text=True, timeout=180)
    if completed.returncode:
        raise ValueError('QEM failed: ' + completed.stderr[-1500:])
    raw = json.loads(completed.stdout)
    out_v, out_f = np.asarray(raw['points']), np.asarray(raw['triangles'], dtype=int)
    if not len(out_f):
        raise ValueError('QEM returned empty geometry for a nonempty target')
    mapping = np.asarray(raw['pointMap'], dtype=int)
    out_uv = None
    if tex is not None:
        out_uv = np.asarray(raw['uv'], dtype=float)
        origins = [g['_source_face'] for g in raw['groupsByFace']]
        old_t, new_t = tex[f[origins]], out_uv[out_f]
        old_sign = np.linalg.det(np.stack((old_t[:, 1] - old_t[:, 0], old_t[:, 2] - old_t[:, 0]), axis=2))
        new_sign = np.linalg.det(np.stack((new_t[:, 1] - new_t[:, 0], new_t[:, 2] - new_t[:, 0]), axis=2))
        invalid_uv = (np.abs(old_sign) > 1e-14) & (old_sign * new_sign <= 0)
        if preserve_seams and np.any(invalid_uv):
            return _result(v, f, n, tex, {'operation': 'qem', 'status': 'constrained', 'reason': 'UV fold or collapse would violate preserved chart orientation', 'requested_triangles': target_triangles, 'achieved_triangles': len(f), 'input_triangles': len(f), 'work': raw['work'], 'compiler_identity': identity['sha256']}, face_sources=list(range(len(f))))
    report = {'operation': 'qem', 'status': raw['status'], 'requested_triangles': target_triangles,
              'achieved_triangles': len(out_f), 'input_triangles': len(f), 'work': raw['work'],
              'preserve_boundary': preserve_boundary, 'preserve_seams': preserve_seams,
              'max_error_m': max_error_m, 'compiler_identity': identity['sha256'],
              'error_scope': 'quadric plane error, not a global Hausdorff certificate'}
    result = _result(out_v, out_f, None, out_uv, report, face_sources=[g['_source_face'] for g in raw['groupsByFace']])
    result['report']['topology'] = topology_report(result['vertices'], result['faces'])
    return result


def _triangulate_loop(points, tolerance_m):
    """Ear-clip one simple planar boundary, retaining its orientation."""
    center = points.mean(axis=0); _, _, basis = np.linalg.svd(points - center, full_matrices=False)
    if np.max(np.abs((points - center) @ basis[-1])) > tolerance_m:
        raise ValueError('Requested hole cap is not planar within cap_tolerance_m')
    p = (points - center) @ basis[:2].T
    area = sum(_cross2(p[i], p[(i + 1) % len(p)]) for i in range(len(p)))
    if abs(area) <= tolerance_m * tolerance_m:
        raise ValueError('Requested hole cap has no measurable planar area')
    sign = 1 if area > 0 else -1; remaining = list(range(len(p))); output = []
    while len(remaining) > 3:
        ear = None
        for j, current in enumerate(remaining):
            prev, nxt = remaining[j - 1], remaining[(j + 1) % len(remaining)]
            a, b, c = p[[prev, current, nxt]]
            if sign * _cross2(b - a, c - b) <= 1e-14:
                continue
            inside = False
            for k in remaining:
                if k in (prev, current, nxt):
                    continue
                q = p[k]
                if all(sign * _cross2(y - x, q - x) >= -1e-14 for x, y in ((a, b), (b, c), (c, a))):
                    inside = True; break
            if not inside:
                ear = j; output.append([prev, current, nxt]); break
        if ear is None:
            raise ValueError('Hole boundary is not a simple triangulable polygon')
        remaining.pop(ear)
    output.append(remaining)
    return output


def repair_mesh(vertices, faces, normals=None, uv=None, *, weld_tolerance_m=0,
                remove_duplicates=True, remove_degenerate=True, orient=True,
                fill_holes=False, cap_tolerance_m=0.000001):
    """Repair explicit topology defects and optionally cap planar boundary loops."""
    checked = validate_mesh_arrays(vertices, faces, normals, uv, degeneracy='allow')
    v, f, n, tex = [checked[k] for k in ('vertices', 'faces', 'normals', 'uv')]
    original_count = len(f); sources = np.arange(len(f))
    v, f, n, tex, _ = _weld(v, f, n, tex, tolerance_m=weld_tolerance_m)
    area = np.linalg.norm(np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]]), axis=1)
    removed_degenerate = int(np.count_nonzero(area == 0))
    if remove_degenerate:
        sources, f = sources[area > 0], f[area > 0]
    removed_duplicates = 0
    if remove_duplicates:
        _, first = np.unique(np.sort(f, axis=1), axis=0, return_index=True)
        first.sort(); removed_duplicates = len(f) - len(first); sources, f = sources[first], f[first]
    if not len(f):
        raise ValueError('Topology repair would remove every triangle')
    # Orient across exact-position seams, without deleting the UV split.
    _, alias = np.unique(v, axis=0, return_inverse=True)
    welded = alias[f]; edges = {}
    for fid, ids in enumerate(welded):
        for a, b in zip(ids, np.roll(ids, -1)):
            key = (min(int(a), int(b)), max(int(a), int(b)))
            edges.setdefault(key, []).append((fid, int(a < b)))
    flips = {}; components = []
    for first in range(len(f)):
        if first in flips:
            continue
        todo = [first]; flips[first] = False; component = []
        while todo:
            current = todo.pop(); component.append(current)
            ids = welded[current]
            for a, b in zip(ids, np.roll(ids, -1)):
                links = edges[(min(int(a), int(b)), max(int(a), int(b)))]
                if len(links) != 2:
                    continue
                other, other_dir = next(x for x in links if x[0] != current)
                required = flips[current] ^ (int(a < b) == other_dir)
                if other in flips and flips[other] != required:
                    raise ValueError('Mesh has a non-orientable face neighborhood')
                if other not in flips:
                    flips[other] = required; todo.append(other)
        components.append(component)
    flipped = 0
    if orient:
        for fid, flip in flips.items():
            if flip:
                f[fid] = f[fid, ::-1]; flipped += 1
    capped = []; cap_charts = []
    if fill_holes:
        _positive(cap_tolerance_m, 'cap_tolerance_m')
        _, alias = np.unique(v, axis=0, return_inverse=True)
        edge_map = {}
        for ids in f:
            for a, b in zip(ids, np.roll(ids, -1)):
                key = tuple(sorted((int(alias[a]), int(alias[b]))))
                edge_map.setdefault(key, []).append((int(a), int(b)))
        boundary = [items[0] for items in edge_map.values() if len(items) == 1]
        outgoing = {}
        for a, b in boundary:
            outgoing.setdefault(int(alias[a]), []).append((a, b))
        if any(len(items) != 1 for items in outgoing.values()):
            raise ValueError('Hole cap requires unbranched boundary loops')
        unused = set(outgoing)
        while unused:
            start = min(unused); cursor = start; loop = []; seen = set()
            while cursor not in seen:
                seen.add(cursor)
                if cursor not in outgoing:
                    raise ValueError('Hole cap boundary is an open chain')
                a, b = outgoing[cursor][0]; loop.append(a); unused.discard(cursor); cursor = int(alias[b])
            if cursor != start or len(loop) < 3:
                raise ValueError('Hole boundary does not form a simple loop')
            # Reverse because the cap shares opposite directed edges.
            loop.reverse()
            triangles = _triangulate_loop(v[loop].astype(float), cap_tolerance_m)
            if tex is not None:
                # Side UV seams do not define a valid cap chart. Preserve every
                # authored chart and create a separate nondegenerate planar tile.
                points = v[loop].astype(float); normal = np.sum(np.cross(points, np.roll(points, -1, axis=0)), axis=0)
                normal /= np.linalg.norm(normal); edges = np.roll(points, -1, axis=0) - points
                u = edges[int(np.argmax(np.linalg.norm(edges, axis=1)))]; u /= np.linalg.norm(u); w = np.cross(normal, u)
                projected = np.column_stack((points @ u, points @ w)); low = projected.min(axis=0); span = np.ptp(projected, axis=0)
                tile = math.floor(float(tex[:, 0].max())) + 1
                cap_uv = (projected - low) / max(float(span.max()), cap_tolerance_m) * .96 + [.02 + tile, .02]
                offset = len(v); v = np.concatenate((v, v[loop])); tex = np.concatenate((tex, cap_uv)); loop = list(range(offset, offset + len(loop)))
                cap_charts.append({'tile_u': tile, 'vertices': len(loop), 'mapping': 'new planar cap chart; existing surface UVs retained'})
            capped.extend([[loop[k] for k in tri] for tri in triangles])
        if capped:
            f = np.concatenate((f, np.asarray(capped, dtype=int))); sources = np.concatenate((sources, np.full(len(capped), -1)))
    if orient:
        # A closed component has a well-defined signed volume.  Recompute
        # components after capping, then orient each shell independently.
        import trimesh
        unique, aliases = np.unique(v, axis=0, return_inverse=True)
        mesh = trimesh.Trimesh(unique, aliases[f], process=False)
        for component in trimesh.graph.connected_components(mesh.face_adjacency, nodes=np.arange(len(f)), min_len=1):
            sub = f[component]
            if topology_report(v, sub)['closed']:
                volume6 = np.einsum('ij,ij->i', v[sub[:, 0]], np.cross(v[sub[:, 1]], v[sub[:, 2]])).sum()
                if volume6 < 0:
                    f[component] = f[component, ::-1]; flipped += len(component)
    result = _result(v, f, None, tex, {'operation': 'topology_repair', 'input_triangles': original_count,
        'removed_degenerate': removed_degenerate if remove_degenerate else 0, 'removed_duplicates': removed_duplicates,
        'flipped_triangles': flipped, 'cap_triangles': len(capped), 'cap_uv_charts': cap_charts,
        'weld_tolerance_m': weld_tolerance_m}, face_sources=sources.tolist())
    result['report']['topology'] = topology_report(result['vertices'], result['faces'])
    return result


def _point_in_triangle(p, tri, tolerance):
    a, b, c = tri; v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = np.dot(v0, v0), np.dot(v0, v1), np.dot(v1, v1)
    denom = d00 * d11 - d01 * d01
    if denom <= 0:
        return False
    u = (d11 * np.dot(v2, v0) - d01 * np.dot(v2, v1)) / denom
    w = (d00 * np.dot(v2, v1) - d01 * np.dot(v2, v0)) / denom
    epsilon = tolerance / max(math.sqrt(d00), math.sqrt(d11), tolerance)
    return u >= -epsilon and w >= -epsilon and u + w <= 1 + epsilon


def _intersection_points(a, b, tolerance):
    na, nb = np.cross(a[1] - a[0], a[2] - a[0]), np.cross(b[1] - b[0], b[2] - b[0])
    na /= np.linalg.norm(na); nb /= np.linalg.norm(nb)
    if np.linalg.norm(np.cross(na, nb)) <= 1e-10:
        if np.max(np.abs((b - a[0]) @ na)) > tolerance:
            return []
        drop = int(np.argmax(np.abs(na))); axes = [i for i in range(3) if i != drop]
        subject = [p.copy() for p in a]
        p2 = b[:, axes]; orientation = _cross2(p2[1] - p2[0], p2[2] - p2[0]); sign = 1 if orientation > 0 else -1
        for left, right in zip(b, np.roll(b, -1, axis=0)):
            old, subject = subject, []
            if not old:
                break
            edge = right[axes] - left[axes]
            def side(p): return sign * _cross2(edge, p[axes] - left[axes])
            for p, q in zip(old, old[1:] + old[:1]):
                sp, sq = side(p), side(q); ip, iq = sp >= -tolerance, sq >= -tolerance
                if ip:
                    subject.append(p)
                if ip != iq and abs(sp - sq) > 1e-20:
                    subject.append(p + (q - p) * sp / (sp - sq))
        return subject
    result = []
    for source, target, normal in ((a, b, nb), (b, a, na)):
        for p, q in zip(source, np.roll(source, -1, axis=0)):
            dp, dq = np.dot(p - target[0], normal), np.dot(q - target[0], normal)
            if abs(dp) <= tolerance and _point_in_triangle(p, target, tolerance):
                result.append(p)
            if dp * dq < 0 and abs(dp - dq) > 1e-20:
                hit = p + (q - p) * dp / (dp - dq)
                if _point_in_triangle(hit, target, tolerance):
                    result.append(hit)
    return result


def surface_intersections(vertices, faces, *, tolerance_m=0.00000001, max_pairs=2000000):
    """Sweep broadphase plus triangle intersection; exclude only shared borders."""
    checked = validate_mesh_arrays(vertices, faces)
    v, f = checked['vertices'].astype(float), checked['faces']; tri = v[f]
    _positive(tolerance_m, 'tolerance_m')
    if type(max_pairs) is not int or max_pairs < 1:
        raise ValueError('max_pairs must be a positive integer')
    _, alias = np.unique(v, axis=0, return_inverse=True); welded = alias[f]
    lo, hi = tri.min(axis=1), tri.max(axis=1)
    active = []; pairs = 0; hits = []; complete = True
    for current in np.argsort(lo[:, 0], kind='stable'):
        active = [other for other in active if hi[other, 0] + tolerance_m >= lo[current, 0]]
        for other in active:
            if np.any(hi[other, 1:] + tolerance_m < lo[current, 1:]) or np.any(hi[current, 1:] + tolerance_m < lo[other, 1:]):
                continue
            if pairs >= max_pairs:
                complete = False; break
            pairs += 1
            points = _intersection_points(tri[current], tri[other], tolerance_m)
            if not points:
                continue
            shared = set(welded[current]) & set(welded[other])
            boundary = [v[f[current, i]] for i in range(3) if welded[current, i] in shared]
            if len(boundary) == 1 and all(np.linalg.norm(p - boundary[0]) <= tolerance_m * 2 for p in points):
                continue
            if len(boundary) == 2:
                a, b = boundary; delta = b - a; length2 = np.dot(delta, delta)
                if all(np.linalg.norm(p - (a + np.clip(np.dot(p - a, delta) / length2, 0, 1) * delta)) <= tolerance_m * 2 for p in points):
                    continue
            hits.append([int(other), int(current)])
        if not complete:
            break
        active.append(int(current))
    return {'status': 'fail' if hits else 'pass' if complete else 'unknown', 'complete': complete,
            'intersections': len(hits), 'face_pairs': hits, 'candidate_pairs_tested': pairs,
            'tolerance_m': tolerance_m, 'method': 'AABB sweep and coplanar/noncoplanar triangle intersection; shared boundaries excluded'}


def contact_measurement(vertices_a, faces_a, vertices_b, faces_b):
    """Actual triangle-surface distance and intersection witnesses via FCL."""
    import fcl
    objects = []; geometries = []
    for v, f in ((vertices_a, faces_a), (vertices_b, faces_b)):
        checked = validate_mesh_arrays(v, f)
        geometries.append((checked['vertices'].astype(float), checked['faces']))
        body = fcl.BVHModel(); body.beginModel(len(checked['faces']), len(checked['vertices']))
        body.addSubModel(np.ascontiguousarray(checked['vertices'], dtype=np.float64), np.ascontiguousarray(checked['faces'], dtype=np.int32)); body.endModel()
        objects.append(fcl.CollisionObject(body, fcl.Transform()))
    result = fcl.DistanceResult()
    distance = fcl.distance(*objects, fcl.DistanceRequest(enable_nearest_points=True), result)
    collisions = fcl.CollisionResult(); count = fcl.collide(*objects, fcl.CollisionRequest(num_max_contacts=128, enable_contact=True), collisions)
    solid = [topology_report(v, f)['closed'] for v, f in geometries]
    containment = [False, False]
    if all(solid) and not count:
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        for side in range(2):
            v, f = geometries[side]; target_v, target_f = geometries[1 - side]
            _, aliases = np.unique(v, axis=0, return_inverse=True)
            edges = aliases[np.concatenate((f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]))]
            adjacency = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(int(aliases.max()) + 1,) * 2)
            _, labels = connected_components(adjacency, directed=False)
            _, first = np.unique(labels[aliases[np.unique(f)]], return_index=True)
            samples = v[np.unique(f)[first]]
            tri = target_v[target_f]
            for point in samples:
                r = tri - point; lengths = np.linalg.norm(r, axis=2)
                numerator = np.einsum('ij,ij->i', r[:, 0], np.cross(r[:, 1], r[:, 2]))
                denominator = lengths.prod(axis=1) + np.einsum('ij,ij->i', r[:, 0], r[:, 1]) * lengths[:, 2] + np.einsum('ij,ij->i', r[:, 1], r[:, 2]) * lengths[:, 0] + np.einsum('ij,ij->i', r[:, 2], r[:, 0]) * lengths[:, 1]
                winding = np.arctan2(numerator, denominator).sum() / (2 * math.pi)
                if abs(winding) > 0.5:
                    containment[side] = True; break
    return {'minimum_gap_m': max(0.0, float(distance)), 'surfaces_intersect': bool(count),
            'solid_overlap': bool(count or any(containment)), 'solid_closed': solid,
            'a_component_inside_b': containment[0], 'b_component_inside_a': containment[1],
            'nearest_points': [np.asarray(p).tolist() for p in result.nearest_points],
            'contact_count': int(count), 'method': 'FCL triangle BVH surface distance and collision',
            'scope': 'surface separation and complete component containment for closed orientable triangle shells'}


def solve_clearance(vertices_a, faces_a, vertices_b, faces_b, *, direction,
                    gap_m, max_translation_m, tolerance_m=0.0000001):
    """Move A along a declared axis until separated by the requested clearance."""
    a = validate_mesh_arrays(vertices_a, faces_a); b = validate_mesh_arrays(vertices_b, faces_b)
    axis = np.asarray(direction, dtype=float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or np.linalg.norm(axis) == 0:
        raise ValueError('clearance direction must be a nonzero finite vector')
    axis /= np.linalg.norm(axis)
    _positive(gap_m, 'gap_m', zero=True); _positive(max_translation_m, 'max_translation_m'); _positive(tolerance_m, 'tolerance_m')
    def at(amount):
        return contact_measurement(a['vertices'] + axis * amount, a['faces'], b['vertices'], b['faces'])
    before = at(0)
    if not before['solid_overlap'] and before['minimum_gap_m'] >= gap_m:
        return {'translation': [0.0, 0.0, 0.0], 'status': 'already_satisfied', 'before': before, 'after': before, 'iterations': 0}
    # Ordered scans find the first feasible bracket; a bisection then resolves
    # that bracket. No assertion is made about axes not requested by the caller.
    low = 0.0; high = None; after = None
    for i in range(1, 65):
        amount = max_translation_m * i / 64; current = at(amount)
        if not current['solid_overlap'] and current['minimum_gap_m'] >= gap_m:
            high, after = amount, current; break
        low = amount
    if high is None:
        return {'translation': [0.0, 0.0, 0.0], 'status': 'constrained', 'reason': 'No feasible clearance in the declared translation interval', 'before': before, 'after': before, 'iterations': 64}
    iterations = i
    while high - low > tolerance_m:
        middle = (low + high) / 2; current = at(middle); iterations += 1
        if not current['solid_overlap'] and current['minimum_gap_m'] >= gap_m:
            high, after = middle, current
        else:
            low = middle
    return {'translation': (axis * high).tolist(), 'status': 'solved', 'before': before, 'after': after, 'iterations': iterations,
            'translation_interval_m': [low, high], 'tolerance_m': tolerance_m}


def displace_field(vertices, faces, fields, *, seed=0, uv=None, chart='xy',
                   size_m=(2.0, 2.0), origin=(0.0, 0.0), scale=1.0):
    """Apply the existing material field's metric height to actual vertices."""
    from .fields import sample_fields
    checked = validate_mesh_arrays(vertices, faces, uv=uv); v, f = checked['vertices'].astype(float), checked['faces']
    if chart == 'uv':
        if checked['uv'] is None:
            raise ValueError('UV field displacement requires authored/generated UVs')
        coords = checked['uv'] * np.asarray(size_m) + np.asarray(origin[:2])
    elif chart in ('xy', 'xz', 'yz'):
        coords = v[:, [{'x': 0, 'y': 1, 'z': 2}[c] for c in chart]]
    else:
        raise ValueError('Field chart must be xy, xz, yz or uv')
    if not math.isfinite(scale):
        raise ValueError('field scale must be finite')
    sampled = sample_fields(fields, coords[:, 0], coords[:, 1], seed=seed, size_m=size_m)
    height = np.asarray(sampled['height_m']) * scale
    n = _normals(v, f); output = v + n * height[:, None]
    identity = hashlib.sha256(json.dumps({'fields': fields, 'seed': seed, 'chart': chart, 'size_m': size_m, 'origin': origin, 'scale': scale}, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return _result(output, f, None, checked['uv'], {'operation': 'field_displacement', 'field_identity': identity,
        'minimum_height_m': float(height.min()), 'maximum_height_m': float(height.max()), 'chart': chart,
        'geometry_displaced': True, 'method': 'sample_fields in shared metric coordinates; vertex-normal displacement'}, face_sources=list(range(len(f))))


def refine_terrain_params(params, *, samples_per_wavelength=2, max_resolution=512):
    """Choose a grid which resolves the highest requested microdetail octave."""
    result = copy.deepcopy(params); micro = result.get('microdetail', {})
    if isinstance(micro, (int, float)):
        micro = {'amplitude': micro}
    if not micro or float(micro.get('amplitude', 0)) == 0:
        return result, {'status': 'not_needed', 'reason': 'No geometric microdetail amplitude'}
    samples = _positive(samples_per_wavelength, 'samples_per_wavelength')
    if samples < 2:
        raise ValueError('At least two samples per shortest wavelength are required')
    if type(max_resolution) is not int or not 2 <= max_resolution <= 512:
        raise ValueError('Current terrain producer supports max_resolution in 2..512')
    size = np.asarray(result.get('size', [8, 8]), dtype=float)
    wave = _positive(micro.get('wavelength', micro.get('scale_m', 0.3)), 'microdetail wavelength')
    octaves = micro.get('octaves', 3)
    if type(octaves) is not int or not 1 <= octaves <= 6:
        raise ValueError('microdetail octaves must be 1..6')
    shortest = wave / (2 ** (octaves - 1)); required = np.ceil(size * samples / shortest).astype(int)
    old = result.get('resolution', 64); old = np.asarray(old if isinstance(old, list) else [old, old], dtype=int)
    chosen = np.maximum(old, np.minimum(required, max_resolution)); result['resolution'] = chosen.tolist()
    return result, {'status': 'resolved' if np.all(chosen >= required) else 'budget', 'previous_grid': old.tolist(),
        'required_grid': required.tolist(), 'selected_grid': chosen.tolist(), 'shortest_wavelength_m': shortest,
        'sampling_spacing_m': (size / chosen).tolist(), 'samples_per_wavelength': samples}


def prepare_geometry_sources(snapshot):
    """Resolve declared sampling producer requirements before normal compilation."""
    criteria = snapshot.get('geometry_requirements', {}).get('entities', {})
    records = []
    for entity in snapshot.get('entities', []):
        policy = entity.get('params', {}).get('sampling_policy')
        required = criteria.get(entity['id'], {}).get('sampling_sufficient') is True
        if entity.get('kind') == 'terrain' and (policy is not None or required):
            params, report = refine_terrain_params(entity.get('params', {}), **(policy or {}))
            entity['params'] = params; records.append({'entity_id': entity['id'], **report})
    snapshot['geometry_sampling_resolutions'] = records
    return records


def _operation_status(reports):
    """Expose this producer's measured completion outside diagnostic arrays."""
    from .operation_status import result_exit_code
    for report in reports:
        if result_exit_code(report, allow_pending=False):
            return report.get('status', 'needs_repair')
        # UV quality is an explicit output contract of the atlas producer.
        # Topology and other optional diagnostics have separate goal criteria.
        if report.get('operation') == 'uv_atlas' and report.get('uv', {}).get('status') != 'pass':
            return 'needs_repair'
    return 'completed'


def process_mesh(vertices, faces, operations, normals=None, uv=None, face_groups=None):
    """Execute reusable ordered mesh producers, with propagated face identity."""
    current = _result(vertices, faces, normals, uv)
    groups = copy.deepcopy(face_groups) if face_groups is not None else [{} for _ in current['faces']]
    reports = []
    for operation in operations:
        if not isinstance(operation, dict) or 'op' not in operation:
            raise ValueError('A geometry operation requires an op and typed arguments')
        args = {k: v for k, v in operation.items() if k != 'op'}; op = operation['op']
        v, f, n, tex = [current[k] for k in ('vertices', 'faces', 'normals', 'uv')]
        if op == 'simplify':
            if type(args.get('target_triangles')) is int and args['target_triangles'] >= len(f):
                current = _result(v, f, n, tex, {'operation': 'qem', 'status': 'ok', 'requested_triangles': args['target_triangles'], 'achieved_triangles': len(f), 'input_triangles': len(f), 'work': {'collapsed': 0}}, face_sources=list(range(len(f))))
            else:
                current = simplify_mesh(v, f, n, tex, face_groups=groups, **args)
        elif op == 'repair':
            current = repair_mesh(v, f, n, tex, **args)
        elif op == 'uv_atlas':
            current = project_uv(v, f, n, **args)
        elif op == 'field_displace':
            current = displace_field(v, f, uv=tex, **args)
        else:
            raise ValueError('Unsupported geometry producer: ' + str(op))
        groups = [copy.deepcopy(groups[i]) if i >= 0 else {'surface': 'repair_cap', 'part': 'body'} for i in current.pop('face_sources')]
        reports.append(current['report'])
    current['face_groups'] = groups; current['report'] = {'operations': reports}; current['status'] = _operation_status(reports)
    return current


def _write_compiled(manifest, directory, result):
    """Write the same post-operation triangles to native, binary, parts and GLB."""
    import trimesh
    directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    v, f, n, uv = [result[k] for k in ('vertices', 'faces', 'normals', 'uv')]
    uv = np.zeros((len(v), 2), dtype=float) if uv is None else uv
    groups_by_face = result.get('face_groups', [{} for _ in f])
    # Canonical non-indexed packets keep each face's original part/material
    # mapping and make the existing native group ranges unambiguous.
    pos = np.asarray(v[f].reshape(-1, 3), dtype='<f4'); norm = np.asarray(n[f].reshape(-1, 3), dtype='<f4'); tex = np.asarray(uv[f].reshape(-1, 2), dtype='<f4')
    indices = np.arange(len(pos), dtype='<u4').reshape(-1, 3)
    arrays = {'positions': pos, 'normals': norm, 'uv': tex, 'indices': indices}; buffers = []; layout = {}; offset = 0
    for name, array in arrays.items():
        payload = array.tobytes(); buffers.append(payload); layout[name] = {'offset': offset, 'byte_length': len(payload), 'dtype': array.dtype.str, 'components': array.shape[1]}; offset += len(payload)
    binary = b''.join(buffers); (directory / 'mesh.bin').write_bytes(binary); write_ply(directory / 'mesh.ply', pos, indices, norm, tex)
    grouped = {}; ranges = []
    for face_id, raw in enumerate(groups_by_face):
        g = copy.deepcopy(raw); g.pop('_source_face', None); g.setdefault('part', 'body'); g.setdefault('material', manifest.get('source', {}).get('material', 'default'))
        key = json.dumps([g['part'], g['material']], sort_keys=True)
        grouped.setdefault(key, []).append((face_id, g))
        if ranges and {k: value for k, value in ranges[-1].items() if k not in ('start', 'count')} == g:
            ranges[-1]['count'] += 3
        else:
            ranges.append({**g, 'start': face_id * 3, 'count': 3})
    parts = []; glb = trimesh.Scene()
    for key, items in grouped.items():
        face_ids = np.asarray([i for i, _ in items], dtype=int); tag = items[0][1]
        digest = hashlib.sha256(key.encode()).hexdigest()[:20]; filename = 'part-' + digest + '.ply'
        flat = indices[face_ids].reshape(-1); pf = np.arange(len(flat), dtype=int).reshape(-1, 3)
        write_ply(directory / filename, pos[flat], pf, norm[flat], tex[flat])
        part = {'id': manifest['source_entity_id'] + '/' + str(tag['part']), 'source_entity_id': manifest['source_entity_id'], 'name': tag['part'], 'material': tag['material'], 'path': filename, 'vertex_count': len(flat), 'triangle_count': len(pf), 'surfaces': sorted({g.get('surface', 'body') for _, g in items})}; parts.append(part)
        rotated = pos[flat][:, [0, 2, 1]].copy(); rotated[:, 2] *= -1
        material = trimesh.visual.material.PBRMaterial(name=str(tag['material']))
        visual = trimesh.visual.TextureVisuals(uv=tex[flat], material=material)
        glb.add_geometry(trimesh.Trimesh(rotated, pf, visual=visual, process=False), geom_name=part['id'])
    (directory / 'mesh.glb').write_bytes(glb.export(file_type='glb'))
    manifest.update(path='mesh.ply', binary_path='mesh.bin', glb_path='mesh.glb', manifest_path='manifest.json', render_parts=True,
        parts=parts, groups=ranges, vertex_count=len(pos), triangle_count=len(indices), bounds=[pos.min(axis=0).tolist(), pos.max(axis=0).tolist()],
        layout=layout, byte_length=len(binary), sha256=hashlib.sha256(binary).hexdigest(), format='ply', pixel_bake=False)
    manifest.setdefault('features', {})['geometry_operations'] = result['report']['operations']
    return manifest


def simplify_compiled_manifest(manifest, directory, entity):
    """Normal compiled-geometry hook used by compile_entity, before publication."""
    p = entity.get('params', {}); spec = p.get('simplify')
    if spec is None and 'targetTriangles' not in p and 'target_triangles' not in p:
        return manifest
    if isinstance(spec, int):
        spec = {'target_triangles': spec}
    spec = dict(spec or {})
    aliases = {'targetTriangles': 'target_triangles', 'target': 'target_triangles', 'maxError': 'max_error_m', 'preserveBoundary': 'preserve_boundary', 'preserveSeams': 'preserve_seams', 'maxPairs': 'max_pairs'}
    spec = {aliases.get(k, k): value for k, value in spec.items()}
    spec.setdefault('target_triangles', p.get('targetTriangles', p.get('target_triangles')))
    from .geometry import read_mesh_arrays
    arrays = read_mesh_arrays(manifest, directory); groups = [{} for _ in arrays['indices']]
    for group in manifest.get('groups', []):
        for fid in range(group['start'] // 3, (group['start'] + group['count']) // 3):
            groups[fid] = {k: value for k, value in group.items() if k not in ('start', 'count')}
    if type(spec.get('target_triangles')) is not int or spec['target_triangles'] < 1:
        raise ValueError('simplify requires a positive target_triangles')
    if spec['target_triangles'] >= len(arrays['indices']):
        manifest.setdefault('features', {})['geometry_operations'] = [{'operation': 'qem', 'status': 'ok', 'requested_triangles': spec['target_triangles'], 'achieved_triangles': len(arrays['indices']), 'input_triangles': len(arrays['indices']), 'work': {'collapsed': 0}}]
        return manifest
    result = process_mesh(arrays['positions'], arrays['indices'], [{'op': 'simplify', **spec}], arrays['normals'], arrays['uv'], groups)
    return _write_compiled(manifest, directory, result)


def prepare_geometry_operations(snapshot, project_dir):
    """Apply declared mesh operations on snapshot candidates, never source files."""
    from .meshes import active_geometry_parts, primitive_mesh_arrays
    import trimesh
    project = Path(project_dir); records = []
    for entity in snapshot.get('entities', []):
        operations = copy.deepcopy(entity.get('params', {}).get('geometry_operations', []))
        if not operations:
            continue
        vertices, faces, normals, uv, groups = [], [], [], [], []; offset = 0; has_uv = True
        for part in active_geometry_parts(entity):
            if part.get('path'):
                mesh = trimesh.load(project / part['path'], force='mesh', process=False)
                v, f, n, tex = mesh.vertices, mesh.faces, mesh.vertex_normals, getattr(mesh.visual, 'uv', None)
            else:
                v, f, n, tex = primitive_mesh_arrays(entity['kind'], entity.get('params', {}))
            vertices.extend(v); faces.extend(np.asarray(f) + offset); normals.extend(n if n is not None else _normals(v, f))
            if tex is None:
                has_uv = False; uv.extend(np.zeros((len(v), 2)))
            else:
                uv.extend(tex)
            groups.extend([{'part': part.get('name', 'body'), 'material': part.get('material', entity.get('material', 'default')), 'surface': part.get('surface', 'body')} for _ in f]); offset += len(v)
        for op in operations:
            if op.get('op') == 'field_displace' and 'material_id' in op:
                mid = op.pop('material_id'); material = copy.deepcopy(snapshot['materials'][mid])
                op['fields'] = copy.deepcopy(material.get('fields', {}))
                op.setdefault('seed', material.get('field_seed', entity.get('procedural_seed', snapshot.get('seed', 0))))
                mapping = op['fields'].get('mapping', material.get('field_domain', {}))
                op.setdefault('chart', 'uv'); op.setdefault('size_m', mapping.get('size_m', [2, 2])); op.setdefault('origin', mapping.get('origin', [0, 0]))
                if op['chart'] != 'uv':
                    raise ValueError('Shared material displacement uses a normalized UV chart; project UVs before binding a metric surface')
                for texture in material.get('textures', {}).values():
                    if isinstance(texture, dict) and (texture.get('uv_scale', [1, 1]) != [1, 1] or texture.get('uv_offset', [0, 0]) != [0, 0] or texture.get('uv_rotation', 0) != 0):
                        raise ValueError('Shared geometry field requires one common untransformed UV chart')
                binding = {'fields': sorted(set(op['fields']) - {'mapping'}), 'seed': op['seed'], 'scale': op.get('scale', 1),
                           'surface': 'uv', 'chart': {'size_m': op['size_m'], 'origin': op['origin']}, 'entity_id': entity['id'], 'material_id': mid}
                did = mid + '__geometry_' + hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:12]
                material['id'] = did; material['_geometry_field_binding'] = binding
                material['fields']['mapping'] = binding['chart']; material['texture_scale'] = [1, 1]; material['texture_offset'] = [0, 0]
                snapshot['materials'][did] = material
                for group in groups:
                    if group['material'] == mid:
                        group['material'] = did
                if entity.get('material') == mid:
                    entity['material'] = did
        from .fields import _FIELD_SOURCE_HASH
        from .store import atomic_json
        identity = {'operations': operations, 'groups': groups, 'entity_id': entity['id'], 'field_implementation': _FIELD_SOURCE_HASH}
        if any(op['op'] == 'simplify' for op in operations):
            from .geometry import compiler_identity
            identity['qem_implementation'] = compiler_identity()['sha256']
        key = hashlib.sha256(np.asarray(vertices, dtype='<f8').tobytes() + np.asarray(faces, dtype='<i8').tobytes() + np.asarray(normals, dtype='<f8').tobytes() + (np.asarray(uv, dtype='<f8').tobytes() if has_uv else b'NO_UV') + json.dumps(identity, sort_keys=True, allow_nan=False).encode() + Path(__file__).read_bytes()).hexdigest()
        directory = project / 'geometry' / ('operations-' + key[:24])
        cache = directory / 'manifest.json'; manifest = None
        if cache.is_file():
            try:
                candidate = json.loads(cache.read_text()); payload = {k: value for k, value in candidate.items() if k != 'manifest_payload_sha256'}
                if candidate.get('operation_identity') != key or candidate.get('manifest_payload_sha256') != hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest():
                    raise ValueError('Geometry operation cache metadata mismatch')
                for filename, expected in candidate['artifact_hashes'].items():
                    path = (directory / filename).resolve()
                    if not path.is_relative_to(directory.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                        raise ValueError('Geometry operation cache output changed')
                from .geometry import read_mesh_arrays
                read_mesh_arrays(candidate, directory)
                manifest = candidate
            except (OSError, ValueError, KeyError, TypeError):
                manifest = None
        cache_hit = manifest is not None
        if manifest is None:
            result = process_mesh(vertices, faces, operations, normals, uv if has_uv else None, groups)
            manifest = _write_compiled({'schema_version': 1, 'source_entity_id': entity['id'], 'source_kind': entity['kind'], 'source': {'material': entity.get('material', 'default')}, 'features': {}}, directory, result)
            paths = {manifest[k] for k in ('path', 'binary_path', 'glb_path')} | {p['path'] for p in manifest['parts']}
            manifest['artifact_hashes'] = {p: hashlib.sha256((directory / p).read_bytes()).hexdigest() for p in sorted(paths)}
            manifest['artifact_sha256'] = manifest['artifact_hashes']['mesh.ply']; manifest['operation_identity'] = key
            manifest['manifest_payload_sha256'] = hashlib.sha256(json.dumps(manifest, sort_keys=True, allow_nan=False).encode()).hexdigest()
            atomic_json(cache, manifest)
        for name in ('path', 'binary_path', 'glb_path', 'manifest_path'):
            manifest[name] = (directory / manifest[name]).relative_to(project).as_posix()
        for part in manifest['parts']:
            part['path'] = (directory / part['path']).relative_to(project).as_posix()
        manifest['operation_identity'] = key; entity['geometry'] = manifest
        reports = manifest['features']['geometry_operations']
        records.append({'entity_id': entity['id'], 'identity': key, 'cache_hit': cache_hit,
                        'operations': reports, 'status': _operation_status(reports)})
    snapshot['geometry_operation_results'] = records
    return records


def _json_result(result):
    if isinstance(result, np.ndarray):
        return result.tolist()
    if isinstance(result, np.generic):
        return result.item()
    if isinstance(result, dict):
        return {k: _json_result(v) for k, v in result.items()}
    if isinstance(result, (list, tuple)):
        return [_json_result(v) for v in result]
    return result


def _entity_arrays(snapshot, project_dir, eid, *, world=False):
    from .physics import entity_meshes, scene_transforms
    entity = next((e for e in snapshot['entities'] if e['id'] == eid), None)
    if entity is None:
        raise ValueError('Unknown geometry entity: ' + str(eid))
    meshes, reason = entity_meshes(entity, project_dir)
    if reason:
        raise ValueError('Geometry producer needs triangle input: ' + reason)
    vertices, faces, offset = [], [], 0
    transform = scene_transforms(snapshot)[0][eid] if world else np.eye(4)
    for mesh in meshes:
        points = mesh['vertices'] @ transform[:3, :3].T + transform[:3, 3]
        vertices.extend(points); faces.extend(mesh['faces'] + offset); offset += len(points)
    return np.asarray(vertices), np.asarray(faces, dtype=int)


def dispatch_geometry(service, name, args):
    """Execute geometry work through the shared service and revision transaction."""
    from .snapshot import prepare_snapshot
    source = service.store.snapshot(); base_revision = source['revision']
    expected = args.get('expected_revision', base_revision)
    if expected != base_revision:
        from .store import RevisionConflict
        raise RevisionConflict(f'Expected revision {expected}; current is {base_revision}')
    params = {k: copy.deepcopy(v) for k, v in args.items() if k not in {'entity_id', 'id', 'expected_revision', 'expected_basis', 'vertices', 'faces', 'normals', 'uv'}}
    op = {'geometry.simplify': 'simplify', 'geometry.repair': 'repair', 'geometry.uv': 'uv_atlas', 'geometry.field': 'field_displace'}.get(name)
    if 'vertices' in args:
        if name == 'geometry.intersections':
            return surface_intersections(args['vertices'], args['faces'], **params)
        if op is None:
            raise ValueError('Raw arrays are supported by mesh producers and intersections')
        result = process_mesh(args['vertices'], args['faces'], [{'op': op, **params}], args.get('normals'), args.get('uv'))
        return _json_result(result)
    eid = args.get('entity_id', args.get('id'))
    if name in {'geometry.contact', 'geometry.clearance'}:
        snapshot = prepare_snapshot(source, service.store.project_dir)
        va, fa = _entity_arrays(snapshot, service.store.project_dir, args['a'], world=True)
        vb, fb = _entity_arrays(snapshot, service.store.project_dir, args['b'], world=True)
        if name == 'geometry.contact':
            return {'revision': base_revision, **contact_measurement(va, fa, vb, fb)}
        result = solve_clearance(va, fa, vb, fb, direction=args['direction'], gap_m=args.get('gap_m', 0), max_translation_m=args['max_translation_m'], tolerance_m=args.get('tolerance_m', 0.0000001))
        if result['status'] != 'solved':
            return {'revision': base_revision, **result}
        entity = next(e for e in source['entities'] if e['id'] == args['a'])
        delta = np.asarray(result['translation'])
        if entity.get('parent'):
            from .physics import scene_transforms
            parent = scene_transforms(snapshot)[0][entity['parent']]
            delta = np.linalg.solve(parent[:3, :3], delta)
        entity['position'] = (np.asarray(entity.get('position', [0, 0, 0])) + delta).tolist()
        commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + name}, base_revision)
        return {**result, 'revision': commit['revision'], 'effects': commit['effects']}
    entity = next((e for e in source['entities'] if e['id'] == eid), None)
    if entity is None:
        raise ValueError('Unknown geometry entity: ' + str(eid))
    if name == 'geometry.intersections':
        snapshot = prepare_snapshot(source, service.store.project_dir)
        v, f = _entity_arrays(snapshot, service.store.project_dir, eid)
        return {'entity_id': eid, 'revision': base_revision, **surface_intersections(v, f, **params)}
    if name == 'geometry.refine':
        if entity['kind'] != 'terrain':
            raise ValueError('Geometry refinement requires a procedural terrain entity')
        entity['params'], report = refine_terrain_params(entity.get('params', {}), **params)
        result = {'entity_id': eid, **report}
    elif op:
        entity.setdefault('params', {}).setdefault('geometry_operations', []).append({'op': op, **params})
        snapshot = prepare_snapshot(source, service.store.project_dir)
        record = next((x for x in snapshot.get('geometry_operation_results', []) if x['entity_id'] == eid), None)
        if record is None:
            raise RuntimeError('Normal snapshot route did not execute the requested geometry producer')
        result = record
    else:
        raise ValueError('Unknown geometry operation: ' + name)
    commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + name}, base_revision)
    return {**_json_result(result), 'revision': commit['revision'], 'effects': commit['effects']}

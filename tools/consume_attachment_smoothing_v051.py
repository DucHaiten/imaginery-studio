"""Read retained source bytes and independently reconstruct its declared geometry.

No Imaginery producer, source reader, subdivision, normal or UV helper is used.
This script checks source artifacts; actual GLB and native playback are separate.
"""
from pathlib import Path
import argparse, copy, hashlib, io, json
import numpy as np
from scipy import sparse


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_ref(ref, root):
    path = Path(ref['path'])
    if not path.is_absolute():
        path = root / path
    if sha(path) != ref.get('sha256', ref.get('artifact_sha256')):
        raise ValueError('Retained reference hash differs: ' + str(path))
    return path


def ply(path):
    # Read the exact declared little-endian source layout, independently of
    # the application's mesh parser. Reject any unsupported layout.
    data = Path(path).read_bytes()
    header, body = data.split(b'end_header\n', 1)
    lines = header.decode('ascii').splitlines()
    assert lines[:2] == ['ply', 'format binary_little_endian 1.0']
    n = int(next(x for x in lines if x.startswith('element vertex ')).split()[-1])
    f = int(next(x for x in lines if x.startswith('element face ')).split()[-1])
    fields = [x.split()[-1] for x in lines if x.startswith('property float ')]
    assert fields == ['x', 'y', 'z', 'nx', 'ny', 'nz', 'u', 'v']
    assert 'property list uchar int vertex_indices' in lines
    vertices = np.frombuffer(body, dtype='<f4', count=n * 8).reshape(n, 8).astype(float)
    records = np.frombuffer(body, dtype=np.dtype([('count', 'u1'), ('indices', '<i4', (3,))]),
                            count=f, offset=n * 32)
    assert np.all(records['count'] == 3) and len(body) == n * 32 + f * 13
    return vertices[:, :3], records['indices'].astype(np.int64), vertices[:, 3:6], vertices[:, 6:8]


def subdivide(values, polygons):
    """Direct per-face/edge/vertex Catmull-Clark rules, no application code."""
    points = [values[face].mean(axis=0) for face in polygons]
    edge_faces = {}; vertex_faces = [set() for _ in values]
    neighbors = [set() for _ in values]
    directed = {}
    for fi, face in enumerate(polygons):
        for i, a in enumerate(face):
            b = int(face[(i + 1) % len(face)]); a = int(a)
            edge = tuple(sorted((a, b)))
            edge_faces.setdefault(edge, []).append(fi)
            directed.setdefault(edge, []).append((a, b))
            vertex_faces[a].add(fi); neighbors[a].add(b); neighbors[b].add(a)
    edges = sorted(edge_faces)
    assert all(len(owners) <= 2 for owners in edge_faces.values())
    orientation_errors = sum(len(v) == 2 and v[0] == v[1] for v in directed.values())
    boundary_neighbors = [set() for _ in values]
    edge_points = []
    for a, b in edges:
        owners = edge_faces[(a, b)]
        if len(owners) == 1:
            edge_points.append((values[a] + values[b]) / 2)
            boundary_neighbors[a].add(b); boundary_neighbors[b].add(a)
        else:
            edge_points.append((values[a] + values[b] + points[owners[0]] + points[owners[1]]) / 4)
    revised = []
    for i, p in enumerate(values):
        boundary = sorted(boundary_neighbors[i])
        if boundary:
            assert len(boundary) == 2
            revised.append((6 * p + values[boundary[0]] + values[boundary[1]]) / 8)
        elif vertex_faces[i]:
            n = len(vertex_faces[i]); incident = sorted(vertex_faces[i]); adjacent = sorted(neighbors[i])
            f = np.mean(np.asarray(points)[incident], axis=0)
            r = np.mean((values[adjacent] + p) / 2, axis=0)
            revised.append((f + 2 * r + (n - 3) * p) / n)
        else:
            revised.append(p)
    n = len(values); edge_index = {e: n + i for i, e in enumerate(edges)}
    children = []
    for fi, face in enumerate(polygons):
        for k, vertex in enumerate(face):
            children.append([int(vertex), edge_index[tuple(sorted((int(vertex), int(face[(k + 1) % len(face)]))))],
                             n + len(edges) + fi,
                             edge_index[tuple(sorted((int(vertex), int(face[(k - 1) % len(face)]))))]])
    return np.vstack((revised, edge_points, points)), np.asarray(children, np.int64), orientation_errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', type=Path, default=Path('/workspace/scratch/47c37268c3bc/hair_catmull_work/attempt_c/project'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--before-source', type=Path)
    parser.add_argument('--attachment', default='face-actor-scalp-hair')
    args = parser.parse_args(); root = args.project.resolve()
    before = json.loads((args.before_source or root.parent / 'before-source.json').read_text())
    after = json.loads((root / 'project.json').read_text())
    eid = args.attachment
    child = next(e for e in after['entities'] if e['id'] == eid)
    part = child['geometry']['parts'][0]
    record_ref = part['authoring'].get('quad_smoothing', part['authoring'].get('catmull_clark_diagnostic'))
    record = json.loads(read_ref(record_ref, root).read_text())
    with np.load(read_ref(record['correspondence'], root), allow_pickle=False) as a:
        mapping = {k: a[k].copy() for k in a.files}
    for new, old in [('input_welded_vertex_indices','input_obj_vertex_indices'), ('source_welded_quads','source_obj_quads'), ('refined_welded_quads','refined_obj_quads')]:
        if new in mapping: mapping[old] = mapping[new]
    old_positions, old_faces, old_normals, old_uv = ply(read_ref(record['input_mesh'], root))
    positions, faces, normals, uv = ply(read_ref(part, root))
    expected = copy.deepcopy(before)
    next(e for e in expected['entities'] if e['id'] == eid)['geometry'] = copy.deepcopy(child['geometry'])
    expected['actor_attachments'][eid] = copy.deepcopy(after['actor_attachments'][eid])
    expected['revision'] = before['revision'] + 1
    checks = {'only_child_geometry_binding_revision_changed': after == expected}
    old_binding = json.loads(read_ref(record['input_binding'], root).read_text())
    parent = before['actors'][old_binding['parent_actor_id']]
    parent_part = next(p for p in parent['rest_mesh']['parts'] if p['id'] == old_binding['parent_part_id'])
    with np.load(read_ref(old_binding['coordinates'], root), allow_pickle=False) as a:
        anchor = a['anchor_vertex_indices'].copy() + parent_part['vertex_start']
        parent_positions = np.asarray(parent['rest_mesh']['vertices'])[anchor]
        if 'anchor_barycentric_weights' in a:
            parent_positions = np.sum(parent_positions * a['anchor_barycentric_weights'][:, :, None], axis=1)
        effective = np.asarray(old_positions + parent_positions - a['anchor_rest_positions'], '<f4').astype(float)
    obj_indices = mapping['input_obj_vertex_indices']
    ids, first = np.unique(obj_indices, return_index=True)
    cage = effective[first]
    checks['complete_source_welding_indices'] = np.array_equal(ids, np.arange(len(cage)))
    checks['current_effective_rest_preserved'] = np.array_equal(effective, mapping['source_effective_rest_positions'])
    checks['welded_cage_preserves_every_uv_copy'] = np.array_equal(cage[obj_indices], effective)
    checks['retained_cage_exact'] = np.array_equal(cage, mapping['source_welded_control_positions'])
    polygons = mapping['source_obj_quads']; source_uv_quads = mapping['source_uv_split_quads']
    triangulated = np.stack((source_uv_quads[:, [0, 1, 2]], source_uv_quads[:, [0, 2, 3]]), axis=1).reshape(-1, 3)
    checks['source_quads_reconstruct_exact_input_faces'] = np.array_equal(triangulated, old_faces)
    checks['source_quad_welding_agrees'] = np.array_equal(obj_indices[source_uv_quads], polygons)
    # Keep an unrelated deterministic probe beside geometry so the retained
    # affine stencil is checked for more than a coincident surface realization.
    rng = np.random.default_rng(681109)
    probe = rng.standard_normal((len(cage), 6))
    values = np.concatenate((cage, probe), axis=1)
    orientation_errors = []
    for _ in range(record['report']['levels']):
        values, polygons, errors = subdivide(values, polygons)
        orientation_errors.append(errors)
    operator = sparse.csr_matrix((mapping['position_operator_data'], mapping['position_operator_indices'],
                                  mapping['position_operator_indptr']), shape=tuple(mapping['position_operator_shape']))
    operator_result = operator @ np.concatenate((cage, probe), axis=1)
    max_operator_error = float(np.max(np.abs(operator_result - values)))
    checks['independent_subdivision_matches_retained_operator'] = max_operator_error <= 64 * np.finfo(float).eps
    checks['independent_refined_polygons_exact'] = np.array_equal(polygons, mapping['refined_obj_quads'])
    independent_positions = np.asarray(values[:, :3], '<f4').astype(float)
    welded_ids = mapping['render_welded_vertex_indices']
    checks['render_positions_follow_independent_smoothing'] = np.array_equal(positions, independent_positions[welded_ids])
    # Build face geometric normals and normalize on welded geometry, independently
    # of the application's authoring helper. PLY normals are Float32.
    welded_faces = welded_ids[faces]
    # Independently subdivide each source unit-square domain. Preserve the
    # original triangle diagonal when selecting each refined geometry split.
    parameter_cells = np.broadcast_to(np.array([[0.,0.],[1.,0.],[1.,1.],[0.,1.]]), (len(source_uv_quads),4,2)).copy()
    cell_owners = np.arange(len(source_uv_quads))
    for _ in range(record['report']['levels']):
        children = []
        for cell in parameter_cells:
            center = cell.mean(axis=0)
            for k in range(4):
                children.append([cell[k], (cell[k]+cell[(k+1)%4])/2, center, (cell[k]+cell[(k-1)%4])/2])
        parameter_cells = np.asarray(children); cell_owners = np.repeat(cell_owners,4)
    expected_triangles = []; expected_source_faces = []; expected_stencils = []
    for pi, cell in enumerate(parameter_cells):
        diagonal = cell[:,0]-cell[:,1]
        pattern = ((0,1,2),(0,2,3))
        if any(min(diagonal[list(tri)])<0<max(diagonal[list(tri)]) for tri in pattern): pattern=((0,1,3),(1,2,3))
        assert not any(min(diagonal[list(tri)])<0<max(diagonal[list(tri)]) for tri in pattern)
        for tri in pattern:
            expected_triangles.append(polygons[pi,list(tri)])
            expected_source_faces.append(2*cell_owners[pi]+int(np.mean(diagonal[list(tri)])<0))
            stencils = []
            for corner in tri:
                u,v = cell[corner]
                weights = (1-u,u-v,v,0.) if v<=u else (1-v,0.,u,v-u)
                stencils.append(tuple(sorted((int(i),float(w)) for i,w in zip(source_uv_quads[cell_owners[pi]],weights) if w>0)))
            expected_stencils.append(stencils)
    checks['actual_triangle_topology_matches_independent_subdivision'] = np.array_equal(welded_faces,np.asarray(expected_triangles))
    checks['source_triangle_ancestry_exact'] = np.array_equal(mapping['triangle_source_face_indices'],np.asarray(expected_source_faces))
    actual_stencils = [tuple(sorted((int(i),float(w)) for i,w in zip(ids,weights) if w>0)) for ids,weights in zip(mapping['render_uv_source_corner_indices'],mapping['render_uv_source_corner_weights'])]
    checks['every_uv_corner_has_exact_source_stencil'] = all(actual_stencils[int(vertex)]==expected_stencils[fi][ci] for fi,face in enumerate(faces) for ci,vertex in enumerate(face))
    vertex_keys = [(int(welded_ids[i]),actual_stencils[i]) for i in range(len(positions))]
    checks['distinct_authored_seams_keep_distinct_output_vertices'] = len(vertex_keys)==len(set(vertex_keys))
    crosses = np.cross(independent_positions[welded_faces[:, 1]] - independent_positions[welded_faces[:, 0]],
                       independent_positions[welded_faces[:, 2]] - independent_positions[welded_faces[:, 0]])
    accumulated = np.zeros_like(independent_positions)
    for i in range(3): np.add.at(accumulated, welded_faces[:, i], crosses)
    lengths = np.linalg.norm(accumulated, axis=1)
    generated_normals = accumulated / lengths[:, None]
    normal_error = float(np.max(np.abs(normals - generated_normals[welded_ids])))
    checks['all_triangles_and_normals_nondegenerate'] = bool(np.all(np.linalg.norm(crosses, axis=1) > 0) and np.all(lengths > 0))
    checks['normals_follow_independent_welded_geometry'] = normal_error <= 8 * np.finfo(np.float32).eps
    source_corner_ids = mapping['render_uv_source_corner_indices']; source_weights = mapping['render_uv_source_corner_weights']
    expected_uv = np.sum(old_uv[source_corner_ids] * source_weights[:, :, None], axis=1)
    checks['uv_reconstructs_source_corner_mapping'] = np.array_equal(uv, np.asarray(expected_uv, '<f4').astype(float))
    checks['uv_weights_are_convex'] = bool(np.all(source_weights >= 0) and np.all(source_weights.sum(axis=1) == 1))
    def areas(a):
        x, y = a[:, 1] - a[:, 0], a[:, 2] - a[:, 0]
        return (x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]) / 2
    original_area = areas(old_uv[old_faces]); refined_area = areas(uv[faces])
    source_face = mapping['triangle_source_face_indices']
    checks['each_refined_uv_triangle_keeps_original_orientation'] = bool(np.all(refined_area != 0) and np.all(np.sign(refined_area) == np.sign(original_area[source_face])))
    coverage_error = np.bincount(source_face, weights=refined_area, minlength=len(original_area)) - original_area
    checks['uv_bounds_preserved'] = np.array_equal(uv.min(axis=0), old_uv.min(axis=0)) and np.array_equal(uv.max(axis=0), old_uv.max(axis=0))
    checks['material_assignment_preserved'] = part['material'] == next(e for e in before['entities'] if e['id'] == eid)['geometry']['parts'][0]['material']
    checks['no_inconsistent_shared_edge_directions'] = not any(orientation_errors)
    checks = {key: bool(value) for key, value in checks.items()}
    result = {'schema': 'imaginery.independent-smoothing-source-audit.v2', 'passed': all(checks.values()),
        'checks': checks, 'source': {'path': str(root / 'project.json'), 'sha256': sha(root / 'project.json')},
        'consumer_sha256': sha(__file__), 'method': 'Independent binary PLY reader and direct per-face/edge/vertex subdivision; no Imaginery imports',
        'measurements': {'source_vertices': len(old_positions), 'control_vertices': len(cage), 'output_vertices': len(positions),
            'output_triangles': len(faces), 'maximum_operator_component_error': max_operator_error,
            'maximum_normal_component_error': normal_error,
            'maximum_uv_signed_area_error': float(np.max(np.abs(coverage_error))), 'orientation_error_counts': orientation_errors},
        'limits': ['Source artifact and retained mapping audit only.', 'Animation, native/GLB correspondence and relocated reopening require separate actual consumers.',
                   'Retained sparse operator checked on actual geometry and six deterministic probe channels, not every possible vector.']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists(): raise FileExistsError(args.output)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps(result, indent=2)); raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__': main()

"""Retain source jaw weights, ordered boundaries, and sagittal inspection data.

This is isolated source analysis. It does not import or modify Studio code.
"""
from collections import Counter
from pathlib import Path
import json

import numpy as np
import trimesh

from inspect_assets import ROOT, HEAD_REFERENCE, identity, obj


def boundary_loops(faces):
    edges = np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    edges, count = np.unique(edges, axis=0, return_counts=True)
    adjacency = {}
    for x, y in edges[count == 1]:
        adjacency.setdefault(int(x), []).append(int(y))
        adjacency.setdefault(int(y), []).append(int(x))
    assert all(len(row) == 2 for row in adjacency.values())
    loops, visited = [], set()
    for start in sorted(adjacency):
        if start in visited:
            continue
        loop, previous, current = [start], None, start
        while True:
            following = next(x for x in adjacency[current] if x != previous)
            if following == start:
                break
            assert following not in loop
            loop.append(following)
            previous, current = current, following
        loops.append(loop)
        visited.update(loop)
    return loops


def bounds(points):
    return {'minimum_m': points.min(0).tolist(), 'maximum_m': points.max(0).tolist(),
            'centroid_m': points.mean(0).tolist()}


def save_new(path, value):
    encoded = json.dumps(value, indent=2) + '\n'
    if path.exists():
        assert path.read_text() == encoded, path
    else:
        path.write_text(encoded)


def main():
    out = ROOT / 'inspection'
    base = obj(ROOT / 'reference/makehuman_base.obj')
    vertices = base['vertices']
    initial = json.loads((out / 'inspection.json').read_text())
    affine = np.array(initial['obj_to_head_affine'])
    head = vertices @ affine[:3] + affine[3]
    rig_path = ROOT / 'reference/default.mhskel'
    weights_path = ROOT / 'reference/default_weights.mhw'
    rig = json.loads(rig_path.read_text())
    source_weights = json.loads(weights_path.read_text())
    bone_names = list(source_weights['weights'])
    descendants = {'jaw'}
    while True:
        expanded = descendants | {name for name, bone in rig['bones'].items()
                                  if bone['parent'] in descendants}
        if expanded == descendants:
            break
        descendants = expanded

    # Follow the documented source loading convention: Float32 total per source
    # vertex, normalize every bone, merge duplicate rows, then threshold each
    # normalized bone weight. The source dictionaries retain JSON ordering.
    totals = np.zeros(len(vertices), dtype=np.float32)
    duplicates = {}
    for name, rows in source_weights['weights'].items():
        for index, weight in rows:
            totals[index] += weight
        counts = Counter(index for index, _ in rows)
        duplicates[name] = sum(count - 1 for count in counts.values())
    normalized = np.zeros((len(bone_names), len(vertices)), dtype=np.float32)
    for bone_index, name in enumerate(bone_names):
        by_vertex = {}
        for index, weight in source_weights['weights'][name]:
            by_vertex[index] = by_vertex.get(index, 0.) + weight / totals[index]
        for index, weight in by_vertex.items():
            packed = np.float32(weight)
            if packed > 0.0001:
                normalized[bone_index, index] = packed
    normalized[bone_names.index('root'), totals == 0] = 1.
    descendant_indices = np.array([i for i, name in enumerate(bone_names) if name in descendants], dtype=np.int32)
    aggregate = normalized[descendant_indices].sum(axis=0, dtype=np.float64)
    trace = np.load(HEAD_REFERENCE / 'source-mapping.npz', allow_pickle=False)
    crop_vertices, crop_faces = trace['crop_vertices'], trace['crop_faces']
    crop_refs = trace['template_vertex_indices']
    jaw = rig['bones']['jaw']
    point_names = [jaw['head'], jaw['tail']] + rig['planes'][jaw['rotation_plane']]
    frame_points = {name: {'base_vertex_indices': rig['joints'][name],
                          'head_position_m': head[rig['joints'][name]].mean(0).tolist()}
                    for name in dict.fromkeys(point_names)}
    hinge = np.array(frame_points[jaw['head']]['head_position_m'])
    tail = np.array(frame_points[jaw['tail']]['head_position_m'])
    plane = np.array([frame_points[name]['head_position_m']
                      for name in rig['planes'][jaw['rotation_plane']]])
    plane_normal = np.cross(plane[1] - plane[0], plane[2] - plane[0])
    plane_normal /= np.linalg.norm(plane_normal)
    arrays_path = out / 'default-jaw-binding.npz'
    arrays = dict(bone_names=np.array(bone_names),
                        raw_total_float32=totals,
                        normalized_bone_weights_float32=normalized,
                        jaw_descendant_bone_indices=descendant_indices,
                        jaw_weight_full_base_float64=aggregate,
                        crop_source_vertex_indices=crop_refs,
                        crop_jaw_weight_float64=aggregate[crop_refs],
                        crop_active_support=aggregate[crop_refs] > 0,
                        hinge_head_m=hinge, jaw_tail_head_m=tail,
                        ordered_plane_head_m=plane, ordered_plane_normal=plane_normal)
    if arrays_path.exists():
        with np.load(arrays_path, allow_pickle=False) as previous:
            assert set(previous.files) == set(arrays)
            assert all(np.array_equal(previous[k], value) for k, value in arrays.items())
    else:
        np.savez_compressed(arrays_path, **arrays)
    reference = {
        'repository': 'makehumancommunity/makehuman',
        'commit': 'a8bc2d54ff0ac92e78ff71431b1023eda42bf482',
        'file': 'makehuman/shared/animation.py',
        'url': 'https://github.com/makehumancommunity/makehuman/blob/a8bc2d54ff0ac92e78ff71431b1023eda42bf482/makehuman/shared/animation.py',
        'function': 'VertexBoneWeights._build_vertex_weights_data',
        'scope': 'Algorithm reference read from upstream; program source not copied into the asset data or Studio.'}
    selected = [455, 467, 509, 468, 474, 520, 554, 523, 493, 494, 513, 495, 991,
                15006, 15010, 15041, 15069, 15077, 15111]
    source_report = {
        'schema': 'imaginery.oral-source-jaw-binding-inspection.v051',
        'rig': identity(rig_path), 'weights': identity(weights_path),
        'rig_license': rig['license'], 'weights_license': source_weights['license'],
        'jaw_bone': jaw, 'source_descendants': sorted(descendants),
        'weighted_descendants': [bone_names[i] for i in descendant_indices],
        'frame_points': frame_points, 'ordered_plane': rig['planes'][jaw['rotation_plane']],
        'ordered_plane_normal': plane_normal.tolist(),
        'jaw_direction_head_m': (tail - hinge).tolist(),
        'jaw_length_m': float(np.linalg.norm(tail - hinge)),
        'opening_axis': {'head_axis': [1., 0., 0.],
                         'sign': 'Positive angle about head +X moves the anterior lower jaw down and posteriorly.',
                         'basis': 'Sign checked from retained head axes and jaw head-to-tail geometry; source plane determines the same unoriented transverse axis.'},
        'interpretation': 'The official default rig explicitly uses the posterior joint-mouth helper as jaw head and body vertex 991 as jaw tail. The joint-jaw helper centre is not this rig tail.',
        'normalization_reference': reference,
        'normalization': 'Accumulate source totals in Float32 in JSON bone/row order; divide each bone row by its source-vertex total; merge duplicate bone/vertex rows; store Float32; discard each normalized bone weight <= 0.0001; assign zero-total vertices to root. No post-threshold renormalization. Aggregate jaw plus all retained descendants in Float64.',
        'raw_total_min': float(totals.min()), 'raw_total_max': float(totals.max()),
        'source_duplicate_rows': int(sum(duplicates.values())),
        'raw_unweighted_vertices': int(np.count_nonzero(totals == 0)),
        'full_base_jaw_vertices': int(np.count_nonzero(aggregate)),
        'crop_jaw_vertices_including_seam_duplicates': int(np.count_nonzero(aggregate[crop_refs])),
        'crop_jaw_support_bounds': bounds(head[crop_refs[aggregate[crop_refs] > 0]]),
        'crop_jaw_max_weight': float(aggregate[crop_refs].max()),
        'selected_vertex_weights': [{'base_vertex': i, 'head_position_m': head[i].tolist(),
                                     'aggregate_jaw_weight': float(aggregate[i]),
                                     'source_total_float32': float(totals[i])} for i in selected],
        'derived_arrays': identity(arrays_path),
        'precision_scope': 'Standalone re-evaluation of inspected upstream loading convention, not execution of the complete upstream MakeHuman application.'}
    save_new(out / 'jaw-binding.json', source_report)

    teeth = np.load(out / 'teeth_base-source-arrays.npz', allow_pickle=False)
    lining_faces = teeth['triangle_vertices'][np.all(teeth['component_ids'][teeth['triangle_vertices']] == 0, axis=1)]
    rings = boundary_loops(lining_faces)
    lining_report = []
    for ring in rings:
        ownership = Counter(teeth['vertex_ownership'][ring])
        lining_report.append({'ordered_source_vertex_indices': ring, 'vertex_count': len(ring),
                              'mapping_ownership_counts': {str(k): int(v) for k, v in ownership.items()},
                              **bounds(teeth['mapped_head_vertices'][ring])})
    body_rings = boundary_loops(crop_faces)
    midpoint_refs = crop_refs[:len(crop_vertices)]
    midline = np.flatnonzero((np.abs(crop_vertices[:, 0] - affine[3, 0]) < 0.00000001) &
                            (crop_vertices[:, 1] > -.03) & (crop_vertices[:, 1] < .10) &
                            (crop_vertices[:, 2] > -.115) & (crop_vertices[:, 2] < -.03))
    edges = np.unique(np.sort(np.vstack([crop_faces[:, [0, 1]], crop_faces[:, [1, 2]],
                                        crop_faces[:, [2, 0]]]), axis=1), axis=0)
    medial_edges = edges[np.all(np.isin(edges, midline), axis=1)]
    body_report = {
        'schema': 'imaginery.oral-source-boundary-inspection.v051',
        'teeth_lining_component': 0, 'lining_boundaries': lining_report,
        'interpretation': 'The 1852-vertex component is an open continuous oral support/lining surface. The 144-vertex loop traverses its broad outer gum/mouth perimeter; the 24-vertex loop is posterior. It is not a sealed oral cavity.',
        'retained_lining_transition_triangles': np.flatnonzero((teeth['triangle_ownership'] == 0) &
                                        np.all(teeth['component_ids'][teeth['triangle_vertices']] == 0, axis=1)).tolist(),
        'body_crop_boundaries': [{'crop_vertex_indices': ring,
                                 'source_vertex_indices': midpoint_refs[ring].tolist(),
                                 **bounds(crop_vertices[ring])} for ring in body_rings],
        'body_boundary_interpretation': 'Only the 50-vertex lower crop boundary exists. Lip rims are folds of the connected body surface, not free boundary edges.',
        'medial_source_edges': midpoint_refs[medial_edges].tolist(),
        'medial_vertices': [{'crop_vertex': int(i), 'source_vertex': int(midpoint_refs[i]),
                            'head_position_m': crop_vertices[i].tolist(),
                            'jaw_weight': float(aggregate[midpoint_refs[i]])} for i in midline],
        'occluding_upper_triangles': [{'crop_triangle': i, 'source_vertices': midpoint_refs[crop_faces[i]].tolist()}
                                     for i in [587, 5032]],
        'source_lip_fold': {'upper': [467, 509, 468, 474, 520, 537, 554],
                            'lower': [523, 493, 494, 513, 495],
                            'note': 'These are actual medial source edge chains, listed from outer upper lip into the mouth and from inner lower lip outward. They are observations, not a complete authored control ring.'}}
    for chain in body_report['source_lip_fold'].values():
        if isinstance(chain, list):
            existing = {tuple(sorted(row)) for row in midpoint_refs[edges]}
            assert all(tuple(sorted([a, b])) in existing for a, b in zip(chain, chain[1:]))
    save_new(out / 'source-boundaries.json', body_report)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    tongue = np.load(out / 'tongue01-source-arrays.npz', allow_pickle=False)
    sections = []
    specs = [('Body source', crop_vertices, crop_faces, '#39434c'),
             ('Oral lining', teeth['mapped_head_vertices'], lining_faces, '#c25379'),
             ('Teeth', teeth['mapped_head_vertices'], teeth['triangle_vertices'][np.all(teeth['component_ids'][teeth['triangle_vertices']] != 0, axis=1)], '#5177b8'),
             ('Tongue', tongue['mapped_head_vertices'], tongue['triangle_vertices'], '#36866d')]
    for label, positions, triangles, colour in specs:
        mesh = trimesh.Trimesh(positions, triangles, process=False)
        segments = trimesh.intersections.mesh_plane(mesh, [1., 0., 0.], [affine[3, 0] + .000001, 0., 0.])
        sections.append((label, segments[:, :, [1, 2]] * 1000, colour))
    fig, axes = plt.subplots(1, 2, figsize=(12, 6.1), constrained_layout=True)
    for ax in axes:
        for label, segments, colour in sections:
            ax.add_collection(LineCollection(segments, colors=colour, linewidths=1.5, label=label))
        ax.set_aspect('equal')
        ax.set_xlabel('Head y (mm), posterior to the right')
        ax.set_ylabel('Head z (mm)')
        ax.grid(alpha=.2)
    axes[0].set_xlim(-30, 85); axes[0].set_ylim(-115, -25)
    axes[0].plot([hinge[1]*1000, tail[1]*1000], [hinge[2]*1000, tail[2]*1000], '--', color='#785923')
    axes[0].scatter([hinge[1]*1000], [hinge[2]*1000], color='#785923', s=28)
    axes[0].annotate('Official jaw head', hinge[[1, 2]]*1000, xytext=(-7, 10), textcoords='offset points', ha='right', fontsize=8)
    axes[0].legend(loc='lower right', fontsize=8)
    axes[0].set_title('Retained body and fitted source oral geometry')
    axes[1].set_xlim(-25, -6); axes[1].set_ylim(-69, -47)
    for i in [467, 509, 468, 474, 520, 554, 523, 493, 494, 513, 495]:
        p = head[i, [1, 2]] * 1000
        axes[1].scatter(*p, color='#222222', s=10)
        axes[1].annotate(str(i), p, xytext=(4, 2), textcoords='offset points', fontsize=7)
    axes[1].set_title('Actual lip folds, full-base source vertex IDs')
    fig.suptitle('Source-data section 1 micrometre off centre; inspection only, not a native render', fontsize=10)
    image_path = out / 'source-mouth-section.png'
    assert not image_path.exists()
    fig.savefig(image_path, dpi=125)
    plt.close(fig)
    print(json.dumps({'jaw_arrays': identity(arrays_path), 'jaw_report': identity(out / 'jaw-binding.json'),
                      'boundaries': identity(out / 'source-boundaries.json'),
                      'section': identity(image_path),
                      'jaw_support_vertices': source_report['crop_jaw_vertices_including_seam_duplicates'],
                      'lining_loop_lengths': [len(x) for x in rings]}, indent=2))


if __name__ == '__main__':
    main()

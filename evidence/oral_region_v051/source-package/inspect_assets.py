"""Inspect retained oral source data without modifying a Studio application."""
from pathlib import Path
from collections import Counter
import hashlib
import json
import numpy as np
import trimesh
from PIL import Image

ROOT = Path(__file__).resolve().parent
HEAD_REFERENCE = Path('/workspace/scratch/fd1dccedd6db/face_normal_native/attempt_b/project/references/anatomical_source')


def identity(path):
    raw = path.read_bytes()
    return {'path': str(path), 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
            'git_blob_sha1': hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()}


def obj(path):
    vertices, uv, normals, polygons, groups = [], [], [], [], []
    group = ''; materials = []
    for line in path.read_text().splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        key = fields[0]
        if key == 'v': vertices.append([float(v) for v in fields[1:4]])
        elif key == 'vt': uv.append([float(v) for v in fields[1:3]])
        elif key == 'vn': normals.append([float(v) for v in fields[1:4]])
        elif key == 'g': group = ' '.join(fields[1:])
        elif key in {'usemtl', 'mtllib'}: materials.append(line)
        elif key == 'f':
            polygons.append([[int(x) - 1 if x else -1 for x in item.split('/')]
                             for item in fields[1:]])
            groups.append(group)
    faces, face_uv, polygon_ids = [], [], []
    for p, polygon in enumerate(polygons):
        for i in range(1, len(polygon) - 1):
            corners = [polygon[0], polygon[i], polygon[i+1]]
            faces.append([c[0] for c in corners])
            face_uv.append([c[1] if len(c) > 1 else -1 for c in corners])
            polygon_ids.append(p)
    return {'vertices': np.asarray(vertices), 'uv': np.asarray(uv), 'normals': np.asarray(normals),
            'faces': np.asarray(faces), 'face_uv': np.asarray(face_uv),
            'polygon_ids': np.asarray(polygon_ids), 'polygons': polygons, 'groups': groups,
            'material_declarations': materials}


def mapping(path, base):
    header, rows, mode = {}, [], False
    for line in path.read_text().splitlines():
        fields = line.split()
        if not fields or fields[0].startswith('#'): continue
        if fields[0] == 'verts':
            header['verts'] = fields[1:]; mode = True
        elif mode: rows.append(fields)
        else: header[fields[0]] = fields[1:]
    scales = np.asarray([abs(base[int(header[k+'_scale'][0]), axis] -
                             base[int(header[k+'_scale'][1]), axis]) /
                         float(header[k+'_scale'][2]) for axis, k in enumerate('xyz')])
    assert len({len(row) for row in rows}) == 1
    if len(rows[0]) == 1:
        refs = np.asarray([[int(row[0])] * 3 for row in rows])
        weights = np.tile([1., 0., 0.], (len(rows), 1)); offsets = np.zeros((len(rows), 3))
        mode = 'direct_base_vertex'
    else:
        assert len(rows[0]) == 9
        refs = np.asarray([[int(x) for x in row[:3]] for row in rows])
        weights = np.asarray([[float(x) for x in row[3:6]] for row in rows])
        offsets = np.asarray([[float(x) for x in row[6:9]] for row in rows])
        mode = 'three_base_vertices_with_scaled_offsets'
    assert refs.min() >= 0 and refs.max() < len(base)
    coordinates = np.sum(base[refs] * weights[:, :, None], axis=1) + offsets * scales
    return header, refs, weights, offsets, scales, coordinates, mode


def topology(vertices, faces):
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    unique, count = np.unique(edges, axis=0, return_counts=True)
    boundary = unique[count == 1]
    loops = list(trimesh.graph.connected_components(boundary, min_len=1)) if len(boundary) else []
    return {'vertices': len(vertices), 'triangles': len(faces), 'unique_edges': len(unique),
            'boundary_edges': len(boundary), 'boundary_components': [len(x) for x in loops],
            'nonmanifold_edges': int((count > 2).sum()),
            'euler_characteristic': len(vertices)-len(unique)+len(faces),
            'all_boundary_vertices_degree_two': all(v == 2 for v in Counter(boundary.ravel()).values())}


def main():
    derived = ROOT/'inspection'; derived.mkdir(exist_ok=False)
    base_path = HEAD_REFERENCE/'makehuman_base.obj'; base = obj(base_path)
    base_vertices = base['vertices']; group_vertices = {}
    for group, polygon in zip(base['groups'], base['polygons']):
        group_vertices.setdefault(group, set()).update(c[0] for c in polygon)
    with np.load(HEAD_REFERENCE/'source-mapping.npz', allow_pickle=False) as trace:
        crop = trace['crop_vertices']; refs = trace['template_vertex_indices'][:len(crop)]
        affine = np.linalg.lstsq(np.c_[base_vertices[refs], np.ones(len(refs))], crop, rcond=None)[0]
        crop_error = float(np.abs(np.c_[base_vertices[refs], np.ones(len(refs))]@affine-crop).max())
    lower = group_vertices['helper-lower-teeth']; upper = group_vertices['helper-upper-teeth']
    report = {'schema': 'imaginery.oral-source-inspection.v051', 'base': identity(base_path),
              'base_matches_pinned_mirror_blob': identity(base_path)['git_blob_sha1'] == 'd26635e9326e3cca30778fd7b9c00062b03cce09',
              'head_trace': identity(HEAD_REFERENCE/'source-mapping.npz'),
              'obj_to_head_affine': affine.tolist(), 'head_affine_max_error_m': crop_error,
              'arithmetic': 'Decoded decimal inputs evaluated in Float64; upstream proxy.py stores weights and offsets in Float32. These are source inspection arrays, not a claimed bitwise upstream runtime execution.',
              'source_joint_helpers': {}, 'assets': {}}
    for group in ['joint-mouth', 'joint-jaw', 'joint-tongue-1', 'joint-tongue-2', 'joint-tongue-3', 'joint-tongue-4']:
        indices = np.asarray(sorted(group_vertices[group])); centre = base_vertices[indices].mean(0)
        report['source_joint_helpers'][group] = {'base_vertex_indices': indices.tolist(),
                    'obj_centre': centre.tolist(), 'head_centre_m': (np.r_[centre, 1.]@affine).tolist()}
    for folder, stem in [('teeth/teeth_base', 'teeth_base'), ('tongue/tongue01', 'tongue01')]:
        path = ROOT/'assets'/folder/(stem+'.obj'); data = obj(path)
        header, refs, weights, offsets, scales, mapped, mode = mapping(path.with_suffix('.mhclo'), base_vertices)
        vertices, faces = data['vertices'], data['faces']; assert len(mapped) == len(vertices)
        mesh = trimesh.Trimesh(vertices, faces, process=False)
        components = [np.sort(x) for x in trimesh.graph.connected_components(mesh.edges_unique, nodes=np.arange(len(vertices)), min_len=1)]
        components.sort(key=lambda c: int(c.min()))
        component_ids = np.full(len(vertices), -1, dtype=np.int32)
        ownership = np.asarray([1 if set(r) <= lower else 2 if set(r) <= upper else 3 for r in refs], dtype=np.int8)
        if stem == 'tongue01': ownership[:] = 3
        face_ownership = np.asarray([row[0] if len(set(row)) == 1 else 0 for row in ownership[faces]], dtype=np.int8)
        rows = []
        for index, c in enumerate(components):
            component_ids[c] = index; fids = np.flatnonzero(np.isin(faces[:,0], c))
            original = faces[fids]; local = np.searchsorted(c, original)
            assert np.array_equal(c[local], original)
            row = {'component_id': index, 'original_vertex_indices': c.tolist(),
                   'triangle_indices': fids.tolist(), 'topology': topology(vertices[c], local),
                   'ownership_vertex_counts': {str(k): int(v) for k, v in Counter(ownership[c]).items()},
                   'ownership_triangle_counts': {str(k): int(v) for k, v in Counter(face_ownership[fids]).items()},
                   'mapping_base_vertices': sorted(set(refs[c].ravel().tolist())),
                   'mapped_head_bounds_m': [(mapped[c]@affine[:3]+affine[3]).min(0).tolist(),
                                             (mapped[c]@affine[:3]+affine[3]).max(0).tolist()]}
            rows.append(row)
        uv = data['uv']; face_uv = data['face_uv']; assert face_uv.min() >= 0 and face_uv.max() < len(uv)
        arrays = derived/(stem+'-source-arrays.npz')
        np.savez_compressed(arrays, original_vertices=vertices, original_uv=uv,
                            triangle_vertices=faces, triangle_uv_indices=face_uv,
                            triangle_source_polygon=data['polygon_ids'],
                            ref_vertices=refs, weights=weights, offsets=offsets, scale_factors=scales,
                            mapped_base_vertices=mapped, mapped_head_vertices=mapped@affine[:3]+affine[3],
                            component_ids=component_ids, vertex_ownership=ownership,
                            triangle_ownership=face_ownership)
        label = {0: 'upper_lower_transition', 1: 'lower_dental_helper', 2: 'upper_dental_helper', 3: 'tongue_helper'}
        asset = {'obj': identity(path), 'mhclo': identity(path.with_suffix('.mhclo')),
                 'material': identity(ROOT/'assets'/folder/header['material'][0]),
                 'obj_vertices': len(vertices), 'obj_uvs': len(uv), 'used_uvs': int(len(np.unique(face_uv))),
                 'obj_normals': len(data['normals']), 'polygons': len(data['polygons']),
                 'polygon_sizes': dict(Counter(len(x) for x in data['polygons'])),
                 'triangles': len(faces), 'group_names': sorted(set(data['groups'])),
                 'material_declarations': data['material_declarations'],
                 'header': header, 'mapping_mode': mode, 'mapping_rows': len(refs),
                 'scale_factors': scales.tolist(), 'weight_min': float(weights.min()),
                 'weight_max': float(weights.max()), 'weight_sum_max_error': float(abs(weights.sum(1)-1).max()),
                 'mapped_vs_authored_obj_maximum_component_difference': float(abs(mapped-vertices).max()),
                 'vertex_ownership_counts': {label[k]:int(v) for k,v in Counter(ownership).items()},
                 'triangle_ownership_counts': {label[k]:int(v) for k,v in Counter(face_ownership).items()},
                 'ownership_codes': label, 'components': rows, 'derived_arrays': identity(arrays)}
        png = ROOT/'assets'/folder/('teeth.png' if stem == 'teeth_base' else 'tongue01_diffuse.png')
        with Image.open(png) as image:
            image.load(); asset['diffuse_texture'] = {**identity(png), 'mode': image.mode,
                                                       'dimensions': list(image.size)}
        report['assets'][stem] = asset
    (derived/'inspection.json').write_text(json.dumps(report, indent=2)+'\n')
    for name, data in report['assets'].items():
        print(name, {k:data[k] for k in ['obj_vertices','obj_uvs','used_uvs','polygons','triangles','mapping_mode','scale_factors','vertex_ownership_counts','triangle_ownership_counts']})
        print('component_topology', Counter(json.dumps(x['topology'],sort_keys=True) for x in data['components']))
        print('texture', data['diffuse_texture']['dimensions'], data['diffuse_texture']['mode'])
    print('inspection', derived/'inspection.json')


if __name__ == '__main__':
    main()

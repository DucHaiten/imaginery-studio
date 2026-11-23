"""Exact source corner correspondence and an authored, noncollapsed lid chart."""
import copy
import hashlib
import json
import shutil

import numpy as np
import pytest

from imaginery import appearance_makehuman as appearance
from imaginery.provenance import DependencyClosure


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_fixture(root, monkeypatch):
    # Six independently authored UV islands share geometric vertices. One
    # geometric seam duplicate and reordered triangles defeat vertex-UV and
    # triangle-order shortcuts while retaining an exact template ancestry.
    base = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                     [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
    quads = [[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1],
             [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]]
    lines = ['v ' + ' '.join(map(str, row)) for row in base]
    faces, authored_corners = [], []
    for index, quad in enumerate(quads):
        u, v = .05 + .3 * (index % 3), .05 + .45 * (index // 3)
        chart = np.array([[u, v], [u + .22, v], [u + .22, v + .3], [u, v + .3]])
        lines.extend('vt ' + str(x) + ' ' + str(1 - y) for x, y in chart)
        faces.extend([[quad[0], quad[1], quad[2]], [quad[0], quad[2], quad[3]]])
        authored_corners.extend([chart[[0, 1, 2]], chart[[0, 2, 3]]])
    lines.append('g body')
    for index, quad in enumerate(quads):
        lines.append('f ' + ' '.join(str(vertex + 1) + '/' + str(index * 4 + corner + 1)
                                     for corner, vertex in enumerate(quad)))
    obj = root / 'source.obj'
    obj.write_text('\n'.join(lines) + '\n')
    monkeypatch.setattr(appearance, 'PINNED_BASE_SHA256', _sha(obj))
    faces = np.asarray(faces, np.int64)
    seam = np.array([0, 1, 2, 3, 4, 5, 6, 7, 0], np.int64)
    crop = base @ np.array([[.13, .01, 0], [0, .11, 0], [0, 0, .17]]) + [-.02, .04, -.01]
    mapping = root / 'mapping.npz'
    np.savez_compressed(mapping, template_vertex_indices=seam, seam_source_vertices=seam,
                        crop_vertices=crop, crop_faces=faces, semantic_vertices=np.array([0, 3]))
    order = np.array([7, 2, 11, 0, 9, 5, 3, 8, 1, 4, 6, 10])
    current = faces[order][:, [2, 0, 1]].copy()
    current[::2] = np.where(current[::2] == 0, 8, current[::2])
    expected = np.asarray(authored_corners, '<f4')[order][:, [2, 0, 1]]
    refs = [{'path': path.name, 'sha256': _sha(path)} for path in [obj, mapping]]
    actor = {'id': 'source-actor', 'rest_mesh': {
        'vertices': crop[seam].astype(np.float32).tolist(), 'faces': current.tolist(),
        'normals': [[0., 0., 1.]] * len(seam), 'uv': [[.13, .17]] * len(seam),
        'parts': [{'id': 'anatomy', 'vertex_start': 0, 'vertex_count': len(seam),
                   'face_start': 0, 'face_count': len(current)}]},
        'oral_region': {'profile': 'makehuman_hm08', 'skin_part_id': 'anatomy', 'sources': refs}}
    return actor, expected, mapping


def test_anatomy_matches_independent_authored_obj_corners_and_preserves_source(tmp_path, monkeypatch):
    actor, expected, _ = source_fixture(tmp_path, monkeypatch)
    original = copy.deepcopy(actor)
    before = {path.name: _sha(path) for path in tmp_path.iterdir()}
    values, report = appearance.makehuman_coordinates(actor, tmp_path)
    assert values['anatomy'].dtype == np.dtype('<f4')
    np.testing.assert_array_equal(values['anatomy'], expected)
    assert actor == original
    assert before == {path.name: _sha(path) for path in tmp_path.iterdir()}
    assert report['parts'][0]['nearest_lookup_used'] is False
    assert report['parts'][0]['source_corner_uv_exact_float32'] is True
    assert all(not row['path'].startswith('/') and row['immutable'] for row in report['source_references'])
    json.dumps(report, allow_nan=False)
    closure = DependencyClosure(report, tmp_path)
    assert set(closure.records) == {str((tmp_path / row['path']).resolve()) for row in report['source_references']}


def test_malformed_exact_correspondence_rejected_even_with_updated_file_hash(tmp_path, monkeypatch):
    actor, _, path = source_fixture(tmp_path, monkeypatch)
    with np.load(path, allow_pickle=False) as archive:
        data = {key: archive[key].copy() for key in archive.files}
    data['template_vertex_indices'][[0, 1]] = data['template_vertex_indices'][[1, 0]]
    np.savez_compressed(path, **data)
    actor['oral_region']['sources'][1]['sha256'] = _sha(path)
    before = copy.deepcopy(actor)
    with pytest.raises(ValueError, match='canonical affine correspondence'):
        appearance.makehuman_coordinates(actor, tmp_path)
    assert actor == before


def test_dependency_hash_and_project_containment_are_enforced(tmp_path, monkeypatch):
    project = tmp_path / 'project'
    project.mkdir()
    actor, _, mapping = source_fixture(project, monkeypatch)
    outside = tmp_path / 'outside.npz'
    shutil.copyfile(mapping, outside)
    actor['oral_region']['sources'][1]['path'] = '../outside.npz'
    with pytest.raises(ValueError, match='inside the project'):
        appearance.makehuman_coordinates(actor, project)
    actor['oral_region']['sources'][1]['path'] = mapping.name
    mapping.write_bytes(mapping.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='bytes changed'):
        appearance.makehuman_coordinates(actor, project)


def test_relative_dependencies_survive_project_relocation(tmp_path, monkeypatch):
    original, moved = tmp_path / 'original', tmp_path / 'moved'
    original.mkdir()
    actor, _, _ = source_fixture(original, monkeypatch)
    first, first_report = appearance.makehuman_coordinates(actor, original)
    shutil.copytree(original, moved)
    second, second_report = appearance.makehuman_coordinates(actor, moved)
    np.testing.assert_array_equal(first['anatomy'], second['anatomy'])
    assert first_report == second_report


def _strip_triangles(rows):
    # Independent geometric triangle assembly, including the canthus edge
    # cells. A chord collapse would produce zero area at those cells.
    triangles = []
    for row in range(len(rows) - 1):
        for column in range(rows.shape[1] - 1):
            a, b = rows[row, column], rows[row, column + 1]
            c, d = rows[row + 1, column], rows[row + 1, column + 1]
            triangles.extend([[a, b, c], [b, d, c]])
    return np.asarray(triangles, np.float32)


def test_authored_lens_preserves_boundary_and_shared_canthi_without_fold_or_collapse():
    x = np.linspace(.35, .65, 33)
    # This irregular boundary is deliberately asymmetric. The test does not
    # substitute an ideal circular socket for the retained source geometry.
    h = np.sin(np.linspace(0, np.pi, len(x)))
    upper = np.column_stack((x, .5 - .09 * h * (1 + .12 * np.cos(3 * np.pi * x))))
    lower = np.column_stack((x, .5 + .06 * h * (1 + .1 * np.sin(4 * np.pi * x))))
    upper[[0, -1], 1] = lower[[0, -1], 1] = .5
    radial = np.linspace(0, 1, 9)
    values, receipt = appearance._lens_rows(upper, lower, radial, .78)
    for kind, boundary in [('upper', upper), ('lower', lower)]:
        rows = values[kind].astype(np.float32)
        np.testing.assert_array_equal(rows[0], boundary.astype(np.float32))
        triangles = _strip_triangles(rows).astype(float)
        area = np.linalg.det(triangles[:, 1:] - triangles[:, :1])
        assert np.all(area > 0) or np.all(area < 0)
        assert np.all(rows >= 0) and np.all(rows <= 1)
    np.testing.assert_array_equal(values['upper'][:, [0, -1]].astype(np.float32),
                                  values['lower'][:, [0, -1]].astype(np.float32))
    assert receipt['source_boundary_pinned'] is True
    assert 0 < receipt['inner_scale'] < 1


def test_no_kernel_or_incompatible_shared_boundary_rejected():
    # The U-shaped polygon has no point visible to its whole boundary.
    polygon = np.array([[0, 0], [1, 0], [1, 1], [.7, 1], [.7, .3],
                        [.3, .3], [.3, 1], [0, 1]], float)
    with pytest.raises(ValueError, match='kernel'):
        appearance._kernel_centre(polygon)
    upper = np.array([[.2, .5], [.5, .3], [.8, .5]])
    lower = np.array([[.21, .5], [.5, .7], [.8, .5]])
    with pytest.raises(ValueError, match='Invalid source socket arcs'):
        appearance._lens_rows(upper, lower, [0, .5, 1], .8)


def _rectangular_fixture():
    rows, columns, fixed = 3, 5, 3
    faces, parts, owners, reports, values = [], [], [], [], {}
    for number, kind in enumerate(('upper', 'lower')):
        identifier = 'left-' + kind
        start = number * (fixed + rows * columns)
        local = [[0, 1, fixed]]
        for row in range(rows - 1):
            for column in range(columns - 1):
                a = fixed + row * columns + column
                local.extend([[a, a+1, a+columns], [a+1, a+columns+1, a+columns]])
        parts.append({'id': identifier, 'vertex_start': start, 'vertex_count': fixed+rows*columns,
                      'face_start': len(faces), 'face_count': len(local)})
        faces.extend((np.asarray(local)+start).tolist())
        owners.append({'part_id': identifier, 'kind': kind, 'fixed_collar_vertex_count': fixed,
                       'attachment_vertices': list(range(start+fixed, start+fixed+columns))})
        values[identifier] = np.tile(np.array([[[.1, .1], [.2, .1], [.1, .2]]], '<f4'), (len(local), 1, 1))
        reports.append({'part_id': identifier, 'eye_id': 'left', 'lid_kind': kind,
                        'fixed_collar_triangles': 1, 'attachment_uv_max_error_float32': 0.,
                        'texture_recipe': {'radial_rows': [0., .5, 1.]}})
    actor = {'rest_mesh': {'faces': faces, 'parts': parts}, 'ocular_region': {'eyes': [{'id': 'left', 'lids': owners}]}}
    return actor, values, reports


def test_rectangular_tissue_corners_preserve_source_pixel_coordinates_and_noncollapsed_canthi():
    actor, old, reports = _rectangular_fixture()
    before = copy.deepcopy((actor, reports))
    original = {key: value.copy() for key, value in old.items()}
    layout = appearance._rectangular_lid_layout([2048, 2048], reports)
    values, output = appearance._rectangular_lid_coordinates(actor, old, reports, layout)
    assert layout['atlas_dimensions'] == [4096, 4096]
    for row, chart in zip(output, layout['charts']):
        identifier = row['part_id']
        # Source texel coordinates, rather than normalized UV equality, are
        # the independent condition for unchanged collar filtering.
        old_pixels = original[identifier][:1].astype(float) * [2048, 2048]
        new_pixels = values[identifier][:1].astype(float) * [4096, 4096] - [16, 16]
        np.testing.assert_allclose(new_pixels, old_pixels, rtol=0, atol=.000031)
        moving = values[identifier][1:].astype(float) * [4096, 4096] - np.array(chart['origin_pixels']) - .5
        np.testing.assert_array_equal(moving.reshape(-1, 2).min(0), [0, 0])
        np.testing.assert_array_equal(moving.reshape(-1, 2).max(0), [1024, 256])
        independent_area = np.linalg.det(moving[:, 1:] - moving[:, :1])
        assert np.all(independent_area > 0)
        assert row['attachment_source_uv_retained']
        assert 'attachment_uv_max_error_float32' not in row
        np.testing.assert_array_equal(old[identifier], original[identifier])
    assert (actor, reports) == before


def test_rectangular_chart_rejects_non_grid_faces_and_oversized_source():
    actor, values, reports = _rectangular_fixture()
    layout = appearance._rectangular_lid_layout([128, 128], reports)
    actor['rest_mesh']['faces'][1][0] = 0
    with pytest.raises(ValueError, match='complete radial grid'):
        appearance._rectangular_lid_coordinates(actor, values, reports, layout)
    with pytest.raises(ValueError, match='4096 atlas limit'):
        appearance._rectangular_lid_layout([3072, 2048], reports)
    with pytest.raises(ValueError, match='integer source image dimensions'):
        appearance._rectangular_lid_layout([2048., 2048.], reports)

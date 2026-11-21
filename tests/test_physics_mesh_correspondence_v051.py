"""Actual PLY collider reads retain authored row correspondence and validation."""
import numpy as np
import pytest

from imaginery.meshes import MeshValidationError, write_ply
from imaginery.physics import entity_meshes


UV_NAMES = [('u', 'v'), ('s', 't'), ('texture_u', 'texture_v')]


def retained_ply(tmp_path, uv_names=('u', 'v')):
    vertices = np.array([[0, 0, 0], [3, 2, 1], [1, 0, 0], [0, 1, 0]], float)
    faces = np.array([[0, 2, 3]])
    normals = np.array([[0, 0, 1], [1, 0, 0], [0, 0, 1], [0, 0, 1]], float)
    uv = np.array([[0, 0], [.75, .25], [1, 0], [0, 1]], float)
    path = tmp_path / 'retained.ply'
    write_ply(path, vertices, faces, normals=normals, uv=uv)
    data = path.read_bytes()
    offset = data.index(b'end_header\n') + len(b'end_header\n')
    header = data[:offset].replace(b'property float u\n', ('property float ' + uv_names[0] + '\n').encode())
    header = header.replace(b'property float v\n', ('property float ' + uv_names[1] + '\n').encode())
    path.write_bytes(header + data[offset:])
    entity = {'id': 'retained', 'kind': 'mesh',
              'geometry': {'render_parts': True, 'parts': [{'id': 'surface', 'path': path.name}]}}
    return path, entity, vertices, faces


def corrupt_unused_row(path, *, uv_nan=False, zero_normal=False):
    data = bytearray(path.read_bytes())
    offset = data.index(b'end_header\n') + len(b'end_header\n')
    rows = np.frombuffer(data, dtype='<f4', count=4 * 8, offset=offset).reshape((4, 8))
    if uv_nan:
        rows[1, 6] = np.nan
    if zero_normal:
        rows[1, 3:6] = 0
    path.write_bytes(data)


@pytest.mark.parametrize('uv_names', UV_NAMES, ids=['u_v', 's_t', 'texture_u_texture_v'])
def test_entity_meshes_preserves_retained_ply_vertex_indices(tmp_path, uv_names):
    _, entity, vertices, faces = retained_ply(tmp_path, uv_names)
    meshes, unsupported = entity_meshes(entity, tmp_path)
    assert unsupported is None and len(meshes) == 1
    assert meshes[0]['part_id'] == 'surface' and meshes[0]['scope'] == 'triangle_mesh'
    np.testing.assert_array_equal(meshes[0]['vertices'], vertices)
    np.testing.assert_array_equal(meshes[0]['faces'], faces)


@pytest.mark.parametrize('uv_names', UV_NAMES, ids=['u_v', 's_t', 'texture_u_texture_v'])
def test_entity_meshes_rejects_nonfinite_uv_on_retained_unused_vertex(tmp_path, uv_names):
    path, entity, _, _ = retained_ply(tmp_path, uv_names)
    corrupt_unused_row(path, uv_nan=True)
    with pytest.raises(MeshValidationError, match='Mesh UV must be a finite Nx2'):
        entity_meshes(entity, tmp_path)


def test_entity_meshes_rejects_zero_normal_on_retained_unused_vertex(tmp_path):
    path, entity, _, _ = retained_ply(tmp_path)
    corrupt_unused_row(path, zero_normal=True)
    with pytest.raises(MeshValidationError, match='normals must be finite and nonzero'):
        entity_meshes(entity, tmp_path)

"""All-part delivery checks reject real byte/UV/hierarchy corruption."""
import copy
import importlib.util
from pathlib import Path

import numpy as np
import pytest
import trimesh
from pygltflib import GLTF2

from imaginery.assets import export_glb
from imaginery.portability import bundle_project
from imaginery.store import ProjectStore, empty_project


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'consume_asset_exports_v051.py'
spec = importlib.util.spec_from_file_location('asset_consumer_tool', SCRIPT)
consumer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(consumer)


def mesh(path, offset=0.):
    vertices = np.array([[0, 0, 0], [.2, 0, 0], [0, .3, 0], [0, 0, .1]], dtype=float)
    vertices[:, 0] += offset
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    uv = np.array([[.13, .11], [.71, .23], [.24, .83], [.57, .69]])
    result = trimesh.Trimesh(vertices, faces, process=False)
    result.visual = trimesh.visual.TextureVisuals(uv=uv)
    path.write_bytes(trimesh.exchange.ply.export_ply(result))


def fixture(tmp_path, mode='source'):
    root = tmp_path / 'native'
    root.mkdir()
    for name, offset in (('parent', 0.), ('first', .07), ('second', .24)):
        mesh(root / (name + '.ply'), offset)
    source = empty_project('Independent multipart consumer fixture')
    source['entities'] = [
        {'id': 'parent', 'name': 'Repeated display name', 'kind': 'mesh', 'material': 'default',
         'position': [.3, -.2, .1], 'rotation': [12, -16, 31], 'scale': [1.1, .9, 1.25],
         'parent': None, 'visible': True, 'params': {}, 'geometry': {'path': 'parent.ply'}},
        {'id': 'child', 'name': 'Repeated display name', 'kind': 'mesh', 'material': 'default',
         'position': [.16, .24, .07], 'rotation': [-11, 5, 17], 'scale': [.8, 1.05, .9],
         'parent': 'parent', 'visible': True, 'params': {},
         'geometry': {'parts': [{'id': 'first', 'path': 'first.ply'}, {'id': 'second', 'path': 'second.ply'}]}}]
    store = ProjectStore.create(root, source=source)
    path = tmp_path / 'delivery.glb'
    export_glb(source, root, path, export_mode=mode, source_snapshot=source)
    return store, path


@pytest.mark.parametrize('mode', ['source', 'animated'])
def test_all_parts_and_parent_world_transforms_match_two_consumers(tmp_path, mode):
    store, path = fixture(tmp_path, mode)
    report = consumer.compare_glb(store.snapshot(), store.project_dir, path)
    assert report['passed'], report['failures']
    assert report['counts'] == {'source_parts': 3, 'glb_mesh_nodes': 2, 'raw_primitives': 3,
                               'trimesh_instances': 3, 'source_vertices': 12,
                               'source_triangles': 12, 'compared_trimesh_instances': 3}
    assert {tuple(row['binding']) for row in report['parts']} == {
        ('parent', None), ('child', 'first'), ('child', 'second')}
    child = next(row for row in report['parts'] if row['binding'] == ['child', 'second'])
    assert child['source']['parent_id'] == 'parent'
    assert child['exported_parent_id'] == ('parent' if mode == 'animated' else None)
    assert all(row['checks']['independent_trimesh_instance'] for row in report['parts'])


@pytest.mark.parametrize('attribute', ['POSITION', 'indices', 'TEXCOORD_0', 'missing_uv'])
def test_corrupt_last_part_is_not_hidden_by_correct_counts_or_first_part(tmp_path, attribute):
    store, path = fixture(tmp_path)
    gltf = GLTF2().load(path)
    primitive = gltf.meshes[-1].primitives[-1]
    if attribute == 'missing_uv':
        primitive.attributes.TEXCOORD_0 = None
    else:
        index = primitive.indices if attribute == 'indices' else getattr(primitive.attributes, attribute)
        value = gltf.accessors[index]
        view = gltf.bufferViews[value.bufferView]
        payload = bytearray(gltf.binary_blob())
        data = np.ndarray((value.count,), dtype='<u4' if attribute == 'indices' else '<f4',
                          buffer=payload, offset=(view.byteOffset or 0) + (value.byteOffset or 0))
        if attribute == 'indices':
            data[0] = (int(data[0]) + 1) % 4
        else:
            data[-1] += .01
        gltf.set_binary_blob(bytes(payload))
    damaged = tmp_path / (attribute + '.glb')
    gltf.save_binary(damaged)
    report = consumer.compare_glb(store.snapshot(), store.project_dir, damaged)
    assert not report['passed']
    assert report['counts']['source_parts'] == report['counts']['raw_primitives'] == 3
    last = next(row for row in report['parts'] if row['binding'] == ['child', 'second'])
    assert not last['passed']
    assert not all(last['checks'].values())
    assert next(row for row in report['parts'] if row['binding'] == ['parent', None])['passed']


def test_independent_parent_reconstruction_rejects_detached_child(tmp_path):
    store, path = fixture(tmp_path, 'animated')
    gltf = GLTF2().load(path)
    parent = next(index for index, node in enumerate(gltf.nodes) if node.extras['imaginery_entity_id'] == 'parent')
    child = next(index for index, node in enumerate(gltf.nodes) if node.extras['imaginery_entity_id'] == 'child')
    gltf.nodes[parent].children.remove(child)
    gltf.scenes[0].nodes.append(child)
    damaged = tmp_path / 'detached.glb'
    gltf.save_binary(damaged)
    report = consumer.compare_glb(store.snapshot(), store.project_dir, damaged)
    assert not report['passed']
    parts = [row for row in report['parts'] if row['binding'][0] == 'child']
    assert len(parts) == 2
    assert all(not row['checks']['parent_representation'] for row in parts)
    assert all(not row['checks']['raw_world_positions'] for row in parts)


def test_missing_primitive_fails_exact_source_part_coverage(tmp_path):
    store, path = fixture(tmp_path)
    gltf = GLTF2().load(path)
    gltf.meshes[-1].primitives.pop()
    damaged = tmp_path / 'missing-last-part.glb'
    gltf.save_binary(damaged)
    report = consumer.compare_glb(store.snapshot(), store.project_dir, damaged)
    assert not report['passed']
    failure = next(row for row in report['failures'] if row['code'] == 'source_part_coverage_changed')
    assert failure['missing'] == [['child', 'second']]


def test_portable_restore_compares_every_ply_and_retains_failed_uv_change(tmp_path):
    store, _ = fixture(tmp_path)
    archive = bundle_project(store, tmp_path / 'portable.zip')
    destination = tmp_path / 'different-project'
    restored = consumer.restore_archive(archive['path'], destination)
    assert restored['passed']
    assert destination != store.project_dir
    source = consumer.load(destination / 'project.json')
    report = consumer.compare_relocated_source(store.snapshot(), store.project_dir, source, destination)
    assert report['passed'], report
    assert len(report['parts']) == 3
    damaged_source = copy.deepcopy(source)
    from trimesh.exchange.ply import load_ply
    with (destination / 'second.ply').open('rb') as stream:
        raw = load_ply(stream, fix_texture=False, skip_materials=True)
    data = raw['metadata']['_ply_raw']['vertex']['data']
    uv = np.column_stack((data['s'], data['t']))
    uv[-1, 1] += .1
    damaged = trimesh.Trimesh(raw['vertices'], raw['faces'], process=False)
    damaged.visual = trimesh.visual.TextureVisuals(uv=uv)
    (destination / 'second.ply').write_bytes(trimesh.exchange.ply.export_ply(damaged))
    report = consumer.compare_relocated_source(store.snapshot(), store.project_dir, damaged_source, destination)
    assert not report['passed']
    last = next(row for row in report['parts'] if row['binding'] == ['child', 'second'])
    assert not last['checks']['uv_exact']
    assert not last['checks']['ply_bytes_exact']
    assert last['checks']['vertices_exact'] and last['checks']['faces_exact']

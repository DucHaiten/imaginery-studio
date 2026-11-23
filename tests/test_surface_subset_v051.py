"""Declared face removal preserves material charts and complete vertex owners."""
import copy
import hashlib
import json
import shutil

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_topology import centroid_refine_arrays
from imaginery.meshes import write_ply
from imaginery.surface_domain import (
    SurfaceDomainError, bind_surface_domain, material_consumer_mesh,
    persist_surface_domain, read_surface_domain, remap_surface_domain,
    subset_surface_domain,
)


OWNER = {'entity_id': 'actor', 'part_id': 'anatomy'}


def reference(root, name):
    return {'path': name, 'sha256': hashlib.sha256((root / name).read_bytes()).hexdigest(),
            'immutable': True}


def mesh(root):
    root.mkdir(parents=True, exist_ok=True)
    # Two disjoint charts and one already unreferenced vertex. Removal must not
    # pack away either existing or newly unreferenced rest rows.
    vertices = np.array([[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0],
                         [3, 0, 0], [5, 0, 0], [5, 1, 0], [3, 1, 0], [6, 2, 0]], float)
    faces = [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]
    write_ply(root / 'source.ply', vertices, faces, [[0, 0, 1]] * len(vertices), vertices[:, :2] / [2, 1])
    value = reference(root, 'source.ply')
    domain = bind_surface_domain(root, value, **OWNER, uv_units='scaled', metre_scale=[2, 1])
    return value, domain


def output(root, source, kept, *, name='subset.ply', positions=None, faces=None):
    arrays = _read(source, root)
    write_ply(root / name, arrays['vertices'] if positions is None else positions,
              arrays['faces'][kept] if faces is None else faces, arrays['normals'], arrays['uv'])
    return reference(root, name)


def forge(root, document):
    (root / 'forged.json').write_text(json.dumps(document))
    return reference(root, 'forged.json')


def test_subset_keeps_all_rest_rows_charts_and_real_material_consumer_after_relocation(tmp_path):
    root = tmp_path / 'original'
    source, domain = mesh(root)
    original = read_surface_domain(root, domain, **OWNER)
    before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
    kept, removed = [3, 2], [1, 0]
    target = output(root, source, kept)
    subset = subset_surface_domain(root, domain, source, target, **OWNER,
                                   face_sources=kept, removed_faces=removed)
    document = read_surface_domain(root, subset, **OWNER, mesh_ref=target)
    assert document['domain_id'] == original['domain_id']
    assert document['chart_ids'] == original['chart_ids']
    assert document['face_chart_ids'] == [1, 1]
    assert document['uv_m'] == original['uv_m']
    assert len(document['uv_m']) == 9
    assert document['generation'] == 1 and document['root'] == document['parent'] == domain
    assert document['mapping'] == {'operation': 'face_subset', 'input_mesh': source,
                                   'face_sources': kept, 'removed_faces': removed}
    assert all(p.read_bytes() == contents for p, contents in before.items())
    modified = (root / subset['path']).stat().st_mtime_ns
    assert subset_surface_domain(root, domain, source, target, **OWNER,
                                 face_sources=kept, removed_faces=removed) == subset
    assert (root / subset['path']).stat().st_mtime_ns == modified
    reopened = tmp_path / 'reopened'
    shutil.copytree(root, reopened)
    consumer = material_consumer_mesh(reopened, subset, target, **OWNER)
    decoded = _read(consumer, reopened)
    original_mesh = _read(source, root)
    assert np.array_equal(decoded['vertices'], original_mesh['vertices'])
    assert np.array_equal(decoded['faces'], original_mesh['faces'][kept])
    assert np.array_equal(decoded['uv'], np.asarray(original['uv_m'], dtype=np.float32))
    assert all(consumer['geometry_preservation'].values())
    assert consumer['measurement']['domain_area_m2'] == 2


def test_subset_refinement_and_further_subset_share_one_reconstructible_ancestry(tmp_path):
    source, domain = mesh(tmp_path)
    target = output(tmp_path, source, [3, 0, 1])
    subset = subset_surface_domain(tmp_path, domain, source, target, **OWNER,
                                   face_sources=[3, 0, 1], removed_faces=[2])
    arrays = _read(target, tmp_path)
    refined = centroid_refine_arrays(arrays, [0], .000001)['arrays']
    write_ply(tmp_path / 'refined.ply', *(refined[k] for k in ('vertices', 'faces', 'normals', 'uv')))
    refined_mesh = reference(tmp_path, 'refined.ply')
    vertex_count = len(arrays['vertices'])
    refined_domain = remap_surface_domain(tmp_path, subset, target, refined_mesh, **OWNER,
        vertex_sources=list(range(vertex_count)) + [-1],
        barycentric_sources={str(vertex_count): {'vertices': arrays['faces'][0].tolist(),
            'weight_numerators': [1, 1, 1], 'weight_denominator': 3}},
        face_sources=[0, 1, 2, 0, 0])
    last_mesh = output(tmp_path, refined_mesh, [4, 0, 1, 2], name='last.ply')
    last_domain = subset_surface_domain(tmp_path, refined_domain, refined_mesh, last_mesh, **OWNER,
                                        face_sources=[4, 0, 1, 2], removed_faces=[3])
    last = read_surface_domain(tmp_path, last_domain, **OWNER, mesh_ref=last_mesh)
    prior = read_surface_domain(tmp_path, refined_domain, **OWNER)
    original = read_surface_domain(tmp_path, domain, **OWNER)
    assert last['generation'] == 3 and last['root'] == domain and last['parent'] == refined_domain
    assert last['domain_id'] == original['domain_id']
    assert last['chart_ids'] == original['chart_ids']
    assert last['uv_m'] == prior['uv_m']
    assert last['face_chart_ids'] == [prior['face_chart_ids'][i] for i in [4, 0, 1, 2]]
    assert all(material_consumer_mesh(tmp_path, last_domain, last_mesh, **OWNER)['geometry_preservation'].values())


@pytest.mark.parametrize('kept,removed', [
    ([0, 1], [1, 3]), ([0, 0], [2, 3]), ([0, 1], [2, 2]),
    ([0, 1], [2]), ([0, 1], [2, 3, 3]), ([0, 1], [2, 4]),
    ([0, 1], [-1, 3]), ([False, 1], [2, 3]), ([0., 1], [2, 3]),
    ([0, 1], [True, 3]), ([0, 1], [2., 3]),
    ([0, 1], None), ([0, 1], [[2, 3]]), (None, [2, 3]),
])
def test_invalid_partition_rejects_without_writing_domain(tmp_path, kept, removed):
    source, domain = mesh(tmp_path)
    target = output(tmp_path, source, [0, 1])
    before = {p: p.read_bytes() for p in (tmp_path / 'geometry').rglob('*') if p.is_file()}
    with pytest.raises(SurfaceDomainError):
        subset_surface_domain(tmp_path, domain, source, target, **OWNER,
                              face_sources=kept, removed_faces=removed)
    assert {p: p.read_bytes() for p in (tmp_path / 'geometry').rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('changed', ['positions', 'face_order', 'winding', 'wrong_face', 'no_removal'])
def test_declared_subset_rejects_changed_geometry(tmp_path, changed):
    source, domain = mesh(tmp_path)
    arrays = _read(source, tmp_path)
    positions = arrays['vertices'].copy()
    faces = arrays['faces'][:2].copy()
    if changed == 'positions':
        positions[-1, 0] += .001  # Even a currently unreferenced row is owned.
    elif changed == 'face_order':
        faces = faces[::-1]
    elif changed == 'winding':
        faces[0] = faces[0][::-1]
    elif changed == 'wrong_face':
        faces[0] = arrays['faces'][2]
    else:
        faces = arrays['faces']
    target = output(tmp_path, source, [0, 1], positions=positions, faces=faces)
    with pytest.raises(SurfaceDomainError):
        subset_surface_domain(tmp_path, domain, source, target, **OWNER,
                              face_sources=[0, 1], removed_faces=[2, 3])


@pytest.mark.parametrize('path,value', [
    (['mapping', 'operation'], 'unknown'),
    (['mapping', 'removed_faces'], [2, 2]),
    (['mapping', 'face_sources'], [1, 0]),
    (['mapping', 'removed_faces', 0], 2.0),
    (['generation'], True),
    (['uv_m', 0, 0], .1),
    (['face_chart_ids', 0], 1),
    (['chart_ids'], []),
])
def test_rehashed_subset_witness_is_reconstructed_not_trusted(tmp_path, path, value):
    source, domain = mesh(tmp_path)
    target = output(tmp_path, source, [0, 1])
    subset = subset_surface_domain(tmp_path, domain, source, target, **OWNER,
                                   face_sources=[0, 1], removed_faces=[2, 3])
    document = read_surface_domain(tmp_path, subset, **OWNER)
    edited = document
    for key in path[:-1]:
        edited = edited[key]
    edited[path[-1]] = value
    with pytest.raises(SurfaceDomainError):
        read_surface_domain(tmp_path, forge(tmp_path, document), **OWNER)
    before = set((tmp_path / 'geometry/surface_domains').iterdir())
    with pytest.raises(SurfaceDomainError):
        persist_surface_domain(tmp_path, document)
    assert set((tmp_path / 'geometry/surface_domains').iterdir()) == before


def test_legacy_refinement_still_rejects_undeclared_removal(tmp_path):
    source, domain = mesh(tmp_path)
    target = output(tmp_path, source, [0, 1])
    with pytest.raises(SurfaceDomainError, match='supported|coverage|cover'):
        remap_surface_domain(tmp_path, domain, source, target, **OWNER,
                             vertex_sources=list(range(9)), face_sources=[0, 1])


def test_subset_keeps_existing_paint_bytes_in_the_real_snapshot_consumer(tmp_path):
    from imaginery.authoring_surface_paint import apply_surface_strokes
    from imaginery.snapshot import prepare_snapshot
    from test_surface_paint_integration_v051 import bound_scene, request, material, texture_paths
    source = bound_scene(tmp_path, textured=True)
    painted = apply_surface_strokes(source, tmp_path, [request(source, tmp_path)])['source']
    retained_paint = copy.deepcopy(painted['entities'][0]['params']['surface_paint'])
    before = prepare_snapshot(painted, tmp_path)
    changed = copy.deepcopy(painted)
    part = changed['entities'][0]['geometry']
    original = _read(part, tmp_path)
    input_mesh = {'path': part['path'], 'sha256': original['sha256'], 'immutable': True}
    target = output(tmp_path, input_mesh, [0])
    owner = {'entity_id': 'instrument', 'part_id': 'panel'}
    derived = subset_surface_domain(tmp_path, part['surface_domain'], input_mesh, target, **owner,
                                    face_sources=[0], removed_faces=[1])
    part.update(path=target['path'], artifact_sha256=target['sha256'], surface_domain=derived)
    after = prepare_snapshot(changed, tmp_path)
    assert changed['entities'][0]['params']['surface_paint'] == retained_paint
    assert material(before) == material(after)
    before_paths = texture_paths(material(before)[1], tmp_path)
    after_paths = texture_paths(material(after)[1], tmp_path)
    assert {key: p.read_bytes() for key, p in before_paths.items()} == {key: p.read_bytes() for key, p in after_paths.items()}
    decoded = _read(after['entities'][0]['geometry'], tmp_path)
    assert np.array_equal(decoded['vertices'], original['vertices'])
    assert np.array_equal(decoded['faces'], original['faces'][:1])
    assert np.array_equal(decoded['uv'], _read(before['entities'][0]['geometry'], tmp_path)['uv'])

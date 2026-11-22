"""Metric material coordinates survive real seam/refinement and relocation."""
import copy
import hashlib
import json

import numpy as np
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_topology import centroid_refine_arrays
from imaginery.geometry_v050 import project_uv
from imaginery.meshes import write_ply
from imaginery.provenance import DependencyClosure, freeze_source
from imaginery.surface_domain import (
    SurfaceDomainError, bind_surface_domain, material_consumer_mesh,
    measure_surface_domain, prepare_surface_domain_binding,
    persist_surface_domain, read_surface_domain, remap_surface_domain,
)


OWNER = {'entity_id': 'instrument', 'part_id': 'dial'}


def retained(root, name='source.ply', *, folded=False):
    root.mkdir(parents=True, exist_ok=True)
    vertices = [[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0]]
    faces = [[0, 1, 2], [0, 2, 3]]
    uv = [[0, 0], [1, 0], [1, 1], [0, 1]]
    if folded:
        vertices = [[0, 0, 0], [2, 0, 0], [0, 1, 0], [0, 0, 1]]
        faces = [[0, 1, 2], [0, 3, 1]]
        uv = [[0, 0], [2, 0], [0, 1], [0, -1]]
    write_ply(root / name, vertices, faces, [[0, 0, 1]] * 4, uv)
    return ref(root, name)


def ref(root, name):
    return {'path': name, 'sha256': hashlib.sha256((root / name).read_bytes()).hexdigest(), 'immutable': True}


def bind(root, mesh, *, scaled=True):
    return bind_surface_domain(root, mesh, **OWNER,
        uv_units='scaled' if scaled else 'metres', metre_scale=[2, 1] if scaled else [1, 1])


def atlas(root, mesh):
    original = _read(mesh, root)
    result = project_uv(original['vertices'], original['faces'], original['normals'], padding=.02)
    write_ply(root / 'atlas.ply', *(result[k] for k in ('vertices', 'faces', 'normals', 'uv')))
    vertex_sources = [-1] * len(result['vertices'])
    for row, face in enumerate(result['faces']):
        for corner, target in enumerate(face):
            source = int(original['faces'][result['face_sources'][row]][corner])
            assert vertex_sources[target] in (-1, source)
            vertex_sources[target] = source
    return ref(root, 'atlas.ply'), {'vertex_sources': vertex_sources, 'face_sources': result['face_sources']}


def refine(root, mesh):
    original = _read(mesh, root)
    result = centroid_refine_arrays(original, [0], .000001)
    arrays = result['arrays']
    write_ply(root / 'refined.ply', *(arrays[k] for k in ('vertices', 'faces', 'normals', 'uv')))
    count = len(original['vertices'])
    mapping = {'vertex_sources': list(range(count)) + [-1],
               'barycentric_sources': {str(count): {
                   'vertices': original['faces'][0].tolist(),
                   'weight_numerators': [1, 1, 1], 'weight_denominator': 3}},
               'face_sources': list(range(len(original['faces']))) + [0, 0]}
    return ref(root, 'refined.ply'), mapping


def forged(root, document, name='forged.json'):
    (root / name).write_text(json.dumps(document))
    return ref(root, name)


def test_bind_requires_explicit_scale_and_preflight_creates_no_artifact(tmp_path):
    mesh = retained(tmp_path)
    before = (tmp_path / mesh['path']).read_bytes()
    document = prepare_surface_domain_binding(tmp_path, mesh, **OWNER, uv_units='scaled', metre_scale=[2, 1])
    assert not (tmp_path / 'geometry').exists()
    domain = persist_surface_domain(tmp_path, document)
    assert read_surface_domain(tmp_path, domain, **OWNER, mesh_ref=mesh) == document
    assert np.array_equal(document['uv_m'], [[0, 0], [2, 0], [2, 1], [0, 1]])
    stamp = (tmp_path / domain['path']).stat().st_mtime_ns
    assert bind(tmp_path, mesh) == domain
    assert (tmp_path / domain['path']).stat().st_mtime_ns == stamp
    assert (tmp_path / mesh['path']).read_bytes() == before
    measured = measure_surface_domain(tmp_path, domain, mesh, **OWNER)
    assert measured['surface_area_m2'] == measured['domain_area_m2'] == 2
    assert measured['domain_metres_per_surface_metre_min'] == pytest.approx(1)
    assert measured['domain_metres_per_surface_metre_max'] == pytest.approx(1)
    assert measured['max_anisotropy'] == pytest.approx(1)
    assert measured['texture_texel_density'] is None
    other = bind_surface_domain(tmp_path, mesh, entity_id='different', part_id='dial', uv_units='scaled', metre_scale=[2, 1])
    assert read_surface_domain(tmp_path, other, entity_id='different', part_id='dial')['domain_id'] != document['domain_id']


@pytest.mark.parametrize('units,scale', [
    ('unknown', [1, 1]), ('metres', [2, 1]), ('scaled', [0, 1]),
    ('scaled', [-1, 1]), ('scaled', [True, 1]), ('scaled', [float('nan'), 1]),
    ('scaled', [float('inf'), 1]), ('scaled', None),
])
def test_bad_declared_units_do_not_write_candidates(tmp_path, units, scale):
    mesh = retained(tmp_path)
    with pytest.raises(SurfaceDomainError):
        bind_surface_domain(tmp_path, mesh, **OWNER, uv_units=units, metre_scale=scale)
    assert not (tmp_path / 'geometry').exists()


def test_prepared_binding_rechecks_input_bytes_before_persistence(tmp_path):
    mesh = retained(tmp_path)
    document = prepare_surface_domain_binding(tmp_path, mesh, **OWNER, uv_units='scaled', metre_scale=[2, 1])
    with (tmp_path / mesh['path']).open('ab') as stream:
        stream.write(b'changed')
    with pytest.raises(SurfaceDomainError, match='SHA256'):
        persist_surface_domain(tmp_path, document)
    assert not (tmp_path / 'geometry').exists()


def test_real_atlas_and_refinement_keep_metric_corners_and_material_consumer(tmp_path):
    mesh = retained(tmp_path, folded=True)
    domain = bind(tmp_path, mesh, scaled=False)
    root_domain = read_surface_domain(tmp_path, domain, **OWNER)
    atlas_mesh, atlas_mapping = atlas(tmp_path, mesh)
    assert len(_read(atlas_mesh, tmp_path)['vertices']) > len(_read(mesh, tmp_path)['vertices'])
    atlas_domain = remap_surface_domain(tmp_path, domain, mesh, atlas_mesh, **OWNER, **atlas_mapping)
    atlas_document = read_surface_domain(tmp_path, atlas_domain, **OWNER, mesh_ref=atlas_mesh)
    source_uv = np.asarray(root_domain['uv_m'], dtype=np.float32)
    assert np.array_equal(atlas_document['uv_m'], source_uv[atlas_mapping['vertex_sources']])
    assert not np.array_equal(atlas_document['uv_m'], _read(atlas_mesh, tmp_path)['uv'])
    refined, mapping = refine(tmp_path, atlas_mesh)
    refined_domain = remap_surface_domain(tmp_path, atlas_domain, atlas_mesh, refined, **OWNER, **mapping)
    document = read_surface_domain(tmp_path, refined_domain, **OWNER, mesh_ref=refined)
    assert document['domain_id'] == root_domain['domain_id']
    assert document['generation'] == 2 and document['root'] == domain
    assert document['chart_ids'] == root_domain['chart_ids']
    assert document['face_chart_ids'] == [atlas_document['face_chart_ids'][i] for i in mapping['face_sources']]
    assert np.array_equal(document['uv_m'][:-1], atlas_document['uv_m'])
    root_bytes = (tmp_path / mesh['path']).read_bytes()
    output_bytes = (tmp_path / refined['path']).read_bytes()
    consumer = material_consumer_mesh(tmp_path, refined_domain, refined, **OWNER)
    decoded = _read(consumer, tmp_path)
    original = _read(refined, tmp_path)
    for key in ('vertices', 'faces', 'normals'):
        assert np.array_equal(decoded[key], original[key])
    assert np.array_equal(decoded['uv'], document['uv_m'])
    assert all(consumer['geometry_preservation'].values())
    assert consumer['measurement']['domain_area_m2'] == pytest.approx(2, abs=.000001)
    assert (tmp_path / mesh['path']).read_bytes() == root_bytes
    assert (tmp_path / refined['path']).read_bytes() == output_bytes


def test_position_and_presentation_uv_edits_keep_domain_and_measure_stretch(tmp_path):
    mesh = retained(tmp_path)
    domain = bind(tmp_path, mesh)
    arrays = _read(mesh, tmp_path)
    moved = arrays['vertices'] * [2, 1, 1]
    write_ply(tmp_path / 'sculpted.ply', moved, arrays['faces'], arrays['normals'], arrays['uv'] + 70)
    current = {'path': 'sculpted.ply', 'artifact_sha256': ref(tmp_path, 'sculpted.ply')['sha256'], 'extra_metadata': 'ordinary geometry'}
    record = read_surface_domain(tmp_path, domain, **OWNER, mesh_ref=current)
    assert record['uv_m'] == read_surface_domain(tmp_path, domain, **OWNER)['uv_m']
    report = measure_surface_domain(tmp_path, domain, current, **OWNER)
    assert report['surface_area_m2'] == 4 and report['domain_area_m2'] == 2
    assert report['domain_metres_per_surface_metre_min'] == pytest.approx(.5)
    assert report['domain_metres_per_surface_metre_max'] == pytest.approx(1)
    assert report['max_anisotropy'] == pytest.approx(2)
    output = _read(material_consumer_mesh(tmp_path, domain, current, **OWNER), tmp_path)
    assert np.array_equal(output['vertices'], moved)
    assert np.array_equal(output['uv'], record['uv_m'])


def test_owner_stale_topology_and_payload_tampering_are_rejected(tmp_path):
    mesh = retained(tmp_path)
    domain = bind(tmp_path, mesh)
    with pytest.raises(SurfaceDomainError, match='owner'):
        read_surface_domain(tmp_path, domain, entity_id='other', part_id='dial')
    with pytest.raises(SurfaceDomainError, match='owner'):
        read_surface_domain(tmp_path, domain, entity_id='instrument', part_id='wrong')
    with pytest.raises(SurfaceDomainError, match='SHA256'):
        read_surface_domain(tmp_path, domain, **OWNER, mesh_ref={**mesh, 'sha256': '0' * 64})
    arrays = _read(mesh, tmp_path)
    write_ply(tmp_path / 'reordered.ply', arrays['vertices'], arrays['faces'][::-1], arrays['normals'], arrays['uv'])
    with pytest.raises(SurfaceDomainError, match='topology'):
        read_surface_domain(tmp_path, domain, **OWNER, mesh_ref=ref(tmp_path, 'reordered.ply'))
    document = read_surface_domain(tmp_path, domain, **OWNER)
    document['uv_m'][1][0] += .5
    with pytest.raises(SurfaceDomainError, match='reconstruct uv_m'):
        read_surface_domain(tmp_path, forged(tmp_path, document), **OWNER)
    (tmp_path / domain['path']).write_bytes((tmp_path / domain['path']).read_bytes() + b' ')
    with pytest.raises(SurfaceDomainError, match='SHA256'):
        read_surface_domain(tmp_path, domain, **OWNER)


def test_forged_refinement_mapping_and_dropped_face_fail_before_new_domain(tmp_path):
    mesh = retained(tmp_path)
    domain = bind(tmp_path, mesh)
    output, mapping = refine(tmp_path, mesh)
    before = set((tmp_path / 'geometry/surface_domains').iterdir())
    wrong = copy.deepcopy(mapping)
    wrong['barycentric_sources']['4']['weight_numerators'] = [2, 1, 0]
    with pytest.raises(SurfaceDomainError, match='output position|interior'):
        remap_surface_domain(tmp_path, domain, mesh, output, **OWNER, **wrong)
    wrong = copy.deepcopy(mapping); wrong['face_sources'][-1] = 1
    with pytest.raises(SurfaceDomainError, match='crosses|fan|supported'):
        remap_surface_domain(tmp_path, domain, mesh, output, **OWNER, **wrong)
    assert set((tmp_path / 'geometry/surface_domains').iterdir()) == before
    valid = remap_surface_domain(tmp_path, domain, mesh, output, **OWNER, **mapping)
    doc = read_surface_domain(tmp_path, valid, **OWNER)
    doc['face_chart_ids'][-1] += 1
    with pytest.raises(SurfaceDomainError, match='face_chart_ids'):
        read_surface_domain(tmp_path, forged(tmp_path, doc), **OWNER)


@pytest.mark.parametrize('derived,path,value', [
    (False, ['generation'], False),
    (False, ['generation'], 0.0),
    (True, ['generation'], True),
    (False, ['uv_m', 2, 1], True),
    (False, ['face_chart_ids', 0], False),
    (True, ['mapping', 'vertex_sources', 0], False),
    (True, ['mapping', 'face_sources', 0], 0.0),
])
def test_rehashed_witness_rejects_equal_values_with_different_json_types(tmp_path, derived, path, value):
    mesh = retained(tmp_path)
    domain = bind(tmp_path, mesh)
    if derived:
        output, mapping = refine(tmp_path, mesh)
        domain = remap_surface_domain(tmp_path, domain, mesh, output, **OWNER, **mapping)
    document = read_surface_domain(tmp_path, domain, **OWNER)
    target = document
    for key in path[:-1]:
        target = target[key]
    assert target[path[-1]] == value  # Python equality alone would admit this forgery.
    assert type(target[path[-1]]) is not type(value)
    target[path[-1]] = value
    with pytest.raises(SurfaceDomainError):
        read_surface_domain(tmp_path, forged(tmp_path, document), **OWNER)
    before = set((tmp_path / 'geometry/surface_domains').iterdir())
    with pytest.raises(SurfaceDomainError):
        persist_surface_domain(tmp_path, document)
    assert set((tmp_path / 'geometry/surface_domains').iterdir()) == before


def test_malformed_mapping_raises_domain_error_without_new_candidate(tmp_path):
    mesh = retained(tmp_path)
    domain = bind(tmp_path, mesh)
    document = read_surface_domain(tmp_path, domain, **OWNER)
    document['mapping'] = {}
    with pytest.raises(SurfaceDomainError, match='Initial domain'):
        read_surface_domain(tmp_path, forged(tmp_path, document), **OWNER)
    output, mapping = refine(tmp_path, mesh)
    before = set((tmp_path / 'geometry/surface_domains').iterdir())
    mapping['barycentric_sources']['4']['weight_numerators'] = 1
    with pytest.raises(SurfaceDomainError, match='weight_numerators'):
        remap_surface_domain(tmp_path, domain, mesh, output, **OWNER, **mapping)
    assert set((tmp_path / 'geometry/surface_domains').iterdir()) == before


def test_exact_dependency_closure_and_real_freeze_relocate_nested_domains(tmp_path):
    root = tmp_path / 'original'
    mesh = retained(root, folded=True)
    domain = bind(root, mesh, scaled=False)
    atlas_mesh, atlas_mapping = atlas(root, mesh)
    domain = remap_surface_domain(root, domain, mesh, atlas_mesh, **OWNER, **atlas_mapping)
    refined, mapping = refine(root, atlas_mesh)
    domain = remap_surface_domain(root, domain, atlas_mesh, refined, **OWNER, **mapping)
    document = read_surface_domain(root, domain, **OWNER)
    source = {'entities': [{'id': OWNER['entity_id'], 'kind': 'mesh',
                           'geometry': {**refined, 'id': OWNER['part_id'], 'surface_domain': domain}}]}
    closure = DependencyClosure(source, root)
    assert len(closure.records) == 6  # Three actual meshes and three domain generations.
    destination = tmp_path / 'relocated'
    capture = freeze_source(source, root, destination)
    relocated = capture['source']['entities'][0]['geometry']
    restored = read_surface_domain(destination, relocated['surface_domain'], **OWNER, mesh_ref=relocated)
    assert restored['domain_id'] == document['domain_id']
    assert restored['uv_m'] == document['uv_m']
    assert restored['face_chart_ids'] == document['face_chart_ids']
    assert restored['generation'] == 2
    output = material_consumer_mesh(destination, relocated['surface_domain'], relocated, **OWNER)
    assert np.array_equal(_read(output, destination)['uv'], document['uv_m'])
    assert read_surface_domain(root, domain, **OWNER) == document


def test_consumer_preserves_absent_authored_normals(tmp_path):
    p = tmp_path / 'no-normals.ply'
    p.write_text('ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\n'
                 'property float z\nproperty float u\nproperty float v\nelement face 1\n'
                 'property list uchar int vertex_indices\nend_header\n'
                 '0 0 0 0 0\n1 0 0 1 0\n0 1 0 0 1\n3 0 1 2\n')
    mesh = ref(tmp_path, p.name)
    domain = bind(tmp_path, mesh, scaled=False)
    outcome = material_consumer_mesh(tmp_path, domain, mesh, **OWNER)
    assert _read(outcome, tmp_path)['normals'] is None
    assert outcome['geometry_preservation']['normals_exact'] is True

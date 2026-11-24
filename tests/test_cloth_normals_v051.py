"""Owned curved-cloth repair keeps authored source and delivered normal policy.

The oracles enumerate retained lattice samples and independently integrate
corner angles. They never call the producer's stencil or normal helpers to
decide whether retention or the stored normal field is correct. Native visual
acceptance remains a separate, camera-bound qualification.
"""
import copy
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read, apply_mesh_edits
from imaginery.authoring_requests import validate_edit_request, validate_step_request
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.authoring_uv import apply_uv_edits
from imaginery.cloth_normals import POLICY, apply_cloth_refinements, grid_stencils
from imaginery.meshes import topology_report, write_ply
from imaginery.provenance import file_sha256, freeze_source, verify_retained
from imaginery.room_authoring import execute_chunk
from imaginery.service import StudioService
from imaginery.store import ProjectStore
from imaginery.surface_domain import SurfaceDomainError, read_surface_domain
from imaginery.tool_schemas_v050 import schemas
from test_cloth_surface_v051 import (
    ENTITY, PART, compiled_cloth, domain, entity, example_strokes, part,
    ready_room, stroke_request,
)


def _request(source, grid=(192, 64)):
    mesh = part(source)
    return {'entity_id': ENTITY, 'part_id': PART,
            'expected_mesh_sha256': mesh['artifact_sha256'],
            'expected_domain_sha256': mesh['surface_domain']['sha256'],
            'to_grid': list(grid)}


def _owned_request(state, action, **extra):
    return {'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
            'base_revision': state['base_revision'], 'action_id': action, **extra}


def _inventory(root):
    return {path.relative_to(root).as_posix(): file_sha256(path)
            for path in (Path(root) / 'geometry').rglob('*') if path.is_file()}


def _retained_indices(old=(48, 64), new=(192, 64)):
    """Enumerate the public six-chart lattice, independent of producer weights."""
    ou, ov = old; nu, nv = new
    ru, rv = nu // ou, nv // ov
    old_half = (ou + 1) * (ov + 1) + 2 * ou + 2 * ov + 4
    new_half = (nu + 1) * (nv + 1) + 2 * nu + 2 * nv + 4
    mapping = []
    for side in range(2):
        mapping.extend(side * new_half + (j * rv) * (nu + 1) + i * ru
                       for j in range(ov + 1) for i in range(ou + 1))
        start = (nu + 1) * (nv + 1)
        for old_length, new_length, stride in (
                (ou, nu, ru), (ov, nv, rv), (ou, nu, ru), (ov, nv, rv)):
            mapping.extend(side * new_half + start + k * stride
                           for k in range(old_length + 1))
            start += new_length + 1
    assert len(mapping) == 2 * old_half
    return np.asarray(mapping, dtype=np.int64)


def _angle_weighted_normals(vertices, faces):
    """Direct corner-angle integral with no Trimesh or Studio normal helper."""
    vertices = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    triangles = vertices[faces]
    face_normals = np.cross(triangles[:, 1] - triangles[:, 0],
                            triangles[:, 2] - triangles[:, 0])
    face_normals /= np.linalg.norm(face_normals, axis=1)[:, None]
    accumulated = np.zeros_like(vertices)
    for corner in range(3):
        a = triangles[:, (corner + 1) % 3] - triangles[:, corner]
        b = triangles[:, (corner + 2) % 3] - triangles[:, corner]
        cosine = np.einsum('ij,ij->i', a, b) / (
            np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))
        angle = np.arccos(np.clip(cosine, -1, 1))
        np.add.at(accumulated, faces[:, corner], face_normals * angle[:, None])
    lengths = np.linalg.norm(accumulated, axis=1)
    assert np.all(lengths > 0)
    return accumulated / lengths[:, None]


@pytest.fixture(scope='module')
def painted_detail(tmp_path_factory):
    root = tmp_path_factory.mktemp('normal-painted-detail')
    source, plan = ready_room(root)
    mesh = _read(part(source), root)
    center = 8 * 13 + 6
    half = len(mesh['vertices']) // 2
    source = apply_uv_edits(source, root, [{'entity_id': ENTITY, 'part_id': PART,
        'expected_mesh_sha256': part(source)['artifact_sha256'], 'vertex_indices': [center],
        'uv': [(mesh['uv'][center] + [.006, -.004]).tolist()]}])['source']
    source = apply_surface_domains(source, root, [{'entity_id': ENTITY, 'part_id': PART,
        'expected_mesh_sha256': part(source)['artifact_sha256'],
        'uv_units': 'metres', 'metre_scale': [1, 1]}])['source']
    source = apply_surface_strokes(source, root, [
        stroke_request(source, root, stroke) for stroke in example_strokes(source, root)])['source']
    source = apply_mesh_edits(source, root, [{'entity_id': ENTITY, 'part_id': PART,
        'vertex_indices': [center, half + center],
        'displacement_m': [.012, .006, -.003]}])['source']
    mesh = _read(part(source), root)
    # Presentation UV deliberately differs from the metric domain. Copying
    # either channel into the other cannot pass the retention assertions.
    source = apply_uv_edits(source, root, [{'entity_id': ENTITY, 'part_id': PART,
        'expected_mesh_sha256': part(source)['artifact_sha256'], 'vertex_indices': [center],
        'uv': [(mesh['uv'][center] + [.017, .009]).tolist()]}])['source']
    source = execute_chunk(plan['chunks'][2], source, root)['source']
    source['timeline'].update(time=.375, evaluate=False, tracks=[{
        'target': 'untouched', 'property': 'position', 'interpolation': 'linear',
        'keyframes': [{'time': 0, 'value': [9, 0, .5]},
                      {'time': 2, 'value': [9.1, 0, .5]}]}])
    assert len(_read(part(source), root)['vertices']) == 6826
    return root, source, plan


@pytest.fixture
def detailed_copy(painted_detail, tmp_path):
    original_root, source, plan = painted_detail
    root = tmp_path / 'project'
    shutil.copytree(original_root, root)
    return root, copy.deepcopy(source), copy.deepcopy(plan)


@pytest.fixture(scope='module')
def refined_seed(painted_detail, tmp_path_factory):
    original_root, original, plan = painted_detail
    root = tmp_path_factory.mktemp('normal-refined-seed') / 'project'
    shutil.copytree(original_root, root)
    before = copy.deepcopy(original)
    expected_maps = compiled_cloth(before, root)[2]
    result = apply_cloth_refinements(before, root, [_request(before)])
    assert before == original
    return root, before, result['source'], copy.deepcopy(plan), expected_maps


@pytest.fixture
def refined_copy(refined_seed, tmp_path):
    original_root, before, source, plan, maps = refined_seed
    root = tmp_path / 'project'
    shutil.copytree(original_root, root)
    return root, copy.deepcopy(before), copy.deepcopy(source), copy.deepcopy(plan), maps


def test_all_authored_samples_domains_paint_and_unrelated_source_survive(refined_seed):
    root, before, source, _, before_maps = refined_seed
    original = _read(part(before), root)
    final = _read(part(source), root)
    old_domain, new_domain = domain(before, root), domain(source, root)
    mapping = _retained_indices()
    assert len(mapping) == 6826 and len(set(mapping.tolist())) == 6826
    assert np.array_equal(final['vertices'][mapping], original['vertices'])
    assert np.array_equal(final['uv'][mapping], original['uv'])
    assert np.array_equal(np.asarray(new_domain['uv_m'])[mapping], old_domain['uv_m'])
    assert new_domain['chart_ids'] == old_domain['chart_ids']
    assert new_domain['domain_id'] == old_domain['domain_id']
    assert len(new_domain['chart_ids']) == len(set(new_domain['face_chart_ids'])) == 6
    assert new_domain['generation'] == old_domain['generation'] + 1
    assert entity(source)['params']['surface_paint'] == entity(before)['params']['surface_paint']
    assert not np.array_equal(final['uv'], np.asarray(new_domain['uv_m']))
    consumer, _, maps = compiled_cloth(source, root)
    assert maps == before_maps and maps
    assert np.array_equal(consumer['uv'], np.asarray(new_domain['uv_m'], dtype=np.float32))
    for channel in ('vertices', 'faces', 'normals'):
        assert np.array_equal(consumer[channel], final[channel])
    assert {k: v for k, v in source.items() if k != 'entities'} == {
        k: v for k, v in before.items() if k != 'entities'}
    assert [row for row in source['entities'] if row['id'] != ENTITY] == [
        row for row in before['entities'] if row['id'] != ENTITY]
    assert topology_report(final['vertices'], final['faces'])['closed']
    half = len(final['vertices']) // 2
    assert np.array_equal(final['vertices'][:half, [0, 2]], final['vertices'][half:, [0, 2]])
    assert np.allclose(final['vertices'][:half, 1] - final['vertices'][half:, 1], .003,
                       rtol=0, atol=.00000002)
    support = entity(source)['params']['room_authoring']['support']
    assert np.all(final['vertices'][support['top_front_vertex_indices'], 2] == 0)
    assert np.all(final['vertices'][support['top_back_vertex_indices'], 2] == 0)


def test_stored_normals_follow_actual_edited_geometry_and_surface_has_curvature(refined_seed):
    root, before, source, _, _ = refined_seed
    old, new = _read(part(before), root), _read(part(source), root)
    expected = _angle_weighted_normals(new['vertices'], new['faces'])
    assert np.allclose(new['normals'], expected, rtol=0, atol=.000001)
    assert np.allclose(np.linalg.norm(new['normals'], axis=1), 1, rtol=0, atol=.000001)
    # An actual-surface sample midway between retained columns must depart
    # from their straight chord. Coplanar triangle splitting fails this check.
    row = 48
    chord = (old['vertices'][row * 49 + np.arange(48)] +
             old['vertices'][row * 49 + np.arange(1, 49)]) / 2
    middle = new['vertices'][row * 193 + 4 * np.arange(48) + 2]
    assert np.max(np.linalg.norm(middle - chord, axis=1)) > .0005
    receipt = entity(source)['params']['room_authoring']['normal_refinement']
    assert receipt['normal_policy'] == POLICY == 'angle_weighted_actual_mesh_v1'
    assert receipt['camera_dependent'] is False
    assert receipt['coarse_to_fine'] == _retained_indices().tolist()


def test_one_larger_candidate_preserves_the_intermediate_and_original_samples(refined_copy):
    root, original, medium, _, _ = refined_copy
    before = copy.deepcopy(medium)
    result = apply_cloth_refinements(medium, root, [_request(medium, (384, 64))])
    final = result['source']
    old_mesh, mid_mesh, new_mesh = (_read(part(x), root) for x in (original, medium, final))
    mapping = _retained_indices((192, 64), (384, 64))
    assert np.array_equal(new_mesh['vertices'][mapping], mid_mesh['vertices'])
    assert np.array_equal(new_mesh['uv'][mapping], mid_mesh['uv'])
    assert np.array_equal(new_mesh['vertices'][_retained_indices(new=(384, 64))], old_mesh['vertices'])
    assert medium == before
    assert entity(final)['params']['room_authoring']['grid'] == [384, 64]
    assert len(new_mesh['vertices']) == 51850 and len(new_mesh['faces']) == 100096
    assert domain(final, root)['chart_ids'] == domain(medium, root)['chart_ids']


def test_room_detail_replay_and_same_grid_operation_preserve_the_refined_source(refined_seed):
    root, _, source, plan, _ = refined_seed
    original = copy.deepcopy(source)
    inventory = _inventory(root)
    replayed = execute_chunk(plan['chunks'][2], source, root)['source']
    unchanged = apply_cloth_refinements(source, root, [_request(source)])['source']
    assert replayed == unchanged == original == source
    assert _inventory(root) == inventory


def test_refined_domain_and_normal_field_survive_content_closure_relocation(refined_seed, tmp_path):
    root, _, source, _, expected_maps = refined_seed
    expected = _read(part(source), root)
    capture = freeze_source(source, root, tmp_path / 'relocated-content')
    assert verify_retained(capture['manifest_path']) == capture['basis']
    relocated = capture['source']; destination = Path(capture['manifest_path']).parent
    actual, _, maps = compiled_cloth(relocated, destination)
    for channel in ('vertices', 'faces', 'normals'):
        assert np.array_equal(actual[channel], expected[channel])
    assert maps == expected_maps
    assert domain(relocated, destination)['chart_ids'] == domain(source, root)['chart_ids']
    assert entity(relocated)['params']['room_authoring']['normal_refinement']['normal_policy'] == POLICY
    assert relocated['timeline'] == source['timeline']


@pytest.mark.parametrize('field,value', [
    ('expected_mesh_sha256', '0' * 64), ('expected_domain_sha256', '0' * 64),
    ('to_grid', [96, 64]), ('to_grid', [192, 65]), ('to_grid', [192.0, 64]),
    ('part_id', 'missing-part'),
])
def test_wrong_identity_or_grid_rejects_before_source_or_asset_write(detailed_copy, field, value):
    root, source, _ = detailed_copy
    request = _request(source); request[field] = value
    original, inventory = copy.deepcopy(source), _inventory(root)
    with pytest.raises(ValueError):
        apply_cloth_refinements(source, root, [request])
    assert source == original and _inventory(root) == inventory


def test_changed_baseline_is_rejected_before_any_candidate_is_retained(detailed_copy):
    root, source, _ = detailed_copy
    baseline = root / entity(source)['params']['room_authoring']['baseline']['path']
    baseline.write_bytes(baseline.read_bytes() + b'tampered-baseline')
    original, inventory = copy.deepcopy(source), _inventory(root)
    with pytest.raises(ValueError):
        apply_cloth_refinements(source, root, [_request(source)])
    assert source == original and _inventory(root) == inventory


@pytest.mark.parametrize('field', ['uv_m', 'coarse_to_fine', 'normal_policy', 'stored_normals'])
def test_rehashed_refinement_forgery_cannot_replace_the_retained_witness(refined_copy, field):
    root, _, source, _, _ = refined_copy
    document = domain(source, root)
    target = part(source)
    if field == 'uv_m':
        document['uv_m'][17][0] += .001
    elif field == 'coarse_to_fine':
        document['mapping']['coarse_to_fine'][17] += 1
    elif field == 'normal_policy':
        document['mapping']['normal_policy'] = 'camera_facing_patch'
    else:
        arrays = _read(target, root)
        normals = arrays['normals'].copy(); normals[17] *= -1
        mesh_path = root / 'geometry/forged-normal-field.ply'
        write_ply(mesh_path, arrays['vertices'], arrays['faces'], normals, arrays['uv'])
        mesh_ref = {'path': mesh_path.relative_to(root).as_posix(),
                    'sha256': file_sha256(mesh_path), 'immutable': True}
        document['mesh'] = mesh_ref
        target.update(path=mesh_ref['path'], artifact_sha256=mesh_ref['sha256'])
    path = root / 'geometry' / ('forged-normal-witness-' + field + '.json')
    path.write_text(json.dumps(document))
    reference = {'path': path.relative_to(root).as_posix(),
                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'immutable': True}
    target['surface_domain'] = reference
    original, inventory = copy.deepcopy(source), _inventory(root)
    with pytest.raises(SurfaceDomainError):
        read_surface_domain(root, reference, entity_id=ENTITY, part_id=PART, mesh_ref=target)
    with pytest.raises(ValueError):
        apply_cloth_refinements(source, root, [_request(source)])
    assert source == original and _inventory(root) == inventory


def test_ordinary_owned_edit_replays_the_same_checkpoint_and_preserves_the_source(detailed_copy, monkeypatch):
    root, source, _ = detailed_copy
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(root.parent / 'resources'))
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': [ENTITY],
            'editable_material_ids': ['room-material-cloth'], 'protected_fields': ['/entities/untouched'],
            'base_revision': service.store.source['revision'], 'action_id': 'owned-normal-source'})
        before = service.store.snapshot()
        request = _owned_request(state, 'refine-owned-cloth', cloth_refinements=[_request(before)])
        result = service.call('authoring.edit', request)
        after = service.store.snapshot(); checkpoint = result['checkpoint_id']
        assert result['base_revision'] == state['base_revision'] + 1
        assert result['cloth_measurements'][0]['normal_policy'] == POLICY
        assert entity(after)['params']['room_authoring']['grid'] == [192, 64]
        assert after['timeline'] == before['timeline']
        assert entity(after, 'untouched') == entity(before, 'untouched')
        replay = service.call('authoring.edit', request)
        assert replay['replayed'] is True and replay['checkpoint_id'] == checkpoint
        assert service.store.snapshot() == after
        changed = copy.deepcopy(request); changed['cloth_refinements'][0]['to_grid'] = [384, 64]
        with pytest.raises(ValueError, match='different request'):
            service.call('authoring.edit', changed)
        assert service.store.snapshot() == after
    finally:
        service.manager.close()


def test_public_edit_and_step_expose_one_explicit_refinement_list():
    request = {'session_id': 'session', 'expected_checkpoint': 'checkpoint', 'base_revision': 0,
               'action_id': 'refine', 'cloth_refinements': [{
                   'entity_id': ENTITY, 'part_id': PART, 'expected_mesh_sha256': 'a' * 64,
                   'expected_domain_sha256': 'b' * 64, 'to_grid': [192, 64]}]}
    assert validate_edit_request(request) is None
    assert validate_step_request(request) is None
    contracts = schemas()
    for operation in ('authoring.edit', 'authoring.step'):
        properties, required = contracts[operation]
        assert 'cloth_refinements' in properties and properties['cloth_refinements']['type'] == 'array'
        item = properties['cloth_refinements']['items']
        assert item['additionalProperties'] is False
        assert {'entity_id', 'expected_mesh_sha256', 'expected_domain_sha256', 'to_grid'} <= set(item['required'])
    for mutate in (
            lambda x: x.update(cloth_refinements={}),
            lambda x: x.update(adopt_current=True),
            lambda x: x.update(geometry_edits=[{'entity_id': ENTITY}]),
            lambda x: x['cloth_refinements'][0].update(to_grid=[True, 64]),
            lambda x: x['cloth_refinements'][0].update(camera_dependent=True)):
        invalid = copy.deepcopy(request); mutate(invalid)
        with pytest.raises(ValueError):
            validate_edit_request(invalid)


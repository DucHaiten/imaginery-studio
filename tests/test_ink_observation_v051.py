"""Real Ink pixels stay derived from the ordinary editable source.

These tests use the pinned Node consumer, not a replacement splat renderer.
Image quality is deliberately separate from source/consumer invariants.
"""
import copy
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts
from imaginery.provenance import DependencyClosure, file_sha256, source_basis
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict
from imaginery.surface_domain import read_surface_domain
from test_surface_domain_integration_v051 import edit, session
from test_surface_paint_integration_v051 import bound_scene, material, request, texture_paths


SETTINGS = {'width': 160, 'height': 128, 'spacing_m': .012,
            'max_splats': 25000, 'seed': 173,
            'yaw_degrees': 24, 'pitch_degrees': 12,
            'light_direction': [-.4, .8, .7], 'ambient': .35}


def part(source, part_id='panel'):
    return next(p for p in active_geometry_parts(source['entities'][0]) if p['id'] == part_id)


def current_domain(source, root):
    p = part(source)
    return read_surface_domain(root, p['surface_domain'], entity_id='instrument', part_id='panel')


def dependencies(source, root):
    return {name: row['sha256'] for name, row in DependencyClosure(source, root).records.items()}


def observed(service, **arguments):
    source = service.store.snapshot()
    root = service.store.project_dir
    before = dependencies(source, root)
    call = {'entity_id': 'instrument', 'settings': copy.deepcopy(SETTINGS),
            'expected_revision': source['revision'],
            'expected_basis': source_basis(source, root)['fingerprint'], **arguments}
    result = service.call('ink.observe', call)
    assert service.store.snapshot() == source
    assert all(file_sha256(name) == sha for name, sha in before.items())
    assert result['source_unchanged'] is True
    assert result['source_revision'] == source['revision']
    assert result['source_basis']['fingerprint'] == source_basis(source, root)['fingerprint']
    assert result['entity_id'] == 'instrument'
    for key in ('source_manifest', 'compiled_manifest', 'receipt_path'):
        assert Path(result[key]).is_file()
        json.loads(Path(result[key]).read_text())
    for key in ('image', 'glb'):
        assert Path(result[key]['path']).is_file()
        assert file_sha256(result[key]['path']) == result[key]['sha256']
    with Image.open(result['image']['path']) as image:
        assert image.size == (call['settings']['width'], call['settings']['height'])
        pixels = np.asarray(image.convert('RGB'))
        assert np.unique(pixels.reshape(-1, 3), axis=0).shape[0] > 8
    return result


def test_actual_ink_pixels_select_owner_and_are_repeatable_without_source_changes(tmp_path):
    source = bound_scene(tmp_path, multipart=True, textured=True)
    other = copy.deepcopy(source['entities'][0])
    other['id'] = 'unrelated'
    for p in active_geometry_parts(other):
        p.pop('surface_domain', None)
    source['entities'].append(other)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        edit(service, state, 'paint-for-ink', surface_strokes=[request(service.store.snapshot(), tmp_path)])
        first = observed(service, part_id='panel')
        second = observed(service, part_id='panel')
        assert first['image']['sha256'] == second['image']['sha256']
        assert first['part_ids'] == ['panel']
        from pygltflib import GLTF2
        document = GLTF2().load(first['glb']['path'])
        bindings = {(p.extras['source_entity_id'], p.extras['source_part_id'])
                    for m in document.meshes for p in m.primitives}
        assert bindings == {('instrument', 'panel')}
        # Isolating a part must preserve its compiled material override. A
        # correctly named primitive can still silently lose its painted maps.
        _, compiled_material = material(prepare_snapshot(service.store.snapshot(), tmp_path))
        maps = texture_paths(compiled_material, tmp_path)
        selected = document.meshes[0].primitives[0]
        exported_material = document.materials[selected.material]
        binary = document.binary_blob()
        def exported_pixels(info):
            image = document.images[document.textures[info.index].source]
            view = document.bufferViews[image.bufferView]
            offset = view.byteOffset or 0
            return np.asarray(Image.open(io.BytesIO(binary[offset:offset + view.byteLength])).convert('RGB'))
        pbr = exported_material.pbrMetallicRoughness
        assert pbr.baseColorTexture is not None
        assert np.array_equal(exported_pixels(pbr.baseColorTexture),
                              np.asarray(Image.open(maps['base_color']).convert('RGB')))
        assert pbr.metallicRoughnessTexture is not None
        assert np.array_equal(exported_pixels(pbr.metallicRoughnessTexture)[..., 1],
                              np.asarray(Image.open(maps['roughness']).convert('L')))
        assert exported_material.normalTexture is not None
        assert np.array_equal(exported_pixels(exported_material.normalTexture),
                              np.asarray(Image.open(maps['normal']).convert('RGB')))
        assert service.store.snapshot()['entities'][1] == other
        all_parts = observed(service)
        assert set(all_parts['part_ids']) == {'panel', 'second'}
    finally:
        service.manager.close()


@pytest.mark.parametrize('arguments', [
    {'entity_id': 'missing'}, {'part_id': 'missing'},
    {'expected_revision': -1}, {'expected_basis': '0' * 64},
])
def test_invalid_owner_or_stale_source_is_refused_without_source_mutation(tmp_path, arguments):
    source = bound_scene(tmp_path, textured=True)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        before = service.store.snapshot()
        hashes = dependencies(before, tmp_path)
        with pytest.raises((ValueError, RevisionConflict)):
            service.call('ink.observe', {'entity_id': 'instrument', 'settings': SETTINGS, **arguments})
        assert service.store.snapshot() == before
        assert all(file_sha256(path) == sha for path, sha in hashes.items())
    finally:
        service.manager.close()


@pytest.mark.parametrize('settings', [
    {'width': True}, {'width': 160.5}, {'width': 0}, {'height': 2048},
    {'spacing_m': 0}, {'spacing_m': float('nan')},
    {'max_splats': 0}, {'max_splats': True},
    {'seed': False}, {'yaw_degrees': float('inf')},
    {'light_direction': [0, 0, 0]}, {'light_direction': [1, 2]},
    {'ambient': -1}, {'ambient': 2}, {'unknown_setting': 1},
])
def test_observation_profile_has_finite_explicit_limits(tmp_path, settings):
    service = StudioService(ProjectStore.create(tmp_path, source=bound_scene(tmp_path, textured=True)))
    try:
        before = service.store.snapshot()
        with pytest.raises(ValueError):
            service.call('ink.observe', {'entity_id': 'instrument', 'settings': {**SETTINGS, **settings}})
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


def test_dense_sampling_stops_at_declared_budget(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path, source=bound_scene(tmp_path, textured=True)))
    try:
        before = service.store.snapshot()
        with pytest.raises((ValueError, RuntimeError), match='budget|splat|spacing|limit'):
            service.call('ink.observe', {'entity_id': 'instrument',
                'settings': {**SETTINGS, 'spacing_m': .0001, 'max_splats': 256}})
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


def test_metric_paint_survives_atlas_refinement_sculpt_and_fresh_store(tmp_path):
    source = bound_scene(tmp_path, multipart=True, textured=True)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        state = edit(service, state, 'paint', surface_strokes=[request(service.store.snapshot(), tmp_path)])
        painted = service.store.snapshot()
        stack = copy.deepcopy(painted['entities'][0]['params']['surface_paint'])
        protected_part = copy.deepcopy(part(painted, 'second'))
        protected_hash = file_sha256(tmp_path / protected_part['path'])
        domain_before = current_domain(painted, tmp_path)
        before_mesh = _read(part(painted), tmp_path)
        _, first_material = material(prepare_snapshot(painted, tmp_path))
        map_hashes = {k: file_sha256(v) for k, v in texture_paths(first_material, tmp_path).items()}
        observed(service, part_id='panel')

        state = edit(service, state, 'atlas', uv_atlas=[{'entity_id': 'instrument', 'part_id': 'panel',
            'expected_mesh_sha256': part(painted)['artifact_sha256'], 'padding': .02}])
        atlas = service.store.snapshot()
        atlas_mesh = _read(part(atlas), tmp_path)
        atlas_domain = current_domain(atlas, tmp_path)
        original_correspondence = {tuple(v): np.asarray(uv, np.float32)
            for v, uv in zip(before_mesh['vertices'], domain_before['uv_m'])}
        assert atlas_domain['domain_id'] == domain_before['domain_id']
        assert all(np.array_equal(original_correspondence[tuple(v)], np.asarray(uv, np.float32))
                   for v, uv in zip(atlas_mesh['vertices'], atlas_domain['uv_m']))
        old_count = len(atlas_mesh['vertices'])
        state = edit(service, state, 'refine', topology_refinements=[{'entity_id': 'instrument',
            'part_id': 'panel', 'expected_mesh_sha256': part(atlas)['artifact_sha256'],
            'face_indices': [0], 'max_surface_error_m': .000001}])
        refined = service.store.snapshot()
        mesh = _read(part(refined), tmp_path)
        refined_domain = current_domain(refined, tmp_path)
        assert len(mesh['vertices']) > old_count
        assert np.array_equal(mesh['vertices'][:old_count], atlas_mesh['vertices'])
        assert np.array_equal(np.asarray(refined_domain['uv_m'][:old_count], np.float32),
                              np.asarray(atlas_domain['uv_m'], np.float32))
        state = edit(service, state, 'sculpt', geometry_edits=[{'entity_id': 'instrument',
            'part_id': 'panel', 'expected_mesh_sha256': part(refined)['artifact_sha256'],
            'vertex_indices': [old_count], 'displacement_m': [0, -.012, 0],
            'protected_vertex_indices': list(range(old_count))}])
        final = service.store.snapshot()
        final_mesh = _read(part(final), tmp_path)
        final_domain = current_domain(final, tmp_path)
        assert final['entities'][0]['params']['surface_paint'] == stack
        assert final['materials'] == source['materials']
        assert part(final, 'second') == protected_part
        assert file_sha256(tmp_path / protected_part['path']) == protected_hash
        assert np.array_equal(final_mesh['vertices'][:old_count], atlas_mesh['vertices'])
        assert np.array_equal(final_mesh['faces'], mesh['faces'])
        assert np.array_equal(final_mesh['uv'], mesh['uv'])
        assert np.array_equal(np.asarray(final_domain['uv_m'], np.float32),
                              np.asarray(refined_domain['uv_m'], np.float32))
        _, final_material = material(prepare_snapshot(final, tmp_path))
        assert {k: file_sha256(v) for k, v in texture_paths(final_material, tmp_path).items()} == map_hashes
        result = observed(service, part_id='panel')
    finally:
        service.manager.close()
    reopened = StudioService(ProjectStore.open(tmp_path))
    try:
        after = observed(reopened, part_id='panel')
        assert after['image']['sha256'] == result['image']['sha256']
        assert reopened.store.snapshot() == final
    finally:
        reopened.manager.close()


@pytest.mark.parametrize('change', ['geometry', 'paint', 'light'])
def test_required_observation_is_invalidated_by_a_later_source_edit(tmp_path, change):
    service = StudioService(ProjectStore.create(tmp_path, source=bound_scene(tmp_path, textured=True)))
    try:
        service.call('workflow.configure', {'goal': {'intent': 'Observe the current source with Ink',
            'required_operations': ['ink.observe']}})
        state = session(service)
        observed(service, part_id='panel')
        status, initial = service.workflow.operations.evaluate(service.store.snapshot(), preflight=False)
        assert status == 'PASS' and not initial['missing_operations']
        if change == 'geometry':
            p = part(service.store.snapshot())
            edit(service, state, 'change-geometry', geometry_edits=[{
                'entity_id': 'instrument', 'part_id': 'panel',
                'expected_mesh_sha256': p['artifact_sha256'], 'vertex_indices': [0],
                'displacement_m': [0, -.01, 0], 'protected_vertex_indices': [1, 2, 3]}])
        elif change == 'paint':
            edit(service, state, 'change-paint', surface_strokes=[request(service.store.snapshot(), tmp_path)])
        else:
            service.call('light.add', {'id': 'new-key', 'type': 'point',
                'position': [1, -1, 1], 'intensity': 3, 'color': [1, 1, 1]})
        status, stale = service.workflow.operations.evaluate(service.store.snapshot(), preflight=False)
        assert status == 'FAIL' and stale['missing_operations'] == ['ink.observe']
        observed(service, part_id='panel')
        status, fresh = service.workflow.operations.evaluate(service.store.snapshot(), preflight=False)
        assert status == 'PASS' and not fresh['missing_operations']
    finally:
        service.manager.close()


@pytest.mark.parametrize('artifact', ['source_manifest', 'compiled_manifest', 'receipt_path'])
def test_required_observation_checks_retained_manifest_and_receipt_bytes(tmp_path, artifact):
    service = StudioService(ProjectStore.create(tmp_path, source=bound_scene(tmp_path, textured=True)))
    try:
        service.call('workflow.configure', {'goal': {'intent': 'Keep the exact Ink observation evidence',
            'required_operations': ['ink.observe']}})
        result = observed(service, part_id='panel')
        status, _ = service.workflow.operations.evaluate(service.store.snapshot(), preflight=False)
        assert status == 'PASS'
        path = Path(result[artifact])
        path.write_bytes(path.read_bytes() + b'\n')
        status, invalid = service.workflow.operations.evaluate(service.store.snapshot(), preflight=False)
        assert status == 'FAIL'
        assert invalid['missing_operations'] == ['ink.observe']
    finally:
        service.manager.close()

"""Persistent surface strokes use ordinary owned edits and real consumers."""
import copy
import io
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.authoring_geometry import _read
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.meshes import active_geometry_parts, effective_material_id
from imaginery.provenance import file_sha256, freeze_source, source_basis
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict
from imaginery.surface_domain import read_surface_domain
from test_surface_domain_integration_v051 import scene, bind_request, edit, session


def bound_scene(root, *, multipart=False, inline=False, textured=False):
    source = scene(root, multipart=multipart, inline=inline)
    if textured:
        pixels = np.zeros((48, 64, 3), dtype=np.uint8)
        pixels[..., 0] = np.arange(64, dtype=np.uint8)
        pixels[..., 1] = 120
        pixels[..., 2] = 180
        Image.fromarray(pixels).save(root / 'albedo.png')
        Image.fromarray(np.full((48, 64), 100, dtype=np.uint8)).save(root / 'roughness.png')
        Image.new('RGB', (48, 48), (128, 128, 255)).save(root / 'normal.png')
        source['materials']['default'].update(textures={
            'base_color': {'path': 'albedo.png', 'uv_scale': [2.5, 10 / 3]},
            'roughness': {'path': 'roughness.png', 'uv_scale': [2.5, 10 / 3]},
            'normal': {'path': 'normal.png', 'uv_scale': [2.5, 10 / 3]}})
    return apply_surface_domains(source, root, [bind_request(source)])['source']


def request(source, root, *, op='add', stroke_id='red-mark', entity_id='instrument', part_id='panel', **changes):
    entity = next(item for item in source['entities'] if item['id'] == entity_id)
    part = next(item for item in active_geometry_parts(entity) if item.get('id') == part_id)
    reference = part['surface_domain']
    domain = read_surface_domain(root, reference, entity_id=entity_id, part_id=part_id)
    value = {'entity_id': entity_id, 'part_id': part_id, 'domain_id': domain['domain_id'],
             'expected_domain_sha256': reference['sha256'], 'op': op}
    if op == 'remove':
        value['stroke_id'] = stroke_id
    else:
        value['stroke'] = {'stroke_id': stroke_id, 'uv_path_m': [[.15, .15], [.25, .15]],
                           'radius_m': .025, 'base_color': [.9, .02, .01], 'roughness': .8}
    value.update(changes)
    return value


def material(snapshot, entity_id='instrument', part_id='panel'):
    entity = next(item for item in snapshot['entities'] if item['id'] == entity_id)
    part = next(item for item in active_geometry_parts(entity) if item.get('id') == part_id)
    key = effective_material_id(entity, part)
    return key, snapshot['materials'][key]


def texture_paths(value, root):
    return {key: root / (item['path'] if isinstance(item, dict) else item)
            for key, item in value.get('textures', {}).items() if item}


def geometry_and_textures(root):
    return {str(path.relative_to(root)): file_sha256(path) for folder in ['geometry', 'textures']
            for path in (root / folder).rglob('*') if path.is_file()}


def test_owned_stroke_is_idempotent_and_rejects_stale_or_unrelated_owners(tmp_path):
    source = bound_scene(tmp_path)
    other = copy.deepcopy(source['entities'][0]); other['id'] = 'other'
    other['geometry'].pop('surface_domain')
    source['entities'].append(other)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service); before = service.store.snapshot()
        operation = request(before, tmp_path)
        with pytest.raises(ValueError, match='unrelated'):
            edit(service, state, 'wrong-owner', surface_strokes=[{**operation, 'entity_id': 'other'}])
        assert service.store.snapshot() == before
        result = edit(service, state, 'paint', surface_strokes=[operation])
        assert result['surface_paint_measurements'][0]['source_material_unchanged']
        assert result['surface_paint_measurements'][0]['geometry_unchanged']
        assert edit(service, state, 'paint', surface_strokes=[operation])['checkpoint_id'] == result['checkpoint_id']
        with pytest.raises(RevisionConflict, match='checkpoint|revision|stale'):
            edit(service, state, 'old-state', surface_strokes=[operation])
        after = service.store.snapshot()
        assert after['materials'] == before['materials']
        assert after['entities'][0]['geometry'] == before['entities'][0]['geometry']
        assert after['entities'][1] == before['entities'][1]
        assert len(after['entities'][0]['params']['surface_paint']['parts'][0]['strokes']) == 1
        assert source_basis(before, tmp_path)['fingerprint'] != source_basis(after, tmp_path)['fingerprint']
    finally:
        service.manager.close()


@pytest.mark.parametrize('bad', ['missing_stroke', 'wrong_domain', 'stale_domain', 'wrong_part'])
def test_later_invalid_batch_is_pure_and_has_no_partial_source_or_artifacts(tmp_path, bad):
    source = bound_scene(tmp_path, multipart=True, textured=True)
    original = copy.deepcopy(source); first = request(source, tmp_path)
    later = copy.deepcopy(first)
    if bad == 'missing_stroke':
        later.update(op='remove', stroke_id='missing'); later.pop('stroke')
    elif bad == 'wrong_domain':
        later['domain_id'] = 'surface-' + '0' * 64
    elif bad == 'stale_domain':
        later['expected_domain_sha256'] = '0' * 64
    else:
        later['part_id'] = 'second'
    before = {str(p.relative_to(tmp_path)): file_sha256(p) for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises(ValueError):
        apply_surface_strokes(source, tmp_path, [first, later])
    assert source == original
    assert {str(p.relative_to(tmp_path)): file_sha256(p) for p in tmp_path.rglob('*') if p.is_file()} == before


def test_add_replace_remove_preserves_order_and_restores_unpainted_consumer(tmp_path):
    source = bound_scene(tmp_path, textured=True)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        state = edit(service, state, 'two-marks', surface_strokes=[request(source, tmp_path),
                     request(source, tmp_path, stroke_id='blue-mark', stroke={
                         'stroke_id': 'blue-mark', 'uv_path_m': [[.2, .15]], 'radius_m': .01,
                         'base_color': [.01, .03, .9]})])
        painted = service.store.snapshot()
        assert [s['stroke_id'] for s in painted['entities'][0]['params']['surface_paint']['parts'][0]['strokes']] == ['red-mark', 'blue-mark']
        state = edit(service, state, 'replace', surface_strokes=[request(painted, tmp_path, op='replace', stroke={
            'stroke_id': 'red-mark', 'uv_path_m': [[.18, .15]], 'radius_m': .025, 'roughness': .2})])
        changed = service.store.snapshot()
        assert [s['stroke_id'] for s in changed['entities'][0]['params']['surface_paint']['parts'][0]['strokes']] == ['red-mark', 'blue-mark']
        state = edit(service, state, 'remove-all', surface_strokes=[request(changed, tmp_path, op='remove'),
                     request(changed, tmp_path, op='remove', stroke_id='blue-mark')])
        restored = service.store.snapshot()
        assert 'surface_paint' not in restored['entities'][0]['params']
        snapshot = prepare_snapshot(restored, tmp_path)
        assert material(snapshot)[0] == 'default'
        assert restored['materials'] == source['materials']
        assert restored['entities'][0]['geometry'] == source['entities'][0]['geometry']
    finally:
        service.manager.close()


@pytest.mark.parametrize('multipart', [False, True])
def test_snapshot_isolates_selected_part_and_preserves_normal_and_source_bytes(tmp_path, multipart):
    source = bound_scene(tmp_path, multipart=multipart, textured=True)
    other = copy.deepcopy(source['entities'][0]); other['id'] = 'other'
    for part in active_geometry_parts(other):
        part.pop('surface_domain', None)
    source['entities'].append(other)
    original = copy.deepcopy(source)
    painted = apply_surface_strokes(source, tmp_path, [request(source, tmp_path)])['source']
    painted_before = copy.deepcopy(painted)
    snapshot = prepare_snapshot(painted, tmp_path)
    key, derived = material(snapshot)
    assert key != 'default'
    assert material(snapshot, 'other')[0] == 'default'
    if multipart:
        assert material(snapshot, part_id='second')[0] == 'default'
    assert snapshot['materials']['default'] == original['materials']['default']
    assert derived['textures']['normal'] == original['materials']['default']['textures']['normal']
    assert source == original and painted == painted_before
    assert painted['entities'][0]['geometry'] == source['entities'][0]['geometry']
    old_pixels = np.asarray(Image.open(tmp_path / 'albedo.png'))
    new_pixels = np.asarray(Image.open(texture_paths(derived, tmp_path)['base_color']))
    assert old_pixels.shape == new_pixels.shape
    changed = np.any(old_pixels != new_pixels, axis=2)
    assert 0 < np.count_nonzero(changed) < changed.size // 4
    assert np.array_equal(new_pixels[0], old_pixels[0])
    assert np.array_equal(new_pixels[-1], old_pixels[-1])
    assert any(report['type'] == 'surface_paint' for report in snapshot['geometry_diagnostics'])


def test_owned_atlas_and_refinement_keep_the_same_paint_and_reject_old_domain_hash(tmp_path):
    source = bound_scene(tmp_path, textured=True)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service); old_request = request(source, tmp_path)
        state = edit(service, state, 'paint', surface_strokes=[old_request])
        painted = service.store.snapshot(); stack = copy.deepcopy(painted['entities'][0]['params']['surface_paint'])
        initial_snapshot = prepare_snapshot(painted, tmp_path)
        _, first_material = material(initial_snapshot)
        first_maps = {key: file_sha256(path) for key, path in texture_paths(first_material, tmp_path).items()}
        geometry = painted['entities'][0]['geometry']
        state = edit(service, state, 'atlas', uv_atlas=[{'entity_id': 'instrument', 'part_id': 'panel',
            'expected_mesh_sha256': geometry['artifact_sha256'], 'padding': .02}])
        atlas_source = service.store.snapshot()
        with pytest.raises(ValueError, match='stale|different'):
            edit(service, state, 'old-domain', surface_strokes=[{**old_request, 'op': 'replace'}])
        assert service.store.snapshot() == atlas_source
        geometry = atlas_source['entities'][0]['geometry']
        state = edit(service, state, 'refine', topology_refinements=[{'entity_id': 'instrument', 'part_id': 'panel',
            'expected_mesh_sha256': geometry['artifact_sha256'], 'face_indices': [0], 'max_surface_error_m': .000001}])
        final = service.store.snapshot()
        assert final['entities'][0]['params']['surface_paint'] == stack
        final_snapshot = prepare_snapshot(final, tmp_path)
        _, final_material = material(final_snapshot)
        assert {key: file_sha256(path) for key, path in texture_paths(final_material, tmp_path).items()} == first_maps
        assert final['materials'] == source['materials']
    finally:
        service.manager.close()


def test_two_bound_parts_of_one_entity_keep_independent_stacks_and_materials(tmp_path):
    source = bound_scene(tmp_path, multipart=True, textured=True)
    source = apply_surface_domains(source, tmp_path, [bind_request(source, part_id='second')])['source']
    second = request(source, tmp_path, part_id='second', stroke_id='blue-mark', stroke={
        'stroke_id': 'blue-mark', 'uv_path_m': [[.2, .15]], 'radius_m': .025, 'base_color': [.01, .02, .9]})
    painted = apply_surface_strokes(source, tmp_path, [request(source, tmp_path), second])['source']
    first_stack, second_stack = painted['entities'][0]['params']['surface_paint']['parts']
    compiled = prepare_snapshot(painted, tmp_path)
    first_id, first = material(compiled)
    second_id, second_material = material(compiled, part_id='second')
    assert first_id != second_id
    assert file_sha256(texture_paths(first, tmp_path)['base_color']) != file_sha256(texture_paths(second_material, tmp_path)['base_color'])
    removed = apply_surface_strokes(painted, tmp_path, [request(painted, tmp_path, op='remove')])['source']
    assert removed['entities'][0]['params']['surface_paint']['parts'] == [second_stack]
    after = prepare_snapshot(removed, tmp_path)
    assert material(after)[0] == 'default'
    assert material(after, part_id='second')[1] == second_material


def test_portable_freeze_recompiles_paint_from_same_retained_source(tmp_path):
    root = tmp_path / 'project'; source = bound_scene(root, textured=True)
    painted = apply_surface_strokes(source, root, [request(source, root)])['source']
    snapshot = prepare_snapshot(painted, root)
    _, original_material = material(snapshot)
    expected = {key: file_sha256(path) for key, path in texture_paths(original_material, root).items()}
    captured = freeze_source(painted, root, tmp_path / 'relocated')
    relocated_root = Path(captured['manifest_path']).parent
    compiled = prepare_snapshot(captured['source'], relocated_root)
    _, actual_material = material(compiled)
    assert {key: file_sha256(path) for key, path in texture_paths(actual_material, relocated_root).items()} == expected
    assert captured['source']['entities'][0]['params']['surface_paint'] == painted['entities'][0]['params']['surface_paint']


def test_public_glb_export_embeds_only_selected_parts_painted_colour(tmp_path):
    from pygltflib import GLTF2
    source = bound_scene(tmp_path, multipart=True, textured=True)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        state = edit(service, state, 'paint', surface_strokes=[request(service.store.snapshot(), tmp_path)])
        before = service.store.snapshot()
        compiled = prepare_snapshot(before, tmp_path)
        _, painted_material = material(compiled)
        expected = np.asarray(Image.open(texture_paths(painted_material, tmp_path)['base_color']).convert('RGB'))
        output = service.call('export.glb', {'path': str(tmp_path / 'exports' / 'painted.glb'), 'candidate_only': True})
        document = GLTF2().load(output['path'])
        binary = document.binary_blob()
        consumed = {}
        for mesh in document.meshes:
            for primitive in mesh.primitives:
                mid = document.materials[primitive.material]
                info = mid.pbrMetallicRoughness.baseColorTexture
                image = document.images[document.textures[info.index].source]
                view = document.bufferViews[image.bufferView]
                offset = view.byteOffset or 0
                decoded = np.asarray(Image.open(io.BytesIO(binary[offset:offset + view.byteLength])).convert('RGB'))
                consumed[primitive.extras['source_part_id']] = decoded
        assert np.array_equal(consumed['panel'], expected)
        assert np.array_equal(consumed['second'], np.asarray(Image.open(tmp_path / 'albedo.png').convert('RGB')))
        assert service.store.snapshot() == before
    finally:
        service.manager.close()


def test_compatible_producer_regeneration_keeps_paint_stack_and_material_output(tmp_path):
    from test_asset_topology_v051 import complete, target, regenerate
    result = complete(tmp_path); source = result['source']; entity = target(source)
    source = apply_surface_domains(source, tmp_path, [{'entity_id': entity['id'], 'part_id': entity['geometry']['id'],
        'expected_mesh_sha256': entity['geometry']['artifact_sha256'], 'uv_units': 'metres', 'metre_scale': [1, 1]}])['source']
    operation = request(source, tmp_path, entity_id='fixture-base', part_id='base')
    source = apply_surface_strokes(source, tmp_path, [operation])['source']
    original_stack = copy.deepcopy(target(source)['params']['surface_paint'])
    original_snapshot = prepare_snapshot(source, tmp_path)
    _, first_material = material(original_snapshot, 'fixture-base', 'base')
    expected = {key: file_sha256(path) for key, path in texture_paths(first_material, tmp_path).items()}
    target(source)['params']['asset_authoring']['shape']['size_m'] = [1, 1, .25]
    result = regenerate(result, source, tmp_path)
    assert target(result['source'])['params']['surface_paint'] == original_stack
    _, rebuilt_material = material(prepare_snapshot(result['source'], tmp_path), 'fixture-base', 'base')
    assert {key: file_sha256(path) for key, path in texture_paths(rebuilt_material, tmp_path).items()} == expected


def test_stroke_contract_is_discoverable_and_pure_before_dispatch(tmp_path):
    from imaginery.authoring_requests import AuthoringRequestRejected, validate_edit_request
    from imaginery.authoring_step import _request
    from imaginery.tool_schemas_v050 import schemas
    source = bound_scene(tmp_path)
    value = {'session_id': 's', 'expected_checkpoint': 'c', 'base_revision': 1, 'action_id': 'a',
             'surface_strokes': [request(source, tmp_path)]}
    validate_edit_request(value); _request(value)
    for operation in ['authoring.edit', 'authoring.step']:
        assert 'surface_strokes' in schemas()[operation][0]
    for changes in [{'op': 'erase'}, {'expected_domain_sha256': 'old'}, {'stroke': {'stroke_id': 'bad'}}, {'part_id': None}]:
        with pytest.raises(AuthoringRequestRejected):
            validate_edit_request({**value, 'surface_strokes': [{**value['surface_strokes'][0], **changes}]})
    with pytest.raises(AuthoringRequestRejected, match='Choose one'):
        validate_edit_request({**value, 'surface_domains': [bind_request(source)]})


def test_field_backed_material_keeps_its_field_outputs_and_unpainted_normal(tmp_path):
    source = bound_scene(tmp_path)
    source['materials']['default'].update(fields={'grain': {'amount': .2, 'scale': .01}},
                                        field_resolution=64, field_domain={'size_m': [.4, .3], 'origin': [0, 0, 0]})
    before = prepare_snapshot(source, tmp_path)
    _, before_material = material(before)
    painted = apply_surface_strokes(source, tmp_path, [request(source, tmp_path)])['source']
    compiled = prepare_snapshot(painted, tmp_path)
    _, after_material = material(compiled)
    assert after_material['textures']['normal'] == before_material['textures']['normal']
    assert texture_paths(after_material, tmp_path)['base_color'] != texture_paths(before_material, tmp_path)['base_color']
    assert painted['materials'] == source['materials']


def test_native_compound_stroke_replays_one_committed_edit_and_observation(tmp_path):
    source = bound_scene(tmp_path)
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        state = session(service)
        args = {'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
                'base_revision': state['base_revision'], 'action_id': 'native-stroke',
                'surface_strokes': [request(service.store.snapshot(), tmp_path)],
                'observation': {'settings': {'width': 24, 'height': 24, 'spp': 2, 'max_depth': 2,
                    'backend': 'mitsuba', 'device': 'cpu', 'denoise': False, 'threads': 2},
                    'camera': {'position': [.2, -.7, .15], 'target': [.2, 0, .15], 'up': [0, 0, 1], 'fov': 42},
                    'timeout_seconds': 90}}
        first = service.call('authoring.step', args)
        replay = service.call('authoring.step', args)
        assert replay['replayed'] and replay['checkpoint_id'] == first['checkpoint_id']
        assert replay['job_id'] == first['job_id']
        assert first['base_revision'] == state['base_revision'] + 1
        assert Path(first['image_path']).is_file()
        assert len(list((tmp_path / 'renders').glob('render_*/job.json'))) == 1
    finally:
        service.manager.close()

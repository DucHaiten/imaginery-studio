"""Imported deformation preservation cannot silently discard metric domains."""
import copy

import numpy as np
import pytest

from imaginery.assets import (_GLB, _accessor, _read_gltf, AssetError, export_glb,
                              import_model, register_imported_clip_binding)
from imaginery.authoring_geometry import _read
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project
from imaginery.surface_domain import bind_surface_domain, material_consumer_mesh


VARIANTS = ('own_morph', 'sibling_morph', 'inactive_sibling_animation')


def imported_scene(root, variant):
    """Create and decode real source GLB, including a rigid target sibling."""
    root.mkdir(parents=True, exist_ok=True)
    builder = _GLB()
    builder.doc['materials'] = [{'name': 'neutral', 'pbrMetallicRoughness': {
        'baseColorFactor': [.6, .6, .6, 1], 'metallicFactor': 0, 'roughnessFactor': .5}}]
    for index in range(1 if variant == 'own_morph' else 2):
        vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        vertices[:, 0] += index * 2
        attributes = {'POSITION': builder.accessor(vertices, 'VEC3', target=34962, bounds=True),
            'NORMAL': builder.accessor([[0, 0, 1]] * 3, 'VEC3', target=34962),
            'TEXCOORD_0': builder.accessor([[0, 0], [1, 0], [0, 1]], 'VEC2', target=34962)}
        primitive = {'attributes': attributes, 'indices': builder.accessor([0, 1, 2], 'SCALAR', 5125,
                                                                          target=34963),
                     'material': 0, 'mode': 4}
        mesh = {'name': 'target' if index == 0 else 'sibling', 'primitives': [primitive]}
        if variant == 'own_morph' or variant == 'sibling_morph' and index == 1:
            primitive['targets'] = [{'POSITION': builder.accessor(
                [[0, 0, 0], [0, 0, 0], [0, 0, .1]], 'VEC3', target=34962)}]
            mesh['weights'] = [0]
        builder.doc['meshes'].append(mesh)
        builder.doc['nodes'].append({'mesh': index})
        builder.doc['scenes'][0]['nodes'].append(index)
    if variant == 'inactive_sibling_animation':
        times = builder.accessor([0, 1], 'SCALAR')
        translations = builder.accessor([[0, 0, 0], [.2, 0, 0]], 'VEC3')
        builder.doc['animations'] = [{'name': 'sibling_motion',
            'samplers': [{'input': times, 'output': translations, 'interpolation': 'LINEAR'}],
            'channels': [{'sampler': 0, 'target': {'node': 1, 'path': 'translation'}}]}]
    builder.save(root / 'input.glb')
    project = root / 'project'; project.mkdir()
    imported = import_model(root / 'input.glb', project)
    source = empty_project('Imported surface ownership')
    source['entities'] = copy.deepcopy(imported['entities'])
    source['materials'].update(imported['materials']); source['assets'].extend(imported['assets'])
    binding = register_imported_clip_binding(source, imported['metadata'],
                                             [row['id'] for row in source['entities']])
    if binding:
        binding['enabled'] = False
    assert not any(clip.get('enabled', True) for clip in source['timeline'].get('clips', []))
    if variant != 'own_morph':
        assert source['entities'][0]['params']['import']['skin'] is None
        assert source['entities'][0]['params']['import']['morph_targets'] == 0
    return project, source


def inject_domain(source, root):
    bound = copy.deepcopy(source); target = bound['entities'][0]; part = target['geometry']
    # The pure field module deliberately has no authoring-ownership policy.
    # This constructs retained source that the compile boundary must recheck.
    part['surface_domain'] = bind_surface_domain(root, part, entity_id=target['id'],
        part_id=part.get('id'), uv_units='scaled', metre_scale=[2, 3])
    return bound


def compiled_candidate(bound, root):
    compiled = copy.deepcopy(bound); target = compiled['entities'][0]; part = target['geometry']
    consumer = material_consumer_mesh(root, part['surface_domain'], part,
                                      entity_id=target['id'], part_id=part.get('id'))
    part.update(path=consumer['path'], sha256=consumer['sha256'], artifact_sha256=consumer['sha256'])
    assert np.array_equal(_read(part, root)['uv'], [[0, 0], [2, 0], [0, 3]])
    return compiled


@pytest.mark.parametrize('variant', VARIANTS)
def test_ordinary_binding_rejects_deformation_preserved_anywhere_in_import(tmp_path, variant):
    root, source = imported_scene(tmp_path, variant)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        target = service.store.snapshot()['entities'][0]
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': [target['id']],
            'base_revision': service.store.source['revision'], 'action_id': 'surface-owner'})
        before = service.store.snapshot(); original = _read(target['geometry'], root)
        with pytest.raises(ValueError, match='rigid|deform|morph|skin|animation|import'):
            service.call('authoring.edit', {'session_id': state['session_id'],
                'base_revision': state['base_revision'], 'expected_checkpoint': state['checkpoint_id'],
                'action_id': 'bind-imported-domain', 'surface_domains': [{
                    'entity_id': target['id'], 'expected_mesh_sha256': original['sha256'],
                    'uv_units': 'scaled', 'metre_scale': [2, 3]}]})
        assert service.store.snapshot() == before
        assert not (root / 'geometry' / 'surface_domains').exists()
    finally:
        service.manager.close()


@pytest.mark.parametrize('variant', VARIANTS)
def test_snapshot_rechecks_injected_domain_against_import_deformation_owner(tmp_path, variant):
    root, source = imported_scene(tmp_path, variant)
    bound = inject_domain(source, root); before = copy.deepcopy(bound)
    with pytest.raises(ValueError, match='rigid|deform|morph|skin|animation|import'):
        prepare_snapshot(bound, root)
    assert bound == before
    assert not list((root / 'geometry' / 'surface_domains').glob('material-*.ply'))


@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize('mode', ['source', 'animated'])
def test_export_preservation_cannot_bypass_compiled_metric_uv(tmp_path, variant, mode):
    root, source = imported_scene(tmp_path, variant)
    bound = inject_domain(source, root); compiled = compiled_candidate(bound, root)
    output = tmp_path / 'must-not-publish.glb'
    with pytest.raises(AssetError, match='domain|surface|deform|rigid'):
        export_glb(compiled, root, output, export_mode=mode, source_snapshot=bound)
    assert not output.exists()


@pytest.mark.parametrize('variant', VARIANTS)
def test_explicit_static_flatten_exports_actual_compiled_metric_coordinates(tmp_path, variant):
    root, source = imported_scene(tmp_path, variant)
    bound = inject_domain(source, root); compiled = compiled_candidate(bound, root)
    output = tmp_path / 'explicit-static.glb'
    export_glb(compiled, root, output, export_mode='static_snapshot', source_snapshot=bound)
    document, buffers, _ = _read_gltf(output)
    primitive = document['meshes'][0]['primitives'][0]
    uv = _accessor(document, buffers, primitive['attributes']['TEXCOORD_0'])
    assert np.array_equal(uv, _read(compiled['entities'][0]['geometry'], root)['uv'])
    assert not document.get('skins') and not document.get('animations') and not primitive.get('targets')

"""Current source ownership gates material coordinates and preserved imports."""
import copy

import numpy as np
import pytest

from imaginery.assets import AssetError, _read_gltf, export_glb, import_model
from imaginery.authoring_geometry import _read
from imaginery.material_coordinates import (apply_material_coordinates,
    compile_material_coordinates, part_coordinates)
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256
from imaginery.snapshot import prepare_snapshot
from test_actor_surface_v051 import rigged
from test_assets import fixture as imported_fixture
from test_assets_upgrade import rewrite_glb
from test_surface_domain_integration_v051 import scene


def _bind(source, root, entity_id=None, part_id=None):
    entity = source['entities'][0] if entity_id is None else next(
        item for item in source['entities'] if item['id'] == entity_id)
    parts = active_geometry_parts(entity)
    part = parts[0] if part_id is None else next(item for item in parts if item.get('id') == part_id)
    mesh = _read(part, root)
    uv = np.asarray(mesh['uv'], dtype=float)
    normalized = (uv - uv.min(0)) / np.ptp(uv, axis=0)
    coordinates = .1 + .8 * normalized[:, ::-1]
    path = root / 'coordinate-request.npz'
    np.savez_compressed(path, uv_corners=np.asarray(coordinates[mesh['faces']], dtype='<f4'))
    operation = {'entity_id': entity['id'], 'expected_mesh_sha256': mesh['sha256'],
                 'coordinate_file': {'path': path.name, 'sha256': file_sha256(path)}}
    if part.get('id') is not None:
        operation['part_id'] = part['id']
    return operation


def _imported(root, *, sibling=False):
    path = root / 'rig-without-clips.glb'
    imported_fixture(path, animated=True)

    def edit(document):
        document.pop('animations')
        if sibling:
            primitive = copy.deepcopy(document['meshes'][0]['primitives'][0])
            primitive.pop('targets')
            for name in ('JOINTS_0', 'WEIGHTS_0'):
                primitive['attributes'].pop(name)
            document['meshes'].append({'primitives': [primitive]})
            document['nodes'].append({'mesh': 1, 'name': 'Rigid sibling'})
            document['scenes'][0]['nodes'].append(len(document['nodes']) - 1)

    rewrite_glb(path, edit)
    project = root / 'project'
    source = import_model(path, project, asset_id='rig')
    return project, source


@pytest.mark.parametrize('sibling', [False, True])
def test_binding_rejects_deformed_import_or_rigid_sibling_without_enabled_clip(tmp_path, sibling):
    root, source = _imported(tmp_path, sibling=sibling)
    selected = next(entity for entity in source['entities']
                    if (entity['params']['import'].get('skin') is None) == sibling)
    request = _bind(source, root, selected['id'])
    before = copy.deepcopy(source)
    with pytest.raises(ValueError, match='Imported deformation|source.*owner|imported'):
        apply_material_coordinates(source, root, [request])
    assert source == before
    assert not (root / 'geometry' / 'material_coordinates').exists()


@pytest.mark.parametrize('location', ['source', 'compiled'])
@pytest.mark.parametrize('mode', ['source', 'animated'])
def test_preserved_import_never_silently_restores_uv_over_coordinate_binding(tmp_path, location, mode):
    root, original = _imported(tmp_path)
    # The unchanged rig-only import remains a supported preservation route.
    plain = tmp_path / 'plain.glb'
    report = export_glb(original, root, plain, export_mode=mode, source_snapshot=original)
    document, _, _ = _read_gltf(plain)
    assert report['skins'] == 1 and not document.get('animations')
    assert document['meshes'][0]['primitives'][0]['targets']
    source, compiled = copy.deepcopy(original), copy.deepcopy(original)
    target = source if location == 'source' else compiled
    # A source-only declaration can also arrive after compiled input capture;
    # the preservation branch must reject it before selecting original GLB UV.
    target['entities'][0]['geometry']['material_coordinates'] = {
        'path': 'declared-coordinate-owner.json', 'sha256': 'a' * 64, 'immutable': True}
    output = tmp_path / 'must-not-exist.glb'
    with pytest.raises(AssetError, match='material coordinates'):
        export_glb(compiled, root, output, export_mode=mode, source_snapshot=source)
    assert not output.exists()


@pytest.mark.parametrize('inline', [False, True])
def test_coordinate_only_rigid_source_preserves_stable_part_and_original_corners(tmp_path, inline):
    source = scene(tmp_path, inline=inline)
    request = _bind(source, tmp_path)
    source = apply_material_coordinates(source, tmp_path, [request])['source']
    before = copy.deepcopy(source)
    original = _read(source['entities'][0]['geometry'], tmp_path)
    snapshot = prepare_snapshot(source, tmp_path)
    part = snapshot['entities'][0]['geometry']; actual = _read(part, tmp_path)
    data = part_coordinates(source, tmp_path, 'instrument', 'panel')
    assert part['id'] == 'panel'
    assert np.array_equal(actual['uv'], data['uv_corners'].reshape(-1, 2))
    for name in ('vertices', 'normals'):
        assert np.array_equal(actual[name], original[name][original['faces'].ravel()])
    assert source == before


@pytest.mark.parametrize('change', ['inline_positions', 'generator', 'import_skin'])
def test_read_revalidates_current_source_owner_after_binding(tmp_path, change):
    source = scene(tmp_path, inline=change == 'inline_positions')
    source = apply_material_coordinates(source, tmp_path, [_bind(source, tmp_path)])['source']
    params = source['entities'][0]['params']
    if change == 'inline_positions':
        params['source_mesh']['vertices'][0][0] += .05
    elif change == 'generator':
        params['geometry_operations'] = [{'op': 'repair'}]
    else:
        params['import'] = {'skin': 0}
    with pytest.raises(ValueError, match='source_mesh|generator|Imported deformation'):
        part_coordinates(source, tmp_path, 'instrument', 'panel')


def test_read_does_not_accept_native_actor_after_rest_surface_binding_removed(tmp_path):
    service, _ = rigged(tmp_path, multipart=True)
    try:
        source = service.store.snapshot()
        request = _bind(source, tmp_path, 'ribbon', 'fabric')
        source = apply_material_coordinates(source, tmp_path, [request])['source']
        source['actors']['ribbon-actor'].pop('surface_binding')
        with pytest.raises(ValueError, match='binding'):
            part_coordinates(source, tmp_path, 'ribbon', 'fabric')
    finally:
        service.manager.close()


@pytest.mark.parametrize('change', ['positions', 'face_order', 'normals'])
def test_rigid_compiler_requires_original_corner_correspondence_not_only_count(tmp_path, change):
    source = scene(tmp_path)
    source = apply_material_coordinates(source, tmp_path, [_bind(source, tmp_path)])['source']
    compiled = copy.deepcopy(source); part = compiled['entities'][0]['geometry']
    mesh = _read(part, tmp_path)
    if change == 'positions':
        mesh['vertices'][0, 0] += .05
    elif change == 'face_order':
        mesh['faces'] = mesh['faces'][::-1].copy()
    else:
        mesh['normals'][0] = [1, 0, 0]
    path = tmp_path / 'different-compiled.ply'
    write_ply(path, mesh['vertices'], mesh['faces'], mesh['normals'], mesh['uv'])
    part.update(path=path.name, artifact_sha256=file_sha256(path))
    with pytest.raises(ValueError, match='corner|correspondence|geometr|rigid|source'):
        compile_material_coordinates(compiled, source, tmp_path)

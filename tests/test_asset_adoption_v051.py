"""Fresh structured-asset ownership after a real portable scene roundtrip.

Native observations exercise the ordinary review/advance boundary. These small
frames verify the continuation path, not a product's final visual acceptance.
"""
import copy
import shutil
import zipfile

import numpy as np
from PIL import Image
import pytest

from imaginery import asset_authoring, procedural_progress
from imaginery.authoring_geometry import _read, apply_mesh_edits
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.authoring_uv import apply_uv_edits
from imaginery.portability import verify_bundle
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project
from imaginery.surface_domain import read_surface_domain
from test_procedural_production_v051 import _request, _review_intermediate


def spec():
    return {'recipe': 'asset', 'prefix': 'owned', 'stages': ['blockout', 'detail'],
        'materials': {'paint': {'base_color': [.15, .25, .4]}},
        'parts': [
            {'id': 'base', 'stage': 'blockout', 'shape': {'kind': 'box', 'size_m': [.4, .3, .2]},
             'material': 'paint', 'position_m': [0, 0, .1]},
            {'id': 'post', 'stage': 'detail', 'shape': {'kind': 'box', 'size_m': [.04, .04, .12]},
             'attach': {'part': 'base', 'anchor': [0, 0, 1], 'self_anchor': [0, 0, -1]}},
            {'id': 'other', 'stage': 'detail', 'shape': {'kind': 'cylinder', 'radius_m': .04,
                'length_m': .05, 'segments': 8}, 'position_m': [-.3, 0, .1]}],
        'lights': [{'id': 'key', 'type': 'point', 'position_m': [0, -2, 3], 'intensity': 10}]}


def entity(source, eid='owned-base'):
    return next(row for row in source['entities'] if row['id'] == eid)


def complete(root, args=None):
    result = procedural_progress.begin(args or spec(), empty_project(), root)
    while not result['result']['complete']:
        state = result['result']
        result = procedural_progress.advance(state['progress_id'], result['source'], root,
                                             expected_checkpoint=state['checkpoint_id'])
    return result['source']


def files(root):
    return {path.relative_to(root).as_posix(): file_sha256(path)
            for path in root.rglob('*') if path.is_file()}


def paint_maps(source, root):
    snapshot = prepare_snapshot(source, root)
    material = snapshot['materials'][entity(snapshot)['material']]
    return {channel: file_sha256(root / material['textures'][channel]['path'])
            for channel in ('base_color', 'roughness')}


def retained_edits(root):
    source = complete(root)
    # A retained baseline can live at an archive-provided path with the same
    # bytes as the generator's normal cache. Reopening must keep that reference.
    for row in source['entities']:
        baseline = row['params']['asset_authoring']['baseline_geometry']
        destination = root / 'assets' / 'retained-baselines' / (row['id'] + '.ply')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / baseline['path'], destination)
        baseline['path'] = destination.relative_to(root).as_posix()
    base = entity(source);part = base['geometry']
    source = apply_surface_domains(source, root, [{'entity_id': base['id'], 'part_id': part['id'],
        'expected_mesh_sha256': part['artifact_sha256'], 'uv_units': 'scaled', 'metre_scale': [.4, .3]}])['source']
    part = entity(source)['geometry'];arrays = _read(part, root)
    source = apply_mesh_edits(source, root, [{'entity_id': 'owned-base', 'part_id': 'base',
        'expected_mesh_sha256': part['artifact_sha256'],
        'vertex_indices': np.flatnonzero(arrays['vertices'][:, 0] > 0).tolist(),
        'displacement_m': [.015, 0, 0]}])['source']
    part = entity(source)['geometry'];arrays = _read(part, root)
    source = apply_uv_edits(source, root, [{'entity_id': 'owned-base', 'part_id': 'base',
        'expected_mesh_sha256': part['artifact_sha256'], 'vertex_indices': list(range(len(arrays['uv']))),
        'uv': (arrays['uv'] + [.02, -.01]).tolist()}])['source']
    texture_dir = root / 'textures';texture_dir.mkdir(exist_ok=True)
    Image.new('RGB', (48, 32), (130, 170, 210)).save(texture_dir / 'retained-color.png')
    Image.new('L', (48, 32), 115).save(texture_dir / 'retained-roughness.png')
    source['materials']['owned-material-paint'].update(base_color=[.9, .8, .7], roughness=.75,
        textures={channel: {'path': 'textures/' + name, 'uv_scale': [2.5, 10 / 3], 'wrap': 'clamp'}
                  for channel, name in [('base_color', 'retained-color.png'), ('roughness', 'retained-roughness.png')]})
    part = entity(source)['geometry'];reference = part['surface_domain']
    domain = read_surface_domain(root, reference, entity_id='owned-base', part_id='base')
    source = apply_surface_strokes(source, root, [{'entity_id': 'owned-base', 'part_id': 'base',
        'domain_id': domain['domain_id'], 'expected_domain_sha256': reference['sha256'], 'op': 'add',
        'stroke': {'stroke_id': 'retained-mark', 'uv_path_m': [[.12, .12], [.22, .16]],
                   'radius_m': .018, 'base_color': [.9, .01, .02], 'roughness': .85}}])['source']
    entity(source)['params']['user_note'] = 'Retained source edit'
    entity(source)['name'] = 'Hand-edited base'
    entity(source)['tags'] = ['retained-edit']
    entity(source)['position'][1] += .025
    source['lights'][0]['intensity'] = 7
    source['entities'].append({'id': 'unrelated', 'kind': 'box', 'name': 'Unrelated', 'visible': True,
        'position': [.7, 0, .1], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
        'material': 'default', 'params': {'size': [.1, .1, .1]}, 'geometry': {}, 'tags': []})
    source['camera'].update(position=[1, -2, 1.3], target=[0, 0, .15], focus_distance=2)
    return source


@pytest.mark.parametrize('option', [None, 1, 'true', [], {}])
def test_adoption_flag_requires_boolean_before_any_files(tmp_path, option):
    with pytest.raises(ValueError, match='explicit boolean'):
        procedural_progress.begin({**spec(), 'adopt_existing': option}, empty_project(), tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('explicit_false', [False, True])
def test_normal_creation_keeps_collision_rejection(tmp_path, explicit_false):
    source = complete(tmp_path);before = copy.deepcopy(source);before_files = files(tmp_path)
    args = spec()
    if explicit_false:
        args['adopt_existing'] = False
    with pytest.raises(ValueError, match='collide'):
        procedural_progress.begin(args, source, tmp_path)
    assert source == before and files(tmp_path) == before_files


@pytest.mark.parametrize('damage', [
    'missing_part', 'unrelated_entity', 'schema', 'version', 'part_id', 'mesh_owner', 'baseline_owner',
    'missing_baseline', 'baseline_hash', 'mesh_format', 'attachment_owner', 'missing_material',
    'material_identity', 'part_material', 'missing_light', 'light_kind', 'actor', 'import',
    'import_record', 'inline_mesh', 'active_generator',
])
def test_adoption_rejects_incomplete_or_competing_owners_without_writes(tmp_path, damage):
    source = complete(tmp_path);base = entity(source);owner = base['params']['asset_authoring']
    if damage == 'missing_part':
        source['entities'].remove(base)
    elif damage == 'unrelated_entity':
        base['params'].pop('asset_authoring')
    elif damage == 'schema':
        owner['schema'] = 'unrelated.recipe'
    elif damage == 'version':
        owner['version'] = True
    elif damage == 'part_id':
        owner['part_id'] = 'other'
    elif damage == 'mesh_owner':
        base['geometry']['source_entity_id'] = 'unrelated'
    elif damage == 'baseline_owner':
        owner['baseline_geometry']['id'] = 'other'
    elif damage == 'missing_baseline':
        owner.pop('baseline_geometry')
    elif damage == 'baseline_hash':
        owner['baseline_geometry'].pop('artifact_sha256')
    elif damage == 'mesh_format':
        base['geometry']['format'] = 'obj'
    elif damage == 'attachment_owner':
        entity(source, 'owned-post')['params']['asset_authoring']['generated_transform']['parent'] = None
    elif damage == 'missing_material':
        source['materials'].pop('owned-material-paint');base['material'] = 'default'
    elif damage == 'material_identity':
        source['materials']['owned-material-paint']['id'] = 'other'
    elif damage == 'part_material':
        base['material'] = 'missing'
    elif damage == 'missing_light':
        source['lights'].clear()
    elif damage == 'light_kind':
        source['lights'][0]['type'] = 'area'
    elif damage == 'actor':
        source['actors'] = {'actor': {'entity_id': base['id']}}
    elif damage == 'import':
        base['params']['import'] = {'asset_id': 'foreign'}
    elif damage == 'import_record':
        base['geometry']['import_record'] = 'assets/foreign.json'
    elif damage == 'inline_mesh':
        base['params']['source_mesh'] = {'vertices': []}
    elif damage == 'active_generator':
        base['params']['source_rounded_box'] = {'radius': .1}
    before = copy.deepcopy(source);before_files = files(tmp_path)
    with pytest.raises(ValueError):
        procedural_progress.begin({**spec(), 'adopt_existing': True}, source, tmp_path)
    assert source == before and files(tmp_path) == before_files


@pytest.mark.parametrize('damage', ['missing', 'changed'])
def test_chunk_checks_all_retained_bytes_before_generating_any_part(tmp_path, damage):
    args = spec()
    for part in args['parts']:
        part['stage'] = 'blockout';part.pop('attach', None)
    source = complete(tmp_path, args)
    entity(source)['params']['asset_authoring']['shape']['size_m'][0] = .5
    plan = asset_authoring.build_plan({**args, 'adopt_existing': True}, source)
    target = tmp_path / entity(source, 'owned-other')['geometry']['path']
    if damage == 'missing':
        target.unlink()
    else:
        target.write_bytes(target.read_bytes() + b'changed')
    before = copy.deepcopy(source);before_files = files(tmp_path)
    with pytest.raises(ValueError, match='retained PLY|declared identity'):
        asset_authoring.execute_chunk(plan['chunks'][0], source, tmp_path)
    assert source == before and files(tmp_path) == before_files


def test_portable_asset_adopts_fresh_session_then_regenerates_retained_edits(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    original = tmp_path / 'original';source = retained_edits(original)
    source_maps = paint_maps(source, original)
    service = StudioService(ProjectStore.create(original, source=source))
    try:
        bundled = service.call('project.bundle', {'path': str(tmp_path / 'asset.imaginery.zip'), 'candidate_only': True})
    finally:
        service.manager.close()
    verify_bundle(bundled['path'])
    portable = tmp_path / 'portable'
    with zipfile.ZipFile(bundled['path']) as archive:
        assert not any(name.startswith(('history/authoring/', 'history/procedural/')) for name in archive.namelist())
        archive.extractall(portable)
    service = StudioService(ProjectStore.open(portable))
    try:
        before = service.store.snapshot()
        assert paint_maps(before, portable) == source_maps
        old_refs = {row['id']: copy.deepcopy(row['params']['asset_authoring']['baseline_geometry'])
                    for row in before['entities'] if 'asset_authoring' in row.get('params', {})}
        assert all(ref['path'].startswith('assets/retained-baselines/') for ref in old_refs.values())
        with pytest.raises(ValueError, match='collide'):
            service.call('authoring.produce', {'producer': 'procedural', 'producer_args': spec()})
        produced = service.call('authoring.produce', {'producer': 'procedural',
            'producer_args': {**spec(), 'adopt_existing': True},
            'authoring': {'request_id': 'portable-fresh-owner'}})
        state = produced['authoring']
        assert state['status'] == 'needs_observation' and not state['can_advance']
        assert not state['producer_complete']
        assert service.store.snapshot()['entities'] == before['entities']
        for index in range(2):
            state = _review_intermediate(service, state, 'adopt-' + str(index))
            state = service.call('authoring.advance', _request(state, 'adopt-advance-' + str(index)))
            assert state['status'] != 'stage_failed', state.get('stage_error')
        assert state['producer_complete']
        adopted = service.store.snapshot()
        for eid in ('owned-base', 'owned-other', 'unrelated'):
            assert entity(adopted, eid) == entity(before, eid)
        # The edited parent grew on one side before bundling. Its attached
        # post follows the retained bounds through the ordinary staged merge.
        post = entity(adopted, 'owned-post');old_post = entity(before, 'owned-post')
        assert post['geometry'] == old_post['geometry']
        assert post['position'][0] == pytest.approx(old_post['position'][0] + .0075)
        assert adopted['materials'] == before['materials'] and adopted['lights'] == before['lights']
        assert {row['id']: row['params']['asset_authoring']['baseline_geometry'] for row in adopted['entities']
                if 'asset_authoring' in row.get('params', {})} == old_refs
        old_base = entity(adopted);old_arrays = _read(old_base['geometry'], portable)
        old_baseline = _read(old_refs['owned-base'], portable)
        shape = copy.deepcopy(old_base['params']['asset_authoring']['shape']);shape['size_m'][0] = .5
        state = service.call('authoring.edit', _request(state, 'compatible-shape', patches=[{
            'target': 'entity:owned-base', 'patch': {'params': {'asset_authoring': {'shape': shape}}}}]))
        assert not state['producer_complete']
        for index in range(2):
            state = _review_intermediate(service, state, 'regenerate-' + str(index))
            state = service.call('authoring.advance', _request(state, 'regenerate-advance-' + str(index)))
            assert state['status'] != 'stage_failed', state.get('stage_error')
        assert state['producer_complete']
        after = service.store.snapshot();base = entity(after);arrays = _read(base['geometry'], portable)
        baseline = _read(base['params']['asset_authoring']['baseline_geometry'], portable)
        assert baseline['sha256'] != old_baseline['sha256']
        assert np.allclose(arrays['vertices'] - baseline['vertices'],
                           old_arrays['vertices'] - old_baseline['vertices'], atol=.0000001)
        assert np.array_equal(arrays['uv'], old_arrays['uv'])
        assert np.array_equal(arrays['faces'], old_arrays['faces'])
        assert base['geometry']['surface_domain'] == old_base['geometry']['surface_domain']
        for key in ('surface_paint', 'user_note'):
            assert base['params'][key] == old_base['params'][key]
        for key in ('position', 'rotation', 'scale', 'material', 'name', 'tags'):
            assert base[key] == old_base[key]
        for eid in ('owned-other', 'unrelated'):
            assert entity(after, eid) == entity(adopted, eid)
        assert entity(after, 'owned-post')['geometry'] == entity(adopted, 'owned-post')['geometry']
        assert entity(after, 'owned-post')['params']['asset_authoring']['baseline_geometry'] == old_refs['owned-post']
        assert np.allclose(entity(after, 'owned-post')['position'], entity(adopted, 'owned-post')['position'], atol=.0000001)
        assert after['materials'] == adopted['materials'] and after['lights'] == adopted['lights']
        assert paint_maps(after, portable) == source_maps
        assert state['status'] == 'needs_observation'
    finally:
        service.manager.close()

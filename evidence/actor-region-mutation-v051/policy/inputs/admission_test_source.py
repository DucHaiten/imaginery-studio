"""Unsupported edits cannot commit an extended actor its consumers reject."""
import copy
import hashlib
from pathlib import Path
import shutil

import numpy as np
import pytest

from imaginery.actor_normal_correction import read as read_normals
from imaginery.actor_region_extension import validate_extension
from imaginery.actors import forward_kinematics
from imaginery.assets import export_glb
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, RevisionConflict
from test_actor_region_extension_v051 import full_source
from test_face_normal_v051 import composed_scene


@pytest.fixture(scope='module')
def extended_seed(tmp_path_factory):
    root = tmp_path_factory.mktemp('extended-region-seed')
    service, source, _, _ = composed_scene(root, policy='target_linear')
    try:
        source['timeline']['evaluate'] = False
        service.store.execute('source.replace', {'source': source}, service.store.source['revision'])
        source = service.store.snapshot()
        reference = full_source(root, source['actors']['ribbon-actor'])
        service.call('actor.extend_region', {'actor_id': 'ribbon-actor', 'source_part_id': 'fabric',
            'part_id': 'continuation', 'profile': 'explicit', 'definition': {'source': reference},
            'bottom_z_m': -.61, 'base_joint_id': 'joint_0', 'rebind_existing_performance': True,
            'expected_revision': source['revision']})
        prepare_snapshot(service.store.snapshot(), root, time=.437)
    finally:
        service.manager.close()
    return root


@pytest.fixture
def extended(extended_seed, tmp_path):
    root = tmp_path / 'project'
    shutil.copytree(extended_seed, root)
    service = StudioService(ProjectStore.open(root))
    try:
        yield service, root
    finally:
        service.manager.close()


def files(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


def check_rejection(service, root, operation, args, *, message='Region extension|region-extension rebind'):
    before = service.store.snapshot()
    history, redo = copy.deepcopy(service.store.history), copy.deepcopy(service.store.redo_stack)
    retained = files(root)
    with pytest.raises(ValueError, match=message):
        service.call(operation, args)
    assert service.store.snapshot() == before
    assert service.store.history == history and service.store.redo_stack == redo
    assert files(root) == retained
    # Check the real consumer after the failed operation, not only the JSON.
    snapshot = prepare_snapshot(service.store.snapshot(), root, time=.437)
    assert len(snapshot['entities'][0]['geometry']['parts']) == 3
    read_normals(service.store.snapshot()['actors']['ribbon-actor'], root)


@pytest.mark.parametrize('kind', ['root_translation', 'joint_pose', 'motion_pose', 'ik',
                                 'deformation_backend', 'deformation_normals', 'retarget'])
def test_actual_public_actor_mutations_reject_without_source_or_asset_change(extended, kind):
    service, root = extended
    actor = service.store.snapshot()['actors']['ribbon-actor']
    operation = 'actor.pose'
    args = {'actor_id': 'ribbon-actor'}
    if kind == 'root_translation':
        args['root_translation'] = [.1, 0, 0]
    elif kind == 'joint_pose':
        args['pose'] = {'joint_0': {'euler_deg': [4, 0, 0]}}
    elif kind == 'motion_pose':
        args.update(motion_id='bend', time=1.)
    elif kind == 'ik':
        operation = 'actor.ik'
        fk = forward_kinematics(actor['rig'], root_translation=[.1, 0, 0])
        joint = actor['rig']['joints'][-1]['id']
        position = np.asarray(fk['world_matrices'][joint])[:3, 3].tolist()
        args.update(targets=[{'joint_id': joint, 'position': position}],
                    root_translation=[.1, 0, 0], accept_best=True)
    elif kind.startswith('deformation'):
        operation = 'actor.deformation'
        args.update(backend='d3d12' if kind == 'deformation_backend' else 'cpu',
                    normal_policy='geometry' if kind == 'deformation_normals' else 'skin')
    else:
        operation = 'actor.retarget'
        args.update(source_actor_id='ribbon-actor', motion_id='new-motion',
                    frames=copy.deepcopy(actor['motions']['bend']['frames']))
    check_rejection(service, root, operation, args)


@pytest.mark.parametrize('damage', ['pose', 'root_translation', 'motion', 'deformation',
                                  'facial_clock', 'facial_body_motion', 'extension_removed',
                                  'extension_replaced', 'owner_removed', 'entity_removed'])
def test_source_replace_cannot_bypass_region_control_ownership(extended, damage):
    service, root = extended
    proposal = service.store.snapshot()
    actor = proposal['actors']['ribbon-actor']
    if damage == 'pose':
        actor['pose'] = {'joint_0': {'euler_deg': [2, 0, 0]}}
    elif damage == 'root_translation':
        actor['root_translation'] = [0, .03, 0]
    elif damage == 'motion':
        actor['motions']['bend']['frames'][1]['root_translation'] = [.02, 0, 0]
    elif damage == 'deformation':
        actor['deformation'] = {'backend': 'cpu', 'normal_policy': 'geometry'}
    elif damage == 'facial_clock':
        actor['facial_composition']['start_seconds'] += .1
    elif damage == 'facial_body_motion':
        actor['facial_composition']['body_motion_id'] = None
    elif damage == 'extension_removed':
        actor.pop('region_extension')
    elif damage == 'extension_replaced':
        actor['region_extension']['id'] = '0' * 64
    elif damage == 'owner_removed':
        proposal['actors'].pop('ribbon-actor')
    else:
        proposal['entities'] = [entity for entity in proposal['entities'] if entity['id'] != actor['entity_id']]
    check_rejection(service, root, 'source.replace', {'source': proposal})


@pytest.mark.parametrize('operation,args', [
    ('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'replacement'}),
    ('actor.rig', {'actor_id': 'ribbon-actor'}),
    ('actor.skin', {'actor_id': 'ribbon-actor'}),
    ('actor.gait', {'actor_id': 'ribbon-actor', 'path': [[0, 0, 0], [1, 0, 0]]}),
    ('actor.gait_from_world', {'actor_id': 'ribbon-actor'}),
    ('actor.motion_from_video', {'actor_id': 'ribbon-actor', 'video': 'absent.mp4'}),
    ('face.bind_oral_region', {'actor_id': 'ribbon-actor'}),
    ('face.bind_ocular_region', {'actor_id': 'ribbon-actor'}),
    ('face.animate_ocular', {'actor_id': 'ribbon-actor'}),
    ('face.from_audio', {'entity_id': 'ribbon', 'audio': 'absent.wav'}),
    ('face.from_video', {'entity_id': 'ribbon', 'video': 'absent.mp4'}),
    ('media.speech_to_face', {'speech': {'text': 'Retained controls'}, 'face': {'entity_id': 'ribbon'}}),
])
def test_unsupported_asset_producers_stop_before_input_processing_or_file_writes(extended, operation, args):
    service, root = extended
    # Deliberately absent media is never decoded: rejection is at the retained
    # owner boundary before either generated assets or a partial source exists.
    check_rejection(service, root, operation, args, message='region-extension rebind')


def test_inferred_face_target_and_nested_speech_use_the_existing_target_resolver(extended):
    service, root = extended
    source = service.store.snapshot()
    source['reference_pipeline'] = {'targets': ['ribbon']}
    service.call('source.replace', {'source': source})
    for name, args in [('face.from_audio', {'audio': 'absent.wav'}),
                       ('media.speech_to_face', {'speech': {'text': 'Held'}, 'face': {}})]:
        check_rejection(service, root, name, args, message='region-extension rebind')


def test_existing_facial_performance_cannot_change_the_extended_clock(extended):
    service, root = extended
    actor = service.store.snapshot()['actors']['ribbon-actor']
    check_rejection(service, root, 'face.compose_body', {'actor_id': 'ribbon-actor',
        'performance_id': actor['facial_composition']['performance_id'],
        'normal_policy': 'target_linear', 'body_motion_id': 'bend', 'start_seconds': .25})


def test_stale_revision_still_rejects_before_region_producer_admission(extended):
    service, root = extended
    before, retained = service.store.snapshot(), files(root)
    with pytest.raises(RevisionConflict):
        service.call('actor.skin', {'actor_id': 'ribbon-actor', 'expected_revision': before['revision'] - 1})
    assert service.store.snapshot() == before and files(root) == retained


def test_unchanged_pose_and_default_deformation_keep_exact_actor_and_normals(extended):
    service, root = extended
    before = service.store.snapshot()['actors']['ribbon-actor']
    for _ in range(2):
        service.call('actor.pose', {'actor_id': 'ribbon-actor', 'pose': copy.deepcopy(before['pose']),
                                   'root_translation': copy.deepcopy(before['root_translation'])})
        service.call('actor.deformation', {'actor_id': 'ribbon-actor', 'backend': 'cpu', 'normal_policy': 'skin'})
        assert service.store.snapshot()['actors']['ribbon-actor'] == before
        prepare_snapshot(service.store.snapshot(), root, time=.437)
        read_normals(service.store.snapshot()['actors']['ribbon-actor'], root)


def test_normal_rebake_and_scene_edits_keep_original_extension_consumable(extended):
    service, root = extended
    before = copy.deepcopy(service.store.snapshot()['actors']['ribbon-actor'])
    service.call('actor.bake_normal_correction', {'actor_id': 'ribbon-actor',
        'part_ids': copy.deepcopy(before['normal_correction']['part_ids'])})
    service.call('entity.update', {'id': 'ribbon', 'patch': {'position': [.05, 0, 0]}})
    service.call('timeline.set', {'time': .437})
    material = next(iter(service.store.snapshot()['materials']))
    service.call('material.update', {'id': material, 'patch': {'roughness': .53}})
    source = service.store.snapshot()
    actor = source['actors']['ribbon-actor']
    assert actor['region_extension'] == before['region_extension']
    for key in ('rig', 'skin', 'rest_mesh', 'pose', 'root_translation', 'motions', 'facial_composition'):
        assert actor[key] == before[key]
    validate_extension(actor, root)
    read_normals(actor, root)
    snapshot = prepare_snapshot(source, root, time=.437)
    path = root / 'unchanged-controls.glb'
    export_glb(snapshot, root, path, export_mode='animated', source_snapshot=source)
    assert path.is_file()


def test_extension_undo_redo_retains_the_declared_reversible_path(extended):
    service, root = extended
    before = service.store.snapshot()['actors']['ribbon-actor']
    service.call('undo')
    assert 'region_extension' not in service.store.snapshot()['actors']['ribbon-actor']
    service.call('redo')
    assert service.store.snapshot()['actors']['ribbon-actor'] == before
    prepare_snapshot(service.store.snapshot(), root, time=.437)

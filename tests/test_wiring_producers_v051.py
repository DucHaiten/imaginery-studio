"""Actual producer/consumer wiring with measured small native fixtures."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project, digest


@pytest.fixture
def studio(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    yield service
    service.manager.close()


def stereo_inputs(root, *, metric=True):
    rng = np.random.default_rng(51)
    left = rng.integers(0, 256, (32, 48, 3), dtype=np.uint8)
    right = np.zeros_like(left); right[:, :-4] = left[:, 4:]
    Image.fromarray(left).save(root / 'left.png'); Image.fromarray(right).save(root / 'right.png')
    camera = {'width': 48, 'height': 32, 'fx': 60, 'fy': 60, 'cx': 23.5, 'cy': 15.5,
              'world_to_camera': np.eye(4).tolist(), 'calibration': 'supplied_fixture',
              'scale_status': 'metric_from_measured_baseline' if metric else 'assumed'}
    other = copy.deepcopy(camera); other['world_to_camera'][0][3] = -.1
    return {'method': 'stereo', 'left': 'left.png', 'right': 'right.png', 'left_camera': camera,
            'right_camera': other, 'near_m': 1, 'far_m': 2, 'planes': 7, 'window': 3, 'uniqueness': .01}


def test_depth_estimator_surface_source_transaction_and_scale(studio):
    request = stereo_inputs(studio.store.project_dir)
    before = studio.store.source['revision']
    result = studio.call('depth.reconstruct', {'estimate': request, 'entity_id': 'surface', 'surface': {'stride': 2}})
    assert result['revision'] == before + 1
    receipt = result['depth_reconstruction']
    assert receipt['depth_scale_status'] == 'metric_from_calibrated_baseline'
    assert receipt['camera_scale_status'].startswith('metric')
    assert receipt['valid_depth_pixels'] > 100 and result['triangles'] > 100
    from imaginery.reference import _array
    depth = _array(receipt['estimate']['depth'], studio.store.project_dir)
    assert np.nanmedian(depth[5:-5, 8:-8]) == pytest.approx(1.5, abs=.02)
    entity = next(e for e in studio.store.source['entities'] if e['id'] == 'surface')
    assert entity['geometry']['authoring']['provenance']['depth_reconstruction'] == receipt
    from imaginery.snapshot import prepare_snapshot
    from imaginery.assets import export_glb, _read_gltf
    output = studio.store.project_dir / 'surface.glb'
    export_glb(prepare_snapshot(studio.store.snapshot(), studio.store.project_dir), studio.store.project_dir, output, export_mode='static_snapshot')
    doc, _, _ = _read_gltf(output)
    assert doc['meshes'] and output.stat().st_size > 64
    studio.call('undo')
    assert not any(e['id'] == 'surface' for e in studio.store.source['entities'])


def test_depth_requires_honest_camera_gauge_and_leaves_source_on_failure(studio):
    request = stereo_inputs(studio.store.project_dir, metric=False)
    before = digest(studio.store.snapshot())
    with pytest.raises(ValueError, match='Metric depth surface'):
        studio.call('depth.reconstruct', {'estimate': request})
    assert digest(studio.store.snapshot()) == before
    result = studio.call('depth.reconstruct', {'estimate': request, 'scale_policy': 'allow_assumed'})
    assert result['depth_reconstruction']['scale_status'] == 'camera_gauge'
    before = digest(studio.store.snapshot())
    with pytest.raises(ValueError, match='silently rescale'):
        studio.call('depth.reconstruct', {'estimate': request, 'scale_policy': 'allow_assumed', 'surface': {'depth_scale': 5}})
    assert digest(studio.store.snapshot()) == before


def small_face(service):
    from imaginery.meshes import write_ply
    root = service.store.project_dir
    xs = np.linspace(-.12, .12, 7); zs = np.linspace(-.25, .15, 9)
    vertices = np.array([[x, 0, z] for z in zs for x in xs]); faces = []
    for row in range(8):
        for col in range(6):
            a = row * 7 + col; faces.extend([[a, a + 1, a + 7], [a + 1, a + 8, a + 7]])
    faces = np.asarray(faces); write_ply(root / 'face.ply', vertices, faces)
    anchors = {10: 8*7+3, 152: 3*7+3, 33: 7*7+1, 133: 7*7+2,
               263: 7*7+5, 362: 7*7+4, 13: 5*7+3, 14: 4*7+3, 61: 5*7+1, 291: 5*7+5}
    source = service.store.snapshot()
    source['entities'] = [{'id': 'face', 'kind': 'mesh', 'name': 'Measured small target', 'visible': True,
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'material': 'default', 'params': {},
        'geometry': {'parts': [{'id': 'anatomy', 'path': 'face.ply', 'material': 'default'}], 'render_parts': True,
                     'authoring': {'semantic_landmarks': {'face_'+str(k): {'part_id': 'anatomy', 'vertex': v} for k, v in anchors.items()}}}}]
    service.store.execute('source.replace', {'source': source})
    return anchors


def test_actual_speech_alignment_face_is_one_committed_transaction(studio):
    import soundfile as sf
    small_face(studio); before = studio.store.source['revision']
    result = studio.call('media.speech_to_face', {'speech': {'text': 'Ba mẹ ơi.'}, 'face': {'entity_id': 'face'}})
    assert result['revision'] == before + 1
    assert result['stages'] == ['media.speech', 'media.align', 'face.from_audio']
    voice, aligned, face = result['speech'], result['alignment'], result['performance']
    info = sf.info(voice['path'])
    assert aligned['audio_sha256'] == voice['sha256']
    assert aligned['sample_rate'] == info.samplerate and aligned['sample_count'] == info.frames
    assert face['producer']['audio_sha256'] == voice['sha256']
    assert face['evaluation']['status'] == 'PASS'
    assert set((voice['id'], aligned['id'])) <= set(studio.store.source['media_assets'])
    studio.call('undo')
    assert not studio.store.source.get('face_performances') and not studio.store.source.get('media_assets')


def authored_composition(service, *, body_motion=False, start_seconds=0):
    small_face(service)
    service.call('actor.rig', {'actor_id': 'body', 'entity_id': 'face', 'joint_count': 3, 'skin_method': 'distance'})
    from imaginery.face_performance import _target, _author_clip
    source = service.store.snapshot(); actor = source['actors']['body']
    actor['pose'] = {actor['rig']['root_id']: {'euler_deg': [0, 0, 20]}}
    args = {'entity_id': 'face', 'actor_id': 'body', 'start_seconds': start_seconds}
    if body_motion:
        actor['motions']['body_turn'] = {'schema': 'imaginery.motion.v1', 'target_rig_identity': actor['rig']['identity'],
            'frames': [{'time': 0., 'pose': {actor['rig']['root_id']: {'euler_deg': [0, 0, 0]}}, 'root_translation': [0, 0, 0]},
                       {'time': 1., 'pose': {actor['rig']['root_id']: {'euler_deg': [0, 0, 25]}}, 'root_translation': [.1, 0, 0]}]}
        args['body_motion_id'] = 'body_turn'
    rig = _target(source, {'entity_id': 'face'}, service.store.project_dir)
    basis = np.zeros((1, len(rig['vertices']), 3)); basis[0, rig['active'], 1] = .005
    response = _author_clip(source, rig, np.array([0., .5, 1.]), basis, np.array([[0.], [1.], [0.]]), ['measured_delta'],
                            service.store.project_dir, {'method': 'authored finite target displacement'}, args)
    service.store.execute('source.replace', {'source': response['source']})
    return response['result']


@pytest.mark.parametrize('start_seconds,native_track', [(0., False), (.25, False), (.25, True)])
def test_face_body_snapshot_and_glb_share_one_rest_owner(studio, start_seconds, native_track):
    from imaginery.face_body_composition import compose_actor_rest
    from imaginery.snapshot import prepare_snapshot
    from imaginery.assets import export_glb, import_model, evaluate_imported_clip, _read_gltf
    from imaginery.actors import forward_kinematics
    from imaginery.reference import _target_mesh
    record = authored_composition(studio, body_motion=True, start_seconds=start_seconds)
    if native_track:
        staging = studio.store.snapshot()
        staging['timeline']['tracks'] = [{'id': 'wrapper_move', 'target': 'face', 'property': 'position',
            'keyframes': [{'time': 0., 'value': [0., 0., 0.]}, {'time': 1.5, 'value': [.3, 0., 0.]}]}]
        other = copy.deepcopy(staging['actors']['body']['motions']['body_turn'])
        other['frames'][-1]['root_translation'] = [-.1, 0., 0.]
        staging['actors']['body']['motions']['body_alternative'] = other
        studio.store.execute('source.replace', {'source': staging})
    source = studio.store.snapshot(); actor = source['actors']['body']; rest = actor['rest_mesh']
    assert record['owner'] == 'native_actor' and record['evaluation']['status'] == 'PASS'
    assert len(source['entities']) == 1 and not source['timeline'].get('clips')
    t = .43 + start_seconds; staged = copy.deepcopy(source); staged['timeline']['time'] = t
    composed, receipt = compose_actor_rest(actor, staged, studio.store.project_dir)
    # Independent matrix blend on original rest plus the authored offset.
    pose = receipt['body_sample']; fk = forward_kinematics(actor['rig'], pose['pose'], root_translation=pose['root_translation'])
    matrices = np.array([np.asarray(fk['world_matrices'][j['id']]) @ j['inverse_bind_matrix'] for j in actor['rig']['joints']])
    indices = np.asarray(actor['skin']['joint_indices']); weights = np.asarray(actor['skin']['weights'])
    hom = np.column_stack([composed['vertices'], np.ones(len(rest['vertices']))])
    expected = np.einsum('nk,nkij,nj->ni', weights, matrices[indices], hom)[:, :3]
    if native_track: expected += [np.interp(t, [0, 1.5], [0, .3]), 0, 0]
    snapshot = prepare_snapshot(source, studio.store.project_dir, time=t)
    actual, _, _ = _target_mesh(snapshot, studio.store.project_dir, ['face'])
    from scipy.spatial import cKDTree
    assert cKDTree(expected).query(actual)[0].max() < .000002
    assert source['actors']['body']['rest_mesh'] == rest
    target = studio.store.project_dir / 'composed.glb'
    export_glb(snapshot, studio.store.project_dir, target, source_snapshot=source, export_mode='animated')
    document, _, _ = _read_gltf(target)
    for animation in document['animations']:
        channels = [(channel['target']['node'], channel['target']['path']) for channel in animation['channels']]
        assert len(channels) == len(set(channels))
    if native_track:
        assert len(document['animations']) == 2
        assert document['animations'][1]['extras']['imaginery_motion_id'] == 'body_alternative'
    imported = import_model(target, studio.store.project_dir)
    assert imported['metadata']['source_skins'] and imported['metadata']['clips']
    frame = evaluate_imported_clip(imported['metadata']['import_record'], studio.store.project_dir, t, loop=False)
    scene = empty_project(); scene['entities'] = frame['entities']
    observed, _, _ = _target_mesh(scene, studio.store.project_dir, [e['id'] for e in frame['entities']])
    assert cKDTree(expected).query(observed)[0].max() < .00002
    if native_track:
        alternative = evaluate_imported_clip(imported['metadata']['import_record'], studio.store.project_dir, t, clip=1, loop=False)
        scene['entities'] = alternative['entities']
        other, _, _ = _target_mesh(scene, studio.store.project_dir, [e['id'] for e in alternative['entities']])
        assert cKDTree(expected).query(other)[0].max() > .02
    if start_seconds:
        # Native authored body pose must hold until the explicit composition onset.
        before_start = start_seconds * .5
        before_snapshot = prepare_snapshot(source, studio.store.project_dir, time=before_start)
        expected_before, _, _ = _target_mesh(before_snapshot, studio.store.project_dir, ['face'])
        frame = evaluate_imported_clip(imported['metadata']['import_record'], studio.store.project_dir, before_start, loop=False)
        scene['entities'] = frame['entities']
        observed_before, _, _ = _target_mesh(scene, studio.store.project_dir, [e['id'] for e in frame['entities']])
        assert cKDTree(expected_before).query(observed_before)[0].max() < .00002


def test_face_body_loop_requires_matching_clock_and_endpoint_transforms(studio):
    record = authored_composition(studio, body_motion=True)
    before = digest(studio.store.snapshot())
    with pytest.raises(ValueError, match='matching endpoint transforms'):
        studio.call('face.compose_body', {'actor_id': 'body', 'performance_id': record['id'],
                                         'body_motion_id': 'body_turn', 'loop': True})
    assert digest(studio.store.snapshot()) == before


def test_loop_runtime_repeats_but_mixed_scene_export_requires_one_clock(studio):
    from imaginery.face_body_composition import compose_actor_rest
    from imaginery.snapshot import prepare_snapshot
    from imaginery.assets import export_glb, AssetError
    record = authored_composition(studio)
    studio.call('face.compose_body', {'actor_id': 'body', 'performance_id': record['id'], 'loop': True})
    source = studio.store.snapshot(); source['timeline']['time'] = .25
    a, _ = compose_actor_rest(source['actors']['body'], source, studio.store.project_dir)
    source['timeline']['time'] = 1.25
    b, _ = compose_actor_rest(source['actors']['body'], source, studio.store.project_dir)
    np.testing.assert_array_equal(a['vertices'], b['vertices'])
    source['timeline']['tracks'] = [{'id': 'move', 'target': 'face', 'property': 'position',
        'keyframes': [{'time': 0., 'value': [0., 0., 0.]}, {'time': 1.5, 'value': [.3, 0., 0.]}]}]
    snapshot = prepare_snapshot(source, studio.store.project_dir, time=.25)
    target = studio.store.project_dir / 'unsupported-mixed-loop.glb'
    with pytest.raises(AssetError, match='shared finite clock'):
        export_glb(snapshot, studio.store.project_dir, target, source_snapshot=source, export_mode='animated')
    assert not target.exists()


def test_composition_tamper_stale_rest_and_explicit_binding(studio):
    from imaginery.face_body_composition import compose_actor_rest
    from imaginery.face_performance import evaluate_face_performance
    record = authored_composition(studio)
    rebound = studio.call('face.compose_body', {'actor_id': 'body', 'performance_id': record['id']})
    assert rebound['evaluation']['status'] == 'PASS'
    original = studio.store.snapshot(); changed = copy.deepcopy(original)
    changed['actors']['body']['rest_mesh']['vertices'][0][0] += .001
    with pytest.raises(ValueError, match='correspondence'):
        compose_actor_rest(changed['actors']['body'], changed, studio.store.project_dir)
    asset = original['actors']['body']['facial_composition']['deformation']
    path = studio.store.project_dir / asset['path']; path.write_bytes(path.read_bytes() + b'changed')
    assert evaluate_face_performance(original, studio.store.project_dir)['status'] == 'FAIL'


def test_body_contact_stage_keeps_indices_and_retains_measured_receipt():
    from test_portrait_body_contact_v051 import _case
    from imaginery.portrait_body_contact import conform_portrait_parts
    case = _case(0); parts = {'anatomy': {'vertices': case['vertices'], 'faces': case['faces'], 'original_vertices': np.arange(len(case['vertices']))},
                             'clothing': {'vertices': case['outer'], 'faces': case['outer_faces']}}
    result, receipt = conform_portrait_parts(parts, {'landmark_vertices': case['anchors'], 'face_height_m': case['height']},
                                             case['views'], case['categories'], case['frame'])
    assert receipt['changed_vertices'] > 0 and receipt['output_float32_self_intersections'] == 0
    assert receipt['protected_displacement_max_m'] == 0 and receipt['topology_changed'] is False
    assert receipt['visual_acceptance'] == 'NOT_ASSESSED'
    np.testing.assert_array_equal(result['anatomy']['original_vertices'], parts['anatomy']['original_vertices'])
    np.testing.assert_array_equal(parts['anatomy']['vertices'], case['vertices'])
    assert result['clothing'] is parts['clothing']


def test_committed_space_creates_native_world_without_source_mutation(studio):
    result = studio.call('space.create_world', {'layout_id': 'room', 'operation': 'space.generate',
        'space_args': {'programme': [{'id': 'a', 'size': [3, 3]}]},
        'world': {'gravity': [0, 0, -9.81]}})
    assert result['world_created'], result
    wid = result['world_id']
    try:
        before = digest(studio.store.snapshot())
        assert result['connectivity']['status'] == 'pass'
        assert result['authored_source_unchanged'] and result['state']['bodies']
        observed = studio.call('world.snapshot', {'world_id': wid})
        assert observed['world_state']['state_hash'] == result['state']['state_hash']
        assert digest(studio.store.snapshot()) == before
        with pytest.raises(ValueError, match='bodies come from committed'):
            studio.call('space.create_world', {'layout_id': 'room', 'world': {'bodies': []}})
    finally:
        studio.call('world.close', {'world_id': wid})

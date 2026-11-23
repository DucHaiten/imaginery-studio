"""Typed producer orchestration through source transactions and native owners."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np

from .store import RevisionConflict, digest


def _source(service, args):
    source = service.store.snapshot()
    if args.get('expected_revision', source['revision']) != source['revision']:
        raise RevisionConflict('Producer orchestration has a stale source revision')
    return source


def _commit(service, source, revision, operation, result):
    commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + operation}, revision)
    return {**result, 'revision': commit['revision'], 'effects': commit['effects']}


def reconstruct_depth(service, args):
    from .reconstruction_depth import estimate_depth
    from .reconstruction import camera_model
    from .reference import dispatch_reference, _array
    source = _source(service, args); revision = source['revision']; root = service.store.project_dir
    request = copy.deepcopy(args['estimate'])
    policy = args.get('scale_policy', 'metric')
    if policy not in {'metric', 'allow_assumed'}:
        raise ValueError('Depth scale_policy must be metric or allow_assumed')
    stereo = request.get('method', 'monocular') == 'stereo'
    spec = args.get('camera', request.get('left_camera') if stereo else None)
    if spec is None:
        raise ValueError('Depth surface requires the camera of the estimated image')
    camera = camera_model(spec)
    if stereo and camera != camera_model(request['left_camera']):
        raise ValueError('Stereo depth surface camera must match the left image camera')
    result = estimate_depth(request, root)
    if 'depth' not in result:
        raise ValueError('Relative inverse depth needs metric anchors or an explicit assumed depth range before surface creation')
    depth_scale = result.get('scale_status', 'unmeasured')
    camera_scale = camera['scale_status']
    metric = depth_scale.startswith('metric') and camera_scale.startswith('metric')
    if policy == 'metric' and not metric:
        raise ValueError('Metric depth surface requires both measured depth scale and metric camera gauge')
    values = _array(result['depth'], root)
    if values.shape != (camera['height'], camera['width']):
        raise ValueError('Depth surface dimensions differ from the producing camera')
    surface = copy.deepcopy(args.get('surface', {}))
    if set(surface) - {'stride', 'max_depth_jump_m', 'backing_thickness_m'}:
        raise ValueError('Calibrated depth surface cannot silently rescale the producer depth')
    truthful_camera = {**camera, 'scale_status': depth_scale if metric else 'assumed' if depth_scale == 'assumed' else 'camera_gauge'}
    request_surface = {**surface, 'depth': result['depth'], 'camera': truthful_camera,
                       **{k: args[k] for k in ('entity_id', 'material', 'replace', 'mask') if k in args}}
    response = dispatch_reference('depth.import', request_surface, source, root)
    receipt = {'schema': 'imaginery.depth-surface/1', 'estimate': result,
               'depth_scale_status': depth_scale, 'camera_scale_status': camera_scale,
               'scale_status': truthful_camera['scale_status'], 'camera': camera,
               'scale_policy': policy, 'depth_convention': 'optical_axis_metres',
               'valid_depth_pixels': int(np.sum(np.isfinite(values) & (values > 0))),
               'surface_options': surface}
    entity = next(e for e in response['source']['entities'] if e['id'] == response['result']['entity_id'])
    entity['geometry']['authoring']['provenance']['depth_reconstruction'] = receipt
    return _commit(service, response['source'], revision, 'depth.reconstruct',
                   {**response['result'], 'depth_reconstruction': receipt})


def speech_to_face(service, args):
    from .media_tools import speech, align, register_media_source
    from .face_performance import dispatch_face_performance
    source = _source(service, args); revision = source['revision']; root = service.store.project_dir
    voice = speech(service.store, copy.deepcopy(args['speech']))
    alignment_options = copy.deepcopy(args.get('align', {}))
    if set(alignment_options) - {'hop_samples', 'threshold_db'}:
        raise ValueError('Speech orchestration owns the exact audio and alignment inputs')
    aligned = align(service.store, {**alignment_options, 'path': voice['path'], 'alignment': voice['alignment_path']})
    if not aligned['visemes']:
        raise ValueError('Speech model did not supply usable sample-aligned phonemes')
    source = register_media_source(source, root, voice, 'speech')
    source = register_media_source(source, root, aligned, 'align')
    facial = copy.deepcopy(args['face'])
    if any(k in facial for k in ('audio', 'path', 'audio_id', 'alignment')):
        raise ValueError('Facial audio inputs are supplied by the speech producer')
    facial.update(audio=voice['path'], audio_id=voice['id'], alignment=aligned)
    response = dispatch_face_performance('face.from_audio', facial, source, root)
    if response['result'].get('evaluation', {}).get('status') != 'PASS':
        raise ValueError('Speech-driven facial replay did not pass native target validation')
    return _commit(service, response['source'], revision, 'media.speech_to_face',
                   {'speech': voice, 'alignment': aligned, 'performance': response['result'],
                    'clock': {'sample_rate': voice['sample_rate'], 'sample_count': voice['sample_count'],
                              'duration_seconds': voice['duration_seconds']},
                    'stages': ['media.speech', 'media.align', 'face.from_audio']})


def create_space_world(service, args):
    from .space_tools import dispatch_space
    from .enginehost import EngineHost
    from .provenance import source_basis
    source = _source(service, args)
    layout_id = args['layout_id']; operation = args.get('operation')
    if operation:
        if operation not in {'space.generate', 'space.from_floorplan', 'space.edit'}:
            raise ValueError('World space producer must generate, infer or edit a layout')
        produced = service.call(operation, {**copy.deepcopy(args.get('space_args', {})),
                               'layout_id': layout_id, 'expected_revision': source['revision']})
        if not produced.get('committed'):
            return {'status': 'space_unresolved', 'space': produced, 'world_created': False}
        source = service.store.snapshot()
    elif args.get('space_args'):
        raise ValueError('space_args require an explicit space producer operation')
    if layout_id not in source.get('spaces', {}):
        raise ValueError('World orchestration requires a committed layout')
    measured = dispatch_space(service, 'space.validate', {'layout_id': layout_id, 'expected_revision': source['revision']})
    if measured['status'] != 'pass':
        return {'status': 'space_unresolved', 'connectivity': measured, 'world_created': False, 'revision': source['revision']}
    settings = copy.deepcopy(args.get('world', {}))
    if 'bodies' in settings:
        raise ValueError('Space world bodies come from committed scene; use extra_bodies to add a player/proxy')
    extra = copy.deepcopy(args.get('extra_bodies', []))
    ids = [e['id'] for e in source['entities'] + extra]
    if len(ids) != len(set(ids)):
        raise ValueError('Additional world body IDs collide with committed scene')
    settings['bodies'] = copy.deepcopy(source['entities']) + extra
    settings.setdefault('game', copy.deepcopy(source.get('game', {})))
    before = digest(source); basis = source_basis(source, service.store.project_dir)
    host = EngineHost(service.store); state = host.create(settings); wid = state['world_id']
    try:
        config = json.loads((host._folder(wid) / 'config.json').read_text())
        service.store.refresh()
        if digest(service.store.snapshot()) != before or config['source_basis']['fingerprint'] != basis['fingerprint']:
            raise RevisionConflict('Committed space changed while the native world was being created')
        return {'status': 'world_created', 'world_created': True, 'world_id': wid, 'state': state,
                'layout_id': layout_id, 'revision': source['revision'], 'connectivity': measured,
                'source_basis': basis, 'owner': 'native_world', 'authored_source_unchanged': True}
    except Exception:
        host.dispatch('world.close', {'world_id': wid})
        raise


def dispatch_producer_wiring(service, name, args):
    if name == 'depth.reconstruct': return reconstruct_depth(service, args)
    if name == 'media.speech_to_face': return speech_to_face(service, args)
    if name == 'space.create_world': return create_space_world(service, args)
    if name == 'face.compose_body':
        from .face_body_composition import bind_existing_performance
        source = _source(service, args)
        proposal, record = bind_existing_performance(source, service.store.project_dir, args)
        return _commit(service, proposal, source['revision'], name, record)
    raise KeyError(name)

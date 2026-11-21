#!/usr/bin/env python3
"""Retain an actual partial portrait through public authoring operations.

Capture creates observations, advances only to the first fitted mesh, and emits
a native CPU frame. Review, edit, and further advance are separate explicit
commands. This is partial-geometry evidence, never final product acceptance.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

import numpy as np
from PIL import Image

from imaginery.service import StudioService
from imaginery.store import ProjectStore


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def action(prefix):
    return prefix + '-' + str(time.time_ns())


def basis(state, identity):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': identity}


def retain(work, label, state):
    write_json(work / (label + '.json'), state)
    write_json(work / 'latest-state.json', state)
    if state.get('stage_error') or state.get('status') == 'stage_failed':
        raise RuntimeError('Stage stopped with retained state: ' + json.dumps(state.get('stage_error')))
    return state


def source_identity(repo):
    return {str(p.relative_to(repo)): sha(p) for p in sorted((repo / 'app').rglob('*.py'))}


def native_observe(service, work, state, *, label, size, spp):
    from imaginery.reconstruction_portrait import _supplied_portrait_camera
    calibration = json.loads((work / 'calibration.json').read_text())
    camera = _supplied_portrait_camera(calibration['camera'], tuple(calibration['original_size']), (size, size))
    settings = {'backend': 'mitsuba', 'device': 'cpu', 'width': size, 'height': size,
                'spp': spp, 'batch_spp': 4, 'seed': 17, 'integrator': 'path',
                'max_depth': 2, 'denoise': False, 'aov': False}
    state = retain(work, label + '-observe', service.call('authoring.observe', {
        **basis(state, action(label + '-observe')), 'settings': settings, 'camera': camera,
        'timeout_seconds': 7200}))
    observation = state['observation']
    payload = bytearray()
    offset = 0
    while True:
        page = service.call('authoring.read_image', {
            'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
            'observation_id': observation['id'], 'offset': offset, 'max_bytes': 12000})
        assert page['offset'] == offset and page['sha256'] == observation['image_sha256']
        payload.extend(base64.b64decode(page['data'], validate=True))
        if page['next_offset'] is None:
            break
        offset = page['next_offset']
    digest = hashlib.sha256(payload).hexdigest()
    assert digest == observation['image_sha256']
    assert bytes(payload) == Path(state['image_path']).read_bytes()
    output = work / (label + '.png')
    output.write_bytes(payload)
    with Image.open(output) as picture:
        assert picture.size == (size, size)
    assert state['status'] == 'needs_review' and not state['can_advance']
    receipt = {'session_id': state['session_id'], 'checkpoint_id': state['checkpoint_id'],
               'stage': state['stage'], 'revision': state['base_revision'],
               'observation_id': observation['id'], 'job_id': state['job_id'],
               'native_path': state['image_path'], 'host_png': str(output), 'sha256': digest,
               'camera': camera, 'settings': settings, 'public_read_image_exact': True,
               'status': state['status'], 'visual_review': 'pending', 'final_quality': 'not_assessed'}
    write_json(work / (label + '-receipt.json'), receipt)
    return state, receipt


def capture(args, repo, work):
    from imaginery.reconstruction_portrait import detect_portrait, fit_portrait_camera, load_anatomy
    if (work / 'project' / 'project.json').exists():
        raise ValueError('Capture requires a new work directory; reopen with read or observe')
    work.mkdir(parents=True, exist_ok=True)
    image_path = Path(args.image).resolve()
    rgb = np.asarray(Image.open(image_path).convert('RGB'))
    if rgb.shape[0] != rgb.shape[1]:
        raise ValueError('This retained square-camera demonstration requires a square source image')
    detection = detect_portrait(rgb)
    if detection['detected_faces'] != 1:
        raise ValueError('The demonstration requires one detected face')
    anatomy = load_anatomy()
    calibration = fit_portrait_camera(anatomy['vertices'][anatomy['landmark_vertices']],
                                     detection['landmarks'][:468], rgb.shape[1], rgb.shape[0])
    calibration['camera']['calibration'] = 'supplied_fixture_camera'
    calibration['camera']['scale_status'] = 'assumed_fixture_gauge'
    write_json(work / 'calibration.json', {**calibration, 'original_size': [rgb.shape[1], rgb.shape[0]],
               'source_path': str(image_path), 'source_sha256': sha(image_path),
               'camera_semantics': 'Estimated from actual detected landmarks and generic anatomy; held fixed across comparisons'})
    shutil.copyfile(image_path, work / 'reference.png')
    Image.fromarray((detection['categories'] != 0).astype(np.uint8) * 255).save(work / 'foreground-mask.png')
    np.savez_compressed(work / 'reference-detection.npz', landmarks=detection['landmarks'], categories=detection['categories'])
    write_json(work / 'source-basis.json', source_identity(repo))
    from imaginery.provenance import _native_implementation_files, implementation_hash
    native_files = _native_implementation_files(repo / 'app' / 'imaginery')
    worker = repo / 'vendor' / 'ink' / 'worker.cjs'
    if worker.is_file():
        native_files.append(('worker.cjs', worker))
    write_json(work / 'native-implementation-basis.json', {
        'implementation_hash': implementation_hash(),
        'files': [{'identity': identity, 'path': str(path.relative_to(repo)), 'sha256': sha(path)}
                  for identity, path in native_files]})
    store = ProjectStore.create(work / 'project', name='Partial native portrait authoring, fresh recovery capture')
    service = StudioService(store)
    try:
        retained = store.project_dir / 'references' / 'authoring-demo'
        retained.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work / 'reference.png', retained / 'reference.png')
        shutil.copyfile(work / 'foreground-mask.png', retained / 'foreground-mask.png')
        producer_args = {'entity_id': 'demo_portrait', 'provider': 'portrait',
                         'images': [{'id': 'astronaut', 'path': str(retained / 'reference.png'),
                                     'mask': str(retained / 'foreground-mask.png'), 'camera': calibration['camera']}],
                         'working_image_size': args.working_size, 'fit_iterations': 2, 'resolution': 40}
        state = retain(work, '01-create-observations', service.call('authoring.create', {
            'producer': 'portrait', 'producer_args': producer_args,
            'base_revision': store.source['revision'], 'action_id': action('fresh-create')}))
        assert state['stage'] == 'observations' and not state['has_geometry'] and state['can_advance']
        print('Retained actual observations; advancing once to first fit', flush=True)
        state = retain(work, '02-advance-fit', service.call('authoring.advance', basis(state, action('first-fit'))))
        assert state['stage'] == 'fit' and state['has_geometry']
        geometry = []
        for entity in state['current']['entities']:
            for part in entity['parts']:
                read = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
                    'entity_id': entity['id'], 'part_id': part.get('id'), 'offset': 0, 'limit': 1}})
                geometry.append(read['geometry'])
        write_json(work / 'fit-geometry.json', geometry)
        print('Retained editable fit; observing native CPU frame', flush=True)
        state, receipt = native_observe(service, work, state, label='fit-before', size=args.size, spp=args.spp)
        print(json.dumps(receipt, ensure_ascii=False))
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--size', type=int, default=384)
    parser.add_argument('--spp', type=int, default=64)
    parser.add_argument('--working-size', type=int, default=256)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('capture')
    p.add_argument('--image', required=True)
    p = commands.add_parser('read')
    p.add_argument('--geometry-file', type=Path)
    p = commands.add_parser('observe')
    p.add_argument('--label', required=True)
    p = commands.add_parser('review')
    p.add_argument('--decision', required=True, choices=('revise', 'advance'))
    p.add_argument('--reviewer', required=True)
    p.add_argument('--notes', required=True)
    p = commands.add_parser('edit')
    p.add_argument('--edit-file', required=True, type=Path)
    commands.add_parser('advance')
    args = parser.parse_args()
    work = args.work.resolve()
    repo = Path(__file__).resolve().parents[1]
    os.environ.setdefault('IMAGINERY_ROOT', str(repo))
    os.environ.setdefault('IMAGINERY_RESOURCE_STATE', str(work / 'resources'))
    if args.command == 'capture':
        capture(args, repo, work)
        return
    previous = json.loads((work / 'latest-state.json').read_text())
    service = StudioService(ProjectStore.open(work / 'project'))
    try:
        state = service.call('authoring.read', {'session_id': previous['session_id']})
        retain(work, action('reopened'), state)
        if args.command == 'read':
            if args.geometry_file:
                state = service.call('authoring.read', {'session_id': state['session_id'],
                    'geometry': json.loads(args.geometry_file.read_text())})
            retain(work, action('read'), state)
        elif args.command == 'observe':
            state, receipt = native_observe(service, work, state, label=args.label, size=args.size, spp=args.spp)
            print(json.dumps(receipt, ensure_ascii=False))
            return
        elif args.command == 'review':
            current = [o['id'] for o in state['observations'] if o['checkpoint_id'] == state['checkpoint_id']]
            if not current:
                raise ValueError('Review requires an actual observation of the current checkpoint')
            state = service.call('authoring.review', {**basis(state, action('host-review')),
                'observation_ids': [current[-1]], 'decision': args.decision,
                'reviewer': args.reviewer, 'notes': args.notes})
            retain(work, action('review-' + args.decision), state)
        elif args.command == 'edit':
            edits = json.loads(args.edit_file.read_text())
            if not isinstance(edits, list):
                raise ValueError('Edit file must be an explicit list of geometry edits')
            state = service.call('authoring.edit', {**basis(state, action('host-edit')), 'geometry_edits': edits})
            retain(work, action('edit'), state)
        elif args.command == 'advance':
            state = service.call('authoring.advance', basis(state, action('one-reviewed-advance')))
            retain(work, action('advance'), state)
        print(json.dumps({key: state.get(key) for key in ('session_id', 'checkpoint_id', 'base_revision',
              'stage', 'status', 'can_advance', 'stage_error')}, ensure_ascii=False))
    finally:
        service.manager.close()


if __name__ == '__main__':
    main()

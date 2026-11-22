#!/usr/bin/env python3
"""Run a retained portrait through public Studio operations and explicit review.

This driver does not manufacture visual approval. Each review must be supplied
after inspecting the corresponding native observations. All calls and failures
are retained with elapsed time; producer completion is not product acceptance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(label):
    return label + '-' + str(time.time_ns())


def basis(state, label):
    return {'session_id': state['session_id'],
            'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'],
            'action_id': identity(label)}


def summary(state):
    return {key: state.get(key) for key in (
        'session_id', 'checkpoint_id', 'stage', 'next_stage', 'status',
        'producer_complete', 'can_advance', 'stage_error')}


def call(service, work, operation, arguments):
    label = identity(operation.replace('.', '-'))
    start = time.time()
    atomic_json(work / 'calls' / (label + '-request.json'), {
        'operation': operation, 'arguments': arguments, 'started_at_unix': start})
    try:
        result = service.call(operation, arguments)
    except Exception as exc:
        atomic_json(work / 'calls' / (label + '-error.json'), {
            'operation': operation, 'started_at_unix': start,
            'finished_at_unix': time.time(), 'elapsed_seconds': time.time() - start,
            'type': type(exc).__name__, 'message': str(exc)})
        raise
    atomic_json(work / 'calls' / (label + '-result.json'), result)
    atomic_json(work / 'calls' / (label + '-timing.json'), {
        'operation': operation, 'started_at_unix': start,
        'finished_at_unix': time.time(), 'elapsed_seconds': time.time() - start})
    state = result.get('authoring', result)
    if state.get('schema') == 'imaginery.authoring-session/1' or (
            'session_id' in state and 'checkpoint_id' in state and 'current' in state):
        atomic_json(work / 'latest-state.json', state)
    if operation != 'authoring.read' and (state.get('stage_error') or state.get('status') == 'stage_failed'):
        raise RuntimeError('Retained failed stage: ' + json.dumps(state.get('stage_error')))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('produce')
    create.add_argument('--config', type=Path, required=True)
    observe = commands.add_parser('observe')
    observe.add_argument('--views', nargs='+', default=['front'])
    observe.add_argument('--width', type=int, default=960)
    observe.add_argument('--spp', type=int, default=32)
    observe.add_argument('--label')
    review = commands.add_parser('review')
    review.add_argument('--decision', required=True, choices=['advance', 'revise'])
    review.add_argument('--notes', required=True)
    commands.add_parser('resume')
    commands.add_parser('read')
    generic = commands.add_parser('call')
    generic.add_argument('--operation', required=True)
    generic.add_argument('--arguments', type=Path, required=True)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    (work / 'calls').mkdir(exist_ok=True)
    repo = Path(__file__).resolve().parents[1]
    os.environ.setdefault('IMAGINERY_ROOT', str(repo))
    os.environ.setdefault('IMAGINERY_RESOURCE_STATE', str(work / 'resources'))
    project = work / 'project'
    if args.command == 'produce':
        if (project / 'project.json').exists():
            raise ValueError('Use a new attempt directory or resume the existing session')
        config = json.loads(args.config.read_text())
        store = ProjectStore.create(project, name=config.get('name', 'Portrait benchmark'))
        service = StudioService(store)
        try:
            for operation, arguments in config.get('setup', []):
                call(service, work, operation, arguments)
            atomic_json(work / 'implementation.json', {
                str(path.relative_to(repo)): sha(path)
                for path in sorted((repo / 'app').rglob('*.py'))})
            atomic_json(work / 'configuration.json', config)
            result = call(service, work, 'authoring.produce', config['producer'])
            print(json.dumps(summary(result['authoring']), ensure_ascii=False), flush=True)
        finally:
            service.manager.close()
        return
    service = StudioService(ProjectStore.open(project))
    try:
        previous = json.loads((work / 'latest-state.json').read_text())
        state = call(service, work, 'authoring.read', {'session_id': previous['session_id']})
        if args.command == 'observe':
            from imaginery.reconstruction_portrait import _supplied_portrait_camera
            views = {v['id']: v for v in service.store.source['reference_pipeline']['views']}
            for view_id in args.views:
                view = views[view_id]
                spec = view['camera']
                width = args.width
                height = round(width * spec['height'] / spec['width'])
                camera = _supplied_portrait_camera(spec, (spec['width'], spec['height']), (width, height))
                settings = {'backend': 'mitsuba', 'device': 'cpu',
                            'width': width, 'height': height, 'spp': args.spp,
                            'batch_spp': 8, 'seed': 17, 'integrator': 'path',
                            'max_depth': 4, 'denoise': False, 'aov': False}
                label = (args.label or state['stage']) + '-' + view_id
                state = call(service, work, 'authoring.observe', {
                    **basis(state, label), 'camera': camera,
                    'settings': settings, 'timeout_seconds': 7200})
                native = Path(state['image_path'])
                target = work / 'observations' / (label + '.png')
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(native, target)
                if sha(target) != state['observation']['sha256']:
                    raise ValueError('Copied observation differs from native bytes')
                receipt = {'view': view_id, 'path': str(target), 'sha256': sha(target),
                           'stage': state['stage'], 'checkpoint_id': state['checkpoint_id'],
                           'observation_id': state['observation']['id'], 'camera': camera,
                           'settings': settings, 'native_path': str(native),
                           'visual_review': 'pending'}
                atomic_json(target.with_suffix('.json'), receipt)
                print(json.dumps(receipt, ensure_ascii=False), flush=True)
        elif args.command == 'review':
            observations = [o['id'] for o in state['observations']
                            if o['checkpoint_id'] == state['checkpoint_id']]
            state = call(service, work, 'authoring.review', {
                **basis(state, 'host-review'), 'decision': args.decision,
                'observation_ids': observations, 'reviewer': 'ChatGPT native-image visual inspection',
                'notes': args.notes})
        elif args.command == 'resume':
            state = call(service, work, 'authoring.resume', {'session_id': state['session_id']})['authoring']
        elif args.command == 'call':
            arguments = json.loads(args.arguments.read_text())
            if args.operation in {'authoring.edit', 'authoring.step'}:
                arguments = {**basis(state, args.operation.replace('.', '-')), **arguments}
            result = call(service, work, args.operation, arguments)
            atomic_json(work / 'last-call.json', result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
            return
        print(json.dumps(summary(state), ensure_ascii=False), flush=True)
    finally:
        service.manager.close()


if __name__ == '__main__':
    main()

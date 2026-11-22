"""Drive a real staged asset task through the ordinary configured-host route.

Every mutation is a public Studio operation. Intermediate and final review
records must be supplied by a host who inspected the retained images. This
program renders, records, reopens and verifies; it never invents those records.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import uuid


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def host_bridge(directory):
    """An explicit host action queue, not an autonomous appearance reviewer."""
    directory = Path(directory)
    request = json.load(sys.stdin)
    response = {'protocol': request['protocol'], 'request_id': request['request_id']}
    if request['kind'] == 'describe':
        response['capabilities'] = ['task.propose']
    else:
        context = request['context']
        command = load(directory / 'command.json')
        write(directory / (command['id'] + '.context.json'), context)
        action = copy.deepcopy(command.get('action'))
        if action is None:
            response['actions'] = []
        else:
            operation = action['operation']
            args = action.setdefault('arguments', {})
            owner = context.get('authoring')
            if operation.startswith('authoring.') and owner:
                args.setdefault('session_id', owner['session_id'])
                if operation == 'authoring.observe' and 'camera' not in args:
                    camera = owner.get('producer', {}).get('measurements', {}).get('suggested_camera')
                    if camera:
                        args['camera'] = copy.deepcopy(camera)
                if operation in {'authoring.edit', 'authoring.step', 'authoring.observe', 'authoring.review',
                                 'authoring.advance', 'authoring.pause', 'authoring.continue'}:
                    args.setdefault('base_revision', owner['base_revision'])
                    args.setdefault('expected_checkpoint', owner['checkpoint_id'])
                    args.setdefault('action_id', command['id'])
            response['actions'] = [action]
    print(json.dumps(response))


if len(sys.argv) > 1 and sys.argv[1] == '_host':
    host_bridge(sys.argv[2])
    raise SystemExit


from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {'width': 384, 'height': 384, 'spp': 64, 'batch_spp': 16, 'denoise': True}


def state(service, output):
    task = service.call('task.status', {'task_id': load(output / 'task.json')['id']})
    loop = service.call('verification.status', {'loop_id': task['verification_loop']['loop_id']})
    return task, loop


def review_recheck_failures(loop):
    # Accepted ancestors can retain historical blockers awaiting the final
    # dependency recheck. Only failures still requiring repair are actionable.
    failures = [identity for identity in loop['current_blockers']
                if loop['failures'][identity]['requires_repair']]
    causes = {loop['failures'][identity]['earliest_unresolved_gate'] for identity in failures}
    if causes != {'visual_review'}:
        raise ValueError('Review-index recheck requires actionable visual-review failures and no actionable upstream failure')
    return failures


def host_call(service, output, operation, arguments=None):
    identity = uuid.uuid4().hex
    command = {'id': identity, 'action': {'operation': operation, 'arguments': arguments or {}}}
    write(output / 'host' / 'command.json', command)
    write(output / 'actions' / (identity + '.request.json'), command)
    task_id = load(output / 'task.json')['id']
    run = service.call('task.continue', {'task_id': task_id, 'new_budget': True,
                                      'max_turns': 1, 'max_elapsed_seconds': 1800})
    write(output / 'actions' / (identity + '.continuation.json'), run)
    turns = run.get('turns', [])
    answers = turns[-1].get('execution_results', []) if turns else []
    if run['status'] in {'failed', 'requires_reconciliation', 'owner_stopped'} or not answers:
        raise RuntimeError('The actual owned host action did not complete: ' + json.dumps(run))
    answer = answers[-1]
    if 'result' in answer:
        result = answer['result']
    elif 'result_handle' in answer:
        reference = answer['result_handle']
        if file_sha256(reference['path']) != reference['sha256']:
            raise ValueError('Retained host action output changed')
        result = load(reference['path'])
    elif operation == 'task.run':
        result = service.call('task.status', {'task_id': task_id})
    else:
        raise ValueError('Owned host action returned no exact result')
    write(output / 'actions' / (identity + '.result.json'), result)
    context = load(output / 'host' / (identity + '.context.json'))
    write(output / 'last-host-context.json', context)
    write(output / 'last-result.json', result)
    return result


def snapshot(service, output, label):
    task, loop = state(service, output)
    source = service.store.snapshot()
    meshes = {}
    for entity in source['entities']:
        geometry = entity.get('geometry', {})
        records = geometry.get('parts') or [geometry]
        for index, geometry in enumerate(records):
            if geometry.get('path'):
                meshes[entity['id'] + ':' + str(index)] = {
                    'path': geometry['path'], 'sha256': file_sha256(service.store.resolve(geometry['path']))}
    value = {'task_id': task['id'], 'task_status': task['status'], 'loop_status': loop['status'],
             'current_gate': loop['current_gate'], 'original_contract_hash': loop['contract_hash'],
             'current_blockers': loop['current_blockers'], 'source_revision': source['revision'],
             'meshes': meshes, 'source': source, 'implementation_hash': implementation_hash()}
    write(output / (label + '.json'), value)
    return {key: value[key] for key in ('task_id', 'task_status', 'loop_status', 'current_gate',
                                      'source_revision', 'original_contract_hash')}


def setup(output, spec_path):
    output.mkdir(parents=True, exist_ok=False)
    (output / 'host').mkdir()
    (output / 'actions').mkdir()
    spec = load(spec_path)
    shutil.copy2(spec_path, output / 'asset-spec.json')
    intent = ('Create an editable ' + spec.get('name', 'structured asset') + ' from its declared structured parts; preserve intermediate edits, '
              'inspect the staged native geometry, retain the specified materials, and deliver independently '
              'verified GLB and portable project outputs after reviewing all required views.')
    parts = [spec['prefix'] + '-' + part['id'] for part in spec['parts']]
    service = StudioService(ProjectStore.create(output / 'project'))
    try:
        task = service.call('task.create', {'intent': intent, 'profile': 'procedural', 'args': spec,
            'goal': {'required_parts': parts, 'observation_settings': SETTINGS}})
        write(output / 'task.json', task)
        write(output / 'qualification-contract.json', {
            'schema': 'imaginery.asset-production-qualification.v051',
            'goal_id': 'IS-MASTER-2026-11-22-R1', 'intent': intent,
            'asset_spec_sha256': file_sha256(output / 'asset-spec.json'),
            'implementation_hash': implementation_hash(), 'settings': SETTINGS,
            'original_production_contract': task['production_contract'],
            'review_policy': 'Only separately supplied actual image observations may be submitted. No review is synthesized by this harness.',
            'scope': 'Complete ordinary TaskDriver production, its retained authoring session, real native observations and real consumers.'})
        configured = service.call('task.configure_host', {
            'profile': 'owner_configured_local_process',
            'argv': [sys.executable, str(Path(__file__).resolve()), '_host', str(output / 'host')],
            'adapter_id': 'actual-host-action-bridge', 'auto_continue': False,
            'max_context_bytes': 1000000, 'max_output_bytes': 256000, 'timeout_seconds': 15})
        write(output / 'host-configuration.json', configured)
        result = host_call(service, output, 'task.run', {'workers': 1, 'max_steps': 16})
        snapshot(service, output, 'setup-source')
        return {'status': result['status'], 'task_id': task['id'], 'implementation_hash': implementation_hash()}
    finally:
        service.manager.close()


def execute(output, action, request_path=None):
    contract = load(output / 'qualification-contract.json')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Keep this attempt: application implementation changed; start a fresh input basis')
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        if action == 'run':
            result = host_call(service, output, 'task.run', {'workers': 1, 'max_steps': 16})
        elif action == 'observe':
            result = host_call(service, output, 'authoring.observe', {'settings': SETTINGS, 'timeout_seconds': 300})
            image = result.get('image_path') or (result.get('observation') or {}).get('image_path')
            if image:
                name = 'stage-' + str(result.get('stage', 'current')).replace(':', '-') + '-' + result['checkpoint_id'][:8] + '.png'
                shutil.copy2(image, output / name)
                write(output / 'last-observation.json', {'image': str(output / name), 'sha256': file_sha256(output / name), 'result': result})
        elif action == 'dispatch':
            request = load(request_path)
            if set(request) != {'operation', 'arguments'}:
                raise ValueError('Dispatch needs exactly one ordinary operation and arguments')
            result = host_call(service, output, request['operation'], request['arguments'])
        elif action == 'review-stage':
            request = load(request_path)
            if not request.get('reviewer') or not request.get('notes') or not request.get('observation_ids'):
                raise ValueError('Supply the actual reviewed observation IDs, identified reviewer and descriptive notes')
            result = host_call(service, output, 'authoring.review', request)
        elif action == 'review-final':
            request = load(request_path)
            result = host_call(service, output, 'production.record_review', request)
        elif action == 'review-context':
            result = host_call(service, output, 'production.review_context', {'limit': 16})
            write(output / 'current-review-context.json', result)
        elif action == 'recheck-reviews':
            task, loop = state(service, output)
            current = service.call('production.review_request')
            failures = review_recheck_failures(loop)
            result = host_call(service, output, 'verification.repair', {
                'failure_ids': failures, 'cause_gate_ids': ['visual_review'],
                'changed_dependencies': [{'path': current['manifest_path'], 'sha256': file_sha256(current['manifest_path'])}],
                'rationale': 'The identified host reviewers inspected the actual retained native views; rerun every original review check.'})
        elif action == 'status':
            task, loop = state(service, output)
            result = {'task': task, 'loop': loop}
        else:
            raise ValueError(action)
        write(output / ('last-' + action + '.json'), result)
        summary = snapshot(service, output, 'current-source')
        return {**summary, 'action': action, 'result_path': str(output / ('last-' + action + '.json')),
                'image_path': result.get('image_path') if isinstance(result, dict) else None,
                'review_context': str(output / 'current-review-context.json') if action == 'review-context' else None}
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'run', 'observe', 'dispatch', 'review-stage',
                                         'review-final', 'review-context', 'recheck-reviews', 'status'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--spec', type=Path, default=ROOT / 'examples/structured_assets/bench_vise.json')
    parser.add_argument('--request', type=Path)
    args = parser.parse_args()
    if args.action in {'dispatch', 'review-stage', 'review-final'} and args.request is None:
        parser.error('This action requires an explicit --request file')
    result = setup(args.output.resolve(), args.spec.resolve()) if args.action == 'setup' else execute(
        args.output.resolve(), args.action, args.request)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

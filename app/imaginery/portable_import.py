"""Editable import owns a fresh assessment; origin delivery proof is not copied.

The original goal, criteria and complete check contract remain immutable source
provenance. Native source authoring is replaced by reading the imported source.
Observation, review and consumer producers still execute normally. Explicit
owner operation obligations are never reclassified as inferred construction.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import uuid

from .provenance import file_sha256, PATH_KEYS, PATH_COLLECTIONS
from .store import atomic_json, digest
from .verification_loop import VerificationLoop, validate_contract

SCHEMA = 'imaginery.portable-origin/1'
AUTHORING = {
    'mesh.create', 'entity.add', 'entity.update', 'entity.remove', 'entity.duplicate',
    'material.add', 'material.update', 'light.add', 'light.update', 'camera.set',
    'source.replace', 'source.merge', 'reconstruction.from_images', 'reconstruction.from_video',
    'reconstruction.portrait', 'reconstruction.visual_hull', 'reconstruction.triangulate',
}
REPLAY_PRODUCERS = {'scene.read', 'workflow.observe', 'production.review_request',
                    'production.export_candidate', 'recording.stop'}
ARG_PATHS = set(PATH_KEYS) | {'output_path', 'receipt_path', 'mask', 'depth', 'image', 'video'}


def capture_origin(store):
    """Retain the exact original obligations, never manufacture their acceptance."""
    source = store.snapshot()
    workflow = copy.deepcopy(source.get('workflow', {}))
    binding = workflow.get('goal', {}).get('verification_loop')
    if not binding:
        return None
    contract_path = store.project_dir / 'history' / 'verification_loops' / binding['loop_id'] / 'contract.json'
    if not contract_path.is_file():
        raise ValueError('A bound editable archive needs its original verification contract')
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    if digest(contract) != binding['contract_hash']:
        raise ValueError('Original portable verification contract identity changed')
    return {'schema': SCHEMA, 'project_id': source['id'], 'source_root': str(store.project_dir),
            'source_revision': source['revision'], 'source_sha256': digest(source),
            'workflow': workflow, 'contract': contract, 'contract_hash': digest(contract),
            'original_acceptance': 'NOT_TRANSFERRED',
            'scope': 'Original obligations and lineage only; source delivery acceptance remains owned by its original runtime'}


def _rewrite(value, old_root, new_root, path_map, unresolved, key=None):
    if isinstance(value, dict):
        return {name: _rewrite(item, old_root, new_root, path_map, unresolved, name) for name, item in value.items()}
    if isinstance(value, list):
        return [_rewrite(item, old_root, new_root, path_map, unresolved, key) for item in value]
    if isinstance(value, str) and key in ARG_PATHS | set(PATH_COLLECTIONS):
        if value in path_map:
            return str(new_root / path_map[value])
        path = Path(value)
        if path.is_absolute():
            unresolved.append({'kind': 'original_input_not_retained', 'path': value})
    return value


def _result_gates(value):
    if isinstance(value, dict):
        if set(value) == {'$result'}:
            yield value['$result'].split('.', 1)[0]
        else:
            for item in value.values():
                yield from _result_gates(item)
    elif isinstance(value, list):
        for item in value:
            yield from _result_gates(item)


def derive_assessment(origin, root):
    """Preserve every predicate; only change source-authoring ownership."""
    original = origin['contract']
    plan = copy.deepcopy(original)
    plan['source_goal_ref'] = 'portable-origin:' + digest(origin) + '#original-obligations'
    lineage, replaced, unresolved = [], set(), []
    path_map = copy.deepcopy(origin.get('relocation', {}).get('path_map', {}))
    for source, target in path_map.items():
        path = Path(target)
        if not Path(source).is_absolute() or path.is_absolute() or '..' in path.parts or '\\' in target:
            raise ValueError('Origin path map must retain contained relative closure destinations')
    review_path = str(Path(origin['source_root']) / 'history' / 'production_reviews' / 'index.json')
    for gate in plan['gates']:
        for spec in gate['work'] + gate['checks']:
            if spec['operation'] in {'production.inspect_review', 'production.review_request'}:
                if review_path in spec.get('dependencies', []) or review_path in gate.get('dependencies', []):
                    path_map[review_path] = 'history/production_reviews/index.json'
    for gate in plan['gates']:
        authored = [spec for spec in gate['work'] if spec['operation'] in AUTHORING]
        unknown = [spec['operation'] for spec in gate['work']
                   if spec['operation'] not in AUTHORING | REPLAY_PRODUCERS]
        if unknown:
            unresolved.append({'kind': 'producer_replay_unavailable', 'gate_id': gate['id'], 'operations': unknown})
        if authored:
            if len(authored) != len(gate['work']):
                unresolved.append({'kind': 'mixed_authoring_runtime_gate', 'gate_id': gate['id']})
                continue
            replaced.add(gate['id'])
            origin_gate = next(row for row in original['gates'] if row['id'] == gate['id'])
            lineage.append({'gate_id': gate['id'], 'original_operations': [spec['operation'] for spec in gate['work']],
                            'original_work_sha256': digest(origin_gate['work']),
                            'derived_operation': 'scene.read',
                            'reason': 'Reassess the current imported source without replaying construction over edits'})
            gate['work'] = [{'operation': 'scene.read', 'args': {'scope': 'full'}, 'reads': ['$source'], 'effects': []}]
            gate['effects'] = []
        if 'dependencies' in gate:
            gate['dependencies'] = _rewrite(gate['dependencies'], Path(origin['source_root']), Path(root), path_map, unresolved, 'dependencies')
        for spec in gate['work'] + gate['checks']:
            spec['args'] = _rewrite(spec.get('args', {}), Path(origin['source_root']), Path(root), path_map, unresolved)
            if 'dependencies' in spec:
                spec['dependencies'] = _rewrite(spec['dependencies'], Path(origin['source_root']), Path(root), path_map, unresolved, 'dependencies')
    for spec in plan['final_checks']:
        spec['args'] = _rewrite(spec.get('args', {}), Path(origin['source_root']), Path(root), path_map, unresolved)
        if 'dependencies' in spec:
            spec['dependencies'] = _rewrite(spec['dependencies'], Path(origin['source_root']), Path(root), path_map, unresolved, 'dependencies')
    for gate in plan['gates']:
        for spec in gate['work'] + gate['checks']:
            unsupported = set(_result_gates(spec.get('args', {}))) & replaced
            if unsupported:
                unresolved.append({'kind': 'authoring_result_cannot_be_transferred', 'gate_id': gate['id'],
                                   'check_id': spec.get('id'), 'producer_gate_ids': sorted(unsupported)})
    for spec in plan['final_checks']:
        unsupported = set(_result_gates(spec.get('args', {}))) & replaced
        if unsupported:
            unresolved.append({'kind': 'authoring_result_cannot_be_transferred', 'check_id': spec['id'],
                               'producer_gate_ids': sorted(unsupported)})
    goal = origin['workflow'].get('goal', {})
    required = list(goal.get('required_operations', []))
    if 'owner_required_operations' in goal and 'inferred_required_operations' in goal:
        owner = list(goal['owner_required_operations'])
        inferred = list(goal['inferred_required_operations'])
        if not set(required) == set(owner) | set(inferred):
            unresolved.append({'kind': 'operation_lineage_incomplete'})
    else:
        owner, inferred = required, []
    mapped = ['scene.read' if operation in AUTHORING else operation for operation in inferred]
    active_operations = list(dict.fromkeys(owner + mapped))
    operation_lineage = [{'original_operation': operation,
                          'derived_operation': 'scene.read' if operation in AUTHORING else operation,
                          'authority': 'inferred_plan'} for operation in inferred]
    if not any('file' in assertion for spec in original['final_checks'] for assertion in spec['assertions']):
        unresolved.append({'kind': 'final_artifact_witness_missing',
                           'message': 'Imported publication needs an actual final consumer file witness'})
    check_ids = {spec['id'] for gate in plan['gates'] for spec in gate['checks']}
    check_ids.update(spec['id'] for spec in plan['final_checks'])
    goal_check_id = 'portable.final.original_goal'
    while goal_check_id in check_ids:
        goal_check_id += '_current'
    # The owner-goal predicate belongs at FINAL: a late missing owner operation
    # must trace the whole causal history rather than become a local tail retry.
    plan['final_checks'].append({'id': goal_check_id, 'operation': 'workflow.check',
        'args': {'observe': False}, 'reads': ['$source'],
        'requirement_ids': [row['id'] for row in plan['requirements']],
        'assertions': [{'path': 'status', 'equals': 'accepted'}]})
    return validate_contract(plan), {'authoring': lineage, 'operations': operation_lineage,
                                    'owner_required_operations': owner, 'inferred_required_operations': list(dict.fromkeys(mapped)),
                                    'active_required_operations': active_operations, 'unresolved': unresolved,
                                    'publication_blockers': [{'kind': 'owner_execution_not_reestablished', 'operation': operation}
                                                             for operation in owner if operation in AUTHORING]}


def adopt(service):
    """One-time ownership transition using the ordinary goal and loop engines."""
    store = service.store
    store.refresh()
    marker = store.source.get('workflow', {}).get('goal', {}).get('portable_import')
    if not marker or marker.get('state') not in {'pending', 'derived'}:
        return None
    origin_path = store.resolve(marker['origin_path'])
    if file_sha256(origin_path) != marker['origin_sha256']:
        raise ValueError('Portable origin obligation bytes changed')
    origin = json.loads(origin_path.read_text(encoding='utf-8'))
    if origin.get('schema') != SCHEMA or digest(origin['contract']) != origin['contract_hash']:
        raise ValueError('Portable origin contract is not intact')
    contract, lineage = derive_assessment(origin, store.project_dir)
    if lineage['unresolved']:
        return {'status': 'incomplete', 'original_acceptance': 'NOT_TRANSFERRED', 'lineage': lineage}
    loop_id = (store.source['workflow']['goal']['verification_loop']['loop_id']
               if marker.get('state') == 'derived' else uuid.uuid4().hex)
    binding = {'loop_id': loop_id, 'contract_hash': digest(contract)}
    unresolved = []
    goal = _rewrite(copy.deepcopy(origin['workflow'].get('goal', {})), Path(origin['source_root']),
                    store.project_dir, origin.get('relocation', {}).get('path_map', {}), unresolved)
    criteria = _rewrite(copy.deepcopy(origin['workflow'].get('criteria', [])), Path(origin['source_root']),
                        store.project_dir, origin.get('relocation', {}).get('path_map', {}), unresolved)
    if unresolved:
        return {'status': 'incomplete', 'original_acceptance': 'NOT_TRANSFERRED', 'unresolved': unresolved}
    goal.update(verification_loop=binding,
                verify_exported_artifacts=True,
                required_operations=lineage['active_required_operations'],
                owner_required_operations=lineage['owner_required_operations'],
                inferred_required_operations=lineage['inferred_required_operations'],
                portable_import={**copy.deepcopy(marker), 'state': 'derived',
                                 'origin_goal_id': origin['workflow'].get('goal_id'),
                                 'origin_loop': origin['workflow']['goal']['verification_loop'],
                                 'original_acceptance': 'NOT_TRANSFERRED', 'lineage_sha256': digest(lineage)})
    # The new goal already points at a not-yet-complete owned loop. There is no
    # intermediate goal that can publish merely because the old binding vanished.
    if marker.get('state') == 'pending':
        from .workflow import _owned_operation_lineage
        with _owned_operation_lineage(goal['owner_required_operations'], goal['inferred_required_operations']):
            service.call('workflow.configure', {'new_goal': True, 'goal': goal, 'criteria': criteria})
    elif (store.source['workflow']['goal'].get('verification_loop') != binding or
          marker.get('lineage_sha256') != digest(lineage)):
        raise ValueError('Reserved portable assessment ownership changed')
    from .production_review import _folder
    _folder(store)  # Establish the real empty local review-index input.
    folder = store.project_dir / 'history' / 'portable_imports'
    folder.mkdir(exist_ok=True)
    record = {'schema': SCHEMA, 'origin': copy.deepcopy(marker), 'origin_goal_id': origin['workflow'].get('goal_id'),
              'derived_goal_id': store.source['workflow']['goal_id'], 'derived_loop': binding,
              'lineage': lineage, 'original_acceptance': 'NOT_TRANSFERRED'}
    atomic_json(folder / (loop_id + '.json'), record)
    controller = VerificationLoop(service)
    if not any((controller._folder(loop_id) / 'events').glob('*.json')):
        controller.create(contract, _owned_loop_id=loop_id)
    state = controller.status({'loop_id': loop_id})
    return {'status': state['status'], 'binding': binding, 'lineage': lineage,
            'original_acceptance': 'NOT_TRANSFERRED', 'publication_ready': False,
            'publication_blockers': lineage['publication_blockers']}

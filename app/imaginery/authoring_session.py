"""Persistent authoring over the ordinary editable project and native frames.

The session owns publication of staged proposals, not another scene. A producer
checkpoint is private until the ordinary Store transaction has accepted it.
An observed, explicitly reviewed checkpoint grants only one producer advance.
Final product acceptance remains owned by the original workflow checks.
"""
from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
import re
import time
import uuid

from .file_lock import exclusive_file_lock
from .provenance import file_sha256, freeze_source, source_basis, verify_retained
from .store import RevisionConflict, atomic_json, digest, merge_dict, validate_source

SCHEMA = 'imaginery.authoring-session.v051'
MAX_IMAGE_PAGE = 12000


class AuthoringRelationViolation(ValueError):
    """A measured candidate violates the session's retained spatial contract."""
    def __init__(self, report):
        self.report = copy.deepcopy(report)
        checks = [str(row.get('id', '?')) for row in report.get('checks', []) if row.get('status') != 'pass']
        super().__init__('Authoring spatial relations did not pass: ' + ', '.join(checks))


def _identity(value, label='identity'):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value):
        raise ValueError('Invalid authoring ' + label)
    return value


def _revision(value):
    if type(value) is not int or value < 0:
        raise ValueError('Authoring requires a nonnegative integer base_revision')
    return value


def _strings(value, label):
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value) or len(set(value)) != len(value):
        raise ValueError(label + ' must be a list of unique nonempty strings')
    return value


def _goal(source):
    workflow = source.get('workflow', {})
    return {'goal': workflow.get('goal'), 'criteria': workflow.get('criteria')}


def _field(source, pointer):
    if not isinstance(pointer, str) or not pointer.startswith('/') or pointer == '/':
        raise ValueError('Protected fields require an explicit JSON pointer')
    value = source
    for token in pointer[1:].split('/'):
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict):
            if token not in value:
                raise ValueError('Protected field does not exist: ' + pointer)
            value = value[token]
        elif isinstance(value, list):
            matches = [row for row in value if isinstance(row, dict) and row.get('id') == token]
            if len(matches) == 1:
                value = matches[0]
            elif token.isdecimal() and int(token) < len(value):
                value = value[int(token)]
            else:
                raise ValueError('Protected field needs a stable existing item: ' + pointer)
        else:
            raise ValueError('Protected field is not traversable: ' + pointer)
    return value


def _has_geometry(source, owned):
    # Visibility is an authored choice, not a way to skip the next review.
    return any(entity['id'] in owned for entity in source.get('entities', []))


def _provider():
    from . import portrait_progress
    return portrait_progress


def _session_provider(state):
    if state['provider'] == 'procedural':
        from . import procedural_progress
        return procedural_progress
    return _provider()


def _bounded(value, depth=0):
    """A context summary points to retained data instead of copying full arrays."""
    if depth > 5:
        return {'retained_type': type(value).__name__, 'summary_truncated': True}
    if isinstance(value, dict):
        rows = list(value.items())
        result = {key: _bounded(item, depth + 1) for key, item in rows[:40]}
        if len(rows) > 40:
            result['omitted_keys'] = len(rows) - 40
        return result
    if isinstance(value, list):
        if len(value) > 32:
            return {'count': len(value), 'sample': [_bounded(item, depth + 1) for item in value[:8]], 'summary_truncated': True}
        return [_bounded(item, depth + 1) for item in value]
    return value[:1600] + '...' if isinstance(value, str) and len(value) > 1600 else value


def _observation_handle(row):
    keys = ('id', 'checkpoint_id', 'job_id', 'image_path', 'sha256', 'dimensions', 'camera')
    result = {key: copy.deepcopy(row[key]) for key in keys}
    result['image_sha256'] = row['sha256']
    result['read_operation'] = {'operation': 'authoring.read_image', 'arguments': {
        'session_id': row['session_id'], 'expected_checkpoint': row['checkpoint_id'],
        'observation_id': row['id']}}
    result['frame'] = {key: _bounded(row['frame'][key]) for key in
                       ('revision', 'current_revision', 'is_current', 'hit_semantics', 'pick', 'roi', 'roi_scale')
                       if key in row['frame']}
    return result


class AuthoringSession:
    def __init__(self, service):
        self.service = service
        self.store = service.store
        self.root = self.store.project_dir
        self.folder = self.root / 'history' / 'authoring'
        self.folder.mkdir(parents=True, exist_ok=True)

    def _folder(self, identity):
        folder = self.folder / _identity(identity, 'session identity')
        if not folder.is_dir():
            raise ValueError('Unknown authoring session')
        return folder

    def _save(self, state):
        state['updated_at'] = time.time()
        atomic_json(self._folder(state['id']) / 'session.json', state)

    def _load(self, identity):
        state = json.loads((self._folder(identity) / 'session.json').read_text(encoding='utf-8'))
        if state.get('schema') != SCHEMA or state.get('project_id') != self.store.snapshot()['id']:
            raise ValueError('Authoring session does not belong to this project')
        contract_hash = state.get('checkpoint', {}).get('relation_contract_hash')
        if contract_hash is not None and contract_hash != digest(state.get('spatial_relations', [])):
            raise ValueError('Authoring spatial relation contract changed after capture')
        producer_contract = state.get('checkpoint', {}).get('producer_contract_hash')
        if producer_contract is not None and producer_contract != self._producer_contract(state):
            raise ValueError('Authoring producer ownership or plan changed after capture')
        self.store.refresh()
        if state.get('pending'):
            self._recover(state)
        return state

    def _producer_contract(self, state):
        return digest({key: state.get(key) for key in
                       ('provider', 'producer_args', 'producer_plan', 'owned_entity_ids', 'owned_light_ids')})

    def _head_source(self, state):
        head = state['checkpoint']
        source = json.loads(Path(head['source_path']).read_text(encoding='utf-8'))
        if digest(source) != head['source_hash']:
            raise ValueError('Authoring checkpoint source changed')
        verify_retained(head['retained_manifest'])
        return source

    def _current(self, state):
        self.store.refresh()
        source = self.store.snapshot()
        basis = source_basis(source, self.root)
        return source, basis, basis['fingerprint'] == state['checkpoint']['basis']['fingerprint']

    def _guard(self, state, before, proposal, *, material_ids=()):
        if digest(_goal(proposal)) != state['original_goal_hash']:
            raise ValueError('Authoring cannot change the original workflow goal or checks')
        mutable = {'entities', 'lights', 'materials', 'camera', 'assets', 'references', 'reference_pipeline', 'revision', 'selection'}
        for key in set(before) | set(proposal):
            if key not in mutable and before.get(key) != proposal.get(key):
                raise ValueError('Authoring changed a protected source field: ' + key)
        owned = set(state['owned_entity_ids'])
        old = {entity['id']: entity for entity in before.get('entities', [])}
        new = {entity['id']: entity for entity in proposal.get('entities', [])}
        for identity in set(old) | set(new):
            if identity not in owned and old.get(identity) != new.get(identity):
                raise ValueError('Authoring changed an unrelated entity: ' + identity)
        old_lights = {light['id']: light for light in before.get('lights', [])}
        new_lights = {light['id']: light for light in proposal.get('lights', [])}
        for identity in set(old_lights) | set(new_lights):
            if identity not in state.get('owned_light_ids', []) and old_lights.get(identity) != new_lights.get(identity):
                raise ValueError('Authoring changed an unrelated light: ' + identity)
        # An unchanged child dictionary can still move through its edited parent.
        # Ownership protects the evaluated world transform and inherited visibility.
        from .physics import scene_transforms
        import numpy as np
        old_world, old_visible = scene_transforms(before)
        new_world, new_visible = scene_transforms(proposal)
        for identity in (set(old) & set(new)) - owned:
            if not np.array_equal(old_world[identity], new_world[identity]) or old_visible[identity] != new_visible[identity]:
                raise ValueError('Authoring changed an unrelated entity in world space: ' + identity)
        # A provider's receipt may name a pre-existing material for consumption;
        # naming it does not silently grant permission to rewrite that material.
        editable = set(state['editable_material_ids']) | (set(material_ids) - set(state['initial_material_ids']))
        for identity, material in before.get('materials', {}).items():
            if identity not in editable and material != proposal.get('materials', {}).get(identity):
                raise ValueError('Authoring changed an unrelated material: ' + identity)
        for pointer, original in state['protected_fields'].items():
            if digest(_field(proposal, pointer)) != original:
                raise ValueError('Authoring changed a protected field: ' + pointer)
        # Existing reference/asset records must survive a staged addition.
        for key in ('references', 'assets'):
            available = {digest(item) for item in proposal.get(key, [])}
            if any(digest(item) not in available for item in before.get(key, [])):
                raise ValueError('Authoring replaced an existing ' + key + ' record')
        validate_source(proposal)

    def _require(self, state, request, *, allow_changed=False):
        if request.get('expected_checkpoint') != state['checkpoint']['id']:
            raise RevisionConflict('Authoring checkpoint is stale')
        source, basis, matches = self._current(state)
        if _revision(request.get('base_revision')) != source['revision']:
            raise RevisionConflict('Authoring base_revision is stale')
        if digest(_goal(source)) != state['original_goal_hash']:
            raise RevisionConflict('Original authoring goal or checks changed')
        if not matches and not allow_changed:
            raise RevisionConflict('Current source or asset bytes differ from the authoring checkpoint; adopt the current edit explicitly')
        return source, basis

    def _action(self, state, request, operation):
        action_id = _identity(request.get('action_id'), 'action identity')
        request_hash = digest({'operation': operation, 'request': request})
        previous = state['actions'].get(action_id)
        if previous:
            if previous['request_hash'] != request_hash:
                raise ValueError('Authoring action identity was reused with a different request')
            result = json.loads(Path(previous['response_path']).read_text(encoding='utf-8'))
            return action_id, request_hash, {**result, 'replayed': True}
        return action_id, request_hash, None

    def _remember(self, state, action_id, request_hash, result):
        path = self._folder(state['id']) / ('action-' + action_id + '.json')
        atomic_json(path, result)
        state['actions'][action_id] = {'request_hash': request_hash, 'response_path': str(path)}
        if state.get('pending', {}).get('action_id') == action_id:
            state.pop('pending')
        self._save(state)
        return result

    def _checkpoint(self, state, source, producer, action_id, *, spatial_report=None):
        identity = uuid.uuid4().hex
        folder = self._folder(state['id']) / 'checkpoints' / identity
        retained = freeze_source(source, self.root, folder / 'retained')
        source_path = folder / 'source.json'
        atomic_json(source_path, source)
        atomic_json(folder / 'retained-source.json', retained['source'])
        return {'id': identity, 'parent_id': state.get('checkpoint', {}).get('id'),
                'source_path': str(source_path), 'source_hash': digest(source),
                'revision': source['revision'], 'basis': retained['basis'],
                'retained_manifest': retained['manifest_path'], 'action_id': action_id,
                'relation_contract_hash': digest(state.get('spatial_relations', [])),
                'producer_contract_hash': self._producer_contract(state),
                'spatial_report': copy.deepcopy(spatial_report),
                'producer': copy.deepcopy(producer), 'created_at': time.time()}

    def _publish(self, state, head, protected_fields=None):
        state['checkpoint'] = head
        if protected_fields is not None:
            state['protected_fields'] = protected_fields
        state['producer'] = copy.deepcopy(head['producer'])
        created_materials = [identity for identity in head['producer'].get('material_ids', [])
                             if identity not in state['initial_material_ids']]
        state['editable_material_ids'] = list(dict.fromkeys(state['editable_material_ids'] + created_materials))
        state['observations'] = []
        state['review'] = None
        state.pop('stage_error', None)
        # Keep a prepared transaction until its action response and ledger are
        # durable. Recovery then also covers a crash after head publication.
        source = self._head_source(state)
        state['status'] = 'needs_observation' if _has_geometry(source, state['owned_entity_ids']) else 'ready_to_advance'
        self._save(state)

    def _commit(self, state, before, proposal, producer, action_id, request_hash, *, protected_fields=None, adopt=False, before_basis=None):
        proposal = copy.deepcopy(proposal)
        from .bindings import resolve_opening_bindings
        resolve_opening_bindings(proposal)
        self._guard(state, before, proposal, material_ids=producer.get('material_ids', []))
        from .authoring_relations import evaluate_relations
        # Later declared chunks may own a relation endpoint that has not been
        # built yet. Defer only those first-time writes, never deleted earlier
        # geometry or a missing output from an executed chunk. Completed
        # producers must measure the entire original relation contract.
        future_entities = set()
        if state['provider'] == 'procedural' and not producer.get('complete'):
            present_before = {entity['id'] for entity in before.get('entities', [])}
            future_entities = {
                identity for chunk in producer.get('chunks', [])
                if chunk.get('status') == 'dirty' and 'not_built' in chunk.get('dirty_reasons', [])
                for identity in chunk.get('writes', [])
            } & set(state['owned_entity_ids']) - present_before
        spatial_report = evaluate_relations(proposal, self.root, state.get('spatial_relations', []),
                                            previous=state['checkpoint'].get('spatial_report'),
                                            defer_missing_owned=future_entities)
        if spatial_report['status'] != 'pass' and not (future_entities and spatial_report['status'] == 'deferred'):
            raise AuthoringRelationViolation(spatial_report)
        self.store.refresh()
        expected_basis = before_basis or state['checkpoint']['basis']
        if source_basis(self.store.snapshot(), self.root)['fingerprint'] != expected_basis['fingerprint']:
            raise RevisionConflict('Source or assets changed during the authoring stage')
        changed = digest(proposal) != digest(before) and not adopt
        candidate = copy.deepcopy(proposal)
        candidate['revision'] = before['revision'] + int(changed)
        head = self._checkpoint(state, candidate, producer, action_id, spatial_report=spatial_report)
        self.store.refresh()
        if source_basis(self.store.snapshot(), self.root)['fingerprint'] != expected_basis['fingerprint']:
            raise RevisionConflict('Source or assets changed while retaining the authoring checkpoint')
        marker = 'authoring:' + state['id'] + ':' + action_id
        state['pending'] = {'phase': 'prepared', 'action_id': action_id, 'request_hash': request_hash,
                            'marker': marker, 'commit_required': changed,
                            'head': head, 'protected_fields': protected_fields,
                            'base_revision': before['revision']}
        self._save(state)
        if changed:
            self.store.execute('source.replace', {'source': proposal, 'script': marker}, before['revision'])
        self._publish(state, head, protected_fields)

    def _recover(self, state):
        pending = state['pending']
        if pending.get('phase') == 'prepared':
            head = pending['head']
            committed = not pending['commit_required']
            if not committed:
                journal = self.root / 'history' / 'journal.ndjson'
                if journal.is_file():
                    for line in journal.read_text(encoding='utf-8').splitlines():
                        try:
                            event = json.loads(line)
                        except ValueError:
                            break
                        if event.get('args', {}).get('script') == pending['marker'] and event.get('state_hash') == head['source_hash']:
                            committed = True
            if committed:
                self._publish(state, head, pending.get('protected_fields'))
                result = self._response(state)
                self._remember(state, pending['action_id'], pending['request_hash'], {**result, 'recovered': True})
                return
        # An interrupted pure stage has no published source or session head.
        state.pop('pending', None)
        state['status'] = 'stage_failed'
        state['stage_error'] = {'type': 'InterruptedStage', 'message': 'The interrupted stage has no committed checkpoint; current source remains authoritative.'}
        self._remember(state, pending['action_id'], pending['request_hash'], self._response(state))

    def _response(self, state, **extra):
        source, basis, matches = self._current(state)
        status = ('paused' if state.get('paused') else state['status']) if matches else 'requires_adoption'
        geometry = _has_geometry(source, state['owned_entity_ids'])
        review = state.get('review')
        can_advance = (matches and not state.get('paused') and state['provider'] != 'manual' and not state['producer'].get('complete') and
                       (not geometry or bool(review and review.get('decision') == 'advance' and
                        not review.get('consumed_by') and review.get('checkpoint_id') == state['checkpoint']['id'])))
        pending = []
        if not matches:
            pending.append({'operation': 'authoring.edit', 'arguments': {'adopt_current': True}})
        elif state.get('paused'):
            pending.append({'operation': 'authoring.continue'})
        elif status == 'needs_observation':
            pending.append({'operation': 'authoring.observe'})
        elif status in {'needs_review', 'needs_revision', 'stage_failed'} and geometry:
            pending.extend([{'operation': 'authoring.edit'}, {'operation': 'authoring.review'}])
        elif status == 'ready_to_advance' and not state['producer'].get('complete') and state['provider'] != 'manual':
            pending.append({'operation': 'authoring.advance'})
        head = state['checkpoint']
        checkpoint = {key: copy.deepcopy(head[key]) for key in
                      ('id', 'parent_id', 'source_path', 'source_hash', 'revision', 'basis', 'retained_manifest', 'action_id', 'created_at')}
        checkpoint['relation_contract_hash'] = head.get('relation_contract_hash', digest(state.get('spatial_relations', [])))
        entities = []
        for entity in source['entities']:
            if entity['id'] not in state['owned_entity_ids']:
                continue
            row = {key: copy.deepcopy(entity.get(key)) for key in ('id', 'kind', 'position', 'rotation', 'scale', 'material', 'visible', 'parent')}
            geometry_record = entity.get('geometry', {})
            parts = geometry_record.get('parts') if geometry_record.get('render_parts') is not False and geometry_record.get('parts') else [geometry_record]
            row['parts'] = [{key: part.get(key) for key in ('id', 'path', 'bounds', 'material') if key in part} for part in parts]
            entities.append(row)
        return {'schema': SCHEMA, 'session_id': state['id'], 'status': status,
                'base_revision': source['revision'], 'checkpoint_id': state['checkpoint']['id'],
                'stage': state['producer'].get('stage'), 'next_stage': state['producer'].get('next_stage'),
                'can_advance': can_advance, 'has_geometry': geometry,
                'needs_observation': matches and status == 'needs_observation',
                'expected_checkpoint': state['checkpoint']['id'], 'checkpoint': checkpoint,
                'current': {'revision': source['revision'], 'basis': basis, 'matches_checkpoint': matches,
                            'project_path': str(self.root / 'project.json'), 'entities': entities,
                            'entity_count': len(source['entities']), 'camera': copy.deepcopy(source['camera'])},
                'producer': _bounded(state['producer']), 'producer_complete': bool(state['producer'].get('complete')),
                'spatial_relations': copy.deepcopy(state.get('spatial_relations', [])),
                'spatial_report': copy.deepcopy(head.get('spatial_report')),
                'spatial_report_current': matches and head.get('spatial_report') is not None,
                'owned_entity_ids': state['owned_entity_ids'], 'owned_light_ids': state.get('owned_light_ids', []),
                'editable_material_ids': state['editable_material_ids'],
                'paused': bool(state.get('paused')), 'pause_reason': state.get('pause_reason'),
                'protected_fields': list(state['protected_fields']), 'observations': [_observation_handle(row) for row in state['observations'][-16:]],
                'observation_count': len(state['observations']),
                'review': copy.deepcopy(state.get('review')), 'stage_error': copy.deepcopy(state.get('stage_error')),
                'last_error': copy.deepcopy(state.get('stage_error')),
                'pending_controls': pending, 'goal_status': 'not_assessed',
                'scope': 'Editable intermediate project; producer completion does not accept the original product goal.', **extra}

    def create(self, request):
        request = copy.deepcopy(request)
        action_id = _identity(request.get('action_id'), 'action identity')
        request_hash = digest(request)
        index = self.folder / ('create-' + digest(action_id) + '.json')
        with exclusive_file_lock(self.folder / 'create.lock'):
            if index.is_file():
                previous = json.loads(index.read_text(encoding='utf-8'))
                if previous['request_hash'] != request_hash:
                    raise ValueError('Authoring creation identity was reused')
                return self.read({'session_id': previous['session_id']})
            self.store.refresh()
            source = self.store.snapshot()
            initial_basis = source_basis(source, self.root)
            if _revision(request.get('base_revision')) != source['revision']:
                raise RevisionConflict('Authoring creation base_revision is stale')
            provider = request.get('producer', 'manual')
            if provider not in {'manual', 'portrait', 'procedural'}:
                raise ValueError('Unsupported staged authoring provider')
            args = copy.deepcopy(request.get('producer_args', {}))
            if not isinstance(args, dict):
                raise ValueError('producer_args must be an object')
            plan = None
            if provider == 'procedural':
                from .procedural_progress import prepare_plan
                plan = prepare_plan(args, source)
            default_owned = plan['owned_entity_ids'] if plan else [args.get('entity_id', 'reconstructed_portrait')] if provider == 'portrait' else []
            owned = _strings(request.get('owned_entity_ids', default_owned), 'owned_entity_ids')
            owned_lights = _strings(request.get('owned_light_ids', plan['owned_light_ids'] if plan else []), 'owned_light_ids')
            if not owned:
                raise ValueError('Authoring needs explicit owned_entity_ids')
            if set(owned) & set(owned_lights):
                raise ValueError('Authoring entity and light ownership must be disjoint')
            if plan and (set(owned) != set(plan['owned_entity_ids']) or set(owned_lights) != set(plan['owned_light_ids'])):
                raise ValueError('Authoring ownership must match every target in the procedural plan')
            from .authoring_relations import validate_relations, evaluate_relations
            relation_rows = copy.deepcopy(request.get('spatial_relations', (plan or {}).get('initial_relations', [])))
            if not isinstance(relation_rows, list):
                raise ValueError('spatial_relations must be a list')
            future = owned if provider == 'procedural' else ()
            relations = validate_relations(relation_rows, source, future_entity_ids=future)
            spatial_report = evaluate_relations(source, self.root, relations,
                                                defer_missing_owned=future if not _has_geometry(source, owned) else ())
            editable = _strings(request.get('editable_material_ids', []), 'editable_material_ids')
            protected = {pointer: digest(_field(source, pointer)) for pointer in _strings(request.get('protected_fields', []), 'protected_fields')}
            identity = uuid.uuid4().hex
            (self.folder / identity).mkdir()
            state = {'schema': SCHEMA, 'id': identity, 'project_id': source['id'], 'provider': provider,
                     'producer_args': args, 'producer_plan': plan, 'original_goal_hash': digest(_goal(source)),
                     'owned_entity_ids': owned, 'owned_light_ids': owned_lights,
                     'editable_material_ids': editable, 'protected_fields': protected,
                     'initial_material_ids': list(source['materials']),
                     'spatial_relations': relations,
                     'actions': {}, 'observations': [], 'review': None, 'created_at': time.time(),
                     'status': 'ready_to_advance', 'producer': {'stage': 'manual', 'complete': False, 'material_ids': []}}
            # Readers and edits use this lock to distinguish abandoned work
            # from a live producer. Hold it before publishing any session state
            # so they cannot recover an in-flight creation as an interruption.
            with exclusive_file_lock(self._folder(identity) / 'session.lock'):
                state['checkpoint'] = self._checkpoint(state, source, state['producer'], action_id + '-initial',
                                                       spatial_report=spatial_report)
                self._save(state)
                atomic_json(index, {'session_id': identity, 'request_hash': request_hash})
                if provider in {'portrait', 'procedural'}:
                    state['pending'] = {'phase': 'running', 'action_id': action_id, 'request_hash': request_hash}
                    self._save(state)
                    try:
                        outcome = (_session_provider(state).begin(args, source, self.root, plan=plan)
                                   if provider == 'procedural' else _session_provider(state).begin(args, source, self.root))
                        producer = self._validate_producer(state, outcome)
                        self._commit(state, source, outcome['source'], producer, action_id, request_hash, before_basis=initial_basis)
                    except Exception as exc:
                        self._failure(state, exc)
                else:
                    self._publish(state, state['checkpoint'])
                return self._remember(state, action_id, request_hash, self._response(state))

    def _validate_producer(self, state, outcome):
        if not isinstance(outcome, dict) or not isinstance(outcome.get('source'), dict) or not isinstance(outcome.get('result'), dict):
            raise ValueError('Staged provider must return a source proposal and retained metadata')
        producer = outcome['result']
        if set(producer.get('owned_entity_ids', [])) != set(state['owned_entity_ids']):
            raise ValueError('Staged producer changed source ownership')
        if set(producer.get('owned_light_ids', [])) != set(state.get('owned_light_ids', [])):
            raise ValueError('Staged producer changed light ownership')
        if type(producer.get('complete')) is not bool or not producer.get('checkpoint_id') or not producer.get('progress_id'):
            raise ValueError('Staged provider needs an immutable checkpoint identity')
        inspected = _session_provider(state).inspect(producer['progress_id'], self.root, checkpoint_id=producer['checkpoint_id'])
        if digest(inspected) != digest(producer):
            raise ValueError('Staged producer receipt differs from its immutable checkpoint')
        return producer

    def _failure(self, state, exc):
        # A prepared commit may already be durable if publication was interrupted.
        if state.get('pending', {}).get('phase') == 'prepared':
            self._recover(state)
            if state['status'] != 'stage_failed':
                return
        state.pop('pending', None)
        state['status'] = 'stage_failed'
        state['stage_error'] = {'type': type(exc).__name__, 'message': str(exc)}
        for key in ('progress_id', 'checkpoint_id', 'stage', 'failure_path'):
            value = getattr(exc, key, None)
            if isinstance(value, (str, int, float, bool)):
                state['stage_error'][key] = value
        self._save(state)

    def read(self, request):
        folder = self._folder(request['session_id'])
        with exclusive_file_lock(folder / 'session.lock'):
            state = self._load(request['session_id'])
            result = self._response(state)
            if request.get('geometry'):
                from .authoring_geometry import read_mesh_part
                result['geometry'] = read_mesh_part(self.store.snapshot(), self.root, **request['geometry'])
            return result

    def inspect(self, request):
        """Check the current producer boundary without accepting a product goal.

        Unlike read(), the disposition here describes these measured predicates
        only. A completed producer may still need native final views and human
        review, whose pending states remain in the ordinary authoring response.
        """
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            blockers = []

            def block(kind, message):
                blockers.append({'kind': kind, 'message': message})

            source, basis, matches = self.store.snapshot(), None, False
            try:
                source, basis, matches = self._current(state)
            except (ValueError, OSError) as exc:
                block('source_basis_unreadable', str(exc))
            producer = state['producer']
            receipt_current = False
            try:
                self._head_source(state)
                if digest(producer) != digest(state['checkpoint']['producer']):
                    raise ValueError('Current producer metadata differs from the retained session head')
                if not producer.get('progress_id'):
                    raise ValueError('The session has no completed automatic producer receipt')
                self._validate_producer(state, {'source': source, 'result': producer})
                receipt_current = True
            except (ValueError, OSError, KeyError) as exc:
                block('producer_receipt_unverified', str(exc))
            complete = receipt_current and producer.get('complete') is True
            if not complete:
                block('producer_incomplete', 'The current retained producer has unfinished chunks or stages')
            if state.get('paused'):
                block('authoring_paused', 'The session is paused at its retained checkpoint')
            if not matches:
                block('source_basis_changed', 'Current source or asset bytes differ from the producer checkpoint')
            spatial = state['checkpoint'].get('spatial_report') or {}
            spatial_status = spatial.get('status', 'unknown')
            if spatial_status != 'pass':
                block('spatial_relations_not_passed', 'The retained spatial contract is ' + str(spatial_status))
            return {'schema': 'imaginery.authoring-inspection.v051',
                    'status': 'FAIL' if blockers else 'PASS', 'blocker_count': len(blockers), 'blockers': blockers,
                    'session_id': state['id'], 'checkpoint_id': state['checkpoint']['id'],
                    'producer_complete': bool(complete), 'producer_receipt_current': receipt_current,
                    'paused': bool(state.get('paused')), 'stage': producer.get('stage'),
                    'current': {'revision': source['revision'], 'basis': basis, 'matches_checkpoint': matches},
                    'checkpoint_basis': copy.deepcopy(state['checkpoint']['basis']),
                    'spatial_report': {'status': spatial_status, 'current': matches,
                                       'relation_contract_hash': digest(state.get('spatial_relations', [])),
                                       'check_count': len(spatial.get('checks', []))},
                    'goal_status': 'not_assessed',
                    'scope': 'Current producer and spatial-contract closure; original final product checks remain required.'}

    def edit(self, request):
        from .authoring_requests import validate_edit_request
        validate_edit_request(request)
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            if 'spatial_relations' in request:
                raise ValueError('Spatial relations are retained at session creation and cannot be weakened by an edit')
            action_id, request_hash, previous = self._action(state, request, 'edit')
            if previous:
                return previous
            adopt = request.get('adopt_current', False)
            if type(adopt) is not bool:
                raise ValueError('adopt_current must be boolean')
            source, before_basis = self._require(state, request, allow_changed=adopt)
            patches = request.get('patches', [])
            edits = request.get('geometry_edits', [])
            brushes = request.get('geometry_brushes', [])
            uv_edits = request.get('uv_edits', [])
            uv_atlas = request.get('uv_atlas', [])
            topology_refinements = request.get('topology_refinements', [])
            surface_domains = request.get('surface_domains', [])
            surface_strokes = request.get('surface_strokes', [])
            material_coordinates = request.get('material_coordinates', [])
            cloth_refinements = request.get('cloth_refinements', [])
            if any(not isinstance(value, list) for value in (patches, edits, brushes, uv_edits, uv_atlas, topology_refinements, surface_domains, surface_strokes, material_coordinates, cloth_refinements)):
                raise ValueError('Authoring edits must be explicit lists')
            if sum(bool(value) for value in (edits, brushes, uv_edits, uv_atlas, topology_refinements, surface_domains, surface_strokes, material_coordinates, cloth_refinements)) > 1:
                raise ValueError('Choose one geometry edit, brush, UV edit, UV atlas, topology refinement, surface binding or surface stroke transaction')
            if adopt and (patches or edits or brushes or uv_edits or uv_atlas or topology_refinements or surface_domains or surface_strokes or material_coordinates or cloth_refinements):
                raise ValueError('Adopting current source cannot also submit a new mutation')
            proposal = copy.deepcopy(source)
            measurements = []
            brush_measurements = []
            uv_measurements = []
            topology_measurements = []
            surface_measurements = []
            surface_paint_measurements = []
            material_coordinate_measurements = []
            cloth_measurements = []
            for item in patches:
                if not isinstance(item, dict) or set(item) != {'target', 'patch'} or not isinstance(item['patch'], dict):
                    raise ValueError('Authoring patch needs one target and object patch')
                target = item['target']
                if target.startswith('entity:'):
                    identity = target[7:]
                    if identity not in state['owned_entity_ids']:
                        raise ValueError('Patch targets an unrelated entity')
                    found = [entity for entity in proposal['entities'] if entity['id'] == identity]
                    if len(found) != 1 or 'id' in item['patch']:
                        raise ValueError('Patch requires one existing stable entity')
                    value = found[0]
                elif target.startswith('material:'):
                    identity = target[9:]
                    if identity not in state['editable_material_ids'] or identity not in proposal['materials'] or 'id' in item['patch']:
                        raise ValueError('Patch requires an owned existing material')
                    value = proposal['materials'][identity]
                elif target.startswith('light:'):
                    identity = target[6:]
                    if identity not in state.get('owned_light_ids', []):
                        raise ValueError('Patch targets an unrelated light')
                    found = [light for light in proposal.get('lights', []) if light['id'] == identity]
                    if len(found) != 1 or 'id' in item['patch']:
                        raise ValueError('Patch requires one existing stable light')
                    value = found[0]
                elif target == 'camera':
                    value = proposal['camera']
                else:
                    raise ValueError('Unsupported authoring patch target')
                merge_dict(value, item['patch'])
            # Patches can move generated mounts and their descendants. Expand
            # world-space brush selections against that evaluated proposal,
            # using the same binding state that will be measured and committed.
            from .bindings import resolve_opening_bindings
            resolve_opening_bindings(proposal)
            if brushes:
                if any(not isinstance(brush, dict) or brush.get('entity_id') not in state['owned_entity_ids'] for brush in brushes):
                    raise ValueError('Geometry brush targets an unrelated entity')
                from .authoring_geometry import expand_mesh_brushes
                expanded = expand_mesh_brushes(proposal, self.root, brushes)
                edits = expanded['edits']
                brush_measurements = expanded['measurements']
            if edits:
                if any(not isinstance(edit, dict) or edit.get('entity_id') not in state['owned_entity_ids'] for edit in edits):
                    raise ValueError('Geometry edit targets an unrelated entity')
                from .authoring_geometry import apply_mesh_edits
                outcome = apply_mesh_edits(proposal, self.root, edits)
                proposal = outcome['source']
                measurements = outcome['measurements']
            if uv_edits or uv_atlas:
                if any(not isinstance(edit, dict) or edit.get('entity_id') not in state['owned_entity_ids']
                       for edit in (uv_edits or uv_atlas)):
                    raise ValueError('UV operation targets an unrelated entity')
                from .authoring_uv import apply_uv_edits, apply_uv_atlas
                outcome = (apply_uv_edits(proposal, self.root, uv_edits) if uv_edits
                           else apply_uv_atlas(proposal, self.root, uv_atlas))
                proposal = outcome['source']
                uv_measurements = outcome['measurements']
            if topology_refinements:
                if any(not isinstance(edit, dict) or edit.get('entity_id') not in state['owned_entity_ids']
                       for edit in topology_refinements):
                    raise ValueError('Topology refinement targets an unrelated entity')
                from .authoring_topology import apply_topology_refinements
                outcome = apply_topology_refinements(proposal, self.root, topology_refinements)
                proposal = outcome['source']
                topology_measurements = outcome['measurements']
            if cloth_refinements:
                if any(edit['entity_id'] not in state['owned_entity_ids'] for edit in cloth_refinements):
                    raise ValueError('Cloth refinement targets an unrelated entity')
                from .cloth_normals import apply_cloth_refinements
                outcome = apply_cloth_refinements(proposal, self.root, cloth_refinements)
                proposal = outcome['source']
                cloth_measurements = outcome['measurements']
            if surface_domains:
                if any(edit.get('entity_id') not in state['owned_entity_ids'] for edit in surface_domains):
                    raise ValueError('Surface binding targets an unrelated entity')
                from .authoring_surface_domain import apply_surface_domains
                outcome = apply_surface_domains(proposal, self.root, surface_domains)
                proposal = outcome['source']
                surface_measurements = outcome['measurements']
            if surface_strokes:
                if any(edit.get('entity_id') not in state['owned_entity_ids'] for edit in surface_strokes):
                    raise ValueError('Surface stroke targets an unrelated entity')
                from .authoring_surface_paint import apply_surface_strokes
                outcome = apply_surface_strokes(proposal, self.root, surface_strokes)
                proposal = outcome['source']
                surface_paint_measurements = outcome['measurements']
            if material_coordinates:
                if any(edit.get('entity_id') not in state['owned_entity_ids'] for edit in material_coordinates):
                    raise ValueError('Material coordinates target an unrelated entity')
                from .material_coordinates import apply_material_coordinates
                outcome = apply_material_coordinates(proposal, self.root, material_coordinates)
                proposal = outcome['source']
                material_coordinate_measurements = outcome['measurements']
            before = self._head_source(state) if adopt else source
            self._guard(state, before, proposal)
            protected = copy.deepcopy(state['protected_fields'])
            for pointer in _strings(request.get('protect_fields', []), 'protect_fields'):
                protected[pointer] = digest(_field(proposal, pointer))
            if not adopt and not patches and not edits and not uv_edits and not uv_atlas and not topology_refinements and not surface_domains and not surface_strokes and not material_coordinates and not cloth_refinements and protected == state['protected_fields']:
                raise ValueError('Authoring edit needs a change or explicit protected field')
            # Adoption accepts the live source as-is after comparing it with the old checkpoint.
            producer = state['producer']
            if state['provider'] == 'procedural' and producer.get('progress_id'):
                outcome = _session_provider(state).reconcile(producer['progress_id'], proposal, self.root,
                                                              expected_checkpoint=producer['checkpoint_id'])
                producer = self._validate_producer(state, outcome)
            self._commit(state, source, proposal, producer, action_id, request_hash,
                         protected_fields=protected, adopt=adopt, before_basis=before_basis)
            return self._remember(state, action_id, request_hash,
                                  self._response(state, measurements=measurements, brush_measurements=brush_measurements,
                                                 **({'uv_measurements': uv_measurements} if uv_edits or uv_atlas else {}),
                                                 **({'topology_measurements': topology_measurements} if topology_refinements else {}),
                                                 **({'surface_measurements': surface_measurements} if surface_domains else {}),
                                                 **({'surface_paint_measurements': surface_paint_measurements} if surface_strokes else {}),
                                                 **({'material_coordinate_measurements': material_coordinate_measurements} if material_coordinates else {}),
                                                 **({'cloth_measurements': cloth_measurements} if cloth_refinements else {})))

    def observe(self, request):
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            action_id, request_hash, previous = self._action(state, request, 'observe')
            if previous:
                return previous
            source, basis = self._require(state, request)
            if not _has_geometry(source, state['owned_entity_ids']):
                raise ValueError('This checkpoint has no intermediate owned geometry to observe')
            settings = {'width': 256, 'height': 256, 'spp': 4, 'batch_spp': 4,
                        'integrator': 'path', 'max_depth': 3, 'denoise': False, 'aov': False,
                        'backend': source.get('render', {}).get('backend', 'auto'),
                        'device': source.get('render', {}).get('device', 'auto'),
                        **copy.deepcopy(request.get('settings', {}))}
            camera = copy.deepcopy(request.get('camera'))
            timeout = request.get('timeout_seconds', 120)
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 7200:
                raise ValueError('Invalid authoring observation timeout')
            job_id = self.service.manager.submit(source, self.root, settings, camera_override=camera)
            job = self.service.manager.wait(job_id, timeout=timeout)
            if job.get('status') not in {'completed', 'completed_stale'}:
                raise RuntimeError('Intermediate native observation failed: ' + str(job.get('status')))
            args = {key: copy.deepcopy(request[key]) for key in ('pick', 'x', 'y', 'roi') if key in request}
            frame = self.service.call('frame.observe', {'job_id': job_id, **args})
            if job.get('input_basis', {}).get('fingerprint') != basis['fingerprint']:
                raise ValueError('Native observation does not bind the requested source checkpoint')
            image = Path(frame['image_path'])
            from PIL import Image
            with Image.open(image) as picture:
                picture.load()
                dimensions = list(picture.size)
            observation = {'id': uuid.uuid4().hex, 'session_id': state['id'], 'checkpoint_id': state['checkpoint']['id'],
                           'basis': basis, 'job_id': job_id, 'image_path': str(image),
                           'sha256': file_sha256(image), 'dimensions': dimensions,
                           'camera': copy.deepcopy(frame['camera']), 'frame': frame}
            atomic_json(self._folder(state['id']) / ('observation-' + observation['id'] + '.json'), observation)
            state['observations'].append(observation)
            state['review'] = None
            if self._current(state)[2]:
                state['status'] = 'needs_review'
            self._save(state)
            return self._remember(state, action_id, request_hash,
                                  self._response(state, observation=_observation_handle(observation), image_path=str(image), job_id=job_id))

    def review(self, request):
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            action_id, request_hash, previous = self._action(state, request, 'review')
            if previous:
                return previous
            self._require(state, request)
            decision = request.get('decision')
            if decision not in {'advance', 'revise'}:
                raise ValueError('Review decision must be advance or revise')
            reviewer = request.get('reviewer')
            notes = request.get('notes')
            if not isinstance(reviewer, str) or not reviewer.strip() or not isinstance(notes, str) or not notes.strip():
                raise ValueError('An intermediate review needs the host identity and actual review notes')
            ids = _strings(request.get('observation_ids'), 'observation_ids')
            if not ids:
                raise ValueError('Review requires an actual current native observation')
            available = {item['id']: item for item in state['observations']}
            for identity in ids:
                observation = available.get(identity)
                if observation is None or observation['checkpoint_id'] != state['checkpoint']['id']:
                    raise ValueError('Review observation is not part of this checkpoint')
                if file_sha256(observation['image_path']) != observation['sha256']:
                    raise ValueError('Review observation image bytes changed')
            state['review'] = {'action_id': action_id, 'checkpoint_id': state['checkpoint']['id'],
                               'observation_ids': ids, 'decision': decision, 'reviewer': reviewer,
                               'notes': notes, 'consumed_by': None, 'created_at': time.time()}
            state['status'] = ('ready_for_verification' if state['producer'].get('complete') else 'ready_to_advance') if decision == 'advance' else 'needs_revision'
            self._save(state)
            return self._remember(state, action_id, request_hash, self._response(state))

    def advance(self, request):
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            action_id, request_hash, previous = self._action(state, request, 'advance')
            if previous:
                return previous
            source, before_basis = self._require(state, request)
            if state['provider'] == 'manual':
                raise ValueError('A manual authoring session has no automatic producer stage')
            if state.get('paused'):
                raise ValueError('Authoring is paused at its current checkpoint; continue before advancing')
            if state['producer'].get('complete'):
                return self._remember(state, action_id, request_hash, self._response(state))
            if _has_geometry(source, state['owned_entity_ids']):
                review = state.get('review')
                if not review or review.get('decision') != 'advance' or review.get('consumed_by') or review.get('checkpoint_id') != state['checkpoint']['id']:
                    raise ValueError('The current intermediate geometry needs observation and an explicit unconsumed host review')
                review['consumed_by'] = action_id
            state['pending'] = {'phase': 'running', 'action_id': action_id, 'request_hash': request_hash}
            self._save(state)
            try:
                prior = state['producer']
                if not prior.get('progress_id'):
                    outcome = (_session_provider(state).begin(state['producer_args'], source, self.root,
                                                              plan=state['producer_plan'])
                               if state['provider'] == 'procedural' else
                               _session_provider(state).begin(state['producer_args'], source, self.root))
                else:
                    outcome = _session_provider(state).advance(prior['progress_id'], source, self.root,
                                                               expected_checkpoint=prior['checkpoint_id'])
                producer = self._validate_producer(state, outcome)
                self._commit(state, source, outcome['source'], producer, action_id, request_hash, before_basis=before_basis)
            except Exception as exc:
                self._failure(state, exc)
            return self._remember(state, action_id, request_hash, self._response(state))

    def _pause_control(self, request, paused):
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            action_id, request_hash, previous = self._action(state, request, 'pause' if paused else 'continue')
            if previous:
                return previous
            self._require(state, request)
            reason = request.get('reason')
            if reason is not None and (not isinstance(reason, str) or not reason.strip()):
                raise ValueError('An authoring pause reason must be nonempty text')
            state['paused'] = paused
            state['pause_reason'] = reason if paused else None
            self._save(state)
            return self._remember(state, action_id, request_hash, self._response(state, pause_boundary='checkpoint'))

    def pause(self, request):
        return self._pause_control(request, True)

    def continue_session(self, request):
        return self._pause_control(request, False)

    def read_image(self, request):
        with exclusive_file_lock(self._folder(request['session_id']) / 'session.lock'):
            state = self._load(request['session_id'])
            if request.get('expected_checkpoint') != state['checkpoint']['id'] or not self._current(state)[2]:
                raise RevisionConflict('Authoring image belongs to a stale checkpoint')
            rows = [item for item in state['observations'] if item['id'] == request.get('observation_id')]
            if len(rows) != 1:
                raise ValueError('Image is not an observation owned by this session checkpoint')
            row = rows[0]
            payload = Path(row['image_path']).read_bytes()
            import hashlib
            if hashlib.sha256(payload).hexdigest() != row['sha256']:
                raise ValueError('Authoring observation image bytes changed')
            offset, size = request.get('offset', 0), request.get('max_bytes', MAX_IMAGE_PAGE)
            if type(offset) is not int or not 0 <= offset <= len(payload) or type(size) is not int or not 1 <= size <= MAX_IMAGE_PAGE:
                raise ValueError('Invalid authoring image byte page')
            data = payload[offset:offset + size]
            following = offset + len(data)
            return {'status': 'image_bytes', 'session_id': state['id'], 'checkpoint_id': state['checkpoint']['id'],
                    'observation_id': row['id'], 'sha256': row['sha256'], 'mime_type': 'image/png',
                    'dimensions': row['dimensions'], 'encoding': 'base64', 'data': base64.b64encode(data).decode('ascii'),
                    'offset': offset, 'returned_bytes': len(data), 'total_bytes': len(payload),
                    'next_offset': following if following < len(payload) else None,
                    'complete': offset == 0 and following == len(payload)}


def dispatch_authoring(service, name, args):
    if name == 'authoring.step':
        from .authoring_step import step
        return step(service, copy.deepcopy(args or {}))
    operations = {'authoring.create': 'create', 'authoring.read': 'read', 'authoring.inspect': 'inspect', 'authoring.edit': 'edit',
                  'authoring.observe': 'observe', 'authoring.review': 'review',
                  'authoring.advance': 'advance', 'authoring.read_image': 'read_image',
                  'authoring.pause': 'pause', 'authoring.continue': 'continue_session'}
    if name not in operations:
        raise KeyError(name)
    return getattr(AuthoringSession(service), operations[name])(copy.deepcopy(args or {}))

"""One bounded recipe chunk at a time, proposed over the live editable source.

This module owns immutable producer receipts, not a scene or a publication
queue. AuthoringSession is the only publisher. A recipe declares stable reads,
writes and dependencies; a changed camera or unrelated entity consequently
does not cause geometry work. Hand edits are input to the recipe, never an
instruction to restore an earlier whole-scene snapshot.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import uuid

from .provenance import DependencyClosure, PATH_KEYS, PATH_COLLECTIONS, file_sha256
from .store import atomic_json, digest, validate_source

SCHEMA = 'imaginery.procedural-progress.v051'
MAX_CHUNKS = 128


class ProceduralProgressError(ValueError):
    def __init__(self, message, *, progress_id, checkpoint_id, stage, failure_path):
        super().__init__(message)
        self.progress_id = progress_id
        self.checkpoint_id = checkpoint_id
        self.stage = stage
        self.failure_path = failure_path


def _recipe(name):
    # Explicit local adapters, not module names or executable code from a plan.
    if name == 'room':
        from . import room_authoring
        return room_authoring
    if name == 'asset':
        from . import asset_authoring
        return asset_authoring
    raise ValueError('Unsupported procedural recipe: ' + str(name))


def recipe_implementation_paths(name):
    """Return actual local code bodies used by a registered recipe.

    Production contracts and authoring receipts share this registry. A caller
    cannot supply an import path or make an unregistered implementation trusted.
    """
    recipe = _recipe(name)
    paths = {Path(__file__).resolve(), Path(recipe.__file__).resolve()}
    for module in getattr(recipe, 'IMPLEMENTATION_MODULES', ()):
        if not isinstance(module, str) or re.fullmatch(r'[a-z][a-z0-9_]*', module) is None:
            raise ValueError('Invalid registered recipe dependency')
        path = Path(__file__).resolve().with_name(module + '.py')
        if not path.is_file():
            raise ValueError('Registered recipe dependency is missing: ' + module)
        paths.add(path)
    return [str(path) for path in sorted(paths)]


def _identity(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value):
        raise ValueError('Invalid procedural ' + label)
    return value


def _strings(value, label):
    if not isinstance(value, list) or any(not isinstance(row, str) or not row for row in value) or len(set(value)) != len(value):
        raise ValueError(label + ' must contain unique nonempty strings')
    return value


def _pointer(value):
    if not isinstance(value, str) or not value.startswith('/') or value == '/' or value == '/revision':
        raise ValueError('A procedural read needs an explicit source pointer, not the publication revision')
    return value


def _read_field(source, pointer):
    value = source
    for token in pointer[1:].split('/'):
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list):
            matches = [row for row in value if isinstance(row, dict) and row.get('id') == token]
            if len(matches) == 1:
                value = matches[0]
            elif not any(isinstance(row, dict) and 'id' in row for row in value) and token.isdecimal() and int(token) < len(value):
                value = value[int(token)]
            else:
                return {'present': False}
        else:
            return {'present': False}
    return {'present': True, 'value': copy.deepcopy(value)}


def _validate_plan(plan):
    if not isinstance(plan, dict):
        raise ValueError('A procedural recipe must return a plan object')
    plan = copy.deepcopy(plan)
    _identity(plan.get('id'), 'plan ID')
    if not isinstance(plan.get('version'), (str, int)) or isinstance(plan['version'], bool):
        raise ValueError('A procedural plan needs an explicit version')
    owned = set(_strings(plan.get('owned_entity_ids'), 'owned_entity_ids'))
    lights = set(_strings(plan.setdefault('owned_light_ids', []), 'owned_light_ids'))
    if not owned or owned & lights:
        raise ValueError('A procedural plan needs disjoint, stable entity and light ownership')
    chunks = plan.get('chunks')
    if not isinstance(chunks, list) or not 1 <= len(chunks) <= MAX_CHUNKS:
        raise ValueError('A procedural plan needs between 1 and 128 bounded chunks')
    by_id = {}
    for chunk in chunks:
        if not isinstance(chunk, dict):
            raise ValueError('A procedural chunk must be an object')
        identity = _identity(chunk.get('id'), 'chunk ID')
        if identity in by_id:
            raise ValueError('Duplicate procedural chunk ID: ' + identity)
        by_id[identity] = chunk
        _strings(chunk.setdefault('depends_on', []), 'depends_on')
        for pointer in _strings(chunk.setdefault('reads', []), 'reads'):
            _pointer(pointer)
        writes = set(_strings(chunk.setdefault('writes', []), 'writes'))
        light_writes = set(_strings(chunk.setdefault('light_writes', []), 'light_writes'))
        if not writes <= owned or not light_writes <= lights:
            raise ValueError('A procedural chunk writes outside its declared ownership')
        if not isinstance(chunk.setdefault('payload', {}), dict):
            raise ValueError('A procedural chunk payload must be an object')
    for chunk in chunks:
        if any(dep not in by_id or dep == chunk['id'] for dep in chunk['depends_on']):
            raise ValueError('A procedural chunk has a missing or self dependency')
    # Stable topological ordering also accepts a manifest listed out of order.
    ordered, remaining = [], list(chunks)
    while remaining:
        ready = [row for row in remaining if set(row['depends_on']) <= {item['id'] for item in ordered}]
        if not ready:
            raise ValueError('Procedural chunk dependencies contain a cycle')
        for row in ready:
            ordered.append(row)
            remaining.remove(row)
    plan['chunks'] = ordered
    if not isinstance(plan.setdefault('initial_relations', []), list):
        raise ValueError('Procedural initial_relations must be a list')
    digest(plan)  # Finite JSON only; no executable or opaque values.
    return plan


def prepare_plan(args, source):
    if not isinstance(args, dict):
        raise ValueError('Procedural producer arguments must be an object')
    return _validate_plan(_recipe(args.get('recipe')).build_plan(copy.deepcopy(args), copy.deepcopy(source)))


def _implementation(recipe_name):
    recipe = _recipe(recipe_name)
    path = Path(recipe.__file__).resolve()
    return {'coordinator_sha256': file_sha256(__file__), 'recipe_sha256': file_sha256(path),
            'recipe': recipe_name,
            'body_files': {str(Path(p).name): file_sha256(p) for p in recipe_implementation_paths(recipe_name)}}


def _folder(root, progress_id):
    if not isinstance(progress_id, str) or re.fullmatch(r'[0-9a-f]{32}', progress_id) is None:
        raise ValueError('Invalid procedural progress identity')
    return Path(root).resolve() / 'history' / 'procedural' / progress_id


def _fingerprint(value, root):
    closure = DependencyClosure(value, root)
    files = [{'path': row['path'], 'sha256': row['sha256'], 'bytes': row['bytes']}
             for row in sorted(closure.records.values(), key=lambda row: row['path'])]
    return {'fingerprint': digest({'value': value, 'files': files}), 'files': files}


def _inputs(chunk, source, root):
    values = {}
    for pointer in chunk['reads']:
        value = _read_field(source, pointer)
        # Keep the schema role when the declared read ends at a path leaf.
        # Hashing the path string alone would miss an in-place byte change.
        token = pointer.rsplit('/', 1)[-1].replace('~1', '/').replace('~0', '~')
        if value['present'] and token in PATH_KEYS | PATH_COLLECTIONS:
            value['dependency'] = {token: copy.deepcopy(value['value'])}
        values[pointer] = value
    return _fingerprint({'chunk': chunk, 'reads': values}, root)


def _outputs(chunk, source, root):
    entities = {row['id']: row for row in source.get('entities', [])}
    lights = {row['id']: row for row in source.get('lights', [])}
    value = {'entities': {key: entities.get(key) for key in chunk['writes']},
             'lights': {key: lights.get(key) for key in chunk['light_writes']}}
    return _fingerprint(value, root)


def _dependencies(chunk, state):
    return {key: state['records'].get(key, {}).get('generation_fingerprint') for key in chunk['depends_on']}


def _refresh(state, source, root, *, executed=None):
    dirty, reasons = [], {}
    for chunk in state['plan']['chunks']:
        identity = chunk['id']
        record = state['records'].get(identity)
        why = []
        if record is None:
            why.append('not_built')
        else:
            if _inputs(chunk, source, root)['fingerprint'] != record['input_fingerprint']:
                why.append('input_changed')
            if _dependencies(chunk, state) != record['dependency_fingerprints']:
                why.append('dependency_changed')
        if any(dep in dirty for dep in chunk['depends_on']):
            why.append('dependency_dirty')
        if why:
            dirty.append(identity)
            reasons[identity] = why
    state['dirty_chunk_ids'] = dirty
    state['dirty_reasons'] = reasons
    state['reused_chunk_ids'] = [chunk['id'] for chunk in state['plan']['chunks']
                                 if chunk['id'] in state['records'] and chunk['id'] not in dirty and chunk['id'] != executed]
    state['executed_chunk_id'] = executed
    state['complete'] = not dirty
    state['consumed_source_hash'] = digest(source)
    state['consumed_revision'] = source['revision']


def _read(progress_id, root, checkpoint_id):
    if not isinstance(checkpoint_id, str) or re.fullmatch(r'[0-9a-f]{64}', checkpoint_id) is None:
        raise ValueError('An explicit immutable procedural checkpoint ID is required')
    path = _folder(root, progress_id) / 'checkpoints' / (checkpoint_id + '.json')
    envelope = json.loads(path.read_text(encoding='utf-8'))
    state = envelope['state']
    if (envelope.get('schema') != SCHEMA or envelope.get('progress_id') != progress_id or
            envelope.get('checkpoint_id') != checkpoint_id or state.get('progress_id') != progress_id or
            digest(state) != checkpoint_id):
        raise ValueError('Procedural checkpoint identity changed')
    return state


def _metadata(state, root, checkpoint_id):
    rows = []
    for chunk in state['plan']['chunks']:
        identity = chunk['id']
        record = state['records'].get(identity, {})
        rows.append({'id': identity, 'depends_on': chunk['depends_on'], 'reads': chunk['reads'],
                     'writes': chunk['writes'], 'light_writes': chunk['light_writes'],
                     'status': 'dirty' if identity in state['dirty_chunk_ids'] else 'ready',
                     'dirty_reasons': state['dirty_reasons'].get(identity, []),
                     **{key: copy.deepcopy(record[key]) for key in
                        ('input_fingerprint', 'dependency_fingerprint', 'output_fingerprint',
                         'generation_fingerprint', 'execution_count') if key in record}})
    return {'progress_id': state['progress_id'], 'checkpoint_id': checkpoint_id,
            'parent_checkpoint_id': state.get('parent_checkpoint_id'), 'recipe': state['recipe'],
            'plan_id': state['plan']['id'], 'plan_version': state['plan']['version'],
            'plan_fingerprint': digest(state['plan']), 'stage': state['stage'],
            'next_stage': state['dirty_chunk_ids'][0] if state['dirty_chunk_ids'] else None,
            'complete': state['complete'], 'status': 'complete' if state['complete'] else 'paused',
            'owned_entity_ids': copy.deepcopy(state['plan']['owned_entity_ids']),
            'owned_light_ids': copy.deepcopy(state['plan']['owned_light_ids']),
            'material_ids': copy.deepcopy(state['material_ids']), 'chunks': rows,
            'dirty_chunk_ids': copy.deepcopy(state['dirty_chunk_ids']),
            'reused_chunk_ids': copy.deepcopy(state['reused_chunk_ids']),
            'executed_chunk_id': state['executed_chunk_id'],
            'measurements': copy.deepcopy(state.get('measurements', {})),
            'consumed_source_hash': state['consumed_source_hash'], 'consumed_revision': state['consumed_revision'],
            'checkpoint_path': str((_folder(root, state['progress_id']) / 'checkpoints' / (checkpoint_id + '.json')).relative_to(root)),
            'visual_acceptance': 'pending_host_review', 'resume_status': 'ready'}


def _save(state, source, root):
    checkpoint_id = digest(state)
    path = _folder(root, state['progress_id']) / 'checkpoints' / (checkpoint_id + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        atomic_json(path, {'schema': SCHEMA, 'progress_id': state['progress_id'],
                          'checkpoint_id': checkpoint_id, 'state': state})
    _read(state['progress_id'], root, checkpoint_id)
    return {'source': copy.deepcopy(source), 'result': _metadata(state, root, checkpoint_id)}


def inspect(progress_id, root, *, checkpoint_id=None):
    root = Path(root).resolve()
    return _metadata(_read(progress_id, root, checkpoint_id), root, checkpoint_id)


def begin(args, source, root, *, plan=None):
    root = Path(root).resolve()
    plan = prepare_plan(args, source) if plan is None else _validate_plan(plan)
    state = {'progress_id': uuid.uuid4().hex, 'recipe': args.get('recipe'), 'plan': plan,
             'implementation': _implementation(args.get('recipe')), 'parent_checkpoint_id': None,
             'stage': 'planned', 'records': {}, 'material_ids': [], 'measurements': {}}
    _refresh(state, source, root)
    return _save(state, source, root)


def reconcile(progress_id, source, root, *, expected_checkpoint=None):
    """Capture hand-edited inputs without executing or republishing geometry."""
    root = Path(root).resolve()
    state = _read(progress_id, root, expected_checkpoint)
    state['parent_checkpoint_id'] = expected_checkpoint
    _refresh(state, source, root)
    return _save(state, source, root)


def _validate_chunk_proposal(chunk, before, outcome):
    if not isinstance(outcome, dict) or not isinstance(outcome.get('source'), dict):
        raise ValueError('A procedural chunk must return a source proposal')
    proposal = outcome['source']
    for collection, permitted in (('entities', chunk['writes']), ('lights', chunk['light_writes'])):
        old = {row['id']: row for row in before.get(collection, [])}
        new = {row['id']: row for row in proposal.get(collection, [])}
        for identity in set(old) | set(new):
            if identity not in permitted and old.get(identity) != new.get(identity):
                raise ValueError('Procedural chunk changed an undeclared ' + collection + ' target: ' + identity)
        if any(identity not in new for identity in permitted):
            raise ValueError('Procedural chunk did not produce its declared ' + collection + ' targets')
    for key in set(before) | set(proposal):
        if key not in {'entities', 'lights', 'materials', 'assets'} and before.get(key) != proposal.get(key):
            raise ValueError('Procedural chunk changed a field outside its declared source outputs: ' + key)
    validate_source(proposal)
    return proposal


def advance(progress_id, source, root, *, expected_checkpoint=None):
    root = Path(root).resolve()
    state = _read(progress_id, root, expected_checkpoint)
    if state['implementation'] != _implementation(state['recipe']):
        raise ValueError('Procedural implementation changed since this checkpoint')
    _refresh(state, source, root)
    if not state['dirty_chunk_ids']:
        state['parent_checkpoint_id'] = expected_checkpoint
        return _save(state, source, root)
    identity = state['dirty_chunk_ids'][0]
    chunk = next(row for row in state['plan']['chunks'] if row['id'] == identity)
    try:
        outcome = _recipe(state['recipe']).execute_chunk(copy.deepcopy(chunk), copy.deepcopy(source), root)
        proposal = _validate_chunk_proposal(chunk, source, outcome)
        # A chunk may refine the same editable surface it consumes. Capture its
        # accepted proposal's read state so its own refinement is not a new edit.
        inputs = _inputs(chunk, proposal, root)
        outputs = _outputs(chunk, proposal, root)
        dependencies = _dependencies(chunk, state)
        record = {'input_fingerprint': inputs['fingerprint'], 'input_files': inputs['files'],
                  'dependency_fingerprints': dependencies, 'dependency_fingerprint': digest(dependencies),
                  'output_fingerprint': outputs['fingerprint'], 'output_files': outputs['files'],
                  'execution_count': state['records'].get(identity, {}).get('execution_count', 0) + 1}
        record['generation_fingerprint'] = digest({'chunk': chunk, 'input': inputs['fingerprint'],
                                                   'dependencies': dependencies, 'output': outputs['fingerprint']})
        state['records'][identity] = record
        state['material_ids'] = list(dict.fromkeys(state['material_ids'] + _strings(outcome.get('material_ids', []), 'material_ids')))
        if set(outcome.get('owned_light_ids', state['plan']['owned_light_ids'])) != set(state['plan']['owned_light_ids']):
            raise ValueError('Procedural chunk changed light ownership')
        state['measurements'] = copy.deepcopy(outcome.get('measurements', {}))
        state['stage'] = identity
        state['parent_checkpoint_id'] = expected_checkpoint
        _refresh(state, proposal, root, executed=identity)
        return _save(state, proposal, root)
    except Exception as exc:
        path = _folder(root, progress_id) / 'failures' / (uuid.uuid4().hex + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(path, {'progress_id': progress_id, 'checkpoint_id': expected_checkpoint,
                          'attempted_chunk': identity, 'type': type(exc).__name__, 'message': str(exc),
                          'source_published': False})
        raise ProceduralProgressError(str(exc), progress_id=progress_id, checkpoint_id=expected_checkpoint,
                                      stage=identity, failure_path=str(path)) from exc

"""Content-bound visual observations by the connected host.

Native image integrity and geometric measurements cannot establish appearance.
These records preserve the explicitly subjective visual review, its actual
images, original requirements and all negative findings. They never describe a
host judgement as a numeric renderer or geometry measurement.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

from .store import atomic_json, digest
from .provenance import source_basis, file_sha256
from .workflow import ProjectWorkflow, visual_requirements
from .file_lock import exclusive_file_lock

SCHEMA = 'imaginery.production-visual-review/1'
CHECKS = [
    {'id': 'required_structure', 'question': 'Are the required parts present and coherent in this view, including visible joins and boundaries?'},
    {'id': 'source_correspondence', 'question': 'Does the visible result retain the observed subject and features of the supplied references, with inferred hidden surfaces distinguished?'},
    {'id': 'surface_continuity', 'question': 'Are there visible holes, unexpected intersections, detached details or abrupt shape discontinuities?'},
    {'id': 'material_continuity', 'question': 'Are there visible texture seams, pale atlas edges, misplaced facial features or unexplained material bands?'},
]


def _folder(store):
    path = store.project_dir / 'history' / 'production_reviews'
    path.mkdir(parents=True, exist_ok=True)
    index = path / 'index.json'
    with exclusive_file_lock(path / 'index.lock'):
        if not index.exists():
            atomic_json(index, {'schema': SCHEMA, 'records': []})
    return path


def review_request(store, args=None):
    if args and set(args) - {'entity_id'}:
        raise ValueError('Visual review reads current required views; it cannot replace the review contract')
    workflow = ProjectWorkflow(store)
    source = store.snapshot()
    basis = source_basis(source, store.project_dir)
    expected = workflow.views(source)
    goal=source.get('workflow',{}).get('goal',{})
    requirements=visual_requirements(goal)
    expected_ids={view['id'] for view in expected}
    if any(not set(row['view_ids'])<=expected_ids for row in requirements):
        raise ValueError('An original visual requirement has no required native observation view')
    checks=copy.deepcopy(CHECKS)+[
        {'id':'requirement.'+row['id'],'question':row['text'],
         'requirement_id':row['id'],'source_ref':row['source_ref'],'view_ids':row['view_ids']}
        for row in requirements]
    observed, missing = workflow._frame_evidence(expected, source)
    reference = source.get('reference_pipeline', {})
    references = []
    for view in reference.get('views', []):
        value = view.get('original_image', view.get('image'))
        if not value:
            continue
        path = store.resolve(value['path'] if isinstance(value, dict) else value)
        if not path.is_file():
            raise ValueError('A reference required for visual review is unavailable: ' + str(path))
        references.append({'id': view['id'], 'role': view.get('role', 'fit'),
                           'path': str(path.resolve()), 'sha256': file_sha256(path)})
    views = [{'id': value['view_id'], 'path': value['image'], 'sha256': value['sha256'],
              'camera': value['camera'], 'job_id': value['job_id']} for value in observed]
    manifest = {'schema': SCHEMA, 'project_id': source['id'], 'basis_fingerprint': basis['fingerprint'],
                'intent': source.get('workflow', {}).get('goal', {}).get('intent'),
                'required_parts': source.get('workflow', {}).get('goal', {}).get('required_parts', []),
                'reference_assumptions': reference.get('assumptions', []),
                'views': sorted(views, key=lambda row: row['id']), 'references': references,
                'required_view_ids': [view['id'] for view in expected], 'checks': checks,
                'visual_requirements': requirements,
                'required_reviewers': 2, 'missing_view_ids': missing}
    identity = digest(manifest)
    path = _folder(store) / (identity + '.request.json')
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8')) != manifest:
            raise ValueError('Retained visual review request was changed')
    else:
        atomic_json(path, manifest)
    return {**manifest, 'request_id': identity, 'request_path': str(path), 'manifest_path': str(_folder(store) / 'index.json'),
            'status': 'ready_for_visual_review' if views and not missing else 'missing_native_observations',
            'scope': 'Actual native frames and supplied references for host visual judgement; no automatic appearance score'}


def record_review(store, args):
    if set(args) - {'request_id', 'reviewer', 'observations'}:
        raise ValueError('A visual record accepts observations, never a caller-supplied PASS or score')
    identity = args.get('request_id', '')
    if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity):
        raise ValueError('Visual review needs the exact current request identity')
    reviewer = args.get('reviewer')
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError('Visual observations require an identified host reviewer')
    current = review_request(store)
    if current['request_id'] != identity or current['missing_view_ids'] or not current['views']:
        raise ValueError('Visual review images or source changed, or required native views are missing')
    rows = args.get('observations')
    if not isinstance(rows, list):
        raise ValueError('Visual observations must cover every required view and question')
    keys = {(view, check['id']) for view in current['required_view_ids'] for check in current['checks']
            if view in check.get('view_ids', current['required_view_ids'])}
    found = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'view_id', 'check_id', 'finding', 'observation', 'image_sha256'}:
            raise ValueError('Each visual observation needs its exact view, check, finding, description and image hash')
        key = (row['view_id'], row['check_id'])
        if key not in keys or key in found:
            raise ValueError('Duplicate or foreign visual review obligation')
        found.add(key)
        view = next(value for value in current['views'] if value['id'] == row['view_id'])
        if row['image_sha256'] != view['sha256']:
            raise ValueError('Visual observation names different image bytes')
        if row['finding'] not in {'observed_clear', 'defect', 'uncertain'}:
            raise ValueError('Visual findings must distinguish clear observation, defect and uncertainty')
        if not isinstance(row['observation'], str) or len(row['observation'].strip()) < 24:
            raise ValueError('Describe the actual visible evidence, not a bare success label')
    if found != keys:
        raise ValueError('Visual review omitted required view questions')
    record = {'schema': SCHEMA, 'id': uuid.uuid4().hex, 'request_id': identity,
              'reviewer': reviewer.strip(), 'created_ns': time.time_ns(),
              'observations': copy.deepcopy(rows), 'assurance': 'subjective_host_visual_observations'}
    record['record_sha256'] = digest(record)
    folder = _folder(store)
    path = folder / (record['id'] + '.review.json')
    index_path = folder / 'index.json'
    with exclusive_file_lock(folder / 'index.lock'):
        atomic_json(path, record)
        index = json.loads(index_path.read_text(encoding='utf-8'))
        index['records'].append({'path': path.name, 'sha256': file_sha256(path)})
        atomic_json(index_path, index)
    return {'status': 'recorded', 'record_path': str(path), 'record_sha256': record['record_sha256'],
            'request_id': identity, 'manifest_path': str(index_path), 'defect_count': sum(row['finding'] == 'defect' for row in rows),
            'uncertain_count': sum(row['finding'] == 'uncertain' for row in rows),
            'assurance': record['assurance']}


def inspect_review(store, args=None):
    current = review_request(store, args)
    blockers = []
    if current['missing_view_ids'] or not current['views']:
        blockers.append({'kind': 'missing_native_views', 'views': current['missing_view_ids']})
    records = []
    folder = _folder(store)
    index_path = folder / 'index.json'
    # One snapshot of the immutable records and their index. A concurrent
    # reviewer must not appear as an orphan between its two atomic writes.
    with exclusive_file_lock(folder / 'index.lock'):
        index = json.loads(index_path.read_text(encoding='utf-8'))
        payloads = [(path, path.read_bytes()) for path in sorted(folder.glob('*.review.json'))]
    indexed = {row['path']: row['sha256'] for row in index['records']}
    if len(indexed) != len(index['records']) or set(indexed) != {path.name for path, _ in payloads}:
        blockers.append({'kind': 'visual_review_index_mismatch'})
    for path, payload in payloads:
        if indexed.get(path.name) != hashlib.sha256(payload).hexdigest():
            blockers.append({'kind': 'visual_record_bytes_changed', 'path': str(path)})
            continue
        record = json.loads(payload)
        identity = record.get('record_sha256')
        if identity != digest({key: value for key, value in record.items() if key != 'record_sha256'}):
            blockers.append({'kind': 'visual_record_changed', 'path': str(path)})
            continue
        if record['request_id'] != current['request_id']:
            continue
        records.append({**record, 'path': str(path)})
        for row in record['observations']:
            if row['finding'] != 'observed_clear':
                blockers.append({'kind': 'visual_' + row['finding'], 'reviewer': record['reviewer'], **row})
    reviewers = sorted({record['reviewer'] for record in records})
    if len(reviewers) < current['required_reviewers']:
        blockers.append({'kind': 'missing_visual_reviewers', 'required': current['required_reviewers'], 'observed': len(reviewers)})
    return {'status': 'measured', 'blocker_count': len(blockers), 'blockers': blockers,
            'request_id': current['request_id'], 'request_path': current['request_path'], 'manifest_path': str(index_path),
            'reviewer_count': len(reviewers), 'reviewers': reviewers, 'records': records,
            'scope': 'Current explicit host visual observations; earlier failures are retained, no geometric or photographic truth is inferred from prose'}

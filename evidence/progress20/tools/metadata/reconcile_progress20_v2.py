#!/usr/bin/env python3
"""Prepare final progress.20 metadata from authenticated current proof files.

Default mode validates and prints a plan only. --apply writes the already
validated evidence copies and metadata. It never changes application code,
historical evidence, Git state, a remote ref, or any original task criterion.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile


APPLICATION = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
BASE = 'a3360a525353b00891a6d2c6f08073fb36c01880'
VERSION = 'v0.5.1-progress.20'
PREFIX = 'evidence/progress20/'
CONTROL = 'docs/development/development_control.json'
EXECUTION = 'docs/development/execution_index.json'
MASTER = 'docs/development/MASTER_GOAL.md'
HAIR_INDEX = 'docs/development/portrait_hair_work_index.json'
HAIR_TASK = 'P2-PORTRAIT-HAIR-01'
IMMUTABLE_EVIDENCE = ('P1-AUDIT', 'GUARD-VERIFICATION')
SPECS = {
    'P1-QUALIFY-01': {
        'id': 'P1-ORDINARY-CURRENT', 'stem': 'p1-qualification', 'field': 'checks',
        'implementation_field': 'implementation_hash',
        'checks': ['source_recipe_part_camera_identity', 'blockout_checkpoint_local_edit',
                   'manual_edit_survives_detail', 'door_relation_collider_paths_two_views',
                   'material_light_invalidation_diagnosis', 'fresh_process_continue_independent_exports',
                   'same_source_continuation', 'ordinary_task_final_checks', 'two_actual_host_reviews'],
        'covers': ['P1-QUALIFY-01', 'P1-A01', 'P1-A02', 'P1-A03', 'P1-A04', 'P1-A05', 'P1-A06', 'P1-EXIT'],
        'scope': 'The original ordinary P1 room contract, all nine named exits and actual independent final reviews on the frozen current application.'},
    'INK-SOURCE-01': {
        'id': 'INK-SHARED-CURRENT', 'stem': 'ink-qualification', 'field': 'results',
        'implementation_field': 'implementation_hash',
        'checks': ['editable_source_splat_mesh_join', 'surface_edit_retention'],
        'covers': ['INK-SOURCE-01', 'INK-SHARED-SOURCE'],
        'scope': 'The original two bounded shared rigid-source Ink checks, with a separate actual image review.'},
    'P2-CLOTH-SURFACE-01': {
        'id': 'CLOTH-SURFACE-CURRENT', 'stem': 'cloth-surface-qualification', 'field': 'results',
        'implementation_field': 'implementation_hash',
        'checks': ['closed_cloth_metric_charts', 'cloth_paint_and_geometry_refinement_retention',
                   'cloth_native_glb_portable_agreement', 'cloth_multiview_causal_repair'],
        'covers': ['P2-CLOTH-SURFACE-01'],
        'scope': 'The original four cloth surface exits, including actual coarse, fine, diagnosis and portable image reviews; original resource failures remain retained.'},
    'P2-CLOTH-NORMAL-01': {
        'id': 'CLOTH-NORMAL-CURRENT', 'stem': 'cloth-normal-qualification', 'field': 'results',
        'implementation_field': 'implementation_hash',
        'checks': ['cloth_grazing_failure_causally_repaired', 'cloth_smooth_normal_policy_retained',
                   'cloth_native_glb_normal_fidelity', 'cloth_domain_paint_geometry_preserved',
                   'cloth_normal_portable_replay_verified'],
        'covers': ['P2-CLOTH-NORMAL-01'],
        'scope': 'The original five retained-cloth normal repair exits, current consumers and actual image review.'},
    'RENDER-CPU-REPLAY-01': {
        'id': 'CPU-REPLAY-CURRENT', 'stem': 'cpu-replay-qualification', 'field': 'results',
        'implementation_field': 'application_sha256',
        'checks': ['active_native_packet_width_measured', 'cpu_batches_keep_pixel_samples_within_native_task_spans',
                   'requested_total_samples_and_seed_schedule_reported', 'exact_current_original_portable_render_replay',
                   'existing_native_exr_and_renderer_regressions_pass'],
        'covers': ['RENDER-CPU-REPLAY-01'],
        'scope': 'The original five bounded CPU scheduling and replay checks on the current application. This does not close the original P6 phase exit.'},
    'P2-PORTRAIT-SURFACE-01': {
        'id': 'PORTRAIT-SURFACE-CURRENT', 'stem': 'portrait-surface-qualification', 'field': 'results',
        'implementation_field': 'implementation_hash',
        'checks': ['retained_portrait_source_identity_and_dependencies_verified',
                   'current_portrait_front_profile_back_elevated_views_actually_reviewed',
                   'one_owned_correction_preserves_manual_paint_and_unrelated_source',
                   'portrait_native_glb_portable_surface_agreement',
                   'same_sealed_observations_remeasured_after_causal_repair'],
        'covers': ['P2-PORTRAIT-SURFACE-01'],
        'scope': 'The original five retained portrait surface exits, with current native, independently read GLB, fresh portable consumers and actual final image review.'},
}
WORK_INDEXES = {
    'INK-SOURCE-01': 'docs/development/ink_surface_work_index.json',
    'P2-CLOTH-SURFACE-01': 'docs/development/cloth_surface_work_index.json',
    'P2-CLOTH-NORMAL-01': 'docs/development/cloth_normal_work_index.json',
    'RENDER-CPU-REPLAY-01': 'docs/development/cpu_render_replay_work_index.json',
    'P2-PORTRAIT-SURFACE-01': 'docs/development/portrait_surface_work_index.json',
}
HAIR_CHECKS = [
    'retained_hair_source_and_forehead_gap_bound',
    'front_profile_back_elevated_fringe_observations_actually_reviewed',
    'finite_owned_fringe_repair_closes_measured_gaps',
    'face_paint_rig_and_other_attachments_preserved',
    'hair_native_glb_portable_surface_agreement',
]
MUTABLE = {CONTROL, EXECUTION, MASTER, 'README.md', 'REPOSITORY_VERSION.json', *WORK_INDEXES.values(), HAIR_INDEX}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def sha_bytes(value):
    return hashlib.sha256(value).hexdigest()


def sha_file(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def relative(value):
    need(isinstance(value, str) and value and '\\' not in value, 'Invalid repository path')
    p = PurePosixPath(value)
    need(not p.is_absolute() and all(x not in ('', '.', '..') for x in p.parts), 'Unsafe repository path: ' + value)
    need(p.as_posix() == value, 'Noncanonical repository path: ' + value)
    return value


def destination(root, value):
    p = root / relative(value)
    need(p.resolve().is_relative_to(root.resolve()), 'Destination escapes isolated root: ' + str(p))
    return p


def retained_input(root, value):
    # The isolated checkout intentionally reads historical evidence through
    # directory symlinks to the original read-only repository. Authenticate its
    # bytes without ever using this path helper for a write destination.
    p = (root / relative(value)).resolve()
    need(p.is_file(), 'Missing retained read-only input: ' + str(p))
    return p


def read(path):
    return json.loads(Path(path).read_text())


def append_history(document, field, value):
    """Keep a prior history value intact before adding a new record.

    Existing list entries keep their order and values. A legacy dictionary (or
    other existing JSON value) is retained as one whole first record rather
    than flattening or discarding its keyed history.
    """
    if field not in document:
        document[field] = []
    elif not isinstance(document[field], list):
        document[field] = [copy.deepcopy(document[field])]
    document[field].append(copy.deepcopy(value))


def text_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from text_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from text_values(item)


def record(path, repo_path=None):
    path = Path(path)
    need(path.is_file(), 'Missing input: ' + str(path))
    return {'path': repo_path or str(path), 'sha256': sha_file(path), 'bytes': path.stat().st_size}


def replace_section(text, heading, body):
    marker = heading + '\n\n'
    need(text.count(marker) == 1, 'Expected exactly one section: ' + heading)
    start = text.index(marker) + len(marker)
    end = text.find('\n## ', start)
    if end < 0:
        end = len(text)
    return text[:start] + body.strip() + '\n\n' + text[end:].lstrip('\n')


class Reconciliation:
    def __init__(self, manifest_path):
        self.manifest_path = Path(manifest_path).resolve()
        self.manifest = read(self.manifest_path)
        m = self.manifest
        need(m.get('schema') == 'imaginery.progress20-metadata-manifest.v1', 'Wrong manifest schema')
        need(m['base_commit'] == BASE, 'Changed upstream requires a new reconciled version plan')
        need(m['application_hash'] == APPLICATION, 'Wrong frozen application')
        self.root = Path(m.get('repo_root', '/home/agent/imaginery-5e2d/repo')).resolve()
        self.publication = Path(m.get('publication_root', '/workspace/library-files/imaginery-task-5e2d/publication-files')).resolve()
        need(self.root != self.publication and not self.publication.is_relative_to(self.root), 'Publication staging must be outside repo')
        self.date = m.get('date', '2026-11-24')
        need(re.fullmatch(r'\d{4}-\d{2}-\d{2}', self.date) is not None, 'Invalid publication date')
        self.inputs, self.sources, self.outputs, self.original = {}, {}, {}, {}
        self.archive_part_paths = set()
        self.immutable_guard_inputs = {}
        self.numeric, self.reviews, self.wrappers, self.wrapper_records = {}, {}, {}, {}
        for name in sorted(MUTABLE - {HAIR_INDEX}):
            self.original[name] = destination(self.root, name).read_bytes()
        need(not destination(self.root, HAIR_INDEX).exists(), 'Hair work index already exists; reconcile it explicitly')
        self.control = json.loads(self.original[CONTROL])
        self.execution = json.loads(self.original[EXECUTION])
        self.tasks = {t['id']: t for t in self.control['tasks']}
        self.old_evidence = {e['id']: e for e in self.control['evidence']}

    def add_input(self, item, *, from_repo=False):
        path = relative(item['path'])
        need(type(item['bytes']) is int and item['bytes'] >= 0, 'Input byte count must be a nonnegative integer: ' + path)
        need(isinstance(item['sha256'], str) and re.fullmatch(r'[0-9a-f]{64}', item['sha256']) is not None,
             'Input SHA256 must be exact: ' + path)
        source = (self.root / path if from_repo else Path(item['source'])).resolve()
        need(path not in MUTABLE and not path.startswith(PREFIX + 'proofs/') and path != PREFIX + 'qualification-decision.json',
             'Mutable metadata cannot be an input to its own evidence: ' + path)
        actual = record(source, path)
        need(actual['sha256'] == item['sha256'] and actual['bytes'] == item['bytes'], 'Input bytes changed: ' + str(source))
        if path in self.inputs:
            need(self.inputs[path] == actual, 'Conflicting input destination: ' + path)
            return path
        if not path.startswith(PREFIX):
            need(record(retained_input(self.root, path), path) == actual, 'A non-evidence input would modify source: ' + path)
        self.inputs[path] = actual
        self.sources[path] = source
        return path

    def mapped(self, value):
        if value in self.inputs:
            return value
        p = Path(value)
        need(p.is_absolute(), 'Unmapped repository input: ' + value)
        matches = [name for name, source in self.sources.items() if source == p.resolve()]
        need(len(matches) == 1, 'Absolute proof source must have one direct-input mapping: ' + value)
        return matches[0]

    def input_json(self, value):
        path = self.mapped(value)
        return path, read(self.sources[path])

    def output(self, path, value):
        path = relative(path)
        need(path in MUTABLE or path.startswith(PREFIX), 'Out-of-scope metadata write: ' + path)
        need(path not in self.inputs and path not in self.outputs, 'Conflicting generated output: ' + path)
        self.outputs[path] = value if isinstance(value, bytes) else encoded(value)
        return {'path': path, 'sha256': sha_bytes(self.outputs[path]), 'bytes': len(self.outputs[path])}

    def validate_inputs(self):
        m = self.manifest
        for item in m['direct_inputs']:
            self.add_input(item)
        self.code_basis_path = self.add_input(m['code_basis'])
        need(self.code_basis_path == PREFIX + 'final-code-basis.json', 'Unexpected final code basis destination')
        basis = read(self.sources[self.code_basis_path])
        need(basis['implementation_hash'] == APPLICATION, 'Stale code basis')
        entries = basis['implementation_files']
        need(entries and len({e['label'] for e in entries}) == len(entries), 'Invalid implementation labels')
        need(canonical_digest([(e['label'], e['sha256']) for e in entries]) == APPLICATION, 'Implementation manifest digest mismatch')
        for entry in entries:
            self.add_input(entry, from_repo=True)
        # Use the unchanged application identity function as a completeness check,
        # so a new unlisted implementation file cannot hide behind the manifest.
        os.environ['IMAGINERY_ROOT'] = str(self.root)
        sys.path.insert(0, str(self.root / 'app'))
        from imaginery.provenance import implementation_hash
        need(implementation_hash() == APPLICATION, 'Actual frozen application changed')
        self.implementation_hash = implementation_hash
        archive = m['archive']
        self.archive_index = self.add_input(archive['index'])
        self.archive_verification = self.add_input(archive['verification'])
        index = read(self.sources[self.archive_index])
        verification = read(self.sources[self.archive_verification])
        need(index['schema'] == 'imaginery.multipart-zip.v1' and index['parts'], 'Unexpected or empty archive index')
        need(verification.get('verified') is True or verification.get('passed') is True, 'Archive verification did not pass')
        need(verification.get('all_part_bytes_verified') is True and verification.get('all_payload_bytes_verified') is True,
             'Archive verification must explicitly cover all parts and payloads')
        need(verification.get('index', {}).get('sha256') == self.inputs[self.archive_index]['sha256'], 'Archive verification has another index')
        if 'manifest_sha256' in verification:
            need(verification['manifest_sha256'] == index['manifest_sha256'], 'Archive manifest binding mismatch')
        part_source = Path(archive['parts_source_directory']).resolve()
        part_repo = relative(archive['parts_repository_directory'].rstrip('/'))
        need(part_repo.startswith(PREFIX) and str(PurePosixPath(self.archive_index).parent) == part_repo,
             'Archive parts and index must share the declared repository directory')
        need(PurePosixPath(self.archive_index).name == 'index.json', 'Multipart index must keep its original name')
        need(str(PurePosixPath(self.archive_verification).parent) != part_repo,
             'Verification receipt must stay outside the strict multipart directory')
        total = 0
        for number, part in enumerate(index['parts'], 1):
            need(part['name'] == 'part-%05d.bin' % number, 'Noncanonical archive part order')
            need(type(part['size']) is int and part['size'] > 0, 'Invalid archive part size')
            part_path = self.add_input({'source': str(part_source / part['name']), 'path': part_repo + '/' + part['name'],
                            'sha256': part['sha256'], 'bytes': part['size']})
            self.archive_part_paths.add(part_path)
            total += part['size']
        need(total == index['size'], 'Archive part size sum mismatch')
        self.archive = {'index': self.inputs[self.archive_index], 'verification': self.inputs[self.archive_verification],
                        'manifest_sha256': index['manifest_sha256'], 'part_count': len(index['parts']), 'bytes': total}
        # Preserve the original input-based proofs without changing their basis.
        for eid in IMMUTABLE_EVIDENCE:
            evidence = self.old_evidence[eid]
            need(evidence['basis_kind'] == 'inputs', 'Original tooling proof basis changed: ' + eid)
            path = retained_input(self.root, evidence['path'])
            need(sha_file(path) == evidence['sha256'], 'Original proof changed: ' + eid)
            self.immutable_guard_inputs[evidence['path']] = {**record(path, evidence['path']), 'source': str(path), 'materialized_source': str(path)}
            for item in evidence['inputs']:
                path = retained_input(self.root, item['path'])
                need(sha_file(path) == item['sha256'], 'Original tooling input changed: ' + item['path'])
                self.immutable_guard_inputs[item['path']] = {**record(path, item['path']), 'source': str(path), 'materialized_source': str(path)}
        expected_old = {SPECS[t]['id'] for t in ('P1-QUALIFY-01', 'INK-SOURCE-01', 'P2-CLOTH-SURFACE-01')}
        need({e['id'] for e in self.control['evidence'] if e['basis_kind'] == 'application'} == expected_old,
             'Unexpected application proof registry; do not silently drop it')
        for eid in expected_old:
            old = self.old_evidence[eid]
            need(sha_file(retained_input(self.root, old['path'])) == old['sha256'], 'Historical wrapper changed: ' + eid)

    def validate_proofs(self):
        proofs = self.manifest['proofs']
        need(set(proofs) == set(SPECS), 'Exactly six original task proof sources are required')
        for task_id, spec in SPECS.items():
            need(self.tasks[task_id]['exit_checks'] == spec['checks'], 'Original task exits changed: ' + task_id)
            p, data = self.input_json(proofs[task_id]['numeric_path'])
            need(data.get(spec['implementation_field']) == APPLICATION, 'Numeric proof is not current: ' + task_id)
            if 'passed' in data:
                need(data['passed'] is True, 'Numeric proof explicitly failed: ' + task_id)
            values = data[spec['field']]
            need(all(name in values and values[name] is True for name in spec['checks']), 'Original named check failed: ' + task_id)
            if task_id == 'P1-QUALIFY-01':
                need(data.get('full_P1_complete') is True, 'Original P1 summary is incomplete')
                need(all(value is True for value in values.values()), 'An original P1 supplementary check failed')
            for field in ('full_P2_complete', 'product_accepted'):
                if field in data:
                    need(data[field] is False, 'Unsupported global acceptance in ' + task_id)
            self.numeric[task_id] = {'path': p, 'data': data, 'results': {k: values[k] for k in spec['checks']}}
            rows, reviewers = [], set()
            for source in proofs[task_id].get('review_paths', []):
                rp, review = self.input_json(source)
                reviewer = review.get('reviewer') or review.get('reviewed_by')
                need(isinstance(reviewer, str) and reviewer.strip(), 'Actual review has no reviewer: ' + rp)
                need(any(review.get(k) for k in ('observations', 'observation', 'notes', 'finding', 'findings', 'images', 'reviewed_images')),
                     'Actual review has no observations: ' + rp)
                if 'implementation_hash' in review:
                    need(review['implementation_hash'] == APPLICATION, 'Stale actual review: ' + rp)
                if 'passed' in review:
                    need(review['passed'] is True, 'Actual review explicitly failed: ' + rp)
                for field in ('full_P2_complete', 'product_accepted'):
                    if field in review:
                        need(review[field] is False, 'Unsupported review acceptance: ' + rp)
                if 'qualification_summary_sha256' in review:
                    need(review['qualification_summary_sha256'] == self.inputs[p]['sha256'], 'Review binds another numeric proof: ' + rp)
                rows.append({'path': rp, 'data': review}); reviewers.add(reviewer)
            if task_id != 'RENDER-CPU-REPLAY-01':
                need(rows, 'Missing separate actual image review: ' + task_id)
            if task_id == 'P1-QUALIFY-01':
                need(len(reviewers) >= 2, 'P1 needs two actual independent reviewers')
            if task_id == 'P2-CLOTH-SURFACE-01':
                need(any(r['data'].get('results', {}).get('cloth_multiview_review_complete') is True for r in rows),
                     'Cloth surface actual multiview review is incomplete')
            if task_id == 'P2-CLOTH-NORMAL-01':
                need(any(r['data'].get('passed') is True for r in rows), 'Cloth normal actual review did not pass')
            self.reviews[task_id] = rows
        selection = self.manifest['next_task']
        self.selection_review, selected_review = self.input_json(selection['selection_review_path'])
        need(self.selection_review in {r['path'] for r in self.reviews['P2-PORTRAIT-SURFACE-01']},
             'Next task must cite the actual final portrait review')
        observation = selection['selection_observation']
        need(isinstance(observation, str) and observation.strip() and observation in set(text_values(selected_review)),
             'Next-task observation is not an exact retained review observation')
        self.selection_observation = observation
        self.next_reason = ('The final portrait review at ' + self.selection_review + ' records: ' + observation +
            ' Diagnose and repair the visible central forehead fringe gaps on the retained source through the common observation, owned-edit, native, GLB and portable path. Preserve the face, paint, rig and other attachments.')

    def build(self):
        self.validate_inputs(); self.validate_proofs()
        common_inputs = [{'path': k, 'sha256': v['sha256']} for k, v in sorted(self.inputs.items())]
        history = []
        for name, value in sorted(self.original.items()):
            history.append(self.output(PREFIX + 'inherited-metadata/' + name, value))
        for task_id, spec in SPECS.items():
            wrapper = {'schema': 'imaginery.current-application-qualification.v1', 'id': spec['id'],
                'task_id': task_id, 'basis_kind': 'application', 'implementation_hash': APPLICATION,
                'covers': spec['covers'], 'inputs': common_inputs, 'results': self.numeric[task_id]['results'],
                'numeric_source': {**self.inputs[self.numeric[task_id]['path']], 'value_field': spec['field']},
                'actual_reviews': [self.inputs[r['path']] for r in self.reviews[task_id]],
                'final_code_basis': self.inputs[self.code_basis_path], 'complete_raw_archive': self.archive,
                'scope': spec['scope'], 'historical_evidence_rewritten': False,
                'full_P2_complete': False, 'product_accepted': False}
            if task_id == 'P1-QUALIFY-01':
                wrapper['full_P1_complete'] = True
            path = PREFIX + 'proofs/' + spec['stem'] + '.json'
            self.wrappers[task_id] = wrapper
            self.wrapper_records[task_id] = self.output(path, wrapper)
        control = copy.deepcopy(self.control)
        tasks = {t['id']: t for t in control['tasks']}
        control['evidence'] = [copy.deepcopy(self.old_evidence[e]) for e in IMMUTABLE_EVIDENCE]
        for task_id, spec in SPECS.items():
            wrapper = self.wrappers[task_id]; entry = self.wrapper_records[task_id]
            control['evidence'].append({'id': spec['id'], 'path': entry['path'], 'sha256': entry['sha256'],
                'basis_kind': 'application', 'implementation_hash': APPLICATION,
                'covers': copy.deepcopy(wrapper['covers']), 'inputs': copy.deepcopy(wrapper['inputs']),
                'checks': [{'name': key, 'pointer': '/results/' + key, 'equals': wrapper['results'][key]} for key in spec['checks']]})
            task = tasks[task_id]
            task.setdefault('selection_reason_at_admission', task['reason'])
            if 'independent_ready_reason' in task:
                task.setdefault('independent_ready_reason_at_admission', task.pop('independent_ready_reason'))
            task['reason'] = spec['scope']
            task['status'] = 'completed'; task['evidence'] = [spec['id']]
            if PREFIX not in task['allowed_paths']:
                task['allowed_paths'].append(PREFIX)
            task['shared_evidence_scope'] = 'The progress20 namespace preserves common final application inputs, scoped proof wrappers, actual reviews, regression receipts, complete content-addressed raw evidence, archive tools and failure history for the six completed tasks.'
            task['completion'] = {'implementation_hash': APPLICATION, 'proof': entry, 'results': self.numeric[task_id]['results']}
        portrait_task = tasks['P2-PORTRAIT-SURFACE-01']
        if HAIR_INDEX not in portrait_task['allowed_paths']:
            portrait_task['allowed_paths'].append(HAIR_INDEX)
        portrait_task['continuation_metadata_scope'] = 'The hair work index records the next bounded task selected by the actual final portrait review. It adds no hair implementation to this publication.'
        need(HAIR_TASK not in tasks, 'Hair task already registered')
        root_paths = ['README.md', 'REPOSITORY_VERSION.json', MASTER, EXECUTION, CONTROL, HAIR_INDEX]
        hair = {'id': HAIR_TASK, 'phase': 'P2', 'requirement_ids': ['P2-EXIT'],
            'depends_on': ['P2-PORTRAIT-SURFACE-01', 'P2-CLOTH-NORMAL-01'], 'status': 'pending',
            'reason': self.next_reason, 'exit_checks': HAIR_CHECKS,
            'allowed_paths': root_paths + ['app/imaginery/appearance_hair.py', 'app/imaginery/appearance_surface_attachment.py',
                'app/imaginery/actor_surface.py', 'app/imaginery/authoring_session.py',
                'tests/test_portrait_hair_v051.py', 'tools/qualify_portrait_hair_v051.py', 'evidence/portrait-hair-v051/'],
            'evidence': [], 'selection_evidence': self.selection_review, 'work_index': HAIR_INDEX,
            'finite_scope': 'Diagnose the visible central forehead fringe gaps on the same retained portrait. Pin the current source, pose, four dedicated cameras and render settings before any edit. Test at most three declared source-owned candidates and stop at the first candidate meeting every sealed criterion. Preserve the face, existing manual paint, rig and all other attachments; verify native, independent GLB and fresh portable consumers.',
            'implementation_started': False}
        control['tasks'].append(hair)
        control.update(basis_commit=BASE, implementation_hash=APPLICATION, selected_next=HAIR_TASK,
                       active_phase='P2', active_slice='retained_portrait_forehead_fringe', active_work_index=CONTROL)
        control['publication'] = {'completed_tasks': list(SPECS), 'shared_evidence_path': PREFIX,
            'scope_explanation': 'One reconciled progress publication contains six independently scoped current proof wrappers and their shared retained archive. Pending hair work contributes only evidence-derived continuation metadata.'}
        control['claims'] = {'full_P1_complete': True, 'full_P2_complete': False, 'product_accepted': False}
        append_history(control, 'reconciliation_history', {'prior_implementation_hash': self.control['implementation_hash'],
            'prior_selected_next': self.control['selected_next'], 'preserved_metadata': history,
            'replaced_current_application_entries': [{k: e[k] for k in ('id', 'path', 'sha256', 'implementation_hash', 'covers')}
                for e in self.control['evidence'] if e['basis_kind'] == 'application'],
            'historical_wrapper_files_unchanged': True})
        for eid in IMMUTABLE_EVIDENCE:
            need(next(e for e in control['evidence'] if e['id'] == eid) == self.old_evidence[eid], 'Input-based evidence was altered')
        need(control['requirements'] == self.control['requirements'], 'Original requirements were altered')
        self.output(CONTROL, control)
        self.hair_index(hair)
        for task_id, path in WORK_INDEXES.items():
            document = json.loads(self.original[path])
            superseded = {}
            for key in ('resume', 'causal_selection', 'local_publication_state', 'hosted_ci_status',
                        'basis_progress', 'local_baseline_commit', 'upstream_basis_commit',
                        'current_proof', 'actual_visual_review', 'current_P1_proof', 'current_Ink_proof',
                        'qualification_decision', 'p1_revalidation', 'next_task', 'next_selection',
                        'application_implementation_hash'):
                if key in document:
                    superseded[key] = document.pop(key)
            append_history(document, 'qualification_history', {'prior_metadata': next(h for h in history if h['path'].endswith('/' + path)),
                'prior_implementation_hash': document.get('implementation_hash', document.get('application_basis')),
                'superseded_current_fields': superseded})
            document.update(state='qualified_for_progress20_publication', status='completed',
                implementation_hash=APPLICATION, application_basis=APPLICATION, application_implementation_hash=APPLICATION,
                basis_commit=BASE, repository_progress_version=VERSION, repository_version=VERSION,
                qualification_proof=self.wrapper_records[task_id]['path'], completed_results=self.numeric[task_id]['results'],
                acceptance=self.numeric[task_id]['results'], next_selected_task=HAIR_TASK, next_task=HAIR_TASK,
                next_selection=self.selection_review, current_proof=self.wrapper_records[task_id]['path'],
                current_P1_proof=self.wrapper_records['P1-QUALIFY-01']['path'],
                current_Ink_proof=self.wrapper_records['INK-SOURCE-01']['path'],
                p1_revalidation=self.wrapper_records['P1-QUALIFY-01']['path'],
                qualification_decision=PREFIX + 'qualification-decision.json',
                actual_visual_review=[self.inputs[r['path']] for r in self.reviews[task_id]],
                full_P2_complete=False, product_accepted=False, publication_state='prepared_for_publication',
                hosted_ci_status='not_claimed_before_publication',
                local_publication_state='The original task exits are qualified on the frozen final application. Final metadata is prepared for the exact-base guard and publication; no hosted CI result is claimed.')
            for step in document.get('steps', []):
                publish = 'publish' in (step.get('objective', '') + ' ' + step.get('action', '')).lower()
                step['state'] = 'prepared_for_publication' if publish else 'verified_on_current_application'
                if 'status' in step:
                    step['status'] = step['state']
            document['current_qualification'] = {'implementation_hash': APPLICATION, 'proof': self.wrapper_records[task_id],
                'actual_reviews': [self.inputs[r['path']] for r in self.reviews[task_id]], 'original_exit_checks_unchanged': True}
            self.output(path, document)
        decision = {'schema': 'imaginery.progress20-qualification-decision.v1', 'goal_id': control['goal_id'],
            'repository_version': VERSION, 'base_commit': BASE, 'implementation_hash': APPLICATION,
            'completed_tasks': list(SPECS), 'proofs': self.wrapper_records,
            'results': {task: row['results'] for task, row in self.numeric.items()},
            'original_exit_checks_unchanged': True, 'input_based_p1_audit_and_guard_unchanged': True,
            'complete_raw_archive': self.archive, 'preserved_unpublished_metadata': history,
            'selected_next': HAIR_TASK, 'selection_review': self.inputs[self.selection_review],
            'selection_observation': self.selection_observation, 'hair_implementation_started': False,
            'full_P1_complete': True, 'full_P2_complete': False, 'product_accepted': False,
            'publication_state': 'prepared_for_publication', 'hosted_ci_claimed': False,
            'manifest_sha256': sha_file(self.manifest_path),
            'scope': 'Six current bounded qualifications are reconciled without rewriting historical source evidence or asserting full P2 or product acceptance.'}
        decision_record = self.output(PREFIX + 'qualification-decision.json', decision)
        self.update_execution(control, decision_record, history)
        version = json.loads(self.original['REPOSITORY_VERSION.json'])
        version.update(repository_version=VERSION, progress_sequence=20, date=self.date,
            change_scope='retained_cloth_normals_portrait_surface_cpu_replay_and_current_prerequisites',
            application_version='0.5.1', application_implementation_hash=APPLICATION,
            previous_published_commit=BASE, application_changed=True, project_schema_changed=False,
            project_schema_version_changed=False, historical_evidence_rewritten=False,
            qualification_decision=decision_record['path'], qualification_decision_sha256=decision_record['sha256'],
            publication_state='prepared_for_publication', product_accepted=False,
            summary=self.summary_lines())
        self.output('REPOSITORY_VERSION.json', version)
        self.update_prose(decision_record)
        self.validate_plan(control)
        return self

    def summary_lines(self):
        return [
            'The original P1 room, shared-source Ink and cloth surface qualifications pass on the same frozen final application, with actual image reviews retained separately.',
            'The retained cloth normal repair passes its five original source, visual, native/GLB and portable checks.',
            'The retained portrait surface repair passes its five original source, dedicated-view, owned-repair and consumer checks.',
            'The bounded CPU packet scheduling and replay task passes its original five checks, including current original/portable equality.',
            'Complete raw records, failed attempts, source bases and inherited unpublished metadata remain retained with authenticated archive and direct proof bindings.',
            'The actual final portrait review selects the pending central forehead fringe repair. Full P2 and product acceptance remain open.'
        ]

    def hair_index(self, task):
        actions = [
            ('PH01', [], 'Authenticate the retained final portrait and bind the visible gap',
             'Read the exact final source, attachments, paint, rig and final review. Retain hashes and seal the same pose, four cameras, settings and measurable gap observations before edits.', HAIR_CHECKS[:2]),
            ('PH02', ['PH01'], 'Diagnose a finite source-owned correction',
             'Declare at most three bounded candidates and their expected measurable effect before executing any edit. Use the common observation and owned-edit route; reject candidates that alter protected source.', HAIR_CHECKS[2:4]),
            ('PH03', ['PH02'], 'Verify the selected correction through real consumers',
             'Repeat the sealed native views, independently read the actual exported GLB, and open a portable bundle in a fresh process. Compare the corrected gap and all protected source and attachment fields.', [HAIR_CHECKS[4]]),
            ('PH04', ['PH01', 'PH02', 'PH03'], 'Record the bounded qualification and next observed frontier',
             'Retain failures and actual image review. Close only the five declared checks and reconcile the original P2 obligations without claiming full product acceptance.', HAIR_CHECKS),
        ]
        document = {'schema': 'imaginery.portrait-hair-work-index.v1', 'goal_id': self.control['goal_id'],
            'task_id': HAIR_TASK, 'state': 'pending_not_implemented', 'implementation_started': False,
            'application_basis': APPLICATION, 'original_requirements': ['P2-EXIT'],
            'depends_on': task['depends_on'], 'selection_evidence': self.inputs[self.selection_review],
            'selection_observation': self.selection_observation, 'reason': self.next_reason,
            'scope': task['finite_scope'], 'candidate_budget': 3,
            'steps': [{'id': i, 'depends_on': deps, 'objective': objective, 'action': action,
                       'checks': checks, 'state': 'pending'} for i, deps, objective, action, checks in actions],
            'acceptance_details': {
                'retained_hair_source_and_forehead_gap_bound': 'Authenticate all retained source dependencies and seal the central fringe ROI, visible-gap component definition, pose, four cameras and original render settings before editing. The detector and target may not be relaxed after observing a candidate.',
                'front_profile_back_elevated_fringe_observations_actually_reviewed': 'Directly inspect all four baseline and all four selected-candidate native views and retain their byte identities and actual observations.',
                'finite_owned_fringe_repair_closes_measured_gaps': 'Evaluate at most three predeclared source-owned candidates. The selected candidate has zero remaining instances of the sealed central fringe gap defect in the front and elevated target ROIs, with actual image review confirming the measured interpretation.',
                'face_paint_rig_and_other_attachments_preserved': 'There are zero differences in the protected face geometry, existing paint data, rig, other attachment source records and unrelated source fields. Only declared owned hair changes, their validated derived references and the normal revision bookkeeping may change.',
                'hair_native_glb_portable_surface_agreement': 'All existing independent source/GLB checks pass without widening their tolerances. A fresh portable consumer preserves the selected source and dependencies and reproduces the fixed native PNG and raw film exactly.'},
            'acceptance': {key: False for key in HAIR_CHECKS}, 'full_P2_complete': False, 'product_accepted': False}
        self.output(HAIR_INDEX, document)

    def update_execution(self, control, decision, history):
        execution = copy.deepcopy(self.execution)
        old_current = {k: copy.deepcopy(execution.get(k)) for k in ('repository_progress_version', 'active_phase', 'active_slice',
            'active_work_index', 'next_task_ids', 'next_dependency_ready_work', 'current_development_findings', 'current_update',
            'open_obligations', 'completed_in_slice')}
        old_current['unpublished_metadata_reconciliation'] = True
        append_history(execution, 'continuation_history', old_current)
        for current, historic in (('verification', 'verification_history'), ('native_checkpoint', 'native_checkpoint_history'),
                                  ('current_diagnosis_checkpoint', 'current_diagnosis_checkpoint_history')):
            if current in execution:
                append_history(execution, historic, execution[current])
        for field in ('goal_id', 'active_phase', 'active_slice', 'active_work_index'):
            execution[field] = control[field]
        execution.update(control['claims'])
        execution.update(date=self.date, repository_progress_version=VERSION, upstream_checked=BASE,
            next_task_ids=[HAIR_TASK], next_dependency_ready_work=[HAIR_TASK + ': ' + self.next_reason],
            current_development_findings=self.summary_lines(), findings_in_current_attempt=self.summary_lines(),
            development_control=CONTROL, completed_publication_tasks=list(SPECS))
        execution['current_update'] = {'version': VERSION, 'publication_state': 'prepared_for_publication',
            'previous_published_commit': BASE, 'application_changed': True, 'application_version': '0.5.1',
            'implementation_hash': APPLICATION, 'scope': 'retained_cloth_normals_portrait_surface_cpu_replay_and_current_prerequisites',
            'decision': decision['path'], 'decision_sha256': decision['sha256'], 'historical_evidence_rewritten': False,
            'product_accepted': False, 'published_commit_sha': None,
            'publication_record': 'Exact upstream and overlay must be checked before the expected-SHA ref update; hosted CI is recorded after publication.'}
        execution['verification'] = {'implementation_hash': APPLICATION, 'proofs': self.wrapper_records,
            'task_results': {task: row['results'] for task, row in self.numeric.items()}, 'archive': self.archive,
            'actual_reviews': {task: [self.inputs[r['path']] for r in rows] for task, rows in self.reviews.items()},
            'regression_records': [self.inputs[k] for k in sorted(self.inputs) if 'regression' in k.lower()],
            'continuation_guard': 'Final exact-base guard and hosted CI are separate publication steps; this generator does not claim their execution.'}
        execution['native_checkpoint'] = {'implementation_hash': APPLICATION, 'proofs': self.wrapper_records,
            'actual_portrait_review': self.inputs[self.selection_review], 'product_accepted': False}
        execution['current_diagnosis_checkpoint'] = {'state': 'six_original_task_scopes_qualified_pending_hair_diagnosis',
            'implementation_hash': APPLICATION, 'normal_repair_qualified': True,
            'portrait_surface_repair_qualified': True, 'selection_evidence': self.inputs[self.selection_review],
            'next_selection': HAIR_TASK, 'hair_implementation_started': False}
        execution['reconciled_unpublished_metadata'] = history
        execution['completed_in_current_publication'] = self.summary_lines()
        execution['completed_in_slice'] = self.summary_lines()
        obligations = []
        for text in execution.get('open_obligations', []):
            if text.startswith('Original P1 remains qualified'):
                text = 'Original P1 is qualified on the final application. All six publication task scopes are complete; full P2 and final character, game and film acceptance remain open.'
            elif text.startswith('The retained character is an editable cropped'):
                text = 'The retained portrait remains a bounded edited character source. Complete body anatomy and final character quality remain open.'
            elif 'the cut shoulder/neck geometry remain visible' in text:
                text = ('Current retained portrait frontier: ' + self.selection_observation +
                    ' Earlier lid, optics and anatomy obligations keep their original scope and evidence and are not closed by this bounded surface qualification.')
            obligations.append(text)
        execution['open_obligations'] = obligations
        if isinstance(execution.get('bounded_qualification'), dict):
            execution['bounded_qualification'].update(current_milestone_scope=execution['current_update']['scope'],
                current_milestone_decision=decision['path'], full_P1_complete=True, full_P2_complete=False, product_accepted=False)
        self.output(EXECUTION, execution)

    def update_prose(self, decision):
        readme = self.original['README.md'].decode()
        marker = 'Phiên bản repo: [v0.5.1-progress.19]('
        need(marker in readme, 'README progress.19 history boundary missing')
        retained_history = readme[readme.index(marker):]
        year, month, day = self.date.split('-')
        summary = (
            '# Imaginery Studio\n\n'
            'Phiên bản repo: [v0.5.1-progress.20](REPOSITORY_VERSION.json), ngày ' + day + '/' + month + '/' + year + '. Phiên bản ứng dụng: 0.5.1.\n\n'
            '## Rèm, nguồn chân dung và mở lại trên cùng bản mã\n\n'
            'P1, Ink, miền bề mặt rèm, sửa pháp tuyến rèm, bề mặt chân dung và đối chiếu render CPU đã được kiểm trên cùng bản mã hiện hành. Mỗi phạm vi giữ nguyên các điều kiện hoàn thành gốc, nguồn đo và nhận xét ảnh thực.\n\n'
            'Nguồn rèm giữ hình học, miền bề mặt và nét sơn qua chỉnh sửa, GLB và dự án mở lại. Nguồn chân dung đi qua các góc quan sát riêng, phép sửa có chủ sở hữu, bộ đọc GLB độc lập và tiến trình mở portable mới. Các lượt lỗi, kết quả cũ và bản mã đã tạo ra chúng được giữ trong hồ sơ.\n\n'
            'P1 đã hoàn thành theo hợp đồng gốc. P2 tổng thể và nghiệm thu sản phẩm còn mở. Điểm tiếp tục là chẩn đoán và sửa các khe tóc mái ở giữa trán đã ghi trong ảnh chân dung cuối, giữ khuôn mặt, nét sơn, rig và các attachment khác. Mốc này chưa triển khai việc tóc mới.\n\n')
        for item in self.manifest.get('readme_images', []):
            path = self.mapped(item['path'])
            need(Path(path).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'), 'README image must be an actual mapped raster file')
            summary += '![' + item['alt'].replace(']', '') + '](' + path + ')\n\n'
        summary += ('[Bằng chứng hiện hành](' + decision['path'] + ') · [Nhận xét chân dung cuối](' + self.selection_review +
                    ') · [Công việc hiện hành](' + CONTROL + ') · [Kế hoạch tóc mái](' + HAIR_INDEX + ')\n\n')
        self.output('README.md', (summary + retained_history).encode())
        master = self.original[MASTER].decode()
        current = ('Điểm tiếp tục hiện hành là P2-PORTRAIT-HAIR-01 trong [development_control.json](development_control.json). '
            'Mốc v0.5.1-progress.20 đã đối chiếu đủ điều kiện gốc của P1, Ink, miền bề mặt rèm, pháp tuyến rèm, bề mặt chân dung và render CPU trên cùng bản mã hiện hành. '
            'Nhận xét chân dung cuối ghi các khe tóc mái ở giữa trán; công việc mới sẽ chẩn đoán và sửa vùng này trên nguồn đã giữ, qua đường quan sát, owned edit, native, GLB và portable chung. '
            'Khuôn mặt, nét sơn, rig và các attachment khác phải được giữ. Chưa triển khai phép sửa tóc trong mốc này. P1 đã hoàn thành; P2 tổng thể và nghiệm thu sản phẩm còn mở.')
        master = replace_section(master, '## Trạng thái phải đọc trước khi tiếp tục',
            current + '\n\n' + master.split('## Trạng thái phải đọc trước khi tiếp tục\n\n', 1)[1].split('\n\n', 1)[1].split('\n## ', 1)[0])
        progress_body = ('Sáu phạm vi đã được kiểm bằng các bằng chứng gắn đúng implementation hiện hành. '
            'Các điều kiện P1/P2/P6 và sản phẩm gốc không đổi; bằng chứng e502 cùng các lượt chưa đạt được giữ nguyên. '
            '[Hồ sơ hợp nhất](../../' + decision['path'] + ') nối các phép đo, review ảnh thực và archive đã kiểm.\n\n' + current)
        master = replace_section(master, '## Điểm tiếp tục sau v0.5.1-progress.20', progress_body)
        self.output(MASTER, master.encode())

    def validate_plan(self, control):
        need(self.implementation_hash() == APPLICATION, 'Application changed during metadata preparation')
        execution = json.loads(self.outputs[EXECUTION]); version = json.loads(self.outputs['REPOSITORY_VERSION.json'])
        for field in ('goal_id', 'active_phase', 'active_slice', 'active_work_index'):
            need(execution[field] == control[field], 'Continuation field drift: ' + field)
        for field, value in control['claims'].items():
            need(execution[field] is value, 'Completion claim drift: ' + field)
        need(execution['next_dependency_ready_work'] == [HAIR_TASK + ': ' + self.next_reason], 'Continuation reason drift')
        need(version['application_implementation_hash'] == APPLICATION, 'Version basis drift')
        for name, original in self.original.items():
            need(destination(self.root, name).read_bytes() == original, 'Metadata changed while preparing: ' + name)
        for entry in control['evidence']:
            if entry['basis_kind'] != 'application':
                continue
            wrapper = json.loads(self.outputs[entry['path']])
            need(sha_bytes(self.outputs[entry['path']]) == entry['sha256'], 'Wrapper SHA drift')
            for field in ('covers', 'inputs', 'implementation_hash', 'basis_kind'):
                need(wrapper[field] == entry[field], 'Wrapper/control disagreement: ' + field)
        need(set(control['publication']['completed_tasks']) == set(SPECS), 'Publication task set drift')

    def plan(self):
        compact_paths = self.compact_repo_inputs()
        return {'schema': 'imaginery.progress20-metadata-plan.v1', 'applied': False,
            'base_commit': BASE, 'implementation_hash': APPLICATION, 'repository_version': VERSION,
            'repo_root': str(self.root), 'publication_root': str(self.publication),
            'completed_tasks': list(SPECS), 'selected_next': HAIR_TASK,
            'input_count': len(self.inputs), 'input_bytes': sum(x['bytes'] for x in self.inputs.values()),
            'generated_files': [{'path': p, 'sha256': sha_bytes(b), 'bytes': len(b)} for p, b in sorted(self.outputs.items())],
            'direct_input_origins': [{**self.inputs[p], 'source': str(self.sources[p]),
                'materialized_source': str(self.publication / p) if p.startswith(PREFIX) else str(self.sources[p])}
                for p in sorted(self.inputs)],
            'immutable_guard_input_origins': [self.immutable_guard_inputs[p] for p in sorted(self.immutable_guard_inputs)],
            'isolated_repo_evidence_inputs_omitted_from_ram_copy': sorted(p for p in self.inputs if p.startswith(PREFIX) and p not in compact_paths),
            'guard_root_policy': 'Run the final guard in the complete disk-backed sparse stage, using materialized_source from this report. The isolated repo intentionally does not duplicate bulk evidence inputs.',
            'no_application_changes': True, 'historical_evidence_rewritten': False,
            'full_P1_complete': True, 'full_P2_complete': False, 'product_accepted': False,
            'guard_or_tests_executed': False, 'remote_mutations': False}

    def compact_repo_inputs(self):
        remaining = self.manifest.get('compact_repo_input_budget_bytes', 8 * 1024 * 1024)
        need(type(remaining) is int and remaining >= 0, 'Invalid compact input copy budget')
        paths = set()
        for path, item in sorted(self.inputs.items()):
            if path.startswith(PREFIX) and path not in self.archive_part_paths and item['bytes'] <= min(512 * 1024, remaining):
                paths.add(path); remaining -= item['bytes']
        return paths

    def apply(self):
        # Preflight every destination before writing any byte. Existing historical
        # inputs are never replaced. New evidence destinations may be identical.
        compact_paths = self.compact_repo_inputs()
        publication_anchor = self.publication
        while not publication_anchor.exists():
            publication_anchor = publication_anchor.parent
        publication_device = publication_anchor.stat().st_dev
        for path in self.archive_part_paths:
            need(self.sources[path].stat().st_dev == publication_device,
                 'Archive part must be on the publication filesystem before applying metadata: ' + str(self.sources[path]))
        for root in (self.root, self.publication):
            for path, value in self.outputs.items():
                target = destination(root, path)
                if target.exists():
                    expected = self.original.get(path) if root == self.root else None
                    need(target.read_bytes() in tuple(x for x in (expected, value) if x is not None),
                         'Unexpected existing metadata destination: ' + str(target))
            for path, item in self.inputs.items():
                if not path.startswith(PREFIX) or (root == self.root and path not in compact_paths):
                    continue
                target = destination(root, path)
                if target.exists():
                    need(record(target, path) == item, 'Existing evidence differs: ' + str(target))
        for path, item in self.inputs.items():
            if not path.startswith(PREFIX):
                continue
            source = self.sources[path]
            for root in (self.root, self.publication):
                if root == self.root and path not in compact_paths:
                    continue
                target = destination(root, path)
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(source, target)
                except OSError:
                    # A metadata action must not silently duplicate a bulk archive.
                    need(path not in self.archive_part_paths, 'Archive parts must already be on the publication filesystem: ' + str(source))
                    need(item['bytes'] <= 4 * 1024 * 1024, 'Large input needs a same-filesystem hardlink: ' + str(source))
                    with source.open('rb') as src, target.open('xb') as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                need(record(target, path) == item, 'Materialized evidence mismatch: ' + str(target))
        for path, value in self.outputs.items():
            for root in (self.root, self.publication):
                target = destination(root, path); target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() and target.read_bytes() == value:
                    continue
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.progress20-', delete=False) as stream:
                    temporary = Path(stream.name); stream.write(value); stream.flush(); os.fsync(stream.fileno())
                temporary.replace(target)
        need(self.implementation_hash() == APPLICATION, 'Application changed during metadata materialization')
        result = self.plan(); result['applied'] = True
        result['scope'] = 'Only declared metadata and new progress20 evidence copies were written. Exact-base guard and publication remain owner steps.'
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='Write the fully validated plan; default is read-only validation')
    parser.add_argument('--report', type=Path, help='Optional result file outside the repo and publication staging')
    args = parser.parse_args()
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.dont_write_bytecode = True
    reconciler = Reconciliation(args.manifest).build()
    if args.report:
        target = args.report.resolve()
        need(not target.exists(), 'Report destination already exists')
        need(not target.is_relative_to(reconciler.root) and not target.is_relative_to(reconciler.publication), 'Report must be outside publication roots')
    report = reconciler.apply() if args.apply else reconciler.plan()
    if args.report:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('x') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2); stream.write('\n')
    print(json.dumps({k: v for k, v in report.items() if k not in (
        'direct_input_origins', 'immutable_guard_input_origins', 'generated_files', 'isolated_repo_evidence_inputs_omitted_from_ram_copy')}
        | {'generated_file_count': len(report['generated_files']),
           'bulk_inputs_kept_off_ram_repo': len(report['isolated_repo_evidence_inputs_omitted_from_ram_copy'])},
        ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

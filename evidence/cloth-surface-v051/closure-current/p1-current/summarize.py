"""Seal the completed original P1 run from actual receipts and reviewed images."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[3]
BASE = Path(__file__).resolve().parent
OUT = BASE / 'attempt_a'
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
from imaginery.provenance import implementation_hash


def load(path):
    return json.loads(Path(path).read_text())


def identity(path):
    path = Path(path).resolve()
    return {'path': path.relative_to(ROOT).as_posix(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'bytes': path.stat().st_size}


def main():
    target = BASE / 'revalidation-receipt.json'
    if target.exists():
        raise FileExistsError('Preserve the completed receipt')
    basis = load(BASE / 'sealed-basis.json')
    summary = load(OUT / 'qualification-summary.json')
    loop = load(OUT / 'completed-loop.json')
    request = load(OUT / 'final-review-request-result.json')
    expected = basis['implementation_hash']
    assert implementation_hash() == summary['implementation_hash'] == expected
    assert all(value is True for value in summary['checks'].values())
    assert loop['accepted'] is True and loop['status'] == 'completed'
    probe_hashes = {name: identity(ROOT / name)['sha256'] for name in basis['original_probe_hashes']}
    assert probe_hashes == basis['original_probe_hashes']
    runners = [(p, load(p)) for p in sorted(OUT.glob('runner-*.json'))]
    assert len(runners) == 18
    assert all(r['status'] == 'completed' and r['implementation_hash'] == expected
               and r['implementation_hash_after'] == expected for _, r in runners)
    reviews = []
    for name in ['final-workflow.json', 'final-independent.json']:
        path = BASE / 'reviews' / name
        value = load(path)
        assert value['request_id'] == request['request_id'] and len(value['observations']) == 28
        rows = value['observations']
        assert all(row['finding'] == 'observed_clear' for row in rows)
        reviews.append({**identity(path), 'reviewer': value['reviewer'],
                        'observations': len(rows), 'defects': 0, 'uncertain': 0,
                        'actual_full_size_inspection': True})
    assert len({r['reviewer'] for r in reviews}) == 2
    image_records, jobs = [], []
    for view in request['views']:
        image = BASE / 'final-images' / (view['id'] + '.png')
        assert identity(image)['sha256'] == identity(view['path'])['sha256'] == view['sha256']
        job_path = Path(view['path']).parent / 'job.json'
        job = load(job_path)
        assert job['status'] == 'completed' and job['settings']['width'] == 960
        assert job['settings']['height'] == 720 and job['settings']['spp'] == 64
        jobs.append(job)
        image_records.append({**identity(image), 'id': view['id'],
            'source_frame': identity(view['path'])['path'], 'dimensions': [960, 720],
            'job_id': job['id']})
    assert len(image_records) == 7
    checks = []
    for gate_id, gate in [*loop['gates'].items(), ('__final__', loop['final'])]:
        assert gate['status'] == 'accepted'
        for round_id, identifiers in gate['accepted']['round_receipt_ids'].items():
            for receipt_id in identifiers:
                path = Path(loop['receipt_index'][receipt_id]['path'])
                receipt = load(path)
                assert receipt['status'] == 'passed'
                expected_phase = 'final_check' if gate_id == '__final__' else 'check'
                assert receipt['phase'] == expected_phase
                assert receipt['gate_id'] == gate_id and receipt['round'] == int(round_id)
                checks.append({**identity(path), 'id': receipt_id, 'gate_id': gate_id,
                               'round': int(round_id), 'check_id': receipt['check_id'], 'passed': True})
    exports = []
    export_root = BASE / 'exports'
    export_root.mkdir(exist_ok=False)
    for receipt_name, filename in [('model-result.json', 'room.glb'), ('bundle-result.json', 'room.imaginery.zip')]:
        source_receipt = OUT / receipt_name
        result = load(source_receipt)
        shutil.copy2(result['path'], export_root / filename)
        assert identity(export_root / filename)['sha256'] == identity(result['path'])['sha256']
        exports.append({**identity(export_root / filename), 'consumer_receipt': identity(source_receipt)['path']})
    plan_path = BASE / 'plan.json'
    plan = load(plan_path)
    plan['status'] = 'completed_verified_on_frozen_implementation'
    plan['actual_phase_invocations'] = len(runners)
    plan_path.write_text(json.dumps(plan, indent=2) + '\n')
    named_inputs = [BASE / name for name in ['run_p1.py', 'verify_runtime.py', 'summarize.py',
        'plan.json', 'sealed-basis.json', 'runtime-verification.json']]
    named_inputs += [OUT / name for name in ['qualification-summary.json', 'completed-loop.json',
        'task-created-result.json', 'sealed-goal.json', 'final-source.json',
        'final-review-request-result.json', 'actual-review-inspection-result.json',
        'create-summary.json', 'edit-summary.json', 'pause-summary.json', 'reopen-summary.json',
        'space-summary.json', 'final-space-summary.json', 'diagnosis/prepare-summary.json',
        'diagnosis/apply-summary.json', 'portable-reopen-summary.json',
        'independent-glb-arrays.json', 'finish-summary.json', 'model-result.json', 'bundle-result.json']]
    named_inputs += [ROOT / name for name in probe_hashes]
    named_inputs += list((BASE / 'reviews').glob('*.json'))
    named_inputs += [p for p, _ in runners]
    named_inputs += list((BASE / 'logs').glob('*.log'))
    inputs = [identity(p) for p in sorted(set(named_inputs))]
    original_checks = plan['original_exit_checks']
    assert len(original_checks) == 9 and all(summary['checks'][k] for k in original_checks)
    receipt = {
        'schema': 'imaginery.p1-current-implementation-revalidation.v1', 'basis_kind': 'application',
        'implementation_hash': expected,
        'covers': ['P1-QUALIFY-01', 'P1-A01', 'P1-A02', 'P1-A03', 'P1-A04', 'P1-A05', 'P1-A06', 'P1-EXIT'],
        'scope': 'Fresh complete original ordinary P1 room execution on the corrected cloth-surface application. Original probes and task contract unchanged; both AI hosts actually inspected all seven current final images.',
        'prior_published_commit': basis['prior_published_commit'], 'original_evidence_relabelled': False,
        'original_probe_hashes': probe_hashes,
        'expected_implementation_reparameterized_only_in_new_runner': True,
        **{key: summary[key] for key in ['source_id', 'source_revision', 'task_id', 'session_id', 'loop_id', 'checks']},
        'results': {
            'original_nine_exit_checks_passed': all(summary['checks'][k] for k in original_checks),
            'original_contract_unchanged': summary['checks']['original_contract_unchanged'],
            'original_requirements': summary['original_requirement_count'],
            'original_gates': summary['original_gate_count'],
            'original_final_checks': summary['original_final_check_count'],
            'independent_rounds': len(loop['final']['accepted']['round_receipt_ids']),
            'passing_check_invocations': len(checks), 'actual_reviewers': len(reviews),
            'actual_review_observations': sum(r['observations'] for r in reviews),
            'final_native_views': len(image_records), 'all_18_process_invocations_passed': True,
            'fresh_process_portable_checks_passed': all(summary['portable_reopen']['checks'].values()),
            'independent_glb_checks_passed': all(summary['independent_glb']['checks'].values()),
            'original_probe_bytes_unchanged': probe_hashes == basis['original_probe_hashes'],
            'current_application_identity_matches_seal': implementation_hash() == expected,
        },
        'phase_metrics': {'invocations': len(runners),
            'successful_command_seconds': sum(r['elapsed_seconds'] for _, r in runners),
            'includes_host_review_time': False, 'includes_environment_preparation': False,
            'includes_publication': False,
            'final_native_render_seconds': sum(job['finished_at'] - job['started_at'] for job in jobs),
            'final_native_peak_rss_bytes': max(job['peak_worker_rss_bytes'] for job in jobs),
            'render_threads': 2},
        'reviews': reviews, 'final_images': image_records, 'exports': exports,
        'independent_glb': summary['independent_glb'], 'portable_summary': summary['portable_reopen'],
        'passing_check_receipts': checks, 'inputs': inputs,
        'input_scope': 'Original qualification helpers, runtime readiness evidence, runner, execution receipts and actual review/consumer records. Publication proof also declares the full current application and dependency closure.',
        'full_P1_complete': True, 'full_P2_complete': False, 'product_accepted': False,
        'subtree_sealed_after_this_receipt': True,
    }
    target.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({'receipt': identity(target), 'results': receipt['results'], 'phase_metrics': receipt['phase_metrics']}))


if __name__ == '__main__':
    main()

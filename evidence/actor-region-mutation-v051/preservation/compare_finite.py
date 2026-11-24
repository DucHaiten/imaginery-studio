"""Compare exact retained finite consumer fingerprints without new image claims."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent
EXPECTED_CANDIDATE = 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'


def record(path):
    p = Path(path)
    return {'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest(), 'bytes': p.stat().st_size}


plan = json.loads((ROOT/'plan.json').read_text())
rows = []
total_samples = 0
for entry in plan['sources']:
    source_rows = []
    clocks = range(6) if entry['id'] == 'portrait' else [None]
    for clock in clocks:
        suffix = ('-v4-00' if clock == 0 else '-v5-'+str(clock).zfill(2)) if clock is not None else ''
        paths = [ROOT/'results'/f'{application}-{entry["id"]}{suffix}.json' for application in ('baseline','candidate')]
        a, b = [json.loads(p.read_text()) for p in paths]
        checks = {key: a[key] == b[key] for key in
                  ('original_source','original_dependencies','frozen_input_signature')}
        checks['source_inputs_retained_in_old_archive'] = a['all_original_dependencies_bound_by_old_archive'] and b['all_original_dependencies_bound_by_old_archive']
        checks['original_sources_unchanged'] = a['original_source_and_dependencies_unchanged'] and b['original_source_and_dependencies_unchanged']
        checks['frozen_sources_unchanged'] = a['captured_source_dependencies_unchanged'] and b['captured_source_dependencies_unchanged']
        checks['same_executed_consumer_harness'] = a['harness']['sha256'] == b['harness']['sha256']
        checks['executed_harness_bytes_retained'] = all(record(r['harness']['path'])['sha256'] == r['harness']['sha256'] for r in (a,b))
        checks['same_fingerprint_helper'] = a['fingerprint_helper']['sha256'] == b['fingerprint_helper']['sha256']
        checks['executed_fingerprint_helper_bytes_retained'] = all(record(r['fingerprint_helper']['path'])['sha256'] == r['fingerprint_helper']['sha256'] for r in (a,b))
        checks['exact_baseline_implementation'] = a['implementation_hash'] == plan['baseline_implementation_hash']
        checks['exact_candidate_implementation'] = b['implementation_hash'] == EXPECTED_CANDIDATE
        checks['exact_pinned_project_bytes'] = a['original_source']['sha256'] == b['original_source']['sha256'] == entry['project_json_sha256']
        checks['same_closed_plan'] = a['plan']['sha256'] == b['plan']['sha256'] == record(ROOT/'plan.json')['sha256']
        samples = []
        assert len(a['samples']) == len(b['samples'])
        for x, y in zip(a['samples'], b['samples']):
            built = x['consumer'].get('native_scene_construction_performed', True)
            unmeasured = [] if built else ['native_scene_parameters','native_audit','native_threads']
            per_field = {key: x['consumer'][key] == y['consumer'][key] for key in x['consumer'] if key not in unmeasured}
            declared_time = entry['times'][clock] if clock is not None else entry['times'][0]
            sample = {'time_seconds': x['time_seconds'], 'same_time': x['time_seconds'] == y['time_seconds'],
                'matches_declared_retained_time': x['time_seconds'] == y['time_seconds'] == declared_time,
                'same_complete_consumer_field_set': set(x['consumer']) == set(y['consumer']),
                'checks': per_field,
                'not_measured_fields': unmeasured,
                'baseline_consumer_sha256': x['consumer_sha256'],
                'candidate_consumer_sha256': y['consumer_sha256'],
                'part_count': len(x['consumer']['native_fingerprints']),
                'native_scene_construction_performed': built,
                'native_scene_parameter_count': len(x['consumer']['native_scene_parameters']) if built else None,
                'native_scene_parameter_equivalence': per_field['native_scene_parameters'] if built else 'not_measured',
                'passed': x['time_seconds'] == y['time_seconds'] == declared_time and set(x['consumer']) == set(y['consumer']) and all(per_field.values())}
            samples.append(sample)
        checks['all_sampled_consumer_inputs_exact'] = all(x['passed'] for x in samples)
        source_rows.append({'clock_index': clock, 'baseline': record(paths[0]), 'candidate': record(paths[1]),
            'checks': checks, 'samples': samples, 'passed': all(checks.values())})
        total_samples += len(samples)
    rows.append({'source_id': entry['id'], 'retained_project_entry': entry['retained_archive_entry'],
                 'pairs': source_rows, 'passed': all(x['passed'] for x in source_rows)})

closure = json.loads((ROOT/'consumer-closure.json').read_text())
helpers = json.loads((ROOT/'consumer-helper-identity.json').read_text())
catalog = json.loads((ROOT/'retained-payload-identities.json').read_text())
catalogue_verification = json.loads((ROOT/'retained-catalogue-verification.json').read_text())
supplemental_checks = {
    'consumer_code_closure_passed': closure['passed'],
    'code_closure_has_same_applications': closure['baseline_implementation_hash'] == plan['baseline_implementation_hash'] and closure['candidate_implementation_hash'] == EXPECTED_CANDIDATE,
    'independent_helper_bytes_equal': helpers['all_equal'],
    'complete_five_source_ten_sample_scope': len(rows) == 5 and total_samples == 10,
    'compact_archive_catalogue_has_verified_derivation_bytes': record(ROOT/'retained-payload-identities.json')['sha256'] == '08703f9aae97803bc67835297c6c673eb7e4e62c1f1c4a2c374ff6092ed590c3',
    'compact_archive_catalogue_bound_to_original_inventory': catalog['source_inventory'] == plan['archive_inventory'],
    'independent_exact_archive_catalogue_and_source_entry_verification': catalogue_verification['passed'] and catalogue_verification['exact_sorted_payload_key_set']
        and all(row['exact_retained_archive_identity'] for row in catalogue_verification['sources']),
}
result = {'schema': 'imaginery.finite-admission-consumer-preservation.v1',
    'baseline_implementation_hash': plan['baseline_implementation_hash'],
    'candidate_implementation_hash': EXPECTED_CANDIDATE,
    'passed': all(x['passed'] for x in rows) and all(supplemental_checks.values()), 'sources': rows,
    'supplemental_checks': supplemental_checks,
    'source_count': len(rows), 'sample_count': total_samples,
    'complete_compared_inputs': ['Original authored project JSON bytes and every declared dependency',
        'Fresh frozen source JSON and declared captured dependency bytes',
        'Complete camera, lights, environment, units, up axis, seed, timeline and render controls',
        'Entity hierarchy, local and effective visibility, transforms, complete shape parameters, normal policy and geometry payloads',
        'All materials and content-bound textures, including their sampling metadata',
        'Prepared triangle-corner positions, normals, UVs and complete world transforms from the retained independent fingerprint helper',
        'Every declared compiled snapshot dependency payload, including unused or hidden declared data',
        'Effective render settings and requested two-thread configuration'],
    'additional_actual_native_scene_scope': ['p1','ink','cloth_surface','cloth_normal'],
    'portrait_native_scene_construction': 'Not performed in accepted numeric runs. Earlier scene-building and higher auxiliary-memory numeric attempts were killed with SIGKILL and retained as failed attempts. The independent delivery worker handles actual render/export/reopen.',
    'historical_evidence_rewritten': False, 'image_review_performed': False,
    'new_render_performed': False, 'scope': plan['scope'],
    'inference': 'The measured equality preserves the finite existing source and clock consumer inputs after the admission-only change. Historical images retain their old implementation identity; this report does not claim new image review or arbitrary-source equivalence.',
    'plan': record(ROOT/'plan.json'), 'comparison_harness': record(__file__),
    'worker_harnesses': [record(ROOT/n) for n in ['consume_preservation.py','consume_preservation.executed.py','consume_preservation_v2.py','consume_preservation_v3.py','consume_preservation_v4.py','consume_preservation_v5.py']],
    'orchestration_harnesses': [record(ROOT/n) for n in ['run_preservation.py','run_preservation_v5.py','retry_missing_portrait_v5.py']],
    'consumer_code_closure': record(ROOT/'consumer-closure.json'),
    'consumer_helper_identity': record(ROOT/'consumer-helper-identity.json'),
    'retained_archive_payload_catalogue': record(ROOT/'retained-payload-identities.json'),
    'retained_archive_catalogue_derivation': record(ROOT/'derive_payload_index.py'),
    'retained_archive_catalogue_verification': record(ROOT/'retained-catalogue-verification.json'),
    'runtime_restoration': record(ROOT/'basis/ink-runtime-restoration.json'),
    'attempts': record(ROOT/'attempts.json'),
    'setup_and_resource_failure_logs': [record(ROOT/'logs'/n) for n in
        ['candidate-p1.log','baseline-portrait.log','baseline-portrait-00-isolated.log','candidate-portrait-00-numeric.log','baseline-portrait-v4-01.log','candidate-portrait-v5-05.log']],
    'successful_bounded_portrait_environment': {'IMAGINERY_RENDER_THREADS':'2', 'IMAGINERY_PRESERVATION_NATIVE_SCENE':'0',
        'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'2','MALLOC_ARENA_MAX':'2',
        'scope':'Portrait indices 1 through 5. Index 0 uses the paired v4 environment recorded in portrait-v4-calls.json.'},
    'bounded_worker_diagnostics': 'The periodic faulthandler Timeout lines in successful v5 logs are diagnostic stack dumps only; the worker has no such termination deadline. Each accepted subprocess exits 0 and writes its complete result.',
    'full_P2_complete': False, 'product_accepted': False}
inputs = sorted([p for p in ROOT.iterdir() if p.is_file() and p.name != 'comparison.json']
    + [p for directory in ['results','logs','failures','basis'] for p in (ROOT/directory).rglob('*') if p.is_file()])
result['publication_inputs'] = [dict(record(p), relative_path=p.relative_to(ROOT).as_posix()) for p in inputs]
result['publication_inputs_excludes_self'] = True
result['publication_input_count'] = len(inputs)
result['publication_input_bytes'] = sum(p.stat().st_size for p in inputs)
destination = ROOT/'comparison.json'
if destination.exists():
    raise FileExistsError(destination)
destination.write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n')
print(json.dumps({'passed':result['passed'],'sources':len(rows),'samples':total_samples,'path':str(destination)}))
if not result['passed']:
    raise SystemExit('Consumer inequality retained; preservation not qualified')

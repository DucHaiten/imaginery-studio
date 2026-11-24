from pathlib import Path
import json
import os
import sys
import time
import traceback

ROOT = Path('/home/agent/imaginery-5e2d/repo')
OUTPUT = Path('/home/agent/imaginery-5e2d/prerequisites/cloth-fresh')
DRIVER = Path(__file__).resolve().parent
FAILED = OUTPUT / 'failed-portable-denoise-attempt'
EXPECTED = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
os.environ.update({'IMAGINERY_ROOT': str(ROOT), 'IMAGINERY_RENDER_THREADS': '2',
                   'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(DRIVER / 'system-temp'),
                   'IMAGINERY_RESOURCE_STATE': str(OUTPUT / 'resources')})
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
import qualify_cloth_surface_v051 as h

started = time.monotonic()
before = h.implementation_hash()
h.require({'exact_frozen_application': before == EXPECTED})
h.assert_basis(OUTPUT)
final = h.load(OUTPUT / 'final-source.json')
independent = h.load(OUTPUT / 'independent-glb.json')
names = ['portable-room-reader-projection.json', 'portable-source-comparison.json',
         'portable-native-job.json', 'fresh-process.json']
h.require({'final_source_unchanged': h.load(OUTPUT / 'project/project.json') == final,
           'independent_glb_passed': independent['passed'],
           'prior_child_failed': h.load(OUTPUT / 'fresh-process.json')['exit_code'] != 0,
           'prior_native_job_failed': h.load(OUTPUT / 'portable-native-job.json')['status'] == 'failed',
           'prior_native_failure_is_sigkill': 'SIGKILL' in h.load(OUTPUT / 'portable-native-job.json').get('error', ''),
           'no_passed_summary_to_replace': not (OUTPUT / 'qualification-summary.json').exists(),
           'no_passed_portable_summary_to_replace': not (OUTPUT / 'portable-reopen-summary.json').exists(),
           'no_passed_portable_image_to_replace': not (OUTPUT / 'portable-room.png').exists()})
original_records = [h.record(OUTPUT / name) for name in names]
invocation = {'schema': 'imaginery.cloth-consumer-resource-continuation.v1',
    'reason': 'The original finish parent retained a failed portable child: its native film completed and its denoise worker exited with SIGKILL. Retry only the original consumer tail from a fresh lightweight parent after the prior finish process has exited.',
    'scope': 'Call the unchanged original _complete_consumer_tail, which launches the unchanged original reopen phase in a new interpreter and evaluates every original qualification check. No source, settings, application or harness mutation.',
    'implementation_before': before, 'harness': h.record(h.__file__), 'driver': h.record(__file__),
    'command': [sys.executable, str(Path(__file__).resolve())], 'cwd': str(ROOT),
    'original_failed_phase': h.record(DRIVER / '08-finish-result.json'),
    'preflight_failure': {'script': h.record(DRIVER / 'resume_consumer_after_resource.py'), 'log': h.record(DRIVER / '08b-resume-consumer.log'), 'reason': 'The first continuation preflight assumed the requested bundle name; the public candidate export uses the returned candidate path. No native retry or relocation occurred before this preflight error. This invocation binds the authoritative returned bundle path.'},
    'original_failed_consumer_receipts': original_records,
    'preserved_failure_directory': str(FAILED),
    'retained_inputs': [h.record(OUTPUT / name) for name in
        ('contract.json', 'final-source.json', 'independent-glb.json', 'export-portable-result.json',
         'final-room.png', 'final-room.exr', 'fine-charts.json', 'refinement-retention.json',
         'diagnosis/repair-summary.json')] + [h.record(h.load(OUTPUT / 'export-portable-result.json')['path'])],
    'environment': {k: os.environ[k] for k in ('IMAGINERY_ROOT', 'IMAGINERY_RENDER_THREADS',
        'IMAGINERY_RESOURCE_STATE', 'PYTHONDONTWRITEBYTECODE', 'TMPDIR')}}
h.retain(DRIVER / '08c-resume-consumer-invocation.json', invocation)
FAILED.mkdir(exist_ok=False)
relocations = []
for record in original_records:
    old = Path(record['path']); new = FAILED / old.name
    old.rename(new)
    actual = h.record(new)
    h.require({'preserved_original_bytes': actual['sha256'] == record['sha256'] and actual['bytes'] == record['bytes']})
    relocations.append({'original': record, 'preserved': actual})
h.retain(FAILED / 'relocation-manifest.json', {'schema': 'imaginery.preserved-consumer-failure.v1',
    'files': relocations, 'raw_failed_project_and_job_unchanged': True,
    'original_failure_not_relabelled_as_pass': True})
error = None
try:
    summary = h._complete_consumer_tail(OUTPUT, final, independent)
    h.require({'all_four_original_exits_pass': all(summary['results'].values()),
               'final_source_still_unchanged': h.load(OUTPUT / 'project/project.json') == final,
               'all_retained_inputs_unchanged': all(h.record(row['path']) == row for row in invocation['retained_inputs'])})
except Exception as exc:
    error = {'type': type(exc).__name__, 'detail': str(exc), 'traceback': traceback.format_exc()}
finally:
    after = h.implementation_hash()
    receipt = {**invocation, 'implementation_after': after, 'elapsed_seconds': time.monotonic() - started,
        'passed': error is None and before == after and h.record(h.__file__) == invocation['harness'],
        'error': error, 'failure_relocation_manifest': h.record(FAILED / 'relocation-manifest.json')}
    h.retain(DRIVER / '08c-resume-consumer-result.json', receipt)
    print(json.dumps({k: receipt[k] for k in ('passed', 'error', 'elapsed_seconds', 'implementation_after')}), flush=True)
if not receipt['passed']:
    raise SystemExit(1)

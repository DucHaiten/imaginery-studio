"""Run the original six-clock consumers as separate bounded processes."""
from pathlib import Path
import hashlib
import json
import os
import resource
import subprocess
import sys
import time

ROOT = Path('/home/agent/imaginery-5e2d/repo')
HARNESS = Path('/home/agent/imaginery-5e2d/portrait_delivery_processes_v4.py')
BASE = Path('/workspace/library-files/imaginery-task-5e2d/portrait-delivery-driver-final-b')
BASE.mkdir(exist_ok=False)
assert hashlib.sha256(HARNESS.read_bytes()).hexdigest() == '43c3fb11a36a8d912051d81cb5186815c3042ac9e8283facc3fdc24815c7b0a6'
phases = [['glb']]
phases += [['sample', '--index', str(i)] for i in range(6)]
phases += [['consume', '--consumer', name] for name in ('parent', 'attachments', 'support', 'materials')]
phases += [['bundle'], ['reopen']]
phases += [['portable-sample', '--index', str(i)] for i in range(6)]
phases += [['audit']]
results = []
for index, phase in enumerate(phases):
    name = '%02d-%s' % (index + 1, '-'.join(phase).replace('--', ''))
    command = [sys.executable, str(HARNESS), *phase]
    started = time.monotonic()
    with (BASE / (name + '.log')).open('x') as log:
        process = subprocess.run(command, cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT)
    row = {'phase': phase, 'command': command, 'returncode': process.returncode,
           'elapsed_seconds': time.monotonic() - started,
           'child_peak_rss_bytes': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024}
    results.append(row)
    with (BASE / (name + '.json')).open('x') as sink:
        json.dump(row, sink, indent=2); sink.write('\n')
    print(json.dumps(row), flush=True)
    if process.returncode:
        break
result = {'passed': len(results) == len(phases) and all(row['returncode'] == 0 for row in results),
          'application_sha256': '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c',
          'harness_sha256': hashlib.sha256(HARNESS.read_bytes()).hexdigest(),
          'invocations': results, 'critical_native_pair_and_actual_visual_review_claimed': False}
with (BASE / 'driver-result.json').open('x') as sink:
    json.dump(result, sink, indent=2); sink.write('\n')
raise SystemExit(0 if result['passed'] else 1)

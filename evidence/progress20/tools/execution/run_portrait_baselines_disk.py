"""Execute the finite current-basis portrait observations exclusively."""
from pathlib import Path
import hashlib
import json
import os
import resource
import subprocess
import sys
import time

BASE = Path('/workspace/library-files/imaginery-task-5e2d/native-baselines')
ROOT = Path('/home/agent/imaginery-5e2d/repo')
plan = json.loads((BASE / 'plan.json').read_text())
assert hashlib.sha256(Path(plan['current_harness']['path']).read_bytes()).hexdigest() == plan['current_harness']['sha256']
results = []
for item in plan['commands']:
    output = BASE / item['name']
    command = [sys.executable, plan['current_harness']['path'], 'run', '--project', item['project'],
               '--config', item['config'], '--output', str(output)]
    started = time.monotonic()
    with (BASE / (item['name'] + '.log')).open('x') as log:
        process = subprocess.run(command, cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT)
    row = {'name': item['name'], 'command': command, 'returncode': process.returncode,
           'elapsed_seconds': time.monotonic() - started,
           'child_peak_rss_bytes': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024}
    if process.returncode == 0:
        receipt = output / 'result.json'
        row['receipt'] = {'path': str(receipt), 'sha256': hashlib.sha256(receipt.read_bytes()).hexdigest()}
        row['passed'] = json.loads(receipt.read_text())['passed']
    else:
        row['passed'] = False
    results.append(row)
    with (BASE / (item['name'] + '-driver.json')).open('x') as sink:
        json.dump(row, sink, indent=2); sink.write('\n')
    print(json.dumps(row), flush=True)
    if not row['passed']:
        break
result = {'application_sha256': plan['application_sha256'], 'observations': results,
          'passed': len(results) == len(plan['commands']) and all(r['passed'] for r in results),
          'visual_acceptance_claimed': False}
with (BASE / 'driver-result.json').open('x') as sink:
    json.dump(result, sink, indent=2); sink.write('\n')
raise SystemExit(0 if result['passed'] else 1)

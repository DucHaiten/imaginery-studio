from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = Path('/home/agent/imaginery-5e2d/repo')
OUTPUT = Path('/home/agent/imaginery-5e2d/prerequisites/cloth-fresh')
DRIVER = Path(__file__).resolve().parent
PYTHON = '/workspace/scratch/5eb037af064d/p1-runtime/bin/python'
EXPECTED = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
SCRIPT = ROOT / 'tools/qualify_cloth_surface_v051.py'

def record(path):
    p = Path(path)
    return {'path': str(p), 'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}

def retain(path, document):
    with Path(path).open('x') as stream:
        json.dump(document, stream, indent=2); stream.write('\n')

parser = argparse.ArgumentParser()
parser.add_argument('phase', choices=['start', 'review', 'advance', 'diagnose', 'repair', 'finish'])
parser.add_argument('label')
parser.add_argument('--review', type=Path)
args = parser.parse_args()
if not args.label.replace('-', '').replace('_', '').isalnum():
    parser.error('Invalid phase label')
os.environ.update({'IMAGINERY_ROOT': str(ROOT), 'IMAGINERY_RENDER_THREADS': '2',
                   'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(DRIVER / 'system-temp')})
sys.path.insert(0, str(ROOT / 'app'))
from imaginery.provenance import implementation_hash
before = implementation_hash(); assert before == EXPECTED, before
environment = os.environ.copy()
environment['PYTHONPATH'] = str(ROOT / 'app') + ':' + str(ROOT / 'tools')
Path(environment['TMPDIR']).mkdir(exist_ok=True)
command = [PYTHON, str(SCRIPT), args.phase, '--output', str(OUTPUT)]
if args.review:
    command += ['--review', str(args.review.resolve())]
invocation = {'phase': args.phase, 'label': args.label, 'command': command, 'cwd': str(ROOT),
              'implementation_before': before, 'harness': record(SCRIPT), 'driver': record(__file__),
              'environment': {k: environment[k] for k in ('PYTHONPATH', 'IMAGINERY_ROOT', 'IMAGINERY_RENDER_THREADS', 'PYTHONDONTWRITEBYTECODE', 'TMPDIR')},
              'review': record(args.review) if args.review else None,
              'source_scope': 'Fresh original cloth qualifier, no copied old project or relabeled receipt.'}
retain(DRIVER / (args.label + '-invocation.json'), invocation)
start = time.monotonic()
with (DRIVER / (args.label + '.log')).open('xb') as log:
    child = subprocess.run(command, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
after = implementation_hash()
receipt = {**invocation, 'implementation_after': after, 'harness_after': record(SCRIPT),
           'returncode': child.returncode, 'elapsed_seconds': time.monotonic() - start,
           'log': record(DRIVER / (args.label + '.log')),
           'passed': child.returncode == 0 and before == after and invocation['harness'] == record(SCRIPT)}
retain(DRIVER / (args.label + '-result.json'), receipt)
print(json.dumps({key: receipt[key] for key in ('phase', 'label', 'returncode', 'elapsed_seconds', 'passed', 'implementation_after')}))
raise SystemExit(0 if receipt['passed'] else child.returncode or 1)

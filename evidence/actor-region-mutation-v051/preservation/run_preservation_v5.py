"""Run paired single-clock captures with bounded auxiliary memory.

Original retained sources are read only. Task-owned capture directories are
disposable after the exact input/fingerprint reports have been retained.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parent
WORK = Path('/workspace/library-files/imaginery-0aea-preservation-temporary')
PYTHON = '/workspace/scratch/5eb037af064d/p1-runtime/bin/python'
plan = json.loads((ROOT/'plan.json').read_text())
parser = argparse.ArgumentParser()
parser.add_argument('--indices', nargs='+', type=int, required=True)
args = parser.parse_args()
assert all(0 <= i < 6 for i in args.indices)
bases = {'baseline': (plan['baseline_root'], plan['baseline_implementation_hash']),
    'candidate': (plan['candidate_root'], 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a')}
harness = ROOT/'consume_preservation_v5.py'
receipt = ROOT/('portrait-v5-calls-'+ '-'.join(map(str,args.indices))+'.json')
assert not receipt.exists()
calls = []
old_work = ROOT/'work/portrait'
if old_work.exists():
    shutil.rmtree(old_work)
for index in args.indices:
    for application, (app_root, expected) in bases.items():
        result = ROOT/'results'/f'{application}-portrait-v5-{index:02d}.json'
        if result.exists():
            retained = json.loads(result.read_text())
            assert retained['implementation_hash'] == expected
            assert retained['harness']['sha256'] == hashlib.sha256(harness.read_bytes()).hexdigest()
            print(json.dumps({'retained_completed_worker':str(result)}),flush=True)
            continue
        work = WORK/'portrait'
        assert work.parent == WORK and str(WORK) == '/workspace/library-files/imaginery-0aea-preservation-temporary'
        if work.exists():
            shutil.rmtree(work)
        env = dict(os.environ)
        env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=app_root+'/app:'+app_root+'/tools',
                   IMAGINERY_ROOT=app_root, IMAGINERY_RENDER_THREADS='2',
                   IMAGINERY_PRESERVATION_NATIVE_SCENE='0', IMAGINERY_PRESERVATION_WORK_ROOT=str(WORK),
                   OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='2', MALLOC_ARENA_MAX='2')
        argv = [PYTHON,str(harness),'worker','--application',application,'--source','portrait',
                '--clock-index',str(index),'--expected-implementation',expected]
        print(json.dumps({'starting':application,'clock_index':index,'native_scene':False}),flush=True)
        started=time.monotonic()
        log = ROOT/'logs'/f'{application}-portrait-v5-{index:02d}.log'
        assert not log.exists()
        with log.open('x') as output:
            completed=subprocess.run(argv,cwd=app_root,env=env,stdout=output,stderr=subprocess.STDOUT)
        call={'application':application,'source':'portrait','clock_index':index,'argv':argv,'cwd':app_root,
              'environment':{k:env[k] for k in ['PYTHONDONTWRITEBYTECODE','PYTHONPATH','IMAGINERY_ROOT',
                  'IMAGINERY_RENDER_THREADS','IMAGINERY_PRESERVATION_NATIVE_SCENE',
                  'IMAGINERY_PRESERVATION_WORK_ROOT','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MALLOC_ARENA_MAX']},
              'exit_code':completed.returncode,'log':str(log),'elapsed_seconds':time.monotonic()-started}
        calls.append(call)
        receipt.write_text(json.dumps(calls,indent=2)+'\n')
        print(json.dumps(call),flush=True)
        if completed.returncode:
            print(log.read_text(),flush=True)
            raise SystemExit(completed.returncode)
        shutil.rmtree(work)

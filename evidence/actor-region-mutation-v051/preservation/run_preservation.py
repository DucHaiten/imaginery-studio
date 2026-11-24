"""Execute finite baseline/candidate preservation on fresh isolated captures."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parent
PYTHON = '/workspace/scratch/5eb037af064d/p1-runtime/bin/python'
plan = json.loads((ROOT/'plan.json').read_text())
bases = {'baseline': (plan['baseline_root'], plan['baseline_implementation_hash']),
    'candidate': (plan['candidate_root'], 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a')}
harness = ROOT/'consume_preservation.py'
executed = ROOT/'consume_preservation.executed.py'
if not executed.exists():
    shutil.copyfile(harness, executed)
assert harness.read_bytes() == executed.read_bytes()
calls = []
for item in plan['sources']:
    name = item['id']
    for application, (app_root, expected) in bases.items():
        result = ROOT/'results'/f'{application}-{name}.json'
        if result.exists():
            retained = json.loads(result.read_text())
            assert retained['implementation_hash'] == expected
            assert retained['harness']['sha256'] == hashlib.sha256(harness.read_bytes()).hexdigest()
            print(json.dumps({'retained_completed_worker':str(result)}),flush=True)
            continue
        # Remove only this harness's disposable fresh capture, after its prior
        # baseline report and all input/fingerprint identities were retained.
        work = ROOT/'work'/name
        assert work.parent == ROOT/'work' and work.name in {s['id'] for s in plan['sources']}
        if work.exists():
            shutil.rmtree(work)
        env = dict(os.environ)
        env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=app_root+'/app:'+app_root+'/tools',
                   IMAGINERY_ROOT=app_root, IMAGINERY_RENDER_THREADS='2')
        argv = [PYTHON,str(harness),'worker','--application',application,'--source',name,
                '--expected-implementation',expected]
        print(json.dumps({'starting':application,'source':name}),flush=True)
        started=time.monotonic()
        completed=subprocess.run(argv,cwd=app_root,env=env,capture_output=True,text=True)
        log=ROOT/'logs'/f'{application}-{name}.log'
        log.parent.mkdir(exist_ok=True)
        if log.exists():raise FileExistsError(log)
        log.write_text(completed.stdout+completed.stderr)
        call={'application':application,'source':name,'argv':argv,'cwd':app_root,
              'environment':{k:env[k] for k in ['PYTHONDONTWRITEBYTECODE','PYTHONPATH','IMAGINERY_ROOT','IMAGINERY_RENDER_THREADS']},
              'exit_code':completed.returncode,'log':str(log),'elapsed_seconds':time.monotonic()-started}
        calls.append(call)
        (ROOT/'execution-calls.json').write_text(json.dumps(calls,indent=2)+'\n')
        print(json.dumps(call),flush=True)
        if completed.returncode:
            print(completed.stdout+completed.stderr,flush=True)
            raise SystemExit(completed.returncode)
baseline_root=plan['baseline_root']
env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=baseline_root+'/app:'+baseline_root+'/tools',
         IMAGINERY_ROOT=baseline_root, IMAGINERY_RENDER_THREADS='2')
raise SystemExit(subprocess.call([PYTHON,str(harness),'compare'],cwd=baseline_root,env=env))

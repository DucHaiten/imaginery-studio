"""Run the one missing candidate clock after releasing concurrent delivery work."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT=Path(__file__).resolve().parent
WORK=Path('/workspace/library-files/imaginery-0aea-preservation-temporary')
APP=Path('/home/agent/imaginery-0aea-fix')
assert not (ROOT/'results/candidate-portrait-v5-05.json').exists()
log=ROOT/'logs/candidate-portrait-v5-05-isolated-retry.log'
receipt=ROOT/'portrait-v5-isolated-retry-calls.json'
assert not log.exists() and not receipt.exists()
work=WORK/'portrait'
if work.exists():
    shutil.rmtree(work)
env=dict(os.environ)
env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(APP/'app')+':'+str(APP/'tools'),
    IMAGINERY_ROOT=str(APP),IMAGINERY_RENDER_THREADS='2',IMAGINERY_PRESERVATION_NATIVE_SCENE='0',
    IMAGINERY_PRESERVATION_WORK_ROOT=str(WORK),OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='2',MALLOC_ARENA_MAX='2')
argv=['/workspace/scratch/5eb037af064d/p1-runtime/bin/python',str(ROOT/'consume_preservation_v5.py'),'worker',
      '--application','candidate','--source','portrait','--clock-index','5','--expected-implementation',
      'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a']
started=time.monotonic()
with log.open('x') as output:
    completed=subprocess.run(argv,cwd=APP,env=env,stdout=output,stderr=subprocess.STDOUT)
call={'application':'candidate','source':'portrait','clock_index':5,'argv':argv,'cwd':str(APP),
    'environment':{k:env[k] for k in ['PYTHONDONTWRITEBYTECODE','PYTHONPATH','IMAGINERY_ROOT',
        'IMAGINERY_RENDER_THREADS','IMAGINERY_PRESERVATION_NATIVE_SCENE','IMAGINERY_PRESERVATION_WORK_ROOT',
        'OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MALLOC_ARENA_MAX']},
    'exit_code':completed.returncode,'log':str(log),'elapsed_seconds':time.monotonic()-started,
    'reason':'Prior v5 candidate 1.8 s process was killed while bounded delivery capture/pose work overlapped. All delivery work was paused before this isolated rerun.'}
receipt.write_text(json.dumps([call],indent=2)+'\n')
print(json.dumps(call),flush=True)
if not completed.returncode:
    shutil.rmtree(work)
raise SystemExit(completed.returncode)

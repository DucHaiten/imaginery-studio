"""Supervise the single scalar-sharing export attempt, retaining exit and RSS."""
from pathlib import Path
import hashlib
import json
import os
import resource
import subprocess
import time

BASE=Path('/home/agent/imaginery-0aea-delivery/portrait')
ROOT=Path('/home/agent/imaginery-0aea-fix')
STORE=Path('/workspace/library-files/imaginery-task-0aea-delivery')
PYTHON='/workspace/scratch/5eb037af064d/p1-runtime/bin/python'
def rec(path):
    path=Path(path)
    with path.open('rb') as stream:value=hashlib.file_digest(stream,'sha256').hexdigest()
    return {'path':str(path),'bytes':path.stat().st_size,'sha256':value}
def main():
    environment=dict(os.environ)
    settings={'PYTHONDONTWRITEBYTECODE':'1','IMAGINERY_ROOT':str(ROOT),'IMAGINERY_RENDER_THREADS':'2',
              'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'2','MALLOC_ARENA_MAX':'2','MALLOC_TRIM_THRESHOLD_':'65536',
              'TMPDIR':str(STORE/'tmp'),'PYTHONPATH':str(ROOT/'app')+':'+str(ROOT/'tools')}
    environment.update(settings)
    command=[PYTHON,str(BASE/'bounded_export_scalars.py')]
    log=BASE/'bounded-scalar-export.log';start=time.monotonic()
    with log.open('x') as stream:
        process=subprocess.Popen(command,cwd=ROOT,env=environment,stdout=stream,stderr=subprocess.STDOUT)
        returncode=process.wait()
    report={'schema':'imaginery.supervised-bounded-export.v1','passed':returncode==0,'returncode':returncode,
            'command':command,'environment':settings,'elapsed_seconds':time.monotonic()-start,
            'peak_rss_bytes':resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss*1024,
            'log':rec(log),'supervisor':rec(__file__),'export_driver':rec(BASE/'bounded_export_scalars.py')}
    with (BASE/'bounded-scalar-export-process.json').open('x') as stream:json.dump(report,stream,indent=2);stream.write('\n')
    print(json.dumps(report),flush=True)
    return 0 if returncode==0 else 1
if __name__=='__main__':raise SystemExit(main())

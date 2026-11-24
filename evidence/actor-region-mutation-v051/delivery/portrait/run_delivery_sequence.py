"""Execute the fixed delivery checks one process at a time; stop on first failure."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

BASE=Path('/home/agent/imaginery-0aea-delivery/portrait')
ROOT=Path('/home/agent/imaginery-0aea-fix')
STORE=Path('/workspace/library-files/imaginery-task-0aea-delivery')
PYTHON='/workspace/scratch/5eb037af064d/p1-runtime/bin/python'
runner=str(BASE/'run_phase_v2.py')
steps=[['sample','--index',str(i)] for i in range(6)]
steps += [['glb']]
steps += [['consume','--consumer',name] for name in ('parent','attachments','materials','support')]
steps += [['bundle'],['reopen']]
steps += [['portable-sample','--index',str(i)] for i in range(6)]
steps += [['audit'],['native-original'],['native-portable']]

def save(path,value):
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,indent=2)+'\n');temporary.replace(path)

def main():
    transition=json.loads((BASE/'source-transition-final.json').read_text())
    if not transition['passed']:raise ValueError('Retained-source transition check did not pass')
    output=BASE/'sequence.json'
    if output.exists():raise ValueError('Retain prior sequence before a fresh attempt')
    report={'schema':'imaginery.current-delivery-sequence.v1','status':'running','steps':[],
            'driver_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'memory_policy':'One heavy child process at a time; every sample has a new interpreter.'}
    save(output,report)
    for item in steps:
        command=[PYTHON,runner,*item]
        start=time.monotonic()
        print(json.dumps({'starting':item}),flush=True)
        result=subprocess.run(command,cwd=ROOT)
        row={'arguments':item,'command':command,'returncode':result.returncode,'elapsed_seconds':time.monotonic()-start}
        report['steps'].append(row)
        if result.returncode:
            report['status']='failed';save(output,report)
            raise SystemExit(1)
        save(output,report)
    environment=dict(os.environ)
    environment.update(PYTHONDONTWRITEBYTECODE='1',IMAGINERY_ROOT=str(ROOT),IMAGINERY_RENDER_THREADS='2',
                       OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='2',MALLOC_ARENA_MAX='2',TMPDIR=str(STORE/'tmp'))
    command=[PYTHON,str(BASE/'finalize_delivery.py')]
    result=subprocess.run(command,cwd=ROOT,env=environment)
    report['finalizer']={'command':command,'returncode':result.returncode}
    report['status']='completed' if result.returncode==0 else 'failed'
    save(output,report)
    return result.returncode

if __name__=='__main__':raise SystemExit(main())

"""Run one current delivery phase in a new interpreter and retain its receipt."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import resource
import subprocess
import sys
import time
import uuid

BASE=Path('/home/agent/imaginery-0aea-delivery/portrait')
ROOT=Path('/home/agent/imaginery-0aea-fix')
STORE=Path('/workspace/library-files/imaginery-task-0aea-delivery')
APP='ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'
PYTHON='/workspace/scratch/5eb037af064d/p1-runtime/bin/python'

def rec(path):
    path=Path(path)
    with path.open('rb') as stream: value=hashlib.file_digest(stream,'sha256').hexdigest()
    return {'path':str(path),'bytes':path.stat().st_size,'sha256':value}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase')
    parser.add_argument('--index',type=int)
    parser.add_argument('--consumer')
    args=parser.parse_args()
    phase=args.phase
    if phase in {'native-original','native-portable'}:
        label=phase.removeprefix('native-')
        project=STORE/'source' if label=='original' else STORE/'reopened/project'
        command=[PYTHON,str(BASE/'native_driver.py'),'run','--project',str(project),
                 '--config',str(BASE/'critical-contract.json'),'--output',str(STORE/phase)]
    else:
        command=[PYTHON,str(BASE/'delivery_driver_v2.py'),phase]
        if args.index is not None: command += ['--index',str(args.index)]
        if args.consumer: command += ['--consumer',args.consumer]
    environment=dict(os.environ)
    environment.update(PYTHONDONTWRITEBYTECODE='1',IMAGINERY_ROOT=str(ROOT),IMAGINERY_RENDER_THREADS='2',
                       PYTHONPATH=str(ROOT/'app')+':'+str(ROOT/'tools'),TMPDIR=str(STORE/'tmp'),
                       OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='2',MALLOC_ARENA_MAX='2')
    token=uuid.uuid4().hex
    name=phase+('-'+str(args.index) if args.index is not None else '')+('-'+args.consumer if args.consumer else '')
    folder=BASE/'processes';folder.mkdir(exist_ok=True)
    log=folder/(name+'-'+token+'.log')
    start=time.monotonic()
    with log.open('x') as stream:
        child=subprocess.Popen(command,cwd=ROOT,env=environment,stdout=stream,stderr=subprocess.STDOUT)
        returncode=child.wait()
    receipt={'schema':'imaginery.current-delivery-phase.v1','phase':phase,'index':args.index,'consumer':args.consumer,
             'application_sha256':APP,'command':command,'returncode':returncode,'pid':child.pid,'process_instance':token,
             'elapsed_seconds':time.monotonic()-start,'child_peak_rss_bytes':resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss*1024,
             'log':rec(log),'driver':rec(__file__),'passed':returncode==0}
    output=folder/(name+'-'+token+'.json')
    with output.open('x') as stream:json.dump(receipt,stream,indent=2);stream.write('\n')
    print(json.dumps({'phase':name,'passed':receipt['passed'],'returncode':returncode,'seconds':receipt['elapsed_seconds'],
                      'child_peak_rss_bytes':receipt['child_peak_rss_bytes'],'receipt':str(output),'log':str(log)}),flush=True)
    return 0 if returncode==0 else 1

if __name__=='__main__':raise SystemExit(main())

"""One concrete factory body invocation in its own process (not a sandbox)."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sys

def main():
    body,input_path,output_path=map(Path,sys.argv[1:4])
    if len(sys.argv)!=6 or sys.argv[4]!='--admission-lease':
        raise ValueError('A factory worker requires its actual parent admission gate')
    token=sys.stdin.readline(4096)
    if not token or not token.endswith('\n'):raise RuntimeError('Factory owner closed its gate before admitting the body')
    gate=json.loads(token)
    if set(gate)!={'lease_id','owner_pid','worker_pid'} or gate['lease_id']!=sys.argv[5] or gate['worker_pid']!=os.getpid():
        raise ValueError('Factory gate does not identify this actual child')
    from .resource_pool import ResourcePool
    from .jobs import _process_identity
    from .store import atomic_json
    row=ResourcePool().status()['leases'].get(gate['lease_id'])
    if (not row or row.get('owner_pid')!=gate['owner_pid'] or row.get('measured_pid')!=os.getpid()
            or row.get('worker_identity')!=_process_identity(os.getpid())
            or row.get('owner_identity')!=_process_identity(gate['owner_pid'])):
        raise ValueError('Factory child has no live owner-bound resource lease')
    body_bytes=body.read_bytes()
    atomic_json(output_path.with_name('admission.json'),{**gate,'worker_identity':row['worker_identity'],
        'owner_identity':row['owner_identity'],'loaded_body_sha256':hashlib.sha256(body_bytes).hexdigest(),
        'bound_before_body_import':True})
    spec=importlib.util.spec_from_file_location('imaginery_generated_tool',body)
    module=importlib.util.module_from_spec(spec)
    exec(compile(body_bytes,str(body),'exec'),module.__dict__)
    function=getattr(module,'run',None)
    if not callable(function):raise TypeError('Factory module must define run(input)')
    result=function(json.loads(input_path.read_text(encoding='utf-8')))
    output_path.write_text(json.dumps(result,allow_nan=False,ensure_ascii=False),encoding='utf-8')

if __name__=='__main__':main()

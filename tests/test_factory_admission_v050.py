"""The actual child cannot import a body until the real owner grants its lease."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from imaginery.jobs import _process_identity
from imaginery.resource_pool import ResourcePool
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def pool(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'pool'))
    return ResourcePool()


def environment():
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(path) for path in sys.path if path)
    return env


def wait_for(predicate,timeout=10):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=predicate()
        if value:return value
        time.sleep(.01)
    raise AssertionError('Actual Factory admission did not reach the required state')


def files(tmp_path):
    marker=tmp_path/'import-side-effect.txt';body=tmp_path/'body.py';inputs=tmp_path/'input.json';output=tmp_path/'output.json'
    body.write_text('from pathlib import Path\nPath('+repr(str(marker))+').write_text("body imported")\ndef run(data):\n    return {"value":data["value"]*2}\n')
    inputs.write_text(json.dumps({'value':3.75}))
    return marker,body,inputs,output


@pytest.mark.parametrize('bad_gate',['closed','missing','wrong_child','unbound'])
def test_actual_worker_rejects_ungranted_gate_before_import(pool,tmp_path,bad_gate):
    marker,body,inputs,output=files(tmp_path)
    with pool.acquire({'cpu':1,'ram_bytes':128000000},label='negative-admission') as lease:
        command=[sys.executable,'-m','imaginery.factory_worker',str(body),str(inputs),str(output)]
        if bad_gate!='missing':command+=['--admission-lease',lease.id]
        process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=environment())
        try:
            if bad_gate=='wrong_child':
                lease.bind_process(process.pid,owns_process_group=False)
                token={'lease_id':lease.id,'owner_pid':os.getpid(),'worker_pid':os.getpid()}
            else:token={'lease_id':lease.id,'owner_pid':os.getpid(),'worker_pid':process.pid}
            payload=b'' if bad_gate in {'closed','missing'} else (json.dumps(token)+'\n').encode()
            stdout,stderr=process.communicate(input=payload,timeout=8)
            assert process.returncode!=0 and not marker.exists() and not output.exists()
            assert not output.with_name('admission.json').exists()
            reason={'closed':b'closed its gate','missing':b'actual parent admission gate',
                    'wrong_child':b'identify this actual child','unbound':b'live owner-bound resource lease'}[bad_gate]
            assert reason in stderr,(stdout,stderr)
        finally:
            if process.poll() is None:process.kill();process.communicate(timeout=8)


def test_real_parent_death_closes_gate_without_body_import(pool,tmp_path):
    marker,body,inputs,output=files(tmp_path);ready=tmp_path/'parent-ready.json'
    parent_code='''import json,os,subprocess,sys,time
from pathlib import Path
from imaginery.process_utils import process_group_options
from imaginery.resource_pool import ResourcePool
from imaginery.store import atomic_json
body,inputs,output,ready=sys.argv[1:]
with ResourcePool().acquire({"cpu":1,"ram_bytes":128000000},label="parent-awaiting-grant") as lease:
    with Path(output).with_suffix(".stderr").open("wb") as err,Path(output).with_suffix(".stdout").open("wb") as out:
        child=subprocess.Popen([sys.executable,"-m","imaginery.factory_worker",body,inputs,output,"--admission-lease",lease.id],stdin=subprocess.PIPE,stdout=out,stderr=err,**process_group_options())
        lease.bind_process(child.pid,owns_process_group=True)
        atomic_json(ready,{"owner_pid":os.getpid(),"worker_pid":child.pid,"lease_id":lease.id,"actual_lease":lease.record()})
        time.sleep(20)
'''
    parent=subprocess.Popen([sys.executable,'-c',parent_code,str(body),str(inputs),str(output),str(ready)],
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=environment())
    try:
        wait_for(ready.is_file);state=json.loads(ready.read_text())
        assert state['actual_lease']['measured_pid']==state['worker_pid']
        assert _process_identity(state['worker_pid'])==state['actual_lease']['worker_identity']
        assert not marker.exists()
        parent.kill();parent.communicate(timeout=8);assert parent.returncode!=0
        wait_for(lambda:_process_identity(state['worker_pid']) is None)
        assert not marker.exists() and not output.exists()
        assert 'closed its gate' in output.with_suffix('.stderr').read_text()
        assert state['lease_id'] not in pool.status()['leases']
    finally:
        if parent.poll() is None:parent.kill();parent.communicate(timeout=8)


def test_normal_factory_body_observes_live_binding_before_execution(pool,tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'normal-project'))
    body='''import os
from imaginery.resource_pool import ResourcePool
def run(data):
    pid=os.getpid()
    actual=[row for row in ResourcePool().status()["leases"].values() if row.get("measured_pid")==pid]
    if len(actual)!=1:raise RuntimeError("Actual worker has no unique reservation")
    row=actual[0]
    return {"value":data["value"]*2,"pid":pid,"owner_pid":row["owner_pid"],"worker_identity":row["worker_identity"]}
'''
    try:
        built=service.call('factory.build',{'spec':{'id':'admitted.double','pure':True,'effects':[]},'code':body,
            'qualification_cases':[{'input':{'value':1.2},'checks':[{'path':'value','equals':2.4}]},
                                   {'input':{'value':-2.5},'checks':[{'path':'value','equals':-5}]}]})
        actual=service.call('factory.invoke',{'provider_id':'admitted.double','input':{'value':7.25}})
        receipt=actual['receipt'];gate=receipt['worker_admission']
        assert actual['output']['value']==14.5 and receipt['process_exit_code']==0
        assert gate['bound_before_body_import'] and gate['worker_pid']==actual['output']['pid']
        assert gate['owner_pid']==actual['output']['owner_pid']==os.getpid()
        assert gate['worker_identity']==actual['output']['worker_identity']
        path=service.store.resolve(built['provider']['path'])
        assert gate['loaded_body_sha256']==hashlib.sha256(path.read_bytes()).hexdigest()==receipt['body_hash']
        retained=json.loads((Path(receipt['run_path'])/'admission.json').read_text())
        assert retained==gate
        assert gate['lease_id'] not in pool.status()['leases']
    finally:service.manager.close()

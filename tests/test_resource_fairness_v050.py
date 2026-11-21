"""Capacity10/old8/young5 admission with real processes and real owned buffers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from imaginery.resource_pool import ResourcePool

UNIT=32*1024*1024
WORKER='''
import hashlib,json,os,sys,time
from pathlib import Path
from imaginery.resource_pool import ResourcePool,resident_bytes
from imaginery.store import atomic_json
root,folder,label,amount,lineage,scope,timeout=sys.argv[1:]
folder=Path(folder);amount=int(amount);pool=ResourcePool(root)
atomic_json(folder/(label+"-started.json"),{"pid":os.getpid(),"started_ns":time.monotonic_ns()})
try:
    with pool.acquire({"cpu":1,"ram_bytes":amount*32*1024*1024},label=label,
                      cancel=lambda:(folder/(label+"-cancel")).exists(),timeout=float(timeout),
                      lineage_id=lineage or None,lineage_scope=scope or None) as lease:
        # The reservation is conservative and includes interpreter overhead.
        # These are actual owned buffers, not an invented allocation result.
        buffer=bytearray((i%251 for i in range(amount*1024*1024)))
        lease.bind_process(os.getpid());rss=resident_bytes(os.getpid())
        if rss is not None:lease.measured(pid=os.getpid(),peak_rss_bytes=rss)
        acquired={"pid":os.getpid(),"acquired_ns":time.monotonic_ns(),"lease":lease.record(),
                  "buffer_bytes":len(buffer),"rss_bytes":rss,"buffer_sha256":hashlib.sha256(buffer).hexdigest()}
        atomic_json(folder/(label+"-acquired.json"),acquired)
        deadline=time.monotonic()+20
        while not (folder/(label+"-release")).exists():
            if time.monotonic()>deadline:raise TimeoutError("Owner did not release actual held resources")
            time.sleep(.01)
        checksum=hashlib.sha256(memoryview(buffer)[::1]).hexdigest()
        if checksum!=acquired["buffer_sha256"]:raise RuntimeError("Owned buffer changed")
        del buffer
    atomic_json(folder/(label+"-finished.json"),{"status":"completed","pid":os.getpid(),"released_ns":time.monotonic_ns(),"checksum":checksum})
except (InterruptedError,TimeoutError) as exc:
    atomic_json(folder/(label+"-finished.json"),{"status":"cancelled" if isinstance(exc,InterruptedError) else "resource_wait_timeout","error":str(exc),"pid":os.getpid(),"finished_ns":time.monotonic_ns()})
'''


def wait(predicate,timeout=8):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        value=predicate()
        if value:return value
        time.sleep(.01)
    raise AssertionError('Actual process/resource state did not reach the expected boundary')


def launch(tmp_path,pool,label,units,*,lineage=None,timeout=10):
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(p) for p in sys.path if p)
    process=subprocess.Popen([sys.executable,'-c',WORKER,str(pool.root),str(tmp_path),label,str(units),
        lineage['lineage_id'] if lineage else '',lineage['owner_scope'] if lineage else '',str(timeout)],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
    wait(lambda:(tmp_path/(label+'-started.json')).is_file())
    return process


def receipt(tmp_path,label,kind):
    path=tmp_path/(label+'-'+kind+'.json')
    return json.loads(path.read_text()) if path.is_file() else None


def finish(tmp_path,processes):
    for label in processes:(tmp_path/(label+'-release')).touch()
    for label,process in processes.items():
        try:
            stdout,stderr=process.communicate(timeout=8)
            assert process.returncode==0,(label,stdout,stderr)
        except subprocess.TimeoutExpired:
            process.kill();process.communicate();raise


def test_real_capacity10_old8_young5_waits_for_protected_drain(tmp_path):
    pool=ResourcePool(tmp_path/'pool',capacity={'cpu':3,'ram_bytes':10*UNIT,'vram_bytes':0})
    workers={}
    try:
        workers['holder']=launch(tmp_path,pool,'holder',5)
        initial=wait(lambda:receipt(tmp_path,'holder','acquired'))
        workers['old']=launch(tmp_path,pool,'old',8)
        wait(lambda:any(row['label']=='old' for row in pool.status()['queue']))
        workers['young']=launch(tmp_path,pool,'young',5)
        state=wait(lambda:(s if len((s:=pool.status())['queue'])==2 else None))
        assert [row['label'] for row in state['queue']]==['old','young']
        assert state['reserved']['ram_bytes']==5*UNIT
        assert state['reserved']['ram_bytes']+state['queue'][1]['resources']['ram_bytes']==10*UNIT
        assert not receipt(tmp_path,'old','acquired') and not receipt(tmp_path,'young','acquired')
        (tmp_path/'holder-release').touch()
        old=wait(lambda:receipt(tmp_path,'old','acquired'))
        assert old['lease']['resources']['ram_bytes']==8*UNIT and not receipt(tmp_path,'young','acquired')
        (tmp_path/'old-release').touch()
        young=wait(lambda:receipt(tmp_path,'young','acquired'))
        assert old['acquired_ns']<young['acquired_ns']
        assert old['pid']!=young['pid']!=initial['pid']
        assert all(row['buffer_bytes']>0 and row['buffer_sha256'] for row in (initial,old,young))
        assert all(row['rss_bytes'] is None or row['rss_bytes']<=row['lease']['resources']['ram_bytes'] for row in (initial,old,young))
    finally:finish(tmp_path,workers)
    assert not pool.status()['leases'] and not pool.status()['queue']


def test_actual_cancelled_parent_split_and_rename_keep_age_ahead_of_younger(tmp_path):
    pool=ResourcePool(tmp_path/'pool',capacity={'cpu':4,'ram_bytes':10*UNIT,'vram_bytes':0})
    old=pool.new_lineage('owned-task','old-step');workers={}
    try:
        workers['holder']=launch(tmp_path,pool,'holder',5);wait(lambda:receipt(tmp_path,'holder','acquired'))
        workers['old']=launch(tmp_path,pool,'old',8,lineage=old)
        wait(lambda:any(row['label']=='old' for row in pool.status()['queue']))
        young=pool.new_lineage('owned-task','young-step')
        workers['young']=launch(tmp_path,pool,'young',5,lineage=young)
        wait(lambda:len(pool.status()['queue'])==2)
        child=pool.split_lineage(old['lineage_id'],'owned-task',['old-repair-part'])[0]
        renamed=pool.rename_lineage(child['lineage_id'],'owned-task','renamed mandatory repair')
        assert child['age_sequence']==old['age_sequence']==renamed['age_sequence']<young['age_sequence']
        assert child['ready_at']==old['ready_at'] and child['root_lineage']==old['lineage_id']
        workers['child']=launch(tmp_path,pool,'child',8,lineage=child)
        queued=wait(lambda:(rows if len(rows:=pool.status()['queue'])==3 else None))
        assert [r['label'] for r in queued]==['old','child','young']
        (tmp_path/'old-cancel').touch();cancelled=wait(lambda:receipt(tmp_path,'old','finished'))
        assert cancelled['status']=='cancelled' and not receipt(tmp_path,'young','acquired')
        (tmp_path/'holder-release').touch();child_actual=wait(lambda:receipt(tmp_path,'child','acquired'))
        assert child_actual['lease']['lineage_age_sequence']==old['age_sequence']
        assert not receipt(tmp_path,'young','acquired')
        (tmp_path/'child-release').touch();wait(lambda:receipt(tmp_path,'young','acquired'))
    finally:finish(tmp_path,workers)
    with pytest.raises(ValueError,match='same owner scope'):
        pool.new_lineage('other-task','stolen-age',parent_lineage=old['lineage_id'])


def test_nonreleasing_actual_owner_remains_a_timeout_not_a_fairness_success(tmp_path):
    pool=ResourcePool(tmp_path/'pool',capacity={'cpu':2,'ram_bytes':10*UNIT,'vram_bytes':0});workers={}
    try:
        workers['holder']=launch(tmp_path,pool,'holder',5);held=wait(lambda:receipt(tmp_path,'holder','acquired'))
        workers['old']=launch(tmp_path,pool,'old',8,timeout=.25)
        observed=wait(lambda:receipt(tmp_path,'old','finished'))
        assert observed['status']=='resource_wait_timeout'
        assert not receipt(tmp_path,'old','acquired')
        assert any(row['owner_pid']==held['pid'] for row in pool.status()['leases'].values())
    finally:finish(tmp_path,workers)


def test_context_uses_the_actual_issued_age_and_does_not_leak(tmp_path):
    from imaginery.resource_pool import current_lineage,resource_lineage
    pool=ResourcePool(tmp_path/'pool',capacity={'cpu':2,'ram_bytes':10*UNIT,'vram_bytes':0})
    issued=pool.new_lineage('task-owner','work');claimed=dict(issued);claimed['age_sequence']=-999
    assert current_lineage() is None
    with resource_lineage(claimed):
        copy=current_lineage();copy['owner_scope']='changed-copy'
        assert current_lineage()['owner_scope']=='task-owner'
        with pool.acquire({'cpu':1,'ram_bytes':UNIT}) as lease:
            assert lease.record()['lineage_age_sequence']==issued['age_sequence']
            assert lease.record()['lineage_id']==issued['lineage_id']
        with resource_lineage(None):assert current_lineage() is None
        assert current_lineage()['lineage_id']==issued['lineage_id']
    assert current_lineage() is None
    with resource_lineage({**issued,'owner_scope':'another-owner'}):
        with pytest.raises(ValueError,match='claimed owner scope'):
            pool.acquire({'cpu':1,'ram_bytes':UNIT})

"""Actual SQLite crashes, owned receiver ACK loss and live Factory version leases."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from imaginery.capabilities import CapabilityRegistry
from imaginery.capability_transactions import CapabilityCoordinator
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'promotion'))
    yield service
    service.manager.close()


def build(studio,operation='numeric.double',factor=2,expected_hash=None):
    request={'spec':{'id':operation,'pure':True,'effects':[]},
             'code':'import time,os\ndef run(d):\n    time.sleep(d.get("delay",0))\n    return {"value":d["x"]*'+str(factor)+',"pid":os.getpid()}\n',
             'qualification_cases':[{'input':{'x':x},'checks':[{'path':'value','equals':factor*x}]} for x in (2,-3)]}
    if expected_hash:request['expected_hash']=expected_hash
    return studio.call('factory.build',request)['provider']


def renamed(provider,name):
    candidate=copy.deepcopy(provider);candidate['id']=name;return candidate


def crash_promotion(studio,provider,phase,tmp_path):
    record=tmp_path/('candidate-'+phase+'.json');record.write_text(json.dumps(provider))
    script='''
import json,os,sys
from imaginery.store import ProjectStore
from imaginery.capability_transactions import CapabilityCoordinator
store=ProjectStore.open(sys.argv[1]);record=json.load(open(sys.argv[2]));phase=sys.argv[3]
def crash(at):
    if at==phase:os._exit(73)
CapabilityCoordinator(store).promote(record,operation_id="crash-"+phase,hook=crash)
'''
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(p) for p in sys.path if p)
    process=subprocess.run([sys.executable,'-c',script,str(studio.store.project_dir),str(record),phase],
                           env=env,capture_output=True,text=True,timeout=30)
    assert process.returncode==73,process.stdout+process.stderr


def test_actual_storage_readback_and_projection_is_not_registry_authority(studio):
    provider=build(studio);coordinator=CapabilityCoordinator(studio.store)
    profile=coordinator.storage_profile()
    assert profile['journal_mode']=='wal' and profile['synchronous']==2 and profile['sqlite_version']
    assert provider['id'] in coordinator.records()['providers']
    coordinator.projection.write_text(json.dumps({'generation':999,'providers':{}}))
    authoritative=CapabilityRegistry(studio.store).records()
    assert provider['id'] in authoritative['providers'] and authoritative['generation']!=999
    actual=studio.call('factory.invoke',{'provider_id':provider['id'],'input':{'x':7.25}})
    assert actual['output']['value']==14.5 and actual['receipt']['process_exit_code']==0


def test_legacy_migration_rechecks_actual_runs_and_recomputes_reuse(studio):
    original=build(studio);coordinator=CapabilityCoordinator(studio.store)
    legacy=copy.deepcopy(original);legacy['state']='QUALIFIED_NORMAL_REUSE'
    legacy['uses']=[{**receipt,'reuse_kind':'independent_normal_route'} for receipt in legacy['qualification']]
    # A disposable test project emulates the previously supported JSON registry
    # while preserving actual body/run artifacts. It cannot invent normal uses.
    for path in (coordinator.path,Path(str(coordinator.path)+'-wal'),Path(str(coordinator.path)+'-shm'),
                 coordinator.target,Path(str(coordinator.target)+'-wal'),Path(str(coordinator.target)+'-shm')):
        path.unlink(missing_ok=True)
    coordinator.projection.write_text(json.dumps({'generation':1,'providers':{legacy['id']:legacy}}))
    migrated=CapabilityCoordinator(studio.store).records()['providers'][legacy['id']]
    assert migrated['state']=='SCOPED_ROUTABLE_PENDING_REUSE'
    assert all(row['reuse_kind']=='qualification_input_repeated' for row in migrated['uses'])


def test_operation_identity_replay_is_exact_and_new_payload_is_rejected(studio):
    original=build(studio);candidate=renamed(original,'idempotent.tool');coordinator=CapabilityCoordinator(studio.store)
    first=coordinator.promote(candidate,operation_id='same-operation')
    repeated=coordinator.promote(candidate,operation_id='same-operation')
    assert first['generation']==repeated['generation'] and first['version_id']==repeated['version_id']
    altered=copy.deepcopy(candidate);altered['description']='A different promotion payload'
    with pytest.raises(ValueError,match='two payloads'):
        coordinator.promote(altered,operation_id='same-operation')


def test_body_changed_after_decision_retains_pending_activation(studio):
    original=build(studio);candidate=renamed(original,'pending.body');coordinator=CapabilityCoordinator(studio.store)
    path=studio.store.resolve(original['path']);body=path.read_bytes()
    def alter(phase):
        if phase=='after_commit':path.write_bytes(body+b'\n')
    decided=coordinator.promote(candidate,operation_id='late-body-change',hook=alter)
    assert decided['decision']=='COMMIT_DECIDED' and decided['activation']=='pending_reconciliation'
    assert coordinator.records()['providers'][candidate['id']]['state']=='ACTIVATION_PENDING'
    path.write_bytes(body)
    reconciled=coordinator.reconcile(operation_id='late-body-change')
    assert reconciled[0]['status']=='delivered'
    assert coordinator.records()['providers'][candidate['id']]['activation_status']=='active'


@pytest.mark.parametrize('phase',['before_commit','after_commit','after_receive'])
def test_real_process_crash_before_and_after_decision_and_ack(studio,tmp_path,phase):
    original=build(studio);candidate=renamed(original,'crash.'+phase)
    crash_promotion(studio,candidate,phase,tmp_path)
    recovered=CapabilityCoordinator(ProjectStore.open(studio.store.project_dir));records=recovered.records()
    if phase=='before_commit':
        assert candidate['id'] not in records['providers']
        assert not recovered.versions(candidate['id'])
    else:
        assert records['providers'][candidate['id']]['activation_status']=='active'
        with sqlite3.connect(recovered.target) as db:
            assert db.execute('SELECT COUNT(*) FROM applied WHERE operation_id=?',('crash-'+phase,)).fetchone()[0]==1
        actual=studio.call('factory.invoke',{'provider_id':candidate['id'],'input':{'x':11.7}})
        assert actual['output']['value']==pytest.approx(23.4)
    assert original['id'] in records['providers']


def test_lost_ack_is_uncertain_and_reconciles_real_receiver_without_duplicate(studio):
    original=build(studio);candidate=renamed(original,'ack.lost');coordinator=CapabilityCoordinator(studio.store)
    def lost(phase):
        if phase=='after_receive':raise TimeoutError('Observed transport acknowledgement was lost')
    promotion=coordinator.promote(candidate,operation_id='ack-loss',hook=lost)
    assert promotion['decision']=='COMMIT_DECIDED' and promotion['activation']=='pending_reconciliation'
    assert promotion['delivery']['status']=='uncertain'
    with sqlite3.connect(coordinator.target) as target:
        first=target.execute('SELECT receipt_json FROM applied WHERE operation_id=?',('ack-loss',)).fetchone()[0]
        assert target.execute('SELECT provider_id FROM active WHERE provider_id=?',(candidate['id'],)).fetchone()
    again=coordinator.reconcile(operation_id='ack-loss')
    assert again[0]['status']=='delivered' and again[0]['ack']==json.loads(first)
    coordinator.reconcile(operation_id='ack-loss')
    with sqlite3.connect(coordinator.target) as target:
        assert target.execute('SELECT COUNT(*) FROM applied WHERE operation_id=?',('ack-loss',)).fetchone()[0]==1


def test_stale_empty_query_and_late_control_change_abort_before_decision(studio,tmp_path):
    original=build(studio);coordinator=CapabilityCoordinator(studio.store)
    empty=coordinator.query({'operation':'new.match'})
    assert empty['empty'] and empty['complete']
    coordinator.promote(renamed(original,'new.match'))
    with pytest.raises(ValueError,match='query membership is stale'):
        coordinator.promote(renamed(original,'stale.candidate'),conditions={'queries':[empty]})
    assert not coordinator.versions('stale.candidate')
    control=studio.store.project_dir/'history'/'control.txt';control.write_text('permitted')
    basis={'control_files':[{'path':str(control),'sha256':file_sha256(control)}]}
    def revoke(phase):
        if phase=='before_validation':control.write_text('stopped')
    with pytest.raises(ValueError,match='control bytes changed'):
        coordinator.promote(renamed(original,'late.candidate'),conditions=basis,hook=revoke)
    assert not coordinator.versions('late.candidate')
    assert original['id'] in coordinator.records()['providers']


def test_fake_receipt_or_changed_actual_output_cannot_promote(studio):
    original=build(studio);coordinator=CapabilityCoordinator(studio.store)
    fake=renamed(original,'fake.passed');fake['qualification'][0]['run_path']=str(studio.store.project_dir/'invented')
    fake['qualification'][0]['passed']=[True]
    with pytest.raises(ValueError,match='owned actual Factory run'):coordinator.promote(fake)
    candidate=renamed(original,'changed.output');output=Path(candidate['qualification'][0]['run_path'])/'output.json'
    output.write_text(json.dumps({'value':999,'pid':0}))
    with pytest.raises(ValueError,match='bytes changed'):coordinator.promote(candidate)
    assert not coordinator.versions(candidate['id'])


def test_replacement_retains_old_version_and_inflight_actual_process_lease(studio):
    original=build(studio);coordinator=CapabilityCoordinator(studio.store);completed={};errors=[]
    def work():
        try:completed.update(studio.call('factory.invoke',{'provider_id':original['id'],'input':{'x':5,'delay':1.5}}))
        except BaseException as exc:errors.append(exc)
    thread=threading.Thread(target=work);thread.start();deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        versions=coordinator.versions(original['id'])
        if versions[0]['live_or_uncertain_lease_count']:break
        time.sleep(.01)
    assert versions[0]['live_or_uncertain_lease_count']==1
    replacement=build(studio,original['id'],factor=3,expected_hash=original['implementation_hash'])
    retained=coordinator.versions(original['id'])
    assert len(retained)==2 and retained[0]['provider']['implementation_hash']==original['implementation_hash']
    assert Path(studio.store.resolve(original['path'])).is_file()
    thread.join(5)
    assert not thread.is_alive() and not errors
    assert completed['output']['value']==10
    newer=studio.call('factory.invoke',{'provider_id':replacement['id'],'input':{'x':7.1}})
    assert newer['output']['value']==pytest.approx(21.3)
    assert completed['coordinator_version_id']!=newer['coordinator_version_id']
    assert all(v['live_or_uncertain_lease_count']==0 for v in coordinator.versions(original['id']))
    with pytest.raises(ValueError,match='exact predecessor'):
        coordinator.promote(renamed(original,original['id']))

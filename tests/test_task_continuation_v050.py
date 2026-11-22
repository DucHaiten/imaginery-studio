"""Owned continuation with real processes, immutable views and dropped streams.

The adapter below is an explicitly configured deterministic process. These tests
prove the transport and continuation control, not the quality or availability
of an unconfigured language model.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore,digest
from imaginery.task_continuation import TaskContinuation,reduce_events


ADAPTER='''import json,sys,time
from pathlib import Path
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":
    response["capabilities"]=["task.propose"]
else:
    if sys.argv[1]=="wait":
        ready=Path(sys.argv[2]);ready.write_text(str(__import__("os").getpid()))
        deadline=time.monotonic()+20
        while not ready.with_suffix(".release").exists():
            if time.monotonic()>deadline:raise TimeoutError("No release from test owner")
            time.sleep(.01)
    response["actions"]=[{"operation":"task.run","arguments":{"task_id":request["context"]["task_id"],"max_steps":1,"workers":1}}]
    if sys.argv[1]=="lie":response["status"]="completed"
print(json.dumps(response))
'''


@pytest.fixture
def studio(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'resource-pool'))
    service=StudioService(ProjectStore.create(tmp_path/'continuation-project'))
    yield service
    service.manager.close()


def wait_for(predicate,timeout=10):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=predicate()
        if value:return value
        time.sleep(.01)
    raise AssertionError('Actual continuation process did not reach the required boundary')


def configure(controller,tmp_path,mode='continue',marker=None):
    script=tmp_path/('adapter-'+mode+'.py');script.write_text(ADAPTER)
    argv=[sys.executable,str(script),mode]
    if marker is not None:argv.append(str(marker))
    configured=controller.configure({'profile':'owner_configured_local_process','argv':argv,
        'adapter_id':'finite-test-process','timeout_seconds':10})
    assert configured['status']=='configured'
    assert configured['actual_probe']['process_exit_code']==0
    assert configured['actual_probe']['worker']['pid']!=os.getpid()
    return script


def missing_task(studio,count=5,large=False):
    return studio.call('task.create',{'intent':'Retain every required missing producer','steps':[
        {'id':'work'+str(i),'operation':'unimplemented.item'+str(i),
         'args':{'private_input':'private-'+str(i),'long_record':'x'*4096 if large else ''}}
        for i in range(count)]})


def measured_task(studio,count=2):
    studio.call('factory.build',{'spec':{'id':'observed.mean','pure':True,'effects':[]},
        'code':'def run(data):\n    values=data["values"]\n    return {"mean":sum(values)/len(values)}\n',
        'qualification_cases':[{'input':{'values':[2,6]},'checks':[{'path':'mean','equals':4}]},
                               {'input':{'values':[-3,1]},'checks':[{'path':'mean','equals':-1}]}]})
    return studio.call('task.create',{'intent':'Compute each of the required independently supplied means','steps':[
        {'id':'mean'+str(i),'operation':'observed.mean','depends_on':['mean'+str(i-1)] if i else [],
         'args':{'values':[i+1.25,i+4.75],'private_context':'not-for-proposal-process'},
         'checks':[{'path':'output.mean','equals':i+3}]} for i in range(count)]})


def test_progressive_views_preserve_omissions_and_immutable_full_universe(studio):
    task=missing_task(studio);controller=TaskContinuation(studio)
    first=controller.view({'task_id':task['id'],'limit':2})
    assert first['coverage']['total_count']==5 and first['coverage']['omitted_suffix_count']==3
    assert not first['coverage']['complete'] and first['remaining_count']==5
    assert first['parent_handle']['snapshot']==first['snapshot']
    studio.call('task.run',{'task_id':task['id']})
    collected=first['items'];page=first
    while page['next_cursor']:
        page=controller.view({'cursor':page['next_cursor'],'limit':2})
        assert page['snapshot']==first['snapshot'] and not page['current_basis_matches']
        assert page['event_cursor'] is None and page['current_snapshot']!=page['snapshot']
        assert page['coverage']['omitted_prefix_count']>0 and not page['coverage']['complete']
        collected.extend(page['items'])
    assert [row['id'] for row in collected]==[step['id'] for step in task['steps']]
    assert digest([row['id'] for row in collected])==first['coverage']['member_ids_sha256']
    current=controller.view({'task_id':task['id'],'limit':5})
    assert current['coverage']['complete'] and current['remaining_count']==5
    assert all(row['execution']['status']=='requires_implementation' for row in current['items'])
    required=controller.view({'task_id':task['id'],'section':'requirements','limit':2})
    assert required['coverage']['total_count']==5 and not required['coverage']['complete']


def test_oversized_record_uses_exact_handle_and_bounded_byte_chunks(studio):
    task=missing_task(studio,1,large=True);controller=TaskContinuation(studio)
    view=controller.view({'task_id':task['id'],'limit':1,'max_bytes':1024})
    item=view['items'][0]
    assert item['representation']=='handle_only' and item['content_omitted_bytes']>4096
    assert not view['coverage']['complete'] and not view['coverage']['content_complete']
    assert view['coverage']['item_bytes']<=view['coverage']['item_byte_budget']
    pieces=[];offset=0
    while True:
        part=controller.view_record({'record_handle':item['record_handle'],'offset':offset,'max_bytes':511})
        assert len(part['text'].encode('ascii'))<=511
        assert not part['complete'] and part['sha256']==item['sha256']
        pieces.append(part['text']);offset=part['next_offset']
        if offset is None:break
    restored=''.join(pieces).encode('ascii')
    assert hashlib.sha256(restored).hexdigest()==item['sha256']
    assert json.loads(restored)['args']['long_record']=='x'*4096


def test_duplicate_reordered_events_reconstruct_and_actual_gap_resyncs(studio):
    task=missing_task(studio,1);controller=TaskContinuation(studio)
    controller.view({'task_id':task['id']})
    studio.call('task.run',{'task_id':task['id']});controller.view({'task_id':task['id']})
    studio.call('task.cancel',{'task_id':task['id']});controller.view({'task_id':task['id']})
    actual=controller.events({'task_id':task['id']})
    assert len(actual['events'])==3 and actual['omitted_event_count']==0
    reconstructed=reduce_events(None,[*reversed(actual['events']),actual['events'][0]])
    assert reconstructed['status']=='current' and len(reconstructed['applied'])==3
    assert reconstructed['cursor']['event_hash']==actual['events'][-1]['event_hash']
    assert not reduce_events(reconstructed['cursor'],actual['events'])['applied']
    dropped=reduce_events(None,actual['events'][1:])
    assert dropped['status']=='resync_required' and dropped['expected_sequence']==1
    changed=copy.deepcopy(actual['events']);changed[1]['payload']['task_status']='completed'
    assert reduce_events(None,changed)['reason']=='event_bytes_changed'
    too_new=controller.events({'task_id':task['id'],'after_sequence':100})
    assert too_new['status']=='resync_required' and too_new['resync_snapshot']
    prefix=controller.events({'task_id':task['id'],'limit':1})
    assert prefix['omitted_event_count']==2 and prefix['returned_count']==1


def test_no_adapter_does_not_turn_written_work_into_background_execution(studio):
    task=missing_task(studio,2);controller=TaskContinuation(studio)
    result=controller.run({'task_id':task['id']})
    assert result['status']=='provider_not_available'
    view=controller.view({'task_id':task['id']})
    assert view['remaining_count']==2 and all(not row['execution']['attempts'] for row in view['items'])


def test_actual_configured_process_continues_normal_factory_and_current_scope(studio,tmp_path):
    task=measured_task(studio);controller=TaskContinuation(studio);configure(controller,tmp_path)
    done=controller.run({'task_id':task['id'],'max_turns':4})
    assert done['status']=='completed' and done['current_remaining_count']==0,done
    assert done['budget']['turns_started']==2 and done['current_basis_matches']
    actual=studio.call('task.status',{'task_id':task['id']})
    assert [actual['results']['mean'+str(i)]['output']['mean'] for i in range(2)]==[3,4]
    assert all(actual['results']['mean'+str(i)]['receipt']['process_exit_code']==0 for i in range(2))
    for turn in done['turns']:
        receipt=turn['adapter_receipt'];input_bytes=Path(receipt['input_path']).read_bytes()
        assert hashlib.sha256(input_bytes).hexdigest()==receipt['input_sha256']
        assert receipt['process_exit_code']==0 and receipt['worker']['pid']!=os.getpid()
        assert b'not-for-proposal-process' not in input_bytes and b'validation_cases' not in input_bytes
        assert json.loads(input_bytes)['context']['remaining_count']>=1
    retained_budget=done['budget']['id']
    assert controller.run({'task_id':task['id'],'max_turns':100})['budget']['id']==retained_budget
    goal=copy.deepcopy(studio.store.source['workflow']['goal']);goal['required_operations'].append('still.required')
    studio.call('workflow.configure',{'goal':goal})
    stale=controller.status({'run_id':done['id']})
    assert stale['status']=='requires_reassessment' and stale['current_remaining_count']==1
    assert controller.view({'task_id':task['id']})['required_unplanned_operations']==['still.required']


def test_adapter_cannot_author_its_own_success_or_mutate_its_pinned_body(studio,tmp_path):
    task=measured_task(studio,1);controller=TaskContinuation(studio)
    configure(controller,tmp_path,'lie')
    rejected=controller.run({'task_id':task['id']})
    assert rejected['status']=='failed' and 'self-authored outcome' in rejected['turns'][0]['error']
    assert not studio.call('task.status',{'task_id':task['id']})['items']['mean0']['attempts']
    script=configure(controller,tmp_path);script.write_text(script.read_text()+'\n# changed body\n')
    changed=controller.run({'task_id':task['id']})
    assert changed['status']=='failed' and 'implementation bytes changed' in changed['turns'][-1]['error']
    assert not studio.call('task.status',{'task_id':task['id']})['items']['mean0']['attempts']


def test_original_budget_is_not_reset_by_resume_or_larger_request(studio,tmp_path):
    task=measured_task(studio);controller=TaskContinuation(studio);configure(controller,tmp_path)
    limited=controller.run({'task_id':task['id'],'max_turns':1})
    assert limited['status']=='budget_exhausted' and limited['current_remaining_count']==1
    resumed=TaskContinuation(studio).run({'task_id':task['id'],'max_turns':128,'max_elapsed_seconds':3600})
    assert resumed['budget']==limited['budget'] and resumed['id']==limited['id']
    assert len(resumed['turns'])==1
    actual=studio.call('task.status',{'task_id':task['id']})
    assert len(actual['items']['mean0']['attempts'])==1 and not actual['items']['mean1']['attempts']


def test_original_deadline_terminates_the_actual_adapter_turn(studio,tmp_path):
    task=measured_task(studio,1);controller=TaskContinuation(studio);marker=tmp_path/'deadline.txt'
    configure(controller,tmp_path,'wait',marker)
    try:
        result=controller.run({'task_id':task['id'],'max_turns':8,'max_elapsed_seconds':1})
        assert result['status']=='budget_exhausted' and result['budget']['turns_started']==1
        assert result['budget']['deadline_at']==result['created_at']+1
        receipt=result['turns'][0]['adapter_receipt']
        assert receipt['process_exit_code'] is not None and receipt['process_exit_code']!=0
        assert 0<receipt['original_timeout_seconds']<=1 and 'original deadline' in receipt['error']
        assert marker.is_file() and receipt['worker']['pid']==int(marker.read_text())
        assert not studio.call('task.status',{'task_id':task['id']})['items']['mean0']['attempts']
        resumed=controller.run({'task_id':task['id'],'max_elapsed_seconds':3600})
        assert resumed['budget']==result['budget'] and resumed['status']=='budget_exhausted'
    finally:marker.with_suffix('.release').touch()


def test_owner_stop_drains_actual_adapter_and_survives_other_task(studio,tmp_path):
    task=measured_task(studio,1);controller=TaskContinuation(studio);marker=tmp_path/'waiting.txt'
    configure(controller,tmp_path,'wait',marker);results=[]
    thread=threading.Thread(target=lambda:results.append(controller.run({'task_id':task['id']})))
    thread.start()
    try:
        wait_for(marker.is_file);pid=int(marker.read_text())
        studio.call('task.cancel',{'task_id':task['id']})
        thread.join(8);assert not thread.is_alive()
        stopped=results[0]
        assert stopped['status']=='owner_stopped' and stopped['current_remaining_count']==1
        receipt=stopped['turns'][0]['adapter_receipt']
        assert receipt['worker']['pid']==pid and receipt['process_exit_code'] is not None
        assert receipt['process_exit_code']!=0 and receipt['status']=='failed'
        assert not studio.call('task.status',{'task_id':task['id']})['items']['mean0']['attempts']
        studio.call('workflow.configure',{'new_goal':True,'goal':{'intent':'Run another owned task'}})
        other=studio.call('task.create',{'intent':'Run another owned task','operation':'observed.mean','args':{'values':[8,10]}})
        configure(controller,tmp_path)
        assert controller.run({'task_id':other['id']})['status']=='completed'
        resumed=controller.run({'task_id':task['id']})
        assert resumed['status']=='owner_stopped' and resumed['budget']['id']==stopped['budget']['id']
        assert resumed['budget']['turns_started']==1
    finally:
        marker.with_suffix('.release').touch();thread.join(8)


def test_changed_current_source_blocks_action_from_earlier_adapter_context(studio,tmp_path):
    task=measured_task(studio,1);controller=TaskContinuation(studio);marker=tmp_path/'context.txt'
    configure(controller,tmp_path,'wait',marker);results=[]
    thread=threading.Thread(target=lambda:results.append(controller.run({'task_id':task['id'],'max_turns':1})))
    thread.start()
    try:
        wait_for(marker.is_file)
        studio.call('entity.add',{'entity':{'id':'owner_edit','kind':'box','params':{'size':[2,3,4]}}})
        marker.with_suffix('.release').touch();thread.join(8);assert not thread.is_alive()
        result=results[0]
        assert result['status']=='budget_exhausted' and result['turns'][0]['status']=='stale_context'
        assert result['current_remaining_count']==1
        assert not studio.call('task.status',{'task_id':task['id']})['items']['mean0']['attempts']
    finally:
        marker.with_suffix('.release').touch();thread.join(8)


def test_real_host_interruption_keeps_uncertain_action_without_duplicate_effect(studio,tmp_path):
    body='''import json,os,time
from pathlib import Path
def run(data):
    counter=Path(data["counter"])
    with counter.open("a") as f:
        f.write(data["action"]+"\\n");f.flush();os.fsync(f.fileno())
    if data.get("release"):
        deadline=time.monotonic()+12
        while not Path(data["release"]).is_file():
            if time.monotonic()>deadline:raise TimeoutError("Actual owner release absent")
            time.sleep(.01)
    return {"action":data["action"],"pid":os.getpid()}
'''
    cases=[{'input':{'counter':str(tmp_path/('qualification'+str(i))), 'action':str(i)},
            'checks':[{'path':'action','equals':str(i)}]} for i in range(2)]
    studio.call('factory.build',{'spec':{'id':'owned.append','effects':['owned_test_file.write'],'pure':False},
                                'code':body,'qualification_cases':cases})
    counter=tmp_path/'normal-effects.txt';release=tmp_path/'release-worker'
    task=studio.call('task.create',{'intent':'Execute the one required owned file action','operation':'owned.append',
        'args':{'counter':str(counter),'action':'one-owned-action','release':str(release)}})
    controller=TaskContinuation(studio);configure(controller,tmp_path)
    command='''import sys
from imaginery.service import StudioService
from imaginery.store import ProjectStore
from imaginery.task_continuation import TaskContinuation
service=StudioService(ProjectStore.open(sys.argv[1]))
try:TaskContinuation(service).run({"task_id":sys.argv[2]})
finally:service.manager.close()
'''
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(path) for path in sys.path if path)
    process=subprocess.Popen([sys.executable,'-c',command,str(studio.store.project_dir),task['id']],
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    try:
        wait_for(counter.is_file)
        index=json.loads((controller.folder/('task-'+task['id']+'.json')).read_text())
        path=controller.runs/(index['run_id']+'.json')
        pending=json.loads(path.read_text());assert pending['active_action']['operation']=='task.run'
        process.kill();process.communicate(timeout=8);assert process.returncode!=0
        release.touch()
        factory_runs=studio.store.project_dir/'recipes'/'factory'/'runs'
        def actual_body_result():
            for output in factory_runs.glob('*/output.json'):
                try:
                    value=json.loads(output.read_text())
                except json.JSONDecodeError:
                    # The worker can create its output before the write is
                    # complete. Keep polling under the original deadline.
                    continue
                if value.get('action')=='one-owned-action':return value
        result=wait_for(actual_body_result)
        assert result['pid']!=process.pid and counter.read_text().splitlines()==['one-owned-action']
        resumed=TaskContinuation(studio).run({'task_id':task['id'],'new_budget':True})
        assert resumed['status']=='requires_reconciliation' and resumed['id']==pending['id']
        assert resumed['budget']['id']==pending['budget']['id'] and resumed['budget']['turns_started']==1
        assert counter.read_text().splitlines()==['one-owned-action']
        assert studio.call('task.status',{'task_id':task['id']})['status']=='running'
    finally:
        release.touch()
        if process.poll() is None:process.kill();process.communicate(timeout=8)

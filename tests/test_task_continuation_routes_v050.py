"""Continuation is callable through ordinary service, CLI and MCP surfaces."""
import json
import os
import subprocess
import sys

from imaginery.service import tool_definitions
from test_task_continuation_v050 import ADAPTER,measured_task,missing_task,studio


def cli(studio,name,args):
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(path) for path in sys.path if path)
    return subprocess.run([sys.executable,'-X','utf8','-m','imaginery.cli',
        '--project',str(studio.store.project_dir),'command',name,'--args',json.dumps(args)],
        env=env,capture_output=True,text=True,timeout=30)


def test_actual_cli_continuation_retains_public_service_views_and_receipts(studio,tmp_path):
    task=measured_task(studio);script=tmp_path/'explicit-adapter.py';script.write_text(ADAPTER)
    configured=studio.call('task.configure_host',{'profile':'owner_configured_local_process',
        'argv':[sys.executable,str(script),'continue'],'timeout_seconds':10})
    assert configured['status']=='configured' and configured['actual_probe']['process_exit_code']==0
    initial=studio.call('task.view',{'task_id':task['id'],'limit':1})
    assert initial['coverage']['total_count']==2 and initial['coverage']['omitted_suffix_count']==1
    actual=cli(studio,'task.continue',{'task_id':task['id'],'max_turns':4})
    assert actual.returncode==0,actual.stdout+actual.stderr
    done=json.loads(actual.stdout)
    assert done['status']=='completed' and done['current_remaining_count']==0
    assert done['budget']['turns_started']==2
    assert all(turn['adapter_receipt']['process_exit_code']==0 for turn in done['turns'])
    status=studio.call('task.continuation_status',{'run_id':done['id']})
    assert status['id']==done['id'] and status['current_basis_matches']
    current=studio.call('task.view',{'task_id':task['id']})
    assert current['remaining_count']==0 and current['coverage']['complete']
    old_tail=studio.call('task.view',{'cursor':initial['next_cursor'],'limit':1})
    assert old_tail['snapshot']==initial['snapshot'] and not old_tail['current_basis_matches']
    for row in current['items']:
        assert row['execution']['status']=='completed'
    retained=studio.call('task.status',{'task_id':task['id']})
    assert [retained['results']['mean'+str(i)]['output']['mean'] for i in range(2)]==[3,4]


def test_unavailable_host_is_incomplete_on_actual_cli_and_keeps_required_work(studio):
    task=missing_task(studio,2)
    actual=cli(studio,'task.continue',{'task_id':task['id']})
    assert actual.returncode==3,actual.stdout+actual.stderr
    assert json.loads(actual.stdout)['status']=='provider_not_available'
    view=studio.call('task.view',{'task_id':task['id']})
    assert view['remaining_count']==2 and all(not row['execution']['attempts'] for row in view['items'])


def test_real_mcp_session_discovers_and_reads_progressive_task_and_event_views(studio):
    task=missing_task(studio,1,large=True)
    view=studio.call('task.view',{'task_id':task['id'],'max_bytes':1024})
    handle=view['items'][0]['record_handle']
    definitions={definition['name']:definition for definition in tool_definitions()}
    expected={'task_view','task_view_record','task_events','task_configure_host','task_continue','task_continuation_status'}
    assert expected<=set(definitions)
    assert definitions['task_continue']['inputSchema']['required']==['task_id']
    messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},
              {'jsonrpc':'2.0','method':'notifications/initialized'},
              {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'task_view_record','arguments':{'record_handle':handle,'max_bytes':511}}},
              {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'task_events','arguments':{'task_id':task['id']}}}]
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(path) for path in sys.path if path)
    process=subprocess.run([sys.executable,'-X','utf8','-m','imaginery.cli',
        '--project',str(studio.store.project_dir),'serve-mcp'],
        input=''.join(json.dumps(message)+'\n' for message in messages),env=env,capture_output=True,text=True,timeout=30)
    assert process.returncode==0,process.stdout+process.stderr
    replies={value['id']:value for line in process.stdout.splitlines() if (value:=json.loads(line)).get('id')}
    record=json.loads(replies[2]['result']['content'][0]['text'])
    events=json.loads(replies[3]['result']['content'][0]['text'])
    assert not record['complete'] and len(record['text'].encode())<=511
    assert record['sha256']==view['items'][0]['sha256']
    assert events['task_id']==task['id'] and events['events'] and events['status']=='events'

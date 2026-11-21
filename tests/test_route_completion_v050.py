"""Measured producer constraints must reach task and process completion."""
import json
import os
import subprocess
import sys

import pytest

from imaginery.actors import make_rig
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'project'))
    yield service
    service.manager.close()


def run_task(studio,operation,args):
    task=studio.call('task.create',{'intent':'Execute the declared producer with its exact constraints',
        'steps':[{'id':'produce','operation':operation,'args':args}]})
    return studio.call('task.run',{'task_id':task['id']})


def command(studio,operation,args):
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(x) for x in sys.path if x)
    return subprocess.run([sys.executable,'-m','imaginery.cli','--project',str(studio.store.project_dir),
        'command',operation,'--args',json.dumps(args)],capture_output=True,text=True,env=env,timeout=120)


@pytest.mark.parametrize('entity_route',[False,True])
def test_unreachable_qem_target_stays_incomplete_through_task_and_cli(studio,entity_route):
    arrays={'vertices':[[0,0,0],[1,0,0],[1,1,0],[0,1,0]],'faces':[[0,1,2],[0,2,3]]}
    if entity_route:
        studio.call('entity.add',{'id':'plane','kind':'mesh','params':{'source_mesh':arrays}})
    args={**({'entity_id':'plane'} if entity_route else arrays),'target_triangles':1,'preserve_boundary':True}
    done=run_task(studio,'geometry.simplify',args)
    assert done['status']=='needs_repair' and done['items']['produce']['status']=='failed',done
    process=command(studio,'geometry.simplify',args)
    assert process.returncode==3,process.stdout+process.stderr
    result=json.loads(process.stdout)
    assert result['status']=='constrained'
    reports=result['operations'] if entity_route else result['report']['operations']
    assert reports[-1]['achieved_triangles']==2 and reports[-1]['requested_triangles']==1
    # A separate fulfilled producer remains a normal success, with real arrays.
    fulfilled=command(studio,'geometry.simplify',{**arrays,'target_triangles':2})
    assert fulfilled.returncode==0 and len(json.loads(fulfilled.stdout)['faces'])==2


def test_limited_retarget_preserves_candidate_but_does_not_complete_task(studio):
    studio.call('entity.add',{'id':'body','kind':'box','params':{'size':[.2,.2,2]}})
    made=studio.call('actor.rig',{'actor_id':'target','entity_id':'body','joint_count':3,
        'limits':{'joint_0':{'min':[-10,-10,-10],'max':[10,10,10]}}})
    source_rig=make_rig([{k:joint[k] for k in ('id','parent','role','rest_position')} for joint in made['rig']['joints']])
    args={'actor_id':'target','source_rig':source_rig,'motion_id':'limited',
          'frames':[{'time':0,'pose':{}},{'time':1,'pose':{'joint_0':{'euler_deg':[0,0,35]}}}]}
    done=run_task(studio,'actor.retarget',args)
    candidate=studio.store.source['actors']['target']['motions']['limited']
    assert candidate['status']=='limit_constrained' and candidate['clamped_joint_samples']
    assert done['status']=='needs_repair' and done['items']['produce']['status']=='failed',done
    process=command(studio,'actor.retarget',args)
    assert process.returncode==3,process.stdout+process.stderr
    result=json.loads(process.stdout)
    assert max(abs(angle) for angle in result['frames'][-1]['pose']['joint_0']['euler_deg'])<=10
    fulfilled=command(studio,'actor.retarget',{**args,'motion_id':'within_limits',
        'frames':[{'time':0,'pose':{}},{'time':1,'pose':{'joint_0':{'euler_deg':[0,0,5]}}}]})
    assert fulfilled.returncode==0 and json.loads(fulfilled.stdout)['status']=='retargeted'


def test_unreachable_gait_contact_does_not_complete_task(studio):
    made=studio.call('actor.rig',{'actor_id':'chain','body_plan':'chain','height_m':1.5,'radius_m':.1,'joint_count':4})
    foot=made['rig']['joints'][-1]['id']
    args={'actor_id':'chain','foot_joints':[foot],'support':{'plane_z':0},'motion_id':'unreachable',
          'path':[{'time':0,'translation':[0,0,0]},{'time':1,'translation':[0,0,3]}]}
    done=run_task(studio,'actor.gait',args)
    candidate=studio.store.source['actors']['chain']['motions']['unreachable']
    assert candidate['status']=='contact_unresolved'
    assert max(target['error_m'] for check in candidate['contact_checks'] for target in check['targets'])>.005
    assert done['status']=='needs_repair' and done['items']['produce']['status']=='failed',done
    process=command(studio,'actor.gait',args)
    assert process.returncode==3,process.stdout+process.stderr
    fulfilled=command(studio,'actor.gait',{**args,'motion_id':'stationary',
        'path':[{'time':0,'translation':[0,0,0]},{'time':1,'translation':[0,0,0]}]})
    assert fulfilled.returncode==0 and json.loads(fulfilled.stdout)['status']=='generated'


@pytest.mark.parametrize('mismatch',[{'units':'feet'},{'frame':'Y_UP'},{'input_type':'array'},{'output_type':'array'}])
def test_native_fallback_resolver_honors_the_same_typed_need(studio,mismatch):
    resolved=studio.call('capability.resolve',{'operation':'entity.add',**mismatch})
    assert resolved['provider'] is None and set(mismatch)<=set(resolved['rejected'][0]['mismatch'])
    task=studio.call('task.create',{'intent':'Create only through the requested typed contract',
        'steps':[{'id':'body','operation':'entity.add','need':mismatch,'args':{'id':'body','kind':'box'}}]})
    refused=studio.call('task.run',{'task_id':task['id']})
    assert refused['status']=='WAIT_HOST_PULL' and not studio.store.source['entities']
    accepted=studio.call('capability.resolve',{'operation':'entity.add','units':'m','frame':'Z_UP',
                                             'input_type':'object','output_type':'object'})
    assert accepted['provider'] and accepted['status']=='resolved'

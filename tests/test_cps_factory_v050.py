import copy
import json
from pathlib import Path
import pytest
from imaginery.store import ProjectStore,digest
from imaginery.service import StudioService
from imaginery.cps import gates,check_gate,validate_kernel
from imaginery.provenance import file_sha256

@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'cps-project'));yield s;s.manager.close()

def apply(s,action,**data):
    kernel=s.store.source.get('workflow',{}).get('cps',{}).get('kernel',{})
    return s.call('cps.apply',{'action':action,'expected_version':kernel.get('version'),**data})['result']['session']

def reach_delivery(s,required=()):
    """Exercise the actual Lite state transitions with explicit test records."""
    kernel=s.store.source['workflow']['cps']['kernel']
    utterance=kernel['records']['SourceUtteranceLog'][-1]['payload'][0]
    span={'utterance_id':utterance['id'],'start':0,'end':len(utterance['text'])}
    records={
      'S1':[('IntentField',{'source_spans':[span]}),('InterpretationDelta',{'preserved':['brief']}),('DistinctiveSignalSet',{'items':[]})],
      'S2':[('ConstraintSet',{'items':[]}),('ParticipationPolicy',{'host':'author'}),('ExplorationAxes',{'items':[{'id':'shape'}]})],
      'S3':[('FamiliarityEvidenceBundle',{'items':[{'path':__file__,'sha256':file_sha256(__file__)}]}),('FamiliarityMap',{'items':[{'provenance':__file__,'layer':'geometry','scope':'test asset','confidence':'declared'}]}),('BaselineQuarantinePolicy',{'hard_quarantine':False})],
      'S4':[('PreVerificationSeeds',{'items':[{'id':'a','domain_provenance':['box']},{'id':'b','domain_provenance':['sphere']}]}),('SeedBudget',{'minimum':2}),('DomainProvenanceRecords',{'items':[{'source':'fixture'}]}),('ImportedDomainEvents',{'items':[]})],
      'S5':[('IdeaBranches',{'items':[{'id':'a','mechanism':'connected shapes','relations':['supports'],'core_claim':'editable geometry'}]}),('ProtectedHypotheses',{'items':[]}),('MinimumDevelopmentContract',{'required_fields':['mechanism','relations','core_claim']})],
      'S8':[('SynthesisCandidate',{'sources':['a','b'],'kept':['a'],'removed':['b'],'protected_ids':list(required),'lineage':['a']}),('PreLockCheckpointRecord',{'recorded':True}),('SignalConfrontationRecord',{'items':[]})],
      'S9':[('CreativeCore',{'id':'core','version':1,'relations':[{'from':'head','to':'support'}],'protected_ids':list(required)}),('OutputContract',{'format':'glb','required_ids':list(required),'excluded_ids':[]}),('ContractConsistencyRecord',{'consistent':True})],
    }
    while s.store.source['workflow']['cps']['kernel']['state']!='S10':
        state=s.store.source['workflow']['cps']['kernel']['state']
        if state in {'S6','S7'}:
            apply(s,'skip_optional',state=state,reason='Finite asset fixture has no required system model or external verification')
            continue
        for name,payload in records.get(state,[]):apply(s,'record',type=name,payload=payload)
        result=apply(s,'advance')
        assert result['kernel']['state']!=state,result['kernel']['gates']
    for name,payload in [('ViolationSet',{'items':[]}),('RetryPolicy',{'max_repairs':2})]:apply(s,'record',type=name,payload=payload)

def test_cps_source_spans_epistemic_authority_versions_and_core_lock(studio):
    s=studio;session=apply(s,'start',utterance='A bronze head with a complete neck',explicit=True,features={'system':True})
    assert session['kernel']['profile']=='FULL' and len(gates())==25
    assert apply(s,'advance')['kernel']['state']=='S1'
    span={'utterance_id':'utterance-1','start':0,'end':33}
    apply(s,'record',type='IntentField',payload={'source_spans':[span]})
    apply(s,'record',type='InterpretationDelta',payload={'preserved':['head','neck']})
    apply(s,'record',type='DistinctiveSignalSet',payload={'items':[{'id':'neck','signal_class':'required','epistemic_status':'INFERRED','hard_constraint':True,'authority':'user','source_spans':[span]}]})
    failed=apply(s,'advance');assert failed['kernel']['state']=='S1' and failed['kernel']['gates']['GATE-S1-INTENT']['status']=='FAIL'
    apply(s,'record',type='DistinctiveSignalSet',payload={'items':[{'id':'neck','signal_class':'required','epistemic_status':'CONFIRMED','hard_constraint':True,'authority':'user','source_spans':[span]}]})
    assert apply(s,'advance')['kernel']['state']=='S2'
    with pytest.raises(ValueError,match='version conflict'):s.call('cps.apply',{'action':'record','expected_version':0,'type':'X','payload':{}})
    with pytest.raises(PermissionError):apply(s,'record',type='CreativeCore',payload={'id':'x'},role='Verifier')
    for name,payload in [('SynthesisCandidate',{'sources':['a']}),('CreativeCore',{'id':'core','version':1,'relations':[{'from':'head','to':'neck'}],'protected_ids':['neck']}),('OutputContract',{'format':'glb','required_ids':['neck'],'excluded_ids':[]}),('ContractConsistencyRecord',{'consistent':True})]:apply(s,'record',type=name,payload=payload)
    apply(s,'lock_core')
    with pytest.raises(PermissionError,match='Locked core'):apply(s,'record',type='CreativeCore',payload={'id':'replacement'})
    with pytest.raises(ValueError,match='cps.apply'):s.call('workflow.configure',{'cps':{'activation':'inactive'}})
    changed=apply(s,'change_core',proposal={'expected_version':1,'reason':'user requested a torso','impact':['geometry'],'core':{'id':'core','relations':[{'from':'head','to':'torso'}]}})
    assert changed['kernel']['branches']['core@1']['protected_ids']==['neck']
    assert changed['kernel']['records']['CreativeCore'][-1]['payload']['version']==2
    validate_kernel(s.store.source['workflow']['cps'])

def test_no_empty_gate_pass_and_actual_artifact_basis(studio,tmp_path):
    s=studio;apply(s,'start',utterance='Make an editable asset',explicit=True)
    kernel=s.store.source['workflow']['cps']['kernel']
    for gid in gates():
        if gid in {'GATE-ACTIVATION','GATE-PROFILE-ROUTE','GATE-S0-INTAKE'}:continue
        assert check_gate(kernel,gid)['status'] not in {'PASS','PASS_WITH_ASSURANCE_LIMIT'},gid
    file=tmp_path/'asset.bin';file.write_bytes(b'asset')
    for name,payload in [('Artifact',{'path':str(file),'sha256':file_sha256(file)}),('ViolationSet',{'items':[]}),('RetryPolicy',{'max_repairs':2})]:apply(s,'record',type=name,payload=payload)
    gate=apply(s,'gate',gate_id='GATE-S10-RENDER')['kernel']['gates']['GATE-S10-RENDER'];assert gate['status'].startswith('PASS')
    s.call('entity.add',{'entity':{'id':'extra','kind':'sphere','params':{'radius':.5}}})
    gate=apply(s,'gate',gate_id='GATE-S10-RENDER')['kernel']['gates']['GATE-S10-RENDER'];assert gate['status']=='FAIL'
    file.write_bytes(b'changed')
    assert 'Artifact bytes changed' in apply(s,'gate',gate_id='GATE-S10-RENDER')['kernel']['gates']['GATE-S10-RENDER']['failures']

def test_factory_real_body_qualification_independent_reuse_and_driver(studio):
    s=studio;missing=s.call('capability.resolve',{'operation':'statistics.mean','units':'unitless','frame':'none'})
    assert missing['provider'] is None
    created=s.call('factory.build',{'spec':{'id':'statistics.mean','units':'unitless','frame':'none','output_checks':[{'path':'mean','finite':True}]},'code':'def run(data):\n    values=data["values"]\n    return {"mean":sum(values)/len(values),"count":len(values)}\n','qualification_cases':[{'input':{'values':[2,4]},'checks':[{'path':'mean','equals':3}]},{'input':{'values':[1,3,5]},'checks':[{'path':'mean','equals':3}]}]})
    assert created['body_qualified']
    incompatible=s.call('capability.resolve',{'operation':'statistics.mean','units':'m'});assert incompatible['provider'] is None
    one=s.call('factory.invoke',{'provider_id':'statistics.mean','input':{'values':[10,20]}})
    two=s.call('factory.invoke',{'provider_id':'statistics.mean','input':{'values':[1,2,3,4]}})
    assert one['output']['mean']==15 and two['provider_state']=='QUALIFIED_NORMAL_REUSE'
    task=s.call('task.create',{'intent':'Compute independent means','steps':[{'id':'first','operation':'statistics.mean','args':{'values':[8,10]},'need':{'units':'unitless'},'checks':[{'path':'output.mean','equals':9}]},{'id':'next','operation':'statistics.mean','depends_on':['first'],'args':{'values':[{'$result':'first.output.mean'},11]},'checks':[{'path':'output.mean','equals':10}]}]})
    done=s.call('task.run',{'task_id':task['id']});assert done['status']=='completed',done
    assert done['results']['next']['output']['mean']==10
    changed=s.call('capability.resolve',{'operation':'statistics.mean'});assert changed['query_basis']!=missing['query_basis']

def test_missing_required_body_stays_in_frontier_and_becomes_runnable(studio):
    s=studio;task=s.call('task.create',{'intent':'Produce a missing transform','steps':[{'id':'missing','operation':'transform.square','args':{'x':7},'checks':[{'path':'output','equals':49}]}]})
    pending=s.call('task.run',{'task_id':task['id']});assert pending['status']=='WAIT_HOST_PULL'
    assert pending['items']['missing']['factory_request']['required']
    s.call('factory.build',{'spec':{'id':'transform.square'},'code':'def run(d):\n    return d["x"]*d["x"]\n','qualification_cases':[{'input':{'x':2},'checks':[{'equals':4}]},{'input':{'x':5},'checks':[{'equals':25}]}]})
    done=s.call('task.run',{'task_id':task['id']});assert done['status']=='completed' and done['results']['missing']['output']==49

def _timed_provider(studio):
    return studio.call('factory.build',{'spec':{'id':'timed.value','pure':True,'effects':[],'resources':{'cpu':1,'ram_bytes':128000000}},
        'code':'import time,os\ndef run(d):\n    start=time.time()\n    time.sleep(d.get("delay",0))\n    return {"value":d["value"],"start":start,"end":time.time(),"pid":os.getpid()}\n',
        'qualification_cases':[{'input':{'value':1},'checks':[{'path':'value','equals':1}]},{'input':{'value':2},'checks':[{'path':'value','equals':2}]}]})

def test_task_parallel_real_processes_resume_and_scoped_input_repair(studio):
    s=studio;_timed_provider(s)
    for eid in ('left','right'):s.call('entity.add',{'entity':{'id':eid,'kind':'box','params':{'size':[1,1,1]}}})
    task=s.call('task.create',{'intent':'Compute two independent products and retain their downstream result','steps':[
        {'id':'left','operation':'timed.value','args':{'value':3,'delay':.3},'reads':['entities.left']},
        {'id':'right','operation':'timed.value','args':{'value':4,'delay':.3},'reads':['entities.right']},
        {'id':'dependent','operation':'timed.value','args':{'value':{'$result':'left.output.value'}},'depends_on':['left']} ]})
    first=s.call('task.run',{'task_id':task['id'],'workers':2})
    assert first['status']=='completed',first
    a,b=first['results']['left']['output'],first['results']['right']['output']
    assert a['pid']!=b['pid'] and min(a['end'],b['end'])>max(a['start'],b['start'])
    unchanged=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert all(len(item['attempts'])==1 for item in unchanged['items'].values())
    s.call('entity.update',{'id':'left','patch':{'position':[2,0,0]}})
    repaired=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert repaired['status']=='completed' and repaired['invalidated_steps']==['dependent','left']
    assert len(repaired['items']['left']['attempts'])==len(repaired['items']['dependent']['attempts'])==2
    assert len(repaired['items']['right']['attempts'])==1

def test_task_cancels_active_owned_process_then_resumes_without_dropping_work(studio):
    import threading,time
    s=studio;_timed_provider(s)
    task=s.call('task.create',{'intent':'Produce a value after an interruptible operation','steps':[{'id':'work','operation':'timed.value','args':{'value':7,'delay':5}}]})
    result={};thread=threading.Thread(target=lambda:result.update(s.call('task.run',{'task_id':task['id']})));thread.start()
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if s.call('task.status',{'task_id':task['id']})['items']['work']['status']=='running':break
        time.sleep(.02)
    s.call('task.cancel',{'task_id':task['id']});thread.join(3)
    assert not thread.is_alive() and result['status']=='cancelled'
    s.call('task.retry',{'task_id':task['id'],'step_id':'work','args':{'value':7}})
    done=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert done['status']=='completed' and done['original_requirements']==['timed.value']

def test_failed_measured_status_cannot_be_accepted_as_completed(studio):
    s=studio
    s.call('factory.build',{'spec':{'id':'measured.status'},'code':'def run(d):\n    return {"status":"PASS" if d["x"]<3 else "FAIL"}\n','qualification_cases':[{'input':{'x':1},'checks':[{'path':'status','equals':'PASS'}]},{'input':{'x':2},'checks':[{'path':'status','equals':'PASS'}]}]})
    # Factory wraps its result, so the final predicate explicitly binds the
    # body outcome as it would any domain-specific measured contract.
    task=s.call('task.create',{'intent':'Require a passing measured producer','steps':[{'id':'measure','operation':'measured.status','args':{'x':4},'checks':[{'path':'output.status','equals':'PASS'}]}]})
    failed=s.call('task.run',{'task_id':task['id']})
    assert failed['status']=='needs_repair' and failed['items']['measure']['status']=='failed'

def test_completion_rechecks_render_against_current_scene(studio,tmp_path):
    s=studio;apply(s,'start',utterance='Deliver the current editable asset',explicit=True)
    reach_delivery(s)
    artifact=tmp_path/'asset.bin';artifact.write_bytes(b'asset')
    sha=file_sha256(artifact)
    for name,payload in [('Artifact',{'path':str(artifact),'sha256':sha}),
                         ('ViolationSet',{'items':[]}),('RetryPolicy',{'max_repairs':2}),
                         ('RenderGateRecord',{'artifact_hash':sha,'status':'PASS'}),
                         ('PassTicket',{'artifact_hash':sha})]:
        apply(s,'record',type=name,payload=payload)
    assert apply(s,'gate',gate_id='GATE-S10-RENDER')['kernel']['gates']['GATE-S10-RENDER']['status'].startswith('PASS')
    assert apply(s,'gate',gate_id='GATE-COMPLETION-DELIVERY')['kernel']['gates']['GATE-COMPLETION-DELIVERY']['status'].startswith('PASS')
    # The same file is valid for the old source, but cannot certify an edited
    # scene merely because no caller explicitly repeated the render gate.
    s.call('entity.add',{'entity':{'id':'later','kind':'sphere','params':{'radius':.2}}})
    decision=apply(s,'gate',gate_id='GATE-COMPLETION-DELIVERY')['kernel']['gates']['GATE-COMPLETION-DELIVERY']
    assert decision['status']=='FAIL',decision

def test_active_cps_enforces_native_publication_without_revision_cycle(studio,tmp_path):
    s=studio;s.call('entity.add',{'id':'head','kind':'box','params':{'size':[1,1,1]}})
    apply(s,'start',utterance='Create and deliver an editable head',explicit=True)
    target=tmp_path/'head.glb';target.write_bytes(b'old publication')
    early=s.call('export.glb',{'path':str(target)})
    assert early['status']=='candidate' and target.read_bytes()==b'old publication'
    assert {'cps.output_contract','cps.delivery'}<={r['id'] for r in early['acceptance']['criteria']}
    reach_delivery(s,required=['head'])
    assert s.call('workflow.check',{'observe':False})['status']!='accepted'
    revision=s.store.source['revision']
    delivered=s.call('export.glb',{'path':str(target)})
    assert delivered['status']=='completed',delivered['acceptance']
    assert s.store.source['revision']==revision
    assert target.read_bytes()[:4]==b'glTF'
    assert s.call('workflow.status')['status']=='accepted'
    assert s.call('workflow.check',{'observe':False})['status']=='accepted'
    target.write_bytes(b'changed after publication')
    assert s.call('workflow.status')['status']=='pending'
    assert s.call('workflow.check',{'observe':False})['status']!='accepted'

def test_cps_original_utterance_cannot_be_rewritten(studio):
    s=studio;apply(s,'start',utterance='Keep the original head and neck',explicit=True)
    with pytest.raises(ValueError,match='immutable'):
        apply(s,'record',type='SourceUtteranceLog',payload=[{'id':'utterance-1','text':'Only a sphere','source':'user'}])
    log=s.store.source['workflow']['cps']['kernel']['records']['SourceUtteranceLog'][-1]['payload']
    changed=apply(s,'record',type='SourceUtteranceLog',payload=log+[{'id':'utterance-2','text':'Add a torso','source':'user'}])
    assert changed['kernel']['records']['SourceUtteranceLog'][-1]['payload'][0]==log[0]

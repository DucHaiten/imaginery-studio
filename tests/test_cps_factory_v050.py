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

"""Actual configured proposer/compiler jobs with separate unseen qualification.

The proposer is explicitly a deterministic local program. No test calls it a
language model or treats its own output as qualification evidence.
"""
import copy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from imaginery.capability_transactions import CapabilityCoordinator
from imaginery.service import StudioService
from imaginery.store import ProjectStore,digest
from imaginery.synthesis import SynthesisFactory
from imaginery.tool_proposal import ToolProposal,candidate_origin_basis


PROPOSER='''import json,sys
request=json.load(sys.stdin)
response={"protocol":request["protocol"],"request_id":request["request_id"]}
if request["kind"]=="describe":
    response["capabilities"]=["finite_ast.propose"]
elif sys.argv[1]=="prose":
    response["notes"]="Here is the proposed implementation, approved and complete."
elif sys.argv[1]=="self_approval":
    response.update(ast={"op":"input","name":next(iter(request["spec"]["inputs"]))},passed=True)
elif sys.argv[1]=="forbidden":
    response["ast"]={"op":"file.write","args":[]}
elif sys.argv[1]=="oversize":
    response.update(ast={"op":"input","name":next(iter(request["spec"]["inputs"]))},notes="x"*20000)
else:
    from imaginery.synthesis import synthesize
    result=synthesize(request["spec"],request["training_cases"])
    if result["status"]!="candidate":raise RuntimeError("The public finite grammar has no candidate")
    response["ast"]=result["ast"]
print(json.dumps(response,ensure_ascii=False))
'''


@pytest.fixture
def studio(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'resource-pool'))
    service=StudioService(ProjectStore.create(tmp_path/'proposal-project'))
    yield service
    service.manager.close()


def configure(service,tmp_path,mode='enumerate',**options):
    script=tmp_path/('actual-proposer-'+mode+'.py');script.write_text(PROPOSER,encoding='utf-8')
    result=service.call('factory.configure_proposer',{'profile':'owner_configured_local_process',
        'argv':[sys.executable,str(script),mode],'provider_id':'actual-deterministic-process',**options})
    assert result['status']=='configured' and result['actual_probe']['process_exit_code']==0
    assert result['actual_probe']['worker_admission']['bound_before_provider_or_compiler']
    return script


def cube_request():
    def case(value):return {'input':{'edge':value},'expected':float(Decimal(str(value))**3)}
    validation=[case(-2.7),case(1.2)]
    spec={'id':'geometry.signed_cube','inputs':{'edge':{'kind':'scalar','dimensions':{'length':1},'domain':{'min':-5,'max':5}}},
          'output':{'kind':'scalar','dimensions':{'length':3},'domain':{'min':-125,'max':125}},
          'grammar':{'operations':['mul'],'constants':[]},'limits':{'max_nodes':5,'max_candidates':1000}}
    return {'spec':spec,'training_cases':[case(2),case(3)],'validation_commitment':digest(validation),
            'context':{'intent':'Tạo phép biến đổi thể tích có dấu từ đầu vào đo được.'}},validation


def test_actual_unavailable_provider_keeps_need_and_existing_finite_fallback(studio):
    request,validation=cube_request();missing=studio.call('factory.propose',request)
    assert missing['status']=='provider_not_available' and missing['required_need']['id']==request['spec']['id']
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None
    fallback=studio.call('factory.synthesize',{key:request[key] for key in ('spec','training_cases','validation_commitment')})
    assert fallback['status']=='candidate' and fallback['qualification']=='not_run'
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None


def test_real_proposer_compiler_private_candidate_then_fresh_normal_reuse(studio,tmp_path):
    configure(studio,tmp_path);request,validation=cube_request()
    candidate=studio.call('factory.propose',request)
    assert candidate['status']=='candidate',candidate
    assert candidate['origin_kind']=='configured_external_proposal' and candidate['qualification']=='not_run'
    assert not candidate['statistics']['enumeration_performed_by_host']
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None
    for kind in ('provider','compiler'):
        receipt=candidate[kind+'_receipt'];input_bytes=Path(receipt['input_path']).read_bytes()
        assert receipt['process_exit_code']==0 and receipt['worker_admission']['role']==('adapter' if kind=='provider' else 'compile')
        assert receipt['worker_admission']['bound_before_provider_or_compiler']
        assert hashlib.sha256(input_bytes).hexdigest()==receipt['input_sha256']
        assert b'validation_cases' not in input_bytes and request['validation_commitment'].encode() not in input_bytes
        for case in validation:
            assert str(case['input']['edge']).encode() not in input_bytes
            assert str(case['expected']).encode() not in input_bytes
    provider_out=json.loads(Path(candidate['provider_receipt']['output_path']).read_text(encoding='utf-8'))
    assert provider_out['provider_process']['pid']!=candidate['provider_receipt']['worker_pid']
    qualified=studio.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':validation})
    assert qualified['status']=='passed' and qualified['sealed_ns']<qualified['validated_ns']
    for value in (.3,-4.2):
        actual=studio.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],'input':{'edge':value}})
        assert actual['output']['value']==pytest.approx(float(Decimal(str(value))**3))
        assert actual['receipt']['process_exit_code']==0 and actual['receipt']['reuse_kind']=='independent_normal_route'
    assert actual['provider_state']=='QUALIFIED_NORMAL_REUSE'
    status=studio.call('factory.proposal_status',{'proposal_id':candidate['proposal_id']})
    assert status['candidate_integrity']=='current' and status['qualification_status']=='passed'


@pytest.mark.parametrize('mode',['prose','self_approval','forbidden'])
def test_untrusted_metadata_or_forbidden_host_body_cannot_become_a_capability(studio,tmp_path,mode):
    configure(studio,tmp_path,mode);request,_=cube_request()
    result=studio.call('factory.propose',request)
    assert result['status']=='requires_implementation',result
    assert result['provider_receipt']['process_exit_code']==0
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None
    assert not (studio.store.project_dir/'recipes'/'synthesis').exists()
    if mode=='forbidden':
        assert result['compiler_receipt']['process_exit_code']!=0
        assert 'unadmitted' in result['error'] or 'removed primitive' in result['error']
    else:assert 'self-authored outcome' in result['error']
    folder=studio.store.project_dir/'history'/'tool-proposals'/result['proposal_id']
    assert (folder/'provider'/'provider-stdout.json').is_file()
    assert json.loads((folder/'proposal.json').read_text(encoding='utf-8'))['status']=='requires_implementation'


def test_failed_withheld_candidate_preserves_actual_accepted_version(studio,tmp_path):
    code='def run(d):\n    return {"value":d["x"]*d["x"]}\n'
    existing=studio.call('factory.build',{'spec':{'id':'proposal.square','pure':True,'effects':[]},'code':code,
        'qualification_cases':[{'input':{'x':4},'checks':[{'path':'value','equals':16}]},
                               {'input':{'x':-2},'checks':[{'path':'value','equals':4}]}]})
    configure(studio,tmp_path)
    validation=[{'input':{'x':2},'expected':4},{'input':{'x':3},'expected':9}]
    request={'spec':{'id':'proposal.square','inputs':{'x':{'kind':'scalar','domain':{'min':-5,'max':5}}},
        'output':{'kind':'scalar'},'grammar':{'operations':['mul'],'constants':[]},'limits':{'max_nodes':3}},
        'training_cases':[{'input':{'x':0},'expected':0},{'input':{'x':1},'expected':1}],
        'validation_commitment':digest(validation)}
    before=CapabilityCoordinator(studio.store).records()['providers']['proposal.square']
    candidate=studio.call('factory.propose',request)
    assert candidate['status']=='candidate' and candidate['ast']['op']=='input'
    failed=studio.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':validation,
        'expected_hash':existing['provider']['implementation_hash']})
    assert failed['status']=='failed'
    after=CapabilityCoordinator(studio.store).records()['providers']['proposal.square']
    assert before['coordinator_version_id']==after['coordinator_version_id']
    assert studio.call('factory.invoke',{'provider_id':'proposal.square','input':{'x':7}})['output']['value']==49
    assert Path(candidate['candidate_path']).is_file()
    assert studio.call('factory.proposal_status',{'proposal_id':candidate['proposal_id']})['qualification_status']=='failed'
    repeated=studio.call('factory.propose',request)
    assert repeated['candidate_id']!=candidate['candidate_id']
    with pytest.raises(ValueError,match='already exposed'):
        studio.call('factory.synthesis_qualify',{'candidate_id':repeated['candidate_id'],'validation_cases':validation})


@pytest.mark.parametrize('artifact',['output.json','receipt.json'])
def test_changed_compiler_artifact_or_receipt_is_rejected_before_independent_qualification(studio,tmp_path,artifact):
    configure(studio,tmp_path);request,validation=cube_request();candidate=studio.call('factory.propose',request)
    folder=studio.store.project_dir/'history'/'tool-proposals'/candidate['proposal_id']/'compiler'
    path=folder/artifact;observed=json.loads(path.read_text(encoding='utf-8'))
    if artifact=='output.json':observed['ir']['program_sha256']='0'*64
    else:observed['worker_admission']['bound_before_provider_or_compiler']=False
    path.write_text(json.dumps(observed),encoding='utf-8')
    with pytest.raises(ValueError,match='artifact changed'):
        studio.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':validation})
    assert not (studio.store.project_dir/'recipes'/'synthesis'/'validation-use.json').exists()
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None


def test_current_provider_upgrade_keeps_the_actual_retained_old_program(studio,tmp_path):
    script=configure(studio,tmp_path);request,validation=cube_request();candidate=studio.call('factory.propose',request)
    studio.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':validation})
    factory=SynthesisFactory(studio.store);folder,record,_=factory._read(candidate['candidate_id'])
    basis=candidate_origin_basis(record,folder)
    script.write_text(PROPOSER+'\n# A new configured provider revision.\n',encoding='utf-8')
    configured=studio.call('factory.configure_proposer',{'profile':'owner_configured_local_process',
        'argv':[sys.executable,str(script),'enumerate'],'provider_id':'actual-new-provider-revision'})
    assert configured['status']=='configured' and candidate_origin_basis(record,folder)==basis
    actual=studio.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],'input':{'edge':1.7}})
    assert actual['output']['value']==pytest.approx(float(Decimal('1.7')**3))


def test_normal_task_candidate_qualification_and_resume_detect_changed_origin(studio,tmp_path):
    configure(studio,tmp_path);request,validation=cube_request()
    task=studio.call('task.create',{'intent':'Compile the externally proposed body, qualify it, then use its normal route','steps':[
        {'id':'propose','operation':'factory.propose','args':request},
        {'id':'qualify','operation':'factory.synthesis_qualify','depends_on':['propose'],
         'args':{'candidate_id':{'$result':'propose.candidate_id'},'validation_cases':validation}},
        {'id':'use','operation':'factory.synthesis_invoke','depends_on':['qualify'],
         'args':{'candidate_id':{'$result':'propose.candidate_id'},'input':{'edge':.4}},
         'checks':[{'path':'output.value','min':.063999999,'max':.064000001}]}]})
    partial=studio.call('task.run',{'task_id':task['id'],'max_steps':1})
    assert partial['status']=='requires_qualification' and partial['items']['propose']['status']=='produced_unqualified'
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='completed',done
    candidate=done['results']['propose'];factory=SynthesisFactory(studio.store)
    before=factory.dependency_basis(candidate['candidate_id'],include_qualification=True)
    uses=CapabilityCoordinator(studio.store).records()['providers'][request['spec']['id']]['uses']
    artifact=Path(candidate['provider_receipt']['output_path']);artifact.unlink()
    after=factory.dependency_basis(candidate['candidate_id'],include_qualification=True)
    assert after!=before
    resumed=studio.call('task.run',{'task_id':task['id']})
    assert resumed['status']!='completed' and 'use' in resumed['invalidated_steps']
    assert 'use' not in resumed['results']
    assert CapabilityCoordinator(studio.store).records()['providers'][request['spec']['id']]['uses']==uses


def test_real_output_budget_failure_is_retained_without_a_candidate(studio,tmp_path):
    configure(studio,tmp_path,'oversize',max_output_bytes=4096);request,_=cube_request()
    result=studio.call('factory.propose',request)
    assert result['status']=='requires_implementation' and 'byte budget' in result['error']
    assert result['provider_receipt']['status']=='failed'
    assert studio.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None


def test_output_budget_monitor_survives_actual_atomic_rename_and_counts_published_bytes(tmp_path,monkeypatch):
    from imaginery.tool_proposal import _output_bytes
    temporary=tmp_path/'output.json.tmp-observed';published=tmp_path/'output.json'
    temporary.write_bytes(b'x'*20000)
    real_scandir=os.scandir
    class DuringPublication:
        def __enter__(self):
            self.scan=real_scandir(tmp_path);self.scan.__enter__();return self
        def __exit__(self,*args):return self.scan.__exit__(*args)
        def __iter__(self):
            for entry in self.scan:
                if entry.name==temporary.name:
                    # Keep the real pre-rename DirEntry, then perform the same
                    # filesystem publication used by the subprocess writer.
                    os.replace(temporary,published)
                yield entry
    with monkeypatch.context() as patch:
        patch.setattr('imaginery.tool_proposal.os.scandir',lambda folder:DuringPublication())
        _output_bytes(tmp_path)
    assert not temporary.exists() and published.read_bytes()==b'x'*20000
    assert _output_bytes(tmp_path)==20000


def test_output_budget_monitor_propagates_permission_and_missing_directory_errors(tmp_path,monkeypatch):
    from imaginery.tool_proposal import _output_bytes
    class Denied:
        name='output.json'
        def stat(self):raise PermissionError('permission denied on an existing output')
    class Scan:
        def __enter__(self):return iter([Denied()])
        def __exit__(self,*args):return False
    with monkeypatch.context() as patch:
        patch.setattr('imaginery.tool_proposal.os.scandir',lambda folder:Scan())
        with pytest.raises(PermissionError,match='permission denied'):_output_bytes(tmp_path)
    with pytest.raises(FileNotFoundError):_output_bytes(tmp_path/'missing-owned-directory')

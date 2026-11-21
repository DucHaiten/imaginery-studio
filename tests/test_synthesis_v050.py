"""Independent input/domain and normal-consumer witnesses for typed synthesis."""
import asyncio
import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from imaginery.synthesis import (BudgetError, DomainError, SynthesisFactory, host_body_identity,
    compile_ir, execute_host_calls, execute_ir, execute_ir_async, infer_ast, normalize_spec, synthesize)
from imaginery.store import ProjectStore, digest
from imaginery.service import StudioService


def descriptor(dimensions, lo, hi, *, vector=False, frame=None, clock=None):
    return {'kind':'vector' if vector else 'scalar','size':3,'dimensions':dimensions,
            'frame':frame,'clock':clock,'domain':{'min':lo,'max':hi}}


def force_spec(*, vector=True):
    velocity=descriptor({'length':1,'time':-1},-100,100,vector=vector,frame='inertial_world',clock='seconds')
    return {'id':'mechanics.average_force','meaning':'constant_mass_average_force',
        'inputs':{'mass':descriptor({'mass':1},.1,100),'elapsed':descriptor({'time':1},.01,100,clock='seconds'),
                  'before':copy.deepcopy(velocity),'after':copy.deepcopy(velocity)},
        'output':{'kind':'vector' if vector else 'scalar','size':3,'dimensions':{'mass':1,'length':1,'time':-2},
                  'frame':'inertial_world','clock':'seconds'},
        'assumptions':{'constant_mass':True,'inertial_frame':True,'velocity_measure':'center_of_mass',
                       'time_measure':'positive_interval','output_time_kind':'average'},
        'grammar':{'operations':['add','sub','mul','div'],'constants':[]},
        'limits':{'max_nodes':7,'max_candidates':350000,'max_seconds':30},
        'tolerance':{'absolute':1e-9,'relative':1e-9}}


def momentum_oracle(values):
    """Independent endpoint momentum accounting, with decimal arithmetic."""
    mass=Decimal(str(values['mass']));dt=Decimal(str(values['elapsed']))
    def component(before,after):
        p_start=mass*Decimal(str(before));p_end=mass*Decimal(str(after))
        return float((p_end-p_start)/dt)
    if isinstance(values['before'],list):return [component(a,b) for a,b in zip(values['before'],values['after'])]
    return component(values['before'],values['after'])


TRAINING=[
    {'mass':2.3,'elapsed':.7,'before':[-1,2,.5],'after':[3,-2,1.3]},
    {'mass':.8,'elapsed':2.2,'before':[1,-2,0],'after':[-4,3,1]},
    {'mass':4,'elapsed':.3,'before':[2,1,-3],'after':[2,1,-3]},
]


def observations(inputs):
    return [{'input':copy.deepcopy(values),'expected':momentum_oracle(values)} for values in inputs]


@pytest.fixture(scope='module')
def force_candidate():
    result=synthesize(force_spec(),observations(TRAINING))
    assert result['status']=='candidate',result
    return result


def test_enumerates_actual_generic_formula_and_independent_values(force_candidate):
    candidate=force_candidate
    assert candidate['statistics']['generated']>len(TRAINING)
    assert not candidate['statistics']['output_signature_pruning']
    # Values, signs, magnitudes, duration and vector direction differ from training.
    heldout=[{'mass':17.4,'elapsed':.13,'before':[.2,-.7,9.1],'after':[11.3,.4,-8.7]},
             {'mass':.14,'elapsed':37,'before':[-40.2,32.6,8.8],'after':[-40.2,32.6,8.8]}]
    for values in heldout:
        actual=execute_ir(candidate['ir'],values)
        assert actual['value']==pytest.approx(momentum_oracle(values),rel=1e-9,abs=1e-9)
        assert actual['instructions_executed']==len(actual['trace'])
        assert actual['fuel_used']>actual['instructions_executed']
    assert candidate['dependencies']==sorted(force_spec()['inputs'])


def test_intermediate_domain_rejects_zero_velocity_change_reciprocal():
    spec=normalize_spec(force_spec(vector=False))
    term=lambda name:{'op':'input','name':name}
    bad={'op':'div','args':[term('mass'),{'op':'div','args':[term('elapsed'),
         {'op':'sub','args':[term('after'),term('before')]}]}]}
    with pytest.raises(DomainError,match='denominator can be zero'):
        infer_ast(bad,spec)


def test_physical_assumptions_and_frame_compatibility_are_separate():
    for changes in ({'constant_mass':False},{'inertial_frame':False},{'velocity_measure':'joint_tip'},
                    {'output_time_kind':'instantaneous'}):
        spec=force_spec();spec['assumptions'].update(changes)
        with pytest.raises(DomainError):normalize_spec(spec)
    spec=force_spec();spec['inputs']['after']['frame']='moving_camera'
    with pytest.raises(DomainError,match='share one explicit inertial frame'):normalize_spec(spec)
    spec=force_spec();spec['meaning']='instantaneous_force'
    with pytest.raises(DomainError,match='do not determine instantaneous'):normalize_spec(spec)
    spec=force_spec();spec['inputs']['elapsed']['domain']['min']=0
    with pytest.raises(DomainError,match='strictly positive'):normalize_spec(spec)


def test_removed_primitive_preserves_required_frontier():
    spec=force_spec();spec['grammar']['operations']=['add','sub','mul'];spec['limits']['max_candidates']=12000
    result=synthesize(spec,observations(TRAINING))
    assert result['status']=='requires_implementation'
    assert result['not_a_general_unsat_proof']
    assert result['frontier']['retained_syntax_nodes']>0


def test_actual_ir_fuel_stack_array_allocation_and_output_limits(force_candidate):
    for budget in ({'fuel':1},{'max_stack':1},{'max_array_elements':1},
                   {'max_allocation_bytes':8},{'max_output_bytes':1}):
        with pytest.raises(BudgetError):execute_ir(force_candidate['ir'],TRAINING[0],limits=budget)
    wrong=copy.deepcopy(force_candidate['ir']);wrong['instructions'][0]['type']['dimensions'][0]+=1
    wrong['program_sha256']=digest({k:v for k,v in wrong.items() if k!='program_sha256'})
    with pytest.raises(ValueError,match='not derived'):execute_ir(wrong,TRAINING[0])
    outside=copy.deepcopy(TRAINING[0]);outside['elapsed']=0
    with pytest.raises(DomainError,match='outside'):execute_ir(force_candidate['ir'],outside)


def test_training_equivalence_does_not_prove_heldout_equivalence(tmp_path):
    spec={'id':'ambiguous.selection','inputs':{'x':descriptor({},-10,10),'y':descriptor({},-10,10)},
          'output':{'kind':'scalar'},'required_inputs':[],
          'grammar':{'operations':['add'],'constants':[]},'limits':{'max_nodes':3}}
    training=[{'input':{'x':2,'y':2},'expected':2},{'input':{'x':3,'y':3},'expected':3}]
    withheld=[{'input':{'x':4,'y':-2},'expected':-2},{'input':{'x':-3,'y':5},'expected':5}]
    store=ProjectStore.create(tmp_path/'ambiguous');factory=SynthesisFactory(store)
    first=factory.synthesize({'spec':spec,'training_cases':training,'validation_commitment':digest(withheld)})
    assert first['ast']=={'op':'input','name':'x'}
    failed=factory.qualify({'candidate_id':first['candidate_id'],'validation_cases':withheld})
    assert failed['status']=='failed' and not all(c['passed'] for c in failed['checks'])
    second=factory.synthesize({'spec':spec,'training_cases':training,'validation_commitment':digest(withheld)})
    with pytest.raises(ValueError,match='already exposed'):
        factory.qualify({'candidate_id':second['candidate_id'],'validation_cases':withheld})


@pytest.mark.parametrize('reuse',['reorder','partial_overlap','changed_expected','numeric_encoding','legacy_reorder'])
def test_exposed_input_cannot_become_fresh_by_changing_split_encoding(tmp_path,reuse):
    spec={'id':'ambiguous.selection','inputs':{'x':descriptor({},-10,10),'y':descriptor({},-10,10)},
          'output':{'kind':'scalar'},'required_inputs':[],
          'grammar':{'operations':['add'],'constants':[]},'limits':{'max_nodes':3}}
    training=[{'input':{'x':2,'y':2},'expected':2},{'input':{'x':3,'y':3},'expected':3}]
    withheld=[{'input':{'x':4,'y':-2},'expected':-2},{'input':{'x':-3,'y':5},'expected':5}]
    store=ProjectStore.create(tmp_path/'split-exposure');factory=SynthesisFactory(store)
    first=factory.synthesize({'spec':spec,'training_cases':training,'validation_commitment':digest(withheld)})
    failed=factory.qualify({'candidate_id':first['candidate_id'],'validation_cases':withheld})
    assert failed['status']=='failed'
    if reuse=='legacy_reorder':
        (factory.folder/'validation-use.json').write_text(json.dumps({digest(withheld):first['candidate_id']}))
    changed=copy.deepcopy(list(reversed(withheld)))
    if reuse=='partial_overlap':changed[1]={'input':{'x':8,'y':-7},'expected':-7}
    elif reuse=='changed_expected':
        for row in changed:row['expected']=row['input']['x']
    elif reuse=='numeric_encoding':
        for row in changed:row['input']={key:float(value) for key,value in row['input'].items()}
    assert digest(changed)!=digest(withheld)
    another=factory.synthesize({'spec':{**spec,'id':'renamed.selection'},'training_cases':training,
                                'validation_commitment':digest(changed)})
    with pytest.raises(ValueError,match='already exposed'):
        factory.qualify({'candidate_id':another['candidate_id'],'validation_cases':changed})
    assert factory.qualify({'candidate_id':first['candidate_id'],'validation_cases':withheld})==failed


def test_sealed_body_and_fresh_independent_qualification_then_real_factory_reuse(tmp_path):
    store=ProjectStore.create(tmp_path/'synthesis');factory=SynthesisFactory(store)
    withheld=[{'mass':13,'elapsed':.21,'before':[4,-8,1],'after':[-3,7,2]},
              {'mass':.31,'elapsed':6.3,'before':[1,8,11],'after':[3,-4,2]}]
    validation=observations(withheld)
    candidate=factory.synthesize({'spec':force_spec(),'training_cases':observations(TRAINING),
                                  'validation_commitment':digest(validation)})
    assert candidate['status']=='candidate',candidate
    with pytest.raises(ValueError,match='qualification is required'):
        factory.invoke({'candidate_id':candidate['candidate_id'],'input':withheld[0]})
    body=Path(candidate['candidate_path']).read_text()
    assert 'validation_cases' not in body
    assert all(digest(row['input']) not in body for row in validation)
    qualified=factory.qualify({'candidate_id':candidate['candidate_id'],'validation_cases':validation})
    assert qualified['status']=='passed' and qualified['sealed_ns']<qualified['validated_ns']
    assert all(x['observed']['trace'] for x in qualified['checks'])
    assert qualified['factory']['provider']['state']=='SCOPED_ROUTABLE_PENDING_REUSE'
    normal=[{'mass':4.72,'elapsed':.97,'before':[1,3,-5],'after':[-2,4,7]},
            {'mass':9.2,'elapsed':1.7,'before':[7,-6,5],'after':[5,3,-1]}]
    for values in normal:
        used=factory.invoke({'candidate_id':candidate['candidate_id'],'input':values})
        assert used['output']['value']==pytest.approx(momentum_oracle(values))
        assert used['receipt']['process_exit_code']==0
        assert used['receipt']['reuse_kind']=='independent_normal_route'
    assert used['provider_state']=='QUALIFIED_NORMAL_REUSE'
    path=Path(candidate['candidate_path']);path.write_text(path.read_text()+' ')
    with pytest.raises(ValueError,match='candidate bytes changed'):
        factory.invoke({'candidate_id':candidate['candidate_id'],'input':normal[0]})


def test_hidden_answers_arbitrary_literals_and_effects_are_not_search_inputs(tmp_path):
    factory=SynthesisFactory(ProjectStore.create(tmp_path/'hidden'))
    with pytest.raises(ValueError,match='only public'):
        factory.synthesize({'spec':force_spec(),'training_cases':observations(TRAINING),
                            'validation_commitment':'0'*64,'validation_cases':[]})
    spec=force_spec();spec['grammar']['constants']=[17.314]
    with pytest.raises(ValueError,match='generic constants'):normalize_spec(spec)
    spec=force_spec();spec['effects']=['filesystem.write']
    with pytest.raises(ValueError,match='pure effects'):normalize_spec(spec)


def test_async_host_bridge_invokes_real_body_and_checks_effects_and_domain():
    import numpy as np
    def length(values):return float(np.linalg.norm(values['position']))
    registry={'vector.length':{'function':length,'identity':host_body_identity(length),
        'effects':[],'inputs':{'position':descriptor({'length':1},-100,100,vector=True,frame='world')},
        'output':descriptor({'length':1},0,200)}}
    calls=[{'operation':'vector.length','input':{'position':[3,4,12]}}]
    result=asyncio.run(execute_host_calls(calls,registry=registry))
    assert result['outputs']==[13.0] and result['receipts'][0]['completed']
    bad=copy.deepcopy(registry);bad['vector.length']['effects']=['world.write']
    with pytest.raises(ValueError,match='effects exceed'):
        asyncio.run(execute_host_calls(calls,registry=bad))
    with pytest.raises(BudgetError,match='count'):
        asyncio.run(execute_host_calls(calls*2,registry=registry,max_calls=1))
    wrong=copy.deepcopy(registry);wrong['vector.length']['output']['domain']['max']=10
    with pytest.raises(DomainError,match='output violates'):
        asyncio.run(execute_host_calls(calls,registry=wrong))
    forged=copy.deepcopy(registry);forged['vector.length']['identity']='0'*64
    with pytest.raises(ValueError,match='changed since admission'):
        asyncio.run(execute_host_calls(calls,registry=forged))


def ratio_request(offset=0):
    """A second domain uses dimensional length ratios, independently observed."""
    spec={'id':'dimensions.length_ratio','meaning':'typed_arithmetic',
          'inputs':{'current':descriptor({'length':1},.01,100),
                    'target':descriptor({'length':1},.01,100)},
          'output':{'kind':'scalar'},'grammar':{'operations':['add','sub','mul','div'],'constants':[]},
          'limits':{'max_nodes':3,'max_candidates':1000}}
    def sample(current,target):
        return {'input':{'current':current,'target':target},
                'expected':float(Decimal(str(target))/Decimal(str(current)))}
    return {'spec':spec,'training_cases':[sample(2+offset,5+offset),sample(4+offset,3+offset)],
            'validation_cases':[sample(.75+offset,8+offset),sample(17+offset,.4+offset)]}


def test_dependency_basis_is_read_only_and_tracks_actual_candidate_bytes(tmp_path):
    store=ProjectStore.create(tmp_path/'read-only-basis');factory=SynthesisFactory(store)
    missing=factory.dependency_basis('0'*32,include_qualification=True)
    assert not factory.folder.exists()
    assert all(row['sha256'] is None for row in missing['files'].values())
    request=ratio_request();made=factory.resolve_missing(request)
    assert made['status']=='qualified'
    cid=made['candidate']['candidate_id'];first=factory.dependency_basis(cid,include_qualification=True)
    assert all(row['sha256'] for row in first['files'].values())
    candidate=Path(made['candidate']['candidate_path']);candidate.write_text(candidate.read_text()+' ')
    changed=factory.dependency_basis(cid,include_qualification=True)
    assert first['files']['candidate.json']!=changed['files']['candidate.json']
    assert first['files']['seal.json']==changed['files']['seal.json']


def test_normal_service_synthesis_and_real_reuse_in_two_projects(tmp_path):
    candidate_ids=[]
    for index in range(2):
        service=StudioService(ProjectStore.create(tmp_path/('project-'+str(index))))
        try:
            request=ratio_request(index*1.3);validation=request.pop('validation_cases')
            candidate=service.call('factory.synthesize',{**request,'validation_commitment':digest(validation)})
            assert candidate['status']=='candidate'
            candidate_ids.append(candidate['candidate_id'])
            qualified=service.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],
                                                             'validation_cases':validation})
            assert qualified['status']=='passed'
            for current,target in ((3.7+index,15.2+index),(9.1+index,.37+index)):
                used=service.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],
                                    'input':{'current':current,'target':target}})
                expected=float(Decimal(str(target))/Decimal(str(current)))
                assert used['output']['value']==pytest.approx(expected)
                assert used['receipt']['process_exit_code']==0
                assert used['receipt']['reuse_kind']=='independent_normal_route'
            assert used['provider_state']=='QUALIFIED_NORMAL_REUSE'
        finally:service.manager.close()
    assert candidate_ids[0]!=candidate_ids[1]


def test_task_driver_runs_separate_synthesis_qualification_and_consumer(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'synthesis-task'))
    try:
        request=ratio_request();validation=request.pop('validation_cases')
        steps=[{'id':'body','operation':'factory.synthesize',
                'args':{**request,'validation_commitment':digest(validation)}},
               {'id':'validation','operation':'factory.synthesis_qualify','depends_on':['body'],
                'args':{'candidate_id':{'$result':'body.candidate_id'},'validation_cases':validation}},
               {'id':'use','operation':'factory.synthesis_invoke','depends_on':['validation'],
                'args':{'candidate_id':{'$result':'body.candidate_id'},'input':{'current':7.3,'target':19.7}},
                'checks':[{'path':'output.value','min':2.69863013698,'max':2.69863013699}]}]
        task=service.call('task.create',{'intent':'Synthesize a dimensional conversion and qualify before using it','steps':steps})
        done=service.call('task.run',{'task_id':task['id']})
        assert done['status']=='completed',done
        assert done['results']['use']['output']['value']==pytest.approx(float(Decimal('19.7')/Decimal('7.3')))
        assert done['results']['validation']['status']=='passed'
        assert done['results']['body']['sealed']['sealed_ns']<done['results']['validation']['validated_ns']
        resumed=service.call('task.run',{'task_id':task['id'],'resume':True})
        assert all(len(item['attempts'])==1 for item in resumed['items'].values()),resumed
        path=Path(done['results']['body']['candidate_path']);path.write_text(path.read_text()+' ')
        invalidated=service.call('task.run',{'task_id':task['id'],'resume':True})
        assert {'body','validation','use'}<=set(invalidated['invalidated_steps'])
    finally:service.manager.close()


def test_candidate_stage_alone_does_not_complete_qualified_tool_goal(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'unqualified-task'))
    try:
        request=ratio_request();validation=request.pop('validation_cases')
        task=service.call('task.create',{'intent':'Produce a qualified reusable conversion',
            'steps':[{'id':'body','operation':'factory.synthesize',
                      'args':{**request,'validation_commitment':digest(validation)}}]})
        done=service.call('task.run',{'task_id':task['id']})
        assert done['status']!='completed'
        assert done['results']['body']['qualification']=='not_run'
    finally:service.manager.close()


def test_missing_provider_is_synthesized_then_qualified_before_task_normal_use(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'automatic-synthesis'))
    try:
        request=ratio_request()
        assert service.call('capability.resolve',{'operation':request['spec']['id']})['provider'] is None
        task=service.call('task.create',{'intent':'Compute the required dimensional conversion from typed constraints',
            'steps':[{'id':'convert','operation':request['spec']['id'],'synthesis':request,
                      'args':{'current':8.3,'target':.27},
                      'checks':[{'path':'output.value','min':.03253012048,'max':.03253012049}]}]})
        done=service.call('task.run',{'task_id':task['id']})
        assert done['status']=='completed',done
        assert done['results']['convert']['output']['value']==pytest.approx(float(Decimal('.27')/Decimal('8.3')))
        assert done['results']['convert']['receipt']['process_exit_code']==0
    finally:service.manager.close()


def test_generic_conditional_is_synthesized_and_executes_only_selected_branch():
    spec={'id':'arithmetic.absolute','inputs':{'x':descriptor({},-20,20)},'output':{'kind':'scalar'},
          'grammar':{'operations':['neg','select_lt'],'constants':['zero']},
          'limits':{'max_nodes':8,'max_candidates':100000}}
    training=[{'input':{'x':x},'expected':float(Decimal(str(x)).copy_abs())} for x in (-3.2,5.1,0)]
    result=synthesize(spec,training)
    assert result['status']=='candidate',result
    assert any(i['op']=='select_lt' for i in result['ir']['instructions'])
    for x in (-17.37,8.44,.005,0):
        actual=execute_ir(result['ir'],{'x':x})
        assert actual['value']==float(Decimal(str(x)).copy_abs())
        assert actual['branches_executed']>=1 and actual['instructions_executed']<len(result['ir']['instructions'])


def test_conditional_and_async_native_host_call_share_one_checked_ir():
    spec={'id':'native.conditional_length','inputs':{'x':descriptor({},-10,10),
                'v':descriptor({},-20,20,vector=True)},'output':{'kind':'scalar'},
          'grammar':{'operations':['select_lt','norm'],'constants':['zero']},'limits':{'max_nodes':10}}
    terminal=lambda name:{'op':'input','name':name};zero={'op':'constant','name':'zero'}
    body={'op':'select_lt','args':[terminal('x'),zero,zero,{'op':'norm','args':[terminal('v')]}]}
    ir=compile_ir(body,spec)
    skipped=execute_ir(ir,{'x':-1,'v':[3,4,12]})
    assert skipped['value']==0 and skipped['host_calls_executed']==0 and not skipped['host_receipts']
    actual=asyncio.run(execute_ir_async(ir,{'x':1,'v':[3,4,12]}))
    assert actual['value']==13 and actual['host_calls_executed']==1
    assert actual['host_receipts'][0]['operation']=='vector.norm'
    assert actual['host_receipts'][0]['implementation_identity'] and actual['host_receipts'][0]['completed']
    assert actual['host_receipts'][0]['output_sha256']==digest(13.0)
    altered=copy.deepcopy(ir);call=next(i for i in altered['instructions'] if i['op']=='host_call')
    call['host_operation']='arbitrary.write';altered['program_sha256']=digest({k:v for k,v in altered.items() if k!='program_sha256'})
    with pytest.raises(ValueError,match='unadmitted native host body'):execute_ir(altered,{'x':1,'v':[3,4,12]})


def test_actual_nested_branch_and_host_call_budgets_reject_excess():
    terminal=lambda name:{'op':'input','name':name};zero={'op':'constant','name':'zero'}
    branch={'op':'select_lt','args':[terminal('x'),zero,{'op':'neg','args':[terminal('x')]},terminal('x')]}
    nested={'op':'select_lt','args':[terminal('x'),zero,branch,terminal('x')]}
    spec={'id':'arithmetic.nested','inputs':{'x':descriptor({},-10,10)},'output':{'kind':'scalar'},
          'grammar':{'operations':['select_lt','neg'],'constants':['zero']},'limits':{'max_nodes':13}}
    ir=compile_ir(nested,spec)
    for budget in ({'max_branches':1},{'max_branch_depth':1}):
        with pytest.raises(BudgetError,match='branch'):execute_ir(ir,{'x':-2},limits=budget)
    assert execute_ir(ir,{'x':2},limits={'max_branches':1,'max_branch_depth':1})['value']==2
    call={'op':'norm','args':[terminal('v')]}
    host_spec={'id':'native.twice','inputs':{'v':descriptor({},-20,20,vector=True)},'output':{'kind':'scalar'},
               'grammar':{'operations':['add','norm'],'constants':[]},'limits':{'max_nodes':5}}
    host_ir=compile_ir({'op':'add','args':[call,call]},host_spec)
    with pytest.raises(BudgetError,match='host-call fuel'):
        execute_ir(host_ir,{'v':[3,4,12]},limits={'max_host_calls':1})
    assert execute_ir(host_ir,{'v':[3,4,12]})['value']==26


def test_synthesized_branch_native_body_sealed_then_heldout_and_normal_subprocess(tmp_path):
    spec={'id':'measurement.bounded_length','inputs':{
              'reading':descriptor({'length':1},-30,30,vector=True,frame='world'),
              'ceiling':descriptor({'length':1},.01,60)},
          'output':{'kind':'scalar','dimensions':{'length':1}},
          'grammar':{'operations':['norm','select_lt'],'constants':[]},
          'limits':{'max_nodes':7,'max_candidates':150000,'max_seconds':30}}
    def sample(vector,ceiling):
        squared=sum(Decimal(str(value))*Decimal(str(value)) for value in vector)
        length=squared.sqrt()
        return {'input':{'reading':vector,'ceiling':ceiling},'expected':float(min(length,Decimal(str(ceiling))))}
    training=[sample([3,4,0],7),sample([2,3,6],4),sample([0,0,0],1)]
    withheld=[sample([2.3,-7.1,4.9],20),sample([-14.7,1.8,-5.2],2.7),sample([.001,.002,.003],.01)]
    service=StudioService(ProjectStore.create(tmp_path/'native-conditional'))
    try:
        candidate=service.call('factory.synthesize',{'spec':spec,'training_cases':training,'validation_commitment':digest(withheld)})
        assert candidate['status']=='candidate',candidate
        assert candidate['statistics']['native_host_training_calls']>0
        ops={i['op'] for i in candidate['ir']['instructions']}
        assert {'select_lt','host_call'}<=ops
        qualified=service.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':withheld})
        assert qualified['status']=='passed'
        for case in (sample([5,0,12],15),sample([4.1,-5.7,9.3],3.7)):
            actual=service.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],'input':case['input']})
            assert actual['output']['value']==pytest.approx(case['expected'])
            assert actual['output']['branches_executed'] and actual['output']['host_receipts']
            assert actual['receipt']['process_exit_code']==0 and actual['receipt']['reuse_kind']=='independent_normal_route'
        assert actual['provider_state']=='QUALIFIED_NORMAL_REUSE'
    finally:service.manager.close()

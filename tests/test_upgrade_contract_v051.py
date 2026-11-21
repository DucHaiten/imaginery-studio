"""Scope preservation and adversarial evidence tests, not product qualification.

The only generated asset is the three-vertex OBJ from the loop test adapter.
Its receipts prove this accounting layer consumes actual loop output correctly.
"""
from copy import deepcopy
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import shutil

import pytest

from imaginery.upgrade_contract import (
    UpgradeContractError, _digest, assess_coverage, load_upgrade_contract,
    validate_plan_coverage,
)


@pytest.fixture(scope='module')
def full_contract():
    return load_upgrade_contract()


def miniature(*, two=False, domains=(), external=False):
    ids = ['R_MESH', 'R_DEPENDENT'] if two else ['R_MESH']
    requirements = []
    for index, rid in enumerate(ids):
        definition = {'id': rid, 'kind': 'test-fixture', 'title': 'Read the actual triangular OBJ: ' + rid,
                      'source': {'path': 'fixture://triangle', 'pointer': '/' + rid},
                      'observable_acceptance': 'Three vertices and one face are readable from the authored OBJ.'}
        dependencies = ['R_MESH'] if index else []
        units = [{'key': rid + '/kernels/0', 'source_id': 'UNRESOLVED-UNIT',
                  'relation': 'conditional_kernel_candidate', 'conditional_rules': ['Applicable only to this fixture'],
                  'source': definition['source']}] if external else []
        requirements.append({'id': rid, 'text': definition['title'],
                             'source_ref': 'fixture://triangle#/' + rid,
                             'definition': definition, 'definition_sha256': _digest(definition), 'required': True,
                             'logical_dependencies': dependencies, 'execution_dependencies': dependencies,
                             'external_prerequisites': units,
                             'assertions': [{'id': 'A-' + rid, 'statement': definition['observable_acceptance'],
                                             'required_domains': list(domains), 'source_pointer': '/observable_acceptance'}]})
    contract = {'schema': 'imaginery.upgrade-contract.v051', 'id': 'TEST-FIXTURE-ONLY',
                'requirements': requirements, 'dependency_order': ids, 'original_requirement_ids': ids}
    contract['contract_sha256'] = _digest(contract)
    return contract


def inventory_plan(contract, *, state='open'):
    """No invented operations are needed to represent outstanding obligations."""
    plan = {'intent': 'Account for every retained obligation', 'contract_sha256': contract['contract_sha256'],
            'requirements': [{key: r[key] for key in ('id','text','source_ref')} for r in contract['requirements']],
            'gates': [], 'final_checks': [], 'requirement_bindings': [], 'external_prerequisites': []}
    by_id = {r['id']:r for r in contract['requirements']}
    for rid in contract['dependency_order']:
        req = by_id[rid]
        gate = {'id': 'G-' + rid, 'requirement_ids': [rid],
                'depends_on': ['G-' + d for d in req['execution_dependencies']], 'work': [], 'checks': []}
        final = {'id': 'F-' + rid, 'requirement_ids': [rid]}
        binding = {'id':rid, 'definition_sha256':req['definition_sha256'], 'gate_id':gate['id'], 'state':state}
        if state != 'open':
            gate['work'] = [{'operation':'fixture.make','args':{}}]
            gate['checks'] = [{'id':'C-' + rid,'operation':'fixture.inspect','args':{},
                               'assertions':[{'path':'vertices','equals':3}]}]
            final.update(operation='fixture.consume',args={},assertions=[{'path':'vertices','equals':3}])
            binding.update(producer='fixture.make', check_ids=['C-' + rid], final_check_ids=[final['id']],
                           assertion_checks=[{'assertion_id':a['id'],'check_id':'C-' + rid,
                                              'domain':domain,'observation_paths':['vertices']}
                                             for a in req['assertions'] for domain in (a['required_domains'] or ['actual'])])
        plan['gates'].append(gate)
        plan['final_checks'].append(final)
        plan['requirement_bindings'].append(binding)
        for unit in req['external_prerequisites']:
            plan['external_prerequisites'].append({'id':unit['key'],'source_id':unit['source_id'],
                                                  'definition_sha256':_digest(unit),'state':'open'})
    return plan


def error_codes(plan, contract):
    return {e['code'] for e in validate_plan_coverage(plan, contract)['errors']}


def test_import_retains_every_original_record_and_explicit_external_units(full_contract):
    source_path = Path(__file__).parents[1] / 'app/imaginery/specs/upgrade_scope_v050.json.gz'
    source = json.loads(gzip.decompress(source_path.read_bytes()))
    original = {r['id']:r for r in source['requirements']}
    normalized = {r['id']:r for r in full_contract['requirements']}
    assert set(original) == set(full_contract['original_requirement_ids'])
    assert len(original) == 1269
    for rid, row in original.items():
        assert normalized[rid]['definition'] == row
        assert normalized[rid]['definition_sha256'] == _digest(row)
    units = [u for r in normalized.values() for u in r['external_prerequisites']]
    assert len([u for u in units if u['relation']=='conditional_kernel_candidate']) == 86
    assert len(units) == 217
    assert all(u['source_id'] and 'conditional_rules' in u and u['source'] for u in units)
    assert all(r['required'] is True for r in normalized.values())


def test_r19_and_reuse_migration_preserve_exact_source_records(full_contract):
    rows = full_contract['requirements']
    kinds = full_contract['counts']['by_kind']
    assert full_contract['counts']['added_requirements'] == 85
    r19 = full_contract['sources']['r19']['original']
    assert len(r19['required_parts']) == 14 and len(r19['required_native_views']) == 7
    assert 'opposite_profile' in r19['required_native_views']
    assert len([r for r in rows if r['id'].startswith('R19-')]) == 48
    reusable = [r for r in rows if r['id'].startswith('REUSE-')]
    assert len(reusable) == 25
    assert all(r['definition']['original']['sha256'] for r in reusable)
    reviewer = next(r for r in reusable if 'record_r19_visual_acceptance' in r['id'])
    assert 'review' in json.dumps(reviewer['definition'], ensure_ascii=False).lower()
    assert sum(kinds.values()) == len(rows)


def test_null_index_summary_does_not_drop_original_ncl_route_requirements(full_contract):
    rows = {r['id']:r for r in full_contract['requirements']}
    create = rows['CASE-C13-CREATE']
    assert create['definition']['title'] is None
    assert create['text'] == create['definition']['original']['exactRoute']['positive']
    clauses = {a['source_pointer']:a for a in create['assertions']}
    assert clauses['/original/exactRoute/positive']['statement'].startswith('Absent typed operator')
    assert '/original/exactRoute/negative' in clauses
    assert '/original/exactRoute/normalConsumer' in clauses
    assert 'KC13-SYNTH' in {u['source_id'] for u in create['external_prerequisites']}
    assert 'N-CO-KC13-SYNTH-Q' in create['logical_dependencies']
    physics = rows['K05-C06-01']
    assert 'RT14-PHYS-STEP' in {u['source_id'] for u in physics['external_prerequisites']}


def test_source_byte_pin_and_independent_index_reject_tampering(tmp_path):
    path = tmp_path/'scope.json.gz'
    path.write_bytes(b'changed original scope')
    with pytest.raises(UpgradeContractError, match='bytes changed'):
        load_upgrade_contract(source_index_path=path)
    independent = tmp_path/'index.json'
    independent.write_text('{"requirements":[]}')
    with pytest.raises(UpgradeContractError, match='Independent original'):
        load_upgrade_contract(independent_index_path=independent)


def test_contract_hash_does_not_depend_on_python_hash_seed():
    values = []
    for seed in ('1', '29'):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        result = subprocess.run([sys.executable, '-c',
                                 'from imaginery.upgrade_contract import load_upgrade_contract; '
                                 'print(load_upgrade_contract()["contract_sha256"])'],
                                check=True, capture_output=True, text=True, env=env, timeout=30)
        values.append(result.stdout.strip())
    assert values[0] == values[1]


def test_full_open_inventory_is_complete_accounting_without_false_execution(full_contract):
    plan = inventory_plan(full_contract)
    validation = validate_plan_coverage(plan, full_contract)
    assert validation['valid'] and validation['coverage_complete'], validation['errors']
    assert not validation['ready']
    assert len(validation['open_ids']) == len(full_contract['requirements'])
    assessed = assess_coverage(plan, {}, full_contract)
    assert assessed['counts'] == {'open':1354, 'implemented':0, 'verified':0}
    assert not assessed['complete']
    assert all(r['status']=='open' for r in assessed['external_prerequisites'].values())


@pytest.mark.parametrize('mutation,code', [
    ('omit', 'OMITTED_SOURCE_IDS'), ('duplicate','DUPLICATE_REQUIREMENT'),
    ('undefined','UNDEFINED_SOURCE_IDS'), ('text','WEAKENED_REQUIREMENT'),
    ('optional','WEAKENED_REQUIREMENT'), ('hash','SOURCE_DEFINITION_CHANGED'),
    ('dependencies','WEAKENED_REQUIREMENT'), ('mapping','DUPLICATE_REQUIREMENT_MAPPING'),
])
def test_source_identity_and_coverage_cannot_be_weakened(mutation, code):
    contract = miniature(two=True)
    plan = inventory_plan(contract)
    if mutation == 'omit': plan['requirements'].pop()
    if mutation == 'duplicate': plan['requirements'].append(deepcopy(plan['requirements'][0]))
    if mutation == 'undefined': plan['requirements'].append({'id':'UNDECLARED','text':'x','source_ref':'x'})
    if mutation == 'text': plan['requirements'][0]['text'] = 'Only check a subset'
    if mutation == 'optional': plan['requirements'][0]['required'] = False
    if mutation == 'hash': plan['requirement_bindings'][0]['definition_sha256'] = '0'*64
    if mutation == 'dependencies': plan['requirements'][1]['execution_dependencies'] = []
    if mutation == 'mapping': plan['gates'][1]['requirement_ids'].append('R_MESH')
    assert code in error_codes(plan, contract)


def test_loaded_contract_mutation_and_gate_cycles_are_rejected():
    contract = miniature(two=True)
    plan = inventory_plan(contract)
    contract['requirements'][0]['text'] = 'mutated import'
    assert 'CONTRACT_INTEGRITY' in error_codes(plan, contract)
    contract = miniature(two=True)
    plan = inventory_plan(contract)
    plan['gates'][1]['depends_on'] = []
    assert 'UNCLOSED_EXECUTION_PREREQUISITE' in error_codes(plan, contract)
    plan['gates'][0]['depends_on'] = ['G-R_DEPENDENT']
    plan['gates'][1]['depends_on'] = ['G-R_MESH']
    assert 'CIRCULAR_GATE_DEPENDENCIES' in error_codes(plan, contract)


def test_domain_and_predicate_bindings_are_required_for_each_source_assertion():
    contract = miniature(domains=['actualCPU','gpu','human'])
    plan = inventory_plan(contract,state='ready')
    assert validate_plan_coverage(plan,contract)['ready']
    plan['requirement_bindings'][0]['assertion_checks'].pop()
    assert 'WEAKENED_PROOF_DOMAIN' in error_codes(plan,contract)
    plan = inventory_plan(contract,state='ready')
    plan['requirement_bindings'][0]['assertion_checks'][0]['observation_paths'] = ['unobserved_result']
    assert 'UNBOUND_ASSERTION_PREDICATE' in error_codes(plan,contract)
    plan['requirement_bindings'][0]['assertion_checks'] = []
    assert 'SOURCE_ASSERTION_COVERAGE' in error_codes(plan,contract)


@pytest.fixture
def actual_loop(tmp_path):
    from imaginery.store import ProjectStore
    from imaginery.verification_loop import VerificationLoop
    from test_verification_loop_v051 import FileService, MAKER, READER, make_plan
    store = ProjectStore.create(tmp_path/'project')
    maker, reader, source = tmp_path/'make.py', tmp_path/'read.py', tmp_path/'input.json'
    maker.write_text(MAKER)
    reader.write_text(READER)
    source.write_text('{"winding":"ccw"}')
    service = FileService(store,maker,reader)
    controller = VerificationLoop(service)
    contract = miniature()
    plan = make_plan(service,source)
    req = contract['requirements'][0]
    plan['requirements'] = [{k:req[k] for k in ('id','text','source_ref')}]
    plan['contract_sha256'] = contract['contract_sha256']
    plan['external_prerequisites'] = []
    plan['requirement_bindings'] = [{'id':req['id'],'definition_sha256':req['definition_sha256'],
                                    'gate_id':'source','state':'ready','producer':'artifact.make',
                                    'check_ids':['local.source'],'final_check_ids':['consumer.mesh'],
                                    'assertion_checks':[{'assertion_id':'A-R_MESH','check_id':'local.source',
                                                         'domain':'actual','observation_paths':['vertices','faces','path']}]}]
    assert validate_plan_coverage(plan,contract)['ready']
    created = controller.create(plan)
    done = controller.run({'loop_id':created['loop_id'],'max_steps':30})
    assert done['status'] == 'completed', done.get('current_blockers')
    yield contract, done['contract'], done, controller


def test_actual_loop_receipts_close_only_the_measured_fixture_contract(actual_loop):
    contract, plan, evidence, controller = actual_loop
    result = assess_coverage(plan,evidence,contract,basis_validator=controller.is_basis_current)
    assert result['complete'], json.dumps({k:result[k] for k in ('requirements','invalid_receipts','invalid_acceptances')},indent=2)
    assert result['counts'] == {'open':0,'implemented':0,'verified':1}
    assert result['requirements'][0]['producer_receipt_ids']
    assert not result['invalid_receipts'] and not result['invalid_acceptances']


def test_no_current_basis_and_changed_consumed_bytes_cannot_close(actual_loop):
    contract, plan, evidence, controller = actual_loop
    unbound = assess_coverage(plan,evidence,contract)
    assert not unbound['complete'] and unbound['invalid_receipts']
    producer = evidence['gates']['source']['accepted']
    artifact = Path(producer['artifacts'][0]['path'])
    artifact.write_text('changed bytes after acceptance')
    stale = assess_coverage(plan,evidence,contract,basis_validator=controller.is_basis_current)
    assert not stale['complete'] and stale['invalid_receipts']


def test_missing_final_current_witness_leaves_implemented_state(actual_loop):
    contract,plan,evidence,controller = actual_loop
    evidence = deepcopy(evidence)
    evidence['final']['status'] = 'needs_repair'
    result = assess_coverage(plan,evidence,contract,basis_validator=controller.is_basis_current)
    assert result['counts'] == {'open':0,'implemented':1,'verified':0}
    assert 'missing_current_final_consumer' in result['requirements'][0]['reasons']


def test_same_invocation_cannot_supply_both_rounds(actual_loop):
    contract,plan,evidence,controller = actual_loop
    evidence = deepcopy(evidence)
    accepted = evidence['gates']['source']['accepted']
    accepted['round_receipt_ids']['2'] = accepted['round_receipt_ids']['1']
    accepted['proof_hash'] = _digest({k:v for k,v in accepted.items() if k!='proof_hash'})
    result = assess_coverage(plan,evidence,contract,basis_validator=controller.is_basis_current)
    assert not result['complete']
    assert 'reused' in result['invalid_acceptances']['source']


@pytest.mark.parametrize('change',['operation','predicate','seal'])
def test_receipt_cannot_substitute_a_weaker_checker(actual_loop, change):
    contract,plan,evidence,controller = actual_loop
    evidence = deepcopy(evidence)
    receipt_id = evidence['gates']['source']['accepted']['round_receipt_ids']['1'][0]
    entry = evidence['receipt_index'][receipt_id]
    path = Path(entry['path'])
    row = json.loads(path.read_text())
    if change=='operation': row['operation'] = 'unrelated.operation'
    if change=='predicate': row['assertions'][0]['expected'] = 0
    if change=='seal': row['result']['vertices'] = 0
    if change!='seal':
        row['receipt_hash'] = _digest({k:v for k,v in row.items() if k!='receipt_hash'})
        entry['receipt_hash'] = row['receipt_hash']
    path.write_text(json.dumps(row))
    result = assess_coverage(plan,evidence,contract,basis_validator=lambda basis:True)
    assert not result['complete'] and receipt_id in result['invalid_receipts']


def test_cpu_result_does_not_satisfy_gpu_domain_by_mapping_alone(actual_loop):
    contract,plan,evidence,controller = actual_loop
    contract,plan,evidence = deepcopy((contract,plan,evidence))
    contract['requirements'][0]['assertions'][0]['required_domains'] = ['gpu']
    contract['contract_sha256'] = _digest({k:v for k,v in contract.items() if k!='contract_sha256'})
    plan['contract_sha256'] = contract['contract_sha256']
    plan['requirement_bindings'][0]['assertion_checks'][0]['domain'] = 'gpu'
    # Rebind the fixture and add an unchecked domain label. A result metadata
    # string cannot replace an actual named domain measurement and assertion.
    evidence['contract'] = deepcopy(plan)
    evidence['contract_hash'] = _digest(plan)
    for entry in evidence['receipt_index'].values():
        path = Path(entry['path']); row = json.loads(path.read_text())
        row['contract_hash'] = evidence['contract_hash']
        row['result']['proof_domains'] = ['gpu']
        row['receipt_hash'] = _digest({k:v for k,v in row.items() if k!='receipt_hash'})
        entry['receipt_hash'] = row['receipt_hash']; path.write_text(json.dumps(row))
    result = assess_coverage(plan,evidence,contract,basis_validator=lambda basis:True)
    assert not result['complete']
    assert any('unverified_source_assertion:A-R_MESH:gpu' == reason for reason in result['requirements'][0]['reasons'])


def test_external_prerequisites_cannot_be_ignored_or_marked_verified():
    contract = miniature(external=True)
    plan = inventory_plan(contract,state='ready')
    checked = validate_plan_coverage(plan,contract)
    assert checked['valid'] and not checked['ready']
    assert checked['open_external_prerequisites'] == ['R_MESH/kernels/0']
    plan['external_prerequisites'] = []
    assert 'EXTERNAL_PREREQUISITE_COVERAGE' in error_codes(plan,contract)
    plan = inventory_plan(contract,state='ready')
    plan['external_prerequisites'][0].update(state='verified',check_ids=['C-R_MESH'])
    assert 'INVALID_EXTERNAL_STATE' in error_codes(plan,contract)


def test_core_refuses_unimplemented_full_inventory_without_reducing_it(full_contract):
    from imaginery.verification_loop import validate_contract
    plan = inventory_plan(full_contract)
    plan['upgrade_contract_ref'] = full_contract['id']
    with pytest.raises(ValueError,match='actual work'):
        validate_contract(plan)


@pytest.fixture
def packaging(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]/'tools'))
    import package_v051
    return package_v051


def test_actual_scope_capsule_survives_relocation_and_rejects_changed_objects(actual_loop,packaging,tmp_path):
    contract,plan,evidence,controller = actual_loop
    source = {'source_commit':'1'*40,'source_sha256':'fixture-only'}
    capsule = tmp_path/'capsule'
    measured = packaging.capture_scope(controller,evidence['loop_id'],capsule,contract,source=source)
    assert measured['complete']
    relocated = tmp_path/'relocated-capsule'; shutil.copytree(capsule,relocated)
    artifact = Path(evidence['gates']['source']['accepted']['artifacts'][0]['path'])
    artifact.unlink()
    assert packaging.verify_scope_capsule(relocated,contract,expected_source=source)['complete']
    changed_criteria=tmp_path/'changed-criteria';shutil.copytree(relocated,changed_criteria)
    scene_path=changed_criteria/'source.json';scene=json.loads(scene_path.read_text())
    scene.setdefault('workflow',{}).setdefault('criteria',[]).append({'id':'changed-condition','description':'A different original acceptance condition'})
    scene_path.write_text(json.dumps(scene))
    criteria_result=packaging.verify_scope_capsule(changed_criteria,contract,expected_source=source)
    assert not criteria_result['complete'] and criteria_result['invalid_receipts']
    with pytest.raises(ValueError,match='different committed'):
        packaging.verify_scope_capsule(relocated,contract,expected_source={'source_commit':'2'*40})
    index = json.loads((relocated/'capsule.json').read_text())['path_index']
    (relocated/index[str(artifact)]).write_bytes(b'corrupted retained output')
    changed = packaging.verify_scope_capsule(relocated,contract,expected_source=source)
    assert not changed['complete'] and changed['invalid_receipts']


def test_capsule_retains_large_argument_refs_and_exact_large_result_receipts(actual_loop,packaging,tmp_path):
    contract,plan,_,controller=actual_loop
    plan=deepcopy(plan)
    plan['gates'][0]['work'][0]['args']['retained_input']='x'*70000
    def large_result(operation,result):
        if operation=='artifact.make':result['retained_result']='y'*80000
    controller.service.after_call=large_result
    state=controller.create(plan)
    done=controller.run({'loop_id':state['loop_id'],'max_steps':30})
    assert done['status']=='completed'
    attempt=done['gates']['source']['attempts'][-1]
    assert attempt['result_ref']['total_bytes']>64000 and 'result' not in attempt
    receipt=controller._receipt(done,attempt['result_ref']['receipt_id'])
    assert receipt['args']['retained_input']=='x'*70000 and receipt['result']['retained_result']=='y'*80000
    reference=receipt['arguments_ref']; original=Path(reference['path'])
    capsule=tmp_path/'large-capsule';source={'source_commit':'2'*40,'source_sha256':'large-fixture-only'}
    assert packaging.capture_scope(controller,done['loop_id'],capsule,contract,source=source)['complete']
    moved=tmp_path/'moved-large-capsule';shutil.copytree(capsule,moved);original.unlink()
    assert packaging.verify_scope_capsule(moved,contract,expected_source=source)['complete']
    index=json.loads((moved/'capsule.json').read_text())['path_index']
    (moved/index[reference['path']]).write_bytes(b'changed large arguments')
    result=assess_coverage(done['contract'],done,contract,basis_validator=controller.is_basis_current,
                           path_resolver=lambda path:moved/index[str(path)])
    assert not result['complete'] and receipt['id'] in result['invalid_receipts']
    with pytest.raises(ValueError,match='Retained scope object hash changed'):
        packaging.verify_scope_capsule(moved,contract,expected_source=source)


def test_capsule_retains_interrupted_invocation_arguments_without_a_receipt(actual_loop,packaging,tmp_path):
    contract,plan,_,controller=actual_loop
    plan=deepcopy(plan)
    plan['gates'][0]['work'][0]['args']['retained_input']='x'*70000
    created=controller.create(plan)
    controller.service.crash_after_make=True
    with pytest.raises(KeyboardInterrupt):
        controller.run({'loop_id':created['loop_id'],'max_steps':30})
    controller.service.crash_after_make=False
    raw,_=controller._load(created['loop_id'])
    interrupted=raw['inflight']['args_ref']
    assert not raw['receipt_index']
    failed=controller.status({'loop_id':created['loop_id']})
    replacement=tmp_path/'replacement-input.json';replacement.write_text('{"winding":"ccw"}')
    work=deepcopy(plan['gates'][0]['work'])
    work[0]['args']['source_path']=str(replacement)
    work[0]['dependencies'].append(str(replacement))
    repaired=controller.repair({'loop_id':created['loop_id'],'failure_ids':failed['current_blockers'],
                                'cause_gate_ids':['source'],'work_updates':{'source':work},
                                'rationale':'Rebuild the interrupted fixture from the newly bound explicit input.'})
    done=controller.run({'loop_id':repaired['loop_id'],'max_steps':30})
    assert done['status']=='completed'
    assert all(controller._receipt(done,key).get('arguments_ref',{}).get('path')!=interrupted['path']
               for key in done['receipt_index'])
    capsule=tmp_path/'interrupted-capsule';source={'source_commit':'3'*40,'source_sha256':'interrupted-fixture-only'}
    assert packaging.capture_scope(controller,done['loop_id'],capsule,contract,source=source)['complete']
    moved=tmp_path/'moved-interrupted-capsule';shutil.copytree(capsule,moved);Path(interrupted['path']).unlink()
    assert packaging.verify_scope_capsule(moved,contract,expected_source=source)['complete']
    index=json.loads((moved/'capsule.json').read_text())['path_index']
    (moved/index[interrupted['path']]).write_bytes(b'changed interrupted arguments')
    with pytest.raises(ValueError,match='Retained scope object hash changed'):
        packaging.verify_scope_capsule(moved,contract,expected_source=source)


@pytest.fixture
def staged_fixture(packaging,tmp_path):
    """A tiny byte fixture for admission tests, never a native qualification."""
    source,base,stage = tmp_path/'source',tmp_path/'base',tmp_path/'stage'
    source.mkdir(); (base/'runtime').mkdir(parents=True)
    repository = Path(__file__).parents[1]
    for name in ('app/imaginery/upgrade_contract.py','app/imaginery/specs/upgrade_scope_v050.json.gz',
                 'app/imaginery/specs/upgrade_v051_contract.json','tools/package_v051.py',
                 'tools/run_v051_checks.py','tools/Restore-Linux.sh'):
        target = source/name; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(repository/name,target)
    (source/'app/imaginery/__init__.py').write_text("__version__ = '0.5.1'\n")
    (source/'launch.py').write_text('print("admission fixture only")\n')
    for name in ('vendor','assets','tests'): (source/name).mkdir()
    (source/'tests/fixture.txt').write_text('No runtime tests have run for this fixture.\n')
    (base/'runtime/fixture.bin').write_bytes(b'unchanged runtime fixture bytes')
    from package_v050 import runtime_manifest
    runtime_manifest(base)
    subprocess.run(['git','init','-q',str(source)],check=True)
    subprocess.run(['git','-C',str(source),'add','.'],check=True)
    subprocess.run(['git','-C',str(source),'-c','user.name=Validator Fixture','-c','user.email=fixture@invalid',
                    'commit','-qm','Temporary source-admission fixture'],check=True)
    commit = subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    packaging.stage(source,stage,base,commit)
    return source,base,stage,commit


def test_staging_keeps_original_runtime_bytes_and_missing_evidence_blocks_archives(packaging,staged_fixture,tmp_path):
    source,base,stage,commit = staged_fixture
    assert (base/'runtime/PACKAGE_MANIFEST_v050.json').read_bytes()==(stage/'runtime/PACKAGE_MANIFEST_v050.json').read_bytes()
    assert packaging.verify_runtime(base)==packaging.verify_runtime(stage)
    assert packaging.app_version(stage)=='0.5.1'
    result = packaging.package(stage,tmp_path/'distribution',commit,[],None)
    assert result['status']=='blocked'
    assert {'platform','physical_gpu','full_scope'} <= {b['gate'] for b in result['blockers']}
    assert result['scope']['counts']['verified']==0
    assert not list((tmp_path/'distribution').glob('*.zip*'))
    assert (tmp_path/'distribution/QUALIFICATION_v051.json').is_file()


def test_stage_and_qualification_reject_changed_source_and_runtime(packaging,staged_fixture,tmp_path):
    source,base,stage,commit = staged_fixture
    (stage/'app/imaginery/upgrade_contract.py').write_text('changed after staging')
    with pytest.raises(ValueError,match='bytes changed'):
        packaging.source_identity(stage)
    (base/'runtime/fixture.bin').write_bytes(b'changed runtime')
    with pytest.raises(RuntimeError,match='changed after its manifest'):
        packaging.stage(source,tmp_path/'other-stage',base,commit)


def test_module_test_count_cannot_substitute_for_packaged_platform_evidence(packaging,tmp_path,full_contract):
    source = {'source_commit':'1'*40,'source_sha256':'synthetic-rejection-fixture'}
    report = {'schema':'imaginery.platform-qualification.v051','version':'0.5.1','platform':'Linux_x86_64',
              'tests_status':'passed','source':source,'contract_sha256':full_contract['contract_sha256'],
              'identity_before':{'fixture':True},'identity_after':{'fixture':True},
              'checks':[{'name':'contract-module-tests','status':'passed','exit_code':0,'passed':26}]}
    for key in ('runtime_before','runtime_after','owned_native_before','owned_native_after'):report[key]={'status':'verified'}
    report['receipt_sha256']=_digest(report)
    path=tmp_path/'VALIDATION.json';path.write_text(json.dumps(report))
    with pytest.raises(ValueError,match='Complete native/model/media'):
        packaging.validate_platform_receipt(path,source,full_contract)


def test_software_adapter_or_skipped_positive_cannot_qualify_physical_gpu(packaging,tmp_path):
    target=tmp_path/'gpu';target.mkdir()
    (target/'input.bin').write_bytes(b'input');(target/'output.bin').write_bytes(b'output')
    result={'status':'completed','receipt':{'native':{'hardware_gpu':True,'readback_after_fence':True,
                                                     'adapter':{'software_flag':True,'vendor_id':0x1414,'device_id':0x8c}},
                                            'proof_domains':['gpu'],'input_sha256':packaging.sha(target/'input.bin'),
                                            'output_sha256':packaging.sha(target/'output.bin')}}
    (target/'result.json').write_text(json.dumps(result))
    record={'result_path':'gpu/result.json','files':[packaging.file_record(p,tmp_path) for p in target.iterdir()]}
    with pytest.raises(ValueError,match='physical GPU readback'):
        packaging.verify_gpu_profile(tmp_path,record)
    (tmp_path/'all-tests.xml').write_text('<testsuite><testcase classname="test_gpu_deform_v050" name="test_actual_hardware_gpu_positive_is_required_separately"><skipped/></testcase></testsuite>')
    assert packaging.collect_physical_gpu(tmp_path)['status']=='blocked'


def test_assessment_only_runs_no_platform_work_and_retains_full_open_inventory(tmp_path):
    repository=Path(__file__).parents[1]
    output=tmp_path/'assessment'
    command=[sys.executable,str(repository/'tools/run_v051_checks.py'),'--root',str(repository),'--output',str(output),
             '--source-commit','1'*40,'--assess-only']
    run=subprocess.run(command,capture_output=True,text=True,timeout=30)
    assert run.returncode==2,run.stderr
    report=json.loads((output/'VALIDATION.json').read_text())
    assert report['status']=='blocked' and report['tests_status']=='not_run' and report['checks']==[]
    assert report['scope']['counts']=={'open':1354,'implemented':0,'verified':0}
    assert report['receipt_sha256']==_digest({k:v for k,v in report.items() if k!='receipt_sha256'})

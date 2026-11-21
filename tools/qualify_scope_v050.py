#!/usr/bin/env python3
"""Preserve every original criterion and attach narrowly scoped actual witnesses.

This does not turn module names, test names or historical statuses into passes.
The output keeps the full acceptance text and all unproved domains. Optional
normal-service probes produce new input/output artifacts before they are linked.
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import random
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


def normal_witnesses(folder):
    sys.path[:0]=[str(ROOT/'app'),str(ROOT/'runtime/python')]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(ROOT)
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore,digest
    modules=sorted(str(path.relative_to(ROOT/'app'/'imaginery')) for path in (ROOT/'app'/'imaginery').rglob('*.py'))
    before={name:sha(ROOT/'app'/'imaginery'/name) for name in modules}
    rng=random.SystemRandom();projects=[]
    velocity={'kind':'vector','size':3,'dimensions':{'length':1,'time':-1},
              'frame':'world_inertial','clock':'seconds','domain':{'min':-40,'max':40}}
    spec={'id':'scope.average_force','meaning':'constant_mass_average_force',
          'inputs':{'mass':{'kind':'scalar','dimensions':{'mass':1},'domain':{'min':.1,'max':100}},
                    'duration':{'kind':'scalar','dimensions':{'time':1},'clock':'seconds','domain':{'min':.01,'max':100}},
                    'start_velocity':velocity,'end_velocity':velocity},
          'output':{'kind':'vector','size':3,'dimensions':{'mass':1,'length':1,'time':-2},'frame':'world_inertial','clock':'seconds'},
          'assumptions':{'constant_mass':True,'inertial_frame':True,'velocity_measure':'center_of_mass',
                         'time_measure':'positive_interval','output_time_kind':'average'},
          'grammar':{'operations':['add','sub','mul','div'],'constants':[]},
          'limits':{'max_nodes':7,'max_candidates':500000,'max_seconds':30}}
    def values(zero=False):
        result={'mass':round(rng.uniform(.2,30),5),'duration':round(rng.uniform(.05,12),5),
                'start_velocity':[round(rng.uniform(-20,20),5) for _ in range(3)],
                'end_velocity':[round(rng.uniform(-20,20),5) for _ in range(3)]}
        if zero:result['end_velocity']=list(result['start_velocity'])
        return result
    def oracle(row):
        m=Decimal(str(row['mass']));dt=Decimal(str(row['duration']))
        return [float((m*Decimal(str(b))-m*Decimal(str(a)))/dt) for a,b in zip(row['start_velocity'],row['end_velocity'])]
    def cases(rows):return [{'input':row,'expected':oracle(row)} for row in rows]
    for number in range(2):
        project=folder/('project-'+str(number+1));service=StudioService(ProjectStore.create(project))
        try:
            training=cases([values(),values(),values(True)]);withheld=cases([values(),values(True),values()])
            candidate=service.call('factory.synthesize',{'spec':spec,'training_cases':training,
                                                        'validation_commitment':digest(withheld)})
            if candidate['status']!='candidate':raise RuntimeError('Finite synthesis did not produce a candidate: '+str(candidate))
            qualification=service.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':withheld})
            if qualification['status']!='passed':raise RuntimeError('Independent validation failed')
            uses=[]
            for row in [values(),values()]:
                actual=service.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],'input':row})
                expected=oracle(row)
                if any(abs(a-b)>max(.000000001,abs(b)*.000000001) for a,b in zip(actual['output']['value'],expected)):
                    raise RuntimeError('Normal Factory subprocess disagrees with independent decimal momentum oracle')
                if actual['receipt']['process_exit_code']!=0 or actual['receipt']['reuse_kind']!='independent_normal_route':
                    raise RuntimeError('Normal consumer did not actually complete on fresh inputs')
                uses.append({'input':row,'expected':expected,'observed':actual})
            projects.append({'project':str(project),'public_training':training,'independent_withheld':withheld,
                             'candidate':candidate,'qualification':qualification,'normal_uses':uses})
        finally:service.manager.close()
    native_spec={'id':'scope.bounded_length','inputs':{
        'reading':{'kind':'vector','size':3,'dimensions':{'length':1},'frame':'world','domain':{'min':-30,'max':30}},
        'ceiling':{'kind':'scalar','dimensions':{'length':1},'domain':{'min':.01,'max':60}}},
        'output':{'kind':'scalar','dimensions':{'length':1}},
        'grammar':{'operations':['norm','select_lt'],'constants':[]},
        'limits':{'max_nodes':7,'max_candidates':150000,'max_seconds':30}}
    def vector():return [round(rng.uniform(-20,20),6) for _ in range(3)]
    def observed_norm(reading,ceiling):
        length=sum(Decimal(str(value))*Decimal(str(value)) for value in reading).sqrt()
        return {'input':{'reading':reading,'ceiling':ceiling},'expected':float(min(length,Decimal(str(ceiling))))}
    # Public examples cover both branches and zero. Withheld samples remain
    # separate and are never used to select or revise the candidate grammar.
    training=[observed_norm(vector(),55),observed_norm([rng.uniform(4,12) for _ in range(3)],1),observed_norm([0,0,0],.5)]
    withheld=[observed_norm(vector(),round(rng.uniform(.01,60),6)) for _ in range(5)]
    project=folder/'project-native-conditional';service=StudioService(ProjectStore.create(project))
    try:
        candidate=service.call('factory.synthesize',{'spec':native_spec,'training_cases':training,'validation_commitment':digest(withheld)})
        if candidate['status']!='candidate':raise RuntimeError('Conditional native grammar did not produce a candidate')
        qualification=service.call('factory.synthesis_qualify',{'candidate_id':candidate['candidate_id'],'validation_cases':withheld})
        if qualification['status']!='passed':raise RuntimeError('Independent conditional native validation failed')
        uses=[]
        for case in [observed_norm(vector(),50),observed_norm(vector(),.8)]:
            actual=service.call('factory.synthesis_invoke',{'candidate_id':candidate['candidate_id'],'input':case['input']})
            if abs(actual['output']['value']-case['expected'])>max(.000000001,abs(case['expected'])*.000000001):raise RuntimeError('Native conditional consumer disagrees with Decimal square-root oracle')
            if not actual['output']['host_receipts'] or not actual['output']['branches_executed'] or actual['receipt']['process_exit_code']!=0:raise RuntimeError('Actual branch/native host consumer trace is missing')
            uses.append({**case,'observed':actual})
        projects.append({'project':str(project),'oracle':'independent Decimal square-root and cap comparison',
                         'public_training':training,'independent_withheld':withheld,'candidate':candidate,
                         'qualification':qualification,'normal_uses':uses})
    finally:service.manager.close()
    after={name:sha(ROOT/'app'/'imaginery'/name) for name in modules}
    receipt={'schema':'imaginery.scope-runtime-witness/1','status':'observed','identity_before':before,
             'identity_after':after,'identity_stable':before==after,'observed_ns':time.time_ns(),
             'scope':'Finite average-force arithmetic in two independent projects, plus grammar-produced conditional/native norm in a third project; separate withheld oracles and fresh normal subprocess consumers.',
             'projects':projects,
             'does_not_qualify':['arbitrary synthesis','stateful/effectful generated calls','arbitrary native adapters','all C13 criteria','GPU','whole v0.5.0']}
    path=folder/'runtime-witness.json';write(path,receipt)
    return {'path':str(path),'sha256':sha(path),'status':receipt['status'],'identity_stable':receipt['identity_stable'],
            'scope':receipt['scope'],'actual_projects':len(projects),'actual_normal_subprocess_uses':sum(len(p['normal_uses']) for p in projects)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=ROOT/'evidence/completion_v050/scope-gap-index.json')
    parser.add_argument('--run-witnesses',action='store_true')
    args=parser.parse_args()
    source=ROOT/'app/imaginery/specs/upgrade_scope_v050.json.gz'
    scope=json.loads(gzip.decompress(source.read_bytes()));requirements=scope['requirements']
    ids=[r['id'] for r in requirements]
    if len(ids)!=1269 or len(ids)!=len(set(ids)):raise ValueError('Original requirement universe changed')
    witnesses=[]
    if args.run_witnesses:
        witnesses.append(normal_witnesses(args.out.parent/('scope-runtime-'+uuid.uuid4().hex)))
    reviews={
        'N-CO-KC13-SYNTH':('Implemented finite typed arithmetic and conditional grammar, lazy branch IR with checked branch/stack/fuel/allocation/output limits, actual pinned async native vector-norm host call, separate sealed withheld validation and actual Factory subprocess reuse.',
            'General stateful/effectful synthesis and arbitrary host/native adapters remain outside this finite pure profile; the complete broader review and parent obligations still require their own proof.'),
        'N-CO-KC13-RESOLVE':('Implemented bounded typed composition with trivalent predicates, shared facts, uniform declared cost, real provider hashes and exact positive/EMPTY query membership. Structured public need plus bounded SI contracts now compiles its own ToolSpec, invokes actual finite synthesis and separate qualification, then replans normal execution.',
            'Only admitted complete typed signatures and finite contracts. Unrestricted semantic interpretation, stateful/private need compilation and full original integration/parent closure are not individually qualified.'),
        'N-CO-KC14-DISCOVER':('Implemented structured spatial room-count discovery independent of provider availability, finite Horn joins and actual space/native access consumer.',
            'Unrestricted owner semantics, all SP/RT/ME planners and the complete source inquiry universe remain unqualified.'),
        'N-CO-KC13-PROMOTE':('Authoritative capability SQLite WAL/FULL, atomic head/version/outbox commit, actual local activation receiver, process-crash/ACK-loss reconciliation and live subprocess version leases.',
            'Whole scene-source atomicity, every native/GPU target activation and actual power-loss/storage substrate remain outside this local capability process-crash profile.'),
        'N-CO-KC13-QUALIFY':('Actual immutable numerical Factory invocation support in the same capability SQLite coordinator: canonical argument bindings sealed before dispatch, actual subsequent collected uses, exact body/input/output/admission bytes, typed prior-state links, old consumed-receipt retention and selective transitive revocation distinct from work order.',
            'Invocation-boundary dataflow is the exercised scope. Opaque internal reads and arbitrary-code purity are not inferred. Complete original query/provider/control ReviewBasis, native/GPU/model/owner domains and affected-parent semantic contribution still need their exact independent proof.'),
        'N-CO-KC14-SCHEDULE':('Actual resource FIFO protected drain, owned ready-work lineage inherited through rename/split, and real subprocess capacity10/old8/young5 witnesses with measured resident buffers.',
            'Broader target-domain native/GPU resource/effect retirement and full original task parent scope still require their exact receipts; a nonreleasing external owner remains an observed blocker.'),
        'N-CO-KC14-DIAGNOSE':('Finite uncertainty-enclosed interval minimax, actual separate native transform probe with no predictions or target values, retained old presented source, and shared-parent versus cosmetic-child repair controls.',
            'Only prebound world-point/transform intervention models are exercised. Arbitrary causal discovery, all observation modalities and complete original affected-parent proof remain open.'),
        'N-CO-KC14-RESUME':('Immutable paged task/requirement views with exact omissions and record byte handles; hashed event ordering and bounded resync; actual configured local-process continuation with ordinary TaskDriver, original budget/deadline, stale-context rejection, actual owner-stop drain and host-kill uncertain-action nonreplay.',
            'This is an owned local deterministic process transport/control profile. It does not prove unavailable model quality or autonomous remote service. Unknown non-idempotent action outcomes remain requires_reconciliation; no automatic duplicate effect is issued. TaskDriver native actions retain their own admitted timeout/cancel lifecycle.'),
        'N-RT-RT14-GPU':('GPU contract individually extracted; root is implementing and testing native D3D12 bodies.',
            'Exact actualCPU/native/gpu qualification is conjunctive. Software WARP or CPU evidence cannot establish physical GPU execution; every original kernel predicate remains required.'),
    }
    rows=[]
    for requirement in requirements:
        rid=requirement['id'];review=next((v for prefix,v in reviews.items() if rid.startswith(prefix)),None)
        if rid in {'K05-C12-02','K05-C12-03'}:
            review=('Implemented static triangle affine adaptation, numeric materials, timeline retiming and immutable two-project migration using actual synthesized ratio bodies.',
                    'Arbitrary rig/spatial/semantic migration and full original family contract remain unqualified; finite profile evidence must not close them.')
        rows.append({'id':rid,'kind':requirement['kind'],'title':requirement.get('title'),
            'source':requirement.get('source'),'original_requirement_sha256':hashlib.sha256(json.dumps(requirement,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
            'implementation_required':requirement.get('implementation_required'),
            'observable_acceptance':requirement.get('observable_acceptance'),
            'required_proof_domains':requirement.get('proof_domain'),
            'dependencies':requirement.get('dependencies'),
            'full_criterion_status':'NOT_INDIVIDUALLY_QUALIFIED',
            'observed_scope':review[0] if review else None,
            'remaining':review[1] if review else 'No exact current criterion-level producer/consumer/domain/parent witness has been attached by this audit. This is an evidence gap, not an assertion that all related code is absent.',
            'scoped_runtime_witnesses':witnesses if rid.startswith('N-CO-KC13-SYNTH') else []})
    report={'schema':'imaginery.full-scope-gap-index/1','status':'INCOMPLETE','created_ns':time.time_ns(),
        'source_scope':{'path':str(source),'sha256':sha(source)},
        'counts':{'original_requirements':len(rows),'by_kind':dict(Counter(r['kind'] for r in rows)),
                  'individually_fully_qualified':0,'not_individually_qualified':len(rows),
                  'reviewed_narrow_implementation_scopes':sum(bool(r['observed_scope']) for r in rows)},
        'count_interpretation':'These are unclosed original criterion records, not a claim that 1269 code features are missing. No package, case or baseline step is promoted by module/test presence.',
        'scope_invariants':scope.get('scope_invariants'),'actual_new_witnesses':witnesses,'requirements':rows}
    write(args.out,report)
    print(json.dumps({'path':str(args.out),'counts':report['counts'],'actual_new_witnesses':witnesses},ensure_ascii=False))


if __name__=='__main__':main()

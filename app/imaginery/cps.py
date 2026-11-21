"""CPS v1 state, provenance and write enforcement on the Studio transaction path.

Semantic records are authored by the connected host. This kernel executes the
canonical mechanical gates; a model's judgment is never promoted into a measured
fact by a boolean in its response. All records retain their original source and
role. Execution profile and isolation assurance are intentionally independent.
"""
from __future__ import annotations
import copy
import json
import re
import time
import uuid
from pathlib import Path
from .store import digest

BUNDLE = 'CPS-V1.0-LOCKED-2026-08-08'
GATE_FILE = Path(__file__).parent/'specs/CPS_GATE_SPEC_REGISTRY_V1.0.vi.json'
STATES = ['S'+str(i) for i in range(13)]
STATE_RECORDS = {
 'S0':['SourceUtteranceLog','ActivationRecord','ProfileSelectionRecord'],
 'S1':['IntentField','InterpretationDelta','DistinctiveSignalSet'],
 'S2':['ConstraintSet','ParticipationPolicy','ExplorationAxes'],
 'S3':['FamiliarityEvidenceBundle','FamiliarityMap','CapabilityManifest','BaselineQuarantinePolicy'],
 'S4':['PreVerificationSeeds','SeedBudget','DomainProvenanceRecords','ImportedDomainEvents'],
 'S5':['IdeaBranches','ProtectedHypotheses','MinimumDevelopmentContract'],
 'S6':['ConsequenceGraph','DomainProvenanceRecords','ImportedDomainEvents','FamiliarityMap'],
 'S7':['VerificationEligibility','VerificationRecord','DerivativeBranches'],
 'S8':['SynthesisCandidate','PreLockCheckpointRecord','SignalConfrontationRecord'],
 'S9':['CreativeCore','OutputContract','ContractConsistencyRecord'],
 'S10':['Artifact','ViolationSet','RetryPolicy'],
 'S11':['UserFeedback','FeedbackInterpretation'],
 'S12':['Snapshot','ArchiveRecord'],
}
GATE_RECORDS={
 'GATE-VERIFICATION-ELIGIBILITY':['VerificationEligibility','MinimumDevelopmentContract'],
 'GATE-CONTRACT-CONSISTENCY':['OutputContract','OutputFormatBudget'],
 'GATE-REPAIR-SCOPE':['RepairContract','AppliedPatch','BaseArtifact'],
 'GATE-CORE-RELEASE':['CoreChangeProposal','CreativeCore','ActorAuthority'],
 'GATE-QUARANTINE-ASSURANCE':['CapabilityManifest','ExposureChanges','ViewContract'],
 'GATE-METRIC-PROMOTION':['MetricSpec','CalibrationRecord','IndependentApproval'],
 'GATE-METRIC-HARD-USE':['MetricSpec','GateSpec'],
 'GATE-COMPLETION-DELIVERY':['CapabilityManifest','RenderGateRecord','PassTicket'],
 'GATE-G2-AUDIT-CLEAN':['AuditYieldRecord','CoverageManifest','BundleHash'],
 'GATE-G6-RELEASE-LOCK':['V0.9RCBundle','FinalAuditYieldRecord','NormativeElementRegistry','GateSpecRegistry','ExperimentDecisionRecords','MeasurementReadiness','BundleIntegrityReport','DeferredEffectRegister'],
}
ROLES = {'host','user','IntentInterpreter','ConstraintAnalyst','FamiliarityAnalyst',
         'Generator','Incubator','Verifier','CoreAuditor','Renderer','Reviewer','Kernel'}
READINESS = {'M0':0,'M1':1,'M2':2,'M3':3}
RECORD_ROLES = {'VerificationRecord':{'Verifier','host'},
                'PreVerificationSeeds':{'Generator','host'},
                'Artifact':{'Renderer','host'},'UserFeedback':{'user'},
                'CreativeCore':{'CoreAuditor','host'}}

def gates():
    return {g['gate_id']:g for g in json.loads(GATE_FILE.read_text(encoding='utf-8'))['gates']}

def evidence_basis(source,project_dir):
    from .provenance import source_basis
    scene=copy.deepcopy(source)
    for key in ('workflow','revision','selection'):scene.pop(key,None)
    return source_basis(scene,project_dir)['fingerprint']

def _items(value, key='items'):
    return value if isinstance(value,list) else value.get(key,[]) if isinstance(value,dict) else []

def _payload(session,name,default=None):
    rows=session.get('records',{}).get(name,[])
    return copy.deepcopy(rows[-1]['payload']) if rows else copy.deepcopy(default)

def _event(session, action, payload):
    previous=session['events'][-1]['hash'] if session['events'] else digest([])
    event={'id':uuid.uuid4().hex,'action':action,'payload':copy.deepcopy(payload),
           'previous':previous,'time':time.time()}
    event['hash']=digest(event);session['events'].append(event);session['version']+=1

def _record(session,name,payload,role,refs=()):
    if role not in ROLES:raise ValueError('Unrecognized CPS role')
    if name in RECORD_ROLES and role not in RECORD_ROLES[name]:
        raise PermissionError(role+' cannot author '+name)
    digest(payload)
    if name=='SourceUtteranceLog':
        previous=_payload(session,name,[])
        if not isinstance(payload,list) or payload[:len(previous)]!=previous:
            raise ValueError('Original user utterances are immutable; append corrections with new identities')
        ids=[x.get('id') for x in payload if isinstance(x,dict)]
        if len(ids)!=len(payload) or any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)) or any(not isinstance(x.get('text'),str) or not x['text'] for x in payload):
            raise ValueError('Source utterances need unique identities and actual text')
    records=session['records'].setdefault(name,[])
    record={'id':uuid.uuid4().hex,'type':name,'version':len(records)+1,
            'payload':copy.deepcopy(payload),'role':role,'basis_refs':list(refs)}
    record['hash']=digest(record);records.append(record)
    for decision in session['gates'].values():
        if name in decision.get('record_versions',{}):decision['status']='STALE'
    _event(session,'record',{'record_id':record['id'],'type':name,'hash':record['hash']})
    return record

def _source_span_check(session, spans):
    utterances=_payload(session,'SourceUtteranceLog',[])
    sources={x['id']:x['text'] for x in utterances}
    if not spans:return False
    for span in spans:
        text=sources.get(span.get('utterance_id'))
        start,end=span.get('start'),span.get('end')
        if text is None or type(start) is not int or type(end) is not int or not 0<=start<end<=len(text):return False
        if span.get('quote',text[start:end])!=text[start:end]:return False
    return True

def validate_kernel(cps):
    session=cps.get('kernel') if isinstance(cps,dict) else None
    if not session:return
    if session.get('bundle')!=BUNDLE or session.get('state') not in STATES:raise ValueError('Invalid CPS kernel state')
    if session.get('profile') not in {'LITE','FULL'}:raise ValueError('Invalid CPS execution profile')
    previous=digest([])
    for e in session['events']:
        data={k:v for k,v in e.items() if k!='hash'}
        if e['previous']!=previous or digest(data)!=e['hash']:raise ValueError('CPS event chain mismatch')
        previous=e['hash']
    if session['version']!=len(session['events']):raise ValueError('CPS version mismatch')
    for name,records in session['records'].items():
        for i,r in enumerate(records):
            if r['version']!=i+1 or r['type']!=name or digest({k:v for k,v in r.items() if k!='hash'})!=r['hash']:
                raise ValueError('CPS record lineage mismatch')

def start(request,source):
    text=request.get('utterance')
    if not isinstance(text,str) or not text.strip():raise ValueError('Original user utterance is required')
    features=copy.deepcopy(request.get('features',{}))
    explicit=request.get('explicit',False)
    triggers=[k for k in ('new_design','new_mechanism','creative_direction','creative_repair') if features.get(k)]
    active=not request.get('disabled',False) and bool(explicit or triggers)
    profile=request.get('profile') or ('FULL' if any(features.get(k) for k in ('system','multi_artifact','multi_session','replay','external_verification')) else 'LITE')
    if profile not in {'FULL','LITE'}:raise ValueError('Invalid profile')
    session={'bundle':BUNDLE,'id':uuid.uuid4().hex,'project_id':source['id'],'state':'S0',
             'profile':profile,'version':0,'records':{},'gates':{},'events':[],
             'core_lock':None,'branches':{},'features':features,'closed':False}
    _record(session,'SourceUtteranceLog',[{'id':'utterance-1','text':text,'source':'user'}],'Kernel')
    _record(session,'ActivationRecord',{'active':active,'explicit':bool(explicit),'triggers':triggers,'disabled':bool(request.get('disabled',False))},'Kernel')
    _record(session,'ProfileSelectionRecord',{'profile':profile,'features':features},'Kernel')
    _record(session,'CapabilityManifest',{'inference_owner':'connected_host','isolation_by_phase':{'default':'I1'},
        'write_enforcement':'project_transaction','completion_gate':True,'semantic_readiness':'M0',
        'exposure':[],'engine_enforced':['versions','roles','scope','record_lineage','gate_dependencies'],
        'semantic_guarantee':False},'Kernel')
    return {'activation':'active' if active else 'inactive','host_mode':request.get('host_mode','INTERACTIVE_PULL_ONLY'),
            'semantic_judgment':'diagnostic_not_hard_oracle','kernel':session}

def check_gate(session,gate_id,current_basis=None):
    spec=gates().get(gate_id)
    if spec is None:raise KeyError(gate_id)
    failures=[];flags=[];missing=[]
    stage=next((s for s in STATES if gate_id.startswith('GATE-'+s+'-')),None)
    required=STATE_RECORDS.get(stage,GATE_RECORDS.get(gate_id,[]))
    for name in required:
        if _payload(session,name) is None:missing.append(name)
    get=lambda name,default={}:_payload(session,name,default)
    def require(value,message):
        if not value:failures.append(message)
    if gate_id=='GATE-ACTIVATION':require(get('ActivationRecord').get('active'),'CPS is inactive')
    elif gate_id=='GATE-PROFILE-ROUTE':
        require(session['profile'] in {'LITE','FULL'},'Profile absent')
        if any(session['features'].get(k) for k in ('system','multi_artifact','multi_session','replay','external_verification')):require(session['profile']=='FULL','Task features require FULL execution profile')
    elif stage=='S0':
        require(bool(get('SourceUtteranceLog',[])),'Original utterance absent')
        require(get('ActivationRecord').get('active'),'CPS is inactive')
        if any(session['features'].get(k) for k in ('system','multi_artifact','multi_session','replay','external_verification')):require(session['profile']=='FULL','Task features require FULL execution profile')
    elif stage=='S1':
        intent=get('IntentField');require(_source_span_check(session,intent.get('source_spans',[])),'Intent needs exact original source spans')
        require(bool(get('InterpretationDelta').get('preserved')),'Interpretation must distinguish preserved content')
        for signal in _items(get('DistinctiveSignalSet')):
            require(signal.get('epistemic_status') in {'CONFIRMED','INFERRED','UNCERTAIN'},'Signal epistemic status absent')
            require(bool(signal.get('signal_class')) and _source_span_check(session,signal.get('source_spans',[])),'Signal source/class absent')
            if signal.get('hard_constraint'):require(signal.get('epistemic_status')=='CONFIRMED' and signal.get('authority')=='user','Only user-confirmed signals may become hard constraints')
    elif stage=='S2':
        for c in _items(get('ConstraintSet')):
            require(c.get('phase') in {'immediate','deferred','expression'},'Constraint phase absent')
            if c.get('hard'):require(c.get('epistemic_status')=='CONFIRMED','Inferred hard constraint')
        require(bool(_items(get('ExplorationAxes'))),'Exploration axes absent')
    elif stage=='S3':
        require(bool(_items(get('FamiliarityEvidenceBundle'))),'No familiarity source')
        for row in _items(get('FamiliarityMap')):require(all(row.get(k) is not None for k in ('provenance','layer','scope','confidence')),'Unprovenanced familiarity entry')
        manifest=get('CapabilityManifest');require('exposure' in manifest,'Exposure must be declared')
        if get('BaselineQuarantinePolicy').get('hard_quarantine'):
            require(not manifest.get('exposure') and all(v=='I3' for v in manifest.get('isolation_by_phase',{}).values()),'Hard quarantine cannot be claimed after exposure')
    elif stage=='S4':
        seeds=_items(get('PreVerificationSeeds'));budget=get('SeedBudget');require(len(seeds)>=int(budget.get('minimum',2)),'Seed budget not met')
        for seed in seeds:
            require(bool(seed.get('domain_provenance')),'Seed domain provenance missing')
            require(not any(seed.get(k) for k in ('final_artifact','feasibility_verdict','hard_novelty_pass','hard_distance_pass')),'Protected seed generation contains a final/verdict/self-certification')
        for annotation in _items(get('DistanceAnnotationRecords')):
            require(annotation.get('reviewer')!=annotation.get('producer'),'Seed producer cannot certify its own novelty')
        flags.append('Branch-family and novelty judgments remain diagnostic at M0')
    elif stage=='S5':
        contract=get('MinimumDevelopmentContract');fields=contract.get('required_fields',['mechanism','relations','core_claim'])
        require(any(all(b.get(k) for k in fields) for b in _items(get('IdeaBranches'))),'No branch meets development contract')
    elif stage=='S6':
        graph=get('ConsequenceGraph');nodes={n['id'] for n in graph.get('nodes',[])}
        require(bool(nodes) and bool(graph.get('edges')),'Consequence graph needs nodes and typed relations')
        for edge in graph.get('edges',[]):require(edge.get('from') in nodes and edge.get('to') in nodes and bool(edge.get('type')),'Invalid consequence relation')
        for event in _items(get('ImportedDomainEvents')):
            require(event.get('status') in {'EXTENDED','COVERAGE_LIMIT_DECLARED','NOT_REQUIRED'},'Imported domain extension not reconciled')
    elif stage=='S7' or gate_id=='GATE-VERIFICATION-ELIGIBILITY':
        eligibility=get('VerificationEligibility');require(eligibility.get('development_met') or eligibility.get('user_requested'),'Verification is premature')
        if stage=='S7':
            record=get('VerificationRecord');require(bool(record.get('evidence')) and bool(record.get('target')),'Verification needs target and actual evidence')
            require(not record.get('mutates_core'),'Verifier cannot mutate source core')
    elif stage=='S8':
        candidate=get('SynthesisCandidate');require(all(k in candidate for k in ('sources','kept','removed','protected_ids','lineage')),'Synthesis lineage/selection absent')
        for s in _items(get('DistinctiveSignalSet')):
            if s.get('material') and s.get('epistemic_status')!='CONFIRMED':
                confronted={r.get('signal_id') for r in _items(get('SignalConfrontationRecord'))}
                require(s.get('id') in confronted,'Material inference not confronted or assurance-limited')
        require(not any(e.get('status')=='EXTENSION_REQUIRED' for e in _items(get('ImportedDomainEvents'))),'Imported-domain familiarity pending')
    elif stage=='S9' or gate_id=='GATE-CONTRACT-CONSISTENCY':
        contract=get('OutputContract');required=set(contract.get('required_ids',[]));excluded=set(contract.get('excluded_ids',[]))
        require(bool(contract.get('format')),'Output format absent');require(not required&excluded,'Contradictory output requirements')
        cost=contract.get('estimated_cost');budget=get('OutputFormatBudget').get('max_cost')
        if cost is not None and budget is not None:require(cost<=budget,'Output exceeds declared budget')
        if stage=='S9':
            core=get('CreativeCore');require(bool(core.get('id')) and bool(core.get('relations')),'CreativeCore needs stable ID and relations')
            require(set(core.get('protected_ids',[]))<=required,'OutputContract dropped protected core elements')
    elif stage=='S10':
        artifact=get('Artifact');require(bool(artifact.get('sha256')) and bool(artifact.get('path')),'Artifact identity absent')
        if current_basis is not None:require(artifact.get('source_basis')==current_basis,'Artifact belongs to another source or dependency basis')
        if artifact.get('path'):
            path=Path(artifact['path'])
            if path.is_file():
                from .provenance import file_sha256
                require(file_sha256(path)==artifact.get('sha256'),'Artifact bytes changed')
            else:failures.append('Artifact file is absent')
        violations=_items(get('ViolationSet'));require(not any(v.get('required',True) and v.get('status')!='resolved' for v in violations),'Required violations remain')
        patch=get('AppliedPatch')
        if patch:
            require(patch.get('scope_verified') is True,'Applied patch lacks structural scope evidence')
            if patch.get('mode')=='full_render':require(bool(get('ProtectedSpanRecheck')) and bool(get('RelativeDriftByLayer')),'Full-render repair lacks protected/drift recheck')
    elif stage=='S11':require(bool(get('UserFeedback').get('text')),'Actual user feedback absent')
    elif stage=='S12':require(get('ArchiveRecord').get('snapshot_hash')==digest(get('Snapshot')),'Archive snapshot mismatch')
    elif gate_id=='GATE-REPAIR-SCOPE':
        c,p,b=get('RepairContract'),get('AppliedPatch'),get('BaseArtifact')
        require(c.get('base_version')==b.get('version')==p.get('base_version'),'Repair base version mismatch')
        allowed=c.get('allowed_targets',{})
        for edit in p.get('edits',[]):
            require(edit.get('target') in allowed and edit.get('operation') in allowed.get(edit.get('target'),[]),'Repair target/operation outside scope')
        require(p.get('protected_before_hash')==p.get('protected_after_hash') and p.get('protected_before_hash') is not None,'Protected fields changed or unmeasured')
    elif gate_id=='GATE-CORE-RELEASE':
        p,c,a=get('CoreChangeProposal'),get('CreativeCore'),get('ActorAuthority')
        require(a.get('can_change_core') and p.get('expected_version')==c.get('version'),'Core authority/version mismatch')
        require(all(p.get(k) for k in ('reason','impact','preserved_branch')),'Core change needs reason, impact and preserved branch')
    elif gate_id=='GATE-QUARANTINE-ASSURANCE':
        m=get('CapabilityManifest');require(not m.get('hard_quarantine') or not m.get('exposure') and all(x=='I3' for x in m.get('isolation_by_phase',{}).values()),'Isolation claim exceeds exposure/implementation')
    elif gate_id in {'GATE-METRIC-PROMOTION','GATE-METRIC-HARD-USE'}:
        m=get('MetricSpec');require(READINESS.get(m.get('readiness'),-1)>=2,'M0/M1 cannot control a hard semantic decision')
        if gate_id=='GATE-METRIC-PROMOTION':
            cal=get('CalibrationRecord');app=get('IndependentApproval')
            require(bool(cal.get('heldout')) and cal.get('criteria_precommitted') and bool(cal.get('artifact_hash')),'Calibration lacks held-out/precommitted evidence')
            require(app.get('approver')!=cal.get('producer') and app.get('artifact_hash')==cal.get('artifact_hash'),'Independent approval mismatch')
        else:
            for j in get('GateSpec').get('judgment_inputs',[]):require(READINESS.get(j.get('current_readiness'),-1)>=READINESS.get(j.get('required_readiness_for_hard_decision','M2'),2),'Hidden judgment below required readiness')
    elif gate_id=='GATE-COMPLETION-DELIVERY':
        ticket=get('PassTicket');render=get('RenderGateRecord');artifact=get('Artifact');require(get('CapabilityManifest').get('completion_gate'),'No completion enforcement')
        require(bool(ticket.get('artifact_hash')) and ticket.get('artifact_hash')==render.get('artifact_hash')==artifact.get('sha256') and render.get('status') in {'PASS','PASS_WITH_ASSURANCE_LIMIT'},'Delivery artifact/audit mismatch')
        prior=session.get('gates',{}).get('GATE-S10-RENDER',{})
        require(prior.get('status') in {'PASS','PASS_WITH_ASSURANCE_LIMIT'},'Current render gate has not passed')
        require(session.get('state') in {'S10','S11','S12'},'CPS development has not reached artifact delivery')
        core=get('CreativeCore');lock=session.get('core_lock') or {}
        require(lock.get('hash')==digest(core),'The current creative core is not locked')
        contract_gate=check_gate(session,'GATE-S9-CORE-CONTRACT',current_basis)
        require(contract_gate['status'] in {'PASS','PASS_WITH_ASSURANCE_LIMIT'},'Current core/output contract has not passed')
        # Scene/dependency edits do not author a CPS record, so they cannot
        # invalidate an old gate through record lineage alone. Re-evaluate its
        # actual source and artifact witnesses at the delivery boundary.
        current_render=check_gate(session,'GATE-S10-RENDER',current_basis)
        require(current_render['status'] in {'PASS','PASS_WITH_ASSURANCE_LIMIT'},
                'Current render evidence is invalid: '+str(current_render['failures']+current_render['missing_records']))
        if artifact.get('path'):
            from .provenance import file_sha256
            path=Path(artifact['path']);require(path.is_file() and file_sha256(path)==artifact.get('sha256'),'Delivery bytes no longer match the audit')
    elif gate_id=='GATE-G2-AUDIT-CLEAN':
        require(get('CoverageManifest').get('complete') and not any(x.get('severity') in {'A0','A1'} and x.get('state')!='resolved' for x in _items(get('AuditYieldRecord'))),'Locked audit has uncovered scope or open A0/A1')
    elif gate_id=='GATE-G6-RELEASE-LOCK':
        report=get('BundleIntegrityReport');require(bool(report.get('files')) and all(x.get('actual_sha256')==x.get('expected_sha256') and x.get('expected_sha256') for x in report.get('files',[])),'Release bundle integrity fails')
        from .provenance import file_sha256
        for item in report.get('files',[]):
            path=Path(item.get('path',''));require(path.is_file() and file_sha256(path)==item.get('expected_sha256'),'Release file bytes fail independent hash check')
        conditions=get('FinalAuditYieldRecord').get('conditions',[])
        require(len(conditions)==10 and all(c.get('evidence') and c.get('passed') is True for c in conditions),'All ten canonical release-lock conditions need evidence')
    decision={'gate_id':gate_id,'status':'FAIL' if failures else 'UNDETERMINED' if missing else 'PASS_WITH_ASSURANCE_LIMIT' if spec.get('judgment_inputs') else 'PASS',
              'failures':failures,'missing_records':missing,'flags':flags,
              'record_versions':{k:v[-1]['version'] for k,v in session['records'].items() if v},
              'record_hashes':{k:v[-1]['hash'] for k,v in session['records'].items() if v},
              'semantic_readiness':'M0','spec_hash':digest(spec),'created_at':time.time()}
    return decision

def candidate_delivery(cps,source,project_dir,artifact,kind):
    """Measure a real export in derived CPS state without editing scene authority.

    Export bytes exist only after compilation. Writing their witness back into
    the source while publishing would invalidate the captured source revision.
    The workflow seals these derived records against the unchanged kernel and
    source instead. It never invents the host's intent, core or violation review.
    """
    from .provenance import file_sha256
    validate_kernel(cps);session=copy.deepcopy(cps.get('kernel',{}))
    if not session:raise ValueError('CPS session is absent')
    path=Path(artifact['path']).resolve();sha=file_sha256(path)
    if sha!=artifact['sha256']:raise ValueError('Candidate artifact bytes changed')
    basis=evidence_basis(source,project_dir)
    _record(session,'Artifact',{'path':str(path),'sha256':sha,'source_basis':basis,
            'producer':'native_export_finalization','kind':kind},'Renderer')
    measured=check_gate(session,'GATE-S10-RENDER',basis)
    _record(session,'RenderGateRecord',{'artifact_hash':sha,'status':measured['status'],
            'gate':measured,'producer':'native_export_finalization'},'Kernel')
    if measured['status'] in {'PASS','PASS_WITH_ASSURANCE_LIMIT'}:
        _record(session,'PassTicket',{'artifact_hash':sha,'source_basis':basis,
                'producer':'native_export_finalization'},'Kernel')
    session['gates']['GATE-S10-RENDER']=check_gate(session,'GATE-S10-RENDER',basis)
    decision=check_gate(session,'GATE-COMPLETION-DELIVERY',basis)
    contract=_payload(session,'OutputContract',{})
    formats={'glb':{'glb','gltf','model/gltf-binary'},'project':{'project','zip','project_zip'},
             'video':{'video','mp4','video/mp4'}}
    actual_format=str(contract.get('format','')).lower().lstrip('.')
    if actual_format not in formats.get(kind,{kind}):
        decision['failures'].append('Candidate format does not match the OutputContract')
    if decision['failures']:decision['status']='FAIL'
    return {'provider':'native_cps_delivery','artifact':{'path':str(path),'sha256':sha},
            'source_basis':basis,'session_hash':digest(cps['kernel']),'kind':kind,
            'decision':decision,'render_decision':session['gates']['GATE-S10-RENDER'],
            'semantic_readiness':'M0','scope':'current source, state progression, core/output contract, host violation record and actual candidate bytes'}

def apply(cps,request,source,project_dir=None):
    action=request.get('action')
    if action=='start':return start(request,source)
    cps=copy.deepcopy(cps);validate_kernel(cps);s=cps.get('kernel')
    if not s:raise ValueError('CPS session has not been started')
    if request.get('expected_version')!=s['version']:raise ValueError('CPS session version conflict')
    if s['closed'] and action not in {'feedback','purge'}:raise ValueError('Closed CPS session needs feedback/revision before mutation')
    role=request.get('role','host')
    if action=='record':
        name=request['type'];payload=request['payload']
        if name=='Artifact' and project_dir is not None:
            payload=copy.deepcopy(payload);payload['source_basis']=evidence_basis(source,project_dir)
        if name=='CreativeCore' and s.get('core_lock'):raise PermissionError('Locked core requires a versioned proposal')
        if role=='Verifier' and name!='VerificationRecord':raise PermissionError('Verifier may annotate, not rewrite creative state')
        _record(s,name,payload,role,request.get('basis_refs',[]))
    elif action=='advance':
        gate_id=next(g for g in gates() if g.startswith('GATE-'+s['state']+'-'))
        d=check_gate(s,gate_id,evidence_basis(source,project_dir) if project_dir is not None else None);s['gates'][gate_id]=d;_event(s,'gate',d)
        if d['status'] not in {'PASS','PASS_WITH_ASSURANCE_LIMIT'}:return cps
        if s['state']=='S9':
            core=_payload(s,'CreativeCore');s['core_lock']={'hash':digest(core),'version':core.get('version',1),'source_branch':request.get('branch','main')}
            _event(s,'core_locked',s['core_lock'])
        index=STATES.index(s['state'])
        if index<12:s['state']=STATES[index+1]
        else:s['closed']=True
    elif action=='gate':
        d=check_gate(s,request['gate_id'],evidence_basis(source,project_dir) if project_dir is not None else None);s['gates'][request['gate_id']]=d;_event(s,'gate',d)
    elif action=='skip_optional':
        state=request.get('state');reason=request.get('reason')
        required=state=='S6' and any(s['features'].get(k) for k in ('system','new_mechanism','game','behavior_claim')) or state=='S7' and any(s['features'].get(k) for k in ('external_verification','factual_claim','feasibility_claim'))
        if state!=s['state'] or state not in {'S6','S7','S11'} or required or not reason:raise ValueError('State is required or skip has no justified scope')
        _event(s,'optional_state',{'state':state,'status':'NOT_REQUIRED_FOR_SCOPE','reason':reason});s['state']=STATES[STATES.index(state)+1]
    elif action=='lock_core':
        d=check_gate(s,'GATE-S9-CORE-CONTRACT')
        if d['status'] not in {'PASS','PASS_WITH_ASSURANCE_LIMIT'}:raise ValueError('Core contract is not ready: '+str(d))
        core=_payload(s,'CreativeCore');s['core_lock']={'hash':digest(core),'version':core.get('version',1),'source_branch':request.get('branch','main')};_event(s,'core_locked',s['core_lock'])
    elif action=='change_core':
        if role not in {'user','host'}:raise PermissionError('Role cannot change locked core')
        proposal=request['proposal'];lock=s.get('core_lock')
        if not lock or proposal.get('expected_version')!=lock['version'] or not all(proposal.get(k) for k in ('reason','impact')):raise ValueError('Core change lacks exact version/reason/impact')
        old=_payload(s,'CreativeCore');s['branches'][old['id']+'@'+str(lock['version'])]=copy.deepcopy(old)
        s['core_lock']=None;new=copy.deepcopy(proposal['core']);new['version']=lock['version']+1
        _record(s,'CreativeCore',new,'host');s['state']='S9'
    elif action=='escalate':
        s['profile']='FULL';s['state']='S2';_event(s,'escalate',{'preserved_records':list(s['records']),'backfill_required':True})
        for d in s['gates'].values():d['status']='STALE'
    elif action=='feedback':
        if not request.get('text'):raise ValueError('Actual feedback text required')
        _record(s,'UserFeedback',{'text':request['text'],'source':'user'},'user');s['state']='S11';s['closed']=False
    elif action=='purge':
        return {'activation':'inactive','host_mode':cps.get('host_mode'),'purged_session_id':s['id']}
    else:raise ValueError('Unknown CPS operation: '+str(action))
    validate_kernel(cps);return cps

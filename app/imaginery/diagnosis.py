"""Owned finite causal probes with uncertainty-aware minimax selection.

Prediction envelopes choose experiments. A separate native matrix worker sees
only the retained source, one intervention and measurement points. It never
receives hypotheses, predicted answers or expected acceptance values.
"""
from __future__ import annotations
import copy
import json
import math
from pathlib import Path
import re
import uuid

from .store import ProjectStore,atomic_json,digest,validate_source
from .provenance import file_sha256,freeze_source,verify_retained,source_basis
from .file_lock import exclusive_file_lock


def _number(value,name,minimum=None):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(name+' must be a finite number')
    if minimum is not None and value<minimum:raise ValueError(name+' is below its admitted domain')
    return float(value)


def _vector(value,name):
    if not isinstance(value,list) or len(value)!=3:raise ValueError(name+' must have three coordinates')
    return [_number(x,name) for x in value]


def _patch(source,patch):
    if set(patch)!={'entity_id','field','value'} or patch['field'] not in {'position','rotation','scale'}:
        raise ValueError('An intervention changes exactly one admitted entity transform field')
    value=_vector(patch['value'],'intervention')
    entity=next((x for x in source['entities'] if x['id']==patch['entity_id']),None)
    if entity is None:raise ValueError('Intervention entity is absent from the retained source')
    if entity[patch['field']]==value:raise ValueError('Intervention has no source effect')
    entity[patch['field']]=value;validate_source(source)


def _interval(value):
    if value is None:return None
    if not isinstance(value,list) or len(value)!=2:raise ValueError('Prediction needs a closed scalar enclosure')
    lo,hi=[_number(x,'prediction enclosure') for x in value]
    if lo>hi:raise ValueError('Prediction enclosure is reversed')
    return [lo,hi]


def minimax_overlap(predictions,hypotheses):
    """Exact maximum overlap of closed intervals, including endpoint cells.

    An absent model is compatible with every observation. The result therefore
    never claims separation from unqualified point estimates alone.
    """
    if not 1<=len(hypotheses)<=128:raise ValueError('Finite diagnosis requires one to128 hypotheses')
    intervals={h:_interval(predictions.get(h)) for h in hypotheses}
    endpoints=sorted({v for bounds in intervals.values() if bounds for v in bounds})
    witnesses=[{'kind':'unmodelled','compatible':[h for h in hypotheses if intervals[h] is None]}]
    for point in endpoints:
        witnesses.append({'kind':'endpoint','value':point,'compatible':[
            h for h in hypotheses if intervals[h] is None or intervals[h][0]<=point<=intervals[h][1]]})
    # Between adjacent endpoints, membership is constant. Endpoints already
    # attain at least that membership for closed intervals, so evaluating only
    # endpoints avoids midpoint overflow without omitting an observation cell.
    worst=max(len(w['compatible']) for w in witnesses)
    return {'worst_remaining':worst,'arrangement':witnesses,'enclosures':intervals,
            'algorithm':'maximum closed-interval overlap; missing model is universal'}


class Diagnosis:
    def __init__(self,service):
        self.service=service;self.store=service.store
        self.folder=self.store.project_dir/'history'/'diagnoses';self.folder.mkdir(parents=True,exist_ok=True)

    def _read(self,identity):
        if not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('Invalid diagnosis identity')
        folder=self.folder/identity;record=json.loads((folder/'record.json').read_text())
        contract=json.loads((folder/'contract.json').read_text())
        if record['contract_sha256']!=digest(contract):raise ValueError('Diagnosis contract changed after capture')
        if contract['project_id']!=self.store.source['id']:raise ValueError('Diagnosis belongs to another project')
        verify_retained(contract['source_manifest'])
        for path,sha in contract['context_files'].items():
            if file_sha256(path)!=sha:raise ValueError('Presented context bytes changed after capture')
        return folder,record,contract

    def create(self,request):
        observations=copy.deepcopy(request['observations'])
        if not isinstance(observations,list) or not 1<=len(observations)<=1024:
            raise ValueError('Diagnosis needs one to1024 prebound observations')
        identity=uuid.uuid4().hex;folder=self.folder/identity;folder.mkdir()
        context=request.get('context',{});files={};presented={}
        if context:
            jid=context.get('job_id')
            if not jid or jid=='latest':raise ValueError('Diagnosis of a presented sample needs its exact retained job')
            job=self.service.job(jid);out=Path(job['output_dir'])
            for name in ('source.json','snapshot.json','frame.json','frame.png'):
                path=out/name
                if not path.is_file():raise ValueError('Presented native context is incomplete')
                files[str(path)]=file_sha256(path)
            if context.get('image_sha256') and context['image_sha256']!=files[str(out/'frame.png')]:
                raise ValueError('Presented image identity differs from the requested sample')
            source=json.loads((out/'source.json').read_text());root=Path(job['project_dir'])
            dispatch_basis=copy.deepcopy(job['input_basis'])
            presented={'job_id':jid,'source_revision':source['revision'],'image_sha256':files[str(out/'frame.png')],
                       'ambiguity':['reflection','alpha','motion_blur','lens_blur'],
                       'attribution':'primary-hit identity cannot uniquely identify these contributors'}
        else:
            source=self.store.snapshot();root=self.store.project_dir
            dispatch_basis=source_basis(source,root)
        entities={e['id']:e for e in source['entities']};candidates={};ids=[]
        for index,observation in enumerate(observations):
            if set(observation)-{'id','entity_id','local_point','expected_world','tolerance_m','role'}:
                raise ValueError('Unknown observation field')
            observation.setdefault('id','observation-'+str(index));ids.append(observation['id'])
            if observation['entity_id'] not in entities:raise ValueError('Observed entity is absent from the exact retained source')
            observation['local_point']=_vector(observation['local_point'],'local measurement point')
            observation['expected_world']=_vector(observation['expected_world'],'expected world point')
            observation['tolerance_m']=_number(observation['tolerance_m'],'measurement tolerance',0)
            chain=[];eid=observation['entity_id']
            while eid:
                if eid in chain:raise ValueError('Cyclic source dependency')
                chain.append(eid);key='transform:'+eid
                row=candidates.setdefault(key,{'id':key,'entity_id':eid,'status':'hypothesis',
                    'evidence':{'entity_sha256':digest(entities[eid]),'dependency_paths':[]}})
                row['evidence']['dependency_paths'].append(list(chain));eid=entities[eid].get('parent')
        if len(ids)!=len(set(ids)) or not all(isinstance(x,str) and x for x in ids):raise ValueError('Observations need distinct stable identities')
        candidates['unknown-H']={'id':'unknown-H','status':'unexplained_hypothesis','evidence':{'reason':'Structural ancestry alone does not establish cause'}}
        if len(candidates)>128:raise ValueError('Finite hypothesis budget exceeded; unresolved source scope remains open')
        retained=freeze_source(source,root,folder/'input')
        atomic_json(folder/'source.json',retained['source'])
        contract={'schema':'imaginery.diagnosis/1','project_id':source['id'],'source_manifest':retained['manifest_path'],
            'context_files':files,'presented':presented,'observations':observations,'hypotheses':list(candidates.values()),
            'original_current_basis':dispatch_basis,
            'scope':'prebound world-point observations; transform interventions; reflection/alpha/blur remain ambiguous'}
        atomic_json(folder/'contract.json',contract)
        record={'id':identity,'status':'requires_probe','contract_sha256':digest(contract),
                'remaining_hypotheses':list(candidates),'trials':[],'plans':[],'repairs':[]}
        atomic_json(folder/'record.json',record);return {**record,'contract':contract}

    def plan(self,request):
        folder,record,contract=self._read(request['diagnosis_id'])
        with exclusive_file_lock(folder/'operation.lock'):
            folder,record,contract=self._read(request['diagnosis_id'])
            tests=request['interventions'];budget=_number(request.get('max_cost',60),'probe cost budget',0)
            if not isinstance(tests,list) or not 1<=len(tests)<=128:raise ValueError('Interventions must be a finite nonempty set')
            ids=[t['id'] for t in tests]
            if len(ids)!=len(set(ids)):raise ValueError('Intervention identities must be distinct')
            source=json.loads((folder/'source.json').read_text());evaluated=[]
            attempted={trial['intervention_sha256'] for trial in record['trials']}
            for supplied in tests:
                test=copy.deepcopy(supplied)
                if set(test)-{'id','patch','measurement_id','axis','predictions','model_evidence','cost'}:
                    raise ValueError('Intervention contains undeclared data; true-cause labels are never admitted')
                candidate=copy.deepcopy(source);_patch(candidate,test['patch'])
                if test['measurement_id'] not in {o['id'] for o in contract['observations']} or type(test['axis']) is not int or not 0<=test['axis']<3:
                    raise ValueError('Probe must measure one of the original observations')
                cost=_number(test.get('cost',1),'probe cost',0)
                signature=digest({k:test[k] for k in ('patch','measurement_id','axis')})
                models=test.get('predictions',{});basis=test.get('model_evidence')
                if set(models)-set(record['remaining_hypotheses']):raise ValueError('Prediction names an absent hypothesis')
                if basis:
                    path=self.store.resolve(basis['path'])
                    if file_sha256(path)!=basis['sha256']:raise ValueError('Prediction enclosure evidence bytes changed')
                    test['model_evidence']={'path':str(path),'sha256':basis['sha256']}
                else:models={}
                models={**models,'unknown-H':None}
                prediction=minimax_overlap(models,record['remaining_hypotheses'])
                evaluated.append({'test':test,'cost':cost,'intervention_sha256':signature,'prediction':prediction,
                                  'admissible':cost<=budget and signature not in attempted})
            eligible=[row for row in evaluated if row['admissible']]
            eligible.sort(key=lambda x:(x['prediction']['worst_remaining'],x['cost'],x['test']['id']))
            selected=eligible[0] if eligible and eligible[0]['prediction']['worst_remaining']<len(record['remaining_hypotheses']) else None
            plan={'id':uuid.uuid4().hex,'contract_sha256':record['contract_sha256'],
                  'prior_hypotheses':list(record['remaining_hypotheses']),'selected':selected,'evaluated':evaluated,
                  'status':'probe_selected' if selected else 'requires_inquiry',
                  'inquiry':None if selected else 'No unused affordable test with an uncertainty enclosure improves the retained ambiguity'}
            atomic_json(folder/(plan['id']+'.plan.json'),plan)
            record['plans'].append({'id':plan['id'],'sha256':digest(plan)});record['status']=plan['status']
            atomic_json(folder/'record.json',record);return plan

    def _run_probe(self,folder,contract,patch):
        from .capabilities import ToolFactory
        # The worker has no access to predictor tables or acceptance targets.
        points=[{k:o[k] for k in ('id','entity_id','local_point')} for o in contract['observations']]
        path=Path(__file__).with_name('diagnosis_worker.py')
        output,receipt=ToolFactory(self.store)._run(path,{'source':str(folder/'source.json'),'patch':patch,'points':points},
                                                timeout=60,resources={'cpu':1,'ram_bytes':256000000})
        if output.get('source_sha256')!=file_sha256(folder/'source.json'):raise ValueError('Independent probe observed different source bytes')
        return output,receipt

    def execute(self,request):
        folder,_,_=self._read(request['diagnosis_id'])
        with exclusive_file_lock(folder/'operation.lock'):
            folder,record,contract=self._read(request['diagnosis_id'])
            identity=request['plan_id'];bound=next((p for p in record['plans'] if p['id']==identity),None)
            if bound is None:raise ValueError('Unknown diagnosis plan')
            plan=json.loads((folder/(identity+'.plan.json')).read_text())
            if digest(plan)!=bound['sha256'] or plan['prior_hypotheses']!=record['remaining_hypotheses']:
                raise ValueError('Diagnosis plan changed or became stale')
            selected=plan['selected']
            if selected is None:return {'status':'requires_inquiry','remaining_hypotheses':record['remaining_hypotheses']}
            if selected['intervention_sha256'] in {r['intervention_sha256'] for r in record['trials']}:
                raise ValueError('A completed nondiscriminating probe cannot be repeated as new evidence')
            test=selected['test'];basis=test.get('model_evidence')
            if basis and file_sha256(basis['path'])!=basis['sha256']:raise ValueError('Prediction model changed before execution')
            output,receipt=self._run_probe(folder,contract,test['patch'])
            value=output['points'][test['measurement_id']][test['axis']]
            compatible=[h for h,bounds in selected['prediction']['enclosures'].items() if bounds is None or bounds[0]<=value<=bounds[1]]
            unexplained=not any(h!='unknown-H' for h in compatible)
            trial={'id':uuid.uuid4().hex,'plan_id':identity,'intervention_sha256':selected['intervention_sha256'],
                   'patch':test['patch'],'observation':value,'compatible_hypotheses':compatible,
                   'unexplained':unexplained,'measurement':output,'actual_receipt':receipt}
            atomic_json(folder/(trial['id']+'.trial.json'),trial)
            record['trials'].append(trial);record['remaining_hypotheses']=compatible
            record['status']='requires_inquiry' if unexplained or compatible==plan['prior_hypotheses'] else 'ambiguity_retained'
            atomic_json(folder/'record.json',record);return {**trial,'status':record['status']}

    def repair(self,request):
        folder,_,_=self._read(request['diagnosis_id'])
        with exclusive_file_lock(folder/'operation.lock'):
            folder,record,contract=self._read(request['diagnosis_id'])
            trial=next((t for t in record['trials'] if t['id']==request['trial_id']),None)
            if trial is None:raise ValueError('Repair requires an actual retained intervention')
            # Re-execute the intervention independently, measuring the entire
            # original observation universe, including neighbors and heldouts.
            output,receipt=self._run_probe(folder,contract,trial['patch']);checks=[]
            for expected in contract['observations']:
                actual=output['points'][expected['id']]
                error=math.dist(actual,expected['expected_world'])
                checks.append({'id':expected['id'],'role':expected.get('role','required'),'error_m':error,
                               'tolerance_m':expected['tolerance_m'],'passed':error<=expected['tolerance_m']})
            passed=all(c['passed'] for c in checks)
            result={'id':uuid.uuid4().hex,'status':'candidate' if passed else 'needs_repair','passed':passed,
                    'checks':checks,'trial_id':trial['id'],'actual_receipt':receipt,
                    'original_observation_universe_sha256':digest(contract['observations']),
                    'remaining_hypotheses':record['remaining_hypotheses'],'applied':False,
                    'scope':'entire prebound world-point contract; other original domain obligations remain separate'}
            if request.get('apply'):
                if not passed:raise ValueError('A partial repair did not satisfy every original observation')
                if source_basis(self.store.snapshot(),self.store.project_dir)!=contract['original_current_basis']:
                    raise ValueError('Current scene differs from the diagnosis input; old sample repair cannot overwrite it')
                patch=trial['patch'];result['application']=self.store.execute('entity.update',{'id':patch['entity_id'],
                    'patch':{patch['field']:patch['value']}},expected_revision=self.store.source['revision'])
                result.update(status='completed',applied=True)
            atomic_json(folder/(result['id']+'.repair.json'),result);record['repairs'].append(result)
            atomic_json(folder/'record.json',record);return result

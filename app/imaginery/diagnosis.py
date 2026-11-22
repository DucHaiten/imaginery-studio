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
from .provenance import file_sha256,freeze_source,verify_retained,source_basis,implementation_hash
from .file_lock import exclusive_file_lock
from .diagnosis_interventions import apply_intervention, normalize_patch, patch_operation, nested_patch
from .diagnosis_requests import validate_probe_request


def _number(value,name,minimum=None):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(name+' must be a finite number')
    if minimum is not None and value<minimum:raise ValueError(name+' is below its admitted domain')
    return float(value)


def _vector(value,name):
    if not isinstance(value,list) or len(value)!=3:raise ValueError(name+' must have three coordinates')
    return [_number(x,name) for x in value]


def _patch(source,patch):
    return apply_intervention(source,patch)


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
        if contract.get('source_manifest_sha256') and file_sha256(contract['source_manifest'])!=contract['source_manifest_sha256']:
            raise ValueError('Retained dependency manifest changed')
        if contract.get('implementation_hash') and implementation_hash()!=contract['implementation_hash']:
            raise ValueError('Diagnosis implementation changed; capture a new diagnostic basis')
        if contract.get('retained_source_sha256') and file_sha256(folder/'source.json')!=contract['retained_source_sha256']:
            raise ValueError('Retained diagnostic source bytes changed')
        if contract.get('native'):
            baseline=json.loads((folder/'baseline.json').read_text())
            if digest(baseline)!=contract['baseline_sha256']:
                raise ValueError('Baseline diagnostic measurement changed')
            self._verify_result(baseline['measurement'],baseline['actual_receipt'])
        for path,sha in contract['context_files'].items():
            if file_sha256(path)!=sha:raise ValueError('Presented context bytes changed after capture')
        return folder,record,contract

    def create(self,request):
        if set(request)-{'observations','context','render','authoring'}:
            raise ValueError('Diagnosis capture contains undeclared contract fields')
        if request.get('render') is not None or any(
                isinstance(o,dict) and o.get('kind')=='image_roi' for o in request.get('observations',[])):
            return self._create_native(request)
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
        authoring=self._authoring_binding(request.get('authoring'),dispatch_basis)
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
        input_basis=source_basis(source,root)
        if not context and input_basis!=dispatch_basis:raise ValueError('Diagnostic input changed before capture')
        retained=freeze_source(source,root,folder/'input')
        if retained['basis']!=input_basis:raise ValueError('Diagnostic input dependencies changed during capture')
        atomic_json(folder/'source.json',retained['source'])
        contract={'schema':'imaginery.diagnosis/1','project_id':source['id'],'source_manifest':retained['manifest_path'],
            'source_manifest_sha256':file_sha256(retained['manifest_path']),
            'retained_source_sha256':file_sha256(folder/'source.json'),'implementation_hash':implementation_hash(),
            'context_files':files,'presented':presented,'observations':observations,'hypotheses':list(candidates.values()),
            'original_current_basis':dispatch_basis,
            'scope':'prebound world-point observations; transform interventions; reflection/alpha/blur remain ambiguous'}
        if authoring is not None:contract['authoring']=authoring
        atomic_json(folder/'contract.json',contract)
        record={'id':identity,'status':'requires_probe','contract_sha256':digest(contract),
                'remaining_hypotheses':list(candidates),'trials':[],'plans':[],'repairs':[]}
        atomic_json(folder/'record.json',record);return {**record,'contract':contract}

    def _authoring_binding(self, supplied, dispatch_basis):
        if supplied is None:return None
        if not isinstance(supplied,dict) or set(supplied)!={'session_id','base_revision','expected_checkpoint'}:
            raise ValueError('Diagnosis authoring binding needs session, revision and checkpoint')
        from .authoring_session import AuthoringSession
        current=AuthoringSession(self.service).read({'session_id':supplied['session_id']})
        if (current['base_revision']!=supplied['base_revision'] or
                current['checkpoint_id']!=supplied['expected_checkpoint']):
            raise ValueError('Diagnosis authoring checkpoint changed before capture')
        if (source_basis(self.store.snapshot(),self.store.project_dir)!=dispatch_basis or
                current['checkpoint']['basis']!=dispatch_basis):
            raise ValueError('Diagnosis authoring source differs from the retained checkpoint')
        return copy.deepcopy(supplied)

    def _create_native(self,request):
        from .diagnosis_render_worker import validate_render,validate_measurements
        observations=copy.deepcopy(request.get('observations'))
        if not isinstance(observations,list) or not 1<=len(observations)<=1024:
            raise ValueError('Diagnosis needs one to1024 prebound observations')
        source=self.store.snapshot();root=self.store.project_dir
        dispatch_basis=source_basis(source,root);context=request.get('context',{});files={};presented={}
        requested_render=copy.deepcopy(request.get('render',{}));context_manifest=None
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
            context_manifest=job.get('input_manifest')
            if not context_manifest:raise ValueError('Presented native context lacks retained dependency provenance')
            verify_retained(context_manifest);files[context_manifest]=file_sha256(context_manifest)
            snapshot=json.loads((out/'snapshot.json').read_text());frame=json.loads((out/'frame.json').read_text())
            actual_camera=copy.deepcopy(snapshot['camera'])
            actual_time=float(snapshot.get('timeline',{}).get('time',0))
            actual_evaluate=job.get('timeline_override',{}).get('evaluate',source.get('timeline',{}).get('evaluate',False))
            if 'camera' in requested_render:
                requested_camera=copy.deepcopy(actual_camera)
                from .store import merge_dict
                merge_dict(requested_camera,requested_render['camera'])
                if requested_camera!=actual_camera:raise ValueError('Native diagnosis camera differs from the presented frame')
            if 'time' in requested_render and requested_render['time']!=actual_time:
                raise ValueError('Native diagnosis time differs from the presented frame')
            if 'evaluate' in requested_render and requested_render['evaluate']!=actual_evaluate:
                raise ValueError('Native diagnosis animation evaluation differs from the presented frame')
            settings=requested_render.get('settings',{})
            for key in ('width','height','spp','seed','max_depth','batch_spp','integrator','tile_size'):
                actual=frame['settings'][key]
                if key in settings and settings[key]!=actual:
                    raise ValueError('Native diagnosis '+key+' differs from the presented frame')
                settings[key]=actual
            requested_render.update(camera=actual_camera,time=actual_time,evaluate=actual_evaluate,settings=settings)
            presented={'job_id':jid,'source_revision':source['revision'],'image_sha256':files[str(out/'frame.png')],
                'camera':actual_camera,'time_s':actual_time,'evaluate':actual_evaluate,'raster':[settings['width'],settings['height']],
                'ambiguity':['reflection','alpha','motion_blur','lens_blur'],
                'attribution':'A primary-hit identifier does not uniquely identify these contributors'}
        render=validate_render(requested_render,source)
        authoring=self._authoring_binding(request.get('authoring'),dispatch_basis)
        entities={e['id']:e for e in source['entities']};ids=[];measurements=[];hypotheses={}
        for index,o in enumerate(observations):
            if not isinstance(o,dict):raise ValueError('Observation must be an object')
            o.setdefault('id','observation-'+str(index));ids.append(o['id'])
            if o.get('kind','world_point')=='world_point':
                if set(o)-{'id','kind','entity_id','local_point','expected_world','tolerance_m','role'}:
                    raise ValueError('Unknown world-point observation field')
                if o['entity_id'] not in entities:raise ValueError('Observed entity is absent from the retained source')
                o['local_point']=_vector(o['local_point'],'local measurement point')
                o['expected_world']=_vector(o['expected_world'],'expected world point')
                o['tolerance_m']=_number(o['tolerance_m'],'measurement tolerance',0)
            elif o.get('kind')=='image_roi':
                if set(o)-{'id','kind','roi','metric','bounds','role'}:
                    raise ValueError('Unknown image observation field')
                bounds=_interval(o.get('bounds'))
                if bounds is None:raise ValueError('Image observation needs predeclared acceptance bounds')
                o['bounds']=bounds
                measurements.append({key:o[key] for key in ('id','roi','metric')})
            else:raise ValueError('Unsupported observation kind')
        if len(ids)!=len(set(ids)) or not all(isinstance(x,str) and x for x in ids):
            raise ValueError('Observations need distinct stable identities')
        if not measurements:raise ValueError('Native diagnosis needs at least one image observation')
        validate_measurements(measurements,render)
        # Contributors are candidates, including offscreen shadow and indirect
        # lighting paths. A pick buffer cannot reduce this set to the hit alone.
        for eid,entity in entities.items():
            for domain in ('transform','geometry'):
                key=domain+':'+eid
                hypotheses[key]={'id':key,'status':'hypothesis','evidence':{'entity_sha256':digest(entity)}}
        for mid,material in source['materials'].items():
            key='material:'+mid;hypotheses[key]={'id':key,'status':'hypothesis','evidence':{'material_sha256':digest(material)}}
        for light in source.get('lights',[]):
            key='light:'+light['id'];hypotheses[key]={'id':key,'status':'hypothesis','evidence':{'light_sha256':digest(light)}}
        hypotheses['unknown-H']={'id':'unknown-H','status':'unexplained_hypothesis',
            'evidence':{'reason':'A bounded scalar measurement does not establish a unique visual cause'}}
        if len(hypotheses)>128:
            raise ValueError('Finite hypothesis budget exceeded; source scope needs a new bounded diagnostic contract')
        identity=uuid.uuid4().hex;folder=self.folder/identity;folder.mkdir()
        input_basis=source_basis(source,root)
        if not context and input_basis!=dispatch_basis:raise ValueError('Diagnostic input changed before capture')
        retained=freeze_source(source,root,folder/'input');atomic_json(folder/'source.json',retained['source'])
        if retained['basis']!=input_basis:raise ValueError('Diagnostic input dependencies changed during capture')
        if context_manifest:verify_retained(context_manifest)
        contract={'schema':'imaginery.diagnosis/2','native':True,'project_id':source['id'],
            'source_manifest':retained['manifest_path'],'retained_source_sha256':file_sha256(folder/'source.json'),
            'source_manifest_sha256':file_sha256(retained['manifest_path']),
            'retained_basis':source_basis(retained['source'],folder/'input'),
            'context_files':files,'presented':presented,'observations':observations,'hypotheses':list(hypotheses.values()),
            'original_current_basis':dispatch_basis,'implementation_hash':implementation_hash(),'render':render,
            'authoring':authoring,'scope':'Fixed-camera/time raw radiance ROI and world-point interventions; unmodelled causes remain open'}
        output,receipt=self._run_probe(folder,contract,None)
        baseline={'measurement':output,'actual_receipt':receipt,'checks':self._checks(contract,output)}
        atomic_json(folder/'baseline.json',baseline);contract['baseline_sha256']=digest(baseline)
        if implementation_hash()!=contract['implementation_hash']:
            raise ValueError('Diagnosis implementation changed during baseline measurement')
        atomic_json(folder/'contract.json',contract)
        record={'id':identity,'status':'requires_probe','contract_sha256':digest(contract),
            'remaining_hypotheses':list(hypotheses),'trials':[],'plans':[],'repairs':[]}
        atomic_json(folder/'record.json',record)
        return {**record,'contract':contract,'baseline':baseline}

    @staticmethod
    def _verify_measurement(output):
        for row in output.get('artifacts',[]):
            path=Path(row['path'])
            if not path.is_file() or file_sha256(path)!=row['sha256']:
                raise ValueError('Native diagnostic measurement artifact changed')

    def _verify_result(self,output,receipt):
        if digest(output)!=receipt['output_hash']:
            raise ValueError('Diagnostic measurement differs from its independent worker receipt')
        run=Path(receipt['run_path'])
        if digest(json.loads((run/'output.json').read_text()))!=receipt['output_hash']:
            raise ValueError('Retained diagnostic worker result changed')
        if json.loads((run/'receipt.json').read_text())!=receipt:
            raise ValueError('Retained diagnostic worker receipt changed')
        self._verify_measurement(output)

    @staticmethod
    def _checks(contract,output):
        checks=[]
        for expected in contract['observations']:
            if expected.get('kind','world_point')=='world_point':
                actual=output['points'][expected['id']]
                error=math.dist(actual,expected['expected_world'])
                checks.append({'id':expected['id'],'role':expected.get('role','required'),'error_m':error,
                    'tolerance_m':expected['tolerance_m'],'passed':error<=expected['tolerance_m']})
            else:
                value=_number(output['values'][expected['id']],'native image measurement')
                lo,hi=expected['bounds']
                checks.append({'id':expected['id'],'role':expected.get('role','required'),'value':value,
                    'bounds':[lo,hi],'metric':expected['metric'],'passed':lo<=value<=hi})
        return checks

    def _trial(self,folder,record,identity):
        trial=next((t for t in record['trials'] if t['id']==identity),None)
        if trial is None:raise ValueError('Repair requires an actual retained intervention')
        path=folder/(identity+'.trial.json')
        if json.loads(path.read_text())!=trial:raise ValueError('Retained diagnosis trial bytes changed')
        self._verify_result(trial['measurement'],trial['actual_receipt'])
        return trial

    @staticmethod
    def _attempted(source,record,root=None):
        return {digest(normalize_patch(source,trial['patch'],root=root)) for trial in record['trials']}

    def probe(self,request):
        """Measure an explicit exploratory intervention without predictor claims."""
        validate_probe_request(request)
        folder,_,_=self._read(request['diagnosis_id'])
        with exclusive_file_lock(folder/'operation.lock'):
            folder,record,contract=self._read(request['diagnosis_id'])
            source=json.loads((folder/'source.json').read_text());normalized=normalize_patch(source,request['patch'],root=folder/'input')
            signature=digest(normalized)
            if signature in self._attempted(source,record,folder/'input'):
                raise ValueError('A completed exploratory probe cannot be repeated as new evidence')
            if not contract.get('native') and 'entity_id' not in request['patch']:
                raise ValueError('Non-transform interventions require a native observation contract')
            output,receipt=self._run_probe(folder,contract,request['patch']);checks=self._checks(contract,output)
            trial={'id':uuid.uuid4().hex,'plan_id':None,'intervention_sha256':digest({'patch':request['patch']}),
                'exploratory_signature':signature,'experiment_sha256':signature,'patch':copy.deepcopy(request['patch']),
                'compatible_hypotheses':list(record['remaining_hypotheses']),'unexplained':True,
                'measurement':output,'actual_receipt':receipt,'checks':checks,'passed':all(c['passed'] for c in checks),
                'scope':'Measured intervention effect; no prediction model was supplied, so no hypothesis is eliminated'}
            if contract.get('native'):
                baseline=json.loads((folder/'baseline.json').read_text())['measurement']
                trial['baseline_values']=baseline['values']
                trial['delta_values']={key:value-baseline['values'][key] for key,value in output['values'].items()}
            atomic_json(folder/(trial['id']+'.trial.json'),trial);record['trials'].append(trial)
            record['status']='ambiguity_retained';atomic_json(folder/'record.json',record)
            return {**trial,'status':'measured'}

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
            experiments=self._attempted(source,record,folder/'input')
            for supplied in tests:
                test=copy.deepcopy(supplied)
                if set(test)-{'id','patch','measurement_id','axis','predictions','model_evidence','cost'}:
                    raise ValueError('Intervention contains undeclared data; true-cause labels are never admitted')
                if contract.get('native'):
                    normalize_patch(source,test['patch'],root=folder/'input')
                else:
                    candidate=copy.deepcopy(source);_patch(candidate,test['patch'])
                if not contract.get('native') and set(test['patch'])!={'entity_id','field','value'}:
                    raise ValueError('Non-transform interventions require a native observation contract')
                if test['measurement_id'] not in {o['id'] for o in contract['observations']} or type(test['axis']) is not int or not 0<=test['axis']<3:
                    raise ValueError('Probe must measure one of the original observations')
                observation=next(o for o in contract['observations'] if o['id']==test['measurement_id'])
                if observation.get('kind')=='image_roi' and test['axis']!=0:
                    raise ValueError('Scalar image observations have only axis zero')
                cost=_number(test.get('cost',1),'probe cost',0)
                signature=digest({k:test[k] for k in ('patch','measurement_id','axis')})
                experiment=digest(normalize_patch(source,test['patch'],root=folder/'input'))
                models=test.get('predictions',{});basis=test.get('model_evidence')
                if set(models)-set(record['remaining_hypotheses']):raise ValueError('Prediction names an absent hypothesis')
                if basis:
                    path=self.store.resolve(basis['path'])
                    if file_sha256(path)!=basis['sha256']:raise ValueError('Prediction enclosure evidence bytes changed')
                    test['model_evidence']={'path':str(path),'sha256':basis['sha256']}
                else:models={}
                models={**models,'unknown-H':None}
                prediction=minimax_overlap(models,record['remaining_hypotheses'])
                evaluated.append({'test':test,'cost':cost,'intervention_sha256':signature,'experiment_sha256':experiment,'prediction':prediction,
                                  'admissible':cost<=budget and signature not in attempted and experiment not in experiments})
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
        if contract.get('native'):
            verify_retained(contract['source_manifest'])
            if file_sha256(contract['source_manifest'])!=contract['source_manifest_sha256']:
                raise ValueError('Retained dependency manifest changed')
            source=json.loads((folder/'source.json').read_text())
            if source_basis(source,folder/'input')!=contract['retained_basis']:
                raise ValueError('Retained diagnostic input basis changed')
            output_dir=folder/'probes'/uuid.uuid4().hex
            path=Path(__file__).with_name('diagnosis_render_worker.py')
            points=[{k:o[k] for k in ('id','entity_id','local_point')} for o in contract['observations']
                    if o.get('kind','world_point')=='world_point']
            measurements=[{k:o[k] for k in ('id','roi','metric')} for o in contract['observations'] if o.get('kind')=='image_roi']
            output,receipt=ToolFactory(self.store)._run(path,{'source':str(folder/'source.json'),
                'project_dir':str(folder/'input'),'patch':patch,'points':points,'measurements':measurements,
                'render':contract['render'],'output_dir':str(output_dir)},timeout=120,
                resources={'cpu':2,'ram_bytes':1500000000})
            if output.get('source_sha256')!=file_sha256(folder/'source.json'):
                raise ValueError('Independent probe observed different source bytes')
            measured_source=json.loads((output_dir/'source.json').read_text())
            if digest(measured_source)!=output.get('intervened_source_sha256'):
                raise ValueError('Retained native candidate differs from its worker source receipt')
            expected=json.loads((folder/'source.json').read_text())
            normalized=normalize_patch(expected,patch,root=folder/'input') if patch is not None else None
            mesh_intervention=normalized is not None and normalized['field'] in {
                'geometry.vertices','geometry.uv','geometry.uv_atlas'}
            if mesh_intervention:
                from .diagnosis_interventions import canonical_intervention_source_hash
                verification_root=folder/'verification'/uuid.uuid4().hex
                independent=freeze_source(expected,folder/'input',verification_root)
                expected=independent['source']
                apply_intervention(expected,patch,root=verification_root)
                expected_hash=canonical_intervention_source_hash(expected,verification_root)
                actual_hash=canonical_intervention_source_hash(measured_source,output_dir/'input')
                if output.get('intervened_canonical_sha256')!=expected_hash or actual_hash!=expected_hash:
                    raise ValueError('Independent mesh probe changed an undeclared source field or dependency')
                atomic_json(verification_root/'candidate-source.json',expected)
                atomic_json(verification_root/'controller-verification.json',{
                    'expected_canonical_sha256':expected_hash,
                    'worker_output_hash':receipt['output_hash'],
                    'worker_run_path':receipt['run_path'],
                    'input_manifest':independent['manifest_path'],
                    'scope':'Independent application of the same admitted mesh operation on private retained inputs'})
            else:
                if patch is not None:apply_intervention(expected,patch)
                if output.get('intervened_source_sha256')!=digest(expected):
                    raise ValueError('Independent probe changed an undeclared source field')
            verify_retained(contract['source_manifest'])
            if source_basis(source,folder/'input')!=contract['retained_basis']:
                raise ValueError('Retained diagnostic input changed during the native probe')
            self._verify_result(output,receipt)
            return output,receipt
        # The worker has no access to predictor tables or acceptance targets.
        points=[{k:o[k] for k in ('id','entity_id','local_point')} for o in contract['observations']]
        path=Path(__file__).with_name('diagnosis_worker.py')
        output,receipt=ToolFactory(self.store)._run(path,{'source':str(folder/'source.json'),'patch':patch,'points':points},
                                                timeout=60,resources={'cpu':1,'ram_bytes':256000000})
        if output.get('source_sha256')!=file_sha256(folder/'source.json'):raise ValueError('Independent probe observed different source bytes')
        if contract.get('retained_source_sha256') and output['source_sha256']!=contract['retained_source_sha256']:
            raise ValueError('Retained diagnostic source changed during measurement')
        verify_retained(contract['source_manifest'])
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
            retained_source=json.loads((folder/'source.json').read_text())
            if (selected['intervention_sha256'] in {r['intervention_sha256'] for r in record['trials']} or
                    digest(normalize_patch(retained_source,selected['test']['patch'],root=folder/'input')) in self._attempted(retained_source,record,folder/'input')):
                raise ValueError('A completed nondiscriminating probe cannot be repeated as new evidence')
            test=selected['test'];basis=test.get('model_evidence')
            if basis and file_sha256(basis['path'])!=basis['sha256']:raise ValueError('Prediction model changed before execution')
            output,receipt=self._run_probe(folder,contract,test['patch'])
            observation=next(o for o in contract['observations'] if o['id']==test['measurement_id'])
            value=(output['values'][test['measurement_id']] if observation.get('kind')=='image_roi'
                   else output['points'][test['measurement_id']][test['axis']])
            compatible=[h for h,bounds in selected['prediction']['enclosures'].items() if bounds is None or bounds[0]<=value<=bounds[1]]
            unexplained=not any(h!='unknown-H' for h in compatible)
            trial={'id':uuid.uuid4().hex,'plan_id':identity,'intervention_sha256':selected['intervention_sha256'],
                   'experiment_sha256':digest(normalize_patch(retained_source,test['patch'],root=folder/'input')),
                   'patch':test['patch'],'observation':value,'compatible_hypotheses':compatible,
                   'unexplained':unexplained,'measurement':output,'actual_receipt':receipt}
            atomic_json(folder/(trial['id']+'.trial.json'),trial)
            record['trials'].append(trial);record['remaining_hypotheses']=compatible
            record['status']='requires_inquiry' if unexplained or compatible==plan['prior_hypotheses'] else 'ambiguity_retained'
            atomic_json(folder/'record.json',record);return {**trial,'status':record['status']}

    def _publish_repair(self,folder,record,result):
        atomic_json(folder/(result['id']+'.repair.json'),result)
        if not any(row['id']==result['id'] for row in record['repairs']):record['repairs'].append(result)
        record.pop('pending_repair',None)
        atomic_json(folder/'record.json',record)
        return result

    def _apply_prepared(self,folder,record,prepared):
        """Reconcile the source writer after interruption without a second edit."""
        result=copy.deepcopy(prepared['result']);self._verify_result(result['measurement'],result['actual_receipt'])
        operation=prepared['operation'];args=prepared['args'];self.store.refresh()
        try:
            if operation=='authoring.edit':
                # AuthoringSession persists the action and replays it before
                # checking the old checkpoint. It owns partial-commit recovery.
                application=self.service.call(operation,args)
                if application['checkpoint']['basis']!=source_basis(self.store.snapshot(),self.store.project_dir):
                    raise ValueError('Recovered authoring repair is no longer the current source')
                measured_meshes=result['measurement'].get('intervention_measurements', [])
                if measured_meshes:
                    actual_meshes=application.get('measurements', [])+application.get('uv_measurements', [])
                    def mesh_identities(rows):
                        return {(row['entity_id'],row.get('part_id')):
                                (row['before_sha256'],row['after_sha256']) for row in rows}
                    if (len(actual_meshes)!=len(measured_meshes) or
                            mesh_identities(actual_meshes)!=mesh_identities(measured_meshes)):
                        raise ValueError('Applied mesh bytes differ from the independently measured repair')
                    result['applied_intervention_meshes']=[{
                        'entity_id':row['entity_id'],'part_id':row.get('part_id'),
                        'before_sha256':row['before_sha256'],'after_sha256':row['after_sha256']}
                        for row in actual_meshes]
            elif source_basis(self.store.snapshot(),self.store.project_dir)==prepared['before_basis']:
                application=self.service.call(operation,args)
            elif source_basis(self.store.snapshot(),self.store.project_dir)==prepared['expected_after_basis']:
                current=self.store.snapshot();journal=self.store.project_dir/'history'/'journal.ndjson'
                matching=[]
                for line in journal.read_text().splitlines():
                    try:entry=json.loads(line)
                    except ValueError:continue
                    if entry.get('state_hash')==digest(current) and entry.get('action')==operation and entry.get('args')==prepared['store_args']:
                        matching.append(entry)
                if not matching:raise ValueError('Recovered source has no matching durable store transaction')
                application={'ok':True,'revision':current['revision'],'recovered':True,
                    'journal':str(journal),'transaction_id':matching[-1]['id'],'source_hash':digest(current)}
            else:
                raise ValueError('Current source differs from both sides of the prepared repair')
        except BaseException:
            self.store.refresh()
            if source_basis(self.store.snapshot(),self.store.project_dir)==prepared['before_basis']:
                record.pop('pending_repair',None);atomic_json(folder/'record.json',record)
            raise
        result.update(application=application,status='completed',applied=True,
                      applied_basis=source_basis(self.store.snapshot(),self.store.project_dir))
        return self._publish_repair(folder,record,result)

    def repair(self,request):
        folder,_,_=self._read(request['diagnosis_id'])
        with exclusive_file_lock(folder/'operation.lock'):
            folder,record,contract=self._read(request['diagnosis_id'])
            trial=self._trial(folder,record,request['trial_id'])
            if record.get('pending_repair'):
                pending=record['pending_repair'];prepared=json.loads((folder/pending['path']).read_text())
                if digest(prepared)!=pending['sha256']:raise ValueError('Prepared repair bytes changed')
                if prepared['request']!=request:raise ValueError('A prepared repair needs its exact retry request')
                return self._apply_prepared(folder,record,prepared)
            # An exact successful retry returns its retained receipt, but only
            # while the resulting current source is still the same candidate.
            if request.get('apply'):
                for prior in reversed(record['repairs']):
                    if (prior.get('applied') and prior['trial_id']==trial['id'] and
                            prior.get('authoring_request')==request.get('authoring') and
                            prior.get('applied_basis')==source_basis(self.store.snapshot(),self.store.project_dir)):
                        if json.loads((folder/(prior['id']+'.repair.json')).read_text())!=prior:
                            raise ValueError('Retained repair result changed')
                        self._verify_result(prior['measurement'],prior['actual_receipt'])
                        return {**prior,'idempotent':True}
            # Re-execute the intervention independently, measuring the entire
            # original observation universe, including neighbors and heldouts.
            output,receipt=self._run_probe(folder,contract,trial['patch']);checks=self._checks(contract,output)
            passed=all(c['passed'] for c in checks)
            result={'id':uuid.uuid4().hex,'status':'candidate' if passed else 'needs_repair','passed':passed,
                    'checks':checks,'trial_id':trial['id'],'actual_receipt':receipt,
                    'original_observation_universe_sha256':digest(contract['observations']),
                    'remaining_hypotheses':record['remaining_hypotheses'],'applied':False,
                    'measurement':output,
                    'scope':'entire prebound observation contract; other original domain obligations remain separate'}
            if request.get('apply'):
                if not passed:raise ValueError('A partial repair did not satisfy every original observation')
                self.store.refresh()
                if source_basis(self.store.snapshot(),self.store.project_dir)!=contract['original_current_basis']:
                    raise ValueError('Current scene differs from the diagnosis input; old sample repair cannot overwrite it')
                binding=request.get('authoring')
                if contract.get('authoring') and binding is None:
                    raise ValueError('This diagnosis belongs to an authoring checkpoint; apply through that session')
                source=self.store.snapshot();normalized=normalize_patch(source,trial['patch'],root=self.store.project_dir)
                writer=patch_operation(source,trial['patch'],root=self.store.project_dir)
                if binding is not None:
                    if not isinstance(binding,dict) or set(binding)!={'session_id','base_revision','expected_checkpoint','action_id'}:
                        raise ValueError('Repair authoring request needs exact checkpoint and action identity')
                    original={k:binding[k] for k in ('session_id','base_revision','expected_checkpoint')}
                    if contract.get('authoring') and original!=contract['authoring']:
                        raise ValueError('Repair names a different authoring checkpoint')
                    self._authoring_binding(original,contract['original_current_basis'])
                    fields=(writer['args'] if writer['operation']=='authoring.edit' else
                            {'patches':[{'target':normalized['target'],'patch':nested_patch(normalized['field'],normalized['value'])}]})
                    operation={'operation':'authoring.edit','args':{**binding,**fields}}
                else:
                    if writer['operation']=='authoring.edit':
                        raise ValueError('A mesh or UV repair requires its owning authoring checkpoint')
                    operation=writer
                    operation['args'].update(expected_revision=source['revision'],expected_basis=contract['original_current_basis']['fingerprint'])
                result['authoring_request']=copy.deepcopy(binding)
                # The owned authoring action prepares and commits its immutable
                # mesh once. Its action ledger owns crash recovery, so a mesh
                # repair never precomputes files in the live project here.
                expected_basis=None
                if writer['operation']!='authoring.edit':
                    expected=copy.deepcopy(source);apply_intervention(expected,trial['patch']);expected['revision']+=1
                    expected_basis=source_basis(expected,self.store.project_dir)
                prepared={'request':copy.deepcopy(request),'result':result,**operation,
                    'store_args':{k:v for k,v in operation['args'].items() if k not in {'expected_revision','expected_basis'}},
                    'before_basis':contract['original_current_basis'],
                    'expected_after_basis':expected_basis}
                path=result['id']+'.prepared.json';atomic_json(folder/path,prepared)
                record['pending_repair']={'path':path,'sha256':digest(prepared)};atomic_json(folder/'record.json',record)
                return self._apply_prepared(folder,record,prepared)
            return self._publish_repair(folder,record,result)

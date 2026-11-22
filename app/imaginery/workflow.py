"""Project-owned goal, evidence and repair lifecycle on the ordinary Studio path.

The source owns goals. Receipts are derived, content-bound observations, never a
second editable scene or a substitute for running a capability implementation.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import time

from .store import atomic_json, digest, validate_source
from .provenance import source_basis, file_sha256, verify_retained
from .file_lock import exclusive_file_lock

DEFAULT_CRITERIA = [
    {'id':'source.structure','kind':'structure','required':True},
    {'id':'source.dependencies','kind':'dependencies','required':True},
    {'id':'source.geometry','kind':'geometry','required':True},
]
KINDS = {'structure','dependencies','geometry','parts','views','temporal','operations',
         'likeness','recording','ncl','custom','convergence','surface','cps','verification','visual_observations'}
EFFECTS = {
    'geometry':{'geometry','uv','skin_binding','collider','lod','observation','render','export'},
    'material':{'material','observation','render','export'},
    'light':{'light','observation','render','export'},
    'camera':{'camera','observation','render'},
    'motion':{'motion','pose','collider','observation','render','export'},
    'assets':{'assets','geometry','material','observation','render','export'},
    'contract':{'acceptance'},
    'ncl':{'ncl'},
    'reference':{'reference','observation','acceptance'},
    'media':{'media','timing','observation','render','export'},
}


_OPERATION_LINEAGE = ContextVar('imaginery_internal_operation_lineage', default=None)


@contextmanager
def _owned_operation_lineage(owner, inferred):
    """Scope classification to a compiled task or verified portable origin.

    This authority is a Python call context, never a workflow request field.
    It binds the exact lists produced by the trusted caller and is reset even
    if ordinary configuration rejects the goal for another reason.
    """
    value = {'owner_required_operations': list(owner),
             'inferred_required_operations': list(inferred)}
    token = _OPERATION_LINEAGE.set(value)
    try:
        yield
    finally:
        _OPERATION_LINEAGE.reset(token)


def _retain_operation_lineage(current, supplied, goal, *, new_goal):
    authority = _OPERATION_LINEAGE.get()
    if authority is not None:
        if any(goal.get(name) != values for name, values in authority.items()):
            raise ValueError('Operation lineage differs from the actual internally owned plan or origin')
        return
    previous = {} if new_goal else current.get('goal', {})
    fields = ('owner_required_operations', 'inferred_required_operations')
    if not any(name in previous or name in supplied for name in fields):
        return  # Legacy obligations retain their conservative all-owner meaning.
    def operations(value):
        if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
            raise ValueError('Operation obligations and lineage must be lists of operation identities')
        return value
    required = operations(goal.get('required_operations', []))
    old_required = operations(previous.get('required_operations', []))
    old_owner = operations(previous.get('owner_required_operations', old_required))
    old_inferred = operations(previous.get('inferred_required_operations', []))
    declared_owner = operations(supplied.get('owner_required_operations', old_owner))
    if not set(old_owner) <= set(declared_owner):
        raise ValueError('Owner operation obligations cannot be reclassified as inferred within the active goal')
    if 'inferred_required_operations' in supplied:
        declared_inferred = operations(supplied['inferred_required_operations'])
        if set(declared_inferred) != set(old_inferred):
            raise ValueError('Inferred operation lineage is owned internally; a caller cannot classify new or changed inferred operations')
    added = [operation for operation in required if operation not in old_required]
    goal['owner_required_operations'] = list(dict.fromkeys(old_owner + declared_owner + added))
    goal['inferred_required_operations'] = list(old_inferred)


def observation_settings(goal):
    requested=goal.get('observation_settings',{})
    if not isinstance(requested,dict) or set(requested)-{'width','height','spp','batch_spp','denoise'}:
        raise ValueError('Observation settings must name explicit image dimensions, samples and denoising only')
    result={'width':256,'height':256,'spp':8,'batch_spp':4,'denoise':False,**requested}
    for name in ('width','height','spp','batch_spp'):
        maximum=16384 if name in {'width','height'} else 65536
        if type(result[name]) is not int or not 1<=result[name]<=maximum:
            raise ValueError('Observation '+name+' is outside the supported integer range')
    if type(result['denoise']) is not bool:raise ValueError('Observation denoise must be boolean')
    return result


def visual_requirements(goal):
    """Retain named visual obligations independently of implementation part IDs."""
    rows=goal.get('visual_requirements',[])
    if not isinstance(rows,list):raise ValueError('Visual requirements must be an array')
    ids=[]
    configured={view['id'] for view in goal.get('views',[])}
    for row in rows:
        if (not isinstance(row,dict) or set(row)-{'id','text','view_ids','source_ref'} or
                any(not isinstance(row.get(key),str) or not row[key].strip() for key in ('id','text','source_ref'))):
            raise ValueError('Each visual requirement needs its original ID, text, source_ref and observation views')
        views=row.get('view_ids')
        if (not isinstance(views,list) or not views or any(not isinstance(view,str) or not view for view in views)
                or len(set(views))!=len(views)):
            raise ValueError('Each visual requirement needs nonempty distinct observation view IDs')
        if configured and not set(views)<=configured:
            raise ValueError('Visual requirements name views outside the required observation plan')
        ids.append(row['id'])
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate visual requirement ID')
    return copy.deepcopy(rows)


def effect_report(before, after):
    changed=set()
    if before.get('entities') != after.get('entities') or before.get('geometry_requirements') != after.get('geometry_requirements'):
        changed.add('geometry')
    if before.get('materials') != after.get('materials'):
        changed.add('material')
        # A surface field consumed by geometry is a real cross-domain edge.
        bindings=[e for e in after.get('entities',[]) if e.get('params',{}).get('field_binding')]
        if bindings:
            for entity in bindings:
                binding=entity['params']['field_binding'];mid=binding.get('material_id',entity.get('material','default'))
                if before.get('materials',{}).get(mid,{}).get('fields') != after.get('materials',{}).get(mid,{}).get('fields'):
                    changed.add('geometry')
    if before.get('seed')!=after.get('seed'):changed.update({'geometry','material'})
    if before.get('actors')!=after.get('actors'):changed.update({'geometry','motion'})
    if before.get('reference_pipeline')!=after.get('reference_pipeline'):changed.add('reference')
    if before.get('media_assets')!=after.get('media_assets'):changed.add('media')
    for fields, domain in [(('lights','environment'),'light'),(('camera',),'camera'),
                           (('timeline',),'motion'),(('assets','references'),'assets')]:
        if any(before.get(k)!=after.get(k) for k in fields):changed.add(domain)
    bw,aw=before.get('workflow',{}),after.get('workflow',{})
    if {k:v for k,v in bw.items() if k!='ncl'} != {k:v for k,v in aw.items() if k!='ncl'}:
        changed.add('contract')
    if bw.get('ncl')!=aw.get('ncl'):changed.add('ncl')
    return {'changed_domains':sorted(changed),
            'invalidated_domains':sorted(set().union(*(EFFECTS[d] for d in changed)) if changed else set()),
            'basis':'actual source-field comparison; disk dependency bytes are checked at compute/publication'}


def configure(source, request):
    current=copy.deepcopy(source.get('workflow',{}))
    if type(request.get('new_goal',False)) is not bool:raise ValueError('new_goal must be boolean')
    supplied=request.get('goal',{})
    if not isinstance(supplied,dict):raise ValueError('Workflow goal must be an object')
    goal={} if request.get('new_goal') else copy.deepcopy(current.get('goal',{}));goal.update(copy.deepcopy(supplied))
    _retain_operation_lineage(current, supplied, goal, new_goal=request.get('new_goal', False))
    if 'intent' in goal and not isinstance(goal['intent'],str):raise ValueError('Intent must retain the user text')
    goal.setdefault('profile','generic')
    if request.get('new_goal') or not current.get('goal_id'):current['goal_id']=secrets.token_hex(16)
    if current.get('goal') and not request.get('new_goal'):
        old=current['goal']
        for key in ('intent','profile'):
            if key in old and goal.get(key)!=old[key]:raise ValueError('Changing the active goal '+key+' requires new_goal')
        if not set(old.get('required_parts',[]))<=set(goal.get('required_parts',[])):raise ValueError('Required goal parts cannot be removed within the active goal')
        if not set(old.get('required_operations',[]))<=set(goal.get('required_operations',[])):raise ValueError('Required goal operations cannot be removed within the active goal')
        old_owner=old.get('owner_required_operations',old.get('required_operations',[]))
        if not set(old_owner)<=set(goal.get('owner_required_operations',goal.get('required_operations',[]))):
            raise ValueError('Owner operation obligations cannot be reclassified as inferred within the active goal')
        if old.get('verification_loop') and goal.get('verification_loop')!=old['verification_loop']:
            raise ValueError('The active verification loop cannot be removed or rebound within the same goal')
        if old.get('verify_exported_artifacts') is True and goal.get('verify_exported_artifacts') is not True:
            raise ValueError('The active goal requires final consumer checks on the exact delivered artifact bytes')
        if 'observation_settings' in old and observation_settings(goal)!=observation_settings(old):
            raise ValueError('Changing required observation settings requires new_goal')
        old_views={v['id']:v for v in old.get('views',[])};new_views={v['id']:v for v in goal.get('views',[])}
        if any(new_views.get(key)!=value for key,value in old_views.items()):raise ValueError('Required goal views cannot be removed or changed within the active goal')
        old_visual={row['id']:row for row in visual_requirements(old)}
        new_visual={row['id']:row for row in visual_requirements(goal)}
        if any(new_visual.get(key)!=value for key,value in old_visual.items()):
            raise ValueError('Visual requirements cannot be removed or changed within the active goal')
    previous=current.get('criteria',[])
    by_id={c['id']:copy.deepcopy(c) for c in (DEFAULT_CRITERIA if request.get('new_goal') else DEFAULT_CRITERIA+previous)}
    for criterion in request.get('criteria',[]):
        old=by_id.get(criterion.get('id'))
        if old and old.get('required',True) and criterion!=old and not request.get('new_goal'):
            raise ValueError('A required criterion cannot be replaced or downgraded within the active goal')
        by_id[criterion['id']]=copy.deepcopy(criterion)
    criteria=list(by_id.values())
    for mandatory in DEFAULT_CRITERIA:
        existing=by_id[mandatory['id']]
        if existing.get('kind')!=mandatory['kind'] or existing.get('required',True) is not True:
            raise ValueError('Structural/dependency/geometry checks are native invariants')
    if goal.get('required_parts'):
        bound=next((c for c in criteria if c['id']=='goal.parts'),None)
        if bound:bound.update(kind='parts',required=True,parts=goal['required_parts'])
        else:criteria.append({'id':'goal.parts','kind':'parts','required':True,'parts':goal['required_parts']})
    if (goal.get('views') or goal['profile'] in {'asset','reference_asset','procedural_asset'}) and not any(c.get('kind')=='views' and c.get('required',True) for c in criteria):
        criteria.append({'id':'goal.views','kind':'views','required':True})
    if goal['profile']=='reference_asset' and not any(c.get('kind')=='likeness' and c.get('required',True) for c in criteria):
        criteria.append({'id':'goal.reference_fidelity','kind':'likeness','required':True})
    if goal.get('record_process') and not any(c.get('kind')=='recording' and c.get('required',True) for c in criteria):
        criteria.append({'id':'goal.recording','kind':'recording','required':True})
    if visual_requirements(goal):
        criteria=[row for row in criteria if row['id']!='goal.visual_requirements']
        criteria.append({'id':'goal.visual_requirements','kind':'visual_observations','required':True,
                         'requirements':visual_requirements(goal)})
    current.update(schema_version=1,goal=goal,criteria=criteria)
    current.setdefault('cps',{'activation':'inactive','host_mode':'INTERACTIVE_PULL_ONLY',
                              'semantic_judgment':'diagnostic_not_hard_oracle'})
    if request.get('cps') is not None:
        cps=copy.deepcopy(request['cps'])
        if current.get('cps',{}).get('kernel') and cps!=current['cps']:
            raise ValueError('Use cps.apply to revise versioned CPS state')
        if cps.get('host_mode','INTERACTIVE_PULL_ONLY') not in {'INTERACTIVE_PULL_ONLY','CONTINUOUS_OWNED_HOST'}:
            raise ValueError('Unknown host execution capability')
        current['cps']=cps
    validate_contract(current)
    return current


def validate_contract(workflow):
    if not workflow:return
    if not isinstance(workflow,dict) or workflow.get('schema_version')!=1:raise ValueError('Unsupported workflow schema')
    criteria=workflow.get('criteria',[])
    if not isinstance(criteria,list):raise ValueError('Workflow criteria must be an array')
    ids=[]
    for c in criteria:
        if not isinstance(c,dict) or not isinstance(c.get('id'),str) or not c['id']:
            raise ValueError('Each criterion needs a stable ID')
        ids.append(c['id'])
        if c.get('kind') not in KINDS:raise ValueError('Unknown criterion kind: '+str(c.get('kind')))
        if type(c.get('required',True)) is not bool:raise ValueError('Criterion required must be boolean')
        if c['kind']=='parts' and (not isinstance(c.get('parts'),list) or not c['parts'] or not all(isinstance(x,str) and x for x in c['parts'])):raise ValueError('Parts criterion needs nonempty stable part IDs')
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate criterion ID')
    by_id={c['id']:c for c in criteria}
    for item in DEFAULT_CRITERIA:
        if item['id'] not in by_id or by_id[item['id']].get('kind')!=item['kind'] or by_id[item['id']].get('required',True) is not True:raise ValueError('Workflow must retain native source invariants')
    repair=workflow.get('active_repair')
    if repair:
        if not isinstance(repair,dict) or not repair.get('allowed_targets') or type(repair.get('base_revision')) is not int:
            raise ValueError('Repair needs exact base revision and allowed targets')
        allowed=repair['allowed_targets'];protected=repair.get('protected_targets',[])
        if not isinstance(allowed,dict) or any(not isinstance(k,str) or not k or not isinstance(v,list) or not v or not all(isinstance(f,str) and f.strip('/') for f in v) for k,v in allowed.items()):raise ValueError('Repair allowed_targets must map target IDs to explicit fields')
        if not isinstance(protected,list) or any(not isinstance(x,str) or not x for x in protected) or set(protected)&set(allowed):raise ValueError('Protected repair targets must be distinct from allowed targets')
    goal=workflow.get('goal',{})
    if not isinstance(goal,dict) or not isinstance(goal.get('profile','generic'),str):raise ValueError('Workflow goal needs a profile')
    observation_settings(goal)
    operations=goal.get('required_operations',[])
    if not isinstance(operations,list) or not all(isinstance(item,str) and item for item in operations):raise ValueError('Required goal operations must be a list of operation identities')
    if 'owner_required_operations' in goal or 'inferred_required_operations' in goal:
        for name in ('owner_required_operations','inferred_required_operations'):
            values=goal.get(name)
            if not isinstance(values,list) or any(not isinstance(item,str) or not item for item in values) or len(set(values))!=len(values):
                raise ValueError('Operation lineage must retain unique owner and inferred operation lists')
        if set(operations)!=set(goal['owner_required_operations'])|set(goal['inferred_required_operations']):
            raise ValueError('Owner and inferred operation lineage must cover the exact required operation set')
    verification=goal.get('verification_loop')
    if verification is not None and (not isinstance(verification,dict) or
            set(verification)!={'loop_id','contract_hash'} or
            not all(isinstance(verification.get(k),str) and verification[k] for k in ('loop_id','contract_hash'))):
        raise ValueError('Verification requires one exact loop and original contract binding')
    view_ids=[]
    for view in goal.get('views',[]):
        if not isinstance(view.get('id'),str) or not view['id'] or not isinstance(view.get('camera'),dict):raise ValueError('View needs ID and camera')
        if 'time' in view and (isinstance(view['time'],bool) or not isinstance(view['time'],(float,int)) or not math.isfinite(view['time']) or view['time']<0):raise ValueError('View time must be finite and nonnegative')
        view_ids.append(view['id'])
    if len(view_ids)!=len(set(view_ids)):raise ValueError('Duplicate observation view ID')
    visual_requirements(goal)


def _leaf_changes(a,b,prefix=''):
    if isinstance(a,dict) and isinstance(b,dict):
        out=[]
        for k in set(a)|set(b):out.extend(_leaf_changes(a.get(k),b.get(k),prefix+'/'+str(k)))
        return out
    return [] if a==b else [prefix]


def check_repair_scope(before, after, action):
    repair=before.get('workflow',{}).get('active_repair')
    if not repair or action in {'repair.begin','repair.end','workflow.configure','cps.apply'}:return
    # A repair contract is tied to a specific starting revision. Each accepted
    # mutation advances expected_revision through the same transaction path.
    if before['revision']!=repair.get('expected_revision',repair['base_revision']):
        raise ValueError('Repair contract base is stale')
    allowed=repair['allowed_targets'];protected=repair.get('protected_targets',[])
    def targets(s):
        return {**{e['id']:e for e in s.get('entities',[])},
                **{l['id']:l for l in s.get('lights',[])},
                **{'material:'+k:v for k,v in s.get('materials',{}).items()},
                'camera':s.get('camera'),'environment':s.get('environment'),'timeline':s.get('timeline')}
    old,new=targets(before),targets(after)
    changes={k:_leaf_changes(old.get(k),new.get(k)) for k in set(old)|set(new) if old.get(k)!=new.get(k)}
    for target,paths in changes.items():
        if target in protected or target not in allowed:raise ValueError('Repair changed a protected/out-of-scope target: '+target)
        fields=allowed[target]
        if not isinstance(fields,list) or not fields:raise ValueError('Repair target needs explicit allowed fields')
        if not all(any(f=='*' or p==('/'+f.strip('/')) or p.startswith('/'+f.strip('/')+'/') for f in fields) for p in paths):
            raise ValueError('Repair changed an out-of-scope field: '+target)
    # Non-target source records cannot be silently replaced by a whole-source recipe.
    for key in set(before)|set(after):
        if key not in {'entities','lights','materials','camera','environment','timeline','revision','selection','recipes'} and before.get(key)!=after.get(key):
            raise ValueError('Repair changed a protected source record: '+key)
    after['workflow']['active_repair']['expected_revision']=before['revision']+1
    after['workflow']['active_repair']['last_applied_patch']={'base_revision':before['revision'],
        'targets':changes,'scope_verified':True,'method':'structural_diff'}


def standard_asset_views(source):
    """Seven deterministic bounding-sphere cameras, never a likeness oracle."""
    import itertools
    import numpy as np
    from .meshes import active_geometry_parts
    from .physics import scene_transforms
    transforms,visibility=scene_transforms(source);points=[]
    for entity in source.get('entities',[]):
        if not visibility[entity['id']]:continue
        bounds=entity.get('geometry',{}).get('bounds');params=entity.get('params',{})
        # Multipart meshes (including completed portraits) may retain bounds
        # only on their active parts. Frame those actual extents instead of
        # silently substituting the primitive one-metre fallback. Aggregate
        # bounds remain authoritative when the producer explicitly supplies
        # them; inactive part representations must not change the cameras.
        part_bounds=[]
        if bounds is None:
            parts=active_geometry_parts(entity)
            if parts and all(part.get('bounds') is not None for part in parts):
                part_bounds=[part['bounds'] for part in parts]
        if bounds is None and not part_bounds:
            kind=entity['kind']
            if kind=='sphere':extent=[params.get('radius',.5)]*3
            elif kind=='cylinder':extent=[params.get('radius',.5)]*2+[params.get('length',params.get('height',1))/2]
            elif kind=='disk':extent=[params.get('radius',.5)]*2+[0]
            else:
                size=list(params.get('size',[1,1,1]))
                if len(size)==2:size.append(0)
                extent=np.asarray(size,dtype=float)/2
            bounds=[-np.asarray(extent),np.asarray(extent)]
        transform=transforms[entity['id']]
        for bound in part_bounds or [bounds]:
            if isinstance(bound,dict):bound=[bound['min'],bound['max']]
            low,high=np.asarray(bound,dtype=float)
            if low.shape!=(3,) or high.shape!=(3,) or not np.isfinite([low,high]).all():raise ValueError('Invalid geometry bounds for observation cameras')
            corners=np.array(list(itertools.product(*zip(low,high))))
            points.append(corners@transform[:3,:3].T+transform[:3,3])
    if not points:return []
    points=np.concatenate(points);low,high=points.min(axis=0),points.max(axis=0);center=(low+high)/2
    radius=float(np.linalg.norm(high-low)/2);distance=max(radius/math.sin(math.radians(20)),.1)
    directions=[('front',[0,-1,.08]),('back',[0,1,.08]),('left',[-1,0,.08]),
                ('right',[1,0,.08]),('top',[0,-.05,1]),('bottom',[0,-.05,-1]),
                ('three_quarter',[1,-1,.35])]
    return [{'id':name,'camera':{'position':(center+np.asarray(v)/np.linalg.norm(v)*distance).tolist(),
                               'target':center.tolist(),'up':[0,0,1],'fov':45}}
            for name,v in directions]


class ProjectWorkflow:
    def __init__(self,store):
        self.store=store;self.folder=store.project_dir/'history'/'workflow';self.folder.mkdir(parents=True,exist_ok=True)
        key=self.folder/'receipt.key'
        with exclusive_file_lock(self.folder/'receipt-key.lock'):
            try:
                with key.open('xb') as stream:stream.write(secrets.token_bytes(32))
            except FileExistsError:pass
            self._key=key.read_bytes()
        if len(self._key)!=32:raise ValueError('Workflow receipt key is incomplete')
        from .operation_proofs import OperationProofs
        self.operations=OperationProofs(self)

    def _seal(self,path,record):
        value=copy.deepcopy(record);value['signature']=hmac.new(self._key,digest(record).encode(),hashlib.sha256).hexdigest();atomic_json(path,value)

    def _read_sealed(self,path):
        record=json.loads(Path(path).read_text(encoding='utf-8'));signature=record.pop('signature',None)
        expected=hmac.new(self._key,digest(record).encode(),hashlib.sha256).hexdigest()
        if not isinstance(signature,str) or not hmac.compare_digest(signature,expected):raise ValueError('Workflow receipt integrity failed')
        return record

    def criteria(self,source=None):
        source=self.store.source if source is None else source
        criteria=copy.deepcopy(source.get('workflow',{}).get('criteria',DEFAULT_CRITERIA))
        if source.get('workflow',{}).get('goal',{}).get('required_operations'):
            criteria=[c for c in criteria if c.get('id')!='goal.operations']
            criteria.append({'id':'goal.operations','kind':'operations','required':True})
        verification=source.get('workflow',{}).get('goal',{}).get('verification_loop')
        if verification:
            criteria=[c for c in criteria if c.get('id')!='goal.verification_loop']
            criteria.append({'id':'goal.verification_loop','kind':'verification','required':True,**verification})
        visual=visual_requirements(source.get('workflow',{}).get('goal',{}))
        if visual:
            criteria=[c for c in criteria if c.get('id')!='goal.visual_requirements']
            criteria.append({'id':'goal.visual_requirements','kind':'visual_observations','required':True,'requirements':visual})
        cps=source.get('workflow',{}).get('cps',{})
        if cps.get('activation')=='active':
            # Activation is a normal-route obligation. A caller cannot remove
            # it by forgetting to add a criterion or by overriding its ID.
            required=[{'id':'cps.output_contract','kind':'cps','required':True,'gate_id':'GATE-S9-CORE-CONTRACT'},
                      {'id':'cps.delivery','kind':'cps','required':True,'gate_id':'GATE-COMPLETION-DELIVERY'}]
            records=cps.get('kernel',{}).get('records',{}).get('OutputContract',[])
            contract=records[-1]['payload'] if records else {}
            bindings=contract.get('source_bindings',{});parts=[]
            for key in contract.get('required_ids',[]):
                bound=bindings.get(key,key);parts.extend(bound if isinstance(bound,list) else [bound])
            if parts:required.append({'id':'cps.required_parts','kind':'parts','required':True,'parts':sorted(set(parts))})
            overrides={item['id'] for item in required};criteria=[item for item in criteria if item['id'] not in overrides]+required
        return criteria

    def views(self,source=None,compiled=None):
        source=self.store.snapshot() if source is None else source
        goal=source.get('workflow',{}).get('goal',{})
        if goal.get('views'):return copy.deepcopy(goal['views'])
        if goal.get('profile') in {'asset','reference_asset','procedural_asset'}:
            if compiled is None:
                from .snapshot import prepare_snapshot
                compiled=prepare_snapshot(source,self.store.project_dir)
            return standard_asset_views(compiled)
        return []

    def _frame_evidence(self,views,source=None):
        from PIL import Image
        source=self.store.snapshot() if source is None else source
        goal=source.get('workflow',{}).get('goal',{})
        required_settings=observation_settings(goal) if 'observation_settings' in goal else None
        basis=source_basis(source,self.store.project_dir);matched={}
        for path in sorted((self.store.project_dir/'renders').glob('*/job.json')):
            try:
                job=json.loads(path.read_text(encoding='utf-8'))
                if job.get('status') not in {'completed','completed_stale'}:continue
                if job.get('input_basis',{}).get('content_fingerprint')!=basis['content_fingerprint']:continue
                hashes=job.get('output_artifacts',{})
                if not {'frame.png','frame.json','snapshot.json'}<=set(hashes):continue
                artifacts=[]
                for name,sha in hashes.items():
                    output=(path.parent/name).resolve()
                    if not output.is_relative_to(path.parent.resolve()) or not output.is_file() or file_sha256(output)!=sha:raise ValueError('Native observation artifact changed')
                    artifacts.append({'path':str(output),'sha256':sha})
                frame=json.loads((path.parent/'frame.json').read_text(encoding='utf-8'))
                if required_settings and any(frame.get('settings',{}).get(key)!=value for key,value in required_settings.items()):continue
                retained=json.loads((path.parent/'snapshot.json').read_text(encoding='utf-8'))
                actual=hashlib.sha256(json.dumps(retained,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
                if frame.get('status')!='completed' or frame.get('snapshot_sha256')!=actual:continue
                if frame.get('renderer',{}).get('backend') not in {'mitsuba','luxcore'}:continue
                retained_manifests=[]
                for names in (('retained_source_manifest','input_manifest'),('retained_compiled_manifest','compiled_manifest')):
                    manifest=next((job.get(key) for key in names if job.get(key)),None)
                    if manifest is None:raise ValueError('Native observation has no retained input closure')
                    verify_retained(manifest)
                    retained_manifests.append(manifest);artifacts.append({'path':str(manifest),'sha256':file_sha256(manifest)})
                camera=frame['camera'];image=path.parent/'frame.png'
                with Image.open(image) as im:
                    im.load()
                    if [im.width,im.height]!=[frame['width'],frame['height']]:continue
                for view in views:
                    explicit=view.get('time') is not None
                    expected_time=view['time'] if explicit else source.get('timeline',{}).get('time',0)
                    expected_evaluation=True if explicit else bool(source.get('timeline',{}).get('evaluate',False))
                    if expected_evaluation:
                        from .store import evaluate_timeline
                        expected=copy.deepcopy(evaluate_timeline(source,expected_time)['camera'])
                    else:expected=copy.deepcopy(source['camera'])
                    expected.update(view['camera'])
                    if any(digest(camera.get(key))!=digest(value) for key,value in expected.items()):continue
                    retained_timeline=retained.get('timeline',{})
                    if abs(retained_timeline.get('time',0)-expected_time)>.000001 or bool(retained_timeline.get('evaluate',False))!=expected_evaluation:continue
                    matched[view['id']]={'view_id':view['id'],'job_id':job['id'],'image':str(image),'sha256':hashes['frame.png'],
                        'camera':camera,'artifacts':artifacts,'retained_manifests':retained_manifests,
                        'timeline':{'time':expected_time,'evaluate':expected_evaluation},'producer':'native_render_worker',
                        'measurement':'actual retained native frame, camera and state verified; appearance not judged'}
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):continue
        return list(matched.values()),[view['id'] for view in views if view['id'] not in matched]

    def ensure_observations(self,manager,cancel_path=None):
        if cancel_path is not None and Path(cancel_path).exists():raise InterruptedError('Required observation capture cancelled')
        source=self.store.snapshot()
        if not any(c['kind']=='views' and c.get('required',True) for c in self.criteria(source)):return []
        views=self.views(source);_,missing=self._frame_evidence(views,source);completed=[]
        def cancelled():return cancel_path is not None and Path(cancel_path).exists()
        for view in views:
            if cancelled():raise InterruptedError('Required observation capture cancelled')
            if view['id'] not in missing:continue
            settings=observation_settings(source.get('workflow',{}).get('goal',{}))
            # A required view observes this authored checkpoint. Keep its
            # source basis intact; the render job retains and applies view
            # camera/pose overrides separately from the authored source.
            overrides={'camera_override':view['camera']}
            if view.get('time') is not None:
                overrides['timeline_override']={'time':view['time'],'evaluate':True}
            jid=manager.submit(source,self.store.project_dir,settings,**overrides)
            if cancel_path is None:job=manager.wait(jid,timeout=7200)
            else:
                while True:
                    if cancelled():
                        manager.cancel(jid);manager.wait(jid,timeout=60)
                        raise InterruptedError('Required observation capture cancelled')
                    try:job=manager.wait(jid,timeout=.25);break
                    except TimeoutError:continue
            if job.get('status') not in {'completed','completed_stale'}:raise RuntimeError('Required observation failed: '+view['id'])
            completed.append(job['id'])
        _,remaining=self._frame_evidence(views,source)
        if remaining:raise RuntimeError('Native observations do not satisfy the declared camera/state inputs: '+', '.join(remaining))
        return completed

    def _record_temporal(self,path,report,basis):
        """Accept only the built-in decoder's content-bound sequence witness."""
        media=report.get('media_validation',{})
        if media.get('status')!='passed' or report.get('source_hash')!=basis.get('source_hash'):raise ValueError('Video validation lacks matching retained source evidence')
        sha=file_sha256(path)
        if media.get('encoded_sha256')!=sha or report.get('sha256',sha)!=sha:raise ValueError('Video bytes differ from the verified encoded candidate')
        decoder=Path(media.get('decoder',''))
        if not decoder.is_file() or file_sha256(decoder)!=media.get('decoder_sha256'):raise ValueError('Video decoder implementation witness changed')
        count=media.get('decoded_frames');fps=media.get('fps');duration=media.get('duration_seconds')
        if type(count) is not int or count<1 or not isinstance(fps,(float,int)) or not math.isfinite(fps) or fps<=0:raise ValueError('Video validation has invalid decoded timing')
        if not isinstance(duration,(float,int)) or not math.isfinite(duration) or abs(duration-count/fps)>max(.001,.01/fps):raise ValueError('Video duration disagrees with decoded frames')
        frames=report.get('frames',[]);compared=media.get('frames',[])
        if report.get('frame_count')!=count or report.get('fps')!=fps or len(frames)!=count or len(compared)!=count:raise ValueError('Decoded video does not cover every retained source frame')
        start=report.get('source_start_seconds',0)
        if not isinstance(start,(float,int)) or not math.isfinite(start) or start<0:raise ValueError('Video source start must be finite and nonnegative')
        output=Path(report['output_path']);folder=Path(report.get('frame_directory',output.parent/(output.stem+'-frames')));artifacts=[];retained_manifests=[]
        for index,(row,comparison) in enumerate(zip(frames,compared)):
            if row.get('index')!=index or comparison.get('index')!=index or abs(row.get('time',math.inf)-(start+index/fps))>.000001:raise ValueError('Video sequence has a missing or reordered source-time sample')
            png=folder/('frame_'+str(index).zfill(6)+'.png')
            if not png.is_file() or file_sha256(png)!=row.get('sha256') or row['sha256']!=comparison.get('source_png_sha256'):raise ValueError('Video source-frame witness changed')
            metadata=Path(row['metadata']);frame=json.loads(metadata.read_text(encoding='utf-8'))
            if frame.get('status')!='completed' or frame.get('renderer',{}).get('backend') not in {'mitsuba','luxcore'}:raise ValueError('Video frame has no completed native producer')
            if row.get('retained_compiled_manifest'):
                manifest=row['retained_compiled_manifest'];verify_retained(manifest);retained_manifests.append(manifest)
                artifacts.append({'path':str(manifest),'sha256':file_sha256(manifest)})
            else:raise ValueError('Video frame has no retained compiled source closure')
            for sample in frame.get('motion_blur',{}).get('samples',[]):
                manifest=sample.get('retained_compiled_manifest')
                if not manifest:raise ValueError('Motion-blur sample has no retained compiled source closure')
                verify_retained(manifest);retained_manifests.append(manifest)
                sample_metadata=(metadata.parent/sample['metadata']).resolve()
                native_sample=json.loads(sample_metadata.read_text(encoding='utf-8'))
                if native_sample.get('status')!='completed' or native_sample.get('snapshot_sha256')!=sample.get('snapshot_sha256'):raise ValueError('Motion-blur sample provenance differs from its integrated frame')
                artifacts.extend([{'path':str(manifest),'sha256':file_sha256(manifest)},
                                  {'path':str(sample_metadata),'sha256':file_sha256(sample_metadata)}])
            artifacts.extend([{'path':str(png),'sha256':row['sha256']},{'path':str(metadata),'sha256':file_sha256(metadata)}])
        record={'schema_version':1,'provider':'encoded_video_integrity','basis':copy.deepcopy(basis),'artifact':{'path':str(path),'sha256':sha},
                'artifacts':artifacts,'retained_manifests':retained_manifests,'media':copy.deepcopy(media),'source_interval':[start,start+duration],
                'observed_source_times':[row['time'] for row in frames],'created_at':time.time(),
                'scope':'decoded frame count, timing, complete retained source sequence and encoding integrity; no flicker or motion-quality judgment'}
        receipt=self.folder/('temporal-'+sha[:24]+'.json');self._seal(receipt,record)
        return receipt,record

    @staticmethod
    def _verify_artifacts(record):
        for artifact in record.get('artifacts',[])+([record['artifact']] if record.get('artifact') else []):
            path=Path(artifact['path'])
            if not path.is_file() or file_sha256(path)!=artifact['sha256']:raise ValueError('Recorded evidence artifact changed')
        for manifest in record.get('retained_manifests',[]):verify_retained(manifest)

    def _recording_observation(self,recorder,session_id):
        state=recorder.status(session_id);folder=Path(state['manifest_path']).parent
        captures=recorder._captures(session_id);artifacts={}
        for path in (folder/'session.json',folder/'events.jsonl',folder/'captures.jsonl'):
            artifacts[str(path)]=file_sha256(path)
        events=[json.loads(line) for line in (folder/'events.jsonl').read_text().splitlines()]
        for event in events:
            if event.get('source_path'):artifacts[event['source_path']]=event['source_file_sha256']
        for capture in captures:artifacts[capture['path']]=capture['sha256']
        media=state['media'];artifacts[media['path']]=media['sha256']
        for frame in media['frame_mapping']:
            artifacts[str(folder/'encoded-frames'/('frame_%06d.png'%frame['frame']))]=captures[frame['capture_index']]['sha256']
        validation=media['validation']
        if validation.get('decoder') and validation.get('decoder_sha256'):artifacts[validation['decoder']]=validation['decoder_sha256']
        observation={'provider':'native_session_recording','session_id':session_id,
                     'artifacts':[{'path':path,'sha256':sha} for path,sha in sorted(artifacts.items())]}
        self._verify_artifacts(observation);return observation

    def _temporal_evidence(self,criterion,basis,artifact_sha256=None):
        if criterion.get('provider')!='encoded_video_integrity':return 'UNKNOWN',{'reason':'No qualified evaluator for the requested temporal property','available_provider':'encoded_video_integrity','scope':'encoding/timing only'}
        matches=[]
        for path in self.folder.glob('temporal-*.json'):
            try:
                record=self._read_sealed(path)
                if record['basis'].get('fingerprint')!=basis.get('fingerprint'):continue
                if artifact_sha256 is not None and record.get('artifact',{}).get('sha256')!=artifact_sha256:continue
                self._verify_artifacts(record);matches.append(record)
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):continue
        if not matches:return 'UNKNOWN',{'reason':'No current native decoder and source-sequence receipt'}
        record=max(matches,key=lambda item:item.get('created_at',0));media=record['media'];mismatches=[]
        if 'fps' in criterion and abs(float(criterion['fps'])-media['fps'])>.000001:mismatches.append('fps')
        if 'duration_seconds' in criterion and abs(float(criterion['duration_seconds'])-media['duration_seconds'])>max(.001,.5/media['fps']):mismatches.append('duration_seconds')
        if 'interval' in criterion:
            begin,end=criterion['interval'];observed=record['source_interval']
            if begin<observed[0] or end>observed[1]:mismatches.append('source_interval_coverage')
        return ('FAIL' if mismatches else 'PASS'),{'provider':'encoded_video_integrity','mismatches':mismatches,'observation':record}

    def evaluate(self,*,artifact_sha256=None,_candidate=None):
        self.store.refresh();source=self.store.snapshot();criteria=self.criteria(source);compiled=None;basis=None;results=[]
        for criterion in criteria:
            kind=criterion['kind'];outcome='UNKNOWN';measurement={}
            try:
                supported={'id','kind','required','label','description'}|{'parts':{'parts'},'temporal':{'provider','fps','duration_seconds','interval','observed_intervals'},
                    'custom':set(criterion),'likeness':set(criterion),'recording':set(criterion),'convergence':set(criterion),'surface':set(criterion),'cps':set(criterion),
                    'verification':{'loop_id','contract_hash'},'visual_observations':{'requirements'}}.get(kind,set())
                unsupported=set(criterion)-supported
                if unsupported:
                    measurement={'reason':'Evaluator does not implement these criterion parameters','unsupported_parameters':sorted(unsupported)}
                elif kind=='structure':
                    validate_source(source);outcome='PASS';measurement={'revision':source['revision'],'entities':len(source['entities'])}
                elif kind=='dependencies':
                    basis=source_basis(source,self.store.project_dir);outcome='PASS';measurement={'files':len(basis['assets']),'fingerprint':basis['fingerprint']}
                elif kind=='operations':
                    outcome,measurement=self.operations.evaluate(source)
                elif kind=='verification':
                    from .verification_loop import acceptance,active_loop_id
                    if active_loop_id()==criterion['loop_id'] and _candidate is None and artifact_sha256 is None:
                        outcome='PASS'
                        measurement={'provisional_for_loop':criterion['loop_id'],
                            'scope':'Other goal predicates checked inside their own loop; publication still requires completed loop evidence'}
                    else:
                        measurement=acceptance(self.store,criterion['loop_id'],criterion['contract_hash'])
                        outcome='PASS' if measurement.get('passed') is True else 'FAIL' if measurement.get('status') in {'needs_repair','invalid_evidence'} else 'UNKNOWN'
                        if outcome=='PASS' and _candidate and source.get('workflow',{}).get('goal',{}).get('verify_exported_artifacts'):
                            artifact=_candidate.get('artifact',{})
                            checked={item['sha256'] for item in measurement.get('verified_artifacts',[]) if item.get('sha256')}
                            if artifact.get('sha256') not in checked:
                                outcome='FAIL'
                                measurement={**measurement,'passed':False,'reason':'candidate_bytes_have_no_final_consumer_witness',
                                    'candidate_sha256':artifact.get('sha256'),'verified_artifact_count':len(checked)}
                elif kind in {'geometry','parts'}:
                    if compiled is None:
                        from .snapshot import prepare_snapshot
                        compiled=prepare_snapshot(source,self.store.project_dir)
                    if kind=='geometry':
                        status=compiled.get('geometry_requirements_status','unknown')
                        if isinstance(status,dict):status=status.get('status','unknown')
                        outcome={'pass':'PASS','passed':'PASS','fail':'FAIL','failed':'FAIL','unknown':'UNKNOWN','not_required':'PASS','not_requested':'PASS'}.get(str(status).lower(),'UNKNOWN')
                        measurement={'requirements_status':status,'diagnostics':compiled.get('geometry_diagnostics',[]),'scope':'structural and declared measurable geometry constraints; no likeness assertion'}
                    else:
                        from .meshes import active_geometry_parts
                        from .physics import scene_transforms
                        _,visible=scene_transforms(compiled);available={e['id'] for e in compiled['entities'] if visible[e['id']]}
                        for entity in compiled['entities']:
                            if visible[entity['id']]:available.update(part.get('id') for part in active_geometry_parts(entity) if part.get('id'))
                        missing=[item for item in criterion.get('parts',[]) if item not in available]
                        outcome='FAIL' if missing else 'PASS';measurement={'missing_parts':missing,'scope':'visible entity and active geometry-part IDs'}
                elif kind=='views':
                    views=self.views(source,compiled);records,missing=self._frame_evidence(views,source)
                    outcome='PASS' if views and not missing else 'UNKNOWN'
                    measurement={'required_views':[view['id'] for view in views],'missing_views':missing,'observations':records,'scope':'native camera/state coverage; not surface completeness or semantic appearance'}
                elif kind=='visual_observations':
                    from .production_review import inspect_review
                    if criterion.get('requirements')!=visual_requirements(source.get('workflow',{}).get('goal',{})):
                        measurement={'reason':'Visual criterion does not retain the complete original goal requirements'}
                        outcome='FAIL'
                    else:
                        measurement=inspect_review(self.store)
                        outcome='PASS' if measurement['blocker_count']==0 else 'FAIL'
                elif kind=='temporal':
                    basis=basis or source_basis(source,self.store.project_dir)
                    outcome,measurement=self._temporal_evidence(criterion,basis,artifact_sha256)
                    measurement['declared_intervals_ignored']=len(criterion.get('observed_intervals',[]))
                elif kind=='ncl':
                    from .narrative import validate_narrative
                    data=source.get('workflow',{}).get('ncl',{})
                    if data:measurement=validate_narrative(data,project_id=source['id']);outcome='PASS'
                    else:measurement={'reason':'No accepted narrative state exists','model_calls':0}
                elif kind in {'likeness','surface'}:
                    from .reference import evaluate_reference
                    # Workflow identity/obligation fields are not numerical
                    # reference thresholds. Preserve every actual evaluator
                    # option so unsupported thresholds still fail explicitly.
                    override={k:v for k,v in criterion.items() if k not in {'id','kind','required','label','description'}}
                    measurement=evaluate_reference(source,self.store.project_dir,override)
                    outcome=measurement.get('status','UNKNOWN')
                elif kind=='recording':
                    from .recording import RecordingSession
                    recorder=RecordingSession(self.store)
                    sid=criterion.get('session_id') or recorder._active_id()
                    if sid:
                        measurement=recorder.verify(sid,required_provider=criterion.get('provider'),required_source_id=source['id'],
                            minimum_revision=max(source['revision'],criterion.get('minimum_revision',source['revision'])),
                            required_content_fingerprint=source_basis(source,self.store.project_dir)['content_fingerprint'])
                        outcome='PASS' if measurement.get('passed') or measurement.get('status') in {'PASS','passed','completed'} else 'FAIL'
                        if outcome=='PASS':measurement['observation']=self._recording_observation(recorder,sid)
                    else:measurement={'reason':'Recording has not been started for this goal'}
                elif kind=='convergence':
                    from .convergence import ConvergenceRunner
                    if criterion.get('run_id'):
                        measurement=ConvergenceRunner(self.store).verify(criterion['run_id'])
                        outcome=measurement.get('status','UNKNOWN')
                    else:measurement={'reason':'Convergence run has not yet been produced'}
                elif kind=='cps':
                    from .cps import validate_kernel,check_gate,evidence_basis
                    cps=source.get('workflow',{}).get('cps',{});validate_kernel(cps)
                    session=cps.get('kernel',{});gate=criterion.get('gate_id','GATE-S10-RENDER');observation=None
                    if gate=='GATE-COMPLETION-DELIVERY' and cps.get('activation')=='active':
                        basis=basis or source_basis(source,self.store.project_dir)
                        if _candidate is not None:
                            from .cps import candidate_delivery
                            observation=candidate_delivery(cps,source,self.store.project_dir,_candidate['artifact'],_candidate['kind'])
                            observation['basis']=copy.deepcopy(basis)
                        else:
                            # Only a native publication witness binds output
                            # bytes to a source. A host-authored PASS or an
                            # arbitrary existing file cannot certify export.
                            matches=[]
                            for path in self.folder.glob('cps-delivery-*.json'):
                                try:
                                    record=self._read_sealed(path)
                                    if record.get('basis',{}).get('fingerprint')!=basis['fingerprint'] or record.get('session_hash')!=digest(session):continue
                                    self._verify_artifacts(record);matches.append(record)
                                except (OSError,ValueError,KeyError,TypeError,RuntimeError):continue
                            if matches:observation=max(matches,key=lambda row:row.get('created_at',0))
                        decision=observation['decision'] if observation else {}
                    else:decision=check_gate(session,gate,evidence_basis(source,self.store.project_dir)) if session else {}
                    outcome='PASS' if decision.get('status') in {'PASS','PASS_WITH_ASSURANCE_LIMIT'} else 'FAIL' if decision.get('status')=='FAIL' else 'UNKNOWN'
                    measurement={'decision':decision,'semantic_readiness':'M0','scope':'kernel mechanical enforcement, diagnostic semantic judgment'}
                    if observation:measurement['observation']=observation
                    elif gate=='GATE-COMPLETION-DELIVERY':measurement['reason']='No current native artifact delivery witness'
                else:measurement={'reason':'Missing qualified evaluator','required_provider':criterion.get('provider',criterion['id'])}
            except Exception as exc:outcome='FAIL';measurement={'error':type(exc).__name__,'message':str(exc)}
            results.append({'id':criterion['id'],'kind':kind,'required':criterion.get('required',True),'criterion_hash':digest(criterion),'outcome':outcome,'measurement':measurement})
        try:basis=basis or source_basis(source,self.store.project_dir)
        except Exception as exc:basis={'source_hash':digest(source),'fingerprint':None,'error':str(exc)}
        required=[result for result in results if result['required']]
        status='accepted' if required and all(result['outcome']=='PASS' for result in required) else 'needs_repair' if any(result['outcome']=='FAIL' for result in required) else 'incomplete'
        report={'schema_version':1,'project_id':source['id'],'revision':source['revision'],'basis':basis,'criteria':results,
                'contract_hash':digest(criteria),'status':status,'scope':'registered measured checks only','created_at':time.time()}
        provisional=[r['measurement']['provisional_for_loop'] for r in results if r['measurement'].get('provisional_for_loop')]
        if provisional:report['provisional_for_loop']=provisional
        self.store.refresh()
        try:current=source_basis(self.store.snapshot(),self.store.project_dir)
        except Exception:current={}
        if basis.get('fingerprint') and current.get('fingerprint')!=basis['fingerprint']:report.update(status='pending',reason='inputs_changed_during_evaluation')
        self._seal(self.folder/'latest.json',report)
        return report

    def status(self):
        self.store.refresh();path=self.folder/'latest.json'
        if not path.exists():return {'status':'pending','criteria':self.criteria(),'revision':self.store.source['revision']}
        try:record=self._read_sealed(path)
        except (OSError,ValueError,TypeError):return {'status':'invalid_evidence','reason':'receipt_integrity'}
        verification=self.store.source.get('workflow',{}).get('goal',{}).get('verification_loop')
        if verification:
            from .verification_loop import acceptance,active_loop_id
            if active_loop_id()!=verification['loop_id']:
                current_loop=acceptance(self.store,verification['loop_id'],verification['contract_hash'])
                if not current_loop.get('passed'):
                    return {'status':'pending','reason':'verification_loop_not_currently_complete','verification':current_loop}
                if record.get('provisional_for_loop'):return self.evaluate()
        try:current=source_basis(self.store.snapshot(),self.store.project_dir)
        except Exception as exc:return {'status':'incomplete','reason':str(exc)}
        if record['basis'].get('fingerprint')!=current['fingerprint'] or record['contract_hash']!=digest(self.criteria()):
            return {'status':'pending','reason':'source_assets_implementation_or_contract_changed','previous_revision':record['revision'],'revision':self.store.source['revision'],'criteria':self.criteria()}
        try:
            if self.store.source.get('workflow',{}).get('goal',{}).get('required_operations'):
                outcome,measurement=self.operations.evaluate(self.store.snapshot(),preflight=False)
                if outcome!='PASS':return {'status':'pending','reason':'required_operation_evidence_changed','operations':measurement}
            for result in record['criteria']:
                measurement=result['measurement']
                for observation in measurement.get('observations',[]):self._verify_artifacts(observation)
                if measurement.get('observation'):self._verify_artifacts(measurement['observation'])
        except (OSError,ValueError,KeyError,RuntimeError):return {'status':'pending','reason':'observed_artifact_changed'}
        return record

    def finalize(self,artifact,kind,*,observed_validation,input_basis=None,publish_to=None,cancel_path=None):
        """Publish a verified candidate only against its captured current basis."""
        path=Path(artifact).resolve()
        if not path.is_file():raise FileNotFoundError(path)
        if not isinstance(observed_validation,dict) or not observed_validation:raise ValueError('Finalization requires a producer validation receipt')
        if observed_validation.get('status') in {'failed','validation_failed','cancelled'}:raise ValueError('Producer did not validate the candidate')
        expected=observed_validation.get('sha256',observed_validation.get('encoded_sha256'))
        actual=file_sha256(path)
        if expected is not None and expected!=actual:raise ValueError('Candidate bytes differ from producer validation')
        if kind=='glb':
            from .assets import _read_gltf
            _read_gltf(path)
        elif kind=='project':
            import zipfile
            with zipfile.ZipFile(path) as package:
                if package.testzip() is not None or 'project.json' not in package.namelist():raise ValueError('Project package failed its retained source/CRC check')
        temporal=None
        with self.store.lock,exclusive_file_lock(self.store.project_dir/'history'/'transaction.lock'):
            self.store.refresh()
            try:current=source_basis(self.store.snapshot(),self.store.project_dir)
            except Exception as exc:current={'fingerprint':None,'error':str(exc)}
            stale=input_basis is None or input_basis.get('fingerprint')!=current['fingerprint']
            if kind=='video':
                media=observed_validation.get('media_validation',{})
                if media.get('encoded_sha256')!=actual:raise ValueError('Video candidate has no matching native decoder witness')
                if not stale:temporal=self._record_temporal(path,observed_validation,input_basis)
            candidate=None if stale else {'kind':kind,'artifact':{'path':str(path),'sha256':actual}}
            operation=self.operations.native(kind,path,actual,input_basis,observed_validation) if not stale else None
            report=self.evaluate(artifact_sha256=actual if kind=='video' else None,_candidate=candidate)
            try:fresh=source_basis(self.store.snapshot(),self.store.project_dir)
            except Exception as exc:fresh={'fingerprint':None,'error':str(exc)}
            stale=stale or input_basis.get('fingerprint')!=fresh['fingerprint'] if input_basis is not None else True
            completed=not stale and report['status']=='accepted'
            if cancel_path is not None and Path(cancel_path).exists():raise InterruptedError('Publication cancelled before final commit')
            if file_sha256(path)!=actual:raise ValueError('Candidate changed during acceptance evaluation')
            if completed and publish_to is not None:
                destination=Path(publish_to).resolve();destination.parent.mkdir(parents=True,exist_ok=True)
                if path!=destination:
                    if self.store.source.get('workflow',{}).get('goal',{}).get('verification_loop'):
                        # Final consumer receipts retain this immutable candidate
                        # path. Publishing must not remove their observed bytes.
                        import shutil
                        pending=destination.with_name(destination.name+'.'+secrets.token_hex(8)+'.pending')
                        try:
                            shutil.copyfile(path,pending)
                            if file_sha256(pending)!=actual:raise ValueError('Publication copy differs from the inspected candidate')
                            os.replace(pending,destination)
                        finally:
                            pending.unlink(missing_ok=True)
                    else:os.replace(path,destination)
                path=destination
                if temporal:
                    receipt,observation=temporal;observation['artifact']['path']=str(path);self._seal(receipt,observation)
                for result in report['criteria']:
                    recorded=result['measurement'].get('observation')
                    if recorded and recorded.get('artifact',{}).get('sha256')==actual:recorded['artifact']['path']=str(path)
                    for observation in result['measurement'].get('observations',[]):
                        for artifact in observation.get('artifacts',[]):
                            if artifact.get('sha256')==actual:artifact['path']=str(path)
                self.operations.relocate_native(operation,path)
                self._seal(self.folder/'latest.json',report)
            if completed:
                for result in report['criteria']:
                    observation=result['measurement'].get('observation')
                    if observation and observation.get('provider')=='native_cps_delivery':
                        observation['created_at']=time.time()
                        self._seal(self.folder/('cps-delivery-'+actual[:24]+'.json'),observation)
                self._seal(self.folder/'latest.json',report)
                self.operations.record('workflow.check',{},report)
            acceptance=copy.deepcopy(report)
            if stale:acceptance.update(status='stale',reason='candidate_source_basis_does_not_match_current_project',evaluated_current_status=report['status'])
            artifact_receipt={'kind':kind,'path':str(path),'sha256':actual,'bytes':path.stat().st_size,'validation':copy.deepcopy(observed_validation),
                'basis':copy.deepcopy(input_basis),'current_basis':fresh,'contract_hash':report['contract_hash'],'status':'completed' if completed else 'candidate',
                'stale':stale,'reason':'input_basis_changed_or_missing' if stale else None,'acceptance':acceptance}
            self._seal(path.with_name(path.name+'.receipt.json'),artifact_receipt)
            return artifact_receipt

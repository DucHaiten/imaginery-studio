"""Typed capability resolution, executable dependency plans and tool reuse.

The project remains the only authored scene. The ledger below is derived work
state. Missing bodies create explicit host work, which the connected coding host
can fulfill through Factory, with execution witnesses before ordinary reuse.
"""
from __future__ import annotations
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from .store import atomic_json,digest
from .provenance import file_sha256,source_basis
from .file_lock import exclusive_file_lock

SCHEMA='imaginery.capabilities/1'

def builtin_specs():
    groups={
      'reference':('reference','reference', ['configure','calibrate','fit','evaluate','segment','match']),
      'depth':('reference','reference',['import','estimate']),
      'reconstruction':('reference','reference',['triangulate','visual_hull','from_images','from_video','portrait']),
      'geometry':('geometry_v050','geometry',['simplify','repair','uv','intersections','field','refine','contact','clearance']),
      'convergence':('convergence','render',['run','status','cancel','resume']),
      'recording':('recording','recording',['start','stop','status','verify']),
      'world':('enginehost','world',['create','step','state','save','load','action','navigate','snapshot','close','interact','connect']),
      'actor':('actors','actor',['rig','skin','pose','ik','retarget','gait','motion_from_video']),
      'media':('media_tools','media',['vector','atlas','particles','audio','speech','align','features','transcribe','forced_align']),
      'material':('inverse_material','inverse-render',['fit','fit_status','fit_cancel','fit_resume','fit_apply','fit_verify']),
      'library':('semantic_assets','semantic-library',['capture','query','list','instantiate','verify']),
      'space':('space_tools','space',['generate','from_floorplan','edit','validate']),
      'session':('session_modes','view-play',['mode','input','state','snapshot']),
    }
    out=[]
    for prefix,(module,domain,operations) in groups.items():
        path=Path(__file__).parent/(module+'.py')
        for op in operations:
            out.append({'id':prefix+'.'+op,'version':'0.5.0','command':prefix+'.'+op,'module':module,
              'domain':domain,'input_type':'object','output_type':'object','units':'m','frame':'Z_UP',
              'implementation_path':str(path),'implementation_hash':file_sha256(path) if path.is_file() else None,
              'state':'BODY_IMPLEMENTED' if path.is_file() else 'DESIGN_ONLY','cost':1,
              'scope':'see command schema and per-invocation measurements','kind':'builtin'})
    return out

def validate_plan(steps):
    if not isinstance(steps,list) or not steps:raise ValueError('An executable plan needs steps')
    ids=[s.get('id') for s in steps]
    if any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)):raise ValueError('Plan needs unique stable step IDs')
    by_id={s['id']:s for s in steps};active=set();done=set()
    def visit(key):
        if key in active:raise ValueError('Plan dependency cycle: '+key)
        if key in done:return
        if key not in by_id:raise ValueError('Missing plan predecessor: '+key)
        active.add(key)
        for dep in by_id[key].get('depends_on',[]):visit(dep)
        active.remove(key);done.add(key)
    for key in ids:visit(key)
    for s in steps:
        if not isinstance(s.get('operation'),str) or not s['operation']:raise ValueError('Every work item needs a typed operation')
        if type(s.get('required',True)) is not bool:raise ValueError('Required flag must be boolean')
    return by_id

def _resolve_values(value,results):
    if isinstance(value,dict) and set(value)=={'$result'}:
        parts=value['$result'].split('.');out=results[parts[0]]
        for part in parts[1:]:out=out[int(part)] if isinstance(out,list) else out[part]
        return copy.deepcopy(out)
    if isinstance(value,dict):return {k:_resolve_values(v,results) for k,v in value.items()}
    if isinstance(value,list):return [_resolve_values(v,results) for v in value]
    return value

def _native_operations():
    from .store import COMMANDS
    from .service import EXTRA_TOOLS
    return set(COMMANDS)|set(EXTRA_TOOLS)

def _check_result(value,check):
    path=check.get('path','');target=value
    for part in path.split('.') if path else []:target=target[int(part)] if isinstance(target,list) else target[part]
    if 'equals' in check:return target==check['equals']
    if 'max' in check and not float(target)<=check['max']:return False
    if 'min' in check and not float(target)>=check['min']:return False
    if check.get('finite'):
        import numpy as np
        if not np.isfinite(target).all():return False
    if 'shape' in check:
        import numpy as np
        if list(np.shape(target))!=check['shape']:return False
    if check.get('file') and not Path(target).is_file():return False
    return True

class CapabilityRegistry:
    def __init__(self,store):
        self.store=store;self.folder=store.project_dir/'history'/'capabilities';self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'registry.json'

    def records(self):
        local=json.loads(self.path.read_text()) if self.path.exists() else {'generation':0,'providers':{}}
        return local

    def list(self):
        local=self.records();providers=builtin_specs()+list(local['providers'].values())
        return {'schema':SCHEMA,'generation':local['generation'],'providers':providers,
                'query_basis':digest([(p['id'],p.get('implementation_hash'),p.get('state')) for p in providers])}

    def resolve(self,need):
        available=self.list();matches=[];rejected=[]
        operation=need['operation']
        for p in available['providers']:
            if p['id']!=operation:continue
            mismatch=[k for k in ('units','frame','input_type','output_type') if k in need and p.get(k)!=need[k]]
            if p['state']=='DESIGN_ONLY':mismatch.append('implementation')
            if p.get('kind')=='factory' and p.get('state') not in {'SCOPED_ROUTABLE_PENDING_REUSE','QUALIFIED_NORMAL_REUSE'}:mismatch.append('qualification')
            (rejected if mismatch else matches).append({**p,'mismatch':mismatch})
        if not matches and not rejected and operation in _native_operations() and not operation.startswith(('capability.','factory.','task.')):
            matches=[{'id':operation,'command':operation,'kind':'native','cost':1,'state':'BODY_IMPLEMENTED'}]
        matches.sort(key=lambda p:(p.get('cost',1),p['id']))
        result={'need':copy.deepcopy(need),'provider':matches[0] if matches else None,'rejected':rejected,
                'query_basis':available['query_basis'],'status':'resolved' if matches else 'requires_implementation'}
        atomic_json(self.folder/('lookup-'+digest(need)[:16]+'.json'),result)
        return result

    def register(self,provider):
        if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]+',provider.get('id','')):raise ValueError('Invalid provider ID')
        with exclusive_file_lock(self.folder/'registry.lock'):
            r=self.records();old=r['providers'].get(provider['id'])
            if old and provider.get('expected_hash')!=old.get('implementation_hash'):raise ValueError('Factory replacement needs exact predecessor implementation')
            r['providers'][provider['id']]=copy.deepcopy(provider);r['generation']+=1;atomic_json(self.path,r)
        return provider

class ToolFactory:
    def __init__(self,store):
        self.store=store;self.registry=CapabilityRegistry(store);self.folder=store.project_dir/'recipes'/'factory';self.folder.mkdir(parents=True,exist_ok=True)

    def _run(self,path,arguments,timeout=60):
        run=self.folder/'runs'/uuid.uuid4().hex;run.mkdir(parents=True)
        atomic_json(run/'input.json',arguments)
        command=[sys.executable,'-m','imaginery.factory_worker',str(path),str(run/'input.json'),str(run/'output.json')]
        env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(x) for x in sys.path if x)
        started=time.perf_counter()
        process=subprocess.run(command,capture_output=True,text=True,env=env,timeout=float(timeout),cwd=run)
        (run/'stdout.txt').write_text(process.stdout);(run/'stderr.txt').write_text(process.stderr)
        if process.returncode or not (run/'output.json').is_file():raise RuntimeError('Factory body failed: '+process.stderr[-2000:])
        result=json.loads((run/'output.json').read_text());elapsed=time.perf_counter()-started
        receipt={'input_hash':digest(arguments),'output_hash':digest(result),'body_hash':file_sha256(path),
                 'elapsed_seconds':elapsed,'process_exit_code':process.returncode,'run_path':str(run)}
        atomic_json(run/'receipt.json',receipt);return result,receipt

    def build(self,request):
        spec=request['spec'];code=request['code'];cases=request.get('qualification_cases',[])
        if not isinstance(code,str) or not code.strip():raise ValueError('Factory requires an actual implementation body')
        if len(cases)<2 or len({digest(c.get('input')) for c in cases})<2:raise ValueError('Qualification requires at least two distinct inputs')
        if not all(c.get('checks') for c in cases):raise ValueError('Qualification must measure outputs')
        path=self.folder/(digest(code)+'.py');path.write_text(code,encoding='utf-8')
        compile(code,str(path),'exec')
        witnesses=[]
        for c in cases:
            value,receipt=self._run(path,c['input'],request.get('timeout',60))
            checks=[_check_result(value,x) for x in c['checks']]
            if not all(checks):raise ValueError('Factory output violates qualification predicates')
            witnesses.append({**receipt,'checks':c['checks'],'passed':checks})
        record={**copy.deepcopy(spec),'kind':'factory','path':str(path.relative_to(self.store.project_dir)),
                'implementation_hash':file_sha256(path),'state':'SCOPED_ROUTABLE_PENDING_REUSE',
                'qualification':witnesses,'uses':[],'cost':max(x['elapsed_seconds'] for x in witnesses),
                'input_type':spec.get('input_type','object'),'output_type':spec.get('output_type','object'),
                'units':spec.get('units','m'),'frame':spec.get('frame','Z_UP')}
        if request.get('expected_hash'):record['expected_hash']=request['expected_hash']
        self.registry.register(record)
        return {'provider':record,'body_qualified':True,'normal_reuse_pending':True}

    def invoke(self,provider,arguments):
        path=self.store.resolve(provider['path'])
        if file_sha256(path)!=provider['implementation_hash']:raise ValueError('Factory body changed since qualification')
        value,receipt=self._run(path,arguments,provider.get('timeout',60))
        if provider.get('output_checks') and not all(_check_result(value,x) for x in provider['output_checks']):raise ValueError('Factory normal-route output predicate failed')
        if receipt['input_hash'] in {x['input_hash'] for x in provider['qualification']}:
            receipt['reuse_kind']='qualification_input_repeated'
        else:receipt['reuse_kind']='independent_normal_route'
        with exclusive_file_lock(self.registry.folder/'registry.lock'):
            r=self.registry.records();current=r['providers'][provider['id']]
            if current['implementation_hash']!=provider['implementation_hash']:raise ValueError('Provider changed during execution')
            current['uses'].append(receipt)
            independent={x['input_hash'] for x in current['uses'] if x.get('reuse_kind')=='independent_normal_route'}
            if len(independent)>=2:current['state']='QUALIFIED_NORMAL_REUSE'
            atomic_json(self.registry.path,r)
        return {'output':value,'receipt':receipt,'provider_state':current['state']}

class TaskDriver:
    def __init__(self,service):
        self.service=service;self.store=service.store;self.registry=CapabilityRegistry(self.store)
        self.folder=self.store.project_dir/'history'/'tasks';self.folder.mkdir(parents=True,exist_ok=True)

    def create(self,request):
        intent=request.get('intent') or self.store.source.get('workflow',{}).get('goal',{}).get('intent')
        if not isinstance(intent,str) or not intent.strip():raise ValueError('Task needs the original goal text')
        steps=copy.deepcopy(request.get('steps',[]))
        # Profiles expand obligations before registry lookup. Availability cannot
        # delete a requested producer, including unbuilt rooms or actor parts.
        if not steps:
            profile=request.get('profile','reference' if request.get('images') else 'asset')
            if profile=='reference':
                steps=[{'id':'reconstruct','operation':'reconstruction.from_images','args':{'images':request.get('images',[]),'target_id':request.get('target_id','reference_asset'),'scale':request.get('scale')},'depends_on':[]},
                       {'id':'evaluate','operation':'reference.evaluate','args':{},'depends_on':['reconstruct']},
                       {'id':'validate','operation':'workflow.check','args':{},'depends_on':['evaluate']}]
            elif request.get('operation'):steps=[{'id':'produce','operation':request['operation'],'args':request.get('args',{}),'depends_on':[]}]
            else:raise ValueError('Host must provide executable steps for this goal; required work is not inferred from available inventory')
        validate_plan(steps)
        goal={'intent':intent,'required_operations':[s['operation'] for s in steps if s.get('required',True)]}
        if request.get('profile')=='reference' or request.get('images'):goal['profile']='reference_asset'
        self.service.call('workflow.configure',{'goal':goal})
        now=time.time();tid=uuid.uuid4().hex
        plan={'schema_version':1,'id':tid,'project_id':self.store.source['id'],'intent':intent,'steps':steps,
          'created_at':now,'status':'ready','results':{},'items':{s['id']:{'status':'pending','created_at':now,'attempts':[]} for s in steps},
          'original_requirements':goal['required_operations'],'source_basis':source_basis(self.store.snapshot(),self.store.project_dir),
          'host_mode':request.get('host_mode','INTERACTIVE_PULL_ONLY')}
        atomic_json(self.folder/(tid+'.json'),plan);return plan

    def read(self,tid):
        if not re.fullmatch('[a-f0-9]{32}',tid):raise ValueError('Invalid task ID')
        p=self.folder/(tid+'.json');plan=json.loads(p.read_text())
        if plan['project_id']!=self.store.source['id']:raise ValueError('Task belongs to another project')
        return plan

    def run(self,request):
        tid=request['task_id'];path=self.folder/(tid+'.json');cancel=path.with_suffix('.cancel')
        with exclusive_file_lock(self.folder/(tid+'.lock')):
            p=self.read(tid)
            if request.get('resume'):cancel.unlink(missing_ok=True)
            p['status']='running';atomic_json(path,p)
            count=0;limit=request.get('max_steps');started=time.perf_counter()
            while True:
                if cancel.exists():p['status']='cancelled';break
                eligible=[s for s in p['steps'] if p['items'][s['id']]['status'] in {'pending','requires_implementation','failed'} and all(p['items'][d]['status']=='completed' for d in s.get('depends_on',[]))]
                if not eligible:break
                # Oldest feasible work first; a new cheap item cannot starve it.
                eligible.sort(key=lambda s:(p['items'][s['id']]['created_at'],s['id']))
                progress=False
                for step in eligible:
                    item=p['items'][step['id']];need={'operation':step['operation'],**step.get('need',{})}
                    resolved=self.registry.resolve(need);item['resolution']=resolved
                    if not resolved['provider']:
                        item['status']='requires_implementation';item['factory_request']={'need':need,'input':step.get('args',{}),'required':step.get('required',True),'acceptance':step.get('checks',[]),'intent':p['intent']};continue
                    args=_resolve_values(step.get('args',{}),p['results']);before=source_basis(self.store.snapshot(),self.store.project_dir)
                    t=time.perf_counter()
                    try:
                        provider=resolved['provider']
                        if provider['kind']=='factory':result=ToolFactory(self.store).invoke(provider,args)
                        else:result=self.service.call(provider.get('command',provider['id']),args)
                        if step.get('checks') and not all(_check_result(result,c) for c in step['checks']):raise ValueError('Task output failed declared acceptance predicates')
                        if isinstance(result,dict) and result.get('status') in {'failed','cancelled','error'}:raise RuntimeError('Producer did not complete: '+str(result))
                        p['results'][step['id']]=result;item['status']='completed'
                        item['attempts'].append({'input_basis':before,'args_hash':digest(args),'output_hash':digest(result),'elapsed_seconds':time.perf_counter()-t,'status':'completed'})
                    except Exception as exc:
                        item['status']='failed';item['attempts'].append({'input_basis':before,'elapsed_seconds':time.perf_counter()-t,'status':'failed','error':str(exc)})
                        p['status']='needs_repair';atomic_json(path,p);return p
                    progress=True;count+=1;atomic_json(path,p)
                    if limit is not None and count>=limit:break
                if not progress or limit is not None and count>=limit:break
            required=[s for s in p['steps'] if s.get('required',True)]
            if p['status']!='cancelled':
                p['status']='completed' if all(p['items'][s['id']]['status']=='completed' for s in required) else 'WAIT_HOST_PULL' if any(i['status']=='requires_implementation' for i in p['items'].values()) else 'ready'
            if p['status']=='completed':
                p['acceptance']=self.service.call('workflow.check',{'observe':False})
                if p['acceptance']['status']!='accepted':p['status']='needs_repair'
            p['last_run_seconds']=time.perf_counter()-started;p['updated_at']=time.time();atomic_json(path,p);return p

    def cancel(self,tid):
        self.read(tid);(self.folder/(tid+'.cancel')).touch();return {'task_id':tid,'cancel_requested':True}

    def retry(self,request):
        tid=request['task_id'];p=self.read(tid);sid=request['step_id']
        if sid not in p['items']:raise KeyError(sid)
        changed={sid}
        while True:
            before=len(changed);changed.update(s['id'] for s in p['steps'] if any(d in changed for d in s.get('depends_on',[])))
            if len(changed)==before:break
        if request.get('args') is not None:next(s for s in p['steps'] if s['id']==sid)['args']=copy.deepcopy(request['args'])
        for key in changed:p['items'][key]['status']='pending';p['results'].pop(key,None)
        p['status']='ready';atomic_json(self.folder/(tid+'.json'),p);return p

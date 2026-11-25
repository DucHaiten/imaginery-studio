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
from concurrent.futures import ThreadPoolExecutor,as_completed
from .store import atomic_json,digest
from .provenance import file_sha256,source_basis,DependencyClosure,implementation_hash
from .file_lock import exclusive_file_lock

SCHEMA='imaginery.capabilities/1'

class VerificationIncomplete(RuntimeError):
    def __init__(self,state):
        from .verification_loop import summarize_for_host
        self.verification=summarize_for_host(state)
        super().__init__('Verification stopped at '+str(self.verification.get('current_gate'))+
                         ' with status '+str(self.verification.get('status')))

def builtin_specs():
    groups={
      'authoring':('authoring_session','interactive-authoring',['create','read','inspect','edit','step','observe','read_image','review','advance','pause','continue']),
      'verification':('verification_loop','verified-production',['create','run','status','repair','history','result','read','cancel','context']),
      'production':('production_check','production',['export_candidate','inspect_project','inspect_export','inspect_portable','inspect_views','review_request','record_review','inspect_review']),
      'reference':('reference','reference', ['configure','calibrate','fit','evaluate','segment','match']),
      'depth':('reference','reference',['import','estimate']),
      'reconstruction':('reference','reference',['triangulate','visual_hull','from_images','from_video','portrait']),
      'geometry':('geometry_v050','geometry',['simplify','repair','uv','intersections','field','refine','contact','clearance']),
      'convergence':('convergence','render',['run','status','cancel','resume']),
      'recording':('recording','recording',['start','stop','status','verify']),
      'world':('enginehost','world',['create','step','state','save','load','action','navigate','snapshot','close','interact','connect']),
      'actor':('actors','actor',['rig','skin','pose','ik','retarget','gait','motion_from_video','gait_from_world']),
      'face':('face_performance','face',['build_rig','from_video','from_audio','evaluate']),
      'media':('media_tools','media',['vector','atlas','particles','audio','speech','align','features','transcribe','forced_align']),
      'material':('inverse_material','inverse-render',['fit','fit_status','fit_cancel','fit_resume','fit_apply','fit_verify']),
      'library':('semantic_assets','semantic-library',['capture','query','list','instantiate','verify','resolve','adapt','migrate','dependencies']),
      'factory':('synthesis','tool-synthesis',['synthesize','synthesis_qualify','synthesis_invoke']),
      'gpu':('gpu_deform','gpu-deformation',['deform','devices']),
      'capability':('capability_planner','typed-planning',['plan','revalidate']),
      'task':('capability_planner','goal-discovery',['discover','assess_goal']),
      'diagnosis':('diagnosis','causal-diagnosis',['create','plan','execute','probe','repair']),
      'proof':('proof_closure','proof-closure',['assess','revoke']),
      'space':('space_tools','space',['generate','from_floorplan','edit','validate']),
      'session':('session_modes','view-play',['mode','input','state','snapshot']),
    }
    entries=[(prefix,*group) for prefix,group in groups.items()]
    entries.append(('task','task_continuation','task-continuation',
                    ['view','view_record','events','configure_host','continue','continuation_status','reconcile_continuation']))
    entries.append(('gpu','gpu_raster','gpu-raster',['raster']))
    entries.append(('factory','tool_proposal','tool-proposal',['configure_proposer','propose','proposal_status']))
    entries.extend([
        ('authoring','authoring_production','interactive-production',['produce','resume']),
        ('media','media_projection','media-projection',['project_3d','normalize_frames','vector_clip']),
        ('gpu','gpu_preview','gpu-preview',['preview']),
        ('gpu','gpu_queue','gpu-queue',['queue']),
        ('actor','actors','actor',['deformation']),
        ('depth','producer_wiring','producer-wiring',['reconstruct']),
        ('media','producer_wiring','producer-wiring',['speech_to_face']),
        ('face','producer_wiring','producer-wiring',['compose_body']),
        ('space','producer_wiring','producer-wiring',['create_world']),
        ('production','control_wiring','visual-review-context',['review_context','review_image']),
        ('verification','control_wiring','causal-repair',['repair_from_diagnosis']),
        ('verification','scope_wiring','scope-binding',['bind_scope']),
    ])
    actual_modules={
        **{name:'production_review' for name in ('production.review_request','production.record_review','production.inspect_review')},
        **{name:'audio_analysis' for name in ('media.features','media.transcribe','media.forced_align')},
        'production.export_candidate':'extension_routes',
        'authoring.step':'authoring_step',
    }
    # These adapters carry counts, byte handles or mixed control data. Their
    # registry lookup contract must not inherit metre coordinates by prefix.
    route_dimensions={
        **{('authoring.'+name):('mixed','Z_UP') for name in ('create','read','inspect','edit','step','observe','review','advance','pause','continue','produce','resume')},
        'authoring.read_image':('mixed','none'),
        'gpu.queue':('1','none'),
        'gpu.preview':('mixed','Z_UP'),
        'production.review_context':('mixed','none'),
        'production.review_image':('mixed','none'),
        'verification.bind_scope':('mixed','none'),
        'verification.repair_from_diagnosis':('mixed','Z_UP'),
    }
    from .builtin_semantics import signature,dependencies
    out=[]
    for prefix,module,domain,operations in entries:
        for op in operations:
            route=prefix+'.'+op
            actual_module=actual_modules.get(route,module)
            path=Path(__file__).parent/(actual_module+'.py')
            from . import __version__
            out.append({'id':route,'version':__version__,'command':route,'module':actual_module,
              'domain':domain,'input_type':'object','output_type':'object','units':('mixed' if prefix in {'media','recording','convergence','material','session','library','factory','capability','task','proof'} else 'm'),'frame':('none' if prefix in {'media','recording','convergence','library','factory','capability','task','proof'} else 'Z_UP'),
              'implementation_path':str(path),'implementation_hash':file_sha256(path) if path.is_file() else None,
              'state':'BODY_IMPLEMENTED' if path.is_file() else 'DESIGN_ONLY','cost':1,
              'scope':'see command schema and per-invocation measurements','kind':'builtin'})
            if route in route_dimensions:
                out[-1]['units'],out[-1]['frame']=route_dimensions[route]
            semantic=signature(route)
            if semantic is not None:
                out[-1]['semantic_signature']=semantic
                out[-1]['effects']=copy.deepcopy(semantic['effects'])
                out[-1]['semantic_dependency_hashes']={str(file):file_sha256(file) for file in dependencies(route)}
    return out

def validate_plan(steps):
    if not isinstance(steps,list) or not steps:raise ValueError('An executable plan needs steps')
    ids=[s.get('id') for s in steps]
    if any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)):raise ValueError('Plan needs unique stable step IDs')
    def references(value):
        if isinstance(value,dict):
            if set(value)=={'$result'}:
                if not isinstance(value['$result'],str) or not value['$result']:raise ValueError('Result reference must be a nonempty producer path')
                return {value['$result'].split('.',1)[0]}
            return set().union(*(references(v) for v in value.values())) if value else set()
        if isinstance(value,list):return set().union(*(references(v) for v in value)) if value else set()
        return set()
    for step in steps:
        declared=step.get('depends_on',[])
        if not isinstance(declared,list) or not all(isinstance(x,str) for x in declared):raise ValueError('Plan dependencies must be step identities')
        step['depends_on']=list(dict.fromkeys(declared+sorted(references(step.get('args',{})))))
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

def _native_provider(operation):
    """Retain the same typed compatibility checks for core service commands."""
    from .store import COMMANDS
    module='store' if operation in COMMANDS else 'service'
    path=Path(__file__).parent/(module+'.py')
    spatial=operation.startswith(('entity.','source.','scene.','camera.','light.','mesh.','physics.')) or operation in {'model.import','export.glb'}
    from . import __version__
    return {'id':operation,'version':__version__,'command':operation,'kind':'native','cost':1,'state':'BODY_IMPLEMENTED',
        'input_type':'object','output_type':'array' if operation=='render.list' else 'object',
        'units':'m' if spatial else 'mixed','frame':'Z_UP' if spatial else 'none',
        'implementation_path':str(path),'implementation_hash':file_sha256(path),
        'scope':'shared service command; source coordinates are metres Z up, other value channels use their command schema'}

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
        from .capability_transactions import CapabilityCoordinator
        return CapabilityCoordinator(self.store).records()

    def list(self):
        local=self.records();providers=builtin_specs()+list(local['providers'].values())
        runtime_hash=implementation_hash()
        return {'schema':SCHEMA,'generation':local['generation'],'providers':providers,
                'runtime_implementation_hash':runtime_hash,
                'query_basis':digest({'providers':[(p['id'],p.get('implementation_hash'),p.get('state')) for p in providers],
                                      'runtime_implementation_hash':runtime_hash})}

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
            provider=_native_provider(operation)
            mismatch=[k for k in ('units','frame','input_type','output_type') if k in need and provider.get(k)!=need[k]]
            (rejected if mismatch else matches).append({**provider,'mismatch':mismatch})
        matches.sort(key=lambda p:(p.get('cost',1),p['id']))
        result={'need':copy.deepcopy(need),'provider':matches[0] if matches else None,'rejected':rejected,
                'query_basis':available['query_basis'],'status':'resolved' if matches else 'requires_implementation'}
        atomic_json(self.folder/('lookup-'+digest(need)[:16]+'.json'),result)
        return result

    def register(self,provider):
        if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]+',provider.get('id','')):raise ValueError('Invalid provider ID')
        from .capability_transactions import CapabilityCoordinator
        promoted=CapabilityCoordinator(self.store).promote(provider,expected_hash=provider.get('expected_hash'))
        if promoted['activation']!='activated':raise RuntimeError('Provider decision is committed and awaits actual activation reconciliation')
        return promoted['provider']

class ToolFactory:
    def __init__(self,store):
        self.store=store;self.registry=CapabilityRegistry(store);self.folder=store.project_dir/'recipes'/'factory';self.folder.mkdir(parents=True,exist_ok=True)

    def _run(self,path,arguments,timeout=60,resources=None,cancel=None):
        run=self.folder/'runs'/uuid.uuid4().hex;run.mkdir(parents=True)
        atomic_json(run/'input.json',arguments)
        command=[sys.executable,'-m','imaginery.factory_worker',str(path),str(run/'input.json'),str(run/'output.json')]
        env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(x) for x in sys.path if x)
        from .resource_pool import admitted,resident_bytes,ResourcePool,current_lineage
        from .process_utils import process_group_options,terminate_process_tree
        started=time.perf_counter();peak=0;timeout=float(timeout)
        lineage=current_lineage()
        if lineage is None:
            scope='factory:'+digest([self.store.source['id'],str(self.store.project_dir)])
            lineage=ResourcePool().new_lineage(scope,run.name)
        with admitted(resources or {'cpu':1,'ram_bytes':256000000},label='factory:'+path.stem,cancel=cancel,
                      lineage_id=lineage['lineage_id'],lineage_scope=lineage['owner_scope']) as lease:
            allocation=lease.record();env['OMP_NUM_THREADS']=str(max(1,allocation['resources']['cpu']));env['OPENBLAS_NUM_THREADS']=env['OMP_NUM_THREADS']
            process=subprocess.Popen(command+['--admission-lease',lease.id],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,cwd=run,**process_group_options())
            try:
                lease.bind_process(process.pid,owns_process_group=True)
                process.stdin.write(json.dumps({'lease_id':lease.id,'owner_pid':os.getpid(),'worker_pid':process.pid})+'\n')
                process.stdin.flush();process.stdin.close();process.stdin=None
                while True:
                    if cancel and cancel():raise InterruptedError('Factory execution cancelled')
                    if time.perf_counter()-started>timeout:raise TimeoutError('Factory body exceeded its execution deadline')
                    rss=resident_bytes(process.pid);peak=max(peak,rss or 0)
                    if rss is not None and rss>allocation['resources']['ram_bytes']:raise MemoryError('Factory body exceeded admitted RAM reservation')
                    try:stdout,stderr=process.communicate(timeout=.025);break
                    except subprocess.TimeoutExpired:continue
            except BaseException:
                terminate_process_tree(process);stdout,stderr=process.communicate();raise
            finally:
                (run/'stdout.txt').write_text(locals().get('stdout',''));(run/'stderr.txt').write_text(locals().get('stderr',''))
                lease.measured(pid=process.pid,peak_rss_bytes=peak)
        if process.returncode or not (run/'output.json').is_file():raise RuntimeError('Factory body failed: '+stderr[-2000:])
        admission=json.loads((run/'admission.json').read_text())
        if admission['lease_id']!=lease.id or admission['worker_pid']!=process.pid:
            raise ValueError('Factory worker admission differs from its actual process reservation')
        result=json.loads((run/'output.json').read_text());elapsed=time.perf_counter()-started
        receipt={'input_hash':digest(arguments),'output_hash':digest(result),'body_hash':file_sha256(path),
                 'elapsed_seconds':elapsed,'process_exit_code':process.returncode,'run_path':str(run),'resource_admission':allocation,
                 'worker_admission':admission,'peak_worker_rss_bytes':peak}
        if admission['loaded_body_sha256']!=receipt['body_hash']:
            raise ValueError('Factory body bytes changed between actual loading and result publication')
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
            value,receipt=self._run(path,c['input'],request.get('timeout',60),spec.get('resources'))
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

    def invoke(self,provider,arguments,cancel=None):
        if provider.get('kind')!='factory':raise ValueError('Factory execution requires a qualified implementation body')
        path=self.store.resolve(provider['path'])
        if file_sha256(path)!=provider['implementation_hash']:raise ValueError('Factory body changed since qualification')
        from .capability_transactions import CapabilityCoordinator
        coordinator=CapabilityCoordinator(self.store)
        lease=coordinator.acquire(provider['id'],provider['implementation_hash'],input_hash=digest(arguments));outcome='failed'
        from .workflow import ProjectWorkflow
        try:
            workflow=ProjectWorkflow(self.store);before=self.store.snapshot()
            started=workflow.operations.begin(provider['id'],arguments,before)
            if started is not None:started['files'][str(path.resolve())]=provider['implementation_hash']
            value,receipt=self._run(path,arguments,provider.get('timeout',60),provider.get('resources'),cancel)
            if provider.get('output_checks') and not all(_check_result(value,x) for x in provider['output_checks']):raise ValueError('Factory normal-route output predicate failed')
            recorded=coordinator.record_use(provider['id'],provider['implementation_hash'],receipt,lease=lease)
            result={'output':value,'receipt':recorded['receipt'],'provider_state':recorded['provider_state'],
                    'coordinator_version_id':recorded['version_id'],'execution_lease_id':lease['lease_id']}
            workflow.operations.record(provider['id'],arguments,result,before=before,started=started)
            outcome='completed';return result
        finally:coordinator.release(lease,outcome)

class TaskDriver:
    def __init__(self,service):
        self.service=service;self.store=service.store;self.registry=CapabilityRegistry(self.store)
        self.folder=self.store.project_dir/'history'/'tasks';self.folder.mkdir(parents=True,exist_ok=True)

    def create(self,request):
        intent=request.get('intent') or self.store.source.get('workflow',{}).get('goal',{}).get('intent')
        if not isinstance(intent,str) or not intent.strip():raise ValueError('Task needs the original goal text')
        steps=copy.deepcopy(request.get('steps',[]))
        production_contract=None
        publish_production=False
        if request.get('verification_plan') is not None:
            if steps or request.get('semantic_plan') or request.get('discovery'):
                raise ValueError('An owned verification plan cannot replace separately supplied task steps or requirements')
            from .verification_loop import validate_contract
            production_contract=validate_contract(request['verification_plan'])
            if production_contract['intent']!=intent:raise ValueError('Verification must retain the task original intent')
            steps=[{'id':'verify','operation':'verification.run','args':{},'depends_on':[],'reads':[]}]
        if request.get('semantic_plan') and request.get('discovery'):
            raise ValueError('A task must bind one explicit semantic plan or one structured goal discovery')
        if request.get('semantic_plan'):
            from .capability_planner import CapabilityPlanner
            selected=request['semantic_plan'];checked=CapabilityPlanner(self.store).revalidate(selected)
            if selected.get('status')!='planned' or not checked['valid_for_dispatch']:
                raise ValueError('Semantic plan has unresolved work or a stale dispatch basis')
            if steps and steps!=selected['steps']:raise ValueError('Task steps differ from the retained semantic plan')
            steps=copy.deepcopy(selected['steps'])
        if request.get('discovery'):
            from .capability_planner import GoalPlanner
            selected=request['discovery'];canonical=GoalPlanner(self.store).discover(selected['request'],persist=False)
            if any(selected.get(k)!=canonical.get(k) for k in ('owner_text','mode','requirements','steps','coverage','unresolved','request_sha256')):
                raise ValueError('Goal discovery changed its independently expanded required work')
            if canonical['status']!='discovered':raise ValueError('Goal discovery still requires evidence or implementation')
            if steps and steps!=selected['steps']:raise ValueError('Task steps omit or change discovered required work')
            steps=copy.deepcopy(selected['steps'])
        # Profiles expand obligations before registry lookup. Availability cannot
        # delete a requested producer, including unbuilt rooms or actor parts.
        if not steps:
            profile=request.get('profile','reference' if request.get('images') else 'asset')
            if profile=='reference':
                producer=copy.deepcopy(request.get('args',{}))
                producer['images']=copy.deepcopy(request.get('images',producer.get('images',[])))
                producer['entity_id']=request.get('target_id',producer.get('entity_id','reference_asset'))
                from .production_plan import reference_contract
                capture=request.get('goal',{}).get('record_process',self.store.source.get('workflow',{}).get('goal',{}).get('record_process',False))
                visual=request.get('goal',{}).get('visual_requirements',self.store.source.get('workflow',{}).get('goal',{}).get('visual_requirements',[]))
                production_contract=reference_contract(self.store,intent,producer,record_process=capture,visual_requirements=visual)
                publish_production=True
                steps=[{'id':'verify','operation':'verification.run','args':{},'depends_on':[],'reads':[]}]
            elif profile=='procedural':
                producer={'producer':'procedural','producer_args':copy.deepcopy(request.get('args',{}))}
                from .production_plan import procedural_contract
                capture=request.get('goal',{}).get('record_process',self.store.source.get('workflow',{}).get('goal',{}).get('record_process',False))
                visual=request.get('goal',{}).get('visual_requirements',self.store.source.get('workflow',{}).get('goal',{}).get('visual_requirements',[]))
                production_contract=procedural_contract(self.store,intent,producer,record_process=capture,visual_requirements=visual)
                publish_production=True
                steps=[{'id':'verify','operation':'verification.run','args':{},'depends_on':[],'reads':[]}]
            elif request.get('operation'):steps=[{'id':'produce','operation':request['operation'],'args':request.get('args',{}),'depends_on':[]}]
            else:raise ValueError('Host must provide executable steps for this goal; required work is not inferred from available inventory')
        validate_plan(steps)
        supplied_goal=copy.deepcopy(request.get('goal',{}))
        record_process=supplied_goal.get('record_process',self.store.source.get('workflow',{}).get('goal',{}).get('record_process',False))
        if record_process and production_contract is None:
            supplied_goal['record_process']=True
            if not any(step['operation']=='recording.stop' for step in steps):
                # Final recording verification consumes a closed encoded file.
                # Complete all requested producers and native observations first,
                # then close capture before the terminal acceptance operations.
                occupied={step['id'] for step in steps}
                def identity(base):
                    name=base;index=1
                    while name in occupied:index+=1;name=base+'_'+str(index)
                    occupied.add(name);return name
                observations=identity('record_observations');finish=identity('record_finish')
                terminal=[step for step in steps if step['operation'] in {'workflow.check','recording.verify'}]
                producers=[step['id'] for step in steps if step not in terminal]
                steps.extend([{'id':observations,'operation':'workflow.observe','args':{},'depends_on':producers},
                              {'id':finish,'operation':'recording.stop','args':{},'depends_on':[observations]}])
                for step in terminal:step['depends_on']=list(dict.fromkeys(step.get('depends_on',[])+[finish]))
                validate_plan(steps)
        required_operations=supplied_goal.get('required_operations',[])
        if not isinstance(required_operations,list) or not all(isinstance(x,str) and x for x in required_operations):
            raise ValueError('Required goal operations must be a list of operation identities')
        for step in steps:
            if step['operation'] in required_operations:step['required']=True
        planned_operations=[s['operation'] for s in steps if s.get('required',True)]
        if production_contract is not None:
            from .production_plan import required_operations as production_operations
            planned_operations+=production_operations(production_contract)
        omitted=sorted(set(required_operations)-set(planned_operations))
        if omitted:raise ValueError('Executable plan omits required operations: '+', '.join(omitted))
        goal={**supplied_goal,'intent':intent,'required_operations':list(dict.fromkeys(required_operations+planned_operations))}
        old_goal=self.store.source.get('workflow',{}).get('goal',{})
        retained_owner=old_goal.get('owner_required_operations',old_goal.get('required_operations',[]))
        goal['owner_required_operations']=list(dict.fromkeys(retained_owner+required_operations))
        goal['inferred_required_operations']=list(dict.fromkeys(planned_operations))
        if publish_production:
            goal['verify_exported_artifacts']=True
            goal.setdefault('observation_settings',{'width':960,'height':960,'spp':16,'batch_spp':8,'denoise':True})
        if request.get('profile')=='reference' or request.get('images'):goal['profile']='reference_asset'
        elif request.get('profile')=='procedural':goal['profile']='procedural_asset'
        contract={'goal':goal}
        if request.get('criteria') is not None:contract['criteria']=copy.deepcopy(request['criteria'])
        from .workflow import _owned_operation_lineage
        with _owned_operation_lineage(goal['owner_required_operations'],goal['inferred_required_operations']):
            self.service.call('workflow.configure',contract)
        if production_contract is not None:
            owned=self.service.call('verification.create',production_contract)
            steps[0]['args']={'loop_id':owned['loop_id'],'max_steps':128}
            if publish_production:
                asset_name=re.sub(r'[^a-zA-Z0-9_.-]','_',producer.get('entity_id',producer.get('producer_args',{}).get('prefix','procedural_asset'))).strip('.') or 'asset'
                for identity,kind,suffix,previous in [('model','glb','.glb','verify'),
                                                      ('portable','project','.imaginery.zip','publish_model')]:
                    steps.append({'id':'publish_'+identity,'operation':'workflow.publish',
                        'args':{'receipt_path':{'$result':'verify.outputs.'+identity+'.receipt_path'},
                                'path':str(self.store.project_dir/'exports'/(asset_name+suffix))},
                        'depends_on':[previous],'reads':[]})
            validate_plan(steps)
        now=time.time();tid=uuid.uuid4().hex
        plan={'schema_version':1,'id':tid,'project_id':self.store.source['id'],'intent':intent,'steps':steps,
          'created_at':now,'status':'ready','results':{},'items':{s['id']:{'status':'pending','created_at':now,'attempts':[]} for s in steps},
          'original_requirements':goal['required_operations'],'source_basis':source_basis(self.store.snapshot(),self.store.project_dir),
          'host_mode':request.get('host_mode','INTERACTIVE_PULL_ONLY'),'generation':0}
        if request.get('semantic_plan'):plan['semantic_plan']=copy.deepcopy(request['semantic_plan'])
        if request.get('discovery'):plan['discovery']=copy.deepcopy(request['discovery'])
        if production_contract is not None:
            plan['verification_loop']={'loop_id':owned['loop_id'],'contract_hash':owned['contract_hash']}
            plan['production_contract']=copy.deepcopy(owned['contract'])
        atomic_json(self.folder/(tid+'.json'),plan);return plan

    def read(self,tid):
        if not re.fullmatch('[a-f0-9]{32}',tid):raise ValueError('Invalid task ID')
        p=self.folder/(tid+'.json');plan=json.loads(p.read_text())
        if plan['project_id']!=self.store.source['id']:raise ValueError('Task belongs to another project')
        return plan

    def _basis(self,step,args,provider):
        source=self.store.snapshot();reads=step.get('reads',[] if provider.get('kind')=='factory' else ['$source']);observed={}
        dependency_scopes = []
        for selector in reads:
            if selector=='$source':
                value={key:value for key,value in source.items() if key not in {'workflow','revision','selection','annotations','exports'}}
                dependency_scopes.append(value)
            else:
                value = source
                ancestry = []
                for part in selector.strip('/').replace('/','.').split('.'):
                    if isinstance(value,list):
                        ancestry.append(None)
                        value=next((x for x in value if isinstance(x,dict) and x.get('id')==part),None) if not part.isdecimal() else value[int(part)]
                    elif isinstance(value,dict):
                        ancestry.append(part)
                        value=value.get(part)
                    else:value=None;break
                # A selected scalar still has to be discovered under its
                # source schema (for example textures.base_color).
                projection = value
                for key in reversed(ancestry):
                    projection = [projection] if key is None else {key: projection}
                dependency_scopes.append(projection)
            observed[selector]=value
        dependency_error = None
        try:
            records = DependencyClosure(dependency_scopes, self.store.project_dir).manifest()
        except (OSError, ValueError) as exc:
            # Keep strict provenance validation, but carry an unavailable
            # input as task state so the ledger can record and retry it.
            records = []
            dependency_error = str(exc)
        files = {record['path']: record['sha256'] for record in records}
        def collect(value,key=None):
            if isinstance(value,dict):
                for name,item in value.items():collect(item,name)
            elif isinstance(value,list):
                for item in value:collect(item,key)
            elif isinstance(value,str) and key in {'path','image','images','video','depth','mask','model','source_path','input_files','dependencies'}:
                path=self.store.resolve(value)
                if path.is_file():files[str(path)]=file_sha256(path)
        collect(args);collect(step.get('input_files',[]),'input_files')
        external={}
        if step['operation'] in {'library.query','library.list','library.verify','library.instantiate','library.resolve','library.adapt','library.migrate','library.dependencies'}:
            from .semantic_assets import SemanticLibrary
            from .store import ProjectStore
            library_store=ProjectStore.open(args['source_project']) if args.get('source_project') else self.store
            entry_id=args.get('id') if step['operation'] in {'library.verify','library.instantiate','library.adapt','library.dependencies'} and not args.get('query_basis') else None
            try:external['semantic_library']=SemanticLibrary(library_store).dependency_basis(entry_id=entry_id,include_uses=step['operation'] in {'library.list','library.dependencies','library.migrate'})
            except (OSError,ValueError,KeyError,TypeError) as exc:
                external['semantic_library']={'integrity':'invalid','error':type(exc).__name__+': '+str(exc)}
        if step['operation'] in {'factory.synthesis_qualify','factory.synthesis_invoke'}:
            from .synthesis import SynthesisFactory
            external['synthesis_candidate']=SynthesisFactory(self.store).dependency_basis(args['candidate_id'],include_qualification=step['operation']=='factory.synthesis_invoke')
        # A public provider delegates to other app modules and native payloads.
        # The dispatch file alone cannot certify those consumed implementations.
        runtime_hash=implementation_hash()
        basis = {'scope_hash':digest(observed),'args_hash':digest(args),'files':files,
                'implementation_hash':provider.get('implementation_hash') or runtime_hash,
                'runtime_implementation_hash':runtime_hash,'external_dependencies':external}
        if dependency_error is not None:
            basis['source_dependency_error'] = dependency_error
        return basis

    def _artifacts(self,result):
        files={}
        def visit(value):
            if isinstance(value,dict):
                # An active capture is explicitly not yet accepted evidence.
                # Its growing manifest cannot invalidate immutable candidate
                # bytes retained while waiting for recording finalization.
                if value.get('kind')=='recording' and value.get('outcome') not in {None,'PASS'}:return
                for key,item in value.items():
                    if isinstance(item,str) and key in {'path','output_path','image_path','alignment_path','manifest_path','input_manifest','compiled_manifest','preview','receipt_path','publication_receipt_path','candidate_path'}:
                        path=self.store.resolve(item)
                        if path.is_file():files[str(path)]=file_sha256(path)
                    elif isinstance(item,(list,dict)):visit(item)
            elif isinstance(value,list):
                for item in value:visit(item)
        visit(result);return files

    def _invalidate(self,p,changed,reason,*,support_only=False):
        changed=set(changed)
        def result_sources(value):
            if isinstance(value,dict):
                if set(value)=={'$result'}:return {value['$result'].split('.',1)[0]}
                return set().union(*(result_sources(child) for child in value.values())) if value else set()
            if isinstance(value,list):return set().union(*(result_sources(child) for child in value)) if value else set()
            return set()
        while True:
            before=len(changed)
            changed.update(s['id'] for s in p['steps'] if any(d in changed for d in
                (result_sources(s.get('args',{})) if support_only else s.get('depends_on',[]))))
            if len(changed)==before:break
        for key in changed:
            item=p['items'][key];item['status']='pending';item['invalidated_reason']=reason;item.pop('pending_publication',None);p['results'].pop(key,None)
        return sorted(changed)

    def _finish_syntheses(self,p):
        """A generated program becomes complete only after exact-body qualification."""
        for step in p['steps']:
            item=p['items'][step['id']]
            if item['status']!='produced_unqualified':continue
            result=p['results'][step['id']];candidate_id=result['candidate_id']
            witnesses=[p['results'].get(other['id'],{}) for other in p['steps']
                       if other['operation']=='factory.synthesis_qualify'
                       and p['items'][other['id']]['status']=='completed']
            witness=next((x for x in witnesses if x.get('candidate_id')==candidate_id and x.get('status')=='passed'),None)
            if witness is None:continue
            from .synthesis import SynthesisFactory
            factory=SynthesisFactory(self.store);folder,record,seal=factory._read(candidate_id)
            retained=json.loads((folder/'qualification.json').read_text())
            if retained!=witness or retained.get('candidate_sha256')!=seal['candidate_sha256']:
                raise ValueError('Task synthesis qualification differs from its retained exact-body receipt')
            result.update(status='completed',search_status='candidate',qualification='passed',
                          qualification_receipt=str(folder/'qualification.json'))
            item['status']='completed';item['qualification_basis']=factory.dependency_basis(candidate_id,include_qualification=True)
            item['artifact_hashes']=self._artifacts(result)
            item['artifact_hashes'][str(folder/'qualification.json')]=file_sha256(folder/'qualification.json')
            item['attempts'][-1].update(status='completed',output_hash=digest(result))
            self.service.workflow.operations.record(step['operation'],_resolve_values(step.get('args',{}),p['results']),result,before=self.store.snapshot())

    def _deferred_publication(self,operation,args,result):
        kinds={'export.glb':'glb','project.bundle':'project','export.video':'video'}
        if operation not in kinds or self.service.recording.status().get('status')!='recording':return None
        nested=result.get('result') if isinstance(result.get('result'),dict) else {}
        candidate=result.get('path') or nested.get('output_path') or result.get('output_path')
        receipt_path=result.get('receipt_path') or nested.get('receipt_path') or (candidate+'.receipt.json' if candidate else None)
        if not receipt_path:return None
        record=self.service.workflow._read_sealed(receipt_path)
        failures=[c for c in record.get('acceptance',{}).get('criteria',[]) if c.get('required',True) and c.get('outcome')!='PASS']
        def pending_recording_check(criterion):
            if criterion['kind']=='recording':return True
            return criterion['kind']=='operations' and set(criterion.get('measurement',{}).get('missing_operations',[]))<= {'workflow.observe','recording.stop','recording.verify','workflow.check'}
        if record.get('kind')!=kinds[operation] or record.get('status')!='candidate' or record.get('stale') or not failures or not all(pending_recording_check(c) for c in failures):return None
        target=args.get('path') or result.get('requested_path') or nested.get('requested_output_path') or result.get('requested_output_path')
        if not target:raise ValueError('Native candidate has no requested publication destination')
        return {'receipt_path':receipt_path,'path':str(target),**({'job_id':result['id']} if operation=='export.video' else {})}

    def _finish_deliveries(self,p,cancel):
        if self.service.recording.status().get('status')=='recording':return
        from .operation_status import result_exit_code
        for step in p['steps']:
            item=p['items'][step['id']]
            if item['status']!='produced_pending_delivery':continue
            try:
                publication=self.service.call('workflow.publish',{**item['pending_publication'],'cancel_path':str(cancel)})
                item['publication']=publication
                if result_exit_code(publication,allow_pending=False):raise RuntimeError('Native candidate still has unmet delivery criteria')
                result=p['results'][step['id']]
                def update(value):
                    if not isinstance(value,dict):return
                    if value.get('status')=='candidate':value['status']='completed'
                    if 'goal_status' in value:value['goal_status']='completed'
                    for key in ('path','output_path'):
                        if key in value:value[key]=publication['path']
                    value.pop('candidate_path',None)
                    if 'receipt_path' in value:value['receipt_path']=publication['receipt_path']
                    if 'acceptance' in value:value['acceptance']=copy.deepcopy(publication['acceptance'])
                    update(value.get('result'))
                update(result);result['publication_receipt_path']=publication['receipt_path']
                if step.get('checks') and not all(_check_result(result,c) for c in step['checks']):raise ValueError('Published output failed declared acceptance predicates')
                item['status']='completed';item['artifact_hashes']=self._artifacts(result)
                item['attempts'][-1].update(status='completed',output_hash=digest(result))
                item.pop('pending_publication',None)
            except Exception as exc:
                item['status']='cancelled' if isinstance(exc,InterruptedError) else 'failed';item['publication_error']=str(exc)
                p['status']='cancelled' if item['status']=='cancelled' else 'needs_repair'

    def _execute(self,step,args,provider,cancel,lineage=None):
        from .resource_pool import resource_lineage
        with resource_lineage(lineage):
            return self._execute_owned(step,args,provider,cancel)

    def _execute_owned(self,step,args,provider,cancel):
        binding=step.get('semantic_binding')
        if binding and binding.get('implementation_hash')!=provider.get('implementation_hash'):
            raise ValueError('The selected semantic provider body changed before dispatch')
        if provider['kind']=='factory':result=ToolFactory(self.store).invoke(provider,args,cancel=cancel.exists)
        else:
            operation=provider.get('command',provider['id'])
            async_routes={'render.start':('render.status','render.cancel','job_id'),'render.resume':('render.status','render.cancel','job_id'),
                          'export.video':('render.status','render.cancel','job_id'),
                          'convergence.run':('convergence.status','convergence.cancel','run_id'),'convergence.resume':('convergence.status','convergence.cancel','run_id'),
                          'material.fit':('material.fit_status','material.fit_cancel','run_id'),'material.fit_resume':('material.fit_status','material.fit_cancel','run_id')}
            invoked={**args,'wait':False} if operation in async_routes else {**args,'cancel_path':str(cancel)} if operation in {'workflow.observe','factory.propose'} else args
            producer_before=self.store.snapshot()
            result=self.service.call(operation,invoked)
            if operation in async_routes:
                status_op,cancel_op,key=async_routes[operation];rid=result.get('id',result.get(key));deadline=time.monotonic()+float(step.get('timeout_seconds',7200))
                while str(result.get('status','')).lower() in {'queued','running','starting','compiling','rendering','waiting_resources','finalizing','sampling','optimizing'}:
                    if cancel.exists() or time.monotonic()>deadline:
                        self.service.call(cancel_op,{key:rid})
                        raise InterruptedError('Task producer cancelled') if cancel.exists() else TimeoutError('Task producer deadline exceeded')
                    time.sleep(.05);result=self.service.call(status_op,{key:rid})
                if operation=='material.fit' and args.get('apply',True) and result.get('status')=='converged':result['application']=self.service.call('material.fit_apply',{'run_id':rid})
                self.service.workflow.operations.record(operation,args,result,before=producer_before)
        from .operation_status import result_exit_code
        code=result_exit_code(result,allow_pending=False)
        if (code==2 and provider['id'] in {'factory.synthesize','factory.propose'} and result.get('status')=='candidate'
                and result.get('candidate_id') and result.get('sealed')):
            from .synthesis import SynthesisFactory
            SynthesisFactory(self.store)._read(result['candidate_id'])
            if step.get('checks') and not all(_check_result(result,c) for c in step['checks']):
                raise ValueError('Generated candidate failed declared stage predicates')
            return {**result,'_task_unqualified_synthesis':True}
        if code==2 and provider['kind']!='factory':
            pending=self._deferred_publication(operation,args,result)
            if pending:return {**result,'_task_pending_publication':pending}
        if code==3 and provider.get('id')=='verification.run' and result.get('status')=='incomplete':
            pending=result.get('pending') or {}
            if (not result.get('current_blockers') and not result.get('context_error')
                    and pending.get('phase')=='work'
                    and pending.get('spec',{}).get('operation')=='authoring.produce'
                    and pending.get('poll',{}).get('operation')=='authoring.resume'
                    and pending.get('poll',{}).get('args',{}).get('session_id')):
                # The same verification cursor owns the editable producer.
                # Waiting for observation/edit/review is not a failed gate,
                # nor does it release downstream work or final predicates.
                return {**result,'_task_waiting_host':True}
        if step.get('checks') and not all(_check_result(result,c) for c in step['checks']):raise ValueError('Task output failed declared acceptance predicates')
        if code and provider.get('id')=='verification.run':raise VerificationIncomplete(result)
        if code:raise RuntimeError('Producer did not satisfy its completion contract: '+str(result)[:1500])
        return result

    def run(self,request):
        tid=request['task_id'];path=self.folder/(tid+'.json');cancel=path.with_suffix('.cancel');workers=int(request.get('workers',4));limit=request.get('max_steps')
        if not 1<=workers<=32 or limit is not None and (type(limit) is not int or limit<0):raise ValueError('Task execution requires workers1..32 and a nonnegative step budget')
        with exclusive_file_lock(self.folder/(tid+'.lock')):
            p=self.read(tid);started=time.perf_counter();count=0;changed=[]
            from .proof_closure import ProofClosure
            proof=ProofClosure(self.store);proof_changed=[]
            if p.get('semantic_plan'):
                from .capability_planner import CapabilityPlanner
                p['semantic_revalidation']=CapabilityPlanner(self.store).revalidate(p['semantic_plan'])
                if not p['semantic_revalidation']['valid_for_dispatch']:
                    p['status']='requires_replanning';atomic_json(path,p);return p
            if request.get('resume'):cancel.unlink(missing_ok=True)
            for step in p['steps']:
                item=p['items'][step['id']]
                input_unavailable = (item['status'] == 'failed' and item['attempts']
                                     and item['attempts'][-1].get('phase') == 'input_basis')
                if item['status'] in {'running','cancelled'} or request.get('resume') and input_unavailable:
                    changed.append(step['id'])
                elif item['status'] in {'completed','produced_pending_delivery','produced_unqualified'}:
                    provider=self.registry.resolve({'operation':step['operation'],**step.get('need',{})})['provider']
                    try:
                        args=_resolve_values(step.get('args',{}),p['results']);same=provider and self._basis(step,args,provider)==item.get('resume_basis')
                        same=same and all(Path(file).is_file() and file_sha256(file)==sha for file,sha in item.get('artifact_hashes',{}).items())
                    except (OSError,KeyError,ValueError):same=False
                    if not same:changed.append(step['id'])
                    retained=p['results'].get(step['id'],{})
                    handle=retained.get('proof_occurrence',{}) if isinstance(retained,dict) else {}
                    if isinstance(handle,dict) and handle.get('occurrence_id'):
                        assessment=proof.assess({'occurrence_id':handle['occurrence_id']})
                        item['proof_revalidation']=assessment
                        if assessment['status']=='stale':proof_changed.append(step['id'])
            if changed:p['invalidated_steps']=self._invalidate(p,changed,'inputs, implementation, artifact bytes or interrupted ownership changed')
            if proof_changed:
                invalidated=self._invalidate(p,proof_changed,'actual consumed proof support was revoked or became stale',support_only=True)
                p['invalidated_steps']=sorted(set(p.get('invalidated_steps',[]))|set(invalidated))
            p['status']='running';p['generation']=p.get('generation',0)+1;atomic_json(path,p)
            with ThreadPoolExecutor(max_workers=workers,thread_name_prefix='imaginery-task') as executor:
                while limit is None or count<limit:
                    if cancel.exists():p['status']='cancelled';break
                    if p.get('semantic_plan'):
                        p['semantic_revalidation']=CapabilityPlanner(self.store).revalidate(p['semantic_plan'])
                        if not p['semantic_revalidation']['valid_for_dispatch']:
                            p['status']='requires_replanning';break
                    eligible=[s for s in p['steps'] if p['items'][s['id']]['status'] in {'pending','requires_implementation','waiting_host'} and all(p['items'][d]['status'] in {'completed','produced_pending_delivery','produced_unqualified'} for d in s.get('depends_on',[]))]
                    eligible.sort(key=lambda s:(p['items'][s['id']]['created_at'],s['id']));batch=[]
                    from .resource_pool import ResourcePool
                    pool=ResourcePool();scope='task:'+digest([p['project_id'],str(self.store.project_dir),tid])
                    # Age belongs to dependency-ready work, including a missing
                    # producer. Retrying or renaming a label does not issue a
                    # younger ticket while the same pool retains its lineage.
                    for step in eligible:
                        p['items'][step['id']]['resource_lineage']=pool.new_lineage(scope,step['id'])
                    for step in eligible:
                        item=p['items'][step['id']];need={'operation':step['operation'],**step.get('need',{})};resolution=self.registry.resolve(need);item['resolution']=resolution;provider=resolution['provider']
                        if not provider and step.get('synthesis'):
                            from .synthesis import SynthesisFactory
                            synthesis=_resolve_values(step['synthesis'],p['results']);request_hash=digest(synthesis)
                            if synthesis.get('spec',{}).get('id')!=step['operation']:
                                raise ValueError('Missing-body synthesis must target the exact requested operation')
                            # A failed heldout split cannot become another search
                            # attempt just because the caller resumes the task.
                            if item.get('factory_attempt',{}).get('request_hash')!=request_hash:
                                item['factory_attempt']={'request_hash':request_hash,'started_at':time.time()}
                                atomic_json(path,p)
                                try:item['factory_attempt']['receipt']=SynthesisFactory(self.store).resolve_missing(synthesis)
                                except Exception as exc:item['factory_attempt']['error']=type(exc).__name__+': '+str(exc)
                                item['factory_attempt']['finished_at']=time.time()
                                resolution=self.registry.resolve(need);item['resolution']=resolution;provider=resolution['provider']
                        if not provider:
                            item['status']='requires_implementation';item['factory_request']={'need':need,'input':step.get('args',{}),'required':step.get('required',True),'acceptance':step.get('checks',[]),'intent':p['intent']};continue
                        parallel=provider.get('kind')=='factory' and provider.get('pure') is True and not provider.get('effects')
                        if batch and (not parallel or not batch[0][4]):break
                        args=_resolve_values(step.get('args',{}),p['results'])
                        if request.get('resume') and step['operation']=='verification.run':args={**args,'resume':True}
                        basis=self._basis(step,args,provider)
                        if 'source_dependency_error' in basis:
                            timestamp = time.time()
                            item['status'] = 'failed'
                            item['attempts'].append({'status': 'failed', 'generation': p['generation'],
                                'phase': 'input_basis', 'input_basis': basis, 'error': basis['source_dependency_error'],
                                'started_at': timestamp, 'finished_at': timestamp})
                            p['status'] = 'needs_repair'
                            continue
                        preparation=proof.prepare(p,step,args,provider);item['proof_preparation']=preparation
                        if preparation.get('dispatch_allowed') is False:
                            item['status']='failed';item['attempts'].append({'status':'failed','generation':p['generation'],
                                'phase':'proof_admission','error':'Actual consumed proof support is stale or the prior-state binding is unadmitted',
                                'proof_preparation':preparation,'started_at':time.time(),'finished_at':time.time()})
                            p['status']='needs_repair';continue
                        batch.append((step,args,provider,basis,parallel));item['status']='running';item['started_at']=time.time()
                        if not parallel or len(batch)>=workers or limit is not None and count+len(batch)>=limit:break
                    atomic_json(path,p)
                    if not batch:break
                    futures={executor.submit(self._execute,step,args,provider,cancel,p['items'][step['id']]['resource_lineage']):(step,args,provider,basis,time.perf_counter()) for step,args,provider,basis,_ in batch}
                    for future in as_completed(futures):
                        step,args,provider,basis,t=futures[future];item=p['items'][step['id']];attempt={'input_basis':basis,'args_hash':digest(args),'started_at':item['started_at'],'finished_at':time.time(),'elapsed_seconds':time.perf_counter()-t,'generation':p['generation']}
                        try:
                            result=future.result();pending=result.pop('_task_pending_publication',None) if isinstance(result,dict) else None
                            unqualified=result.pop('_task_unqualified_synthesis',False) if isinstance(result,dict) else False
                            waiting=result.pop('_task_waiting_host',False) if isinstance(result,dict) else False
                            if not waiting and item['proof_preparation'].get('status')=='prepared':
                                result['proof_occurrence']=proof.record(item['proof_preparation'],result)
                            p['results'][step['id']]=result;item['status']='waiting_host' if waiting else 'produced_pending_delivery' if pending else 'produced_unqualified' if unqualified else 'completed'
                            if pending:item['pending_publication']=pending
                            attempt.update(status=item['status'],output_hash=digest(result));item['artifact_hashes']=self._artifacts(result)
                        except Exception as exc:
                            stopped=isinstance(exc,InterruptedError) or isinstance(exc,VerificationIncomplete) and exc.verification.get('status')=='cancelled'
                            item['status']='cancelled' if stopped else 'failed';attempt.update(status=item['status'],error=str(exc));p['status']='cancelled' if stopped else 'needs_repair'
                            if isinstance(exc,VerificationIncomplete):
                                p['verification_summary']=copy.deepcopy(exc.verification)
                                attempt['verification_summary']=copy.deepcopy(exc.verification)
                        item['attempts'].append(attempt);count+=1;atomic_json(path,p)
                    self._finish_deliveries(p,cancel)
                    self._finish_syntheses(p)
                    # Refresh only after task-owned effects. External edits are
                    # compared against this exact continuation boundary.
                    for step in p['steps']:
                        item=p['items'][step['id']]
                        if item['status'] in {'completed','produced_pending_delivery','produced_unqualified'}:
                            refreshed=self._basis(step,_resolve_values(step.get('args',{}),p['results']),item['resolution']['provider'])
                            # A later capture/use is not a new observation by
                            # an earlier query. Preserve its actual read basis.
                            if step['operation'] in {'library.query','library.list','library.verify','library.dependencies'}:
                                prior=item.get('resume_basis',item['attempts'][-1]['input_basis'])
                                refreshed['external_dependencies']=copy.deepcopy(prior.get('external_dependencies',{}))
                            item['resume_basis']=refreshed
                    atomic_json(path,p)
                    if p['status'] in {'needs_repair','cancelled'}:break
                    if any(p['items'][step['id']]['status']=='waiting_host' for step,_,_,_,_ in batch):break
            required=[s for s in p['steps'] if s.get('required',True)]
            if p['status'] not in {'cancelled','needs_repair','requires_replanning'}:
                p['status']='completed' if all(p['items'][s['id']]['status']=='completed' for s in required) else 'needs_repair' if any(i['status']=='failed' for i in p['items'].values()) else 'waiting_host' if any(i['status']=='waiting_host' for i in p['items'].values()) else 'WAIT_HOST_PULL' if any(i['status']=='requires_implementation' for i in p['items'].values()) else 'requires_qualification' if any(i['status']=='produced_unqualified' for i in p['items'].values()) else 'ready'
            if p['status']=='completed':
                if p.get('discovery'):
                    from .capability_planner import GoalPlanner
                    p['goal_assessment']=GoalPlanner(self.store).assess(p['discovery'])
                    if not p['goal_assessment']['passed']:p['status']='needs_repair'
                p['acceptance']=self.service.call('workflow.check',{'observe':False})
                if p['acceptance']['status']!='accepted':p['status']='needs_repair'
            if p.get('verification_loop'):
                from .verification_loop import summarize_for_host
                p['verification_summary']=summarize_for_host(self.service.call('verification.status',{'loop_id':p['verification_loop']['loop_id']}))
            p['last_run_seconds']=time.perf_counter()-started;p['updated_at']=time.time();atomic_json(path,p);return p

    def cancel(self,tid):
        task=self.read(tid);(self.folder/(tid+'.cancel')).touch()
        if task.get('verification_loop'):
            self.service.call('verification.cancel',{'loop_id':task['verification_loop']['loop_id']})
        return {'task_id':tid,'cancel_requested':True}

    def retry(self,request):
        tid=request['task_id'];sid=request['step_id']
        with exclusive_file_lock(self.folder/(tid+'.lock')):
            p=self.read(tid)
            if sid not in p['items']:raise KeyError(sid)
            if request.get('args') is not None:next(s for s in p['steps'] if s['id']==sid)['args']=copy.deepcopy(request['args'])
            p['invalidated_steps']=self._invalidate(p,[sid],'explicit scoped repair');p['status']='ready';atomic_json(self.folder/(tid+'.json'),p);return p

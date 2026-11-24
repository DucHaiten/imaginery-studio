"""Shared application operations used by desktop, CLI and MCP agents."""
from __future__ import annotations
import base64,copy,hashlib,json,os,shutil,time,zipfile,subprocess,sys,platform,uuid
from pathlib import Path
from .store import ProjectStore,COMMANDS,atomic_json,digest,new_id
from .jobs import RenderManager
from .process_utils import process_group_options, terminate_process_tree

EXTRA_TOOLS={
 'workflow.observe':'Produce the current required native observation views without claiming final goal acceptance.',
 'workflow.publish':'Recheck and publish the exact native candidate bound by a sealed validation receipt after pending goal evidence is complete.',
 'workflow.check':'Automatically run the current goal checks and required native observation views; return current evidence and unresolved capabilities.',
 'workflow.status':'Read goal acceptance separately from render job completion; changed source/assets/implementation invalidate old evidence.',
 'render.resume':'Resume a retained video checkpoint or explicitly restart an interrupted still on the same source and asset basis.',
 'recipe.run':'Run an explicitly supplied local Python build(scene) recipe in a separate process, then commit its source as one undo step.',
 'render.start':'Compile the current source and start a native CPU/GPU render on the selected device. Returns a real job ID.',
 'render.devices':'Discover installed native render backends and compatible CPU/GPU devices.',
 'render.status':'Read a live or persisted render job and its exact revision.',
 'render.cancel':'Cancel a live render subprocess.',
 'render.list':'List current and persisted render jobs.',
 'frame.observe':'Read a retained frame, optionally crop a pixel ROI and ray-pick its center. Does not infer reflected contributors.',
 'frame.pick':'Ray-pick exact source entity/part/material from a retained frame and camera.',
 'model.import':'Import real GLB/glTF/OBJ mesh, textures and retained source into this project.',
 'mesh.create':'Create indexed mesh geometry from explicit vertices/faces and optional UVs/normals.',
 'export.glb':'Export the current compiled 3D geometry and PBR materials to glTF Binary.',
 'export.video':'Render native timeline frames with selectable R2 temporal stability, OIDN or raw output, then encode MP4.',
 'project.bundle':'Export source and every referenced local asset as a portable project ZIP.',
 'physics.sweep':'Test a walking capsule against the compiled scene with FCL.',
 'scene.validate':'Check the source and enumerate physical scene and asset counts.',
 'studio.capabilities':'Read supported operations, renderer/device and material/geometry semantics.'}

from .extension_routes import TOOLS as V050_TOOLS
EXTRA_TOOLS.update(V050_TOOLS)

class StudioService:
    def __init__(self,store,manager=None):
        self.store=store;self.manager=manager or RenderManager()
        self.manager.attach_project(self.store.project_dir)
        from .workflow import ProjectWorkflow
        self.workflow=ProjectWorkflow(self.store)
        from .recording import RecordingSession
        self.recording=RecordingSession(self.store)
        self.recording.attach_manager(self.manager)
        from .session_modes import SessionController
        self.session=SessionController(self)
        self.store.subscribe(self.recording.record_state_change)
        self.store.subscribe(lambda e:self.manager.set_current_revision(e['revision']))
        from .portable_import import adopt
        self.portable_import = adopt(self)

    def call(self,name,args=None,*,_external=False):
        if _external:return self._call(name,args,_external=True)
        request=dict(args or {})
        from .operation_proofs import invocation,invocation_end
        self.store.refresh();before=self.store.snapshot()
        if request.get('expected_revision') is not None and request['expected_revision']!=before['revision']:
            from .store import RevisionConflict
            raise RevisionConflict(f'Expected revision {request["expected_revision"]}; current is {before["revision"]}')
        from .actor_region_admission import admit_operation
        admit_operation(before,self.store.project_dir,name,request)
        proof_started=self.workflow.operations.begin(name,request,before)
        if name=='workflow.configure' and request.get('goal',{}).get('record_process'):
            if self.recording.status().get('status') not in {'recording','finalizing'}:
                self.recording.start()
        # The task driver owns a graph of individually recorded operations.
        # Its outer call spans recording finalization and the final audit, so
        # represent that orchestration as a marker rather than an open producer.
        orchestrator=name in {'task.run','verification.run'}
        task_session=self.recording._active_id() if orchestrator else None
        if task_session:self.recording._append(task_session,name+'.begin',request,source=self.store.snapshot())
        token=None if name.startswith('recording.') or orchestrator else self.recording.begin_operation(name,request,source=before)
        dispatch_token=invocation(self.store.project_dir,name)
        try:
            result=self._call(name,request)
        except Exception as exc:
            try:
                if token:self.recording.end_operation(token,error={'type':type(exc).__name__,'message':str(exc)},source=self.store.snapshot())
                if task_session:self.recording._append(task_session,name+'.error',{'task_id':request.get('task_id'),'loop_id':request.get('loop_id'),'type':type(exc).__name__,'message':str(exc)},source=self.store.snapshot())
            finally:invocation_end(dispatch_token)
            raise
        try:
            if token:self.recording.end_operation(token,result=result,source=self.store.snapshot())
            if task_session:self.recording._append(task_session,name+'.return',{'task_id':request.get('task_id'),'loop_id':request.get('loop_id'),'status':result.get('status')},source=self.store.snapshot())
            self.workflow.operations.record(name,request,result,before=before,started=proof_started)
        finally:invocation_end(dispatch_token)
        return result

    def _call(self,name,args=None,*,_external=False):
        args=dict(args or {})
        self.store.refresh()
        if not _external and name in {'export.glb','export.video','project.bundle','workflow.publish'}:
            self.workflow.operations.resolve_pending(self.call)
        expected=args.get('expected_revision');expected_basis=args.get('expected_basis')
        if expected is not None and expected!=self.store.source['revision']:
            from .store import RevisionConflict
            raise RevisionConflict(f'Expected revision {expected}; current is {self.store.source["revision"]}')
        if expected_basis is not None:
            from .provenance import source_basis
            if source_basis(self.store.snapshot(),self.store.project_dir)['fingerprint']!=expected_basis:
                from .store import RevisionConflict
                raise RevisionConflict('Expected source/assets/implementation basis has changed')
        if _external:
            from .actor_region_admission import admit_operation
            admit_operation(self.store.snapshot(),self.store.project_dir,name,args)
        # A retained native scene can occupy several GB. Heavy operations wait
        # for active renders and release that scene before loading another.
        if not _external and name in {'export.glb','project.bundle'}:
            self.store.refresh()
            self.workflow.ensure_observations(self.manager)
        heavy=name in ['recipe.run','model.import','export.glb','project.bundle','physics.sweep','frame.pick','ink.observe'] or (name=='frame.observe' and (args or {}).get('pick'))
        if not _external and heavy:
            with self.manager.external_job():return self.call(name,args,_external=True)
        expected=args.pop('expected_revision',None);expected_basis=args.pop('expected_basis',None)
        self.store.refresh()
        if expected_basis is not None:
            from .provenance import source_basis
            if source_basis(self.store.snapshot(),self.store.project_dir)['fingerprint']!=expected_basis:
                from .store import RevisionConflict
                raise RevisionConflict('Expected source/assets/implementation basis has changed')
        if name=='scene.read' and args.get('scope','full')!='full':
            source=self.store.snapshot();scope=args['scope']
            if scope=='summary':
                entities=[{k:e.get(k) for k in ['id','name','kind','position','rotation','scale','material','visible','parent']} for e in source['entities']]
                return {'revision':source['revision'],'name':source['name'],'units':source['units'],'entities':entities,'materials':[{k:m.get(k) for k in ['id','name','type','roughness','metallic','clearcoat','transmission','fields']} for m in source['materials'].values()],'lights':source['lights'],'camera':source['camera'],'render':source['render'],'timeline':source['timeline'],'workflow':source.get('workflow',{}),'geometry_requirements':source.get('geometry_requirements',{})}
            if scope in ['entities','materials','lights','camera','timeline','assets','workflow','geometry_requirements']:return {'revision':source['revision'],scope:source.get(scope,{})}
            raise ValueError('Unknown scene scope')
        if name in COMMANDS:return self.store.execute(name,args,expected)
        if expected is not None and expected!=self.store.source['revision']:
            from .store import RevisionConflict
            raise RevisionConflict(f'Expected revision {expected}; current is {self.store.source["revision"]}')
        if name in V050_TOOLS:
            from .extension_routes import dispatch
            return dispatch(self,name,args)
        if name=='workflow.status':
            self.workflow.operations.resolve_pending(self.call)
            return self.workflow.status()
        if name=='workflow.observe':
            jobs=self.workflow.ensure_observations(self.manager,cancel_path=args.get('cancel_path'))
            return {'status':'completed','job_ids':jobs,'revision':self.store.source['revision'],
                    'scope':'actual required native observations; final goal acceptance remains separate'}
        if name=='workflow.publish':
            from .provenance import file_sha256
            receipt_path=Path(args['receipt_path']).resolve();record=self.workflow._read_sealed(receipt_path)
            if record.get('kind') not in {'glb','project','video'} or record.get('status') not in {'candidate','completed'}:
                raise ValueError('Publication requires a native artifact validation receipt')
            candidate=Path(record['path']);destination=Path(args.get('path',candidate)).resolve()
            if not candidate.is_file() and destination.is_file():
                prior=self.workflow._read_sealed(str(destination)+'.receipt.json')
                if prior.get('sha256')!=record['sha256'] or prior.get('basis')!=record['basis']:
                    raise ValueError('Publication retry found a different destination artifact')
                candidate=destination
            if file_sha256(candidate)!=record['sha256']:raise ValueError('Native candidate bytes changed before publication')
            job=None
            if args.get('job_id'):
                job=self.job(args['job_id']);bound=job.get('receipt_path') or (job.get('result') or {}).get('receipt_path')
                prior=job.get('publication',{}).get('original_receipt_path')
                owns=bool(bound and Path(bound).resolve()==receipt_path or prior and Path(prior).resolve()==receipt_path)
                if job.get('kind')!='export.video' or job.get('status') not in {'candidate','completed','completed_stale'} or not owns:
                    raise ValueError('Publication job does not own this terminal candidate receipt')
            published=self.workflow.finalize(candidate,record['kind'],observed_validation=record['validation'],
                input_basis=record['basis'],publish_to=destination,cancel_path=args.get('cancel_path'))
            published['receipt_path']=published['path']+'.receipt.json'
            if job is not None:
                result=copy.deepcopy(job.get('result') or {})
                result.update(output_path=published['path'],goal_status=published['status'],acceptance=published['acceptance'],receipt_path=published['receipt_path'])
                if published['status']=='completed':result.pop('candidate_path',None)
                job.update(status=published['status'],goal_status=published['status'],result=result,
                           acceptance=published['acceptance'],receipt_path=published['receipt_path'],
                           publication={'original_receipt_path':str(receipt_path),'receipt_path':published['receipt_path'],'sha256':published['sha256']})
                with self.manager.lock:
                    local=self.manager.jobs.get(job['id'])
                    if local is not None:local.update(job);job=local
                    self.manager._notify(job)
            return published
        if name=='workflow.check':
            self.workflow.operations.resolve_pending(self.call)
            if args.get('observe',True):self.workflow.ensure_observations(self.manager)
            return self.workflow.evaluate()
        if name=='studio.capabilities':
            from .devices import device_report
            from . import __version__
            return {'version':__version__,'platform':platform.platform(),'renderer':'Mitsuba LLVM/Embree and CUDA/OptiX; LuxCore PATHCPU and OpenCL PATHOCL','devices':device_report(),'source_units':'metres Z up','geometry':'Ink pre-pixel mesh, native primitives and imported GLB/glTF/OBJ/PLY','materials':['principled','metal','glass','water','skin','hair','leaf','emissive'],'ai':'External agent through MCP stdio or CLI; no bundled language-model weights','commands':{**COMMANDS,**EXTRA_TOOLS},'render_modes':['native CPU/GPU path tracing','native final PNG and linear EXR','R2 geometry-guided temporal video reconstruction'],'picking':'Primary geometric hit in retained source revision; reflections and shadow causes require additional inspection','workflow':{'automatic':['structural guard','dependency closure','geometry requirements','retained job inputs','final output checks'],'goal_profiles':['generic','asset','reference_asset'],'cps':'canonical versioned state/gate/core kernel; semantic inference owned by connected host','ncl':'accepted deltas and deterministic branches; EngineHost owns physical outcomes','implementation_registry':self.call('capability.list'),'completion':'render completion is separate from current goal acceptance'}}
        if name=='render.devices':
            from .devices import device_report
            return device_report(refresh=bool(args.get('refresh',False)))
        if name=='recipe.run':
            folder=self.store.project_dir/'recipes';folder.mkdir(exist_ok=True)
            if 'code' in args:
                path=folder/('recipe-'+digest(args['code'])[:12]+'.py');path.write_text(args['code'],encoding='utf-8')
            else:path=self.store.resolve(args['path']).resolve()
            if not path.is_file():raise FileNotFoundError(path)
            cancel=Path(args.get('cancel_path',folder/('cancel-'+new_id()+'.request')))
            logdir=folder/'runs'/new_id('run');logdir.mkdir(parents=True);stdout=logdir/'result.json';stderr=logdir/'stderr.txt'
            env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(dict.fromkeys(str(p) for p in sys.path if p))
            command=[sys.executable,'-X','utf8','-m','imaginery.recipe_worker','--project',str(self.store.project_dir),'--script',str(path),'--expected-revision',str(self.store.source['revision'] if expected is None else expected),'--cancel-path',str(cancel)]
            if args.get('input_files') is not None:
                inputs=logdir/'declared-inputs.json';atomic_json(inputs,args['input_files'])
                command+=['--inputs-json',str(inputs)]
            started=time.monotonic();cancelled=False
            with stdout.open('w') as out,stderr.open('w') as err:
                child=subprocess.Popen(command,stdout=out,stderr=err,env=env,**process_group_options())
                while child.poll() is None:
                    if cancel.exists() or time.monotonic()-started>args.get('timeout',300):
                        cancelled=cancel.exists();cancel.touch()
                        terminate_process_tree(child)
                        break
                    time.sleep(.03)
            lines=stdout.read_text(encoding='utf-8').splitlines();result=None
            for line in reversed(lines):
                try:result=json.loads(line);break
                except ValueError:continue
            if result is None:result={'ok':False,'status':'cancelled' if cancelled else 'failed','error':'Recipe cancelled' if cancelled else 'Recipe exceeded timeout or process failed','log':str(stderr)}
            result['run_log']=str(logdir);self.store.refresh();return result
        if name=='scene.validate':
            from .store import validate_source
            validate_source(self.store.source)
            return {'ok':True,'revision':self.store.source['revision'],'entities':len(self.store.source['entities']),'materials':len(self.store.source['materials']),'lights':len(self.store.source['lights']),'source_hash':digest(self.store.source)}
        if name=='render.start':
            jid=self.manager.submit(self.store.snapshot(),self.store.project_dir,args.get('settings',{}),detached=not args.get('wait',False))
            if args.get('wait',False):return self.manager.wait(jid,timeout=args.get('timeout',7200))
            return self.manager.status(jid)
        if name=='render.cancel':return self.manager.cancel(args['job_id'])
        if name=='render.resume':
            jid=self.manager.resume(args['job_id'],detached=not args.get('wait',False))
            return self.manager.wait(jid,timeout=args.get('timeout',7200)) if args.get('wait',False) else self.manager.status(jid)
        if name=='render.status':return self.job(args['job_id'])
        if name=='render.list':return self.list_jobs()
        if name in ['frame.observe','frame.pick']:
            job=self.job(args.get('job_id','latest'));out=Path(job['output_dir'])
            meta=json.loads((out/'frame.json').read_text(encoding='utf-8'));compiled=json.loads((out/'snapshot.json').read_text(encoding='utf-8'))
            result={'job_id':job['id'],'revision':meta['revision'],'current_revision':self.store.source['revision'],'is_current':job.get('is_current',False),'input_basis':job.get('input_basis'),'dimensions':meta['dimensions'],'camera':meta['camera'],'image_path':str(out/'frame.png'),'source_hash':compiled.get('source_hash'),'hit_semantics':'primary camera ray, not reflected object or shadow-light attribution'}
            if name=='frame.pick' or args.get('pick',False):
                from .query_worker import run_native_query
                x=args.get('x',meta['width']/2);y=args.get('y',meta['height']/2)
                result['pick']=run_native_query({'operation':'pick','snapshot':compiled,'x':x,'y':y,'width':meta['width'],'height':meta['height']},self.store.project_dir)
                eid=result['pick'].get('entity_id')
                if eid:
                    retained_source=json.loads((out/'source.json').read_text(encoding='utf-8')) if (out/'source.json').exists() else compiled
                    result['source_entity']=next((e for e in retained_source['entities'] if e['id']==eid),None)
            if args.get('roi'):
                from PIL import Image
                x,y,w,h=[int(v) for v in args['roi']]
                if w<=0 or h<=0:raise ValueError('ROI size must be positive')
                box=[max(0,x),max(0,y),min(meta['width'],x+w),min(meta['height'],y+h)]
                if box[0]>=box[2] or box[1]>=box[3]:raise ValueError('ROI must overlap the native image')
                p=out/('roi-'+digest(box)[:12]+'.png');Image.open(out/'frame.png').crop(box).save(p)
                result.update(image_path=str(p),roi=box,roi_scale='one source pixel per image pixel; no resize')
            return result
        if name=='model.import':
            from .assets import import_model
            imported=import_model(args['path'],self.store.project_dir,asset_id=args.get('asset_id'),material_overrides=args.get('material_overrides'),import_options=args.get('import_options'))
            # The entire import is a single transaction and a single undo step.
            return self.store.execute('source.merge',{'entities':imported['entities'],'materials':imported['materials'],'assets':imported.get('assets',[]),'metadata':imported.get('metadata',{})},expected)
        if name=='mesh.create':
            import numpy as np,trimesh
            from .meshes import validate_mesh_arrays
            eid=args.get('id',new_id('mesh'))
            checked=validate_mesh_arrays(args['vertices'],args['faces'],args.get('normals'),args.get('uv'))
            vertices,faces,normals,uv=[checked[k] for k in ('vertices','faces','normals','uv')]
            mesh=trimesh.Trimesh(vertices,faces,process=False)
            if normals is not None:mesh.vertex_normals=normals
            if uv is not None:mesh.visual=trimesh.visual.texture.TextureVisuals(uv=uv)
            path=self.store.project_dir/'geometry'/(eid+'-'+digest(args)[:12]+'.ply');path.write_bytes(trimesh.exchange.ply.export_ply(mesh,include_attributes=True))
            entity={'id':eid,'name':args.get('name',eid),'kind':'mesh','material':args.get('material','default'),'geometry':{'path':str(path.relative_to(self.store.project_dir)),'format':'ply'},'position':args.get('position',[0,0,0]),'rotation':args.get('rotation',[0,0,0]),'scale':args.get('scale',[1,1,1]),'params':{'source_mesh':{'vertices':args['vertices'],'faces':args['faces'],'uv':args.get('uv'),'normals':args.get('normals')}}}
            return self.store.execute('entity.add',{'entity':entity},expected)
        if name=='export.glb':
            from .snapshot import prepare_snapshot
            from .assets import export_glb
            from .provenance import freeze_source,verify_retained
            run_id=uuid.uuid4().hex[:12]
            retained_root=self.store.project_dir/'history'/'workflow'/'exports'/run_id
            authored=freeze_source(self.store.snapshot(),self.store.project_dir,retained_root/'authored')
            input_basis=authored['basis'];source=authored['source']
            mode=args.get('export_mode')
            bindings=source.get('timeline',{}).get('clips',[])
            if mode is None and any((not b.get('enabled',True)) or b.get('start',0)!=0 or b.get('speed',1)!=1 or b.get('clip',0)!=0 for b in bindings):
                mode='animated'
            sample_time=args.get('time',source.get('timeline',{}).get('time',0)) if mode=='static_snapshot' else None
            compiled=prepare_snapshot(source,self.store.project_dir,time=sample_time)
            # Relocate authored and compiled states together so animation
            # bindings and preserved import records retain one path identity.
            captured=freeze_source({'authored':source,'compiled':compiled},self.store.project_dir,retained_root/'consumer')
            source=captured['source']['authored'];compiled=captured['source']['compiled']
            verify_retained(authored['manifest_path']);verify_retained(captured['manifest_path'])
            path=Path(args.get('path',self.store.project_dir/'exports'/'scene.glb')).resolve();path.parent.mkdir(parents=True,exist_ok=True)
            candidate=path.parent/'candidates'/(path.stem+'-'+run_id+path.suffix);candidate.parent.mkdir(parents=True,exist_ok=True)
            result=export_glb(compiled,self.store.project_dir,candidate,export_mode=mode,source_snapshot=source,
                              require_material_fidelity=bool(args.get('require_material_fidelity',False)))
            from .assets import _read_gltf
            document,buffers,images=_read_gltf(candidate)
            verify_retained(authored['manifest_path']);verify_retained(captured['manifest_path'])
            receipt=self.workflow.finalize(candidate,'glb',observed_validation={'consumer':'glTF binary decode','meshes':len(document.get('meshes',[])),'buffers':len(buffers),'images':len(images),'export_report':result,'retained_source_manifest':authored['manifest_path'],'retained_compiled_manifest':captured['manifest_path']},input_basis=input_basis,publish_to=None if args.get('candidate_only') else path)
            actual_path=receipt['path']
            result['path']=actual_path
            actual_sidecar=Path(actual_path).with_suffix('.export.json')
            atomic_json(actual_sidecar,result)
            candidate_sidecar=candidate.with_suffix('.export.json')
            if candidate_sidecar!=actual_sidecar:candidate_sidecar.unlink(missing_ok=True)
            return {'path':actual_path,'requested_path':str(path),'revision':compiled['revision'],'result':result,'status':receipt['status'],'acceptance':receipt['acceptance'],'receipt_path':actual_path+'.receipt.json'}
        if name=='project.bundle':
            from .provenance import source_basis
            input_basis=source_basis(self.store.snapshot(),self.store.project_dir)
            path=Path(args.get('path',self.store.project_dir.parent/(self.store.project_dir.name+'.imaginery.zip'))).resolve()
            candidate=path.parent/'candidates'/(path.stem+'-'+uuid.uuid4().hex[:12]+path.suffix)
            result=bundle_project(self.store,candidate,expected_basis=input_basis)
            receipt=self.workflow.finalize(result['path'],'project',observed_validation={'consumer':'ZIP closure and CRC','files':result.get('files')},input_basis=input_basis,publish_to=None if args.get('candidate_only') else path)
            return {**result,'path':receipt['path'],'requested_path':str(path),'status':receipt['status'],'acceptance':receipt['acceptance'],'receipt_path':receipt['path']+'.receipt.json'}
        if name=='export.video':
            jid=self.manager.submit_export(self.store.snapshot(),self.store.project_dir,args.get('path'),args.get('settings'),detached=not args.get('wait',True),cancel_path=args.get('cancel_path'))
            job=self.manager.wait(jid,timeout=args.get('timeout',7200)) if args.get('wait',True) else self.manager.status(jid)
            if args.get('wait',True):job={**job.get('result',{}),**job}
            return job
        if name=='physics.sweep':
            from .physics import CollisionWorld
            from .snapshot import prepare_snapshot
            compiled=prepare_snapshot(self.store.snapshot(),self.store.project_dir)
            return CollisionWorld(compiled,self.store.project_dir).sweep_capsule(args['start'],args['end'],args.get('radius',.22),args.get('height',1.75),args.get('max_step',.02))
        raise KeyError(name)

    def job(self,jid):
        if jid=='latest':
            jobs=[j for j in self.list_jobs() if j.get('kind','render')=='render' and j.get('status') in ['completed','completed_stale'] and (Path(j['output_dir'])/'frame.json').is_file()]
            if not jobs:raise ValueError('No completed render in this project')
            return max(jobs,key=lambda j:j.get('finished_at') or 0)
        job=self.manager.status(jid,self.store.project_dir)
        if Path(job['project_dir']).resolve()!=self.store.project_dir.resolve():raise ValueError('Render job belongs to another project')
        return job

    def list_jobs(self):
        return self.manager.list_jobs(self.store.project_dir)

def bundle_project(store,output_path,expected_basis=None):
    """Shared portable producer; retained as the public import for old callers."""
    from .portability import bundle_project as produce_bundle
    return produce_bundle(store,output_path,expected_basis=expected_basis)


def tool_definitions():
    vec={'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3}
    obj={'type':'object','additionalProperties':True};id={'type':'string','minLength':1};number={'type':'number'}
    entity={'type':'object','properties':{'id':id,'name':id,'kind':{'type':'string','enum':['box','sphere','cylinder','rectangle','disk','wall','terrain','stairs','frame','arch','rock','boolean','mesh','curves']},'position':vec,'rotation':vec,'scale':vec,'material':id,'params':obj,'geometry':obj,'visible':{'type':'boolean'},'tags':{'type':'array','items':{'type':'string'}}},'additionalProperties':True}
    settings={'type':'object','properties':{'backend':{'enum':['auto','mitsuba','luxcore']},'device':{'type':'string','pattern':'^(auto|cpu|gpu|cuda(:[0-9]+)?|opencl(:[0-9]+)?)$'},'width':{'type':'integer','minimum':1,'maximum':16384},'height':{'type':'integer','minimum':1,'maximum':16384},'spp':{'type':'integer','minimum':1},'max_depth':{'type':'integer'},'denoise':{'type':'boolean'},'integrator':{'enum':['path','volpath']},'batch_spp':{'type':'integer','minimum':1},'tile_size':{'type':'integer','minimum':1}},'additionalProperties':True}
    settings['properties'].update(reconstruction={'enum':['r2','oidn','off']},warmup_frames={'type':'integer','minimum':0,'maximum':32},temporal_samples={'type':'integer','minimum':1,'maximum':32},r2={'type':'object'},resume={'type':'boolean'},frame_workers={'type':'integer','minimum':1,'maximum':4,'default':1})
    schemas={
     'scene.read':({'scope':{'enum':['summary','full','entities','materials','lights','camera','timeline','assets','workflow','geometry_requirements'],'default':'summary'}},[]),
     'workflow.configure':({'goal':obj,'criteria':{'type':'array','items':obj},'cps':obj,'new_goal':{'type':'boolean','default':False}},[]),
     'workflow.check':({'observe':{'type':'boolean','default':True}},[]),'workflow.status':({},[]),
     'workflow.observe':({'cancel_path':id},[]),
     'workflow.publish':({'receipt_path':id,'path':id,'job_id':id,'cancel_path':id},['receipt_path']),
     'repair.begin':({'contract':{'type':'object','properties':{'allowed_targets':obj,'protected_targets':{'type':'array','items':id},'reason':{'type':'string'}},'required':['allowed_targets'],'additionalProperties':True}},['contract']),
     'repair.end':({'reason':{'type':'string'}},[]),
     'ncl.commit':({'event_id':id,'branch':id,'kind':{'enum':['authored_canon','subjective']},'delta':obj,'actor_id':id,'stimulus_refs':{'type':'array','items':id},'expected_version':{'type':'integer','minimum':0}},['event_id','delta','expected_version']),
     'ncl.branch':({'name':id,'parent':id,'expected_version':{'type':'integer','minimum':0},'activate':{'type':'boolean','default':True}},['name','expected_version']),
     'ncl.replay':({'branch':id},[]),
     'source.replace':({'source':obj,'script':id},['source']),
     'recipe.run':({'path':id,'code':{'type':'string'},'input_files':{'type':'object','additionalProperties':{'type':'string'}},'timeout':number,'cancel_path':id},[]),
     'source.merge':({'entities':{'type':'array','items':entity},'materials':obj,'assets':{'type':'array','items':obj}},['entities','materials']),
     'entity.add':({'entity':entity},['entity']),
     'entity.update':({'id':id,'patch':entity},['id','patch']),
     'entity.remove':({'id':id},['id']),'entity.duplicate':({'id':id,'offset':vec},['id']),
     'material.add':({'id':id,'material':obj},['material']),'material.update':({'id':id,'patch':obj},['id','patch']),
     'light.add':({'light':obj},['light']),'light.update':({'id':id,'patch':obj},['id','patch']),'light.remove':({'id':id},['id']),
     'camera.set':({'patch':{'type':'object','properties':{'position':vec,'target':vec,'fov':number,'exposure':number,'aperture_radius':number,'focus_distance':number,'profile':{'enum':['neutral','bodycam','cinematic']}},'additionalProperties':True}},['patch']),
     'environment.set':({'patch':obj},['patch']),'render.set':({'patch':settings},['patch']),'exports.set':({'patch':obj},['patch']),
     'selection.set':({'ids':{'type':'array','items':id}},['ids']),
     'timeline.set':({'patch':obj},['patch']),
     'timeline.key':({'target':id,'property':id,'time':number,'value':{},'remove':{'type':'boolean'}},['target','property','time']),
     'timeline.clip':({'id':id,'patch':obj,'clip':obj,'remove':{'type':'boolean'}},[]),
     'asset.register':({'path':id,'source_url':id,'license':id,'kind':id},['path']),
     'reference.add':({'path':id,'source_url':id,'caption':{'type':'string'}},['path']),
     'annotation.add':({'text':{'type':'string'},'job_id':id,'roi':{'type':'array','items':number,'minItems':4,'maxItems':4}},['text']),
     'render.start':({'settings':settings,'wait':{'type':'boolean','default':False},'timeout':number},[]),
     'render.status':({'job_id':id},['job_id']),'render.cancel':({'job_id':id},['job_id']),
     'render.resume':({'job_id':id,'wait':{'type':'boolean','default':False},'timeout':number},['job_id']),
     'render.devices':({'refresh':{'type':'boolean','default':False}},[]),
     'frame.observe':({'job_id':{'type':'string','default':'latest'},'roi':{'type':'array','items':{'type':'integer'},'minItems':4,'maxItems':4,'description':'x,y,width,height in native presented pixels'},'pick':{'type':'boolean'},'x':number,'y':number},[]),
     'frame.pick':({'job_id':{'type':'string','default':'latest'},'x':number,'y':number},['x','y']),
     'model.import':({'path':id,'asset_id':id,'material_overrides':obj,'import_options':obj},['path']),
     'mesh.create':({'id':id,'name':id,'vertices':{'type':'array','items':vec},'faces':{'type':'array','items':{'type':'array','items':{'type':'integer'},'minItems':3,'maxItems':3}},'uv':{'type':'array','items':{'type':'array','items':number,'minItems':2,'maxItems':2}},'normals':{'type':'array','items':vec},'material':id,'position':vec,'rotation':vec,'scale':vec},['vertices','faces']),
     'export.glb':({'path':id,'export_mode':{'enum':['source','animated','static_snapshot']},'time':number,'require_material_fidelity':{'type':'boolean','default':False}},[]),'project.bundle':({'path':id},[]),'export.video':({'path':id,'settings':settings,'cancel_path':id,'wait':{'type':'boolean','default':True},'timeout':number},[]),
     'physics.sweep':({'start':vec,'end':vec,'radius':number,'height':number,'max_step':number},['start','end'])}
    from .tool_schemas_v050 import schemas as v050_schemas
    schemas.update(v050_schemas())
    for name in V050_TOOLS:schemas.setdefault(name,({},[]))
    definitions=[]
    for name,description in {**COMMANDS,**EXTRA_TOOLS}.items():
        props,required=schemas.get(name,({},[]));props=dict(props)
        if name in COMMANDS and name not in ['scene.read','project.save']:props['expected_revision']={'type':'integer','minimum':0,'description':'Reject a stale edit instead of silently editing another revision'}
        if name in {'recipe.run','export.glb','project.bundle','export.video','render.start'}:
            props['expected_revision']={'type':'integer','minimum':0}
            props['expected_basis']={'type':'string','description':'Source/assets/implementation fingerprint captured when the command was queued'}
        definitions.append({'name':name.replace('.','_'),'description':description,'inputSchema':{'type':'object','properties':props,'required':required,'additionalProperties':True},'annotations':{'readOnlyHint':name in ['scene.read','scene.validate','studio.capabilities','render.devices','render.status','render.list','frame.observe','frame.pick','workflow.status','ncl.replay','authoring.read','authoring.read_image','authoring.inspect','ink.observe'],'destructiveHint':name in ['entity.remove','source.replace'],'idempotentHint':False,'openWorldHint':name=='recipe.run'}})
    return definitions

def serve_mcp(service,instream=None,outstream=None):
    """Newline-delimited JSON-RPC stdio, MCP lifecycle and image observations."""
    import sys
    instream=instream or sys.stdin;outstream=outstream or sys.stdout;initialized=False;ready=False
    names={d['name']:name for d,name in zip(tool_definitions(),{**COMMANDS,**EXTRA_TOOLS})}
    for line in instream:
        message=None
        try:
            message=json.loads(line);method=message.get('method');params=message.get('params',{});rid=message.get('id');result={}
            if method=='initialize':
                from . import __version__
                version=params.get('protocolVersion','2025-06-18');version=version if version in ['2024-11-05','2025-03-26','2025-06-18'] else '2025-06-18'
                result={'protocolVersion':version,'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'imaginery-studio','version':__version__},'instructions':'Read the source and preserve the user goal with workflow_configure. Edit with expected_revision, use repair_begin for a scoped repair, render and observe retained native frames. Required structure, dependency and geometry checks run on ordinary final export; configured view coverage runs automatically. workflow_status separates job completion from goal acceptance and reports unresolved providers. Use ncl_commit only for authored canon or subjective accepted deltas; physical outcomes use world_create/world_step and ncl_project_outcome with signed accepted event identity. Reflections and shadows are not unique primary hits. See docs/AGENT_API.md.'};initialized=True
            elif method=='notifications/initialized':ready=True;continue
            elif method=='ping':result={}
            elif not initialized or not ready:raise ValueError('Complete initialize and notifications/initialized first')
            elif method=='tools/list':result={'tools':tool_definitions()}
            elif method=='tools/call':
                name=names[params['name']]
                try:
                    answer=service.call(name,params.get('arguments',{}));content=[{'type':'text','text':json.dumps(answer,ensure_ascii=False,allow_nan=False)}]
                    if name in {'frame.observe','authoring.observe','authoring.step'} and answer.get('image_path'):
                        payload=Path(answer['image_path']).read_bytes()
                        if name in {'authoring.observe','authoring.step'}:
                            observation=answer.get('observation')
                            expected=([observation[key] for key in ('image_sha256','sha256') if key in observation]
                                      if isinstance(observation,dict) else [])
                            if not expected or any(not isinstance(value,str) or len(value)!=64 for value in expected):
                                raise ValueError('Authoring observation image hash is missing or invalid')
                            actual=hashlib.sha256(payload).hexdigest()
                            if any(value!=actual for value in expected):
                                raise ValueError('Authoring observation image bytes changed')
                        content.append({'type':'image','mimeType':'image/png','data':base64.b64encode(payload).decode()})
                    result={'content':content,'isError':False}
                except Exception as exc:result={'content':[{'type':'text','text':json.dumps({'error':type(exc).__name__,'message':str(exc)})}],'isError':True}
            elif method and method.startswith('notifications/'):continue
            else:raise KeyError('Method not found: '+str(method))
            if rid is not None:outstream.write(json.dumps({'jsonrpc':'2.0','id':rid,'result':result},ensure_ascii=False,allow_nan=False)+'\n');outstream.flush()
        except Exception as exc:
            outstream.write(json.dumps({'jsonrpc':'2.0','id':message.get('id') if isinstance(message,dict) else None,'error':{'code':-32600,'message':str(exc)}})+'\n');outstream.flush()

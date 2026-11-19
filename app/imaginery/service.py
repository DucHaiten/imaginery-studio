"""Shared application operations used by desktop, CLI and MCP agents."""
from __future__ import annotations
import base64,copy,hashlib,json,os,shutil,time,zipfile,subprocess,sys,platform
from pathlib import Path
from .store import ProjectStore,COMMANDS,atomic_json,digest,new_id
from .jobs import RenderManager
from .process_utils import process_group_options, terminate_process_tree

EXTRA_TOOLS={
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

class StudioService:
    def __init__(self,store,manager=None):
        self.store=store;self.manager=manager or RenderManager()
        self.store.subscribe(lambda e:self.manager.set_current_revision(e['revision']))

    def call(self,name,args=None,*,_external=False):
        # A retained native scene can occupy several GB. Heavy operations wait
        # for active renders and release that scene before loading another.
        heavy=name in ['recipe.run','model.import','export.glb','export.video','project.bundle','physics.sweep','frame.pick'] or (name=='frame.observe' and (args or {}).get('pick'))
        if not _external and heavy:
            with self.manager.external_job():return self.call(name,args,_external=True)
        args=dict(args or {});expected=args.pop('expected_revision',None)
        self.store.refresh()
        if name=='scene.read' and args.get('scope','full')!='full':
            source=self.store.snapshot();scope=args['scope']
            if scope=='summary':
                entities=[{k:e.get(k) for k in ['id','name','kind','position','rotation','scale','material','visible','parent']} for e in source['entities']]
                return {'revision':source['revision'],'name':source['name'],'units':source['units'],'entities':entities,'materials':[{k:m.get(k) for k in ['id','name','type','roughness','metallic','clearcoat','transmission','fields']} for m in source['materials'].values()],'lights':source['lights'],'camera':source['camera'],'render':source['render'],'timeline':source['timeline']}
            if scope in ['entities','materials','lights','camera','timeline','assets']:return {'revision':source['revision'],scope:source[scope]}
            raise ValueError('Unknown scene scope')
        if name in COMMANDS:return self.store.execute(name,args,expected)
        if expected is not None and expected!=self.store.source['revision']:
            from .store import RevisionConflict
            raise RevisionConflict(f'Expected revision {expected}; current is {self.store.source["revision"]}')
        if name=='studio.capabilities':
            from .devices import device_report
            return {'version':'0.3.0','platform':platform.platform(),'renderer':'Mitsuba LLVM/Embree and CUDA/OptiX; LuxCore PATHCPU and OpenCL PATHOCL','devices':device_report(),'source_units':'metres Z up','geometry':'Ink pre-pixel mesh, native primitives and imported GLB/glTF/OBJ/PLY','materials':['principled','metal','glass','water','skin','hair','leaf','emissive'],'ai':'External agent through MCP stdio or CLI; no bundled language-model weights','commands':{**COMMANDS,**EXTRA_TOOLS},'render_modes':['native CPU/GPU path tracing','native final PNG and linear EXR','R2 geometry-guided temporal video reconstruction'],'picking':'Primary geometric hit in retained source revision; reflections and shadow causes require additional inspection'}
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
            jid=self.manager.submit(self.store.snapshot(),self.store.project_dir,args.get('settings',{}))
            if args.get('wait',False):return self.manager.wait(jid,timeout=args.get('timeout',7200))
            return self.manager.status(jid)
        if name=='render.cancel':return self.manager.cancel(args['job_id'])
        if name=='render.status':return self.job(args['job_id'])
        if name=='render.list':return self.list_jobs()
        if name in ['frame.observe','frame.pick']:
            job=self.job(args.get('job_id','latest'));out=Path(job['output_dir'])
            meta=json.loads((out/'frame.json').read_text(encoding='utf-8'));compiled=json.loads((out/'snapshot.json').read_text(encoding='utf-8'))
            result={'job_id':job['id'],'revision':meta['revision'],'current_revision':self.store.source['revision'],'is_current':meta['revision']==self.store.source['revision'],'dimensions':meta['dimensions'],'camera':meta['camera'],'image_path':str(out/'frame.png'),'source_hash':compiled.get('source_hash'),'hit_semantics':'primary camera ray, not reflected object or shadow-light attribution'}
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
                x=max(0,x);y=max(0,y);box=[x,y,min(meta['width'],x+w),min(meta['height'],y+h)]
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
            eid=args.get('id',new_id('mesh'));vertices=np.asarray(args['vertices'],dtype=float);faces=np.asarray(args['faces'],dtype=int)
            if vertices.ndim!=2 or vertices.shape[1]!=3 or faces.ndim!=2 or faces.shape[1]!=3:raise ValueError('Mesh requires Nx3 vertices and Mx3 triangle indices')
            if not np.isfinite(vertices).all() or faces.min()<0 or faces.max()>=len(vertices):raise ValueError('Invalid vertex or triangle index')
            mesh=trimesh.Trimesh(vertices,faces,process=False)
            if args.get('normals') is not None:mesh.vertex_normals=np.asarray(args['normals'])
            if args.get('uv') is not None:mesh.visual=trimesh.visual.texture.TextureVisuals(uv=np.asarray(args['uv']))
            path=self.store.project_dir/'geometry'/(eid+'-'+digest(args)[:12]+'.ply');path.write_bytes(trimesh.exchange.ply.export_ply(mesh,include_attributes=True))
            entity={'id':eid,'name':args.get('name',eid),'kind':'mesh','material':args.get('material','default'),'geometry':{'path':str(path.relative_to(self.store.project_dir)),'format':'ply'},'position':args.get('position',[0,0,0]),'rotation':args.get('rotation',[0,0,0]),'scale':args.get('scale',[1,1,1]),'params':{'source_mesh':{'vertices':args['vertices'],'faces':args['faces'],'uv':args.get('uv'),'normals':args.get('normals')}}}
            return self.store.execute('entity.add',{'entity':entity},expected)
        if name=='export.glb':
            from .snapshot import prepare_snapshot
            from .assets import export_glb
            compiled=prepare_snapshot(self.store.snapshot(),self.store.project_dir)
            path=Path(args.get('path',self.store.project_dir/'exports'/'scene.glb'));path.parent.mkdir(parents=True,exist_ok=True)
            result=export_glb(compiled,self.store.project_dir,path)
            return {'path':str(path),'revision':compiled['revision'],'result':result}
        if name=='project.bundle':return bundle_project(self.store,Path(args.get('path',self.store.project_dir.parent/(self.store.project_dir.name+'.imaginery.zip'))))
        if name=='export.video':
            from .video import export_video
            return export_video(self.store.snapshot(),self.store.project_dir,args.get('path'),args.get('settings'),args.get('cancel_path'))
        if name=='physics.sweep':
            from .physics import CollisionWorld
            from .snapshot import prepare_snapshot
            compiled=prepare_snapshot(self.store.snapshot(),self.store.project_dir)
            return CollisionWorld(compiled,self.store.project_dir).sweep_capsule(args['start'],args['end'],args.get('radius',.22),args.get('height',1.75),args.get('max_step',.02))
        raise KeyError(name)

    def job(self,jid):
        if jid=='latest':
            jobs=[j for j in self.list_jobs() if j.get('status') in ['completed','completed_stale']]
            if not jobs:raise ValueError('No completed render in this project')
            return max(jobs,key=lambda j:j.get('finished_at') or 0)
        if jid in self.manager.jobs:
            job=self.manager.status(jid)
            if job['project_dir']!=str(self.store.project_dir):raise ValueError('Render job belongs to another project')
            return job
        path=self.store.project_dir/'renders'/jid/'job.json'
        job=json.loads(path.read_text(encoding='utf-8'));job['output_dir']=str(path.parent);job['project_dir']=str(self.store.project_dir);return job

    def list_jobs(self):
        jobs={}
        for path in (self.store.project_dir/'renders').glob('*/job.json'):
            try:
                job=json.loads(path.read_text(encoding='utf-8'));job['output_dir']=str(path.parent);job['project_dir']=str(self.store.project_dir);jobs[job['id']]=job
            except (ValueError,OSError):continue
        jobs.update({j['id']:j for j in self.manager.list_jobs() if j['project_dir']==str(self.store.project_dir)})
        return sorted(jobs.values(),key=lambda j:j.get('created_at',0))

def bundle_project(store,output_path):
    """Collect referenced source files and normalize paths into one project ZIP."""
    from urllib.parse import unquote,urlparse
    store.execute('project.save');source=store.snapshot();root=store.project_dir;files={};rewritten_json={};asset_root=Path(__file__).resolve().parents[2]/'assets'
    # A retained original.gltf is a byte-provenance archive; only the adjacent
    # canonical source_path has normalized, bundled dependency URIs. Identify
    # this role from metadata, never from a coincidental filename.
    archived_sources=set()
    for path in (root/'assets'/'imports').rglob('import.json'):
        metadata=json.loads(path.read_text(encoding='utf-8')).get('metadata',{})
        if metadata.get('original_path'):archived_sources.add((root/metadata['original_path']).resolve())
    def collect(p):
        p=p.resolve()
        if not p.is_file():raise FileNotFoundError('Missing project dependency: '+str(p))
        try:rel=p.relative_to(root).as_posix()
        except ValueError:
            try:rel='assets/'+p.relative_to(asset_root).as_posix()
            except ValueError:rel='assets/external/'+hashlib.sha256(str(p.parent).encode()).hexdigest()[:12]+'/'+p.name
        if rel in files:return rel
        files[rel]=p
        # Keep glTF/OBJ source dependencies next to their source file.
        if p.suffix.lower()=='.gltf' and p not in archived_sources:
            document=json.loads(p.read_text(encoding='utf-8'))
            for item in document.get('buffers',[])+document.get('images',[]):
                uri=item.get('uri','')
                if uri and not uri.startswith('data:'):
                    parsed=urlparse(uri)
                    if parsed.scheme or parsed.netloc:raise ValueError('Project source dependencies must be local: '+uri)
                    collect(p.parent/unquote(uri))
        if p.suffix.lower()=='.json' and p.is_relative_to(root):
            document=json.loads(p.read_text(encoding='utf-8'))
            if p.name=='import.json' and document.get('metadata',{}).get('source_path'):
                metadata=document['metadata']
                for asset in document.get('assets',[]):collect(root/asset['path'])
                for key in ['source_path','original_path']:
                    if metadata.get(key):collect(root/metadata[key])
            # Import records and field manifests use the same project-relative
            # paths as project.json. Recurse and rewrite their dependencies too.
            rewritten_json[rel]=rewrite(document)
        if p.suffix.lower() in ['.obj','.mtl']:
            for line in p.read_text(errors='replace').splitlines():
                fields=line.split()
                if fields and fields[0] in ['mtllib','map_Kd','map_Ks','map_Bump','bump','norm'] and len(fields)>1:
                    target=p.parent/fields[-1]
                    if target.is_file():collect(target)
        return rel
    def rewrite(value):
        if isinstance(value,dict):return {k:rewrite(v) for k,v in value.items()}
        if isinstance(value,list):return [rewrite(v) for v in value]
        if isinstance(value,str) and len(value)<4096 and not value.startswith(('https://','http://','data:')):
            try:
                p=Path(value);p=p if p.is_absolute() else root/p
                exists=p.is_file()
            except (OSError,ValueError):return value
            # Fail if an existing source declares a missing dependency. Do not
            # turn errors from collect() into an apparently valid partial ZIP.
            if exists:return collect(p)
        return value
    portable=rewrite(source);history=rewrite({'undo':store.history,'redo':store.redo_stack})
    for path in (root/'recipes').rglob('*.py'):collect(path)
    output_path=Path(output_path).resolve();output_path.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output_path,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as z:
        z.writestr('project.json',json.dumps(portable,ensure_ascii=False,indent=2))
        z.writestr('history/undo.json',json.dumps(history,ensure_ascii=False,indent=2))
        for name,path in files.items():
            if name in rewritten_json:z.writestr(name,json.dumps(rewritten_json[name],ensure_ascii=False,indent=2))
            else:z.write(path,name)
        z.writestr('README.txt','Open this folder with Imaginery Studio. Editable source, metres, Z up.\n')
    return {'path':str(output_path),'revision':source['revision'],'files':len(files)+3,'bytes':output_path.stat().st_size,'sha256':hashlib.sha256(output_path.read_bytes()).hexdigest()}

def tool_definitions():
    vec={'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3}
    obj={'type':'object','additionalProperties':True};id={'type':'string','minLength':1};number={'type':'number'}
    entity={'type':'object','properties':{'id':id,'name':id,'kind':{'type':'string','enum':['box','sphere','cylinder','rectangle','disk','wall','terrain','stairs','frame','arch','rock','boolean','mesh','curves']},'position':vec,'rotation':vec,'scale':vec,'material':id,'params':obj,'geometry':obj,'visible':{'type':'boolean'},'tags':{'type':'array','items':{'type':'string'}}},'additionalProperties':True}
    settings={'type':'object','properties':{'backend':{'enum':['auto','mitsuba','luxcore']},'device':{'type':'string','pattern':'^(auto|cpu|gpu|cuda(:[0-9]+)?|opencl(:[0-9]+)?)$'},'width':{'type':'integer','minimum':1,'maximum':16384},'height':{'type':'integer','minimum':1,'maximum':16384},'spp':{'type':'integer','minimum':1},'max_depth':{'type':'integer'},'denoise':{'type':'boolean'},'integrator':{'enum':['path','volpath']},'batch_spp':{'type':'integer','minimum':1},'tile_size':{'type':'integer','minimum':1}},'additionalProperties':True}
    settings['properties'].update(reconstruction={'enum':['r2','oidn','off']},warmup_frames={'type':'integer','minimum':0,'maximum':32},temporal_samples={'type':'integer','minimum':2,'maximum':32},r2={'type':'object'},resume={'type':'boolean'})
    schemas={
     'scene.read':({'scope':{'enum':['summary','full','entities','materials','lights','camera','timeline','assets'],'default':'summary'}},[]),
     'source.replace':({'source':obj,'script':id},['source']),
     'recipe.run':({'path':id,'code':{'type':'string'},'timeout':number,'cancel_path':id},[]),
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
     'render.devices':({'refresh':{'type':'boolean','default':False}},[]),
     'frame.observe':({'job_id':{'type':'string','default':'latest'},'roi':{'type':'array','items':{'type':'integer'},'minItems':4,'maxItems':4,'description':'x,y,width,height in native presented pixels'},'pick':{'type':'boolean'},'x':number,'y':number},[]),
     'frame.pick':({'job_id':{'type':'string','default':'latest'},'x':number,'y':number},['x','y']),
     'model.import':({'path':id,'asset_id':id,'material_overrides':obj,'import_options':obj},['path']),
     'mesh.create':({'id':id,'name':id,'vertices':{'type':'array','items':vec},'faces':{'type':'array','items':{'type':'array','items':{'type':'integer'},'minItems':3,'maxItems':3}},'uv':{'type':'array','items':{'type':'array','items':number,'minItems':2,'maxItems':2}},'normals':{'type':'array','items':vec},'material':id,'position':vec,'rotation':vec,'scale':vec},['vertices','faces']),
     'export.glb':({'path':id},[]),'project.bundle':({'path':id},[]),'export.video':({'path':id,'settings':settings,'cancel_path':id},[]),
     'physics.sweep':({'start':vec,'end':vec,'radius':number,'height':number,'max_step':number},['start','end'])}
    definitions=[]
    for name,description in {**COMMANDS,**EXTRA_TOOLS}.items():
        props,required=schemas.get(name,({},[]));props=dict(props)
        if name in COMMANDS and name not in ['scene.read','project.save']:props['expected_revision']={'type':'integer','minimum':0,'description':'Reject a stale edit instead of silently editing another revision'}
        definitions.append({'name':name.replace('.','_'),'description':description,'inputSchema':{'type':'object','properties':props,'required':required,'additionalProperties':True},'annotations':{'readOnlyHint':name in ['scene.read','scene.validate','studio.capabilities','render.devices','render.status','render.list','frame.observe','frame.pick'],'destructiveHint':name in ['entity.remove','source.replace'],'idempotentHint':False,'openWorldHint':name=='recipe.run'}})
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
                version=params.get('protocolVersion','2025-06-18');version=version if version in ['2024-11-05','2025-03-26','2025-06-18'] else '2025-06-18'
                result={'protocolVersion':version,'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'imaginery-studio','version':'0.3.0'},'instructions':'Read scene source, edit with expected_revision, render, observe retained frame and inspect crop/pick. Pixels report actual native renders with recorded backend and device. Reflections/shadows are not treated as unique primary hits. Use source schema in docs/AGENT_API.md.'};initialized=True
            elif method=='notifications/initialized':ready=True;continue
            elif method=='ping':result={}
            elif not initialized or not ready:raise ValueError('Complete initialize and notifications/initialized first')
            elif method=='tools/list':result={'tools':tool_definitions()}
            elif method=='tools/call':
                name=names[params['name']]
                try:
                    answer=service.call(name,params.get('arguments',{}));content=[{'type':'text','text':json.dumps(answer,ensure_ascii=False,allow_nan=False)}]
                    if name=='frame.observe' and answer.get('image_path'):
                        content.append({'type':'image','mimeType':'image/png','data':base64.b64encode(Path(answer['image_path']).read_bytes()).decode()})
                    result={'content':content,'isError':False}
                except Exception as exc:result={'content':[{'type':'text','text':json.dumps({'error':type(exc).__name__,'message':str(exc)})}],'isError':True}
            elif method and method.startswith('notifications/'):continue
            else:raise KeyError('Method not found: '+str(method))
            if rid is not None:outstream.write(json.dumps({'jsonrpc':'2.0','id':rid,'result':result},ensure_ascii=False,allow_nan=False)+'\n');outstream.flush()
        except Exception as exc:
            outstream.write(json.dumps({'jsonrpc':'2.0','id':message.get('id') if isinstance(message,dict) else None,'error':{'code':-32600,'message':str(exc)}})+'\n');outstream.flush()

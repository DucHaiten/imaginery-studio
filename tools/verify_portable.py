#!/usr/bin/env python3
"""Exercise a relocated package with bundled Python, native libraries and Node."""
from pathlib import Path
import argparse,hashlib,json,os,shutil,subprocess,time,uuid

ROOT=Path(__file__).resolve().parents[1]

def verify_manifest(evidence,package_root=ROOT):
    manifest=json.loads((package_root/'runtime/PACKAGE_MANIFEST.json').read_text());errors=[]
    for record in manifest['files']+manifest.get('fonts',[]):
        path=package_root/record['path']
        if not path.is_file():errors.append({'path':record['path'],'error':'missing'});continue
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if path.stat().st_size!=record['bytes'] or actual!=record['sha256']:errors.append({'path':record['path'],'error':'hash or byte size mismatch'})
    report={'status':'passed' if not errors else 'failed','checked_files':len(manifest['files'])+len(manifest.get('fonts',[])),'runtime_bytes':manifest['bytes'],'mismatches':errors,'unresolved_elf_links':manifest['native_dependency_audit']['unresolved_elf_links'],'python_dependency_audit':manifest['python_dependency_audit']}
    (evidence/'manifest-validation.json').write_text(json.dumps(report,indent=2))
    assert not errors,errors
    return report

def main():
    parser=argparse.ArgumentParser(description='Verify bundled Linux CPU runtime, either from a new relocated copy or an existing extracted package.')
    mode=parser.add_mutually_exclusive_group();mode.add_argument('--destination',type=Path,help='Create a relocated copy in a new directory. Existing directories are never removed.');mode.add_argument('--package',type=Path,help='Use an already extracted package directly, without copying or removing it.')
    parser.add_argument('--work-dir',type=Path,help='New directory for test projects and runtime probe; separate from shipped projects.');parser.add_argument('--evidence',type=Path,help='Write verification logs and outputs here.');parser.add_argument('--manifest-only',action='store_true');parser.add_argument('--plan',action='store_true',help='Check entrypoint paths and print the run configuration without hashing, importing native libraries or rendering.');args=parser.parse_args()
    stage=(args.package or args.destination or ROOT.parent/'vm-ui-probe/relocation-clean/Imaginery Studio').resolve()
    source_root=stage if args.package else ROOT
    work=(args.work_dir or stage.parent/('portable-qa-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])).resolve()
    evidence=(args.evidence or (work/'evidence' if args.package else ROOT/'evidence/portable')).resolve()
    entrypoints=['run-studio.sh','start-agent-mcp.sh','launch.py','runtime/cpython/bin/python3.12','runtime/bin/node','runtime/bin/ffmpeg','runtime/lib/libLLVM.so.19.1','runtime/PACKAGE_MANIFEST.json','runtime/native/CURVE_PLUGIN.json','runtime/native/plugins/imaginery_bsplinecurve.so','runtime/python/PySide6/Qt/plugins/platforms/libqoffscreen.so','assets/fonts/DejaVuSans.ttf']
    missing=[name for name in entrypoints if not (source_root/name).is_file()]
    if missing:raise FileNotFoundError('Package entrypoints missing: '+', '.join(missing))
    plan={'mode':'existing extracted package' if args.package else 'new relocated copy','package_root':str(stage),'source_root':str(source_root),'test_workspace':str(work),'evidence':str(evidence),'entrypoints_present':entrypoints,'will_render_native':not args.manifest_only,'uses_bundled_python_isolated':True,'provided_pythonpath':False,'existing_package_is_never_deleted':True,'native_work_executed':False}
    if args.plan:print(json.dumps(plan,indent=2));return
    evidence.mkdir(parents=True,exist_ok=True)
    manifest_check=verify_manifest(evidence,source_root)
    if args.manifest_only:print(json.dumps(manifest_check,indent=2));return
    if not args.package:
        if stage.exists():raise FileExistsError('Choose a new relocation directory: '+str(stage))
        stage.mkdir(parents=True);ignore=shutil.ignore_patterns('__pycache__','*.pyc')
        # Hard links are independent directory entries, not symlinks into source.
        for folder in ['runtime','assets']:shutil.copytree(ROOT/folder,stage/folder,copy_function=os.link,ignore=ignore)
        for folder in ['app','vendor','docs']:shutil.copytree(ROOT/folder,stage/folder,ignore=ignore)
        for name in ['launch.py','run-studio.sh','start-agent-mcp.sh']:shutil.copy2(ROOT/name,stage/name)
    if work.exists() and any(p.name!='evidence' for p in work.iterdir()):raise FileExistsError('Choose a new test workspace: '+str(work))
    work.mkdir(parents=True,exist_ok=True)
    code_paths=sorted((stage/'app/imaginery').rglob('*.py'))+[stage/name for name in ['launch.py','run-studio.sh','start-agent-mcp.sh']]
    code_sha256={str(path.relative_to(stage)):hashlib.sha256(path.read_bytes()).hexdigest() for path in code_paths}
    encoder_sha256=hashlib.sha256((stage/'runtime/bin/ffmpeg').read_bytes()).hexdigest()
    curve_sha256=hashlib.sha256((stage/'runtime/native/plugins/imaginery_bsplinecurve.so').read_bytes()).hexdigest()
    manifest_sha256=hashlib.sha256((stage/'runtime/PACKAGE_MANIFEST.json').read_bytes()).hexdigest()
    env={k:v for k,v in os.environ.items() if not k.startswith(('PYTHON','IMAGINERY','QT_','DRJIT_')) and k!='LD_LIBRARY_PATH'}
    env.update(PATH=str(stage/'runtime/bin')+':/usr/bin:/bin',QT_QPA_PLATFORM='offscreen',IMAGINERY_RENDER_THREADS='2')
    launcher=['/bin/sh',str(stage/'run-studio.sh')];records=[];project=work/'scene'
    def run(argv,name,input=None,timeout=180):
        print('VERIFY',name,flush=True);start=time.monotonic();p=subprocess.run(argv,cwd=stage.parent,env=env,input=input,text=True,capture_output=True,timeout=timeout)
        (evidence/(name+'.stdout.txt')).write_text(p.stdout);(evidence/(name+'.stderr.txt')).write_text(p.stderr)
        rec={'name':name,'returncode':p.returncode,'elapsed_seconds':time.monotonic()-start};records.append(rec)
        if p.returncode:raise RuntimeError(name+' failed: '+p.stderr[-4000:]+p.stdout[-2000:])
        return p.stdout
    def cli(arguments,name):return json.loads(run(launcher+['--cli','--project',str(project)]+arguments,name))
    def command(name,arguments,label):return cli(['command',name,'--args',json.dumps(arguments)],label)
    cli(['create','--name','Portable native CPU verification'],'create')
    command('entity.add',{'entity':{'id':'source-wall','name':'Procedural wall','kind':'wall','position':[0,1,0],'params':{'width':3,'height':2.5,'thickness':.2,'openings':[{'id':'door','kind':'door','width':1,'height':2.05,'x':0,'z':0}]}}},'create-wall')
    command('entity.add',{'entity':{'id':'ground','kind':'rectangle','params':{'size':[10,10]}}},'create-floor')
    command('entity.add',{'entity':{'id':'subject','kind':'sphere','position':[0,2,.55],'params':{'radius':.55}}},'create-subject')
    command('camera.set',{'patch':{'position':[3,-4,2.2],'target':[0,1,1],'fov':45}},'camera')
    command('light.add',{'light':{'id':'key','position':[-1,-1,4],'rotation':[180,0,0],'intensity':12,'size':[2,2]}},'light')
    first=cli(['render','--width','128','--height','80','--spp','4','--denoise'],'native-render-before')
    assert first['status']=='completed',first
    first_snapshot=json.loads((Path(first['output_dir'])/'snapshot.json').read_text());first_geometry=next(e['geometry'] for e in first_snapshot['entities'] if e['id']=='source-wall')
    command('entity.update',{'id':'source-wall','patch':{'params':{'openings':[{'id':'door','kind':'door','width':1.2,'height':2.05,'x':0,'z':0}]}}},'edit-door-width')
    second=cli(['render','--width','128','--height','80','--spp','4','--denoise'],'native-render-after');assert second['status']=='completed',second
    second_snapshot=json.loads((Path(second['output_dir'])/'snapshot.json').read_text());second_geometry=next(e['geometry'] for e in second_snapshot['entities'] if e['id']=='source-wall')
    assert first_geometry['sha256']!=second_geometry['sha256'];assert second_geometry['pixel_bake'] is False
    for name in ['frame.png','linear.exr','frame.json','snapshot.json']:shutil.copy2(Path(second['output_dir'])/name,evidence/name)
    observe=command('frame.observe',{'job_id':second['id'],'roi':[20,10,64,48],'pick':True},'observe-retained-frame')
    assert observe['revision']==second['revision']
    glb=command('export.glb',{'path':str(project/'exports/portable.glb')},'geometry-glb-export')
    assert glb['result']['meshes']==3 and Path(glb['path']).stat().st_size>100
    collision=command('physics.sweep',{'start':[1,-.5,.002],'end':[1,2,.002]},'native-fcl-collision')
    assert collision['blocked'] and 'source-wall' in [hit['entity_id'] for hit in collision['hits']]
    bundle=command('project.bundle',{'path':str(project/'exports/portable.zip')},'project-zip-export')
    assert bundle['bytes']>100
    import_project=work/'import'
    run(launcher+['--cli','--project',str(import_project),'create'],'import-project-create')
    imported=json.loads(run(launcher+['--cli','--project',str(import_project),'command','model.import','--args',json.dumps({'path':str(stage/'assets/library/models/lee_perry_smith_original/head.OBJ'),'asset_id':'portable-head'})],'offline-source-import'))
    imported_source=json.loads((import_project/'project.json').read_text())
    assert imported_source['entities'] and all((import_project/e['geometry']['path']).is_file() for e in imported_source['entities'])
    probe=work/'runtime_probe.py'
    probe.write_text('''from pathlib import Path
import sys,os,json,runpy,subprocess
root=Path(sys.argv[1]).resolve()
runpy.run_path(str(root/'launch.py'),run_name='runtime_probe_bootstrap')
import numpy,scipy,trimesh,pygltflib,PIL,PySide6,shiboken6,mitsuba,drjit,pyoidn,fcl
from PySide6.QtWidgets import QApplication
app=QApplication([])
mitsuba.set_variant('llvm_ad_rgb');drjit.eval(mitsuba.Float([1,2]))
from imaginery.renderer import _native_curve_backend
backend=_native_curve_backend()
curve_path=Path(__file__).with_name('runtime-probe.curves')
curve_path.write_text(chr(10).join(['0 0 0 .01','0 0 .1 .01','0 0 .2 .01','0 0 .3 .01'])+chr(10))
curve=mitsuba.load_dict({'type':backend['plugin'],'filename':str(curve_path)})
interaction=curve.eval_parameterization(mitsuba.Point2f(.25,1),int(mitsuba.RayFlags.All|mitsuba.RayFlags.dNSdUV|mitsuba.RayFlags.dNGdUV))
drjit.eval(interaction.p,interaction.n,interaction.dp_dv)
assert all(numpy.isfinite(numpy.array(value)).all() for value in [interaction.p,interaction.n,interaction.dp_dv])
curve_check={**backend,'primitive_count':curve.primitive_count(),'endpoint_finite':True}
modules={m.__name__:str(Path(m.__file__).resolve()) for m in [numpy,scipy,trimesh,pygltflib,PIL,PySide6,shiboken6,mitsuba,drjit,pyoidn,fcl,json]}
libraries=sorted(set(line.split()[-1] for line in Path('/proc/self/maps').read_text().splitlines() if '.so' in line and line.split()[-1].startswith('/')))
assert str((root/backend['binary']).resolve()) in libraries
print(json.dumps({'executable':sys.executable,'prefix':sys.prefix,'modules':modules,'shared_libraries':libraries,'native_curve_plugin':curve_check,'node':subprocess.check_output([os.environ['IMAGINERY_NODE'],'--version'],text=True).strip(),'llvm_path':os.environ['DRJIT_LIBLLVM_PATH'],'qt_platform':app.platformName(),'sys_path':sys.path},indent=2))
''')
    probe_env=dict(env);probe_env['LD_LIBRARY_PATH']=str(stage/'runtime/lib')
    print('VERIFY module-isolation',flush=True)
    p=subprocess.run([str(stage/'runtime/cpython/bin/python3.12'),'-I',str(probe),str(stage)],cwd=stage.parent,env=probe_env,capture_output=True,text=True,timeout=60)
    assert p.returncode==0,p.stderr;isolation=json.loads(p.stdout);(evidence/'runtime-isolation.json').write_text(json.dumps(isolation,indent=2))
    loaded=list(isolation['modules'].values())+isolation['shared_libraries']
    system_roots=[Path(p) for p in ['/lib','/lib64','/usr/lib','/usr/lib64']]
    leaks=[p for p in loaded if not Path(p).is_relative_to(stage) and not any(Path(p).is_relative_to(base) for base in system_roots)];assert not leaks,leaks
    assert all(Path(p).is_relative_to(stage) for p in isolation['modules'].values())
    command('timeline.key',{'target':'camera','property':'position','time':0,'value':[3,-4,2.2]},'camera-key-start')
    command('timeline.key',{'target':'camera','property':'position','time':1,'value':[3.2,-3.8,2.2]},'camera-key-end')
    video=cli(['export','video',str(project/'exports/portable.mp4'),'--settings',json.dumps({'width':128,'height':80,'spp':2,'batch_spp':2,'denoise':False,'fps':2,'duration':1})],'native-video')
    assert video['status']=='completed' and video['completed_frames']==2,video
    shutil.copy2(project/'exports/portable.mp4',evidence/'portable.mp4');shutil.copy2(project/'exports/portable.json',evidence/'video.json')
    color_code='''from pathlib import Path
import sys,runpy,json,hashlib,subprocess
root=Path(sys.argv[1]).resolve();project=Path(sys.argv[2]).resolve()
runpy.run_path(str(root/'launch.py'),run_name='video_color_probe_bootstrap')
import numpy as np
from PIL import Image
sources=[np.asarray(Image.open(project/f'exports/portable-frames/frame_{i:06d}.png').convert('RGB'),dtype=np.int16) for i in range(2)]
decoders=[root/'runtime/bin/ffmpeg'];records=[]
if Path('/usr/bin/ffmpeg').is_file():decoders.append(Path('/usr/bin/ffmpeg'))
for decoder in decoders:
    command=[str(decoder),'-hide_banner','-loglevel','error','-i',str(project/'exports/portable.mp4'),'-pix_fmt','rgb24','-f','rawvideo','pipe:1']
    decoded=subprocess.run(command,capture_output=True,timeout=30);assert decoded.returncode==0,decoded.stderr.decode(errors='replace')
    assert len(decoded.stdout)==2*80*128*3
    frames=np.frombuffer(decoded.stdout,dtype=np.uint8).reshape(2,80,128,3).astype(np.int16)
    errors=[float(np.mean(np.abs(actual-source))) for actual,source in zip(frames,sources)]
    assert max(errors)<=16,errors
    records.append({'decoder':str(decoder),'decoder_sha256':hashlib.sha256(decoder.read_bytes()).hexdigest(),'frame_mae_255':errors})
print(json.dumps({'status':'passed','scope':'Every decoded RGB frame compared with its original native PNG','frame_count':2,'dimensions':[128,80],'max_mae_threshold_255':16,'decoders':records},indent=2))
'''
    video_colors=json.loads(run([str(stage/'runtime/cpython/bin/python3.12'),'-I','-c',color_code,str(stage),str(project)],'native-video-color-decode'))
    smoke_path=evidence/'studio-relocated.png';run(launcher+['--project',str(project),'--offscreen','--smoke',str(smoke_path)],'qt-smoke',timeout=180);assert smoke_path.is_file()
    messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'portable-qa','version':'1'}}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'scene_read','arguments':{}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'frame_observe','arguments':{'job_id':second['id']}}}]
    raw=run(launcher+['--cli','--project',str(project),'serve-mcp'],'mcp',input='\n'.join(json.dumps(m) for m in messages)+'\n')
    responses=[json.loads(line) for line in raw.splitlines()];assert [r['id'] for r in responses]==[1,2,3,4];assert all('error' not in r for r in responses)
    frame_response=next(r['result'] for r in responses if r['id']==4);assert frame_response['isError'] is False;assert any(c['type']=='image' for c in frame_response['content'])
    report={'status':'passed','relocated_root':str(stage),'mode':plan['mode'],'test_workspace':str(work),'runtime_copy':'existing extracted package; not copied or removed' if args.package else 'independent directory entries using hard links, no symlinks to the development package','pythonpath_provided':False,'path':env['PATH'],'development_paths_loaded':leaks,'commands':records,'native_render':{'before_job':first['id'],'after_job':second['id'],'dimensions':[128,80],'spp':4,'denoise':True,'linear_exr':str(evidence/'linear.exr'),'png':str(evidence/'frame.png')},'geometry_edit':{'before_sha256':first_geometry['sha256'],'after_sha256':second_geometry['sha256'],'door_width_before_m':1,'door_width_after_m':1.2,'node':isolation['node'],'pixel_bake':False},'qt_smoke':str(smoke_path),'mcp_image_observation':True,'native_video_frames':video['completed_frames'],'bundled_ffmpeg':str(stage/'runtime/bin/ffmpeg'),'glb_export':glb['result'],'collision':collision,'project_zip':bundle,'offline_mesh_import':{'source':'Lee Perry-Smith original OBJ','entities':len(imported_source['entities']),'asset_paths_resolve_inside_relocated_project':True}}
    report['code_sha256']=code_sha256;report['code_unchanged_during_verification']=all(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==code_sha256[str(path.relative_to(stage))] for path in code_paths)
    report['native_video_content_check']=video_colors;report['runtime_encoder_sha256']=encoder_sha256;report['runtime_manifest_sha256']=manifest_sha256
    report['runtime_curve_plugin_sha256']=curve_sha256;report['native_curve_plugin']=isolation['native_curve_plugin']
    report['runtime_identity_unchanged_during_verification']=encoder_sha256==hashlib.sha256((stage/'runtime/bin/ffmpeg').read_bytes()).hexdigest() and manifest_sha256==hashlib.sha256((stage/'runtime/PACKAGE_MANIFEST.json').read_bytes()).hexdigest() and curve_sha256==hashlib.sha256((stage/'runtime/native/plugins/imaginery_bsplinecurve.so').read_bytes()).hexdigest()
    assert report['code_unchanged_during_verification'],'Package code changed during verification'
    assert report['runtime_identity_unchanged_during_verification'],'Runtime changed during verification'
    (evidence/'verification.json').write_text(json.dumps(report,indent=2));print('PASS portable CPU runtime',flush=True)

if __name__=='__main__':main()

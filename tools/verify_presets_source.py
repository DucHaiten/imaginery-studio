#!/usr/bin/env python3
"""Create every preset from an empty directory, without rendering or field baking."""
from pathlib import Path
import argparse,contextlib,hashlib,json,os,resource,runpy,subprocess,sys,time,traceback
from urllib.parse import unquote

ROOT=Path(__file__).resolve().parents[1]

def worker(preset_id,destination,evidence):
    runpy.run_path(str(ROOT/'launch.py'),run_name='source_gate_runtime_bootstrap')
    from unittest.mock import patch
    from PIL import ImageFont
    from imaginery import fields,renderer,snapshot
    from imaginery.jobs import RenderManager
    from imaginery.recipes import create_preset
    from imaginery.store import ProjectStore,digest,validate_source
    project=(destination/preset_id).resolve();assert not project.exists(),project
    fonts=[];forbidden_calls=[];original_font=ImageFont.truetype
    def font(font,*args,**kwargs):
        path=Path(font).resolve();assert path.is_file() and path.is_relative_to(ROOT/'assets/fonts'),str(path)
        fonts.append(str(path.relative_to(ROOT)));return original_font(str(path),*args,**kwargs)
    def forbidden(name):
        def reject(*args,**kwargs):
            forbidden_calls.append(name);raise AssertionError('Source-only gate forbids '+name)
        return reject
    start=time.monotonic()
    with contextlib.ExitStack() as stack:
        targets=[(fields,'bake_field_material'),(snapshot,'prepare_snapshot'),(renderer,'build_scene'),(renderer,'_build'),(renderer,'_render_scene'),(renderer,'render_snapshot'),(RenderManager,'submit')]
        for module,name in targets:stack.enter_context(patch.object(module,name,forbidden(module.__name__+'.'+name)))
        stack.enter_context(patch.object(ImageFont,'truetype',font))
        store=create_preset(preset_id,project)
    source=store.snapshot();assert validate_source(source)
    identities=[e['id'] for e in source['entities']]+[l['id'] for l in source['lights']]
    assert len(identities)==len(set(identities)),'Entity/light IDs overlap'
    assert all(mid==material['id'] for mid,material in source['materials'].items())
    asset_ids=[asset['id'] for asset in source['assets']];assert len(asset_ids)==len(set(asset_ids))
    targets=set(identities)|{'camera'}
    assert all(track['target'] in targets for track in source['timeline']['tracks'])
    files={};records={};json_queue=[];checked_json=set();errors=[];archives=[]
    def add_path(value,origin,base=project,inspect_json=False):
        if not isinstance(value,str) or not value:return
        if value.startswith(('http:','https:','data:')):
            errors.append({'origin':origin,'path':value[:150],'error':'Runtime file path is not local'});return
        path=(base/unquote(value)).resolve()
        if not path.is_file():errors.append({'origin':origin,'path':str(path),'error':'Missing source file'});return
        if not (path.is_relative_to(project) or path.is_relative_to(ROOT/'assets')):errors.append({'origin':origin,'path':str(path),'error':'Source path leaves fresh project and bundled assets'});return
        key=str(path);files[key]=path.stat().st_size;records.setdefault(key,[]).append(origin)
        if inspect_json and path.suffix.lower()=='.json' and key not in checked_json:json_queue.append(path)
        if path.suffix.lower()=='.gltf' and not (path.is_relative_to(project) and path.name=='original.gltf'):
            doc=json.loads(path.read_text())
            for kind in ['buffers','images']:
                for index,item in enumerate(doc.get(kind,[])):
                    uri=item.get('uri')
                    if uri and not uri.startswith('data:'):add_path(uri,origin+'/'+kind+'/'+str(index),path.parent)
    def walk(value,origin):
        if isinstance(value,dict):
            for key,child in value.items():
                location=origin+'/'+key
                if isinstance(child,str) and (key=='path' or key.endswith('_path') or key=='import_record'):
                    add_path(child,location,inspect_json=key=='import_record')
                elif key=='textures' and isinstance(child,dict):
                    for role,texture in child.items():
                        if isinstance(texture,str):add_path(texture,location+'/'+role)
                        else:walk(texture,location+'/'+role)
                elif key=='height_map_authoring' and isinstance(child,dict):
                    add_path(child.get('source'),location+'/source');walk(child,location)
                else:walk(child,location)
        elif isinstance(value,list):
            for index,child in enumerate(value):
                if isinstance(child,(dict,list)):walk(child,origin+'/'+str(index))
    walk(source,'source')
    # Import records contain further retained source geometry/texture dependencies.
    while json_queue:
        path=json_queue.pop();key=str(path)
        if key in checked_json:continue
        checked_json.add(key);record=json.loads(path.read_text());walk(record,'record:'+str(path.relative_to(project)))
        metadata=record.get('metadata',{})
        if metadata.get('original_path'):
            original=(project/metadata['original_path']).resolve()
            with original.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
            assert actual==metadata['source_sha256'],'Original archive SHA256 mismatch'
            archives.append({'path':metadata['original_path'],'sha256':actual,'canonical_source':metadata['source_path'],'original_is_provenance_only':True})
    assert not errors,errors
    assert files,'Preset has no source files'
    before=digest(source);saved=store.save();reopened=ProjectStore.open(project);assert validate_source(reopened.source);after=digest(reopened.snapshot());assert before==after==saved['sha256']
    assert not list((project/'renders').iterdir()),'Source creation left render artifacts'
    assert not forbidden_calls
    report={'status':'passed','preset_id':preset_id,'name':source['name'],'project_dir':str(project),'python':sys.executable,'isolated_python':bool(sys.flags.isolated),'elapsed_seconds':time.monotonic()-start,'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,'revision':source['revision'],'entities':len(source['entities']),'lights':len(source['lights']),'materials':len(source['materials']),'assets':len(source['assets']),'unique_entity_and_light_ids':True,'asset_ids_unique':True,'timeline_targets_resolve':True,'validated_source':True,'source_sha256':before,'save_reopen_sha256':after,'source_paths_checked':len(files),'source_file_bytes':sum(files.values()),'missing_source_paths':errors,'archive_hash_checks':archives,'bundled_fonts_used':sorted(set(fonts)),'font_calls':len(fonts),'forbidden_render_or_field_bake_calls':forbidden_calls,'render_directory_empty':True,'files':[{'path':key,'bytes':size,'referenced_by':records[key]} for key,size in sorted(files.items())]}
    (evidence/(preset_id+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:report[k] for k in ['status','preset_id','entities','lights','source_paths_checked','elapsed_seconds','peak_rss_bytes']},ensure_ascii=False),flush=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--destination',type=Path);parser.add_argument('--evidence',type=Path,default=ROOT/'evidence/portable/presets-source');parser.add_argument('--worker');args=parser.parse_args()
    evidence=args.evidence.resolve();evidence.mkdir(parents=True,exist_ok=True)
    destination=(args.destination or ROOT.parent/'vm-ui-probe'/('preset-source-gate-'+time.strftime('%Y%m%d-%H%M%S'))).resolve()
    if args.worker:
        try:worker(args.worker,destination,evidence)
        except Exception:
            error=traceback.format_exc();(evidence/(args.worker+'.failure.txt')).write_text(error);raise
        return
    assert not destination.exists(),destination;destination.mkdir(parents=True)
    env={k:v for k,v in os.environ.items() if not k.startswith(('PYTHON','IMAGINERY','QT_','DRJIT_')) and k!='LD_LIBRARY_PATH'}
    env.update(LD_LIBRARY_PATH=str(ROOT/'runtime/lib'),QT_QPA_PLATFORM='offscreen',IMAGINERY_RENDER_THREADS='2',PATH=str(ROOT/'runtime/bin')+':/usr/bin:/bin')
    # Use the same public preset enumeration consumed by the Create scene menu.
    bootstrap="import runpy,json;runpy.run_path("+repr(str(ROOT/'launch.py'))+",run_name='source_gate_bootstrap');from imaginery.recipes import list_presets;print(json.dumps(list_presets()))"
    python=ROOT/'runtime/cpython/bin/python3.12';presets=json.loads(subprocess.check_output([str(python),'-I','-c',bootstrap],env=env,text=True,cwd=destination))
    assert len(presets)==6
    results=[];start=time.monotonic()
    for spec in presets:
        preset_id=spec['id'];print('CREATE SOURCE '+preset_id,flush=True)
        process=subprocess.run([str(python),'-I',str(Path(__file__).resolve()),'--worker',preset_id,'--destination',str(destination),'--evidence',str(evidence)],cwd=destination,env=env,capture_output=True,text=True,timeout=300)
        (evidence/(preset_id+'.stdout.txt')).write_text(process.stdout);(evidence/(preset_id+'.stderr.txt')).write_text(process.stderr)
        print(process.stdout,flush=True)
        if process.returncode:
            print(process.stderr,flush=True);raise RuntimeError('Preset creation failed: '+preset_id)
        result=json.loads((evidence/(preset_id+'.json')).read_text());assert result['status']=='passed';results.append({k:v for k,v in result.items() if k!='files'})
    assert all(r['isolated_python'] and not r['forbidden_render_or_field_bake_calls'] for r in results)
    assert any(r['bundled_fonts_used'] for r in results)
    code_paths=[ROOT/'app/imaginery/recipes.py',ROOT/'app/imaginery/scene_builder.py',ROOT/'app/imaginery/assets.py']+sorted((ROOT/'app/imaginery/scene_builders').glob('*.py'))
    summary={'status':'passed','scope':'Fresh creation of all six public scene presets, source only, from bundled isolated Python','destination':str(destination),'separate_process_per_preset':True,'preset_count':len(results),'elapsed_seconds':time.monotonic()-start,'peak_worker_rss_bytes':max(r['peak_rss_bytes'] for r in results),'native_render_invoked':False,'bake_field_material_invoked':False,'normal_map_convention_conversion_permitted':True,'presets':results,'code_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in code_paths}}
    (evidence/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps({k:summary[k] for k in ['status','preset_count','elapsed_seconds','peak_worker_rss_bytes']},indent=2))

if __name__=='__main__':main()

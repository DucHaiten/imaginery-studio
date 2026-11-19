"""Assemble the complete portable application with referenced project files.

Keeps full source/assets/runtime. Failed jobs named by native regression reports
retain a bounded set of text inputs and logs plus source/snapshot dependencies;
partial render pixels and unreferenced failed attempts are omitted.
"""
import argparse,hashlib,json,os,shutil,stat,tarfile,time,zipfile
from pathlib import Path
from urllib.parse import unquote,urlparse

ROOT=Path(__file__).resolve().parents[1]
SKIP_PARTS={'__pycache__','.pytest_cache','.git'}
FAILED_JOB_EVIDENCE_FILES=frozenset({
    'job.json','frame.json','metadata.json','source.json','snapshot.json',
    'settings.json','progress.json','worker.log','stdout.log','stderr.log',
    'stdout.txt','stderr.txt','error.json','traceback.txt',
})

def import_project_base(path,record):
    """Import record paths are relative to the owning project, not the bundle."""
    metadata=record.get('metadata',{})
    relative=metadata.get('import_record')
    if not relative or not metadata.get('source_path'):return None
    relative=Path(relative)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Invalid import record path: '+str(path))
    base=path.resolve().parents[len(relative.parts)-1]
    if (base/relative).resolve()!=path.resolve():
        raise ValueError('Import record disagrees with its location: '+str(path))
    return base

def assemble(stage,archive=None,omit_active_video=False,*,collect_only=False):
    stage=Path(stage).resolve();files={};seen=set();json_seen=set();missing=[];scene_records=[]
    failed_job_refs={};found_failed_jobs=set()
    for report in sorted((ROOT/'evidence').rglob('NATIVE_FIX_REGRESSION.json')):
        job_id=json.loads(report.read_text()).get('original_failed_job')
        if job_id is None:continue
        if not isinstance(job_id,str) or not job_id.startswith('render_') or not job_id[7:].replace('_','').isalnum():
            raise ValueError('Invalid original_failed_job in '+str(report))
        failed_job_refs.setdefault(job_id,[]).append(report.relative_to(ROOT).as_posix())
    # Identify byte-provenance copies by the importer contract. A real source
    # coincidentally named original.gltf must still have its URIs checked.
    archived_gltf=set()
    for folder in ['projects','evidence','assets']:
        for path in (ROOT/folder).rglob('import.json'):
            record=json.loads(path.read_text());base=import_project_base(path,record)
            original=record.get('metadata',{}).get('original_path')
            if base and original:archived_gltf.add((base/original).resolve())
    active_video=[]
    for p in (ROOT/'evidence').rglob('sequence.json'):
        if json.loads(p.read_text()).get('status') in ['rendering','encoding']:
            active_video.append(p.parent.resolve())
    if active_video and (archive or not omit_active_video):
        raise RuntimeError('Active video output must finish before release assembly: '+str(active_video))
    def add(path):
        path=Path(path).resolve()
        if any(path.is_relative_to(folder) for folder in active_video):return
        if path in seen:return
        seen.add(path)
        if not path.is_file():missing.append(str(path));return
        try:rel=path.relative_to(ROOT)
        except ValueError:
            missing.append('Dependency outside release root: '+str(path));return
        if any(part in SKIP_PARTS for part in rel.parts):return
        files[rel.as_posix()]=path
        # Imported source keeps its adjacent original buffers and images.
        # original.gltf is an exact byte-provenance copy. The adjacent
        # model.gltf is the bundled source with normalized, complete URIs.
        if path.suffix.lower()=='.gltf' and path not in archived_gltf:
            source=json.loads(path.read_text())
            for item in source.get('buffers',[])+source.get('images',[]):
                uri=item.get('uri','')
                if uri and not uri.startswith('data:'):
                    if urlparse(uri).scheme or urlparse(uri).netloc:
                        missing.append('Non-local glTF dependency: '+str(path)+' -> '+uri)
                    else:add(path.parent/unquote(uri))
        if path.name=='import.json':
            record=json.loads(path.read_text());base=import_project_base(path,record)
            if base:
                # All source files, license records and material maps form one
                # import bundle, including originals needed by clip/export.
                for item in record.get('assets',[]):add(base/item['path'])
                for key in ['source_path','original_path']:
                    if record['metadata'].get(key):add(base/record['metadata'][key])
                refs(record,base)
        if path.suffix.lower() in ['.obj','.mtl']:
            for line in path.read_text(errors='replace').splitlines():
                fields=line.split()
                if fields and fields[0] in ['mtllib','map_Kd','map_Ks','map_Bump','bump','norm'] and len(fields)>1:add(path.parent/fields[-1])
    def refs(value,base):
        if isinstance(value,dict):
            for v in value.values():refs(v,base)
        elif isinstance(value,list):
            for v in value:refs(v,base)
        elif isinstance(value,str) and len(value)<4096 and not value.startswith(('http://','https://','data:')):
            try:
                p=Path(value);p=p if p.is_absolute() else base/p
                exists=p.is_file()
            except (OSError,ValueError):return
            if exists:
                add(p)
                # Manifests and import records retain project-relative paths.
                # Follow those references with the same base; malformed or
                # incomplete source records must not become a partial release.
                context=(p.resolve(),base.resolve())
                if p.suffix.lower()=='.json' and context not in json_seen:
                    json_seen.add(context);refs(json.loads(p.read_text()),base)
    for name in ['README.md','CHECKPOINT.txt','REVIEW.html','launch.py','run-studio.sh','start-agent-mcp.sh','BUILD.json','RELEASE_STATUS.json']:
        if (ROOT/name).is_file():add(ROOT/name)
    for folder in ['app','tests','tools','docs','vendor','runtime','assets','governance','preflight','diagnostics']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file():add(p)
    # Diagnostics retain reports, usable renders, screenshots and final media.
    # Test fixture sources are small; their isolated temp project remains evidence.
    for p in (ROOT/'evidence').rglob('*'):
        if p.is_file() and not any(part.startswith('.tmp') for part in p.parts):add(p)
    for project_file in sorted((ROOT/'projects').glob('*/project.json')):
        project=project_file.parent;source=json.loads(project_file.read_text());add(project_file);refs(source,project)
        history=project/'history/undo.json'
        if history.is_file():add(history);refs(json.loads(history.read_text()),project)
        for p in (project/'recipes').rglob('*.py'):add(p)
        successful=[]
        for meta in project.glob('renders/*/frame.json'):
            record=json.loads(meta.read_text())
            if record.get('status')=='completed' and (meta.parent/'frame.png').is_file():
                successful.append((record.get('revision',0),meta.stat().st_mtime,meta,record))
        kept=[]
        if successful:
            # Latest source frame plus any full-size reference frame.
            # Match write_release_state: latest source revision, then largest
            # native capture and sample count. A later low-SPP preview cannot
            # displace the higher-quality capture referenced by BUILD.json.
            quality=lambda r:(r[0],r[3]['dimensions'][0]*r[3]['dimensions'][1],r[3]['settings']['spp'],r[1])
            latest=max(successful,key=quality);chosen=[latest]
            full=[r for r in successful if r[3].get('dimensions')==[3840,2160]]
            if full:
                hero=max(full,key=quality)
                if hero[2]!=latest[2]:chosen.append(hero)
            for _,_,meta,record in chosen:
                for p in meta.parent.iterdir():
                    if p.is_file() and p.name not in ['cancel.request']:add(p)
                snapshot=json.loads((meta.parent/'snapshot.json').read_text());refs(snapshot,project)
                original=meta.parent/'source.json'
                if original.is_file():refs(json.loads(original.read_text()),project)
                kept.append({'job_id':meta.parent.name,'revision':record['revision'],'dimensions':record['dimensions'],'spp':record['settings']['spp']})
        retained_failed=[]
        for job_id,reports in sorted(failed_job_refs.items()):
            job_dir=project/'renders'/job_id
            if not job_dir.is_dir():continue
            if job_id in found_failed_jobs:
                raise ValueError('Ambiguous referenced failed job: '+job_id)
            found_failed_jobs.add(job_id)
            for name in ['job.json','source.json','snapshot.json','settings.json']:
                if not (job_dir/name).is_file():missing.append(str(job_dir/name))
            job_file=job_dir/'job.json'
            job=json.loads(job_file.read_text()) if job_file.is_file() else {}
            if job.get('status')!='failed':
                missing.append('Referenced failed job does not have failed status: '+str(job_dir))
            retained=[]
            for name in sorted(FAILED_JOB_EVIDENCE_FILES):
                p=job_dir/name
                if p.is_file():add(p);retained.append(name)
            # Do not follow output paths in job/progress/error metadata: those
            # may name partial images or buffers. The two scene records carry
            # the actual geometry, material and canonical import dependencies.
            for name in ['source.json','snapshot.json']:
                p=job_dir/name
                if p.is_file():refs(json.loads(p.read_text()),project)
            retained_failed.append({'job_id':job_id,'revision':job.get('revision'),
                                    'status':job.get('status'),'files':retained,'referenced_by':reports})
        scene_records.append({'project':project.name,'source_revision':source['revision'],'entities':len(source['entities']),'materials':len(source['materials']),'retained_frames':kept,'retained_failed_jobs':retained_failed})
    for job_id in sorted(failed_job_refs.keys()-found_failed_jobs):
        missing.append('Referenced failed job is absent from projects: '+job_id)
    if collect_only:
        # Audit the exact selection without creating/changing a staging folder,
        # hashing large assets, or invoking any application/native renderer.
        if archive:raise ValueError('collect_only cannot write an archive')
        return {'files':sorted(files),'scenes':scene_records,'missing_explicit_dependencies':missing,
                'referenced_failed_jobs':failed_job_refs,
                'candidate_only_omitted_active_video':[p.relative_to(ROOT).as_posix() for p in active_video]}
    stage.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for i,(relative,path) in enumerate(sorted(files.items())):
        dest=stage/relative;dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists():dest.unlink()
        # Copy source JSON and Python separately so a subsequent editor cannot
        # mutate a release through a shared inode. Large immutable assets can be
        # linked while staging; ZIP stores their bytes independently.
        if path.suffix.lower() in ['.py','.json','.jsonl','.ndjson','.md','.txt','.html','.sh']:
            shutil.copy2(path,dest)
        else:
            try:os.link(path,dest)
            except OSError:shutil.copy2(path,dest)
        h=hashlib.sha256()
        with path.open('rb') as f:
            for part in iter(lambda:f.read(4*1024*1024),b''):h.update(part)
        manifest.append({'path':relative,'bytes':path.stat().st_size,'sha256':h.hexdigest()})
    names={x['path'] for x in manifest}|{'RELEASE_MANIFEST.json'}
    # Staging is a dedicated release directory, so drop stale files from an
    # earlier assembly. Never touch the development projects or evidence.
    for p in stage.rglob('*'):
        if p.is_file() and p.relative_to(stage).as_posix() not in names:p.unlink()
    record={'schema_version':1,'product':'Imaginery Studio VM','version':'0.1.0','created_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
            'file_count':len(manifest),'uncompressed_bytes':sum(x['bytes'] for x in manifest),'files':manifest,'scenes':scene_records,
            'packaging_policy':'full source, runtime, source assets and referenced project/history/retained-frame dependencies; failed jobs named by native regression reports retain whitelisted text inputs/logs and source/snapshot dependencies; partial pixels, other failed jobs and superseded transient caches omitted; archive paths hold independent files so recipe and asset edits cannot change another path through a hard link',
            'failed_job_evidence_policy':{'references':'evidence/**/NATIVE_FIX_REGRESSION.json:original_failed_job',
                                          'filename_whitelist':sorted(FAILED_JOB_EVIDENCE_FILES),
                                          'dependency_records':['source.json','snapshot.json'],
                                          'partial_images_and_pixel_buffers':False},
            'candidate_only_omitted_active_video':[p.relative_to(ROOT).as_posix() for p in active_video],
            'missing_explicit_dependencies':missing}
    (stage/'RELEASE_MANIFEST.json').write_text(json.dumps(record,ensure_ascii=False,indent=2))
    if missing:raise RuntimeError('Missing source dependencies: '+str(missing))
    if archive:
        archive=Path(archive).resolve();archive.parent.mkdir(parents=True,exist_ok=True)
        if archive.name.endswith('.tar.gz'):
            # Equal contents do not imply shared edit ownership. In particular,
            # recipe source/history and project/catalog textures must remain
            # independent after extraction. Do not encode content hard links.
            with tarfile.open(archive,'w:gz',compresslevel=4,dereference=True) as tar:
                for p in sorted(stage.rglob('*')):
                    if not p.is_file():continue
                    relative=p.relative_to(stage).as_posix();name='Imaginery_Studio_VM/'+relative
                    info=tar.gettarinfo(str(p),arcname=name)
                    with p.open('rb') as contents:tar.addfile(info,contents)
        else:
            with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=4,allowZip64=True) as z:
                for p in sorted(stage.rglob('*')):
                    if p.is_file():z.write(p,'Imaginery_Studio_VM/'+p.relative_to(stage).as_posix())
        h=hashlib.sha256()
        with archive.open('rb') as f:
            for part in iter(lambda:f.read(4*1024*1024),b''):h.update(part)
        print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'sha256':h.hexdigest(),'files':len(manifest),'uncompressed_bytes':record['uncompressed_bytes']}),flush=True)
    else:print(json.dumps({'stage':str(stage),'files':len(manifest),'uncompressed_bytes':record['uncompressed_bytes'],'scenes':scene_records}),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--stage',type=Path,required=True);p.add_argument('--archive',type=Path);p.add_argument('--omit-active-video',action='store_true',help='Prepare a test candidate while a video is rendering. A final archive never permits active output.');a=p.parse_args();assemble(a.stage,a.archive,a.omit_active_video)

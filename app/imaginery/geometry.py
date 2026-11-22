"""Deterministic Ink compilation with input, implementation and output witnesses."""
from __future__ import annotations
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

INK_COMMIT = "14f79c2d062b101fe5f8f69db46ae7f71b801d4a"
ADAPTER_VERSION = 2
COMPILED_KINDS = frozenset({"wall", "terrain", "stairs", "frame", "arch", "rock", "boolean"})
NATIVE_KINDS = frozenset({"box", "sphere", "cylinder", "disk", "rectangle", "mesh", "curves"})

class GeometryError(RuntimeError):
    """Geometry could not be evaluated under its declared contract."""


def _worker_path() -> Path:
    override = os.environ.get("IMAGINERY_INK_WORKER")
    return (Path(override) if override else Path(__file__).resolve().parents[2] / "vendor" / "ink" / "worker.cjs").resolve()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _hash_file(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def compiler_identity():
    """Resolve actual worker and code bytes before either cache lookup.

    The pinned loader's derived bundle is rebuilt from bytes, not trusted by
    mtime. External workers include their code tree and recursively resolved
    literal relative imports. Arbitrary dynamically loaded external code must
    supply IMAGINERY_INK_DEPENDENCIES (JSON path list); otherwise such workers
    are not covered by this compiler's supported dependency contract.
    """
    worker=_worker_path()
    if not worker.is_file():raise GeometryError(f"Ink worker was not found: {worker}")
    node=shutil.which(os.environ.get('IMAGINERY_NODE','node'))
    if not node:raise GeometryError('Node 18 or later is required for Ink source geometry')
    vendor=Path(__file__).resolve().parents[2]/'vendor'/'ink'
    root=worker.parent
    known_loader=root==vendor.resolve() or ((root/'index.js').is_file() and (root/'src'/'kit').is_dir()
                  and _hash_file(root/'index.js')==_hash_file(vendor/'index.js'))
    if known_loader:
        script="""const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=process.argv[1],i=require(path.join(root,'index.js'));
const expected=i.bundle()+'\\nconst SCENES = [];\\n'+i.demos()+'\\nmodule.exports = { SCENES, '+i.EXPORTS+' };\\n';
const target=path.join(root,'dist','standalone.js');
if(!fs.existsSync(target)||fs.readFileSync(target,'utf8')!==expected){fs.mkdirSync(path.dirname(target),{recursive:true});const t=target+'.'+crypto.randomUUID()+'.tmp';fs.writeFileSync(t,expected);fs.renameSync(t,target);}
"""
        result=subprocess.run([node,'-e',script,str(root)],capture_output=True,text=True,timeout=60)
        if result.returncode:raise GeometryError('Unable to verify Ink source bundle: '+result.stderr[-2000:])
    selected={worker}
    for path in root.rglob('*'):
        if path.is_file() and path.suffix.lower() in {'.js','.cjs','.mjs','.json'} and not any(p in {'.git','tests','test','examples'} for p in path.relative_to(root).parts):selected.add(path.resolve())
    declared=os.environ.get('IMAGINERY_INK_DEPENDENCIES')
    if declared:
        declaration=Path(declared).resolve();items=json.loads(declaration.read_text());selected.add(declaration)
        if not isinstance(items,list) or not all(isinstance(x,str) for x in items):raise GeometryError('Ink dependencies must be a JSON array of paths')
        selected.update((declaration.parent/x).resolve() for x in items)
    pending=list(selected);seen=set()
    while pending:
        file=pending.pop()
        if file in seen:continue
        seen.add(file)
        if not file.is_file():raise GeometryError(f'Missing compiler dependency: {file}')
        if file.suffix.lower() not in {'.js','.cjs','.mjs'} or known_loader and file==root/'dist'/'standalone.js':continue
        text=file.read_text(encoding='utf-8')
        for name in re.findall(r"(?:require\s*\(\s*|from\s+)[\"'](\.[^\"']+)[\"']",text):
            base=(file.parent/name).resolve();candidates=[base,Path(str(base)+'.js'),Path(str(base)+'.cjs'),Path(str(base)+'.json'),base/'index.js']
            resolved=next((p for p in candidates if p.is_file()),None)
            if resolved is None:raise GeometryError(f'Unresolved compiler dependency {name} in {file}')
            if resolved not in selected:selected.add(resolved);pending.append(resolved)
    files=[{'file':str(p),'sha256':_hash_file(p)} for p in sorted(selected)]
    result={'schema_version':1,'adapter_version':ADAPTER_VERSION,'worker':str(worker),'node':str(Path(node).resolve()),
            'node_sha256':_hash_file(Path(node).resolve()),'geometry_python_sha256':_GEOMETRY_SOURCE_HASH,
            'geometry_producers_sha256':_hash_file(Path(__file__).with_name('geometry_v050.py')),
            'upstream_reference':INK_COMMIT,'dependency_policy':'code-tree-and-static-relative-imports-plus-declared-files','files':files}
    result['sha256']=hashlib.sha256(_canonical(result)).hexdigest()
    return result


def _inside(directory, relative):
    if not isinstance(relative,str) or not relative:raise GeometryError('Geometry manifest path must be nonempty')
    path=(directory/relative).resolve()
    if not path.is_relative_to(directory.resolve()):raise GeometryError('Geometry manifest escaped its owned output directory')
    return path


def _relative_manifest(manifest: dict, output: Path, project: Path) -> dict:
    result=copy.deepcopy(manifest)
    for key in ('path','binary_path','glb_path','manifest_path'):
        if result.get(key):result[key]=_inside(output,result[key]).relative_to(project).as_posix()
    for part in result.get('parts',[]):part['path']=_inside(output,part['path']).relative_to(project).as_posix()
    return result


def _validate_output(manifest, directory, entity, identity, *, generated=False):
    from .meshes import validate_mesh_arrays
    if not generated:
        payload={key:value for key,value in manifest.items() if key!='manifest_payload_sha256'}
        if manifest.get('manifest_payload_sha256')!=hashlib.sha256(_canonical(payload)).hexdigest():
            raise GeometryError('Geometry cached manifest metadata no longer matches its witness')
    if manifest.get('source_entity_id')!=entity['id'] or manifest.get('pixel_bake') is not False:
        raise GeometryError('Ink output has mismatched source identity or renderer path')
    if not generated and manifest.get('compiler_identity')!=identity['sha256']:
        raise GeometryError('Geometry compiler identity does not match cached output')
    paths=list(dict.fromkeys([manifest.get(k) for k in ('path','binary_path','glb_path')]+[p.get('path') for p in manifest.get('parts',[])]))
    hashes={}
    for name in paths:
        file=_inside(directory,name)
        if not file.is_file():raise GeometryError(f'Geometry output is missing: {file}')
        hashes[name]=_hash_file(file)
    if not generated and hashes!=manifest.get('artifact_hashes'):
        raise GeometryError('Geometry output bytes no longer match the compiled manifest')
    local=copy.deepcopy(manifest)
    arrays=read_mesh_arrays(local,directory)
    require_closed=entity.get('kind') in {'rock','boolean'} or entity.get('params',{}).get('closed') is True
    try:
        checked=validate_mesh_arrays(arrays['positions'],arrays['indices'],arrays.get('normals'),arrays.get('uv'),require_closed=require_closed,report_topology=require_closed)
    except ValueError as exc:raise GeometryError(f"Invalid compiled mesh for {entity['id']}: {exc}") from exc
    if len(arrays['positions'])!=manifest.get('vertex_count') or len(arrays['indices'])!=manifest.get('triangle_count'):
        raise GeometryError('Compiled mesh count differs from its manifest')
    if generated:
        import numpy as np
        import trimesh
        reports=[]
        # Validate the actual render files, not only the parallel binary view.
        for name in dict.fromkeys([manifest['path']]+[part['path'] for part in manifest.get('parts',[])]):
            mesh=trimesh.load(_inside(directory,name),force='mesh',process=False)
            raw=mesh.metadata.get('_ply_raw',{}).get('vertex',{}).get('data')
            names=getattr(getattr(raw,'dtype',None),'names',None) or ()
            normals=np.column_stack([raw[k] for k in ('nx','ny','nz')]) if {'nx','ny','nz'}.issubset(names) else None
            if normals is None:raise GeometryError('Ink render output is missing vertex normals')
            part_checked=validate_mesh_arrays(mesh.vertices,mesh.faces,normals,getattr(mesh.visual,'uv',None))
            if name==manifest['path'] and (not np.array_equal(part_checked['vertices'],arrays['positions']) or not np.array_equal(part_checked['faces'],arrays['indices'])):
                raise GeometryError('Ink render mesh differs from its compiled binary geometry')
            reports.append({'artifact':name,**part_checked['report']})
        manifest['render_mesh_validation']=reports
    manifest['artifact_hashes']=hashes;manifest['compiler_identity']=identity['sha256'];manifest['mesh_validation']=checked['report']
    payload={key:value for key,value in manifest.items() if key!='manifest_payload_sha256'}
    manifest['manifest_payload_sha256']=hashlib.sha256(_canonical(payload)).hexdigest()
    return manifest


def compile_entity(entity: dict, project_dir: str | Path, seed: int = 0, *, compiler=None) -> dict:
    project=Path(project_dir).resolve();project.mkdir(parents=True,exist_ok=True)
    if not isinstance(entity,dict) or not isinstance(entity.get('id'),str) or not entity['id']:raise GeometryError('Geometry entity requires a stable nonempty string ID')
    kind=entity.get('kind')
    if kind in NATIVE_KINDS:
        result=copy.deepcopy(entity.get('geometry',{}));result.setdefault('source_entity_id',entity['id']);result.setdefault('source_kind',kind)
        if kind in {'mesh','curves'}:
            candidate=result.get('path')
            if not candidate or not (project/candidate).is_file():raise GeometryError(f"Imported geometry is missing for {entity['id']}")
        else:result.setdefault('native',True)
        return result
    if kind not in COMPILED_KINDS:raise GeometryError(f'Unsupported geometry kind: {kind}')
    seed=entity.get('procedural_seed',seed)
    if type(seed) is not int:raise GeometryError('Geometry seed must be an integer')
    params=entity.get('params',{})
    identity=compiler or compiler_identity();worker=Path(identity['worker']);node=identity['node']
    source={'id':entity['id'],'kind':kind,'params':copy.deepcopy(params),'material':entity.get('material','default')}
    try:digest=hashlib.sha256(_canonical({'source':source,'seed':seed&0xFFFFFFFF,'compiler_identity':identity['sha256']})).hexdigest()
    except (TypeError,ValueError) as exc:raise GeometryError(f'Geometry source must contain finite JSON values: {exc}') from exc
    label=re.sub(r'[^A-Za-z0-9._-]','_',entity['id'])[:64] or 'entity'
    geometry_root=project/'geometry';geometry_root.mkdir(exist_ok=True);output=geometry_root/f'{label}-{digest[:20]}';cached=output/'manifest.json'
    # Portable projects retain render payloads without compiler intermediates.
    # A payload-only directory is an incomplete cache, just like a corrupt
    # manifest, and must be rebuilt before publishing at this same cache key.
    if output.exists():
        try:
            manifest=_validate_output(json.loads(cached.read_text()),output,entity,identity)
            result=_relative_manifest(manifest,output,project);result['cache_key']=digest;return result
        except (OSError,ValueError,KeyError,GeometryError):
            shutil.rmtree(output)
    temporary=Path(tempfile.mkdtemp(prefix=f'.{label}-',dir=geometry_root))
    try:
        completed=subprocess.run([node,str(worker)],input=json.dumps({'entity':source,'seed':seed&0xFFFFFFFF,'output_dir':str(temporary)},allow_nan=False),text=True,encoding='utf-8',capture_output=True,timeout=180,check=False)
        if completed.returncode:
            try:error=json.loads(completed.stderr.strip()).get('error',completed.stderr)
            except (json.JSONDecodeError,AttributeError):error=completed.stderr[-3000:]
            raise GeometryError(f"Ink could not compile {entity['id']}: {error}")
        # Detect a changed selected implementation during the worker operation.
        for item in identity['files']:
            if not Path(item['file']).is_file() or _hash_file(item['file'])!=item['sha256']:raise GeometryError('Compiler dependency changed during geometry generation')
        from .geometry_v050 import simplify_compiled_manifest
        manifest=simplify_compiled_manifest(json.loads(completed.stdout),temporary,entity)
        manifest=_validate_output(manifest,temporary,entity,identity,generated=True)
        (temporary/'manifest.json').write_text(json.dumps(manifest,indent=2,allow_nan=False))
        try:temporary.rename(output)
        except OSError:
            if not cached.is_file():raise
            manifest=_validate_output(json.loads(cached.read_text()),output,entity,identity)
        result=_relative_manifest(manifest,output,project);result['cache_key']=digest;return result
    except subprocess.TimeoutExpired as exc:raise GeometryError(f"Ink geometry exceeded its job limit for {entity['id']}") from exc
    except (OSError,json.JSONDecodeError,KeyError) as exc:raise GeometryError(f"Geometry transport failed for {entity['id']}: {exc}") from exc
    finally:
        if temporary.exists():shutil.rmtree(temporary)


def read_mesh_arrays(manifest: dict, project_dir: str | Path) -> dict:
    """Read strictly typed, in-range and hash-validated compiled buffers."""
    import numpy as np
    payload=(Path(project_dir)/manifest['binary_path']).read_bytes()
    if hashlib.sha256(payload).hexdigest()!=manifest['sha256']:raise GeometryError('Geometry payload hash does not match its manifest')
    if manifest.get('byte_length',len(payload))!=len(payload):raise GeometryError('Geometry payload byte length mismatch')
    layout=manifest.get('layout',{});expected={'positions':('<f4',3),'normals':('<f4',3),'uv':('<f4',2),'indices':('<u4',3)}
    if set(layout)!=set(expected):raise GeometryError('Geometry layout must describe positions, normals, UV and indices')
    arrays={};ranges=[]
    for name,(dtype,components) in expected.items():
        info=layout[name];offset=info.get('offset');size=info.get('byte_length')
        if info.get('dtype')!=dtype or info.get('components')!=components or type(offset) is not int or type(size) is not int or offset<0 or size<=0 or offset%4 or size%(4*components) or offset+size>len(payload):raise GeometryError(f'Invalid geometry buffer layout for {name}')
        ranges.append((offset,offset+size))
        arrays[name]=np.frombuffer(payload,dtype=dtype,count=size//4,offset=offset).reshape(-1,components)
    ranges.sort()
    if any(a[1]>b[0] for a,b in zip(ranges,ranges[1:])):raise GeometryError('Geometry buffer ranges overlap')
    from .meshes import validate_mesh_arrays
    try:validate_mesh_arrays(arrays['positions'],arrays['indices'],arrays['normals'],arrays['uv'])
    except ValueError as exc:raise GeometryError(str(exc)) from exc
    return arrays

_GEOMETRY_SOURCE_HASH=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

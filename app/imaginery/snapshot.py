"""Compile retained procedural sources into immutable render snapshots."""
from __future__ import annotations
import copy, hashlib, json
from pathlib import Path
from .store import atomic_json, digest, evaluate_timeline

PROCEDURAL_KINDS={'wall','terrain','stairs','frame','arch','rock','boolean'}
MODULE=Path(__file__).resolve().parent
COMPILER_HASH=hashlib.sha256(b''.join((MODULE/name).read_bytes() for name in ['snapshot.py','meshes.py','geometry.py'])+(MODULE.parents[1]/'vendor/ink/worker.cjs').read_bytes()).hexdigest()

def prepare_snapshot(source, project_dir, time=None, progress=None):
    project_dir=Path(project_dir).resolve()
    active=source.get('timeline',{}).get('evaluate',False)
    snapshot=evaluate_timeline(source,source.get('timeline',{}).get('time',0) if time is None else time) if time is not None or active else copy.deepcopy(source)
    original_hash=digest(source)
    if time is not None or active:
        seconds=snapshot.get('timeline',{}).get('time',0)
        for binding in snapshot.get('timeline',{}).get('clips',[]):
            if not binding.get('enabled',True) or seconds<binding.get('start',0):continue
            from .assets import evaluate_imported_clip
            posed=evaluate_imported_clip(binding['import_record'],project_dir,(seconds-binding.get('start',0))*binding.get('speed',1),binding.get('clip',0),binding.get('loop',True))
            lookup={(e['params']['import']['node'],e['params']['import']['primitive']):e for e in posed['entities']}
            for entity in snapshot['entities']:
                if binding.get('entity_ids') and entity['id'] not in binding['entity_ids']:continue
                info=entity.get('params',{}).get('import',{})
                if info.get('asset_id')!=binding['asset_id']:continue
                match=lookup.get((info.get('node'),info.get('primitive')))
                if match:
                    entity['geometry']=copy.deepcopy(match['geometry']);entity['geometry']['source_entity_id']=entity['id']
                    entity['geometry']['evaluated_clip']={'binding_id':binding['id'],'time':seconds,'clip':binding.get('clip',0)}
            if progress:progress({'phase':'animation','clip_id':binding['id'],'time':seconds})
    from .bindings import resolve_opening_bindings
    resolve_opening_bindings(snapshot)
    dirty=[e for e in snapshot['entities'] if e.get('visible',True) and (e['kind'] in PROCEDURAL_KINDS or e.get('params',{}).get('source_mesh') or e.get('params',{}).get('source_rounded_box'))]
    for i,entity in enumerate(dirty):
        from .geometry import compile_entity
        key=digest({'id':entity['id'],'kind':entity['kind'],'params':entity.get('params',{}),'material':entity.get('material'),'seed':source.get('seed',0),'compiler_hash':COMPILER_HASH})
        cache=project_dir/'geometry'/('compiled-'+key[:24]+'.json')
        if cache.exists():
            geometry=json.loads(cache.read_text())
            valid=(project_dir/geometry['path']).exists() and all((project_dir/p['path']).exists() for p in geometry.get('parts',[]) if p.get('path'))
            if not valid:cache.unlink()
        if not cache.exists():
            if entity.get('params',{}).get('source_rounded_box'):
                from .meshes import write_ply,rounded_box
                spec=entity['params']['source_rounded_box'];path=project_dir/'geometry'/('box-'+key[:24]+'.ply');info=write_ply(path,*rounded_box(spec['size'],spec.get('bevel',.008)))
                geometry={'path':str(path.relative_to(project_dir)),'format':'ply','source_entity_id':entity['id'],'vertices':info['vertices'],'triangles':info['triangles'],'bounds':info['bounds']}
            elif entity.get('params',{}).get('source_mesh'):
                from .meshes import write_ply
                m=entity['params']['source_mesh'];path=project_dir/'geometry'/('mesh-'+key[:24]+'.ply')
                info=write_ply(path,m['vertices'],m['faces'],m.get('normals'),m.get('uv'))
                geometry={'path':str(path.relative_to(project_dir)),'format':'ply','source_entity_id':entity['id'],'vertices':info['vertices'],'triangles':info['triangles'],'bounds':info['bounds']}
            else:geometry=compile_entity(entity,project_dir,source.get('seed',0))
            atomic_json(cache,geometry)
        entity['geometry']=geometry
        if progress:progress({'phase':'geometry','entity_id':entity['id'],'completed':i+1,'total':len(dirty)})
    for mid,material in list(snapshot['materials'].items()):
        if not material.get('fields'):continue
        from .fields import bake_field_material
        size=tuple(material.get('field_domain',{}).get('size_m',[2,2]));origin=tuple(material.get('field_domain',{}).get('origin',[0,0,0]))
        key=digest({'material':material,'seed':snapshot.get('seed',0),'domain':size,'origin':origin,'field_code_hash':hashlib.sha256((MODULE/'fields.py').read_bytes()).hexdigest()})
        cache=project_dir/'textures'/('compiled-'+key[:24]+'.json')
        if cache.exists():compiled=json.loads(cache.read_text())
        else:
            compiled=bake_field_material(material,project_dir,seed=snapshot.get('seed',0),resolution=int(material.get('field_resolution',1024)),size_m=size,origin=origin)
            atomic_json(cache,compiled)
        snapshot['materials'][mid]=compiled
        if progress:progress({'phase':'material','material_id':mid})
    snapshot['source_hash']=original_hash
    snapshot['compiled_revision']=source['revision']
    snapshot['compiler']='Imaginery source compiler v1'
    snapshot['compiler_hash']=COMPILER_HASH
    return snapshot

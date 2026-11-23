"""Compile retained procedural sources into immutable render snapshots."""
from __future__ import annotations
import copy, hashlib, json
from pathlib import Path
from .store import atomic_json, digest, evaluate_timeline

PROCEDURAL_KINDS={'wall','terrain','stairs','frame','arch','rock','boolean'}
MODULE=Path(__file__).resolve().parent
COMPILER_HASH=hashlib.sha256(b''.join((MODULE/name).read_bytes() for name in ['snapshot.py','meshes.py','geometry.py','fields.py','bindings.py','physics.py','geometry_v050.py','actors.py','actor_surface.py','authoring_geometry.py','gpu_actor_adapter.py','gpu_deform.py','face_body_composition.py','surface_domain.py','authoring_surface_domain.py','surface_paint.py','authoring_surface_paint.py','material_coordinates.py','appearance_hair.py','appearance_surface_attachment.py','oral_region.py','operation_reads.py'])).hexdigest()

def prepare_snapshot(source, project_dir, time=None, progress=None):
    from .operation_reads import validation_read_scope
    with validation_read_scope():
        return _prepare_snapshot(source, project_dir, time=time, progress=progress)


def _prepare_snapshot(source, project_dir, time=None, progress=None):
    project_dir=Path(project_dir).resolve();project_dir.mkdir(parents=True,exist_ok=True)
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
    from .bindings import resolve_opening_bindings,resolve_field_bindings
    resolve_opening_bindings(snapshot)
    resolve_field_bindings(snapshot)
    from .geometry_v050 import prepare_geometry_sources
    prepare_geometry_sources(snapshot)
    dirty=[e for e in snapshot['entities'] if e.get('visible',True) and (e['kind'] in PROCEDURAL_KINDS or e.get('params',{}).get('source_mesh') or e.get('params',{}).get('source_rounded_box'))]
    from .geometry import compile_entity,compiler_identity
    identity=compiler_identity() if any(e['kind'] in PROCEDURAL_KINDS for e in dirty) else None
    active_compiler_hash=digest({'python':COMPILER_HASH,'ink':identity['sha256'] if identity else None})
    for i,entity in enumerate(dirty):
        params=entity.get('params',{})
        if not (params.get('source_mesh') or params.get('source_rounded_box')):
            # The inner cache is the sole owner of compiled Ink artifacts. It
            # validates implementation identity and every payload on every hit.
            geometry=compile_entity(entity,project_dir,source.get('seed',0),compiler=identity)
        else:
            from .meshes import write_ply,rounded_box
            key=digest({'id':entity['id'],'kind':entity['kind'],'params':params,'material':entity.get('material'),'compiler_hash':active_compiler_hash})
            cache=project_dir/'geometry'/('compiled-'+key[:24]+'.json')
            geometry=None
            if cache.is_file():
                try:
                    candidate=json.loads(cache.read_text())
                    path=(project_dir/candidate['path']).resolve()
                    if not path.is_relative_to(project_dir/'geometry') or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=candidate.get('artifact_sha256'):
                        raise ValueError('Cached source mesh bytes do not match their manifest')
                    geometry=candidate
                except (OSError,ValueError,KeyError,TypeError):
                    geometry=None
            if geometry is None:
                path=project_dir/'geometry'/('mesh-'+key[:24]+'.ply')
                if params.get('source_rounded_box'):
                    spec=params['source_rounded_box'];info=write_ply(path,*rounded_box(spec['size'],spec.get('bevel',.008)))
                else:
                    mesh=params['source_mesh'];info=write_ply(path,mesh['vertices'],mesh['faces'],mesh.get('normals'),mesh.get('uv'))
                geometry={'path':str(path.relative_to(project_dir)),'format':'ply','source_entity_id':entity['id'],'vertices':info['vertices'],'triangles':info['triangles'],'bounds':info['bounds'],
                          'mesh_validation':info['validation'],'artifact_sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
                atomic_json(cache,geometry)
        entity['geometry']=geometry
        if progress:progress({'phase':'geometry','entity_id':entity['id'],'completed':i+1,'total':len(dirty)})
    # Structural validation also covers direct imported mesh paths. Curves have
    # their own representation and are diagnosed as unsupported by collision.
    from .physics import entity_meshes,evaluate_geometry_requirements
    native_diagnostics=[]
    for entity in snapshot['entities']:
        if entity.get('visible',True) and entity['kind']=='mesh' and not entity.get('params',{}).get('source_mesh') and not entity.get('params',{}).get('source_rounded_box'):
            meshes,reason=entity_meshes(entity,project_dir)
            if reason=='unsupported_native_mesh_collider':
                native_diagnostics.append({'entity_id':entity['id'],'type':'native_geometry_validation','status':'unknown',
                                           'reason':'Native renderer owns this format; triangle topology/collider adapter unavailable'})
            elif reason:raise ValueError('Native mesh has no valid compiled representation: '+entity['id'])
    from .geometry_v050 import prepare_geometry_operations
    prepare_geometry_operations(snapshot,project_dir)
    from .appearance_hair import resolve_attachments
    snapshot=resolve_attachments(snapshot,project_dir)
    from .actors import prepare_actor_geometry
    prepare_actor_geometry(snapshot,project_dir)
    from .authoring_surface_domain import compile_surface_domains
    surface_diagnostics=compile_surface_domains(snapshot,source,project_dir)
    from .material_coordinates import compile_material_coordinates
    material_coordinate_diagnostics=compile_material_coordinates(snapshot,source,project_dir)
    for mid,material in list(snapshot['materials'].items()):
        if not material.get('fields'):continue
        from .fields import bake_field_material,field_input_fingerprint,validate_baked_field_material
        size=tuple(material.get('field_domain',{}).get('size_m',[2,2]));origin=tuple(material.get('field_domain',{}).get('origin',[0,0,0]))
        inputs=field_input_fingerprint(material,project_dir)
        key=digest({'material':material,'seed':snapshot.get('seed',0),'domain':size,'origin':origin,'inputs':inputs})
        cache=project_dir/'textures'/('compiled-'+key[:24]+'.json')
        compiled=None
        if cache.is_file():
            try:
                candidate=json.loads(cache.read_text())
                validate_baked_field_material(candidate,project_dir)
                compiled=candidate
            except (OSError,ValueError,KeyError,TypeError):
                compiled=None
        if compiled is None:
            compiled=bake_field_material(material,project_dir,seed=snapshot.get('seed',0),resolution=int(material.get('field_resolution',1024)),size_m=size,origin=origin)
            atomic_json(cache,compiled)
        snapshot['materials'][mid]=compiled
        if progress:progress({'phase':'material','material_id':mid})
    from .authoring_surface_paint import compile_surface_paint
    paint_diagnostics=compile_surface_paint(snapshot,source,project_dir)
    diagnostics=native_diagnostics+surface_diagnostics+material_coordinate_diagnostics+paint_diagnostics
    for entity in snapshot['entities']:
        geometry=entity.get('geometry',{});features=geometry.get('features',{})
        if features.get('undersampled_microdetail'):
            diagnostics.append({'entity_id':entity['id'],'type':'undersampled_microdetail','status':'warning','sampling_spacing_m':features.get('sampling_spacing_m'),
                                'reason':'Requested microdetail wavelength is below twice the grid spacing'})
        if geometry.get('mesh_validation',{}).get('topology'):
            diagnostics.append({'entity_id':entity['id'],'type':'topology','status':'pass','measurement':geometry['mesh_validation']['topology']})
    requirements=evaluate_geometry_requirements(snapshot,project_dir)
    diagnostics.extend(requirements['checks'])
    snapshot['geometry_diagnostics']=diagnostics
    snapshot['geometry_requirements_status']=requirements['status']
    snapshot['geometry_requirements_report']=requirements
    snapshot['compiler_identity']=identity or {'schema_version':1,'scope':'python-native-only','sha256':active_compiler_hash}
    snapshot['source_hash']=original_hash
    snapshot['compiled_revision']=source['revision']
    snapshot['compiler']='Imaginery source compiler v2'
    snapshot['compiler_hash']=active_compiler_hash
    return snapshot

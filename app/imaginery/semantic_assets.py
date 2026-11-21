"""Immutable semantic asset records with typed applicability and copied instances."""
from __future__ import annotations
import copy
import json
import math
from pathlib import Path
import re
import secrets
import time
import uuid
from .store import atomic_json,digest,validate_source
from .provenance import freeze_source,verify_retained,file_sha256,DependencyClosure,RelocationPlan,source_basis
from .file_lock import exclusive_file_lock

def _portable_capture(source,root,directory):
    closure=DependencyClosure(source,root)
    mapping={key:directory/'inputs'/digest(str(Path(key).parent))[:20]/Path(key).name for key in closure.records}
    plan=RelocationPlan(closure,mapping,relative_to=directory)
    retained=plan.materialize()
    for item in retained:item['path']=str(Path(item['path']).relative_to(directory))
    manifest=directory/'closure.json'
    atomic_json(manifest,{'schema_version':1,'kind':'retained_dependency_manifest','paths_relative_to':'manifest','basis':source_basis(source,root),'files':retained})
    verify_retained(manifest)
    return {'source':plan.rewrite(source),'manifest_path':manifest}

def _space_instance(layout,prefix,entity_map,offset):
    layout=copy.deepcopy(layout);mapping=dict(entity_map)
    def collect(value):
        if isinstance(value,dict):
            if isinstance(value.get('id'),str):mapping[value['id']]=prefix+'-'+value['id']
            for key,item in value.items():
                if key!='provenance':collect(item)
        elif isinstance(value,list):
            for item in value:collect(item)
    collect(layout)
    def remap(value):
        if isinstance(value,dict):return {key:(copy.deepcopy(item) if key=='provenance' else remap(item)) for key,item in value.items()}
        if isinstance(value,list):return [remap(item) for item in value]
        return mapping.get(value,value) if isinstance(value,str) else value
    layout=remap(layout);dx,dy,dz=offset
    def rectangle(value):return [value[0]+dx,value[1]+dy,*value[2:]]
    layout['bounds']=rectangle(layout['bounds'])
    layout['constraints']['floor_z']+=dz
    for room in layout['rooms']:room['rect']=rectangle(room['rect']);room['floor_z']+=dz
    for boundary in layout['boundaries']:
        along=offset[boundary['axis']];normal=offset[1-boundary['axis']]
        boundary['start']+=along;boundary['end']+=along;boundary['constant']+=normal
    for portal in layout['portals']:
        portal['center']=[a+b for a,b in zip(portal['center'],offset)];portal['along']+=offset[portal['axis']]
        for point in portal.get('outside_route_points',[]):point[:]=[a+b for a,b in zip(point,offset)]
    hierarchy=layout['hierarchy'];hierarchy['site']['bounds']=rectangle(hierarchy['site']['bounds'])
    if 'street_center_y' in hierarchy['site']:hierarchy['site']['street_center_y']+=dy
    for group in ('parcels','buildings'):
        for item in hierarchy.get(group,[]):
            if 'rect' in item:item['rect']=rectangle(item['rect'])
    for floor in hierarchy.get('floors',[]):floor['z']+=dz
    allocation=layout.get('provenance',{}).get('allocation_options')
    if allocation is not None:allocation['site_bounds']=layout['bounds'];allocation['floor_z']=layout['constraints']['floor_z']
    layout.pop('connectivity',None)
    return layout,mapping


def _measure_asset(source,root,keys):
    """Measure native-consumed geometry and the authored timeline, not labels."""
    import numpy as np
    result={}
    if 'dimensions_m' in keys:
        from .snapshot import prepare_snapshot
        from .physics import entity_meshes,scene_transforms
        snapshot=prepare_snapshot(source,root);transforms,visible=scene_transforms(snapshot);points=[]
        for entity in snapshot['entities']:
            if not visible[entity['id']]:continue
            meshes,reason=entity_meshes(entity,root)
            if reason:raise ValueError('Asset dimension measurement has incomplete geometry coverage: '+reason)
            transform=transforms[entity['id']]
            points.extend(mesh['vertices']@transform[:3,:3].T+transform[:3,3] for mesh in meshes)
        if not points:raise ValueError('Asset has no measurable visible geometry')
        points=np.concatenate(points);low,high=points.min(axis=0),points.max(axis=0)
        result['dimensions_m']=(high-low).tolist();result['bounds_m']=[low.tolist(),high.tolist()]
    if 'duration_s' in keys:
        duration=float(source['timeline']['duration'])
        if not math.isfinite(duration) or duration<=0:raise ValueError('Asset timeline duration must be finite and positive')
        result['duration_s']=duration
    return result


def _bake_asset_dimensions(source,root,scales,bounds):
    """Apply an axis affine map to actual static triangles with normal/UV data."""
    import numpy as np
    import trimesh
    from .snapshot import prepare_snapshot
    from .physics import scene_transforms
    from .meshes import active_geometry_parts,effective_material_id,primitive_mesh_arrays
    if source.get('actors') or source.get('spaces') or source['timeline'].get('tracks') or source['timeline'].get('clips'):
        raise ValueError('Static affine adaptation cannot discard rig, space or time constraints')
    snapshot=prepare_snapshot(source,root);transforms,visibility=scene_transforms(snapshot)
    proposal=copy.deepcopy(source);entities=[];anchor=np.mean(np.asarray(bounds,float),axis=0);scale=np.asarray(scales,float)
    for entity in snapshot['entities']:
        transform=transforms[entity['id']];linear=np.diag(scale)@transform[:3,:3]
        for i,part in enumerate(active_geometry_parts(entity)):
            if part.get('path'):
                mesh=trimesh.load(Path(root)/part['path'],force='mesh',process=False)
                if not isinstance(mesh,trimesh.Trimesh):raise ValueError('Affine adaptation requires an actual triangle mesh')
                vertices,faces=np.asarray(mesh.vertices),np.asarray(mesh.faces)
                normals=np.asarray(mesh.vertex_normals);uv=getattr(mesh.visual,'uv',None)
            elif entity['kind'] in {'box','sphere','cylinder','rectangle','disk'}:
                vertices,faces,normals,uv=primitive_mesh_arrays(entity['kind'],entity.get('params',{}))
            else:raise ValueError('Affine adaptation has no triangle producer for '+entity['kind'])
            world=np.asarray(vertices)@transform[:3,:3].T+transform[:3,3]
            vertices=(world-anchor)*scale+anchor
            if normals is not None:
                normals=np.asarray(normals)@np.linalg.inv(linear)
                normals/=np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-30)
            geometry={'vertices':vertices.tolist(),'faces':np.asarray(faces).tolist()}
            if normals is not None:geometry['normals']=normals.tolist()
            if uv is not None:geometry['uv']=np.asarray(uv).tolist()
            result=copy.deepcopy(entity)
            if i:result['id']=entity['id']+'-part-'+digest([part.get('id'),i])[:10]
            result.update(kind='mesh',parent=None,visible=visibility[entity['id']],position=[0,0,0],rotation=[0,0,0],scale=[1,1,1],
                          material=effective_material_id(entity,part),params={'source_mesh':geometry},geometry={})
            result['adaptation_origin']={'entity_id':entity['id'],'kind':entity['kind'],'part_id':part.get('id')}
            entities.append(result)
    if len({entity['id'] for entity in entities})!=len(entities):raise ValueError('Affine adaptation generated conflicting part IDs')
    proposal['entities']=entities
    for light in proposal['lights']:
        if 'position' in light:light['position']=((np.asarray(light['position'])-anchor)*scale+anchor).tolist()
    return proposal


def _retime_asset(source,factor):
    proposal=copy.deepcopy(source);timeline=proposal['timeline']
    if proposal.get('actors'):
        raise ValueError('Timeline adaptation requires explicit actor clip clock mapping')
    timeline['duration']*=factor;timeline['time']=timeline.get('time',0)*factor
    for track in timeline.get('tracks',[]):
        for key in track.get('keyframes',[]):key['time']*=factor
    for clip in timeline.get('clips',[]):
        clip['start']=clip.get('start',0)*factor;clip['speed']=clip.get('speed',1)/factor
    return proposal


def _instance_content(source,instance):
    ids=set(instance['ids'].values());materials=set(instance['materials'].values())
    owned=instance.get('owned',{})
    return {'entities':[x for x in source['entities'] if x['id'] in ids],
        'lights':[x for x in source['lights'] if x['id'] in ids],
        'materials':{key:source['materials'][key] for key in sorted(materials) if key in source['materials']},
        'tracks':[x for x in source['timeline'].get('tracks',[]) if x.get('target') in ids],
        'clips':[x for x in source['timeline'].get('clips',[]) if x.get('id') in owned.get('clips',[])],
        'actors':{key:source.get('actors',{})[key] for key in owned.get('actors',[]) if key in source.get('actors',{})},
        'spaces':{key:source.get('spaces',{})[key] for key in owned.get('spaces',[]) if key in source.get('spaces',{})},
        'assets':[x for x in source.get('assets',[]) if x.get('id') in owned.get('assets',[])]}


class SemanticLibrary:
    def __init__(self,store):
        self.store=store;self.root=store.project_dir/'asset_library';self.root.mkdir(parents=True,exist_ok=True)
        self.index_path=self.root/'index.json'

    def index(self):return json.loads(self.index_path.read_text()) if self.index_path.is_file() else {'generation':0,'entries':{},'uses':[]}

    def _revision_successors(self,entry_id,index=None):
        index=index or self.index();found=set();frontier={entry_id}
        while frontier:
            following={key for key,record in index['entries'].items()
                if record.get('relation','revision')=='revision' and record.get('predecessor') in frontier}-found
            found.update(following);frontier=following
        return sorted(found)

    def _record_measurements(self,record,keys):
        if not keys:return {}
        path=self.store.resolve(record['source_path'])
        return _measure_asset(json.loads(path.read_text()),path.parent,keys)

    def _ratio_producer(self,dimension):
        """Synthesize a reusable typed body from public examples, then seal-test it."""
        from fractions import Fraction
        from .synthesis import SynthesisFactory
        from .capabilities import CapabilityRegistry
        folder=self.root/'adapters';folder.mkdir(exist_ok=True)
        path=folder/(dimension+'-ratio.json')
        factory=SynthesisFactory(self.store)
        with exclusive_file_lock(folder/(dimension+'.lock')):
            if path.is_file():
                record=json.loads(path.read_text());factory._read(record['candidate_id'])
                provider=CapabilityRegistry(self.store).resolve({'operation':record['id']})['provider']
                if not provider or provider['implementation_hash']!=record['sha256'] or file_sha256(self.store.resolve(record['path']))!=record['sha256']:
                    raise ValueError('Required semantic adaptation implementation is missing or changed')
                return record
            descriptor={'kind':'scalar','dimensions':{dimension:1},'domain':{'min':1e-9,'max':1e9}}
            spec={'id':'semantic.adapter.ratio.'+dimension,'inputs':{'target':descriptor,'current':copy.deepcopy(descriptor)},
                'output':{'kind':'scalar','dimensions':{}},'required_inputs':['target','current'],
                'grammar':{'operations':['add','sub','mul','div'],'constants':[]},
                'limits':{'max_nodes':3,'max_candidates':128,'max_seconds':3}}
            # The search receives only this public split. Fresh validation is
            # committed first and is provided only after the candidate is sealed.
            training=[{'input':{'target':a,'current':b},'expected':float(Fraction(a,b))}
                for a,b in ((2,7),(11,3),(5,13),(17,2))]
            validation=[];used={(int(x['input']['target']),int(x['input']['current'])) for x in training}
            while len(validation)<4:
                pair=(19+secrets.randbelow(10000),19+secrets.randbelow(10000))
                if pair in used:continue
                used.add(pair);a,b=pair
                validation.append({'input':{'target':a,'current':b},'expected':float(Fraction(a,b))})
            candidate=factory.synthesize({'spec':spec,'training_cases':training,'validation_commitment':digest(validation)})
            if candidate['status']!='candidate':raise ValueError('No compatible semantic adapter was synthesized: '+str(candidate))
            qualification=factory.qualify({'candidate_id':candidate['candidate_id'],'validation_cases':validation})
            if qualification['status']!='passed':raise ValueError('Semantic adapter failed independent qualification')
            provider=qualification['factory']['provider']
            record={'id':provider['id'],'path':provider['path'],'sha256':provider['implementation_hash'],
                'candidate_id':candidate['candidate_id'],'qualification_path':str((factory.folder/candidate['candidate_id']/'qualification.json').relative_to(self.store.project_dir)),
                'grammar':spec['grammar'],'dimensions':dimension,'creation':'typed_finite_synthesis',
                'independent_validation_commitment':digest(validation)}
            atomic_json(path,record);return record

    def adapt(self,args):
        import numpy as np
        from .synthesis import SynthesisFactory
        record=self.index()['entries'][args['id']];self._verify(record);need=copy.deepcopy(args['need'])
        supported={'dimensions_m','duration_s'};requested=set(need.get('constraints',{}))&supported
        if not requested:raise ValueError('Adaptation needs measured dimensions_m or duration_s constraints')
        base_need=copy.deepcopy(need);base_need['constraints']={key:value for key,value in need.get('constraints',{}).items() if key not in supported}
        if record['id'] not in self.query({'need':base_need})['eligible']:
            raise ValueError('Asset semantics, units, frame, state or rights do not satisfy the adaptation input contract')
        rights=record['semantics'].get('rights',{})
        if isinstance(rights,dict) and rights.get('adapt') is False:raise PermissionError('Asset contract does not grant adaptation')
        target=need['constraints']
        if 'dimensions_m' in requested:
            size=np.asarray(target['dimensions_m'],float)
            if size.shape!=(3,) or not np.isfinite(size).all() or np.any(size<=0):raise ValueError('Requested dimensions must be three finite positive metre values')
        if 'duration_s' in requested:
            if not math.isfinite(float(target['duration_s'])) or float(target['duration_s'])<=0:raise ValueError('Requested duration must be finite and positive')
        path=self.store.resolve(record['source_path']);original=json.loads(path.read_text());source=copy.deepcopy(original)
        measured=_measure_asset(source,path.parent,requested);producers=[];executions=[]
        factory=SynthesisFactory(self.store)
        if 'dimensions_m' in requested:
            producer=self._ratio_producer('length');producers.append(producer);scales=[]
            for desired,current in zip(target['dimensions_m'],measured['dimensions_m']):
                execution=factory.invoke({'candidate_id':producer['candidate_id'],'input':{'target':float(desired),'current':float(current)}})
                scales.append(execution['output']['value']);executions.append(execution['receipt'])
            source=_bake_asset_dimensions(source,path.parent,scales,measured['bounds_m'])
        if 'duration_s' in requested:
            producer=self._ratio_producer('time');producers.append(producer)
            execution=factory.invoke({'candidate_id':producer['candidate_id'],'input':{'target':float(target['duration_s']),'current':float(measured['duration_s'])}})
            source=_retime_asset(source,execution['output']['value']);executions.append(execution['receipt'])
        observed=_measure_asset(source,path.parent,requested)
        checks=[{'constraint':key,'expected':target[key],'measured':observed[key],
            'passed':bool(np.allclose(observed[key],target[key],rtol=1e-6,atol=1e-6))} for key in sorted(requested)]
        if not all(check['passed'] for check in checks):raise ValueError('Adapted native geometry or timeline failed measured output constraints')
        self._verify(record)
        adapted_id=args.get('successor_id','adapt-'+digest({'base':record['record_hash'],'need':need,'producers':producers})[:24])
        if adapted_id in self.index()['entries']:
            existing=self.index()['entries'][adapted_id];self._verify(existing)
            if existing.get('adaptation',{}).get('need')!=need or existing.get('predecessor')!=record['id']:
                raise ValueError('Successor identity already belongs to another adaptation')
            return {'status':'completed','record':existing,'checks':checks,'reused_asset_version':True}
        adaptation={'profile':'static_triangle_affine_and_timeline_time_v1','need':need,
            'input_record_hash':record['record_hash'],'producers':producers,'executions':executions,'checks':checks,
            'consumer_project_id':args.get('_consumer_project_id',self.store.source['id']),
            'scope':'Measured static triangle dimensions and editable timeline time; no inferred rig, spatial programme or appearance equivalence'}
        constraints={**record['constraints'],**{key:observed[key] for key in requested}}
        output=self.capture({'id':adapted_id,'semantics':record['semantics'],'constraints':constraints,
            'light_ids':[light['id'] for light in source['lights']],
            'predecessor':record['id'],'relation':'revision' if args.get('promote_revision',False) else 'adaptation',
            'adaptation':adaptation,'provenance':{'kind':'measured_semantic_adaptation','source_record':record['record_hash']}},
            source=source,source_root=path.parent)
        return {'status':'completed','record':output,'checks':checks,'reused_asset_version':False}

    def resolve(self,service,args):
        need=args['need'];query=self.query({'need':need});index=self.index()
        if query['eligible']:
            chosen=max(query['eligible'],key=lambda key:(index['entries'][key]['created_at'],key));adaptation=None
        else:
            if not args.get('allow_adaptation',True):return {'status':'requires_implementation','query':query,'need':need}
            base_need=copy.deepcopy(need)
            base_need['constraints']={key:value for key,value in need.get('constraints',{}).items() if key not in {'dimensions_m','duration_s'}}
            candidates=self.query({'need':base_need})
            if not candidates['eligible'] or not set(need.get('constraints',{}))&{'dimensions_m','duration_s'}:
                return {'status':'requires_implementation','query':query,'need':need,'reason':'No compatible semantic input or admitted adaptation profile'}
            chosen=max(candidates['eligible'],key=lambda key:(index['entries'][key]['created_at'],key))
            adaptation=self.adapt({'id':chosen,'need':need,'_consumer_project_id':service.store.source['id']})
            chosen=adaptation['record']['id']
        instance=self.instantiate(service,{'id':chosen,'need':need,**{key:args[key] for key in ('prefix','offset') if key in args}})
        return {'status':'completed','query':query,'adaptation':adaptation,'instance':instance,'entry_id':chosen}

    def capture(self,args,*,source=None,source_root=None):
        source=copy.deepcopy(source) if source is not None else self.store.snapshot()
        source_root=Path(source_root or self.store.project_dir)
        selected=set(args.get('entity_ids',[e['id'] for e in source['entities']]))
        if not selected:raise ValueError('Semantic asset needs actual source entities')
        by_id={e['id']:e for e in source['entities']}
        if selected-set(by_id):raise ValueError('Requested asset entity does not exist')
        changed=True
        while changed:
            prior=set(selected)
            for layout in source.get('spaces',{}).values():
                if selected.intersection(layout['entity_ids']):selected.update(layout['entity_ids'])
            for e in source['entities']:
                if e.get('parent') in selected:selected.add(e['id'])
                if e['id'] in selected and e.get('parent'):selected.add(e['parent'])
            changed=prior!=selected
        source['entities']=[e for e in source['entities'] if e['id'] in selected]
        source['lights']=[e for e in source['lights'] if e['id'] in args.get('light_ids',[])]
        source['selection']=[];source.pop('workflow',None)
        source['actors']={key:value for key,value in source.get('actors',{}).items() if value['entity_id'] in selected}
        source['spaces']={key:value for key,value in source.get('spaces',{}).items() if set(value['entity_ids'])<=selected}
        source['timeline']['tracks']=[t for t in source['timeline'].get('tracks',[]) if t['target'] in selected]
        source['timeline']['clips']=[c for c in source['timeline'].get('clips',[]) if set(c.get('entity_ids',[]))<=selected]
        source.pop('reference_pipeline',None);source.pop('spatial',None)
        validate_source(source)
        semantics=copy.deepcopy(args.get('semantics',{}))
        if not semantics.get('domain') or not isinstance(semantics.get('roles'),list):raise ValueError('Semantic asset requires a domain and explicit role list')
        entry_id=args.get('id','asset-'+uuid.uuid4().hex)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}',entry_id):raise ValueError('Invalid asset identity')
        with exclusive_file_lock(self.root/'index.lock'):
            index=self.index()
            if entry_id in index['entries']:raise ValueError('Captured assets are immutable; create a versioned successor')
            predecessor=args.get('predecessor')
            if predecessor:
                if predecessor not in index['entries']:raise ValueError('Asset predecessor does not exist')
                self._verify(index['entries'][predecessor])
            directory=self.root/entry_id;directory.mkdir()
            frozen=_portable_capture(source,source_root,directory);atomic_json(directory/'source.json',frozen['source'])
            record={'id':entry_id,'schema':'imaginery.semantic-asset/1','source_path':str((directory/'source.json').relative_to(self.store.project_dir)),
              'source_sha256':file_sha256(directory/'source.json'),'input_manifest':str(frozen['manifest_path'].relative_to(self.store.project_dir)),'input_manifest_sha256':file_sha256(frozen['manifest_path']),
              'semantics':semantics,'units':source['units'],'frame':source['up_axis']+'_UP','entities':sorted(selected),'created_at':time.time(),
              'provenance':copy.deepcopy(args.get('provenance',{'kind':'authored_project','project_id':source['id'],'revision':source['revision']})),
              'constraints':copy.deepcopy(args.get('constraints',{})),'predecessor':predecessor,
              'relation':args.get('relation','revision' if predecessor else 'origin')}
            if record['relation'] not in {'origin','revision','adaptation'}:raise ValueError('Invalid semantic asset lineage relation')
            if args.get('adaptation'):record['adaptation']=copy.deepcopy(args['adaptation'])
            record['record_hash']=digest(record);atomic_json(directory/'record.json',record);index['entries'][entry_id]=record;index['generation']+=1;atomic_json(self.index_path,index)
        return record

    def _verify(self,record):
        if digest({k:v for k,v in record.items() if k!='record_hash'})!=record['record_hash']:raise ValueError('Semantic record metadata changed')
        if file_sha256(self.store.resolve(record['source_path']))!=record['source_sha256'] or file_sha256(self.store.resolve(record['input_manifest']))!=record['input_manifest_sha256']:raise ValueError('Semantic asset bytes changed')
        verify_retained(self.store.resolve(record['input_manifest']))
        for producer in record.get('adaptation',{}).get('producers',[]):
            if file_sha256(self.store.resolve(producer['path']))!=producer['sha256']:
                raise ValueError('Semantic adaptation body changed since qualification')
            from .synthesis import SynthesisFactory
            SynthesisFactory(self.store)._read(producer['candidate_id'])
            from .capabilities import CapabilityRegistry
            current=CapabilityRegistry(self.store).resolve({'operation':producer['id']})['provider']
            if not current or current.get('synthesis_candidate')!=producer['candidate_id'] or current['implementation_hash']!=producer['sha256']:
                raise ValueError('Semantic adaptation implementation is no longer registered with its qualified identity')

    def dependency_basis(self,*,entry_id=None,include_uses=False):
        """Current registry and retained-input identity, including empty lookup."""
        index=self.index();entries={}
        keys=[entry_id] if entry_id is not None else sorted(index['entries'])
        for key in keys:
            record=index['entries'].get(key)
            if record is None:entries[key]={'status':'missing'};continue
            identity={'record_hash':digest(record),'integrity':'valid'}
            try:self._verify(record)
            except (OSError,ValueError,KeyError,TypeError) as exc:
                identity.update(integrity='invalid',error=type(exc).__name__+': '+str(exc))
            identity['successors']=self._revision_successors(key,index)
            entries[key]=identity
        result={'entries':entries}
        if entry_id is None:result['generation']=index['generation']
        if include_uses:result['uses_hash']=digest(index.get('uses',[]))
        return result

    def query(self,args):
        index=self.index();need=args.get('need',args);results=[]
        typed={'type','version','clock','state','rights','effects','proof','replay'}
        known={'units','frame','domain','roles','affordances','tags','constraints'}|typed
        for record in index['entries'].values():
            self._verify(record);semantics=record['semantics'];false=[];unknown=[]
            for key in ('units','frame'):
                if need.get(key) and need[key]!=record[key]:false.append(key)
            if need.get('domain') and need['domain']!=semantics['domain']:false.append('domain')
            if not need.get('domain'):unknown.append('domain')
            for key in ('roles','affordances','tags'):
                for value in need.get(key,[]):
                    if value not in semantics.get(key,[]):false.append(key+':'+value)
            measured=self._record_measurements(record,set(need.get('constraints',{}))&{'dimensions_m','duration_s'})
            for key,value in need.get('constraints',{}).items():
                if key in measured:
                    import numpy as np
                    if not np.allclose(measured[key],value,rtol=1e-6,atol=1e-6):false.append(key)
                    continue
                if key not in record['constraints']:unknown.append(key)
                elif record['constraints'][key]!=value:false.append(key)
            for key in sorted(typed.intersection(need)):
                if key not in semantics:unknown.append(key);continue
                requested,declared=need[key],semantics[key]
                if key=='rights' and isinstance(requested,dict) and isinstance(declared,dict):
                    if any(k in declared and declared[k]!=value for k,value in requested.items()):false.append(key)
                    elif any(k not in declared for k in requested):unknown.append(key)
                elif key=='rights' and isinstance(requested,list) and isinstance(declared,list):
                    if any(value not in declared for value in requested):false.append(key)
                elif requested!=declared:false.append(key)
            unknown.extend(sorted(set(need)-known))
            status='FALSE' if false else 'UNKNOWN' if unknown else 'TRUE'
            results.append({'id':record['id'],'applicability':status,'incompatible':false,'unknown':unknown,'record_hash':record['record_hash'],'semantics':semantics,'measurements':measured})
        basis=digest({'entries':[(k,v['record_hash']) for k,v in sorted(index['entries'].items())],'generation':index['generation'],'need':need})
        result={'query_basis':basis,'generation':index['generation'],'need':copy.deepcopy(need),'results':results,'eligible':[r['id'] for r in results if r['applicability']=='TRUE'],'unresolved_need':not any(r['applicability']=='TRUE' for r in results)}
        atomic_json(self.root/('query-'+digest(need)[:16]+'.json'),result);return result

    def instantiate(self,service,args,*,source=None,publish=True,instance_id=None):
        index=self.index();record=index['entries'][args['id']];self._verify(record)
        if args.get('need'):
            query=self.query({'need':args['need']})
            if args['id'] not in query['eligible']:raise ValueError('Asset is not applicable to the requested contract')
            if args.get('query_basis') and query['query_basis']!=args['query_basis']:raise ValueError('Asset lookup basis changed before instantiation')
        source=copy.deepcopy(source) if source is not None else service.store.snapshot()
        old_path=self.store.resolve(record['source_path']);old=json.loads(old_path.read_text());iid=instance_id or 'instance-'+uuid.uuid4().hex
        storage_id=iid if instance_id is None else iid+'-'+uuid.uuid4().hex[:12]
        copied=freeze_source(old,old_path.parent,service.store.project_dir/'instances'/storage_id)
        imported=copied['source'];prefix=args.get('prefix',iid[:17])
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}',prefix):raise ValueError('Invalid instance prefix')
        id_map={e['id']:prefix+'-'+e['id'] for e in imported['entities']+imported['lights']}
        material_map={key:prefix+'-'+key for key in imported['materials']}
        existing={e['id'] for e in source['entities']+source['lights']}
        if set(id_map.values())&existing or set(material_map.values())&set(source['materials']):raise ValueError('Instance identifiers already exist')
        for e in imported['entities']:
            e.setdefault('procedural_seed',imported.get('seed',0))
            e['id']=id_map[e['id']]
            if e.get('parent'):e['parent']=id_map[e['parent']]
            e['material']=material_map[e.get('material','default')]
            if not e.get('parent'):e['position']=[a+b for a,b in zip(e.get('position',[0,0,0]),args.get('offset',[0,0,0]))]
            params=e.get('params',{})
            for slot,mid in params.get('materials',{}).items():
                if mid in material_map:params['materials'][slot]=material_map[mid]
            binding=params.get('field_binding',{})
            if binding.get('material_id') in material_map:binding['material_id']=material_map[binding['material_id']]
            for operation in params.get('geometry_operations',[]):
                if operation.get('material_id') in material_map:operation['material_id']=material_map[operation['material_id']]
            opening=params.get('opening_binding',{})
            if opening.get('wall_id') in id_map:opening['wall_id']=id_map[opening['wall_id']]
            geometry=e.get('geometry',{})
            if geometry.get('source_entity_id') in id_map:geometry['source_entity_id']=id_map[geometry['source_entity_id']]
            for part in geometry.get('parts',[])+geometry.get('groups',[]):
                if part.get('material') in material_map:part['material']=material_map[part['material']]
                if part.get('source_entity_id') in id_map:part['source_entity_id']=id_map[part['source_entity_id']]
        for e in imported['lights']:
            e['id']=id_map[e['id']]
            if 'position' in e:e['position']=[a+b for a,b in zip(e['position'],args.get('offset',[0,0,0]))]
        for key,m in imported['materials'].items():
            m.setdefault('field_seed',imported.get('seed',0))
            m['id']=material_map[key];source['materials'][material_map[key]]=m
        source['entities']+=imported['entities'];source['lights']+=imported['lights']
        roots={e['id'] for e in imported['entities'] if not e.get('parent')}|{e['id'] for e in imported['lights']}
        for track in imported['timeline'].get('tracks',[]):
            track['target']=id_map[track['target']]
            if track['target'] in roots and track.get('property')=='position':
                for keyframe in track.get('keyframes',[]):keyframe['value']=[a+b for a,b in zip(keyframe['value'],args.get('offset',[0,0,0]))]
            source['timeline']['tracks'].append(track)
        owned={'clips':[],'actors':[],'spaces':[],'assets':[]}
        for clip in imported['timeline'].get('clips',[]):
            clip['id']=prefix+'-'+clip['id'];clip['entity_ids']=[id_map[x] for x in clip.get('entity_ids',[])];source['timeline'].setdefault('clips',[]).append(clip)
            owned['clips'].append(clip['id'])
        for key,actor in imported.get('actors',{}).items():
            actor['entity_id']=id_map[actor['entity_id']];source.setdefault('actors',{})[prefix+'-'+key]=actor;owned['actors'].append(prefix+'-'+key)
        for key,layout in imported.get('spaces',{}).items():
            instance,mapping=_space_instance(layout,prefix,id_map,args.get('offset',[0,0,0]))
            source.setdefault('spaces',{})[instance['id']]=instance
            owned['spaces'].append(instance['id'])
            for entity in imported['entities']:
                entity['tags']=[('space:'+instance['id']) if tag=='space:'+key else tag for tag in entity.get('tags',[])]
                for opening in entity.get('params',{}).get('openings',[]):
                    if opening.get('id') in mapping:opening['id']=mapping[opening['id']]
                binding=entity.get('params',{}).get('opening_binding',{})
                if binding.get('opening_id') in mapping:binding['opening_id']=mapping[binding['opening_id']]
        for asset in imported.get('assets',[]):
            asset['id']=prefix+'-'+asset.get('id',digest(asset)[:10]);source['assets'].append(asset)
            owned['assets'].append(asset['id'])
        instance={'entry_id':record['id'],'entry_hash':record['record_hash'],'ids':id_map,'materials':material_map,
            'private_source':True,'input_manifest':copied['manifest_path'],'input_manifest_sha256':file_sha256(copied['manifest_path']),'owned':owned,'prefix':prefix,
            'offset':copy.deepcopy(args.get('offset',[0,0,0])),'need':copy.deepcopy(args.get('need')),
            'library_project_id':self.store.source['id'],'library_project_dir':str(self.store.project_dir),
            'source_timeline_duration_s':imported['timeline']['duration']}
        instance['adopted_content_hash']=digest(_instance_content(source,instance))
        source.setdefault('semantic_instances',{})[iid]=instance
        self._verify(record)
        use={'instance_id':iid,'entry_id':record['id'],'entry_hash':record['record_hash'],
            'project_id':source['id'],'project_dir':str(service.store.project_dir),'entity_map':id_map,
            'copied_input_manifest':copied['manifest_path'],'content_hash':instance['adopted_content_hash']}
        if not publish:return {'source':source,'use':use}
        commit=service.store.execute('source.replace',{'source':source,'script':'native:library.instantiate'},source['revision'])
        self._verify(record)
        use.update(source_revision=commit['revision'],source_hash=digest(service.store.snapshot()))
        with exclusive_file_lock(self.root/'index.lock'):
            index=self.index();index['uses'].append(use);atomic_json(self.index_path,index)
        return {**use,'revision':commit['revision'],'entry_unchanged':True}

    def dependencies(self,args):
        index=self.index();requested=args.get('id')
        if requested and requested not in index['entries']:raise KeyError(requested)
        uses={}
        for use in index.get('uses',[]):uses[(use['project_id'],use['instance_id'])]=use
        affected=[];unaffected=[];unknown=[]
        for key,use in sorted(uses.items()):
            item=copy.deepcopy(use);entry_id=use['entry_id']
            if use.get('project_dir'):
                path=Path(use['project_dir'])/'project.json'
                if not path.is_file():item['status']='unknown_project_location';unknown.append(item);continue
                project=json.loads(path.read_text());instance=project.get('semantic_instances',{}).get(use['instance_id'])
                if project.get('id')!=use['project_id'] or not instance:
                    item['status']='instance_no_longer_adopted';unaffected.append(item);continue
                entry_id=instance['entry_id'];item['entry_id']=entry_id
                item['content_current']=digest(_instance_content(project,instance))==instance.get('adopted_content_hash')
                try:
                    if file_sha256(instance['input_manifest'])!=instance.get('input_manifest_sha256'):
                        raise ValueError('Private input manifest changed')
                    verify_retained(instance['input_manifest'])
                except (OSError,ValueError,RuntimeError):item['content_current']=False
            successors=self._revision_successors(entry_id,index)
            leaves=[candidate for candidate in successors if not self._revision_successors(candidate,index)]
            relevant=not requested or entry_id==requested or entry_id in self._revision_successors(requested,index)
            item['successor_ids']=leaves
            if successors and relevant:
                item['status']='migration_required' if item.get('content_current',True) else 'private_changes_require_reprepare'
                affected.append(item)
            else:item['status']='unaffected';unaffected.append(item)
        return {'status':'completed','generation':index['generation'],'affected':affected,'unaffected':unaffected,
            'unknown':unknown,'basis':digest({'generation':index['generation'],'uses':uses and list(uses.values()),
                'versions':[(key,value['record_hash'],value.get('predecessor'),value.get('relation')) for key,value in sorted(index['entries'].items())]}),
            'scope':'Version descendants and actual adopted private instances; no historical source or output is rewritten'}

    def migrate(self,service,args):
        source=service.store.snapshot();revision=source['revision']
        if args.get('expected_revision',revision)!=revision:
            from .store import RevisionConflict
            raise RevisionConflict('Semantic migration base revision changed')
        iid=args['instance_id'];instance=source.get('semantic_instances',{}).get(iid)
        if not instance:raise ValueError('Unknown adopted semantic instance')
        if instance.get('library_project_id',self.store.source['id'])!=self.store.source['id']:
            raise ValueError('Instance belongs to a different semantic library')
        actual_hash=digest(_instance_content(source,instance))
        expected=args.get('expected_instance_hash',instance.get('adopted_content_hash'))
        if expected is None or actual_hash!=expected or actual_hash!=instance.get('adopted_content_hash'):
            raise ValueError('Private instance changed; migration cannot overwrite its accepted edits')
        if file_sha256(instance['input_manifest'])!=instance.get('input_manifest_sha256'):
            raise ValueError('Private instance input manifest changed')
        verify_retained(instance['input_manifest'])
        index=self.index();old=index['entries'][instance['entry_id']];self._verify(old)
        if old['record_hash']!=instance['entry_hash']:raise ValueError('Adopted semantic predecessor identity changed')
        successors=self._revision_successors(old['id'],index)
        candidates=[candidate for candidate in successors if not self._revision_successors(candidate,index)]
        target=args.get('to_id')
        if target==old['id'] or (target is None and not successors):
            return {'status':'completed','already_current':True,'instance_id':iid,'entry_id':old['id'],
                'revision':revision,'current_content_hash':actual_hash}
        if target is None:
            if len(candidates)!=1:raise ValueError('Migration requires one unambiguous promoted successor')
            target=candidates[0]
        if target not in successors:raise ValueError('Migration target is not a promoted successor of the adopted version')
        new=index['entries'][target];self._verify(new)
        for key in ('units','frame'):
            if new[key]!=old[key]:raise ValueError('Migration requires an explicit compatible unit/frame adapter')
        if new['semantics'].get('domain')!=old['semantics'].get('domain'):
            raise ValueError('Migration cannot substitute a different semantic domain')
        ids=set(instance['ids'].values());materials=set(instance['materials'].values());owned=instance.get('owned',{})
        for entity in source['entities']:
            if entity['id'] not in ids and (entity.get('parent') in ids or entity.get('material') in materials):
                raise ValueError('Migration requires the dependent external entity in its owned repair scope')
        proposal=copy.deepcopy(source)
        proposal['entities']=[x for x in proposal['entities'] if x['id'] not in ids]
        proposal['lights']=[x for x in proposal['lights'] if x['id'] not in ids]
        proposal['materials']={key:value for key,value in proposal['materials'].items() if key not in materials}
        proposal['timeline']['tracks']=[x for x in proposal['timeline'].get('tracks',[]) if x.get('target') not in ids]
        proposal['timeline']['clips']=[x for x in proposal['timeline'].get('clips',[]) if x.get('id') not in owned.get('clips',[])]
        for kind in ('actors','spaces'):
            proposal[kind]={key:value for key,value in proposal.get(kind,{}).items() if key not in owned.get(kind,[])}
        proposal['assets']=[x for x in proposal['assets'] if x.get('id') not in owned.get('assets',[])]
        proposal['selection']=[eid for eid in proposal.get('selection',[]) if eid not in ids]
        proposal['semantic_instances'].pop(iid)
        prepared=self.instantiate(service,{'id':target,'prefix':instance['prefix'],'offset':instance.get('offset',[0,0,0])},
            source=proposal,publish=False,instance_id=iid)
        proposal=prepared['source'];replacement=proposal['semantic_instances'][iid]
        adapter_execution=self._reexecute_migration_adapter(source,instance,old,new,service.store.project_dir)
        if adapter_execution is not None:
            actual=adapter_execution.pop('source');expected_ids=set(replacement['ids'].values())
            if {entity['id'] for entity in actual['entities']}!={entity['id'] for entity in proposal['entities'] if entity['id'] in expected_ids}:
                raise ValueError('Generated migration output changed the declared semantic entity mapping')
            # Adopt the actual result of the new body on this private project's
            # input. The separately prepared immutable version is its rebuild
            # reference, never a substitute for this execution.
            proposal['entities']=[entity for entity in proposal['entities'] if entity['id'] not in expected_ids]+actual['entities']
            proposal['timeline']['tracks']=[track for track in proposal['timeline'].get('tracks',[]) if track.get('target') not in expected_ids]+actual['timeline'].get('tracks',[])
            owned_clips=set(replacement.get('owned',{}).get('clips',[]))
            proposal['timeline']['clips']=[clip for clip in proposal['timeline'].get('clips',[]) if clip.get('id') not in owned_clips]+actual['timeline'].get('clips',[])
            replacement['adopted_content_hash']=digest(_instance_content(proposal,replacement))
            prepared['use']['content_hash']=replacement['adopted_content_hash']
            adapter_execution=self._retain_adapter_evidence(adapter_execution,Path(replacement['input_manifest']).parent/'adapter-evidence')
        replacement['migration']={'from_entry_id':old['id'],'from_entry_hash':old['record_hash'],
            'prior_instance':copy.deepcopy(instance),'input_content_hash':actual_hash,
            'source_revision':revision,'source_hash':digest(source),'adapter_execution':adapter_execution}
        validate_source(proposal);self._verify(old);self._verify(new)
        # SourceStore performs the final compare-and-swap against disk. All
        # copying/checking above is private preparation; failure leaves source.
        commit=service.store.execute('source.replace',{'source':proposal,'script':'native:library.migrate'},revision)
        use=prepared['use'];use.update(source_revision=commit['revision'],source_hash=digest(service.store.snapshot()),
            migration_from=old['id'],previous_input_manifest=instance['input_manifest'])
        with exclusive_file_lock(self.root/'index.lock'):
            current=self.index();current['uses'].append(use);atomic_json(self.index_path,current)
        return {'status':'completed',**use,'revision':commit['revision'],'old_version_retained':True,
            'old_private_inputs_retained':Path(instance['input_manifest']).is_file(),
            'current_content_hash':replacement['adopted_content_hash'],'adapter_execution':adapter_execution}

    def _retain_adapter_evidence(self,execution,directory):
        from .store import empty_project
        carrier=empty_project('Immutable adapter proof');carrier['assets']=[]
        for index,producer in enumerate(execution['producers']):
            base=self.store.project_dir/'recipes'/'synthesis'/producer['candidate_id']
            files={'body':self.store.resolve(producer['path']),'candidate':base/'candidate.json',
                'seal':base/'seal.json','qualification':base/'qualification.json'}
            for role,path in files.items():
                # Sealed JSON is historical evidence. Copy its bytes without
                # rewriting internal historical paths or invalidating its seal.
                carrier['assets'].append({'id':str(index)+'-'+role,'original_path':str(path),'sha256':file_sha256(path)})
        retained=freeze_source(carrier,self.store.project_dir,directory)
        local={item['id']:item for item in retained['source']['assets']};result=copy.deepcopy(execution)
        for index,producer in enumerate(result['producers']):
            producer['path']=local[str(index)+'-body']['original_path']
            producer['qualification_path']=local[str(index)+'-qualification']['original_path']
            for role in ('candidate','seal','qualification'):
                item=local[str(index)+'-'+role]
                producer[role+'_evidence']={'original_path':item['original_path'],'sha256':item['sha256']}
        result['input_manifest']=retained['manifest_path'];return result

    def _reexecute_migration_adapter(self,project,instance,old,new,root):
        """Run a direct generated revision on actual private project input."""
        import numpy as np
        from .store import empty_project
        from .synthesis import SynthesisFactory
        adaptation=new.get('adaptation')
        if not adaptation or adaptation['input_record_hash']!=old['record_hash']:return None
        owned=_instance_content(project,instance);source=empty_project('Private semantic migration')
        source.update(id=project['id'],seed=project['seed'],entities=owned['entities'],lights=owned['lights'],
            materials=owned['materials'],actors=owned['actors'],spaces=owned['spaces'],assets=owned['assets'])
        source['timeline']={**copy.deepcopy(project['timeline']),'duration':instance['source_timeline_duration_s'],
            'tracks':owned['tracks'],'clips':owned['clips']}
        target=adaptation['need'].get('constraints',{});keys=set(target)&{'dimensions_m','duration_s'}
        input_hash=digest(source);measured=_measure_asset(source,root,keys);receipts=[]
        factory=SynthesisFactory(self.store)
        producers={producer['dimensions']:producer for producer in adaptation['producers']}
        if 'dimensions_m' in keys:
            producer=producers['length'];scales=[]
            for desired,current in zip(target['dimensions_m'],measured['dimensions_m']):
                execution=factory.invoke({'candidate_id':producer['candidate_id'],'input':{'target':float(desired),'current':float(current)}})
                scales.append(execution['output']['value']);receipts.append(execution['receipt'])
            source=_bake_asset_dimensions(source,root,scales,measured['bounds_m'])
        if 'duration_s' in keys:
            producer=producers['time']
            execution=factory.invoke({'candidate_id':producer['candidate_id'],'input':{'target':float(target['duration_s']),'current':float(measured['duration_s'])}})
            source=_retime_asset(source,execution['output']['value']);receipts.append(execution['receipt'])
        actual=_measure_asset(source,root,keys);reference=self._record_measurements(new,keys)
        checks=[{'constraint':key,'private_output':actual[key],'independent_full_version':reference[key],
            'passed':bool(np.allclose(actual[key],reference[key],rtol=1e-6,atol=1e-6))} for key in sorted(keys)]
        if not all(item['passed'] for item in checks):raise ValueError('Generated private migration disagrees with independently rebuilt version')
        return {'source':source,'input_hash':input_hash,'output_hash':digest(source),
            'project_id':project['id'],'executions':receipts,'checks':checks,'producers':adaptation['producers'],
            'method':'generated typed arithmetic body plus actual affine/time operators on private project source'}

def dispatch_library(service,name,args):
    library=SemanticLibrary(service.store)
    if name in {'library.instantiate','library.resolve','library.adapt','library.migrate','library.dependencies'} and args.get('source_project'):
        from .store import ProjectStore
        library=SemanticLibrary(ProjectStore.open(args['source_project']))
    if name=='library.capture':return library.capture(args)
    if name=='library.query':return library.query(args)
    if name=='library.list':return library.index()
    if name=='library.instantiate':return library.instantiate(service,args)
    if name=='library.resolve':return library.resolve(service,args)
    if name=='library.adapt':return library.adapt(args)
    if name=='library.migrate':return library.migrate(service,args)
    if name=='library.dependencies':return library.dependencies(args)
    if name=='library.verify':
        record=library.index()['entries'][args['id']];library._verify(record);return {'id':record['id'],'passed':True,'record_hash':record['record_hash']}
    raise KeyError(name)

"""Immutable semantic asset records with typed applicability and copied instances."""
from __future__ import annotations
import copy
import json
from pathlib import Path
import re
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

class SemanticLibrary:
    def __init__(self,store):
        self.store=store;self.root=store.project_dir/'asset_library';self.root.mkdir(parents=True,exist_ok=True)
        self.index_path=self.root/'index.json'

    def index(self):return json.loads(self.index_path.read_text()) if self.index_path.is_file() else {'generation':0,'entries':{},'uses':[]}

    def capture(self,args):
        source=self.store.snapshot();selected=set(args.get('entity_ids',[e['id'] for e in source['entities']]))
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
            directory=self.root/entry_id;directory.mkdir()
            frozen=_portable_capture(source,self.store.project_dir,directory);atomic_json(directory/'source.json',frozen['source'])
            record={'id':entry_id,'schema':'imaginery.semantic-asset/1','source_path':str((directory/'source.json').relative_to(self.store.project_dir)),
              'source_sha256':file_sha256(directory/'source.json'),'input_manifest':str(frozen['manifest_path'].relative_to(self.store.project_dir)),'input_manifest_sha256':file_sha256(frozen['manifest_path']),
              'semantics':semantics,'units':source['units'],'frame':source['up_axis']+'_UP','entities':sorted(selected),'created_at':time.time(),
              'provenance':copy.deepcopy(args.get('provenance',{'kind':'authored_project','project_id':source['id'],'revision':source['revision']})),
              'constraints':copy.deepcopy(args.get('constraints',{})),'predecessor':args.get('predecessor')}
            record['record_hash']=digest(record);atomic_json(directory/'record.json',record);index['entries'][entry_id]=record;index['generation']+=1;atomic_json(self.index_path,index)
        return record

    def _verify(self,record):
        if digest({k:v for k,v in record.items() if k!='record_hash'})!=record['record_hash']:raise ValueError('Semantic record metadata changed')
        if file_sha256(self.store.resolve(record['source_path']))!=record['source_sha256'] or file_sha256(self.store.resolve(record['input_manifest']))!=record['input_manifest_sha256']:raise ValueError('Semantic asset bytes changed')
        verify_retained(self.store.resolve(record['input_manifest']))

    def query(self,args):
        index=self.index();need=args.get('need',args);results=[]
        for record in index['entries'].values():
            self._verify(record);semantics=record['semantics'];false=[];unknown=[]
            for key in ('units','frame'):
                if need.get(key) and need[key]!=record[key]:false.append(key)
            if need.get('domain') and need['domain']!=semantics['domain']:false.append('domain')
            if not need.get('domain'):unknown.append('domain')
            for key in ('roles','affordances','tags'):
                for value in need.get(key,[]):
                    if value not in semantics.get(key,[]):false.append(key+':'+value)
            for key,value in need.get('constraints',{}).items():
                if key not in record['constraints']:unknown.append(key)
                elif record['constraints'][key]!=value:false.append(key)
            status='FALSE' if false else 'UNKNOWN' if unknown else 'TRUE'
            results.append({'id':record['id'],'applicability':status,'incompatible':false,'unknown':unknown,'record_hash':record['record_hash'],'semantics':semantics})
        basis=digest({'entries':[(k,v['record_hash']) for k,v in sorted(index['entries'].items())],'generation':index['generation'],'need':need})
        result={'query_basis':basis,'generation':index['generation'],'need':copy.deepcopy(need),'results':results,'eligible':[r['id'] for r in results if r['applicability']=='TRUE'],'unresolved_need':not any(r['applicability']=='TRUE' for r in results)}
        atomic_json(self.root/('query-'+digest(need)[:16]+'.json'),result);return result

    def instantiate(self,service,args):
        index=self.index();record=index['entries'][args['id']];self._verify(record)
        if args.get('need'):
            query=self.query({'need':args['need']})
            if args['id'] not in query['eligible']:raise ValueError('Asset is not applicable to the requested contract')
            if args.get('query_basis') and query['query_basis']!=args['query_basis']:raise ValueError('Asset lookup basis changed before instantiation')
        source=service.store.snapshot();old_path=self.store.resolve(record['source_path']);old=json.loads(old_path.read_text());iid='instance-'+uuid.uuid4().hex
        copied=freeze_source(old,old_path.parent,service.store.project_dir/'instances'/iid)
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
        for clip in imported['timeline'].get('clips',[]):
            clip['id']=prefix+'-'+clip['id'];clip['entity_ids']=[id_map[x] for x in clip.get('entity_ids',[])];source['timeline'].setdefault('clips',[]).append(clip)
        for key,actor in imported.get('actors',{}).items():actor['entity_id']=id_map[actor['entity_id']];source.setdefault('actors',{})[prefix+'-'+key]=actor
        for key,layout in imported.get('spaces',{}).items():
            instance,mapping=_space_instance(layout,prefix,id_map,args.get('offset',[0,0,0]))
            source.setdefault('spaces',{})[instance['id']]=instance
            for entity in imported['entities']:
                entity['tags']=[('space:'+instance['id']) if tag=='space:'+key else tag for tag in entity.get('tags',[])]
                for opening in entity.get('params',{}).get('openings',[]):
                    if opening.get('id') in mapping:opening['id']=mapping[opening['id']]
                binding=entity.get('params',{}).get('opening_binding',{})
                if binding.get('opening_id') in mapping:binding['opening_id']=mapping[binding['opening_id']]
        for asset in imported.get('assets',[]):
            asset['id']=prefix+'-'+asset.get('id',digest(asset)[:10]);source['assets'].append(asset)
        source.setdefault('semantic_instances',{})[iid]={'entry_id':record['id'],'entry_hash':record['record_hash'],'ids':id_map,'materials':material_map,'private_source':True,'input_manifest':copied['manifest_path']}
        commit=service.store.execute('source.replace',{'source':source,'script':'native:library.instantiate'},source['revision'])
        self._verify(record)
        use={'instance_id':iid,'entry_id':record['id'],'project_id':source['id'],'source_revision':commit['revision'],'source_hash':digest(source),'entity_map':id_map,'copied_input_manifest':copied['manifest_path']}
        with exclusive_file_lock(self.root/'index.lock'):
            index=self.index();index['uses'].append(use);atomic_json(self.index_path,index)
        return {**use,'revision':commit['revision'],'entry_unchanged':True}

def dispatch_library(service,name,args):
    library=SemanticLibrary(service.store)
    if name=='library.instantiate' and args.get('source_project'):
        from .store import ProjectStore
        library=SemanticLibrary(ProjectStore.open(args['source_project']))
    if name=='library.capture':return library.capture(args)
    if name=='library.query':return library.query(args)
    if name=='library.list':return library.index()
    if name=='library.instantiate':return library.instantiate(service,args)
    if name=='library.verify':
        record=library.index()['entries'][args['id']];library._verify(record);return {'id':record['id'],'passed':True,'record_hash':record['record_hash']}
    raise KeyError(name)

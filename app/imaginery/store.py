"""Canonical editable project state; one transaction path for UI and agents."""
from __future__ import annotations
import copy, hashlib, json, math, os, shutil, threading, time, uuid, fcntl
from pathlib import Path

SCHEMA_VERSION = 1
EXPORT_DEFAULTS={'image_width':3840,'image_height':2160,'image_spp':256,
                 'video_width':3840,'video_height':2160,'video_spp':256,
                 'fps':30,'duration':15}
def new_id(prefix='entity'): return prefix+'_'+uuid.uuid4().hex[:12]
def clone(value): return copy.deepcopy(value)
def digest(value): return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def atomic_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex[:8])
    with temp.open('w',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.flush();os.fsync(f.fileno())
    os.replace(temp,path)

def empty_project(name='Untitled scene'):
    return {'schema_version':1,'id':new_id('project'),'name':name,'revision':0,'seed':27183,'units':'m','up_axis':'Z',
        'entities':[],'materials':{'default':{'id':'default','name':'Neutral plaster','type':'principled','base_color':[.65,.64,.59],'roughness':.65,'metallic':0,'ior':1.5,'clearcoat':0,'anisotropic':0,'sheen':0,'opacity':1,'transmission':0,'textures':{},'fields':{}}},
        'lights':[],'environment':{'type':'constant','color':[.5,.62,.8],'strength':.5},
        'camera':{'position':[7,-10,5],'target':[0,0,1.5],'up':[0,0,1],'fov':52,'near_clip':.02,'far_clip':1000,'aperture_radius':0,'focus_distance':10,'exposure':0,'profile':'neutral','distortion':0,'chromatic_aberration':0,'grain':0,'shutter':0},
        'render':{'width':960,'height':540,'spp':32,'seed':1,'max_depth':12,'integrator':'path','denoise':False,'batch_spp':8,'tile_size':512},
        'timeline':{'duration':15,'fps':30,'time':0,'tracks':[]},'assets':[],'references':[],'selection':[],
        'exports':dict(EXPORT_DEFAULTS),'annotations':[]}

def validate_source(source):
    if source.get('schema_version')!=1:raise ValueError('Unsupported project schema')
    if source.get('units')!='m' or source.get('up_axis')!='Z':raise ValueError('Project must use metres and Z up')
    ids=[]
    for entity in source.get('entities',[]):
        if not entity.get('id'):raise ValueError('Entity without stable ID')
        ids.append(entity['id'])
        if entity.get('material','default') not in source['materials']:raise ValueError('Unknown material for '+entity['id'])
        for field in ['position','rotation','scale']:
            if len(entity.get(field,[]))!=3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in entity[field]):raise ValueError('Invalid '+field+' for '+entity['id'])
        if any(v<0.000001 for v in entity['scale']):raise ValueError('Entity scale must be positive')
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate entity ID')
    entities={e['id']:e for e in source.get('entities',[])}
    for entity in entities.values():
        seen={entity['id']};parent=entity.get('parent')
        while parent:
            if parent not in entities:raise ValueError('Missing parent '+parent)
            if parent in seen:raise ValueError('Entity parent cycle')
            seen.add(parent);parent=entities[parent].get('parent')
    light_ids=[l['id'] for l in source.get('lights',[])]
    if len(light_ids)!=len(set(light_ids)):raise ValueError('Duplicate light ID')
    json.dumps(source,allow_nan=False)
    return True

def merge_dict(target, patch):
    for k,v in patch.items():
        if isinstance(v,dict) and isinstance(target.get(k),dict):merge_dict(target[k],v)
        else:target[k]=clone(v)

class RevisionConflict(RuntimeError):pass

class ProjectStore:
    def __init__(self, project_dir, source=None):
        self.project_dir=Path(project_dir).resolve();self.project_dir.mkdir(parents=True,exist_ok=True)
        self.source=clone(source or empty_project());self.lock=threading.RLock();self.listeners=[]
        self.history=[];self.redo_stack=[];self.last_recovery=None
        for folder in ['assets','geometry','textures','renders','references','history']:(self.project_dir/folder).mkdir(exist_ok=True)
        validate_source(self.source)

    @classmethod
    def create(cls, project_dir, name='Untitled scene', source=None):
        obj=cls(project_dir,source or empty_project(name));obj.save();return obj

    @classmethod
    def open(cls, project_dir):
        p=Path(project_dir)
        if p.is_file():p=p.parent
        source=json.loads((p/'project.json').read_text(encoding='utf-8'))
        obj=cls(p,source)
        hist=p/'history'/'undo.json'
        if hist.exists():
            data=json.loads(hist.read_text());obj.history=data.get('undo',[]);obj.redo_stack=data.get('redo',[])
        # Only complete checksummed journal records can recover committed state.
        journal=p/'history'/'journal.ndjson'
        if journal.exists():
            for line in journal.read_text(encoding='utf-8').splitlines():
                try:entry=json.loads(line)
                except json.JSONDecodeError:break
                state=entry.get('state')
                if state and entry.get('state_hash')==digest(state) and state.get('revision',-1)>obj.source['revision']:
                    validate_source(state);obj.source=state;obj.last_recovery={'revision':state['revision'],'journal_id':entry['id']}
        return obj

    def snapshot(self):
        with self.lock:return clone(self.source)

    def _persist_history(self):atomic_json(self.project_dir/'history/undo.json',{'undo':self.history[-100:],'redo':self.redo_stack[-100:]})

    def save(self):
        with self.lock:
            validate_source(self.source)
            self._persist_history();atomic_json(self.project_dir/'project.json',self.source)
            return {'path':str(self.project_dir/'project.json'),'revision':self.source['revision'],'sha256':digest(self.source)}

    def subscribe(self, callback):self.listeners.append(callback)
    def _publish(self, event):
        for listener in tuple(self.listeners):
            try:listener(clone(event))
            except Exception as exc:
                if not hasattr(self,'listener_errors'):self.listener_errors=[]
                self.listener_errors.append(str(exc))

    def _commit(self, before, action, args, changed_ids, history=True):
        from .bindings import resolve_opening_bindings
        changed_ids=list(dict.fromkeys(changed_ids+resolve_opening_bindings(self.source)))
        validate_source(self.source)
        self.source['revision']=before['revision']+1
        if history:self.history.append({'state':before,'action':action,'args':clone(args)});self.redo_stack=[]
        entry={'id':new_id('commit'),'time':time.time(),'action':action,'args':clone(args),'changed_ids':changed_ids,'state':self.source,'state_hash':digest(self.source)}
        with (self.project_dir/'history/journal.ndjson').open('a',encoding='utf-8') as f:
            f.write(json.dumps(entry,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n');f.flush();os.fsync(f.fileno())
        self.save()
        event={'ok':True,'revision':self.source['revision'],'result':{'action':action},'changed_ids':changed_ids}
        self._publish(event);return event

    def undo(self):
        with self.lock:
            if not self.history:return {'ok':False,'error':'Nothing to undo','revision':self.source['revision']}
            current=self.snapshot();item=self.history.pop();self.redo_stack.append({'state':current,'action':item['action'],'args':item.get('args',{})})
            self.source=clone(item['state']);self.source['revision']=current['revision']
            return self._commit(current,'undo',{},['*'],history=False)

    def redo(self):
        with self.lock:
            if not self.redo_stack:return {'ok':False,'error':'Nothing to redo','revision':self.source['revision']}
            current=self.snapshot();item=self.redo_stack.pop();self.history.append({'state':current,'action':item['action'],'args':item.get('args',{})})
            self.source=clone(item['state']);self.source['revision']=current['revision']
            return self._commit(current,'redo',{},['*'],history=False)

    def refresh(self):
        """Observe source commits from another CLI/MCP/UI process."""
        path=self.project_dir/'project.json'
        if path.exists():
            data=json.loads(path.read_text(encoding='utf-8'))
            if data.get('revision',0)>self.source['revision']:
                reopened=type(self).open(self.project_dir)
                self.source=reopened.source;self.history=reopened.history;self.redo_stack=reopened.redo_stack
                self._publish({'ok':True,'revision':self.source['revision'],'changed_ids':['*'],'result':{'action':'external.refresh'}})
                return True
        return False

    def execute(self, name, args=None, expected_revision=None):
        with self.lock:
            with (self.project_dir/'history'/'transaction.lock').open('a') as guard:
                fcntl.flock(guard.fileno(),fcntl.LOCK_EX)
                try:
                    self.refresh()
                    return self._execute(name,args,expected_revision)
                finally:fcntl.flock(guard.fileno(),fcntl.LOCK_UN)

    def _execute(self, name, args=None, expected_revision=None):
        args=clone(args or {})
        with self.lock:
            if expected_revision is not None and expected_revision!=self.source['revision']:raise RevisionConflict(f'Expected revision {expected_revision}; current is {self.source["revision"]}')
            if name=='project.save':return {'ok':True,'result':self.save(),'revision':self.source['revision'],'changed_ids':[]}
            if name=='scene.read':return {'ok':True,'result':self.snapshot(),'revision':self.source['revision'],'changed_ids':[]}
            if name=='undo':return self.undo()
            if name=='redo':return self.redo()
            if name=='selection.set':
                available={e['id'] for e in self.source['entities']}|{l['id'] for l in self.source['lights']}
                selection=args.get('ids',[])
                if any(x not in available for x in selection):raise KeyError('Selection includes a missing object')
                self.source['selection']=selection
                event={'ok':True,'revision':self.source['revision'],'result':{'action':name},'changed_ids':[]}
                self._publish(event);return event
            before=self.snapshot();changed=[];result={}
            try:
                if name=='source.replace':
                    proposal=clone(args['source']);proposal['id']=before['id'];proposal['revision']=before['revision'];self.source=proposal;changed=['*'];result={'script':args.get('script')}
                elif name=='source.merge':
                    incoming=clone(args)
                    existing={e['id'] for e in self.source['entities']}
                    if any(e['id'] in existing for e in incoming.get('entities',[])):raise ValueError('Imported entity ID already exists')
                    self.source['materials'].update(incoming.get('materials',{}))
                    self.source['entities'].extend(incoming.get('entities',[]))
                    self.source['assets'].extend(incoming.get('assets',[]))
                    meta=incoming.get('metadata',{})
                    if meta.get('clips') and meta.get('import_record'):
                        self.source['timeline'].setdefault('clips',[]).append({'id':new_id('clip'),'asset_id':meta['asset_id'],'import_record':meta['import_record'],'clip':0,'start':0,'speed':1,'loop':True,'enabled':True,'entity_ids':[e['id'] for e in incoming.get('entities',[])],'available_clips':meta['clips']})
                    changed=[e['id'] for e in incoming.get('entities',[])];result={'entity_ids':changed,'metadata':incoming.get('metadata',{})}
                elif name=='entity.add':
                    entity=clone(args.get('entity',args));entity.setdefault('id',new_id());entity.setdefault('name',entity.get('kind','Object').title())
                    for k,v in {'kind':'box','visible':True,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{},'geometry':{},'tags':[],'parent':None}.items():entity.setdefault(k,clone(v))
                    self.source['entities'].append(entity);changed=[entity['id']];result={'entity_id':entity['id']}
                elif name=='entity.update':
                    entity=self.entity(args['id']);patch=args.get('patch',{})
                    if 'id' in patch and patch['id']!=entity['id']:raise ValueError('Stable entity ID cannot be changed')
                    merge_dict(entity,patch)
                    if 'params' in patch and (entity['kind'] in {'wall','terrain','stairs','frame','arch','rock','boolean'} or entity.get('params',{}).get('source_mesh') or entity.get('params',{}).get('source_rounded_box')):entity['geometry']={}
                    changed=[entity['id']]
                elif name=='entity.remove':
                    entity=self.entity(args['id']);remove={entity['id']}
                    while True:
                        children={e['id'] for e in self.source['entities'] if e.get('parent') in remove or e.get('params',{}).get('opening_binding',{}).get('wall_id') in remove}
                        if children<=remove:break
                        remove|=children
                    self.source['entities']=[e for e in self.source['entities'] if e['id'] not in remove];changed=sorted(remove)
                    self.source['selection']=[x for x in self.source['selection'] if x not in remove]
                elif name=='entity.duplicate':
                    entity=clone(self.entity(args['id']));entity['id']=new_id();entity['name']+=' copy';offset=args.get('offset',[.25,0,0]);entity['position']=[a+b for a,b in zip(entity['position'],offset)]
                    self.source['entities'].append(entity);changed=[entity['id']];result={'entity_id':entity['id']}
                elif name in ['material.add','material.update']:
                    mid=args.get('id') or args.get('material',{}).get('id') or new_id('material')
                    if name=='material.add':
                        mat=clone(args.get('material',args));mat['id']=mid;self.source['materials'][mid]=mat
                    else:
                        if mid not in self.source['materials']:raise KeyError(mid)
                        merge_dict(self.source['materials'][mid],args.get('patch',{}))
                    changed=[e['id'] for e in self.source['entities'] if e['material']==mid];result={'material_id':mid}
                elif name=='light.add':
                    light=clone(args.get('light',args));light.setdefault('id',new_id('light'));light.setdefault('name','Area light');light.setdefault('enabled',True);light.setdefault('type','area');light.setdefault('position',[0,0,4]);light.setdefault('rotation',[180,0,0]);light.setdefault('color',[1,1,1]);light.setdefault('intensity',10);light.setdefault('size',[2,2]);self.source['lights'].append(light);changed=[light['id']]
                elif name=='light.update':
                    light=next(x for x in self.source['lights'] if x['id']==args['id']);merge_dict(light,args['patch']);changed=[light['id']]
                elif name=='light.remove':
                    light=next(x for x in self.source['lights'] if x['id']==args['id']);self.source['lights'].remove(light);changed=[light['id']]
                elif name=='camera.set':merge_dict(self.source['camera'],args.get('patch',args));self.source['timeline']['evaluate']=False;changed=['camera']
                elif name=='environment.set':merge_dict(self.source['environment'],args.get('patch',args));changed=['environment']
                elif name=='render.set':merge_dict(self.source['render'],args.get('patch',args));changed=['render']
                elif name=='exports.set':merge_dict(self.source['exports'],args.get('patch',args));changed=['exports']
                elif name=='selection.set':
                    available={e['id'] for e in self.source['entities']}|{l['id'] for l in self.source['lights']}
                    selection=args.get('ids',[])
                    if any(x not in available for x in selection):raise KeyError('Selection includes a missing object')
                    self.source['selection']=selection;changed=[]
                elif name=='timeline.set':
                    patch=args.get('patch',args);merge_dict(self.source['timeline'],patch)
                    if 'time' in patch and 'evaluate' not in patch:self.source['timeline']['evaluate']=True
                    changed=['timeline']
                elif name=='timeline.key':
                    target=args.get('target','camera');prop=args['property'];tracks=self.source['timeline']['tracks']
                    track=next((t for t in tracks if t['target']==target and t['property']==prop),None)
                    if track is None:track={'target':target,'property':prop,'interpolation':'linear','keyframes':[]};tracks.append(track)
                    at=float(args['time']);track['keyframes']=[k for k in track['keyframes'] if abs(k['time']-at)>.000001]
                    if not args.get('remove'):track['keyframes'].append({'time':at,'value':clone(args['value'])})
                    track['keyframes'].sort(key=lambda k:k['time']);changed=['timeline',target]
                elif name=='timeline.clip':
                    clips=self.source['timeline'].setdefault('clips',[]);cid=args.get('id')
                    record=next((c for c in clips if c['id']==cid),None)
                    if args.get('remove'):
                        if record:clips.remove(record)
                    elif record:merge_dict(record,args.get('patch',{}))
                    else:
                        record=clone(args.get('clip',args));record.setdefault('id',new_id('clip'));record.setdefault('enabled',True);record.setdefault('start',0);record.setdefault('speed',1);record.setdefault('loop',True)
                        if not record.get('import_record'):raise ValueError('Clip requires an imported source record')
                        clips.append(record)
                    changed=['timeline'];result={'clip_id':cid or (record or {}).get('id')}
                elif name=='asset.register':
                    asset=clone(args);asset.setdefault('id',new_id('asset'));path=self.resolve(asset['path'])
                    if not path.is_file():raise FileNotFoundError(path)
                    asset['sha256']=hashlib.sha256(path.read_bytes()).hexdigest();self.source['assets'].append(asset);changed=['assets']
                elif name=='reference.add':
                    path=self.resolve(args['path'])
                    if not path.is_file():raise FileNotFoundError(path)
                    ref=clone(args);ref.setdefault('id',new_id('ref'));self.source['references'].append(ref);changed=['references']
                elif name=='annotation.add':
                    note=clone(args);note.setdefault('id',new_id('note'));self.source['annotations'].append(note);changed=['annotations']
                else:raise KeyError('Unsupported command: '+name)
                event=self._commit(before,name,args,changed);event['result'].update(result);return event
            except Exception:
                self.source=before;raise

    def entity(self, entity_id):
        for entity in self.source['entities']:
            if entity['id']==entity_id:return entity
        raise KeyError('Unknown entity '+entity_id)

    def resolve(self, relative):
        p=Path(relative)
        return p if p.is_absolute() else self.project_dir/p

    def import_file(self, src, category='assets'):
        src=Path(src).resolve()
        if not src.is_file():raise FileNotFoundError(src)
        sha=hashlib.sha256(src.read_bytes()).hexdigest();dst=self.project_dir/category/(sha[:12]+'_'+src.name);dst.parent.mkdir(exist_ok=True)
        if not dst.exists():shutil.copy2(src,dst)
        return str(dst.relative_to(self.project_dir))

def evaluate_timeline(snapshot, seconds):
    source=clone(snapshot);source['timeline']['time']=float(seconds)
    def lerp(a,b,t):
        if isinstance(a,list):return [lerp(x,y,t) for x,y in zip(a,b)]
        if isinstance(a,(float,int)) and isinstance(b,(float,int)):return a+(b-a)*t
        return clone(a if t<1 else b)
    for track in source.get('timeline',{}).get('tracks',[]):
        keys=sorted(track.get('keyframes',[]),key=lambda x:x['time'])
        if not keys:continue
        if seconds<=keys[0]['time']:value=keys[0]['value']
        elif seconds>=keys[-1]['time']:value=keys[-1]['value']
        else:
            a,b=next((a,b) for a,b in zip(keys,keys[1:]) if a['time']<=seconds<=b['time'])
            value=lerp(a['value'],b['value'],(seconds-a['time'])/(b['time']-a['time']))
        target=track['target']
        obj=source.get(target) if target in ['camera','environment'] else next((e for e in source['entities']+source['lights'] if e['id']==target),None)
        if obj is None:continue
        parts=track['property'].split('.')
        for part in parts[:-1]:obj=obj.setdefault(part,{})
        obj[parts[-1]]=clone(value)
    return source

COMMANDS={
 'source.replace':'Commit a complete validated authored source proposal in one undo step',
 'source.merge':'Atomically merge imported source entities, materials and assets as one undo step',
 'scene.read':'Read source, IDs, dimensions, materials and current revision',
 'entity.add':'Create a real 3D source entity','entity.update':'Change transform, source geometry parameters or material','entity.remove':'Delete a source entity','entity.duplicate':'Duplicate source with a new stable ID',
 'material.add':'Add a physical material','material.update':'Change BSDF parameters, textures or shared fields',
 'light.add':'Create an emitting light','light.update':'Edit source light','light.remove':'Remove a source light','environment.set':'Change environment illumination',
 'camera.set':'Set physical camera and profile','render.set':'Set explicit render settings','exports.set':'Set persistent output settings','selection.set':'Select stable source identities',
 'timeline.set':'Change timeline configuration','timeline.key':'Create, replace or remove a keyframe','timeline.clip':'Bind, choose, retime or remove an imported glTF skin/morph animation clip',
 'asset.register':'Register local file provenance and hash','reference.add':'Register an offline reference image','annotation.add':'Attach a note or agent request to a retained frame/ROI',
 'undo':'Restore previous committed source','redo':'Reapply a source transaction','project.save':'Atomically save source and persistent undo history'}

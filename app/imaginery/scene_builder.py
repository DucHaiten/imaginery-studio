"""Authored editable scene construction helpers and local licensed assets."""
from __future__ import annotations
import copy,hashlib,json,math,os
from pathlib import Path
import numpy as np
from .store import empty_project,ProjectStore,atomic_json,digest
from .meshes import write_ply,rounded_box,cloth_grid,puddle_mesh

ROOT=Path(__file__).resolve().parents[2]
LIBRARY=ROOT/'assets'/'library'

class Builder:
    def __init__(self,name,project_dir,seed=27183):
        self.project_dir=Path(project_dir).resolve();self.project_dir.mkdir(parents=True,exist_ok=True)
        self.source=empty_project(name);self.source['seed']=seed
        self.source['render'].update(width=960,height=540,spp=32,denoise=True,max_depth=12,batch_spp=8,tile_size=256,integrator='volpath')
        self.source['camera'].update(distortion=0,chromatic_aberration=0,grain=0)
        self.catalog=json.loads((LIBRARY/'manifest.json').read_text())['assets'];self.imported={};self.counts={}
    def rel(self,path):return os.path.relpath(Path(path).resolve(),self.project_dir)
    def id(self,name):
        n=self.counts.get(name,0);existing={e['id'] for e in self.source['entities']}|{l['id'] for l in self.source['lights']}
        candidate=name if not n else name+'_'+str(n)
        while candidate in existing:n+=1;candidate=name+'_'+str(n)
        self.counts[name]=n+1;return candidate
    def material(self,id,**values):
        default_color=[1,1,1] if values.get('type') in ['glass','water'] else [.5,.5,.5]
        base={'id':id,'name':id.replace('_',' ').title(),'type':'principled','base_color':default_color,'roughness':.5,'metallic':0,'ior':1.5,'clearcoat':0,'anisotropic':0,'sheen':0,'opacity':1,'transmission':0,'textures':{},'fields':{}}
        base.update(values);self.source['materials'][id]=base;return id
    def pbr(self,asset,id=None,size_m=None,**values):
        item=self.catalog[asset];mid=id or asset
        dimensions=item.get('source_metadata',{}).get('dimensions',[2000,2000]);size=size_m or [max(.05,x/1000) for x in dimensions[:2]]
        textures={k:self.rel(LIBRARY/v) for k,v in item['maps'].items() if k in ['base_color','normal','roughness','metallic','opacity']}
        if textures.get('normal'):
            from .fields import normalize_metric_normal_texture
            textures['normal']=normalize_metric_normal_texture(textures['normal'],self.project_dir)
        if item['maps'].get('height'):textures['bump']=self.rel(LIBRARY/item['maps']['height'])
        props={'name':item['name'],'textures':textures,'texture_scale':[1/size[0],1/size[1]],'native':{'bump_scale':.0015},'source_asset':asset}
        props.update(values);self.material(mid,**props);self.register_asset(asset);return mid
    def register_asset(self,id):
        if any(a['id']==id for a in self.source['assets']):return
        a=self.catalog[id];self.source['assets'].append({'id':id,'name':a.get('name',id),'license':a.get('license'),'source_url':a.get('source_page'),'kind':a['kind'],'files':[{'path':self.rel(LIBRARY/f['path']),'sha256':f['sha256']} for f in a.get('files',[])]})
    def add(self,id,kind,material='default',position=(0,0,0),rotation=(0,0,0),scale=(1,1,1),params=None,geometry=None,tags=None):
        eid=self.id(id);self.source['entities'].append({'id':eid,'name':id.replace('_',' ').title(),'kind':kind,'visible':True,'position':list(position),'rotation':list(rotation),'scale':list(scale),'material':material,'params':params or {},'geometry':geometry or {},'tags':tags or [],'parent':None});return eid
    def box(self,id,size,material,position=(0,0,0),rotation=(0,0,0),bevel=.008):
        if bevel<=0:return self.add(id,'box',material,position,rotation,params={'size':list(size)})
        name='rounded-'+digest({'size':list(size),'bevel':bevel})[:16]+'.ply';path=self.project_dir/'geometry'/name
        if not path.exists():write_ply(path,*rounded_box(size,bevel))
        return self.add(id,'mesh',material,position,rotation,geometry={'path':self.rel(path),'authoring':{'type':'rounded_box','size':list(size),'bevel_m':bevel}})
    def plane(self,id,size,material,position=(0,0,0),rotation=(0,0,0),tags=None):
        w,h=size;v=[[-w/2,-h/2,0],[w/2,-h/2,0],[w/2,h/2,0],[-w/2,h/2,0]]
        path=self.project_dir/'geometry'/('plane-'+digest(size)[:14]+'.ply')
        if not path.exists():write_ply(path,v,[[0,1,2],[0,2,3]],[[0,0,1]]*4,[[0,0],[w,0],[w,h],[0,h]])
        return self.add(id,'mesh',material,position,rotation,geometry={'path':self.rel(path)},tags=tags)
    def wall(self,id,width,height,thickness,material,position=(0,0,0),rotation=(0,0,0),openings=None,**params):
        return self.add(id,'wall',material,position,rotation,params={'width':width,'height':height,'thickness':thickness,'openings':openings or [],**params})
    def cylinder(self,id,radius,length,material,position=(0,0,0),rotation=(0,0,0)):
        return self.add(id,'cylinder',material,position,rotation,params={'radius':radius,'length':length})
    def sphere(self,id,radius,material,position=(0,0,0),scale=(1,1,1)):
        return self.add(id,'sphere',material,position,scale=scale,params={'radius':radius})
    def light(self,id,position,intensity=10,color=(1,1,1),size=(1,1),rotation=(180,0,0),kind='area',target=None):
        if target is not None:
            d=np.asarray(target,dtype=float)-np.asarray(position,dtype=float);d/=np.linalg.norm(d)
            rotation=[math.degrees(math.acos(float(np.clip(d[2],-1,1)))),0,math.degrees(math.atan2(d[0],-d[1]))]
        eid=self.id(id);self.source['lights'].append({'id':eid,'name':id.replace('_',' ').title(),'type':kind,'position':list(position),'rotation':list(rotation),'color':list(color),'intensity':intensity,'size':list(size),'enabled':True});return eid
    def hdri(self,asset,strength=1,rotation=0):
        item=self.catalog[asset];self.source['environment']={'type':'envmap','path':self.rel(LIBRARY/item['environment']),'strength':strength,'rotation_z':rotation};self.register_asset(asset)
    def camera(self,position,target,fov=50,**values):self.source['camera'].update(position=list(position),target=list(target),fov=fov,**values)
    def track(self,target,property,values):self.source['timeline']['tracks'].append({'target':target,'property':property,'interpolation':'linear','keyframes':[{'time':t,'value':v} for t,v in values]})
    def cloth(self,id,size,material,position=(0,0,0),rotation=(0,0,0),drape=.07):
        path=self.project_dir/'geometry'/(id+'-cloth.ply');write_ply(path,*cloth_grid(*size,drape=drape));return self.add(id,'mesh',material,position,rotation,geometry={'path':self.rel(path)})
    def puddle(self,id,size,material,position=(0,0,0),seed=0):
        path=self.project_dir/'geometry'/(id+'-'+digest({'size':size,'seed':seed})[:12]+'.ply');write_ply(path,*puddle_mesh(*size,seed=seed))
        return self.add(id,'mesh',material,position,geometry={'path':self.rel(path),'authoring':{'type':'flat_water_pool','radius_xy_m':list(size),'seed':seed}},tags=['no_collision'])
    def import_asset(self,asset,position=(0,0,0),rotation=(0,0,0),scale=1,instance=None,material_override=None,import_options=None):
        from .assets import import_model
        item=self.catalog[asset];files=item['files'];source=next(f for f in files if Path(f['path']).suffix.lower() in ['.gltf','.glb','.obj'])
        overrides=copy.deepcopy(item.get('material_overrides') or {})
        for props in overrides.values():
            if props.get('opacity'):props['opacity']=str(LIBRARY/props['opacity'])
        import_key=digest({'asset':asset,'files':files,'overrides':overrides,'options':import_options,
                           'importer_sha256':hashlib.sha256(Path(__file__).with_name('assets.py').read_bytes()).hexdigest()})
        if import_key not in self.imported:
            cache=self.project_dir/'assets'/('import-'+asset+'-'+import_key[:12]+'.json')
            if cache.exists():self.imported[import_key]=json.loads(cache.read_text())
            else:
                imported=import_model(LIBRARY/source['path'],self.project_dir,asset_id=asset,material_overrides=overrides,import_options=import_options)
                atomic_json(cache,imported);self.imported[import_key]=imported
        imported=copy.deepcopy(self.imported[import_key]);prefix=instance or self.id(asset)
        self.source['materials'].update(imported['materials']);scale3=[scale]*3 if isinstance(scale,(int,float)) else list(scale)
        ids=[]
        for e in imported['entities']:
            e['id']=prefix+'__'+e['id'];e['name']=prefix.replace('_',' ').title()+' / '+e.get('name','Mesh');e['position']=list(position);e['rotation']=list(rotation);e['scale']=scale3;e['parent']=None
            if material_override:e['material']=material_override
            self.source['entities'].append(e);ids.append(e['id'])
        self.register_asset(asset)
        return {'ids':ids,'metadata':imported.get('metadata',{}),'materials':list(imported['materials'])}
    def finish(self):
        from .bindings import resolve_opening_bindings
        resolve_opening_bindings(self.source)
        self.source['annotations'].append({'id':'scene_intent','kind':'scene_specification','text':'Editable real 3D source, physical materials, offline licensed assets, native CPU rendering. No reference image is used as the scene.'})
        return ProjectStore.create(self.project_dir,source=self.source)

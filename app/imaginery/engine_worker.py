"""One process owns all interacting Bullet bodies and the accepted-step clock."""
from __future__ import annotations
import copy
import hashlib
import heapq
import hmac
import json
import math
import os
import re
from pathlib import Path
import sys
import time
import threading
import uuid
from multiprocessing.connection import Listener
import numpy as np
import pybullet as bullet
from .store import atomic_json,digest

class NativeWorld:
    def __init__(self,folder):
        self.lock=threading.RLock();self.network=None
        self.folder=Path(folder);self.config=json.loads((self.folder/'config.json').read_text())
        self.key=(self.folder/'auth.key').read_bytes();self.cid=bullet.connect(bullet.DIRECT)
        self.events=[];self.accepted={};self.outcomes=[];self.clock=0.;self.sequence=0;self.bodies={}
        self.initialize()
        path=self.folder/'events.json'
        if path.exists():
            events=json.loads(path.read_text())
            for event in events:self.perform(event['request'],replay=True)

    def initialize(self):
        bullet.resetSimulation(flags=bullet.RESET_USE_DEFORMABLE_WORLD,physicsClientId=self.cid);self.bodies={};self.clock=0.;self.sequence=0
        self.deformables={};self.fluids={}
        self.events=[];self.accepted={};self.outcomes=[]
        cfg=self.config['settings'];gravity=cfg.get('gravity',[0,0,-9.81])
        self.game=copy.deepcopy(cfg.get('game',{}));self.game.setdefault('inventories',{});self.game.setdefault('items',{});self.game.setdefault('flags',{})
        bullet.setGravity(*gravity,physicsClientId=self.cid)
        bullet.setPhysicsEngineParameter(deterministicOverlappingPairs=1,numSolverIterations=int(cfg.get('solver_iterations',80)),physicsClientId=self.cid)
        source=self.config['source'];entities=copy.deepcopy(cfg.get('bodies',source.get('entities',[])))
        from .physics import entity_meshes,scene_transforms
        from scipy.spatial.transform import Rotation
        from .snapshot import prepare_snapshot
        compiled=None
        transforms,visibility=scene_transforms({'entities':entities})
        for e in entities:
            if not visibility[e['id']] or e.get('physics',{}).get('collider',True) is False:continue
            eid=e['id'];params=e.get('params',{});shape=e.get('kind','box');transform=transforms[eid]
            scale=np.linalg.norm(transform[:3,:3],axis=0)
            rotation_matrix=transform[:3,:3]/scale
            shear=not np.allclose(rotation_matrix.T@rotation_matrix,np.eye(3),atol=1e-8)
            if np.linalg.det(rotation_matrix)<0:scale[0]*=-1;rotation_matrix[:,0]*=-1
            dynamics=e.get('physics',{});mass=float(dynamics.get('mass_kg',e.get('mass_kg',0)))
            position=transform[:3,3].tolist();quat=Rotation.from_matrix(rotation_matrix).as_quat().tolist()
            if shear:shape='transformed_mesh'
            if shape=='sphere':
                radius=float(params.get('radius',e.get('radius',.5)))*float(max(scale));cs=bullet.createCollisionShape(bullet.GEOM_SPHERE,radius=radius,physicsClientId=self.cid);extent=[radius]*3
            elif shape in {'box','plane','rectangle'}:
                size=np.asarray(params.get('size',e.get('size',[1,1,1])),float)
                if len(size)==2:size=np.r_[size,.01]
                extent=(size*scale/2).tolist();cs=bullet.createCollisionShape(bullet.GEOM_BOX,halfExtents=extent,physicsClientId=self.cid)
            elif shape in {'cylinder','capsule'}:
                radius=float(params.get('radius',.25))*float(max(scale[:2]));height=float(params.get('height',params.get('length',1)))*float(scale[2]);extent=[radius,radius,height/2]
                cs=bullet.createCollisionShape(bullet.GEOM_CAPSULE if shape=='capsule' else bullet.GEOM_CYLINDER,radius=radius,height=height,physicsClientId=self.cid)
            else:
                if compiled is None:compiled=prepare_snapshot(source,Path(self.config['project_dir']))
                ce=next(x for x in compiled['entities'] if x['id']==eid)
                meshes,unsupported=entity_meshes(ce,Path(self.config['project_dir']))
                if unsupported or not meshes:raise ValueError('Native collider has no geometry: '+eid+': '+str(unsupported))
                vertices=[];indices=[]
                for mesh in meshes:
                    points=np.asarray(mesh['vertices'])
                    if shear:points=points@transform[:3,:3].T
                    else:points=points*scale
                    offset=len(vertices);vertices.extend(points.tolist());indices.extend((np.asarray(mesh['faces'])+offset).ravel().tolist())
                if shear:quat=[0,0,0,1]
                extent=((np.max(vertices,axis=0)-np.min(vertices,axis=0))/2).tolist()
                cs=bullet.createCollisionShape(bullet.GEOM_MESH,vertices=vertices,indices=indices,flags=bullet.GEOM_FORCE_CONCAVE_TRIMESH if mass==0 else 0,physicsClientId=self.cid)
            if mass<0 or not np.isfinite(mass):raise ValueError('Mass must be finite and nonnegative')
            bid=bullet.createMultiBody(baseMass=mass,baseCollisionShapeIndex=cs,basePosition=position,baseOrientation=quat,physicsClientId=self.cid)
            if min(extent)<=0:raise ValueError('Collider has no positive thickness: '+eid)
            radius=max(.00001,min(extent)*.5)
            bullet.changeDynamics(bid,-1,lateralFriction=float(dynamics.get('friction',.5)),restitution=float(dynamics.get('restitution',0)),ccdSweptSphereRadius=radius,contactProcessingThreshold=0,physicsClientId=self.cid)
            bullet.resetBaseVelocity(bid,e.get('velocity',[0,0,0]),e.get('angular_velocity',[0,0,0]),physicsClientId=self.cid)
            self.bodies[eid]={'body_id':bid,'mass':mass,'extent':extent,'source':e,'world_scale':scale.tolist(),'shear':shear}
            if shear:self.bodies[eid]['baked_mesh']={'vertices':vertices,'faces':np.asarray(indices).reshape(-1,3).tolist()}
        self.min_extent=max(.0001,min((min(x['extent']) for x in self.bodies.values()),default=.01))
        from .nonrigid import Deformable,Fluid
        for settings in cfg.get('deformables',[]):
            d=Deformable({**settings,'project_dir':self.config['project_dir']},self.folder,self.cid,self.bodies);self.deformables[d.id]=d
        for settings in cfg.get('fluids',[]):
            f=Fluid(settings,self.cid);self.fluids[f.id]=f;self.min_extent=min(self.min_extent,f.radius)

    def state(self):
        rows={}
        for eid,row in self.bodies.items():
            p,q=bullet.getBasePositionAndOrientation(row['body_id'],physicsClientId=self.cid);v,w=bullet.getBaseVelocity(row['body_id'],physicsClientId=self.cid)
            rows[eid]={'position':list(p),'orientation_xyzw':list(q),'linear_velocity':list(v),'angular_velocity':list(w),'mass_kg':row['mass']}
        state={'world_id':self.config['id'],'project_id':self.config['project_id'],'time_seconds':self.clock,'sequence':self.sequence,'bodies':rows,'deformables':{k:v.state() for k,v in self.deformables.items()},'fluids':{k:v.state() for k,v in self.fluids.items()},'game':copy.deepcopy(self.game),'implementation':self.config['implementation']}
        state['state_hash']=digest(state);return state

    def _outcome(self,event_id,kind,details):
        payload={'event_id':event_id,'project_id':self.config['project_id'],'world_id':self.config['id'],
            'kind':kind,'accepted_sequence':self.sequence,'time_seconds':self.clock,'details':details,'state':self.state()}
        envelope={'payload':payload,'signature':hmac.new(self.key,digest(payload).encode(),hashlib.sha256).hexdigest()}
        atomic_json(self.folder/'outcomes'/(event_id+'.json'),envelope);self.outcomes.append(event_id);return payload

    def perform(self,request,replay=False):
        previous=copy.deepcopy(self.events) if not replay else None
        try:return self._perform(request,replay)
        except Exception:
            if not replay:
                self.initialize()
                for event in previous:self._perform(event['request'],replay=True)
                atomic_json(self.folder/'events.json',self.events)
            raise

    def _perform(self,request,replay=False):
        op=request['operation'];eid=request.get('event_id') or uuid.uuid4().hex
        if not isinstance(eid,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',eid):raise ValueError('Invalid accepted event identity')
        request=copy.deepcopy(request);request['event_id']=eid
        if eid in self.accepted:
            if self.accepted[eid]['request_hash']!=digest(request):raise ValueError('Event ID reused with different action')
            return self.accepted[eid]['result']
        if request.get('expected_sequence',self.sequence)!=self.sequence:raise ValueError('World state sequence conflict')
        if op=='action':
            bid=self.bodies[request['entity_id']]['body_id'];action=request['action']
            if action=='velocity':bullet.resetBaseVelocity(bid,request.get('linear',[0,0,0]),request.get('angular',[0,0,0]),physicsClientId=self.cid)
            elif action=='impulse':
                mass=self.bodies[request['entity_id']]['mass']
                if mass<=0:raise ValueError('Impulse needs a dynamic body')
                v,w=bullet.getBaseVelocity(bid,physicsClientId=self.cid);v=np.asarray(v)+np.asarray(request['impulse_ns'])/mass
                bullet.resetBaseVelocity(bid,v.tolist(),w,physicsClientId=self.cid)
            elif action=='transform':
                position=request['position'];quat=request.get('orientation_xyzw',[0,0,0,1]);bullet.resetBasePositionAndOrientation(bid,position,quat,physicsClientId=self.cid)
            else:raise ValueError('Unknown world action')
            details={'entity_id':request['entity_id'],'action':action}
        elif op=='step':
            seconds=float(request.get('seconds',1/60))
            if not math.isfinite(seconds) or seconds<=0 or seconds>60:raise ValueError('Step interval must be in (0,60] seconds')
            max_speed=0
            for row in self.bodies.values():
                v,w=bullet.getBaseVelocity(row['body_id'],physicsClientId=self.cid);max_speed=max(max_speed,float(np.linalg.norm(v)+np.linalg.norm(w)*max(row['extent'])))
            steps=max(int(math.ceil(seconds*240)),int(math.ceil(seconds*(max_speed+9.81*seconds)/(self.min_extent*.5))))
            if self.fluids:steps=max(steps,max(int(math.ceil(seconds/f.stable_dt())) for f in self.fluids.values()))
            if steps>int(request.get('max_substeps',100000)):raise ValueError('CCD resolution exceeds declared substep budget')
            dt=seconds/steps;bullet.setTimeStep(dt,physicsClientId=self.cid)
            contacts=[]
            for i in range(steps):
                for fluid in self.fluids.values():fluid.apply_forces()
                bullet.stepSimulation(physicsClientId=self.cid)
                if request.get('contacts',True):
                    contacts.extend({'a':c[1],'b':c[2],'position':c[5],'normal':c[7],'distance_m':c[8],'normal_force_n':c[9],'sample':i} for c in bullet.getContactPoints(physicsClientId=self.cid))
            self.clock+=seconds;details={'substeps':steps,'dt_seconds':dt,'contacts':contacts,'ccd_displacement_bound_m':self.min_extent*.5}
        elif op=='navigate':details=self.navigate(request)
        elif op=='interact':details=self.interact(request)
        else:raise ValueError('Unknown physical mutation')
        self.sequence+=1;result=self._outcome(eid,op,details)
        canonical=copy.deepcopy(request);canonical['event_id']=eid
        self.events.append({'request':canonical,'result_hash':digest(result)})
        self.accepted[eid]={'request_hash':digest(canonical),'result':result}
        if not replay:atomic_json(self.folder/'events.json',self.events)
        return result

    def interact(self,args):
        actor=args['entity_id'];target=args['target_id'];action=args['action'];definition=self.game.get('interactions',{}).get(target,{})
        if actor not in self.bodies or target not in self.bodies:raise ValueError('Interaction entity is absent')
        if action not in definition.get('actions',[]):raise ValueError('Action is not offered by this target')
        a=np.asarray(bullet.getBasePositionAndOrientation(self.bodies[actor]['body_id'],physicsClientId=self.cid)[0]);b=np.asarray(bullet.getBasePositionAndOrientation(self.bodies[target]['body_id'],physicsClientId=self.cid)[0])
        inventory=self.game['inventories'].setdefault(actor,[]);held=self.game['items'].get(target,{}).get('held_by')==actor
        if not held and np.linalg.norm(a-b)>float(definition.get('reach_m',2)):raise ValueError('Target is outside actual interaction reach')
        if definition.get('requires_item') and definition['requires_item'] not in inventory:raise ValueError('Interaction requires an inventory item')
        bid=self.bodies[target]['body_id']
        if action=='pickup':
            item=self.game['items'].setdefault(target,{})
            if item.get('held_by'):raise ValueError('Item already held')
            inventory.append(target);item['held_by']=actor;bullet.changeDynamics(bid,-1,mass=0,physicsClientId=self.cid);bullet.setCollisionFilterGroupMask(bid,-1,0,0,physicsClientId=self.cid);bullet.resetBasePositionAndOrientation(bid,[100000,100000,100000],[0,0,0,1],physicsClientId=self.cid)
        elif action=='drop':
            if not held:raise ValueError('Actor does not hold this item')
            inventory.remove(target);self.game['items'][target].pop('held_by');bullet.resetBasePositionAndOrientation(bid,(a+np.asarray(args.get('offset',[.4,0,0]))).tolist(),[0,0,0,1],physicsClientId=self.cid);bullet.setCollisionFilterGroupMask(bid,-1,1,-1,physicsClientId=self.cid);bullet.changeDynamics(bid,-1,mass=self.bodies[target]['mass'],physicsClientId=self.cid)
        elif action=='toggle':
            flag=definition.get('flag',target+'_open');value=not self.game['flags'].get(flag,False);self.game['flags'][flag]=value
            position=definition.get('open_position' if value else 'closed_position')
            if position is not None:bullet.resetBasePositionAndOrientation(bid,position,definition.get('orientation_xyzw',[0,0,0,1]),physicsClientId=self.cid)
        elif action=='use':
            item=definition.get('consume_item')
            if item and item not in inventory:raise ValueError('Consumable item is absent')
            for key,value in definition.get('effects',{}).items():self.game['flags'][key]=copy.deepcopy(value)
            if item:
                inventory.remove(item);self.game['items'].setdefault(item,{})['consumed']=True
        else:raise ValueError('Unknown game interaction')
        return {'actor':actor,'target':target,'action':action,'inventory':list(inventory),'flags':copy.deepcopy(self.game['flags'])}

    def navigate(self,args):
        actor=args['entity_id'];row=self.bodies[actor];bid=row['body_id'];pos,quat=bullet.getBasePositionAndOrientation(bid,physicsClientId=self.cid)
        target=np.asarray(args['target'],float);start=np.asarray(pos);cell=float(args.get('cell_m',.2));margin=float(args.get('margin_m',2))
        if cell<=0:raise ValueError('Navigation cell size must be positive')
        low=np.minimum(start[:2],target[:2])-margin;high=np.maximum(start[:2],target[:2])+margin
        dims=np.ceil((high-low)/cell).astype(int)+1
        if np.prod(dims)>200000:raise ValueError('Navigation raster exceeds declared resource budget')
        s=tuple(np.round((start[:2]-low)/cell).astype(int));goal=tuple(np.round((target[:2]-low)/cell).astype(int));cache={}
        def point(k):return [float(low[0]+k[0]*cell),float(low[1]+k[1]*cell),float(start[2])]
        def free(k):
            if min(k)<0 or k[0]>=dims[0] or k[1]>=dims[1]:return False
            if k in cache:return cache[k]
            bullet.resetBasePositionAndOrientation(bid,point(k),quat,physicsClientId=self.cid)
            okay=True
            for other in self.bodies.values():
                if other['body_id']==bid:continue
                for contact in bullet.getClosestPoints(bid,other['body_id'],distance=0,physicsClientId=self.cid):
                    # Ground support is allowed; lateral penetration blocks.
                    if contact[8]<-float(args.get('penetration_tolerance_m',.001)) and contact[7][2]<.8:okay=False;break
                if not okay:break
            cache[k]=okay;return okay
        queue=[(0.,s)];cost={s:0.};parent={};visited=set()
        while queue:
            _,cur=heapq.heappop(queue)
            if cur in visited:continue
            visited.add(cur)
            if cur==goal:break
            for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
                nxt=(cur[0]+dx,cur[1]+dy)
                if not free(nxt):continue
                nc=cost[cur]+1
                if nc<cost.get(nxt,float('inf')):cost[nxt]=nc;parent[nxt]=cur;heapq.heappush(queue,(nc+abs(nxt[0]-goal[0])+abs(nxt[1]-goal[1]),nxt))
        bullet.resetBasePositionAndOrientation(bid,start.tolist(),quat,physicsClientId=self.cid)
        if goal not in visited:return {'reached':False,'reason':'unreachable','visited':len(visited),'path':[]}
        path=[goal]
        while path[-1]!=s:path.append(parent[path[-1]])
        path.reverse();points=[start.tolist()]+[point(k) for k in path[1:]]+[target.tolist()]
        traversed=[points[0]]
        # Recheck native collider at every sub-cell sample during traversal.
        for a,b in zip(points,points[1:]):
            a,b=np.asarray(a),np.asarray(b);n=max(1,int(np.ceil(np.linalg.norm(b-a)/min(cell/4,self.min_extent))))
            for t in np.linspace(0,1,n+1)[1:]:
                p=a+(b-a)*t;bullet.resetBasePositionAndOrientation(bid,p.tolist(),quat,physicsClientId=self.cid)
                if any(c[8]<-.001 and c[7][2]<.8 for o in self.bodies.values() if o['body_id']!=bid for c in bullet.getClosestPoints(bid,o['body_id'],0,physicsClientId=self.cid)):
                    bullet.resetBasePositionAndOrientation(bid,traversed[-1],quat,physicsClientId=self.cid)
                    return {'reached':False,'reason':'collider_blocked_after_plan','path':points,'traversed':traversed}
                traversed.append(p.tolist())
        return {'reached':bool(np.linalg.norm(np.asarray(traversed[-1])-target)<=.001),'path':points,'samples':len(traversed),'visited':len(visited)}

    def handle(self,request):
        op=request['operation']
        if op=='ping':return {'owner_pid':os.getpid(),'implementation':self.config['implementation']}
        if op=='state':return self.state()
        if op in {'action','step','navigate','interact'}:return self.perform(request)
        if op=='connect':
            from .network_game import NetworkAuthority
            if self.network is None:self.network=NetworkAuthority(self)
            return self.network.connect(request)
        if op=='save':
            payload={'world_id':self.config['id'],'config_hash':digest(self.config),'events':self.events,'state_hash':self.state()['state_hash'],'implementation':self.config['implementation']}
            record={'payload':payload,'signature':hmac.new(self.key,digest(payload).encode(),hashlib.sha256).hexdigest()}
            path=Path(request.get('path',self.folder/'checkpoint.json'));atomic_json(path,record)
            return {'path':str(path),'state_hash':payload['state_hash'],'events':len(self.events),'restore_method':'complete accepted-event replay'}
        if op=='restore':
            checkpoint=request['checkpoint']
            if checkpoint['config_hash']!=digest(self.config) or checkpoint['implementation']!=self.config['implementation']:raise ValueError('Checkpoint configuration or implementation mismatch')
            if self.network is not None:self.network.revoke_all()
            self.initialize()
            for event in checkpoint['events']:self.perform(event['request'],replay=True)
            actual=self.state()['state_hash']
            if actual!=checkpoint['state_hash']:raise ValueError('Native replay diverged from checkpoint')
            atomic_json(self.folder/'events.json',self.events);return self.state()
        if op=='snapshot':
            from .meshes import write_ply
            source=copy.deepcopy(self.config['source']);state=self.state()
            observed=self.folder/'observations'/state['state_hash'];observed.mkdir(parents=True,exist_ok=True)
            for e in source['entities']:
                if self.game['items'].get(e['id'],{}).get('held_by') or self.game['items'].get(e['id'],{}).get('consumed'):e['visible']=False
                if e['id'] in state['bodies']:
                    b=state['bodies'][e['id']];row=self.bodies[e['id']];e['position']=b['position'];e['rotation']=np.rad2deg(bullet.getEulerFromQuaternion(b['orientation_xyzw'])).tolist();e['scale']=row['world_scale'];e.pop('parent',None)
                    if row['shear']:
                        path=observed/(e['id']+'.ply');write_ply(path,**row['baked_mesh']);e['kind']='mesh';e['params']={'path':str(path)};e['geometry']={'path':str(path)};e['scale']=[1,1,1]
            for eid,body in self.deformables.items():
                current=state['deformables'][eid];path=observed/(eid+'.ply');write_ply(path,current['vertices'],current['faces'])
                source['entities']=[e for e in source['entities'] if e['id']!=eid]
                source['entities'].append({'id':eid,'kind':'mesh','name':eid,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':body.settings.get('material','default'),'visible':True,'params':{'path':str(path)},'geometry':{'path':str(path)}})
            for eid,fluid in self.fluids.items():
                vertices,faces,receipt=fluid.surface(request.get('fluid_surface_spacing_m'));path=observed/(eid+'.ply');write_ply(path,vertices,faces)
                source['materials'].setdefault('world-fluid',{'id':'world-fluid','name':'Fluid surface','type':'water','base_color':[.5,.75,.9],'roughness':.03,'ior':1.333})
                source['entities']=[e for e in source['entities'] if e['id']!=eid]
                source['entities'].append({'id':eid,'kind':'mesh','name':eid,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':fluid.settings.get('material','world-fluid'),'visible':True,'params':{'path':str(path)},'geometry':{'path':str(path)},'observation':receipt})
            return {'source':source,'world_state':state}
        if op=='close':return {'closed':True}
        raise ValueError('Unknown EngineHost operation: '+op)

def main():
    folder=Path(sys.argv[1]);world=NativeWorld(folder)
    with Listener(('127.0.0.1',0),authkey=world.key) as listener:
        atomic_json(folder/'owner.json',{'port':listener.address[1],'pid':os.getpid(),'started_at':time.time()})
        while True:
            with listener.accept() as conn:
                request=conn.recv()
                try:
                    with world.lock:result=world.handle(request)
                    conn.send({'result':result})
                except Exception as exc:conn.send({'error':type(exc).__name__+': '+str(exc)})
                if request.get('operation')=='close':break
    if world.network is not None:world.network.close()
    bullet.disconnect(world.cid)

if __name__=='__main__':main()

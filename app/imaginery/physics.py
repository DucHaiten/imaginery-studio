"""FCL collision queries over the exact compiled source meshes.

Capsule walking is a conservative discrete sweep with a declared maximum
translation per query. It is not advertised as continuous rigid-body dynamics.
"""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np

def matrix(entity):
    x,y,z=np.radians(entity.get('rotation',[0,0,0]));cx,sx=math.cos(x),math.sin(x);cy,sy=math.cos(y),math.sin(y);cz,sz=math.cos(z),math.sin(z)
    rx=np.array([[1,0,0],[0,cx,-sx],[0,sx,cx]])
    ry=np.array([[cy,0,sy],[0,1,0],[-sy,0,cy]])
    rz=np.array([[cz,-sz,0],[sz,cz,0],[0,0,1]])
    m=np.eye(4);m[:3,:3]=rz@ry@rx@np.diag(entity.get('scale',[1,1,1]));m[:3,3]=entity.get('position',[0,0,0]);return m

class CollisionWorld:
    def __init__(self,snapshot,project_dir):
        import fcl,trimesh
        self.fcl=fcl;self.revision=snapshot['revision'];self.objects=[];self.project_dir=Path(project_dir)
        entities={e['id']:e for e in snapshot['entities']};transforms={}
        def visible(eid):
            e=entities[eid]
            return e.get('visible',True) and (visible(e['parent']) if e.get('parent') else True)
        def world(eid,chain=()):
            if eid in chain:raise ValueError('Parent cycle in collision source')
            if eid in transforms:return transforms[eid]
            e=entities[eid];m=matrix(e)
            if e.get('parent'):m=world(e['parent'],chain+(eid,))@m
            transforms[eid]=m;return m
        for e in entities.values():
            if not visible(e['id']) or 'no_collision' in e.get('tags',[]) or e['kind']=='curves':continue
            m=world(e['id']);p=e.get('params',{});g=e.get('geometry',{});parts=g.get('parts') or [g]
            meshes=[]
            for part in parts:
                if part.get('path'):
                    mesh=trimesh.load(self.project_dir/part['path'],force='mesh',process=False)
                    meshes.append((mesh,part.get('id')))
            if not meshes:
                kind=e['kind']
                if kind=='box':mesh=trimesh.creation.box(p.get('size',[1,1,1]))
                elif kind=='sphere':mesh=trimesh.creation.icosphere(subdivisions=3,radius=p.get('radius',.5))
                elif kind=='cylinder':mesh=trimesh.creation.cylinder(radius=p.get('radius',.5),height=p.get('length',1),sections=64)
                elif kind in ['rectangle','disk']:continue
                else:continue
                meshes=[(mesh,None)]
            for mesh,pid in meshes:
                v=np.asarray(mesh.vertices)@m[:3,:3].T+m[:3,3]
                faces=np.ascontiguousarray(mesh.faces,dtype=np.int32)
                model=fcl.BVHModel();model.beginModel(len(v),len(faces));model.addSubModel(np.ascontiguousarray(v,dtype=np.float64),faces);model.endModel()
                obj=fcl.CollisionObject(model,fcl.Transform())
                self.objects.append((obj,e['id'],pid))

    def capsule(self,feet,radius=.22,height=1.75):
        if height<2*radius or radius<=0:raise ValueError('Capsule height must exceed its diameter')
        fcl=self.fcl;center=np.array(feet,dtype=float)+[0,0,height/2]
        return fcl.CollisionObject(fcl.Capsule(radius,height-2*radius),fcl.Transform(center))

    def overlap_capsule(self,feet,radius=.22,height=1.75):
        fcl=self.fcl;cap=self.capsule(feet,radius,height);hits=[]
        for obj,eid,pid in self.objects:
            result=fcl.CollisionResult()
            count=fcl.collide(cap,obj,fcl.CollisionRequest(num_max_contacts=1,enable_contact=True),result)
            if count:hits.append({'entity_id':eid,'part_id':pid})
        return {'revision':self.revision,'blocked':bool(hits),'hits':hits}

    def sweep_capsule(self,start,end,radius=.22,height=1.75,max_step=.02):
        if not 0<max_step<=radius/2:raise ValueError('Sweep step must be positive and at most half the capsule radius')
        start=np.asarray(start,dtype=float);end=np.asarray(end,dtype=float);delta=end-start;length=float(np.linalg.norm(delta));steps=max(1,math.ceil(length/max_step));last=start
        for i in range(steps+1):
            p=start+delta*i/steps;r=self.overlap_capsule(p,radius,height)
            if r['blocked']:
                return {**r,'position':last.tolist(),'requested_position':end.tolist(),'distance':float(np.linalg.norm(last-start)),'steps':i+1,'max_step_m':max_step,'method':'FCL triangle-mesh capsule discrete sweep'}
            last=p
        return {'revision':self.revision,'blocked':False,'hits':[],'position':end.tolist(),'distance':length,'steps':steps+1,'max_step_m':max_step,'method':'FCL triangle-mesh capsule discrete sweep'}

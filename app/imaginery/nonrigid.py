"""Coupled deformable meshes and weakly compressible SPH in the world owner.

Bullet solves deformable/rigid contacts and particle/rigid reaction impulses.
SPH pressure and viscosity forces are symmetric pair forces, accumulated before
the same accepted native step. No independently advanced duplicate world exists.
"""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
import pybullet as bullet
from scipy.spatial import cKDTree
from .store import digest

class Deformable:
    def __init__(self,settings,folder,cid,rigid):
        self.settings=settings;self.cid=cid;self.id=settings['id']
        if settings.get('path'):
            path=Path(settings['path']);path=path if path.is_absolute() else Path(settings['project_dir'])/path
        else:
            vertices=np.asarray(settings['vertices'],float);faces=np.asarray(settings['faces'],int)
            from .meshes import validate_mesh_arrays
            validate_mesh_arrays(vertices,faces)
            path=Path(folder)/(digest({'vertices':vertices.tolist(),'faces':faces.tolist()})+'.obj')
            path.write_text('\n'.join(['v '+' '.join(map(str,v)) for v in vertices]+['f '+' '.join(str(int(i)+1) for i in f) for f in faces])+'\n')
        import trimesh
        mesh=trimesh.load(path,process=False,force='mesh');self.faces=np.asarray(mesh.faces,int)
        mass=float(settings.get('mass_kg',1))
        if mass<=0:raise ValueError('Deformable mass must be positive')
        self.body_id=bullet.loadSoftBody(str(path),basePosition=settings.get('position',[0,0,0]),
            baseOrientation=settings.get('orientation_xyzw',[0,0,0,1]),scale=float(settings.get('scale',1)),
            mass=mass,useNeoHookean=int(settings.get('model')=='neo_hookean'),useMassSpring=int(settings.get('model','mass_spring')=='mass_spring'),
            useBendingSprings=1,springElasticStiffness=float(settings.get('elastic_stiffness',100)),
            springDampingStiffness=float(settings.get('damping',.1)),springBendingStiffness=float(settings.get('bending_stiffness',.1)),springDampingAllDirections=1,
            NeoHookeanMu=float(settings.get('mu',40)),NeoHookeanLambda=float(settings.get('lambda',100)),NeoHookeanDamping=float(settings.get('neo_damping',.01)),
            useSelfCollision=int(settings.get('self_collision',True)),frictionCoeff=float(settings.get('friction',.5)),useFaceContact=1,
            collisionMargin=float(settings.get('collision_margin',.005)),physicsClientId=cid)
        if self.body_id<0:raise RuntimeError('Native deformable creation failed')
        self.anchors=[]
        for anchor in settings.get('anchors',[]):
            vertex=int(anchor['vertex']);target=rigid[anchor['body']]['body_id'] if anchor.get('body') else -1
            if not 0<=vertex<len(mesh.vertices):raise ValueError('Anchor vertex outside mesh')
            self.anchors.append(bullet.createSoftBodyAnchor(self.body_id,vertex,target,int(anchor.get('link',-1)),physicsClientId=cid))
        self.rest=self.positions().copy()

    def positions(self):return np.asarray(bullet.getMeshData(self.body_id,flags=bullet.MESH_DATA_SIMULATION_MESH,physicsClientId=self.cid)[1],float)

    def state(self):
        vertices=self.positions()
        if not np.isfinite(vertices).all():raise RuntimeError('Deformable solver diverged')
        return {'body_id':self.body_id,'vertices':vertices.tolist(),'faces':self.faces.tolist(),'max_displacement_m':float(np.max(np.linalg.norm(vertices-self.rest,axis=1))),'anchor_count':len(self.anchors),'model':self.settings.get('model','mass_spring')}

class Fluid:
    def __init__(self,settings,cid):
        self.settings=settings;self.cid=cid;self.id=settings['id'];self.rho0=float(settings.get('density_kg_m3',1000))
        spacing=float(settings.get('spacing_m',.05));self.h=float(settings.get('smoothing_radius_m',spacing*2));self.mass=float(settings.get('particle_mass_kg',self.rho0*spacing**3))
        self.sound=float(settings.get('sound_speed_m_s',10));self.viscosity=float(settings.get('viscosity_pa_s',.01));self.radius=float(settings.get('collision_radius_m',spacing*.35))
        if min(self.h,self.mass,self.rho0,self.sound,self.radius)<=0 or self.viscosity<0:raise ValueError('Fluid parameters must be finite positive physical scales')
        if settings.get('positions') is not None:positions=np.asarray(settings['positions'],float)
        else:
            dims=np.asarray(settings.get('grid',[4,4,4]),int)
            if dims.shape!=(3,) or np.any(dims<1):raise ValueError('Fluid grid needs three positive dimensions')
            positions=np.stack(np.meshgrid(*(np.arange(int(n))*spacing for n in dims),indexing='ij'),axis=-1).reshape(-1,3)+np.asarray(settings.get('origin',[0,0,1]))
        if positions.ndim!=2 or positions.shape[1]!=3 or not np.isfinite(positions).all() or not 0<len(positions)<=20000:raise ValueError('Invalid fluid positions/budget')
        collision=bullet.createCollisionShape(bullet.GEOM_SPHERE,radius=self.radius,physicsClientId=cid);self.bodies=[]
        for position in positions:
            bid=bullet.createMultiBody(baseMass=self.mass,baseCollisionShapeIndex=collision,basePosition=position.tolist(),physicsClientId=cid)
            bullet.setCollisionFilterGroupMask(bid,-1,collisionFilterGroup=2,collisionFilterMask=1,physicsClientId=cid)
            bullet.changeDynamics(bid,-1,lateralFriction=float(settings.get('boundary_friction',.02)),restitution=float(settings.get('restitution',.05)),linearDamping=0,angularDamping=0,ccdSweptSphereRadius=self.radius*.8,contactProcessingThreshold=0,physicsClientId=cid)
            bullet.resetBaseVelocity(bid,settings.get('velocity',[0,0,0]),physicsClientId=cid);self.bodies.append(bid)
        self.last_density=np.full(len(positions),self.rho0);self.last_force=np.zeros_like(positions);self.neighbor_pairs=0

    def arrays(self):
        positions=np.asarray([bullet.getBasePositionAndOrientation(b,physicsClientId=self.cid)[0] for b in self.bodies]);velocities=np.asarray([bullet.getBaseVelocity(b,physicsClientId=self.cid)[0] for b in self.bodies]);return positions,velocities

    def stable_dt(self):
        _,v=self.arrays();speed=float(np.linalg.norm(v,axis=1).max(initial=0))
        return min(.4*self.h/(self.sound+speed),.125*self.h*self.h*self.rho0/max(self.viscosity,1e-12))

    def apply_forces(self):
        p,v=self.arrays();h=self.h;n=len(p);pairs=cKDTree(p).query_pairs(h,output_type='ndarray');self.neighbor_pairs=len(pairs)
        poly6=315/(64*math.pi*h**9);rho=np.full(n,self.mass*poly6*h**6);force=np.zeros((n,3))
        if len(pairs):
            i,j=pairs.T;delta=p[i]-p[j];r=np.linalg.norm(delta,axis=1);valid=r>1e-10;i=i[valid];j=j[valid];delta=delta[valid];r=r[valid]
            kernel=poly6*(h*h-r*r)**3
            np.add.at(rho,i,self.mass*kernel);np.add.at(rho,j,self.mass*kernel)
            pressure=self.sound*self.sound*np.maximum(rho-self.rho0,0)
            gradient=(-45/(math.pi*h**6)*(h-r)**2)[:,None]*delta/r[:,None]
            pair_force=-self.mass*self.mass*(pressure[i]/rho[i]**2+pressure[j]/rho[j]**2)[:,None]*gradient
            lap=45/(math.pi*h**6)*(h-r)
            pair_force+=self.viscosity*self.mass*self.mass*(lap/(rho[i]*rho[j]))[:,None]*(v[j]-v[i])
            np.add.at(force,i,pair_force);np.add.at(force,j,-pair_force)
        if not np.isfinite(force).all():raise RuntimeError('Fluid pressure solver diverged')
        for bid,position,f in zip(self.bodies,p,force):bullet.applyExternalForce(bid,-1,f.tolist(),position.tolist(),bullet.WORLD_FRAME,physicsClientId=self.cid)
        self.last_density=rho;self.last_force=force

    def state(self):
        p,v=self.arrays()
        if not np.isfinite(p).all() or not np.isfinite(v).all():raise RuntimeError('Fluid state is nonfinite')
        return {'positions':p.tolist(),'velocities':v.tolist(),'particle_count':len(p),'particle_mass_kg':self.mass,
          'mass_kg':self.mass*len(p),'density_range_kg_m3':[float(self.last_density.min()),float(self.last_density.max())],
          'pair_force_residual_n':float(np.linalg.norm(self.last_force.sum(axis=0))),'momentum_kg_m_s':(self.mass*v.sum(axis=0)).tolist(),
          'neighbor_pairs':self.neighbor_pairs,'kernel':'poly6_density_spiky_pressure_viscosity_laplacian','boundary_solver':'same Bullet accepted step'}

    def surface(self,resolution=None):
        from skimage.measure import marching_cubes
        p,_=self.arrays();dx=float(resolution or self.h/3)
        if dx<=0:raise ValueError('Fluid surface spacing must be positive')
        low=np.floor((p.min(axis=0)-self.h)/dx)*dx;high=p.max(axis=0)+self.h
        dims=np.ceil((high-low)/dx).astype(int)+1
        if np.prod(dims)>8000000:raise ValueError('Fluid surface grid exceeds eight million samples; supply a coarser spacing')
        field=np.zeros(tuple(dims),np.float32);extent=int(np.ceil(self.h/dx));kernel=315/(64*math.pi*self.h**9)
        offsets=np.stack(np.meshgrid(*(np.arange(-extent,extent+1) for _ in range(3)),indexing='ij'),axis=-1).reshape(-1,3)
        for particle in p:
            center=np.rint((particle-low)/dx).astype(int);grid=center+offsets;valid=np.all((grid>=0)&(grid<dims),axis=1);grid=grid[valid]
            distance=np.linalg.norm(low+grid*dx-particle,axis=1);values=self.mass*kernel*np.maximum(self.h*self.h-distance*distance,0)**3
            np.add.at(field,tuple(grid.T),values.astype(np.float32))
        level=float(self.settings.get('surface_density_kg_m3',self.rho0*.5))
        if not 0<level<float(field.max()):raise ValueError('Fluid surface density level does not intersect current particle density')
        vertices,faces,normals,_=marching_cubes(field,level=level,spacing=(dx,dx,dx));vertices+=low
        return vertices,faces,{'spacing_m':dx,'density_level_kg_m3':level,'samples':int(np.prod(dims))}

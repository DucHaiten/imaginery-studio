"""Measured collision coverage and conditional geometry acceptance.

Capsule walking uses a bounded discrete sweep. Contact measurements use minimum
surface distance; neither operation claims a rigid-body or penetration solver.
"""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
from .meshes import active_geometry_parts, primitive_mesh_arrays, validate_mesh_arrays, topology_report


def matrix(entity):
    x,y,z=np.radians(entity.get('rotation',[0,0,0]));cx,sx=math.cos(x),math.sin(x);cy,sy=math.cos(y),math.sin(y);cz,sz=math.cos(z),math.sin(z)
    rx=np.array([[1,0,0],[0,cx,-sx],[0,sx,cx]])
    ry=np.array([[cy,0,sy],[0,1,0],[-sy,0,cy]])
    rz=np.array([[cz,-sz,0],[sz,cz,0],[0,0,1]])
    m=np.eye(4);m[:3,:3]=rz@ry@rx@np.diag(entity.get('scale',[1,1,1]));m[:3,3]=entity.get('position',[0,0,0])
    if not np.isfinite(m).all() or abs(np.linalg.det(m[:3,:3])) == 0:
        raise ValueError('Geometry transform must be finite and nonsingular')
    return m


def scene_transforms(snapshot):
    entities={e['id']:e for e in snapshot['entities']};transforms={};visibility={}
    def visit(eid,chain=()):
        if eid in chain:raise ValueError('Parent cycle in geometry source')
        if eid in transforms:return
        e=entities[eid];m=matrix(e);shown=e.get('visible',True)
        if e.get('parent'):
            if e['parent'] not in entities:raise ValueError('Missing geometry parent')
            visit(e['parent'],chain+(eid,));m=transforms[e['parent']]@m;shown=shown and visibility[e['parent']]
        transforms[eid]=m;visibility[eid]=shown
    for eid in entities:visit(eid)
    return transforms,visibility


def entity_meshes(entity,project_dir):
    """Return structurally checked active triangles, with an explicit scope.

    Curves are not silently converted to a polygon collider. Analytic primitives
    use the shared native-compatible tessellation, also used by export.
    """
    if entity['kind']=='curves':
        return [],'unsupported_curve_collider'
    output=[]
    for part in active_geometry_parts(entity):
        if part.get('path'):
            import trimesh
            path=Path(project_dir)/part['path']
            if not path.is_file():raise ValueError(f"Geometry is missing: {part['path']}")
            if path.suffix.lower() in {'.serialized','.hair','.curves'}:
                return [],'unsupported_native_mesh_collider'
            # PLY texture repair reindexes rows even when process=False.
            # Preserve correspondence with the authored raw normals and UV.
            load_options={'fix_texture':False} if path.suffix.lower()=='.ply' else {}
            mesh=trimesh.load(path,force='mesh',process=False,**load_options)
            if not isinstance(mesh,trimesh.Trimesh):raise ValueError('Geometry did not load as a triangle mesh')
            normals=None
            raw=mesh.metadata.get('_ply_raw',{}).get('vertex',{}).get('data')
            names=getattr(getattr(raw,'dtype',None),'names',None) or ()
            normal_names={'nx','ny','nz'}
            if normal_names.intersection(names):
                if not normal_names.issubset(names):raise ValueError('PLY normals require nx, ny and nz')
                normals=np.column_stack([raw[name] for name in ('nx','ny','nz')])
            uv=getattr(mesh.visual,'uv',None)
            for u_name,v_name in (('u','v'),('s','t'),('texture_u','texture_v')):
                if u_name in names and v_name in names:
                    # Trimesh fills unused-row UV with zero; validate the authored values.
                    uv=np.column_stack([raw[u_name],raw[v_name]])
                    break
            checked=validate_mesh_arrays(mesh.vertices,mesh.faces,normals,uv)
            scope='triangle_mesh'
        elif entity['kind'] in {'box','sphere','cylinder','rectangle','disk'}:
            arrays=primitive_mesh_arrays(entity['kind'],entity.get('params',{}))
            checked=validate_mesh_arrays(*arrays)
            scope='tessellated_analytic_surface' if entity['kind'] in {'sphere','cylinder','disk'} else 'native_planar_surface'
        else:
            return [],'unsupported_geometry_kind_or_missing_compilation'
        output.append({'vertices':checked['vertices'],'faces':checked['faces'],'part_id':part.get('id'),
                       'role':part.get('role',part.get('surface')),'scope':scope})
    return output,None


class CollisionWorld:
    def __init__(self,snapshot,project_dir):
        import fcl
        self.fcl=fcl;self.revision=snapshot['revision'];self.objects=[];self.project_dir=Path(project_dir)
        transforms,visibility=scene_transforms(snapshot);coverage=[]
        for entity in snapshot['entities']:
            eid=entity['id']
            if not visibility[eid]:
                coverage.append({'entity_id':eid,'status':'excluded','reason':'hidden_in_hierarchy'});continue
            if 'no_collision' in entity.get('tags',[]):
                coverage.append({'entity_id':eid,'status':'excluded','reason':'explicit_no_collision_tag'});continue
            meshes,unsupported=entity_meshes(entity,self.project_dir)
            if unsupported:
                coverage.append({'entity_id':eid,'status':'unsupported','reason':unsupported});continue
            transform=transforms[eid]
            for mesh in meshes:
                v=np.asarray(mesh['vertices'],dtype=np.float64)@transform[:3,:3].T+transform[:3,3]
                faces=np.ascontiguousarray(mesh['faces'],dtype=np.int32)
                model=fcl.BVHModel();model.beginModel(len(faces),len(v));model.addSubModel(np.ascontiguousarray(v),faces);model.endModel()
                self.objects.append((fcl.CollisionObject(model,fcl.Transform()),eid,mesh['part_id']))
                coverage.append({'entity_id':eid,'part_id':mesh['part_id'],'status':'covered','scope':mesh['scope'],'triangles':len(faces)})
        self.coverage={'complete':not any(item['status']=='unsupported' for item in coverage),'entries':coverage,
                       'unsupported_entity_ids':[item['entity_id'] for item in coverage if item['status']=='unsupported'],
                       'method':'active geometry parts; triangle-surface BVH; analytic curves unsupported'}

    def capsule(self,feet,radius=.22,height=1.75):
        feet=np.asarray(feet,dtype=float)
        if feet.shape!=(3,) or not np.isfinite(feet).all() or not math.isfinite(radius) or not math.isfinite(height) or height<2*radius or radius<=0:
            raise ValueError('Capsule requires finite feet, positive radius, and height at least its diameter')
        center=feet+[0,0,height/2]
        return self.fcl.CollisionObject(self.fcl.Capsule(radius,height-2*radius),self.fcl.Transform(center))

    def overlap_capsule(self,feet,radius=.22,height=1.75):
        fcl=self.fcl;cap=self.capsule(feet,radius,height);hits=[]
        for obj,eid,pid in self.objects:
            result=fcl.CollisionResult()
            count=fcl.collide(cap,obj,fcl.CollisionRequest(num_max_contacts=1,enable_contact=True),result)
            if count:hits.append({'entity_id':eid,'part_id':pid})
        return {'revision':self.revision,'blocked':bool(hits),'hits':hits,'collider_coverage':self.coverage}

    def minimum_distance(self,a,b):
        first=[obj for obj,eid,pid in self.objects if eid==a or pid==a]
        second=[obj for obj,eid,pid in self.objects if eid==b or pid==b]
        if not first or not second:return None
        values=[]
        for left in first:
            for right in second:
                if left is right:raise ValueError('Contact constraint cannot compare an object with itself')
                result=self.fcl.DistanceResult()
                value=self.fcl.distance(left,right,self.fcl.DistanceRequest(),result)
                if not math.isfinite(value):return None
                values.append(max(0.0,float(value)))
        return min(values) if values else None

    def sweep_capsule(self,start,end,radius=.22,height=1.75,max_step=.02):
        if not math.isfinite(max_step) or not 0<max_step<=radius/2:raise ValueError('Sweep step must be positive and at most half the capsule radius')
        start=np.asarray(start,dtype=float);end=np.asarray(end,dtype=float)
        self.capsule(start,radius,height);self.capsule(end,radius,height)
        delta=end-start;length=float(np.linalg.norm(delta));steps=max(1,math.ceil(length/max_step));last=start
        if steps>100000:raise ValueError('Sweep exceeds 100000 bounded samples; split the requested path')
        for i in range(steps+1):
            p=start+delta*i/steps;r=self.overlap_capsule(p,radius,height)
            if r['blocked']:
                return {**r,'position':last.tolist(),'requested_position':end.tolist(),'distance':float(np.linalg.norm(last-start)),'steps':i+1,'max_step_m':max_step,'method':'FCL triangle-mesh capsule discrete sweep'}
            last=p
        return {'revision':self.revision,'blocked':False,'hits':[],'position':end.tolist(),'distance':length,'steps':steps+1,'max_step_m':max_step,'method':'FCL triangle-mesh capsule discrete sweep','collider_coverage':self.coverage}


def evaluate_geometry_requirements(snapshot,project_dir):
    """Measure only declared topology, part, budget, sampling and contact goals.

    Missing methods remain unknown. A structural validation exception is not a
    quality score and must reject compilation before a snapshot is published.
    """
    requirements=snapshot.get('geometry_requirements')
    if not requirements:return {'status':'not_requested','checks':[]}
    if not isinstance(requirements,dict):raise ValueError('geometry_requirements must be an object')
    known={'entities','required_parts','contacts','collision_complete'}
    checks=[{'requirement':key,'status':'unknown','reason':'unsupported_requirement'} for key in sorted(set(requirements)-known)]
    lookup={e['id']:e for e in snapshot['entities']};transforms,visible=scene_transforms(snapshot)
    requested=requirements.get('entities',{})
    if not isinstance(requested,dict):raise ValueError('geometry_requirements.entities must map entity IDs to constraints')
    for eid,criteria in requested.items():
        if not isinstance(criteria,dict):raise ValueError('Entity geometry requirements must be objects')
        if eid not in lookup or not visible[eid]:
            checks.append({'entity_id':eid,'requirement':'entity_present','status':'fail'});continue
        entity=lookup[eid];meshes,unsupported=entity_meshes(entity,project_dir)
        if unsupported:
            checks.append({'entity_id':eid,'requirement':'geometry_measurable','status':'unknown','reason':unsupported});continue
        vertices=[];faces=[];offset=0
        for mesh in meshes:
            vertices.append(mesh['vertices']);faces.append(mesh['faces']+offset);offset+=len(mesh['vertices'])
        v=np.concatenate(vertices);f=np.concatenate(faces);topology=None
        for name,limit in criteria.items():
            entry={'entity_id':eid,'requirement':name,'expected':limit}
            if name in {'closed','max_components'}:
                topology=topology or topology_report(v,f)
                if name=='closed':
                    if type(limit) is not bool:raise ValueError('closed requires a boolean')
                    entry.update(observed=topology['closed'],status='pass' if not limit or topology['closed'] else 'fail',measurement=topology)
                else:
                    if type(limit) is not int or limit<1:raise ValueError('max_components requires a positive integer')
                    entry.update(observed=topology['components'],status='pass' if topology['components']<=limit else 'fail',measurement=topology)
            elif name=='max_triangles':
                if type(limit) is not int or limit<1:raise ValueError('max_triangles requires a positive integer')
                entry.update(observed=len(f),status='pass' if len(f)<=limit else 'fail',solver='not_invoked; output budget measurement only')
            elif name=='sampling_sufficient':
                if type(limit) is not bool:raise ValueError('sampling_sufficient requires a boolean')
                features=entity.get('geometry',{}).get('features',{})
                if 'undersampled_microdetail' in features:
                    enough=not features['undersampled_microdetail']
                    entry.update(observed=enough,status='pass' if not limit or enough else 'fail',sampling_spacing_m=features.get('sampling_spacing_m'))
                else:entry.update(status='unknown',reason='sampling estimator unavailable for this route')
            elif name=='self_intersection':
                if type(limit) is not bool:raise ValueError('self_intersection requires a boolean')
                from .geometry_v050 import surface_intersections
                measured=surface_intersections(v,f)
                present=measured['intersections']>0
                entry.update(observed=present,measurement=measured,status='unknown' if not measured['complete'] and not present else 'pass' if present==limit else 'fail')
            elif name in {'min_volume_m3','max_volume_m3'}:
                if isinstance(limit,bool) or not isinstance(limit,(int,float)) or not math.isfinite(limit) or limit<0:raise ValueError('Volume limit requires a finite nonnegative number')
                topology=topology or topology_report(v,f)
                if not topology['closed']:
                    entry.update(status='unknown',reason='Solid volume requires closed consistently oriented geometry')
                else:
                    world=v.astype(float)@transforms[eid][:3,:3].T+transforms[eid][:3,3]
                    volume=abs(float(np.einsum('ij,ij->i',world[f[:,0]],np.cross(world[f[:,1]],world[f[:,2]])).sum()/6))
                    entry.update(observed=volume,status='pass' if (volume>=limit if name=='min_volume_m3' else volume<=limit) else 'fail',method='signed triangle tetrahedron sum in the world metric frame')
            else:entry.update(status='unknown',reason='no supported measurement for this requirement')
            checks.append(entry)
    required=requirements.get('required_parts',[])
    if not isinstance(required,list) or not all(isinstance(x,str) and x for x in required):raise ValueError('required_parts requires stable entity or active part IDs')
    available={eid for eid in lookup if visible[eid]}
    for entity in lookup.values():
        if visible[entity['id']]:available.update(part['id'] for part in active_geometry_parts(entity) if part.get('id'))
    for part in required:checks.append({'requirement':'required_part','part_id':part,'status':'pass' if part in available else 'fail'})
    contacts=requirements.get('contacts',[])
    if not isinstance(contacts,list):raise ValueError('contacts must be an array')
    world=None
    if contacts or requirements.get('collision_complete'):
        try:world=CollisionWorld(snapshot,project_dir)
        except ImportError:checks.append({'requirement':'collision_provider','status':'unknown','reason':'FCL unavailable'})
    if 'collision_complete' in requirements:
        if type(requirements['collision_complete']) is not bool:raise ValueError('collision_complete requires a boolean')
        if requirements['collision_complete']:
            checks.append({'requirement':'collision_complete','status':'unknown' if world is None else 'pass' if world.coverage['complete'] else 'fail','coverage':None if world is None else world.coverage})
    for item in contacts:
        if not isinstance(item,dict) or not isinstance(item.get('a'),str) or not isinstance(item.get('b'),str):raise ValueError('Contact requires a and b entity/part IDs')
        limit=item.get('max_gap_m')
        if isinstance(limit,bool) or not isinstance(limit,(int,float)) or not math.isfinite(limit) or limit<0:raise ValueError('Contact max_gap_m must be finite and nonnegative')
        distance=world.minimum_distance(item['a'],item['b']) if world else None
        checks.append({'requirement':'contact','id':item.get('id'),'a':item['a'],'b':item['b'],'max_gap_m':limit,'observed_gap_m':distance,
                       'status':'unknown' if distance is None else 'pass' if distance<=limit else 'fail',
                       'method':'FCL minimum triangle-surface distance; overlap treated as zero gap; penetration not measured'})
        for key in set(item)-{'id','a','b','max_gap_m'}:
            checks.append({'requirement':'contact.'+key,'id':item.get('id'),'status':'unknown','reason':'unsupported_contact_measurement'})
    statuses={item['status'] for item in checks}
    status='fail' if 'fail' in statuses else 'unknown' if 'unknown' in statuses else 'pass'
    return {'status':status,'checks':checks,'revision':snapshot['revision']}

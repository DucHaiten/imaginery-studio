"""Conforming surface grafts between measured envelopes and detailed geometry.

The two input surfaces are cut before joining. No backing surface remains under
the detail patch, and every edge of each joining ring has one incident strip
triangle. Shape controls retain their original vertices and positions.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .reconstruction import project_points, rasterize_mesh


def catmull_clark_surface(vertices,polygons,*,levels=1,face_tags=None):
    """Subdivide a current polygon cage while preserving original vertex IDs.

    The authored quad edge flow remains intact.  Boundary vertices use the
    cubic boundary rule; a face tag follows only its actual child faces.  The
    same linear construction can therefore refine a canonical cage and its
    fitted positions without replacing either with an unrelated mesh.
    """
    vertices=np.asarray(vertices,float).copy();polygons=[np.asarray(face,int) for face in polygons]
    if vertices.ndim!=2 or vertices.shape[1]!=3 or not np.isfinite(vertices).all():
        raise ValueError('Surface subdivision needs finite three-dimensional vertices')
    if not 0<=int(levels)<=3:raise ValueError('Surface subdivision supports zero to three bounded refinement levels')
    tags=np.zeros(len(polygons),int) if face_tags is None else np.asarray(face_tags,int).copy()
    if tags.shape!=(len(polygons),):raise ValueError('Subdivision face tags must match polygon count')
    for _ in range(int(levels)):
        count=np.array([len(face) for face in polygons],int)
        if np.any(count<3):raise ValueError('Subdivision polygons need at least three corners')
        face_points=np.array([vertices[face].mean(0) for face in polygons])
        directed=np.concatenate([np.column_stack([face,np.roll(face,-1)]) for face in polygons])
        owners=np.repeat(np.arange(len(polygons)),count)
        edges,inverse,incidence=np.unique(np.sort(directed,axis=1),axis=0,return_inverse=True,return_counts=True)
        if np.any(incidence>2):raise ValueError('Anatomical subdivision requires a manifold polygon cage')
        edge_sum=np.zeros((len(edges),3));np.add.at(edge_sum,inverse,face_points[owners])
        edge_points=(vertices[edges].sum(1)+edge_sum)/(2+incidence[:,None])
        boundary=incidence==1;edge_points[boundary]=vertices[edges[boundary]].mean(1)
        n=len(vertices);face_sum=np.zeros_like(vertices);face_count=np.zeros(n)
        corners=np.concatenate(polygons);np.add.at(face_sum,corners,np.repeat(face_points,count,axis=0));np.add.at(face_count,corners,1)
        midpoint=vertices[edges].mean(1);mid_sum=np.zeros_like(vertices);degree=np.zeros(n)
        np.add.at(mid_sum,edges.ravel(),np.repeat(midpoint,2,axis=0));np.add.at(degree,edges.ravel(),1)
        active=face_count>0;valence=np.maximum(face_count,1)
        revised=vertices.copy()
        revised[active]=(face_sum/valence[:,None]+2*mid_sum/np.maximum(degree[:,None],1)+(valence[:,None]-3)*vertices)[active]/valence[active,None]
        boundary_edges=edges[boundary];boundary_sum=np.zeros_like(vertices);boundary_count=np.zeros(n)
        np.add.at(boundary_sum,boundary_edges.ravel(),vertices[boundary_edges[:,::-1]].reshape(-1,3));np.add.at(boundary_count,boundary_edges.ravel(),1)
        if np.any((boundary_count!=0)&(boundary_count!=2)):
            raise ValueError('Anatomical subdivision has a branched boundary')
        selected=boundary_count>0
        revised[selected]=.75*vertices[selected]+.25*boundary_sum[selected]/boundary_count[selected,None]
        next_faces=[];offset=0
        for i,face in enumerate(polygons):
            around=inverse[offset:offset+len(face)]+n;offset+=len(face);centre=n+len(edges)+i
            next_faces.extend([[int(face[k]),int(around[k]),centre,int(around[k-1])] for k in range(len(face))])
        vertices=np.vstack([revised,edge_points,face_points]);polygons=[np.asarray(face,int) for face in next_faces];tags=np.repeat(tags,count)
    faces=np.asarray([[int(face[0]),int(face[i]),int(face[i+1])] for face in polygons for i in range(1,len(face)-1)],int)
    triangle_tags=np.repeat(tags,[len(face)-2 for face in polygons])
    return vertices,faces,polygons,triangle_tags


def _nonadjacent_intersections_fcl(vertices,faces):
    """Measure nonadjacent triangle collisions with the bundled FCL BVH.

    Shared mesh vertices identify the local triangle fan. Its edge orientation
    is checked separately by the deformation solver. This query never treats a
    truncated contact list as a clean surface.
    """
    import fcl
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,np.int32)
    model=fcl.BVHModel();model.beginModel(len(faces),len(vertices))
    model.addSubModel(np.ascontiguousarray(vertices),np.ascontiguousarray(faces));model.endModel()
    body=fcl.CollisionObject(model);limit=max(1024,len(faces)*32)
    while True:
        result=fcl.CollisionResult()
        fcl.collide(body,body,fcl.CollisionRequest(num_max_contacts=limit,enable_contact=True),result)
        if len(result.contacts)<limit:break
        limit*=2
        if limit>16000000:raise RuntimeError('Surface collision query exceeded its complete-contact budget')
    pairs=np.asarray([(int(c.b1),int(c.b2)) for c in result.contacts if c.b1<c.b2],int).reshape(-1,2)
    if len(pairs):
        shared=(faces[pairs[:,0],:,None]==faces[pairs[:,1],None,:]).any(axis=(1,2))
        pairs=np.unique(pairs[~shared],axis=0)
    return pairs


def surface_cross_intersections(first_vertices,first_faces,second_vertices,second_faces):
    """Complete triangle-pair contacts between two actual independent layers."""
    import fcl
    objects=[]
    for vertices,faces in ((first_vertices,first_faces),(second_vertices,second_faces)):
        vertices=np.asarray(vertices,np.float64);faces=np.asarray(faces,np.int32)
        model=fcl.BVHModel();model.beginModel(len(faces),len(vertices))
        model.addSubModel(np.ascontiguousarray(vertices),np.ascontiguousarray(faces));model.endModel()
        objects.append(fcl.CollisionObject(model))
    limit=4096
    while True:
        result=fcl.CollisionResult();fcl.collide(*objects,fcl.CollisionRequest(num_max_contacts=limit,enable_contact=True),result)
        if len(result.contacts)<limit:break
        limit*=2
        if limit>16000000:raise RuntimeError('Layer collision query exceeded its complete-contact budget')
    return np.unique(np.asarray([(int(c.b1),int(c.b2)) for c in result.contacts],int).reshape(-1,2),axis=0)


def nonadjacent_collision_candidates(vertices,faces,*,end_vertices=None,clearance_m=0.,include_adjacent=False):
    """Complete broad phase, optionally covering independent vertex line steps."""
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    triangles=vertices[faces];lo=triangles.min(1);hi=triangles.max(1)
    extent=float(np.ptp(vertices,axis=0).max())
    if end_vertices is not None:
        end=np.asarray(end_vertices,float)
        if end.shape!=vertices.shape:raise ValueError('Collision sweep endpoints must match the starting mesh')
        other=end[faces];lo=np.minimum(lo,other.min(1));hi=np.maximum(hi,other.max(1))
        extent=float((np.maximum(vertices.max(0),end.max(0))-np.minimum(vertices.min(0),end.min(0))).max())
    order=np.argsort(lo[:,0],kind='stable');left=lo[order,0]
    tolerance=max(extent,1.)*1e-10+float(clearance_m)
    candidates=[]
    for position,a in enumerate(order):
        end=int(np.searchsorted(left,hi[a,0]+tolerance,side='right'))
        others=order[position+1:end]
        if not len(others):continue
        overlap=np.all((hi[others,1:]+tolerance>=lo[a,1:])&(lo[others,1:]<=hi[a,1:]+tolerance),axis=1)
        others=others[overlap]
        if not len(others):continue
        if not include_adjacent:
            shared=(faces[a,:,None]==faces[others,None,:]).any(axis=(1,2));others=others[~shared]
        if len(others):candidates.append(np.column_stack([np.full(len(others),a),others]))
    if not candidates:return np.empty((0,2),int)
    return np.concatenate(candidates)


def nonadjacent_intersections(vertices,faces,*,clearance_m=0.,_candidates=None):
    """Complete AABB sweep and separating-axis test on nonadjacent triangles.

    A supplied broad phase must cover the queried positions. The deformation
    solver reuses swept bounds through local damping and line search, where
    every vertex stays between the same two endpoints. Exact interval and
    triangle tests still run on each candidate surface.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int);triangles=vertices[faces]
    tolerance=max(float(np.ptp(vertices,axis=0).max()),1.)*1e-10+float(clearance_m)
    candidates=nonadjacent_collision_candidates(vertices,faces,clearance_m=clearance_m) if _candidates is None else np.asarray(_candidates,int)
    if not len(candidates):return np.empty((0,2),int)
    lo=triangles.min(1);hi=triangles.max(1);a,b=candidates.T
    candidates=candidates[np.all((hi[a]+tolerance>=lo[b])&(hi[b]+tolerance>=lo[a]),axis=1)]
    if not len(candidates):return np.empty((0,2),int)
    hits=[]
    for offset in range(0,len(candidates),8192):
        pairs=candidates[offset:offset+8192];a=triangles[pairs[:,0]];b=triangles[pairs[:,1]]
        ea=np.roll(a,-1,axis=1)-a;eb=np.roll(b,-1,axis=1)-b
        na=np.cross(ea[:,0],ea[:,1]);nb=np.cross(eb[:,0],eb[:,1])
        axes=[na,nb]
        axes.extend(np.cross(ea[:,i],eb[:,j]) for i in range(3) for j in range(3))
        axes.extend(np.cross(na,ea[:,i]) for i in range(3))
        axes.extend(np.cross(nb,eb[:,i]) for i in range(3))
        overlap=np.ones(len(pairs),bool)
        for axis in axes:
            pa=np.einsum('bi,bji->bj',axis,a);pb=np.einsum('bi,bji->bj',axis,b)
            epsilon=tolerance*np.linalg.norm(axis,axis=1)
            overlap&=(pa.max(1)+epsilon>=pb.min(1))&(pb.max(1)+epsilon>=pa.min(1))
        hits.append(pairs[overlap])
    result=np.concatenate(hits);result.sort(axis=1)
    return np.unique(result,axis=0)


def surface_self_intersections(vertices,faces,*,clearance_m=0.,_candidates=None):
    """Also detect intersections beyond a legitimate shared vertex or edge.

    Merely excluding every adjacent pair hides a folded vertex fan. Subdivision
    can later reveal that same intersection as a nonadjacent pair. For one
    shared vertex the planes intersect along a line through that vertex; a
    nonzero ray contained in both triangle cones is an additional intersection.
    For a shared edge only coplanar overlap beyond that edge is invalid.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    pairs=nonadjacent_collision_candidates(vertices,faces,clearance_m=clearance_m,include_adjacent=True) if _candidates is None else np.asarray(_candidates,int)
    if not len(pairs):return np.empty((0,2),int)
    af,bf=faces[pairs[:,0]],faces[pairs[:,1]];shared=af[:,:,None]==bf[:,None,:]
    count=shared.any(2).sum(1)
    found=[nonadjacent_intersections(vertices,faces,clearance_m=clearance_m,_candidates=pairs[count==0])]
    def in_cone(a,b,direction):
        aa=np.einsum('ij,ij->i',a,a);bb=np.einsum('ij,ij->i',b,b);ab=np.einsum('ij,ij->i',a,b)
        ad=np.einsum('ij,ij->i',a,direction);bd=np.einsum('ij,ij->i',b,direction)
        determinant=np.maximum(aa*bb-ab*ab,1e-60)
        u=(bb*ad-ab*bd)/determinant;v=(aa*bd-ab*ad)/determinant
        tolerance=1e-10/np.maximum(np.sqrt(np.maximum(aa,bb)),1e-20)
        return (u>=-tolerance)&(v>=-tolerance)&(u+v>tolerance)
    rows=np.flatnonzero(count==1)
    if len(rows):
        common=af[rows,np.argmax(shared[rows].any(2),axis=1)]
        ia=np.argsort(af[rows]==common[:,None],axis=1)[:,:2]
        ib=np.argsort(bf[rows]==common[:,None],axis=1)[:,:2]
        a=vertices[np.take_along_axis(af[rows],ia,axis=1)]-vertices[common,None]
        b=vertices[np.take_along_axis(bf[rows],ib,axis=1)]-vertices[common,None]
        na=np.cross(a[:,0],a[:,1]);nb=np.cross(b[:,0],b[:,1]);line=np.cross(na,nb)
        length=np.linalg.norm(line,axis=1);normal_product=np.linalg.norm(na,axis=1)*np.linalg.norm(nb,axis=1)
        parallel=length<=normal_product*1e-10;direction=line/np.maximum(length[:,None],1e-60)
        intersects=(in_cone(a[:,0],a[:,1],direction)&in_cone(b[:,0],b[:,1],direction))|(in_cone(a[:,0],a[:,1],-direction)&in_cone(b[:,0],b[:,1],-direction))
        if parallel.any():
            indices=np.flatnonzero(parallel);same_plane=np.zeros(len(indices),bool)
            for ray in (a[indices,0],a[indices,1],b[indices,0],b[indices,1]):
                ray=ray/np.maximum(np.linalg.norm(ray,axis=1,keepdims=True),1e-60)
                same_plane|=in_cone(a[indices,0],a[indices,1],ray)&in_cone(b[indices,0],b[indices,1],ray)
            intersects[indices]=same_plane
        found.append(pairs[rows[intersects]])
    rows=np.flatnonzero(count==2)
    if len(rows):
        ashared=shared[rows].any(2);bshared=shared[rows].any(1)
        common=np.take_along_axis(af[rows],np.argsort(~ashared,axis=1)[:,:2],axis=1)
        origin=vertices[common[:,0]];edge=vertices[common[:,1]]-origin
        a=vertices[af[rows,np.argmin(ashared,axis=1)]]-origin
        b=vertices[bf[rows,np.argmin(bshared,axis=1)]]-origin
        na=np.cross(edge,a);nb=np.cross(edge,b)
        product=np.linalg.norm(na,axis=1)*np.linalg.norm(nb,axis=1)
        coplanar=np.linalg.norm(np.cross(na,nb),axis=1)<=product*1e-10
        overlaps=coplanar&(np.einsum('ij,ij->i',na,nb)>0)
        found.append(pairs[rows[overlaps]])
    found.append(pairs[count==3]);result=np.concatenate(found);result.sort(axis=1)
    return np.unique(result,axis=0)


def split_surface_edges(vertices,faces,selected_faces):
    """Bisect selected triangle edges in every incident face without T junctions."""
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    edges=np.sort(np.stack([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]],axis=1).reshape(-1,2),axis=1)
    unique,inverse=np.unique(edges,axis=0,return_inverse=True);split=np.zeros(len(unique),bool)
    split[np.unique(inverse.reshape(-1,3)[np.asarray(selected_faces,int)])]=True
    selected=unique[split];midpoints=np.full(len(unique),-1,int);midpoints[split]=np.arange(len(selected))+len(vertices)
    output_v=np.vstack([vertices,vertices[selected].mean(1)]);mids=midpoints[inverse].reshape(-1,3);output_f=[]
    for face,mid in zip(faces,mids):
        count=int(np.count_nonzero(mid>=0));a,b,c=map(int,face);m0,m1,m2=map(int,mid)
        if count==0:output_f.append([a,b,c])
        elif count==3:output_f.extend([[a,m0,m2],[m0,b,m1],[m2,m1,c],[m0,m1,m2]])
        elif count==1:
            k=int(np.flatnonzero(mid>=0)[0]);a,b,c=map(int,np.roll(face,-k));m=int(mid[k]);output_f.extend([[a,m,c],[m,b,c]])
        else:
            k=(int(np.flatnonzero(mid<0)[0])+1)%3;a,b,c=map(int,np.roll(face,-k));m0,m1,_=map(int,np.roll(mid,-k))
            output_f.extend([[b,m1,m0],[a,m0,c],[m0,m1,c]])
    return output_v,np.asarray(output_f,int)


def simplify_boundary_sampling(vertices,faces,minimum_spacing_m):
    """Remove sub-resolution boundary zigzags with manifold, oriented collapses.

    Surviving vertices retain their exact source positions. Every removed
    sample stays within the declared distance of its surviving representative.
    Interior vertices and interior edges are never candidates.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int).copy();spacing=float(minimum_spacing_m)
    if not np.isfinite(spacing) or spacing<=0:raise ValueError('Boundary sampling resolution must be positive')
    membership={i:[i] for i in range(len(vertices))};collapsed=0;maximum=0.;component={};sizes={}
    for index,ring in enumerate(boundary_loops(faces)):
        sizes[index]=len(ring)
        for vertex in ring:component[int(vertex)]=index
    for _ in range(4):
        edges=np.sort(np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]]),axis=1)
        edges,counts=np.unique(edges,axis=0,return_counts=True);edges=edges[counts==1]
        lengths=np.linalg.norm(vertices[edges[:,0]]-vertices[edges[:,1]],axis=1);changed=0
        for edge in edges[np.argsort(lengths)]:
            a,b=map(int,edge)
            if a not in membership or b not in membership or sizes[component[a]]<=12:continue
            if np.linalg.norm(vertices[a]-vertices[b])>=spacing:continue
            ma=np.any(faces==a,axis=1);mb=np.any(faces==b,axis=1);both=ma&mb
            if int(both.sum())!=1:continue
            neighbors_a=set(faces[ma].ravel())-{a,b};neighbors_b=set(faces[mb].ravel())-{a,b}
            if neighbors_a&neighbors_b!=set(faces[both].ravel())-{a,b}:continue
            indices=np.flatnonzero(ma|mb);old=faces[indices];old_cross=np.cross(vertices[old[:,1]]-vertices[old[:,0]],vertices[old[:,2]]-vertices[old[:,0]])
            selected=None
            for keep,remove in ((a,b),(b,a)):
                members=membership[a]+membership[b];error=float(np.linalg.norm(vertices[members]-vertices[keep],axis=1).max())
                if error>spacing:continue
                new=old.copy();new[new==remove]=keep;valid=(new[:,0]!=new[:,1])&(new[:,1]!=new[:,2])&(new[:,2]!=new[:,0])
                if not valid.any():continue
                q=vertices[new[valid]];normal=np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]);out=q.astype(np.float32).astype(float)
                if np.any(np.einsum('ij,ij->i',normal,old_cross[valid])<=0):continue
                if np.any(np.linalg.norm(np.cross(out[:,1]-out[:,0],out[:,2]-out[:,0]),axis=1)==0):continue
                selected=(keep,remove,new,valid,members,error);break
            if selected is None:continue
            keep,remove,new,valid,members,error=selected;faces[indices]=new;retain=np.ones(len(faces),bool);retain[indices[~valid]]=False;faces=faces[retain]
            membership[keep]=members;del membership[remove];sizes[component[keep]]-=1;collapsed+=1;changed+=1;maximum=max(maximum,error)
        if not changed:break
    used=np.unique(faces);remap=np.full(len(vertices),-1,int);remap[used]=np.arange(len(used))
    return vertices[used],remap[faces],used,{'method':'bounded manifold boundary edge sampling',
        'collapsed_boundary_samples':collapsed,'minimum_sampling_distance_m':spacing,
        'removed_sample_max_displacement_m':maximum,'retained_vertex_displacement_m':0.}


def partition_surface_fields(vertices,faces,fields):
    """Partition a surface at continuous, shared linear semantic boundaries.

    Each class owns the region where its barycentrically interpolated field is
    maximal. All classes share the exact edge intersections. Unlike selecting
    whole triangles, this neither leaves gaps nor quantizes a neckline to mesh
    edges. Geometry and field arrays are inputs, never edited in place.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int);fields=np.asarray(fields,float)
    if (fields.ndim!=2 or len(fields)!=len(vertices) or not np.isfinite(fields).all()
            or not np.isfinite(vertices).all()):raise ValueError('Surface fields require finite per-vertex values')
    if np.any(fields<0) or np.any(fields.sum(1)<=0):raise ValueError('Every surface vertex needs nonnegative class evidence')
    cross=np.cross(vertices[faces[:,1]]-vertices[faces[:,0]],vertices[faces[:,2]]-vertices[faces[:,0]])
    normals=np.zeros_like(vertices)
    for corner in range(3):np.add.at(normals,faces[:,corner],cross)
    normals/=np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-30)
    active=np.flatnonzero(np.any(fields>0,axis=0));points=vertices.tolist();point_normals=normals.tolist();cache={}
    coordinate_cache={np.asarray(p,np.float32).tobytes():i for i,p in enumerate(vertices)}
    rows={int(c):[] for c in active};sources={int(c):[] for c in active}
    scale=max(float(np.linalg.norm(np.ptp(vertices,axis=0))),1e-12);epsilon=np.finfo(float).eps*64
    def index(face_index,bary):
        bary=np.maximum(np.asarray(bary,float),0);bary/=bary.sum();corners=faces[face_index]
        if np.max(bary)>1-1e-12:return int(corners[np.argmax(bary)])
        zero=np.flatnonzero(bary<1e-12)
        if len(zero):
            keep=np.flatnonzero(bary>=1e-12);ids=corners[keep];order=np.argsort(ids);ids=ids[order];weights=bary[keep][order]
            key=('edge',int(ids[0]),int(ids[1]),round(float(weights[1]/weights.sum()),12))
        else:key=('face',face_index,*np.round(bary,12))
        if key not in cache:
            position=bary@vertices[corners];coordinate=np.asarray(position,np.float32).tobytes()
            if coordinate in coordinate_cache:cache[key]=coordinate_cache[coordinate]
            else:
                normal=bary@normals[corners];normal/=max(np.linalg.norm(normal),1e-30)
                cache[key]=len(points);coordinate_cache[coordinate]=len(points)
                points.append(position.tolist());point_normals.append(normal.tolist())
        return cache[key]
    for face_index,face in enumerate(faces):
        values=fields[face];winner=np.argmax(values,axis=1)
        if np.all(winner==winner[0]):
            c=int(winner[0]);rows[c].append(face.tolist());sources[c].append(face_index);continue
        for category in active:
            polygon=[np.eye(3)[i] for i in range(3)]
            for other in active:
                if other==category:continue
                difference=values[:,category]-values[:,other]
                if np.max(difference)<-epsilon:polygon=[];break
                # A tie throughout the triangle belongs to the lower class ID.
                if np.max(abs(difference))<=epsilon and other<category:polygon=[];break
                output=[]
                for j,current in enumerate(polygon):
                    previous=polygon[j-1];a=float(previous@difference);b=float(current@difference)
                    ina=a>=-epsilon;inb=b>=-epsilon
                    if ina!=inb:output.append(previous+(current-previous)*(a/(a-b)))
                    if inb:output.append(current)
                polygon=output
                if len(polygon)<3:break
            if len(polygon)<3:continue
            ids=[index(face_index,p) for p in polygon];ids=[p for j,p in enumerate(ids) if j==0 or p!=ids[j-1]]
            if len(ids)>1 and ids[0]==ids[-1]:ids.pop()
            for j in range(1,len(ids)-1):
                tri=[ids[0],ids[j],ids[j+1]];q=np.asarray([points[k] for k in tri])
                if np.linalg.norm(np.cross(q[1]-q[0],q[2]-q[0]))<=scale*scale*1e-16:continue
                output=q.astype(np.float32).astype(float)
                if np.linalg.norm(np.cross(output[1]-output[0],output[2]-output[0]))==0:continue
                rows[int(category)].append(tri);sources[int(category)].append(face_index)
    points=np.asarray(points,float);point_normals=np.asarray(point_normals,float);result={}
    for category,triangles in rows.items():
        if not triangles:continue
        triangles=np.asarray(triangles,int);used=np.unique(triangles);remap=np.full(len(points),-1,int);remap[used]=np.arange(len(used))
        result[category]={'vertices':points[used],'faces':remap[triangles],'original_vertices':used,'normals':point_normals[used],
                          'source_faces':np.asarray(sources[category],int)}
    return result,{'method':'piecewise-linear shared semantic boundaries on the source surface',
                   'source_vertices':len(vertices),'boundary_vertices_added':len(points)-len(vertices),
                   'source_triangles':len(faces),'partition_triangles':sum(len(x['faces']) for x in result.values())}


def boundary_loops(faces):
    """Return simple directed boundary rings; reject a branched/open seam."""
    faces=np.asarray(faces,int)
    edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    _,inverse,counts=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    if np.any(counts>2):raise ValueError('Surface graft requires a manifold input')
    boundary=edges[counts[inverse]==1]
    adjacency={}
    for a,b in boundary:
        adjacency.setdefault(int(a),[]).append(int(b));adjacency.setdefault(int(b),[]).append(int(a))
    if any(len(x)!=2 for x in adjacency.values()):raise ValueError('Surface graft boundary is not a set of simple rings')
    unseen=set(adjacency);loops=[]
    while unseen:
        first=min(unseen);previous=None;current=first;ring=[]
        while current not in ring:
            ring.append(current);unseen.discard(current)
            neighbors=adjacency[current];following=neighbors[0] if neighbors[0]!=previous else neighbors[1]
            previous,current=current,following
        if current!=first:raise ValueError('Surface graft boundary revisits a different ring')
        loops.append(np.asarray(ring,int))
    return loops


def observed_surface_crop_plane(vertices,faces,views,*,up=(0.,0.,1.),allowance_m=0.):
    """Conservative lower trim outside every training image frustum.

    Clip actual surface triangles against each calibrated image rectangle,
    including triangles which cross a frame while all their vertices lie
    outside it.  The lowest resulting surface point determines a plane
    perpendicular to ``up``.  Cropping below it cannot discard a surface point
    observed by any supplied training camera.  A held-out image never changes
    the construction.  Distorted camera borders require curved frusta, so in
    that case the complete bounded prior is retained instead of guessed away.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    up=np.asarray(up,float);up=up/np.linalg.norm(up)
    allowance=float(allowance_m)
    if not np.isfinite(allowance) or allowance<0:raise ValueError('Observed crop allowance must be finite and nonnegative')
    minimum=np.inf;records=[]
    for view in views:
        if view.get('role')=='heldout':continue
        camera=view['camera']
        if np.any(np.asarray(camera.get('distortion_coefficients',()),float)!=0):
            return None,{'method':'retain bounded prior for nonplanar distorted camera frusta',
                         'cropped':False,'training_view':view.get('id'),'observed_surface_removed':False}
        transform=np.asarray(camera['world_to_camera'],float);x,y,z=transform[:3]
        left=(-.5-camera['cx'])/camera['fx'];right=(camera['width']-.5-camera['cx'])/camera['fx']
        top=(-.5-camera['cy'])/camera['fy'];bottom=(camera['height']-.5-camera['cy'])/camera['fy']
        if camera['projection']=='perspective':
            planes=np.array([x-left*z,right*z-x,y-top*z,bottom*z-y,z-np.array([0,0,0,camera['near_m']])])
        else:
            planes=np.array([x-np.array([0,0,0,left]),np.array([0,0,0,right])-x,
                             y-np.array([0,0,0,top]),np.array([0,0,0,bottom])-y,z-np.array([0,0,0,camera['near_m']])])
        distance=vertices@planes[:,:3].T+planes[:,3];triangles=distance[faces]
        outside=np.any(np.all(triangles<0,axis=1),axis=1);inside=np.all(triangles>=0,axis=(1,2))
        low=float(np.min(vertices[np.unique(faces[inside])]@up)) if inside.any() else np.inf
        partial=0
        for face in faces[~outside&~inside]:
            polygon=vertices[face]
            for plane in planes:
                if len(polygon)<3:break
                signs=polygon@plane[:3]+plane[3];result=[]
                for a in range(len(polygon)):
                    b=(a+1)%len(polygon)
                    if signs[a]>=0:result.append(polygon[a])
                    if (signs[a]<0)!=(signs[b]<0):
                        result.append(polygon[a]+signs[a]/(signs[a]-signs[b])*(polygon[b]-polygon[a]))
                polygon=np.asarray(result).reshape(-1,3)
            if len(polygon)>=3:low=min(low,float(np.min(polygon@up)));partial+=1
        if np.isfinite(low):minimum=min(minimum,low)
        records.append({'view_id':view.get('id'),'intersected_triangles':int((~outside).sum()),
                        'partial_polygons':partial,'lowest_observed_surface_m':low if np.isfinite(low) else None})
    if not np.isfinite(minimum):raise ValueError('No training image frustum intersects the supplied surface')
    origin=up*(minimum-allowance)
    return (origin,up),{'method':'lowest exact surface intersection with union of training image frusta',
                       'training_views':records,'allowance_m':allowance,'plane_origin_m':origin.tolist(),
                       'plane_normal':up.tolist(),'observed_surface_removed':False,
                       'heldout_images_used':False,'cropped':True}


def _cap_multiple_rings(vertices,faces,rings,origin,normal):
    """Constrained planar cap, retaining nested voids and disjoint cut regions.

    Delaunay triangles are accepted only after every boundary segment is an
    actual triangulation edge.  A missing segment is bisected in both the
    surface and its ring, avoiding T junctions.  Even-odd containment then
    removes exterior and hole triangles.  The final mesh must still pass the
    ordinary closed, oriented readback in ``clip_closed_surface``.
    """
    from scipy.spatial import Delaunay
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int);rings=[list(map(int,r)) for r in rings]
    first=np.cross(normal,np.eye(3)[np.argmin(abs(normal))]);first/=np.linalg.norm(first)
    second=np.cross(normal,first);splits=0
    for _ in range(32):
        ids=np.concatenate(rings);xy=np.column_stack([(vertices[ids]-origin)@first,(vertices[ids]-origin)@second])
        scale=float(np.max(np.ptp(xy,axis=0)))
        if scale<=0:raise ValueError('Crop rings have no planar area')
        triangulation=Delaunay((xy-xy.mean(0))/scale)
        local=triangulation.simplices
        delta_a=xy[local[:,1]]-xy[local[:,0]];delta_b=xy[local[:,2]]-xy[local[:,0]]
        area=np.abs(delta_a[:,0]*delta_b[:,1]-delta_a[:,1]*delta_b[:,0])
        local=local[area>scale*scale*1e-15]
        edges=np.concatenate([local[:,[0,1]],local[:,[1,2]],local[:,[2,0]]])
        present={tuple(sorted(map(int,edge))) for edge in ids[edges]}
        missing={tuple(sorted((a,b))) for ring in rings for a,b in zip(ring,ring[1:]+ring[:1]) if tuple(sorted((a,b))) not in present}
        if not missing:break
        midpoint={};rows=vertices.tolist()
        for a,b in sorted(missing):
            if np.linalg.norm(vertices[a]-vertices[b])<=scale*1e-12:
                raise ValueError('Crop constraint refinement reached a degenerate boundary edge')
            midpoint[(a,b)]=len(rows);rows.append(((vertices[a]+vertices[b])*.5).tolist())
        # A boundary face can have more than one split edge. Its polygon is
        # triangulated through one original corner, retaining winding.
        refined=[]
        for face in faces:
            polygon=[]
            for a,b in zip(face,np.roll(face,-1)):
                polygon.append(int(a));key=tuple(sorted((int(a),int(b))))
                if key in midpoint:polygon.append(midpoint[key])
            if len(polygon)==3:refined.append(polygon);continue
            # Boundary edges are each incident to one triangle. Split its
            # actual triangle rather than allowing a collinear fan triangle.
            current=[list(map(int,face))]
            for a,b in zip(face,np.roll(face,-1)):
                key=tuple(sorted((int(a),int(b))))
                if key not in midpoint:continue
                output=[]
                for tri in current:
                    if int(a) not in tri or int(b) not in tri:output.append(tri);continue
                    k=next(i for i in range(3) if tri[i]==a and tri[(i+1)%3]==b)
                    c=tri[(k+2)%3];m=midpoint[key];output.extend([[int(a),m,c],[m,int(b),c]])
                current=output
            refined.extend(current)
        updated=[]
        for ring in rings:
            new=[]
            for a,b in zip(ring,ring[1:]+ring[:1]):
                new.append(a);key=tuple(sorted((a,b)))
                if key in midpoint:new.append(midpoint[key])
            updated.append(new)
        vertices=np.asarray(rows,float);faces=np.asarray(refined,int);rings=updated;splits+=len(midpoint)
    else:raise ValueError('Crop cap could not retain every planar boundary constraint')
    centres=xy[local].mean(1);inside=np.zeros(len(local),bool);offset=0
    for ring in rings:
        polygon=xy[offset:offset+len(ring)];offset+=len(ring);contained=np.zeros(len(local),bool)
        for a,b in zip(polygon,np.roll(polygon,-1,axis=0)):
            active=(a[1]>centres[:,1])!=(b[1]>centres[:,1])
            if a[1]!=b[1]:contained^=active&(centres[:,0]<(b[0]-a[0])*(centres[:,1]-a[1])/(b[1]-a[1])+a[0])
        inside^=contained
    cap=ids[local[inside]];cross=np.cross(vertices[cap[:,1]]-vertices[cap[:,0]],vertices[cap[:,2]]-vertices[cap[:,0]])
    if np.any(np.linalg.norm(cross,axis=1)<=scale*scale*1e-15):raise ValueError('Planar crop cap contains a degenerate triangle')
    reverse=cross@normal>0;cap[reverse]=cap[reverse,::-1]
    return vertices,np.vstack([faces,cap]),{'cap_triangles':len(cap),'cut_rings':len(rings),
                                           'cut_vertices':int(sum(map(len,rings))),'boundary_constraint_bisections':splits,
                                           'planar_hole_rule':'even-odd nested boundary containment'}


def close_unobserved_crop_boundaries(vertices,faces,views,*,up=(0.,0.,1.)):
    """Close a layer's own lower crop only beyond all training image frusta.

    Every point of an admitted loop lies beyond the same bottom halfspace in
    every camera. Its triangulated convex combinations therefore stay outside
    all observed images, including edges that cross between vertex samples.
    No point is projected onto the unrelated anatomical bust boundary.
    """
    import trimesh
    vertices=np.asarray(vertices,float).copy();faces=np.asarray(faces,int).copy();up=np.asarray(up,float);up/=np.linalg.norm(up)
    training=[view for view in views if view.get('role')!='heldout'];records=[]
    if not training:return vertices,faces,{'closed_boundaries':0,'closures':records}
    for ring in boundary_loops(faces):
        admissible=True;checks=[]
        for view in training:
            camera=view['camera']
            if np.any(np.asarray(camera.get('distortion_coefficients',()),float)!=0):admissible=False;break
            xy,z=project_points(vertices[ring],camera);margin=xy[:,1]-(camera['height']-.5)
            if not np.all((z>camera['near_m'])&(margin>0)):admissible=False;break
            checks.append({'view':view.get('id'),'bottom_clearance_min_px':float(margin.min()),
                           'all_loop_vertices_in_same_exterior_halfspace':True})
        if not admissible:continue
        before=len(faces);vertices,faces,receipt=_cap_multiple_rings(vertices,faces,[ring],vertices[ring].mean(0),up)
        mesh=trimesh.Trimesh(vertices,faces,process=False)
        if not mesh.is_winding_consistent:raise ValueError('Unobserved layer crop closure reversed its actual boundary winding')
        records.append({'source_boundary_vertices':len(ring),'added_triangles':len(faces)-before,
                        'frustum_checks':checks,'observed_pixels_changed':False,**receipt})
    return vertices,faces,{'method':'own layer boundary closure outside every observed bottom halfspace',
        'closed_boundaries':len(records),'closures':records,'anatomy_projection_used':False}


def clip_closed_surface(vertices,faces,plane_origin,plane_normal):
    """Trim a connected closed solid and triangulate its actual planar cut.

    Original vertex indices are retained for semantic bindings. Shared edge
    intersections are reused exactly; the cap follows the measured cut cycle
    with ear clipping, including concave outlines. No triangle fan may extend
    beyond that outline. Multiple cut rings are triangulated with their actual
    nested-hole topology, never filled as overlapping independent disks.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    origin=np.asarray(plane_origin,float);normal=np.asarray(plane_normal,float)
    normal/=np.linalg.norm(normal);distance=(vertices-origin)@normal
    if np.all(distance[faces]>=0):return vertices.copy(),faces.copy(),{'clipped_triangles':0,'cap_triangles':0}
    rows=vertices.tolist();cache={};kept=[];clipped=0
    def crossing(a,b):
        if distance[a]==0:return int(a)
        if distance[b]==0:return int(b)
        key=tuple(sorted((int(a),int(b))))
        if key not in cache:
            amount=distance[a]/(distance[a]-distance[b]);point=vertices[a]+amount*(vertices[b]-vertices[a])
            point-=normal*np.dot(point-origin,normal)
            cache[key]=len(rows);rows.append(point.tolist())
        return cache[key]
    for face in faces:
        polygon=[]
        for a,b in zip(face,np.roll(face,-1)):
            if distance[a]>=0:polygon.append(int(a))
            if (distance[a]<0)!=(distance[b]<0):polygon.append(crossing(a,b))
        polygon=list(dict.fromkeys(polygon))
        if len(polygon)<3:clipped+=1;continue
        if len(polygon)!=3 or not np.array_equal(polygon,face):clipped+=1
        kept.extend([[polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1)])
    result_vertices=np.asarray(rows,float);result_faces=np.asarray(kept,int)
    rings=boundary_loops(result_faces)
    if not rings:raise ValueError('Observed crop removed the entire closed surface')
    if any(np.max(abs((result_vertices[ring]-origin)@normal))>1e-8 for ring in rings):
        raise ValueError('Surface contains an existing nonplanar aperture at crop time')
    if len(rings)>1:
        result_vertices,result_faces,cap_report=_cap_multiple_rings(result_vertices,result_faces,rings,origin,normal)
        import trimesh
        mesh=trimesh.Trimesh(result_vertices,result_faces,process=False)
        if not mesh.is_watertight or not mesh.is_winding_consistent:
            raise ValueError('Observed crop failed closed oriented readback')
        return result_vertices,result_faces,{'method':'camera crop halfspace and constrained nested boundary cap',
            'plane_origin_m':origin.tolist(),'plane_normal':normal.tolist(),'clipped_triangles':clipped,
            **cap_report,'cap_is_observed_surface':False,'original_vertex_indices_preserved':True}
    ring=rings[0]
    if np.max(abs((result_vertices[ring]-origin)@normal))>1e-8:
        raise ValueError('Surface contains an existing nonplanar aperture at crop time')
    first=np.cross(normal,np.eye(3)[np.argmin(abs(normal))]);first/=np.linalg.norm(first)
    second=np.cross(normal,first);xy=np.column_stack([result_vertices[ring]@first,result_vertices[ring]@second])
    area=np.sum(xy[:,0]*np.roll(xy[:,1],-1)-xy[:,1]*np.roll(xy[:,0],-1))
    if area>0:ring=ring[::-1];xy=xy[::-1]
    remaining=list(range(len(ring)));cap=[]
    extent=float(np.max(np.ptp(xy,axis=0)));epsilon=max(extent*extent*1e-13,1e-20)
    def cross(a,b):return a[...,0]*b[...,1]-a[...,1]*b[...,0]
    while len(remaining)>3:
        found=False
        for j in range(len(remaining)):
            ia,ib,ic=remaining[j-1],remaining[j],remaining[(j+1)%len(remaining)]
            a,b,c=xy[[ia,ib,ic]]
            if cross(b-a,c-b)>=-epsilon:continue
            others=[x for x in remaining if x not in (ia,ib,ic)]
            points=xy[others]
            inside=(cross(b-a,points-a)<=epsilon)&(cross(c-b,points-b)<=epsilon)&(cross(a-c,points-c)<=epsilon)
            if inside.any():continue
            if len(remaining)==4:
                tail=xy[others+[ia,ic]]
                if abs(cross(tail[1]-tail[0],tail[2]-tail[0]))<=epsilon:continue
            cap.append([int(ring[ia]),int(ring[ib]),int(ring[ic])]);remaining.pop(j);found=True;break
        if not found:raise ValueError('Planar crop boundary cannot be triangulated without an outside or degenerate face')
    cap.append([int(ring[x]) for x in remaining])
    result_faces=np.vstack([result_faces,np.asarray(cap,int)])
    import trimesh
    mesh=trimesh.Trimesh(result_vertices,result_faces,process=False)
    if not mesh.is_watertight or not mesh.is_winding_consistent:
        raise ValueError('Observed crop failed closed oriented readback')
    return result_vertices,result_faces,{'method':'camera crop halfspace and exact concave boundary cap',
        'plane_origin_m':origin.tolist(),'plane_normal':normal.tolist(),
        'clipped_triangles':clipped,'cap_triangles':len(cap),'cut_vertices':len(ring),
        'cap_is_observed_surface':False,'original_vertex_indices_preserved':True}


def blend_surface_envelopes(prior_vertices,prior_faces,observed_vertices,observed_faces,
                            observed_extension_weight,*,voxel_size_m):
    """Continue skin anatomy while retaining observed hair or garment extent.

    Silhouettes cannot determine concavities under a chin or between a neck and
    collar. A signed-distance blend uses the anatomical solid in skin regions
    and the observed envelope in extension regions. The closed blended surface
    is a prior; detailed fitted facial geometry is inserted separately.
    """
    import trimesh
    from scipy.spatial import cKDTree
    from skimage.measure import marching_cubes
    pv=np.asarray(prior_vertices,float);pf=np.asarray(prior_faces,int)
    ov=np.asarray(observed_vertices,float);of=np.asarray(observed_faces,int)
    weight=np.asarray(observed_extension_weight,float)
    if weight.shape!=(len(ov),) or not np.isfinite(weight).all() or np.any((weight<0)|(weight>1)):
        raise ValueError('Surface extension weights must lie between zero and one')
    spacing=float(voxel_size_m)
    if not np.isfinite(spacing) or spacing<=0:raise ValueError('Surface field voxel size must be positive')
    low=np.minimum(pv.min(0),ov.min(0));high=np.maximum(pv.max(0),ov.max(0))
    requested=spacing
    shape=np.ceil((high-low)/spacing).astype(int)+9
    if np.prod(shape)>24000000:
        spacing*=float(np.prod(shape)/24000000)**(1/3)
    origin=low-spacing*4;shape=np.ceil((high-origin)/spacing).astype(int)+5
    def solid(vertices,faces):
        edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
        _,inverse,count=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
        boundary=edges[count[inverse]==1];caps=[];vertices=vertices.copy()
        if len(boundary):
            for ring in boundary_loops(faces):
                selected=boundary[np.isin(boundary[:,0],ring)&np.isin(boundary[:,1],ring)]
                centre=len(vertices);vertices=np.vstack([vertices,vertices[ring].mean(0)])
                caps.extend([[int(b),int(a),centre] for a,b in selected])
        faces=np.vstack([faces,np.asarray(caps,int).reshape(-1,3)])
        voxel=trimesh.Trimesh(vertices,faces,process=False).voxelized(spacing).fill()
        indices=np.rint((voxel.points-origin)/spacing).astype(int)
        valid=np.all((indices>=0)&(indices<shape),axis=1);result=np.zeros(shape,bool)
        result[tuple(indices[valid].T)]=True
        return ndimage.binary_fill_holes(ndimage.binary_closing(result))
    anatomical=solid(pv,pf);observed=solid(ov,of)
    pa=ndimage.distance_transform_edt(anatomical)-ndimage.distance_transform_edt(~anatomical)
    po=ndimage.distance_transform_edt(observed)-ndimage.distance_transform_edt(~observed)
    xy=np.indices(shape[:2]).reshape(2,-1).T;field_weight=np.zeros(shape);tree=cKDTree(ov)
    for iz in range(shape[2]):
        points=np.column_stack([xy,np.full(len(xy),iz)])*spacing+origin
        nearest=tree.query(points)[1];field_weight[:,:,iz]=weight[nearest].reshape(shape[:2])
    field_weight=ndimage.gaussian_filter(field_weight,2.)
    field=ndimage.gaussian_filter((1-field_weight)*pa+field_weight*po,.8)
    vertices,faces,_,_=marching_cubes(field.astype(np.float32),level=0,
        spacing=(spacing,)*3,allow_degenerate=False)
    vertices+=origin;mesh=trimesh.Trimesh(vertices,faces,process=False);mesh.fix_normals()
    if not mesh.is_watertight:raise ValueError('Anatomical envelope field produced an open surface')
    return np.asarray(mesh.vertices),np.asarray(mesh.faces),{
        'method':'signed-distance anatomical skin and observed extension blend',
        'voxel_size_m':spacing,'requested_voxel_size_m':requested,'grid_shape':shape.tolist(),
        'semantic_transition_sigma_m':spacing*2,'surface_filter_sigma_m':spacing*.8,
        'surface_sampling_step':1,'closed':True,'vertices':len(mesh.vertices),'triangles':len(mesh.faces),
        'hidden_skin_surface':'anatomical prior, not measured image depth',
        'temporary_anatomical_caps_delivered':False}


def _area(points):
    return float(np.sum(points[:,0]*np.roll(points[:,1],-1)-points[:,1]*np.roll(points[:,0],-1))*.5)


def _polygon_mask(points,shape,padding):
    import cv2
    result=np.zeros(shape,np.uint8)
    cv2.fillPoly(result,[np.rint(points).astype(np.int32)],1)
    if padding:result=cv2.dilate(result,np.ones((padding*2+1,padding*2+1),np.uint8))
    return result.astype(bool)


def _projected_ring_depth(points,ring,depth,*,perspective=False):
    """Depth at the closest point on a projected closed boundary polyline."""
    points=np.asarray(points,float);ring=np.asarray(ring,float);depth=np.asarray(depth,float)
    edge=np.roll(ring,-1,axis=0)-ring;length2=np.maximum(np.sum(edge*edge,axis=1),1e-20)
    values=1/depth if perspective else depth
    result=np.empty(len(points),float)
    for begin in range(0,len(points),4096):
        query=points[begin:begin+4096,None,:]-ring[None,:,:]
        parameter=np.clip(np.einsum('bri,ri->br',query,edge)/length2,0,1)
        residual=query-parameter[:,:,None]*edge
        nearest=np.argmin(np.sum(residual*residual,axis=2),axis=1)
        t=parameter[np.arange(len(query)),nearest]
        sampled=(1-t)*values[nearest]+t*np.roll(values,-1)[nearest]
        result[begin:begin+len(query)]=1/sampled if perspective else sampled
    return result


def _visible_patch(vertices,faces,camera,region,depth_margin):
    """Select a front surface patch, retaining recessed detail behind its rim."""
    rendered=rasterize_mesh(vertices,faces,camera)
    centres=vertices[faces].mean(1);xy,z=project_points(centres,camera)
    x,y=np.rint(xy).astype(int).T
    valid=(x>=0)&(x<camera['width'])&(y>=0)&(y<camera['height'])
    x=np.clip(x,0,camera['width']-1);y=np.clip(y,0,camera['height']-1)
    nearest=ndimage.distance_transform_edt(~rendered['mask'],return_distances=False,return_indices=True)
    depth=rendered['depth'][nearest[0,y,x],nearest[1,y,x]]
    return valid&region[y,x]&(z<=depth+depth_margin)


def _largest_component(vertices,faces,selected,required=()):
    import trimesh
    chosen=np.flatnonzero(selected)
    if not len(chosen):raise ValueError('Surface graft has no selected patch')
    mesh=trimesh.Trimesh(vertices,faces[chosen],process=False)
    components=trimesh.graph.connected_components(mesh.face_adjacency,nodes=np.arange(len(chosen)),min_len=1)
    areas=np.asarray(mesh.area_faces)
    component=max(components,key=lambda c:areas[c].sum())
    keep=np.zeros(len(faces),bool);keep[chosen[component]]=True
    if len(required) and not set(np.asarray(required,int)).issubset(set(faces[keep].ravel())):
        raise ValueError('Required detail controls lie outside the connected surface patch')
    return keep


def _ring_progress(ring,projected,centre):
    points=projected[ring]
    if _area(points)<0:ring=ring[::-1];points=points[::-1]
    # Common angular origin aligns differently sampled loops. Progress follows
    # the existing edges, never a re-sort that could cross a concave boundary.
    angles=np.arctan2(points[:,1]-centre[1],points[:,0]-centre[0])
    start=int(np.argmin(np.abs(np.angle(np.exp(1j*(angles+np.pi*.5))))))
    ring=np.roll(ring,-start);points=projected[ring]
    angles=np.unwrap(np.arctan2(points[:,1]-centre[1],points[:,0]-centre[0]))
    if np.min(np.diff(angles))<-.2:raise ValueError('Surface graft rim is not a single radial chart')
    progress=np.maximum.accumulate(angles-angles[0])
    return ring,np.r_[progress/(2*np.pi),1.]


def _geodesic_patch(vertices,faces,controls,boundary_controls,projected):
    """Cut a true mesh cycle through semantic rim controls, not projected layers."""
    import trimesh
    from scipy import sparse
    from scipy.sparse.csgraph import dijkstra
    boundary_controls=np.unique(np.asarray(boundary_controls,int))
    centre=projected[boundary_controls].mean(0)
    angle=np.arctan2(projected[boundary_controls,1]-centre[1],projected[boundary_controls,0]-centre[0])
    ordered=boundary_controls[np.argsort(angle)]
    mesh=trimesh.Trimesh(vertices,faces,process=False);edges=np.asarray(mesh.edges_unique)
    lengths=np.linalg.norm(vertices[edges[:,0]]-vertices[edges[:,1]],axis=1)
    graph=sparse.coo_matrix((np.r_[lengths,lengths],(np.r_[edges[:,0],edges[:,1]],np.r_[edges[:,1],edges[:,0]])),shape=(len(vertices),len(vertices))).tocsr()
    ring=[]
    for a,b in zip(ordered,np.roll(ordered,-1)):
        _,predecessor=dijkstra(graph,directed=False,indices=int(a),return_predecessors=True)
        path=[int(b)]
        while path[-1]!=a:
            previous=int(predecessor[path[-1]])
            if previous<0:raise ValueError('Semantic rim controls are disconnected')
            path.append(previous)
        ring.extend(path[::-1][:-1])
    if len(set(ring))!=len(ring):raise ValueError('Semantic rim paths do not form a simple cycle')
    ring=np.asarray(ring,int);cut={tuple(sorted((int(a),int(b)))) for a,b in zip(ring,np.roll(ring,-1))}
    adjacency=np.asarray(mesh.face_adjacency)
    keep=np.asarray([tuple(sorted(map(int,e))) not in cut for e in mesh.face_adjacency_edges])
    components=trimesh.graph.connected_components(adjacency[keep],nodes=np.arange(len(faces)),min_len=1)
    component=max(components,key=lambda c:len(np.intersect1d(faces[c],controls)))
    selected=np.zeros(len(faces),bool);selected[component]=True
    if not set(controls).issubset(set(faces[selected].ravel())):raise ValueError('Anatomical rim does not enclose every detail control')
    if len(boundary_loops(faces[selected]))!=1:raise ValueError('Anatomical rim must bound one disk without a second cut')
    return selected,ring


def _minimal_strip(vertices,inner,outer,pi,po,forbidden=()):
    """Choose a non-skipping ring triangulation from its physical edge costs."""
    n,m=len(inner),len(outer);cost=np.full((n+1,m+1),np.inf);previous=np.zeros((n+1,m+1),np.uint8);cost[0,0]=0
    ai=np.r_[inner,inner[0]];bi=np.r_[outer,outer[0]]
    def triangle_cost(a,b,c):
        if tuple(sorted((int(a),int(b),int(c)))) in forbidden:return np.inf
        ab=vertices[b]-vertices[a];ac=vertices[c]-vertices[a];bc=vertices[c]-vertices[b]
        edges=np.dot(ab,ab)+np.dot(ac,ac)+np.dot(bc,bc)
        area=np.linalg.norm(np.cross(ab,ac))
        return edges*edges/max(area,1e-14)
    for i in range(n+1):
        for j in range(m+1):
            if not np.isfinite(cost[i,j]):continue
            if i<n and abs(pi[i+1]-po[j])<.2:
                candidate=cost[i,j]+triangle_cost(ai[i],bi[j],ai[i+1])
                if candidate<cost[i+1,j]:cost[i+1,j]=candidate;previous[i+1,j]=1
            if j<m and abs(pi[i]-po[j+1])<.2:
                candidate=cost[i,j]+triangle_cost(ai[i],bi[j],bi[j+1])
                if candidate<cost[i,j+1]:cost[i,j+1]=candidate;previous[i,j+1]=2
    if not np.isfinite(cost[n,m]):raise ValueError('Surface rings have incompatible chart correspondence')
    strip=[];i,j=n,m
    while i or j:
        if previous[i,j]==1:strip.append([int(ai[i-1]),int(bi[j]),int(ai[i])]);i-=1
        else:strip.append([int(ai[i]),int(bi[j-1]),int(bi[j])]);j-=1
    return np.asarray(strip[::-1],int)


def graft_projected_surface(envelope_vertices,envelope_faces,detail_vertices,detail_faces,
                            controls,camera,*,detail_scale_m,margin_fraction=.025,detail_boundary_controls=None):
    """Insert a connected detailed patch into one closed observed outer surface.

    A calibrated view defines the common chart, while all delivered geometry
    remains in 3D. The operation does not read a reference image or an evaluation
    view. Only the supplied detail controls determine the insertion region.
    """
    import cv2,trimesh
    dv=np.asarray(detail_vertices,float);df=np.asarray(detail_faces,int)
    ev=np.asarray(envelope_vertices,float);ef=np.asarray(envelope_faces,int)
    controls=np.unique(np.asarray(controls,int));controls=controls[controls>=0]
    projected,_=project_points(dv,camera)
    polygon=cv2.convexHull(projected[controls].astype(np.float32)).reshape(-1,2)
    pixel_scale=float(max(camera['fx'],camera['fy']))
    if camera['projection']=='perspective':
        _,depth=project_points(dv[controls],camera);pixel_scale/=float(np.median(depth))
    padding=max(1,int(np.ceil(detail_scale_m*pixel_scale*margin_fraction)))
    if detail_boundary_controls is None:
        region=_polygon_mask(polygon,(camera['height'],camera['width']),padding)
        selected=_visible_patch(dv,df,camera,region,detail_scale_m*.35)
        selected|=np.isin(df,controls).any(1)
        selected=_largest_component(dv,df,selected,controls)
        # Recessed oral/orbital surfaces connect to the face through their rims.
        # Keep enclosed components; only the exterior remainder is replaced.
        selected=~_largest_component(dv,df,~selected)
    else:
        selected,_=_geodesic_patch(dv,df,controls,detail_boundary_controls,projected)
    detail_patch=df[selected]
    detail_rings=boundary_loops(detail_patch)
    if not detail_rings:raise ValueError('Detailed surface patch is closed and cannot be grafted')
    inner=max(detail_rings,key=lambda ring:abs(_area(projected[ring])))
    ec,ez=project_points(ev,camera)
    ex,ey=np.rint(ec).astype(int).T
    inside=(ex>=0)&(ex<camera['width'])&(ey>=0)&(ey<camera['height'])
    ex=np.clip(ex,0,camera['width']-1);ey=np.clip(ey,0,camera['height']-1)
    _,rim_depth=project_points(dv[inner],camera)
    local_rim_depth=_projected_ring_depth(ec,projected[inner],rim_depth,
        perspective=camera['projection']=='perspective')
    vertices=np.vstack([dv,ev]);uv,_=project_points(vertices,camera)
    centre=projected[controls].mean(0)
    inner,pi=_ring_progress(inner,uv,centre)
    expected=len(detail_rings)-1
    attempts=[]
    for expansion in range(8):
        margin=padding*2+expansion*max(1,padding//2)
        region=_polygon_mask(projected[inner],(camera['height'],camera['width']),margin)
        # A nonplanar facial rim is shallower at the chin than at the temples.
        # Its globally deepest vertex must not remove unrelated neck support
        # behind a shallow rim segment. Use that segment's interpolated depth.
        cut_vertices=inside&region[ey,ex]&(ez<=local_rim_depth+detail_scale_m*.05)
        # A centre-only cut leaves triangles intruding back across the cut curve.
        # Remove every incident triangle; the connector owns this complete band.
        removed=cut_vertices[ef].any(1)
        removed=_largest_component(ev,ef,removed)
        removed=~_largest_component(ev,ef,~removed)
        retained=ef[~removed]
        envelope_rings=boundary_loops(retained)
        if len(envelope_rings)!=1:raise ValueError('Observed envelope cut must create exactly one boundary ring')
        outer=envelope_rings[0]+len(dv)
        outer,po=_ring_progress(outer,uv,centre)
        forbidden=set();solved=False
        for retriangulation in range(16):
            try:strip=_minimal_strip(vertices,inner,outer,pi,po,forbidden)
            except ValueError:break
            normals=np.cross(vertices[strip[:,1]]-vertices[strip[:,0]],vertices[strip[:,2]]-vertices[strip[:,0]])
            facing=-np.asarray(camera['world_to_camera'])[2,:3]
            if np.sum(normals@facing)<0:strip=strip[:,::-1]
            faces=np.vstack([detail_patch,retained+len(dv),strip])
            mesh=trimesh.Trimesh(vertices,faces,process=False)
            if not mesh.is_winding_consistent:raise ValueError('Surface graft produced inconsistent seam orientation')
            if len(boundary_loops(faces))!=expected:raise ValueError('Surface graft introduced an open seam')
            intersections=surface_self_intersections(vertices.astype(np.float32),faces)
            added=intersections[np.any(intersections>=len(detail_patch),axis=1)]
            attempts.append({'margin_px':margin,'retriangulation':retriangulation,'added_intersections':len(added)})
            if not len(added):solved=True;break
            # Reject actual crossing connector triangles and solve the ring
            # triangulation again. An edge-cost minimum alone can fold a fan at
            # a concave rim even though both rings remain simple and closed.
            offending=np.unique(added[added>=len(detail_patch)+len(retained)])
            if not len(offending):break
            before=len(forbidden)
            forbidden.update(tuple(sorted(map(int,face))) for face in faces[offending])
            if len(forbidden)==before:break
        if solved:break
    else:raise ValueError('A nonintersecting surface graft could not be constructed: '+str(attempts))
    return vertices,faces,{'method':'conforming boundary-ring graft of detailed anatomy into observed outer envelope',
        'retained_detail_triangles':len(detail_patch),'removed_envelope_triangles':int(removed.sum()),
        'join_triangles':len(strip),'detail_boundary_vertices':len(inner),'envelope_boundary_vertices':len(outer),
        'remaining_anatomical_apertures':expected,'added_open_boundaries':0,'overlapping_face_backing':False,
        'detail_control_positions_preserved':True,'margin_px':margin,'geometric_attempts':attempts,
        'cut_depth_limit':'local closest projected boundary segment plus detail-scale clearance',
        'added_nonadjacent_intersections':0,'added_adjacent_overlaps':0,'evaluation_images_used':False}


def catmull_clark_operator(polygons,vertex_count,*,levels=1):
    """Return ``(S, polygons)`` with refined positions equal to ``S @ cage``.

    The CSR matrix follows the same vertex, sorted-edge and face ordering as
    :func:`catmull_clark_surface`, including its cubic boundary rule and mixed
    polygon faces.  Its columns always address the original control cage;
    original semantic vertex IDs remain the first output rows at every level.
    The position-independent stencils can therefore constrain an actual
    subdivided landmark during a control-cage fit without moving its observed
    image coordinate.  Isolated control vertices retain identity rows.
    """
    from scipy import sparse
    if isinstance(vertex_count,(bool,np.bool_)) or int(vertex_count)!=vertex_count or vertex_count<0:
        raise ValueError('Subdivision operator vertex count must be a nonnegative integer')
    vertex_count=int(vertex_count)
    if isinstance(levels,(bool,np.bool_)) or int(levels)!=levels or not 0<=int(levels)<=3:
        raise ValueError('Subdivision operator supports zero to three integer levels')
    polygons=[np.asarray(face,int).copy() for face in polygons]
    for face in polygons:
        if face.ndim!=1 or len(face)<3 or len(np.unique(face))!=len(face):
            raise ValueError('Subdivision operator polygons require at least three distinct corners')
        if face.min()<0 or face.max()>=vertex_count:
            raise ValueError('Subdivision operator polygon index is outside the control cage')
    if int(levels) and not polygons:
        raise ValueError('Subdivision operator needs a polygon surface to refine')
    operator=sparse.eye(vertex_count,format='csr',dtype=np.float64)
    for _ in range(int(levels)):
        n=operator.shape[0];count=np.asarray([len(face) for face in polygons],int)
        corners=np.concatenate(polygons);owners=np.repeat(np.arange(len(polygons)),count)
        directed=np.concatenate([np.column_stack([face,np.roll(face,-1)]) for face in polygons])
        edges,inverse,incidence=np.unique(np.sort(directed,axis=1),axis=0,return_inverse=True,return_counts=True)
        if np.any(incidence>2):
            raise ValueError('Anatomical subdivision requires a manifold polygon cage')
        nf=len(polygons);ne=len(edges)
        face_mean=sparse.coo_matrix((np.repeat(1./count,count),(owners,corners)),shape=(nf,n)).tocsr()
        midpoint=sparse.coo_matrix((np.full(ne*2,.5),(np.repeat(np.arange(ne),2),edges.ravel())),shape=(ne,n)).tocsr()
        edge_faces=sparse.coo_matrix((np.ones(len(inverse)),(inverse,owners)),shape=(ne,nf)).tocsr()
        boundary=incidence==1
        edge_operator=(sparse.diags(np.where(boundary,0.,1./(2+incidence)))@(2*midpoint+edge_faces@face_mean)
                       +sparse.diags(boundary.astype(float))@midpoint)

        vertex_faces=sparse.coo_matrix((np.ones(len(corners)),(corners,owners)),shape=(n,nf)).tocsr()
        vertex_edges=sparse.coo_matrix((np.ones(ne*2),(edges.ravel(),np.repeat(np.arange(ne),2))),shape=(n,ne)).tocsr()
        face_count=np.asarray(vertex_faces.sum(axis=1)).ravel()
        degree=np.asarray(vertex_edges.sum(axis=1)).ravel()
        valence=np.maximum(face_count,1.)
        vertex_operator=(sparse.diags(1./(valence*valence))@vertex_faces@face_mean
                         +sparse.diags(2./(valence*np.maximum(degree,1.)))@vertex_edges@midpoint
                         +sparse.diags(np.where(face_count>0,(valence-3.)/valence,1.)))
        boundary_edges=edges[boundary]
        boundary_neighbors=sparse.coo_matrix((np.ones(len(boundary_edges)*2),
            (boundary_edges.ravel(),boundary_edges[:,::-1].ravel())),shape=(n,n)).tocsr()
        boundary_count=np.asarray(boundary_neighbors.sum(axis=1)).ravel()
        if np.any((boundary_count!=0)&(boundary_count!=2)):
            raise ValueError('Anatomical subdivision has a branched boundary')
        selected=boundary_count>0
        boundary_operator=sparse.eye(n,format='csr')*.75+sparse.diags(.25/np.maximum(boundary_count,1.))@boundary_neighbors
        vertex_operator=sparse.diags((~selected).astype(float))@vertex_operator+sparse.diags(selected.astype(float))@boundary_operator
        stencil=sparse.vstack([vertex_operator,edge_operator,face_mean],format='csr')
        operator=(stencil@operator).tocsr()
        operator.sum_duplicates();operator.eliminate_zeros();operator.sort_indices()
        if not np.isfinite(operator.data).all() or np.any(operator.data<0):
            raise ValueError('Subdivision operator must have finite nonnegative weights')
        if not np.allclose(np.asarray(operator.sum(axis=1)).ravel(),1.,rtol=0,atol=1e-12):
            raise ValueError('Subdivision operator rows must preserve affine positions')

        next_faces=[];offset=0
        for index,face in enumerate(polygons):
            around=inverse[offset:offset+len(face)]+n;offset+=len(face);centre=n+ne+index
            next_faces.extend(np.asarray([face[k],around[k],centre,around[k-1]],int) for k in range(len(face)))
        polygons=next_faces
    return operator,polygons

"""Conforming surface grafts between measured envelopes and detailed geometry.

The two input surfaces are cut before joining. No backing surface remains under
the detail patch, and every edge of each joining ring has one incident strip
triangle. Shape controls retain their original vertices and positions.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .reconstruction import project_points, rasterize_mesh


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


def nonadjacent_intersections(vertices,faces,*,clearance_m=0.):
    """Complete AABB sweep and separating-axis test on nonadjacent triangles.

    Vectorized interval tests avoid enumerating the dense adjacent contact fan
    in a self-query of a native BVH. Additional in-plane axes handle coplanar
    triangles. The independent FCL query remains available for qualification.
    """
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    triangles=vertices[faces];lo=triangles.min(1);hi=triangles.max(1)
    order=np.argsort(lo[:,0],kind='stable');left=lo[order,0]
    tolerance=max(float(np.ptp(vertices,axis=0).max()),1.)*1e-10+float(clearance_m)
    candidates=[]
    for position,a in enumerate(order):
        end=int(np.searchsorted(left,hi[a,0]+tolerance,side='right'))
        others=order[position+1:end]
        if not len(others):continue
        overlap=np.all((hi[others,1:]+tolerance>=lo[a,1:])&(lo[others,1:]<=hi[a,1:]+tolerance),axis=1)
        others=others[overlap]
        if not len(others):continue
        shared=(faces[a,:,None]==faces[others,None,:]).any(axis=(1,2));others=others[~shared]
        if len(others):candidates.append(np.column_stack([np.full(len(others),a),others]))
    if not candidates:return np.empty((0,2),int)
    candidates=np.concatenate(candidates);hits=[]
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


def _area(points):
    return float(np.sum(points[:,0]*np.roll(points[:,1],-1)-points[:,1]*np.roll(points[:,0],-1))*.5)


def _polygon_mask(points,shape,padding):
    import cv2
    result=np.zeros(shape,np.uint8)
    cv2.fillPoly(result,[np.rint(points).astype(np.int32)],1)
    if padding:result=cv2.dilate(result,np.ones((padding*2+1,padding*2+1),np.uint8))
    return result.astype(bool)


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


def _minimal_strip(vertices,inner,outer,pi,po):
    """Choose a non-skipping ring triangulation from its physical edge costs."""
    n,m=len(inner),len(outer);cost=np.full((n+1,m+1),np.inf);previous=np.zeros((n+1,m+1),np.uint8);cost[0,0]=0
    ai=np.r_[inner,inner[0]];bi=np.r_[outer,outer[0]]
    def triangle_cost(a,b,c):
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
    vertices=np.vstack([dv,ev]);uv,_=project_points(vertices,camera)
    centre=projected[controls].mean(0)
    inner,pi=_ring_progress(inner,uv,centre)
    expected=len(detail_rings)-1
    attempts=[]
    for expansion in range(8):
        margin=padding*2+expansion*max(1,padding//2)
        region=_polygon_mask(projected[inner],(camera['height'],camera['width']),margin)
        cut_vertices=inside&region[ey,ex]&(ez<=rim_depth.max()+detail_scale_m*.05)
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
        strip=_minimal_strip(vertices,inner,outer,pi,po)
        normals=np.cross(vertices[strip[:,1]]-vertices[strip[:,0]],vertices[strip[:,2]]-vertices[strip[:,0]])
        facing=-np.asarray(camera['world_to_camera'])[2,:3]
        if np.sum(normals@facing)<0:strip=strip[:,::-1]
        faces=np.vstack([detail_patch,retained+len(dv),strip])
        mesh=trimesh.Trimesh(vertices,faces,process=False)
        if not mesh.is_winding_consistent:raise ValueError('Surface graft produced inconsistent seam orientation')
        if len(boundary_loops(faces))!=expected:raise ValueError('Surface graft introduced an open seam')
        intersections=nonadjacent_intersections(vertices.astype(np.float32),faces)
        added=intersections[np.any(intersections>=len(detail_patch),axis=1)]
        attempts.append({'margin_px':margin,'added_intersections':len(added)})
        if not len(added):break
    else:raise ValueError('A nonintersecting surface graft could not be constructed: '+str(attempts))
    return vertices,faces,{'method':'conforming boundary-ring graft of detailed anatomy into observed outer envelope',
        'retained_detail_triangles':len(detail_patch),'removed_envelope_triangles':int(removed.sum()),
        'join_triangles':len(strip),'detail_boundary_vertices':len(inner),'envelope_boundary_vertices':len(outer),
        'remaining_anatomical_apertures':expected,'added_open_boundaries':0,'overlapping_face_backing':False,
        'detail_control_positions_preserved':True,'margin_px':margin,'geometric_attempts':attempts,
        'added_nonadjacent_intersections':0,'evaluation_images_used':False}

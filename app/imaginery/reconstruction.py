"""Metric reconstruction primitives shared by reference fitting and depth import.

Camera coordinates are X right, Y down, Z forward; authored world coordinates
remain metres, Z up.  No pixel colour is interpreted as metric depth.  Camera
and scale assumptions are carried with every reconstruction.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from pathlib import Path

import numpy as np
from scipy import ndimage, sparse
from scipy.optimize import least_squares
from scipy.sparse.linalg import lsqr
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation


SCHEMA = 'imaginery.reference.v1'


def finite_array(value, shape=None, name='array'):
    result = np.asarray(value, dtype=np.float64)
    if shape is not None and (result.ndim != len(shape) or
                             any(n is not None and n != a for n, a in zip(shape, result.shape))):
        raise ValueError(f'{name} has invalid shape: {result.shape}')
    if not np.isfinite(result).all():
        raise ValueError(f'{name} must be finite')
    return result


def camera_model(spec, width=None, height=None):
    """Normalize calibrated or explicitly assumed camera data without guessing units."""
    camera = copy.deepcopy(spec)
    width = int(camera.get('width', width or 0)); height = int(camera.get('height', height or 0))
    if width < 2 or height < 2 or width * height > 160000000:
        raise ValueError('Camera requires valid image width and height')
    projection = camera.get('projection', camera.get('type', 'perspective'))
    if projection not in {'perspective', 'orthographic'}:
        raise ValueError('Reference projection must be perspective or orthographic')
    if 'world_to_camera' in camera:
        transform = finite_array(camera['world_to_camera'], (4, 4), 'world_to_camera')
    else:
        position = finite_array(camera.get('position', [0, -3, 0]), (3,), 'camera position')
        target = finite_array(camera.get('target', [0, 0, 0]), (3,), 'camera target')
        up = finite_array(camera.get('up', [0, 0, 1]), (3,), 'camera up')
        forward = target-position
        if np.linalg.norm(forward) < 1e-12:
            raise ValueError('Camera position and target must differ')
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, up)
        if np.linalg.norm(right) < 1e-10:
            raise ValueError('Camera up must not be parallel to its forward axis')
        right /= np.linalg.norm(right); down = np.cross(forward, right)
        transform = np.eye(4); transform[:3, :3] = np.stack([right, down, forward])
        transform[:3, 3] = -transform[:3, :3] @ position
    if not np.allclose(transform[3], [0, 0, 0, 1], atol=1e-8):
        raise ValueError('Camera transform must be affine')
    if not np.allclose(transform[:3, :3] @ transform[:3, :3].T, np.eye(3), atol=1e-6) or np.linalg.det(transform[:3, :3]) < 0:
        raise ValueError('Camera rotation must be right-handed and orthonormal')
    if projection == 'perspective':
        fov = float(camera.get('fov_y', camera.get('fov', 45)))
        if not 0 < fov < 179:
            raise ValueError('Camera FOV must lie between 0 and 179 degrees')
        focal = height/(2*math.tan(math.radians(fov/2)))
        fx = float(camera.get('fx', focal)); fy = float(camera.get('fy', fx))
    else:
        world_height = float(camera.get('world_height_m', camera.get('height_m', 2)))
        if world_height <= 0:
            raise ValueError('Orthographic world height must be positive')
        fx = float(camera.get('fx', height/world_height)); fy = float(camera.get('fy', fx))
    if not np.isfinite([fx, fy]).all() or min(fx, fy) <= 0:
        raise ValueError('Camera focal lengths must be positive')
    cx = float(camera.get('cx', (width-1)/2)); cy = float(camera.get('cy', (height-1)/2))
    near = float(camera.get('near_m', .000001))
    if not np.isfinite([cx, cy, near]).all() or near <= 0:
        raise ValueError('Camera principal point must be finite and near plane positive and finite')
    distortion = finite_array(camera.get('distortion_coefficients', [0, 0, 0, 0, 0]), (5,), 'lens distortion')
    if projection == 'orthographic' and np.any(distortion):
        raise ValueError('Lens distortion is only defined for perspective cameras')
    return {'projection': projection, 'width': width, 'height': height,
            'fx': fx, 'fy': fy, 'cx': cx, 'cy': cy,
            'world_to_camera': transform.tolist(), 'distortion_coefficients': distortion.tolist(),
            'near_m': near,
            'calibration': camera.get('calibration', 'assumed'),
            'scale_status': camera.get('scale_status', 'assumed'),
            'units': 'm', 'world_up': 'Z', 'camera_axes': 'right_down_forward'}


def project_points(vertices, camera):
    points = np.asarray(vertices, dtype=np.float64)
    transform = np.asarray(camera['world_to_camera']); xyz = points @ transform[:3, :3].T + transform[:3, 3]
    z = xyz[:, 2]
    if camera['projection'] == 'perspective':
        x = xyz[:, 0]/np.maximum(z, camera.get('near_m', .000001))
        y = xyz[:, 1]/np.maximum(z, camera.get('near_m', .000001))
        k1, k2, p1, p2, k3 = camera.get('distortion_coefficients', [0]*5)
        r2 = x*x+y*y; radial = 1+k1*r2+k2*r2*r2+k3*r2*r2*r2
        xd = x*radial+2*p1*x*y+p2*(r2+2*x*x)
        yd = y*radial+p1*(r2+2*y*y)+2*p2*x*y
    else:
        xd, yd = xyz[:, 0], xyz[:, 1]
    xy = np.column_stack([camera['fx']*xd+camera['cx'], camera['fy']*yd+camera['cy']])
    return xy, z


def undistort_pixels(pixels, camera):
    pixels = finite_array(pixels, (None, 2), 'pixels')
    x = (pixels[:, 0]-camera['cx'])/camera['fx']; y = (pixels[:, 1]-camera['cy'])/camera['fy']
    target_x, target_y = x.copy(), y.copy()
    k1, k2, p1, p2, k3 = camera.get('distortion_coefficients', [0]*5)
    for _ in range(12):
        r2=x*x+y*y; radial=1+k1*r2+k2*r2*r2+k3*r2*r2*r2
        if np.any(abs(radial) < 1e-10):raise ValueError('Noninvertible lens distortion')
        x=(target_x-2*p1*x*y-p2*(r2+2*x*x))/radial
        y=(target_y-p1*(r2+2*y*y)-2*p2*x*y)/radial
    return np.column_stack([x,y])


def camera_rays(pixels, camera):
    xy = undistort_pixels(pixels, camera)
    transform = np.asarray(camera['world_to_camera']); rotation = transform[:3, :3]
    origin = -rotation.T @ transform[:3, 3]
    if camera['projection'] == 'perspective':
        directions = np.column_stack([xy, np.ones(len(xy))]) @ rotation
        directions /= np.linalg.norm(directions, axis=1)[:, None]
        origins = np.repeat(origin[None], len(xy), axis=0)
    else:
        origins = np.column_stack([xy, np.zeros(len(xy))]) @ rotation + origin
        directions = np.repeat(rotation[2][None], len(xy), axis=0)
    return origins, directions


def unproject_depth(depth, camera, pixels=None):
    depth = np.asarray(depth, dtype=np.float64)
    if pixels is None:
        yy, xx = np.indices(depth.shape); pixels=np.column_stack([xx.ravel(), yy.ravel()]); depth=depth.ravel()
    else:pixels=finite_array(pixels,(None,2),'pixels');depth=depth.ravel()
    xy=undistort_pixels(pixels,camera)
    if camera['projection']=='perspective':xy=xy*depth[:,None]
    xyz=np.column_stack([xy,depth]); t=np.asarray(camera['world_to_camera'])
    return (xyz-t[:3,3])@t[:3,:3]


def calibrate_camera(world_points, image_points, spec):
    """Estimate camera using supplied correspondences, then refine every used point."""
    xyz=finite_array(world_points,(None,3),'calibration points');uv=finite_array(image_points,(len(xyz),2),'image points')
    if len(xyz)<4 or np.linalg.matrix_rank(xyz-xyz.mean(0))<2:
        raise ValueError('Camera calibration needs at least four non-collinear points')
    camera=camera_model(spec);start=time.perf_counter()
    initial=np.asarray(camera['world_to_camera']); candidates=[]
    if camera['projection']=='perspective':
        import cv2
        k=np.array([[camera['fx'],0,camera['cx']],[0,camera['fy'],camera['cy']],[0,0,1.]])
        distortion=np.asarray(camera['distortion_coefficients'])
        flags=cv2.SOLVEPNP_EPNP if len(xyz)>=6 else cv2.SOLVEPNP_SQPNP
        ok, rv, tv = cv2.solvePnP(xyz,uv,k,distortion,flags=flags)
        if ok:candidates.append(np.r_[rv.ravel(),tv.ravel()])
    candidates.append(np.r_[Rotation.from_matrix(initial[:3,:3]).as_rotvec(),initial[:3,3]])
    refine_focal=bool(spec.get('refine_focal',False));params=[]
    for candidate in candidates:
        params.append(np.r_[candidate,np.log([camera['fx'],camera['fy']])] if refine_focal else candidate)
    def from_parameters(p):
        c=copy.deepcopy(camera); t=np.eye(4);t[:3,:3]=Rotation.from_rotvec(p[:3]).as_matrix();t[:3,3]=p[3:6];c['world_to_camera']=t.tolist()
        if refine_focal:c['fx'],c['fy']=np.exp(p[6:8])
        return c
    def residual(p):
        q,z=project_points(xyz,from_parameters(p));return np.r_[(q-uv).ravel(),np.minimum(z-.00001,0)*1000]
    fits=[least_squares(residual,p,loss='soft_l1',f_scale=float(spec.get('robust_px',2)),max_nfev=int(spec.get('max_evaluations',300))) for p in params]
    result=min(fits,key=lambda x:float(np.sum(residual(x.x)**2)));camera=from_parameters(result.x)
    projected,depth=project_points(xyz,camera);errors=np.linalg.norm(projected-uv,axis=1)
    if np.any(depth<=0):raise ValueError('Camera calibration places points behind the image plane')
    camera['calibration']='fitted_from_supplied_3d_2d_correspondences';camera['scale_status']=spec.get('scale_status','metric_from_supplied_3d')
    return {'camera':camera,'rms_px':float(np.sqrt(np.mean(errors**2))),'max_px':float(errors.max()),
            'residuals_px':errors.tolist(),'projected_pixels':projected.tolist(),'iterations':int(result.nfev),
            'elapsed_seconds':time.perf_counter()-start,'success':bool(result.success),
            'scope':'Reprojection of calibration controls; independent observations are evaluated separately'}


def triangulate_correspondences(cameras, tracks, minimum_parallax_degrees=.5, max_error_px=3):
    """Intersect calibrated rays and retain rejected tracks with explicit reasons."""
    cameras={str(key):camera_model(value) for key,value in cameras.items()};accepted=[];rejected=[]
    for track in tracks:
        observations=track.get('observations',[])
        if len(observations)<2:
            rejected.append({'id':track['id'],'reason':'fewer_than_two_views'});continue
        origins=[];directions=[]
        for obs in observations:
            o,d=camera_rays([obs['xy']],cameras[obs['view_id']]);origins.append(o[0]);directions.append(d[0])
        origins=np.array(origins);directions=np.array(directions)
        angle=np.degrees(np.arccos(np.clip(abs(directions@directions.T),0,1)))
        if float(angle.max())<minimum_parallax_degrees:
            rejected.append({'id':track['id'],'reason':'insufficient_parallax','parallax_degrees':float(angle.max())});continue
        blocks=np.eye(3)[None]-directions[:,:,None]*directions[:,None,:]
        matrix=blocks.sum(0);rhs=np.einsum('nij,nj->i',blocks,origins)
        point=np.linalg.solve(matrix,rhs);errors=[];depths=[]
        for obs in observations:
            q,z=project_points(point[None],cameras[obs['view_id']]);errors.append(float(np.linalg.norm(q[0]-obs['xy'])));depths.append(float(z[0]))
        if min(depths)<=0 or max(errors)>max_error_px:
            rejected.append({'id':track['id'],'reason':'negative_depth_or_reprojection_error','errors_px':errors});continue
        accepted.append({'id':track['id'],'xyz':point.tolist(),'errors_px':errors,
                         'parallax_degrees':float(angle.max()),'condition':float(np.linalg.cond(matrix)),
                         'observations':copy.deepcopy(observations)})
    return {'points':accepted,'rejected':rejected,'units':'m',
            'scale_status':'metric' if all(c['scale_status'].startswith('metric') for c in cameras.values()) else 'camera_gauge'}


def rasterize_mesh(vertices, faces, camera, *, max_dimension=None):
    """Triangle z buffer with perspective-correct barycentrics, no renderer dependency."""
    v=finite_array(vertices,(None,3),'mesh vertices');f=np.asarray(faces,dtype=np.int64)
    if f.ndim!=2 or f.shape[1]!=3 or len(f)==0 or f.min()<0 or f.max()>=len(v):raise ValueError('Invalid triangle indices')
    cam=camera_model(camera)
    if max_dimension and max(cam['width'],cam['height'])>max_dimension:
        factor=float(max_dimension)/max(cam['width'],cam['height'])
        cam['width']=max(2,round(cam['width']*factor));cam['height']=max(2,round(cam['height']*factor))
        for k in ('fx','fy','cx','cy'):cam[k]*=factor
    uv,z=project_points(v,cam);h,w=cam['height'],cam['width']
    depth=np.full((h,w),np.inf);face_ids=np.full((h,w),-1,dtype=np.int32);barycentric=np.zeros((h,w,3),dtype=np.float32)
    for face_id,tri in enumerate(f):
        if np.any(z[tri]<=cam['near_m']):continue
        p=uv[tri]
        x0=max(0,int(math.floor(p[:,0].min())));x1=min(w-1,int(math.ceil(p[:,0].max())))
        y0=max(0,int(math.floor(p[:,1].min())));y1=min(h-1,int(math.ceil(p[:,1].max())))
        if x1<x0 or y1<y0:continue
        a,b,c=p;den=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(den)<1e-12:continue
        yy,xx=np.mgrid[y0:y1+1,x0:x1+1]
        l0=((b[1]-c[1])*(xx-c[0])+(c[0]-b[0])*(yy-c[1]))/den
        l1=((c[1]-a[1])*(xx-c[0])+(a[0]-c[0])*(yy-c[1]))/den;l2=1-l0-l1
        inside=(l0>=-1e-8)&(l1>=-1e-8)&(l2>=-1e-8);bary=np.stack([l0,l1,l2],axis=-1)
        if cam['projection']=='perspective':
            reciprocal=(bary/z[tri]).sum(-1);zd=1/np.maximum(reciprocal,1e-30)
            bary=bary/z[tri]/np.maximum(reciprocal[...,None],1e-30)
        else:zd=(bary*z[tri]).sum(-1)
        target=depth[y0:y1+1,x0:x1+1];take=inside&(zd<target)
        target[take]=zd[take];face_ids[y0:y1+1,x0:x1+1][take]=face_id;barycentric[y0:y1+1,x0:x1+1][take]=bary[take]
    return {'mask':face_ids>=0,'depth':depth,'face_ids':face_ids,'barycentric':barycentric,'camera':cam}


def silhouette_boundary(mask):
    mask=np.asarray(mask,dtype=bool)
    return mask & ~ndimage.binary_erosion(mask)


def silhouette_metrics(predicted, observed):
    a=np.asarray(predicted,dtype=bool);b=np.asarray(observed,dtype=bool)
    if a.shape!=b.shape:raise ValueError('Silhouette shapes differ')
    union=int(np.count_nonzero(a|b));intersection=int(np.count_nonzero(a&b))
    if not a.any() or not b.any():return {'iou':0.,'mean_boundary_px':None,'p95_boundary_px':None,'max_boundary_px':None,'status':'empty_silhouette'}
    aa=silhouette_boundary(a);bb=silhouette_boundary(b)
    errors=np.r_[ndimage.distance_transform_edt(~bb)[aa],ndimage.distance_transform_edt(~aa)[bb]]
    return {'iou':intersection/union,'mean_boundary_px':float(errors.mean()),
            'p95_boundary_px':float(np.percentile(errors,95)),'max_boundary_px':float(errors.max()),'status':'measured'}


def depth_to_mesh(depth, camera, *, mask=None, depth_scale=1., depth_offset=0., stride=1,
                  max_depth_jump_m=None, backing_thickness_m=None):
    """Unproject measured optical-axis depth. Optional backing is labelled inferred."""
    cam=camera_model(camera);d=np.asarray(depth,dtype=np.float64)
    if d.shape!=(cam['height'],cam['width']):raise ValueError('Depth and calibrated camera dimensions differ')
    if not np.isfinite([depth_scale,depth_offset]).all() or depth_scale<=0:raise ValueError('Depth scale must be positive')
    if type(stride) is not int or stride<1:raise ValueError('Depth stride must be a positive integer')
    d=d*depth_scale+depth_offset;valid=np.isfinite(d)&(d>cam['near_m'])
    if mask is not None:
        mask=np.asarray(mask,dtype=bool)
        if mask.shape!=d.shape:raise ValueError('Depth mask dimensions differ')
        valid&=mask
    ys=np.arange(0,d.shape[0],stride);xs=np.arange(0,d.shape[1],stride);yy,xx=np.meshgrid(ys,xs,indexing='ij')
    sampled=d[yy,xx];good=valid[yy,xx];order=np.full(good.shape,-1,dtype=int);order[good]=np.arange(good.sum())
    pixels=np.column_stack([xx[good],yy[good]]);vertices=unproject_depth(sampled[good],cam,pixels)
    faces=[];jump=float(max_depth_jump_m) if max_depth_jump_m is not None else None
    if jump is not None and (not math.isfinite(jump) or jump<=0):raise ValueError('Depth discontinuity threshold must be positive')
    for y in range(len(ys)-1):
        for x in range(len(xs)-1):
            ids=[order[y,x],order[y,x+1],order[y+1,x],order[y+1,x+1]]
            ds=[sampled[y,x],sampled[y,x+1],sampled[y+1,x],sampled[y+1,x+1]]
            for corners in ((0,2,1),(1,2,3)):
                if min(ids[k] for k in corners)<0:continue
                if jump is not None and max(ds[k] for k in corners)-min(ds[k] for k in corners)>jump:continue
                faces.append([int(ids[k]) for k in corners])
    if not faces:raise ValueError('Depth has no connected valid triangles')
    faces=np.asarray(faces,dtype=np.int32);used=np.unique(faces);remap=np.full(len(vertices),-1,dtype=int);remap[used]=np.arange(len(used))
    vertices=vertices[used];pixels=pixels[used];faces=remap[faces];observed_count=len(faces)
    uv=np.column_stack([pixels[:,0]/(cam['width']-1),1-pixels[:,1]/(cam['height']-1)])
    if backing_thickness_m is not None:
        thickness=float(backing_thickness_m)
        if not math.isfinite(thickness) or thickness<=0:raise ValueError('Backing thickness must be positive')
        direction=np.asarray(cam['world_to_camera'])[2,:3];n=len(vertices)
        edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]]);_,inverse,count=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
        boundary=edges[count[inverse]==1];walls=[]
        for a,b in boundary:walls.extend([[int(b),int(a),int(a+n)],[int(b),int(a+n),int(b+n)]])
        vertices=np.concatenate([vertices,vertices+direction*thickness]);uv=np.concatenate([uv,uv])
        faces=np.concatenate([faces,faces[:,::-1]+n,np.asarray(walls,dtype=np.int32)])
    return {'vertices':vertices,'faces':faces,'uv':uv,'camera':cam,
            'provenance':{'observed_triangles':observed_count,'inferred_triangles':len(faces)-observed_count,
                          'backing':'explicit constant-thickness prior' if backing_thickness_m is not None else None,
                          'scale_status':cam['scale_status'],'depth_convention':'optical_axis_metres'}}


def laplacian_matrix(vertices,faces):
    edges=np.unique(np.sort(np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]]),axis=1),axis=0)
    adjacency=sparse.coo_matrix((np.ones(2*len(edges)),(np.r_[edges[:,0],edges[:,1]],np.r_[edges[:,1],edges[:,0]])),shape=(len(vertices),len(vertices))).tocsr()
    degree=np.asarray(adjacency.sum(1)).ravel()
    return sparse.eye(len(vertices))-sparse.diags(1/np.maximum(degree,1))@adjacency


def _point_equations(camera, xy, depth_estimate):
    """Linearized pixel residual Jacobian and exact desired projective plane."""
    t=np.asarray(camera['world_to_camera']);r=t[:3,:3];offset=t[:3,3]
    normalized=undistort_pixels([xy],camera)[0]
    if camera['projection']=='perspective':
        rows=np.stack([r[0]-normalized[0]*r[2],r[1]-normalized[1]*r[2]])
        rhs=-np.array([offset[0]-normalized[0]*offset[2],offset[1]-normalized[1]*offset[2]])
        weights=np.array([camera['fx'],camera['fy']])/max(float(depth_estimate),camera['near_m'])
    else:
        rows=r[:2];rhs=normalized-offset[:2];weights=np.array([camera['fx'],camera['fy']])
    return rows*weights[:,None],rhs*weights


def fit_mesh_multiview(vertices, faces, views, *, iterations=12, rigidity=1., prior_weight=.001,
                       max_step_m=None, protected_vertices=(), robust_px=4., silhouette_samples=256,
                       depth_samples=256, min_improvement=1e-6, cancel=None,
                       displacement_directions=None,max_total_displacement_m=None,
                       displacement_origin=None,minimum_offset_m=None,offset_smoothing=0.,
                       preserve_reference_orientation=False,prevent_self_intersection=False):
    """Joint sparse deformation against all training views; held-out views never fit.

    Landmark anchors are vertex IDs, triangle+barycentric coordinates, or a
    nonnegative weighted support over current cage vertices.  The last form
    constrains an actual subdivision point without changing its observed xy.
    Boundary
    correspondences are recomputed jointly each iteration. The solve minimizes
    image constraints and Laplacian displacement with a topology-preserving line
    search, rather than independent front/profile edits.
    """
    start=time.perf_counter();base=finite_array(vertices,(None,3),'vertices');current=base.copy();faces=np.asarray(faces,dtype=np.int64)
    active=[v for v in views if v.get('role','fit')!='heldout']
    if not active:raise ValueError('At least one training view is required')
    if not any(v.get('landmarks') or v.get('mask') is not None or v.get('depth') is not None for v in active):raise ValueError('Fitting requires measured landmark, silhouette or depth constraints')
    protected=np.asarray(protected_vertices,dtype=np.int64)
    if len(protected) and (protected.min()<0 or protected.max()>=len(base)):raise ValueError('Protected vertex index outside mesh')
    basis=None
    if displacement_directions is not None:
        directions=finite_array(displacement_directions,base.shape,'displacement directions')
        length=np.linalg.norm(directions,axis=1)
        if np.any(length<1e-12):raise ValueError('Displacement directions must be nonzero')
        directions=directions/length[:,None]
        basis=sparse.coo_matrix((directions.ravel(),(np.arange(len(base)*3),np.repeat(np.arange(len(base)),3))),shape=(len(base)*3,len(base))).tocsr()
    if max_total_displacement_m is not None:
        max_total_displacement_m=float(max_total_displacement_m)
        if not math.isfinite(max_total_displacement_m) or max_total_displacement_m<=0:raise ValueError('Maximum total displacement must be finite and positive')
    lap=laplacian_matrix(base,faces);scale=max(float(np.linalg.norm(np.ptp(base,axis=0))),1e-6)
    origin=base if displacement_origin is None else finite_array(displacement_origin,base.shape,'displacement origin')
    if minimum_offset_m is not None and (basis is None or not math.isfinite(float(minimum_offset_m))):raise ValueError('A finite minimum offset requires surface displacement directions')
    offset_smoothing=float(offset_smoothing)
    if not math.isfinite(offset_smoothing) or offset_smoothing<0:raise ValueError('Offset smoothing must be finite and nonnegative')
    smooth_field=None;field_free=np.ones(len(base),bool);field_free[protected]=False
    if offset_smoothing>0:
        if basis is None:raise ValueError('Offset smoothing requires surface displacement directions')
        from scipy.sparse.linalg import factorized
        if field_free.any():smooth_field=factorized((sparse.eye(len(base))+offset_smoothing*lap)[field_free][:,field_free].tocsc())
    reference_normal=np.cross(origin[faces[:,1]]-origin[faces[:,0]],origin[faces[:,2]]-origin[faces[:,0]])
    regularizer=sparse.kron(lap,sparse.eye(3),format='csr')*(float(rigidity)/scale)
    prior=sparse.eye(len(base)*3,format='csr')*(float(prior_weight)/scale)
    history=[];rejected_steps=0
    if prevent_self_intersection:
        from .reconstruction_surface import surface_self_intersections,nonadjacent_collision_candidates
        collision_clearance=float(max(float(np.ptp(base,axis=0).max()),1e-6)*float(np.finfo(np.float32).eps)*8)
        def surface_collisions(positions,candidates=None):
            return surface_self_intersections(np.asarray(positions,np.float32),faces,clearance_m=collision_clearance,_candidates=candidates)
        if len(surface_collisions(base)):
            raise ValueError('Nonintersecting reference fit requires an initially nonintersecting mesh')
    def constraints(positions):
        rr=[];cc=[];vv=[];targets=[];labels=[]
        def add(anchor_ids,anchor_weights,row,rhs,weight,label):
            rowid=len(targets)
            for vi,aw in zip(anchor_ids,anchor_weights):
                for axis in range(3):rr.append(rowid);cc.append(int(vi)*3+axis);vv.append(float(row[axis]*aw*weight))
            targets.append(float(rhs*weight));labels.append(label)
        for view in active:
            cam=view['camera'];view_weight=math.sqrt(float(view.get('weight',1)))
            for landmark in view.get('landmarks',[]):
                if landmark.get('visible',True) is False:continue
                if 'support_vertices' in landmark or 'support_weights' in landmark:
                    raw_ids=np.asarray(landmark.get('support_vertices',[]))
                    if raw_ids.ndim!=1 or not len(raw_ids) or not np.isfinite(raw_ids).all() or np.any(raw_ids!=np.rint(raw_ids)):
                        raise ValueError('A weighted landmark needs a finite nonempty list of cage vertex indices')
                    ids=raw_ids.astype(np.int64)
                    aw=finite_array(landmark.get('support_weights',[]),(len(ids),),'weighted landmark support')
                elif 'vertex' in landmark:ids=np.array([int(landmark['vertex'])]);aw=np.array([1.])
                else:ids=faces[int(landmark['face'])];aw=finite_array(landmark['barycentric'],(3,),'barycentric')
                if ids.min()<0 or ids.max()>=len(positions) or not np.isclose(aw.sum(),1) or np.any(aw<0):raise ValueError('Invalid landmark surface anchor')
                p=(positions[ids]*aw[:,None]).sum(0);xy,z=project_points(p[None],cam)
                error=float(np.linalg.norm(xy[0]-landmark['xy']));robust=math.sqrt(min(1,robust_px/max(error,1e-9)))
                rows,rhs=_point_equations(cam,landmark['xy'],z[0]);weight=view_weight*math.sqrt(float(landmark.get('weight',1)))*robust
                for row,b in zip(rows,rhs):add(ids,aw,row,b,weight,view['id']+':landmark')
            if view.get('mask') is not None or view.get('depth') is not None:
                rendered=rasterize_mesh(positions,faces,cam)
                if view.get('mask') is not None:
                    observed=np.asarray(view['mask'],dtype=bool)
                    predicted=rendered['mask']
                    if view.get('silhouette_mode') in {'outer_boundary','containment'}:
                        # An anatomical support mesh may have intentional eye or
                        # mouth apertures filled by independent parts later. Its
                        # internal aperture loops are not the person's outline.
                        predicted=ndimage.binary_fill_holes(predicted)
                        observed=ndimage.binary_fill_holes(observed)
                    pb=silhouette_boundary(predicted);ob=silhouette_boundary(observed)
                    # A crop boundary is the camera's frame, not a contour of
                    # the subject. Matching it to a mesh boundary folds unseen
                    # shoulders/neck toward the image edge. Only the interior
                    # silhouette can constrain geometry at a declared crop.
                    cropped=view.get('cropped_edges',{})
                    if cropped.get('top'):pb[0]=False;ob[0]=False
                    if cropped.get('bottom'):pb[-1]=False;ob[-1]=False
                    if cropped.get('left'):pb[:,0]=False;ob[:,0]=False
                    if cropped.get('right'):pb[:,-1]=False;ob[:,-1]=False
                    py,px=np.nonzero(pb);oy,ox=np.nonzero(ob)
                    if len(px) and len(ox):
                        expand=view.get('silhouette_expand_mask')
                        if expand is not None:
                            expand=np.asarray(expand,bool)
                            if expand.shape!=observed.shape:raise ValueError('Silhouette expansion evidence must match the observation mask')
                        weights=view.get('silhouette_weights')
                        if weights is not None:
                            weights=np.asarray(weights,float)
                            if weights.shape!=observed.shape or not np.isfinite(weights).all() or np.any(weights<0):
                                raise ValueError('Silhouette weights must be finite nonnegative pixels matching the observation mask')
                        pred=np.column_stack([px,py]);obs=np.column_stack([ox,oy]);tree=cKDTree(obs)
                        ii=np.linspace(0,len(pred)-1,min(silhouette_samples,len(pred))).astype(int)
                        nearest=tree.query(pred[ii])[1];pairs=[(pred[k],obs[j]) for k,j in zip(ii,nearest)
                            if view.get('silhouette_mode')!='containment' or not observed[int(pred[k,1]),int(pred[k,0])]]
                        jj=np.linspace(0,len(obs)-1,min(silhouette_samples,len(obs))).astype(int)
                        nearest=cKDTree(pred).query(obs[jj])[1]
                        pairs += [(pred[k],obs[j]) for k,j in zip(nearest,jj)
                            if view.get('silhouette_mode')!='containment' or (expand is not None and expand[int(obs[j,1]),int(obs[j,0])])]
                        for p,q in pairs:
                            x,y=p.astype(int);fid=rendered['face_ids'][y,x];aw=rendered['barycentric'][y,x];ids=faces[fid]
                            rows,rhs=_point_equations(cam,q,rendered['depth'][y,x])
                            evidence=1. if weights is None else float(weights[int(q[1]),int(q[0])])
                            for row,b in zip(rows,rhs):add(ids,aw,row,b,view_weight*.5*float(view.get('silhouette_weight',1))*evidence,view['id']+':silhouette')
                if view.get('depth') is not None:
                    observed=np.asarray(view['depth'],dtype=float);valid=np.isfinite(observed)&(observed>cam['near_m'])&rendered['mask']
                    if view.get('mask') is not None:valid&=view['mask']
                    yy,xx=np.nonzero(valid)
                    ids_sample=np.linspace(0,len(xx)-1,min(depth_samples,len(xx))).astype(int) if len(xx) else []
                    transform=np.asarray(cam['world_to_camera']);weight=view_weight*float(view.get('depth_weight',1))/max(float(view.get('depth_tolerance_m',.002)),1e-8)
                    for index in ids_sample:
                        x,y=xx[index],yy[index];fid=rendered['face_ids'][y,x]
                        add(faces[fid],rendered['barycentric'][y,x],transform[2,:3],observed[y,x]-transform[2,3],weight,view['id']+':depth')
        a=sparse.coo_matrix((vv,(rr,cc)),shape=(len(targets),len(base)*3)).tocsr()
        return a,np.asarray(targets),labels
    iteration=0;topology_locked=np.zeros(len(base),bool);topology_restarts=0
    while iteration<int(iterations):
        if cancel and cancel():raise InterruptedError('Reference fitting cancelled')
        a,target,labels=constraints(current)
        if not len(target):raise ValueError('No visible fitting constraints remain')
        displacement=(current-base).ravel();rhs=np.r_[target-a@current.ravel(),-regularizer@displacement,-prior@displacement]
        system=sparse.vstack([a,regularizer,prior],format='csr')
        # Eliminate fixed degrees of freedom rather than adding a huge penalty.
        # The penalty made the full system ill-conditioned, often spent the
        # entire iteration budget and then discarded an approximate locked
        # displacement. Elimination both enforces the exact boundary condition
        # and leaves the physical/projective equations at their natural scale.
        variables=len(base)*3 if basis is None else len(base)
        free=np.ones(variables,dtype=bool)
        if len(protected):free[(protected[:,None]*3+np.arange(3)).ravel() if basis is None else protected]=False
        if basis is not None:free[topology_locked]=False
        delta=np.zeros(variables)
        if free.any():
            reduced=(system if basis is None else system@basis)[:,free]
            column_scale=np.sqrt(np.asarray(reduced.power(2).sum(0)).ravel())
            column_scale=np.maximum(column_scale,1e-30)
            equilibrated=reduced@sparse.diags(1/column_scale)
            solution=lsqr(equilibrated,rhs,atol=1e-8,btol=1e-8,iter_lim=max(100,min(1500,int(free.sum()))))
            delta[free]=solution[0]/column_scale;solver_iterations=int(solution[2]);solver_stop=int(solution[1])
        else:solver_iterations=0;solver_stop=0
        if basis is not None:delta=basis@delta
        delta=delta.reshape(-1,3)
        if basis is not None and (minimum_offset_m is not None or smooth_field is not None):
            offsets=np.einsum('ij,ij->i',current+delta-origin,directions)
            if minimum_offset_m is not None:offsets=np.maximum(offsets,float(minimum_offset_m))
            if max_total_displacement_m is not None:offsets=np.clip(offsets,-max_total_displacement_m,max_total_displacement_m)
            offsets[protected]=0
            if smooth_field is not None:
                smoothed=np.zeros(len(base));smoothed[field_free]=smooth_field(offsets[field_free]);offsets=smoothed
            delta=origin+directions*offsets[:,None]-current
        if max_total_displacement_m is not None:
            total=current-origin+delta
            total*=np.minimum(1,max_total_displacement_m/np.maximum(np.linalg.norm(total,axis=1),1e-12))[:,None]
            delta=origin+total-current
        delta[topology_locked]=0
        max_move=float(np.linalg.norm(delta,axis=1).max())
        if max_step_m is not None and max_move>max_step_m:delta*=float(max_step_m)/max_move
        old_error=float(np.mean((a@current.ravel()-target)**2));old_normal=np.cross(current[faces[:,1]]-current[faces[:,0]],current[faces[:,2]]-current[faces[:,0]])
        # A tiny feature must not force every unaffected vertex to take the
        # smallest global step. Dampen only incident vertices of an inversion,
        # then retain the global descent check for the coupled objective.
        damped=np.zeros(len(base),bool)
        collision_damped=np.zeros(len(base),bool)
        collision_candidates=None
        if prevent_self_intersection:
            collision_candidates=nonadjacent_collision_candidates(np.asarray(current,np.float32),faces,
                end_vertices=np.asarray(current+delta,np.float32),clearance_m=collision_clearance,include_adjacent=True)
        for _ in range(24 if prevent_self_intersection else 0 if preserve_reference_orientation else 14):
            candidate=current+delta;candidate_normal=np.cross(candidate[faces[:,1]]-candidate[faces[:,0]],candidate[faces[:,2]]-candidate[faces[:,0]])
            bad=np.einsum('ij,ij->i',candidate_normal,old_normal)<=0
            affected=np.unique(faces[bad])
            if prevent_self_intersection:
                collisions=surface_collisions(candidate,collision_candidates)
                if len(collisions):
                    collided=np.unique(faces[collisions.ravel()]);collision_damped[collided]=True
                    affected=np.union1d(affected,collided)
            if not len(affected):break
            delta[affected]*=.5;damped[affected]=True
        alpha=1.;accepted=False
        for _ in range(12):
            candidate=current+delta*alpha;new_normal=np.cross(candidate[faces[:,1]]-candidate[faces[:,0]],candidate[faces[:,2]]-candidate[faces[:,0]])
            safe=np.all(np.einsum('ij,ij->i',new_normal,old_normal)>0)
            if preserve_reference_orientation:safe&=np.all(np.einsum('ij,ij->i',new_normal,reference_normal)>np.einsum('ij,ij->i',reference_normal,reference_normal)*.02)
            if safe and prevent_self_intersection:safe=not len(surface_collisions(candidate,collision_candidates))
            error=float(np.mean((a@candidate.ravel()-target)**2))
            if safe and error<=old_error+1e-12:accepted=True;break
            alpha*=.5;rejected_steps+=1
        if preserve_reference_orientation and basis is not None and (not accepted or alpha<.01) and topology_restarts<32:
            full=current+delta;full_normal=np.cross(full[faces[:,1]]-full[faces[:,0]],full[faces[:,2]]-full[faces[:,0]])
            bad=np.einsum('ij,ij->i',full_normal,reference_normal)<=np.einsum('ij,ij->i',reference_normal,reference_normal)*.02
            affected=np.unique(faces[bad]);new=affected[~topology_locked[affected]&free[affected]]
            if len(new):
                # Retain an anatomical feature at its current feasible offset,
                # then solve the coupled field again. Multiplying isolated
                # deltas would introduce a crease; shrinking every vertex to
                # this feature's step would stall unrelated hair and shoulders.
                topology_locked[new]=True;topology_restarts+=1
                continue
        if not accepted:break
        current=candidate;history.append({'iteration':iteration+1,'weighted_rms_before':math.sqrt(old_error),'weighted_rms_after':math.sqrt(error),
            'accepted_step':alpha,'max_vertex_step_m':float(np.linalg.norm(delta*alpha,axis=1).max()),'equations':len(target),
            'lsqr_iterations':solver_iterations,'locally_damped_vertices':int(damped.sum()),
            'lsqr_stop_code':solver_stop,'column_equilibration':True,
            'collision_damped_vertices':int(collision_damped.sum()),
            'collision_swept_candidate_pairs':len(collision_candidates) if collision_candidates is not None else None,
            'topology_active_vertices':int(topology_locked.sum()),'views':sorted({x.split(':')[0] for x in labels})})
        iteration+=1
        if old_error-error<min_improvement or np.linalg.norm(delta*alpha)<scale*1e-8:break
    return {'vertices':current,'faces':faces,'history':history,'elapsed_seconds':time.perf_counter()-start,
            'training_views':[v['id'] for v in active],'heldout_views':[v['id'] for v in views if v.get('role')=='heldout'],
            'protected_vertex_count':len(protected),'line_search_rejections':rejected_steps,
            'displacement_mode':'fixed_surface_directions' if basis is not None else 'free_3d',
            'max_total_displacement_m':max_total_displacement_m,
            'minimum_offset_m':minimum_offset_m,'offset_smoothing':float(offset_smoothing),
            'preserve_reference_orientation':bool(preserve_reference_orientation),
            'prevent_self_intersection':bool(prevent_self_intersection),
            'nonadjacent_intersections':0 if prevent_self_intersection else None,
            'adjacent_overlaps':0 if prevent_self_intersection else None,
            'collision_coordinate_precision':'float32_output' if prevent_self_intersection else None,
            'collision_clearance_m':collision_clearance if prevent_self_intersection else None,
            'topology_active_vertices':int(topology_locked.sum()),'topology_active_set_restarts':topology_restarts,
            'method':'joint sparse projective constraints with Laplacian displacement and positive-orientation line search'}

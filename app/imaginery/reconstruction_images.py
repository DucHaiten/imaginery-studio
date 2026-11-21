"""Raw image/video reconstruction, automatic masks and calibrated visual hulls.

Measured correspondences, camera-gauge estimates and shape priors remain separate
in the result. The generated geometry is a normal editable triangle mesh, not a
screen-space billboard. Hidden surfaces are never labelled observed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from .store import atomic_json,digest
from .reconstruction import camera_model,project_points,rasterize_mesh,silhouette_metrics


def match_images(left,right,*,ratio=.72,max_features=6000,epipolar_threshold_px=2.):
    """Real repeatable RGB features with pairwise ambiguity and geometric residuals."""
    import cv2
    started=time.perf_counter();a=np.asarray(left,dtype=np.uint8);b=np.asarray(right,dtype=np.uint8)
    if not 0<float(ratio)<1:raise ValueError('Feature ratio threshold must be strictly between zero and one')
    sift=cv2.SIFT_create(nfeatures=int(max_features));features=[]
    for image in (a,b):
        gray=cv2.cvtColor(image[...,:3],cv2.COLOR_RGB2GRAY) if image.ndim==3 else image
        keypoints,descriptors=sift.detectAndCompute(gray,None);features.append((keypoints,descriptors))
    (ka,da),(kb,db)=features
    if da is None or db is None:return {'matches':[],'status':'INSUFFICIENT_TEXTURE','features':[len(ka),len(kb)],'elapsed_seconds':time.perf_counter()-started}
    pairs=cv2.BFMatcher().knnMatch(da,db,k=2);accepted=[(p,q) for pair in pairs if len(pair)==2 for p,q in [pair] if p.distance<float(ratio)*q.distance]
    uv0=np.array([ka[p.queryIdx].pt for p,_ in accepted],float).reshape(-1,2);uv1=np.array([kb[p.trainIdx].pt for p,_ in accepted],float).reshape(-1,2)
    fundamental=None;inliers=np.zeros(len(accepted),bool);errors=np.full(len(accepted),np.nan)
    if len(accepted)>=8:
        fundamental,mask=cv2.findFundamentalMat(uv0,uv1,cv2.FM_RANSAC,float(epipolar_threshold_px),.999)
        if fundamental is not None and fundamental.shape==(3,3):
            inliers=mask.ravel().astype(bool);p=np.column_stack([uv0,np.ones(len(uv0))]);q=np.column_stack([uv1,np.ones(len(uv1))]);fp=p@fundamental.T;ftq=q@fundamental
            error=np.einsum('ij,ij->i',q,fp);denominator=np.maximum(fp[:,0]**2+fp[:,1]**2+ftq[:,0]**2+ftq[:,1]**2,1e-20);errors=np.sqrt(error**2/denominator)
        else:fundamental=None
    matches=[{'left_xy':uv0[i].tolist(),'right_xy':uv1[i].tolist(),'left_feature':int(p.queryIdx),'right_feature':int(p.trainIdx),
              'descriptor_distance':float(p.distance),'nearest_ratio':float(p.distance/max(q.distance,1e-12)),
              'epipolar_inlier':bool(inliers[i]),'sampson_error_px':float(errors[i]) if np.isfinite(errors[i]) else None} for i,(p,q) in enumerate(accepted)]
    homography_count=0
    if len(accepted)>=4:
        homography,hmask=cv2.findHomography(uv0,uv1,cv2.RANSAC,float(epipolar_threshold_px))
        if homography is not None:homography_count=int(hmask.sum())
    return {'matches':matches,'features':[len(ka),len(kb)],'ratio_accepted':len(accepted),'epipolar_inliers':int(inliers.sum()),
            'fundamental_matrix':None if fundamental is None else fundamental.tolist(),'homography_inliers':homography_count,
            'planar_or_rotation_ambiguity':bool(len(accepted)>=8 and homography_count>=.9*max(1,int(inliers.sum()))),
            'status':'MEASURED_2D_CORRESPONDENCES' if fundamental is not None else 'INSUFFICIENT_GEOMETRIC_SUPPORT',
            'scale_status':'unmeasured','scope':'Image-feature correspondences; object identity and metric depth require separate evidence',
            'elapsed_seconds':time.perf_counter()-started}


def foreground_mask(image,*,rectangle=None,iterations=5):
    """Alpha is authoritative; otherwise fit GrabCut from border/background seeds."""
    import cv2
    image=np.asarray(image)
    if image.ndim!=3 or image.shape[2] not in (3,4):raise ValueError('Foreground image must be RGB or RGBA')
    if image.shape[2]==4 and np.any(image[...,3]<255):
        return image[...,3]>127,{'method':'input_alpha','assumption':None}
    rgb=np.ascontiguousarray(image[...,:3],dtype=np.uint8);h,w=rgb.shape[:2]
    if min(h,w)<8:raise ValueError('Foreground estimation needs an image at least 8 pixels wide and high')
    labels=np.full((h,w),cv2.GC_PR_BGD,np.uint8)
    border=np.r_[rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]];background=np.median(border,axis=0)
    distance=np.linalg.norm(rgb.astype(float)-background,axis=2);spread=float(np.median(np.linalg.norm(border-background,axis=1)))
    threshold=max(15,3*spread)
    seeds=distance>threshold
    seeds=ndimage.binary_fill_holes(seeds)
    labels[seeds]=cv2.GC_PR_FGD
    labels[[0,-1],:]=cv2.GC_BGD;labels[:,[0,-1]]=cv2.GC_BGD
    inner=ndimage.binary_erosion(seeds,iterations=max(1,min(h,w)//100))
    labels[inner]=cv2.GC_FGD
    if rectangle is not None:
        x,y,rw,rh=map(int,rectangle)
        if not 0<=x<x+rw<=w or not 0<=y<y+rh<=h:raise ValueError('Foreground rectangle outside image')
        labels[:]=cv2.GC_BGD;labels[y:y+rh,x:x+rw]=cv2.GC_PR_FGD
    if not np.any(labels==cv2.GC_FGD) and not np.any(labels==cv2.GC_PR_FGD):
        labels[h//8:7*h//8,w//8:7*w//8]=cv2.GC_PR_FGD
    background_model=np.zeros((1,65),np.float64);foreground_model=background_model.copy()
    cv2.grabCut(cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR),labels,None,background_model,foreground_model,int(iterations),cv2.GC_INIT_WITH_MASK)
    mask=np.isin(labels,[cv2.GC_FGD,cv2.GC_PR_FGD]);mask=ndimage.binary_fill_holes(mask)
    components,count=ndimage.label(mask);sizes=np.bincount(components.ravel());sizes[0]=0
    keep=np.flatnonzero(sizes>=max(4,mask.size*.0005));mask=np.isin(components,keep)
    if not mask.any():raise ValueError('Foreground segmentation produced no object')
    return mask,{'method':'GrabCut with observed border colour seeds','assumption':'image border is predominantly background',
                 'foreground_fraction':float(mask.mean()),'components':int(len(keep))}


def camera_from_view_role(mask,role,*,object_height_m=.24,distance_m=1.,fov_y=35):
    """Explicit role prior for images without recoverable common texture/parallax."""
    roles={'front':[0,-1,0],'back':[0,1,0],'left':[-1,0,0],'right':[1,0,0],
           'three_quarter':[1,-1,.15],'elevated':[0,-1,.6]}
    if role not in roles:raise ValueError('Unknown supplied view role: '+str(role))
    y,x=np.nonzero(mask)
    if len(x)<4:raise ValueError('Cannot estimate camera from an empty silhouette')
    h,w=mask.shape;pixels=float(y.max()-y.min()+1);fy=pixels/float(object_height_m)
    direction=np.array(roles[role],float);direction/=np.linalg.norm(direction)
    return camera_model({'projection':'orthographic','width':w,'height':h,'fx':fy,'fy':fy,
             'cx':float((x.min()+x.max())/2),'cy':float((y.min()+y.max())/2),
             'position':(direction*distance_m).tolist(),'target':[0,0,0],
             'calibration':'estimated_from_supplied_view_role_and_silhouette','scale_status':'assumed_object_height'})


def estimate_cameras(images,*,fov_y=50,metric_baseline_m=None,masks=None):
    """SIFT correspondence, essential pose and PnP camera recovery with degeneracy checks."""
    import cv2
    if len(images)<2:raise ValueError('Multi-view camera estimation requires two or more images')
    features=[];cameras=[];sift=cv2.SIFT_create(nfeatures=6000)
    for image in images:
        rgb=np.asarray(image)[...,:3];gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        keypoints,descriptors=sift.detectAndCompute(gray,None)
        if descriptors is None or len(keypoints)<8:raise ValueError('Insufficient image texture for automatic camera recovery')
        features.append((keypoints,descriptors))
        h,w=gray.shape;f=h/(2*math.tan(math.radians(fov_y/2)))
        cameras.append(camera_model({'width':w,'height':h,'fx':f,'fy':f,'world_to_camera':np.eye(4).tolist(),
            'calibration':'SIFT_essential_and_PnP','scale_status':'metric_from_supplied_baseline' if metric_baseline_m else 'estimated_unit_baseline'}))
    matcher=cv2.BFMatcher();base_k,base_d=features[0];tracked={};points=[];receipts=[]
    def matches(i):
        pairs=matcher.knnMatch(base_d,features[i][1],k=2)
        good=[a for pair in pairs if len(pair)==2 for a,b in [pair] if a.distance<.72*b.distance]
        if masks is not None:
            good=[a for a in good if masks[0][tuple(np.rint(base_k[a.queryIdx].pt)[::-1].astype(int))] and masks[i][tuple(np.rint(features[i][0][a.trainIdx].pt)[::-1].astype(int))]]
        return good
    for i in range(1,len(images)):
        good=matches(i)
        if len(good)<8:raise ValueError('Insufficient repeatable correspondences between image 0 and '+str(i))
        uv0=np.array([base_k[m.queryIdx].pt for m in good]);uvi=np.array([features[i][0][m.trainIdx].pt for m in good])
        c0,ci=cameras[0],cameras[i];k0=np.array([[c0['fx'],0,c0['cx']],[0,c0['fy'],c0['cy']],[0,0,1.]])
        ki=np.array([[ci['fx'],0,ci['cx']],[0,ci['fy'],ci['cy']],[0,0,1.]])
        pose=None
        if i>1:
            known=[(j,m) for j,m in enumerate(good) if m.queryIdx in tracked]
            if len(known)>=6:
                xyz=np.array([points[tracked[m.queryIdx]] for _,m in known]);uv=np.array([uvi[j] for j,_ in known])
                ok,rv,tv,inliers=cv2.solvePnPRansac(xyz,uv,ki,None,reprojectionError=3,iterationsCount=300,flags=cv2.SOLVEPNP_EPNP)
                if ok and inliers is not None and len(inliers)>=6:pose=(cv2.Rodrigues(rv)[0],tv.ravel())
        if pose is None:
            if i>1:raise ValueError('Additional camera cannot join the common gauge; acquire overlapping views')
            n0=cv2.undistortPoints(uv0[:,None],k0,None).reshape(-1,2);ni=cv2.undistortPoints(uvi[:,None],ki,None).reshape(-1,2)
            essential,mask=cv2.findEssentialMat(n0,ni,np.eye(3),method=cv2.RANSAC,prob=.999,threshold=2/max(c0['fx'],ci['fx']))
            if essential is None:raise ValueError('Essential-matrix estimation failed')
            if essential.shape[0]>3:essential=essential[:3]
            count,r,t,mask=cv2.recoverPose(essential,n0,ni,np.eye(3),mask=mask)
            if count<8:raise ValueError('Camera reconstruction is degenerate or has too little common parallax')
            t=t.ravel()*float(metric_baseline_m or 1.);pose=(r,t)
        r,t=pose;transform=np.eye(4);transform[:3,:3]=r;transform[:3,3]=t;cameras[i]['world_to_camera']=transform.tolist()
        from .reconstruction import triangulate_correspondences
        tracks=[{'id':str(m.queryIdx),'observations':[{'view_id':'a','xy':uv0[j].tolist()},{'view_id':'b','xy':uvi[j].tolist()}]} for j,m in enumerate(good)]
        triangulated=triangulate_correspondences({'a':c0,'b':cameras[i]},tracks,max_error_px=3)
        for point in triangulated['points']:
            key=int(point['id'])
            if key not in tracked:tracked[key]=len(points);points.append(point['xyz'])
        receipts.append({'view':i,'matches':len(good),'triangulated':len(triangulated['points']),'rejected':len(triangulated['rejected'])})
    if len(points)<8:raise ValueError('No stable reconstructable camera/point configuration')
    # Convert temporary computer-vision coordinates into authored metres/Z-up.
    # X remains right, camera Z-forward becomes world Y, camera Y-down becomes -Z.
    world_from_cv=np.array([[1,0,0],[0,0,1],[0,-1,0]],float)
    for cam in cameras:
        t=np.array(cam['world_to_camera']);t[:3,:3]=t[:3,:3]@world_from_cv.T;cam['world_to_camera']=t.tolist()
    world_points=np.asarray(points)@world_from_cv.T
    return {'cameras':cameras,'sparse_points':world_points,'receipts':receipts,
            'gauge':'metric_from_supplied_baseline' if metric_baseline_m else 'unit_baseline_not_metric',
            'intrinsics':'focal prior from declared FOV; not a measured lens calibration'}


def _cropped_contour_continuation(view):
    """Infer local silhouette tangents outside a cropped image, as priors.

    Border pixels are measurements only inside the frame. A local contour
    tangent supplies a continuous completion outside it without treating the
    last row as an infinitely extruded measured silhouette. A finite volume
    prior and other cameras still bound the completed surface.
    """
    mask=np.asarray(view['mask'],bool);result=[]
    for edge,axis,high in (('top',1,False),('bottom',1,True),('left',0,False),('right',0,True)):
        if not view.get('cropped_edges',{}).get(edge):continue
        rows=mask if axis==1 else mask.T;length,transverse=rows.shape
        # A few quantized scanlines do not constrain a transverse derivative:
        # its uncertainty grows rapidly outside the frame. Use a local band
        # with enough samples to resolve that slope at image-pixel precision.
        band=max(16,int(np.ceil(length*.08)));indices=np.arange(max(0,length-band),length) if high else np.arange(min(length,band))
        boundary=float(length-1 if high else 0);record={'edge':edge,'axis':axis,'boundary':boundary,'bounds':[]}
        for lower in (True,False):
            positions=[];values=[]
            for index in indices:
                occupied=np.flatnonzero(rows[index])
                if not len(occupied):continue
                value=int(occupied[0] if lower else occupied[-1])
                # A transverse boundary that itself leaves the frame has no
                # measured tangent in that direction.
                if value==0 or value==transverse-1:continue
                positions.append(float(index)-boundary);values.append(float(value))
            if len(positions)<4:continue
            positions=np.asarray(positions);values=np.asarray(values)
            slope,intercept=np.polyfit(positions,values,1)
            residual=values-(slope*positions+intercept)
            occupied=np.flatnonzero(rows[int(boundary)])
            if len(occupied):
                intercept=min(intercept,float(occupied[0])) if lower else max(intercept,float(occupied[-1]))
            record['bounds'].append({'lower':lower,'slope':float(slope),'intercept':float(intercept),
                'variance_px2':float(max(1/12,np.sum(residual*residual)/max(1,len(values)-2))),
                'sample_count':len(values),'mean_coordinate':float(positions.mean()),
                'coordinate_sum_squares':float(max(np.sum((positions-positions.mean())**2),1.))})
        if record['bounds']:result.append(record)
    return result


def visual_hull(views,bounds,*,resolution=80,depth_tolerance_m=0.,prior_back_depth_m=None,shape_prior=None,cancel=None):
    """Carve a common 3D volume with every silhouette and optional observed depth."""
    from skimage.measure import marching_cubes
    bounds=np.asarray(bounds,float)
    if bounds.shape!=(2,3) or not np.isfinite(bounds).all() or np.any(bounds[1]<=bounds[0]):raise ValueError('Visual-hull bounds must be finite increasing world bounds')
    if not 16<=int(resolution)<=256:raise ValueError('Visual-hull resolution must be between 16 and 256')
    # Tight conservative frustum bounds spend voxels on occupied object extent,
    # rather than empty margins. This uses silhouettes only, never hidden shape.
    from scipy.optimize import linprog
    aa=[];bb=[]
    for view in views:
        yy,xx=np.nonzero(view['mask'])
        if not len(xx):raise ValueError('Visual-hull silhouette is empty')
        c=view['camera'];t=np.asarray(c['world_to_camera']);r=t[:3,:3];o=t[:3,3]
        cropped=view.get('cropped_edges',{})
        # A crop in either image axis leaves an outside-image region in which
        # the object can also grow across the other axis. A global bbox slab
        # from this partial observation would incorrectly amputate shoulders.
        if any(cropped.values()):continue
        for axis,lo,hi,focal,centre,low_edge,high_edge in ((0,xx.min()-.5,xx.max()+.5,c['fx'],c['cx'],'left','right'),(1,yy.min()-.5,yy.max()+.5,c['fy'],c['cy'],'top','bottom')):
            low=(lo-centre)/focal;high=(hi-centre)/focal
            if c['projection']=='orthographic':high_row,low_row=r[axis],-r[axis];high_rhs,low_rhs=high-o[axis],o[axis]-low
            else:high_row,low_row=r[axis]-high*r[2],low*r[2]-r[axis];high_rhs,low_rhs=high*o[2]-o[axis],o[axis]-low*o[2]
            if not cropped.get(high_edge):aa.append(high_row);bb.append(high_rhs)
            if not cropped.get(low_edge):aa.append(low_row);bb.append(low_rhs)
    tight=bounds.copy()
    for axis in range(3):
        for sign,index in ((1,0),(-1,1)):
            objective=np.zeros(3);objective[axis]=sign;result=linprog(objective,A_ub=aa or None,b_ub=bb or None,bounds=list(zip(bounds[0],bounds[1])),method='highs')
            if not result.success:raise ValueError('Reference silhouettes have inconsistent calibrated bounds')
            tight[index,axis]=result.x[axis]
    bounds=tight
    extent=bounds[1]-bounds[0];spacing=float(extent.max()/(int(resolution)-2));shape=np.maximum(4,np.ceil(extent/spacing).astype(int)+3)
    origin=bounds[0]-spacing;occupancy=np.zeros(shape,dtype=bool)
    prior_tree=None;prior_volume=None
    if shape_prior is not None:
        from scipy.spatial import cKDTree
        prior_vertices=np.asarray(shape_prior['vertices'],float);prior_normals=np.asarray(shape_prior['normals'],float)
        if prior_vertices.shape!=prior_normals.shape or prior_vertices.ndim!=2 or prior_vertices.shape[1]!=3:raise ValueError('Shape prior requires matching vertex positions and outward normals')
        prior_tree=cKDTree(prior_vertices);prior_offset=float(shape_prior['max_offset_m'])
        if prior_offset<=0:raise ValueError('Shape prior outward offset must be positive')
        if shape_prior.get('faces') is not None:
            # A nearest-normal halfspace is not a solid: at open necks and sharp
            # creases it can admit distant exterior walls. Cap boundary loops
            # only in the prior, voxelize a closed interior, then offset its
            # Euclidean distance field. Retained anatomical mesh is unchanged.
            import trimesh
            pf=np.asarray(shape_prior['faces'],int);pv=prior_vertices.copy()
            edges=np.concatenate([pf[:,[0,1]],pf[:,[1,2]],pf[:,[2,0]]]);_,inverse,count=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
            boundary=edges[count[inverse]==1];caps=[]
            if len(boundary):
                components=trimesh.graph.connected_components(boundary,min_len=3)
                for component in components:
                    selected=boundary[np.isin(boundary[:,0],component)&np.isin(boundary[:,1],component)]
                    centre=len(pv);pv=np.vstack([pv,pv[np.asarray(component,int)].mean(0)])
                    caps.extend([[int(b),int(a),centre] for a,b in selected])
            closed=trimesh.Trimesh(pv,np.vstack([pf,np.asarray(caps,int).reshape(-1,3)]),process=False)
            voxel=closed.voxelized(spacing).fill();indices=np.rint((voxel.points-origin)/spacing).astype(int)
            valid=np.all((indices>=0)&(indices<shape),axis=1);indices=indices[valid];solid=np.zeros(shape,bool);solid[tuple(indices.T)]=True
            solid=ndimage.binary_fill_holes(ndimage.binary_closing(solid,iterations=1))
            prior_volume=ndimage.distance_transform_edt(~solid)*spacing<=prior_offset
    continuations=[_cropped_contour_continuation(view) for view in views]
    xy=np.indices(shape[:2]).reshape(2,-1).T
    for iz in range(shape[2]):
        if cancel and cancel():raise InterruptedError('Visual-hull reconstruction cancelled')
        xyz=np.column_stack([xy,np.full(len(xy),iz)])*spacing+origin;keep=np.ones(len(xyz),bool)
        if prior_volume is not None:keep&=prior_volume[:,:,iz].reshape(-1)
        elif prior_tree is not None:
            _,nearest=prior_tree.query(xyz);signed=np.einsum('ij,ij->i',xyz-prior_vertices[nearest],prior_normals[nearest]);keep&=signed<=prior_offset
        for view,continuation in zip(views,continuations):
            cam=view['camera'];uv,z=project_points(xyz,cam);x=np.rint(uv[:,0]).astype(int);y=np.rint(uv[:,1]).astype(int)
            valid=(x>=0)&(x<cam['width'])&(y>=0)&(y<cam['height'])&(z>cam['near_m']);mask=np.asarray(view['mask'],bool)
            projected=np.zeros(len(keep),bool);projected[valid]=mask[y[valid],x[valid]]
            edges=view.get('cropped_edges',{})
            if any(edges.values()):
                outside=(~valid)&(z>cam['near_m'])
                # A cropped observation supplies no background measurement
                # beyond that image edge. Clamping to a border pixel invents
                # an extruded silhouette and cuts off a surface that widens
                # outside the frame. Other views and the finite shape prior
                # determine this unobserved extent, including frame corners.
                unknown=outside&(((x<0)&bool(edges.get('left')))|((x>=cam['width'])&bool(edges.get('right')))|
                                 ((y<0)&bool(edges.get('top')))|((y>=cam['height'])&bool(edges.get('bottom'))))
                projected[unknown]=True
                for prior in continuation:
                    axis=prior['axis'];coordinate=uv[:,axis]-prior['boundary'];transverse=uv[:,1-axis]
                    beyond=coordinate>0 if prior['edge'] in ('bottom','right') else coordinate<0
                    for bound in prior['bounds']:
                        estimate=bound['slope']*coordinate+bound['intercept']
                        uncertainty=1.96*np.sqrt(bound['variance_px2']*(1+1/bound['sample_count']+
                            (coordinate-bound['mean_coordinate'])**2/bound['coordinate_sum_squares']))
                        within=transverse>=estimate-uncertainty if bound['lower'] else transverse<=estimate+uncertainty
                        projected[unknown&beyond]&=within[unknown&beyond]
            keep&=projected
            if view.get('depth') is not None:
                d=np.asarray(view['depth']);sampled=np.full(len(z),np.nan);sampled[valid]=d[y[valid],x[valid]];measured=np.isfinite(sampled)&(sampled>0)
                keep&=~measured|(z>=sampled-depth_tolerance_m)
                if prior_back_depth_m is not None:keep&=~measured|(z<=sampled+float(prior_back_depth_m))
        occupancy[:,:,iz]=keep.reshape(shape[:2])
    occupancy[[0,-1],:,:]=False;occupancy[:,[0,-1],:]=False;occupancy[:,:,[0,-1]]=False
    if not occupancy.any():raise ValueError('Reference silhouettes/depths have no common occupied volume')
    removed_components=0
    if shape_prior is not None and shape_prior.get('retain_main_component',True):
        components,count=ndimage.label(occupancy);sizes=np.bincount(components.ravel());sizes[0]=0;largest=int(np.argmax(sizes))
        removed_components=int(count-1);occupancy=components==largest
    vertices,faces,normals,_=marching_cubes(occupancy.astype(np.float32),level=.5,spacing=(spacing,)*3,allow_degenerate=False)
    vertices+=origin
    # Marching cubes orientation is made consistent for native normal generation.
    import trimesh
    mesh=trimesh.Trimesh(vertices=vertices,faces=faces,process=False);mesh.fix_normals()
    return {'vertices':np.asarray(mesh.vertices),'faces':np.asarray(mesh.faces),'voxel_size_m':spacing,
            'grid_shape':shape.tolist(),'occupancy':int(occupancy.sum()),'closed':bool(mesh.is_watertight),
            'method':'joint silhouette/depth carving and marching cubes',
            'shape_prior_max_offset_m':None if shape_prior is None else prior_offset,
            'shape_prior_solid_voxelized':prior_volume is not None,'removed_disconnected_prior_components':removed_components,
            'crop_continuation_prior':{'method':'local contour tangent and linear prediction uncertainty outside measured frames',
                'views':[{'id':view.get('id'),'edges':continuation} for view,continuation in zip(views,continuations) if continuation]},
            'inferred_surface':'silhouette-envelope concavities and unobserved back surfaces are priors'}


def _prepare_images(args,root):
    from .reference import _resolve,_array,_persist_array,_asset
    records=args['images'];views=[];images=[];masks=[];segmentation=[]
    for i,item in enumerate(records):
        item={'path':item} if isinstance(item,str) else copy.deepcopy(item);path=_resolve(item['path'],root)
        with Image.open(path) as image:rgba=np.asarray(image.convert('RGBA'))
        rgb=rgba[...,:3];image_id=item.get('id','view_'+str(i))
        if item.get('mask') is not None:mask=_array(item['mask'],root,image=True).astype(bool);receipt={'method':'supplied_mask'}
        else:mask,receipt=foreground_mask(rgba,rectangle=item.get('rectangle'))
        if mask.shape!=rgb.shape[:2]:raise ValueError('Input image/mask dimensions differ')
        images.append(rgb);masks.append(mask);segmentation.append(receipt)
        view={'id':image_id,'role':item.get('role','fit'),'image':_asset(path,root),'mask':mask}
        if item.get('camera'):view['camera']=camera_model(item['camera'],rgb.shape[1],rgb.shape[0])
        if item.get('view_role'):view['view_role']=item['view_role']
        views.append(view)
    if all(v.get('camera') for v in views):camera_receipt={'method':'supplied_camera_calibration'};sparse_points=None
    elif all(v.get('view_role') for v in views):
        for view,mask in zip(views,masks):view['camera']=camera_from_view_role(mask,view['view_role'],object_height_m=args.get('assumed_object_height_m',.24),distance_m=args.get('assumed_camera_distance_m',1.))
        camera_receipt={'method':'supplied_view_role_prior','assumed_object_height_m':args.get('assumed_object_height_m',.24)};sparse_points=None
    elif len(images)>1:
        camera_receipt=estimate_cameras(images,fov_y=args.get('assumed_fov_y',50),metric_baseline_m=args.get('metric_baseline_m'),masks=masks);sparse_points=camera_receipt.pop('sparse_points')
        for view,camera in zip(views,camera_receipt.pop('cameras')):view['camera']=camera
    else:
        view=views[0];mask=masks[0];view['camera']=camera_from_view_role(mask,'front',object_height_m=args.get('assumed_object_height_m',.24),distance_m=args.get('assumed_camera_distance_m',1.))
        camera_receipt={'method':'single_front_view_prior','assumed_object_height_m':args.get('assumed_object_height_m',.24)};sparse_points=None
    return views,images,masks,segmentation,camera_receipt,sparse_points


def select_image_provider(args,root):
    from .reference import _resolve
    provider=args.get('provider','auto')
    if provider not in {'auto','object','portrait'}:
        raise ValueError('Unknown raw image reconstruction provider')
    if provider!='auto':return provider
    from .reconstruction_portrait import detect_portrait
    package=Path(args['portrait_package']) if args.get('portrait_package') else Path(__file__).resolve().parents[2]/'runtime'/'models'/'portrait'
    if (package/'manifest.json').is_file():
        first=args['images'][0];first={'path':first} if isinstance(first,str) else first
        with Image.open(_resolve(first['path'],root)) as im:
            im=im.convert('RGB');im.thumbnail((960,960));probe=detect_portrait(np.asarray(im),package,segment=False,face_index=first.get('face_index'))
        if probe['detected_faces']:return 'portrait'
    return 'object'


def dispatch_images(name,args,source,root):
    from .reference import _resolve,_array,_persist_array,_asset,_write_mesh_entity,_replace_or_add
    from .reconstruction_depth import estimate_depth
    root=Path(root);start=time.perf_counter();cancel_path=args.get('cancel_path');cancel=(lambda:Path(cancel_path).exists()) if cancel_path else None
    if name=='reconstruction.from_video':
        from .video_observations import decode_video_frames
        selected=args.get('frame_indices');legacy=args.get('frames')
        if selected is not None and legacy is not None and selected!=legacy:
            raise ValueError('Conflicting frame_indices and legacy frames selections')
        if selected is None:selected=legacy
        if selected is not None and args.get('frame_count') is not None:
            raise ValueError('Select video frame_indices or frame_count, not both')
        path=_resolve(args['video'],root);out=root/'references'/'video'/hashlib.sha256(path.read_bytes()).hexdigest()[:20]
        decoded=decode_video_frames(path,frame_indices=selected,frame_count=None if selected is not None else args.get('frame_count',6),output_directory=out)
        images=[{'id':'frame_'+str(frame['index']),'path':frame['path'],'time_seconds':frame['time_seconds'],'pts':frame['pts'],'time_base':frame['time_base'],'timestamp_fraction':frame['timestamp_fraction']} for frame in decoded['frames']]
        result=dispatch_images('reconstruction.from_images',{**args,'images':images},source,root)
        result['result']['video']={**{k:v for k,v in decoded.items() if k!='frames'},'frames':[{k:v for k,v in frame.items() if k!='rgb'} for frame in decoded['frames']]};return result
    if name=='reconstruction.visual_hull':
        views=[]
        for item in args['views']:
            v=copy.deepcopy(item);v['camera']=camera_model(v['camera']);v['mask']=_array(v['mask'],root,image=True).astype(bool)
            if v.get('depth') is not None:v['depth']=_array(v['depth'],root)
            views.append(v)
        segmentation=[];camera_receipt={'method':'supplied_camera_calibration'};depth_receipts=[]
    else:
        provider=select_image_provider(args,root)
        if provider=='portrait':
            from .reconstruction_portrait import reconstruct_portrait
            return reconstruct_portrait(args,source,root)
        views,images,masks,segmentation,camera_receipt,points=_prepare_images(args,root);depth_receipts=[]
        if len(views)==1 or args.get('monocular_depth',False):
            for view in views:
                camera=view['camera'];distance=float(np.asarray(camera['world_to_camera'])[2,3]);height=float(args.get('assumed_object_height_m',.24))
                near=max(.001,distance-height*.45);far=distance+height*.45
                estimate=estimate_depth({'image':view['image']['path'],'assumed_depth_range_m':args.get('assumed_depth_range_m',[near,far]),'model_package':args.get('model_package'),'input_size':args.get('depth_input_size',518)},root)
                view['depth']=_array(estimate['depth'],root);depth_receipts.append(estimate)
        if 'bounds' not in args:
            if points is not None:
                low,high=np.percentile(points,[2,98],axis=0);margin=np.maximum((high-low)*.3,.01);args['bounds']=[(low-margin).tolist(),(high+margin).tolist()]
            else:
                height=float(args.get('assumed_object_height_m',.24));args['bounds']=[[-height*.65,-height*.65,-height*.55],[height*.65,height*.65,height*.55]]
    training=[v for v in views if v.get('role','fit')!='heldout']
    if not training:raise ValueError('Reconstruction needs training views')
    mesh=visual_hull(training,args['bounds'],resolution=args.get('resolution',80),depth_tolerance_m=args.get('depth_tolerance_m',0),prior_back_depth_m=args.get('prior_back_depth_m'),cancel=cancel)
    provenance={k:v for k,v in mesh.items() if k not in {'vertices','faces'}}
    provenance.update(camera=camera_receipt,segmentation=segmentation,depth_producers=depth_receipts,
        shape_evidence='joint visible observations; unobserved volume inferred',input_images=[v.get('image') for v in views],
        independent_editable_3d=True,metric_scale=all(v['camera']['scale_status'].startswith('metric') for v in views))
    entity=_write_mesh_entity(mesh['vertices'],mesh['faces'],root,args.get('entity_id','reconstructed_object'),material=args.get('material','default'),provenance=provenance)
    proposal=_replace_or_add(source,entity,args);reports=[];normalized_views=[]
    for view in views:
        rendered=rasterize_mesh(mesh['vertices'],mesh['faces'],view['camera']);reports.append({'id':view['id'],'role':view.get('role','fit'),'silhouette':silhouette_metrics(rendered['mask'],view['mask'])})
        normalized={k:v for k,v in view.items() if k not in {'mask','depth'}};normalized['mask']=_persist_array(view['mask'],root,view['id']+'-mask')
        if view.get('depth') is not None:normalized['depth']=_persist_array(view['depth'],root,view['id']+'-depth')
        normalized_views.append(normalized)
    proposal['reference_pipeline']={'schema':'imaginery.reference.v1','targets':[entity['id']],'views':normalized_views,
        'criteria':copy.deepcopy(args.get('criteria',{})),'assumptions':[camera_receipt],'fit_options':{}}
    refs={r['id']:r for r in proposal.get('references',[]) if 'id' in r}
    for view in views:
        if view.get('image'):refs['reconstruction-'+view['id']]={'id':'reconstruction-'+view['id'],**view['image']}
    proposal['references']=list(refs.values())
    return {'source':proposal,'result':{'entity_id':entity['id'],'vertices':len(mesh['vertices']),'triangles':len(mesh['faces']),
            'closed':mesh['closed'],'views':reports,'provenance':provenance,'elapsed_seconds':time.perf_counter()-start,
            'goal_status':'candidate_requires_declared_fidelity_evaluation'}}

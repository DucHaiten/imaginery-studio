"""Occlusion-aware, semantic-consistent multi-view appearance on native geometry.

All cameras see the complete assembled target. Source-view charts blend the
same world surface samples, so chart boundaries do not independently choose
unrelated face, hair or garment pixels. Hidden samples remain explicit priors.
"""
from __future__ import annotations
import hashlib
from pathlib import Path
import numpy as np
from PIL import Image
from scipy import ndimage
from .reconstruction import project_points,rasterize_mesh


def _bilinear(image,xy):
    h,w=image.shape[:2];x=np.clip(xy[:,0],0,w-1);y=np.clip(xy[:,1],0,h-1)
    x0=x.astype(int);y0=y.astype(int);x1=np.minimum(x0+1,w-1);y1=np.minimum(y0+1,h-1)
    a=(x-x0)[:,None];b=(y-y0)[:,None];im=np.asarray(image,float)
    return im[y0,x0]*(1-a)*(1-b)+im[y0,x1]*a*(1-b)+im[y1,x0]*(1-a)*b+im[y1,x1]*a*b


def appearance_context(parts,views,images,categories):
    import trimesh
    vertices=[];faces=[];offset=0
    for part in parts.values():
        v=np.asarray(part['vertices']);f=np.asarray(part['faces']);vertices.append(v);faces.append(f+offset);offset+=len(v)
    vertices=np.concatenate(vertices);faces=np.concatenate(faces);mesh=trimesh.Trimesh(vertices,faces,process=False)
    context={'views':views,'images':images,'categories':[np.asarray(x).squeeze() for x in categories],'renders':[],
             'foreground_distance':[],'category_distance':{},'gains':np.ones((len(views),6,3)),
             'visibility_tolerance_m':max(.0015,2.2/max(v['camera']['fx'] for v in views))}
    for view in views:
        context['renders'].append(rasterize_mesh(vertices,faces,view['camera']))
        context['foreground_distance'].append(ndimage.distance_transform_edt(view['mask']))
    # Match low-frequency exposure only on common, visible, same-class samples.
    # The first view fixes the gauge; absent overlap leaves unit gain.
    step=max(1,len(faces)//12000);centres=vertices[faces[::step]].mean(1);normals=np.asarray(mesh.face_normals)[::step]
    observations=[observe(centres,normals,context,i,None,apply_gain=False) for i in range(len(views))]
    constraints={c:[] for c in range(1,6)}
    for i in range(len(views)):
        ci,wi,li=observations[i]
        for j in range(i+1,len(views)):
            cj,wj,lj=observations[j]
            for label in range(1,6):
                valid=(wi>.03)&(wj>.03)&(li==label)&(lj==label)&(ci.min(1)>12)&(cj.min(1)>12)&(ci.max(1)<245)&(cj.max(1)<245)
                if valid.sum()<24:continue
                ratio=np.median(np.log((cj[valid]+1)/(ci[valid]+1)),axis=0)
                constraints[label].append((i,j,ratio,int(valid.sum())))
    receipts=[]
    for label,rows in constraints.items():
        if not rows:continue
        matrix=[];values=[]
        for i,j,ratio,count in rows:
            row=np.zeros(len(views));row[i]=1;row[j]=-1;matrix.append(row);values.append(ratio)
        matrix.extend(np.eye(len(views))*.08);values.extend(np.zeros((len(views),3)))
        anchor=np.zeros(len(views));anchor[0]=10;matrix.append(anchor);values.append(np.zeros(3))
        log_gain=np.linalg.lstsq(np.asarray(matrix),np.asarray(values),rcond=None)[0]
        context['gains'][:,label]=np.exp(np.clip(log_gain,np.log(.85),np.log(1.18)))
        receipts.append({'label':label,'overlap_pairs':[{'a':i,'b':j,'samples':n} for i,j,_,n in rows]})
    context['gain_receipt']={'method':'bounded common-surface same-class exposure matching','range':[.85,1.18],
                              'gains':context['gains'].tolist(),'overlaps':receipts}
    return context


def observe(points,normals,context,index,allowed_labels,*,apply_gain=True):
    view=context['views'][index];camera=view['camera'];image=context['images'][index];labels=context['categories'][index]
    xy,z=project_points(points,camera);x,y=np.rint(xy).astype(int).T;h,w=image.shape[:2]
    valid=(x>=0)&(x<w)&(y>=0)&(y<h)&(z>camera['near_m']);x=np.clip(x,0,w-1);y=np.clip(y,0,h-1)
    category=labels[y,x].astype(int);foreground=view['mask'][y,x]
    facing=np.maximum(0,np.asarray(normals)@(-np.asarray(camera['world_to_camera'])[2,:3]))
    depth=context['renders'][index]['depth'][y,x];difference=np.abs(depth-z)
    tolerance=context['visibility_tolerance_m'];visibility=difference<tolerance
    feather=np.clip(context['foreground_distance'][index][y,x]/5,0,1)
    # Crop borders have no observed continuation. Their pixels participate with
    # reduced confidence rather than being stretched over unobserved surfaces.
    border=np.minimum.reduce([xy[:,0]+1,w-xy[:,0],xy[:,1]+1,h-xy[:,1]])
    feather*=np.clip(border/5,0,1)
    weights=facing**4*feather*np.exp(-np.minimum(difference/tolerance,20)**2)
    weights*=valid&foreground&visibility
    sample_xy=xy.copy()
    if allowed_labels is not None:
        key=(index,tuple(allowed_labels))
        if key not in context['category_distance']:
            mask=np.isin(labels,allowed_labels)&view['mask']
            distance,nearest=ndimage.distance_transform_edt(~mask,return_indices=True)
            context['category_distance'][key]=(distance,nearest,mask.any())
        distance,nearest,present=context['category_distance'][key];error=distance[y,x]
        weights*=np.clip(1-error/3,0,1) if present else 0
        boundary=(error>0)&(error<3)
        sample_xy[boundary,0]=nearest[1,y[boundary],x[boundary]];sample_xy[boundary,1]=nearest[0,y[boundary],x[boundary]]
        category[boundary]=labels[nearest[0,y[boundary],x[boundary]],nearest[1,y[boundary],x[boundary]]]
    if view.get('role')=='heldout':weights[:]=0
    color=_bilinear(image,sample_xy)
    if apply_gain:color*=context['gains'][index,np.clip(category,0,5)]
    return color,weights,category


def fuse_samples(points,normals,context,allowed_labels,default_color):
    sums=np.zeros((len(points),3));total=np.zeros(len(points));strongest=np.zeros(len(points));dominant=np.zeros((len(points),3))
    observations=[]
    for index in range(len(context['views'])):
        color,weight,_=observe(points,normals,context,index,allowed_labels)
        take=weight>strongest;strongest[take]=weight[take];dominant[take]=color[take];observations.append((color,weight))
    for color,weight in observations:
        # Suppress mismatched detail from an oblique chart while feathering
        # consistent colors. This preserves eyes/lips instead of ghosting them.
        agreement=np.exp(-np.mean((color-dominant)**2,axis=1)/(45*45))
        weight*=agreement;sums+=color*weight[:,None];total+=weight
    result=np.tile(np.asarray(default_color,float),(len(points),1));valid=total>1e-10;result[valid]=sums[valid]/total[valid,None]
    return np.clip(result,0,255),valid


def fused_projective_texture(vertices,faces,views,images,root,label,*,context,allowed_labels,default_color,normals_override=None):
    """Bake separate surface charts, so an occluder can never own another face's UV.

    Projected-view charts alias different surface layers when a triangle is only
    partly visible. Here every triangle gets a disjoint padded chart and every
    texel is evaluated on that triangle in world space against the assembled
    target's z-buffers. Hidden geometry never borrows a visible neighbor's chart.
    """
    import trimesh
    from .reference import _asset
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    mesh=trimesh.Trimesh(vertices,faces,process=False)
    vertex_normals=np.asarray(mesh.vertex_normals) if normals_override is None else np.asarray(normals_override)
    triangles=vertices[faces];centres=triangles.mean(1)
    edge_pairs=((0,1,2),(1,2,0),(2,0,1))
    lengths=np.stack([np.linalg.norm(triangles[:,b]-triangles[:,a],axis=1) for a,b,_ in edge_pairs],axis=1)
    longest=np.argmax(lengths,axis=1)
    order=np.asarray(edge_pairs,int)[longest]
    ordered=triangles[np.arange(len(faces))[:,None],order]
    ab=ordered[:,1]-ordered[:,0];ac=ordered[:,2]-ordered[:,0]
    base=np.maximum(np.linalg.norm(ab,axis=1),1e-12)
    across=np.einsum('ij,ij->i',ab,ac)/base
    altitude=np.sqrt(np.maximum(np.einsum('ij,ij->i',ac,ac)-across*across,0))
    density=np.zeros(len(faces))
    for view in views:
        if view.get('role')=='heldout':continue
        camera=view['camera'];_,depth=project_points(centres,camera)
        pixels=max(camera['fx'],camera['fy'])
        if camera['projection']=='perspective':pixels=pixels/np.maximum(depth,camera['near_m'])
        density=np.maximum(density,pixels)
    # Match the best source sampling density and retain several texels even for
    # small triangles. The cap bounds individual chart cost, not scene coverage.
    density=np.minimum(np.maximum(density,6/base),128/base)
    width=base*density;cx=across*density;height=np.maximum(altitude*density,1.)
    padding=3
    sizes=np.column_stack([np.ceil(width).astype(int)+2*padding+1,np.ceil(height).astype(int)+2*padding+1])
    total=int(np.prod(sizes,axis=1).sum())
    atlas_width=2**int(np.ceil(np.log2(max(128,int(np.sqrt(total)*1.15),int(sizes[:,0].max())))))
    placements=np.zeros((len(faces),2),int);x=y=row_height=0
    for face_index in np.argsort(-sizes[:,1],kind='stable'):
        w,h=map(int,sizes[face_index])
        if x+w>atlas_width:y+=row_height;x=0;row_height=0
        placements[face_index]=[x,y];x+=w;row_height=max(row_height,h)
    atlas_height=max(1,y+row_height)
    canvas=np.empty((atlas_height,atlas_width,3),np.uint8);canvas[:]=default_color
    observed_faces=np.zeros(len(faces),bool);fused_count=prior_count=0
    # Batches amortize visibility projection without allocating a whole atlas's
    # world-position and per-view observations at once.
    batch=[];batch_pixels=0
    def bake(rows):
        nonlocal fused_count,prior_count
        point_blocks=[];normal_blocks=[];address_blocks=[];inside_blocks=[];face_blocks=[]
        for face_index in rows:
            w,h=map(int,sizes[face_index]);yy,xx=np.mgrid[:h,:w]
            xx=xx.ravel()-padding;yy=yy.ravel()-padding
            c=yy/height[face_index];b=(xx-c*cx[face_index])/width[face_index]
            bary=np.column_stack([1-b-c,b,c]);inside=(bary>=-1e-9).all(1)
            # Extrude the same surface's edge texels into its own gutter. These
            # padding samples are not counted as observed surface coverage.
            bary=np.maximum(bary,0);bary/=bary.sum(1)[:,None]
            ids=faces[face_index][order[face_index]]
            point_blocks.append(bary@vertices[ids])
            normals=bary@vertex_normals[ids];normals/=np.maximum(np.linalg.norm(normals,axis=1)[:,None],1e-12)
            normal_blocks.append(normals)
            px,py=placements[face_index]
            address_blocks.append(np.column_stack([xx+padding+px,yy+padding+py]).astype(int))
            inside_blocks.append(inside);face_blocks.append(np.full(len(xx),face_index,int))
        points=np.concatenate(point_blocks);normals=np.concatenate(normal_blocks)
        colors,observed=fuse_samples(points,normals,context,allowed_labels,default_color)
        addresses=np.concatenate(address_blocks);inside=np.concatenate(inside_blocks);face_ids=np.concatenate(face_blocks)
        canvas[addresses[:,1],addresses[:,0]]=np.rint(colors).astype(np.uint8)
        observed_faces[np.unique(face_ids[observed&inside])]=True
        fused_count+=int(np.count_nonzero(observed&inside));prior_count+=int(np.count_nonzero(~observed&inside))
    for face_index,(w,h) in enumerate(sizes):
        batch.append(face_index);batch_pixels+=int(w*h)
        if batch_pixels>=65536:bake(batch);batch=[];batch_pixels=0
    if batch:bake(batch)
    uv=np.zeros((len(faces),3,2),float)
    chart_corners=np.stack([np.zeros((len(faces),2)),np.column_stack([width,np.zeros(len(faces))]),np.column_stack([cx,height])],axis=1)
    chart_corners+=placements[:,None,:]+padding+.5
    chart_corners/=np.array([atlas_width,atlas_height])
    uv[np.arange(len(faces))[:,None],order]=chart_corners
    output_v=triangles.reshape(-1,3);output_n=vertex_normals[faces].reshape(-1,3)
    output_f=np.arange(len(output_v),dtype=int).reshape(-1,3)
    original_first={}
    for output_index,original in enumerate(faces.ravel()):original_first.setdefault(int(original),output_index)
    folder=Path(root)/'textures'/'reference';folder.mkdir(parents=True,exist_ok=True)
    content=hashlib.sha256(canvas.tobytes()).hexdigest();path=folder/(label+'-'+content[:20]+'.png')
    if not path.exists():Image.fromarray(canvas).save(path)
    return {'vertices':output_v,'faces':output_f,'uv':uv.reshape(-1,2),'normals':output_n,
            'texture':_asset(path,root),'original_first':original_first,
            'appearance':{'method':'disjoint surface charts, complete-target occlusion and world-surface multi-view baking',
                          'textured_triangles':int(observed_faces.sum()),'unobserved_triangles':int((~observed_faces).sum()),
                          'observed_chart_samples':fused_count,'prior_chart_samples':prior_count,'gain_matching':context['gain_receipt'],
                          'allowed_semantic_labels':list(allowed_labels),'captured_illumination':True,'texture_border_padding_px':padding,
                          'chart_count':len(faces),'chart_dimensions':[atlas_width,atlas_height],
                          'occluded_neighbor_chart_reuse':False,'heldout_images_used_for_texture':False}}

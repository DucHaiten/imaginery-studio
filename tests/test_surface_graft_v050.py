import numpy as np
import pytest
import trimesh

from imaginery.reconstruction import camera_model,fit_mesh_multiview,project_points
from imaginery.reconstruction_surface import boundary_loops,graft_projected_surface,nonadjacent_intersections


def test_deformation_cannot_fold_a_surface_through_a_disconnected_layer():
    vertices=np.array([[-.4,-.4,1],[-.4,.4,1],[.4,0,1],
                       [-.3,-.6,1.15],[-.3,.6,1.15],[.6,0,1.15],
                       [1.2,-.4,1],[1.2,.4,1],[2,0,1]],float)
    faces=np.array([[0,1,2],[3,4,5],[6,7,8]])
    camera=camera_model({'projection':'orthographic','width':256,'height':256,
        'fx':60,'fy':60,'cx':128,'cy':128,
        'world_to_camera':[[1,0,0,0],[0,0,1,0],[0,-1,0,3],[0,0,0,1]]})
    target=vertices.copy();target[0,2]=1.45;target[6:,2]+=.3
    xy,_=project_points(target,camera)
    view={'id':'measurement','camera':camera,'landmarks':[{'vertex':i,'xy':p.tolist()} for i,p in enumerate(xy)]}
    assert len(nonadjacent_intersections(target,faces))>0
    result=fit_mesh_multiview(vertices,faces,[view],iterations=10,rigidity=.001,
        prior_weight=.000001,protected_vertices=[1,2,3,4,5],prevent_self_intersection=True)
    assert len(nonadjacent_intersections(result['vertices'],faces))==0
    assert any(x['collision_damped_vertices'] for x in result['history'])
    assert np.max(np.abs(result['vertices'][6:]-target[6:]))<.001
    # The target that would penetrate a real layer retains a measured residual.
    assert result['vertices'][0,2]<target[0,2]-.1


@pytest.mark.parametrize('shape',['ellipsoid','box'])
def test_surface_graft_closes_the_actual_seam_and_preserves_detail(shape):
    n=13;xx,zz=np.meshgrid(np.linspace(-.07,.07,n),np.linspace(-.085,.085,n))
    yy=-.11-.035*np.exp(-(xx*xx+zz*zz)/.0015)
    detail=np.column_stack([xx.ravel(),yy.ravel(),zz.ravel()]);faces=[]
    for j in range(n-1):
        for i in range(n-1):
            k=j*n+i;faces.extend([[k,k+1,k+n],[k+1,k+n+1,k+n]])
    faces=np.asarray(faces);rim=boundary_loops(faces)[0]
    if shape=='ellipsoid':
        envelope=trimesh.creation.icosphere(subdivisions=3);envelope.vertices*=np.array([.18,.13,.2])
    else:
        envelope=trimesh.creation.box(extents=[.36,.26,.4])
        ev,ef=trimesh.remesh.subdivide_to_size(envelope.vertices,envelope.faces,max_edge=.025)
        envelope=trimesh.Trimesh(ev,ef,process=True)
    camera=camera_model({'projection':'orthographic','width':192,'height':192,
        'position':[0,-1,0],'target':[0,0,0],'fx':400,'fy':400})
    v,f,receipt=graft_projected_surface(envelope.vertices,envelope.faces,detail,faces,
        np.arange(len(detail)),camera,detail_scale_m=.16,detail_boundary_controls=rim)
    result=trimesh.Trimesh(v,f,process=True)
    assert result.is_watertight and result.is_winding_consistent
    assert len(nonadjacent_intersections(result.vertices,result.faces))==0
    assert np.array_equal(v[:len(detail)],detail)
    assert receipt['added_open_boundaries']==0 and receipt['overlapping_face_backing'] is False
    assert len(result.split(only_watertight=False))==1


def test_nonplanar_graft_rim_keeps_recessed_support_below_its_shallow_edge():
    n=13;xx,zz=np.meshgrid(np.linspace(-.07,.07,n),np.linspace(-.085,.085,n))
    detail=np.column_stack([xx.ravel(),(.3*zz-.11).ravel(),zz.ravel()]);faces=[]
    for j in range(n-1):
        for i in range(n-1):
            k=j*n+i;faces.extend([[k,k+1,k+n],[k+1,k+n+1,k+n]])
    faces=np.asarray(faces);rim=boundary_loops(faces)[0]
    # A stepped solid has a recessed lower support behind the shallow lower
    # edge of a tilted detail patch. Its upper edge is substantially deeper.
    profile=np.array([[-.13,.2],[.13,.2],[.13,-.2],[-.08,-.2],[-.08,-.09],[-.13,-.09]])
    triangles=np.array([[0,1,2],[0,2,4],[2,3,4],[0,4,5]])
    envelope=trimesh.creation.extrude_triangulation(profile,triangles,.36)
    envelope.vertices=envelope.vertices[:,[2,0,1]];envelope.vertices[:,0]-=.18
    envelope.fix_normals()
    for _ in range(4):envelope=envelope.subdivide()
    ev,ef=np.asarray(envelope.vertices),np.asarray(envelope.faces);centres=ev[ef].mean(1)
    support=np.all(np.abs(ev[ef][:,:,1]+.08)<1e-8,axis=1)&(abs(centres[:,0])<.06)&(centres[:,2]>-.105)
    assert support.sum()>0
    camera=camera_model({'projection':'orthographic','width':192,'height':192,
        'position':[0,-1,0],'target':[0,0,0],'fx':400,'fy':400})
    v,f,_=graft_projected_surface(ev,ef,detail,faces,np.arange(len(detail)),camera,
        detail_scale_m=.16,detail_boundary_controls=rim)
    delivered={tuple(sorted(face)) for face in f}
    assert all(tuple(sorted(face+len(detail))) in delivered for face in ef[support])
    assert trimesh.Trimesh(v,f,process=True).is_watertight


@pytest.mark.parametrize('scale',[.003,.3,30.])
def test_vectorized_collision_predicate_agrees_with_independent_native_geometry(scale):
    from imaginery.reconstruction_surface import _nonadjacent_intersections_fcl
    generator=np.random.default_rng(3945112)
    triangles=generator.normal(size=(48,3,3))*scale
    triangles[:8,:,2]=0  # Independent coplanar overlaps and separations too.
    vertices=triangles.reshape(-1,3);faces=np.arange(len(vertices)).reshape(-1,3)
    measured=nonadjacent_intersections(vertices,faces)
    native=_nonadjacent_intersections_fcl(vertices,faces)
    assert len(native)>0 and np.array_equal(measured,native)


def test_swept_collision_bounds_cover_independently_damped_vertex_steps():
    from imaginery.reconstruction_surface import nonadjacent_collision_candidates,_nonadjacent_intersections_fcl
    rng=np.random.default_rng(634277);vertices=rng.normal(size=(72,3))*.2
    faces=np.arange(72).reshape(-1,3);delta=rng.normal(size=vertices.shape)*.15
    candidates=nonadjacent_collision_candidates(vertices,faces,end_vertices=vertices+delta)
    for _ in range(4):
        current=vertices+delta*rng.uniform(0,1,(len(vertices),1))
        measured=nonadjacent_intersections(current,faces,_candidates=candidates)
        native=_nonadjacent_intersections_fcl(current,faces)
        assert np.array_equal(measured,native)


def test_shared_vertex_does_not_exempt_a_crossing_triangle_fan():
    from imaginery.reconstruction_surface import surface_self_intersections
    vertices=np.array([[0,0,0],[1,0,0],[0,1,0],[.3,.2,-1],[.3,.2,1],[-1,0,0],[0,-1,0]],float)
    faces=np.array([[0,1,2],[0,3,4],[0,5,6]])
    assert np.array_equal(surface_self_intersections(vertices,faces),[[0,1]])
    # A legitimate shared edge may form a sharp dihedral, but a coplanar fold
    # on the same side of that edge overlaps in positive area.
    folded=np.array([[0,0,0],[1,0,0],[.2,1,0],[.8,.5,0],[.8,0,1]],float)
    assert np.array_equal(surface_self_intersections(folded,[[0,1,2],[1,0,3]]),[[0,1]])
    assert len(surface_self_intersections(folded,[[0,1,2],[1,0,4]]))==0


def test_semantic_partition_keeps_small_observed_parts_instead_of_opening_holes():
    from imaginery.reconstruction import rasterize_mesh
    from imaginery.reconstruction_portrait import _semantic_hull_parts
    vertices=np.array([[-.4,-.4,1],[-.4,.4,1],[.4,.4,1],[.4,-.4,1]])
    faces=np.array([[0,1,2],[0,2,3]])
    camera=camera_model({'projection':'orthographic','width':128,'height':128,'fx':120,'fy':120,
        'cx':64,'cy':64,'world_to_camera':np.eye(4).tolist()})
    measured=rasterize_mesh(vertices,faces,camera)
    labels=np.where(measured['face_ids']==0,3,5)
    view={'id':'semantic_observation','role':'fit','camera':camera,'mask':measured['mask']}
    parts=_semantic_hull_parts({'vertices':vertices,'faces':faces},[view],[labels],1.,-5.)
    assert set(parts)=={'skin_envelope','accessories'}
    assert sum(len(p['faces']) for p in parts.values())==len(faces)


@pytest.mark.parametrize('widens',[False,True])
def test_cropped_observation_continuation_keeps_measured_contour_direction(widens):
    from imaginery.reconstruction import rasterize_mesh
    from imaginery.reconstruction_images import visual_hull
    truth=trimesh.creation.cone(radius=.9,height=3,sections=64)
    truth.vertices[:,2]=2-truth.vertices[:,2] if widens else truth.vertices[:,2]-1
    truth.fix_normals()
    cropped=camera_model({'projection':'orthographic','width':100,'height':100,
        'position':[0,-5,0],'target':[0,0,0],'fx':55,'fy':55,'cx':50,'cy':50})
    complete=camera_model({'projection':'orthographic','width':180,'height':180,
        'position':[5,0,.5],'target':[0,0,.5],'fx':50,'fy':50,'cx':90,'cy':90})
    views=[{'id':'partial_front','camera':cropped,
            'mask':rasterize_mesh(truth.vertices,truth.faces,cropped)['mask'],'cropped_edges':{'top':True}},
           {'id':'complete_profile','camera':complete,
            'mask':rasterize_mesh(truth.vertices,truth.faces,complete)['mask']}]
    prior=trimesh.creation.box(extents=[2,2,3.2]);prior.vertices[:,2]+=.5
    result=visual_hull(views,[[-1,-1,-1.1],[1,1,2.1]],resolution=72,
        shape_prior={'vertices':prior.vertices,'faces':prior.faces,'normals':prior.vertex_normals,'max_offset_m':.03})
    upper=result['vertices'][result['vertices'][:,2]>1.7]
    # Independent analytical cones continue their observed widening or taper.
    # The box prior provides finite bounds, not their unseen transverse shape.
    extent=np.max(np.abs(upper[:,0]))
    if widens:assert .8<extent<1.
    else:assert extent<.2


def test_portrait_mask_does_not_frame_disconnected_background_specks_as_subject():
    from imaginery.reconstruction_portrait import portrait_foreground_mask
    rgb=np.full((96,128,3),210,np.uint8);rgb[12:88,40:88]=[165,110,85]
    rgb[0,127]=[165,110,85]
    categories=np.zeros((96,128),np.uint8);categories[12:88,40:88]=3;categories[0,127]=3
    mask=portrait_foreground_mask(rgb,categories)
    assert mask[30:80,45:80].all() and not mask[0,127]
    yy,xx=np.nonzero(mask)
    assert (xx.min(),yy.min(),xx.max(),yy.max())==(40,12,87,87)


def test_semantic_envelope_uses_anatomy_for_skin_and_observations_for_extensions():
    from imaginery.reconstruction_surface import blend_surface_envelopes
    prior=trimesh.creation.icosphere(subdivisions=2,radius=.06)
    observed=trimesh.creation.icosphere(subdivisions=3,radius=.1)
    extension=(observed.vertices[:,2]>.02).astype(float)
    v,f,receipt=blend_surface_envelopes(prior.vertices,prior.faces,observed.vertices,observed.faces,
        extension,voxel_size_m=.003)
    mesh=trimesh.Trimesh(v,f,process=False)
    # The upper extension follows the observed outer extent; the lower skin
    # follows the smaller anatomical support, with one closed intervening shell.
    assert abs(v[:,2].max()-.1)<.009 and abs(v[:,2].min()+.06)<.009
    assert mesh.is_watertight and mesh.is_winding_consistent
    assert len(mesh.split(only_watertight=False))==1
    assert len(nonadjacent_intersections(v,f))==0
    assert receipt['hidden_skin_surface']=='anatomical prior, not measured image depth'


def test_shared_profile_framing_accounts_for_anatomical_coordinate_origin():
    from imaginery.reconstruction_portrait import _shared_silhouette_framing
    vertices=np.array([[-.1,-.04,-.1],[.1,.12,.1],[-.1,.12,-.1],[.1,-.04,.1]])
    camera=camera_model({'projection':'orthographic','width':200,'height':160,
        'position':[1,0,0],'target':[0,0,0],'fx':500,'fy':500,'cx':100,'cy':80})
    mask=np.zeros((160,200),bool);mask[20:121,50:131]=True
    fitted=_shared_silhouette_framing(camera,mask,vertices,.2,.1)
    xy,_=project_points(vertices,fitted)
    assert abs((xy[:,0].min()+xy[:,0].max())/2-90)<1e-9
    shifted=vertices+np.array([0,.15,0])
    shifted_camera=_shared_silhouette_framing(dict(camera),mask,shifted,.2,.1)
    assert np.allclose(project_points(shifted,shifted_camera)[0],xy)


def test_uncropped_training_bust_determines_its_lower_anatomical_extent():
    from imaginery.reconstruction_portrait import _observed_bust_extent
    camera=camera_model({'projection':'orthographic','width':640,'height':480,
        'position':[0,-1,0],'target':[0,0,0],'fx':1000,'fy':1000,'cx':320,'cy':150})
    vertices=np.zeros((468,3));vertices[152,2]=-.08;anchors=np.arange(468)
    mask=np.zeros((480,640),bool);mask[20:431,200:440]=True
    view={'camera':camera,'mask':mask,'cropped_edges':{'bottom':False}}
    assert abs(_observed_bust_extent(view,vertices,anchors,.15)-.2/.15)<1e-9
    view['cropped_edges']['bottom']=True
    assert _observed_bust_extent(view,vertices,anchors,.15) is None


def test_eye_surface_stays_behind_lids_as_the_aperture_closes():
    from imaginery.reconstruction_portrait import _eyeball_behind_rim
    apices=[]
    for opening in [.008,.004,.0002]:
        rim=np.array([[-.014,-.02,0],[.014,-.02,0],[0,-.02,opening/2],[0,-.02,-opening/2]])
        centre,radius,clearance=_eyeball_behind_rim(rim)
        distance=np.sum((rim[:,[0,2]]-centre[[0,2]])**2,axis=1)
        front=centre[1]-np.sqrt(np.maximum(radius*radius-distance,0))
        assert np.all(front>=rim[:,1]+clearance-1e-12)
        apices.append(centre[1]-radius)
    assert apices[0]<apices[1]<apices[2]
    assert apices[-1]>=-.02


def test_template_lid_correspondence_brackets_the_anatomical_eye_joint():
    from imaginery.reconstruction_portrait import load_anatomy
    anatomy=load_anatomy();vertices=anatomy['vertices'];anchors=anatomy['landmark_vertices']
    for region,upper,lower in zip(anatomy['eye_regions'],[159,386],[145,374]):
        # The upper lid belongs above the actual globe joint, the lower lid
        # below it. The previous nearest-face mapping put both below the joint.
        assert vertices[anchors[upper],2]>region['centre'][2]
        assert vertices[anchors[lower],2]<region['centre'][2]
        assert not np.isin(anchors,region['interior_vertices']).any()

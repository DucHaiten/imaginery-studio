"""Actual surface/material regressions from the first four-view v0.5.1 candidate."""
import copy
import numpy as np
import pytest
import trimesh
from PIL import Image
from scipy.spatial.transform import Rotation

from imaginery.reconstruction_portrait import (
    load_anatomy, _open_fitted_eyes, _regularize_semantic_faces, _refine_outer_surface,
)
from imaginery.reconstruction_surface import boundary_loops, clip_closed_surface, surface_self_intersections, observed_surface_crop_plane
from imaginery.reconstruction import camera_model, rasterize_mesh
from imaginery.reconstruction_appearance import _class_bilinear
from imaginery.portrait_detail import portrait_frame, add_material_detail_maps


@pytest.mark.parametrize('size,angles',[(.123,[0,0,0]),(.19,[23,-31,17])])
def test_current_template_socket_bags_become_true_spherical_lid_apertures(size,angles):
    anatomy=load_anatomy(face_height_m=size)
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix()
    translation=np.array([.21,-.34,.11])
    fitted=anatomy['vertices']@rotation.T+translation
    frame=portrait_frame(anatomy,anatomy['vertices'])
    v,f,eyes,added,receipt=_open_fitted_eyes(fitted,anatomy['faces'],anatomy,fitted,frame['front']@rotation.T)
    assert np.array_equal(v[:len(fitted)],fitted)
    delivered={tuple(sorted(face)) for face in f}
    assert any(tuple(sorted(face)) not in delivered for region in anatomy['eye_regions'] for face in region['faces'])
    assert len(boundary_loops(f))==len(boundary_loops(anatomy['faces']))+2
    assert trimesh.Trimesh(v,f,process=False).is_winding_consistent
    assert len(surface_self_intersections(v.astype(np.float32),f))==0
    for eye in eyes:
        inner=v[eye['inner_lid_vertices']]
        gap=np.linalg.norm(inner-eye['centre'],axis=1)-eye['radius']
        assert np.max(abs(gap-eye['radius']*2e-5))<1e-10
        rim=fitted[eye['rim_vertices']]
        assert np.min(np.linalg.norm(rim-eye['centre'],axis=1)-eye['radius'])>0
    assert receipt['true_eye_apertures']==2 and len(added)>0


@pytest.mark.parametrize('size,angles',[(.123,[0,0,0]),(.19,[23,-31,17])])
def test_refinement_preserves_protected_anatomical_faces_not_only_positions(size,angles):
    anatomy=load_anatomy(face_height_m=size)
    vertices=anatomy['vertices']*np.array([1.,4.,1.])
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix()
    vertices=vertices@rotation.T
    socket=np.concatenate([region['faces'] for region in anatomy['eye_regions']])
    protected=np.unique(socket)
    v,f,receipt=_refine_outer_surface(vertices,anatomy['faces'],protected,size,relax_surface=False)
    delivered={tuple(sorted(face)) for face in f}
    assert all(tuple(sorted(face)) in delivered for face in socket)
    assert np.array_equal(v[protected],vertices[protected])
    assert len(f)>len(anatomy['faces'])
    assert receipt['protected_patch_topology_preserved'] is True


@pytest.mark.parametrize('scale,angles',[(.08,[0,0,0]),(.27,[37,12,-41])])
def test_camera_crop_preserves_indices_and_caps_real_concave_outline(scale,angles):
    outline=np.array([[-1,-1],[1,-1],[1,.1],[.3,.1],[.3,1],[-1,1]])
    triangles=np.array([[0,1,3],[1,2,3],[0,3,5],[3,4,5]])
    mesh=trimesh.creation.extrude_triangulation(outline,triangles,2.)
    mesh=mesh.subdivide();mesh.vertices*=scale
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix()
    vertices=mesh.vertices@rotation.T+np.array([.3,-.5,.8])
    origin=np.array([0,0,.7*scale])@rotation.T+np.array([.3,-.5,.8])
    normal=np.array([0,0,1.])@rotation.T
    v,f,receipt=clip_closed_surface(vertices,mesh.faces,origin,normal)
    assert np.array_equal(v[:len(vertices)],vertices)
    result=trimesh.Trimesh(v,f,process=False)
    assert result.is_watertight and result.is_winding_consistent
    assert np.min((v[np.unique(f)]-origin)@normal)>-1e-9
    assert len(surface_self_intersections(v.astype(np.float32),f))==0
    expected_area=3.37 # L-shaped input, independently computed rectangle union.
    expected_volume=expected_area*scale*scale*(2-.7)*scale
    assert abs(result.volume-expected_volume)<expected_volume*1e-6
    assert receipt['cap_is_observed_surface'] is False


@pytest.mark.parametrize('scale,angles',[(.08,[0,0,0]),(.27,[37,12,-41])])
def test_camera_crop_caps_nested_rings_without_filling_the_hole(scale,angles):
    # The upper half of a torus has two nested cut rings. Filling each ring
    # with a disk would overlap caps and erase the actual central void.
    u=np.linspace(0,2*np.pi,48,endpoint=False);w=np.linspace(0,2*np.pi,24,endpoint=False)
    points=np.array([[(1+.28*np.cos(b))*np.cos(a),(1+.28*np.cos(b))*np.sin(a),.28*np.sin(b)] for a in u for b in w])*scale
    faces=[]
    for i in range(len(u)):
        for j in range(len(w)):
            a=i*len(w)+j;b=((i+1)%len(u))*len(w)+j;c=((i+1)%len(u))*len(w)+(j+1)%len(w);d=i*len(w)+(j+1)%len(w)
            faces.extend([[a,b,c],[a,c,d]])
    mesh=trimesh.Trimesh(points,faces,process=False);mesh.fix_normals()
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix();shift=np.array([.3,-.5,.8])
    vertices=mesh.vertices@rotation.T+shift;origin=np.array([0,0,.037*scale])@rotation.T+shift;normal=np.array([0,0,1.])@rotation.T
    v,f,receipt=clip_closed_surface(vertices,mesh.faces,origin,normal)
    result=trimesh.Trimesh(v,f,process=False)
    assert result.is_watertight and result.is_winding_consistent
    assert receipt['cut_rings']==2 and receipt['planar_hole_rule']=='even-odd nested boundary containment'
    assert len(surface_self_intersections(v.astype(np.float32),f))==0
    cap=f[-receipt['cap_triangles']:];centres=(v[cap].mean(1)-shift)@rotation
    assert np.min(np.linalg.norm(centres[:,:2],axis=1))>.65*scale
    assert np.array_equal(v[:len(vertices)],vertices)


@pytest.mark.parametrize('scale,angles',[(.09,[0,0,0]),(.23,[21,-31,17])])
def test_crop_preserves_union_of_training_frusta_and_ignores_heldout(scale,angles):
    mesh=trimesh.creation.box(extents=np.array([2.,2.,3.])*scale);mesh.vertices[:,2]-=.5*scale
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix();shift=np.array([.3,-.5,.8])
    vertices=mesh.vertices@rotation.T+shift;up=np.array([0,0,1.])@rotation.T
    views=[]
    for name,position in [('front',[0,-4,0]),('elevated',[0,-4,3])]:
        camera=camera_model({'projection':'orthographic','width':128,'height':64,'fx':32/scale,'fy':32/scale,
                             'position':(np.asarray(position)*scale@rotation.T+shift).tolist(),
                             'target':shift.tolist(),'up':up.tolist()})
        views.append({'id':name,'camera':camera,'role':'fit'})
    plane,receipt=observed_surface_crop_plane(vertices,mesh.faces,views,up=up,allowance_m=.01*scale)
    v,f,_=clip_closed_surface(vertices,mesh.faces,*plane)
    for view in views:
        before=rasterize_mesh(vertices,mesh.faces,view['camera'])['mask'];after=rasterize_mesh(v,f,view['camera'])['mask']
        assert before.any() and np.array_equal(before,after)
    front,_=observed_surface_crop_plane(vertices,mesh.faces,views[:1],up=up,allowance_m=.01*scale)
    assert np.dot(plane[0]-front[0],up)<-.1*scale
    heldout=copy.deepcopy(views[-1]);heldout['id']='heldout';heldout['role']='heldout'
    original,_=observed_surface_crop_plane(vertices,mesh.faces,views[:1]+[heldout],up=up,allowance_m=.01*scale)
    assert np.array_equal(original[0],front[0])
    assert sum(row['partial_polygons'] for row in receipt['training_views'])>0


@pytest.mark.parametrize('scale,angles',[(.09,[0,0,0]),(.23,[21,-31,17])])
def test_lower_clothing_closure_uses_its_own_boundary_beyond_all_images(scale,angles):
    from imaginery.reconstruction_surface import close_unobserved_crop_boundaries
    mesh=trimesh.creation.box(extents=[2,2,4]);mesh.vertices[:,2]-=1
    keep=np.asarray(mesh.face_normals)[:,2]>-.5;faces=np.asarray(mesh.faces)[keep]
    rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix();shift=np.array([.3,-.5,.8]);up=np.array([0.,0.,1.])@rotation.T
    vertices=np.asarray(mesh.vertices)*scale@rotation.T+shift;views=[]
    for name,position in [('front',[0,-5,0]),('elevated',[0,-5,2])]:
        camera=camera_model({'projection':'orthographic','width':128,'height':64,'fx':32/scale,'fy':32/scale,
            'position':(np.asarray(position)*scale@rotation.T+shift).tolist(),'target':shift.tolist(),'up':up.tolist()})
        views.append({'id':name,'camera':camera,'role':'fit'})
    v,f,receipt=close_unobserved_crop_boundaries(vertices,faces,views,up=up)
    assert receipt['closed_boundaries']==1 and receipt['anatomy_projection_used'] is False
    assert np.array_equal(v[:len(vertices)],vertices)
    assert trimesh.Trimesh(v,f,process=False).is_watertight and len(surface_self_intersections(v.astype(np.float32),f))==0
    for view in views:assert np.array_equal(rasterize_mesh(vertices,faces,view['camera'])['mask'],rasterize_mesh(v,f,view['camera'])['mask'])
    # Changing an observation to see the lower edge removes permission to cap.
    changed=copy.deepcopy(views);changed[0]['camera']['cy']-=100
    _,untouched,other=close_unobserved_crop_boundaries(vertices,faces,changed,up=up)
    assert other['closed_boundaries']==0 and np.array_equal(untouched,faces)


def test_inferred_semantics_follow_mesh_adjacency_across_nearby_unrelated_layers():
    n=12;vertices=[];faces=[]
    for layer,height in enumerate((0.,.0001)):
        offset=len(vertices)
        vertices.extend([[x, y, height] for x in np.linspace(0,1,n) for y in (0,.1)])
        for i in range(n-1):
            a=offset+2*i;faces.extend([[a,a+1,a+2],[a+1,a+3,a+2]])
    mesh=trimesh.Trimesh(vertices,faces,process=False)
    votes=np.zeros((len(faces),6));count=2*(n-1)
    votes[0,3]=1;votes[-1,4]=1
    labels,receipt=_regularize_semantic_faces(mesh,votes)
    assert np.all(labels[:count]==3) and np.all(labels[count:]==4)
    changed=votes.copy();changed[-1,4]=0;changed[-1,1]=1
    other,_=_regularize_semantic_faces(mesh,changed)
    assert np.all(other[:count]==3) and np.all(other[count:]==1)
    assert receipt['euclidean_label_transfer'] is False


def test_unregistered_camera_cannot_outweigh_a_measured_camera():
    from imaginery.reconstruction_appearance import registration_uncertainty_prior,semantic_observation_confidence
    labels=np.ones((31,31),np.uint8)
    measured={'id':'front','camera_estimation_after':{'rms_px':4.9},'camera':{'width':960,'height':960}}
    unknown={'id':'back','camera':{'width':960,'height':960}}
    original=copy.deepcopy(unknown);prior=registration_uncertainty_prior([measured,unknown])
    _,registered,_=semantic_observation_confidence(measured,labels,unregistered_prior_px=prior)
    _,unregistered,receipt=semantic_observation_confidence(unknown,labels,unregistered_prior_px=prior)
    assert unregistered<=registered and receipt['registration_rms_px'] is None
    assert receipt['unregistered_uncertainty_prior_px']==4.9 and unknown==original
    measured['camera_estimation_after']['rms_px']=7.3
    changed=registration_uncertainty_prior([measured,unknown])
    assert changed==7.3 and changed>prior
    heldout={'role':'heldout','camera_estimation':{'rms_px':999}}
    assert registration_uncertainty_prior([measured,unknown,heldout])==changed


def test_anatomically_bound_isolated_skin_opening_is_retained_beside_a_false_island():
    mesh=trimesh.creation.icosphere(subdivisions=3);centres=np.asarray(mesh.triangles_center)
    front=(centres[:,1]<-.7);ear=(centres[:,0]>.92);unbound=(centres[:,1]>.92)
    votes=np.zeros((len(mesh.faces),6));votes[:,1]=1;votes[front|ear|unbound,1]=0;votes[front|ear|unbound,3]=1
    facial_seed=np.argmin(mesh.vertices[:,1]);ear_seed=np.argmax(mesh.vertices[:,0])
    primary,receipt=_regularize_semantic_faces(mesh,votes,[facial_seed])
    bound,receipt=_regularize_semantic_faces(mesh,votes,[facial_seed,ear_seed])
    assert np.all(primary[ear]==1) and np.any(bound[ear]==3)
    assert np.all(bound[unbound]==1) and receipt['unanchored_skin_faces_reassigned']>0


@pytest.mark.parametrize('scale,angles',[(.09,[0,0,0]),(.23,[21,-31,17])])
def test_continuous_semantic_partition_shares_boundaries_and_preserves_source_area(scale,angles):
    from imaginery.reconstruction_surface import partition_surface_fields
    base=np.array([[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0]],float)
    faces=np.array([[0,1,2],[0,2,3]]);rotation=Rotation.from_euler('xyz',angles,degrees=True).as_matrix()
    vertices=base*scale@rotation.T+np.array([.3,-.5,.8]);original=vertices.copy()
    fields=np.column_stack([1.2+base[:,0],1.2-base[:,0],1.1+base[:,1]])
    parts,receipt=partition_surface_fields(vertices,faces,fields)
    area=sum(trimesh.Trimesh(p['vertices'],p['faces'],process=False).area for p in parts.values())
    assert abs(area-4*scale*scale)<scale*scale*1e-12 and np.array_equal(vertices,original)
    assert receipt['boundary_vertices_added']>0
    # Every shared internal edge has two owners with exactly the same positions.
    edges={};positions={}
    for p in parts.values():
        for i,global_id in enumerate(p['original_vertices']):
            if int(global_id) in positions:assert np.array_equal(positions[int(global_id)],p['vertices'][i])
            positions[int(global_id)]=p['vertices'][i]
        for a,b,c in p['original_vertices'][p['faces']]:
            for x,y in [(a,b),(b,c),(c,a)]:edges[tuple(sorted((int(x),int(y))))]=edges.get(tuple(sorted((int(x),int(y)))),0)+1
    for (a,b),incidence in edges.items():
        assert incidence in (1,2)
        if incidence==1:
            local=(np.array([positions[a],positions[b]])-np.array([.3,-.5,.8]))@rotation/scale
            assert any(np.max(abs(local[:,axis]-side))<1e-10 for axis in (0,1) for side in (-1,1))
    changed=fields.copy();changed[:,0]+=.4;other,_=partition_surface_fields(vertices,faces,changed)
    assert trimesh.Trimesh(other[0]['vertices'],other[0]['faces']).area>trimesh.Trimesh(parts[0]['vertices'],parts[0]['faces']).area


def test_hair_sample_cannot_mix_skin_pixels_across_a_bilinear_footprint():
    pixels=np.zeros((8,8,3),np.uint8);pixels[:,:4]=[40,25,15];pixels[:,4:]=[210,145,110]
    labels=np.ones((8,8),np.uint8);labels[:,4:]=3
    source=pixels.copy();sample=np.array([[3.25,2.7],[3.75,4.3]])
    colors,valid=_class_bilinear(pixels,sample,labels,np.ones((8,8),bool),(1,))
    assert valid.all() and np.max(abs(colors-[40,25,15]))<1e-10
    pixels[:,4:]=[0,255,0]
    changed,_=_class_bilinear(pixels,sample,labels,np.ones((8,8),bool),(1,))
    assert np.array_equal(colors,changed)
    assert np.array_equal(source[:,:4],pixels[:,:4])


def test_disjoint_atlas_material_maps_do_not_inherit_adjacent_chart_gradients(tmp_path):
    pixels=np.full((14,28,3),100,np.uint8);pixels[:,14:]=250
    path=tmp_path/'first.png';Image.fromarray(pixels).save(path)
    charts=np.array([[0,0,14,14],[14,0,14,14]])
    first=add_material_detail_maps(str(path),root=tmp_path,chart_regions=charts)
    pixels[:,14:]=5;other=tmp_path/'second.png';Image.fromarray(pixels).save(other)
    second=add_material_detail_maps(str(other),root=tmp_path,chart_regions=charts)
    for channel in ('normal','roughness'):
        a=np.asarray(Image.open(tmp_path/first['textures'][channel]['path']))
        b=np.asarray(Image.open(tmp_path/second['textures'][channel]['path']))
        assert np.array_equal(a[:,:14],b[:,:14])
    normal=np.asarray(Image.open(tmp_path/first['textures']['normal']['path']))
    assert np.array_equal(normal[:,:14],np.broadcast_to([128,128,255],normal[:,:14].shape))

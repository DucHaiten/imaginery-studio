import numpy as np
from PIL import Image

from imaginery.reconstruction import camera_model, rasterize_mesh
from imaginery.reconstruction_appearance import appearance_context, fused_projective_texture, _bilinear


def folded_surface_fixture():
    # The farther triangle's centre is visible, but its left corner lies behind
    # the nearer triangle. Both surfaces belong to the same editable mesh part.
    vertices=np.array([[-.8,-.8,1],[-.8,.8,1],[.2,-.8,1],
                       [-.4,-.6,2],[.8,.8,2],[.8,-.6,2]],float)
    faces=np.array([[0,1,2],[3,4,5]])
    camera=camera_model({'projection':'orthographic','width':96,'height':96,
        'fx':45,'fy':45,'cx':48,'cy':48,'world_to_camera':np.eye(4).tolist()})
    rendered=rasterize_mesh(vertices,faces,camera)
    image=np.zeros((96,96,3),np.uint8)
    image[rendered['face_ids']==0]=[200,0,0]
    image[rendered['face_ids']==1]=[0,0,200]
    view={'id':'front','role':'fit','camera':camera,'mask':rendered['mask']}
    return vertices,faces,view,image


def bake(root,vertices,faces,views,images):
    parts={'folded':{'vertices':vertices,'faces':faces}}
    categories=[view['mask'].astype(np.uint8) for view in views]
    context=appearance_context(parts,views,images,categories)
    return fused_projective_texture(vertices,faces,views,images,root,'folded',
        context=context,allowed_labels=(1,),default_color=(0,200,0))


def test_partially_occluded_face_never_samples_its_occluders_chart(tmp_path):
    vertices,faces,view,image=folded_surface_fixture()
    texture=bake(tmp_path,vertices,faces,[view],[image])
    atlas=np.asarray(Image.open(tmp_path/texture['texture']['path']))
    uv=texture['uv'][texture['faces'][1]]
    samples=np.array([[.9,.05,.05],[1/3,1/3,1/3]])@uv
    colors=_bilinear(atlas,samples*np.array([atlas.shape[1],atlas.shape[0]])-.5)
    # The unobserved back corner remains its explicit green prior. A shared
    # projective chart incorrectly returns the red foreground triangle here.
    assert np.max(np.abs(colors[0]-[0,200,0]))<1
    assert np.max(np.abs(colors[1]-[0,0,200]))<1
    assert texture['appearance']['occluded_neighbor_chart_reuse'] is False


def test_heldout_pixels_cannot_paint_disjoint_surface_charts(tmp_path):
    vertices,faces,view,image=folded_surface_fixture()
    heldout={**view,'id':'heldout','role':'heldout'}
    first=bake(tmp_path,vertices,faces,[view,heldout],[image,np.full_like(image,17)])
    second=bake(tmp_path,vertices,faces,[view,heldout],[image,np.full_like(image,231)])
    assert first['texture']['sha256']==second['texture']['sha256']
    assert np.array_equal(first['uv'],second['uv'])


def test_heldout_camera_cannot_change_training_surface_visibility_tolerance(tmp_path):
    vertices,faces,view,image=folded_surface_fixture()
    heldout={**view,'id':'heldout','role':'heldout','camera':{**view['camera'],'fx':9000,'fy':9000}}
    first=bake(tmp_path,vertices,faces,[view],[image])
    second=bake(tmp_path,vertices,faces,[view,heldout],[image,np.full_like(image,251)])
    assert first['texture']['sha256']==second['texture']['sha256']


def test_registered_interior_observation_controls_color_over_uncertain_class_edge():
    from imaginery.reconstruction_appearance import fuse_samples
    vertices,faces,view,image=folded_surface_fixture()
    reliable={**view,'id':'registered','camera_estimation_after':{'rms_px':.2}}
    uncertain={**view,'id':'uncertain','camera_estimation_after':{'rms_px':4.}}
    red=np.full_like(image,[190,45,30]);blue=np.full_like(image,[20,35,190])
    interior=np.where(view['mask'],3,0).astype(np.uint8)
    boundary=interior.copy();boundary[:,33:35]=4
    point=np.array([[-.3,-.3,1.]])
    normal=np.array([[0.,0.,-1.]])
    parts={'surface':{'vertices':vertices,'faces':faces}}
    context=appearance_context(parts,[uncertain,reliable],[blue,red],[boundary,interior])
    color,observed=fuse_samples(point,normal,context,(1,2,3,4,5),(90,90,90))
    assert observed[0] and np.max(np.abs(color[0]-[190,45,30]))<2
    # Changing record order must not replace the measurement quality ordering.
    reverse=appearance_context(parts,[reliable,uncertain],[red,blue],[interior,boundary])
    other,_=fuse_samples(point,normal,reverse,(1,2,3,4,5),(90,90,90))
    assert np.max(np.abs(other-color))<2


def test_visible_sloping_surface_does_not_develop_pixel_grid_occlusion_holes():
    import trimesh
    from imaginery.reconstruction_appearance import observe
    vertices=np.array([[-.4,-.4,1],[-.4,.4,1],[.4,.4,17],[.4,-.4,17]])
    faces=np.array([[0,1,2],[0,2,3]])
    camera=camera_model({'projection':'orthographic','width':128,'height':128,
        'fx':120,'fy':120,'cx':64,'cy':64,'world_to_camera':np.eye(4).tolist()})
    rendered=rasterize_mesh(vertices,faces,camera)
    view={'id':'sloping_surface','role':'fit','camera':camera,'mask':rendered['mask'],
          'camera_estimation_after':{'rms_px':0.}} # This fixture is rasterized by exactly its source camera.
    image=np.full((128,128,3),[180,100,60],np.uint8)
    context=appearance_context({'surface':{'vertices':vertices,'faces':faces}},[view],[image],[rendered['mask'].astype(np.uint8)])
    x=np.linspace(-.3,.3,151)+.00073
    points=np.column_stack([x,np.full(len(x),.0017),1+20*(x+.4)])
    normal=np.asarray(trimesh.Trimesh(vertices,faces,process=False).face_normals)[0]
    colors,weights,_=observe(points,np.tile(normal,(len(points),1)),context,0,(1,))
    assert np.allclose(colors,[180,100,60])
    assert np.min(weights)>.99*(-normal[2])**4


def test_envelope_preserves_surface_between_face_anchors():
    from imaginery.reconstruction_portrait import _continuous_anatomical_envelope
    # A dense strip has only one facial anchor. Its immediate neighbors must
    # retain the anatomical surface while the distant scalp follows an envelope.
    xx,yy=np.meshgrid(np.linspace(-.04,.04,17),np.linspace(-.02,.02,9))
    vertices=np.column_stack([xx.ravel(),yy.ravel(),np.zeros(xx.size)])
    faces=[]
    for y in range(8):
        for x in range(16):
            i=y*17+x;faces.extend([[i,i+1,i+17],[i+1,i+18,i+17]])
    faces=np.asarray(faces);anchor=4*17+8
    hull={'vertices':vertices+np.array([0,0,.006]),'faces':faces}
    result,receipt=_continuous_anatomical_envelope(vertices,faces,hull,[anchor],.14605)
    neighborhood=np.linalg.norm(vertices-vertices[anchor],axis=1)<=.14605*.075
    assert neighborhood.sum()>1
    assert np.array_equal(result[neighborhood],vertices[neighborhood])
    assert np.max(result[~neighborhood,2])>.002
    assert receipt['protected_facial_vertices']==int(neighborhood.sum())


def test_crop_frame_is_not_a_subject_silhouette_constraint():
    from imaginery.reconstruction import fit_mesh_multiview, project_points
    vertices=np.array([[-2,-2,1],[-2,2,1],[2,2,1],[2,-2,1]],float)
    faces=np.array([[0,1,2],[0,2,3]])
    camera=camera_model({'projection':'orthographic','width':32,'height':32,
        'fx':16,'fy':16,'cx':16,'cy':16,'world_to_camera':np.eye(4).tolist()})
    xy,_=project_points(vertices,camera)
    view={'id':'cropped','camera':camera,'mask':np.ones((32,32),bool),
          'cropped_edges':{'top':True,'bottom':True,'left':True,'right':True},
          'landmarks':[{'vertex':0,'xy':xy[0].tolist()}]}
    result=fit_mesh_multiview(vertices,faces,[view],iterations=1)
    # The only observation is the landmark. The 124 boundary pixels of the
    # image frame convey no measured silhouette of this cropped surface.
    assert result['history'][0]['equations']==2
    assert np.array_equal(result['vertices'],vertices)


def test_normal_surface_fit_preserves_tangents_and_total_displacement_bound():
    from imaginery.reconstruction import fit_mesh_multiview
    vertices=np.array([[-.4,-.4,1],[-.4,.4,1],[.4,.4,1],[.4,-.4,1]],float)
    faces=np.array([[0,1,2],[0,2,3]])
    camera=camera_model({'projection':'orthographic','width':32,'height':32,
        'fx':24,'fy':24,'cx':16,'cy':16,'world_to_camera':np.eye(4).tolist()})
    mask=rasterize_mesh(vertices,faces,camera)['mask']
    view={'id':'depth','camera':camera,'depth':np.full((32,32),1.3),'mask':mask}
    result=fit_mesh_multiview(vertices,faces,[view],iterations=3,rigidity=.001,
        protected_vertices=[0],displacement_directions=np.tile([0,0,1],(4,1)),max_total_displacement_m=.2)
    delta=result['vertices']-vertices
    assert np.array_equal(delta[:,:2],np.zeros((4,2)))
    assert np.array_equal(result['vertices'][0],vertices[0])
    assert .1<delta[:,2].max()<=.2+1e-12
    assert result['displacement_mode']=='fixed_surface_directions'


def test_outward_envelope_cannot_collapse_through_anatomical_support():
    from imaginery.reconstruction import fit_mesh_multiview
    vertices=np.array([[-.4,-.4,1],[-.4,.4,1],[.4,.4,1],[.4,-.4,1]],float)
    faces=np.array([[0,1,2],[0,2,3]])
    camera=camera_model({'projection':'orthographic','width':32,'height':32,
        'fx':24,'fy':24,'cx':16,'cy':16,'world_to_camera':np.eye(4).tolist()})
    mask=rasterize_mesh(vertices,faces,camera)['mask']
    # These observations would move a free surface into the body. An outward
    # garment prior must retain its support instead of folding through it.
    result=fit_mesh_multiview(vertices,faces,[{'id':'inward','camera':camera,'mask':mask,'depth':np.full((32,32),1.3)}],
        iterations=3,rigidity=.001,displacement_directions=np.tile([0,0,-1],(4,1)),
        minimum_offset_m=0,max_total_displacement_m=.2,offset_smoothing=8,preserve_reference_orientation=True)
    assert np.allclose(result['vertices'],vertices,atol=1e-12,rtol=0)


def test_internal_anatomy_never_becomes_an_outer_hair_or_garment_handle():
    import trimesh
    from imaginery.reconstruction_portrait import _anatomical_envelope_protection
    outer=trimesh.creation.icosphere(subdivisions=2,radius=1)
    inner=trimesh.creation.icosphere(subdivisions=1,radius=.2)
    vertices=np.vstack([outer.vertices,inner.vertices])
    faces=np.vstack([outer.faces,inner.faces+len(outer.vertices)])
    protected,receipt=_anatomical_envelope_protection(vertices,faces)
    assert set(range(len(outer.vertices),len(vertices))).issubset(set(protected))
    assert np.count_nonzero(protected<len(outer.vertices))<len(outer.vertices)*.1
    assert receipt['temporary_caps_delivered'] is False


def test_facing_landmark_behind_an_occluder_is_not_a_visible_observation():
    from imaginery.reconstruction import project_points
    from imaginery.reconstruction_portrait import _visible_landmarks
    vertices,faces,view,_=folded_surface_fixture()
    # The first anchor faces the camera but lies behind the foreground face.
    anchors=np.array([3,5]);observed=project_points(vertices[anchors],view['camera'])[0]
    records=_visible_landmarks(vertices,faces,anchors,observed,view['camera'],np.ones(2),np.zeros(2,bool))
    assert [record['vertex'] for record in records]==[5]


def test_small_anatomical_fold_cannot_stall_an_independent_surface_region():
    from imaginery.reconstruction import fit_mesh_multiview,project_points
    vertices=np.array([[-1,0,1],[-.5,0,1],[-1,.01,1],
                       [1,0,1],[1.5,0,1],[1,.5,1]],float)
    faces=np.array([[0,1,2],[3,4,5]])
    camera=camera_model({'projection':'orthographic','width':128,'height':96,
        'fx':20,'fy':20,'cx':64,'cy':48,'world_to_camera':np.eye(4).tolist()})
    target=vertices.copy();target[2,1]=-.1;target[3:,1]+=.7
    xy,_=project_points(target,camera)
    view={'id':'fit','camera':camera,'landmarks':[{'vertex':i,'xy':p.tolist()} for i,p in enumerate(xy)]}
    result=fit_mesh_multiview(vertices,faces,[view],iterations=12,rigidity=.001,prior_weight=.000001,
        protected_vertices=[0,1],displacement_directions=np.tile([0,1,0],(6,1)),preserve_reference_orientation=True)
    assert result['topology_active_set_restarts']>0
    assert result['vertices'][2,1]>.00019
    assert np.max(np.abs(result['vertices'][3:]-target[3:]))<.0001


def test_outer_surface_refinement_is_conforming_and_retains_facial_controls():
    import trimesh
    from imaginery.reconstruction_portrait import _refine_outer_surface
    original=trimesh.creation.icosphere(subdivisions=1,radius=.1)
    vertices,faces,receipt=_refine_outer_surface(original.vertices,original.faces,[0,7],.14605)
    mesh=trimesh.Trimesh(vertices,faces,process=False)
    assert mesh.is_watertight and mesh.is_winding_consistent
    assert np.array_equal(vertices[[0,7]],np.asarray(original.vertices)[[0,7]])
    assert len(vertices)>len(original.vertices) and len(faces)>len(original.faces)
    assert receipt['original_semantic_vertex_indices_preserved'] is True

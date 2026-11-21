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

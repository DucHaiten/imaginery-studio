"""Metric, transformed witnesses for anatomical return construction."""
import copy

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from imaginery.portrait_detail import (
    SurfaceContact, _anatomical_classification_support,
    _anatomical_signed_distance, _regularize_anatomical_return,
    _construct_anatomical_return, _uncross_anatomical_roots,
    bind_outer_layer,
)
from imaginery.reconstruction_surface import surface_self_intersections


@pytest.mark.parametrize('transformed', [False, True])
def test_open_support_has_continuous_distance_at_its_temporary_crop(transformed):
    mesh=trimesh.creation.box(extents=[.2,.2,.2])
    vertices=np.asarray(mesh.vertices).copy();faces=np.asarray(mesh.faces)
    faces=faces[~np.all(vertices[faces,:,][...,2]<0,axis=1)]
    bottom=np.flatnonzero(vertices[:,2]<0)
    vertices[bottom,2]=[-.10,-.08,-.12,-.09]
    centre=vertices[bottom].mean(0)
    # A line through one cap triangle tests the actual zero crossing, away
    # from its seams, rather than assuming an axis-aligned crop plane.
    source=SurfaceContact({'vertices':vertices,'faces':faces})
    classification=_anatomical_classification_support(source)
    cap=classification[0];triangle=cap.triangles[0];point=triangle.mean(0)
    normal=np.cross(triangle[1]-triangle[0],triangle[2]-triangle[0]);normal/=np.linalg.norm(normal)
    points=np.vstack([point+normal*.00001,point-normal*.00001,[.15,0.,0.],[0.,0.,0.]])
    rotation=Rotation.from_euler('xyz',[23,-31,47],degrees=True).as_matrix() if transformed else np.eye(3)
    origin=np.array([.37,-.54,.26]) if transformed else np.zeros(3)
    scale=1.7 if transformed else 1.
    support={'vertices':vertices*scale@rotation.T+origin,'faces':faces.copy()}
    before=copy.deepcopy(support)
    actual=SurfaceContact(support);closed=_anatomical_classification_support(actual)
    distance=_anatomical_signed_distance(actual,points*scale@rotation.T+origin,closed)
    assert distance[0]>0 and distance[1]<0 and distance[2]>0 and distance[3]<0
    assert np.allclose(distance[:2],[.00001*scale,-.00001*scale],atol=1e-10)
    assert closed[2]['temporary_caps_delivered'] is False
    assert np.array_equal(support['vertices'],before['vertices'])
    assert np.array_equal(support['faces'],before['faces'])
    # The root-support identity remains the original open anatomical surface.
    assert actual.identity==SurfaceContact(before).identity


@pytest.mark.parametrize('transformed', [False, True])
def test_crossed_local_root_correspondence_repairs_without_moving_exterior(transformed):
    count=96;angle=np.arange(count)*2*np.pi/count
    vertices=np.vstack([[0.,0.,.101],np.column_stack([
        .008*np.cos(angle),.008*np.sin(angle),np.full(count,.101)])])
    boundary=np.arange(count)+1
    faces=np.column_stack([np.zeros(count,int),boundary,np.roll(boundary,-1)])
    edges=np.column_stack([boundary,np.roll(boundary,-1)])
    mesh=trimesh.creation.box(extents=[.2,.2,.2])
    rotation=Rotation.from_euler('xyz',[17,29,-41],degrees=True).as_matrix() if transformed else np.eye(3)
    origin=np.array([-.21,.32,.18]) if transformed else np.zeros(3)
    scale=1.4 if transformed else 1.
    vertices=vertices*scale@rotation.T+origin
    anatomy=SurfaceContact({'vertices':np.asarray(mesh.vertices)*scale@rotation.T+origin,
                            'faces':np.asarray(mesh.faces)})
    contact=anatomy.closest_exact(vertices[boundary])
    for key in contact:contact[key][[12,13]]=contact[key][[13,12]]
    before=vertices.copy()
    out,triangles,roots,topology,pairs,receipt=_regularize_anatomical_return(
        vertices,faces,boundary,edges,[boundary],contact,np.zeros(count),anatomy,.14605*scale)
    assert receipt['iterations'][0]['float32_self_intersection_pairs']>0
    assert len(pairs)==0 and len(surface_self_intersections(out.astype(np.float32),triangles))==0
    assert np.array_equal(out[:len(vertices)],before)
    assert np.array_equal(triangles[:len(faces)],faces)
    assert 0<receipt['root_displacement_max_m']<=receipt['root_displacement_budget_max_m']
    expected=np.einsum('nj,nji->ni',contact['barycentric'],anatomy.triangles[contact['faces']])
    assert np.allclose(out[roots],expected,atol=1e-12)


def test_unresolved_exterior_intersection_still_fails_the_real_layer_gate():
    mesh=trimesh.creation.box(extents=[.2,.2,.2])
    vertices=np.array([[-.02,0.,.12],[.02,0.,.12],[0.,.03,.12],
                       [0.,-.01,.11],[0.,.02,.13],[0.,.02,.11]])
    faces=np.array([[0,1,2],[3,4,5]])
    source={'vertices':vertices,'faces':faces,'normals':np.tile([0.,0.,1.],(6,1))}
    with pytest.raises(ValueError,match='intersects itself') as caught:
        bind_outer_layer(source,{'vertices':np.asarray(mesh.vertices),'faces':np.asarray(mesh.faces)},
                         face_height=.14605,kind='clothing')
    diagnostic=caught.value.geometry_diagnostic
    assert len(diagnostic['pairs'])>0
    assert np.array_equal(source['vertices'],vertices) and np.array_equal(source['faces'],faces)
    assert np.array_equal(diagnostic['vertices'][:len(vertices)],vertices)


@pytest.mark.parametrize('transformed', [False, True])
def test_native_volume_sign_rejects_smoothed_normal_false_inside(transformed):
    vertices=np.array([[.012270753200673154,.050714160043392596,-.026242484688259037],
        [-.05085528216073648,.04194062864671748,-.00431192802853816],
        [-.030428412646053088,-.016908214845470598,-.012418306770181813],
        [-.05923230811971889,.04613504358212344,.014804783948871506]])
    faces=np.array([[2,0,3],[3,0,1],[1,2,3],[0,2,1]])
    outside=np.array([[-.0541711538594497,.07899226488783441,-.0007543622760796953],
        [-.07709137468533839,.023468023182166703,-.0028044310152963714],
        [-.06505726225147791,.005377050407607581,-.00846644384864613],
        [-.034713033355110376,-.02582223935003891,-.03962929952021249],
        [.004194136465185433,.042999560447926466,-.026455997708580856],
        [-.01306023062910966,.038159906760995135,-.029422377329981295]])
    # Independent convex halfspaces establish ground truth for this small
    # tetrahedron, whose interpolated vertex normals give the wrong sign.
    cross=np.cross(vertices[faces[:,1]]-vertices[faces[:,0]],vertices[faces[:,2]]-vertices[faces[:,0]])
    assert np.all(np.einsum('pfi,fi->pf',outside[:,None]-vertices[faces[:,0]],cross).max(1)>0)
    points=np.vstack([outside,vertices.mean(0)])
    rotation=Rotation.from_euler('xyz',[31,-17,53],degrees=True).as_matrix() if transformed else np.eye(3)
    origin=np.array([.37,-.54,.26]) if transformed else np.zeros(3);scale=1.7 if transformed else 1.
    anatomy=SurfaceContact({'vertices':vertices*scale@rotation.T+origin,'faces':faces})
    points=points*scale@rotation.T+origin
    nearest=anatomy.closest_exact(points)
    wrong=np.einsum('ij,ij->i',points-nearest['points'],nearest['normals'])
    assert np.all(wrong[:-1]<0)
    classification=_anatomical_classification_support(anatomy)
    distance=_anatomical_signed_distance(anatomy,points,classification)
    assert np.all(distance[:-1]>0) and distance[-1]<0
    assert np.allclose(distance[:-1],nearest['distance'][:-1],atol=1e-12)
    assert classification[2]['ray_vote_disagreement_samples']==0


@pytest.mark.parametrize('scale,transformed',[(.1,False),(1.,True),(10.,True)])
def test_local_root_edge_uncrossing_preserves_exact_supported_tuples(scale,transformed):
    from imaginery.reconstruction_surface import surface_cross_intersections
    from imaginery.meshes import validate_mesh_arrays
    angle=np.arange(8)*2*np.pi/8;radius=.00035*scale
    vertices=np.vstack([np.column_stack([radius*np.cos(angle),radius*np.sin(angle),np.full(8,.0003*scale)]),
                        [0.,0.,.0003*scale]])
    faces=np.array([[8,i,(i+1)%8] for i in range(8)])
    support=np.array([[-.01,-.01,0],[.01,-.01,0],[.01,.01,0],[-.01,.01,0]])*scale
    rotation=Rotation.from_euler('xyz',[29,-23,17],degrees=True).as_matrix() if transformed else np.eye(3)
    origin=np.array([.13,-.21,.09])*scale if transformed else np.zeros(3)
    vertices=vertices@rotation.T+origin;support=support@rotation.T+origin
    anatomy=SurfaceContact({'vertices':support,'faces':np.array([[0,1,2],[0,2,3]])})
    boundary=np.arange(8);edges=np.column_stack([boundary,np.roll(boundary,-1)]);embedding=np.zeros(8)
    contact=anatomy.closest_exact(vertices[boundary])
    for value in contact.values():value[[2,3]]=value[[3,2]]
    initial=contact['points'].copy();original_tuples=copy.deepcopy(contact);height=.14605*scale
    budget=np.minimum(height*.01,np.maximum(height*.004,np.linalg.norm(initial-vertices[boundary],axis=1)*.25))
    output=_construct_anatomical_return(vertices,faces,boundary,edges,contact['points'])
    pairs=surface_self_intersections(output[0].astype(np.float32),output[1]);assert len(pairs)>0
    out,triangles,roots,topology,remaining,receipt=_uncross_anatomical_roots(
        vertices,faces,boundary,edges,contact,embedding,initial=initial,budget=budget,output=(*output,pairs))
    assert len(remaining)==0 and receipt['accepted_reassignments']>0
    assert len(receipt['trials'])<=receipt['maximum_trials']
    assert np.array_equal(out[:len(vertices)],vertices) and np.array_equal(triangles[:len(faces)],faces)
    assert np.all(np.linalg.norm(contact['points']-initial,axis=1)<=budget)
    for key in contact:
        before=original_tuples[key].reshape(len(boundary),-1);after=contact[key].reshape(len(boundary),-1)
        assert sorted(map(tuple,before))==sorted(map(tuple,after))
    expected=np.einsum('nj,nji->ni',contact['barycentric'],anatomy.triangles[contact['faces']])
    assert np.allclose(out[roots],expected,atol=1e-12)
    validate_mesh_arrays(out,triangles)
    assert len(surface_self_intersections(out.astype(np.float32),triangles))==0
    assert len(surface_cross_intersections(anatomy.vertices.astype(np.float32),anatomy.faces,out.astype(np.float32),triangles[:len(faces)]))==0


def test_classification_reuses_live_native_renderer_objects():
    from imaginery.renderer import _runtime
    mi,_=_runtime();variant=mi.variant()
    existing=mi.load_dict({'type':'scene','sphere':{'type':'sphere','radius':1.}})
    ray=mi.Ray3f(mi.Point3f(0.,0.,2.),mi.Vector3f(0.,0.,-1.))
    assert float(existing.ray_intersect(ray).t[0])==pytest.approx(1.)
    mesh=trimesh.creation.box(extents=[.2,.2,.2])
    anatomy=SurfaceContact({'vertices':np.asarray(mesh.vertices),'faces':np.asarray(mesh.faces)})
    classification=_anatomical_classification_support(anatomy)
    assert _anatomical_signed_distance(anatomy,np.array([[0.,0.,0.],[0.,0.,.2]]),classification).tolist()==pytest.approx([-.1,.1])
    assert mi.variant()==variant
    assert float(existing.ray_intersect(ray).t[0])==pytest.approx(1.)

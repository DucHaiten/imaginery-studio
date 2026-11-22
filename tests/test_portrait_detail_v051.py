"""Geometric and source-data witnesses for reusable portrait detail.

Fixtures deliberately change aspect ratio, metric scale and all world axes.
They test contact and actual exported arrays, not a claimed number of parts.
"""
import copy
import hashlib
import io

import numpy as np
from PIL import Image
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from imaginery.portrait_detail import (
    DetailObservations, SurfaceContact, add_material_detail_maps,
    build_eye_components, build_garment_layers, facial_regions, grow_surface_fibres,
    material_detail_maps, portrait_frame,
)
from imaginery.reconstruction import camera_model, project_points, rasterize_mesh


def shape_case(index):
    if index == 0:
        scale, height = np.array([.075, .095, .115]), .14605
        rotation, origin = np.eye(3), np.zeros(3)
    else:
        scale, height = np.array([.124, .078, .169]), .213
        rotation = Rotation.from_euler('xyz', [27, -36, 59], degrees=True).as_matrix()
        origin = np.array([.37, -.54, .26])
    frame = {'origin': origin, 'right': rotation @ [1., 0., 0.],
             'front': rotation @ [0., -1., 0.], 'up': rotation @ [0., 0., 1.]}
    mesh = trimesh.creation.icosphere(subdivisions=3)
    mesh.vertices = (np.asarray(mesh.vertices) * scale) @ rotation.T + origin
    surface = {'vertices': np.asarray(mesh.vertices).copy(), 'faces': np.asarray(mesh.faces).copy(),
               'normals': np.asarray(mesh.vertex_normals).copy()}
    return surface, frame, height, rotation, origin


@pytest.mark.parametrize('case',[0,1])
def test_outer_layer_has_real_anatomical_contacts_without_moving_unrelated_surface(case):
    from imaginery.portrait_detail import bind_outer_layer
    from imaginery.reconstruction_surface import surface_cross_intersections,boundary_loops,surface_self_intersections
    anatomy,frame,height,rotation,origin=shape_case(case)
    source_v=anatomy['vertices'];source_f=anatomy['faces'];n=anatomy['normals']
    selected=((source_v[source_f].mean(1)-origin)@frame['up'])>height*.06
    f=source_f[selected];used=np.unique(f);mapping=np.full(len(source_v),-1,int);mapping[used]=np.arange(len(used))
    displacement=np.full(len(source_v),height*.006)
    tip=np.argmax((source_v-origin)@frame['up']);affected=np.linalg.norm(source_v-source_v[tip],axis=1)<height*.08
    displacement[affected]=-height*.002
    layer={'vertices':(source_v+n*displacement[:,None])[used],'faces':mapping[f],'normals':n[used]}
    layer['skin_boundary_vertices']=np.unique(np.concatenate(boundary_loops(layer['faces'])))
    before=copy.deepcopy(layer)
    result,receipt=bind_outer_layer(layer,anatomy,face_height=height,kind='hair')
    assert np.array_equal(layer['vertices'],before['vertices']) and np.array_equal(layer['faces'],before['faces'])
    assert receipt['source_triangle_contact_pairs']>0 and receipt['exterior_envelope_displacement_m']==0
    assert receipt['retained_surface_area_m2']<receipt['source_surface_area_m2']
    outer_count=receipt['outer_triangles']
    assert len(surface_cross_intersections(source_v.astype(np.float32),source_f,result['vertices'].astype(np.float32),result['faces'][:outer_count]))==0
    attachment=result['anatomical_layer_contact'];ids=attachment['root_vertices']
    roots=np.einsum('ij,ijk->ik',attachment['root_barycentric'],source_v[source_f[attachment['root_faces']]])
    expected=roots-attachment['root_normals']*attachment['embedding_m'][:,None]
    assert np.max(np.linalg.norm(result['vertices'][ids]-expected,axis=1))<1e-12
    rings=boundary_loops(result['faces']);assert set(np.concatenate(rings))==set(ids)
    assert trimesh.Trimesh(result['vertices'],result['faces'],process=False).is_winding_consistent
    assert len(surface_self_intersections(result['vertices'].astype(np.float32),result['faces']))==0
    changed=copy.deepcopy(layer);changed['vertices']+=n[used]*height*.003
    other,_=bind_outer_layer(changed,anatomy,face_height=height,kind='hair')
    assert not np.array_equal(other['vertices'],result['vertices'])


@pytest.mark.parametrize('case', [0, 1])
def test_anatomical_return_triangulates_coincident_roots_without_changing_exterior(case):
    from imaginery.portrait_detail import bind_outer_layer
    from imaginery.meshes import topology_report, validate_mesh_arrays
    from imaginery.reconstruction_surface import boundary_loops

    count = 192
    angle = np.arange(count) * 2 * np.pi / count
    vertices = np.vstack([[0., 0., .11], np.column_stack([
        .15 * np.cos(angle), .15 * np.sin(angle), np.full(count, .11)])])
    faces = np.column_stack([np.zeros(count, int), np.arange(count) + 1,
                             np.roll(np.arange(count) + 1, -1)])
    skin = trimesh.creation.box(extents=[.2, .2, .2])
    rotation = Rotation.from_euler('xyz', [23, -17, 39], degrees=True).as_matrix() if case else np.eye(3)
    origin = np.array([.31, -.22, .17]) if case else np.zeros(3)
    scale = 1.7 if case else 1.
    anatomy = {'vertices': np.asarray(skin.vertices) * scale @ rotation.T + origin,
               'faces': np.asarray(skin.faces)}
    layer = {'vertices': vertices * scale @ rotation.T + origin, 'faces': faces,
             'normals': np.tile([0., 0., 1.], (len(vertices), 1)) @ rotation.T}
    before = copy.deepcopy(layer)
    result, receipt = bind_outer_layer(layer, anatomy, face_height=.14605 * scale, kind='clothing')
    assert np.array_equal(layer['vertices'], before['vertices'])
    assert np.array_equal(layer['faces'], before['faces'])
    assert np.array_equal(result['vertices'][:len(vertices)], before['vertices'])
    assert np.array_equal(result['faces'][:len(faces)], before['faces'])
    collapse = receipt['return_topology']
    assert collapse['collapsed_return_vertices'] > 0 and collapse['collapsed_return_triangles'] > 0
    assert collapse['exterior_positions_unchanged'] and collapse['exterior_faces_unchanged']
    assert collapse['float32_attachment_positions_unchanged']
    checked = validate_mesh_arrays(result['vertices'], result['faces'], result['normals'])
    assert checked['report']['degenerate_triangles'] == 0
    topology = topology_report(checked['vertices'], checked['faces'])
    assert topology['nonmanifold_edges'] == topology['nonmanifold_vertices'] == topology['inconsistent_winding_edges'] == 0
    attachment = result['anatomical_layer_contact']
    roots = attachment['root_vertices']
    expected = attachment['root_points'] - attachment['root_normals'] * attachment['embedding_m'][:, None]
    assert np.array_equal(result['vertices'][roots].astype(np.float32), expected.astype(np.float32))
    assert len(np.unique(roots)) < len(roots)
    assert set(np.concatenate(boundary_loops(result['faces']))) == set(roots)
    assert receipt['actual_float32_self_intersection_pairs'] == 0


@pytest.mark.parametrize('offset, collapsed', [(1e-9, True), (1e-7, False)])
def test_return_precision_collapse_keeps_distinct_small_triangles(offset, collapsed):
    from imaginery.portrait_detail import _collapse_float32_return_edges
    from imaginery.meshes import validate_mesh_arrays

    vertices = np.array([[0., 0., 0.], [1., 0., 0.], [.5, .5, 0.], [.5 + offset, .5, 0.]])
    faces = np.array([[0, 1, 2], [1, 3, 2]])
    output, triangles, roots, receipt = _collapse_float32_return_edges(vertices, faces, 2, 0, [2, 3])
    assert np.array_equal(output[:2], vertices[:2])
    assert np.array_equal(output[roots].astype(np.float32), vertices[[2, 3]].astype(np.float32))
    assert len(triangles) == (1 if collapsed else 2)
    assert receipt['collapsed_return_triangles'] == int(collapsed)
    assert (roots[0] == roots[1]) == collapsed
    assert validate_mesh_arrays(output, triangles)['report']['degenerate_triangles'] == 0


def test_return_collapse_preserves_disconnected_ownership_and_does_not_hide_collinearity():
    from imaginery.portrait_detail import _collapse_float32_return_edges
    from imaginery.meshes import validate_mesh_arrays

    vertices = np.array([[0., 0., 0.], [2., 0., 0.], [1., 1., 0.], [0., 1., 1.],
                         [1., 1., 0.], [2., 1., 1.]])
    faces = np.array([[0, 2, 3], [1, 4, 5]])
    output, triangles, roots, receipt = _collapse_float32_return_edges(vertices, faces, 2, 0, [2, 4])
    assert np.array_equal(output, vertices) and np.array_equal(triangles, faces)
    assert roots[0] != roots[1] and receipt['collapsed_return_vertices'] == 0
    assert validate_mesh_arrays(output, triangles)['report']['degenerate_triangles'] == 0

    collinear = np.array([[0., 0., 0.], [.5, 0., 0.], [1., 0., 0.]])
    output, triangles, _, receipt = _collapse_float32_return_edges(collinear, [[0, 1, 2]], 0, 0, [0, 2])
    assert receipt['collapsed_return_triangles'] == 0
    with pytest.raises(ValueError, match='zero-area'):
        validate_mesh_arrays(output, triangles)


def test_exact_contact_does_not_miss_a_large_triangle_with_a_distant_centroid():
    vertices=[[-10.,-1.,0.],[10.,-1.,0.],[10.,1.,0.]];faces=[[0,1,2]]
    for i in range(30):
        x=.01*(i%5);y=.01*(i//5);start=len(vertices)
        vertices.extend([[x,y,.1],[x+.002,y,.1],[x,y+.002,.1]]);faces.append([start,start+1,start+2])
    contact=SurfaceContact({'vertices':np.array(vertices),'faces':np.array(faces)})
    point=np.array([[.01,0.,.01]])
    approximate=contact.closest(point,candidates=8);exact=contact.closest_exact(point)
    assert approximate['distance'][0]>.08 and exact['distance'][0]==pytest.approx(.01)
    assert exact['faces'][0]==0 and np.max(abs(exact['points'][0]-[.01,0,0]))<1e-12


def observations_for(surface, frame, height, *, label=1, pattern=0, heldout=False, half_mask=False):
    size = 160
    camera = camera_model({'projection': 'orthographic', 'width': size, 'height': size,
                           'position': (frame['origin'] + frame['front'] * 2).tolist(),
                           'target': frame['origin'].tolist(), 'up': frame['up'].tolist(),
                           'world_height_m': height * 1.9})
    render = rasterize_mesh(surface['vertices'], surface['faces'], camera)
    mask = render['face_ids'] >= 0
    yy, xx = np.mgrid[:size, :size]
    if pattern == 0:
        value = 53 + 20 * np.sin(xx * .71 + yy * .12)
    elif pattern == 1:
        value = 71 + 24 * np.sin(xx * .13 + yy * .78)
    else:
        value = np.full((size, size), 128.)
    rgb = np.stack([value + 13, value, value - 11], axis=2).clip(0, 255).astype(np.uint8)
    rgb[~mask] = 255
    labels = np.where(mask, label, 0).astype(np.uint8)
    if half_mask:
        labels[:, :size // 2] = 0
    views = [{'id': 'front', 'camera': camera, 'mask': mask}]
    images, categories = [rgb], [labels]
    if heldout:
        views.append({'id': 'excluded_observation', 'role': 'heldout', 'camera': camera, 'mask': mask})
        images.append(np.full_like(rgb, 240))
        categories.append(np.full_like(labels, label))
    obs = DetailObservations(views, images, categories, support=surface, face_height=height)
    return obs, views, images, categories


@pytest.mark.parametrize('index', [0, 1])
def test_groom_binds_to_actual_triangles_and_stays_outside_both_head_shapes(index):
    surface, frame, height, _, _ = shape_case(index)
    before = {k: v.copy() for k, v in surface.items()}
    obs, _, images, categories = observations_for(surface, frame, height)
    image_before, labels_before = images[0].copy(), categories[0].copy()
    result = grow_surface_fibres(surface, obs, frame=frame, face_height=height, count=180, seed=73)
    part, report = result['part'], result['report']
    assert part is not None and report['fibres'] > 80
    for key in surface:
        assert np.array_equal(surface[key], before[key])
    assert np.array_equal(images[0], image_before) and np.array_equal(categories[0], labels_before)
    anchor = part['attachment']
    actual = np.einsum('nj,nji->ni', anchor['barycentric'], surface['vertices'][surface['faces'][anchor['triangle_indices']]])
    assert np.max(np.linalg.norm(actual - anchor['points'], axis=1)) < 1e-12
    assert np.all(anchor['barycentric'] >= 0) and np.allclose(anchor['barycentric'].sum(1), 1)
    delivered = trimesh.Trimesh(part['vertices'], part['faces'], process=False)
    assert delivered.is_watertight and delivered.is_winding_consistent
    assert delivered.volume > 0 and np.isfinite(part['vertices']).all() and np.isfinite(part['normals']).all()
    assert np.min(np.linalg.norm(part['normals'], axis=1)) > .99
    # Independent convex half-space test against the input triangles.  A point
    # outside any outward triangle plane is outside this convex support mesh.
    sample = part['vertices'][::max(1, len(part['vertices']) // 350)]
    tri = surface['vertices'][surface['faces']]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    separation = np.einsum('pfi,fi->pf', sample[:, None] - tri[None, :, 0], normal)
    assert separation.max(1).min() >= -height * 1e-7
    assert report['minimum_cross_section_plane_clearance_m'] > 0
    assert report['root_surface_max_error_m'] < 1e-12
    source_colors = set(map(tuple, images[0].reshape(-1, 3)))
    assert all(tuple(c) in source_colors for c in np.unique(part['texture_rgb'].reshape(-1, 3), axis=0))
    assert np.max(np.linalg.norm(np.diff(part['guide_paths'], axis=1), axis=2)) < height * .03


def test_source_pixels_orientation_and_semantic_changes_change_the_actual_groom():
    surface, frame, height, _, _ = shape_case(0)
    a, *_ = observations_for(surface, frame, height, pattern=0)
    b, *_ = observations_for(surface, frame, height, pattern=1)
    masked, views, _, _ = observations_for(surface, frame, height, half_mask=True)
    first = grow_surface_fibres(surface, a, frame=frame, face_height=height, count=120, seed=5)
    changed = grow_surface_fibres(surface, b, frame=frame, face_height=height, count=120, seed=5)
    restricted = grow_surface_fibres(surface, masked, frame=frame, face_height=height, count=120, seed=5)
    assert first['report']['colors_sha256'] != changed['report']['colors_sha256']
    assert first['report']['geometry_sha256'] != changed['report']['geometry_sha256']
    xy, _ = project_points(restricted['part']['attachment']['points'], views[0]['camera'])
    assert np.min(np.rint(xy[:, 0])) >= views[0]['camera']['width'] // 2
    heldout, *_ = observations_for(surface, frame, height, heldout=True)
    unchanged = grow_surface_fibres(surface, heldout, frame=frame, face_height=height, count=120, seed=5)
    assert first['report']['geometry_sha256'] == unchanged['report']['geometry_sha256']
    assert first['report']['colors_sha256'] == unchanged['report']['colors_sha256']


@pytest.mark.parametrize('index', [0, 1])
def test_facial_fibres_need_real_local_photo_contrast_and_attached_anatomy(index):
    surface, frame, height, _, _ = shape_case(index)
    flat, _, images, _ = observations_for(surface, frame, height, label=3, pattern=2)
    region = [np.ones(images[0].shape[:2], bool)]
    absent = grow_surface_fibres(surface, flat, frame=frame, face_height=height, kind='beard',
                                regions=region, count=100, seed=19)
    assert absent['part'] is None
    assert absent['report']['status'] == 'no_observed_facial_fibre_contrast'
    observed, *_ = observations_for(surface, frame, height, label=3, pattern=0)
    actual = grow_surface_fibres(surface, observed, frame=frame, face_height=height, kind='beard',
                                regions=region, count=100, seed=19)
    assert actual['part'] is not None
    assert actual['report']['root_surface_max_error_m'] < 1e-12
    assert actual['report']['minimum_cross_section_plane_clearance_m'] > 0
    assert actual['report']['length_range_m'][1] < height * .006


@pytest.mark.parametrize('index', [0, 1])
def test_eye_components_form_one_continuous_outward_sphere_in_both_frames(index):
    _, frame, height, rotation, origin = shape_case(index)
    radius = height * .083
    centre = origin + rotation @ np.array([.027, -.025, .012])
    globe = trimesh.creation.icosphere(subdivisions=3, radius=radius)
    globe.vertices += centre
    before = np.asarray(globe.vertices).copy()
    result = build_eye_components({'vertices': globe.vertices, 'faces': globe.faces}, frame=frame, sectors=64)
    parts, report = result['parts'], result['report']
    assert np.array_equal(globe.vertices, before)
    assert report['shared_boundary_max_error_m'] == 0
    assembled = []
    for part in parts.values():
        assert np.max(np.abs(np.linalg.norm(part['vertices'] - centre, axis=1) - radius)) < 1e-11
        outward = part['vertices'] - centre
        assert np.all(np.sum(part['normals'] * outward, axis=1) > 0)
        triangle = part['vertices'][part['faces']]
        cross = np.cross(triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0])
        assert np.all(np.sum(cross * (triangle.mean(1) - centre), axis=1) > 0)
        assembled.append(trimesh.Trimesh(part['vertices'], part['faces'], process=False))
    combined = trimesh.util.concatenate(assembled)
    combined.merge_vertices()
    assert combined.is_watertight and combined.is_winding_consistent
    assert len(combined.split()) == 1
    assert combined.volume == pytest.approx(4 * np.pi * radius ** 3 / 3, rel=.012)
    assert np.array_equal(parts['pupil']['boundary_last'], parts['iris']['boundary_first'])
    assert np.array_equal(parts['iris']['boundary_last'], parts['sclera']['boundary_first'])


def test_eye_gaze_uses_current_camera_iris_observation_without_translating_the_globe():
    surface, frame, height, _, _ = shape_case(0)
    obs, views, _, _ = observations_for(surface, frame, height, label=3)
    centre, radius = np.array([0, -.03, 0]), .014
    globe = trimesh.creation.icosphere(subdivisions=2, radius=radius)
    globe.vertices += centre
    axis = frame['front'] + frame['right'] * .14 + frame['up'] * .09
    axis /= np.linalg.norm(axis)
    xy, _ = project_points((centre + axis * radius)[None], views[0]['camera'])
    detection = np.zeros((478, 3))
    detection[468, :2] = xy[0]
    pixel_radius = views[0]['camera']['fx'] * radius * .45
    detection[469:473, :2] = xy[0] + np.array([[1, 0], [0, 1], [-1, 0], [0, -1]]) * pixel_radius
    result = build_eye_components({'vertices': globe.vertices}, frame=frame, observations=obs,
                                  detected_landmarks=[detection], sectors=48)
    assert result['report']['gaze_from_observed_iris']
    assert np.allclose(result['report']['axis'], axis, atol=1e-9)
    assert np.allclose(result['report']['centre_m'], centre, atol=1e-12)
    assert result['report']['iris_radius_m'] == pytest.approx(radius * .45)
    assert result['report']['shared_boundary_max_error_m'] == 0


def garment_case(index):
    _, frame, height, rotation, origin = shape_case(index)
    rows, cols = 23, 96
    phi = np.arange(cols) / cols * 2 * np.pi
    t = np.linspace(0, 1, rows)[:, None]
    # Distinct collar widths and shoulder proportions, plus a sloped neckline.
    rx = height * ((.95 if index == 0 else 1.18) - .35 * t)
    ry = height * ((.62 if index == 0 else .48) - .20 * t)
    zz = height * (-1.2 + .9 * t - .08 * t * np.cos(phi)[None])
    vertices = np.stack(np.broadcast_arrays(rx * np.sin(phi), -ry * np.cos(phi), zz), axis=2).reshape(-1, 3)
    faces = []
    for row in range(rows - 1):
        for col in range(cols):
            a, b = row * cols + col, row * cols + (col + 1) % cols
            faces.extend([[a, b, a + cols], [b, b + cols, a + cols]])
    mesh = trimesh.Trimesh(vertices @ rotation.T + origin, np.asarray(faces), process=False)
    if np.dot(np.asarray(mesh.face_normals)[0], rotation @ vertices[0]) < 0:
        mesh.invert()
    return {'vertices': np.asarray(mesh.vertices), 'faces': np.asarray(mesh.faces),
            'normals': np.asarray(mesh.vertex_normals)}, frame, height, np.arange((rows - 1) * cols, rows * cols)


@pytest.mark.parametrize('index', [0, 1])
def test_garment_layer_is_closed_and_bound_to_each_actual_neckline(index):
    surface, frame, height, neck = garment_case(index)
    before = surface['vertices'].copy()
    result = build_garment_layers(surface, frame=frame, face_height=height, skin_boundary_vertices=neck)
    assert result['report']['status'] == 'generated_with_geometric_checks'
    assert result['report']['method'].startswith('intrinsic geodesic cloth strip')
    facing = result['parts']['clothing_edge_facing']
    assert np.array_equal(surface['vertices'], before)
    anchors = facing['attachment']
    reconstructed = np.einsum('nj,nji->ni', anchors['barycentric'], surface['vertices'][surface['faces'][anchors['triangle_indices']]])
    assert np.max(np.linalg.norm(reconstructed - anchors['points'], axis=1)) < 1e-12
    # No unseen bottom cut was mistaken for a collar.  The root curve remains
    # within one input edge length of the real neck border.
    distance = np.min(np.linalg.norm(anchors['points'][:, None] - surface['vertices'][neck][None], axis=2), axis=1)
    assert distance.max() < height * .035
    mesh = trimesh.Trimesh(facing['vertices'], facing['faces'], process=False)
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.volume > 0
    assert result['report']['minimum_inside_clearance_m'] > 0
    assert result['report']['piping_watertight']
    from imaginery.reconstruction_surface import _nonadjacent_intersections_fcl
    for part in result['parts'].values():
        assert np.isfinite(part['vertices']).all() and np.isfinite(part['normals']).all()
        # Independent bundled FCL query verifies the production SAT check on
        # the actual export precision, including the return and stitch solids.
        assert len(_nonadjacent_intersections_fcl(part['vertices'].astype(np.float32), part['faces'])) == 0
    assert all(count == 0 for count in result['report']['nonadjacent_intersections'].values())
    assert result['report']['stitch_spacing_m'] == pytest.approx(height * .017)
    absent = build_garment_layers(surface, frame=frame, face_height=height, skin_boundary_vertices=[])
    assert absent['parts'] == {} and absent['report']['status'] == 'no_supported_neck_boundary'


@pytest.mark.parametrize('kind', ['skin', 'hair', 'clothing', 'eye'])
def test_material_detail_preserves_every_source_pixel_and_has_bounded_maps(kind, tmp_path):
    yy, xx = np.mgrid[:72, :96]
    rgb = np.stack([(xx * 7 + yy * 3) % 256, (xx * 3 + yy * 7) % 256, (xx * 5 + yy) % 256], axis=2).astype(np.uint8)
    before = rgb.copy()
    result = material_detail_maps(rgb, kind=kind)
    assert np.array_equal(rgb, before) and np.array_equal(result['base_color'], before)
    normal = result['normal'].astype(float) / 255 * 2 - 1
    assert np.allclose(np.linalg.norm(normal, axis=2), 1, atol=.008)
    assert np.min(normal[:, :, 2]) > .95
    low, high = result['report']['roughness_domain']
    assert result['roughness'].min() / 255 >= low - 1 / 255
    assert result['roughness'].max() / 255 <= high + 1 / 255
    altered = material_detail_maps(np.roll(rgb, 5, axis=0), kind=kind)
    assert not np.array_equal(result['normal'], altered['normal'])
    path = tmp_path / 'observed.png'
    Image.fromarray(rgb).save(path)
    before_file = hashlib.sha256(path.read_bytes()).hexdigest()
    saved = add_material_detail_maps({'path': path.name}, root=tmp_path, kind=kind)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before_file
    for spec in saved['textures'].values():
        assert (tmp_path / spec['path']).is_file()
        assert hashlib.sha256((tmp_path / spec['path']).read_bytes()).hexdigest() == spec['sha256']


def test_geometry_and_material_arrays_survive_real_glb_export_readback(tmp_path):
    from imaginery.assets import _accessor, _read_gltf, export_glb
    from imaginery.meshes import write_ply
    from imaginery.store import empty_project
    surface, frame, height, _, _ = shape_case(0)
    observations, *_ = observations_for(surface, frame, height)
    grown = grow_surface_fibres(surface, observations, frame=frame, face_height=height, count=24, seed=7)['part']
    globe = trimesh.creation.icosphere(subdivisions=2, radius=.013)
    eyes = build_eye_components({'vertices': globe.vertices}, frame=frame, sectors=32)['parts']
    parts = {'hair_strands': grown, **{'eye_' + name: value for name, value in eyes.items()}}
    source = empty_project('Portrait detail export witness')
    native_parts = []
    expected_triangles = 0
    for name, part in parts.items():
        path = tmp_path / (name + '.ply')
        write_ply(path, part['vertices'], part['faces'], normals=part['normals'], uv=part['uv'])
        image = tmp_path / (name + '.png')
        Image.fromarray(part['texture_rgb']).save(image)
        maps = add_material_detail_maps({'path': image.name}, root=tmp_path, kind=part['material_kind'], prefix=name)
        source['materials'][name] = {'id': name, 'type': 'principled', 'base_color': [1, 1, 1],
            'roughness': .5, 'metallic': 0, 'native': {'two_sided': False},
            'textures': {'base_color': {'path': image.name, 'color_space': 'srgb'}, **maps['textures']}}
        native_parts.append({'id': name, 'path': path.name, 'material': name})
        expected_triangles += len(part['faces'])
    source['entities'] = [{'id': 'detail', 'name': 'Detail', 'kind': 'mesh', 'visible': True,
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
        'material': 'hair_strands', 'params': {}, 'geometry': {'parts': native_parts, 'render_parts': True}}]
    output = tmp_path / 'detail.glb'
    export_glb(source, tmp_path, output, export_mode='static_snapshot', require_material_fidelity=True)
    doc, buffers, images = _read_gltf(output)
    triangles, vertices = 0, 0
    for mesh in doc['meshes']:
        for primitive in mesh['primitives']:
            position = _accessor(doc, buffers, primitive['attributes']['POSITION'])
            normal = _accessor(doc, buffers, primitive['attributes']['NORMAL'])
            indices = _accessor(doc, buffers, primitive['indices'])
            assert np.isfinite(position).all() and np.isfinite(normal).all()
            assert np.min(np.linalg.norm(normal, axis=1)) > .99
            assert indices.max() < len(position)
            triangles += indices.size // 3
            vertices += len(position)
    assert triangles == expected_triangles
    assert vertices >= sum(len(part['vertices']) for part in parts.values())
    used_materials = {primitive['material'] for mesh in doc['meshes'] for primitive in mesh['primitives']}
    assert len(used_materials) == len(parts)
    for material_id in used_materials:
        material = doc['materials'][material_id]
        assert 'normalTexture' in material
        assert 'metallicRoughnessTexture' in material['pbrMetallicRoughness']
        index = material['normalTexture']['index']
        data = images[doc['textures'][index]['source']]
        normal = np.asarray(Image.open(io.BytesIO(data)).convert('RGB'))
        assert normal[:, :, 2].min() >= 240


def test_contact_handles_triangle_edges_not_only_nearest_vertices():
    support = {'vertices': np.array([[0., 0., 0.], [2., 0., 0.], [0., 2., 0.]]), 'faces': np.array([[0, 1, 2]])}
    contact = SurfaceContact(support)
    query = contact.closest(np.array([[.4, .3, 1.], [1.5, 1.5, .5], [-1., .4, 0.]]))
    assert np.allclose(query['points'], [[.4, .3, 0], [1., 1., 0], [0., .4, 0]])
    assert np.allclose(query['barycentric'].sum(1), 1)
    assert np.all(query['barycentric'] >= 0)


def test_invalid_frame_and_inputs_fail_before_generating_geometry():
    with pytest.raises(ValueError, match='independent'):
        portrait_frame(frame={'right': [1, 0, 0], 'up': [2, 0, 0]})
    with pytest.raises(ValueError, match='uint8'):
        material_detail_maps(np.ones((16, 16, 3)))
    stretched = np.asarray(trimesh.creation.icosphere(subdivisions=2).vertices) * [1, 2, 1]
    with pytest.raises(ValueError, match='spherical'):
        build_eye_components({'vertices': stretched})


def test_actual_anatomy_facial_regions_own_masks_when_pil_and_observations_are_read_only():
    from imaginery.reconstruction_portrait import load_anatomy
    anatomy = load_anatomy()
    frame = portrait_frame(anatomy, anatomy['vertices'])
    surface = {'vertices': anatomy['vertices'], 'faces': anatomy['faces']}
    _, views, images, categories = observations_for(surface, frame, anatomy['face_height_m'], label=3)
    for array in [images[0], categories[0], views[0]['mask']]:
        array.flags.writeable = False
    original = categories[0].copy()
    for kind in ('brow', 'beard'):
        regions = facial_regions(anatomy, anatomy['vertices'], views, categories, kind)
        assert regions[0].flags.writeable and regions[0].dtype == bool
        assert regions[0].shape == categories[0].shape and regions[0].any()
        regions[0][0, 0] = not regions[0][0, 0]
    assert np.array_equal(categories[0], original)

"""Source-supported anatomical body deformation across metric scales and poses."""
import copy

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from imaginery.portrait_body_contact import conform_observed_garment_support
from imaginery.reconstruction import camera_model, rasterize_mesh
from imaginery.reconstruction_surface import surface_self_intersections


def _rings(z, width, depth, columns=64):
    angle = np.arange(columns) * (2*np.pi/columns)
    vertices = np.stack([width[:, None]*np.cos(angle), depth[:, None]*np.sin(angle),
                         np.broadcast_to(z[:, None], (len(z), columns))], axis=-1).reshape(-1, 3)
    faces = []
    for row in range(len(z)-1):
        for col in range(columns):
            a = row*columns+col; b = row*columns+(col+1)%columns
            c = b+columns; d = a+columns
            faces.extend([[a, b, c], [a, c, d]])
    return vertices, np.asarray(faces, int)


def _case(case, garment_width=.80):
    height = [.14, .205][case]
    proportions = np.array([[1., 1., 1.], [1.16, .83, 1.09]][case])
    rotation = Rotation.from_euler('xyz', [[0, 0, 0], [27, -34, 58]][case], degrees=True).as_matrix()
    origin = np.array([.23, -.37, .18])
    levels = np.linspace(-1.3, 1.1, 49)
    knots = [-1.3, -.8, -.45, -.20, 0., .15, .6, .95, 1.1]
    width = np.interp(levels, knots, [1.15, 1.05, .65, .19, .22, .34, .4, .24, .03])
    depth = np.interp(levels, knots, [.48, .43, .30, .20, .20, .30, .34, .24, .03])
    local, faces = _rings(levels*height, width*height, depth*height)
    garment_levels = levels[levels <= -.4+1e-12]
    count = len(garment_levels)
    outer_local, outer_faces = _rings(garment_levels*height, width[:count]*height*garment_width,
                                     depth[:count]*height*.96)
    vertices = local*proportions @ rotation.T+origin
    outer = outer_local*proportions @ rotation.T+origin
    frame = {'origin': origin, 'right': rotation@[1., 0., 0.],
             'front': rotation@[0., -1., 0.], 'up': rotation@[0., 0., 1.]}
    anchor_rows = [int(np.argmin(abs(levels-value))) for value in [0., .15, .6, .95]]
    anchors = np.concatenate([row*64+np.array([0, 8, 16, 24, 32, 40, 48, 56]) for row in anchor_rows])
    skin_faces = faces[local[faces].mean(1)[:, 2] >= -.4*height]
    views, categories = [], []
    for name, position in [('front', [0., -4., -.1]), ('profile', [4., 0., -.1]),
                           ('back', [0., 4., -.1]), ('elevated', [0., -4., 2.2])]:
        camera = camera_model({'projection': 'orthographic', 'width': 192, 'height': 192,
                               'position': (np.asarray(position)*height @ rotation.T+origin).tolist(),
                               'target': (np.array([0., 0., -.1])*height @ rotation.T+origin).tolist(),
                               'up': frame['up'].tolist(), 'world_height_m': 3.0*height*proportions[2]})
        skin = rasterize_mesh(vertices, skin_faces, camera)
        garment = rasterize_mesh(outer, outer_faces, camera)
        mask = skin['mask'] | garment['mask']
        skin_visible = skin['mask'] & (skin['depth'] < garment['depth'])
        labels = np.where(mask, np.where(skin_visible, 3, 4), 0).astype(np.uint8)
        views.append({'id': name, 'role': 'fit', 'camera': camera, 'mask': mask})
        categories.append(labels)
    return {'vertices': vertices, 'faces': faces, 'outer': outer, 'outer_faces': outer_faces,
            'views': views, 'categories': categories, 'anchors': anchors,
            'height': height*proportions[2], 'frame': frame, 'local': local*proportions}


def _run(case):
    return conform_observed_garment_support(case['vertices'], case['faces'], case['outer'], case['outer_faces'],
                                           case['views'], case['categories'], case['anchors'], case['height'], case['frame'])


def _false_positives(case, vertices):
    counts = []
    for view in case['views']:
        body = rasterize_mesh(vertices, case['faces'], view['camera'])['mask']
        garment = rasterize_mesh(case['outer'], case['outer_faces'], view['camera'])['mask']
        counts.append(int(((body | garment) & ~view['mask']).sum()))
    return counts


@pytest.mark.parametrize('index', [0, 1])
def test_lower_prior_conforms_to_real_garment_without_changing_head_skin_or_topology(index):
    case = _case(index)
    before = copy.deepcopy(case)
    output, receipt = _run(case)
    assert receipt['changed_vertices'] > 100
    assert output.shape == case['vertices'].shape
    assert np.array_equal(case['vertices'], before['vertices'])
    assert np.array_equal(case['faces'], before['faces'])
    assert np.array_equal(case['outer'], before['outer'])
    for first, second in zip(case['views'], before['views']):
        assert first['camera'] == second['camera']
        assert np.array_equal(first['mask'], second['mask'])
    assert all(np.array_equal(a, b) for a, b in zip(case['categories'], before['categories']))
    np.testing.assert_array_equal(output[case['anchors']], case['vertices'][case['anchors']])
    superior = case['local'][:, 2] >= -.30*case['height']
    np.testing.assert_array_equal(output[superior], case['vertices'][superior])
    assert receipt['protected_displacement_max_m'] == 0.
    assert receipt['observed_skin_displacement_max_m'] == 0.
    assert receipt['semantic_anchor_displacement_max_m'] == 0.
    initial_cross = np.cross(case['vertices'][case['faces'][:, 1]]-case['vertices'][case['faces'][:, 0]],
                             case['vertices'][case['faces'][:, 2]]-case['vertices'][case['faces'][:, 0]])
    final_cross = np.cross(output[case['faces'][:, 1]]-output[case['faces'][:, 0]],
                           output[case['faces'][:, 2]]-output[case['faces'][:, 0]])
    assert np.all(np.einsum('ij,ij->i', initial_cross, final_cross) > 0)
    assert len(surface_self_intersections(output.astype(np.float32), case['faces'])) == 0
    original_fp, corrected_fp = _false_positives(case, case['vertices']), _false_positives(case, output)
    assert sum(original_fp) > 100
    assert sum(corrected_fp) < sum(original_fp)*.5


def test_source_garment_change_alters_delivered_positions_and_missing_evidence_keeps_prior():
    narrow = _case(0, .80)
    wide = _case(0, .90)
    first, first_receipt = _run(narrow)
    second, second_receipt = _run(wide)
    assert np.max(np.linalg.norm(first-second, axis=1)) > narrow['height']*.015
    assert first_receipt['source_identity']['outer_vertices'] != second_receipt['source_identity']['outer_vertices']
    missing = copy.deepcopy(narrow)
    missing['categories'] = [np.zeros_like(labels) for labels in missing['categories']]
    unchanged, receipt = _run(missing)
    np.testing.assert_array_equal(unchanged, missing['vertices'])
    assert receipt['status'] == 'not_applicable_no_observed_lower_garment_support'
    assert receipt['changed_vertices'] == 0


def test_actual_lower_skin_observation_is_fixed_and_heldout_clothing_cannot_authorize_change():
    case = _case(0)
    for labels in case['categories']:
        labels[labels == 4] = 2
        labels.setflags(write=False)
    output, receipt = _run(case)
    np.testing.assert_array_equal(output, case['vertices'])
    assert receipt['observed_skin_vertices'] > 100
    heldout = _case(0)
    for view in heldout['views']:
        view['role'] = 'heldout'
    output, receipt = _run(heldout)
    np.testing.assert_array_equal(output, heldout['vertices'])
    assert receipt['observed_garment_triangles'] == 0


def test_observed_skin_patch_is_exactly_fixed_while_adjacent_supported_prior_moves():
    case = _case(0)
    first = case['views'][0]
    rendered = rasterize_mesh(case['vertices'], case['faces'], first['camera'])
    yy, xx = np.mgrid[:first['camera']['height'], :first['camera']['width']]
    patch = first['mask'] & rendered['mask'] & (case['categories'][0] == 4) & (yy > 135) & (abs(xx-96) < 12)
    assert patch.sum() > 100
    observed_faces = np.unique(rendered['face_ids'][patch])
    observed_vertices = np.unique(case['faces'][observed_faces])
    case['categories'][0][patch] = 2
    output, receipt = _run(case)
    np.testing.assert_array_equal(output[observed_vertices], case['vertices'][observed_vertices])
    assert receipt['observed_skin_displacement_max_m'] == 0
    assert receipt['changed_vertices'] > 100
    assert np.max(np.linalg.norm(output-case['vertices'], axis=1)) > case['height']*.01


def test_one_active_orientation_constraint_does_not_freeze_distant_supported_body():
    from imaginery.portrait_detail import SurfaceContact

    case = _case(0, garment_width=.5)
    output, receipt = _run(case)
    # This unchanged ring fixture reaches the orientation barrier near its
    # fixed shoulder. The independently supported lower body can still move.
    lower = ((case['local'][:, 2] > -1.1*case['height'])
             & (case['local'][:, 2] < -.8*case['height']))
    garment = SurfaceContact({'vertices': case['outer'].astype(np.float32),
                              'faces': case['outer_faces']})
    delivered = output.astype(np.float32).astype(float)
    contact = garment.closest_exact(delivered[lower])
    outward = np.einsum('ij,ij->i', delivered[lower]-contact['points'], contact['normals'])
    assert len(outward) > 100
    assert np.max(outward) <= 0

    fixed = receipt['protected_vertex_ids']
    np.testing.assert_array_equal(output[fixed], case['vertices'][fixed])
    np.testing.assert_array_equal(output[case['anchors']], case['vertices'][case['anchors']])
    assert receipt['observed_skin_displacement_max_m'] == 0.
    assert receipt['semantic_anchor_displacement_max_m'] == 0.
    faces = case['faces']
    initial = case['vertices'].astype(np.float32).astype(float)
    before = np.cross(initial[faces[:, 1]]-initial[faces[:, 0]],
                      initial[faces[:, 2]]-initial[faces[:, 0]])
    after = np.cross(delivered[faces[:, 1]]-delivered[faces[:, 0]],
                     delivered[faces[:, 2]]-delivered[faces[:, 0]])
    ratio = np.einsum('ij,ij->i', before, after)/np.einsum('ij,ij->i', before, before)
    assert np.min(ratio) > .02
    assert len(surface_self_intersections(delivered, faces)) == 0

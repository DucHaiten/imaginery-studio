"""Scoped mesh edits keep native primitive indices and immutable input bytes."""
import copy
import hashlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.authoring_geometry import AuthoringMeshError, apply_mesh_edits, read_mesh_part
from imaginery.meshes import write_ply
from imaginery.store import empty_project, ProjectStore


def fixture_source(root, vertices=None, faces=None, *, parts=True):
    root.mkdir(parents=True, exist_ok=True)
    vertices = np.asarray(vertices if vertices is not None else [[-1, 0, -1], [1, 0, -1], [1, 0, 1], [-1, 0, 1]], dtype=float)
    faces = np.asarray(faces if faces is not None else [[0, 1, 2], [0, 2, 3]])
    uv = np.column_stack([np.linspace(0, 1, len(vertices)), np.linspace(.1, .9, len(vertices))])
    write_ply(root/'body.ply', vertices, faces, uv=uv)
    write_ply(root/'other.ply', [[3, 0, 0], [4, 0, 0], [3, 0, 1]], [[0, 1, 2]])
    source = empty_project('Native interactive geometry control')
    geometry = {'parts': [{'id': 'body', 'path': 'body.ply'}, {'id': 'other', 'path': 'other.ply'}], 'render_parts': True} if parts else {'path': 'body.ply'}
    source['entities'] = [{'id': 'object', 'kind': 'mesh', 'name': 'Object', 'material': 'default',
                           'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
                           'visible': True, 'parent': None, 'params': {}, 'tags': [], 'geometry': geometry}]
    source['camera'].update(position=[0, -4, 0], target=[0, 0, 0], up=[0, 0, 1], fov=45)
    return source


def mesh_edit(**kwargs):
    return {'entity_id': 'object', 'part_id': 'body', 'vertex_indices': [2], 'displacement_m': [.2, -.1, .15], **kwargs}


def test_scoped_edit_keeps_uv_faces_unselected_regions_and_original_files(tmp_path):
    from imaginery.authoring_geometry import _read
    from imaginery.snapshot import prepare_snapshot
    source = fixture_source(tmp_path)
    untouched = copy.deepcopy(source)
    original_bytes = (tmp_path/'body.ply').read_bytes()
    other_bytes = (tmp_path/'other.ply').read_bytes()
    before = _read(source['entities'][0]['geometry']['parts'][0], tmp_path)
    result = apply_mesh_edits(source, tmp_path, [mesh_edit(protected_vertex_indices=[0, 1, 3])])
    assert source == untouched
    edited = result['source']['entities'][0]['geometry']['parts'][0]
    after = _read(edited, tmp_path)
    assert np.array_equal(before['faces'], after['faces'])
    assert np.array_equal(before['uv'], after['uv'])
    assert np.array_equal(before['vertices'][[0, 1, 3]], after['vertices'][[0, 1, 3]])
    assert not np.array_equal(before['normals'], after['normals'])
    assert result['source']['entities'][0]['geometry']['parts'][1] == source['entities'][0]['geometry']['parts'][1]
    assert (tmp_path/'body.ply').read_bytes() == original_bytes
    assert (tmp_path/'other.ply').read_bytes() == other_bytes
    assert edited['artifact_sha256'] == hashlib.sha256((tmp_path/edited['path']).read_bytes()).hexdigest()
    assert edited['path'] != 'body.ply'
    report = result['measurements'][0]
    assert report['changed_vertex_indices'] == [2] and report['faces_unchanged']
    assert report['validation']['final_quality'] == 'not_assessed'
    assert report['validation']['adjacent_fans_included']
    compiled = prepare_snapshot(result['source'], tmp_path)
    assert compiled['entities'][0]['geometry']['parts'][0]['path'] == edited['path']
    again = apply_mesh_edits(source, tmp_path, [mesh_edit(protected_vertex_indices=[0, 1, 3])])
    assert again['geometry_basis'] == result['geometry_basis']


def test_native_pick_face_and_paged_vertex_reads_preserve_indices(tmp_path):
    source = fixture_source(tmp_path)
    source['entities'][0]['position'] = [2, 3, 4]
    page = read_mesh_part(source, tmp_path, entity_id='object', part_id='body', offset=1, limit=2, include_faces=True)
    assert page['vertex_indices'] == [1, 2] and page['next_offset'] == 3
    assert page['face_indices'] == [0, 1]
    assert np.array_equal(np.asarray(page['world_transform'])[:3, 3], [2, 3, 4])
    pick = read_mesh_part(source, tmp_path, entity_id='object', part_id='body', face_indices=[1])
    assert pick['vertex_indices'] == [0, 2, 3]
    assert pick['faces'] == [[0, 2, 3]]
    assert pick['sha256'] == page['sha256']
    with pytest.raises(AuthoringMeshError, match='part_id'):
        read_mesh_part(source, tmp_path, entity_id='object')


@pytest.mark.parametrize('change,match', [
    ({'vertex_indices': [2, 2]}, 'duplicates'),
    ({'vertex_indices': [4]}, 'range'),
    ({'vertex_indices': [True]}, 'integer'),
    ({'expected_mesh_sha256': '0'*64}, 'stale'),
    ({'displacement_m': [0, float('nan'), 0]}, 'finite'),
    ({'displacement_m': [0, 0, 0]}, 'No selected'),
    ({'protected_vertex_indices': [2]}, 'protected'),
])
def test_invalid_edit_is_rejected_without_candidate_artifacts(tmp_path, change, match):
    source = fixture_source(tmp_path)
    with pytest.raises(ValueError, match=match):
        apply_mesh_edits(source, tmp_path, [mesh_edit(**change)])
    assert not (tmp_path/'geometry'/'authoring').exists()


def test_float32_orientation_and_collapsed_triangle_are_rejected(tmp_path):
    source = fixture_source(tmp_path)
    args = {'entity_id': 'object', 'part_id': 'body', 'vertex_indices': [2]}
    with pytest.raises(AuthoringMeshError, match='orientation'):
        apply_mesh_edits(source, tmp_path, [{**args, 'positions_m': [[-2, 0, 0]]}])
    with pytest.raises(ValueError, match='zero-area'):
        apply_mesh_edits(source, tmp_path, [{**args, 'positions_m': [[1, 0, -1 + 1e-12]]}])


def test_affected_triangle_is_checked_against_unselected_geometry(tmp_path):
    v = [[0, 0, 0], [2, 0, 0], [0, 2, 0], [.5, .2, .2], [.5, 1.2, .2], [.5, .2, .6]]
    source = fixture_source(tmp_path, v, [[0, 1, 2], [3, 4, 5]])
    with pytest.raises(AuthoringMeshError, match='self-intersects'):
        apply_mesh_edits(source, tmp_path, [mesh_edit(vertex_indices=[0, 1, 2], displacement_m=[0, 0, .4])])


def test_shared_vertex_does_not_hide_a_folded_fan(tmp_path):
    # The moving triangle keeps its normal direction; excluding all adjacent
    # faces would nevertheless miss its intersection beyond shared vertex 0.
    v = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1.3, .2, -1], [1.3, .2, 1]]
    source = fixture_source(tmp_path, v, [[0, 1, 2], [0, 3, 4]])
    with pytest.raises(AuthoringMeshError, match='self-intersects'):
        apply_mesh_edits(source, tmp_path, [mesh_edit(vertex_indices=[3, 4], displacement_m=[-1, 0, 0])])


def test_legitimate_uv_seam_boundaries_do_not_become_false_self_intersections(tmp_path):
    v = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 0, 0], [1, 1, 0], [0, 1, 0]]
    source = fixture_source(tmp_path, v, [[0, 1, 2], [3, 4, 5]])
    result = apply_mesh_edits(source, tmp_path, [mesh_edit(vertex_indices=[2, 4], displacement_m=[0, 0, .1])])
    assert result['measurements'][0]['changed_vertex_indices'] == [2, 4]
    assert result['measurements'][0]['validation']['self_intersections'] == 0


def test_existing_unrelated_intersection_does_not_become_a_global_quality_claim(tmp_path):
    v = [[0, 0, 0], [1, 0, 0], [0, 1, 0],
         [3, 0, 0], [5, 0, 0], [3, 2, 0], [3.5, .2, -.2], [3.5, 1.2, -.2], [3.5, .2, .6]]
    source = fixture_source(tmp_path, v, [[0, 1, 2], [3, 4, 5], [6, 7, 8]])
    result = apply_mesh_edits(source, tmp_path, [mesh_edit(vertex_indices=[0], displacement_m=[-.1, 0, 0])])
    assert result['measurements'][0]['affected_face_indices'] == [0]
    assert 'same edited part' in result['measurements'][0]['validation']['scope']


def test_all_edits_validate_before_any_candidate_is_written(tmp_path):
    source = fixture_source(tmp_path)
    edits = [mesh_edit(), {'entity_id': 'object', 'part_id': 'other', 'vertex_indices': [0], 'displacement_m': [1, 0, 0]}]
    with pytest.raises(ValueError, match='zero-area'):
        apply_mesh_edits(source, tmp_path, edits)
    assert not (tmp_path/'geometry'/'authoring').exists()


def test_source_mesh_owner_is_updated_so_snapshot_cannot_restore_original_positions(tmp_path):
    from imaginery.authoring_geometry import _read
    from imaginery.snapshot import prepare_snapshot
    source = fixture_source(tmp_path, parts=False)
    original = _read(source['entities'][0]['geometry'], tmp_path)
    source['entities'][0]['params']['source_mesh'] = {name: None if original[name] is None else original[name].tolist()
                                                    for name in ('vertices', 'faces', 'normals', 'uv')}
    result = apply_mesh_edits(source, tmp_path, [{**mesh_edit(), 'part_id': None}])
    compiled = prepare_snapshot(result['source'], tmp_path)
    actual = _read(compiled['entities'][0]['geometry'], tmp_path)
    assert actual['vertices'][2, 0] == np.float32(1.2)
    assert compiled['entities'][0]['params']['source_mesh']['vertices'][2] == actual['vertices'][2].tolist()


def test_native_before_after_frames_consume_the_edited_part_without_touching_other_parts(tmp_path, monkeypatch):
    from imaginery.service import StudioService
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path/'resources'))
    project = tmp_path/'project'
    source = fixture_source(project)
    store = ProjectStore(project, source); store.save()
    service = StudioService(store)
    settings = {'backend': 'mitsuba', 'device': 'cpu', 'width': 48, 'height': 48,
                'spp': 4, 'seed': 17, 'max_depth': 2, 'integrator': 'path', 'denoise': False, 'aov': False}
    try:
        before_id = service.manager.submit(source, project, settings)
        before = service.manager.wait(before_id, 90)
        assert before['status'] == 'completed', before
        result = apply_mesh_edits(source, project, [mesh_edit(displacement_m=[.4, -.2, .3])])
        after_id = service.manager.submit(result['source'], project, settings)
        after = service.manager.wait(after_id, 90)
        assert after['status'] in {'completed', 'completed_stale'}, after
        with Image.open(Path(before['output_dir'])/'frame.png') as a, Image.open(Path(after['output_dir'])/'frame.png') as b:
            pixels_a, pixels_b = np.array(a.convert('RGB')), np.array(b.convert('RGB'))
        assert np.count_nonzero(np.any(pixels_a != pixels_b, axis=-1)) > 10
        import json
        actual = json.loads((Path(after['output_dir'])/'snapshot.json').read_text())
        actual_parts = actual['entities'][0]['geometry']['parts']
        assert actual_parts[0]['artifact_sha256'] == result['measurements'][0]['after_sha256']
        assert {k: v for k, v in actual_parts[1].items() if k != 'path'} == {k: v for k, v in source['entities'][0]['geometry']['parts'][1].items() if k != 'path'}
        assert Path(actual_parts[1]['path']).read_bytes() == (project/'other.ply').read_bytes()
        assert actual_parts[0]['path'] != source['entities'][0]['geometry']['parts'][0]['path']
    finally:
        service.manager.close()

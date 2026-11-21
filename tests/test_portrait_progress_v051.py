"""Real mesh-stage replay across immutable checkpoints and Python processes.

The measured smooth fixtures exercise the production contact consumer. Raw
photo detection/fit/surfaces are exercised separately by the public capture.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import numpy as np
from PIL import Image
import pytest

from imaginery import portrait_progress as progress
from imaginery.assets import _read_mesh_source
from imaginery.meshes import write_ply
from imaginery.reconstruction_portrait import portrait_package
from imaginery.store import digest, empty_project


def fixture_checkpoint(root, *, inside=False):
    from test_portrait_detail_v051 import shape_case
    root.mkdir(parents=True, exist_ok=True)
    anatomy, frame, height, rotation, origin = shape_case(0)
    v, f, n = (np.asarray(anatomy[key]) for key in ('vertices', 'faces', 'normals'))
    if inside:
        hair = {'vertices': origin + (v - origin) * .5, 'faces': f.copy(), 'normals': n.copy()}
    else:
        selected = ((v[f].mean(1) - origin) @ frame['up']) > height * .06
        selected_faces = f[selected]; used = np.unique(selected_faces)
        mapping = np.full(len(v), -1, int); mapping[used] = np.arange(len(used))
        hair = {'vertices': (v + n * height * .008)[used], 'faces': mapping[selected_faces], 'normals': n[used]}
    for name, part in [('anatomy', anatomy), ('hair', hair)]:
        part['original_vertices'] = np.arange(len(part['vertices']))
        part['method'] = 'measured native ' + name + ' fixture'
    input_path = root / 'retained-source.png'; Image.new('RGB', (16, 16), (90, 120, 150)).save(input_path)
    _, manifest = portrait_package()
    state = {'progress_id': uuid.uuid4().hex, 'stage': 'surfaces', 'parent_checkpoint_id': None,
             'args': {'entity_id': 'editable_face', 'images': ['retained-source.png']},
             'context': {'views': [], 'timing': {}, 'surface': {
                 'parts': {'anatomy': anatomy, 'hair': hair}, 'fitted': v.copy(),
                 'anatomy': {'face_height_m': height, 'landmark_vertices': np.array([0, 1, 2])},
                 'face_envelope_receipt': {}, 'offset': height * .18}},
             'input_assets': [{'path': 'retained-source.png', 'sha256': progress._sha(input_path)}],
             'observation_assets': [], 'reference_identity': 'measured-contact-fixture',
             'model_identity': digest(manifest), 'implementation': progress._implementation(),
             'geometry': [], 'material_ids': [], 'preview_base': empty_project()['camera'], 'measurements': {}}
    source = empty_project('Editable real contact fixture')
    source['workflow'] = {'goal': 'retained measured target', 'criteria': {'original': True}}
    proposal = progress._publish_geometry(state, source, root)
    result = progress._save(state, proposal, root)
    return result


def edit_hair(source, root, *, reorder=False):
    source = copy.deepcopy(source)
    part = next(p for p in source['entities'][0]['geometry']['parts'] if p['id'] == 'hair')
    vertices, faces, normals, uv = _read_mesh_source(root / part['path'])
    vertices = np.asarray(vertices) + np.asarray(normals) * .0008
    if reorder:
        faces = np.asarray(faces)[::-1]
    path = root / 'geometry' / ('edited-topology.ply' if reorder else 'edited-hair.ply')
    write_ply(path, vertices, faces, normals=normals, uv=uv)
    part['path'] = str(path.relative_to(root)); part['artifact_sha256'] = progress._sha(path)
    return source, part, vertices


def test_real_contact_resume_uses_edited_mesh_in_new_process_and_relocated_project(tmp_path):
    first_root = tmp_path / 'original'
    checkpoint = fixture_checkpoint(first_root)
    metadata = checkpoint['result']
    assert digest(progress.inspect(metadata['progress_id'], first_root, checkpoint_id=metadata['checkpoint_id'])) == digest(metadata)
    edited, part, vertices = edit_hair(checkpoint['source'], first_root)
    before = {p.name: progress._sha(p) for p in (first_root / Path(metadata['checkpoint_path']).parent).iterdir()}
    relocated = tmp_path / 'relocated'; shutil.copytree(first_root, relocated)
    # The replay must not read the former project root or in-memory arrays.
    shutil.rmtree(first_root)
    request = relocated / 'request.json'
    request.write_text(json.dumps({'source': edited, 'progress_id': metadata['progress_id'], 'checkpoint_id': metadata['checkpoint_id']}))
    program = """
import json,sys
from pathlib import Path
from imaginery.portrait_progress import advance
root=Path(sys.argv[1]); request=json.loads((root/'request.json').read_text())
result=advance(request['progress_id'],request['source'],root,expected_checkpoint=request['checkpoint_id'])
(root/'replayed.json').write_text(json.dumps(result))
"""
    run = subprocess.run([sys.executable, '-c', program, str(relocated)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    replay = json.loads((relocated / 'replayed.json').read_text())
    assert replay['result']['stage'] == 'contacts' and not replay['result']['complete']
    consumed = next(g for g in replay['result']['measurements']['consumed_geometry'] if g['part_id'] == 'hair')
    expected, _, _, _ = _read_mesh_source(relocated / part['path'])
    assert consumed['sha256'] == part['artifact_sha256']
    assert consumed['consumed_positions_sha256'] == progress._array_identity(np.asarray(expected, float))['sha256']
    assert consumed['max_input_change_m'] > .0007
    receipt = replay['result']['measurements']['face_envelope']['layer_contact']['hair']
    assert receipt['actual_float32_self_intersection_pairs'] == 0
    delivered_part = next(p for p in replay['source']['entities'][0]['geometry']['parts'] if p['id'] == 'hair')
    delivered_vertices, _, _, _ = _read_mesh_source(relocated / delivered_part['path'])
    assert receipt['outer_vertices'] == len(expected)
    np.testing.assert_array_equal(delivered_vertices[:len(expected)], expected)
    assert replay['source']['workflow'] == edited['workflow']
    assert progress.inspect(metadata['progress_id'], relocated, checkpoint_id=metadata['checkpoint_id'])['stage'] == 'surfaces'
    for name, checksum in before.items():
        assert progress._sha(relocated / Path(metadata['checkpoint_path']).parent / name) == checksum
    assert not list((relocated / 'history' / 'portrait_progress').rglob('head.json'))


@pytest.mark.parametrize('change', ['missing_input', 'changed_input', 'implementation', 'checkpoint_array'])
def test_checkpoint_refuses_changed_dependencies_without_advancing(tmp_path, change):
    root = tmp_path / 'project'; checkpoint = fixture_checkpoint(root)
    metadata = checkpoint['result']; source_before = digest(checkpoint['source'])
    if change == 'missing_input':
        (root / 'retained-source.png').unlink()
    elif change == 'changed_input':
        with (root / 'retained-source.png').open('ab') as stream: stream.write(b'changed')
    elif change == 'implementation':
        state = progress._read(metadata['progress_id'], root, metadata['checkpoint_id'])
        state['implementation']['portrait_detail.py'] = '0' * 64
        metadata = progress._save(state, checkpoint['source'], root)['result']
    else:
        envelope = json.loads((root / metadata['checkpoint_path']).read_text())
        with (root / envelope['arrays']['path']).open('ab') as stream: stream.write(b'changed')
    with pytest.raises(ValueError, match='changed|missing'):
        progress.advance(metadata['progress_id'], checkpoint['source'], root, expected_checkpoint=metadata['checkpoint_id'])
    assert digest(checkpoint['source']) == source_before


def test_edit_cannot_silently_change_bound_triangle_correspondence(tmp_path):
    root = tmp_path / 'project'; checkpoint = fixture_checkpoint(root)
    edited, _, _ = edit_hair(checkpoint['source'], root, reorder=True)
    metadata = checkpoint['result']
    with pytest.raises(ValueError, match='correspondence'):
        progress.advance(metadata['progress_id'], edited, root, expected_checkpoint=metadata['checkpoint_id'])
    assert progress.inspect(metadata['progress_id'], root, checkpoint_id=metadata['checkpoint_id'])['stage'] == 'surfaces'


def test_real_contact_failure_retains_inspectable_editable_checkpoint(tmp_path):
    root = tmp_path / 'project'; checkpoint = fixture_checkpoint(root, inside=True)
    metadata = checkpoint['result']; before = digest(checkpoint['source'])
    with pytest.raises(progress.PortraitProgressError, match='entirely inside') as caught:
        progress.advance(metadata['progress_id'], checkpoint['source'], root, expected_checkpoint=metadata['checkpoint_id'])
    error = caught.value
    assert error.stage == 'contacts' and error.checkpoint_id == metadata['checkpoint_id']
    failure = json.loads((root / error.failure_path).read_text())
    assert failure['checkpoint_and_source_advanced'] is False
    retained = progress.inspect(metadata['progress_id'], root, checkpoint_id=metadata['checkpoint_id'])
    assert retained['stage'] == 'surfaces' and retained['resume_status'] == 'ready'
    assert all((root / part['path']).is_file() for part in retained['geometry'])
    assert digest(checkpoint['source']) == before


def test_stage_preserves_host_camera_material_binding_and_entity_metadata(tmp_path):
    root = tmp_path / 'project'; checkpoint = fixture_checkpoint(root)
    metadata = checkpoint['result']; authored = copy.deepcopy(checkpoint['source'])
    entity = authored['entities'][0]; entity['name'] = 'Host authored name'; entity['visible'] = False
    entity['tags'].append('retain_this'); entity['user_note'] = 'A retained editable checkpoint'
    material = metadata['material_ids'][0]
    authored['materials'][material]['roughness'] = .34
    authored['materials']['paint'] = {**copy.deepcopy(authored['materials'][material]), 'id': 'paint', 'base_color': [.8, .1, .2]}
    next(p for p in entity['geometry']['parts'] if p['id'] == 'hair')['material'] = 'paint'
    authored['camera']['position'] = [1.3, -1.4, 1.1]; authored['camera']['fov'] = 37
    result = progress.advance(metadata['progress_id'], authored, root, expected_checkpoint=metadata['checkpoint_id'])
    current = result['source']; updated = current['entities'][0]
    assert current['camera'] == authored['camera']
    assert current['materials'][material] == authored['materials'][material]
    assert next(p for p in updated['geometry']['parts'] if p['id'] == 'hair')['material'] == 'paint'
    for field in ('name', 'visible', 'tags', 'user_note'):
        assert updated[field] == entity[field]
    assert result['result']['preview_camera'] == metadata['preview_camera']


def test_reference_edit_is_not_silently_replaced_by_retained_observations(tmp_path):
    root = tmp_path / 'project'; checkpoint = fixture_checkpoint(root)
    changed = copy.deepcopy(checkpoint['source']); changed['reference_pipeline']['criteria'] = {'changed': True}
    metadata = checkpoint['result']
    with pytest.raises(ValueError, match='reference observations changed'):
        progress.advance(metadata['progress_id'], changed, root, expected_checkpoint=metadata['checkpoint_id'])


def test_array_codec_preserves_shapes_and_cannot_confuse_user_mapping_with_array_marker():
    arrays = {}; source = {'array': np.array([[1., 2., 3.]]), 'scalar': np.asarray(1.2),
                            'user_mapping': {'array': 'a0'}, 'integer_key': {1: 'retained'}}
    decoded = progress._decode(progress._encode(source, arrays), arrays)
    np.testing.assert_array_equal(decoded['array'], source['array'])
    assert decoded['scalar'].shape == () and decoded['user_mapping'] == {'array': 'a0'}
    assert decoded['integer_key'] == {1: 'retained'}
    with pytest.raises(ValueError, match='object arrays'):
        progress._encode(np.asarray([object()], dtype=object), {})

"""Execute the one host-reviewed local edit against the exact fit checkpoint."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.portrait_detail import portrait_frame
from imaginery.reconstruction import project_points
from imaginery.service import StudioService
from imaginery.store import ProjectStore

WORK = Path(__file__).resolve().parent
EXPECTED_CHECKPOINT = '68a1f39003094ee4a6fa63e676371a43'
EXPECTED_OBSERVATION = 'ec754ca1bc0a419dbbcb1bcfe2522d08'
ACTION = 'fresh-r2-host-mouth-corners-1mm-v1'


def save(name, value):
    (WORK / name).write_text(json.dumps(value, indent=2) + '\n')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def without_target_geometry(source):
    result = copy.deepcopy(source)
    result.pop('revision', None)
    next(e for e in result['entities'] if e['id'] == 'demo_portrait').pop('geometry')
    return result


service = StudioService(ProjectStore.open(WORK / 'project'))
try:
    saved = json.loads((WORK / 'latest-state.json').read_text())
    state = service.call('authoring.read', {'session_id': saved['session_id']})
    assert state['checkpoint_id'] == EXPECTED_CHECKPOINT
    assert state['review']['decision'] == 'revise'
    assert state['review']['observation_ids'] == [EXPECTED_OBSERVATION]
    source = service.call('scene.read', {'scope': 'full'})['result']
    entity = next(e for e in source['entities'] if e['id'] == 'demo_portrait')
    part = next(p for p in entity['geometry']['parts'] if p['id'] == 'anatomy')
    mapping = entity['geometry']['authoring']['semantic_landmarks']
    before = _read(part, WORK / 'project')
    all_vertices = np.empty((len(before['vertices']), 3), dtype=np.float64)
    public_pages = []
    offset = 0
    while True:
        page = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
            'entity_id': 'demo_portrait', 'part_id': 'anatomy', 'offset': offset, 'limit': 4096}})['geometry']
        assert page['sha256'] == before['sha256']
        assert np.array_equal(np.asarray(page['world_transform']), np.eye(4))
        all_vertices[np.asarray(page['vertex_indices'])] = page['vertices']
        public_pages.append(page)
        if page['next_offset'] is None:
            break
        offset = page['next_offset']
    assert np.array_equal(all_vertices, before['vertices'])
    save('mouth-public-read-pages.json', public_pages)
    anchors = np.array([mapping['face_' + str(i)]['vertex'] for i in range(468)])
    corners = [mapping['face_61']['vertex'], mapping['face_291']['vertex']]
    frame = portrait_frame({'landmark_vertices': anchors}, all_vertices)
    up, right = frame['up'], frame['right']
    midpoint = all_vertices[corners].mean(0)
    camera = json.loads((WORK / 'fit-before-receipt.json').read_text())['camera']
    pixels, depths = project_points(all_vertices[corners], camera)
    observation = next(o for o in state['observations'] if o['id'] == EXPECTED_OBSERVATION)
    picks = []
    for semantic, vertex, pixel, depth in zip(('face_61', 'face_291'), corners, pixels, depths):
        response = service.call('frame.pick', {'job_id': observation['job_id'], 'x': float(pixel[0]), 'y': float(pixel[1])})
        pick = response['pick']
        assert pick.get('entity_id') == 'demo_portrait' and pick.get('part_id') == 'anatomy', pick
        picks.append({'semantic': semantic, 'vertex': int(vertex), 'position_m': all_vertices[vertex].tolist(),
                      'projected_pixel': pixel.tolist(), 'camera_depth_m': float(depth), 'native_pick': pick})
    displacement = np.zeros_like(all_vertices)
    corner_regions = []
    for semantic, vertex in zip(('face_61', 'face_291'), corners):
        distances = np.linalg.norm(all_vertices - all_vertices[vertex], axis=1)
        t = np.clip(1 - distances / .010, 0, 1)
        weights = t * t * (3 - 2 * t)
        side = float(np.sign(np.dot(all_vertices[vertex] - midpoint, right)))
        assert side != 0
        displacement += weights[:, None] * (.001 * up + .000166667 * side * right)
        corner_regions.append({'semantic': semantic, 'center_vertex': int(vertex), 'radius_m': .010,
                               'side': side, 'selected_count': int(np.count_nonzero(weights)),
                               'falloff': 'smoothstep(1-distance/radius)'})
    selected = np.flatnonzero(np.linalg.norm(displacement, axis=1) > 0)
    unselected = np.setdiff1d(np.arange(len(all_vertices)), selected)
    candidate = (all_vertices + displacement).astype(np.float32)
    changed = np.flatnonzero(np.any(candidate != before['vertices'], axis=1))
    faces = before['faces']
    affected = np.flatnonzero(np.isin(faces, changed).any(axis=1))
    old_tri = before['vertices'][faces[affected]].astype(float)
    new_tri = candidate[faces[affected]].astype(float)
    n0 = np.cross(old_tri[:, 1] - old_tri[:, 0], old_tri[:, 2] - old_tri[:, 0])
    n1 = np.cross(new_tri[:, 1] - new_tri[:, 0], new_tri[:, 2] - new_tri[:, 0])
    dot = np.einsum('ij,ij->i', n0, n1)
    cosine = dot / np.maximum(np.linalg.norm(n0, axis=1) * np.linalg.norm(n1, axis=1), np.finfo(float).tiny)
    proposal = {'authorization_checkpoint': EXPECTED_CHECKPOINT, 'authorization_observation': EXPECTED_OBSERVATION,
                'source_mesh_sha256': before['sha256'], 'semantic_picks': picks,
                'frame': {k: np.asarray(v).tolist() for k, v in frame.items()}, 'regions': corner_regions,
                'selected_count': len(selected), 'selected_vertex_indices': selected.tolist(),
                'upward_m': .001, 'outward_m': .000166667, 'outward_definition': 'Lateral away from mouth midpoint along the fitted facial right axis',
                'float32_precheck': {'changed_vertices': len(changed), 'affected_triangles': len(affected),
                    'reversed_triangle_ids': affected[dot <= 0].tolist(), 'minimum_orientation_cosine': float(cosine.min()),
                    'max_displacement_m': float(np.linalg.norm(candidate.astype(float) - all_vertices, axis=1).max())}}
    save('mouth-edit-proposal.json', proposal)
    edits = [{'entity_id': 'demo_portrait', 'part_id': 'anatomy', 'expected_mesh_sha256': before['sha256'],
              'vertex_indices': selected.tolist(), 'positions_m': (all_vertices + displacement)[selected].tolist(),
              'protected_vertex_indices': unselected.tolist()}]
    save('mouth-edit-input.json', edits)
    save('mouth-edit-source-before.json', source)
    try:
        result = service.call('authoring.edit', {'session_id': state['session_id'],
            'base_revision': state['base_revision'], 'expected_checkpoint': state['checkpoint_id'],
            'action_id': ACTION, 'geometry_edits': edits})
    except Exception as exc:
        save('mouth-edit-rejected.json', {'type': type(exc).__name__, 'message': str(exc),
             'proposal': 'mouth-edit-proposal.json', 'public_state': service.call('authoring.read', {'session_id': state['session_id']}),
             'source_unchanged': source == service.call('scene.read', {'scope': 'full'})['result']})
        raise
    save('mouth-edit-public-response.json', result)
    save('latest-state.json', result)
    after_source = service.call('scene.read', {'scope': 'full'})['result']
    after_entity = next(e for e in after_source['entities'] if e['id'] == 'demo_portrait')
    after_part = next(p for p in after_entity['geometry']['parts'] if p['id'] == 'anatomy')
    after = _read(after_part, WORK / 'project')
    delta = after['vertices'].astype(float) - before['vertices'].astype(float)
    report = {'status': result['status'], 'checkpoint_before': EXPECTED_CHECKPOINT,
              'checkpoint_after': result['checkpoint_id'], 'session_id': state['session_id'],
              'before_sha256': before['sha256'], 'after_sha256': after['sha256'],
              'before_path': before['path'], 'after_path': after['path'],
              'selected_vertices': len(selected), 'changed_vertices': int(np.count_nonzero(np.any(delta != 0, axis=1))),
              'unselected_vertices': len(unselected), 'unselected_changed': int(np.count_nonzero(np.any(delta[unselected] != 0, axis=1))),
              'unselected_bitwise_equal': before['vertices'][unselected].tobytes() == after['vertices'][unselected].tobytes(),
              'faces_bitwise_equal': before['faces'].tobytes() == after['faces'].tobytes(),
              'uv_present_before': before['uv'] is not None, 'uv_present_after': after['uv'] is not None,
              'uv_bitwise_equal': (before['uv'] is None and after['uv'] is None) or (before['uv'] is not None and after['uv'] is not None and before['uv'].tobytes() == after['uv'].tobytes()),
              'old_asset_unchanged': sha(WORK / 'project' / before['path']) == before['sha256'],
              'source_outside_target_geometry_unchanged': without_target_geometry(source) == without_target_geometry(after_source),
              'max_actual_displacement_m': float(np.linalg.norm(delta, axis=1).max()),
              'max_actual_upward_m': float(np.max(delta @ up)),
              'corner_positions_after_m': after['vertices'][corners].tolist(),
              'corners_projected_after': project_points(after['vertices'][corners], camera)[0].tolist(),
              'native_validation_receipts': result['measurements'], 'final_quality': 'not_assessed'}
    assert report['unselected_bitwise_equal'] and report['faces_bitwise_equal'] and report['uv_bitwise_equal']
    assert report['old_asset_unchanged'] and report['source_outside_target_geometry_unchanged']
    save('mouth-edit-source-after.json', after_source)
    save('mouth-edit-receipt.json', report)
    print(json.dumps(report))
finally:
    service.manager.close()

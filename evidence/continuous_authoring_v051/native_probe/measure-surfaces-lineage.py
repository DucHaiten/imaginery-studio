"""Measure actual output positions against the retained input and subdivision."""
import hashlib
import json
from pathlib import Path

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery import portrait_progress
from imaginery.reconstruction_portrait import _anatomical_subdivision_polygons
from imaginery.reconstruction_surface import catmull_clark_operator
from imaginery.reconstruction import project_points
from imaginery.service import StudioService
from imaginery.store import ProjectStore

work = Path(__file__).resolve().parent
project = work / 'project'
edit = json.loads((work / 'mouth-edit-receipt.json').read_text())
prior = json.loads((work / 'surfaces-reopened-edited-checkpoint.json').read_text())
finished = json.loads((work / 'surfaces-advance.json').read_text())
assert finished['stage'] == 'surfaces' and finished['next_stage'] == 'contacts'
assert not finished.get('stage_error')
fit = portrait_progress._read(prior['producer']['progress_id'], project, prior['producer']['checkpoint_id'])
surface = portrait_progress._read(finished['producer']['progress_id'], project, finished['producer']['checkpoint_id'])
assert surface['stage'] == 'surfaces'
before = _read({'path': edit['before_path'], 'artifact_sha256': edit['before_sha256']}, project)
edited = _read({'path': edit['after_path'], 'artifact_sha256': edit['after_sha256']}, project)
matrix = np.asarray(prior['geometry']['world_transform'])
world_before = before['vertices'] @ matrix[:3, :3].T + matrix[:3, 3]
world_edited = edited['vertices'] @ matrix[:3, :3].T + matrix[:3, 3]
consumed = surface['measurements']['consumed_geometry']
consumed_body = next(r for r in consumed if r['part_id'] == 'anatomy')
consumed_sha = hashlib.sha256(world_edited.tobytes(order='C')).hexdigest()
assert consumed_body['sha256'] == edit['after_sha256']
assert consumed_body['consumed_positions_sha256'] == consumed_sha
assert np.array_equal(surface['context']['coarse_fitted'], world_edited)
polygons, _ = _anatomical_subdivision_polygons(fit['context']['anatomy'])
operator, _ = catmull_clark_operator(polygons, len(world_edited), levels=2)
refined_before = operator @ world_before
refined_edited = operator @ world_edited
linear_influence = operator @ (world_edited - world_before)
service = StudioService(ProjectStore.open(project))
try:
    state = service.call('authoring.read', {'session_id': finished['session_id']})
    assert state['checkpoint_id'] == finished['checkpoint_id'] and state['stage'] == 'surfaces'
    source = service.call('scene.read', {'scope': 'full'})['result']
    entity = next(e for e in source['entities'] if e['id'] == 'demo_portrait')
    part = next(p for p in entity['geometry']['parts'] if p['id'] == 'anatomy')
    actual = _read(part, project)
    anchors = entity['geometry']['authoring']['semantic_landmarks']
    ids = [anchors[name]['vertex'] for name in ('face_61', 'face_291')]
    read = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
        'entity_id': 'demo_portrait', 'part_id': 'anatomy', 'vertex_indices': ids}})
    assert np.array_equal(np.asarray(read['geometry']['vertices']), actual['vertices'][ids])
    lineage = np.asarray(surface['context']['surface']['parts']['anatomy']['original_vertices'])
    assert len(lineage) == len(actual['vertices'])
    valid = np.flatnonzero((lineage >= 0) & (lineage < len(refined_edited)))
    valid_lineage = lineage[valid]
    influence = np.linalg.norm(linear_influence[valid_lineage], axis=1) > 0
    influenced_output = valid[influence]
    influenced_lineage = valid_lineage[influence]
    residual = actual['vertices'][valid].astype(float) - refined_edited[valid_lineage]
    mouth_residual = actual['vertices'][influenced_output].astype(float) - refined_edited[influenced_lineage]
    camera = json.loads((work / 'fit-before-receipt.json').read_text())['camera']
    semantic = []
    for name, index in zip(('face_61', 'face_291'), ids):
        ancestor = int(lineage[index])
        row = operator.getrow(ancestor)
        body = actual['vertices'][index].astype(float)
        semantic.append({'name': name, 'output_vertex': int(index), 'refined_ancestor': ancestor,
            'coarse_vertex': int(fit['context']['anatomy']['landmark_vertices'][int(name[5:])]),
            'refined_from_unedited_input_m': refined_before[ancestor].tolist(),
            'refined_from_edited_input_m': refined_edited[ancestor].tolist(),
            'actual_delivered_position_m': body.tolist(),
            'predicted_edit_influence_m': linear_influence[ancestor].tolist(),
            'predicted_edit_influence_norm_m': float(np.linalg.norm(linear_influence[ancestor])),
            'actual_minus_unedited_refinement_m': (body - refined_before[ancestor]).tolist(),
            'actual_minus_unedited_refinement_norm_m': float(np.linalg.norm(body - refined_before[ancestor])),
            'extra_surface_stage_offset_m': (body - refined_edited[ancestor]).tolist(),
            'extra_surface_stage_offset_norm_m': float(np.linalg.norm(body - refined_edited[ancestor])),
            'actual_projected_pixel': project_points(body[None], camera)[0][0].tolist(),
            'subdivision_support_vertices': row.indices.tolist(), 'subdivision_support_weights': row.data.tolist()})
    report = {'schema': 'imaginery.authoring-downstream-lineage.v1', 'session_id': state['session_id'],
        'checkpoint_before': prior['checkpoint_id'], 'checkpoint_after': state['checkpoint_id'],
        'stage': 'surfaces', 'next_stage': 'contacts', 'contacts_stage_executed': False,
        'outer_layer_binding_executed': False,
        'garment_support_conform_executed': 'garment_support_conform' in surface['context']['surface']['face_envelope_receipt'],
        'resumed_in_new_process': True, 'public_mesh_sha_matched_before_advance': True,
        'consumed_geometry': consumed, 'independent_consumed_positions_sha256': consumed_sha,
        'consumed_positions_equal_edited_ply_world_positions': True,
        'consumed_position_max_error_m': float(np.max(np.linalg.norm(surface['context']['coarse_fitted'] - world_edited, axis=1))),
        'output_anatomy': {'path': actual['path'], 'sha256': actual['sha256'],
                           'vertices': len(actual['vertices']), 'triangles': len(actual['faces'])},
        'method': 'Apply the production two-level Catmull-Clark operator independently to original and edited Float32 PLY world positions, then compare with actual delivered surface coordinates through retained vertex lineage.',
        'counterfactual_scope': 'The unedited comparison is the linear anatomical refinement only; the full unedited envelope pipeline was not rerun.',
        'operator_shape': list(operator.shape), 'retained_refinement_lineage_vertices': len(valid),
        'additional_output_vertices_without_refinement_lineage': len(lineage) - len(valid),
        'edited_input_influence_output_vertices': len(influenced_output),
        'maximum_predicted_edit_influence_m': float(np.linalg.norm(linear_influence, axis=1).max()),
        'actual_surface_minus_edited_refinement': {'all_lineage_max_m': float(np.linalg.norm(residual, axis=1).max()),
            'edit_influenced_neighbourhood_max_m': float(np.linalg.norm(mouth_residual, axis=1).max()),
            'edit_influenced_neighbourhood_mean_m': float(np.linalg.norm(mouth_residual, axis=1).mean())},
        'semantic_mouth_corners': semantic, 'public_corner_read': read['geometry'],
        'surface_stage_receipt': surface['context']['surface']['face_envelope_receipt'],
        'geometry_parts': surface['geometry'], 'final_quality': 'not_assessed'}
    (work / 'surfaces-lineage-report.json').write_text(json.dumps(report, indent=2) + '\n')
    (work / 'surfaces-source.json').write_text(json.dumps(source, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('stage', 'contacts_stage_executed', 'consumed_position_max_error_m',
        'output_anatomy', 'operator_shape', 'edited_input_influence_output_vertices',
        'maximum_predicted_edit_influence_m', 'actual_surface_minus_edited_refinement', 'semantic_mouth_corners')}))
finally:
    service.manager.close()

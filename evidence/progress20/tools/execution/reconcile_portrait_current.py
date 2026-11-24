"""Reconcile completed primitive portrait consumers with the actual final review."""
from pathlib import Path
import hashlib
import json
import os
import sys

ROOT = Path('/home/agent/imaginery-5e2d/repo')
WORK = Path('/home/agent/imaginery-5e2d')
DISK = Path('/workspace/library-files/imaginery-task-5e2d')
AUTHOR = Path('/workspace/library-files/imaginery-task-565b/repo/evidence/portrait-surface-v051/current/author-final')
DELIVERY = DISK / 'portrait-delivery-final'
PAIR = DISK / 'portrait-critical-pair'
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
TIMES = [0.0, 0.317, 0.5208333333333334, 0.913, 1.3583673469387756, 1.8]
SOURCE_SHA = '1fc23cf51c53a57c89a063052cb2cd832fd3fedff388113907b27fa374207d0d'
EXITS = [
    'retained_portrait_source_identity_and_dependencies_verified',
    'current_portrait_front_profile_back_elevated_views_actually_reviewed',
    'one_owned_correction_preserves_manual_paint_and_unrelated_source',
    'portrait_native_glb_portable_surface_agreement',
    'same_sealed_observations_remeasured_after_causal_repair',
]
PRESERVATION_KEYS = {
    'one_extension_revision', 'old_faces_exact', 'old_parts_exact', 'old_geometry_parts_exact',
    'old_materials_exact', 'unrelated_entities_exact', 'attachments_exact', 'timeline_exact',
    'source_clock_exact', 'source_coefficients_exact', 'old_face_basis_exact', 'old_face_active_exact',
    'old_rest_vertices_exact', 'old_rest_normals_exact', 'old_rest_uv_exact',
    'old_skin_joint_indices_exact', 'old_skin_weights_exact', 'rig_exact', 'motions_exact',
    'pose_exact', 'root_translation_exact', 'deformation_exact',
}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    path = Path(path).absolute()
    return dict(path=str(path), sha256=sha(path), bytes=path.stat().st_size)


def verify(item):
    actual = record(item['path'])
    assert actual['sha256'] == item['sha256'] and actual['bytes'] == item['bytes'], item['path']
    return actual


def load(path):
    with Path(path).open() as stream:
        return json.load(stream)


def all_true(values):
    return bool(values) and all(value is True for value in values.values())


def main():
    sys.path.insert(0, str(ROOT / 'app'))
    os.environ['IMAGINERY_ROOT'] = str(ROOT)
    from imaginery.provenance import implementation_hash, verify_retained
    assert implementation_hash() == APP
    control = load(ROOT / 'docs/development/development_control.json')
    task = next(row for row in control['tasks'] if row['id'] == 'P2-PORTRAIT-SURFACE-01')
    assert task['exit_checks'] == EXITS
    contract_path = WORK / 'portrait/region-contract.json'
    assert sha(contract_path) == '21e15d92ca217372e8e872bdfd0d2099788881a5fb1c3f305874c1a25b0dfc57'
    contract = load(contract_path)
    assert contract['sample_times'] == TIMES

    author = load(AUTHOR / 'result.json')
    invocation = load(AUTHOR / 'invocation.json')
    preservation = load(AUTHOR / 'source-preservation.json')
    support = load(AUTHOR / 'support-placement.json')
    assert author['passed'] is True and author['application_sha256'] == invocation['application_sha256'] == APP
    assert author['source']['sha256'] == SOURCE_SHA
    verify(author['source'])
    verify(author['source_preservation']); verify(author['support_placement'])
    assert Path(author['source_preservation']['path']).resolve() == (AUTHOR / 'source-preservation.json').resolve()
    assert Path(author['support_placement']['path']).resolve() == (AUTHOR / 'support-placement.json').resolve()
    assert author['original_inputs_unchanged'] is True
    assert sha(WORK / 'portrait/source/project.json') == SOURCE_SHA
    for item in invocation['inputs']:
        verify(item)
    assert preservation['passed'] is True and all_true(preservation['checks'])
    assert set(preservation['checks']) == PRESERVATION_KEYS
    assert preservation['old_vertex_count'] == 16568 and preservation['old_triangle_count'] == 27316
    seams = preservation['seam_samples']
    assert [row['time_seconds'] for row in seams] == TIMES
    assert all(row['passed'] is True and row['old_posed_positions_exact'] is True and row['maximum_join_gap_m'] == 0.0 for row in seams)
    assert all(row['maximum_join_normal_component_difference'] <= 0.000001 for row in seams)
    assert preservation['support_is_the_only_related_entity_change'] is True
    assert preservation['support_geometry_and_material_exact'] is True
    assert support['sampled_nonpenetration'] is True and support['old_geometry_and_material_exact'] is True
    assert [row['time_seconds'] for row in support['placement_samples']] == TIMES
    assert all(row['support_gap_m'] >= 0 for row in support['placement_samples'])

    capture = load(DELIVERY / 'capture.json')
    assert capture['application_sha256'] == APP and capture['all_dependencies_internal'] is True
    assert capture['source_unchanged'] is True and capture['source']['sha256'] == SOURCE_SHA
    verify(capture['source']); verify(capture['captured_source']); verify_retained(capture['manifest'])
    for item in capture['dependencies']:
        verify(item)
        assert Path(item['path']).resolve().is_relative_to((DELIVERY / 'source').resolve())

    numeric = load(DELIVERY / 'numeric-summary.json')
    assert numeric['application_sha256'] == APP and numeric['passed'] is True and all_true(numeric['checks'])
    assert numeric['sample_times'] == TIMES
    assert numeric['config_sha256'] == sha(contract_path)
    assert numeric['native_png_and_exr_comparison_required_separately'] is True
    assert numeric['full_original_delivery_complete'] is False
    for item in [*numeric['consumers'].values(), *numeric['portable_samples']]:
        verify(item)
    glb_export = load(DELIVERY / 'glb-export.json')
    bundle_export = load(DELIVERY / 'bundle-export.json')
    for exported in (glb_export, bundle_export):
        assert exported['application_sha256'] == APP and exported['source_unchanged'] is True
        verify(exported['file']); verify(exported['source_before'])
        assert exported['source_before'] == capture['captured_source']
    restored = load(DELIVERY / 'reopened/result.json')
    assert restored['passed'] is True and restored['application_sha256'] == APP
    assert restored['all_dependencies_internal'] is True and restored['speech_references_exact'] is True
    assert restored['archive'] == bundle_export['file']
    verify(restored['source']); verify(restored['archive'])
    for item in restored['dependencies']:
        verify(item)
        assert Path(item['path']).resolve().is_relative_to((DELIVERY / 'reopened/project').resolve())
    consumers = {}
    for name in ('parent', 'attachments', 'support', 'materials'):
        path = DELIVERY / ('independent-' + name + '.json')
        value = load(path)
        call = load(DELIVERY / ('independent-' + name + '-invocation.json'))
        assert value['passed'] is True and call['passed'] is True and call['application_sha256'] == APP
        assert call['sample_times'] == TIMES and call['consumer_logic_changed'] is False
        assert call['sequence_caches_decoded_snapshots'] is False
        assert numeric['consumers'][name] == record(path)
        if 'checks' in value:
            assert all_true(value['checks'])
        if name == 'attachments':
            assert value['glb_sha256'] == glb_export['file']['sha256']
        else:
            artifact = value['glb'] if name == 'support' else value['artifact']
            verify(artifact)
            assert artifact == glb_export['file']
        verify(call['report'])
        assert call['report'] == record(path)
        consumers[name] = value
    assert [row['time_seconds'] for row in consumers['parent']['samples']] == TIMES
    portable = []
    fingerprint_comparisons = []
    for i, time_value in enumerate(TIMES):
        original = load(DELIVERY / 'samples' / ('sample-%02d' % i) / 'preparation.json')
        reopened = load(DELIVERY / 'portable-samples' / ('sample-%02d' % i) / 'result.json')
        assert original['passed'] is True and original['time_seconds'] == reopened['time_seconds'] == time_value
        assert original['application_sha256'] == reopened['application_sha256'] == APP
        assert reopened['passed'] is True and all_true(reopened['checks'])
        assert original['process_instance'] != reopened['process_instance']
        assert restored['process_instance'] != original['process_instance']
        assert original['source'] == capture['captured_source']
        assert numeric['portable_samples'][i] == record(DELIVERY / 'portable-samples' / ('sample-%02d' % i) / 'result.json')
        verify(original['fingerprints']); verify(reopened['portable_fingerprints'])
        original_values = load(original['fingerprints']['path'])
        portable_values = load(reopened['portable_fingerprints']['path'])
        assert original_values == portable_values
        original_canonical = json.dumps(original_values, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        portable_canonical = json.dumps(portable_values, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        assert original_canonical == portable_canonical
        fingerprint_comparisons.append({'time_seconds': time_value,
            'exact_mesh_hashes_and_material_values': True,
            'canonical_json_sha256': hashlib.sha256(original_canonical).hexdigest(),
            'serialized_json_byte_exact': original['fingerprints']['sha256'] == reopened['portable_fingerprints']['sha256'],
            'original': original['fingerprints'], 'portable': reopened['portable_fingerprints']})
        portable.append(reopened)

    pair = load(PAIR / 'comparison.json')
    assert pair['passed'] is True and pair['application_sha256'] == APP and all_true(pair['checks'])
    for key in ('original_contract', 'derived_contract', 'numeric_delivery'):
        verify(pair[key])
    assert pair['original_contract'] == record(contract_path)
    assert pair['numeric_delivery'] == record(DELIVERY / 'numeric-summary.json')
    derived = load(pair['derived_contract']['path'])
    expected_derived = dict(contract, observations=[contract['portable_observation']])
    assert derived == expected_derived
    pair_images = []
    pair_exrs = []
    for label in ('original', 'portable'):
        row = pair['observations'][label]
        verify(row['receipt'])
        receipt = load(row['receipt']['path'])
        assert receipt['passed'] is True and all_true(receipt['checks'])
        assert receipt['application_sha256'] == APP
        assert receipt == row['result']
        assert receipt['observation'] == contract['portable_observation']
        for key in ('png', 'linear_exr', 'metadata'):
            verify(receipt[key])
        pair_images.append(receipt['png'])
        pair_exrs.append(receipt['linear_exr'])
    for records in (pair_images, pair_exrs):
        assert records[0]['sha256'] == records[1]['sha256'] and records[0]['bytes'] == records[1]['bytes']

    review_path = WORK / 'portrait/independent-visual-review-final.json'
    review = load(review_path)
    assert review['passed'] is True and review['application_sha256'] == APP
    assert review['full_P2_complete'] is False and review['product_accepted'] is False
    assert review.get('reviewed_by') or review.get('reviewer')
    assert len(review['images']) == 10 and len(review['paired_observations']) == 4
    assert len(review['historical_baseline_equivalence']) == 4
    view_names = ('front', 'profile', 'back', 'elevated')
    expected_ids = {'current-' + stage + '-' + view for stage in ('baseline', 'after') for view in view_names}
    expected_ids.update(('critical-original', 'critical-portable'))
    images_by_id = {row['view_id']: row for row in review['images']}
    assert set(images_by_id) == expected_ids
    image_paths = set()
    for row in review['images']:
        verify(row); image_paths.add(str(Path(row['path']).resolve()))
        assert row['application_sha256'] == APP and row['directly_viewed_original_png'] is True
        for key in ('receipt', 'frame_metadata'):
            if row.get(key):
                verify(row[key])
    assert all(str(Path(row['path']).resolve()) in image_paths for row in pair_images)
    assert len(image_paths) == 10
    for label, item in zip(('original', 'portable'), pair_images):
        image = images_by_id['critical-' + label]
        assert (image['path'], image['sha256'], image['bytes']) == (item['path'], item['sha256'], item['bytes'])
    assert {row['view'] for row in review['paired_observations']} == set(view_names)
    for row in review['paired_observations']:
        view = row['view']
        assert row['before_view_id'] == 'current-baseline-' + view
        assert row['after_view_id'] == 'current-after-' + view
        assert row['before_image_sha256'] == images_by_id[row['before_view_id']]['sha256']
        assert row['after_image_sha256'] == images_by_id[row['after_view_id']]['sha256']
        assert row['application_sha256'] == APP
        assert row['camera_exact_match'] is True and row['time_seconds_exact_match'] is True
        assert row['dimensions_exact_match'] is True and row['baseline_frame_settings_match_contract'] is True
        assert row['time_seconds'] == 0.0
    assert {row['view'] for row in review['historical_baseline_equivalence']} == set(view_names)
    for row in review['historical_baseline_equivalence']:
        assert row['png_byte_exact'] is True and row['exr_byte_exact'] is True
        for key in ('current_png', 'historical_png', 'current_exr', 'historical_exr'):
            verify(row[key])
        for kind in ('png', 'exr'):
            assert row['current_' + kind]['sha256'] == row['historical_' + kind]['sha256']
            assert row['current_' + kind]['bytes'] == row['historical_' + kind]['bytes']
        current = images_by_id['current-baseline-' + row['view']]
        assert row['current_png']['sha256'] == current['sha256'] and row['current_png']['bytes'] == current['bytes']
    assert review['exact_pending_hair_task_quote'] == 'Small black gaps remain along the central forehead fringe in the front and elevated views.'

    first_driver = load(DISK / 'portrait-delivery-driver-final-b/driver-result.json')
    resumed_driver = load(DISK / 'portrait-delivery-driver-final-c/driver-result.json')
    assert first_driver['passed'] is False and resumed_driver['passed'] is True
    assert first_driver['application_sha256'] == resumed_driver['application_sha256'] == APP
    assert first_driver['harness_sha256'] == resumed_driver['harness_sha256'] == sha(WORK / 'portrait_delivery_processes_v4.py')
    assert first_driver['invocations'][-1]['phase'] == ['consume', '--consumer', 'materials']
    assert first_driver['invocations'][-1]['returncode'] == -9
    completed_phases = first_driver['invocations'][:-1] + resumed_driver['invocations']
    expected_phases = [['glb']] + [['sample', '--index', str(i)] for i in range(6)]
    expected_phases += [['consume', '--consumer', name] for name in ('parent', 'attachments', 'support', 'materials')]
    expected_phases += [['bundle'], ['reopen']] + [['portable-sample', '--index', str(i)] for i in range(6)] + [['audit']]
    assert [row['phase'] for row in completed_phases] == expected_phases
    assert all(row['returncode'] == 0 for row in completed_phases)

    evidence = [AUTHOR / name for name in ('result.json', 'invocation.json', 'capture.json', 'source-preservation.json', 'support-placement.json')]
    evidence += [contract_path, review_path, WORK / 'portrait/independent-visual-review-current-basis.json',
                 WORK / 'portrait/completed-front/original-invocation.json', DELIVERY / 'capture.json',
                 DELIVERY / 'numeric-summary.json', DELIVERY / 'glb-export.json', DELIVERY / 'bundle-export.json',
                 DELIVERY / 'reopened/result.json', PAIR / 'comparison.json', PAIR / 'contract-derivation.json', Path(__file__)]
    evidence += [DELIVERY / ('independent-' + name + suffix + '.json') for name in consumers for suffix in ('', '-invocation')]
    evidence += [DELIVERY / 'portable-samples' / ('sample-%02d' % i) / 'result.json' for i in range(6)]
    evidence += [DISK / name / 'driver-result.json' for name in ('portrait-delivery-driver-final-b', 'portrait-delivery-driver-final-c')]
    parent_parts = [part for row in consumers['parent']['samples'] for part in row['parts']]
    result = {
        'schema': 'imaginery.retained-portrait-current-qualification.v1',
        'task_id': 'P2-PORTRAIT-SURFACE-01', 'implementation_hash': APP,
        'passed': True, 'results': {name: True for name in EXITS},
        'scope': 'Original five bounded retained-portrait surface exits. Authored neck/shoulder continuation and related support placement, matched current native views, unchanged six-time independent GLB consumers, fresh portable fingerprints and a critical native PNG/EXR pair.',
        'evidence': [record(path) for path in evidence],
        'verified_authored_invocation_inputs': len(invocation['inputs']),
        'verified_current_capture_dependencies': len(capture['dependencies']),
        'source': record(WORK / 'portrait/source/project.json'),
        'captured_consumer_source': capture['captured_source'],
        'original_source_preservation_checks': preservation['checks'],
        'geometry': {'old_vertices_preserved': 16568, 'old_triangles_preserved': 27316,
                     'added_vertices': author['extension']['added_vertices'],
                     'added_triangles': author['extension']['added_triangles'],
                     'joined_source_edges': author['extension']['joined_source_edges'],
                     'maximum_join_gap_m': max(row['maximum_join_gap_m'] for row in seams),
                     'maximum_join_normal_component_difference': max(row['maximum_join_normal_component_difference'] for row in seams)},
        'support': {'only_related_entity_change': True, 'geometry_and_material_exact': True,
                    'vertical_translation_m': support['vertical_translation_m'],
                    'sampled_nonpenetration': True,
                    'maximum_sampled_gap_m': max(row['support_gap_m'] for row in support['placement_samples'])},
        'sample_times': TIMES, 'independent_parent_limits': consumers['parent']['limits'],
        'maximum_parent_position_error_m': max(row['position_max_m'] for row in parent_parts),
        'maximum_parent_normal_component_error': max(row['normal_component_max'] for row in parent_parts),
        'material_pixel_checks': consumers['materials']['checks'],
        'all_six_portable_native_fingerprints_exact': True,
        'fingerprint_comparison_scope': 'Exact mesh hashes and material values, using the original decoded-object comparison. JSON object key order is not geometry or material state.',
        'fingerprint_comparisons': fingerprint_comparisons,
        'critical_original_portable_png_byte_exact': pair['checks']['exact_png_bytes'],
        'critical_original_portable_linear_exr_byte_exact': pair['checks']['exact_linear_exr_bytes'],
        'actual_reviewed_png_count': len(review['images']),
        'four_historical_baselines_reproduced_exactly_on_current_application': True,
        'previous_failed_processes_preserved': True,
        'failed_driver_rewritten_as_success': False,
        'completed_original_delivery_phase_count': len(completed_phases),
        'orchestrator_note': 'Fresh bounded processes reuse the unchanged original consumer helpers. The lazy six-time sequence keeps both endpoints and every original off-key sample. The earlier failed driver remains failed; the subsequent driver completes its remaining phases.',
        'hair_frontier_observation': review['exact_pending_hair_task_quote'],
        'full_character_accepted': False, 'full_P2_complete': False, 'product_accepted': False,
    }
    assert implementation_hash() == APP
    output = WORK / 'final-evidence/portrait-current.json'
    with output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False); stream.write('\n')
    print(json.dumps(record(output)))


if __name__ == '__main__':
    main()

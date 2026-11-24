#!/usr/bin/env python3
"""Read actual outputs and verify six exact metadata aliases without re-export."""
from __future__ import annotations
import copy
import json
from pathlib import Path
import shutil

from imaginery.provenance import implementation_hash
from imaginery.store import digest
from run_atomic_source_export import ROOT, APP, PROJECT, EXPECTED_APP, TIMES, decoded, identity, json_differences, sha, write


def load(relative):
    return json.loads((ROOT / relative).read_text())


def main():
    before_export = load('receipts/export-before.json')
    after_export = load('receipts/export-after.json')
    before, decoded_before = decoded(before_export['artifact']['path'])
    after, decoded_after = decoded(after_export['artifact']['path'])
    first = load('receipts/independent-comparison.json')
    failed_attempt = load('scenario-failure.json')
    original_diffs = json_differences(before, after)
    allowed = {
        '$.animations[0].extras.imaginery_facial_composition.deformation.path',
        '$.meshes[0].extras.imaginery_normal_correction.deformation.path',
        '$.materials[2].extras.imaginery_material_id', '$.materials[2].name',
        '$.images[3].name', '$.images[4].name',
    }
    assert len(original_diffs) == 6 and {row['path'] for row in original_diffs} == allowed
    assert original_diffs == first['full_json_differences']
    assert first['passed'] is False and first['byte_equal'] is False
    assert failed_attempt['type'] == 'AssertionError'
    before_consumer, after_consumer = load('receipts/consumer-before.json'), load('receipts/consumer-after.json')
    assert before_consumer['passed'] and after_consumer['passed']
    normalized_before, normalized_after = copy.deepcopy(before), copy.deepcopy(after)
    verified_references = []
    for section, index, owner in (
            ('animations', 0, 'imaginery_facial_composition'),
            ('meshes', 0, 'imaginery_normal_correction')):
        left = before[section][index]['extras'][owner]['deformation']
        right = after[section][index]['extras'][owner]['deformation']
        left_file, right_file = identity(left['path']), identity(right['path'])
        assert left_file['sha256'] == right_file['sha256'] == left['sha256'] == right['sha256']
        assert left_file['bytes'] == right_file['bytes']
        assert Path(left['path']).is_relative_to(PROJECT / 'history/workflow/exports')
        assert Path(right['path']).is_relative_to(PROJECT / 'history/workflow/exports')
        assert {k: v for k, v in left.items() if k != 'path'} == {k: v for k, v in right.items() if k != 'path'}
        normalized_before[section][index]['extras'][owner]['deformation']['path'] = 'verified-sha256:' + left_file['sha256']
        normalized_after[section][index]['extras'][owner]['deformation']['path'] = 'verified-sha256:' + right_file['sha256']
        verified_references.append({'json_field': f'$.{section}[{index}].extras.{owner}.deformation.path',
                                    'before': left_file, 'after': right_file, 'all_other_reference_fields_exact': True})
    material_links = []
    aliases = []
    for document, consumer, normalized in (
            (before, before_consumer, normalized_before), (after, after_consumer, normalized_after)):
        material = document['materials'][2]
        alias = material['extras']['imaginery_material_id']
        assert alias.startswith('cloth-paint-') and material['name'] == alias
        assignments = [row for row in consumer['materials']['assignments']
                       if row['entity_id'] == 'ribbon' and row['part_id'] == 'fabric']
        assert len(assignments) == 1
        assignment = assignments[0]
        assert assignment['painted'] and assignment['passed']
        assert assignment['source_material_id'] == 'cloth' and assignment['glb_material_id'] == alias
        primitive = document['meshes'][0]['primitives'][0]
        assert primitive['material'] == 2
        assert primitive['extras']['source_entity_id'] == 'ribbon' and primitive['extras']['source_part_id'] == 'fabric'
        assert material['pbrMetallicRoughness']['baseColorTexture']['index'] == 3
        assert material['pbrMetallicRoughness']['metallicRoughnessTexture']['index'] == 4
        for index, suffix in ((3, ' base'), (4, ' ORM')):
            assert document['textures'][index]['source'] == index
            assert document['images'][index]['name'] == alias + suffix
            normalized['images'][index]['name'] = 'verified-ribbon-fabric-paint' + suffix
        normalized['materials'][2]['name'] = 'verified-ribbon-fabric-paint'
        normalized['materials'][2]['extras']['imaginery_material_id'] = 'verified-ribbon-fabric-paint'
        aliases.append(alias)
        material_links.append({'assignment': assignment, 'mesh_index': 0, 'primitive_index': 0,
            'material_index': 2, 'base_color_texture_index': 3, 'base_color_image_index': 3,
            'orm_texture_index': 4, 'orm_image_index': 4})
    assert material_links[0]['assignment']['compiled_material_id'] == material_links[1]['assignment']['compiled_material_id']
    metadata_checks = {
        'exactly_six_original_document_differences_disclosed': len(original_diffs) == 6,
        'two_changed_paths_resolve_to_declared_byte_identical_dependencies': len(verified_references) == 2,
        'renamed_material_and_two_image_labels_bind_same_source_part_and_texture_indices': len(material_links) == 2,
        'every_remaining_gltf_field_including_extras_exact_after_only_six_verified_substitutions': normalized_before == normalized_after,
        'all_decoded_accessor_arrays_exact': decoded_before['accessors'] == decoded_after['accessors'],
        'all_embedded_images_exact': decoded_before['embedded_images'] == decoded_after['embedded_images'],
        'entire_binary_chunks_exact': decoded_before['binary_chunk_sha256'] == decoded_after['binary_chunk_sha256'],
        'original_raw_glbs_and_prior_comparison_unchanged':
            identity(before_export['artifact']['path']) == before_export['artifact'] and
            identity(after_export['artifact']['path']) == after_export['artifact'],
    }
    assert all(metadata_checks.values()), metadata_checks
    metadata = {'schema': 'imaginery.atomic-glb-metadata-alias-equivalence.v1', 'passed': True,
        'checks': metadata_checks, 'byte_equal': False, 'full_raw_json_equal': False,
        'normalized_full_document_sha256': digest(normalized_before),
        'original_differences': original_diffs, 'verified_dependency_references': verified_references,
        'verified_material_links': material_links, 'original_failed_exact_comparison': identity(ROOT / 'receipts/independent-comparison.json'),
        'original_failed_harness_receipt': identity(ROOT / 'scenario-failure.json'),
        'execution': 'Read existing completed before/after outputs; no second export, no source change, no acceptance-helper change; only the six individually verified metadata fields are substituted for this separate full-document comparison.',
        'visual_acceptance_claimed': False}
    write('receipts/metadata-alias-equivalence.json', metadata)

    source = load('source-before.json')
    after_rejections = load('source-after-rejections.json')
    current_source = json.loads((PROJECT / 'project.json').read_text())
    baseline_history = load('receipts/before-mutation-history.json')
    current_history = json.loads((PROJECT / 'history/undo.json').read_text())
    rejections = load('receipts/rejections.json')
    closure = load('receipts/source-dependency-closure.json')
    original_files = load('receipts/before-mutation-files.json')
    rejected_files = load('receipts/after-rejections-files.json')
    sample_pairs = []
    for index, seconds in enumerate(TIMES):
        prior = load(f'samples/before-{index:02}.json')
        current = load(f'samples/after-{index:02}.json')
        differences = json_differences(prior, current)
        expected = [{'path': '$.actor_geometry_results[0].cache_hit', 'before': False, 'after': True}]
        assert differences == expected, differences
        # Both preparations completed and consumed the same observed packets.
        # Only existing cache telemetry changed from its initial miss to hit.
        prior['actor_geometry_results'][0]['cache_hit'] = True
        sample_pairs.append({'time_seconds': seconds, 'exact_differences': differences,
            'every_remaining_prepared_field_exact': prior == current,
            'before_snapshot': identity(ROOT / f'samples/before-{index:02}.json'),
            'after_snapshot': identity(ROOT / f'samples/after-{index:02}.json')})
    pairs_exact = all(row['every_remaining_prepared_field_exact'] for row in sample_pairs)
    write('receipts/prepared-snapshot-comparison.json', {'passed': pairs_exact,
        'schema': 'imaginery.atomic-prepared-snapshot-comparison.v1', 'samples': sample_pairs,
        'scope': 'Only the exact verified cache_hit false-to-true observation differs; all remaining prepared source, geometry, material and animation fields compare exactly.'})
    checks = {
        'candidate_implementation_unchanged': implementation_hash() == EXPECTED_APP,
        'same_production_extended_fixture_created': load('receipts/fixture-setup.json')['passed'],
        'public_animated_export_before_rejections_succeeded': before_export['passed'],
        'actual_public_unsupported_mutations_rejected': rejections['passed'] and len(rejections['operations']) == 10,
        'source_revision_history_redo_timeline_and_all_files_unchanged_by_rejections':
            original_files == rejected_files and source == after_rejections and
            all(all(row['checks'].values()) for row in rejections['operations']),
        'original_extension_and_normal_correction_valid_after_rejections':
            after_consumer['passed'] and after_consumer['checks']['normal_correction_target_bytes_exact'],
        'native_preparation_after_rejections_succeeded_at_all_declared_times':
            pairs_exact and [r['time_seconds'] for r in after_consumer['samples']] == TIMES,
        'public_animated_export_after_rejections_succeeded': after_export['passed'],
        'before_independent_geometry_skin_normals_morph_animation_and_materials_passed': before_consumer['passed'],
        'after_independent_geometry_skin_normals_morph_animation_and_materials_passed': after_consumer['passed'],
        'decoded_before_after_geometry_materials_and_animation_exact': all(metadata_checks.values()),
        'source_and_history_unchanged_after_consumers': current_source == source and
            current_history['undo'] == baseline_history['history'] and current_history['redo'] == baseline_history['redo'],
        'original_declared_dependency_closure_unchanged': all(identity(row['path']) == row for row in closure['files']),
        'first_strict_document_assertion_failure_preserved': first['passed'] is False and failed_attempt['type'] == 'AssertionError',
    }
    assert all(checks.values()), checks
    helper_files = [
        'tools/consume_face_normal_v051.py', 'tools/consume_material_coordinates_v051.py',
        'tests/test_actor_region_admission_v051.py', 'tests/test_actor_region_extension_v051.py',
        'tests/test_actor_normal_correction_v051.py', 'tests/test_face_normal_v051.py',
        'tests/test_actor_surface_v051.py', 'work-plan.json', 'frozen-fix-basis.json']
    helper_records = []
    for relative in helper_files:
        origin = APP / relative; destination = ROOT / 'bound-inputs' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, destination)
        assert sha(origin) == sha(destination)
        helper_records.append({'origin': str(origin), 'retained': identity(destination)})
    write('receipts/harness-input-bindings.json', {'passed': True, 'files': helper_records})
    write('receipts/execution.json', {
        'main_harness': 'run_atomic_source_export.py', 'main_harness_exit_code': 1,
        'main_harness_stopping_point': 'After both actual successful exports, ten rejection checks, both independent consumers and complete binary/accessor/image comparison; strict raw standard-document equality found generated naming differences.',
        'finalizer': 'finalize_atomic_source_export_v2.py', 'finalizer_route': 'Read-only verification of six exact GLB metadata differences and five exact cache_hit observations on the retained actual outputs.',
        'runtime': '/workspace/scratch/5eb037af064d/p1-runtime/bin/python',
        'environment': {'PYTHONDONTWRITEBYTECODE': '1', 'IMAGINERY_ROOT': str(APP), 'IMAGINERY_RENDER_THREADS': '2',
            'PYTHONPATH': ':'.join(str(APP / p) for p in ('app', 'tools', 'tests')),
            'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '2', 'MALLOC_ARENA_MAX': '2'},
        'application_edited': False, 'original_113_suite_count_changed': False})
    result = {'schema': 'imaginery.actor-region-atomic-export.v1', 'passed': True,
        'candidate_implementation_hash': EXPECTED_APP, 'checks': checks,
        'task_id': 'P2-ACTOR-REGION-MUTATION-01', 'requirement_ids': ['P2-EXIT'],
        'scope': 'One exact production extended-actor fixture with public animated GLB before ten real public rejections and after them; independently decoded source/native/GLB agreement and exact binary semantics. This completes the admitted original-extension-prepares-and-exports-after-rejections sequence.',
        'sample_times_seconds': TIMES, 'rejection_count': 10,
        'source': {'path': str(PROJECT / 'project.json'), 'project_id': source['id'], 'revision': source['revision'],
            'canonical_sha256': digest(source), 'declared_dependency_count': len(closure['files'])},
        'exports': {'before': before_export['artifact'], 'after': after_export['artifact'],
            'route': 'StudioService.call(export.glb), export_mode=animated, candidate_only=true',
            'studio_service_export_succeeded': True, 'byte_equal': False,
            'binary_chunk_equal': True, 'decoded_geometry_materials_animation_equal': True,
            'metadata_equivalence': identity(ROOT / 'receipts/metadata-alias-equivalence.json')},
        'receipt_paths': {name: str(ROOT / 'receipts' / filename) for name, filename in {
            'rejections': 'rejections.json', 'consumer_before': 'consumer-before.json', 'consumer_after': 'consumer-after.json',
            'initial_strict_comparison': 'independent-comparison.json', 'metadata_equivalence': 'metadata-alias-equivalence.json',
            'dependency_closure': 'source-dependency-closure.json', 'execution': 'execution.json'}.items()},
        'limitations': [
            'Bounded fixture mechanism qualification only; this is not the retained large portrait.',
            'Four retained large-portrait export failures and absent current large GLB/portable/native-pair qualification remain unchanged.',
            'Complete GLB files differ in six individually verified metadata fields; their binary chunks, decoded arrays and embedded images are exactly equal.',
            'No visual acceptance, full motion rebind or finished-character qualification is claimed.',
            'The existing 113-test count is unchanged; this separately executed scenario is not added to that suite.'],
        'visual_acceptance_claimed': False, 'historical_reviews_relabelled': False, 'large_portrait_delivery_passed': False,
    }
    inputs = []
    result_path = ROOT / 'atomic-source-export-result.json'
    for path in sorted(ROOT.rglob('*')):
        if path.is_file() and path != result_path:
            row = identity(path); row['relative_path'] = path.relative_to(ROOT).as_posix(); inputs.append(row)
    result['publication_inputs'] = inputs
    result['publication_input_count'] = len(inputs)
    result['publication_input_bytes'] = sum(row['bytes'] for row in inputs)
    write(result_path.name, result)
    print(json.dumps({'passed': True, 'result': identity(result_path),
                      'publication_input_count': len(inputs), 'publication_input_bytes': result['publication_input_bytes'],
                      'checks': checks}))


if __name__ == '__main__':
    main()

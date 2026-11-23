"""Freeze the bounded oral qualification decision and explicit publication selection."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

BASE = Path('/workspace/scratch/fd1dccedd6db')
WORK = BASE / 'oral_region_work'
EV = WORK / 'evidence/oral_region_v051'
HANDOFF = WORK / 'handoff_6793af9'
APP = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
LIMIT = 8_000_000


def read(path):
    return json.loads(Path(path).read_text())


def identity(path):
    path = Path(path)
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    try:
        label = str(path.relative_to(WORK))
    except ValueError:
        label = str(path)
    return {'path': label, 'bytes': path.stat().st_size, 'sha256': sha}


def write(path, obj):
    path = Path(path)
    content = json.dumps(obj, indent=2, ensure_ascii=False) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        assert path.read_text() == content, path
    else:
        path.write_text(content)


def transport(path):
    original = identity(path)
    directory = EV / 'retained-data/roundtrip'
    parts = []
    with path.open('rb') as stream:
        for i in range(1, 100):
            chunk = stream.read(LIMIT)
            if not chunk:
                break
            name = path.name + f'.part{i:03d}'
            target = directory / name
            assert not target.exists()
            target.write_bytes(chunk)
            parts.append({'filename': name, 'bytes': len(chunk),
                          'sha256': hashlib.sha256(chunk).hexdigest()})
    manifest = directory / (path.name + '.parts.json')
    write(manifest, {'schema': 'imaginery.binary-parts.v1', 'filename': path.name,
                     'bytes': original['bytes'], 'sha256': original['sha256'], 'parts': parts})
    output = BASE / 'oral_region_native/retention-proof-binary-roundtrip' / path.name
    assert not output.exists()
    command = [sys.executable, str(WORK / 'tools/reconstruct_binary_parts.py'),
               str(manifest), '--output', str(output)]
    result = json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)
    assert result['existing_output_verified'] is False
    assert result['sha256'] == original['sha256'] and result['bytes'] == original['bytes']
    assert result['verified_parts'] == len(parts)
    return {'schema': 'imaginery.oral-post-retention-record-transport.v051',
            'passed': True, 'original': original, 'parts_manifest': identity(manifest),
            'command': command, 'reconstruction': result, 'part_count': len(parts),
            'source_receipt_rewritten': False, 'original_record_modified': False}


def main():
    from imaginery.provenance import implementation_hash
    assert implementation_hash() == APP
    changed = read(HANDOFF / 'changed-files.json')
    for row in changed['files']:
        now = identity(WORK / row['path'])
        assert now['bytes'] == row['bytes'] and now['sha256'] == row['sha256'], row['path']
    assert len(changed['files']) == 18

    inode_transport = transport(EV / 'retention-independent-files.jsonl')
    write(EV / 'retention-independent-files-transport.json', inode_transport)
    wrapper = EV / 'post-retention-wrapper'
    old_md, old_txt = wrapper / 'README.archived.md', wrapper / 'README.archived.txt'
    assert not old_txt.exists()
    shutil.copyfile(old_md, old_txt)
    assert identity(old_md)['sha256'] == identity(old_txt)['sha256']
    write(wrapper / 'archived-readme-transport.json', {
        'schema': 'imaginery.oral-archived-wrapper-text-transport.v051',
        'original_in_archive': {'path': 'README.md', 'sha256': identity(old_md)['sha256']},
        'retained_local_markdown_copy': identity(old_md), 'plain_text_transport': identity(old_txt),
        'bytes_unchanged': True,
        'reason': 'A relocated historical Markdown wrapper has historical relative links; publish the same bytes as plain text and preserve the original archive path.'})
    for original, name in [
        (BASE / 'oral_region_native/finalize_retention_handoff_v051.py', 'finalize-retention-source.py'),
        (Path(__file__), 'assemble-handoff-source.py')]:
        destination = wrapper / name
        assert not destination.exists()
        shutil.copyfile(original, destination)
    shutil.copyfile(BASE / 'oral_region_native/retention-run.log', EV / 'retention-run.log')

    native = EV / 'attempt_d'
    follow = EV / 'attempt_d_continuation_a'
    original_native = BASE / 'oral_region_native/attempt_d'
    run = read(native / 'runner-result.json')
    summary = read(follow / 'summary.json')
    correction_path = EV / 'ownership_correction_d_recheck_a/correction-summary.json'
    correction = read(correction_path)
    final_review = read(follow / 'actual-native-final-review.json')
    mux = read(follow / 'speech-review-mux.json')
    retention = read(EV / 'retention-roundtrip.json')
    portable_parts = read(EV / 'portable-binary-parts-roundtrip.json')
    serialization = read(follow / 'serialization-failure.json')
    focused = read(EV / 'regressions/6793-focused.json')
    complement = read(EV / 'affected-regression-6793/summary.json')
    gate = read(EV / 'qualifier-regression-6793/summary.json')
    original_consumers = read(native / 'consumers.json')
    portable_consumers = read(follow / 'portable-result.json')['consumers']
    failed_predicates = [key for key, value in summary['checks'].items() if value is not True]
    replacement_name = 'native_protected_normals'
    checks = {
        'application_and_eighteen_owned_source_files_exact': implementation_hash() == APP,
        'original_native_exit_one_preserved': run['exit_code'] == 1 and run['inputs_unchanged'] is True,
        'original_native_summary_absent': not (native / 'summary.json').exists() and not (original_native / 'summary.json').exists(),
        'original_dependency_failure_retained': 'imageio_ffmpeg' in (EV / 'attempt_d_post_video_failure/original-run.log').read_text(),
        'continuation_serialization_failure_retained': serialization['original_continuation_exit_code'] == 1 and summary['finalization']['original_continuation_exit_code'] == 1,
        'summary_attributed_to_read_only_finalizer': summary['finalization']['native_artifacts_regenerated'] is False and identity(follow / 'finalization-source.py')['sha256'] == summary['finalization']['script']['sha256'],
        'only_diagnosed_original_normal_mask_predicate_is_false': len(summary['checks']) == 24 and failed_predicates == [replacement_name] and summary['passed'] is False,
        'all_other_twenty_three_predicates_pass': all(value is True for key, value in summary['checks'].items() if key != replacement_name),
        'independent_correction_replaces_only_diagnosed_predicate': correction['passed'] is True and correction['replaces_only_predicate'] == replacement_name and correction['other_continuation_failed_checks'] == [],
        'independent_correction_inputs_unchanged': correction['all_pinned_original_inputs_unchanged'] is True,
        'all_nine_samples_seven_native_and_two_portable_pairs_pass': correction['replacement']['original_sample_count'] == 9 and len(correction['replacement']['native_still_checks']) == 7 and all(correction['replacement']['native_still_checks'].values()) and len(correction['replacement']['portable_still_checks']) == 2 and all(correction['replacement']['portable_still_checks'].values()),
        'all_original_and_portable_glb_consumers_pass': all(v['passed'] is True for v in original_consumers.values()) and all(v['passed'] is True for v in portable_consumers.values()),
        'all_seven_media_checks_pass': mux['passed'] is True and len(mux['checks']) == 7 and all(mux['checks'].values()),
        'audio_extent_and_zero_content_offset_measured': mux['source_samples'] == 29952 and mux['decoded_pcm_correspondence']['compared_samples'] == 29952 and mux['decoded_pcm_correspondence']['peak_delay_samples'] == 0 and mux['decoded_pcm_correspondence']['lossless_pcm_identity_claimed'] is False,
        'actual_bounded_visual_review_passes': final_review['passed'] is True and all(final_review['checks'].values()),
        'visual_scope_remains_bounded': final_review['final_character_acceptance'] is False and final_review['natural_speech_acceptance'] is False and final_review['six_character_qualification_set_expanded'] is False,
        'portable_binary_parts_reconstruct_exactly': portable_parts['passed'] is True and all(portable_parts['checks'].values()),
        'archive_restore_all_eight_checks_pass': retention['passed'] is True and len(retention['checks']) == 8 and all(retention['checks'].values()),
        'all_restored_files_have_independent_inodes': read(EV / 'retention-independence.json')['passed'] is True and read(EV / 'retention-independence.json')['files_checked'] == 25063 and read(EV / 'retention-independence.json')['shared_source_inodes'] == [],
        'full_per_file_proofs_have_exact_transport': retention['full_proof_reconstruction']['exact_json_content_equal'] is True and inode_transport['passed'] is True,
        'only_verified_fresh_restore_removed': read(EV / 'retention-cleanup.json')['passed'] is True and not Path(read(EV / 'retention-cleanup.json')['path_removed']).exists(),
        'current_seventy_two_case_scope_passes': focused['exit_code'] == 0 and focused['input_files_unchanged'] is True and focused['result'].startswith('72 passed'),
        'separate_sixty_two_case_complement_passes': complement['passed'] is True and complement['counts'] == {'passed': 62, 'failed': 0, 'error': 0, 'skipped': 0} and complement['all_app_test_tool_inputs_unchanged'] is True,
        'current_twenty_seven_case_tool_gate_passes': gate['passed'] is True and gate['counts'] == {'tests': 27, 'failures': 0, 'errors': 0, 'skipped': 0} and gate['inputs_unchanged'] is True and gate['input_file_count'] == 254,
    }
    assert all(v is True for v in checks.values()), {k:v for k,v in checks.items() if v is not True}
    decision_path = WORK / 'qualification-receipts/oral-region-qualification-decision-v051.json'
    refs = [
        native / 'runner-result.json', EV / 'attempt_d_post_video_failure/failure.json',
        native / 'qualification-source.py', native / 'qualification-code/basis.json',
        follow / 'contract.json', follow / 'continuation-source.py', follow / 'serialization-failure.json',
        follow / 'serialization-failure.log', follow / 'finalization-source.py', follow / 'summary.json',
        correction_path, EV / 'ownership_correction_d/correction-summary.json',
        native / 'consumers.json', follow / 'portable-result.json', follow / 'speech-review-mux.json',
        follow / 'actual-native-final-review.json', EV / 'attempt_d_video_review/actual-decoded-video-review.json',
        EV / 'attempt_d_video_review/decoded-frame-identities.json',
        EV / 'retention-roundtrip.json', EV / 'retention-independence.json', EV / 'retention-cleanup.json',
        EV / 'retention-independent-files-transport.json', EV / 'portable-binary-parts-roundtrip.json',
        EV / 'regressions/6793-focused.json', EV / 'affected-regression-6793/summary.json',
        EV / 'qualifier-regression-6793/summary.json', wrapper / 'update.json']
    decision = {
        'schema': 'imaginery.oral-bounded-qualification-decision.v051',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'work_packages': ['WP04', 'WP06'],
        'passed': True, 'application_hash': APP,
        'scope': 'Reusable public source-backed oral binding, native jaw/dental motion, public speech clock, independent animated GLB consumers and exact portable replay on the retained head.',
        'checks': checks, 'evidence': [identity(p) for p in refs],
        'source_files': [{k:row[k] for k in ['path','bytes','sha256']} for row in changed['files']],
        'historical_outcomes': {
            'original_d': {'exit_code': 1, 'summary_present': False, 'native_artifacts_completed': True, 'failure_stage': 'post-video review mux dependency import'},
            'original_continuation': {'exit_code': 1, 'artifact_production_completed': True, 'failure_stage': 'summary serialization of NumPy bool scalars'},
            'later_finalizer_summary': {'passed': False, 'failed_predicates': failed_predicates, 'all_other_predicates_pass': True},
            'first_ownership_correction': {'passed': False, 'failure': 'literal source-versus-capture dependency comparison'},
            'accepted_ownership_correction': {'passed': True, 'replaces_only_predicate': replacement_name},
            'original_records_rewritten': False},
        'ownership_coverage': correction['replacement']['ownership'],
        'regression_scopes': {'current_application_focus': 72, 'separate_affected_complement': 62,
                              'final_tools_gate': 27, 'final_tools_includes_ownership_cases': 20,
                              'historical_overlapping_receipts_retained': True, 'unique_combined_test_count_claimed': False},
        'actual_visual_observation': 'All 7 native and 2 portable PNGs and all 175 decoded frames were reviewed. Largest sampled opening is at frame 119 followed by closure at 120. Frontal lower teeth remain partly occluded; the lower segment is visible obliquely and a lower row is visible during rounding.',
        'future_qualifier_full_native_rerun_claimed': False,
        'final_character_acceptance': False, 'natural_speech_acceptance': False,
        'six_character_qualification_set_expanded': False, 'full_master_goal_complete': False,
        'publication_performed': False, 'publication_owner': 'root',
        'remaining_blocker_for_this_bounded_handoff': None,
        'decision_producer': identity(wrapper / 'assemble-handoff-source.py')}
    write(decision_path, decision)

    index_path = WORK / 'docs/development/oral_region_work_index.json'
    index = read(index_path)
    index['status'] = 'bounded_qualification_complete_frozen_handoff_ready_for_root_publication'
    index['pending'] = []
    index['retention'] = {'state': 'archive_verified_and_all_files_independently_restored',
                          'manifest': 'evidence/oral_region_v051/retained-data-manifest.json',
                          'manifest_sha256': retention['manifest']['sha256'],
                          'proof': 'evidence/oral_region_v051/retention-roundtrip.json',
                          'proof_sha256': identity(EV / 'retention-roundtrip.json')['sha256'],
                          'archive_sha256': retention['pack']['archive_sha256'],
                          'archive_bytes': retention['pack']['archive_bytes'],
                          'archive_parts': retention['pack']['published_part_count'],
                          'retained_files': 25063, 'raw_exr_files': 248,
                          'post_retention_wrapper_update': 'evidence/oral_region_v051/post-retention-wrapper/update.json'}
    index['qualification_decision_sha256'] = identity(decision_path)['sha256']
    index['publication_performed_by_this_handoff'] = False
    index['remaining_blocker_for_this_bounded_handoff'] = None
    index_path.write_text(json.dumps(index, indent=2, ensure_ascii=False) + '\n')

    selected = set()
    def add(path):
        path = Path(path)
        assert path.is_file() and not path.is_symlink(), path
        assert path.stat().st_size <= LIMIT, (path, path.stat().st_size)
        assert '__pycache__' not in path.parts and path.suffix != '.pyc' and path.name != 'receipt.key'
        selected.add(str(path.relative_to(WORK)))
    def direct_files(directory, include_markdown=False):
        for p in sorted(directory.rglob('*')):
            if p.is_file() and not p.is_symlink() and '__pycache__' not in p.parts and p.suffix != '.pyc':
                if p.suffix.lower() != '.md' or include_markdown:
                    add(p)
    for row in changed['files']:
        add(WORK / row['path'])
    for path in [WORK/'docs/api/oral_region_v051.md', index_path, EV/'README.md', decision_path]:
        add(path)
    direct_files(EV / 'retained-data')
    for name in ['retained-data-manifest.json','retention-roundtrip.json','retention-independence.json',
                 'retention-cleanup.json','retention-independent-files-transport.json','retention-run.log',
                 'portable-binary-parts-roundtrip.json','staging-storage.json']:
        add(EV / name)
    direct_files(wrapper)
    for directory in ['attempt_d_post_video_failure','attempt_d_video_review',
                      'ownership_correction_d','ownership_correction_d_recheck_a',
                      'source-package','runtime-provenance','regressions','diagnostics','normal-support-diagnostics']:
        direct_files(EV / directory)
    for path in (native / 'candidates').iterdir():
        add(path)
    for path in (follow / 'candidates').iterdir():
        if path.suffix != '.zip':
            add(path)
    for name in ['rest-front','rest-mouth','interior-mouth','peak-mouth','peak-oblique','round-mouth','return-front']:
        for suffix in ['.png','-measurement.json','-oral-measurement.json','-native.json']:
            add(native / (name + suffix))
    for name in ['native-continuous.mp4','native-continuous.mp4.receipt.json','native-continuous.json',
                 'public-speech.wav','contract.json','clock.json','authored-source.json','before-bind-source.json',
                 'oral-bind.json','oral-source-inputs.json','public-speech-to-face.json','sample-measurements.json',
                 'consumers.json','animated-export.json','posed-export.json','source-total-rebind-observation.json',
                 'normal-owner-mask-diagnostic.json','runner-result.json','runner-command.json','runner-source.py',
                 'actual-native-still-review.json','actual-native-additional-still-review.json','video-export.json',
                 'qualification-source.py','qualification-code/basis.json']:
        add(native / name)
    for p in sorted(native.glob('sample-*-oral.json')):
        add(p)
    for name in ['portable-front','portable-interior-mouth']:
        for suffix in ['.png','-measurement.json','-oral-measurement.json','-native.json']:
            add(follow / (name + suffix))
    for name in ['native-speech-review.mp4','summary.json','contract.json','clock.json','portable-result.json',
                 'portable-export.json','portable-archive.json','portable-command.json','bundle.json',
                 'speech-review-mux.json','continuation-source.py','finalization-source.py','media-consumer-source.py',
                 'serialization-failure.json','serialization-failure.log','actual-native-final-review.json',
                 'copied-authoritative-source.json','parent-inventory.json','project-copy.json']:
        add(follow / name)
    for dirname in ['qualifier-regression-6793','affected-regression-6793']:
        for p in sorted((EV / dirname).iterdir()):
            if p.is_file() and p.suffix != '.md':
                add(p)
    for attempt in ['attempt_b','attempt_c','attempt_d']:
        for p in sorted((EV / 'ownership-validation' / attempt).iterdir()):
            if p.is_file():
                add(p)
    add(EV / 'ownership-supplement/retention-manifest.json')
    for attempt in ['attempt_b','attempt_c']:
        for p in sorted((EV / attempt).glob('*review*.json')):
            add(p)
        for p in sorted((EV / attempt).glob('*stop*.json')):
            add(p)
    selected = sorted(selected)
    rows = [identity(WORK / path) for path in selected]
    assert len(selected) == len(set(selected))
    assert all(row['bytes'] <= LIMIT for row in rows)
    assert 'tools/fetch_models_v050.py' not in selected
    assert not any(path.startswith('runtime/') for path in selected)
    assert not any(path.endswith('/README.archived.md') for path in selected)
    assert not any(path.endswith('/retention-independent-files.jsonl') for path in selected)
    assert not any(path.endswith('/oral-region.imaginery-3808aee36147.zip') for path in selected)
    for part in read(EV/'retained-data-manifest.json')['parts']:
        assert 'evidence/oral_region_v051/' + part['path'] in selected
    write(HANDOFF / 'selected-paths.json', selected)
    selected_manifest = {'schema': 'imaginery.oral-explicit-publication-selection.v051',
                         'application_hash': APP, 'file_count': len(rows),
                         'total_bytes': sum(row['bytes'] for row in rows),
                         'maximum_file_bytes': max(row['bytes'] for row in rows),
                         'per_blob_limit_bytes': LIMIT, 'files': rows,
                         'root_owned_files_excluded': ['tools/fetch_models_v050.py','tests/test_fetch_models_root_v051.py','README.md','runtime registration and model metadata','version/master/execution metadata','ocular continuation audit'],
                         'full_raw_evidence_tree_selected': False,
                         'archive_parts_include_all_retained_raw_files': True}
    write(HANDOFF / 'selected-files.json', selected_manifest)
    code_paths = {row['path'] for row in changed['files']}
    pending = [path for path in selected if path not in code_paths]
    write(HANDOFF / 'remaining-docs-evidence-paths.json', pending)
    handoff = {
        'schema': 'imaginery.oral-final-handoff.v051', 'frozen': True,
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'application_hash': APP,
        'predecessor_application_hash': changed['predecessor_hash'],
        'predecessor_publication_commit': '45a3715f611e18f5e3f38258d567943bb9ac81a3',
        'qualification_passed_for_bounded_scope': True, 'decision': identity(decision_path),
        'selection': identity(HANDOFF/'selected-files.json'),
        'selected_paths': identity(HANDOFF/'selected-paths.json'),
        'remaining_docs_evidence_paths': identity(HANDOFF/'remaining-docs-evidence-paths.json'),
        'file_count': len(rows), 'total_bytes': selected_manifest['total_bytes'],
        'maximum_file_bytes': selected_manifest['maximum_file_bytes'],
        'owned_code_files': 18, 'owned_application_files': 8,
        'root_already_integrated_owned_code': True,
        'retention_manifest': identity(EV/'retained-data-manifest.json'),
        'retention_roundtrip': identity(EV/'retention-roundtrip.json'),
        'archive_parts': retention['pack']['published_part_count'],
        'archive_bytes': retention['pack']['archive_bytes'],
        'archive_sha256': retention['pack']['archive_sha256'],
        'portable_transport_parts': 7, 'full_roundtrip_proof_transport_parts': 3,
        'inode_record_transport_parts': 2,
        'actual_visual_review': identity(follow/'actual-native-final-review.json'),
        'source_patch': identity(HANDOFF/'oral-region.patch'),
        'code_archive': identity(HANDOFF/'oral-region-code.tar.gz'),
        'source_manifest': identity(HANDOFF/'changed-files.json'),
        'regression_scope_counts': [72,62,27], 'historical_overlaps_not_summed': True,
        'preserved_failures': ['consumer_clock_failure_a','attempt_a','attempt_b','attempt_c','attempt_d original exit 1/no summary','continuation original serialization exit 1','ownership_correction_d first capture-context failure'],
        'remaining_blocker_for_this_bounded_handoff': None,
        'root_owned_work': 'Publication and integration metadata; no root fetcher, runtime registration, README, master, execution or version files are overwritten by this selection.',
        'final_character_acceptance': False, 'natural_speech_acceptance': False,
        'six_character_qualification_set_expanded': False, 'full_master_goal_complete': False,
        'future_qualifier_full_native_rerun_claimed': False, 'publication_performed': False,
        'canonical_artifacts': {
            'native_video': 'evidence/oral_region_v051/attempt_d/native-continuous.mp4',
            'audio_review_video': 'evidence/oral_region_v051/attempt_d_continuation_a/native-speech-review.mp4',
            'source_wav': 'evidence/oral_region_v051/attempt_d/public-speech.wav',
            'animated_glb': 'evidence/oral_region_v051/attempt_d/candidates/animated-cf53a60b72f4.glb',
            'posed_glb': 'evidence/oral_region_v051/attempt_d/candidates/posed-a7e7871a458c.glb',
            'portable_glb': 'evidence/oral_region_v051/attempt_d_continuation_a/candidates/portable-animated-a7785dec50ba.glb',
            'portable_zip_parts': 'evidence/oral_region_v051/retained-data/portable/oral-region.imaginery-3808aee36147.zip.parts.json',
            'successful_correction': 'evidence/oral_region_v051/ownership_correction_d_recheck_a/correction-summary.json',
            'failed_correction': 'evidence/oral_region_v051/ownership_correction_d/correction-summary.json'}}
    write(HANDOFF/'handoff.json', handoff)
    print(json.dumps({'handoff': identity(HANDOFF/'handoff.json'),
                      'decision': identity(decision_path), 'selection': identity(HANDOFF/'selected-files.json'),
                      'file_count': len(rows), 'total_bytes': selected_manifest['total_bytes'],
                      'maximum_file_bytes': selected_manifest['maximum_file_bytes'],
                      'application_hash': implementation_hash()}, indent=2))


if __name__ == '__main__':
    main()

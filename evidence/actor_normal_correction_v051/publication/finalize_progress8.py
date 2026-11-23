"""Finalize the frozen normal-correction slice from completed evidence only."""
from pathlib import Path
import copy
import hashlib
import json
import shutil
import zipfile

WORK = Path('/workspace/scratch/b20a889985af')
REPO = WORK / 'imaginery-studio'
EVIDENCE = REPO / 'evidence/actor_normal_correction_v051'
ATTEMPT = WORK / 'normal_correction/attempt_a'
DRAFTS = WORK / 'progress8-publication-preparation/drafts'
STAGE = WORK / 'normal-correction-retention-final'
APP = 'faf14ff214216f6256beb40745c539924d7127c2a6e028644bc7297116617483'
PARENT = '9342a35e90d60ec1a38caac16849c50acfef9484'
E = 'evidence/actor_normal_correction_v051/'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def copy_exact(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        assert sha(destination) == sha(source), str(destination)
    else:
        shutil.copyfile(source, destination)
    assert sha(destination) == sha(source)
    return {'source': str(source), 'path': destination.relative_to(REPO).as_posix(),
            'bytes': destination.stat().st_size, 'sha256': sha(destination)}


def ref(relative):
    path = REPO / relative
    return {'path': relative, 'bytes': path.stat().st_size, 'sha256': sha(path)}


def main():
    from imaginery.provenance import implementation_hash
    assert implementation_hash() == APP
    geometric = read(ATTEMPT / 'independent-geometric-normal-check.json')
    consumer = read(ATTEMPT / 'independent-normal-consumer.json')
    preservation = read(ATTEMPT / 'posed-source-preservation.json')
    material = read(ATTEMPT / 'material-consumer.json')
    roundtrip_path = WORK / 'normal-correction-retention-roundtrip-full.json'
    roundtrip = read(roundtrip_path)
    transport_path = WORK / 'normal-correction-transport-proof.json'
    transport = read(transport_path)
    manifest = read(STAGE / 'retained-data-manifest.json')
    checks = [geometric, consumer, preservation, material, roundtrip, transport,
              read(ATTEMPT / 'portable-native-comparison.json'),
              read(ATTEMPT / 'video_review/native-frame-verification.json'),
              read(ATTEMPT / 'video_review/media-consumer.json')]
    assert all(row['passed'] for row in checks)
    assert transport['archive_sha256'] == manifest['archive_sha256']
    assert roundtrip['manifest_contents'] == manifest
    numeric_rows = []
    for name in ('independent-geometric-normal-check.json', 'animated-export.json',
                 'independent-normal-consumer.json', 'material-consumer.json',
                 'posed-source-preservation.json', 'phase-producers.json',
                 'author-producer.py', 'numeric-and-native-producer.py'):
        numeric_rows.append(copy_exact(ATTEMPT / name, EVIDENCE / 'numeric' / name))
    write(EVIDENCE / 'numeric/selection.json', {
        'schema': 'imaginery.normal-correction-numeric-selection.v1',
        'application_sha256': APP, 'files': numeric_rows,
        'glb_artifact_retained_in_full_archive': consumer['artifact'],
        'source_bytes_rewritten': False})
    for name in ('retained-data-manifest.json',):
        copy_exact(STAGE / name, EVIDENCE / name)
    for name in ('final-selection.json', 'final-manifest.json', 'FINAL_RETENTION.md'):
        copy_exact(STAGE / name, EVIDENCE / 'retention' / name)
    for path in sorted((WORK / 'normal-correction-retained-transport').rglob('*')):
        if path.is_file():
            copy_exact(path, EVIDENCE / 'retained-transport' / path.relative_to(WORK / 'normal-correction-retained-transport'))
    copy_exact(transport_path, EVIDENCE / 'retention/transport-proof.json')
    proof_zip = EVIDENCE / 'retention/roundtrip-full.zip'
    assert not proof_zip.exists()
    info = zipfile.ZipInfo('roundtrip-full.json', date_time=(1980, 1, 1, 0, 0, 0))
    info.external_attr = 0o100644 << 16
    with zipfile.ZipFile(proof_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr(info, roundtrip_path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(proof_zip) as archive:
        assert hashlib.sha256(archive.read('roundtrip-full.json')).hexdigest() == sha(roundtrip_path)
    retained = {'schema': 'imaginery.normal-correction-retention-summary.v1',
        'passed': True, 'application_sha256': APP,
        'archive_sha256': manifest['archive_sha256'], 'archive_bytes': manifest['archive_bytes'],
        'retained_files': manifest['retained_file_count'], 'unique_objects': manifest['unique_object_count'],
        'retained_logical_bytes': manifest['retained_logical_bytes'],
        'raw_exr_files': roundtrip['restore']['raw_exr_files'],
        'original_parts': len(manifest['parts']), 'transport_containers': transport['container_count'],
        'roundtrip_checks': roundtrip['checks'], 'transport_checks': transport['checks'],
        'full_roundtrip_proof': ref(E + 'retention/roundtrip-full.zip'),
        'full_proof_member': {'name': 'roundtrip-full.json', 'sha256': sha(roundtrip_path), 'bytes': roundtrip_path.stat().st_size},
        'original_evidence_rewritten': False, 'product_accepted': False}
    write(EVIDENCE / 'retention/summary.json', retained)
    bake = read(ATTEMPT / 'bake-result.json')['normal_correction']
    parts = [part for sample in consumer['samples'] for part in sample['parts']]
    metrics = {'owned_vertices': bake['owned_vertex_count'], 'correction_samples': bake['sample_count'],
        'declared_sampled_bound_degrees': bake['max_angle_error_degrees'],
        'bake_max_degrees': bake['sampled_validation']['max_observed_angle_degrees'],
        'independent_geometric_times': len(geometric['samples']),
        'independent_max_degrees': geometric['maximum_observed_degrees'],
        'native_glb_times': len(consumer['samples']),
        'native_glb_position_max_nm': max(p['position_max_m'] for p in parts) * 1000000000,
        'native_glb_normal_component_max': max(p['normal_component_max'] for p in parts),
        'unchanged_posed_geometry_times': len(preservation['samples']),
        'native_video_frames': 45, 'native_video_fps': 24, 'native_video_duration_seconds': 1.875,
        'audio_offset_samples': 0, 'portable_critical_pose_png_and_raw_exr_exact': True,
        'unique_regression_cases': 91}
    evidence_paths = ['diagnosis/diagnosis-report.json', 'bake-result.json', 'source-preservation.json',
        'numeric/independent-geometric-normal-check.json', 'numeric/independent-normal-consumer.json',
        'numeric/posed-source-preservation.json', 'numeric/material-consumer.json',
        'native/owner-review.json', 'video/visual-review.json', 'video/native-frame-verification.json',
        'video/source-clock.json', 'video/media-consumer.json', 'portable/portable-reopen.json',
        'portable/portable-normal-consumer.json', 'portable/portable-native-comparison.json',
        'regression/receipt.json', 'retention/summary.json', 'retained-data-manifest.json',
        'retained-transport/transport-manifest.json']
    decision = {'schema': 'imaginery.actor-normal-correction-qualification-decision.v1',
        'repository_version': 'v0.5.1-progress.8', 'application_version': '0.5.1',
        'application_implementation_hash': APP, 'predecessor_commit': PARENT,
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'passed': True,
        'status': 'qualified_recorded_source_owned_normal_correction',
        'scope': 'Explicit selected-part normal correction through ordinary native actor composition, standard animated GLB, observed motion and portable reopening on the retained source.',
        'measurements': metrics, 'evidence': [ref(E + p) for p in evidence_paths],
        'source_preservation': 'Original rest positions, authored normals, faces, UV, rig, skin, face targets, oral/ocular controls and clocks retained; only the explicit derived normal correction is added.',
        'failed_observations_retained': ['regression/affected-regressions.txt', 'video/preflight-missing-soundfile.log'],
        'failed_observation_resolution': 'One subprocess import was retried with absolute PYTHONPATH; missing soundfile runtime was restored before video. No failure is relabelled.',
        'continuous_time_proven': False, 'normal_speed_playback_observed': False,
        'audio_listened': False, 'full_character_accepted': False, 'product_accepted': False,
        'open_character_work': ['Calibration materials and grey appearance', 'Raw sampling grain', 'Complete anatomy, natural expression and acting'],
        'historical_evidence_rewritten': False, 'publication_performed': False,
        'publication_record': 'Actual commit and unchanged-parent tree verification are recorded separately after publication.'}
    decision_rel = 'qualification-receipts/actor-normal-correction-qualification-decision-v051.json'
    write(REPO / decision_rel, decision)
    decision_sha = sha(REPO / decision_rel)
    version = read(DRAFTS / 'REPOSITORY_VERSION.json')
    version.update(qualification_decision=decision_rel, qualification_decision_sha256=decision_sha,
                   publication_state='published_with_this_version')
    version.pop('pending_before_publication', None)
    version['summary'] += [f"Verify {metrics['independent_geometric_times']} independent geometric times, {metrics['native_glb_times']} native/GLB times and {metrics['unchanged_posed_geometry_times']} unchanged posed-geometry times.",
        'Review all 45 decoded native motion frames, retain exact speech timing and match portable PNG/raw EXR byte for byte.',
        'Retain and restore all selected public raw evidence with exact file identities.']
    write(REPO / 'REPOSITORY_VERSION.json', version)
    index = read(DRAFTS / 'docs/development/execution_index.json')
    index['active_slice'] = 'owned_actor_normal_correction_qualified_pipeline_performance_ready'
    index['verification'] = {'state': 'bounded_normal_correction_qualified',
        'application_implementation_hash': APP, 'current_regression': E + 'regression/receipt.json',
        'current_regression_tests': 91, 'regression_scope': '28 new cases and 63 affected existing cases; original import failure and targeted environment retry retained, each case counted once.',
        'decision': decision_rel, 'decision_sha256': decision_sha, 'measurements': metrics,
        'historical_progress_7_verification': 'verification_history.v0.5.1-progress.7'}
    update = index['current_update']
    update.update(publication_state='published_with_this_version', new_visual_qualification=True,
        new_visual_qualification_status='bounded_jaw_neck_normal_correction_observed',
        consumer_proof_status='passed_independent_geometric_native_glb_and_preservation_samples',
        consumer_proof=E + 'numeric/independent-normal-consumer.json', decision=decision_rel,
        decision_sha256=decision_sha, publication_retention_pending=False,
        repository_version_and_readme_update_pending=False,
        retention_roundtrip=E + 'retention/summary.json')
    update.pop('pending_before_publication', None)
    index.pop('draft_preparation', None)
    for finding in index.get('findings_in_current_attempt', []):
        if finding.get('id') == 'character.jaw_neck_dark_boundary':
            finding['repair_status'] = 'source_owned_normal_correction_verified_on_recorded_source_and_samples'
            finding['subsequent_diagnosis']['production_qualification'] = decision_rel
    index['next_dependency_ready_work'] = {
        'goal': 'Integrate the separately measured capture and face-admission optimizations, preserving exact existing output, then continue the unchanged complete-character frontier.',
        'status': 'isolated_performance_candidate_measured_not_part_of_progress8_basis',
        'starts_from': 'Qualified progress8 correction and original six-character, town-game and two-film goal.',
        'preserve': copy.deepcopy(index['preserve']), 'work_index': 'docs/development/jaw_neck_normal_work_index.json',
        'subsequent_frontier': 'Complete character anatomy, expression, materials and rendering within the unchanged representative set.'}
    completed_obligation_prefixes = ('Trace the dark jaw/neck boundary',
        'Complete the independent normal-correction survey and retained consumer qualification')
    index['open_obligations'] = [x for x in index['open_obligations']
        if not x.startswith(completed_obligation_prefixes)]
    index['open_obligations'].append('The diagnosed jaw/neck shading contour is repaired on the recorded source, with original ocular/oral/body ownership preserved. Calibration materials, raw noise, full character acting, the six representative outcomes, detailed small-town game and both film modes remain open.')
    index['completed_in_slice'] += ['Explicit selected-part normal correction preserves original source and matches independent native/GLB consumers, all reviewed 45-frame samples and exact portable PNG/raw EXR.']
    write(REPO / 'docs/development/execution_index.json', index)
    work = read(DRAFTS / 'docs/development/jaw_neck_normal_work_index.json')
    statuses = ['causal_diagnosis_verified', 'public_source_owned_authoring_verified', 'native_glb_motion_and_portable_consumers_verified', 'verified_payload_published_with_this_version']
    for step, status in zip(work['steps'], statuses):
        step['status'] = status; step.pop('remaining', None)
    work['preparation_status'] = 'qualified_and_retained_published_with_this_version'
    work['qualification_decision'] = decision_rel
    work['measurements'] = metrics
    write(REPO / 'docs/development/jaw_neck_normal_work_index.json', work)
    old_readme = (DRAFTS / 'README.md').read_text().split('## Vùng mắt đã công bố ở v0.5.1-progress.7', 1)[1]
    intro = f'''# Imaginery Studio

Phiên bản repo: [v0.5.1-progress.8](REPOSITORY_VERSION.json), ngày 23/11/2026. Phiên bản ứng dụng: 0.5.1.

## Hiệu chỉnh pháp tuyến khi nhân vật chuyển động

Đã sửa nguyên nhân tạo dải đen dài ở hàm và cổ của mẫu nhân vật hiện tại. Chẩn đoán native xác định các tam giác da vẫn hướng về máy quay, còn pháp tuyến dùng tính ánh sáng đã quay ra sau sau khi skinning. Lệnh actor.bake_normal_correction bổ sung track hiệu chỉnh pháp tuyến cho bộ phận được chọn, dùng chung trong native và GLB động. Hình học, pháp tuyến nguồn, UV, khớp, trọng số, khẩu hình và đồng hồ chuyển động giữ nguyên.

Trên mẫu này, track gồm 196 key cho 3.804 đỉnh anatomy. Ngưỡng góc lấy mẫu là 0,5°. Phép kiểm hình học độc lập tại {metrics['independent_geometric_times']} thời điểm đo sai lệch lớn nhất {metrics['independent_max_degrees']:.6f}°. Consumer GLB kiểm {metrics['native_glb_times']} thời điểm; kiểm bảo toàn hình học so sánh {metrics['unchanged_posed_geometry_times']} thời điểm. Có 91 ca kiểm duy nhất đã vượt qua, gồm 28 ca mới và 63 ca liên quan. Log lỗi môi trường ban đầu và lần chạy lại được giữ riêng.

[Video kiểm tra](evidence/actor_normal_correction_v051/video/native-oblique-speech-review.mp4) có 45 khung ở 24 fps. Đã xem đủ 45 khung giải mã; dải đen được chẩn đoán không xuất hiện trong tập khung đã xem. Ghép tiếng giữ nguyên pixel và mốc hình; độ lệch âm thanh đo được là 0 mẫu. Dự án mở lại ở tiến trình mới cho PNG và EXR thô trùng byte tại tư thế đối chiếu.

[API](docs/api/actor_normal_correction_v051.md), [bằng chứng](evidence/actor_normal_correction_v051/README.md) và [quyết định phạm vi](qualification-receipts/actor-normal-correction-qualification-decision-v051.json) ghi số đo và nguồn đầy đủ. Toàn bộ dữ liệu raw đã được đóng gói, khôi phục và đối chiếu định danh. Kết quả áp dụng cho nguồn và các thời điểm được kiểm.

Diện mạo xám hiệu chuẩn, nhiễu ảnh và diễn xuất nhân vật vẫn đang phát triển. Mục tiêu giữ nguyên sáu kết quả nhân vật, một game thị trấn nhỏ có vòng chơi, câu chuyện và cinematic, cùng hai chế độ phim đã chốt.

## Vùng mắt đã công bố ở v0.5.1-progress.7'''
    # Keep the historical section unchanged, including its immutable version link.
    (REPO / 'README.md').write_text(intro + old_readme)
    guide = f'''# Actor normal correction evidence

This is the frozen progress.8 basis {APP}. The preceding published source is {PARENT}.

The public actor.bake_normal_correction operation adds a selected-part normal track. It preserves the authored rest mesh, existing targets, rig, skin and motion clocks. The current retained specimen owns 3,804 anatomy vertices and uses 196 correction keys, with a declared sampled bound of 0.5 degrees.

The independent geometric survey checks {metrics['independent_geometric_times']} times, with maximum angle {metrics['independent_max_degrees']:.9f} degrees. The independently decoded GLB is compared with actual native PLY corners at {metrics['native_glb_times']} times. Original posed positions, faces and UV are exact at {metrics['unchanged_posed_geometry_times']} times; unowned normal output is also exact. Material consumption passes separately.

Start with native/predecessor-oblique-closed.png and native/oblique-closed.png. The complete 45-frame observed motion is video/native-oblique-speech-review.mp4; video/visual-review.json records all-frame image observations and their limits. Portable records verify a fresh process and exact PNG/raw EXR at the critical pose. Regression records count 91 unique cases and keep the initial subprocess import failure plus its targeted retry.

selection.json preserves the original readable selection. numeric/selection.json identifies the later completed numeric records without rewriting the earlier selection. Historical producer bytes are retained separately. Full raw evidence, including EXR, GLB, captures, source histories and original failed observations, is retained by retained-data-manifest.json and retained-transport/. retention/summary.json binds the full roundtrip and transport proof.

To restore, run tools/transport_retained_evidence.py assemble on retained-transport/transport-manifest.json into a fresh directory. Then run tools/retain_native_diagnosis_evidence.py restore with the reconstructed retained-data-manifest.json and a fresh destination. The archive stores exact bytes and historical provenance paths; live session relocation is a separate operation. Local workflow signing keys and transient locks follow the unchanged public omission policy recorded in the selection.

Only the recorded normal-correction scope is qualified. Final character appearance and acting, all six representative characters, the town game and both film modes remain open. Continuous arbitrary-motion behavior, normal-speed playback and audio listening are not claimed by this observation.
'''
    (EVIDENCE / 'README.md').write_text(guide)
    assert implementation_hash() == APP
    print(json.dumps({'passed': True, 'measurements': metrics, 'retention': retained,
                      'decision': decision_rel, 'decision_sha256': decision_sha}, ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Finalize only the owned progress.7 documentation after actual proof gates exist."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path('/workspace/scratch/abbc1039cb88/imaginery-studio')
WORK = Path('/workspace/scratch/99ff4a70ea10/ocular_continuation')
EVID = 'evidence/ocular_region_v051/'
APP = '0e7939b25432d6c9118a3d4f9a709bdd04d39ca2ca9816b4d0621d02ac85b204'
PREV = '41e0f42da47080d29b692860370b2c308aff5281'
VERSION = 'v0.5.1-progress.7'
DECISION = 'qualification-receipts/ocular-region-qualification-decision-v051.json'
PATHS = {
    'consumer': EVID+'attempt_e/independent-consumer.json',
    'continuation': EVID+'attempt_e_continuation_b/summary.json',
    'portable_consumer': EVID+'attempt_e_continuation_b/portable-consumer.json',
    'media': EVID+'attempt_e_continuation_b/speech-review-mux.json',
    'continuity': EVID+'attempt_e_continuation_b/video-continuity.json',
    'frames': EVID+'attempt_e_continuation_b/video-frame-retention.json',
    'visual': EVID+'continuation_review/independent-final-visual-review.json',
    'stills': EVID+'continuation_review/independent-native-stills-review.json',
    'carrier_regression': EVID+'carrier_regressions/index.json',
    'consumer_regression': EVID+'consumer_regressions/test-receipt.json',
    'helper': EVID+'continuation_tooling/canonical-resume-integration/receipt.json',
    'refused_continuation': EVID+'attempt_e_continuation_a/failure-video-7b2338d29c49.json',
    'retention': EVID+'retention-roundtrip.json',
    'retention_manifest': EVID+'retained-data-manifest.json',
    'transport': EVID+'transport-proof.json',
    'transport_manifest': EVID+'retained-transport/transport-manifest.json',
}


def read(path):
    return json.loads(Path(path).read_text())


def original_text(name):
    return (WORK/'docs_before'/name).read_text()


def record(path, relative=True):
    path = Path(path)
    data = path.read_bytes()
    return {'path': str(path.relative_to(ROOT)) if relative else str(path),
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n')


def main():
    missing = [str(ROOT/p) for p in PATHS.values() if not (ROOT/p).is_file()]
    missing += [str(WORK/p) for p in ('retention-roundtrip-full.json', 'tool_adoption_complete.json') if not (WORK/p).is_file()]
    if missing:
        raise SystemExit('Proof inputs still pending: '+', '.join(missing))
    proof = {key: read(ROOT/path) for key, path in PATHS.items()}
    full = read(WORK/'retention-roundtrip-full.json')
    adoption = read(WORK/'tool_adoption_complete.json')
    os.environ['IMAGINERY_ROOT'] = str(ROOT)
    sys.path.insert(0, str(ROOT/'app'))
    from imaginery.provenance import implementation_hash
    consumer, b, visual = proof['consumer'], proof['continuation'], proof['visual']
    checks = {
        'current_application_matches_frozen_basis': implementation_hash() == APP,
        'original_independent_consumer_passed': consumer['passed'] and all(consumer['checks'].values()),
        'seventeen_geometry_times_observed': len(consumer['evaluated_sample_times_seconds']) == 17,
        'thirty_nine_carrier_times_per_eye': len(consumer['carrier_equations']['eyes']) == 2 and all(e['checked_times'] == 39 for e in consumer['carrier_equations']['eyes']),
        'continuation_completed_with_all_original_checks': b['passed'] and b['continuation_completed'] and all(b['checks'].values()),
        'original_qualifier_not_relabelled_complete': b['original_qualifier_completed'] is False,
        'original_sixty_two_frames_preserved': proof['continuity']['original_completed_frames'] == 62 and proof['continuity']['retained_original_frame_records_exact'],
        'eighty_eight_native_frames_completed': proof['continuity']['completed_native_frames'] == 88,
        'media_decoder_and_zero_offset_checks_pass': proof['media']['passed'] and all(proof['media']['checks'].values()),
        'portable_consumer_passed': proof['portable_consumer']['passed'] and all(proof['portable_consumer']['checks'].values()),
        'portable_raw_and_png_exact': all(row['mean'] == 0 and row['maximum'] == 0 and row['original']['sha256'] == row['restored']['sha256'] for row in b['raw_reopen'].values()) and all(b['png_reopen_exact'].values()),
        'actual_all_frame_ocular_and_portable_review': all(visual[k] is True for k in ('all_frames_observed','ocular_mechanism_observed','portable_images_observed')) and visual['frame_count'] == 88,
        'public_media_matches_actually_reviewed_bytes': record(ROOT/EVID/'attempt_e_continuation_b/native-speech-review.mp4')['sha256'] == visual['media']['sha256'],
        'public_portable_images_match_actually_reviewed_bytes': all(record(ROOT/EVID/'attempt_e_continuation_b'/Path(row['path']).name)['sha256'] == row['sha256'] for row in visual['portable_images']),
        'complete_character_and_product_acceptance_remain_open': visual['final_character_accepted'] is False and visual['product_accepted'] is False,
        'thirty_carrier_regressions_pass': proof['carrier_regression']['passed_count'] == 30 and proof['carrier_regression']['attempts'][-1]['exit_code'] == 0,
        'eleven_consumer_regressions_pass': proof['consumer_regression']['passed'] and proof['consumer_regression']['tests_passed'] == 11,
        'canonical_helper_adoption_passed': adoption['passed'] and adoption['application_implementation_sha256'] == APP and proof['helper']['passed'] and all(proof['helper']['checks'].values()),
        'twelve_canonical_resume_tests_pass': proof['helper']['test_counts'] == {'tests':12,'failures':0,'errors':0,'skipped':0},
        'canonical_helper_bytes_match_adoption': record(ROOT/'tools/resume_ocular_region_v051.py')['sha256'] == adoption['canonical_helper']['sha256'],
        'original_B_producer_still_has_separate_identity': proof['helper']['retained_B_producer']['sha256'] != proof['helper']['canonical_helper']['sha256'],
        'continuation_A_lineage_refusal_retained': proof['refused_continuation']['type'] == 'ValueError' and 'same owner scope' in proof['refused_continuation']['message'],
        'exact_retention_roundtrip_passed': full.get('passed') is True and all(full['checks'].values()) and proof['retention'].get('passed') is True and all(proof['retention']['checks'].values()),
        'compact_retention_binds_exact_full_proof': record(WORK/'retention-roundtrip-full.json',relative=False)['sha256'] == proof['retention']['full_proof']['sha256'],
        'retention_archive_identity_matches_original_manifest': proof['retention']['archive_sha256'] == proof['retention_manifest']['archive_sha256'] and proof['retention']['archive_bytes'] == proof['retention_manifest']['archive_bytes'],
        'publication_transport_roundtrip_passed': proof['transport'].get('passed') is True and all(proof['transport']['checks'].values()) and proof['transport']['assembly']['passed'] is True,
        'transport_reconstructs_qualified_original_archive': proof['transport']['archive_sha256'] == proof['retention_manifest']['archive_sha256'] and proof['transport']['archive_bytes'] == proof['retention_manifest']['archive_bytes'] and proof['transport']['assembly']['original_manifest']['sha256'] == record(ROOT/PATHS['retention_manifest'])['sha256'],
        'transport_manifest_identity_bound': proof['transport']['assembly']['transport_manifest_identity']['sha256'] == record(ROOT/PATHS['transport_manifest'])['sha256'],
    }
    if not all(checks.values()):
        raise SystemExit('Failed final documentation gates: '+str([key for key,value in checks.items() if not value]))
    assert b['implementation_sha256'] == APP == visual['implementation_sha256']
    assert b['clock']['video_fps'] == 48 and b['clock']['video_duration_seconds'] == 88/48
    bounds = {
        'geometry_times':17, 'carrier_times_per_eye':39,
        'native_glb_max_position_nm':max(part['position_max_m'] for sample in consumer['native_glb']['samples'] for part in sample['parts'])*1000000000,
        'minimum_native_lid_clearance_um':min(lid['native']['minimum_triangle_clearance_m'] for sample in consumer['samples'] for eye in sample['eyes'] for lid in eye['lids'])*1000000,
        'minimum_retained_native_boundary_clearance_mm':min(eye['original_boundary']['native']['adjacent_kept_triangles']['minimum_triangle_clearance_m'] for sample in consumer['samples'] for eye in sample['eyes'])*1000,
        'native_video_frames':88, 'native_video_fps':48,
        'native_video_duration_seconds':88/48, 'original_retained_video_frames':62,
        'completed_additional_video_frames':26, 'audio_source_samples':proof['media']['source_samples'],
        'audio_source_sample_rate_hz':proof['media']['source_sample_rate'],
        'audio_declared_start_seconds':proof['media']['audio_start_seconds'],
        'audio_zero_sample_offset_verified':proof['media']['checks']['decoded_audio_content_has_zero_sample_offset'],
        'raw_closed_and_return_maximum_difference':0,
        'portable_pngs_exact':True,
        'retained_files':proof['retention']['retained_file_count'],
        'retained_raw_exr_files':proof['retention']['raw_exr_files'],
        'retained_png_files':proof['retention']['png_files'],
        'retained_glb_files':proof['retention']['glb_files'],
        'original_archive_parts':proof['retention']['part_count'],
        'publication_transport_containers':proof['transport']['container_count'],
    }
    evidence = {key: record(ROOT/path) for key,path in PATHS.items()}
    producer_path = ROOT/EVID/'publication_tools/finalize_ocular_docs.py'
    producer_path.parent.mkdir(parents=True, exist_ok=True)
    producer_path.write_bytes(Path(__file__).read_bytes())
    open_findings = json.loads(json.dumps(visual['open_character_findings']))
    for finding in open_findings:
        if 'source_image' in finding:
            finding['observer_source_image'] = finding['source_image']
            finding['source_image'] = EVID+'attempt_e/'+Path(finding['source_image']).name
    decision = {
        'schema':'imaginery.ocular-region-qualification-decision.v051',
        'decided_at_utc':datetime.now(timezone.utc).isoformat(),
        'goal_id':'IS-MASTER-2026-11-22-R1','repository_version':VERSION,
        'previous_published_commit':PREV,'application_version':'0.5.1',
        'application_implementation_sha256':APP,
        'decision_producer':record(producer_path),
        'original_full_retention_proof':record(WORK/'retention-roundtrip-full.json',relative=False),
        'decision':'bounded_ocular_mechanism_qualified_for_progress_publication',
        'passed':True,'checks':checks,'evidence':evidence,'measurements':bounds,
        'accepted_scope':'Source-owned ocular binding, lit eyelid closure and reopening, gaze under retained body carriers and unchanged oral/speech control, independently consumed native and animated GLB samples, actual all-frame visual observation, resumed native video, verified media timing, fresh portable reopening and exact retained evidence on the declared specimen.',
        'sampling_scope':'Seventeen native/GLB geometry states and thirty-nine carrier equation times per eye. Rest-construction interval bounds and sampled composed-body observations retain their separate original scopes; no arbitrary-animation continuous collision claim.',
        'lineage':{'original_attempt':'attempt_e','original_qualifier_completed':False,'refused_continuation':'attempt_e_continuation_a','accepted_continuation':'attempt_e_continuation_b','continuation_completed':True,'original_failed_runs_rewritten':False},
        'runtime_scope':{'platform':'Linux CPU','original_video_effective_threads':2,'resumed_video_effective_threads':8,'frames_with_original_thread_policy':62,'frames_with_resumed_thread_policy':26,'separate_native_worker_process_claimed':False,'fresh_portable_interpreter_verified':True,'target_GPU_or_Windows_run_claimed':False},
        'tooling_scope':{'B_native_producer_sha256':proof['helper']['retained_B_producer']['sha256'],'later_canonical_resume_helper_sha256':proof['helper']['canonical_helper']['sha256'],'canonical_resume_tests':12,'new_native_render_claimed_by_later_helper_adoption':False},
        'visual_review_method':visual['method'],'normal_speed_playback_observed':False,'audio_listened':False,
        'open_character_findings':open_findings,
        'qualification_policy':'docs/development/qualification_policy_2026_11_23.md',
        'final_character_accepted':False,'six_character_outcomes_accepted':False,
        'town_game_accepted':False,'film_modes_accepted':False,'product_accepted':False,
        'publication_performed':False,'publication_commit_sha':None,
        'publication_scope':'Prepublication decision for this exact local payload. Atomic branch publication and published blob verification are performed separately by the publisher.',
        'next_frontier':'Trace the observed jaw/neck dark boundary from retained source and posed geometry, repair its confirmed cause while preserving ocular/oral/body ownership, and continue complete character appearance within the existing six outcomes.',
    }
    write_json(ROOT/DECISION, decision)
    decision_sha = record(ROOT/DECISION)['sha256']
    version = json.loads(original_text('REPOSITORY_VERSION.json'))
    version.update(repository_version=VERSION,progress_sequence=7,date='2026-11-23',timezone='Asia/Ho_Chi_Minh',
                   previous_published_commit=PREV,application_implementation_hash=APP,
                   change_scope='owned_ocular_region_shared_speech_body_clock_source_carriers_and_recoverable_proof',
                   qualification_decision=DECISION,qualification_decision_sha256=decision_sha,
                   publication_state='published_with_this_version',product_accepted=False)
    for line in ['Resume the interrupted native video from 62 to 88 actual frames with original frame and source identities preserved; retain original E and the separate refused continuation A.',
                 'Verify all decoded media frames, zero source audio offset, fresh portable native/GLB consumption and exact closed/return PNG and raw EXR.',
                 'Adopt a separately identified durable continuation helper after the completed B production, with twelve canonical recovery tests and no application change.',
                 'Qualify only the observed ocular engineering mechanism; retain jaw/neck boundary, calibration appearance and image grain as open character findings.']:
        if line not in version['summary']:version['summary'].append(line)
    write_json(ROOT/'REPOSITORY_VERSION.json',version)
    review_path=PATHS['visual']; bpath=PATHS['continuation']
    update={
        'version':VERSION,'publication_state':'published_with_this_version',
        'scope':'source_owned_ocular_region_with_retained_oral_body_composition_and_recovered_proof',
        'upstream_checked':PREV,'previous_published_commit':PREV,
        'application_changed':True,'application_version':'0.5.1','implementation_hash':APP,
        'source_capture':EVID+'carrier_regressions/attempt_2/source-before.json',
        'new_visual_qualification':True,'new_visual_qualification_status':'bounded_ocular_mechanism_actually_observed',
        'work_index':'docs/development/ocular_region_work_index.json',
        'native_proof':EVID+'attempt_e_continuation_b/video-export.json',
        'consumer_proof':PATHS['consumer'],'post_video_proof':bpath,
        'visual_review':review_path,'portable_consumer_proof':PATHS['portable_consumer'],
        'decision':DECISION,'decision_sha256':decision_sha,'retention_roundtrip':PATHS['retention'],
        'native_proof_status':'continued_B_complete_original_E_qualifier_not_finalized',
        'consumer_proof_status':'passed_declared_sample_scope','portable_reopen_status':'passed_exact_raw_and_png',
        'publication_retention_pending':False,'repository_version_and_readme_update_pending':False,
        'historical_evidence_rewritten':False,'original_native_qualifier_completed':False,
        'later_helper_adoption':PATHS['helper'],'product_accepted':False,
        'publication_performed_at_decision':False,'published_commit_sha':None,
        'remote_publication_verification':'Publisher records actual commit and blob verification separately after atomic branch update.'}
    idx=json.loads(original_text('docs/development/execution_index.json'))
    prior_history=json.dumps(idx['published_update_history'],sort_keys=True)
    prior_verification_history=json.dumps(idx['verification_history'],sort_keys=True)
    idx['current_update']=update
    idx['active_slice']='source_owned_ocular_region_verified_next_jaw_neck_character_frontier'
    idx['date']='2026-11-23'
    idx['verification'].update(state='bounded_ocular_mechanism_qualified_with_separate_B_continuation',
        regression_scope='Thirty carrier-integration cases, eleven independent-consumer cases and twelve later canonical continuation-helper cases retain separate exact source scopes. Historical 167 surface cases and 12 source-helper cases keep their original bases; no combined unique total is claimed.')
    idx['verification']['current_ocular_region'].update(final_native_qualification='passed_bounded_scope',
        final_visual_review=review_path,independent_export_consumer=PATHS['consumer'],fresh_portable_reopen=bpath,
        retention_and_scope_decision=DECISION,measurements=bounds,later_helper_adoption=PATHS['helper'],
        original_attempt_E_qualifier_completed=False,continuation_B_completed=True,
        open_character_findings=open_findings)
    for item in idx['verification']['current_ocular_region']['evidence_packages']:
        item['scope']=item['scope'].replace('corrected E appearance has separate pending qualification','corrected E appearance is observed separately in E stills and the completed B continuation')
    idx['open_obligations']=[v for v in idx['open_obligations'] if not v.startswith('Current ocular attempt E final qualification')]
    idx['open_obligations'].append('Trace the dark jaw/neck boundary observed in the oblique closed pose, preserve the verified ocular/oral/body source, and continue complete character appearance. Grey calibration materials, image grain and natural acting remain open; six character outcomes, the detailed small-town game and both film modes remain unaccepted.')
    for item in idx['findings_in_current_attempt']:
        if item['id'].startswith('ocular.') and 'repair_status' in item:item['repair_status']='Implemented and checked within current sampled E native/GLB plus B continuation scope; original failure evidence remains unchanged.'
    idx['findings_in_current_attempt'].append({'id':'character.jaw_neck_dark_boundary','observed':'Independent actual review found a conspicuous dark line or gap at the jaw/neck boundary in oblique-closed.png. Source cause and historical origin remain unverified.','evidence':PATHS['stills'],'repair_status':'dependency-ready diagnosis; no repair or complete-character acceptance claimed'})
    idx['completed_in_slice']=[v.replace('current actual E visual and portable qualification is pending.','actual E stills and separate completed B video/portable evidence now retain their own bounded qualification.') for v in idx['completed_in_slice']]
    idx['completed_in_slice'] += [
        'Current E independent consumer passes seventeen native/animated-GLB geometry states and thirty-nine carrier equation times per eye while preserving source ownership and original speech coefficients.',
        'Separate B continuation preserves all sixty-two completed native frames, completes eighty-eight frames at 48 fps, verifies decoded media timing and opens the portable project in a fresh interpreter; both closed/return PNG and raw EXR are exact.',
        'Independent actual visual review observes all thirteen E stills, all eighty-eight decoded video frames and both portable stills; jaw/neck boundary, calibration appearance and grain remain explicit open character findings.',
        'Later canonical recovery helper passes twelve integration cases after B finishes, preserving B producer and evidence identities; original E finalization and refused A continuation are not relabelled.',
        'Exact retained-data roundtrip and separately recorded bounded ocular qualification pass before progress.7 publication.']
    previous_frontier=idx['next_dependency_ready_work']
    idx['next_dependency_ready_work']={
        'goal':'Trace and repair the confirmed cause of the observed jaw/neck boundary, then continue complete character structure and appearance without expanding the accepted benchmark set.',
        'starts_from':'Qualified frozen ocular/oral/body specimen, E stills and geometry consumer, completed B continuation and exact portable source; the jaw/neck cause is not yet known.',
        'status':'dependency_ready_source_and_pose_diagnosis','work_index':'docs/development/ocular_region_work_index.json',
        'evidence':[PATHS['stills'],PATHS['visual'],bpath,DECISION],
        'preserve':previous_frontier['preserve']+['Qualified ocular source collars/carriers, mixed facial channel ownership, exact speech coefficients, material domains and original source positions/UV.'],
        'steps':[
            {'id':'JC01','objective':'Reproduce the jaw/neck finding on retained source at the recorded oblique closed pose; compare with the oral predecessor and neutral pose.','check':'Actual same-camera source and posed native observations identify whether the boundary predates ocular binding.'},
            {'id':'JC02','objective':'Trace the boundary to source topology, skin weights, pose composition or shading using existing inspection and native diagnostic routes.','dependencies':['JC01'],'check':'A controlled intervention changes the observed boundary and leaves protected eye/oral/material behavior measurable.'},
            {'id':'JC03','objective':'Apply only the confirmed source or producer correction and preserve unrelated authored data.','dependencies':['JC02'],'check':'Reopened native and decoded export show the corrected boundary at the implicated and neighbouring poses without regression of the retained ocular/oral scope.'},
            {'id':'JC04','objective':'Continue complete character surface and expression quality on the same editable source.','dependencies':['JC03'],'check':'Actual views and motion support the character requirement; final photoreal/anime acceptance remains separate.'}],
        'exit_condition':'Confirmed jaw/neck cause repaired and rechecked through actual consumers, with verified ocular/oral/body ownership retained; subsequent appearance work continues toward the existing representative characters.',
        'subsequent_frontier':'Complete character anatomy, expression, materials and rendering within the unchanged six-outcome set, then dependency-ready small-town/game/film work.',
        'original_route_status':previous_frontier['original_route_status'],
        'original_obligation_ids':previous_frontier['original_obligation_ids'],
        'qualification_policy':previous_frontier['qualification_policy'],
        'technical_direction':previous_frontier['technical_direction'],
        'progress_publication':previous_frontier['progress_publication'],
        'current_implementation_hash':APP,
        'pending':['Jaw/neck causal diagnosis and repair','Completed character appearance and acting quality','Six representative character outcomes, small-town game and two film modes'],
        'progress_version':VERSION}
    assert json.dumps(idx['published_update_history'],sort_keys=True)==prior_history
    assert json.dumps(idx['verification_history'],sort_keys=True)==prior_verification_history
    write_json(ROOT/'docs/development/execution_index.json',idx)
    wi=json.loads(original_text('docs/development/ocular_region_work_index.json'))
    wi['state']='bounded_ocular_mechanism_qualified_progress_7'
    wi['timezone']='Asia/Ho_Chi_Minh'
    wi['quality_scope']='Observed ocular engineering mechanism on the retained anatomical specimen; all 88 decoded frames and two portable stills were inspected. The jaw/neck dark boundary, calibration materials, image grain and natural acting remain open; complete character, town game and film acceptance are not assigned.'
    for step in wi['steps']:
        if step['id'] in ('OC01','OC02','OC03','OC04'):
            step['status']='verified_with_current_native_and_independent_export_scope'
            step['measurement_scope']='Original source/helper/fixture evidence retains its scope; current E native/GLB consumer and separate B continuation now supply the declared bounded downstream proof.'
            if PATHS['consumer'] not in step['evidence']:step['evidence'].append(PATHS['consumer'])
        elif step['id']=='OC05':
            step.update(status='completed_in_separate_B_continuation_bounded_scope',evidence=[PATHS['consumer'],bpath,PATHS['visual'],PATHS['portable_consumer'],PATHS['retention']],remaining=[])
        elif step['id']=='OC06':
            step.update(status='payload_ready_for_atomic_publication',evidence=[DECISION,PATHS['retention'],PATHS['helper'],'REPOSITORY_VERSION.json'],remaining=['Publisher performs atomic branch update and verifies published blob identities; this prepublication decision does not fabricate that external outcome.'])
    wi['attempt_e'].update(state='original_qualifier_not_finalized_completed_through_separate_B',
        retained_evidence_path=EVID+'attempt_e',qualification=DECISION,independent_consumer=PATHS['consumer'],
        final_visual_review=PATHS['stills'],video_review=PATHS['visual'],portable_reopen=bpath,
        evidence_retention=PATHS['retention'],scope_decision=DECISION,
        original_qualifier_completed=False,continuation_B=EVID+'attempt_e_continuation_b',continuation_B_completed=True)
    wi['attempt_e']['provisional_observation']['scope_note']='Historical provisional observation retained; final evidence is now linked separately above.'
    wi['publication'].update(state='published_with_this_version',repository_version=VERSION,progress_sequence=7,
        authoritative_version_file_value=VERSION,readme_and_version_update='completed_for_this_payload',
        commit_and_blob_verification='Publisher records actual results after atomic branch update; not claimed by this prepublication decision.',
        qualification_decision=DECISION,qualification_decision_sha256=decision_sha,
        prepublication_decision_publication_performed=False,published_commit_sha=None,full_product_acceptance=False)
    wi['publication'].pop('authoritative_version_file_unchanged',None)
    wi['publication'].pop('planned_repository_version',None)
    wi['publication'].pop('planned_progress_sequence',None)
    wi['regression_scope']['independent_consumer']={'receipt':PATHS['consumer_regression'],'passed':11,'test_source':'tests/test_ocular_consumer_v051.py','scope':'Separate independent consumer fixture and mutation checks, exact captured tool/test bytes.'}
    wi['regression_scope']['later_canonical_continuation']={'receipt':PATHS['helper'],'passed':12,'test_source':'tests/test_ocular_resume_v051.py','application_implementation_sha256':APP,'scope':'Later helper reliability revision after B native production; original producer and evidence remain unchanged.'}
    wi['measurements']=bounds
    wi['decision']=DECISION
    wi['open_character_findings']=open_findings
    wi['next_dependency_ready_work']=idx['next_dependency_ready_work']
    for item in wi['evidence_packages']:item['scope']=item['scope'].replace('corrected E appearance has separate pending qualification','corrected E appearance is observed separately in E stills and completed B continuation')
    write_json(ROOT/'docs/development/ocular_region_work_index.json',wi)
    result_vi='''Video native có 88 khung hình ở 48 fps, dài 1,833333 giây, độ phân giải 384 × 384. Phần tiếp tục B giữ đúng 62 khung đã render trước khi gián đoạn và tạo thêm 26 khung. Cấu hình thực của nhóm cũ là 2 luồng CPU, nhóm tiếp tục là 8 luồng; cùng nguồn và điều kiện render có định danh được giữ. Bản ghép tiếng riêng giữ nguyên pixel cùng thời điểm của từng khung, dùng WAV nguồn 29.952 mẫu ở 22,05 kHz và đo được độ lệch nội dung bằng 0 mẫu.

[Đánh giá hình thực](evidence/ocular_region_v051/continuation_review/independent-final-visual-review.json) bao phủ đủ 88 khung đã giải mã cùng hai ảnh portable. Dự án mở lại bằng tiến trình mới, GLB được đọc độc lập lần nữa; PNG và EXR tuyến tính ở hai trạng thái khép mắt và trở về trung tính trùng chính xác với nguồn. [Hồ sơ tiếp tục B](evidence/ocular_region_v051/attempt_e_continuation_b/summary.json) giữ kết quả này riêng; lượt E gốc vẫn chưa hoàn tất trình nghiệm thu ban đầu, còn lần tiếp tục A giữ nguyên lỗi phạm vi sở hữu.

Công cụ tiếp tục đã được bổ sung khả năng khôi phục từng chặng sau gián đoạn. [12 ca kiểm bản helper chính thức](evidence/ocular_region_v051/continuation_tooling/canonical-resume-integration/receipt.json) được chạy sau khi B hoàn thành, giữ nguyên producer đã tạo kết quả B và mã ứng dụng. [Gói bằng chứng](evidence/ocular_region_v051/retention-roundtrip.json) đã được phục hồi và đối chiếu đúng byte trước [quyết định nghiệm thu cơ chế vùng mắt](qualification-receipts/ocular-region-qualification-decision-v051.json).

Ảnh góc nghiêng khi khép mắt còn một đường tối tại biên hàm và cổ; nguyên nhân chưa được xác định trong mốc này. Mẫu còn bề mặt xám với lưới hiệu chuẩn và ảnh còn nhiễu hạt. Cơ chế mắt đã được quan sát; diện mạo nhân vật hoàn chỉnh và chất lượng diễn xuất tiếp tục được xử lý.'''
    p=ROOT/'README.md';s=original_text('README.md')
    s=s.replace('evidence/ocular_region_v051/attempt_e/native-speech-review.mp4?raw=true','evidence/ocular_region_v051/attempt_e_continuation_b/native-speech-review.mp4?raw=true')
    if '<!-- OCULAR_PUBLICATION_RESULT -->' not in s:raise ValueError('Expected README draft marker')
    s=s.replace('<!-- OCULAR_PUBLICATION_RESULT -->',result_vi)
    p.write_text(s)
    p=ROOT/'docs/development/MASTER_GOAL.md';s=original_text('docs/development/MASTER_GOAL.md')
    begin=s.index('Mốc đã kiểm gần nhất bổ sung vùng miệng')
    end=s.index('Các mốc normal biểu cảm',begin)
    s=s[:begin]+'''Mốc v0.5.1-progress.7 đã kiểm vùng mắt trên cùng nguồn nhân vật có vùng miệng, lời nói và chuyển động thân. Mí khép rồi mở lại, hướng nhìn thay đổi, nhãn cầu theo khớp đỡ suy ra từ skin nguồn. Bộ đọc độc lập đối chiếu 17 trạng thái hình học và 39 thời điểm khớp đỡ cho mỗi mắt. Các vị trí, UV, vùng skin được bảo vệ, dữ liệu miệng và hệ số khẩu hình gốc được giữ theo phạm vi đã đo.

Phần tiếp tục B hoàn thành video 88 khung ở 48 fps sau khi giữ đúng 62 khung cũ. Bản ghép tiếng riêng được kiểm pixel, thời điểm và độ lệch âm thanh nguồn bằng 0 mẫu. Đánh giá thực đã xem đủ các khung cùng hai ảnh mở lại; PNG và raw EXR của hai trạng thái portable trùng nguồn. [Chỉ mục vùng mắt](ocular_region_work_index.json) nối nguồn, các lần lỗi, consumer, nhận xét hình thực, bản mở lại và quyết định nghiệm thu cơ chế. Lượt E gốc cùng lần tiếp tục A bị từ chối giữ nguyên trạng thái; kết quả B và bản helper tiếp tục được kiểm sau đó có danh tính riêng.

Vùng miệng ở v0.5.1-progress.6 giữ nguyên bằng chứng và phạm vi đã công bố trong [chỉ mục vùng miệng](oral_region_work_index.json): vành môi, khớp hàm, răng, niêm mạc, lưỡi và lời nói dùng chung đồng hồ. Những lỗi native, hậu kiểm, ghi báo cáo và điều kiện ownership normal trước đó vẫn được giữ riêng theo từng lượt.

Phần việc đủ đầu vào tiếp theo là truy nguyên đường tối ở biên hàm và cổ trong ảnh góc nghiêng khi khép mắt. So sánh đúng nguồn, tư thế và camera sẽ xác định phần hình học, skin hoặc shading liên quan trước khi sửa, đồng thời giữ vùng mắt, miệng và nét sơn đã kiểm. Sau đó tiếp tục cấu trúc, biểu cảm và diện mạo nhân vật trên cùng nguồn chỉnh sửa được. Bề mặt xám với lưới hiệu chuẩn, nhiễu hạt và chất lượng diễn xuất hiện còn mở. Bộ sáu nhân vật, game thị trấn và hai năng lực phim giữ nguyên, chưa được nghiệm thu hoàn chỉnh.

''' +s[end:]
    p.write_text(s)
    p=ROOT/EVID/'README.md';s=original_text(EVID+'README.md')
    s=s.replace('<!-- OCULAR_VIDEO_AND_PORTABLE_RESULT -->','''The separate [B continuation](attempt_e_continuation_b/summary.json) finishes
the actual native video: 88 frames at 48 fps, 384 by 384 pixels, lasting
1.833333 seconds. Its source and render identity stay fixed. All 62 previously
completed frame records remain exact; 26 additional native frames complete the
sequence. Actual runtime settings are recorded separately: the original group
used 2 CPU threads and the resumed group used 8.

The [review MP4](attempt_e_continuation_b/native-speech-review.mp4?raw=true)
copies the original video stream without re-encoding its frames. The
[media consumer](attempt_e_continuation_b/speech-review-mux.json) verifies every
decoded RGB frame and presentation timestamp, the retained 29,952-sample WAV
at 22,050 Hz and zero measured source-audio sample offset. The audible AAC
track is a review derivative; the exact PCM WAV remains retained.

The [independent actual visual review](continuation_review/independent-final-visual-review.json)
observes all 88 decoded frames through six unscaled contact sheets, eleven
individual decoded frames and both portable native PNGs. It records closure,
reopening, gaze and continued mouth/head motion. It does not claim normal-speed
playback assessment, audio listening or natural acting quality.

A fresh portable interpreter renders the closed and neutral-return states,
exports another animated GLB and passes the
[same independent consumer](attempt_e_continuation_b/portable-consumer.json).
Both PNGs and both original raw EXRs are byte-identical; their measured raw
mean and maximum pixel differences are zero. These are the actual B results,
not a rewritten successful result for the interrupted E qualifier.

The oblique closed still contains a dark line or gap at the jaw/neck boundary.
The [separate still review](continuation_review/independent-native-stills-review.json)
retains that finding without assigning its cause. Grey calibration materials,
simplified eyes and visible image grain also remain open character-quality
findings. The next implementation frontier is the jaw/neck causal diagnosis
and continued complete-character appearance on the retained source.''')
    s=s.replace('## Regression evidence','''The original E qualifier remains not finalized. Continuation A retains its
[owner-lineage refusal](attempt_e_continuation_a/failure-video-7b2338d29c49.json).
The successful B continuation preserves its original contract and producer.
The later canonical recovery helper was adopted only after B completed;
[its integration receipt](continuation_tooling/canonical-resume-integration/receipt.json)
records twelve passing recovery tests, unchanged B evidence and unchanged
application bytes. This later helper test is separate from the native
production already measured by B.

## Regression evidence''')
    s=s.replace('<!-- OCULAR_RETENTION_RESULT -->','''The [exact retention roundtrip](retention-roundtrip.json) verifies restoration
of the selected raw source, failed attempts, native images, EXRs, video frames,
portable projects, consumer outputs and review records. The
[retained-data manifest](retained-data-manifest.json) identifies the original
archive parts and retained inputs. Restoration uses those content identities;
historic review and failure bytes are not relabelled or rewritten.

For GitHub distribution, the original archive parts are carried inside lossless
ZIP containers under [retained-transport](retained-transport/transport-manifest.json).
First use the [transport helper](../../tools/transport_retained_evidence.py)
with that transport manifest to reconstruct the original parts and verify their
identities. Then use the [existing retention core](../../tools/retain_native_diagnosis_evidence.py)
with the unchanged retained-data manifest. Raw parts are reconstructed by this step and
are not duplicated directly in the published repository. The separate
[transport proof](transport-proof.json) verifies that this packaging layer
recreates the same original parts and archive bytes; it does not rerun or
replace the native qualification. [Assembly instructions](transport-readme.md)
give the exact helper mode, original archive identity and existing core route.

The [bounded qualification decision](../../qualification-receipts/ocular-region-qualification-decision-v051.json)
is a prepublication gate for this payload. It records that the ocular mechanism
and declared consumers pass, while final character, game, film and Studio
acceptance stay open. Actual GitHub branch publication and remote blob
verification are recorded separately by the publisher.''')
    p.write_text(s)
    changed=['README.md','REPOSITORY_VERSION.json','docs/development/MASTER_GOAL.md','docs/development/execution_index.json','docs/development/ocular_region_work_index.json',EVID+'README.md',DECISION,EVID+'publication_tools/finalize_ocular_docs.py']
    for name in changed:
        text=(ROOT/name).read_text()
        if chr(8212) in text:raise ValueError('Em dash in owned output: '+name)
        if name.endswith('.md') and '<!-- OCULAR_' in text:raise ValueError('Unfilled progress marker: '+name)
        if name.endswith('.json'):json.loads(text)
    report={'passed':True,'decision_checks':checks,'changed_files':[record(ROOT/name) for name in changed],
            'previous_progress_6_history_unchanged':True,'previous_verification_history_unchanged':True,
            'publication_performed':False,'remaining_external_actions':['atomic GitHub branch update','published commit and blob identity verification']}
    write_json(WORK/'documentation-completion.json',report)
    print(json.dumps({'passed':True,'decision_checks':len(checks),'changed_files':changed,'decision_sha256':decision_sha},indent=2))


if __name__ == '__main__':
    main()

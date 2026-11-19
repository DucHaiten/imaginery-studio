#!/usr/bin/env python3
"""Write a release record from observed outputs, without passing research gates."""
from pathlib import Path
import argparse, datetime, hashlib, json, os, platform

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--suite', default='evidence/release/suite.json')
    parser.add_argument('--portable', default='evidence/release/portable/verification.json')
    parser.add_argument('--media', default='evidence/release/media-verification.json')
    args = parser.parse_args()
    suite = read(ROOT / args.suite)
    portable = read(ROOT / args.portable)
    media = read(ROOT / args.media)
    assert suite['status'] == portable['status'] == media['status'] == 'passed'
    assert not any(suite.get(key, 0) for key in ['failed', 'errors', 'skipped'])
    assert suite.get('code_unchanged_during_suite') is True
    for relative, expected in suite['code_sha256_before'].items():
        assert sha(ROOT / relative) == expected, ('Source changed after suite', relative)
    assert portable.get('code_unchanged_during_verification') is True
    for relative, expected in portable['code_sha256'].items():
        assert sha(ROOT / relative) == expected, ('Package verification used other code', relative)
    assert portable.get('runtime_identity_unchanged_during_verification') is True, 'Portable runtime identity was not verified'
    assert portable.get('runtime_encoder_sha256') == sha(ROOT / 'runtime/bin/ffmpeg'), 'Portable verification used a different encoder'
    assert portable.get('runtime_manifest_sha256') == sha(ROOT / 'runtime/PACKAGE_MANIFEST.json'), 'Portable verification used a different runtime manifest'
    assert portable.get('native_video_content_check', {}).get('status') == 'passed', 'Portable video lacks a passing RGB decode comparison'
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    code_paths = sorted((ROOT / 'app').rglob('*.py'))
    code_paths += [ROOT / name for name in ['launch.py', 'run-studio.sh', 'start-agent-mcp.sh', 'vendor/ink/worker.cjs']]
    code = {str(p.relative_to(ROOT)): sha(p) for p in code_paths}
    identity = hashlib.sha256(json.dumps(code, sort_keys=True).encode()).hexdigest()
    source_lock = read(ROOT / 'governance/baseline/source-lock.json')
    for record in source_lock['sources']:
        assert sha(ROOT / 'governance' / record['path']) == record['sha256'], record['path']
    scenes = []
    for source_path in sorted((ROOT / 'projects').glob('*/project.json')):
        source = read(source_path)
        candidates = []
        for path in source_path.parent.glob('renders/*/frame.json'):
            frame = read(path)
            if frame.get('status') == 'completed' and (path.parent / 'frame.png').is_file():
                width, height = frame['dimensions']
                candidates.append((frame['revision'], width * height, frame['settings']['spp'], path.stat().st_mtime, path, frame))
        assert candidates, source_path
        _, _, _, _, frame_path, frame = max(candidates, key=lambda row: row[:4])
        assert frame['revision'] == source['revision'], ('Latest frame is stale', str(source_path))
        scenes.append({'project': source_path.parent.name, 'source_path': str(source_path.relative_to(ROOT)),
                       'source_revision': source['revision'], 'source_file_sha256': sha(source_path),
                       'entities': len(source['entities']), 'materials': len(source['materials']),
                       'retained_frame': str(frame_path.relative_to(ROOT)), 'dimensions': frame['dimensions'],
                       'spp': frame['settings']['spp'], 'seed': frame['settings']['seed'],
                       'renderer_sha256_at_capture': frame.get('renderer', {}).get('implementation_sha256'),
                       'png_sha256': sha(frame_path.parent / 'frame.png'),
                       'timing': frame['timing'], 'peak_worker_rss_bytes': frame['memory']['peak_rss_bytes']})
    video_path = ROOT / 'evidence/video/05_coast/camera-path-15s-30fps-functional.json'
    video = read(video_path)
    assert video['status'] == 'completed' and video['completed_frames'] == video['frame_count'] == 450
    assert video['dimensions'] == [960, 540] and video['fps'] == 30 and video['duration_seconds'] == 15
    walkthrough = read(ROOT / 'evidence/ui/functional-walkthrough.json')
    walkthrough_seconds = float(walkthrough['encoded_seconds'])
    assert walkthrough['status'] == 'passed' and walkthrough_seconds > 0
    portrait = next(scene for scene in scenes if scene['project'] == '06_portrait')
    assert portrait['dimensions'] == [3840, 2160] and portrait['spp'] >= 256, 'Final portrait capture has not completed'
    memory = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemTotal:'))) * 1024
    runtime = read(ROOT / 'runtime/PACKAGE_MANIFEST.json')
    build = {'schema_version': 1, 'product': 'Imaginery Studio VM', 'version': '0.1.0',
             'release_kind': 'usable experimental CPU studio; original research qualification remains incomplete',
             'created_at_utc': now, 'build_id': 'vm-cpu-' + identity[:16], 'application_code_sha256': identity,
             'application_code_files': code,
             'target': {'platform': platform.platform(), 'architecture': platform.machine(),
                        'logical_cpu_count_observed': os.cpu_count(), 'vm_memory_bytes_observed': memory,
                        'render_device': 'CPU LLVM/Embree', 'gpu_required': False,
                        'tested_glibc': list(platform.libc_ver()), 'desktop': 'Qt Widgets; offscreen Qt/QTest used on this headless VM'},
             'ink': {'commit': '14f79c2d062b101fe5f8f69db46ae7f71b801d4a',
                     'provenance': 'evidence/geometry/ink-source-license-audit.json'},
             'runtime_manifest_sha256': sha(ROOT / 'runtime/PACKAGE_MANIFEST.json'),
             'runtime_bytes': runtime['bytes'], 'asset_manifest_sha256': sha(ROOT / 'assets/library/manifest.json'),
             'baseline_sources': source_lock['sources'], 'scenes': scenes,
             'validation': {'suite': args.suite, 'tests_passed': suite['test_count'],
                            'portable': args.portable, 'portable_commands': len(portable['commands']),
                            'media': args.media}}
    write(ROOT / 'BUILD.json', build)
    status = {'schema_version': 1, 'updated_at_utc': now, 'build_id': build['build_id'],
              'application_status': 'implemented_and_functionally_validated_on_assistant_cpu_vm',
              'portable_tree_status': 'validated_after_relocation_with_bundled_runtime',
              'archive_status_scope': 'Archive integrity is recorded separately after compression and extraction; this record does not invent its own archive hash.',
              'quality_targets_changed': False, 'rtx4090_assumption_superseded_by_user': True,
              'all_107_steps_qualified': False, 'bodycam_gta_vi_visual_parity_established': False,
              'ai_model_advantage_established': False,
              'native4k_captures': [scene for scene in scenes if scene['dimensions'] == [3840, 2160]],
              'functional_video': {key: video[key] for key in ['status', 'dimensions', 'fps', 'duration_seconds', 'frame_count', 'completed_frames', 'elapsed_seconds', 'bytes', 'sha256']},
              'video_qualification': 'Functional 960x540 sequence only. The unchanged original target is 3840x2160, 15s, 30fps per scene.',
              'outstanding_qualification': [
                  'Complete visual rubric review and scene-brief acceptance for all six scenes.',
                  'Six views, two close-ups and required before/after edits for every scene.',
                  'RAW4K convergence with two successive sample doublings, independent seeds and every registered tile/ROI.',
                  'Full native4K video preset for every scene, retained sequences and temporal quality review.',
                  'Full fair 36-run A/B/C model comparison, usage/cost logs and paired acceptance thresholds.',
                  'Complete gate acceptance on the frozen final build; no gate is passed by this release writer.'
              ], 'evidence': build['validation']}
    write(ROOT / 'RELEASE_STATUS.json', status)
    vm = read(ROOT / 'governance/vm-execution.json')
    vm.update(updated_at=now, application_status=status['application_status'], build_id=build['build_id'],
              remaining=status['outstanding_qualification'], runtime_verification=args.portable,
              functional_suite=args.suite, native_media_verification=args.media,
              qualification_status='Original 107-step qualification incomplete; quality targets preserved. Usable CPU application and verified outputs are delivered separately from research acceptance.')
    write(ROOT / 'governance/vm-execution.json', vm)
    checkpoint = f'''IMAGINERY STUDIO VM 0.1.0

Đích chạy là máy ảo Linux CPU của phiên thực thi. Giả định RTX4090 trước đây đã được người dùng sửa. Build: {build['build_id']}.

Ứng dụng Qt, hình học Ink, renderer Mitsuba CPU, source có revision, undo/redo, recipe Python, model/animation, FCL, MCP/CLI và các đường xuất đã được triển khai. Bộ kiểm tra mã nguồn hiện tại qua {suite['test_count']} phép thử; gói đã chạy lại sau khi chuyển thư mục qua {len(portable['commands'])} lệnh CLI/MCP bằng runtime đi kèm.

Cả sáu dự án có frame native khớp revision nguồn. Portrait có bản native 3840 × 2160 ở {portrait['spp']} mẫu mỗi pixel, PNG và EXR tuyến tính. Video bờ biển kiểm chức năng đủ 450 frame riêng, 15 giây, 30 fps, 960 × 540. Video thao tác cửa sổ Qt dài {walkthrough_seconds:g} giây được giữ riêng. Metadata ghi cấu hình, camera, source revision và mã implementation tại capture khi có.

Đây là bản studio thử nghiệm có thể sử dụng. Workflow 107 bước, mục tiêu hình ảnh ngang Bodycam/GTA VI, hội tụ raw, bộ video4K từng cảnh và đối chứng 36 lượt A/B/C chưa được nghiệm thu đầy đủ. Mục tiêu chất lượng gốc không bị giảm để đổi trạng thái này thành đạt.

Mở run-studio.sh; hướng dẫn ở docs/RUNNING.md; xem REVIEW.html. BUILD.json, RELEASE_STATUS.json và evidence/ chứa kết quả cùng phạm vi kiểm chứng. Archive được đối chiếu riêng sau đóng gói.
'''
    (ROOT / 'CHECKPOINT.txt').write_text(checkpoint)
    print(json.dumps({'build_id': build['build_id'], 'tests_passed': suite['test_count'],
                      'portable_commands': len(portable['commands']), 'scenes': len(scenes),
                      'all_107_steps_qualified': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()

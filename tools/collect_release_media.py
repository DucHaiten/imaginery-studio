#!/usr/bin/env python3
"""Collect completed media checks without grading the research quality gates."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    reports = {
        'portrait_native4k': 'evidence/review/portrait4k-256spp-exr-verification.json',
        'coast_native_sequence': 'evidence/review/coast-450-media-verification.json',
        'desktop_walkthrough': 'evidence/ui/functional-walkthrough-decode-verification.json',
        'retained_frame_in_ui': 'evidence/release/studio-final-verification.json',
        'native_curve_fix': 'evidence/renderer/portrait256-crash-probe/NATIVE_FIX_REGRESSION.json',
    }
    records = {}
    for name, relative in reports.items():
        path = ROOT / relative
        value = json.loads(path.read_text())
        expected_status = 'targeted_native_endpoint_regression_passed' if name == 'native_curve_fix' else 'passed'
        if value.get('status') != expected_status:
            raise RuntimeError(f'{name} has not passed: {relative}')
        records[name] = {'path': relative, 'status': value['status'], 'sha256': sha(path), 'bytes': path.stat().st_size}
    frame_path = ROOT / 'projects/06_portrait/renders/render_eeeb09086b14/frame.json'
    frame = json.loads(frame_path.read_text())
    assert frame['status'] == 'completed'
    assert frame['dimensions'] == [3840, 2160]
    assert frame['settings']['spp'] == 256 and frame['settings']['seed'] == 174031
    assert frame['renderer']['native_curve_backend']['sha256'] == sha(ROOT / 'runtime/native/plugins/imaginery_bsplinecurve.so')
    capture = json.loads((ROOT / 'evidence/release/studio-final.json').read_text())
    assert capture['job_id'] == frame_path.parent.name and capture['job_status'] == 'completed'
    artifacts = [
        frame_path.parent / name for name in ['frame.png', 'raw.png', 'linear.exr', 'aovs.exr', 'denoised.exr', 'frame.json', 'source.json', 'snapshot.json']
    ] + [ROOT / 'evidence/video/05_coast/camera-path-15s-30fps-functional.mp4',
         ROOT / 'evidence/ui/functional-walkthrough.mp4', ROOT / 'evidence/release/studio-final.png']
    record = {'status': 'passed', 'scope': 'Native capture, file integrity, decoded RGB, source identity and UI display checks. This is not an AAA visual grade or RAW convergence acceptance.',
              'reports': records,
              'artifacts': [{'path': str(path.relative_to(ROOT)), 'bytes': path.stat().st_size, 'sha256': sha(path)} for path in artifacts],
              'all_107_steps_qualified': False, 'raw_convergence_qualified': False,
              'bodycam_gta_vi_parity_established': False}
    output = ROOT / 'evidence/release/media-verification.json'
    output.write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({'status': record['status'], 'reports': len(records), 'artifacts': len(artifacts), 'output': str(output)}))


if __name__ == '__main__':
    main()

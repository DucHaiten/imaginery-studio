"""Independently verify retained native PNG bytes after ocular video resume.

This reader does not import the producer, renderer or application. Runtime
allocation is reported separately from the source and sequence identity.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def record(path):
    path = Path(path).resolve()
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha}


def verify(attempt, continuation):
    attempt, continuation = Path(attempt).resolve(), Path(continuation).resolve()
    original = load(continuation / 'original-sequence.json')
    old_job = load(continuation / 'original-job.json')
    observed_old_job = load(continuation / 'original-job-observed.json')
    new_job = load(continuation / 'video-export.json')
    sequence_path = attempt / 'native-continuous-frames/sequence.json'
    current = load(sequence_path)
    before, after = original['frames'], current['frames']
    checks = {
        'original_frame_count_consistent': len(before) == original['completed_frames'],
        'current_frame_count_complete': len(after) == current['completed_frames'] == current['frame_count'] == original['frame_count'],
        'original_frame_records_exact': before == after[:len(before)],
        'original_source_identity_exact': original['source_hash'] == current['source_hash'],
        'original_settings_exact': original['settings'] == current['settings'],
        'original_render_identity_exact': original['render_identity'] == current['render_identity'],
        'recorded_application_implementation_exact': original['implementation'] == current['implementation'],
        'original_job_observed_interrupted': observed_old_job['status'] == 'interrupted'
            and observed_old_job.get('owner_alive') is False,
        'new_execution_owner_identity': bool(old_job.get('owner_identity'))
            and bool(new_job.get('owner_identity'))
            and old_job['owner_identity'] != new_job['owner_identity'],
    }
    frames, execution = [], []
    for index, row in enumerate(after):
        path = sequence_path.parent / ('frame_' + str(index).zfill(6) + '.png')
        actual = record(path)
        old_hash = before[index]['sha256'] if index < len(before) else None
        observed = {'index': index, 'actual_png': actual, 'current_record_sha256': row['sha256'],
            'original_record_sha256': old_hash, 'original_segment': old_hash is not None,
            'passed': row['index'] == index and actual['sha256'] == row['sha256']
                and (old_hash is None or old_hash == actual['sha256'])}
        frames.append(observed)
        metadata_path = Path(row['metadata'])
        metadata = load(metadata_path)
        native = metadata['renderer']
        execution.append({'index': index, 'source_time_seconds': row['time'], 'metadata': record(metadata_path),
            'name': native.get('name'), 'version': native.get('version'),
            'drjit_version': native.get('drjit_version'),
            'implementation_sha256': native.get('implementation_sha256'),
            'variant': native.get('variant'), 'backend': native.get('backend'),
            'device_type': native.get('device_type'), 'platform': native.get('platform'),
            'thread_count': native.get('thread_count')})
    checks['all_actual_png_bytes_match_records'] = all(row['passed'] for row in frames)
    checks['all_original_png_bytes_retained'] = all(row['passed'] for row in frames[:len(before)])
    before_threads = sorted({row['thread_count'] for row in execution[:len(before)]})
    after_threads = sorted({row['thread_count'] for row in execution[len(before):]})
    signatures = {tuple((key, row[key]) for key in ('name', 'version', 'drjit_version',
        'implementation_sha256', 'variant', 'backend', 'device_type', 'platform')) for row in execution}
    return {'schema': 'imaginery.ocular-native-video-resume-consumer.v1', 'passed': all(checks.values()),
        'checks': checks, 'original_sequence': record(continuation / 'original-sequence.json'),
        'completed_sequence': record(sequence_path), 'consumer': record(__file__),
        'original_frames': len(before), 'resumed_frames': len(after) - len(before),
        'actual_frames': frames, 'actual_native_execution': execution,
        'execution_owners': {'original_job_id': old_job['id'], 'resumed_job_id': new_job['id'],
            'original_owner_pid': old_job.get('owner_pid'), 'resumed_owner_pid': new_job.get('owner_pid'),
            'original_owner_identity': old_job.get('owner_identity'),
            'resumed_owner_identity': new_job.get('owner_identity'),
            'pid_alone_used_as_identity': False},
        'runtime_allocation': {'original_thread_counts': before_threads,
            'resumed_thread_counts': after_threads,
            'thread_allocation_identical': before_threads == after_threads,
            'other_recorded_renderer_fields_identical': len(signatures) == 1,
            'input_settings_and_actual_thread_allocation_are_separate': True},
        'visual_acceptance_claimed': False, 'product_accepted': False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--attempt', required=True, type=Path)
    parser.add_argument('--continuation', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists(): raise FileExistsError('Use a fresh continuation consumption receipt')
    result = verify(args.attempt, args.continuation)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')
    print(json.dumps({'passed': result['passed'], 'checks': result['checks'],
        'runtime_allocation': result['runtime_allocation'], 'output': str(args.output)}))
    if not result['passed']: raise SystemExit(1)


if __name__ == '__main__':
    main()

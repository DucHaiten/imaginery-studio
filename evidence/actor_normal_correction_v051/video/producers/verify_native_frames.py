"""Verify retained native frames against the source clock and export request."""
from pathlib import Path
from fractions import Fraction
import hashlib
import json

OUT = Path(__file__).resolve().parent
SEQUENCE = OUT / 'native-oblique-frames' / 'sequence.json'
REPORT = OUT / 'native-frame-verification.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(path):
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size}


def main():
    if REPORT.exists():
        raise ValueError('Retain prior verification report')
    sequence = json.loads(SEQUENCE.read_text())
    invocation = json.loads((OUT / 'invocation.json').read_text())
    reference = json.loads((OUT / 'render-source.json').read_text())
    export = json.loads((OUT / 'video-export.json').read_text())
    clock = json.loads((OUT / 'source-clock.json').read_text())
    rows = sequence['frames']
    expected_count = invocation['frame_count']
    fps = invocation['settings']['fps']
    normal_identity = reference['actors']['face-actor']['normal_correction']['identity']
    checks = {
        'native_sequence_completed': sequence['status'] in {'completed', 'candidate'},
        'public_export_completed': export['status'] in {'completed', 'candidate'},
        'native_frame_count': len(rows) == sequence['completed_frames'] == expected_count,
        'decoded_video_clock_passed': clock['passed'],
    }
    observations = []
    for index, row in enumerate(rows):
        metadata_path = Path(row['metadata'])
        metadata = json.loads(metadata_path.read_text())
        snapshot_path = Path(metadata['paths']['snapshot'])
        snapshot = json.loads(snapshot_path.read_text())
        native_png = SEQUENCE.parent / f'frame_{index:06d}.png'
        source_png = Path(metadata['paths']['png'])
        raw_exr = Path(metadata['paths']['linear_exr'])
        compiled = Path(row['retained_compiled_manifest'])
        expected_time = Fraction(index, fps)
        expected_seed = (183 + index * 104729) & 0xffffffff
        settings = metadata['settings']
        frame_checks = {
            'frame_index': row['index'] == index,
            'source_time': row['time'] == snapshot['timeline']['time'] == float(expected_time),
            'presentation_time': clock['frames'][index]['source_time_seconds'] == float(expected_time),
            'frame_png_identity': sha(native_png) == row['sha256'] == sha(source_png),
            'completed_finite': metadata['status'] == 'completed' and metadata['finite'] is True,
            'camera': row['camera'] == metadata['camera'] == snapshot['camera'] == reference['camera'],
            'corrected_binding': snapshot['actors']['face-actor']['normal_correction']['identity'] == normal_identity,
            'dimensions': metadata['dimensions'] == [384, 384],
            'raw_native_settings': settings['spp'] == 16 and settings['denoise'] is False and settings['max_depth'] == 5 and settings['backend'] == 'mitsuba' and settings['device'] == 'cpu',
            'frame_seed': settings['seed'] == expected_seed,
            'threads': metadata['renderer']['thread_count'] == 2,
            'raw_linear_retained': raw_exr.is_file(),
            'compiled_closure_retained': compiled.is_file(),
        }
        observations.append({
            'frame_index': index,
            'source_time_rational': str(expected_time),
            'source_time_seconds': float(expected_time),
            'native_seed': expected_seed,
            'checks': frame_checks,
            'passed': all(frame_checks.values()),
            'native_png': record(native_png),
            'frame_metadata': record(metadata_path),
            'source_snapshot': record(snapshot_path),
            'linear_exr': record(raw_exr),
            'compiled_closure': record(compiled),
            'build_seconds': metadata['timing']['build_seconds'],
            'native_render_seconds': metadata['timing']['render_seconds_synchronized'],
        })
    checks['all_native_frames'] = all(row['passed'] for row in observations)
    result = {
        'schema': 'imaginery.corrected-normal-native-frame-verification.v1',
        'passed': all(checks.values()),
        'checks': checks,
        'sequence': record(SEQUENCE),
        'public_export': record(OUT / 'video-export.json'),
        'normal_correction_identity': normal_identity,
        'frame_count': len(rows),
        'source_frame_period_rational': str(Fraction(1, fps)),
        'frames': observations,
    }
    REPORT.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'passed': result['passed'], 'checks': checks, 'report': str(REPORT)}))
    if not result['passed']:
        raise AssertionError('Native source frame verification failed')


if __name__ == '__main__':
    main()

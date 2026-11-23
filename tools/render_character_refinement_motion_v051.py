"""Retain a native front-view motion observation of the current appearance.

This follows the retained normal-correction video producer: capture inputs,
use public Studio export.video, preserve raw native PNG/EXR and job records,
then copy the original WAV and create a separately checked audio review mux.
It does not edit the author's project or declare final character acceptance.

At 48 fps, 88 samples cover the original 1.8-second motion through 29/16 s.
The encoded clip lasts 11/6 s. Both the original timeline and exact rational
source/presentation clocks are retained; the source motion is never retimed.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import time

from imaginery.provenance import file_sha256, freeze_source, implementation_hash, verify_retained
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'face-actor'
FPS = 48
COUNT = 88
MOTION_DURATION = Fraction(9, 5)
VIDEO_DURATION = Fraction(COUNT, FPS)
SETTINGS = {'width': 480, 'height': 600, 'spp': 48, 'batch_spp': 1,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False,
            'duration': float(VIDEO_DURATION), 'fps': FPS, 'start': 0.,
            'keep_linear': True, 'reconstruction': 'off', 'temporal_samples': 1,
            'shutter': 0., 'warmup_frames': 0}
HELPERS = ('qualify_character_appearance_v051.py', 'qualify_ocular_region_v051.py',
           'consume_oral_media_v051.py')


def module(name):
    path = ROOT / 'tools' / name
    spec = importlib.util.spec_from_file_location('refinement_motion_' + path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


def save(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain the previous observation and use a fresh output: ' + str(path))
    atomic_json(path, value)


def tool_basis():
    paths = [Path(__file__).resolve(), *(ROOT / 'tools' / name for name in HELPERS)]
    return {path.name: record(path) for path in paths}


def check_basis(expected, helper_basis, implementation_record):
    actual = implementation_hash()
    if actual != expected:
        raise ValueError('Application differs from the retained appearance implementation: ' + actual)
    if tool_basis() != helper_basis:
        raise ValueError('The motion producer or a consumed helper changed during this observation')
    if record(implementation_record['path']) != implementation_record:
        raise ValueError('The retained appearance implementation record changed')
    return actual


def source_records(project):
    return [record(project / name) for name in ('project.json', 'history/undo.json')
            if (project / name).is_file()]


def unchanged(records):
    return all(Path(row['path']).is_file() and record(row['path']) == row for row in records)


def retain_helpers(output, helpers):
    destination = output / 'producer'
    destination.mkdir()
    retained = []
    for name, original in helpers.items():
        target = destination / name
        shutil.copyfile(original['path'], target)
        observed = record(target)
        if observed['sha256'] != original['sha256'] or observed['bytes'] != original['bytes']:
            raise ValueError('Helper changed while its exact source was retained')
        retained.append({'source': original, 'retained': observed})
    return retained


def verify_frames(output, observation, video, decoded):
    """Read every actual native frame, metadata, closure and decoded PTS."""
    from PIL import Image
    import mitsuba as mi
    import numpy as np

    sequence_path = output / 'native-front-frames' / 'sequence.json'
    sequence = json.loads(sequence_path.read_text())
    rows = sequence['frames']
    normal_identity = observation['actors'][ACTOR]['normal_correction']['identity']
    checks = {'native_sequence_completed': sequence['status'] == 'completed',
        'public_export_completed': video['status'] in {'completed', 'candidate'},
        'native_frame_count': len(rows) == sequence['completed_frames'] == COUNT,
        'decoded_frame_count': decoded['frame_count'] == COUNT,
        'decoded_dimensions': [decoded['width'], decoded['height']] == [SETTINGS['width'], SETTINGS['height']],
        'native_reconstruction_off': sequence['reconstruction']['mode'] == 'off',
        'native_no_motion_blur': sequence['motion_blur']['applied'] is False,
        'nominal_encoded_duration': decoded['duration_seconds'] == float(VIDEO_DURATION),
        'native_fps': sequence['fps'] == FPS,
        'source_start': sequence['source_start_seconds'] == 0}
    if not checks['native_frame_count'] or not checks['decoded_frame_count']:
        raise ValueError('Actual native or decoded video frame count differs from the declared clock')
    frames = []
    for index, (row, presented) in enumerate(zip(rows, decoded['frames'])):
        metadata_path = Path(row['metadata'])
        metadata = json.loads(metadata_path.read_text())
        snapshot_path = Path(metadata['paths']['snapshot'])
        snapshot = json.loads(snapshot_path.read_text())
        native_png = sequence_path.parent / ('frame_' + str(index).zfill(6) + '.png')
        original_png = Path(metadata['paths']['png'])
        raw_exr = Path(metadata['paths']['linear_exr'])
        closure = Path(row['retained_compiled_manifest'])
        verify_retained(closure)
        clock = Fraction(index, FPS)
        seed = (183 + index * 104729) & 0xffffffff
        settings = metadata['settings']
        with Image.open(native_png) as image:
            png_dimensions = list(image.size)
            image.verify()
        linear = np.asarray(mi.Bitmap(str(raw_exr)))
        frame_checks = {
            'index': row['index'] == index,
            'source_time': row['time'] == snapshot['timeline']['time'] == float(clock),
            'presentation_time': Fraction(presented['pts']) * Fraction(presented['time_base']) == clock,
            'png_identity': file_sha256(native_png) == row['sha256'] == file_sha256(original_png),
            'native_completed_finite': metadata['status'] == 'completed' and metadata['finite'] is True,
            'camera': row['camera'] == metadata['camera'] == snapshot['camera'] == observation['camera'],
            'normal_correction_binding': snapshot['actors'][ACTOR]['normal_correction']['identity'] == normal_identity,
            'dimensions': metadata['dimensions'] == png_dimensions == [SETTINGS['width'], SETTINGS['height']],
            'raw_settings': settings['spp'] == SETTINGS['spp'] and settings['batch_spp'] == SETTINGS['batch_spp'] and settings['denoise'] is False
                and settings['max_depth'] == 5 and settings['backend'] == 'mitsuba' and settings['device'] == 'cpu',
            'native_seed': settings['seed'] == seed,
            'threads': metadata['renderer']['thread_count'] == SETTINGS['threads'],
            'requested_threads_honored': metadata['renderer']['thread_configuration']['request_honored'] is True,
            'linear_exr_dimensions': linear.ndim == 3 and list(linear.shape[:2]) == [SETTINGS['height'], SETTINGS['width']]
                and linear.shape[2] in (3, 4),
            'linear_exr_finite': bool(np.isfinite(linear).all()),
        }
        frames.append({'index': index, 'source_time_rational': str(clock),
            'source_time_seconds': float(clock), 'presentation_pts': presented['pts'],
            'presentation_time_base': presented['time_base'], 'decoded_rgb_sha256': presented['rgb_sha256'],
            'native_seed': seed, 'checks': frame_checks, 'passed': all(frame_checks.values()),
            'native_png': record(native_png), 'original_native_png': record(original_png),
            'linear_exr': record(raw_exr), 'metadata': record(metadata_path),
            'snapshot': record(snapshot_path), 'compiled_closure': record(closure),
            'timing': metadata.get('timing', {})})
    checks['all_native_frames'] = all(row['passed'] for row in frames)
    checks['last_sample_covers_original_motion'] = Fraction(COUNT - 1, FPS) >= MOTION_DURATION
    result = {'schema': 'imaginery.character-refinement-native-motion.v051',
        'passed': all(checks.values()), 'checks': checks, 'sequence': record(sequence_path),
        'frame_count': COUNT, 'fps': FPS, 'frame_period_rational': str(Fraction(1, FPS)),
        'source_motion_duration_rational': str(MOTION_DURATION),
        'encoded_duration_rational': str(VIDEO_DURATION),
        'last_sample_rational': str(Fraction(COUNT - 1, FPS)),
        'normal_correction_identity': normal_identity, 'frames': frames,
        'visual_acceptance_claimed': False, 'product_accepted': False}
    save(output / 'native-frame-verification.json', result)
    if not result['passed']:
        raise AssertionError('Actual native frame or source/presentation clock verification failed')
    return result


def render(project, implementation_path, output, timeout):
    project, implementation_path, output = (Path(p).resolve() for p in (project, implementation_path, output))
    if output.exists():
        raise FileExistsError('Retain the previous observation and use a fresh output: ' + str(output))
    if output.is_relative_to(project) or project.is_relative_to(output):
        raise ValueError('The motion observation must use a separate sibling destination')
    implementation = json.loads(implementation_path.read_text())
    expected = implementation.get('sha256') or implementation.get('implementation_sha256') or implementation.get('application_sha256')
    if not isinstance(expected, str) or len(expected) != 64:
        raise ValueError('The appearance implementation record has no SHA256 identity')
    helpers = tool_basis(); implementation_record = record(implementation_path)
    check_basis(expected, helpers, implementation_record)
    appearance = module('qualify_character_appearance_v051.py')
    ocular = module('qualify_ocular_region_v051.py')
    media = module('consume_oral_media_v051.py')
    camera = copy.deepcopy(appearance.CAMERAS['front'])
    binaries = {name: record(media.executable(name)) for name in ('ffmpeg', 'ffprobe')}
    parent_files = source_records(project)
    source = json.loads((project / 'project.json').read_text())
    original_audio = Path(ocular.retained_audio(source, project)).resolve()
    import soundfile as sf
    info = sf.info(str(original_audio))
    if info.channels != 1 or Fraction(info.frames, info.samplerate) > VIDEO_DURATION:
        raise ValueError('The retained mono speech must fit the declared 88-frame clip without trimming')
    if ACTOR not in source.get('actors', {}) or not source['actors'][ACTOR].get('normal_correction'):
        raise ValueError('This producer requires the retained corrected face actor')
    output.mkdir(parents=True)
    observation_project = output / 'observation-project'
    observation_project.mkdir()
    service = None
    try:
        captured = freeze_source(source, project, observation_project / 'input')
        original_assets = captured['basis']['assets']
        atomic_json(observation_project / 'project.json', captured['source'])
        save(output / 'capture.json', {key: value for key, value in captured.items() if key != 'source'})
        copied_helpers = retain_helpers(output, helpers)
        invocation = {'schema': 'imaginery.character-refinement-motion-invocation.v051',
            'recorded_at_utc': datetime.now(timezone.utc).isoformat(),
            'implementation_sha256': expected, 'retained_implementation': implementation_record,
            'helpers': helpers, 'retained_helper_sources': copied_helpers, 'media_executables': binaries,
            'source_project': str(project), 'source_files': parent_files,
            'source_assets': original_assets, 'original_speech': record(original_audio),
            'source_timeline': copy.deepcopy(source.get('timeline')),
            'observation_project': str(observation_project), 'camera': camera, 'settings': dict(SETTINGS),
            'frame_count': COUNT, 'requested_motion_duration_rational': str(MOTION_DURATION),
            'nominal_duration_rational': str(VIDEO_DURATION),
            'last_actual_sample_rational': str(Fraction(COUNT - 1, FPS)),
            'source_seed_before': source.get('seed'), 'observation_seed': 183,
            'effective_seed_schedule': '(183 + frame_index * 104729) modulo 4294967296',
            'sample_clock': [{'index': i, 'source_time_rational': str(Fraction(i, FPS)),
                             'source_time_seconds': float(Fraction(i, FPS))} for i in range(COUNT)],
            'purpose': 'Native front-view appearance motion observation with the retained original performance and audio',
            'visual_acceptance_claimed': False, 'product_accepted': False,
            'python_executable': sys.executable,
            'environment': {key: os.environ.get(key) for key in
                ('PYTHONPATH', 'OPENBLAS_NUM_THREADS', 'IMAGINERY_RENDER_THREADS', 'OMP_NUM_THREADS',
                 'IMAGINERY_FFMPEG', 'IMAGINERY_FFPROBE')}}
        save(output / 'invocation.json', invocation)
        service = StudioService(ProjectStore.open(observation_project))
        observation = service.store.snapshot()
        observation['seed'] = 183
        service.call('source.replace', {'source': observation, 'expected_revision': observation['revision']})
        service.call('camera.set', camera)
        # export.video supplies each sample time explicitly. The observation
        # does not need any timeline edit, including a current-time edit.
        observation = service.store.snapshot()
        protected = ('actors', 'actor_attachments', 'entities', 'materials', 'face_performances', 'media_assets', 'timeline')
        preservation = {key + '_exact_after_capture': observation.get(key) == captured['source'].get(key)
                        for key in protected}
        preservation['original_author_files_unchanged'] = unchanged(parent_files)
        preservation['original_author_assets_unchanged'] = unchanged(original_assets)
        preservation['original_timeline_unchanged'] = json.loads((project / 'project.json').read_text())['timeline'] == source['timeline']
        save(output / 'observation-preservation.json', {'passed': all(preservation.values()),
            'checks': preservation, 'observation_only_changes': ['camera', 'seed', 'revision'],
            'timeline_retimed': False})
        if not all(preservation.values()):
            raise AssertionError('Observation setup changed a protected source field')
        service.call('project.save')
        save(output / 'render-source.json', observation)
        check_basis(expected, helpers, implementation_record)
        print(json.dumps({'stage': 'native-video-start', 'frames': COUNT, 'fps': FPS,
                          'dimensions': [SETTINGS['width'], SETTINGS['height']], 'output': str(output),
                          'source_clock': 'i/48 seconds for i from 0 through 87'}), flush=True)
        started = time.monotonic()
        video = service.call('export.video', {'path': str(output / 'native-front.mp4'),
            'settings': dict(SETTINGS), 'wait': True, 'timeout': timeout})
        save(output / 'video-export.json', {'elapsed_seconds': time.monotonic() - started, **video})
        if video['status'] not in {'completed', 'candidate'}:
            raise RuntimeError('Native appearance motion export failed: ' + str(video.get('error') or video['status']))
        check_basis(expected, helpers, implementation_record)
        native = Path(video.get('output_path') or video['result']['output_path']).resolve()
        audio = Path(ocular.retained_audio(service.store.snapshot(), observation_project)).resolve()
        if file_sha256(audio) != file_sha256(original_audio):
            raise ValueError('Captured speech differs from the original retained WAV')
        retained_audio = output / 'original-speech.wav'
        shutil.copyfile(audio, retained_audio)
        if file_sha256(retained_audio) != file_sha256(original_audio):
            raise ValueError('Speech changed while copying its exact original bytes')
        mux = media.mux_audio(native, retained_audio, output / 'native-front-speech-review.mp4', float(VIDEO_DURATION))
        save(output / 'media-consumer.json', mux)
        if not mux['passed']:
            raise AssertionError('Actual native stream/audio review consumer failed')
        native_frames = verify_frames(output, observation, video, mux['decoded_native_video'])
        verify_retained(captured['manifest_path'])
        final_checks = {'native_frames': native_frames['passed'], 'media_consumer': mux['passed'],
            'original_source_files_unchanged': unchanged(parent_files),
            'original_source_assets_unchanged': unchanged(original_assets),
            'original_audio_exact': file_sha256(original_audio) == file_sha256(retained_audio),
            'observation_timeline_exact': service.store.snapshot()['timeline'] == captured['source']['timeline'],
            'implementation_and_helpers_unchanged': check_basis(expected, helpers, implementation_record) == expected,
            'media_executables_unchanged': all(record(item['path']) == item for item in binaries.values())}
        receipt = {'schema': 'imaginery.character-refinement-motion-receipt.v051',
            'passed': all(final_checks.values()), 'checks': final_checks,
            'implementation_sha256': expected, 'helpers': helpers,
            'native_video': record(native), 'speech_review_video': record(output / 'native-front-speech-review.mp4'),
            'original_speech_wav': record(retained_audio),
            'frame_verification': record(output / 'native-frame-verification.json'),
            'media_verification': record(output / 'media-consumer.json'),
            'video_export_job': record(output / 'video-export.json'),
            'jobs_directory': str(observation_project / 'jobs'),
            'frame_count': COUNT, 'fps': FPS, 'nominal_duration_rational': str(VIDEO_DURATION),
            'elapsed_seconds': time.monotonic() - started, 'visual_acceptance_claimed': False,
            'product_accepted': False, 'timeline_retimed': False}
        save(output / 'motion-receipt.json', receipt)
        if not receipt['passed']:
            raise AssertionError('Motion source preservation or implementation check failed')
        print(json.dumps({'stage': 'motion-complete', 'passed': True, 'frames': COUNT,
                          'receipt': str(output / 'motion-receipt.json'),
                          'review_mp4': str(output / 'native-front-speech-review.mp4'),
                          'audio_sample_offset': mux['decoded_pcm_correspondence']['peak_delay_samples'],
                          'visual_acceptance_claimed': False}), flush=True)
        return receipt
    except BaseException as error:
        if not (output / 'failure.json').exists():
            save(output / 'failure.json', {'type': type(error).__name__, 'message': str(error),
                'implementation_sha256': implementation_hash(), 'original_files_unchanged': unchanged(parent_files),
                'visual_acceptance_claimed': False})
        raise
    finally:
        if service is not None:
            service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True, help='Current authored appearance project directory')
    parser.add_argument('--implementation', type=Path, required=True, help='Frozen appearance implementation.json')
    parser.add_argument('--output', type=Path, required=True, help='Fresh motion observation directory, outside the author project')
    parser.add_argument('--timeout', type=float, default=7200, help='Native export job timeout in seconds')
    args = parser.parse_args()
    if not 0 < args.timeout < float('inf'):
        parser.error('--timeout must be finite and positive')
    render(args.project, args.implementation, args.output, args.timeout)


if __name__ == '__main__':
    main()

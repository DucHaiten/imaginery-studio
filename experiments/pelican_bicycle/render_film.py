#!/usr/bin/env python3
"""Production driver for the existing Imaginery video export implementation.

The default action only prints a plan. Pass --render after the scene is ready.
This driver does not implement a renderer, change application code, or alter
the source project. All frames go through imaginery.video.export_video.
"""
from __future__ import annotations

import argparse
import faulthandler
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import signal
import sys
import time
import traceback


APP_ROOT = Path(__file__).resolve().parents[2]


def file_sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def seconds(value):
    try:
        result = float(Fraction(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise argparse.ArgumentTypeError('Use seconds or a fraction, for example 1/96.') from exc
    if not math.isfinite(result):
        raise argparse.ArgumentTypeError('Time must be finite.')
    return result


def bootstrap(threads):
    python = APP_ROOT / 'runtime/cpython/bin/python3.12'
    native = APP_ROOT / 'runtime/lib'
    if not python.is_file():
        raise FileNotFoundError(python)
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    env.update(LD_LIBRARY_PATH=str(native), IMAGINERY_RENDER_THREADS=str(threads),
               PATH=str(APP_ROOT / 'runtime/bin') + ':/usr/bin:/bin', PYTHONNOUSERSITE='1')
    if Path(sys.executable).resolve() != python.resolve() or not sys.flags.isolated or os.environ.get('LD_LIBRARY_PATH') != str(native):
        os.execve(str(python), [str(python), '-I', '-u', str(Path(__file__).resolve()), *sys.argv[1:]], env)
    os.environ.update(env)
    runpy.run_path(str(APP_ROOT / 'launch.py'), run_name='imaginery_film_runtime_bootstrap')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True, help='Existing project directory or project.json.')
    parser.add_argument('--output', type=Path, help='New MP4 path. Existing output or frame directory is refused.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--plan', action='store_true', help='Print source/settings identity; do not render (default).')
    action.add_argument('--render', action='store_true', help='Execute the existing native video export.')
    parser.add_argument('--width', type=int, default=1920)
    parser.add_argument('--height', type=int, default=1080)
    parser.add_argument('--fps', type=float, default=24)
    parser.add_argument('--duration', type=seconds, default=3.0)
    parser.add_argument('--start', type=seconds, default=0.0)
    parser.add_argument('--spp', type=int, default=64, help='Total pixel budget across temporal strata, e.g. 64 or 96.')
    parser.add_argument('--shutter', type=seconds, default=1 / 96)
    parser.add_argument('--temporal-samples', type=int, default=2)
    parser.add_argument('--threads', type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument('--tile-size', type=int, default=180,
                        help='180 at 1080p gives two tile shapes and one 32-spp native batch per tile; no pixel or sample reduction.')
    parser.add_argument('--batch-spp', type=int, default=32)
    parser.add_argument('--keep-linear', action='store_true', help='Also retain each final integrated EXR/AOV; PNG sequence is always retained.')
    parser.add_argument('--expect-source-hash', help='Optional canonical Imaginery source hash from the approved hero/plan.')
    args = parser.parse_args(argv)
    if min(args.width, args.height, args.spp, args.threads, args.tile_size, args.batch_spp) <= 0:
        parser.error('Dimensions, samples and worker settings must be positive.')
    if args.width % 2 or args.height % 2:
        parser.error('MP4 yuv420p width and height must be even.')
    if not math.isfinite(args.fps) or args.fps <= 0 or args.duration <= 0:
        parser.error('FPS and duration must be positive and finite.')
    if args.shutter < 0 or args.shutter and (args.temporal_samples < 2 or args.spp < args.temporal_samples):
        parser.error('Positive shutter needs at least two temporal strata and spp >= temporal strata.')
    if round(args.fps * args.duration) < 1:
        parser.error('The requested duration produces no frames.')
    return args


def main(argv=None):
    args = parse_args(argv)
    bootstrap(args.threads)
    from imaginery.store import ProjectStore, atomic_json, digest

    project_dir = args.project.resolve()
    if project_dir.is_file():
        project_dir = project_dir.parent
    source_file = project_dir / 'project.json'
    if not source_file.is_file():
        raise FileNotFoundError('An existing project.json is required: ' + str(source_file))
    store = ProjectStore.open(project_dir)
    source = store.snapshot()
    source_hash = digest(source)
    if args.expect_source_hash and args.expect_source_hash != source_hash:
        raise ValueError('Source differs from --expect-source-hash; no export was started.')

    output = (args.output or project_dir / 'exports/pelican_bicycle_3s_1080p.mp4').resolve()
    if output.suffix.lower() != '.mp4':
        raise ValueError('Output must have an .mp4 suffix.')
    frame_dir = output.parent / (output.stem + '-frames')
    production_path = output.with_suffix('.production.json')
    source_path = output.with_suffix('.source.json')
    event_path = output.with_suffix('.events.jsonl')
    fault_path = output.with_suffix('.native-fault.log')
    cancel_path = output.with_suffix('.cancel')
    lock_path = output.with_suffix('.production.lock')
    settings = {
        'width': args.width, 'height': args.height, 'spp': args.spp, 'denoise': True,
        'fps': args.fps, 'duration': args.duration, 'start': args.start,
        'shutter': args.shutter, 'temporal_samples': args.temporal_samples,
        'batch_spp': args.batch_spp, 'tile_size': args.tile_size,
        'keep_linear': args.keep_linear,
    }
    count = round(args.fps * args.duration)
    temporal_count = args.temporal_samples if args.shutter else 1
    strata_spp = [args.spp // temporal_count + (j < args.spp % temporal_count) for j in range(temporal_count)]
    offsets = [args.shutter * ((j + .5) / temporal_count - .5) for j in range(temporal_count)]
    source_ids = {entity['id'] for entity in source['entities']}
    moving_entities = sorted({track['target'] for track in source.get('timeline', {}).get('tracks', []) if track['target'] in source_ids})
    state = {
        'status': 'planned', 'kind': 'Existing Imaginery application video export',
        'app_root': str(APP_ROOT), 'project': str(project_dir), 'output': str(output),
        'source_revision': source['revision'], 'source_hash': source_hash,
        'project_json_sha256_before': file_sha256(source_file),
        'source_entities': len(source['entities']), 'animated_entity_targets': moving_entities,
        'settings': settings, 'frame_count': count, 'completed_frames': 0,
        'temporal_strata_spp': strata_spp, 'total_spatial_temporal_spp_per_pixel': sum(strata_spp),
        'primary_pixel_samples': args.width * args.height * args.spp * count,
        'frame_times': {'first': args.start, 'last': args.start + (count - 1) / args.fps},
        'temporal_times': {'first_frame': [args.start + offset for offset in offsets],
                           'last_frame': [args.start + (count - 1) / args.fps + offset for offset in offsets]},
        'runtime': {'python': sys.executable, 'isolated_python': bool(sys.flags.isolated), 'threads': args.threads,
                    'encoder': str(APP_ROOT / 'runtime/bin/ffmpeg'),
                    'encoder_sha256': file_sha256(APP_ROOT / 'runtime/bin/ffmpeg'),
                    'curve_plugin_sha256': file_sha256(APP_ROOT / 'runtime/native/plugins/imaginery_bsplinecurve.so')},
        'implementation_sha256': {str(path.relative_to(APP_ROOT)): file_sha256(path) for path in sorted((APP_ROOT / 'app/imaginery').rglob('*.py'))},
        'runner_sha256': file_sha256(__file__),
        'pipeline': 'imaginery.video.export_video; evaluated 3D at every temporal stratum; linear integration; one OIDN pass per output frame; bundled FFmpeg/x264 CRF18 yuv420p',
        'cache_scope': 'Compiled source meshes/fields reuse disk caches. Changed entity poses invalidate the native scene cache. One process retains the LLVM/JIT runtime.',
        'retention': {'png_sequence': True, 'integrated_linear_aov_exr': args.keep_linear, 'source_snapshot': str(source_path)},
        'native_calls_observed': 0, 'native_build_seconds': 0.0, 'native_render_seconds': 0.0,
    }
    if not args.render:
        print(json.dumps(state, ensure_ascii=False, indent=2), flush=True)
        return 0

    existing = [str(path) for path in [output, output.with_suffix('.json'), frame_dir, production_path, source_path, event_path, fault_path, cancel_path, lock_path] if path.exists() or path.is_symlink()]
    if existing:
        raise FileExistsError('Use a new output path; existing artifacts are preserved: ' + ', '.join(existing))
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        stream.write(str(os.getpid()) + '\n')

    started = time.monotonic()
    events = event_path.open('x', encoding='utf-8', buffering=1)
    fault_log = fault_path.open('x', encoding='utf-8', buffering=1)
    faulthandler.enable(file=fault_log, all_threads=True)
    atomic_json(source_path, source)
    state.update(status='rendering', started_at_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), pid=os.getpid(), cancel_path=str(cancel_path))
    atomic_json(production_path, state)

    def emit(kind, **values):
        record = {'event': kind, 'elapsed_seconds': time.monotonic() - started, **values}
        text = json.dumps(record, ensure_ascii=False, allow_nan=False)
        events.write(text + '\n')
        print(text, flush=True)

    def request_cancel(signum, _frame):
        cancel_path.touch(exist_ok=True)
        emit('cancel_requested', signal=signum, path=str(cancel_path))

    signal.signal(signal.SIGINT, request_cancel)
    signal.signal(signal.SIGTERM, request_cancel)
    from imaginery.renderer import set_progress_callback
    from imaginery.video import export_video
    last_native_emit = [0.0]

    def native_progress(event):
        now = time.monotonic()
        if event.get('event') == 'render_started':
            state['native_calls_observed'] += 1
        if event.get('event') != 'render_progress' or now - last_native_emit[0] >= 5:
            last_native_emit[0] = now
            emit('native_progress', native_call=state['native_calls_observed'], completed_frames=state['completed_frames'], native=event)

    def frame_progress(event):
        completed = int(event['completed'])
        metadata_path = frame_dir / f'render_{completed - 1:06d}/frame.json'
        metadata = json.loads(metadata_path.read_text())
        sample_records = metadata.get('motion_blur', {}).get('samples', [])
        samples = []
        if sample_records:
            for record in sample_records:
                native = json.loads((metadata_path.parent / record['metadata']).read_text())
                samples.append({'time': record['time'], 'spp': record['spp'],
                                'build_seconds': native['timing']['build_seconds'],
                                'render_seconds': native['timing']['render_seconds_synchronized'],
                                'native_scene_cache_hit': native['scene_audit']['scene_cache']['hit'],
                                'snapshot_sha256': native['snapshot_sha256']})
        else:
            samples.append({'time': event['time'], 'spp': metadata['settings']['spp'],
                            'build_seconds': metadata['timing']['build_seconds'],
                            'render_seconds': metadata['timing']['render_seconds_synchronized'],
                            'native_scene_cache_hit': metadata['scene_audit']['scene_cache']['hit'],
                            'snapshot_sha256': metadata['snapshot_sha256']})
        elapsed = time.monotonic() - started
        state.update(completed_frames=completed, elapsed_seconds=elapsed,
                     estimated_remaining_seconds=elapsed / completed * (count - completed))
        state['native_build_seconds'] += sum(sample['build_seconds'] for sample in samples)
        state['native_render_seconds'] += sum(sample['render_seconds'] for sample in samples)
        atomic_json(production_path, state)
        emit('frame_completed', completed=completed, total=count, time=event['time'], samples=samples,
             estimated_remaining_seconds=state['estimated_remaining_seconds'])

    try:
        set_progress_callback(native_progress)
        emit('export_started', source_revision=source['revision'], source_hash=source_hash, settings=settings)
        result = export_video(source, project_dir, output, settings=settings, cancel_path=cancel_path, progress=frame_progress)
        state.update(status=result['status'], elapsed_seconds=time.monotonic() - started,
                     project_json_sha256_after=file_sha256(source_file), result=result)
        state['project_source_file_unchanged'] = state['project_json_sha256_before'] == state['project_json_sha256_after']
        atomic_json(production_path, state)
        emit('export_finished', status=result['status'], completed_frames=result['completed_frames'],
             output=str(output), sha256=result.get('sha256'), elapsed_seconds=state['elapsed_seconds'])
        return 0 if result['status'] == 'completed' else 2
    except Exception as exc:
        state.update(status='failed', error=repr(exc), elapsed_seconds=time.monotonic() - started)
        atomic_json(production_path, state)
        emit('export_failed', error=repr(exc))
        traceback.print_exc(file=fault_log)
        raise
    finally:
        set_progress_callback(None)
        faulthandler.disable()
        events.close()
        fault_log.close()
        lock_path.unlink(missing_ok=True)


if __name__ == '__main__':
    raise SystemExit(main())

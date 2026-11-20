#!/usr/bin/env python3
"""Resolve an existing lossless native R2 PNG sequence with exact scene motion.

This runs the same display-space TemporalResolve stage used by new video
exports. It reuses previously rendered lighting, captures new native geometry
guides at every original frame time, and records that no lighting was rendered.
An MP4 is never used as an input. Checkpoints bind the source, every input PNG,
the implementation, the settings, and the matching numeric history together.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--source-frames', type=Path, required=True)
    parser.add_argument('--runtime-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--count', type=int, required=True)
    parser.add_argument('--fps', type=float, required=True)
    parser.add_argument('--start', type=float, default=0)
    parser.add_argument('--settings', type=Path)
    parser.add_argument('--threads', type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument('--checkpoint-every', type=int, default=8)
    parser.add_argument('--max-frames-per-run', type=int, default=0,
                        help='Commit and pause after this many frames; zero processes all.')
    parser.add_argument('--retain-guides', default='0,7',
                        help='Comma-separated output indices; final guides are retained too.')
    parser.add_argument('--benchmark-guides', type=int, default=0,
                        help='Capture this many guides without running the resolver or encoding.')
    parser.add_argument('--encoder-crf', type=int, default=14)
    parser.add_argument('--resume', action='store_true')
    return parser.parse_args()


def sha(path):
    hasher = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def bootstrap(args):
    app = Path(__file__).resolve().parents[1]
    runtime = args.runtime_root.resolve()
    env = dict(os.environ)
    env.update(IMAGINERY_ROOT=str(runtime), IMAGINERY_RENDER_THREADS=str(args.threads),
               PYTHONNOUSERSITE='1', PYTHONUTF8='1')
    native = str(runtime / 'runtime/lib')
    if sys.platform.startswith('linux') and native not in env.get('LD_LIBRARY_PATH', '').split(os.pathsep):
        env['LD_LIBRARY_PATH'] = native
        os.execve(sys.executable, [sys.executable, '-I', '-u', str(Path(__file__).resolve()), *sys.argv[1:]], env)
    os.environ.update(env)
    sys.path[:0] = [str(app / 'app'), str(runtime / 'runtime/python')]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(runtime)
    return app, runtime


def main():
    args = arguments()
    if args.count <= 0 or args.fps <= 0 or args.checkpoint_every <= 0:
        raise ValueError('Count, frame rate, and checkpoint interval must be positive.')
    if not 0 <= args.encoder_crf <= 51:
        raise ValueError('Encoder CRF must be between 0 and 51.')
    app, runtime = bootstrap(args)
    import numpy as np
    from PIL import Image
    from imaginery import __version__
    from imaginery.motion_guides import capture_guides
    from imaginery.renderer import _profile, release_native_resources
    from imaginery.snapshot import prepare_snapshot
    from imaginery.store import atomic_json, digest, evaluate_timeline
    from imaginery.video import _asset_basis, _camera_cut, _resolve_history_key
    source_path = args.source.resolve()
    project = args.project.resolve()
    input_dir = args.source_frames.resolve()
    source = json.loads(source_path.read_text(encoding='utf-8'))
    source_hash = sha(source_path)
    def validate_display_camera(camera, index):
        profile = _profile(camera)
        expected = {'distortion': 0, 'chromatic_aberration': 0,
                    'vignette': 0, 'grain': 0, 'contrast': 1}
        invalid = {key: profile[key] for key, value in expected.items() if profile[key] != value}
        if invalid:
            raise ValueError(f'Cannot resolve cached PNG frame {index}: display finishing {invalid} '
                             'does not match unwarped native geometry guides. Use a fresh native export.')
    for index in range(args.count):
        validate_display_camera(evaluate_timeline(source, args.start + index / args.fps)['camera'], index)
    sequence_path = input_dir / 'sequence.json'
    original = json.loads(sequence_path.read_text(encoding='utf-8')) if sequence_path.is_file() else {}
    if original.get('fps') and float(original['fps']) != args.fps:
        raise ValueError('Frame rate differs from the archived native sequence.')
    if original.get('source_hash') and original['source_hash'] != digest(source):
        raise ValueError('Source snapshot differs from the archived native sequence.')
    if original.get('source_start_seconds', args.start) != args.start:
        raise ValueError('Start time differs from the archived native sequence.')
    input_paths = [input_dir / f'frame_{index:06d}.png' for index in range(args.count)]
    with Image.open(input_paths[0]) as first_image:
        width, height = first_image.size
    if width % 2 or height % 2:
        raise ValueError('H.264 yuv420p needs even dimensions.')
    input_hashes = [sha(path) for path in input_paths]
    original_records = original.get('frames', [])
    for index, value in enumerate(input_hashes):
        if index < len(original_records) and original_records[index].get('sha256') != value:
            raise ValueError(f'Archived native frame {index} changed.')
    settings = json.loads(args.settings.read_text(encoding='utf-8')) if args.settings else {}
    settings.setdefault('shutter_fraction', float(source.get('camera', {}).get('shutter', 0)) * args.fps)
    native = dict(original.get('settings', source.get('render', {})))
    native.update(width=width, height=height, backend='mitsuba', device='cpu', aov=True)
    native.pop('r2_resolve', None)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()

    def emit(event, **values):
        print(json.dumps(dict(event=event, elapsed_seconds=round(time.monotonic() - began, 3), **values),
                         ensure_ascii=False, allow_nan=False), flush=True)

    if args.benchmark_guides:
        samples = []
        previous = None
        for index in range(min(args.count, args.benchmark_guides)):
            started = time.monotonic()
            current = prepare_snapshot(source, project, time=args.start + index / args.fps)
            guides = capture_guides(current, previous, project, width, height, settings=native, resolve_only=True)
            item = {'index': index, 'seconds': time.monotonic() - started,
                    'geometry_pixels': int(np.count_nonzero(guides['geometry_valid'])),
                    'guide_timing': guides['_meta'].get('timing', {}),
                    'arrays': sorted(key for key in guides if not key.startswith('_'))}
            samples.append(item)
            emit('guide_benchmark', **item)
            previous = current
            del guides
        atomic_json(output.with_suffix('.guides-benchmark.json'),
                    {'source': str(source_path), 'dimensions': [width, height], 'samples': samples})
        release_native_resources()
        return 0

    from imaginery.temporal import TemporalResolve
    resolver = TemporalResolve(settings)
    assets = _asset_basis(source, project)
    implementation = {name: sha(app / 'app/imaginery' / name) for name in
                      ('temporal.py', 'motion_guides.py', 'renderer.py', 'snapshot.py', 'store.py', 'video.py')}
    implementation['resolve_r2_sequence.py'] = sha(Path(__file__))
    identity_fields = dict(source_file_sha256=source_hash, source=digest(source),
                           input_png_sha256=input_hashes, dimensions=[width, height],
                           count=args.count, fps=args.fps, start=args.start,
                           settings=settings, asset_basis=assets, implementation=implementation)
    identity = digest(identity_fields)
    frames = output.parent / (output.stem + '-frames')
    state_json = frames / 'sequence.json'
    if (output.exists() or frames.exists()) and not args.resume:
        raise FileExistsError('Choose a new output or explicitly resume its matching checkpoint.')
    frames.mkdir(exist_ok=True)
    report = dict(status='resolving', application_version=__version__,
                  export_kind='native_geometry_resolve_of_lossless_existing_render',
                  reused_lighting=True, fresh_lighting_render=False, native_light_samples_rendered=0,
                  source_native_renderer=original.get('settings', {}).get('backend', 'mitsuba'),
                  source_native_spp=original.get('settings', {}).get('spp'),
                  source_frames=str(input_dir), source_sequence_sha256=sha(sequence_path) if sequence_path.is_file() else None,
                  source_file=str(source_path), source_hash=digest(source), source_revision=source.get('revision'),
                  source_file_sha256=source_hash, source_unchanged=True, project=str(project),
                  asset_basis_sha256=digest(assets),
                  dimensions=[width, height], fps=args.fps, frame_count=args.count,
                  duration_seconds=args.count / args.fps, source_start_seconds=args.start,
                  completed_frames=0, frames=[], resolve_identity=identity, implementation=implementation,
                  resolve_settings=settings, native_resolution=True, upscale=False,
                  input_display_space='unwarped display-referred RGB; neutral finishing verified at every source frame time',
                  source_quantization_bits=8, display_profile_frames_checked=args.count,
                  input_png_sha256=input_hashes, output_path=str(output),
                  checkpoint_scope='Output PNGs and the matching numerical temporal state commit together.')
    first = 0
    previous = None
    if args.resume and state_json.is_file():
        prior = json.loads(state_json.read_text(encoding='utf-8'))
        if prior.get('resolve_identity') != identity:
            raise ValueError('Cannot resume: source PNGs, scene, settings, or implementation changed.')
        records = prior.get('frames', [])
        first = len(records)
        if prior.get('completed_frames') != first or first > args.count:
            raise ValueError('Inconsistent checkpoint frame count.')
        for index, record in enumerate(records):
            if record['index'] != index or sha(frames / f'frame_{index:06d}.png') != record['output_sha256']:
                raise ValueError('A completed resolved frame changed.')
        if first:
            saved = prior.get('checkpoint', {})
            state = frames / saved.get('path', 'missing.npz')
            if saved.get('frame_index') != first - 1 or sha(state) != saved.get('sha256'):
                raise ValueError('Missing or changed numeric temporal checkpoint.')
            resolver.load_state(state)
            previous = prepare_snapshot(source, project, time=args.start + (first - 1) / args.fps)
        report = prior
        report['status'] = 'resolving'
        report['resume_count'] = report.get('resume_count', 0) + 1
    records = report['frames']
    atomic_json(state_json, report)
    cancel = output.with_suffix('.cancel')
    if args.resume:
        cancel.unlink(missing_ok=True)
    def stop(signum, frame):
        cancel.touch(exist_ok=True)
        emit('cancel_requested', signal=signum)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    retained = {int(value) for value in args.retain_guides.split(',') if value.strip()}
    retained.add(args.count - 1)
    last_commit = first

    def commit(index):
        nonlocal last_commit
        slot = (index // args.checkpoint_every) % 2
        pending = frames / f'resolve-state-{slot}.pending.npz'
        state = frames / f'resolve-state-{slot}.npz'
        resolver.save_state(pending)
        os.replace(pending, state)
        report['checkpoint'] = {'path': state.name, 'frame_index': index, 'sha256': sha(state)}
        report['completed_frames'] = len(records)
        report['elapsed_seconds'] = time.monotonic() - began
        atomic_json(state_json, report)
        last_commit = len(records)
        emit('checkpoint', completed_frames=last_commit)

    try:
        for index in range(first, args.count):
            if cancel.exists():
                break
            started = time.monotonic()
            current = prepare_snapshot(source, project, time=args.start + index / args.fps)
            validate_display_camera(current['camera'], index)
            guides = capture_guides(current, previous, project, width, height, settings=native, resolve_only=True)
            guide_meta = guides.pop('_meta', {})
            with Image.open(input_paths[index]) as image:
                if image.size != (width, height):
                    raise ValueError(f'Frame {index} has different dimensions.')
                pixels = np.asarray(image.convert('RGB'), dtype=np.float32) / 255.0
            if _camera_cut(previous, current):
                resolver.reset('camera_cut')
            result, stats = resolver.process(pixels, guides,
                                             history_key=_resolve_history_key(current, assets, settings),
                                             frame_index=index)
            if result.shape != pixels.shape or not np.isfinite(result).all():
                raise RuntimeError('TemporalResolve produced invalid display pixels.')
            destination = frames / f'frame_{index:06d}.png'
            temporary = frames / f'frame_{index:06d}.pending.png'
            Image.fromarray(np.rint(np.clip(result, 0, 1) * 255).astype(np.uint8)).save(temporary)
            os.replace(temporary, destination)
            if index in retained:
                guide_path = frames / f'guides_{index:06d}.npz'
                with guide_path.with_suffix('.pending.npz').open('wb') as stream:
                    np.savez_compressed(stream, **{key: value for key, value in guides.items() if isinstance(value, np.ndarray)})
                os.replace(guide_path.with_suffix('.pending.npz'), guide_path)
                atomic_json(frames / f'guides_{index:06d}.json', guide_meta)
            record = dict(index=index, time_seconds=args.start + index / args.fps,
                          input_sha256=input_hashes[index], output_sha256=sha(destination),
                          resolve=stats, guide_seconds=guide_meta.get('timing', {}).get('total_seconds'),
                          seconds=time.monotonic() - started)
            records.append(record)
            previous = current
            del guides, pixels, result
            emit('frame', index=index, completed_frames=len(records), total_frames=args.count,
                 seconds=record['seconds'], guide_seconds=record['guide_seconds'])
            pause = args.max_frames_per_run > 0 and index + 1 - first >= args.max_frames_per_run
            if (index + 1) % args.checkpoint_every == 0 or index + 1 == args.count or pause or cancel.exists():
                commit(index)
            if pause:
                break
        if len(records) > last_commit:
            commit(len(records) - 1)
        if len(records) != args.count:
            report['status'] = 'cancelled' if cancel.exists() else 'paused'
            atomic_json(state_json, report)
            emit(report['status'], completed_frames=len(records))
            return 2
        ffmpeg = os.environ.get('IMAGINERY_FFMPEG') or shutil.which('ffmpeg')
        if not ffmpeg:
            candidate = runtime / 'runtime/bin' / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
            if candidate.is_file():
                ffmpeg = str(candidate)
        if not ffmpeg:
            raise RuntimeError('FFmpeg is required to encode the completed PNG sequence.')
        temporary_video = output.with_name(output.stem + '.pending.mp4')
        command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-framerate', str(args.fps),
                   '-i', str(frames / 'frame_%06d.png'), '-frames:v', str(args.count),
                   '-c:v', 'libx264', '-preset', 'slow', '-crf', str(args.encoder_crf),
                   '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(temporary_video)]
        emit('encoding', frames=args.count)
        with (frames / 'encoding.log').open('w') as log:
            subprocess.run(command, stdout=log, stderr=log, check=True)
        decode_command = [ffmpeg, '-v', 'error', '-nostdin', '-threads', '1',
                          '-i', str(temporary_video), '-map', '0:v:0', '-vsync', '0',
                          '-filter_threads', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1']
        decoded_bytes = 0
        with (frames / 'decoding.log').open('wb') as log:
            process = subprocess.Popen(decode_command, stdout=subprocess.PIPE, stderr=log)
            while block := process.stdout.read(4 * 1024 * 1024):
                decoded_bytes += len(block)
            process.stdout.close()
            if process.wait():
                raise RuntimeError('The completed video failed its full raw RGB decode.')
        expected_bytes = width * height * 3 * args.count
        if decoded_bytes != expected_bytes:
            raise RuntimeError(f'Decoded frame bytes {decoded_bytes} differ from expected {expected_bytes}.')
        os.replace(temporary_video, output)
        unchanged = (sha(source_path) == source_hash
                     and all(sha(path) == value for path, value in zip(input_paths, input_hashes))
                     and _asset_basis(source, project) == assets)
        if not unchanged:
            raise RuntimeError('Original source or input frames changed during processing.')
        report.update(status='completed', completed_frames=len(records), source_unchanged=True,
                      input_pngs_unchanged=True, source_assets_unchanged=True,
                      sha256=sha(output), bytes=output.stat().st_size,
                      elapsed_seconds=time.monotonic() - began, full_video_decode_passed=True,
                      decoded_frames=args.count, decoded_bytes=decoded_bytes,
                      encoder_command=command, decoder_command=decode_command)
        atomic_json(state_json, report)
        atomic_json(output.with_suffix('.json'), report)
        emit('completed', output=str(output), sha256=report['sha256'], frames=args.count)
        return 0
    except Exception as exc:
        del records[last_commit:]
        report.update(status='failed', completed_frames=last_commit, error=repr(exc))
        atomic_json(state_json, report)
        emit('failed', error=repr(exc), committed_frames=last_commit)
        raise
    finally:
        release_native_resources()


if __name__ == '__main__':
    raise SystemExit(main())

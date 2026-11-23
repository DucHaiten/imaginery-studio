#!/usr/bin/env python3
"""Create a separate spatial OIDN presentation from retained native linear frames.

Reads completed render metadata, raw EXR, raw PNG, snapshot and a verified
dependency overlay. Owns only a new output directory. A completed frame receipt
is its checkpoint; the final report verifies original inputs and clock. It never
renders light, changes geometry, accumulates temporal history or upscales.
Consumers must retain the raw render and use this derivative as presentation.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def record(path):
    path = Path(path).resolve()
    with path.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': checksum}


def save(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def bootstrap(args):
    app = args.app_root.resolve()
    runtime = args.runtime_root.resolve()
    overlay = args.dependency_overlay.resolve()
    manifest = json.loads(args.dependency_manifest.read_text(encoding='utf-8'))
    if manifest.get('package') != 'pyoidn' or manifest.get('version') != '2.5.1.0':
        raise ValueError('Presentation requires the existing pinned pyoidn 2.5.1.0 package')
    files = manifest.get('files', [])
    if not files:
        raise ValueError('Dependency manifest must list every recovered file')
    expected = set()
    for item in files:
        relative = Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Unsafe dependency manifest path')
        path = overlay / relative
        actual = record(path)
        if actual['bytes'] != item['bytes'] or actual['sha256'] != item['sha256']:
            raise ValueError('Dependency bytes differ: ' + str(relative))
        expected.add(relative.as_posix())
    actual = {p.relative_to(overlay).as_posix() for p in overlay.rglob('*') if p.is_file()}
    if actual != expected:
        raise ValueError('Dependency overlay contains unrecorded or missing files')
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(overlay), str(app / 'app'), str(runtime / 'runtime/python')]
    os.environ['IMAGINERY_ROOT'] = str(runtime)
    from importlib.metadata import version
    from imaginery import renderer, provenance
    import pyoidn
    if version('pyoidn') != '2.5.1.0' or not Path(pyoidn.__file__).resolve().is_relative_to(overlay):
        raise RuntimeError('The verified dependency overlay was not loaded')
    import mitsuba as mi
    mi.set_variant('llvm_ad_rgb')
    return {
        'application_implementation_sha256': provenance.implementation_hash(),
        'renderer': record(renderer.__file__), 'producer': record(__file__),
        'dependency_manifest': record(args.dependency_manifest),
        'dependency_overlay': str(overlay), 'verified_dependency_file_count': len(files),
        'pyoidn_version': version('pyoidn'), 'pyoidn_module': record(pyoidn.__file__),
        'mitsuba_version': mi.__version__, 'numpy_version': version('numpy'),
        'python': record(sys.executable),
    }


def present_frame(metadata_path, destination):
    import numpy as np
    import mitsuba as mi
    from PIL import Image
    from imaginery.renderer import denoise_linear, display_transform

    metadata_path = Path(metadata_path).resolve()
    metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
    if metadata.get('status') != 'completed' or metadata.get('finite') is not True:
        raise ValueError('Expected a completed finite native render')
    if metadata.get('settings', {}).get('transparent_background'):
        raise ValueError('This presentation consumer requires opaque native RGB input')
    paths = metadata['paths']
    inputs = {name: record(path) for name, path in {
        'metadata': metadata_path, 'raw_linear_exr': paths['linear_exr'],
        'raw_png': paths['png'], 'snapshot': paths['snapshot'],
    }.items()}
    raw = np.array(mi.Bitmap(paths['linear_exr']), dtype=np.float32, copy=True)
    height, width = int(metadata['height']), int(metadata['width'])
    if raw.shape != (height, width, 3) or not np.isfinite(raw).all():
        raise ValueError('Native linear input extent or values do not match render metadata')
    original = raw.copy()
    camera = metadata['camera']
    seed = int(metadata.get('settings', {}).get('seed', 0))
    expected_raw_png = display_transform(raw, camera, seed)
    with Image.open(paths['png']) as source_image:
        source_pixels = np.array(source_image.convert('RGB'), copy=True)
    raw_display_difference = np.abs(source_pixels.astype(np.int16) - expected_raw_png.astype(np.int16))
    # EXR storage can round radiance at display quantisation boundaries. Keep
    # this measured comparison, rather than assuming bit identity with the
    # renderer's in-memory display or treating it as new radiance evidence.
    filtered, native = denoise_linear(raw)
    if native['auxiliary'] != [] or native['binding_version'] != '2.5.1.0':
        raise RuntimeError('Unexpected native spatial resolver configuration')
    if filtered.shape != raw.shape or not np.isfinite(filtered).all() or not np.array_equal(raw, original):
        raise RuntimeError('Native resolver violated input preservation or output extent')
    destination.mkdir(parents=True, exist_ok=False)
    linear_path, png_path = destination / 'presentation.exr', destination / 'presentation.png'
    mi.Bitmap(np.ascontiguousarray(filtered, dtype=np.float32)).write(str(linear_path))
    displayed = display_transform(filtered, camera, seed)
    Image.fromarray(displayed).save(png_path)
    with Image.open(png_path) as image:
        if not np.array_equal(np.array(image), displayed):
            raise AssertionError('Presentation PNG consumer changed pixels')
    after = {name: record(item['path']) for name, item in inputs.items()}
    checks = {'input_files_preserved': after == inputs,
              'raw_array_preserved': np.array_equal(raw, original),
              'native_extent_preserved': filtered.shape == raw.shape,
              'finite_native_output': bool(np.isfinite(filtered).all()),
              'native_oidn_called': native['algorithm'] == 'Intel Open Image Denoise RT',
              'color_only': native['auxiliary'] == []}
    report = {
        'schema': 'imaginery.native-presentation-frame.v051', 'passed': all(checks.values()),
        'checks': checks, 'inputs': inputs, 'width': width, 'height': height,
        'camera': camera, 'display_seed': seed, 'native_spatial_resolver': native,
        'presentation': {'method': 'existing imaginery.renderer.denoise_linear, color-only OIDN RT',
                         'native_resolution': True, 'temporal_history': False, 'upscale': False,
                         'new_light_transport': False, 'detail_recovery_claimed': False},
        'raw_exr_display_comparison': {'max_abs_uint8': int(raw_display_difference.max()),
                                       'different_values': int(np.count_nonzero(raw_display_difference))},
        'outputs': {'linear_exr': record(linear_path), 'png': record(png_path)},
        'visual_acceptance_claimed': False,
    }
    save(destination / 'receipt.json', report)
    if not report['passed']:
        raise AssertionError('Native presentation verification failed')
    return report


def media_helper(app):
    path = app / 'tools/consume_oral_media_v051.py'
    spec = importlib.util.spec_from_file_location('presentation_media_consumer', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, record(path)


def present_sequence(args, output):
    sequence_input = record(args.sequence)
    sequence = json.loads(args.sequence.read_text(encoding='utf-8'))
    frames = sequence['frames']
    count = int(sequence['frame_count'])
    fps = Fraction(str(sequence['fps']))
    if sequence['status'] != 'completed' or len(frames) != count or count < 1 or fps <= 0:
        raise ValueError('Presentation requires the complete native sequence')
    if [x['index'] for x in frames] != list(range(count)):
        raise ValueError('Native sequence frame indices are not consecutive from zero')
    start = Fraction(str(sequence.get('source_start_seconds', 0)))
    for index, frame in enumerate(frames):
        if abs(float(start + index / fps) - float(frame['time'])) > 0.000000001:
            raise ValueError('Native source frame clock does not match sequence FPS')
    save(output / 'source-sequence.json', sequence)
    report = {'schema': 'imaginery.native-presentation-sequence.v051', 'status': 'processing',
              'source_sequence': sequence_input, 'frame_count': count, 'fps_rational': str(fps),
              'source_start_seconds': float(start), 'frames': []}
    for index, frame in enumerate(frames):
        item = present_frame(Path(frame['metadata']), output / 'frames' / f'{index:06d}')
        item.update(index=index, source_time=frame['time'], presentation_time=float(index / fps))
        report['frames'].append(item)
        save(output / 'sequence-receipt.json', report)
        print(json.dumps({'completed_frames': index + 1, 'total': count}), flush=True)
    media, helper_identity = media_helper(args.app_root.resolve())
    silent = output / 'presentation-silent.mp4'
    command = [media.executable('ffmpeg'), '-hide_banner', '-loglevel', 'error', '-n',
               '-framerate', str(fps), '-start_number', '0', '-i',
               str(output / 'frames/%06d/presentation.png'), '-frames:v', str(count),
               '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-pix_fmt', 'yuv420p',
               '-threads', '2', '-movflags', '+faststart', str(silent)]
    encoded = subprocess.run(command, check=True, capture_output=True, text=True, timeout=300)
    decoded = media.decoded_video(silent)
    checks = {
        'exact_frame_count': decoded['frame_count'] == count,
        'native_dimensions': all(decoded['width'] == x['width'] and decoded['height'] == x['height'] for x in report['frames']),
        'exact_presentation_clock': all(Fraction(str(x['time_base'])) * x['pts'] == index / fps
                                        for index, x in enumerate(decoded['frames'])),
        'nominal_duration': abs(decoded['duration_seconds'] - float(count / fps)) < 0.000000001,
        'source_sequence_preserved': record(args.sequence) == sequence_input,
        'frame_inputs_preserved': all(record(value['path']) == value
                                      for item in report['frames'] for value in item['inputs'].values()),
    }
    report.update(status='completed', checks=checks, passed=all(checks.values()),
                  native_resolution=True, temporal_history=False, upscale=False,
                  silent_video=record(silent), encoder_command=command,
                  encoder_stderr=encoded.stderr, decoded_silent_video=decoded,
                  media_helper=helper_identity,
                  media_executables={name: record(media.executable(name)) for name in ('ffmpeg', 'ffprobe')})
    if args.audio:
        mux = media.mux_audio(silent, args.audio.resolve(), output / 'presentation-speech-review.mp4', float(count / fps))
        save(output / 'audio-mux-consumer.json', mux)
        report['audio_mux'] = {'passed': mux['passed'], 'receipt': record(output / 'audio-mux-consumer.json'),
                               'video': mux['mux'], 'source_wav': mux['source_wav']}
        report['passed'] = report['passed'] and mux['passed']
    save(output / 'sequence-receipt.json', report)
    if not report['passed']:
        raise AssertionError('Presentation sequence or actual audio mux consumer failed')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--runtime-root', type=Path, required=True)
    parser.add_argument('--dependency-overlay', type=Path, required=True)
    parser.add_argument('--dependency-manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--frame-metadata', type=Path)
    source.add_argument('--sequence', type=Path)
    parser.add_argument('--audio', type=Path, help='Exact original mono WAV for a separate verified review mux')
    args = parser.parse_args()
    if args.audio and not args.sequence:
        parser.error('--audio applies only to --sequence')
    if args.output.exists():
        raise FileExistsError('Preserve previous presentation output and select a new directory')
    basis = bootstrap(args)
    from imaginery.provenance import implementation_hash
    started = time.monotonic()
    if args.frame_metadata:
        result = present_frame(args.frame_metadata, args.output)
    else:
        args.output.mkdir(parents=True, exist_ok=False)
        result = present_sequence(args, args.output)
    checks = {'frozen_application_preserved': implementation_hash() == basis['application_implementation_sha256'],
              'producer_preserved': record(__file__) == basis['producer'],
              'dependency_manifest_preserved': record(args.dependency_manifest) == basis['dependency_manifest']}
    final = {'schema': 'imaginery.presentation-production.v051', 'passed': result['passed'] and all(checks.values()),
             'basis': basis, 'checks': checks, 'output': str(args.output.resolve()),
             'elapsed_seconds': time.monotonic() - started,
             'scope': 'Separate color-only spatial OIDN presentation from retained native linear radiance; no new render, temporal accumulation, upscale or visual acceptance claim'}
    save(args.output / 'production.json', final)
    print(json.dumps(final, indent=2), flush=True)
    return 0 if final['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

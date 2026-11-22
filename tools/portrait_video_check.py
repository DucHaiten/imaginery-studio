#!/usr/bin/env python3
"""Check an actual native portrait MP4 and its authored camera orbit, without rendering.

Reuse the native complete RGB-to-PNG decode witness. Independently inspect the
returned MP4 with ffprobe and compare every retained camera with timeline keys.
"""
from __future__ import annotations

import argparse
import bisect
import copy
from fractions import Fraction
import hashlib
import hmac
import json
import math
from pathlib import Path
import shutil
import subprocess


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(value, *, ascii=True):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=ascii,
                         separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def numeric_error(actual, expected):
    if isinstance(expected, dict):
        require(set(actual) == set(expected), 'Camera fields differ from authored camera')
        return max((numeric_error(actual[k], v) for k, v in expected.items()), default=0.)
    if isinstance(expected, list):
        require(isinstance(actual, list) and len(actual) == len(expected), 'Camera array shape changed')
        return max((numeric_error(a, b) for a, b in zip(actual, expected)), default=0.)
    if isinstance(expected, (float, int)) and not isinstance(expected, bool):
        require(isinstance(actual, (float, int)) and math.isfinite(actual), 'Nonfinite camera value')
        return abs(actual - expected)
    require(actual == expected, 'Camera nonnumeric field changed')
    return 0.


def interpolate(a, b, u):
    if isinstance(a, list):
        return [interpolate(x, y, u) for x, y in zip(a, b)]
    return a + (b - a) * u


def camera_at(source, time):
    camera = copy.deepcopy(source['camera'])
    for track in source.get('timeline', {}).get('tracks', []):
        if track['target'] != 'camera':
            continue
        keys = sorted(track['keyframes'], key=lambda row: row['time'])
        if not keys:
            continue
        index = bisect.bisect_right([key['time'] for key in keys], time)
        if index == 0:
            value = keys[0]['value']
        elif index == len(keys):
            value = keys[-1]['value']
        else:
            left, right = keys[index - 1:index + 1]
            value = (left['value'] if track.get('interpolation', 'linear') == 'step' else
                     interpolate(left['value'], right['value'], (time - left['time']) / (right['time'] - left['time'])))
        target = camera
        fields = track['property'].split('.')
        for field in fields[:-1]:
            target = target[field]
        target[fields[-1]] = copy.deepcopy(value)
    return camera


def verify(args):
    delivery = args.delivery.resolve()
    returned = read(delivery / 'video-result.json')
    sequence = returned.get('result') or returned
    frozen = read(delivery / 'frozen.json')
    video = Path(sequence['output_path']).resolve()
    require(video.is_file(), 'Actual returned video is missing')
    require(sequence.get('status') == 'completed', 'Native sequence is not completed')
    expected_duration = args.frames / args.fps
    require(sequence['frame_count'] == args.frames and sequence['completed_frames'] == args.frames,
            'Native frame count differs from the requested complete sequence')
    require(sequence['fps'] == args.fps and sequence['dimensions'] == [args.width, args.height],
            'Native FPS or dimensions differ from the delivery contract')
    require(abs(sequence['duration_seconds'] - expected_duration) < .000001, 'Native duration differs')
    basis = returned['input_basis']
    require(basis == frozen['basis'], 'Native video input basis differs from frozen final source')
    project = Path(returned['project_dir']).resolve()
    job_folder = Path(returned['output_dir']).resolve()
    requested = read(job_folder / 'requested_source.json')
    canonical = copy.deepcopy(requested)
    canonical.pop('selection', None)
    require(digest(canonical) == basis['source_hash'], 'Requested source bytes differ from native input basis')
    current = read(project / 'project.json')
    current.pop('selection', None)
    require(digest(current) == basis['source_hash'], 'Current project source changed after video capture')
    key = (project / 'history' / 'workflow' / 'receipt.key').read_bytes()

    def sealed(path):
        record = read(path)
        signature = record.pop('signature', None)
        expected = hmac.new(key, digest(record).encode(), hashlib.sha256).hexdigest()
        require(isinstance(signature, str) and hmac.compare_digest(signature, expected), 'Native receipt integrity failed')
        return record

    checked_assets = {}
    def verify_closure(path):
        closure = read(path)
        for item in closure['files']:
            actual = Path(path).parent / item['path'] if closure.get('paths_relative_to') == 'manifest' else Path(item['path'])
            require(actual.is_file() and actual.stat().st_size == item['bytes'], 'Retained native asset missing or size changed')
            stat = actual.stat()
            cache = (str(actual.resolve()), stat.st_size, stat.st_mtime_ns)
            if cache not in checked_assets:
                checked_assets[cache] = sha(actual)
            require(checked_assets[cache] == item['sha256'], 'Retained native asset content changed')
        return closure

    require(verify_closure(returned['input_manifest'])['basis'] == basis,
            'Retained input closure belongs to a different video basis')
    video_sha = sha(video)
    receipt = sealed(sequence['receipt_path'])
    require(receipt['sha256'] == video_sha == sequence['sha256'], 'Video bytes differ from producer receipt')
    require(receipt['basis'] == basis and not receipt.get('stale'), 'Video receipt is stale')
    temporal_path = project / 'history' / 'workflow' / ('temporal-' + video_sha[:24] + '.json')
    temporal = sealed(temporal_path)
    require(temporal['basis'] == basis and temporal['artifact']['sha256'] == video_sha, 'Temporal proof belongs to another source/video')
    media = sequence['media_validation']
    require(media['status'] == 'passed' and media['encoded_sha256'] == video_sha,
            'Native full-frame decoder witness is absent or mismatched')
    require(media['decoded_frames'] == args.frames and media['fps'] == args.fps
            and media['dimensions'] == [args.width, args.height], 'Native decode witness dimensions/timing differ')
    require(temporal['media'] == media, 'Sealed decoder witness differs from returned sequence')
    require(receipt['validation']['frames'] == sequence['frames'],
            'Returned native frame records differ from the sealed producer receipt')
    sealed_artifacts = {str(Path(item['path']).resolve()): item['sha256'] for item in temporal['artifacts']}
    probe = shutil.which('ffprobe')
    require(bool(probe), 'ffprobe is unavailable')
    command = [probe, '-v', 'error', '-select_streams', 'v:0', '-count_frames',
               '-show_entries', 'stream=codec_name,width,height,avg_frame_rate,r_frame_rate,nb_read_frames,duration:format=duration',
               '-of', 'json', str(video)]
    decoded = json.loads(subprocess.run(command, check=True, capture_output=True, text=True, timeout=120).stdout)
    require(len(decoded['streams']) == 1, 'Expected one selected video stream')
    stream = decoded['streams'][0]
    require(stream['codec_name'] == 'h264', 'Unexpected video codec')
    require([stream['width'], stream['height']] == [args.width, args.height], 'Actual MP4 dimensions differ')
    require(Fraction(stream['avg_frame_rate']) == Fraction(str(args.fps))
            and Fraction(stream['r_frame_rate']) == Fraction(str(args.fps)), 'Actual MP4 frame rate differs')
    require(int(stream['nb_read_frames']) == args.frames, 'Actual decoded MP4 frame count differs')
    require(abs(float(decoded['format']['duration']) - expected_duration) < .001
            and abs(float(stream['duration']) - expected_duration) < .001, 'Actual MP4 duration differs')
    frames, comparisons = sequence['frames'], media['frames']
    require(len(frames) == len(comparisons) == args.frames, 'Incomplete native frame records')
    unique_decoded_frames = len({row['decoded_rgb_sha256'] for row in comparisons})
    unique_native_pngs = len({row['sha256'] for row in frames})
    require(unique_decoded_frames > 1 and unique_native_pngs > 1,
            'Encoded/native sequence consists of one repeated image')
    start = sequence['source_start_seconds']
    frame_dir = Path(sequence['frame_directory'])
    positions, cameras, frame_proofs, static_hashes = [], [], [], set()
    max_camera_error = 0.
    for index, (row, comparison) in enumerate(zip(frames, comparisons)):
        time = start + index / args.fps
        require(row['index'] == comparison['index'] == index and abs(row['time'] - time) < .000001,
                'Missing, reordered or incorrectly timed source frame')
        png = frame_dir / ('frame_' + str(index).zfill(6) + '.png')
        require(sha(png) == row['sha256'] == comparison['source_png_sha256'], 'Native PNG witness changed')
        metadata = read(row['metadata'])
        metadata_sha = sha(row['metadata'])
        require(metadata_sha == sealed_artifacts.get(str(Path(row['metadata']).resolve())),
                'Native frame metadata differs from sealed temporal proof')
        require(metadata['status'] == 'completed' and metadata['renderer']['backend'] in ('mitsuba', 'luxcore'),
                'Frame lacks a completed native renderer witness')
        snapshot_path = Path(metadata['paths']['snapshot'])
        snapshot = read(snapshot_path)
        require(digest(snapshot, ascii=False) == metadata['snapshot_sha256'], 'Actual frame snapshot hash changed')
        manifest_path = Path(row['retained_compiled_manifest']).resolve()
        require(sha(manifest_path) == sealed_artifacts.get(str(manifest_path)),
                'Frame compiled closure differs from sealed temporal proof')
        verify_closure(manifest_path)
        camera = snapshot['camera']
        require(not any(name in camera for name in ('world_to_camera', 'fx', 'fy', 'cx', 'cy')),
                'Calibrated camera fields could override the authored perspective orbit')
        error = max(numeric_error(camera, camera_at(requested, time)),
                    numeric_error(metadata['camera'], camera), numeric_error(row['camera'], camera))
        require(error <= .0000000001, 'Actual native camera differs from authored timeline')
        max_camera_error = max(max_camera_error, error)
        require(abs(snapshot['timeline']['time'] - time) < .000001, 'Snapshot evaluated at a different time')
        require(metadata['sampling']['complete_pixel_samples'] == args.width * args.height * metadata['settings']['spp'],
                'Native frame did not complete its requested pixel samples')
        positions.append(camera['position'])
        cameras.append(camera)
        static_hashes.add(digest({name: snapshot.get(name) for name in ('entities', 'materials', 'lights', 'environment')}))
        frame_proofs.append({'index': index, 'time': time, 'snapshot_sha256': metadata['snapshot_sha256'],
                             'metadata_sha256': metadata_sha, 'native_png_sha256': row['sha256'],
                             'camera_position_m': camera['position'], 'camera_numeric_error': error})
    require(len(static_hashes) == 1, 'Portrait geometry/materials/lights changed during the camera-only orbit')
    unique_positions = len({tuple(position) for position in positions})
    require(unique_positions == args.frames, 'Camera positions repeat; the sequence does not sample a continuous full orbit')
    endpoint = camera_at(requested, start + expected_duration)
    require(numeric_error(endpoint, cameras[0]) <= .0000000001, 'Authored orbit endpoint does not close to its first camera')
    position_tracks = [track for track in requested['timeline']['tracks']
                       if track['target'] == 'camera' and track['property'] == 'position']
    require(len(position_tracks) == 1, 'Orbit needs exactly one camera.position track')
    keys = sorted(position_tracks[0]['keyframes'], key=lambda row: row['time'])
    require(len(keys) == args.frames + 1 and all(abs(row['time'] - (start + i / args.fps)) < .000001
            for i, row in enumerate(keys)), 'Orbit needs one key per encoded sample plus its closing endpoint')
    # Check one actual revolution around the fixed target, not merely endpoint equality.
    import numpy as np
    center = np.asarray(cameras[0]['target'], float)
    up = np.asarray(cameras[0]['up'], float)
    up /= np.linalg.norm(up)
    points = np.asarray(positions + [endpoint['position']], float) - center
    height = points @ up
    radial = points - height[:, None] * up
    radius = np.linalg.norm(radial, axis=1)
    require(radius.min() > 0 and float(np.ptp(radius)) < .0000000001 and float(np.ptp(height)) < .0000000001,
            'Camera path is not the declared constant-height circular orbit')
    require(all(numeric_error(camera['target'], cameras[0]['target']) <= .0000000001 for camera in cameras),
            'Camera target moves during portrait orbit')
    steps = np.arctan2(np.cross(radial[:-1], radial[1:]) @ up,
                       np.einsum('ij,ij->i', radial[:-1], radial[1:]))
    degrees = float(np.degrees(steps.sum()))
    require((np.all(steps > 0) or np.all(steps < 0)) and abs(abs(degrees) - 360) < .00001,
            'Native camera sequence does not cover one continuous 360-degree revolution')
    require(sha(video) == video_sha, 'MP4 changed while checking')
    return {'schema': 'imaginery.portrait-video-check/1', 'passed': True,
            'scope': 'Encoded media integrity, actual native per-frame source/camera and one full orbit; visual quality remains unassessed',
            'video': {'path': str(video), 'sha256': video_sha, 'ffprobe': decoded},
            'basis': basis, 'producer_receipt': str(sequence['receipt_path']), 'temporal_receipt': str(temporal_path),
            'native_full_rgb_comparison_reused': True, 'additional_pixel_comparison_run': False,
            'motion': {'native_frames': args.frames, 'fps': args.fps, 'duration_seconds': expected_duration,
                       'position_keyframes': len(keys), 'unique_camera_positions': unique_positions,
                       'unique_decoded_rgb_frames': unique_decoded_frames, 'unique_native_pngs': unique_native_pngs,
                       'max_camera_numeric_error': max_camera_error, 'orbit_degrees': degrees,
                       'radius_m': float(radius.mean()), 'closing_endpoint_encoded': False,
                       'static_scene_fingerprint_count': len(static_hashes),
                       'native_reconstruction': sequence['reconstruction'],
                       'new_frame_generation': 'Each time has a completed native ray-traced source snapshot; no inserted display-frame interpolation'},
            'retained_assets_hashed': len(checked_assets), 'frames': frame_proofs,
            'visual_acceptance': 'NOT_ASSESSED'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delivery', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--fps', type=float, default=24)
    parser.add_argument('--frames', type=int, default=144)
    parser.add_argument('--width', type=int, default=720)
    parser.add_argument('--height', type=int, default=720)
    args = parser.parse_args()
    output = (args.output or args.delivery / 'video-check.json').resolve()
    try:
        report = verify(args)
    except Exception as exc:
        report = {'schema': 'imaginery.portrait-video-check/1', 'passed': False,
                  'delivery': str(args.delivery.resolve()), 'error_type': type(exc).__name__, 'error': str(exc)}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'report': str(output),
                      'video': report.get('video', {}).get('path'), 'error': report.get('error')}, ensure_ascii=False))
    raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()

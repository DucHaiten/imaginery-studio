"""Record every actual H264-decoded frame and make deterministic review sheets."""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil

import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(video, output, expected_count, fps):
    video = video.resolve(); output = output.resolve()
    original_sha = sha(video)
    output.mkdir(parents=True, exist_ok=False)
    font = ImageFont.truetype('DejaVuSans.ttf', 13)
    caption = 24; header = 28; size = 192; columns = 4; rows = 5
    sheets = []; frames = []; canvas = None; drawn = None

    def finish():
        if canvas is None:
            return
        number = len(sheets) + 1; filename = 'contact-sheet-' + str(number).zfill(2) + '.png'
        path = output / filename; canvas.save(path)
        members = [row['index'] for row in frames if row['sheet'] == filename]
        sheets.append({'path': filename, 'bytes': path.stat().st_size, 'sha256': sha(path),
            'frame_indices': members, 'first_index': min(members), 'last_index': max(members)})

    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        raise RuntimeError('Existing FFmpeg and ffprobe executables are required')
    probe_command = [ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_streams', '-show_frames', '-of', 'json', str(video)]
    info = json.loads(subprocess.run(probe_command, check=True, capture_output=True, text=True).stdout)
    stream = info['streams'][0]; width, height = stream['width'], stream['height']; time_base = Fraction(stream['time_base'])
    decode_command = [ffmpeg, '-v', 'error', '-i', str(video), '-map', '0:v:0', '-vsync', '0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1']
    decoded = subprocess.run(decode_command, check=True, capture_output=True).stdout
    frame_bytes = width * height * 3
    if len(decoded) != len(info['frames']) * frame_bytes:
        raise AssertionError('Actual RGB decode and probed frame counts differ')
    for index, frame in enumerate(info['frames']):
        rgb = np.frombuffer(decoded[index * frame_bytes:(index + 1) * frame_bytes], dtype=np.uint8).reshape(height, width, 3)
        if rgb.shape != (384, 384, 3):
            raise ValueError('This retained review expects actual384px native frames')
        local = index % (columns * rows)
        if local == 0:
            finish()
            canvas = Image.new('RGB', (columns * size, header + rows * (size + caption)), (238, 238, 238))
            drawn = ImageDraw.Draw(canvas)
            drawn.text((6, 6), 'Native H264 decoded frames ' + str(index) + ' to ' + str(min(index + 19, expected_count - 1)),
                fill=(20, 20, 20), font=font)
        sheet = 'contact-sheet-' + str(index // (columns * rows) + 1).zfill(2) + '.png'
        time = Fraction(frame['pts']) * time_base
        x = (local % columns) * size; y = header + (local // columns) * (size + caption)
        # Exact spatial decimation only. Every decoded temporal frame is kept.
        thumbnail = Image.fromarray(rgb[::2, ::2].copy())
        canvas.paste(thumbnail, (x, y))
        drawn.text((x + 4, y + size + 4), f'{index:03d}  t={float(time):.6f}s', fill=(20, 20, 20), font=font)
        frames.append({'index': index, 'pts': frame['pts'], 'time_base': str(time_base),
            'time_seconds': float(time), 'expected_source_seconds': index / fps,
            'clock_exact': time == Fraction(index, fps), 'width': width, 'height': height,
            'rgb24_sha256': hashlib.sha256(rgb.tobytes()).hexdigest(),
            'sheet': sheet, 'row': local // columns, 'column': local % columns})
    finish()
    indices = [row['index'] for row in frames]
    checks = {'video_unchanged_during_decode': sha(video) == original_sha,
        'all_expected_frames_decoded': len(frames) == expected_count,
        'every_index_once_in_order': indices == list(range(expected_count)),
        'every_index_once_on_sheets': [index for row in sheets for index in row['frame_indices']] == indices,
        'all_native_pts_match_source_clock': all(row['clock_exact'] for row in frames)}
    manifest = {'schema': 'imaginery.complete-decoded-native-video-review.v1',
        'scope': 'Every frame from the actual retained native H264 stream; contact sheets aid actual review and do not supply acceptance',
        'video': {'path': str(video), 'bytes': video.stat().st_size, 'sha256': original_sha},
        'generator_sha256': sha(__file__), 'frame_count': len(frames), 'fps': fps,
        'decoder': {'ffmpeg': {'path': ffmpeg, 'sha256': sha(ffmpeg)}, 'ffprobe': {'path': ffprobe, 'sha256': sha(ffprobe)}, 'probe_command': probe_command, 'decode_command': decode_command},
        'layout': {'columns': columns, 'rows': rows, 'thumbnail_pixels': [size, size],
            'thumbnail_operation': 'rgb24[::2, ::2], no spatial interpolation',
            'temporal_selection': 'all decoded frames, no interpolation or omissions', 'index_base': 0},
        'frames': frames, 'sheets': sheets, 'checks': checks, 'passed': all(checks.values()),
        'actual_visual_review': 'pending root observer', 'final_character_acceptance': False}
    (output / 'decoded-frame-identities.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    shutil.copy2(__file__, output / Path(__file__).name)
    if not manifest['passed']:
        raise AssertionError(checks)
    return {'frames': len(frames), 'sheets': len(sheets), 'checks': checks,
        'manifest_sha256': sha(output / 'decoded-frame-identities.json')}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-count', type=int, required=True)
    parser.add_argument('--fps', type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.video, args.output, args.expected_count, args.fps), sort_keys=True))

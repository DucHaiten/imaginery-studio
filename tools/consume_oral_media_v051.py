"""Inspect an actual silent native stream and its explicitly separate audio mux.

Use the same existing FFmpeg/ffprobe discovery as the native runtime. No PyAV
or imageio-ffmpeg package is required. Decoded pixel, PTS and lossy PCM claims
remain separate from original WAV byte identity.
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np
import soundfile as sf
from scipy.signal import correlate, correlation_lags


def record(path):
    path = Path(path).resolve()
    with path.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': checksum}


def executable(name):
    candidate = os.environ.get('IMAGINERY_' + name.upper()) or shutil.which(name)
    if not candidate or not Path(candidate).is_file():
        raise RuntimeError('Existing native ' + name + ' executable is missing')
    return str(Path(candidate).resolve())


def probe(path, selector):
    command = [executable('ffprobe'), '-v', 'error', '-select_streams', selector,
               '-show_streams', '-show_frames', '-of', 'json', str(path)]
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
    data = json.loads(result.stdout)
    if len(data['streams']) != 1 or not data.get('frames'):
        raise ValueError('Expected one nonempty decoded media stream')
    return data, command


def decoded_video(path):
    data, probe_command = probe(path, 'v:0'); stream = data['streams'][0]
    width, height = stream['width'], stream['height']; time_base = Fraction(stream['time_base'])
    command = [executable('ffmpeg'), '-v', 'error', '-i', str(path), '-map', '0:v:0',
               '-vsync', '0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1']
    raw = subprocess.run(command, check=True, capture_output=True, timeout=120).stdout
    stride = width * height * 3
    if len(raw) != len(data['frames']) * stride:
        raise ValueError('Decoded RGB extent differs from probed presentation frames')
    frames = [{'pts': row['pts'], 'time_base': str(time_base),
               'time_seconds': float(row['pts'] * time_base),
               'rgb_sha256': hashlib.sha256(raw[i * stride:(i + 1) * stride]).hexdigest()}
              for i, row in enumerate(data['frames'])]
    return {'frames': frames, 'frame_count': len(frames), 'width': width, 'height': height,
            'duration_seconds': float(int(stream['duration_ts']) * time_base),
            'probe_command': probe_command, 'decode_command': command}


def decoded_audio(path):
    data, probe_command = probe(path, 'a:0'); stream = data['streams'][0]
    rate, channels = int(stream['sample_rate']), int(stream['channels'])
    time_base = Fraction(stream['time_base'])
    command = [executable('ffmpeg'), '-v', 'error', '-i', str(path), '-map', '0:a:0',
               '-f', 'f32le', '-acodec', 'pcm_f32le', 'pipe:1']
    raw = subprocess.run(command, check=True, capture_output=True, timeout=120).stdout
    samples = np.frombuffer(raw, dtype='<f4').reshape(-1, channels).copy()
    frames = [{'pts': row['pts'], 'time_base': str(time_base),
               'time_seconds': float(row['pts'] * time_base), 'samples': row['nb_samples'],
               'sample_rate': rate} for row in data['frames']]
    if len(samples) != sum(row['samples'] for row in frames):
        raise ValueError('Actual decoded audio extent differs from its probed sample count')
    return samples, {'frames': frames, 'rate': rate, 'channels': channels,
        'duration_seconds': float(int(stream['duration_ts']) * time_base),
        'probe_command': probe_command, 'decode_command': command}


def compare_mux(video, wav, mux):
    before = [record(path) for path in (video, wav, mux)]
    original, review = decoded_video(video), decoded_video(mux)
    pcm, rate = sf.read(wav, always_2d=True); decoded, audio = decoded_audio(mux)
    if pcm.shape[1] != 1 or audio['channels'] != 1 or audio['rate'] != rate:
        raise ValueError('Review mux changed the declared public mono sample rate or layout')
    decoded = decoded[:, 0].astype(float); original_pcm = pcm[:, 0]
    amount = min(len(decoded), len(original_pcm))
    cross = correlate(decoded, original_pcm, mode='full', method='fft')
    lags = correlation_lags(len(decoded), len(original_pcm), mode='full')
    lag = int(lags[int(np.argmax(cross))])
    audio_start = audio['frames'][0]['time_seconds']; offset = audio_start + lag / rate
    error = decoded[:amount] - original_pcm[:amount]
    checks = {
        'native_video_pixels_preserved': [r['rgb_sha256'] for r in original['frames']] == [r['rgb_sha256'] for r in review['frames']],
        'native_video_pts_preserved': [r['time_seconds'] for r in original['frames']] == [r['time_seconds'] for r in review['frames']],
        'exact_source_wav_extent_retained': audio['duration_seconds'] >= len(pcm) / rate,
        'video_covers_source_wav_extent': review['duration_seconds'] >= len(pcm) / rate,
        'audio_and_video_start_at_zero': review['frames'][0]['time_seconds'] == audio_start == 0.,
        'decoded_audio_content_has_zero_sample_offset': lag == 0 and offset == 0.,
        'original_inputs_unchanged': before == [record(path) for path in (video, wav, mux)],
    }
    return {'schema': 'imaginery.independent-oral-media-consumer.v051', 'passed': all(checks.values()),
        'checks': checks, 'native_video': before[0], 'source_wav': before[1], 'mux': before[2],
        'decoder': {name: record(executable(name)) for name in ('ffmpeg', 'ffprobe')},
        'decoded_native_video': original, 'decoded_review_video': review,
        'decoded_audio_frames': audio['frames'], 'audio_probe_command': audio['probe_command'],
        'audio_decode_command': audio['decode_command'], 'decoded_audio_samples': len(decoded),
        'audio_duration_seconds': audio['duration_seconds'], 'source_sample_rate': rate,
        'source_samples': len(pcm), 'source_duration_seconds': len(pcm) / rate,
        'aac_correlation_at_declared_zero_offset': float(np.corrcoef(decoded[:amount], original_pcm[:amount])[0, 1]),
        'decoded_pcm_correspondence': {'method': 'full FFT cross-correlation against retained source PCM',
            'peak_delay_samples': lag, 'peak_delay_seconds': lag / rate,
            'first_audio_pts_seconds': audio_start, 'measured_source_content_offset_seconds': offset,
            'compared_samples': amount, 'zero_offset_rmse': float(np.sqrt(np.mean(error * error))),
            'zero_offset_max_abs_error': float(np.abs(error).max()), 'lossless_pcm_identity_claimed': False},
        'audio_start_seconds': audio_start, 'video_source_start_seconds': original['frames'][0]['time_seconds'],
        'video_encoding': 'Original native H264 stream copied without video re-encoding',
        'audio_encoding': 'AAC review derivative of retained exact PCM WAV',
        'encoder_scope': 'Separate explicit review mux; native export.video remains silent',
        'visual_acceptance_claimed': False}


def mux_audio(video, wav, output, duration):
    if Path(output).exists():
        raise FileExistsError('Preserve the existing review mux and use a new output')
    command = [executable('ffmpeg'), '-y', '-i', str(video), '-i', str(wav), '-map', '0:v:0', '-map', '1:a:0',
        '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-af', 'apad', '-t', str(duration), '-movflags', '+faststart', str(output)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError('Actual review mux failed: ' + result.stderr)
    report = compare_mux(video, wav, output)
    report.update(command=command, duration_seconds=duration, ffmpeg_stderr=result.stderr)
    return report

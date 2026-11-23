"""Actual H264/AAC media checks, including interior pixel and source-clock faults."""
import importlib.util
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('oral_media_consumer', ROOT / 'tools/consume_oral_media_v051.py')
media = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(media)


def encode(root, *, altered=False):
    root.mkdir()
    for i in range(6):
        pixels = np.full((48, 64, 3), [50 + i * 20, 110, 160], dtype=np.uint8)
        pixels[8:25, 10 + i:30 + i] = [230, 30, 20]
        if altered and i == 3:
            pixels[8:25, 10 + i:30 + i] = [20, 230, 30]
        Image.fromarray(pixels).save(root / f'{i:03d}.png')
    path = root / 'video.mp4'
    subprocess.run([media.executable('ffmpeg'), '-v', 'error', '-y', '-framerate', '12',
        '-i', str(root / '%03d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)], check=True)
    return path


@pytest.fixture(scope='module')
def actual(tmp_path_factory):
    root = tmp_path_factory.mktemp('oral-media')
    video = encode(root / 'original')
    rate = 22050; time = np.arange(6500) / rate
    pcm = (.35 * np.sin(2 * np.pi * (193 * time + 370 * time * time))
           + np.random.default_rng(721).normal(0, .018, len(time)))
    wav = root / 'source.wav'; sf.write(wav, pcm, rate, subtype='PCM_16')
    mux = root / 'review.mp4'; report = media.mux_audio(video, wav, mux, .5)
    return root, video, wav, mux, report


def test_actual_mux_preserves_pixels_pts_full_audio_and_zero_content_offset(actual):
    _, _, _, _, report = actual
    assert report['passed'], report
    assert all(report['checks'].values())
    assert report['decoded_native_video']['frame_count'] == 6
    assert report['decoded_pcm_correspondence']['peak_delay_samples'] == 0
    assert report['aac_correlation_at_declared_zero_offset'] > .99
    assert not report['decoded_pcm_correspondence']['lossless_pcm_identity_claimed']


def test_delayed_pcm_is_rejected_even_when_audio_pts_starts_at_zero(actual):
    root, video, wav, _, _ = actual
    pcm, rate = sf.read(wav)
    shifted = root / 'delayed.wav'; sf.write(shifted, np.r_[np.zeros(882), pcm], rate, subtype='PCM_16')
    mux = root / 'delayed-review.mp4'; media.mux_audio(video, shifted, mux, .5)
    report = media.compare_mux(video, wav, mux)
    assert not report['passed']
    assert report['checks']['audio_and_video_start_at_zero']
    assert report['checks']['native_video_pixels_preserved']
    assert not report['checks']['decoded_audio_content_has_zero_sample_offset']
    assert report['decoded_pcm_correspondence']['peak_delay_samples'] == 882


def test_changed_interior_native_frame_is_rejected_without_a_clock_change(actual):
    root, video, wav, _, _ = actual
    altered = encode(root / 'altered', altered=True)
    mux = root / 'altered-review.mp4'; media.mux_audio(altered, wav, mux, .5)
    report = media.compare_mux(video, wav, mux)
    assert not report['passed']
    assert report['checks']['native_video_pts_preserved']
    assert report['checks']['decoded_audio_content_has_zero_sample_offset']
    assert not report['checks']['native_video_pixels_preserved']

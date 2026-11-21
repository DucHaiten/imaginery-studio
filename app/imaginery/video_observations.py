"""Decoded video observations bound to source integer PTS and rational time base."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np


def decode_video_frames(path, *, frame_indices=None, frame_count=None, max_frames=300,
                        output_directory=None):
    """Decode requested presentation-order frames without deriving time from FPS.

    Each result frame includes RGB pixels, integer PTS, exact rational time base,
    floating seconds for numerical consumers and a digest of the decoded pixels.
    If output_directory is supplied, also persist that observation as a PNG.
    """
    import cv2
    from PIL import Image
    path = Path(path)
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_frames', '-show_streams', '-show_entries',
        'stream=time_base,width,height:frame=pts,best_effort_timestamp', '-of', 'json', str(path)],
        capture_output=True, text=True, check=True, timeout=120)
    metadata = json.loads(probe.stdout); streams = metadata.get('streams', []); records = metadata.get('frames', [])
    if len(streams) != 1 or not records:
        raise ValueError('Video has no decodable video presentation stream')
    base = Fraction(streams[0]['time_base'])
    if base <= 0:
        raise ValueError('Video time base must be positive')
    if frame_indices is not None and frame_count is not None:
        raise ValueError('Select video frame indices or frame_count, not both')
    if frame_indices is None:
        count = len(records) if frame_count is None else int(frame_count)
        if count < 1 or count > max_frames:
            raise ValueError('Requested decoded frame count exceeds the declared budget')
        indices = np.unique(np.linspace(0, len(records) - 1, min(count, len(records))).round().astype(int)).tolist()
    else:
        indices = list(frame_indices)
    if not indices or len(indices) > max_frames or any(type(i) is not int or not 0 <= i < len(records) for i in indices) or any(a >= b for a, b in zip(indices, indices[1:])):
        raise ValueError('Video frame indices must be unique ascending presentation ordinals within the stream')
    pts = []
    for index in indices:
        if records[index].get('pts') is None:
            raise ValueError('Decoded frame lacks source PTS; a best-effort or FPS clock cannot replace exact time')
        pts.append(int(records[index]['pts']))
    if any(a >= b for a, b in zip(pts, pts[1:])):
        raise ValueError('Selected video PTS must be strictly increasing')
    capture = cv2.VideoCapture(str(path)); output = Path(output_directory) if output_directory else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    frames = []; selected = dict(zip(indices, pts))
    try:
        if not capture.isOpened():
            raise ValueError('Video pixel decoder could not open the source stream')
        for ordinal in range(indices[-1] + 1):
            ok, pixels = capture.read()
            if not ok:
                raise ValueError('Video pixel decode stopped before the selected presentation frame')
            if ordinal not in selected:
                continue
            rgb = np.ascontiguousarray(cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)); timestamp = selected[ordinal] * base
            if rgb.shape[:2] != (streams[0]['height'], streams[0]['width']):
                raise ValueError('Video decoder rotation/size differs from the probed presentation stream')
            frame = {'index': ordinal, 'pts': selected[ordinal], 'time_base': str(base),
                'time_seconds': float(timestamp), 'timestamp_fraction': str(timestamp), 'rgb': rgb,
                'pixel_sha256': hashlib.sha256(rgb.tobytes()).hexdigest(), 'width': rgb.shape[1], 'height': rgb.shape[0]}
            if output:
                target = output / f'frame_{ordinal:08d}.png'; Image.fromarray(rgb).save(target); frame['path'] = str(target)
            frames.append(frame)
    finally:
        capture.release()
    return {'path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'time_base': str(base), 'timestamp_basis': 'decoded_source_pts', 'total_frames': len(records),
        'frames': frames, 'decoder': 'ffprobe source PTS + sequential OpenCV presentation-order pixels'}

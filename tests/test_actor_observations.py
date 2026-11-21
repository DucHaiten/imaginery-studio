import copy
import subprocess

import numpy as np
import pytest
from PIL import Image
from scipy.spatial.transform import Rotation

from imaginery.actor_observations import recover_camera, fit_observed_motion
from imaginery.video_observations import decode_video_frames
from imaginery.actors import generate_actor


def test_camera_is_recovered_from_unprepared_points_and_pixels():
    import cv2
    rng = np.random.default_rng(82); body = rng.normal(size=(33, 3)) * [.3, .8, .12]
    k = np.array([[810., 0, 320], [0, 790, 240], [0, 0, 1]])
    r, t = np.array([.2, -.13, .08]), np.array([.2, -.1, 4.2])
    pixels = cv2.projectPoints(body, r, t, k, None)[0].reshape(-1, 2)
    fit = recover_camera(body, pixels, np.ones(33), 640, 480, intrinsics=k)
    assert fit['reprojection_max_px'] < .00001
    assert np.allclose(fit['translation'], t, atol=.000001)
    assert np.allclose(fit['rotation_matrix'], Rotation.from_rotvec(r).as_matrix(), atol=.000001)
    hidden = np.zeros(33); hidden[:5] = 1
    with pytest.raises(ValueError, match='six'):
        recover_camera(body, pixels, hidden, 640, 480, intrinsics=k)


def test_inferred_motion_preserves_clock_scale_gap_and_metric_root_velocity():
    import cv2
    rig = generate_actor(body_plan='humanoid')['rig']; by_role = {j['role']: np.array(j['rest_position']) for j in rig['joints']}
    c = np.array([[1., 0, 0], [0, 0, 1], [0, -1, 0]])
    body = np.tile(by_role['head'], (33, 1))
    for side, indices in [('left', [11, 13, 15, 23, 25, 27]), ('right', [12, 14, 16, 24, 26, 28])]:
        for role, index in zip(['shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle'], indices):
            body[index] = by_role[side + '_' + role]
    body[15, 1] += .2; body[16, 1] -= .1
    body = (body - by_role['pelvis']) @ c
    k = np.array([[800., 0, 320], [0, 800, 240], [0, 0, 1]])
    records = []
    for i in range(2):
        pixels = cv2.projectPoints(body, np.zeros(3), np.array([.02 * i, 0, 4.]), k, None)[0].reshape(-1, 2)
        records.append({'status': 'observed_candidate', 'time_seconds': 7.01 + .1 * i, 'pts': 701 + 10 * i, 'time_base': '1/100',
            'body_points': body.tolist(), 'image_points': pixels.tolist(), 'confidence': [1.] * 33, 'width': 640, 'height': 480})
    records.append({'status': 'unobserved', 'time_seconds': 7.3, 'pts': 730, 'time_base': '1/100'})
    clip = fit_observed_motion(rig, records, intrinsics=k, body_scale=1., temporal_seconds=0)
    assert clip['status'] == 'inferred_candidate_with_gaps' and len(clip['gaps']) == 1
    assert clip['frames'][0]['time'] == 7.01 and clip['frames'][1]['source_pts'] == 711
    assert np.allclose(clip['frames'][1]['root_translation'], [.02, 0, 0], atol=.00001)
    assert np.allclose(clip['frames'][1]['root_velocity_mps'], [.2, 0, 0], atol=.00001)
    assert clip['camera_basis'].startswith('fixed camera')
    assert 'inferred' in clip['depth_semantics']


def test_variable_frame_rate_decode_keeps_integer_source_pts(tmp_path):
    for i in range(3):
        Image.new('RGB', (64, 48), (i * 70, 50, 20)).save(tmp_path / f'{i}.png')
    script = tmp_path / 'frames.txt'
    script.write_text("file '0.png'\nduration 0.04\nfile '1.png'\nduration 0.12\nfile '2.png'\nduration 0.08\nfile '2.png'\n")
    path = tmp_path / 'vfr.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', str(script),
        '-vsync', 'vfr', '-pix_fmt', 'yuv420p', '-y', str(path)], check=True, capture_output=True)
    decoded = decode_video_frames(path, frame_indices=[0, 1, 2, 3])
    stamps = [f['time_seconds'] for f in decoded['frames']]
    assert stamps == pytest.approx([0, .04, .16, .24], abs=.000001)
    assert decoded['timestamp_basis'] == 'decoded_source_pts'
    assert len({f['pixel_sha256'] for f in decoded['frames']}) == 3
    subset = decode_video_frames(path, frame_indices=[1, 3])
    assert [f['pts'] for f in subset['frames']] == [decoded['frames'][1]['pts'], decoded['frames'][3]['pts']]
    with pytest.raises(ValueError, match='ascending'):
        decode_video_frames(path, frame_indices=[2, 1])

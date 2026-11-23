"""Observe actual oral source consumption through public speech, native and GLB.

This continues the same retained .5 head, painted surface and body motion. It
does not supply visual acceptance, a finished-character verdict or a claim of
natural speech. Native clips keep their original silent video; a separately
recorded review mux uses the exact public speech WAV at source time zero.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from scipy.spatial import cKDTree

from imaginery.actor_surface import evaluate_actor
from imaginery.actors import deform_mesh, sample_motion
from imaginery.face_body_composition import _read as read_composition, compose_actor_rest
from imaginery.oral_region import validate_oral_binding
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest


ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'face-actor'; ENTITY = 'anatomical-specimen'
SETTINGS = {'width': 480, 'height': 480, 'spp': 32, 'batch_spp': 8,
    'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
    'max_depth': 5, 'denoise': False, 'aov': False}
CAMERAS = {'context': {'position': [.035, -.63, .055], 'target': [0, .065, -.025], 'up': [0, 0, 1], 'fov': 33},
    'front': {'position': [.00035, -.27, -.055], 'target': [.00035, .020, -.075], 'up': [0, 0, 1], 'fov': 24},
    'oblique': {'position': [.16, -.24, -.035], 'target': [.00035, .015, -.070], 'up': [0, 0, 1], 'fov': 26}}
SPEECH = {'text': 'Miệng mở rồi khép lại.', 'length_scale': 1.65, 'noise_scale': 0., 'noise_w_scale': 0.}
VIDEO_FPS = 96


def retain(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Retain prior evidence and use a new destination: ' + str(path))
    atomic_json(path, value)


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools' / filename)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


BASE = module('oral_retained_normal_helpers', 'qualify_face_normal_v051.py')
BASE.SETTINGS = SETTINGS


def input_reference(path, project):
    value = record(path); value['path'] = str(Path(path).relative_to(project))
    return value


def retain_inputs(asset_root, project):
    manifest = json.loads((asset_root / 'manifest.json').read_text())
    target = project / 'references' / 'oral_source'
    if target.exists():
        raise ValueError('This project already contains an oral source package')
    shutil.copytree(asset_root, target)
    for row in manifest['inventory']:
        path = target / row['relative_path']
        if file_sha256(path) != row['sha256'] or path.stat().st_size != row['bytes']:
            raise ValueError('Source oral package changed while retaining its inputs')
    inputs = {'base': input_reference(target / 'reference/makehuman_base.obj', project),
        'mapping': input_reference(project / 'references/anatomical_source/source-mapping.npz', project),
        'rig': input_reference(target / 'reference/default.mhskel', project),
        'weights': input_reference(target / 'reference/default_weights.mhw', project),
        'references': [input_reference(target / 'manifest.json', project)]}
    for key, folder, name, texture in [('teeth', 'teeth/teeth_base', 'teeth_base', 'teeth.png'),
                                      ('tongue', 'tongue/tongue01', 'tongue01', 'tongue01_diffuse.png')]:
        directory = target / 'assets' / folder
        inputs[key] = {'obj': input_reference(directory / (name + '.obj'), project),
            'mhclo': input_reference(directory / (name + '.mhclo'), project),
            'material': input_reference(directory / ('teeth.mhmat' if key == 'teeth' else name + '.mhmat'), project),
            'texture': input_reference(directory / texture, project)}
    return inputs, {'manifest': record(target / 'manifest.json'), 'files_checked': len(manifest['inventory']),
                    'actual_source_inputs': inputs}


def clock(source, project):
    actor = source['actors'][ACTOR]; binding, arrays = read_composition(actor, project)
    control = binding['oral_control']; weights = arrays['weights']; times = arrays['times']
    open_index = control['names'].index('open'); round_index = control['names'].index('round')
    open_key = int(np.argmax(weights[:, open_index])); round_key = int(np.argmax(weights[:, round_index]))
    if not weights[open_key, open_index] > 0 or not weights[round_key, round_index] > 0:
        raise ValueError('Actual public speech did not produce both open and round visemes')
    left = max(0, open_key - 1)
    interior = float(.37 * times[left] + .63 * times[open_key])
    if interior in times:
        raise ValueError('Chosen oral interior sample must lie strictly between actual public keys')
    body_end = actor['motions'][binding['body_motion_id']]['frames'][-1]['time']
    end = float(max(times[-1], body_end))
    sample_times = sorted(set([0., float(times[-1]), float(times[open_key]), float(times[round_key]), interior, end,
                              end * .17, end * .43, end * .79]))
    frame_count = math.ceil(end * VIDEO_FPS) + 2
    grid = np.arange(frame_count) / VIDEO_FPS
    grid_open = np.interp(grid, times, weights[:, open_index])
    return {'open_seconds': float(times[open_key]), 'round_seconds': float(times[round_key]),
        'interior_seconds': interior, 'return_seconds': end, 'sample_times_seconds': sample_times,
        'face_duration_seconds': float(times[-1]), 'body_duration_seconds': float(body_end),
        'video_fps': VIDEO_FPS, 'video_duration_seconds': float(frame_count / VIDEO_FPS),
        'video_frame_count': frame_count, 'last_video_sample_seconds': float(grid[-1]),
        'uniform_video_max_open_weight': float(grid_open.max()),
        'uniform_video_open_frames': int(np.count_nonzero(grid_open > 0)),
        'public_face_keyframes': len(times), 'source_start_seconds': 0.}


def closest_actor_hits(vertices, faces, part_ids, camera, points, width=96, height=64):
    """Closest opaque-actor triangle per perspective ray in the actual lip ROI.

    This measures geometry visibility, not lighting or visual acceptance. All
    actor triangles participate, including the pre-existing occluding lip strip.
    """
    origin = np.asarray(camera['position']); forward = np.asarray(camera['target']) - origin
    forward /= np.linalg.norm(forward); right = np.cross(forward, camera['up']); right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    def project(v):
        relative = v - origin; depth = relative @ forward
        return np.column_stack((relative @ right / depth, relative @ up / depth))
    projected = project(points); low, high = projected.min(0), projected.max(0)
    padding = np.maximum((high - low) * .08, [.002, .002]); low -= padding; high += padding
    gx, gy = np.meshgrid(np.linspace(low[0], high[0], width), np.linspace(low[1], high[1], height))
    screen = np.column_stack((gx.ravel(), gy.ravel()))
    direction = forward + screen[:, :1] * right + screen[:, 1:] * up
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    projected_faces = project(vertices)[faces]
    lower, upper = projected_faces.min(1), projected_faces.max(1)
    selected = np.all(upper >= low, axis=1) & np.all(lower <= high, axis=1)
    face_indices = np.flatnonzero(selected); triangles = vertices[faces[selected]]
    a = triangles[:, 0]; edge1 = triangles[:, 1] - a; edge2 = triangles[:, 2] - a
    s = origin - a; q = np.cross(s, edge1); numerator = np.einsum('ij,ij->i', edge2, q)
    result = np.full(len(screen), -1, dtype=int)
    for start in range(0, len(screen), 32):
        rays = direction[start:start + 32]
        p = np.cross(rays[:, None, :], edge2[None])
        det = np.einsum('mij,ij->mi', p, edge1)
        inverse = np.zeros_like(det); np.divide(1., det, out=inverse, where=np.abs(det) > .000000000001)
        u = np.einsum('mij,ij->mi', p, s) * inverse
        v = np.einsum('mj,ij->mi', rays, q) * inverse
        distance = numerator[None] * inverse
        valid = (np.abs(det) > .000000000001) & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 0)
        distance[~valid] = np.inf
        closest = np.argmin(distance, axis=1); hit = np.isfinite(distance[np.arange(len(rays)), closest])
        result[start:start + len(rays)][hit] = face_indices[closest[hit]]
    ids = np.asarray(part_ids); counts = {name: int(np.count_nonzero(ids[result[result >= 0]] == name)) for name in sorted(set(part_ids))}
    return {'grid': [width, height], 'perspective_roi': [low.tolist(), high.tolist()],
        'hit_counts_by_part': counts, 'misses': int(np.count_nonzero(result < 0)),
        'scope': 'closest two-sided opaque actor geometry in actual projected true-rim ROI',
        'candidate_triangles': len(triangles)}


def measure_oral(source, project, time, *, visibility=False):
    actor = source['actors'][ACTOR]; oral, support = validate_oral_binding(actor, project)
    binding, arrays = read_composition(actor, project)
    staged = copy.deepcopy(source); staged['timeline']['time'] = time
    geometry = evaluate_actor(actor, staged, project); vertices = np.asarray(geometry['vertices'])
    _, receipt = compose_actor_rest(actor, staged, project)
    body = sample_motion(actor['motions'][binding['body_motion_id']], actor['rig'], time)
    neutral = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'],
        body['pose'], normals=arrays['target_normals']['base'], root_translation=body['root_translation'])
    n = oral['old_vertex_count']; protected = (support['jaw_fraction'] == 0) & (support['soft_weights'][:n] == 0)
    error = vertices[:n][protected] - np.asarray(neutral['vertices'])[:n][protected]
    normal_error = np.asarray(geometry['normals'])[:n][protected] - np.asarray(neutral['normals'])[:n][protected]
    ids = []; by_role = {}; part_indices = {}
    for part in actor['rest_mesh']['parts']:
        ids.extend([part['id']] * part['face_count'])
        indices = np.arange(part['vertex_start'], part['vertex_start'] + part['vertex_count'])
        part_indices[part['id']] = indices
    for component in oral['components']:
        by_role[component['role']] = vertices[part_indices[component['part_id']]]
    rim = np.r_[support['upper_rim'], support['lower_rim']]
    teeth = np.concatenate([by_role['upper_teeth'], by_role['lower_teeth']])
    contact = {'upper_lower_min_vertex_distance_m': float(cKDTree(by_role['upper_teeth']).query(by_role['lower_teeth'])[0].min()),
        'lip_dental_min_vertex_distance_m': float(cKDTree(teeth).query(vertices[rim])[0].min()),
        'tongue_dental_min_vertex_distance_m': float(cKDTree(teeth).query(by_role['tongue'])[0].min()),
        'scope': 'actual source vertex proximity; not a collision-free or tissue-contact acceptance claim'}
    result = {'time_seconds': float(time), 'oral_binding_id': oral['id'], 'normal_basis': binding['normal_basis'],
        'jaw_angle_deg': receipt['oral_control']['angle_deg'], 'weights': receipt['weights'],
        'protected_vertices': int(protected.sum()), 'protected_position_max_m': float(np.abs(error).max()),
        'protected_normal_component_max': float(np.abs(normal_error).max()),
        'rim_centroid_separation_m': float(np.linalg.norm(vertices[support['upper_rim']].mean(0) - vertices[support['lower_rim']].mean(0))),
        'contact': contact, 'parts': [{'part_id': row['part_id'], 'role': row['role'],
            'transition_faces': len(row['transition_faces']), 'rigid': row['rigid']} for row in oral['components']]}
    if visibility:
        result['front_visibility'] = closest_actor_hits(vertices, np.asarray(geometry['faces']), ids,
            CAMERAS['front'], vertices[rim])
        result['oblique_visibility'] = closest_actor_hits(vertices, np.asarray(geometry['faces']), ids,
            CAMERAS['oblique'], vertices[rim])
    return result


def render(service, output, label, camera, time):
    service.call('timeline.set', {'time': time})
    measured = BASE.render(service, output, label, camera)
    retain(output / (label + '-oral-measurement.json'), measure_oral(service.store.snapshot(), service.store.project_dir, time))
    return measured


def mux_audio(video, wav, output, duration):
    import imageio_ffmpeg
    executable = imageio_ffmpeg.get_ffmpeg_exe()
    command = [executable, '-y', '-i', str(video), '-i', str(wav), '-map', '0:v:0', '-map', '1:a:0',
        '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-af', 'apad', '-t', str(duration),
        '-movflags', '+faststart', str(output)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError('Exact speech review mux failed: ' + result.stderr)
    import av
    import hashlib
    import soundfile as sf
    from scipy.signal import correlate, correlation_lags
    def decoded_video(path):
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            frames = [{'pts': frame.pts, 'time_base': str(frame.time_base), 'time_seconds': float(frame.time),
                       'rgb_sha256': hashlib.sha256(frame.to_ndarray(format='rgb24').tobytes()).hexdigest()}
                      for frame in container.decode(stream)]
            return {'frames': frames, 'frame_count': len(frames),
                'duration_seconds': float(stream.duration * stream.time_base),
                'width': stream.width, 'height': stream.height}
    original, review = decoded_video(video), decoded_video(output)
    pcm, rate = sf.read(wav, always_2d=True); chunks = []; audio_frames = []
    with av.open(str(output)) as container:
        stream = container.streams.audio[0]
        audio_duration = float(stream.duration * stream.time_base)
        for frame in container.decode(stream):
            if frame.layout.name != 'mono' or frame.sample_rate != rate:
                raise AssertionError('Review mux changed the public mono speech sample rate or channel layout')
            chunks.append(frame.to_ndarray().reshape(-1))
            audio_frames.append({'pts': frame.pts, 'time_base': str(frame.time_base), 'time_seconds': float(frame.time),
                                 'samples': frame.samples, 'sample_rate': frame.sample_rate})
    decoded = np.concatenate(chunks).astype(float); original_pcm = pcm[:, 0]
    if pcm.shape[1] != 1:
        raise AssertionError('The public speech qualifier requires the actual mono source WAV')
    amount = min(len(decoded), len(original_pcm))
    correlation = float(np.corrcoef(decoded[:amount], original_pcm[:amount])[0, 1])
    cross = correlate(decoded, original_pcm, mode='full', method='fft')
    lags = correlation_lags(len(decoded), len(original_pcm), mode='full')
    lag = int(lags[int(np.argmax(cross))])
    audio_pts_start = audio_frames[0]['time_seconds']
    content_offset = audio_pts_start + lag / rate
    pcm_error = decoded[:amount] - original_pcm[:amount]
    checks = {'native_video_pixels_preserved': [row['rgb_sha256'] for row in original['frames']] == [row['rgb_sha256'] for row in review['frames']],
        'native_video_pts_preserved': [row['time_seconds'] for row in original['frames']] == [row['time_seconds'] for row in review['frames']],
        'exact_source_wav_extent_retained': audio_duration >= len(pcm) / rate,
        'video_covers_source_wav_extent': review['duration_seconds'] >= len(pcm) / rate,
        'audio_and_video_start_at_zero': review['frames'][0]['time_seconds'] == audio_pts_start == 0.,
        'decoded_audio_content_has_zero_sample_offset': lag == 0 and content_offset == 0.}
    if not all(checks.values()):
        raise AssertionError('Observed review mux changed its declared clock or native pixels: ' + str(checks))
    return {'command': command, 'native_video': record(video), 'source_wav': record(wav), 'mux': record(output),
        'checks': checks, 'decoded_native_video': original, 'decoded_review_video': review,
        'decoded_audio_frames': audio_frames, 'decoded_audio_samples': len(decoded), 'audio_duration_seconds': audio_duration,
        'source_sample_rate': rate, 'source_samples': len(pcm), 'source_duration_seconds': len(pcm) / rate,
        'aac_correlation_at_declared_zero_offset': correlation,
        'decoded_pcm_correspondence': {'method': 'full FFT cross-correlation against retained source PCM',
            'peak_delay_samples': lag, 'peak_delay_seconds': lag / rate,
            'first_audio_pts_seconds': audio_pts_start, 'measured_source_content_offset_seconds': content_offset,
            'compared_samples': amount, 'zero_offset_rmse': float(np.sqrt(np.mean(pcm_error * pcm_error))),
            'zero_offset_max_abs_error': float(np.abs(pcm_error).max()), 'lossless_pcm_identity_claimed': False},
        'audio_start_seconds': audio_pts_start, 'video_source_start_seconds': original['frames'][0]['time_seconds'], 'duration_seconds': duration,
        'video_encoding': 'original native H264 stream copied without video re-encoding',
        'audio_encoding': 'AAC review derivative of retained exact PCM WAV; zero alignment offset',
        'encoder_scope': 'external explicitly recorded review mux; native export.video remains silent'}


def consumers(source, samples, project, glb):
    normal = module('oral_normal_consumer', 'consume_face_normal_v051.py')
    oral = module('oral_source_consumer', 'consume_oral_region_v051.py')
    return {'geometry': normal.compare_glb(source, samples, project, glb),
        'material': normal.compare_materials(source, samples[len(samples) // 2]['snapshot'], project, glb),
        'oral': oral.compare_glb(source, samples, project, glb)}


def worker(project, output, expected):
    if implementation_hash() != expected:
        raise ValueError('Portable worker application differs from frozen oral implementation')
    service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot(); timing = clock(source, project)
        render(service, output, 'portable-front', CAMERAS['context'], timing['return_seconds'])
        render(service, output, 'portable-interior-mouth', CAMERAS['front'], timing['interior_seconds'])
        source = service.store.snapshot(); samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, project, time=t)}
            for t in timing['sample_times_seconds']]
        exported = service.call('export.glb', {'path': str(output / 'portable-animated.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        retain(output / 'portable-export.json', exported)
        result = consumers(source, samples, project, exported['path'])
        retain(output / 'portable-result.json', {'worker_pid': os.getpid(), 'implementation_hash': implementation_hash(),
            'clock': timing, 'consumers': result,
            'measurement': measure_oral(source, project, timing['interior_seconds'])})
    finally:
        service.manager.close()


def run(output, expected, predecessor, asset_root):
    if implementation_hash() != expected:
        raise ValueError('Freeze the exact oral source before a native qualification attempt')
    output.mkdir(parents=True, exist_ok=False); shutil.copy2(__file__, output / 'qualification-source.py')
    retain(output / 'contract.json', {'implementation_hash': expected, 'script': record(output / 'qualification-source.py'),
        'predecessor_bundle': record(predecessor), 'oral_source_manifest': record(asset_root / 'manifest.json'),
        'tools': [record(ROOT / 'tools' / name) for name in ('consume_oral_region_v051.py', 'consume_face_normal_v051.py',
                  'qualify_face_normal_v051.py', 'qualify_surface_paint_v051.py', 'consume_asset_exports_v051.py')],
        'speech': SPEECH, 'settings': SETTINGS, 'cameras': CAMERAS, 'video_fps': VIDEO_FPS,
        'limits': {'position_max_m': .000001, 'normal_component_max': .000002,
            'protected_position_max_m': 0., 'protected_normal_component_max': 0.,
            'raw_reopen_mean': .00002, 'raw_reopen_max': .003},
        'scope': 'WP06 source-owned oral opening on the same retained head through public speech and existing actor consumers',
        'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False, 'natural_speech_acceptance': False})
    archive = module('oral_archive', 'consume_asset_exports_v051.py'); project = output / 'project'
    retain(output / 'predecessor-restore.json', archive.restore_archive(predecessor, project))
    inputs, provenance = retain_inputs(asset_root, project); retain(output / 'oral-source-inputs.json', provenance)
    service = StudioService(ProjectStore.open(project))
    try:
        before = service.store.snapshot(); retain(output / 'before-bind-source.json', before)
        bound = service.call('face.bind_oral_region', {'actor_id': ACTOR, 'profile': 'makehuman_hm08', 'source': inputs,
            'jaw_parent_joint_id': 'joint_1', 'rebind_existing_performance': True,
            'expected_revision': before['revision']})
        retain(output / 'oral-bind.json', bound)
        speech = service.call('media.speech_to_face', {'speech': SPEECH, 'face': {'entity_id': ENTITY,
            'actor_id': ACTOR, 'body_motion_id': 'two-joint-return', 'normal_policy': 'target_linear',
            'start_seconds': 0., 'loop': False}, 'expected_revision': service.store.source['revision']})
        retain(output / 'public-speech-to-face.json', speech)
        source = service.store.snapshot(); timing = clock(source, project); retain(output / 'clock.json', timing)
        retain(output / 'authored-source.json', source)
        measurements = []; samples = []
        for index, t in enumerate(timing['sample_times_seconds']):
            snapshot = prepare_snapshot(source, project, time=t); samples.append({'time_seconds': t, 'snapshot': snapshot})
            retain(output / ('sample-' + str(index) + '-snapshot.json'), snapshot)
            measured = measure_oral(source, project, t, visibility=t in (0., timing['open_seconds'], timing['round_seconds']))
            measurements.append(measured); retain(output / ('sample-' + str(index) + '-oral.json'), measured)
        retain(output / 'sample-measurements.json', measurements)
        for label, camera, t in [('rest-front', 'context', 0.), ('rest-mouth', 'front', 0.),
            ('interior-mouth', 'front', timing['interior_seconds']), ('peak-mouth', 'front', timing['open_seconds']),
            ('peak-oblique', 'oblique', timing['open_seconds']), ('round-mouth', 'front', timing['round_seconds']),
            ('return-front', 'context', timing['return_seconds'])]:
            render(service, output, label, CAMERAS[camera], t)
        service.call('timeline.set', {'time': timing['interior_seconds']}); service.call('camera.set', CAMERAS['front'])
        exported = service.call('export.glb', {'path': str(output / 'animated.glb'), 'export_mode': 'animated', 'candidate_only': True})
        posed = service.call('export.glb', {'path': str(output / 'posed.glb'), 'export_mode': 'static_snapshot', 'candidate_only': True})
        retain(output / 'animated-export.json', exported); retain(output / 'posed-export.json', posed)
        consumed = consumers(source, samples, project, exported['path']); retain(output / 'consumers.json', consumed)
        peak = next(row for row in measurements if row['time_seconds'] == timing['open_seconds'])
        visible = {role: sum(peak[view]['hit_counts_by_part'][part] for view in ('front_visibility', 'oblique_visibility')) > 0
            for role, part in [('upper_teeth', 'oral-upper-teeth'), ('lower_teeth', 'oral-lower-teeth'), ('tongue', 'oral-tongue')]}
        if not all(visible.values()):
            failure = {'passed': False, 'scope': 'Actual oral geometry must be visible through the opened source lips',
                'implementation_hash': expected, 'peak_visibility': visible, 'peak_measurement': peak,
                'consumers': {key: value['passed'] for key, value in consumed.items()},
                'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False,
                'video_and_portable': 'not run after failed opening visibility prerequisite'}
            retain(output / 'summary.json', failure)
            raise AssertionError('Actual opening did not expose every required oral component: ' + str(visible))
        retain(output / 'video-source.json', service.store.snapshot())
        video = service.call('export.video', {'path': str(output / 'native-continuous.mp4'), 'settings': {**SETTINGS,
            'width': 384, 'height': 384, 'spp': 8, 'duration': timing['video_duration_seconds'], 'fps': VIDEO_FPS,
            'start': 0., 'keep_linear': True, 'reconstruction': 'off', 'temporal_samples': 1}, 'wait': True, 'timeout': 1800})
        retain(output / 'video-export.json', video)
        if video['status'] not in {'completed', 'candidate'}:
            raise AssertionError('Actual native oral sequence failed: ' + str(video))
        audio = Path(speech['speech']['path']); audio = audio if audio.is_absolute() else project / audio
        shutil.copy2(audio, output / 'public-speech.wav')
        retain(output / 'speech-review-mux.json', mux_audio(Path(video['output_path']), audio,
            output / 'native-speech-review.mp4', timing['video_duration_seconds']))
        service.call('timeline.set', {'time': timing['return_seconds']}); service.call('camera.set', CAMERAS['context'])
        bundle = service.call('project.bundle', {'path': str(output / 'oral-region.imaginery.zip'), 'candidate_only': True})
        retain(output / 'bundle.json', bundle)
        restored = output / 'portable-project'; retain(output / 'portable-archive.json', archive.restore_archive(Path(bundle['path']), restored))
        env = dict(os.environ); env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
        with (output / 'portable-worker.log').open('w') as log:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(restored),
                '--output', str(output), '--expected-implementation', expected], cwd=restored, env=env,
                stdout=log, stderr=subprocess.STDOUT, timeout=600)
        if process.returncode:
            raise AssertionError('Fresh oral portable interpreter failed; see portable-worker.log')
        portable = json.loads((output / 'portable-result.json').read_text())
        checks = {'public_speech_consumes_stored_binding': speech['performance']['producer']['oral_binding_id'] == bound['oral_region']['id'],
            'actual_opening_exposes_upper_lower_and_tongue': all(visible.values()),
            'native_protected_positions': all(row['protected_position_max_m'] == 0 for row in measurements),
            'native_protected_normals': all(row['protected_normal_component_max'] == 0 for row in measurements),
            'all_34_lining_transition_triangles': next(row['transition_faces'] for row in measurements[0]['parts'] if row['role'] == 'lining') == 34,
            'genuine_interior_time': timing['interior_seconds'] != timing['open_seconds'],
            'uniform_video_records_open': timing['uniform_video_open_frames'] >= 2 and timing['uniform_video_max_open_weight'] >= .5,
            'independent_geometry': consumed['geometry']['passed'], 'independent_material': consumed['material']['passed'],
            'independent_oral': consumed['oral']['passed'],
            'portable_geometry': portable['consumers']['geometry']['passed'],
            'portable_material': portable['consumers']['material']['passed'], 'portable_oral': portable['consumers']['oral']['passed'],
            'portable_clock_exact': portable['clock'] == timing, 'fresh_portable_interpreter': portable['worker_pid'] != os.getpid(),
            'implementation_unchanged': implementation_hash() == expected == portable['implementation_hash']}
        import mitsuba as mi
        raw_comparisons = {}
        for label, a, b in [('return', 'rest-front.exr', 'return-front.exr'),
                            ('portable_return', 'return-front.exr', 'portable-front.exr'),
                            ('portable_interior', 'interior-mouth.exr', 'portable-interior-mouth.exr')]:
            error = np.abs(np.asarray(mi.Bitmap(str(output / a))) - np.asarray(mi.Bitmap(str(output / b))))
            raw_comparisons[label] = {'mean': float(error.mean()), 'max': float(error.max())}
            checks[label + '_raw_frame'] = error.mean() <= .00002 and error.max() <= .003
        summary = {'passed': all(checks.values()), 'checks': checks, 'clock': timing, 'raw_comparisons': raw_comparisons,
            'implementation_hash': expected, 'script_sha256': file_sha256(__file__),
            'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False, 'natural_speech_acceptance': False,
            'scope': 'source-owned oral opening, public sample-aligned speech, rigid dental articulation, retained paint and portable replay'}
        retain(output / 'summary.json', summary)
        if not summary['passed']:
            raise AssertionError(checks)
        return summary
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True); parser.add_argument('--expected-implementation', required=True)
    parser.add_argument('--predecessor-bundle', type=Path); parser.add_argument('--asset-root', type=Path)
    parser.add_argument('--worker', type=Path); args = parser.parse_args()
    if args.worker:
        worker(args.worker.resolve(), args.output.resolve(), args.expected_implementation)
    else:
        if args.predecessor_bundle is None or args.asset_root is None:
            parser.error('Native qualification requires the exact predecessor bundle and raw oral source package')
        print(json.dumps(run(args.output.resolve(), args.expected_implementation,
            args.predecessor_bundle.resolve(), args.asset_root.resolve())))


if __name__ == '__main__':
    main()

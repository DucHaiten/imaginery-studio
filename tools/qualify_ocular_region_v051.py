"""Run the retained ocular source through public authoring and real consumers.

Each invocation owns a fresh destination. Historical inputs and failed runs are
kept. Numeric checks do not assign visual or complete-character acceptance.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np

from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json
from imaginery.provenance import implementation_hash, file_sha256, freeze_source
from imaginery.face_body_composition import _read, compose_actor_rest
from imaginery.portability import verify_bundle

ACTOR = 'face-actor'
ROOT = Path(__file__).resolve().parents[1]
VIDEO_FPS = 48
CAMERAS = {
    'front': {'position': [.00035, -.32, .025], 'target': [.00035, .018, -.005], 'up': [0, 0, 1], 'fov': 29},
    'oblique': {'position': [.19, -.28, .055], 'target': [.00035, .018, -.005], 'up': [0, 0, 1], 'fov': 30},
    'context': {'position': [.035, -.63, .055], 'target': [0, .065, -.025], 'up': [0, 0, 1], 'fov': 33}}
SETTINGS = {'width': 480, 'height': 480, 'spp': 24, 'batch_spp': 8, 'backend': 'mitsuba',
    'device': 'cpu', 'threads': 2, 'seed': 183, 'max_depth': 5, 'denoise': False, 'aov': False}


def retain(path, value):
    if Path(path).exists(): raise ValueError('Use a fresh evidence path: ' + str(path))
    atomic_json(path, value)


def module(name):
    path = ROOT / 'tools' / (name + '.py')
    spec = importlib.util.spec_from_file_location('ocular_' + name, path)
    loaded = importlib.util.module_from_spec(spec); spec.loader.exec_module(loaded)
    return loaded


def frozen(output):
    expected = json.loads((Path(output) / 'implementation.json').read_text())['implementation_sha256']
    if implementation_hash() != expected:
        raise ValueError('The application changed after this attempt; author a new frozen evidence attempt')
    return expected


def retained_audio(source, project):
    actor = source['actors'][ACTOR]
    producer = source['face_performances'][actor['facial_composition']['performance_id']]['producer']
    while 'audio' not in producer:
        producer = producer['prior_producer']
    audio = producer['audio']; path = Path(audio['path'])
    path = path if path.is_absolute() else Path(project) / path
    if file_sha256(path) != audio['sha256']: raise ValueError('The original speech WAV differs from its retained identity')
    return path


def source_inputs(project):
    result = {}
    for key, name in [('base', 'references/oral_source/reference/makehuman_base.obj'),
                      ('rig', 'references/oral_source/reference/default.mhskel'),
                      ('weights', 'references/oral_source/reference/default_weights.mhw'),
                      ('mapping', 'references/anatomical_source/source-mapping.npz')]:
        result[key] = {'path': name, 'sha256': file_sha256(project / name)}
    return result


def author(output, predecessor):
    output = Path(output).resolve()
    if output.exists(): raise ValueError('Retain previous attempts and select a fresh output directory')
    output.mkdir(parents=True); project = output / 'project'; shutil.copytree(predecessor, project)
    basis = implementation_hash(); retain(output / 'implementation.json', {'implementation_sha256': basis})
    shutil.copyfile(__file__, output / 'qualification-source.py')
    service = StudioService(ProjectStore(project))
    try:
        before = service.store.snapshot(); retain(output / 'before-bind-source.json', before)
        actor = before['actors'][ACTOR]; _, arrays = _read(actor, project); duration = float(arrays['times'][-1])
        request = {'actor_id': ACTOR, 'profile': 'makehuman_hm08', 'source': source_inputs(project),
            'skin_part_id': 'anatomy', 'eye_parent_joint_id': 'joint_1', 'rebind_existing_performance': True,
            'expected_revision': before['revision']}
        retain(output / 'bind-request.json', request)
        binding = service.call('face.bind_ocular_region', request); retain(output / 'bind-result.json', binding)
        fractions = [0., .14, .25, .34, .42, .54, .68, .79, .89, 1.]
        blink = [0., 0., .5, 1., 1., 0., 0., 0., 0., 0.]
        yaw = [0., 0., 0., 0., 0., 0., 1., -1., 0., 0.]
        pitch = [0., 0., 0., 0., 0., 0., .6, -.5, 0., 0.]
        frames = [{'time': duration * f, 'blink_left': b, 'blink_right': b,
            'look_yaw': y, 'look_pitch': p} for f, b, y, p in zip(fractions, blink, yaw, pitch)]
        frames[-1]['time'] = duration
        request = {'actor_id': ACTOR, 'frames': frames, 'expected_revision': service.store.snapshot()['revision']}
        retain(output / 'animate-request.json', request)
        animated = service.call('face.animate_ocular', request); retain(output / 'animate-result.json', animated)
        source = service.store.snapshot(); retain(output / 'authored-source.json', source)
        _, after = _read(source['actors'][ACTOR], project)
        samples = sorted(set([0., duration * .195, duration * .25, duration * .34, duration * .38,
            duration * .54, duration * .61, duration * .68, duration * .735, duration * .79, duration]))
        original = before['actors'][ACTOR]; original_record = before['face_performances'][original['facial_composition']['performance_id']]
        checks = []
        for t in samples:
            old_scene = copy.deepcopy(before); old_scene['timeline']['time'] = t
            new_scene = copy.deepcopy(source); new_scene['timeline']['time'] = t
            _, a = compose_actor_rest(original, old_scene, project)
            _, b = compose_actor_rest(source['actors'][ACTOR], new_scene, project)
            error = abs(a['oral_control']['angle_deg'] - b['oral_control']['angle_deg'])
            checks.append({'time_seconds': t, 'jaw_difference_deg': error})
        if max(r['jaw_difference_deg'] for r in checks) > .0000000001: raise AssertionError('Ocular composition changed source speech articulation')
        body_id = source['actors'][ACTOR]['facial_composition'].get('body_motion_id')
        body_keys = [float(f['time']) for f in source['actors'][ACTOR]['motions'][body_id]['frames']] if body_id else []
        body_end = body_keys[-1] if body_keys else duration
        end = max(duration, body_end)
        video_duration = (math.ceil(end * VIDEO_FPS) + 1) / VIDEO_FPS
        samples = sorted(set(samples + [end] + body_keys + [(a + b) / 2 for a, b in zip(body_keys, body_keys[1:])]))
        retain(output / 'clock.json', {'duration_seconds': duration, 'body_end_seconds': body_end,
            'end_seconds': end, 'video_duration_seconds': video_duration, 'video_fps': VIDEO_FPS, 'sample_times': samples,
            'original_keys': len(arrays['times']), 'composed_keys': len(after['times']), 'jaw_checks': checks,
            'original_names': original_record['names'], 'original_source_keys_preserved': True})
        service.call('project.save')
        return {'output': str(output), 'project': str(project), 'duration_seconds': duration, 'sample_times': samples,
                'implementation_sha256': basis, 'state': 'authored_not_visually_accepted'}
    except BaseException as error:
        retain(output / 'failure.json', {'type': type(error).__name__, 'message': str(error), 'implementation_sha256': implementation_hash()})
        raise
    finally: service.manager.close()


def render_still(service, output, label, camera, seconds, settings=None):
    service.call('timeline.set', {'time': seconds}); service.call('camera.set', camera)
    job = service.call('render.start', {'settings': settings or SETTINGS, 'wait': True, 'timeout': 360})
    if job['status'] != 'completed':
        retain(output / (label + '-failed-job.json'), job)
        raise RuntimeError('Native ocular render ' + job['id'] + ': ' + str(job.get('error') or job['status']))
    frame = service.call('frame.observe', {'job_id': job['id']}); folder = Path(job['output_dir'])
    shutil.copyfile(frame['image_path'], output / (label + '.png'))
    shutil.copyfile(folder / 'linear.exr', output / (label + '.exr'))
    retain(output / (label + '-native.json'), {'time_seconds': seconds, 'camera': camera,
        'settings': settings or SETTINGS, 'job': job, 'frame': frame})
    return {'label': label, 'image': str(output / (label + '.png')), 'sha256': file_sha256(output / (label + '.png')),
            'time_seconds': seconds}


def observed_copy(project, destination):
    """Exact declared source capture for one independent observation job.

    The authored project's complete history stays in its own project and final
    bundle. An observation branch starts from its captured source, so changing
    a camera does not repeatedly serialize unrelated historical authoring.
    """
    destination = Path(destination)
    if destination.exists(): raise ValueError('Keep the prior observation and use a fresh destination')
    source = json.loads((Path(project) / 'project.json').read_text())
    capture = freeze_source(source, project, destination / 'input')
    atomic_json(destination / 'project.json', capture['source'])
    retain(destination / 'capture.json', {'basis': capture['basis'], 'manifest_path': capture['manifest_path'],
        'source_project': str(Path(project).resolve()), 'role': 'independent native observation from exact retained source',
        'authored_history_modified': False})
    return destination


def still_worker(output, label, camera, seconds):
    output = Path(output).resolve(); frozen(output)
    project = observed_copy(output / 'project', output / 'observations' / label)
    service = StudioService(ProjectStore.open(project))
    try:
        record = render_still(service, output, label, CAMERAS[camera], seconds)
        frozen(output); print(json.dumps(record), flush=True)
        return record
    finally: service.manager.close()


def observe(output):
    output = Path(output).resolve(); frozen(output)
    authored_files = [output / 'project' / name for name in ('project.json', 'history/undo.json')]
    authored_before = {str(path): file_sha256(path) for path in authored_files if path.exists()}
    clock = json.loads((output / 'clock.json').read_text()); duration = clock['duration_seconds']
    work = [(camera + '-' + name, camera, duration * fraction) for camera in ('front', 'oblique')
        for name, fraction in [('open', 0.), ('half', .25), ('closed', .38), ('reopened', .54), ('look-left', .68), ('look-right', .79)]]
    work.append(('front-return', 'front', clock['end_seconds']))
    def run_one(item):
        label, camera, seconds = item
        with (output / (label + '-worker.log')).open('w') as log:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--output', str(output),
                '--still', label, '--camera', camera, '--seconds', str(seconds)],
                cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT, timeout=600)
        if process.returncode: raise RuntimeError('Independent native still failed; see ' + label + '-worker.log')
        record = {'label': label, 'image': str(output / (label + '.png')),
            'sha256': file_sha256(output / (label + '.png')), 'time_seconds': seconds}
        print(json.dumps(record), flush=True)
        return record
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(run_one, item) for item in work]
        records = [future.result() for future in as_completed(futures)]
    records.sort(key=lambda row: row['label']); frozen(output)
    authored_after = {str(path): file_sha256(path) for path in authored_files if path.exists()}
    if authored_before != authored_after: raise AssertionError('Independent observations changed the original authored project')
    retain(output / 'native-stills.json', {'images': records, 'parallel_observation_branches': 3,
        'authored_project_unchanged_by_observation': True, 'authored_files': authored_after,
        'visual_review': 'pending actual observer'})
    return records


def worker(project, output, expected):
    if implementation_hash() != expected: raise ValueError('Portable worker differs from the frozen implementation')
    service = StudioService(ProjectStore.open(project))
    try:
        clock = json.loads((output / 'clock.json').read_text())
        for label, seconds in [('closed', clock['duration_seconds'] * .38), ('return', clock['end_seconds'])]:
            branch = observed_copy(project, output / 'observations' / ('portable-' + label))
            observer = StudioService(ProjectStore.open(branch))
            try: render_still(observer, output, 'portable-front-' + label, CAMERAS['front'], seconds)
            finally: observer.manager.close()
        exported = service.call('export.glb', {'path': str(output / 'portable-animated.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        retain(output / 'portable-export.json', exported)
        consumed = module('consume_ocular_region_v051').consume(project, exported['path'], clock['sample_times'])
        retain(output / 'portable-consumer.json', consumed)
        retain(output / 'portable-result.json', {'worker_pid': os.getpid(), 'implementation_sha256': implementation_hash(),
            'consumer_passed': consumed['passed'], 'audio_sha256': file_sha256(retained_audio(service.store.snapshot(), project))})
    finally: service.manager.close()


def finish(output):
    output = Path(output).resolve(); project = output / 'project'; expected = frozen(output)
    service = StudioService(ProjectStore.open(project))
    try:
        clock = json.loads((output / 'clock.json').read_text())
        service.call('timeline.set', {'time': clock['duration_seconds'] * .38})
        service.call('camera.set', CAMERAS['front'])
        exported = service.call('export.glb', {'path': str(output / 'animated.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        retain(output / 'animated-export.json', exported)
        consumed = module('consume_ocular_region_v051').consume(project, exported['path'], clock['sample_times'])
        retain(output / 'independent-consumer.json', consumed)
        if not consumed['passed']: raise AssertionError('Independent native/GLB ocular consumption failed')
        print(json.dumps({'stage': 'independent-consumer', 'passed': True}), flush=True)
        retain(output / 'video-source.json', service.store.snapshot())
        video = service.call('export.video', {'path': str(output / 'native-continuous.mp4'), 'settings': {**SETTINGS,
            'width': 384, 'height': 384, 'spp': 8, 'batch_spp': 8, 'duration': clock['video_duration_seconds'],
            'fps': clock['video_fps'], 'start': 0., 'keep_linear': True, 'reconstruction': 'off', 'temporal_samples': 1},
            'wait': True, 'timeout': 1800})
        retain(output / 'video-export.json', video)
        if video['status'] not in {'completed', 'candidate'}:
            raise RuntimeError('Native ocular video failed: ' + str(video.get('error') or video['status']))
        audio = retained_audio(service.store.snapshot(), project); shutil.copyfile(audio, output / 'original-speech.wav')
        media = module('consume_oral_media_v051').mux_audio(Path(video['output_path']), audio,
            output / 'native-speech-review.mp4', clock['video_duration_seconds'])
        retain(output / 'speech-review-mux.json', media)
        if not media['passed']: raise AssertionError('Actual video/audio media consumption failed')
        print(json.dumps({'stage': 'video-and-audio', 'passed': True}), flush=True)
        service.call('timeline.set', {'time': clock['end_seconds']}); service.call('camera.set', CAMERAS['front'])
        bundle = service.call('project.bundle', {'path': str(output / 'ocular-region.imaginery.zip'), 'candidate_only': True})
        retain(output / 'bundle.json', bundle); verify_bundle(bundle['path'])
        restored = output / 'portable-project'
        retain(output / 'portable-archive.json', module('consume_asset_exports_v051').restore_archive(Path(bundle['path']), restored))
        environment = dict(os.environ)
        environment['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
        with (output / 'portable-worker.log').open('w') as log:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(restored),
                '--output', str(output), '--expected-implementation', expected], cwd=restored, env=environment,
                stdout=log, stderr=subprocess.STDOUT, timeout=1200)
        if process.returncode: raise AssertionError('Portable fresh interpreter failed; see portable-worker.log')
        portable = json.loads((output / 'portable-result.json').read_text())
        import mitsuba as mi
        raw = {}
        for name in ('closed', 'return'):
            difference = np.abs(np.asarray(mi.Bitmap(str(output / ('front-' + name + '.exr'))))
                - np.asarray(mi.Bitmap(str(output / ('portable-front-' + name + '.exr')))))
            raw[name] = {'mean': float(difference.mean()), 'maximum': float(difference.max())}
        checks = {'independent_consumer': consumed['passed'], 'decoded_video_and_audio': media['passed'],
            'portable_consumer': portable['consumer_passed'], 'fresh_portable_interpreter': portable['worker_pid'] != os.getpid(),
            'portable_audio_exact': portable['audio_sha256'] == file_sha256(audio),
            'portable_raw_frames': all(r['mean'] <= .00002 and r['maximum'] <= .003 for r in raw.values()),
            'implementation_unchanged': implementation_hash() == expected == portable['implementation_sha256']}
        summary = {'passed': all(checks.values()), 'checks': checks, 'raw_reopen': raw, 'clock': clock,
            'implementation_sha256': expected, 'qualification_source_sha256': file_sha256(__file__),
            'visual_review': 'pending actual observer', 'product_accepted': False,
            'scope': 'Ocular mechanism on the retained anatomical specimen; final character acceptance remains open'}
        retain(output / 'summary.json', summary)
        if not summary['passed']: raise AssertionError('Ocular qualification checks failed: ' + str(checks))
        print(json.dumps({'stage': 'portable-reopen', 'passed': True}), flush=True)
        return summary
    finally: service.manager.close()


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--predecessor', type=Path); parser.add_argument('--observe', action='store_true')
    parser.add_argument('--finish', action='store_true'); parser.add_argument('--worker', type=Path)
    parser.add_argument('--expected-implementation')
    parser.add_argument('--still'); parser.add_argument('--camera', choices=list(CAMERAS)); parser.add_argument('--seconds', type=float)
    args = parser.parse_args()
    if args.still: still_worker(args.output, args.still, args.camera, args.seconds)
    elif args.worker: worker(args.worker.resolve(), args.output.resolve(), args.expected_implementation)
    elif args.observe: observe(args.output)
    elif args.finish: finish(args.output)
    else:
        if args.predecessor is None: parser.error('--predecessor is required for fresh authoring')
        print(json.dumps(author(args.output, args.predecessor), indent=2))


if __name__ == '__main__': main()

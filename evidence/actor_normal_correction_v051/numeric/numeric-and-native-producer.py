"""Exercise an owned normal correction through public authoring and consumers.

The retained specimen and the generic regression tests have separate roles.
This tool observes actual source preservation, native packets and exported
animation. It records images for a real observer; it never assigns a visual
or complete-character acceptance by itself.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import time

import numpy as np

from imaginery.authoring_geometry import _read as read_mesh
from imaginery.meshes import active_geometry_parts
from imaginery.provenance import file_sha256, freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json


ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'face-actor'
SETTINGS = {'width': 480, 'height': 480, 'spp': 24, 'batch_spp': 8,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False}
CAMERAS = {
    'front': {'position': [.00035, -.32, .025], 'target': [.00035, .018, -.005],
              'up': [0, 0, 1], 'fov': 29},
    'oblique': {'position': [.19, -.28, .055], 'target': [.00035, .018, -.005],
                'up': [0, 0, 1], 'fov': 30},
}


def save(path, data):
    path = Path(path)
    if path.exists():
        raise ValueError('Keep the previous observation and choose a new path: ' + str(path))
    atomic_json(path, data)


def load_consumer():
    path = ROOT / 'tools' / 'consume_face_normal_v051.py'
    spec = importlib.util.spec_from_file_location('owned_normal_consumer', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capture(source, source_root, destination):
    destination.mkdir(parents=True, exist_ok=False)
    result = freeze_source(source, source_root, destination / 'input')
    atomic_json(destination / 'project.json', result['source'])
    save(destination / 'capture.json', {key: value for key, value in result.items() if key != 'source'})
    return result['source']


def author(predecessor, clock_path, output):
    output.mkdir(parents=True, exist_ok=False)
    before = json.loads((predecessor / 'project.json').read_text())
    project = output / 'project'
    source = capture(before, predecessor, project)
    clock = json.loads(clock_path.read_text())
    save(output / 'clock.json', clock)
    save(output / 'implementation.json', {'sha256': implementation_hash(),
        'producer_sha256': file_sha256(__file__), 'predecessor_source_sha256': file_sha256(predecessor / 'project.json')})
    service = StudioService(ProjectStore.open(project))
    try:
        original = service.store.snapshot()
        request = {'actor_id': ACTOR, 'part_ids': ['anatomy'],
                   'max_angle_error_degrees': .5, 'max_samples': 256,
                   'expected_revision': original['revision']}
        save(output / 'bake-request.json', request)
        started = time.monotonic()
        result = service.call('actor.bake_normal_correction', request)
        save(output / 'bake-result.json', {'elapsed_seconds': time.monotonic() - started, **result})
        source = service.store.snapshot()
        copied = copy.deepcopy(source['actors'][ACTOR]); copied.pop('normal_correction')
        checks = {'all_original_actor_fields_exact': copied == original['actors'][ACTOR]}
        for key in ('entities', 'materials', 'face_performances', 'timeline'):
            checks[key + '_exact'] = source.get(key) == original.get(key)
        if not all(checks.values()):
            raise AssertionError('Normal authoring changed unrelated source: ' + str(checks))
        save(output / 'source-preservation.json', {'passed': True, 'checks': checks,
            'owned_write': 'actor.normal_correction and its immutable NPZ',
            'original_actor_sha256': __import__('hashlib').sha256(json.dumps(original['actors'][ACTOR], sort_keys=True).encode()).hexdigest()})
        service.call('project.save')
        return {'stage': 'authored', 'project': str(project), 'samples': result['normal_correction']['sample_count']}
    finally:
        service.manager.close()


def check_basis(output):
    expected = json.loads((output / 'implementation.json').read_text())['sha256']
    if implementation_hash() != expected:
        raise ValueError('Application changed after this attempt; retain it and start a new attempt')
    return expected


def numeric(output):
    expected = check_basis(output)
    project = output / 'project'; service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot(); clock = json.loads((output / 'clock.json').read_text())
        # These non-dyadic interior probes are independent of the baker's
        # quarter/mid/threequarter adaptive admission probes.
        normal_ref = source['actors'][ACTOR]['normal_correction']['deformation']
        with np.load(project / normal_ref['path'], allow_pickle=False) as data:
            keys = data['times'].astype(float)
            owned = data['owned'].copy()
        probes = [float(a + .38196601125 * (b - a)) for a, b in zip(keys, keys[1:])]
        geometric_times = sorted(set(clock['sample_times'] + probes))
        # The full angular survey is streamed through the ordinary CPU actor
        # evaluator. Compile retained PLY packets for the original body/face
        # observations plus independent probes spread across the whole clip.
        # This avoids retaining hundreds of duplicate scenes in memory.
        selected = [probes[index] for index in np.linspace(0, len(probes) - 1, min(9, len(probes)), dtype=int)]
        times = sorted(set(clock['sample_times'] + selected))
        samples = [{'time_seconds': seconds, 'snapshot': prepare_snapshot(source, project, time=seconds)}
                   for seconds in times]
        # Independently accumulate area-weighted triangle normals from actual
        # CPU actor output, without calling the baker's evaluator or normal
        # generator. PLY/GLB correspondence is checked separately below.
        from imaginery.actor_surface import evaluate_actor
        rest = source['actors'][ACTOR]['rest_mesh']
        faces = np.asarray(rest['faces'], dtype=int)
        geometric = []
        for seconds in geometric_times:
            context = dict(source, timeline=dict(source.get('timeline', {}), time=seconds))
            evaluated = evaluate_actor(source['actors'][ACTOR], context, project)
            positions = np.asarray(evaluated['vertices']); normals = np.asarray(evaluated['normals'])
            triangles = positions[faces]
            area = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
            accumulated = np.zeros_like(positions)
            for corner in range(3):
                np.add.at(accumulated, faces[:, corner], area)
            a, b = accumulated[owned], normals[owned]
            la, lb = np.linalg.norm(a, axis=1), np.linalg.norm(b, axis=1)
            if np.any(la == 0) or np.any(lb == 0):
                raise AssertionError('An observed geometric or shading normal is singular')
            cosine = np.sum(a * b, axis=1) / (la * lb)
            maximum = float(np.degrees(np.arccos(np.clip(cosine, -1, 1))).max())
            geometric.append({'time_seconds': seconds, 'maximum_angle_degrees': maximum})
        bound = source['actors'][ACTOR]['normal_correction']['max_angle_error_degrees']
        maximum = max(row['maximum_angle_degrees'] for row in geometric)
        geometric_result = {'passed': maximum <= bound, 'bound_degrees': bound,
                            'maximum_observed_degrees': maximum, 'samples': geometric,
                            'scope': 'Authoritative CPU actor output at original times and one independent non-dyadic interior per correction interval; separate PLY/GLB check retains its own sample set'}
        save(output / 'independent-geometric-normal-check.json', geometric_result)
        if not geometric_result['passed']:
            raise AssertionError('Correction exceeded its declared angle at an independent native sample')
        export = service.call('export.glb', {'path': str(output / 'corrected-animated.glb'),
                                           'export_mode': 'animated', 'candidate_only': True})
        save(output / 'animated-export.json', export)
        consumer = load_consumer()
        result = consumer.compare_glb(source, samples, project, export['path'])
        save(output / 'independent-normal-consumer.json', result)
        if not result['passed']:
            raise AssertionError('Independent GLB consumer failed: ' + str(result['failures']))
        baseline = copy.deepcopy(source); baseline['actors'][ACTOR].pop('normal_correction')
        preserved = []
        for seconds in clock['sample_times']:
            original = prepare_snapshot(baseline, project, time=seconds)
            corrected = next(row['snapshot'] for row in samples if row['time_seconds'] == seconds)
            rows = []
            for old_entity, new_entity in zip(original['entities'], corrected['entities']):
                old_parts = active_geometry_parts(old_entity); new_parts = active_geometry_parts(new_entity)
                for old_part, new_part in zip(old_parts, new_parts):
                    old = read_mesh(old_part, project); new = read_mesh(new_part, project)
                    row = {'part_id': old_part.get('id'), 'same_part': old_part.get('id') == new_part.get('id')}
                    row.update({name + '_exact': np.array_equal(old[name], new[name]) for name in ('vertices', 'faces', 'uv')})
                    if old_part.get('id') != 'anatomy':
                        row['unowned_normals_exact'] = np.array_equal(old['normals'], new['normals'])
                    if not all(value for key, value in row.items() if key != 'part_id'):
                        raise AssertionError('Correction changed source geometry or unowned shading: ' + str(row))
                    rows.append(row)
            preserved.append({'time_seconds': seconds, 'parts': rows})
        material = consumer.compare_materials(source, samples[len(samples) // 2]['snapshot'], project, export['path'])
        save(output / 'material-consumer.json', material)
        if not material['passed']:
            raise AssertionError('Material consumer failed')
        save(output / 'posed-source-preservation.json', {'passed': True, 'samples': preserved,
            'independent_clock_probes': probes, 'application_sha256': expected})
        check_basis(output)
        return {'stage': 'numeric', 'passed': True, 'independent_samples': len(times), 'original_samples': len(preserved)}
    finally:
        service.manager.close()


def render(output, label, camera, seconds, portable=None):
    check_basis(output)
    source_root = portable or output / 'project'
    source = json.loads((source_root / 'project.json').read_text())
    project = output / 'observations' / label
    capture(source, source_root, project)
    service = StudioService(ProjectStore.open(project))
    try:
        service.call('timeline.set', {'time': seconds})
        service.call('camera.set', CAMERAS[camera])
        job = service.call('render.start', {'settings': SETTINGS, 'wait': True, 'timeout': 600})
        if job['status'] != 'completed':
            save(output / (label + '-failed.json'), job)
            raise RuntimeError('Native render failed: ' + str(job))
        observed = service.call('frame.observe', {'job_id': job['id']})
        shutil.copyfile(observed['image_path'], output / (label + '.png'))
        shutil.copyfile(Path(job['output_dir']) / 'linear.exr', output / (label + '.exr'))
        record = {'time_seconds': seconds, 'camera': CAMERAS[camera], 'settings': SETTINGS,
                  'job': job, 'frame': observed, 'png_sha256': file_sha256(output / (label + '.png')),
                  'exr_sha256': file_sha256(output / (label + '.exr'))}
        save(output / (label + '-native.json'), record)
        check_basis(output)
        return {'stage': 'native', 'label': label, 'image': str(output / (label + '.png'))}
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--author', action='store_true')
    parser.add_argument('--predecessor', type=Path)
    parser.add_argument('--clock', type=Path)
    parser.add_argument('--numeric', action='store_true')
    parser.add_argument('--render')
    parser.add_argument('--camera', choices=CAMERAS, default='oblique')
    parser.add_argument('--seconds', type=float, default=0.)
    parser.add_argument('--portable', type=Path)
    args = parser.parse_args(); output = args.output.resolve()
    if args.author:
        result = author(args.predecessor.resolve(), args.clock.resolve(), output)
    elif args.numeric:
        result = numeric(output)
    elif args.render:
        result = render(output, args.render, args.camera, args.seconds, args.portable)
    else:
        parser.error('Choose author, numeric or render')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()

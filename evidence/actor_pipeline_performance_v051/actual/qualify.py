"""Fresh-process AB/BA comparison of real retained character consumers."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parents[1]
ATTEMPT = WORKSPACE / 'normal_correction' / 'attempt_a'
PORTABLE = ATTEMPT / 'portable-project'
REPOS = {'original': WORKSPACE / 'imaginery-studio', 'fast': WORKSPACE / 'imaginery-studio-fast'}
RUNTIME = '/workspace/scratch/637f13332ed1/recovery/runtime/python'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def json_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode()).hexdigest()


def inventory(snapshot, project):
    import numpy as np
    from imaginery.authoring_geometry import _read
    from imaginery.meshes import active_geometry_parts, effective_material_id

    material_names = {}
    materials = {}
    textures = {}
    manifests = {}
    for name, material in snapshot['materials'].items():
        value = copy.deepcopy(material)
        witness = value.get('surface_paint')
        if witness:
            manifest_path = (project / witness['manifest']).resolve()
            manifest = json.loads(manifest_path.read_text())
            stable_name = manifest['source_material']['id'] + '|paint|' + witness['domain_id']
            manifests[stable_name] = {'path':str(manifest_path), 'sha256':sha(manifest_path)}
            # This path is a validated provenance witness, not a shader input.
            # Its byte hash varies with the trial's retained dependency paths.
            witness['manifest'] = {'validated_surface_paint_witness': True}
        else:
            stable_name = name
        material_names[name] = stable_name
        value['id'] = stable_name
        for channel, texture in value.get('textures', {}).items():
            path = (project / texture['path']).resolve()
            reference = {'sha256':sha(path), 'bytes':path.stat().st_size}
            textures[stable_name + '/' + channel] = reference
            texture['path'] = reference
        materials[stable_name] = value
    geometry = []
    for entity in snapshot['entities']:
        for index, part in enumerate(active_geometry_parts(entity)):
            arrays = _read(part, project)
            values = {}
            for name in ('vertices', 'faces', 'normals', 'uv'):
                value = arrays[name]
                values[name] = None if value is None else {
                    'sha256':hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest(),
                    'shape':list(value.shape), 'dtype':str(value.dtype)}
            path = (project / arrays['path']).resolve()
            material_id = effective_material_id(entity, part)
            geometry.append({'entity_id':entity['id'], 'part_id':part.get('id', part.get('name', index)),
                'transform':entity.get('transform'), 'visible':entity.get('visible', True),
                'material':material_names[material_id], 'ply_sha256':sha(path),
                'ply_bytes':path.stat().st_size, 'arrays':values})
    return {'geometry':geometry, 'materials':materials, 'textures':textures,
            'material_witnesses':manifests}


def worker(label):
    from imaginery.actor_normal_correction import _input_identity
    from imaginery.provenance import freeze_source, implementation_hash, verify_retained
    from imaginery.snapshot import prepare_snapshot
    from imaginery.store import atomic_json

    out = ROOT / label
    out.mkdir(exist_ok=False)
    project = out / 'project'
    project.mkdir()
    input_path = PORTABLE / 'project.json'
    source_bytes = input_path.read_bytes()
    source = json.loads(source_bytes)
    original_source = copy.deepcopy(source)
    source_sha = hashlib.sha256(source_bytes).hexdigest()
    implementation = implementation_hash()
    retained_basis = json.loads((ATTEMPT / 'implementation.json').read_text())['sha256']
    if label.endswith('original') and implementation != retained_basis:
        raise AssertionError('The original application no longer has the retained progress8 basis')
    source_identity = _input_identity(source['actors']['face-actor'])
    expected = json.loads((ATTEMPT / 'oblique-closed-native.json').read_text())
    phases = []

    def phase(name, operation):
        start = time.perf_counter()
        result = operation()
        item = {'phase':name, 'wall_seconds':time.perf_counter() - start}
        phases.append(item)
        save(out / 'phases.json', phases)
        print(json.dumps({'trial':label, **item}), flush=True)
        return result

    source_capture = phase('source_capture', lambda:freeze_source(source, PORTABLE, project / 'input'))
    captured = source_capture['source']
    captured['timeline']['time'] = expected['time_seconds']
    captured['camera'].update(copy.deepcopy(expected['camera']))
    atomic_json(project / 'project.json', captured)
    captured_initial = copy.deepcopy(captured)
    fresh_geometry = not (project / 'geometry').exists()
    compiled = phase('prepare_snapshot', lambda:prepare_snapshot(captured, project, time=expected['time_seconds']))
    atomic_json(out / 'prepared-snapshot.json', compiled)
    captured_compiled = phase('compiled_capture', lambda:freeze_source(compiled, project, out / 'compiled-input'))
    retained = captured_compiled['source']
    atomic_json(out / 'retained-snapshot.json', retained)

    def render():
        from imaginery.renderer import render_snapshot
        return render_snapshot(retained, project, out / 'render', settings=expected['settings'])

    frame = phase('native_render', render)
    if frame['status'] != 'completed':
        raise AssertionError('Native render failed: ' + str(frame['status']))
    phase('post_frame_verify', lambda:(verify_retained(source_capture['manifest_path']),
                                      verify_retained(captured_compiled['manifest_path'])))
    observed = inventory(retained, out)
    save(out / 'consumer-inventory.json', observed)
    binding = captured['actors']['face-actor']['normal_correction']
    correction_path = (project / binding['deformation']['path']).resolve()
    implementation_after = implementation_hash()
    png, exr = out / 'render/frame.png', out / 'render/linear.exr'
    checks = {'portable_source_json_unchanged':sha(input_path) == source_sha,
        'source_object_unchanged':source == original_source,
        'captured_source_object_unchanged':captured == captured_initial,
        'source_input_identity_preserved':source_identity == _input_identity(captured['actors']['face-actor']),
        'correction_binding_identity_preserved':binding['identity'] == source['actors']['face-actor']['normal_correction']['identity'],
        'correction_payload_exact':sha(correction_path) == binding['deformation']['sha256'],
        'application_unchanged':implementation_after == implementation,
        'matches_retained_oblique_png':sha(png) == expected['png_sha256'],
        'matches_retained_oblique_exr':sha(exr) == expected['exr_sha256'],
        'camera_exact':frame['camera'] == captured['camera'],
        'two_native_cpu_threads':frame['renderer']['thread_count'] == 2,
        'source_geometry_cache_fresh':fresh_geometry}
    report = {'schema':'imaginery.actual-character-combined-speed-trial.v1', 'label':label,
        'implementation_sha256':implementation, 'retained_progress8_implementation_sha256':retained_basis,
        'source_project_sha256':source_sha, 'source_input_identity':source_identity,
        'normal_correction_binding_identity':binding['identity'],
        'normal_correction_payload_sha256':sha(correction_path),
        'time_seconds':expected['time_seconds'], 'camera':captured['camera'], 'settings':expected['settings'],
        'fresh_process_id':os.getpid(), 'fresh_capture_and_geometry_cache':True,
        'python':sys.version, 'platform':platform.platform(),
        'phases':phases, 'phase_total_seconds':sum(row['wall_seconds'] for row in phases),
        'renderer':frame['renderer'], 'native_timing':frame['timing'],
        'png':{'path':str(png), 'sha256':sha(png), 'bytes':png.stat().st_size},
        'exr':{'path':str(exr), 'sha256':sha(exr), 'bytes':exr.stat().st_size},
        'geometry_count':len(observed['geometry']), 'material_count':len(observed['materials']),
        'material_texture_references':len(observed['textures']), 'checks':checks,
        'passed':all(checks.values())}
    save(out / 'result.json', report)
    if not report['passed']:
        raise AssertionError('Actual character trial failed: ' + str(checks))
    print(json.dumps({'trial':label, 'passed':True, 'phase_total_seconds':report['phase_total_seconds'],
        'png_sha256':report['png']['sha256'], 'exr_sha256':report['exr']['sha256']}), flush=True)


def run():
    order = ['01-original', '02-fast', '03-fast', '04-original']
    for label in order:
        existing = ROOT / label / 'result.json'
        if existing.is_file():
            value = json.loads(existing.read_text())
            if not value['passed']:
                raise RuntimeError('A retained failed trial cannot be reused: ' + label)
            print('Retaining already measured ' + label, flush=True)
            continue
        if (ROOT / label).exists():
            raise RuntimeError('Retained trial requires observer completion before resuming: ' + label)
        mode = label.split('-')[1]
        env = dict(os.environ, PYTHONPATH=str(REPOS[mode] / 'app') + ':' + RUNTIME,
                   IMAGINERY_RENDER_THREADS='2', OMP_NUM_THREADS='2')
        print('Starting ' + label, flush=True)
        with (ROOT / (label + '.log')).open('w') as log:
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', label],
                cwd=REPOS[mode], env=env, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            print((ROOT / (label + '.log')).read_text()[-4000:], flush=True)
            raise RuntimeError('Trial failed; retained log: ' + label)
        value = json.loads((ROOT / label / 'result.json').read_text())
        print(json.dumps({'trial':label, 'seconds':value['phase_total_seconds'], 'passed':value['passed']}), flush=True)
    values = [json.loads((ROOT / label / 'result.json').read_text()) for label in order]
    inventories = [json.loads((ROOT / label / 'consumer-inventory.json').read_text()) for label in order]
    equalities = {key:all(row[key] == inventories[0][key] for row in inventories[1:])
                  for key in ('geometry', 'materials', 'textures')}
    equalities.update({key:len({value[key]['sha256'] for value in values}) == 1 for key in ('png', 'exr')})
    equalities['original_basis_stable'] = values[0]['implementation_sha256'] == values[3]['implementation_sha256']
    equalities['fast_basis_stable'] = values[1]['implementation_sha256'] == values[2]['implementation_sha256']
    equalities['distinct_implementation_bases'] = values[0]['implementation_sha256'] != values[1]['implementation_sha256']
    equalities['source_identity_preserved'] = len({value['source_input_identity'] for value in values}) == 1
    timing = {}
    for phase_name in [row['phase'] for row in values[0]['phases']] + ['total']:
        original, fast = [], []
        for value in values:
            elapsed = value['phase_total_seconds'] if phase_name == 'total' else next(
                row['wall_seconds'] for row in value['phases'] if row['phase'] == phase_name)
            (original if value['label'].endswith('original') else fast).append(elapsed)
        old_mean, fast_mean = statistics.mean(original), statistics.mean(fast)
        timing[phase_name] = {'original_seconds':original, 'fast_seconds':fast,
            'original_mean_seconds':old_mean, 'fast_mean_seconds':fast_mean,
            'saved_mean_seconds':old_mean-fast_mean, 'speed_ratio':old_mean/fast_mean,
            'reduction_percent':100*(old_mean-fast_mean)/old_mean}
    report = {'schema':'imaginery.actual-character-combined-speed-qualification.v1',
        'passed':all(value['passed'] for value in values) and all(equalities.values()),
        'trial_order':order, 'checks':equalities, 'timing':timing,
        'original_implementation_sha256':values[0]['implementation_sha256'],
        'fast_implementation_sha256':values[1]['implementation_sha256'],
        'source_project_sha256':values[0]['source_project_sha256'],
        'source_input_identity':values[0]['source_input_identity'],
        'normal_correction_binding_identity':values[0]['normal_correction_binding_identity'],
        'normal_correction_payload_sha256':values[0]['normal_correction_payload_sha256'],
        'geometry_count':values[0]['geometry_count'], 'material_count':values[0]['material_count'],
        'material_texture_references':values[0]['material_texture_references'],
        'png_sha256':values[0]['png']['sha256'], 'exr_sha256':values[0]['exr']['sha256'],
        'scope':'Two fresh processes per implementation in alternating AB/BA order; ordinary capture, prepare, compiled capture, native renderer and retained verification. Queue/service/UI overhead is excluded.',
        'comparison':'Exact prepared PLY and decoded array bytes, all shader properties and texture bytes, PNG and raw EXR. Relocated paths and derived material names are normalized by their verified source/domain identities; retained provenance JSON and helper/cache identities may differ by design.',
        'concurrent_work':'Parent reported frozen numeric survey session71204 active, mostly single-thread actor evaluation, and a brief read-only retention size estimate at trial start. No attempt was made to stop those independent tasks.',
        'timing_limit':'Four observations on this host; OS caches are not flushed. This bounded frame does not establish whole-video throughput.'}
    save(ROOT / 'comparison.json', report)
    print(json.dumps({'passed':report['passed'], 'checks':equalities, 'timing':timing}, indent=2), flush=True)
    if not report['passed']:
        raise AssertionError('Combined implementation regression detected')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker')
    args = parser.parse_args()
    if args.worker:
        worker(args.worker)
    else:
        run()

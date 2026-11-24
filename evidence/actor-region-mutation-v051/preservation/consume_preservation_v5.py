"""Finite independent consumer-equivalence check for an admission-only fix.

This harness writes only to its explicit task-owned workspace. It never renders
or treats earlier image reviews as new reviews of a changed implementation.
"""
from __future__ import annotations

import argparse
import copy
import faulthandler
import gc
import hashlib
import importlib.util
import json
import os
import resource
from pathlib import Path
import shutil
import sys
import time

import numpy as np


ROOT = Path(__file__).resolve().parent
WORK_ROOT = Path(os.environ.get('IMAGINERY_PRESERVATION_WORK_ROOT', str(ROOT/'work'))).resolve()


def stage(name):
    print(json.dumps({'stage': name, 'rss_peak_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}), flush=True)


def verify_records(records):
    for item in records:
        path = Path(item['path'])
        if path.stat().st_size != item['bytes'] or sha(path) != item['sha256']:
            raise RuntimeError('Declared captured input changed: '+str(path))


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError('Keep every prior result: ' + str(path))
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def record(path):
    p = Path(path).resolve()
    return {'path': str(p), 'sha256': sha(p), 'bytes': p.stat().st_size}


def array_record(value):
    if hasattr(value, 'matrix'):
        value = value.matrix
    a = np.asarray(value)
    if a.dtype.hasobject:
        raise TypeError('Native traversable value cannot be reduced to a numeric array')
    if a.dtype.kind in 'fc' and not np.isfinite(a).all():
        raise ValueError('Nonfinite native consumer parameter')
    return {'shape': list(a.shape), 'dtype': str(a.dtype),
            'sha256': hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()}


def file_identity(value, project):
    p = Path(value)
    if not p.is_absolute():
        p = Path(project) / p
    p = p.resolve()
    if not p.is_file():
        raise FileNotFoundError('Missing consumed file ' + str(p))
    return {'sha256': sha(p), 'bytes': p.stat().st_size, 'suffix': p.suffix}


def normalized_paths(value, project, parent=None):
    from imaginery.provenance import PATH_KEYS, PATH_COLLECTIONS
    if isinstance(value, dict):
        return {k: normalized_paths(v, project, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalized_paths(v, project, parent) for v in value]
    if isinstance(value, str) and value and not value.startswith('data:') and parent in PATH_KEYS | PATH_COLLECTIONS:
        return file_identity(value, project)
    return value


def shape_inputs(snapshot, project):
    from imaginery.meshes import active_geometry_parts, effective_material_id
    by_id = {str(e['id']): e for e in snapshot['entities']}
    visible = {}
    def effective_visible(eid, seen=()):
        if eid in visible:
            return visible[eid]
        if eid in seen:
            raise ValueError('Visibility parent cycle')
        e = by_id[eid]
        parent = e.get('parent')
        result = bool(e.get('visible', True)) and (effective_visible(str(parent), seen+(eid,)) if parent else True)
        visible[eid] = result
        return result
    result = []
    for e in snapshot['entities']:
        geometry = e.get('geometry', {}) or {}
        parts = active_geometry_parts(e)
        render_parts = [None] if not geometry.get('parts') or geometry.get('render_parts') is False else parts
        forms = []
        for part in render_parts:
            g = part or geometry
            forms.append({'part_id': part.get('id', part.get('part_id')) if part else None,
                'material_id': effective_material_id(e, part),
                'mesh_file': file_identity(g['path'], project) if g.get('path') else None,
                'face_normals': bool(g.get('face_normals', False)),
                'native_kind': 'mesh' if part else e.get('kind', 'box')})
        result.append({'id': e['id'], 'parent': e.get('parent'),
            'visible': e.get('visible', True), 'effective_visible': effective_visible(str(e['id'])),
            'kind': e.get('kind', 'box'), 'transform': {k: e.get(k) for k in ('position','rotation','scale')},
            'complete_params': {'canonical_sha256': digest(normalized_paths(e.get('params', {}), project)), 'comparison': 'complete canonical JSON including every parameter and content-bound path'},
            'render_parts_flag': geometry.get('render_parts'), 'render_parts': forms})
    return result


def consumer_inputs(snapshot, project, seconds, native_fingerprints):
    from imaginery import renderer
    from imaginery.provenance import DependencyClosure
    controls = {k: copy.deepcopy(snapshot.get(k)) for k in
        ('camera','lights','environment','units','up_axis','seed','timeline','render')}
    controls['time_argument_seconds'] = seconds
    controls['complete_environment'] = normalized_paths(snapshot.get('environment', {}), project)
    controls['effective_settings'] = renderer._settings(snapshot, {'threads': 2})
    controls['thread_configuration'] = renderer._thread_configuration(snapshot, {'threads': 2})
    geometry = native_fingerprints(snapshot, project)
    materials = normalized_paths(snapshot.get('materials', {}), project)
    shapes = shape_inputs(snapshot, project)
    # This closure includes all declared snapshot file dependencies, beyond
    # the files explicitly used by the renderer. Locators may change because
    # compiler cache names contain implementation identity; payloads may not.
    dependencies = DependencyClosure(snapshot, project).manifest()
    payload_multiset = sorted([{'sha256': r['sha256'], 'bytes': r['bytes'],
        'suffix': Path(r['path']).suffix} for r in dependencies],
        key=lambda r: (r['sha256'], r['bytes'], r['suffix']))
    if os.environ.get('IMAGINERY_PRESERVATION_NATIVE_SCENE') == '0':
        return {'controls': controls, 'all_materials': materials,
            'all_shape_inputs': shapes, 'native_fingerprints': geometry,
            'all_declared_snapshot_dependency_payloads': payload_multiset,
            'native_scene_construction_performed': False,
            'native_effective_settings': renderer._settings(snapshot, {'threads': 2}),
            'native_scene_parameters': None, 'native_audit': None, 'native_threads': None}
    scene = None
    try:
        scene, audit, effective = renderer._build(snapshot, project, {'threads': 2})
        mi, dr = renderer._runtime()
        params = mi.traverse(scene)
        native = {str(k): array_record(v) for k, v in params.items()}
        if dr.thread_count() != 2:
            raise AssertionError('Native CPU thread count was not two')
        native_audit = copy.deepcopy(audit)
        for item in native_audit.get('shapes', {}).values():
            if item.get('source_path'):
                item['source_path'] = file_identity(item['source_path'], project)
        # Native plugin provenance paths differ between isolated app roots;
        # those input bytes are separately bound in code/runtime manifests.
        for key in ('native_curve_backend', 'native_null_surface_backend'):
            if key in native_audit:
                native_audit[key] = normalized_paths(native_audit[key], project)
        result = {'controls': controls, 'all_materials': materials,
            'all_shape_inputs': shapes, 'native_fingerprints': geometry,
            'all_declared_snapshot_dependency_payloads': payload_multiset,
            'native_scene_parameters': native, 'native_effective_settings': effective,
            'native_audit': native_audit, 'native_threads': dr.thread_count()}
        return result
    finally:
        scene = None
        renderer.release_native_resources()


def worker(args):
    if args.clock_index is None:
        raise ValueError('The memory-bounded v5 worker requires one explicit clock index')
    faulthandler.dump_traceback_later(12, repeat=True)
    print(json.dumps({'runtime_limits': {str(p): p.read_text().strip() if p.is_file() else 'unavailable'
        for p in [Path('/sys/fs/cgroup/memory.max'), Path('/sys/fs/cgroup/memory.events')]},
        'environment': {k: os.environ.get(k) for k in ['IMAGINERY_ROOT','PYTHONPATH','IMAGINERY_RENDER_THREADS',
            'IMAGINERY_PRESERVATION_NATIVE_SCENE','IMAGINERY_PRESERVATION_WORK_ROOT','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MALLOC_ARENA_MAX']}}), flush=True)
    stage('worker_start')
    from imaginery.provenance import DependencyClosure, freeze_source, implementation_hash
    from imaginery.snapshot import prepare_snapshot
    plan_path = ROOT/'plan.json'
    plan = json.loads(plan_path.read_text())
    chosen = next(x for x in plan['sources'] if x['id'] == args.source)
    project = Path(chosen['project']).resolve()
    source_file = project/'project.json'
    if sha(source_file) != chosen['project_json_sha256']:
        raise ValueError('Original source differs from retained archive entry')
    impl = implementation_hash()
    if impl != args.expected_implementation:
        raise ValueError('Wrong frozen implementation: ' + impl)
    code_root = Path(os.environ['IMAGINERY_ROOT']).resolve()
    helper = code_root/'tools/qualify_character_refinement_v051.py'
    spec = importlib.util.spec_from_file_location('preservation_fingerprints', helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = json.loads(source_file.read_text())
    stage('source_loaded')
    closure = DependencyClosure(source, project)
    inputs = closure.manifest()
    stage('original_dependency_closure')
    inv_path = Path(plan['archive_inventory']['path'])
    if sha(inv_path) != plan['archive_inventory']['sha256']:
        raise ValueError('Retained archive inventory changed')
    catalog_path = ROOT/'retained-payload-identities.json'
    inventory = json.loads(catalog_path.read_text())
    if inventory['source_inventory'] != plan['archive_inventory']:
        raise ValueError('Compact payload catalogue has a different archive basis')
    known_payloads = set(inventory['payload_sha256'])
    unbound = [r for r in inputs if r['sha256'] not in known_payloads]
    if unbound:
        raise ValueError('Declared source inputs not retained in old archive: ' + json.dumps(unbound))
    del inventory, known_payloads
    work = WORK_ROOT/args.source
    if work.exists():
        raise FileExistsError('Controller must create a fresh capture: ' + str(work))
    work.mkdir(parents=True)
    started = time.monotonic()
    capture = freeze_source(source, project, work/'input')
    frozen = capture['source']
    stage('source_frozen')
    # The exact declared input manifest is retained; rehash its files at the
    # end instead of keeping the parsed source/dependency JSON trees in RAM.
    del source, closure, capture
    gc.collect()
    captured_closure = DependencyClosure(frozen, work).manifest()
    frozen_signature = {'source_sha256': digest(frozen), 'dependencies': captured_closure}
    stage('frozen_closure_bound')
    rows = []
    times = [chosen['times'][args.clock_index]] if args.clock_index is not None else chosen['times']
    for seconds in times:
        snapshot = prepare_snapshot(frozen, work, time=seconds,
            progress=lambda value: stage('prepare:'+json.dumps(value, sort_keys=True)))
        stage('snapshot_prepared')
        if digest(frozen) != frozen_signature['source_sha256']:
            raise RuntimeError('Compiling modified frozen source JSON')
        del frozen
        gc.collect()
        consumer = consumer_inputs(snapshot, work, seconds, module.native_fingerprints)
        stage('consumer_fingerprints_complete')
        rows.append({'time_seconds': seconds, 'consumer': consumer,
                     'consumer_sha256': digest(consumer)})
        print(json.dumps({'source': args.source, 'application': args.application,
                          'time_seconds': seconds, 'parts': len(consumer['native_fingerprints'])}), flush=True)
    verify_records(inputs)
    if sha(source_file) != chosen['project_json_sha256'] or implementation_hash() != impl:
        raise RuntimeError('Original source or measured application changed')
    verify_records(captured_closure)
    result = {'schema': 'imaginery.finite-consumer-preservation-worker.v1',
        'application': args.application, 'implementation_hash': impl,
        'source_id': args.source, 'original_source': record(source_file),
        'retained_archive_entry': chosen['retained_archive_entry'],
        'original_dependencies': inputs,
        'all_original_dependencies_bound_by_old_archive': True,
        'frozen_input_signature': frozen_signature,
        'samples': rows, 'original_source_and_dependencies_unchanged': True,
        'captured_source_dependencies_unchanged': True,
        'harness': record(__file__), 'fingerprint_helper': record(helper),
        'plan': record(plan_path), 'elapsed_seconds': time.monotonic()-started,
        'image_review_performed': False, 'new_render_performed': False,
        'scope': plan['scope']}
    suffix = '-v5-'+str(args.clock_index).zfill(2) if args.clock_index is not None else '-v5'
    save(ROOT/'results'/f'{args.application}-{args.source}{suffix}.json', result)
    faulthandler.cancel_dump_traceback_later()
    return result


def compare():
    plan = json.loads((ROOT/'plan.json').read_text())
    rows = []
    for s in plan['sources']:
        a_path = ROOT/'results'/f'baseline-{s["id"]}.json'
        b_path = ROOT/'results'/f'candidate-{s["id"]}.json'
        a, b = [json.loads(p.read_text()) for p in (a_path, b_path)]
        checks = {key: a[key] == b[key] for key in ('original_source','original_dependencies','frozen_input_signature')}
        checks['original_sources_unchanged'] = a['original_source_and_dependencies_unchanged'] and b['original_source_and_dependencies_unchanged']
        checks['captured_sources_unchanged'] = a['captured_source_dependencies_unchanged'] and b['captured_source_dependencies_unchanged']
        samples = []
        if len(a['samples']) != len(b['samples']):
            raise ValueError('Different sample counts')
        for x, y in zip(a['samples'], b['samples']):
            per_field = {key: x['consumer'][key] == y['consumer'][key] for key in x['consumer']}
            samples.append({'time_seconds': x['time_seconds'],
                'same_time': x['time_seconds'] == y['time_seconds'], 'checks': per_field,
                'baseline_consumer_sha256': x['consumer_sha256'],
                'candidate_consumer_sha256': y['consumer_sha256'],
                'parts': len(x['consumer']['native_fingerprints']),
                'native_parameters': len(x['consumer']['native_scene_parameters']),
                'passed': x['time_seconds'] == y['time_seconds'] and all(per_field.values())})
        checks['all_sampled_consumers_exact'] = all(x['passed'] for x in samples)
        rows.append({'source': s['id'], 'baseline': record(a_path), 'candidate': record(b_path),
                     'checks': checks, 'samples': samples, 'passed': all(checks.values())})
    result = {'schema': 'imaginery.finite-consumer-preservation.v1', 'passed': all(x['passed'] for x in rows),
        'baseline_implementation_hash': plan['baseline_implementation_hash'],
        'candidate_implementation_hash': b['implementation_hash'], 'sources': rows,
        'source_count': len(rows), 'sample_count': sum(len(x['samples']) for x in rows),
        'harness': record(__file__), 'plan': record(ROOT/'plan.json'),
        'scope': plan['scope'], 'image_review_performed': False, 'new_render_performed': False,
        'inference': 'Exact measured native consumer inputs support preserving the retained observations for this finite source/clock set after the admission-only fix. This does not relabel historical outputs or claim a new image review.'}
    save(ROOT/'comparison.json', result)
    print(json.dumps({'passed': result['passed'], 'sources': len(rows), 'samples': result['sample_count'],
                      'comparison': str(ROOT/'comparison.json')}), flush=True)
    if not result['passed']:
        raise AssertionError('Consumer inequality is retained; do not qualify preservation')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['worker','compare'])
    parser.add_argument('--application', choices=['baseline','candidate'])
    parser.add_argument('--source')
    parser.add_argument('--expected-implementation')
    parser.add_argument('--clock-index', type=int)
    args = parser.parse_args()
    try:
        if args.mode == 'worker':
            worker(args)
        else:
            compare()
    except Exception as exc:
        failure = ROOT/'failures'/f'{args.mode}-{args.application}-{args.source}-{time.time_ns()}.json'
        save(failure, {'type': type(exc).__name__, 'message': str(exc), 'harness': record(__file__)})
        raise


if __name__ == '__main__':
    main()

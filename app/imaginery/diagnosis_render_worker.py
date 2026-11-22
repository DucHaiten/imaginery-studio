"""Target-free, isolated native image measurements for retained diagnoses.

The controller owns hypotheses and acceptance bounds. This worker receives only
one retained scene, one intervention and predeclared measurement coordinates.
It uses the ordinary source compiler and CPU renderer in a private relocated
working directory; neither source editing nor cache writes reach the live
project. Its scalar readings are evidence, not a visual acceptance decision.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path


METRICS = frozenset({'mean_linear_luminance', 'mean_linear_red',
                     'mean_linear_green', 'mean_linear_blue'})
REQUEST_FIELDS = frozenset({'source', 'project_dir', 'patch', 'points',
                           'measurements', 'render', 'output_dir'})


def _integer(value, name, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f'{name} must be an integer in [{lo}, {hi}]')
    return value


def _vector(value, name):
    if (not isinstance(value, list) or len(value) != 3 or
            any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in value)):
        raise ValueError(name + ' must contain three finite numeric coordinates')
    return list(value)


def validate_render(render, source=None):
    """Normalize a bounded, fixed native measurement configuration."""
    if not isinstance(render, dict) or set(render) - {'camera', 'settings', 'time', 'evaluate'}:
        raise ValueError('Native diagnosis render accepts only camera, settings, time and evaluate')
    time = render.get('time')
    if time is not None and (isinstance(time, bool) or not isinstance(time, (int, float)) or
                             not math.isfinite(time) or time < 0):
        raise ValueError('Native diagnosis time must be finite and nonnegative')
    evaluate = render.get('evaluate', True if time is not None else
                          (source or {}).get('timeline', {}).get('evaluate', False))
    if type(evaluate) is not bool:
        raise ValueError('Native diagnosis evaluate must be a boolean')
    camera = copy.deepcopy(render.get('camera', (source or {}).get('camera')))
    if not isinstance(camera, dict) or not camera:
        raise ValueError('Native diagnosis requires an exact camera')
    # The existing renderer is authoritative for calibrated/orthographic camera
    # semantics. Standard camera bases can be rejected before any native work.
    if not (camera.get('projection') == 'orthographic' or 'world_to_camera' in camera or
            any(key in camera for key in ('fx', 'fy', 'cx', 'cy'))):
        for name in ('position', 'target', 'up'):
            _vector(camera.get(name), 'camera ' + name)
        a = [camera['target'][i] - camera['position'][i] for i in range(3)]
        b = camera['up']
        cross = [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]
        if sum(x*x for x in cross) < 1e-16:
            raise ValueError('Camera up and viewing direction must not be parallel')
    try:
        json.dumps(camera, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError('Native diagnosis camera must be finite JSON') from exc
    supplied = render.get('settings', {})
    allowed = {'width', 'height', 'spp', 'seed', 'max_depth', 'batch_spp', 'tile_size',
               'backend', 'device', 'integrator', 'denoise', 'aov',
               'transparent_background', 'release_native_before_postprocess'}
    if not isinstance(supplied, dict) or set(supplied) - allowed:
        raise ValueError('Native diagnosis contains an unsupported render setting')
    settings = {'width': 128, 'height': 128, 'spp': 16, 'seed': 173,
                'max_depth': 6, 'tile_size': 256, 'backend': 'mitsuba',
                'device': 'cpu', 'integrator': 'path', 'denoise': False,
                'aov': False, 'transparent_background': False,
                'release_native_before_postprocess': True}
    settings.update(copy.deepcopy(supplied))
    settings.setdefault('batch_spp', min(8, settings['spp']) if type(settings['spp']) is int else 8)
    for name, lo, hi in (('width', 1, 512), ('height', 1, 512), ('spp', 1, 128),
                         ('seed', 0, 4294967295), ('max_depth', 2, 12), ('tile_size', 1, 512)):
        _integer(settings[name], name, lo, hi)
    # A batch is a cap, not additional work: the ordinary renderer truncates
    # its final batch to the requested remaining sample count.
    _integer(settings['batch_spp'], 'batch_spp', 1, 128)
    if settings['backend'] != 'mitsuba' or settings['device'] != 'cpu':
        raise ValueError('Native diagnosis currently admits Mitsuba CPU measurements')
    if settings['integrator'] not in {'path', 'volpath'}:
        raise ValueError('Native diagnosis requires an implemented finite-depth integrator')
    for name in ('denoise', 'aov', 'transparent_background'):
        if settings[name] is not False:
            raise ValueError('Native diagnosis measures opaque raw radiance with ' + name + '=false')
    if settings['release_native_before_postprocess'] is not True:
        raise ValueError('Native diagnosis must release its private native scene')
    return {'camera': camera, 'settings': settings, 'time': float(time) if time is not None else None,
            'evaluate': evaluate}


def validate_measurements(measurements, render):
    """Admit only target-free scalar reads of complete pixel rectangles."""
    if not isinstance(measurements, list) or not 1 <= len(measurements) <= 1024:
        raise ValueError('Native diagnosis needs one to 1024 image measurements')
    width, height = render['settings']['width'], render['settings']['height']
    result, ids = [], set()
    for item in measurements:
        if not isinstance(item, dict) or set(item) != {'id', 'roi', 'metric'}:
            raise ValueError('Native measurement accepts only id, roi and metric; targets and hypotheses are excluded')
        identity = item['id']
        if not isinstance(identity, str) or not identity or identity in ids:
            raise ValueError('Native measurements require distinct nonempty identities')
        roi = item['roi']
        if not isinstance(roi, list) or len(roi) != 4 or any(type(x) is not int for x in roi):
            raise ValueError('Native measurement ROI must be four integer pixel coordinates')
        x, y, w, h = roi
        if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
            raise ValueError('Native measurement ROI must lie entirely within the fixed raster')
        if not isinstance(item['metric'], str) or item['metric'] not in METRICS:
            raise ValueError('Unsupported native measurement metric')
        result.append(copy.deepcopy(item)); ids.add(identity)
    return result


def _points(points, source):
    if not isinstance(points, list) or len(points) > 1024:
        raise ValueError('Native diagnosis points must be a bounded list')
    entities = {row['id'] for row in source['entities']}
    result, ids = [], set()
    for item in points:
        if not isinstance(item, dict) or set(item) != {'id', 'entity_id', 'local_point'}:
            raise ValueError('Native point reads exclude predictions and acceptance targets')
        if not isinstance(item['id'], str) or not item['id'] or item['id'] in ids:
            raise ValueError('Native points require distinct nonempty identities')
        if item['entity_id'] not in entities:
            raise ValueError('Native point entity is absent from the retained source')
        result.append({**item, 'local_point': _vector(item['local_point'], 'local point')})
        ids.add(item['id'])
    return result


def run(request):
    """Render and measure one private candidate without acceptance inputs."""
    if not isinstance(request, dict) or set(request) != REQUEST_FIELDS:
        raise ValueError('Native diagnosis input contains missing or undeclared data; predictors and targets are excluded')
    # ToolFactory sets OMP_NUM_THREADS from the actual admission lease. A
    # one-thread native release timed out in qualification; reject that
    # allocation before importing or invoking native rendering components.
    try:
        render_threads = int(os.environ.get('OMP_NUM_THREADS', '1'))
    except ValueError as exc:
        raise ValueError('Native diagnosis requires at least two admitted CPU threads') from exc
    if render_threads < 2:
        raise ValueError('Native diagnosis requires at least two admitted CPU threads')
    import numpy as np
    from imaginery.physics import scene_transforms
    from imaginery.provenance import DependencyClosure, file_sha256, freeze_source, verify_retained
    from imaginery.store import atomic_json, digest, validate_source
    from imaginery.snapshot import prepare_snapshot
    from imaginery.renderer import render_snapshot, release_native_resources

    source_path = Path(request['source'])
    project_dir = Path(request['project_dir'])
    output = Path(request['output_dir'])
    if not all(path.is_absolute() for path in (source_path, project_dir, output)):
        raise ValueError('Native diagnosis paths must be absolute')
    source_path, project_dir, output = source_path.resolve(), project_dir.resolve(), output.resolve()
    if not source_path.is_file() or not project_dir.is_dir():
        raise ValueError('Native diagnosis requires a retained source and dependency root')
    source_bytes = source_path.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    source = json.loads(source_bytes)
    validate_source(source)
    render = validate_render(request['render'], source)
    measurements = validate_measurements(request['measurements'], render)
    points = _points(request['points'], source)
    candidate = copy.deepcopy(source)
    normalized_patch = None
    from imaginery.diagnosis_interventions import MESH_FIELDS, apply_intervention, canonical_intervention_source_hash
    mesh_patch = isinstance(request['patch'], dict) and request['patch'].get('field') in MESH_FIELDS
    if request['patch'] is not None and not mesh_patch:
        normalized_patch = apply_intervention(candidate, request['patch'])
    validate_source(candidate)
    intervened_hash = digest(candidate)
    # Never reuse a previous output directory or place an output around its
    # retained source. That would permit a trial to rewrite its own inputs.
    if source_path.is_relative_to(output) or project_dir == output:
        raise ValueError('Native diagnosis output may not contain or replace its retained input')
    output.mkdir(parents=True, exist_ok=False)
    private_root = output / 'input'
    retained = freeze_source(candidate, project_dir, private_root)
    intervention_measurements = []
    if mesh_patch:
        # Editable geometry writes immutable PLY assets. Freeze the exact
        # original scene first so not even candidate files reach the retained
        # diagnosis root or its live source.
        candidate = retained['source']
        normalized_patch = apply_intervention(candidate, request['patch'], root=private_root)
        intervened_hash = digest(candidate)
        from imaginery.authoring_geometry import _target
        identity = normalized_patch['target'].split(':', 1)[1]
        _, part = _target(candidate, identity, normalized_patch['value']['part_id'])
        key = 'local_edit' if normalized_patch['field'] == 'geometry.vertices' else 'surface_edit'
        intervention_measurements.append(copy.deepcopy(part['authoring'][key]))
        canonical_hash = canonical_intervention_source_hash(candidate, private_root)
        render_source = copy.deepcopy(candidate)
    else:
        canonical_hash = canonical_intervention_source_hash(candidate, project_dir)
        render_source = retained['source']
    validate_source(candidate)
    atomic_json(output / 'source.json', candidate)
    render_source['camera'] = copy.deepcopy(render['camera'])
    # A complete admitted settings object prevents live source settings from
    # silently overriding the frozen diagnostic sampling contract.
    render_source['render'] = copy.deepcopy(render['settings'])
    render_source.setdefault('timeline', {})['evaluate'] = render['evaluate']
    if render['time'] is not None:
        render_source['timeline']['time'] = render['time']
    atomic_json(private_root / 'source.json', render_source)
    conditions = {'render': render, 'timeline': copy.deepcopy(render_source.get('timeline', {}))}
    # Keep the renderer's explicit thread setting within the actual lease.
    previous_threads = os.environ.get('IMAGINERY_RENDER_THREADS')
    os.environ['IMAGINERY_RENDER_THREADS'] = str(render_threads)
    try:
        snapshot = prepare_snapshot(render_source, private_root,
                                    time=render['time'] if render['evaluate'] else None)
        # Evaluate scene/actor time first, then bind the exact observation
        # camera. Camera animation must not silently change a paired probe.
        snapshot['camera'] = copy.deepcopy(render['camera'])
        rendered_dependencies = DependencyClosure(snapshot, private_root)
        frame = render_snapshot(snapshot, private_root, output / 'native', render['settings'])
        if frame.get('status') != 'completed' or frame.get('finite') is not True:
            raise RuntimeError('Native diagnosis render did not finish with finite radiance')
        import mitsuba as mi
        raw = np.array(mi.Bitmap(frame['paths']['linear_exr']), dtype=np.float64, copy=True)
        if raw.shape != (render['settings']['height'], render['settings']['width'], 3) or not np.isfinite(raw).all():
            raise ValueError('Native diagnosis decoded an invalid raw film')
        values = {}
        for item in measurements:
            x, y, w, h = item['roi']
            roi = raw[y:y+h, x:x+w]
            if item['metric'] == 'mean_linear_luminance':
                value = float(np.mean(roi @ np.array([.2126, .7152, .0722]), dtype=np.float64))
            else:
                channel = {'mean_linear_red': 0, 'mean_linear_green': 1, 'mean_linear_blue': 2}[item['metric']]
                value = float(np.mean(roi[:, :, channel], dtype=np.float64))
            if not math.isfinite(value):
                raise ValueError('Native scalar image measurement is not finite')
            values[item['id']] = value
        matrices, _ = scene_transforms(snapshot)
        measured_points = {}
        for item in points:
            value = (matrices[item['entity_id']] @ np.asarray([*item['local_point'], 1.], dtype=np.float64))[:3]
            if not np.isfinite(value).all():
                raise ValueError('Native geometry point measurement is not finite')
            measured_points[item['id']] = value.tolist()
        verify_retained(retained['manifest_path'])
        rendered_dependencies.verify_originals()
        if file_sha256(source_path) != source_hash:
            raise ValueError('Retained source bytes changed during the native probe')
        result = {'schema': 'imaginery.diagnosis-native-measurement.v051',
                  'points': measured_points, 'values': values,
                  'source_sha256': source_hash, 'intervened_source_sha256': intervened_hash,
                  'intervened_canonical_sha256': canonical_hash,
                  'intervention_measurements': intervention_measurements,
                  'frozen_render_source_sha256': digest(render_source),
                  'snapshot_sha256': digest(snapshot), 'normalized_patch': normalized_patch,
                  'process_id': os.getpid(), 'native_provider': frame['renderer'],
                  'render_conditions': conditions, 'render_conditions_sha256': digest(conditions),
                  'frame_camera': frame['camera'], 'frame_settings': frame['settings'],
                  'evaluated_time_s': snapshot.get('timeline', {}).get('time', 0),
                  'timeline_evaluated': render['evaluate'],
                  'point_basis': 'evaluated native snapshot',
                  'measurement_basis': 'float64 aggregates of independently decoded raw linear RGB EXR',
                  'received_fields': sorted(request), 'prediction_or_target_received': False,
                  'scope': 'Finite native pixel and point measurements; no unique-cause or product acceptance assertion'}
        atomic_json(output / 'measurement.json', result)
        paths = [('candidate_source', output / 'source.json'), ('render_source', private_root / 'source.json'),
                 ('dependencies', Path(retained['manifest_path'])), ('measurement', output / 'measurement.json'),
                 ('snapshot', Path(frame['paths']['snapshot'])), ('frame', Path(frame['paths']['metadata'])),
                 ('linear_exr', Path(frame['paths']['linear_exr'])), ('png', Path(frame['paths']['png']))]
        # Bind the actual input files as well as their manifest. Hashing a
        # closure document alone cannot detect later edits to its mesh/texture
        # payloads; derived compiler output is also an actual render input.
        payloads = json.loads(Path(retained['manifest_path']).read_text(encoding='utf-8'))['files']
        known_paths = {str(path) for _, path in paths}
        for kind, records in (('retained_dependency', payloads),
                              ('render_dependency', rendered_dependencies.manifest())):
            for item in records:
                path = Path(item['path']).resolve()
                if not path.is_relative_to(output):
                    raise ValueError('Native diagnosis retained a dependency outside its private output')
                if str(path) not in known_paths:
                    paths.append((kind, path)); known_paths.add(str(path))
        result['artifacts'] = [{'kind': kind, 'path': str(path), 'sha256': file_sha256(path),
                                'bytes': path.stat().st_size} for kind, path in paths]
        result['image_path'] = frame['paths']['png']
        result['linear_path'] = frame['paths']['linear_exr']
        return result
    finally:
        release_native_resources()
        if previous_threads is None:
            os.environ.pop('IMAGINERY_RENDER_THREADS', None)
        else:
            os.environ['IMAGINERY_RENDER_THREADS'] = previous_threads

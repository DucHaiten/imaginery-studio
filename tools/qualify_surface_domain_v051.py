"""Native metric-detail qualification through an ordinary owned authoring session.

The compact survey compass is authored entirely in code. Its input bitmaps are
procedural material maps, not rendered output or image-generated geometry.
Actual retained native images require a separately supplied human/agent review.
This bounded mechanism proof never creates full product or visual acceptance.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from imaginery.authoring_geometry import _read
from imaginery.authoring_topology import refinement_history
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json
from imaginery.surface_domain import measure_surface_domain, read_surface_domain


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'examples' / 'structured_assets' / 'surface_survey_compass.json'
FONT_INPUTS = SPEC.parent / 'inputs' / 'dejavu'
DIAL = 'survey-dial'
CAMERA = {'position': [.11, -.145, .23], 'target': [.004, 0, .016], 'up': [0, 0, 1], 'fov': 44}
SETTINGS = {'width': 640, 'height': 640, 'spp': 96, 'batch_spp': 16, 'seed': 173,
            'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 5, 'denoise': False,
            'aov': False, 'threads': 2, 'memory_budget_bytes': 2000000000}
PATTERN = {'resolution': 2048, 'size_m': .16, 'seed': 173, 'minor_tick_width_m': .00022,
           'engraving_depth_m': .00002, 'grain_height_m': .000002, 'grain_pitch_m': .0006}
LIMITS = {'atlas_raw_mean_absolute_error': .00002, 'atlas_raw_maximum_absolute_error': .003,
          'material_uv_error_m': .00000001, 'protected_density_relative_error': .000001,
          'material_sample_error_encoded': .0003, 'surface_error_m': .000001,
          'changed_pixel_threshold': .01, 'detail_minimum_changed_pixels': 1000,
          'sculpt_minimum_changed_pixels': 60, 'sculpt_minimum_displacement_m': .0004}


def load(path):
    return json.loads(Path(path).read_text())


def retain(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Retained evidence already exists: ' + str(path))
    atomic_json(path, value)


def file_record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def array_record(value):
    value = np.ascontiguousarray(value)
    return {'shape': list(value.shape), 'dtype': value.dtype.str,
            'sha256': hashlib.sha256(value.tobytes()).hexdigest()}


def target(source):
    return next(entity for entity in source['entities'] if entity['id'] == DIAL)


def mesh_ref(part):
    return {'path': part['path'], 'sha256': part.get('artifact_sha256') or part['sha256'], 'immutable': True}


def read_domain(source, root):
    part = target(source)['geometry']
    return read_surface_domain(root, part['surface_domain'], entity_id=DIAL,
                               part_id=part['id'], mesh_ref=mesh_ref(part))


def save_arrays(path, values, *, domain=None):
    payload = {key: values[key] for key in ('vertices', 'faces', 'normals', 'uv')}
    if domain is not None:
        payload['material_uv_m'] = np.asarray(domain['uv_m'], dtype=np.float32)
    np.savez(path, **payload)


def identity(state, action, **values):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': action, **values}


def save_state(output, state):
    atomic_json(output / 'state.json', state)


def current(service, output):
    return service.call('authoring.read', {'session_id': load(output / 'state.json')['session_id']})


def edit(service, output, state, label, **values):
    request = identity(state, label, **values)
    retain(output / (label + '-request.json'), request)
    result = service.call('authoring.edit', request)
    retain(output / (label + '-result.json'), result)
    save_state(output, result)
    return result


def capture(service, output, state, label):
    if any((output / (label + suffix)).exists() for suffix in ('.png', '.exr', '.json')):
        raise ValueError('Use a new label; native observations are immutable')
    request = identity(state, 'observe-' + label, camera=CAMERA, settings=SETTINGS, timeout_seconds=600)
    retain(output / (label + '-observation-request.json'), request)
    observed = service.call('authoring.observe', request)
    job = service.manager.status(observed['job_id'])
    raw = Path(job['output_dir']) / 'linear.exr'
    if job.get('status') != 'completed' or not raw.is_file():
        raise AssertionError('The actual native observation did not finish with a raw linear film')
    shutil.copy2(observed['image_path'], output / (label + '.png'))
    shutil.copy2(raw, output / (label + '.exr'))
    source = service.store.snapshot()
    retain(output / (label + '.json'), observed)
    retain(output / (label + '-source.json'), source)
    retain(output / (label + '-job.json'), job)
    part = target(source)['geometry']
    domain = read_domain(source, service.store.project_dir) if part.get('surface_domain') else None
    save_arrays(output / (label + '-dial.npz'), _read(part, service.store.project_dir), domain=domain)
    if domain is not None:
        retain(output / (label + '-domain.json'), domain)
    save_state(output, observed)
    return observed


def read_film(path):
    import mitsuba as mi
    mi.set_variant('llvm_ad_rgb')
    value = np.asarray(mi.Bitmap(str(path))).astype(float)
    if value.ndim != 3 or value.shape[-1] < 3 or not np.isfinite(value).all():
        raise AssertionError('Raw native film is not finite RGB radiance')
    return value[..., :3]


def compare_films(first, second):
    a, b = read_film(first), read_film(second)
    if a.shape != b.shape:
        raise AssertionError('Native comparison requires exactly the same frame dimensions')
    delta = np.abs(a - b)
    return {'first': file_record(first), 'second': file_record(second),
            'mean_absolute_error': float(delta.mean()), 'maximum_absolute_error': float(delta.max()),
            'changed_pixels': int(np.count_nonzero(delta.max(axis=2) > LIMITS['changed_pixel_threshold'])),
            'pixel_threshold_linear_radiance': LIMITS['changed_pixel_threshold']}


def patterns(project, output):
    """Generate measured, seeded colour, roughness and shallow normal inputs."""
    size, width = PATTERN['size_m'], PATTERN['resolution']
    pitch = size / width
    manifest = load(FONT_INPUTS / 'manifest.json')
    font_directory = project / 'assets' / 'generation-inputs' / 'dejavu'
    font_directory.mkdir(parents=True, exist_ok=False)
    generation_inputs = []
    for item in manifest['files']:
        source = FONT_INPUTS / item['path']
        if file_sha256(source) != item['sha256']:
            raise ValueError('The retained compass font/license input changed: ' + str(source))
        destination = font_directory / item['path']
        shutil.copy2(source, destination)
        generation_inputs.append(file_record(destination))
    font_path = font_directory / 'DejaVuSans.ttf'
    mask = Image.new('L', (width, width))
    draw = ImageDraw.Draw(mask)

    def point(x, y):
        return ((x / size + .5) * width, (.5 - y / size) * width)

    def radial(radius, angle):
        theta = math.radians(angle)
        return point(radius * math.sin(theta), radius * math.cos(theta))

    for radius in (.009, .0358, .038, .058, .069):
        draw.ellipse([point(-radius, radius), point(radius, -radius)], outline=255,
                     width=max(1, round(.00024 / pitch)))
    for angle in range(360):
        major, medium = angle % 10 == 0, angle % 5 == 0
        inside = .0595 if major else .0625 if medium else .065
        mark_width = .00048 if major else .00032 if medium else PATTERN['minor_tick_width_m']
        draw.line([radial(inside, angle), radial(.0678, angle)], fill=255,
                  width=max(1, round(mark_width / pitch)))
    numeral = ImageFont.truetype(str(font_path), round(.0034 / pitch))
    cardinal = ImageFont.truetype(str(font_path), round(.0065 / pitch))
    small = ImageFont.truetype(str(font_path), round(.0028 / pitch))
    for angle in range(0, 360, 30):
        draw.text(radial(.053, angle), str(angle), fill=255, font=numeral, anchor='mm')
    for text, angle in zip('NESW', (0, 90, 180, 270)):
        draw.text(radial(.044, angle), text, fill=255, font=cardinal, anchor='mm')
    draw.text(point(0, -.018), 'SURVEY', fill=220, font=small, anchor='mm')
    draw.text(point(0, -.024), 'METRIC / 051', fill=200, font=small, anchor='mm')
    for angle in range(0, 360, 45):
        draw.line([radial(.0105, angle), radial(.029 if angle % 90 == 0 else .021, angle)],
                  fill=175, width=max(1, round(.0002 / pitch)))
    rng = np.random.default_rng(PATTERN['seed'])
    random = rng.normal(0, 1, (width, width))
    coordinates = (np.arange(width) + .5 - width / 2) * pitch
    x, y = np.meshgrid(coordinates, coordinates)
    rings = np.sin(math.tau * np.hypot(x, y) / PATTERN['grain_pitch_m'])
    engraved = np.asarray(mask, dtype=float) / 255
    colour = np.broadcast_to(np.array([229., 220., 190.]), (width, width, 3)).copy()
    colour += (random * 1.15 + rings * .7)[..., None]
    colour = colour * (1 - engraved[..., None]) + np.array([40., 56., 53.]) * engraved[..., None]
    roughness = np.clip(.36 + random * .025 + rings * .018 + engraved * .12, .15, .65)
    smooth = np.asarray(mask.filter(ImageFilter.GaussianBlur(.8)), dtype=float) / 255
    height = -PATTERN['engraving_depth_m'] * smooth + PATTERN['grain_height_m'] * rings
    dy, dx = np.gradient(height, pitch)
    normal = np.stack((-dx, dy, np.ones_like(dx)), axis=2)
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    images = {'base_color': Image.fromarray(np.clip(colour, 0, 255).astype('uint8')),
              'roughness': Image.fromarray(np.rint(roughness * 255).astype('uint8')),
              'normal': Image.fromarray(np.rint((normal * .5 + .5) * 255).astype('uint8'))}
    records, textures = {}, {}
    for name, image in images.items():
        # Native cap UVs increase towards world +Y. Bitmap rows increase down.
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        path = project / 'textures' / ('survey-dial-' + name + '.png')
        image.save(path)
        records[name] = file_record(path) | {'size_px': list(image.size), 'mode': image.mode,
            'pixel_pitch_m': pitch, 'texels_per_domain_metre': width / size}
        textures[name] = {'path': str(path.relative_to(project)), 'sha256': records[name]['sha256'],
            'color_space': 'sRGB' if name == 'base_color' else 'linear',
            'uv_scale': [1 / size, 1 / size], 'uv_offset': [.5, .5], 'wrap': 'clamp', 'filter': 'bilinear'}
    result = {'schema': 'imaginery.surface-domain-pattern-inputs.v051', 'pattern': PATTERN,
        'font': file_record(font_path), 'generation_inputs': generation_inputs,
        'textures': textures, 'files': records,
        'roughness_range': [float(roughness.min()), float(roughness.max())],
        'normal_xy_rms': float(np.sqrt(np.mean(normal[..., :2] ** 2))),
        'scope': 'Code-authored material inputs; these bitmaps are not native render evidence'}
    retain(output / 'pattern-inputs.json', result)
    return result


def sample_material(uv, maps, root):
    """Independent bilinear input samples; no rendered-shading claim is made."""
    result = {}
    for name, spec in maps.items():
        path = Path(root) / spec['path']
        if file_sha256(path) != spec['sha256']:
            raise AssertionError('Pinned procedural material input changed: ' + name)
        pixels = np.asarray(Image.open(path).convert('RGB'), dtype=float) / 255
        coordinates = np.asarray(uv) * spec['uv_scale'] + spec['uv_offset']
        xy = coordinates * np.array([pixels.shape[1], pixels.shape[0]]) - .5
        xy = np.clip(xy, 0, [pixels.shape[1] - 1, pixels.shape[0] - 1])
        low = np.floor(xy).astype(int)
        high = np.minimum(low + 1, [pixels.shape[1] - 1, pixels.shape[0] - 1])
        weight = xy - low
        a = pixels[low[:, 1], low[:, 0]] * (1 - weight[:, :1]) + pixels[low[:, 1], high[:, 0]] * weight[:, :1]
        b = pixels[high[:, 1], low[:, 0]] * (1 - weight[:, :1]) + pixels[high[:, 1], high[:, 0]] * weight[:, :1]
        result[name] = a * (1 - weight[:, 1:]) + b * weight[:, 1:]
    return result


def domain_chain(source, root, bound):
    """Replay exact public witness indices without consulting a consumer receipt."""
    uv = np.asarray(bound['material_uv_m'], dtype=np.float32)
    faces = np.arange(len(bound['faces']), dtype=int)
    history = refinement_history(target(source)['geometry'], root, entity_id=DIAL)
    for record in history:
        document = record['record']
        mapping = document['mapping']
        operation = document.get('operation', 'triangle_centroid_split')
        if operation == 'uv_atlas':
            uv = uv[np.asarray(mapping['vertex_sources'], dtype=int)]
            faces = faces[np.asarray(mapping['face_sources'], dtype=int)]
        elif operation in ('triangle_centroid_split', 'centroid_refinement'):
            parents = np.asarray(mapping['appended_vertex_sources'], dtype=int)
            uv = np.vstack((uv, uv[parents].astype(float).mean(axis=1).astype(np.float32)))
            faces = np.r_[faces, np.repeat(faces[mapping['selected_face_indices']], 2)]
        else:
            raise ValueError('Unknown retained surface operation: ' + operation)
    return uv, faces, history


def density(vertices, uv):
    edges = np.column_stack((vertices[1] - vertices[0], vertices[2] - vertices[0]))
    values = np.column_stack((uv[1] - uv[0], uv[2] - uv[0]))
    q, r = np.linalg.qr(edges)
    del q
    return np.linalg.svd(values @ np.linalg.inv(r), compute_uv=False) * PATTERN['resolution'] / PATTERN['size_m']


def measure_detail(service, output, label):
    source, root = service.store.snapshot(), service.store.project_dir
    bound = dict(np.load(output / 'bound-dial.npz'))
    actual = _read(target(source)['geometry'], root)
    document = read_domain(source, root)
    uv = np.asarray(document['uv_m'], dtype=np.float32)
    expected, ancestry, history = domain_chain(source, root, bound)
    if uv.shape != expected.shape or len(ancestry) != len(actual['faces']):
        raise AssertionError('Material domain correspondence changed its declared counts')
    max_uv_error = float(np.abs(uv.astype(float) - expected.astype(float)).max())
    probe = load(output / 'material-probes.json')
    recovered, densities, rows = [], [], []
    for item in probe['points']:
        point = np.asarray(item['uv_m'])
        found = []
        for index in np.flatnonzero(ancestry == item['source_face']):
            corners = uv[actual['faces'][index]].astype(float)
            weights = np.linalg.solve(np.column_stack((corners[1] - corners[0], corners[2] - corners[0])), point - corners[0])
            weights = np.r_[1 - weights.sum(), weights]
            if weights.min() >= -.000001 and weights.max() <= 1.000001:
                found.append((int(index), weights, corners))
        if len(found) != 1:
            raise AssertionError('A fixed source material probe lost its unique exact face descendant')
        index, weights, corners = found[0]
        recovered.append(weights @ corners)
        pitch = density(actual['vertices'][actual['faces'][index]], corners)
        densities.append(pitch)
        rows.append({'source_face': item['source_face'], 'current_face': index,
            'barycentric': weights.tolist(), 'material_uv_m': recovered[-1].tolist(),
            'texels_per_surface_metre': pitch.tolist(), 'protected_region': item['protected_region']})
    recovered = np.asarray(recovered)
    material = source['materials']['survey-material-dial']
    maps = load(output / 'pattern-inputs.json')['textures']
    samples = sample_material(recovered, maps, root)
    original = np.asarray([item['uv_m'] for item in probe['points']])
    sample_errors = {key: float(np.abs(value - np.asarray(probe['samples'][key])).max()) for key, value in samples.items()}
    relative = [float(np.abs(np.asarray(row['texels_per_surface_metre']) /
                    np.asarray(item['texels_per_surface_metre']) - 1).max())
                for row, item in zip(rows, probe['points']) if item['protected_region']]
    part = target(source)['geometry']
    checks = {'stable_domain_id': document['domain_id'] == probe['domain_id'],
        'all_retained_material_coordinates_match_exact_witness': max_uv_error <= LIMITS['material_uv_error_m'],
        'fixed_original_surface_samples_retained': float(np.abs(recovered - original).max()) <= LIMITS['material_uv_error_m'],
        'material_input_samples_retained': max(sample_errors.values()) <= LIMITS['material_sample_error_encoded'],
        'protected_original_region_density_retained': max(relative) <= LIMITS['protected_density_relative_error'],
        'pinned_material_maps_retained': material['textures'] == maps}
    result = {'schema': 'imaginery.surface-domain-original-region-measurement.v051', 'passed': all(checks.values()),
        'source_revision': source['revision'], 'mesh': mesh_ref(part), 'surface_domain': part['surface_domain'],
        'domain_id': document['domain_id'], 'checks': checks, 'history_depth': len(history),
        'maximum_material_uv_error_m': max_uv_error, 'material_sample_maximum_errors_encoded': sample_errors,
        'maximum_protected_region_density_relative_error': max(relative), 'probes': rows,
        'geometry_measurement': measure_surface_domain(root, part['surface_domain'], mesh_ref(part), entity_id=DIAL, part_id=part['id']),
        'scope': 'Source-coordinate correspondence, actual pinned material samples and physical density on protected original faces; rendered appearance is reviewed separately'}
    retain(output / (label + '-detail-measurement.json'), result)
    if not result['passed']:
        raise AssertionError(result['checks'])
    return result


def establish_probes(service, output, selected_faces):
    source, root = service.store.snapshot(), service.store.project_dir
    arrays = _read(target(source)['geometry'], root)
    domain = read_domain(source, root)
    uv = np.asarray(domain['uv_m'], dtype=np.float32)
    save_arrays(output / 'bound-dial.npz', arrays, domain=domain)
    top = np.flatnonzero(np.all(arrays['vertices'][arrays['faces'], 2] == arrays['vertices'][:, 2].max(), axis=1))
    points = []
    for index in top:
        corners = arrays['faces'][index]
        # Unequal weights keep these points off inserted centroid boundaries.
        position = np.array([.19, .34, .47]) @ uv[corners].astype(float)
        points.append({'source_face': int(index), 'barycentric': [.19, .34, .47], 'uv_m': position.tolist(),
            'texels_per_surface_metre': density(arrays['vertices'][corners], uv[corners]).tolist(),
            'protected_region': int(index) not in selected_faces})
    samples = sample_material([item['uv_m'] for item in points], source['materials']['survey-material-dial']['textures'], root)
    retain(output / 'material-probes.json', {'domain_id': domain['domain_id'], 'points': points,
        'samples': {name: value.tolist() for name, value in samples.items()},
        'scope': 'One interior material sample in every original top-face triangle, including the explicitly deformed region'})


def start(output, *, preview=False):
    output.mkdir(parents=True, exist_ok=False)
    spec = load(SPEC)
    retain(output / 'contract.json', {'schema': 'imaginery.surface-domain-native-qualification.v051',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'implementation_hash': implementation_hash(),
        'harness': file_record(__file__), 'consumer': file_record(ROOT / 'tools' / 'consume_asset_exports_v051.py'),
        'recipe': file_record(SPEC), 'recipe_inputs': [file_record(FONT_INPUTS / row['path'])
            for row in load(FONT_INPUTS / 'manifest.json')['files']] + [file_record(FONT_INPUTS / 'manifest.json')],
        'source_spec': spec, 'camera': CAMERA, 'settings': SETTINGS,
        'pattern': PATTERN, 'limits': LIMITS, 'development_preview_only': preview,
        'final_product_acceptance': False,
        'review_policy': 'Each producer advance requires an independently supplied review of actual retained images.',
        'scope': 'Bounded metric surface detail through atlas, local refinement, radial sculpt, added parts, compatible producer regeneration and actual static consumers.'})
    retain(output / 'consumer-camera.json', CAMERA)
    retain(output / 'consumer-settings.json', SETTINGS)
    service = StudioService(ProjectStore.create(output / 'project', 'Metric surface survey compass'))
    try:
        inputs = patterns(service.store.project_dir, output)
        for item in inputs['generation_inputs']:
            service.call('asset.register', {'path': str(Path(item['path']).relative_to(service.store.project_dir)),
                'kind': 'recipe_input', 'license': 'Retained DejaVu distribution notice: assets/generation-inputs/dejavu/COPYRIGHT.txt'})
        for texture in inputs['textures'].values():
            service.call('asset.register', {'path': texture['path'], 'kind': 'texture',
                'license': 'Original deterministic procedural material input authored by this repository'})
        service.call('environment.set', {'patch': {'type': 'constant', 'color': [.19, .23, .27], 'strength': .5}})
        state = service.call('authoring.produce', {'producer': 'procedural', 'producer_args': spec})['authoring']
        if not preview:
            state = capture(service, output, state, 'plain')
        state = edit(service, output, state, 'apply-metric-material', patches=[{'target': 'material:survey-material-dial',
            'patch': {'base_color': [1, 1, 1], 'textures': inputs['textures']}}])
        state = capture(service, output, state, 'detailed')
        if preview:
            return result(state, output / 'detailed.png', development_preview_only=True)
        plain = compare_films(output / 'plain.exr', output / 'detailed.exr')
        plain['passed'] = plain['changed_pixels'] >= LIMITS['detail_minimum_changed_pixels']
        retain(output / 'plain-versus-detailed.json', plain)
        if not plain['passed']:
            raise AssertionError('The declared metric finish did not produce a visible native change')
        part = target(service.store.snapshot())['geometry']
        original = _read(part, service.store.project_dir)
        top = np.flatnonzero(np.all(original['vertices'][original['faces'], 2] == original['vertices'][:, 2].max(), axis=1))
        centers = original['vertices'][original['faces'][top]].mean(axis=1)
        selected = top[np.linalg.norm(centers[:, :2] - [.035, -.03], axis=1) < .014].astype(int).tolist()
        if not selected:
            raise AssertionError('The declared sculpt region contains no original top faces')
        state = edit(service, output, state, 'bind-metric-domain', surface_domains=[{
            'entity_id': DIAL, 'part_id': part['id'], 'expected_mesh_sha256': original['sha256'],
            'uv_units': 'metres', 'metre_scale': [1, 1]}])
        bound_part = target(service.store.snapshot())['geometry']
        bound_domain = read_domain(service.store.snapshot(), service.store.project_dir)
        binding = {'source_ply_bytes_unchanged': bound_part['artifact_sha256'] == original['sha256'],
                   'material_coordinates_unchanged': bool(np.array_equal(np.asarray(bound_domain['uv_m'], dtype=np.float32), original['uv']))}
        retain(output / 'binding-checks.json', {'passed': all(binding.values()), 'checks': binding})
        if not all(binding.values()):
            raise AssertionError(binding)
        establish_probes(service, output, selected)
        state = edit(service, output, state, 'build-presentation-atlas', uv_atlas=[{
            'entity_id': DIAL, 'part_id': bound_part['id'], 'expected_mesh_sha256': original['sha256'], 'padding': .01}])
        state = capture(service, output, state, 'atlas')
        atlas = compare_films(output / 'detailed.exr', output / 'atlas.exr')
        atlas['passed'] = (atlas['mean_absolute_error'] <= LIMITS['atlas_raw_mean_absolute_error'] and
                           atlas['maximum_absolute_error'] <= LIMITS['atlas_raw_maximum_absolute_error'])
        retain(output / 'atlas-native-comparison.json', atlas)
        measure_detail(service, output, 'atlas')
        if not atlas['passed']:
            raise AssertionError('Presentation atlas changed the fixed-view material image beyond its declared tolerance')
        source = service.store.snapshot(); part = target(source)['geometry']
        before = _read(part, service.store.project_dir)
        _, ancestry, _ = domain_chain(source, service.store.project_dir, dict(np.load(output / 'bound-dial.npz')))
        atlas_faces = np.flatnonzero(np.isin(ancestry, selected)).astype(int).tolist()
        state = edit(service, output, state, 'refine-dial-region', topology_refinements=[{
            'entity_id': DIAL, 'part_id': part['id'], 'expected_mesh_sha256': before['sha256'],
            'face_indices': atlas_faces, 'max_surface_error_m': LIMITS['surface_error_m']}])
        refined_part = target(service.store.snapshot())['geometry']
        refined = _read(refined_part, service.store.project_dir)
        state = edit(service, output, state, 'sculpt-dial-region', geometry_brushes=[{
            'entity_id': DIAL, 'part_id': refined_part['id'], 'expected_mesh_sha256': refined['sha256'],
            'space': 'entity_local', 'center_m': [.035, -.03, .0285], 'radius_m': .014,
            'displacement_m': [0, 0, .0015], 'falloff': 'smoothstep',
            'protected_vertex_indices': list(range(len(before['vertices'])))}])
        sculpted = _read(target(service.store.snapshot())['geometry'], service.store.project_dir)
        maximum = float(np.linalg.norm(sculpted['vertices'] - refined['vertices'], axis=1).max())
        if maximum < LIMITS['sculpt_minimum_displacement_m']:
            raise AssertionError('Radial sculpt did not create its declared geometric displacement')
        retain(output / 'sculpt-selection.json', {'original_faces': selected, 'atlas_faces': atlas_faces,
            'original_vertex_count_after_atlas': len(before['vertices']),
            'inserted_vertex_indices': list(range(len(before['vertices']), len(refined['vertices']))),
            'maximum_displacement_m': maximum, 'brush_extent_m': .014})
        state = capture(service, output, state, 'sculpted')
        sculpt = compare_films(output / 'atlas.exr', output / 'sculpted.exr')
        sculpt['passed'] = sculpt['changed_pixels'] >= LIMITS['sculpt_minimum_changed_pixels']
        retain(output / 'sculpt-native-comparison.json', sculpt)
        measure_detail(service, output, 'sculpted')
        if not sculpt['passed']:
            raise AssertionError('Actual radial sculpt did not create the declared visible native change')
        return result(state, output / 'sculpted.png', needs_actual_stage_review=True)
    finally:
        service.manager.close()


def verify_regeneration(service, output, label):
    before = dict(np.load(output / 'regeneration-before.npz'))
    source, root = service.store.snapshot(), service.store.project_dir
    entity = target(source)
    actual = _read(entity['geometry'], root)
    baseline = entity['params']['asset_authoring']['baseline_geometry']
    old = load(output / 'regeneration-before-source.json')
    _, ancestry, _ = domain_chain(source, root, dict(np.load(output / 'bound-dial.npz')))
    original_top = [item['source_face'] for item in load(output / 'material-probes.json')['points']]
    top_vertices = np.unique(actual['faces'][np.isin(ancestry, original_top)])
    checks = {'producer_baseline_changed': baseline['artifact_sha256'] != target(old)['params']['asset_authoring']['baseline_geometry']['artifact_sha256'],
        'sculpted_original_top_positions_retained': bool(np.array_equal(actual['vertices'][top_vertices], before['vertices'][top_vertices])),
        'material_coordinates_retained': bool(np.array_equal(np.asarray(read_domain(source, root)['uv_m'], dtype=np.float32), before['material_uv_m'])),
        'other_authored_parts_unchanged': [row for row in source['entities'] if row['id'] != DIAL] == [row for row in old['entities'] if row['id'] != DIAL]}
    value = {'passed': all(checks.values()), 'checks': checks,
        'parameter_change': 'Lower the dial underside by 1 mm; keep the top face, its sculpt and its physical material scale fixed',
        'retained_top_vertex_count': len(top_vertices), 'new_baseline': baseline}
    retain(output / (label + '-regeneration-checks.json'), value)
    if not value['passed']:
        raise AssertionError(checks)


def result(state, image=None, **extra):
    return {'status': state['status'], 'stage': state['stage'], 'producer_complete': state['producer_complete'],
        'source_revision': state['base_revision'], 'checkpoint_id': state['checkpoint_id'],
        'observation_id': state.get('observation', {}).get('id'), 'image': str(image) if image else state.get('image_path'), **extra}


def assert_basis(output):
    contract = load(output / 'contract.json')
    if contract.get('development_preview_only'):
        raise ValueError('Preserve the development preview and start a fresh frozen qualification')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Application basis changed; preserve this attempt and start a new qualification')
    for key in ('harness', 'consumer', 'recipe'):
        if file_sha256(contract[key]['path']) != contract[key]['sha256']:
            raise ValueError('Qualification ' + key + ' changed after its input contract was declared')
    for item in contract['recipe_inputs']:
        if file_sha256(item['path']) != item['sha256']:
            raise ValueError('A pinned recipe font/license input changed after contract declaration')


def execute(output, phase, review=None):
    assert_basis(output)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        if phase == 'review-advance':
            value = load(review)
            if set(value) != {'reviewer', 'notes', 'observation_ids'} or not value['reviewer'] or not value['notes']:
                raise ValueError('Supply an actual identified image review with exact current observation IDs')
            label = 'advanced-' + Path(review).stem
            request = identity(state, 'review-' + Path(review).stem, decision='advance', **value)
            retain(output / (label + '-review-request.json'), request)
            reviewed = service.call('authoring.review', request)
            state = service.call('authoring.advance', identity(reviewed, 'advance-' + Path(review).stem))
            retain(output / (label + '-advance-result.json'), state)
            state = capture(service, output, state, label)
            measure_detail(service, output, label)
            if (output / 'regeneration-before.npz').is_file():
                verify_regeneration(service, output, label)
        elif phase == 'regenerate':
            if not state['producer_complete']:
                raise ValueError('Add all declared instrument parts before compatible regeneration')
            source = service.store.snapshot(); entity = target(source)
            save_arrays(output / 'regeneration-before.npz', _read(entity['geometry'], service.store.project_dir),
                        domain=read_domain(source, service.store.project_dir))
            retain(output / 'regeneration-before-source.json', source)
            shape = copy.deepcopy(entity['params']['asset_authoring']['shape'])
            shape['profile_m'][0][1] -= .001
            state = edit(service, output, state, 'change-dial-thickness', patches=[{'target': 'entity:' + DIAL,
                'patch': {'params': {'asset_authoring': {'shape': shape}}}}])
            state = capture(service, output, state, 'regeneration-request')
        elif phase == 'reopen-export':
            if not state['producer_complete'] or not (output / 'regeneration-before.npz').is_file():
                raise ValueError('Finish actual producer regeneration before fresh-process export')
            verify_regeneration(service, output, 'reopened-final')
            measure_detail(service, output, 'reopened-final')
            state = capture(service, output, state, 'reopened-final')
            source = service.store.snapshot()
            retain(output / 'final-source.json', source)
            exported = service.call('export.glb', {'path': str(output / 'surface-survey-compass.glb'), 'candidate_only': True})
            retain(output / 'export-result.json', exported)
            bundled = service.call('project.bundle', {'path': str(output / 'surface-survey-compass.imaginery.zip'), 'candidate_only': True})
            retain(output / 'bundle-result.json', bundled)
            if service.store.snapshot() != source:
                raise AssertionError('Consumer export changed authoritative authored source')
        else:
            raise ValueError(phase)
        save_state(output, state)
        return result(state)
    finally:
        service.manager.close()


def validate_relocated(output, project):
    assert_basis(output)
    service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot()
        document = read_domain(source, project)
        original = load(output / 'reopened-final-domain.json')
        measured = measure_detail(service, output, 'relocated')
        value = {'passed': measured['passed'] and document['domain_id'] == original['domain_id'],
            'project': str(project), 'domain_id': document['domain_id'], 'generation': document['generation'],
            'mesh': mesh_ref(target(source)['geometry']), 'implementation_hash': implementation_hash(),
            'scope': 'Relocated authored source and retained material correspondence; the separate consumer performs the fresh native render'}
        retain(output / 'relocated-surface-domain.json', value)
        if not value['passed']:
            raise AssertionError('Portable project did not retain its original material domain')
        return value
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['preview', 'start', 'review-advance', 'regenerate', 'reopen-export', 'validate-relocated'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--review', type=Path)
    parser.add_argument('--project', type=Path)
    args = parser.parse_args()
    if args.phase == 'review-advance' and not args.review or args.phase == 'validate-relocated' and not args.project:
        parser.error('This phase requires its --review or --project argument')
    output = args.output.resolve()
    try:
        value = (start(output, preview=args.phase == 'preview') if args.phase in ('preview', 'start') else validate_relocated(output, args.project.resolve())
                 if args.phase == 'validate-relocated' else execute(output, args.phase, args.review))
        atomic_json(output / ('phase-' + args.phase + '-last.json'), value)
        print(json.dumps(value, ensure_ascii=False))
    except Exception as exc:
        if output.is_dir():
            atomic_json(output / ('failure-' + args.phase + '.json'), {'phase': args.phase,
                'type': type(exc).__name__, 'detail': str(exc), 'implementation_hash': implementation_hash()})
        raise


if __name__ == '__main__':
    main()

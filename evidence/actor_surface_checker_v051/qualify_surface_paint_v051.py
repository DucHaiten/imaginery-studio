"""Qualify owned metric strokes on the retained survey compass.

The seed is an exact verified portable scene. A new, explicitly owned session
edits that scene; this tool never claims relocation of its old live session.
Image reviews are supplied by an actual observer at each producer boundary.
The material checker independently evaluates the documented stroke equation
from authored maps and strokes, then decodes compiled and embedded GLB images.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np
from PIL import Image

from imaginery.authoring_geometry import _read
from imaginery.provenance import DependencyClosure, file_sha256, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest


ROOT = Path(__file__).resolve().parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools' / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


domain = module('surface_paint_domain_harness', 'qualify_surface_domain_v051.py')
consumer = module('surface_paint_geometry_consumer', 'consume_asset_exports_v051.py')
load, retain, record = domain.load, domain.retain, domain.file_record
DIAL, MATERIAL = domain.DIAL, 'survey-material-dial'
CAMERA, SETTINGS = domain.CAMERA, domain.SETTINGS
STROKE = {'stroke_id': 'oxide-wear',
          'uv_path_m': [[-.046, -.012], [-.038, -.021], [-.030, -.030]],
          'radius_m': .0024, 'opacity': .86, 'falloff': 'smoothstep',
          'base_color': [.30, .075, .025], 'roughness': .88}
TRANSIENT = {'stroke_id': 'temporary-inspection-mark', 'uv_path_m': [[.028, .026], [.035, .024]],
             'radius_m': .0015, 'opacity': .65, 'falloff': 'smoothstep',
             'base_color': [.02, .22, .30], 'roughness': .18}
PROBES = [[-.046, -.012], [-.038, -.021], [-.030, -.030],
          [0, -.018], [0, -.024], [0, .044], [.044, 0], [0, -.044], [-.044, 0], [.061, .020]]
LIMITS = {'compiled_channel_maximum_error': .0045,
          'glb_linear_base_maximum_error': .009,
          'glb_linear_roughness_maximum_error': .0045,
          'raw_exact_mean_error': .00002, 'raw_exact_maximum_error': .003,
          'paint_minimum_changed_pixels': 30, 'roughness_minimum_changed_pixels': 5}


def to_linear(value):
    value = np.asarray(value, dtype=np.float64)
    return np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4)


def to_srgb(value):
    value = np.clip(value, 0, 1)
    return np.where(value <= .0031308, 12.92 * value, 1.055 * value ** (1 / 2.4) - .055)


def material_part(source):
    entity = domain.target(source)
    part = entity['geometry']
    if part.get('parts'):
        raise ValueError('Compass qualification requires its declared single dial part')
    return entity, part, source['materials'][entity['material']]


def strokes_of(source):
    entity, part, _ = material_part(source)
    bindings = entity.get('params', {}).get('surface_paint', {}).get('parts', [])
    found = [row for row in bindings if row['part_id'] == part.get('id')]
    return copy.deepcopy(found[0]['strokes']) if found else []


def texture_spec(material, channel):
    spec = material.get('textures', {}).get(channel)
    if not isinstance(spec, dict) or not spec.get('path'):
        raise ValueError('This native compass qualification needs an authored ' + channel + ' map')
    if spec.get('uv_rotation', 0):
        raise ValueError('This bounded material consumer does not qualify rotated texture transforms')
    return spec


def stroke_weight(uv, stroke):
    """Independent Euclidean distance to an ordered metric polyline."""
    path = np.asarray(stroke['uv_path_m'], dtype=np.float64)
    points = np.asarray(uv, dtype=np.float64)
    distance = np.full(points.shape[:-1], np.inf)
    pairs = zip(path[:-1], path[1:]) if len(path) > 1 else [(path[0], path[0])]
    for a, b in pairs:
        edge = b - a
        denominator = float(edge @ edge)
        t = np.zeros(points.shape[:-1]) if denominator == 0 else np.clip(((points - a) * edge).sum(axis=-1) / denominator, 0, 1)
        nearest = a + t[..., None] * edge
        distance = np.minimum(distance, np.linalg.norm(points - nearest, axis=-1))
    amount = np.clip(1 - distance / stroke['radius_m'], 0, 1)
    return float(stroke.get('opacity', 1)) * amount * amount * (3 - 2 * amount)


def original_pixels(root, material, channel):
    spec = texture_spec(material, channel)
    path = Path(root) / spec['path']
    if spec.get('sha256') and file_sha256(path) != spec['sha256']:
        raise ValueError('Original authored texture bytes changed')
    image = np.asarray(Image.open(path).convert('RGB'), dtype=np.float64) / 255
    if channel == 'roughness':
        image = image[..., 0]
    elif str(spec.get('color_space', 'sRGB')).lower() == 'srgb':
        image = to_linear(image)
    return image


def expected_channel(root, material, strokes, channel):
    """Evaluate from original maps, without calling Studio's paint compiler."""
    spec = texture_spec(material, channel)
    before = original_pixels(root, material, channel)
    image = before.copy()
    height, width = image.shape[:2]
    scale = np.asarray(spec.get('uv_scale', material.get('texture_scale', [1, 1])), dtype=np.float64)
    offset = np.asarray(spec.get('uv_offset', material.get('texture_offset', [0, 0])), dtype=np.float64)
    if scale.shape != (2,) or np.any(scale == 0):
        raise ValueError('The independently checked transform must be invertible')
    affected = np.zeros((height, width), dtype=bool)
    for start in range(0, height, 128):
        stop = min(start + 128, height)
        u, v = np.meshgrid((np.arange(width) + .5) / width, (np.arange(start, stop) + .5) / height)
        uv = (np.stack((u, v), axis=-1) - offset) / scale
        for stroke in strokes:
            if channel not in stroke:
                continue
            weight = stroke_weight(uv, stroke)
            affected[start:stop] |= weight > 0
            expanded = weight[..., None] if channel == 'base_color' else weight
            image[start:stop] = image[start:stop] * (1 - expanded) + np.asarray(stroke[channel]) * expanded
    return {'linear': image, 'original': before, 'affected': affected,
            'spec': copy.deepcopy(spec), 'width': width, 'height': height}


def spec_transform(spec, material):
    return {'scale': list(spec.get('uv_scale', material.get('texture_scale', [1, 1]))),
            'offset': list(spec.get('uv_offset', material.get('texture_offset', [0, 0]))),
            'rotation': 0.0}


def spec_sampling(spec):
    return {'wrap': spec.get('wrap', 'repeat'), 'filter': spec.get('filter', 'bilinear')}


def verify_compiled_material(authored, snapshot, root):
    """Compare all painted texels to authored inputs and independent masks."""
    _, _, original = material_part(authored)
    _, _, compiled = material_part(snapshot)
    strokes = strokes_of(authored)
    checks, channels = {}, {}
    for channel in ('base_color', 'roughness'):
        expected = expected_channel(root, original, strokes, channel)
        actual = original_pixels(root, compiled, channel)
        checks[channel + '_dimensions'] = actual.shape == expected['linear'].shape
        error = float(np.abs(actual - expected['linear']).max()) if checks[channel + '_dimensions'] else None
        checks[channel + '_authored_stroke_equation'] = error is not None and error <= LIMITS['compiled_channel_maximum_error']
        checks[channel + '_transform'] = spec_transform(texture_spec(compiled, channel), compiled) == spec_transform(expected['spec'], original)
        checks[channel + '_sampling'] = spec_sampling(texture_spec(compiled, channel)) == spec_sampling(expected['spec'])
        unaffected = ~expected['affected']
        checks[channel + '_outside_mask_retained'] = bool(np.array_equal(actual[unaffected], expected['original'][unaffected])) if checks[channel + '_dimensions'] else False
        checks[channel + '_factor_retained'] = compiled.get('texture_factors', {}).get(channel) == original.get('texture_factors', {}).get(channel)
        channels[channel] = {'maximum_linear_error': error, 'affected_texels': int(expected['affected'].sum()),
            'unaffected_texels': int(unaffected.sum()), 'source': record(Path(root) / expected['spec']['path']),
            'compiled': record(Path(root) / texture_spec(compiled, channel)['path'])}
    normal_before, normal_after = texture_spec(original, 'normal'), texture_spec(compiled, 'normal')
    checks['original_normal_bytes'] = file_sha256(Path(root) / normal_before['path']) == file_sha256(Path(root) / normal_after['path'])
    checks['original_normal_transform'] = spec_transform(normal_before, original) == spec_transform(normal_after, compiled)
    checks['original_normal_sampling'] = spec_sampling(normal_before) == spec_sampling(normal_after)
    return {'passed': all(checks.values()), 'checks': checks, 'channels': channels,
            'compiled_material_id': compiled['id'], 'stroke_ids': [row['stroke_id'] for row in strokes],
            'source_material_id': original['id'], 'scope': 'Original metric map grid, ordered base-color/roughness stroke equation, factors and retained normal map'}


def image_from_gltf(gltf, info):
    texture = gltf.textures[info.index]
    image = gltf.images[texture.source]
    if image.uri is not None or image.bufferView is None:
        raise ValueError('Independent consumer requires embedded GLB images')
    view = gltf.bufferViews[image.bufferView]
    payload = gltf.binary_blob()[view.byteOffset or 0:(view.byteOffset or 0) + view.byteLength]
    return np.asarray(Image.open(io.BytesIO(payload)).convert('RGB'), dtype=np.float64) / 255, payload


def gltf_sampling_checks(gltf, info, expected_spec):
    """Decode the sampling contract independently of the exporter's builder.

    Correct image pixels are insufficient if a consumer is directed to another
    coordinate set, repeats an edge, or uses a different texel filter. Require
    explicit filtering because glTF leaves an omitted filter to the consumer.
    This checks the texel-filter family; it does not claim mip-level or renderer
    appearance equivalence.
    """
    texture = gltf.textures[info.index]
    sampler = gltf.samplers[texture.sampler] if texture.sampler is not None else None
    transform = (info.extensions or {}).get('KHR_texture_transform', {})
    coordinate_set = transform.get('texCoord', info.texCoord if info.texCoord is not None else 0)
    expected = spec_sampling(expected_spec)
    wrap = {'repeat': 10497, 'clamp': 33071, 'mirror': 33648}[expected['wrap']]
    nearest = expected['filter'] == 'nearest'
    minification = (9728, 9984, 9986) if nearest else (9729, 9985, 9987)
    observed = {'coordinate_set': coordinate_set,
                'wrap_s': sampler.wrapS if sampler is not None else 10497,
                'wrap_t': sampler.wrapT if sampler is not None else 10497,
                'mag_filter': sampler.magFilter if sampler is not None else None,
                'min_filter': sampler.minFilter if sampler is not None else None}
    checks = {'coordinate_set': coordinate_set == 0,
              'sampler': observed['wrap_s'] == wrap and observed['wrap_t'] == wrap
                         and observed['mag_filter'] == (9728 if nearest else 9729)
                         and observed['min_filter'] in minification,
              'transform_extension_declared': not transform or 'KHR_texture_transform' in gltf.extensionsUsed}
    return checks, observed


def bilinear(image, uv, transform):
    points = np.asarray(uv) * transform['scale'] + transform['offset']
    xy = np.clip(points * [image.shape[1], image.shape[0]] - .5, 0, [image.shape[1] - 1, image.shape[0] - 1])
    low = np.floor(xy).astype(int)
    high = np.minimum(low + 1, [image.shape[1] - 1, image.shape[0] - 1])
    weight = xy - low
    if image.ndim == 3:
        weight = weight[..., None]
    x, y = weight[:, 0], weight[:, 1]
    a = image[low[:, 1], low[:, 0]] * (1 - x) + image[low[:, 1], high[:, 0]] * x
    b = image[high[:, 1], low[:, 0]] * (1 - x) + image[high[:, 1], high[:, 0]] * x
    return a * (1 - y) + b * y


def verify_glb_material(authored, snapshot, root, path):
    from pygltflib import GLTF2
    from imaginery.meshes import active_geometry_parts, effective_material_id
    gltf = GLTF2().load(str(path))
    entity, part, original = material_part(authored)
    compiled_entity, compiled_part, compiled = material_part(snapshot)
    owner = (entity['id'], part.get('id'))
    primitives = [(mi, pi, primitive) for mi, mesh in enumerate(gltf.meshes)
                  for pi, primitive in enumerate(mesh.primitives)]
    def binding(primitive):
        extra = primitive.extras or {}
        return extra.get('source_entity_id'), extra.get('source_part_id')
    selected = [row for row in primitives if binding(row[2]) == owner]
    if len(selected) != 1:
        raise ValueError('GLB must retain exactly one primitive for the declared dial entity/part owner')
    mesh_index, primitive_index, primitive = selected[0]
    index = primitive.material
    if type(index) is not int or not 0 <= index < len(gltf.materials):
        raise ValueError('GLB dial primitive has no valid material assignment')
    material = gltf.materials[index]
    material_id = (material.extras or {}).get('imaginery_material_id')
    expected_assignments = {(row['id'], item.get('id')): effective_material_id(row, item)
                            for row in snapshot['entities'] for item in active_geometry_parts(row)}
    unselected = []
    for _, _, other in primitives:
        if other is primitive:
            continue
        other_index = other.material
        observed = ((gltf.materials[other_index].extras or {}).get('imaginery_material_id')
                    if type(other_index) is int and 0 <= other_index < len(gltf.materials) else None)
        other_owner = binding(other)
        wanted = expected_assignments.get(other_owner)
        unselected.append({'source_entity_id': other_owner[0], 'source_part_id': other_owner[1],
            'material_index': other_index, 'expected_material_id': wanted, 'observed_material_id': observed,
            'passed': wanted is not None and observed == wanted and other_index != index})
    # Export freezes dependencies into a fresh job directory before compiling.
    # That changes a content-addressed paint cache ID, but not its stable mesh
    # owner or its independently decoded authored-map equation. Resolve through
    # the actual primitive, and prove the private material is isolated there.
    checks = {'dial_compiled_owner': (compiled_entity['id'], compiled_part.get('id')) == owner,
              'dial_material_is_derived': isinstance(material_id, str) and material_id not in authored['materials'],
              'dial_material_identity_unique': sum((row.extras or {}).get('imaginery_material_id') == material_id
                                                   for row in gltf.materials) == 1,
              'dial_material_isolated': sum(row[2].material == index for row in primitives) == 1,
              'primitive_owner_bindings_unique': len({binding(row[2]) for row in primitives}) == len(primitives),
              'unselected_material_assignments_exact': all(row['passed'] for row in unselected)}
    assignment = {'source_entity_id': owner[0], 'source_part_id': owner[1], 'mesh_index': mesh_index,
                  'primitive_index': primitive_index, 'material_index': index,
                  'source_material_id': original['id'], 'local_compiled_material_id': compiled['id'],
                  'exported_material_id': material_id, 'unselected': unselected}
    pbr = material.pbrMetallicRoughness
    if pbr is None or pbr.baseColorTexture is None or pbr.metallicRoughnessTexture is None or material.normalTexture is None:
        raise ValueError('GLB dial material is missing its required painted channels or retained normal map')
    channels = {}
    for channel, info, slot, factor in (
            ('base_color', pbr.baseColorTexture, None, np.asarray(pbr.baseColorFactor[:3])),
            ('roughness', pbr.metallicRoughnessTexture, 1, pbr.roughnessFactor)):
        expected = expected_channel(root, original, strokes_of(authored), channel)
        sampling_checks, sampling = gltf_sampling_checks(gltf, info, expected['spec'])
        checks.update({channel + '_' + key: value for key, value in sampling_checks.items()})
        pixels, payload = image_from_gltf(gltf, info)
        actual = to_linear(pixels) * factor if slot is None else pixels[..., slot] * factor
        extension = (info.extensions or {}).get('KHR_texture_transform', {})
        transform = {key: extension.get(key, default) for key, default in
                     (('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.0))}
        wanted_transform = spec_transform(expected['spec'], original)
        checks[channel + '_transform'] = transform == wanted_transform
        checks[channel + '_dimensions'] = actual.shape == expected['linear'].shape
        wanted = np.clip(expected['linear'] * np.asarray(original.get('texture_factors', {}).get(channel, 1)), .001 if channel == 'roughness' else 0, 1)
        error = float(np.abs(actual - wanted).max()) if checks[channel + '_dimensions'] else None
        checks[channel + '_independent_texels'] = error is not None and error <= LIMITS['glb_linear_' + ('base' if channel == 'base_color' else 'roughness') + '_maximum_error']
        samples = bilinear(actual, PROBES, transform)
        expected_samples = bilinear(wanted, PROBES, wanted_transform)
        channels[channel] = {'maximum_linear_error': error, 'embedded_image_sha256': hashlib.sha256(payload).hexdigest(),
                             'transform': transform, 'sampling': sampling,
                             'samples': samples.tolist(), 'expected_samples': expected_samples.tolist(),
                             'sample_maximum_error': float(np.abs(samples - expected_samples).max())}
    normal, _ = image_from_gltf(gltf, material.normalTexture)
    source_normal = np.asarray(Image.open(Path(root) / texture_spec(original, 'normal')['path']).convert('RGB'), dtype=np.float64) / 255
    checks['retained_normal_texels'] = bool(np.array_equal(normal, source_normal))
    extension = (material.normalTexture.extensions or {}).get('KHR_texture_transform', {})
    normal_transform = {key: extension.get(key, default) for key, default in
                        (('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.0))}
    checks['retained_normal_transform'] = normal_transform == spec_transform(texture_spec(original, 'normal'), original)
    normal_checks, _ = gltf_sampling_checks(gltf, material.normalTexture, texture_spec(original, 'normal'))
    checks.update({'retained_normal_' + key: value for key, value in normal_checks.items()})
    checks['retained_normal_scale'] = material.normalTexture.scale in (None, 1)
    return {'passed': all(checks.values()), 'checks': checks, 'channels': channels, 'assignment': assignment,
            'probe_coordinates_m': PROBES, 'artifact': record(path),
            'scope': 'Stable entity/part material assignment and isolation, independent embedded image decoding, original authored map equation and metric transforms; no cross-renderer appearance equivalence claim'}


def compare_painted_glb(authored, snapshot, root, path):
    """Prove one derived material's equivalence before the generic comparison.

    The generic consumer keeps its strict material-ID rule. Only the expected
    dial binding is projected, in a deep copy, after independently verifying
    the actual GLB owner's channels, sampling and assignment isolation.
    """
    original = digest(snapshot)
    material = verify_glb_material(authored, snapshot, root, path)
    if not material['passed']:
        raise ValueError('Independent painted material proof failed; no geometry ID projection is admitted')
    assignment = material['assignment']
    projected = copy.deepcopy(snapshot)
    entity, part, expected_material = material_part(projected)
    if ((entity['id'], part.get('id')) != (assignment['source_entity_id'], assignment['source_part_id']) or
            expected_material['id'] != assignment['local_compiled_material_id']):
        raise ValueError('Derived material projection does not match its proved owner')
    entity['material'] = assignment['exported_material_id']
    projection = {'schema': 'imaginery.proved-material-owner-projection.v051',
        'owner': {'entity_id': entity['id'], 'part_id': part.get('id')},
        'expected_material_id': expected_material['id'], 'exported_material_id': entity['material'],
        'changed_pointer': '/entities/' + entity['id'] + '/material',
        'expected_snapshot_sha256': original, 'projected_snapshot_sha256': digest(projected),
        'material_proof_sha256': digest(material), 'artifact': copy.deepcopy(material['artifact']),
        'unselected_aliases': [], 'source_published': False,
        'scope': 'One expected geometry-consumer binding only; no source material or generic consumer changes'}
    geometry = consumer.compare_glb(projected, root, path)
    if digest(snapshot) != original:
        raise AssertionError('Expected source changed during private material projection')
    projection['expected_source_unchanged'] = True
    return {'material': material, 'geometry': geometry, 'projection': projection}


def verified_record(value, root):
    """Resolve an existing receipt's exact bytes inside its retained attempt."""
    path = (Path(root) / value['path']).resolve()
    if not path.is_relative_to(Path(root).resolve()) or not path.is_file():
        raise ValueError('Retained parent record points outside or is unavailable')
    actual = record(path)
    if actual['sha256'] != value.get('sha256') or ('bytes' in value and actual['bytes'] != value['bytes']):
        raise ValueError('Retained parent record differs from its declared bytes')
    return actual


def verified_parent(parent, expected_implementation):
    """Bind a consumer-only run to actual native, review and candidate bytes.

    No service is opened on the parent. Its source, observations and numerical
    invariants are checked against their referenced files before F is created.
    The parent checker remains a historical input, not the current checker.
    """
    parent = Path(parent).resolve();root = parent / 'project'
    contract = load(parent / 'contract.json')
    if implementation_hash() != expected_implementation or contract['implementation_hash'] != expected_implementation:
        raise ValueError('Consumer parent application differs from the frozen implementation')
    for key, value in (('settings', SETTINGS), ('camera', CAMERA), ('stroke', STROKE), ('limits', LIMITS)):
        if contract.get(key) != value:
            raise ValueError('Consumer parent changed its declared native contract: ' + key)
    historical_harness = None
    for row in contract['tools']:
        path = Path(row['path'])
        if path.name == Path(__file__).name:
            historical_harness = record(parent / 'failed-qualification-harness.py')
            actual = historical_harness
        else:
            actual = record(path)
        if actual['sha256'] != row['sha256'] or actual['bytes'] != row['bytes']:
            raise ValueError('Consumer parent tool basis is unavailable or changed')
    if historical_harness is None:
        raise ValueError('Consumer parent lacks its historical qualification checker')
    source = load(parent / 'final-source.json');snapshot = load(parent / 'final-snapshot.json')
    state = load(parent / 'final.json');job = load(parent / 'final-job.json')
    basis = source_basis(source, root)
    if (not state['producer_complete'] or not state['current']['matches_checkpoint'] or
            state['current']['basis']['fingerprint'] != basis['fingerprint'] or
            job['basis']['fingerprint'] != basis['fingerprint'] or job['status'] != 'completed' or
            digest(source) != digest(load(root / 'project.json'))):
        raise ValueError('Consumer parent final source does not match its completed native checkpoint')
    directory = Path(job['output_dir']).resolve()
    if not directory.is_relative_to(root.resolve()) or state['job_id'] != job['id']:
        raise ValueError('Consumer parent final observation has a different native job owner')
    for name, filename in (('final.png', 'frame.png'), ('final-snapshot.json', 'snapshot.json')):
        expected = job['output_artifacts'][filename]
        verified_record({'path': str(directory / filename), 'sha256': expected}, parent)
        verified_record({'path': name, 'sha256': expected}, parent)
    observation = state['observations'][-1]
    if (observation['job_id'] != job['id'] or observation['checkpoint_id'] != state['checkpoint_id'] or
            observation['sha256'] != file_sha256(parent / 'final.png')):
        raise ValueError('Consumer parent observation does not identify its actual final image')
    raw = Path(job['result']['paths']['linear_exr']).resolve()
    if not raw.is_relative_to(directory) or file_sha256(raw) != file_sha256(parent / 'final.exr'):
        raise ValueError('Consumer parent final raw film differs from its native job')
    for name in ('native-material-review.json', 'native-continuation-review.json'):
        review = load(parent / name)
        acceptance = ('bounded_material_visual_acceptance' if name == 'native-material-review.json'
                      else 'bounded_continuation_visual_acceptance')
        if (review.get('implementation_hash') != expected_implementation or not review.get('reviewer') or
                review.get(acceptance) is not True or
                review.get('harness_sha256', historical_harness['sha256']) != historical_harness['sha256']):
            raise ValueError('Consumer parent review has a different application or checker basis')
        images = review.get('images', [review.get('image')])
        if not images or any(not isinstance(item, dict) for item in images):
            raise ValueError('Consumer parent review needs its actual image references')
        for image in images:
            verified_record(image, parent)
        if name == 'native-continuation-review.json' and images[0]['sha256'] != file_sha256(parent / 'final.png'):
            raise ValueError('Consumer parent final image differs from its continuation review')
    # Recompute the retained source invariants, rather than trusting passed flags.
    before = load(parent / 'before-regeneration-source.json')
    old = _read(domain.target(before)['geometry'], root);new = _read(domain.target(source)['geometry'], root)
    witness = dict(np.load(parent / 'before-regeneration-dial.npz'))
    if any(not np.array_equal(witness[key], old[key]) for key in ('vertices', 'faces', 'uv', 'normals')):
        raise ValueError('Consumer parent regeneration witness differs from its retained source mesh')
    top = np.flatnonzero(old['vertices'][:, 2] >= .0284)
    checks = source_invariants(before, source, root, geometry=False)
    checks.update(authored_strokes_exact=strokes_of(before) == strokes_of(source),
        dial_top_positions_exact=bool(np.array_equal(old['vertices'][top], new['vertices'][top])),
        producer_baseline_changed=domain.target(before)['params']['asset_authoring']['baseline_geometry']['artifact_sha256'] !=
            domain.target(source)['params']['asset_authoring']['baseline_geometry']['artifact_sha256'])
    retained = load(parent / 'regeneration-retention.json')
    if not all(checks.values()) or retained['checks'] != checks or retained['protected_top_vertices'] != len(top):
        raise ValueError('Consumer parent regeneration invariants do not match actual source')
    for name, threshold in (('paint-native-comparison.json', 'paint_minimum_changed_pixels'),
                            ('roughness-native-comparison.json', 'roughness_minimum_changed_pixels'),
                            ('restored-native-comparison.json', None)):
        comparison = load(parent / name)
        first, second = (verified_record(comparison[key], parent) for key in ('first', 'second'))
        measured = domain.compare_films(Path(first['path']), Path(second['path']))
        if threshold:
            valid = measured['changed_pixels'] >= LIMITS[threshold]
        else:
            valid = measured['mean_absolute_error'] <= LIMITS['raw_exact_mean_error'] and measured['maximum_absolute_error'] <= LIMITS['raw_exact_maximum_error']
        if not valid or any(measured[key] != comparison[key] for key in ('changed_pixels', 'mean_absolute_error', 'maximum_absolute_error')):
            raise ValueError('Consumer parent native comparison differs from its retained raw films')
    initial = load(parent / 'initial-source.json');restored = load(parent / 'restored-painted-source.json')
    topology = load(parent / 'topology-source.json')
    def same_maps(first_name, second_name):
        first, second = load(parent / first_name), load(parent / second_name)
        for channel in ('base_color', 'roughness'):
            a, b = (verified_record(item['channels'][channel]['compiled'], parent) for item in (first, second))
            if a['sha256'] != b['sha256']:
                return False
        return True
    stroke_checks = source_invariants(initial, restored, root)
    stroke_checks.update(remaining_stroke_is_exact=strokes_of(restored) == [STROKE],
        remove_restores_derived_images=same_maps('painted-compiled-material.json', 'temporary-removed-compiled-material.json'))
    topology_checks = source_invariants(restored, topology, root, geometry=False)
    topology_checks.update(stroke_stack_exact=strokes_of(restored) == strokes_of(topology),
        compiled_maps_exact=same_maps('painted-compiled-material.json', 'topology-compiled-material.json'))
    isolation_checks = compiled_isolation(load(parent / 'before-snapshot.json'), load(parent / 'painted-snapshot.json'), root)['checks']
    for name, measured in (('stroke-source-checks.json', stroke_checks), ('topology-retention.json', topology_checks),
                           ('compiled-isolation.json', isolation_checks)):
        if not all(measured.values()) or load(parent / name).get('checks') != measured:
            raise ValueError('Consumer parent native invariant differs from actual source: ' + name)
    material = verify_compiled_material(source, snapshot, root)
    if not material['passed']:
        raise ValueError('Consumer parent final native material does not reproduce the authored equation')
    exported, bundled = load(parent / 'export-result.json'), load(parent / 'bundle-result.json')
    glb = verified_record(exported['result'], parent);archive = verified_record(bundled, parent)
    if (exported['path'] != glb['path'] or exported['acceptance']['basis']['fingerprint'] != basis['fingerprint'] or
            bundled['input_basis']['fingerprint'] != basis['fingerprint']):
        raise ValueError('Consumer parent candidates belong to a different final source basis')
    # Pin all parent evidence/dependencies, including review references. Locks
    # and signing secrets are process-local and are not consumer inputs.
    inputs = [record(path) for path in sorted(parent.rglob('*')) if path.is_file()
              and not path.name.endswith('.lock') and path.name != 'receipt.key'
              and 'runtime' not in path.relative_to(parent).parts and '.locks' not in path.parts]
    return {'parent': str(parent), 'contract': contract, 'historical_harness': historical_harness,
            'source': source, 'snapshot': snapshot, 'basis': basis, 'native_material': material,
            'glb': glb, 'archive': archive, 'inputs': inputs,
            'checks': {'native_job_and_review_bytes': True, 'regeneration_source_and_witness': True,
                       'native_raw_comparisons': True, 'candidate_source_basis': True}}


def assert_basis(output):
    contract = load(output / 'contract.json')
    if implementation_hash() != contract['implementation_hash']:
        raise ValueError('Preserve this attempt: its implementation basis changed')
    for value in contract['tools']:
        if file_sha256(value['path']) != value['sha256']:
            raise ValueError('Preserve this attempt: a pinned qualification tool changed')
    if file_sha256(contract['seed']['path']) != contract['seed']['sha256']:
        raise ValueError('Seed portable bytes changed')


def current(service, output):
    return domain.current(service, output)


def stroke_request(source, op, stroke=None, stroke_id=None):
    _, part, _ = material_part(source)
    retained = part['surface_domain']
    # domain_id is an actual content identity in the immutable domain document.
    value = {'entity_id': DIAL, 'part_id': part.get('id'), 'domain_id': None,
             'expected_domain_sha256': retained['sha256'], 'op': op}
    if stroke is not None:
        value['stroke'] = copy.deepcopy(stroke)
    else:
        value['stroke_id'] = stroke_id
    return value


def operate(service, output, state, label, op, stroke=None, stroke_id=None, *, compound=False):
    source = service.store.snapshot()
    operation = stroke_request(source, op, stroke, stroke_id)
    operation['domain_id'] = domain.read_domain(source, service.store.project_dir)['domain_id']
    request = domain.identity(state, label, surface_strokes=[operation])
    if compound:
        request['observation'] = {'camera': CAMERA, 'settings': SETTINGS, 'timeout_seconds': 600}
    retain(output / (label + '-request.json'), request)
    begin = time.monotonic()
    result = service.call('authoring.step' if compound else 'authoring.edit', request)
    retain(output / (label + '-result.json'), result)
    retain(output / (label + '-timing.json'), {'elapsed_seconds': time.monotonic() - begin})
    domain.save_state(output, result)
    if compound:
        if not result.get('source_committed') or result.get('step', {}).get('phase') != 'observed':
            raise AssertionError('Owned compound stroke did not complete its actual observation')
        save_observation(service, output, label, result)
    return result


def save_observation(service, output, label, observed):
    job = service.manager.status(observed['job_id'])
    directory = Path(job['output_dir'])
    if job['status'] != 'completed' or not (directory / 'linear.exr').is_file():
        raise AssertionError('Native stroke observation did not produce a completed raw film')
    shutil.copy2(observed['image_path'], output / (label + '.png'))
    shutil.copy2(directory / 'linear.exr', output / (label + '.exr'))
    retain(output / (label + '-job.json'), job)
    retain(output / (label + '.json'), observed)
    retain(output / (label + '-source.json'), service.store.snapshot())
    retain(output / (label + '-snapshot.json'), load(directory / 'snapshot.json'))


def capture(service, output, state, label):
    request = domain.identity(state, 'observe-' + label, camera=CAMERA, settings=SETTINGS, timeout_seconds=600)
    retain(output / (label + '-observation-request.json'), request)
    start = time.monotonic()
    result = service.call('authoring.observe', request)
    save_observation(service, output, label, result)
    domain.save_state(output, result)
    retain(output / (label + '-timing.json'), {'elapsed_seconds': time.monotonic() - start})
    return result


def compile_check(service, output, label):
    before = service.store.snapshot()
    start = time.monotonic()
    snapshot = prepare_snapshot(copy.deepcopy(before), service.store.project_dir)
    proof = verify_compiled_material(before, snapshot, service.store.project_dir)
    proof['elapsed_seconds'] = time.monotonic() - start
    proof['source_unchanged'] = before == service.store.snapshot()
    proof['passed'] &= proof['source_unchanged']
    retain(output / (label + '-compiled-material.json'), proof)
    retain(output / (label + '-compiled-snapshot.json'), snapshot)
    if not proof['passed']:
        raise AssertionError(proof['checks'])
    return proof


def source_invariants(before, after, root, *, geometry=True):
    checks = {'source_materials_unchanged': before['materials'] == after['materials'],
              'other_entities_unchanged': [row for row in before['entities'] if row['id'] != DIAL] == [row for row in after['entities'] if row['id'] != DIAL]}
    if geometry:
        old, new = domain.target(before)['geometry'], domain.target(after)['geometry']
        checks['dial_geometry_reference_unchanged'] = old == new
        checks['dial_ply_bytes_unchanged'] = file_sha256(Path(root) / old['path']) == file_sha256(Path(root) / new['path'])
    return checks


def compiled_content_projection(value, root, parent_key=None):
    """Resolve declared dependency paths while retaining every other value.

    Each native observation uses its own frozen directory. Equal source data
    must compare by the bytes actually read, not by that directory's name.
    IDs, material assignments and arbitrary strings are never treated as paths.
    """
    from imaginery.provenance import PATH_KEYS, PATH_COLLECTIONS

    def reference(item):
        path = (Path(root) / item).resolve()
        return {'file_sha256': file_sha256(path)} if path.is_file() else item

    if isinstance(value, dict):
        return {key: (reference(item) if isinstance(item, str) and
                      (key in PATH_KEYS or parent_key in PATH_COLLECTIONS)
                      else compiled_content_projection(item, root, key))
                for key, item in value.items()}
    if isinstance(value, list):
        return [compiled_content_projection(item, root, parent_key) for item in value]
    if isinstance(value, str) and parent_key in PATH_COLLECTIONS:
        return reference(value)
    return value


def compiled_isolation(before, after, root=None):
    """Check the real compiler output for spillover beyond the selected dial."""
    if root is not None:
        before = compiled_content_projection(before, root)
        after = compiled_content_projection(after, root)
    old_entities = {row['id']: row for row in before['entities'] if row['id'] != DIAL}
    new_entities = {row['id']: row for row in after['entities'] if row['id'] != DIAL}
    old_materials = before['materials']
    checks = {'other_compiled_entities_exact': old_entities == new_entities,
              'existing_compiled_materials_exact': all(
                  key in after['materials'] and material == after['materials'][key]
                  for key, material in old_materials.items())}
    return {'passed': all(checks.values()), 'checks': checks,
            'unselected_entity_count': len(old_entities),
            'dependency_identity': 'SHA256 of actual declared dependency bytes' if root is not None else 'unrelocated values',
            'scope': 'Actual compiled source of every unselected entity and every existing material'}


def start(output, seed_receipt, expected_implementation):
    if implementation_hash() != expected_implementation:
        raise ValueError('The declared frozen implementation is not current')
    receipt = load(seed_receipt)
    seed = Path(receipt['path']).resolve()
    if file_sha256(seed) != receipt['sha256']:
        raise ValueError('The retained original compass bundle does not match its receipt')
    output.mkdir(parents=True, exist_ok=False)
    retain(output / 'contract.json', {'schema': 'imaginery.surface-paint-native-qualification.v051',
        'implementation_hash': expected_implementation, 'seed': record(seed), 'seed_receipt': record(seed_receipt),
        'tools': [record(__file__), record(domain.__file__), record(consumer.__file__)],
        'settings': SETTINGS, 'camera': CAMERA, 'stroke': STROKE, 'transient': TRANSIENT,
        'probes_m': PROBES, 'limits': LIMITS, 'final_product_acceptance': False,
        'active_authoring_session_relocation_claimed': False,
        'scope': 'Rigid metric strokes on one retained compass through native render, compatible topology, producer replay and static consumers'})
    archive = consumer.restore_archive(seed, output / 'project')
    retain(output / 'seed-restore.json', archive)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        source = service.store.snapshot()
        retain(output / 'initial-source.json', source)
        state = service.call('authoring.create', {'producer': 'manual', 'base_revision': source['revision'],
            'action_id': 'surface-paint-owner', 'owned_entity_ids': [row['id'] for row in source['entities']],
            'owned_light_ids': [row['id'] for row in source['lights']], 'editable_material_ids': list(source['materials'])})
        domain.save_state(output, state)
        state = capture(service, output, state, 'before')
        state = operate(service, output, state, 'painted', 'add', STROKE, compound=True)
        first = compile_check(service, output, 'painted')
        isolation = compiled_isolation(load(output / 'before-snapshot.json'), load(output / 'painted-snapshot.json'),
                                       service.store.project_dir)
        retain(output / 'compiled-isolation.json', isolation)
        if not isolation['passed']:
            raise AssertionError(isolation['checks'])
        state = operate(service, output, state, 'temporary-add', 'add', TRANSIENT)
        changed = copy.deepcopy(TRANSIENT); changed['radius_m'] = .0021; changed['base_color'] = [.5, .01, .02]
        state = operate(service, output, state, 'temporary-replace', 'replace', changed)
        state = operate(service, output, state, 'temporary-remove', 'remove', stroke_id=TRANSIENT['stroke_id'])
        removed = compile_check(service, output, 'temporary-removed')
        checks = source_invariants(source, service.store.snapshot(), service.store.project_dir)
        checks['remaining_stroke_is_exact'] = strokes_of(service.store.snapshot()) == [STROKE]
        checks['remove_restores_derived_images'] = all(first['channels'][key]['compiled']['sha256'] == removed['channels'][key]['compiled']['sha256'] for key in ('base_color', 'roughness'))
        retain(output / 'stroke-source-checks.json', {'passed': all(checks.values()), 'checks': checks})
        if not all(checks.values()):
            raise AssertionError(checks)
        comparison = domain.compare_films(output / 'before.exr', output / 'painted.exr')
        comparison['passed'] = comparison['changed_pixels'] >= LIMITS['paint_minimum_changed_pixels']
        retain(output / 'paint-native-comparison.json', comparison)
        if not comparison['passed']:
            raise AssertionError('Declared stroke did not produce the required native change')
        key = next(row for row in source['lights'] if row['id'] == 'survey-key')
        state = domain.edit(service, output, state, 'relight-key', patches=[{'target': 'light:' + key['id'],
            'patch': {'position': [-.15, -.22, .26], 'intensity': 4.5}}])
        state = capture(service, output, state, 'painted-relit')
        colour_only = copy.deepcopy(STROKE); del colour_only['roughness']
        state = operate(service, output, state, 'roughness-control', 'replace', colour_only)
        state = capture(service, output, state, 'colour-only-relit')
        comparison = domain.compare_films(output / 'colour-only-relit.exr', output / 'painted-relit.exr')
        comparison['passed'] = comparison['changed_pixels'] >= LIMITS['roughness_minimum_changed_pixels']
        comparison['intervention'] = 'Only authored stroke roughness toggled; identical colour, geometry, camera, changed-light source and sampling seed'
        retain(output / 'roughness-native-comparison.json', comparison)
        if not comparison['passed']:
            raise AssertionError('Stroke roughness did not produce its required isolated native response')
        state = operate(service, output, state, 'restore-roughness', 'replace', STROKE)
        state = domain.edit(service, output, state, 'restore-key', patches=[{'target': 'light:' + key['id'],
            'patch': {'position': key['position'], 'intensity': key['intensity']}}])
        state = capture(service, output, state, 'restored-painted')
        comparison = domain.compare_films(output / 'painted.exr', output / 'restored-painted.exr')
        comparison['passed'] = comparison['mean_absolute_error'] <= LIMITS['raw_exact_mean_error'] and comparison['maximum_absolute_error'] <= LIMITS['raw_exact_maximum_error']
        retain(output / 'restored-native-comparison.json', comparison)
        if not comparison['passed']:
            raise AssertionError('Removing transient edits and restoring the light did not reproduce the painted frame')
        return domain.result(state, output / 'restored-painted.png')
    finally:
        service.manager.close()


def continue_source(output, phase, review=None):
    assert_basis(output)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        if phase == 'topology':
            before = service.store.snapshot()
            part = domain.target(before)['geometry']
            state = domain.edit(service, output, state, 'second-presentation-atlas', uv_atlas=[{
                'entity_id': DIAL, 'part_id': part['id'], 'expected_mesh_sha256': part['artifact_sha256'], 'padding': .015}])
            source = service.store.snapshot(); part = domain.target(source)['geometry']
            arrays = _read(part, service.store.project_dir)
            uv = np.asarray(domain.read_domain(source, service.store.project_dir)['uv_m'])
            centers = uv[arrays['faces']].mean(axis=1)
            z = arrays['vertices'][arrays['faces'], 2].mean(axis=1)
            candidates = np.flatnonzero(z > .0284)
            chosen = candidates[np.argsort(np.linalg.norm(centers[candidates] - STROKE['uv_path_m'][1], axis=1))[:3]].tolist()
            state = domain.edit(service, output, state, 'refine-painted-region', topology_refinements=[{
                'entity_id': DIAL, 'part_id': part['id'], 'expected_mesh_sha256': part['artifact_sha256'],
                'face_indices': chosen, 'max_surface_error_m': .000001}])
            proof = compile_check(service, output, 'topology')
            first = load(output / 'painted-compiled-material.json')
            checks = source_invariants(before, service.store.snapshot(), service.store.project_dir, geometry=False)
            checks['stroke_stack_exact'] = strokes_of(before) == strokes_of(service.store.snapshot())
            checks['compiled_maps_exact'] = all(first['channels'][key]['compiled']['sha256'] == proof['channels'][key]['compiled']['sha256'] for key in ('base_color', 'roughness'))
            retain(output / 'topology-retention.json', {'passed': all(checks.values()), 'checks': checks, 'refined_face_indices': chosen})
            if not all(checks.values()):
                raise AssertionError(checks)
            state = capture(service, output, state, 'topology')
        elif phase == 'regenerate':
            before = service.store.snapshot()
            retain(output / 'before-regeneration-source.json', before)
            arrays = _read(domain.target(before)['geometry'], service.store.project_dir)
            np.savez(output / 'before-regeneration-dial.npz', **{key: arrays[key] for key in ('vertices', 'faces', 'uv', 'normals')})
            shape = copy.deepcopy(domain.target(before)['params']['asset_authoring']['shape'])
            shape['profile_m'][0][1] -= .0005
            state = domain.edit(service, output, state, 'increase-dial-thickness', patches=[{'target': 'entity:' + DIAL,
                'patch': {'params': {'asset_authoring': {'shape': shape}}}}])
            producer_args = {**load(domain.SPEC), 'adopt_existing': True}
            state = service.call('authoring.produce', {'producer': 'procedural',
                'producer_args': producer_args, 'authoring': {'request_id': 'stroke-retained-regeneration'}})['authoring']
            domain.save_state(output, state)
            state = capture(service, output, state, 'regeneration-ready')
        elif phase == 'review-advance':
            supplied = load(review)
            if set(supplied) != {'reviewer', 'notes', 'observation_ids'} or not supplied['reviewer'] or not supplied['notes']:
                raise ValueError('An actual identified observation review is required')
            label = 'advanced-' + Path(review).stem
            request = domain.identity(state, 'review-' + Path(review).stem, decision='advance', **supplied)
            retain(output / (label + '-review-request.json'), request)
            reviewed = service.call('authoring.review', request)
            state = service.call('authoring.advance', domain.identity(reviewed, 'advance-' + Path(review).stem))
            retain(output / (label + '-result.json'), state)
            state = capture(service, output, state, label)
            compile_check(service, output, label)
            if state['producer_complete']:
                before = load(output / 'before-regeneration-source.json')
                after = service.store.snapshot()
                old = dict(np.load(output / 'before-regeneration-dial.npz'))
                new = _read(domain.target(after)['geometry'], service.store.project_dir)
                top = np.flatnonzero(old['vertices'][:, 2] >= .0284)
                checks = source_invariants(before, after, service.store.project_dir, geometry=False)
                checks['authored_strokes_exact'] = strokes_of(before) == strokes_of(after)
                checks['dial_top_positions_exact'] = bool(np.array_equal(old['vertices'][top], new['vertices'][top]))
                checks['producer_baseline_changed'] = domain.target(before)['params']['asset_authoring']['baseline_geometry']['artifact_sha256'] != domain.target(after)['params']['asset_authoring']['baseline_geometry']['artifact_sha256']
                retain(output / 'regeneration-retention.json', {'passed': all(checks.values()), 'checks': checks, 'protected_top_vertices': len(top)})
                if not all(checks.values()):
                    raise AssertionError(checks)
        else:
            raise ValueError(phase)
        domain.save_state(output, state)
        return domain.result(state)
    finally:
        service.manager.close()


def portable_worker(request):
    value = load(request)
    observed_implementation = implementation_hash()
    if observed_implementation != value['implementation_hash']:
        raise ValueError('Portable worker implementation differs from the frozen qualification basis')
    project, output = Path(value['project']), Path(value['output'])
    service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot()
        dependencies = DependencyClosure(source, project)
        if any(not Path(path).resolve().is_relative_to(project) for path in dependencies.records):
            raise AssertionError('Portable paint dependencies point outside their restored project')
        retain(output / 'portable-authored-source.json', source)
        service.call('camera.set', CAMERA)
        before = service.store.snapshot()
        snapshot = prepare_snapshot(copy.deepcopy(before), project)
        proof = verify_compiled_material(before, snapshot, project)
        retain(output / 'portable-compiled-material.json', proof)
        rendered = service.call('render.start', {'settings': SETTINGS, 'wait': True, 'timeout': 600})
        if rendered['status'] != 'completed':
            raise AssertionError('Portable paint render did not complete')
        frame = service.call('frame.observe', {'job_id': rendered['id']})
        native_snapshot = load(Path(rendered['output_dir']) / 'snapshot.json')
        native_proof = verify_compiled_material(before, native_snapshot, project)
        retain(output / 'portable-native-material.json', native_proof)
        shutil.copy2(frame['image_path'], output / 'portable-native.png')
        shutil.copy2(Path(rendered['output_dir']) / 'linear.exr', output / 'portable-native.exr')
        dependencies.verify_originals()
        checks = {'compiled_material_passed': proof['passed'], 'native_material_passed': native_proof['passed'],
                  'source_unchanged_by_compile_render': before == service.store.snapshot(),
                  'frame_current': frame['is_current'], 'all_dependencies_relocated': True,
                  'implementation_unchanged': implementation_hash() == observed_implementation}
        retain(output / 'portable-worker-result.json', {'passed': all(checks.values()), 'checks': checks,
            'worker_pid': os.getpid(), 'implementation_hash': implementation_hash(),
            'job': rendered, 'frame': frame, 'active_authoring_session_relocation_claimed': False})
        return 0 if all(checks.values()) else 1
    finally:
        service.manager.close()


def consume_candidates(output, source, snapshot, root, glb_path, archive_path, reference_exr,
                       expected_implementation, *, current_source=None, publish_summary=True):
    source_hash = digest(source)
    dependencies = DependencyClosure({'source': source, 'snapshot': snapshot}, root)
    decoded = compare_painted_glb(source, snapshot, root, glb_path)
    glb, material = decoded['geometry'], decoded['material']
    retain(output / 'glb-material.json', material)
    retain(output / 'glb-material-owner-projection.json', decoded['projection'])
    retain(output / 'glb-geometry.json', glb)
    if not glb['passed']:
        raise AssertionError('Independent GLB geometry decoding failed after proved material projection')
    restored = output / 'portable-project'
    retain(output / 'portable-archive.json', consumer.restore_archive(archive_path, restored))
    portable_source = load(restored / 'project.json')
    comparison = consumer.compare_relocated_source(source, root, portable_source, restored)
    retain(output / 'portable-source-comparison.json', comparison)
    request = output / 'portable-worker-request.json'
    retain(request, {'project': str(restored), 'output': str(output), 'implementation_hash': expected_implementation})
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
    command = [sys.executable, str(Path(__file__).resolve()), '_portable-worker', '--request', str(request)]
    with (output / 'portable-worker.log').open('w') as log:
        process = subprocess.run(command, env=env, cwd=restored, stdout=log, stderr=subprocess.STDOUT, timeout=750)
    worker = load(output / 'portable-worker-result.json')
    proof = load(output / 'portable-native-material.json')
    initial = verify_compiled_material(source, snapshot, root)
    maps_exact = all(initial['channels'][key]['compiled']['sha256'] == proof['channels'][key]['compiled']['sha256'] for key in ('base_color', 'roughness'))
    frame = domain.compare_films(reference_exr, output / 'portable-native.exr')
    frame['passed'] = frame['mean_absolute_error'] <= LIMITS['raw_exact_mean_error'] and frame['maximum_absolute_error'] <= LIMITS['raw_exact_maximum_error']
    retain(output / 'portable-native-comparison.json', frame)
    dependencies.verify_originals()
    checks = {'independent_glb_geometry': glb['passed'], 'independent_glb_material': material['passed'],
              'portable_source': comparison['passed'], 'separate_interpreter': worker['worker_pid'] != os.getpid(),
              'portable_implementation': worker['implementation_hash'] == expected_implementation,
              'portable_native': process.returncode == 0 and worker['passed'], 'portable_compiled_maps_exact': maps_exact,
              'portable_native_frame': frame['passed'],
              'source_unchanged': digest(source) == source_hash and (current_source is None or source == current_source())}
    result = {'passed': all(checks.values()), 'checks': checks, 'implementation_hash': implementation_hash(),
              'source_revision': source['revision'], 'final_product_acceptance': False,
              'scope': 'Owned static surface-paint mechanism and tested consumer channels'}
    if publish_summary:
        retain(output / 'consumer-summary.json', result)
    if not result['passed']:
        raise AssertionError(checks)
    return result


def export_consume(output):
    assert_basis(output)
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        state = current(service, output)
        if not state['producer_complete'] or not load(output / 'regeneration-retention.json')['passed']:
            raise ValueError('Finish the actual retained-stroke producer before final consumers')
        state = capture(service, output, state, 'final')
        source = service.store.snapshot()
        snapshot = prepare_snapshot(copy.deepcopy(source), service.store.project_dir)
        exported = service.call('export.glb', {'path': str(output / 'painted-compass.glb'), 'candidate_only': True})
        retain(output / 'export-result.json', exported)
        bundled = service.call('project.bundle', {'path': str(output / 'painted-compass.imaginery.zip'), 'candidate_only': True})
        retain(output / 'bundle-result.json', bundled)
        return consume_candidates(output, source, snapshot, service.store.project_dir,
            Path(exported['path']), Path(bundled['path']), output / 'final.exr',
            load(output / 'contract.json')['implementation_hash'], current_source=service.store.snapshot)
    finally:
        service.manager.close()


def consume_retained(output, parent, expected_implementation):
    output, parent = Path(output).resolve(), Path(parent).resolve()
    if output.exists() or output.is_relative_to(parent):
        raise ValueError('Consumer follow-on requires a fresh output outside its retained parent')
    verified = verified_parent(parent, expected_implementation)
    output.mkdir(parents=True, exist_ok=False)
    tools = [record(__file__), record(domain.__file__), record(consumer.__file__)]
    retain(output / 'contract.json', {'schema': 'imaginery.surface-paint-consumer-follow-on.v051',
        'implementation_hash': expected_implementation, 'parent_attempt': str(parent),
        'parent_contract': record(parent / 'contract.json'), 'historical_parent_harness': verified['historical_harness'],
        'current_tools': tools, 'parent_input_files': verified['inputs'], 'source_basis': verified['basis'],
        'glb_candidate': verified['glb'], 'portable_candidate': verified['archive'],
        'parent_checks': verified['checks'], 'final_product_acceptance': False,
        'scope': 'Fresh consumer proof of exact retained parent candidates; native producer and reviews are not rerun or relabelled'})
    retain(output / 'parent-native-material.json', verified['native_material'])
    result = consume_candidates(output, verified['source'], verified['snapshot'], parent / 'project',
        Path(verified['glb']['path']), Path(verified['archive']['path']), parent / 'final.exr', expected_implementation,
        publish_summary=False)
    for value in verified['inputs']:
        verified_record(value, parent)
    for value in tools:
        if record(value['path']) != value:
            raise ValueError('Consumer follow-on tool changed during execution')
    result['checks'].update(parent_inputs_unchanged=True, current_tools_unchanged=True,
                            implementation_unchanged=implementation_hash() == expected_implementation)
    result.update(passed=all(result['checks'].values()), parent_attempt=str(parent),
                  parent_contract=record(parent / 'contract.json'), native_producer_rerun=False,
                  scope='Exact retained native parent plus fresh independent GLB and portable consumers')
    retain(output / 'consumer-summary.json', result)
    if not result['passed']:
        raise AssertionError(result['checks'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['start', 'topology', 'regenerate', 'review-advance', 'export-consume', 'consume-retained', '_portable-worker'])
    parser.add_argument('--output', type=Path)
    parser.add_argument('--seed-receipt', type=Path)
    parser.add_argument('--expected-implementation')
    parser.add_argument('--review', type=Path)
    parser.add_argument('--request', type=Path)
    parser.add_argument('--parent-attempt', type=Path)
    args = parser.parse_args()
    if args.phase == '_portable-worker':
        return portable_worker(args.request)
    if args.output is None:
        parser.error('--output is required')
    output = args.output.resolve()
    try:
        if args.phase == 'start':
            if not args.seed_receipt or not args.expected_implementation:
                parser.error('start requires the seed receipt and a frozen expected implementation')
            result = start(output, args.seed_receipt, args.expected_implementation)
        elif args.phase == 'export-consume':
            result = export_consume(output)
        elif args.phase == 'consume-retained':
            if not args.parent_attempt or not args.expected_implementation:
                parser.error('consume-retained requires --parent-attempt and the frozen expected implementation')
            result = consume_retained(output, args.parent_attempt, args.expected_implementation)
        else:
            if args.phase == 'review-advance' and args.review is None:
                parser.error('review-advance requires an actual --review')
            result = continue_source(output, args.phase, args.review)
        atomic_json(output / ('phase-' + args.phase + '-last.json'), result)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        if output.is_dir():
            destination = output / ('failure-' + args.phase + '-' + str(time.time_ns()) + '.json')
            retain(destination, {'type': type(exc).__name__, 'detail': str(exc), 'implementation_hash': implementation_hash()})
        raise


if __name__ == '__main__':
    raise SystemExit(main())

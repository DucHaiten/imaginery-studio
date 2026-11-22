"""Observe an authored two-joint material swatch through real Studio consumers.

The specimen is a bounded deformation mechanism example, not a character-quality
claim. An actual observer reviews the saved images; this script never supplies
visual acceptance. Run with a new --output and the frozen application hash.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project, atomic_json, digest
from imaginery.surface_domain import read_surface_domain


ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {'width': 384, 'height': 480, 'spp': 32, 'batch_spp': 8,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False}
CAMERAS = {'overview': {'position': [.62, -1.65, .95], 'target': [.05, 0, .43],
                        'up': [0, 0, 1], 'fov': 34},
           'oblique': {'position': [-.66, -1.20, .67], 'target': [.035, 0, .43],
                       'up': [0, 0, 1], 'fov': 42}}
STROKE = {'stroke_id': 'asymmetric-red-stripe', 'uv_path_m': [[.03, .15], [.055, .39], [.14, .62]],
          'radius_m': .018, 'opacity': 1., 'base_color': [.72, .018, .006], 'roughness': .82}


def retain(path, value):
    if Path(path).exists():
        raise ValueError('Use a new evidence destination: ' + str(path))
    atomic_json(path, value)


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools' / filename)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def specimen(root):
    root.mkdir(parents=True, exist_ok=True)
    height, width, thickness = .80, .18, .026
    z = np.linspace(0, height, 25)
    # Six independent indexed rest parts. The front owns its metric domain;
    # every other part keeps its own original material and UV sampling.
    front = np.array([[x, -thickness / 2, t] for t in z for x in (-width / 2, 0, width / 2)])
    faces = []
    for row in range(len(z) - 1):
        for col in range(2):
            a = row * 3 + col
            faces.extend([[a, a + 1, a + 4], [a, a + 4, a + 3]])
    parts = []
    def add(name, v, f, n, uv, material):
        path = root / 'geometry' / (name + '.ply'); path.parent.mkdir(exist_ok=True)
        write_ply(path, v, f, n, uv)
        parts.append({'id': name, 'material': material, 'path': str(path.relative_to(root)),
                      'format': 'ply', 'artifact_sha256': file_sha256(path)})
    uv = np.column_stack((front[:, 0] + width / 2, front[:, 2]))
    add('front', front, faces, [[0, -1, 0]] * len(front), uv, 'ivory')
    back = front.copy(); back[:, 1] = thickness / 2
    add('back', back, np.asarray(faces)[:, ::-1], [[0, 1, 0]] * len(back), uv, 'edge')
    for sign, name in [(-1, 'left-edge'), (1, 'right-edge')]:
        vertices = [[sign * width / 2, y, t] for t in z for y in (-thickness / 2, thickness / 2)]
        triangles = []
        for row in range(len(z) - 1):
            a = row * 2; triangles.extend([[a, a + 1, a + 3], [a, a + 3, a + 2]])
        if sign < 0:
            triangles = np.asarray(triangles)[:, ::-1]
        add(name, vertices, triangles, [[sign, 0, 0]] * len(vertices),
            [[y + thickness / 2, t] for _, y, t in vertices], 'edge')
    for t, name, sign in [(0, 'bottom', -1), (height, 'top', 1)]:
        vertices = [[-width / 2, -thickness / 2, t], [width / 2, -thickness / 2, t],
                    [width / 2, thickness / 2, t], [-width / 2, thickness / 2, t]]
        triangles = [[0, 1, 2], [0, 2, 3]]
        if sign < 0:
            triangles = np.asarray(triangles)[:, ::-1]
        add(name, vertices, triangles, [[0, 0, sign]] * 4,
            [[x + width / 2, y + thickness / 2] for x, y, _ in vertices], 'edge')
    source = empty_project('Two-joint painted material specimen')
    source['materials']['ivory'] = {'id': 'ivory', 'type': 'principled', 'base_color': [.7] * 3,
        'roughness': .38, 'metallic': .05, 'textures': {}, 'fields': {}, 'native': {}}
    source['materials']['edge'] = {'id': 'edge', 'type': 'principled', 'base_color': [.055, .09, .13],
        'roughness': .5, 'metallic': .12, 'textures': {}, 'fields': {}, 'native': {}}
    y, x = np.mgrid[:512, :128]
    grid = ((x % 16 == 0) | (y % 32 == 0))
    base = np.full((512, 128, 3), [208, 220, 218], dtype=np.uint8)
    base[grid] = [75, 100, 112]
    base[20:35, 8:32] = [20, 75, 140]
    roughness = np.full((512, 128), 85, dtype=np.uint8)
    normal = np.full((512, 128, 3), [128, 128, 255], dtype=np.uint8)
    normal[..., 0] = np.rint(128 + 5 * np.sin(x * np.pi / 4)).astype(np.uint8)
    maps = root / 'textures'; maps.mkdir(exist_ok=True)
    for channel, pixels in [('base_color', base), ('roughness', roughness), ('normal', normal)]:
        path = maps / (channel + '.png'); Image.fromarray(pixels).save(path)
        source['materials']['ivory']['textures'][channel] = {'path': str(path.relative_to(root)),
            'sha256': file_sha256(path), 'uv_scale': [1 / width, 1 / height], 'wrap': 'clamp',
            'filter': 'bilinear', 'color_space': 'sRGB' if channel == 'base_color' else 'linear'}
    source['entities'] = [{'id': 'specimen', 'kind': 'mesh', 'name': 'Articulated material swatch',
        'material': 'ivory', 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {}, 'geometry': {'parts': parts, 'render_parts': True}}]
    floor = root / 'geometry' / 'floor.ply'
    write_ply(floor, [[-2, -2, -.025], [2, -2, -.025], [2, 2, -.025], [-2, 2, -.025]],
              [[0, 1, 2], [0, 2, 3]], [[0, 0, 1]] * 4, [[0, 0], [1, 0], [1, 1], [0, 1]])
    source['entities'].append({'id': 'floor', 'kind': 'mesh', 'name': 'Uncontrolled support',
        'material': 'edge', 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {}, 'geometry': {'path': str(floor.relative_to(root)), 'format': 'ply',
                                 'artifact_sha256': file_sha256(floor)}})
    source['environment'] = {'type': 'constant', 'color': [.55, .65, .8], 'strength': .32}
    source['lights'] = [{'id': 'key', 'type': 'point', 'position': [-.7, -1.0, 1.5],
                         'color': [1, .89, .75], 'intensity': 4},
                        {'id': 'rim', 'type': 'point', 'position': [.8, .6, 1.15],
                         'color': [.65, .8, 1], 'intensity': 2}]
    source['camera'].update(CAMERAS['overview'])
    source['timeline'].update(duration=2., fps=24)
    return source


def edit(service, action, field, requests):
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['specimen'],
        'action_id': action + '-owner', 'base_revision': service.store.source['revision']})
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, field: requests})


def inspect(source, snapshot, root):
    entity = next(e for e in snapshot['entities'] if e['id'] == 'specimen')
    part = next(p for p in active_geometry_parts(entity) if p['id'] == 'front')
    arrays = _read(part, root)
    material = snapshot['materials'][part['material']]
    hashes = {key: file_sha256(Path(root) / value['path']) for key, value in material['textures'].items()}
    return {'source_revision': source['revision'], 'timeline_seconds': source['timeline']['time'],
        'surface_binding_identity': source['actors']['swatch']['surface_binding']['identity'],
        'rest_mesh_sha256': digest(source['actors']['swatch']['rest_mesh']),
        'skin_sha256': digest(source['actors']['swatch']['skin']),
        'front_corners': len(arrays['vertices']), 'uv_sha256': digest(arrays['uv'].tolist()),
        'uv': arrays['uv'].tolist(),
        'corner_indices_sha256': digest(part['actor_surface']['rest_vertex_indices']),
        'material_id': part['material'], 'texture_sha256': hashes,
        'positions': arrays['vertices'].tolist(), 'uncontrolled_source': copy.deepcopy(source['entities'][1:]),
        'geometry_checks': [r for r in snapshot['geometry_diagnostics'] if r['type'] == 'native_actor_surface']}


def render(service, output, label, camera):
    service.call('camera.set', camera)
    source = service.store.snapshot()
    job = service.call('render.start', {'settings': SETTINGS, 'wait': True, 'timeout': 300})
    if job['status'] != 'completed':
        raise AssertionError('Native render did not complete: ' + str(job))
    frame = service.call('frame.observe', {'job_id': job['id']})
    directory = Path(job['output_dir'])
    shutil.copy2(frame['image_path'], output / (label + '.png'))
    shutil.copy2(directory / 'linear.exr', output / (label + '.exr'))
    retain(output / (label + '-source.json'), source)
    snapshot = json.loads((directory / 'snapshot.json').read_text())
    retain(output / (label + '-snapshot.json'), snapshot)
    retain(output / (label + '-native.json'), {'job': job, 'frame': frame, 'settings': SETTINGS, 'camera': camera})
    return inspect(source, snapshot, service.store.project_dir)


def worker(project, output, expected):
    if implementation_hash() != expected:
        raise ValueError('Worker implementation differs from the recorded source')
    service = StudioService(ProjectStore.open(project))
    try:
        value = render(service, output, 'portable-overview', CAMERAS['overview'])
        retain(output / 'portable-result.json', {'implementation_hash': implementation_hash(),
               'worker_pid': os.getpid(), 'measurement': value})
    finally:
        service.manager.close()


def verify_exports(output, root, samples):
    """Decode saved GLB bytes and independently skin their declared joint nodes.

    The exported animation is measured at its three retained key times. This
    bounded specimen uses identity entity transforms and no morph target.
    """
    from pygltflib import GLTF2
    consumer = module('actor_glb_arrays', 'consume_asset_exports_v051.py')
    paint = module('actor_glb_materials', 'qualify_surface_paint_v051.py')
    source = json.loads((output / 'bend-overview-source.json').read_text())
    snapshot = json.loads((output / 'bend-overview-snapshot.json').read_text())
    expected = {(entity['id'], part.get('id')): (part, _read(part, root))
        for entity in snapshot['entities'] for part in active_geometry_parts(entity)}
    actor = source['actors']['swatch']; rest = actor['rest_mesh']
    rest_parts = {part['id']: part for part in rest['parts']}
    reports = {}

    def posed(gltf, node, primitive, worlds):
        vertices = consumer.accessor(gltf, primitive.attributes.POSITION)
        hom = np.column_stack((vertices, np.ones(len(vertices))))
        if node.skin is None:
            index = next(i for i, value in enumerate(gltf.nodes) if value is node)
            return (hom @ worlds[index]['world'].T)[:, :3]
        skin = gltf.skins[node.skin]
        # The static consumer deliberately admits only scalar/vector accessors.
        # Decode the actor's actual float MAT4 buffer, including row stride,
        # without changing that older consumer's declared support.
        value = gltf.accessors[skin.inverseBindMatrices]
        view = gltf.bufferViews[value.bufferView]
        stride = view.byteStride or 64
        offset = (view.byteOffset or 0) + (value.byteOffset or 0)
        payload = gltf.binary_blob()
        if (value.type != 'MAT4' or value.componentType != 5126 or value.sparse or view.buffer != 0
                or stride < 64 or offset + (value.count - 1) * stride + 64 > len(payload)):
            raise ValueError('Unsupported or invalid inverse-bind matrix buffer')
        inverse = np.ndarray((value.count, 16), dtype='<f4', buffer=payload,
            offset=offset, strides=(stride, 4)).copy().reshape(-1, 4, 4).transpose(0, 2, 1)
        matrices = np.asarray([worlds[index]['world'] @ inverse[i] for i, index in enumerate(skin.joints)])
        weights = consumer.accessor(gltf, primitive.attributes.WEIGHTS_0)
        joints = consumer.accessor(gltf, primitive.attributes.JOINTS_0)
        return np.einsum('nk,nkij,nj->ni', weights, matrices[joints], hom)[:, :3]

    for mode in ('static_snapshot', 'animated'):
        receipt = json.loads((output / (mode + '-export.json')).read_text())
        path = Path(receipt['path']); gltf = GLTF2().load(str(path))
        worlds = consumer.gltf_nodes(gltf)
        checks = {'declared_mode': gltf.extras.get('export_mode') == mode,
                  'skin_count': len(gltf.skins) == (1 if mode == 'animated' else 0),
                  'clip_count': len(gltf.animations) == (1 if mode == 'animated' else 0)}
        observed, rows, front = [], [], None
        for node in gltf.nodes:
            if node.mesh is None:
                continue
            for primitive in gltf.meshes[node.mesh].primitives:
                key = (primitive.extras.get('source_entity_id'), primitive.extras.get('source_part_id'))
                observed.append(key); part, arrays = expected[key]
                faces = consumer.accessor(gltf, primitive.indices).reshape(-1, 3)
                vertices = posed(gltf, node, primitive, worlds)[faces.ravel()]
                wanted = arrays['vertices'][arrays['faces'].ravel()][:, [0, 2, 1]] * [1, 1, -1]
                position_error = float(np.max(np.abs(vertices - wanted)))
                uv = consumer.accessor(gltf, primitive.attributes.TEXCOORD_0)
                identity = '/'.join(str(item) for item in key)
                checks[identity + '_posed_corners'] = position_error <= .000001
                checks[identity + '_material_uv'] = np.array_equal(uv[faces.ravel()], arrays['uv'][arrays['faces'].ravel()])
                material_id = gltf.materials[primitive.material].extras['imaginery_material_id']
                if key != ('specimen', 'front'):
                    checks[identity + '_original_material'] = material_id == 'edge'
                else:
                    front = (node, primitive)
                    checks['front_private_paint_material'] = material_id.startswith('ivory-paint-')
                if mode == 'animated' and key[0] == 'specimen':
                    r = rest_parts[key[1]]; start, end = r['vertex_start'], r['vertex_start'] + r['vertex_count']
                    wanted_rest = np.asarray(rest['vertices'])[start:end, [0, 2, 1]] * [1, 1, -1]
                    checks[identity + '_rest_vertices'] = np.array_equal(consumer.accessor(gltf, primitive.attributes.POSITION), wanted_rest.astype(np.float32))
                    checks[identity + '_skin_weights'] = np.array_equal(consumer.accessor(gltf, primitive.attributes.WEIGHTS_0), np.asarray(actor['skin']['weights'], dtype=np.float32)[start:end])
                    checks[identity + '_skin_joints'] = np.array_equal(consumer.accessor(gltf, primitive.attributes.JOINTS_0), np.asarray(actor['skin']['joint_indices'])[start:end])
                rows.append({'part': list(key), 'corner_count': len(vertices), 'maximum_position_error_m': position_error,
                             'material_id': material_id})
        checks['complete_part_ownership'] = sorted(observed, key=str) == sorted(expected, key=str)
        node, primitive = front
        material = gltf.materials[primitive.material]; pbr = material.pbrMetallicRoughness
        compiled = snapshot['materials'][expected[('specimen', 'front')][0]['material']]
        channel_measurements = {}
        for channel, info, component, factor in (
                ('base_color', pbr.baseColorTexture, None, pbr.baseColorFactor[:3]),
                ('roughness', pbr.metallicRoughnessTexture, 1, pbr.roughnessFactor),
                ('normal', material.normalTexture, None, 1)):
            spec = compiled['textures'][channel]
            wanted = np.asarray(Image.open(Path(root) / spec['path']).convert('RGB'), dtype=float) / 255
            actual, _ = paint.image_from_gltf(gltf, info)
            if channel == 'base_color':
                wanted = paint.to_linear(wanted); actual = paint.to_linear(actual) * np.asarray(factor)
            elif component is not None:
                wanted = wanted[..., 0]; actual = actual[..., component] * factor
            sampling, _ = paint.gltf_sampling_checks(gltf, info, spec)
            checks.update({channel + '_' + key: value for key, value in sampling.items()})
            extension = (info.extensions or {}).get('KHR_texture_transform', {})
            transform = {key: extension.get(key, default) for key, default in
                         (('scale', [1, 1]), ('offset', [0, 0]), ('rotation', 0.0))}
            checks[channel + '_transform'] = transform == paint.spec_transform(spec, compiled)
            checks[channel + '_dimensions'] = actual.shape == wanted.shape
            error = float(np.max(np.abs(actual - wanted))) if actual.shape == wanted.shape else None
            checks[channel + '_decoded_texels'] = error is not None and error <= .0045
            channel_measurements[channel] = {'dimensions': list(actual.shape), 'maximum_linear_error': error}
        checks['normal_strength'] = material.normalTexture.scale in (None, 1)
        animation_errors = {}
        if mode == 'animated':
            animation = gltf.animations[0]
            for seconds, sample in zip((0., 1., 2.), samples):
                for channel in animation.channels:
                    sampler = animation.samplers[channel.sampler]
                    times = consumer.accessor(gltf, sampler.input).ravel()
                    selected = np.flatnonzero(times == seconds)
                    if len(selected) != 1 or sampler.interpolation != 'LINEAR':
                        raise ValueError('Specimen GLB lost an exact authored animation key')
                    value = consumer.accessor(gltf, sampler.output)[selected[0]].tolist()
                    setattr(gltf.nodes[channel.target.node], channel.target.path, value)
                positions = posed(gltf, node, primitive, consumer.gltf_nodes(gltf))
                corners = consumer.accessor(gltf, primitive.indices).ravel()
                wanted = np.asarray(sample['positions'])[:, [0, 2, 1]] * [1, 1, -1]
                error = float(np.max(np.abs(positions[corners] - wanted)))
                animation_errors[str(seconds)] = error
                checks['animated_key_' + str(seconds)] = error <= .000001
        reports[mode] = {'passed': all(checks.values()), 'checks': checks, 'parts': rows,
            'channels': channel_measurements, 'animation_key_maximum_error_m': animation_errors, 'artifact': record(path),
            'consumer': 'Independent NumPy buffer decode, trimesh joint matrices, embedded PNG channel decode'}
    result = {'passed': all(row['passed'] for row in reports.values()), 'exports': reports,
              'visual_acceptance': 'pending_actual_observer'}
    retain(output / 'glb-consumer.json', result)
    return result


def run(output, expected):
    if implementation_hash() != expected:
        raise ValueError('Freeze the actual application before qualifying it')
    output.mkdir(parents=True, exist_ok=False)
    shutil.copy2(__file__, output / 'qualification-source.py')
    retain(output / 'contract.json', {'implementation_hash': expected, 'script': record(output / 'qualification-source.py'),
        'consumer_dependencies': [record(ROOT / 'tools' / name) for name in
            ('consume_asset_exports_v051.py', 'qualify_surface_paint_v051.py', 'qualify_surface_domain_v051.py')],
        'sample_times_seconds': [0, 1, 2], 'settings': SETTINGS, 'cameras': CAMERAS, 'stroke': STROKE,
        'clock': 'Existing actor.pose samples an authored motion at each declared timeline time',
        'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False})
    project = output / 'project'; source = specimen(project)
    service = StudioService(ProjectStore.create(project, source=source))
    try:
        front = source['entities'][0]['geometry']['parts'][0]
        retain(output / 'bind-domain.json', edit(service, 'bind-rest-domain', 'surface_domains', [{
            'entity_id': 'specimen', 'part_id': 'front', 'expected_mesh_sha256': front['artifact_sha256'],
            'uv_units': 'metres', 'metre_scale': [1, 1]}]))
        retain(output / 'rig.json', service.call('actor.rig', {'entity_id': 'specimen', 'actor_id': 'swatch',
            'body_plan': 'chain', 'joint_count': 2}))
        current = service.store.snapshot(); front = current['entities'][0]['geometry']['parts'][0]
        domain = read_surface_domain(project, front['surface_domain'], entity_id='specimen', part_id='front')
        retain(output / 'paint.json', edit(service, 'paint-native-rest', 'surface_strokes', [{
            'entity_id': 'specimen', 'part_id': 'front', 'domain_id': domain['domain_id'],
            'expected_domain_sha256': front['surface_domain']['sha256'], 'op': 'add', 'stroke': STROKE}]))
        retain(output / 'motion.json', service.call('actor.retarget', {'actor_id': 'swatch', 'source_actor_id': 'swatch',
            'motion_id': 'bend-return', 'frames': [{'time': 0., 'pose': {}},
                {'time': 1., 'pose': {'joint_0': {'euler_deg': [0, 0, -12]}, 'joint_1': {'euler_deg': [0, 0, 62]}}},
                {'time': 2., 'pose': {}}]}))
        samples = []
        for time, label in [(0., 'rest'), (1., 'bend'), (2., 'return')]:
            service.call('timeline.set', {'time': time})
            retain(output / (label + '-pose.json'), service.call('actor.pose', {'actor_id': 'swatch',
                'motion_id': 'bend-return', 'time': time}))
            measurements = {}
            for view, camera in CAMERAS.items():
                measurements[view] = render(service, output, label + '-' + view, camera)
            retain(output / (label + '-measurements.json'), measurements)
            samples.append(measurements['overview'])
            if label == 'bend':
                for mode in ('static_snapshot', 'animated'):
                    retain(output / (mode + '-export.json'), service.call('export.glb', {
                        'path': str(output / (mode + '.glb')), 'export_mode': mode, 'candidate_only': True}))
        exports = verify_exports(output, project, samples)
        bundled = service.call('project.bundle', {'path': str(output / 'actor-surface.imaginery.zip'), 'candidate_only': True})
        retain(output / 'bundle.json', bundled)
        consumer = module('actor_surface_archive', 'consume_asset_exports_v051.py')
        restored = output / 'portable-project'
        retain(output / 'portable-archive.json', consumer.restore_archive(Path(bundled['path']), restored))
        env = dict(os.environ); env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
        with (output / 'portable-worker.log').open('w') as log:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(restored),
                '--output', str(output), '--expected-implementation', expected], env=env,
                cwd=restored, stdout=log, stderr=subprocess.STDOUT, timeout=360)
        if process.returncode:
            raise AssertionError('Fresh interpreter failed: see portable-worker.log')
        portable = json.loads((output / 'portable-result.json').read_text())
        same = ('surface_binding_identity', 'rest_mesh_sha256', 'skin_sha256', 'uv_sha256',
                'corner_indices_sha256', 'texture_sha256', 'uncontrolled_source')
        checks = {key + '_retained': all(row[key] == samples[0][key] for row in samples) for key in same}
        checks['actual_bend'] = float(np.max(np.linalg.norm(np.asarray(samples[1]['positions']) - samples[0]['positions'], axis=1))) > .05
        checks['return_positions_exact'] = samples[2]['positions'] == samples[0]['positions']
        for key in same[:-1]:
            checks['portable_' + key] = portable['measurement'][key] == samples[2][key]
        checks['portable_positions_exact'] = portable['measurement']['positions'] == samples[2]['positions']
        checks['fresh_worker'] = portable['worker_pid'] != os.getpid()
        checks['implementation_unchanged'] = implementation_hash() == expected == portable['implementation_hash']
        checks['independent_glb_consumers'] = exports['passed']
        import mitsuba as mi
        raw = [np.asarray(mi.Bitmap(str(output / name))) for name in
               ('rest-overview.exr', 'return-overview.exr', 'portable-overview.exr')]
        measurements = {}
        for label, image in zip(('return', 'portable'), raw[1:]):
            difference = np.abs(image - raw[0])
            measurements[label + '_mean_raw_error'] = float(difference.mean())
            measurements[label + '_max_raw_error'] = float(difference.max())
            checks[label + '_raw_frame'] = float(difference.mean()) <= .00002 and float(difference.max()) <= .003
        result = {'passed': all(checks.values()), 'checks': checks, 'raw_comparisons': measurements,
            'implementation_hash': expected, 'tool_sha256': file_sha256(__file__),
            'scope': 'Two-joint native rest/posed surface and material correspondence, static/animated export and fresh reopening',
            'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False}
        retain(output / 'summary.json', result)
        if not result['passed']:
            raise AssertionError(checks)
        return result
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-implementation', required=True)
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker.resolve(), args.output.resolve(), args.expected_implementation)
    else:
        print(json.dumps(run(args.output.resolve(), args.expected_implementation)))


if __name__ == '__main__':
    main()

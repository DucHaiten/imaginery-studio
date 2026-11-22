"""Observe the opt-in native facial normal policy on retained licensed anatomy.

This is a bounded morph-before-skin mechanism specimen within WP06. The controls
are authored visemes, not inferred speech. Saved native frames require an actual
observer; this tool never supplies visual or final character acceptance.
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

from imaginery.actors import deform_mesh
from imaginery.authoring_geometry import _read
from imaginery.face_body_composition import _read as read_composition, compose_actor_rest
from imaginery.face_performance import _target, _author_clip, viseme_basis
from imaginery.geometry_v050 import _normals
from imaginery.meshes import active_geometry_parts, primitive_mesh_arrays, write_ply
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.reconstruction_portrait import load_anatomy, portrait_package
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest, empty_project
from imaginery.surface_domain import read_surface_domain


ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {'width': 384, 'height': 480, 'spp': 32, 'batch_spp': 8,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False}
CAMERAS = {'front': {'position': [.035, -.63, .055], 'target': [0, .065, -.025],
                     'up': [0, 0, 1], 'fov': 33},
           'oblique': {'position': [.38, -.48, .08], 'target': [0, .065, -.025],
                       'up': [0, 0, 1], 'fov': 33}}
SAMPLE_TIMES = [0., .17, .43, .6, .79, 1.2, 1.47, 1.8]
CONTROL_TIMES = [0., .6, 1.2, 1.8]
ACTOR = 'face-actor'
ENTITY = 'anatomical-specimen'
TEMPLATE_SHA256 = '8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c'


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


def cylindrical_source(vertices, faces, radius=.075):
    """Cut a conventional back seam before rest ownership is established.

    Original vertices retain their indices. Only seam occurrences gain appended
    duplicates; each duplicate records its original anatomical source vertex.
    No deformed geometry or facial normal support is used to construct this UV.
    """
    vertices = np.asarray(vertices); faces = np.asarray(faces).copy()
    centre = (vertices.min(0) + vertices.max(0)) / 2
    theta = np.arctan2(vertices[:, 0] - centre[0], centre[1] - vertices[:, 1])
    uv = np.column_stack(((theta + np.pi) * radius, vertices[:, 2] - vertices[:, 2].min()))
    normals = _normals(vertices, faces)
    owned = list(range(len(vertices))); copies = {}; out_uv = uv.tolist()
    circumference = 2 * np.pi * radius
    for face in faces:
        if np.ptp(uv[face, 0]) > circumference / 2:
            for corner, index in enumerate(face.copy()):
                if uv[index, 0] < circumference / 2:
                    if int(index) not in copies:
                        copies[int(index)] = len(owned); owned.append(int(index))
                        out_uv.append([float(uv[index, 0] + circumference), float(uv[index, 1])])
                    face[corner] = copies[int(index)]
    owned = np.asarray(owned)
    return vertices[owned], faces, normals[owned], np.asarray(out_uv), owned


def specimen(root):
    root.mkdir(parents=True, exist_ok=True)
    package, manifest = portrait_package()
    anatomy = load_anatomy(package, neck_extent_face_heights=.5)
    if anatomy['template_sha256'] != TEMPLATE_SHA256:
        raise ValueError('Use the retained MakeHuman source declared by this specimen')
    original = anatomy['vertices']
    vertices, faces, normals, uv, ancestry = cylindrical_source(original, anatomy['faces'])
    source = empty_project('Native face morph and two-joint normal mechanism')
    source['materials'].update({
        'skin-grid': {'id': 'skin-grid', 'type': 'principled', 'base_color': [.7] * 3,
            'roughness': .48, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}},
        'collar-blue': {'id': 'collar-blue', 'type': 'principled', 'base_color': [.018, .055, .10],
            'roughness': .65, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}},
        'eye-neutral': {'id': 'eye-neutral', 'type': 'principled', 'base_color': [.19, .23, .25],
            'roughness': .34, 'metallic': 0., 'textures': {}, 'fields': {}, 'native': {}},
    })
    parts = []
    def add(name, v, f, n, chart, material):
        path = root / 'geometry' / (name + '.ply'); path.parent.mkdir(exist_ok=True)
        write_ply(path, v, f, n, chart)
        parts.append({'id': name, 'material': material, 'path': str(path.relative_to(root)),
                      'format': 'ply', 'artifact_sha256': file_sha256(path)})
    add('anatomy', vertices, faces, normals, uv, 'skin-grid')
    stored_anatomy = _read(parts[0], root)
    # The collar and neutral ocular inserts are separate original parts. Facial
    # ownership excludes them; the same body skin still moves them normally.
    angle = np.arange(65) * 2 * np.pi / 64
    collar = np.array([[.057 * np.cos(a), .092 + .061 * np.sin(a), z]
                       for z in (-.153, -.133) for a in angle])
    collar_faces = np.array([[i, i + 1, i + 66] for i in range(64)] +
                            [[i, i + 66, i + 65] for i in range(64)])
    collar_uv = np.array([[a / (2 * np.pi), h] for h in (0, 1) for a in angle])
    add('collar', collar, collar_faces, _normals(collar, collar_faces), collar_uv, 'collar-blue')
    ocular_v, ocular_f, ocular_n, ocular_uv = primitive_mesh_arrays('sphere', {'radius': .0115}, segments=24, rings=12)
    for index, centre in enumerate(anatomy['eye_centres']):
        add('eye-' + str(index), ocular_v + centre, ocular_f, ocular_n, ocular_uv, 'eye-neutral')
    span = uv.max(0) - uv.min(0)
    y, x = np.mgrid[:512, :512]
    base = np.full((512, 512, 3), [191, 180, 163], dtype=np.uint8)
    base[(x % 32 == 0) | (y % 32 == 0)] = [117, 117, 108]
    base[(x % 8 == 0) & (y % 8 == 0)] = [153, 147, 133]
    rough = np.full((512, 512), 118, dtype=np.uint8)
    normal = np.full((512, 512, 3), [128, 128, 255], dtype=np.uint8)
    normal[..., 0] = np.rint(128 + 3 * np.sin(x * np.pi / 4)).astype(np.uint8)
    folder = root / 'textures'; folder.mkdir()
    for channel, pixels in [('base_color', base), ('roughness', rough), ('normal', normal)]:
        path = folder / (channel + '.png'); Image.fromarray(pixels).save(path)
        source['materials']['skin-grid']['textures'][channel] = {
            'path': str(path.relative_to(root)), 'sha256': file_sha256(path),
            'uv_scale': (1 / span).tolist(), 'uv_offset': (-uv.min(0) / span).tolist(),
            'wrap': 'clamp', 'filter': 'bilinear',
            'color_space': 'sRGB' if channel == 'base_color' else 'linear'}
    source['entities'] = [{'id': ENTITY, 'kind': 'mesh', 'name': 'MakeHuman normal mechanism',
        'material': 'skin-grid', 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {}, 'geometry': {'parts': parts, 'render_parts': True,
            'authoring': {'semantic_landmarks': {'face_' + str(i): {'part_id': 'anatomy', 'vertex': int(v)}
                         for i, v in enumerate(anatomy['landmark_vertices']) if v >= 0}}}}]
    floor = root / 'geometry' / 'floor.ply'
    write_ply(floor, [[-.7, -.7, -.183], [.7, -.7, -.183], [.7, .7, -.183], [-.7, .7, -.183]],
              [[0, 1, 2], [0, 2, 3]], [[0, 0, 1]] * 4, [[0, 0], [1, 0], [1, 1], [0, 1]])
    source['entities'].append({'id': 'support', 'kind': 'mesh', 'name': 'Uncontrolled support',
        'material': 'collar-blue', 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {}, 'geometry': {'path': str(floor.relative_to(root)), 'format': 'ply',
                                 'artifact_sha256': file_sha256(floor)}})
    dependency_folder = root / 'references' / 'anatomical_source'; dependency_folder.mkdir(parents=True)
    retained = {}
    for name in ('makehuman_base.obj', 'face_map.json', 'humanforge_faceMap.ts',
                 'MAKEHUMAN_CC0.md', 'HUMANFORGE_LICENSE', 'MEDIAPIPE_LICENSE'):
        path = dependency_folder / name; shutil.copy2(package / name, path)
        item = manifest['files'][name]
        if file_sha256(path) != item['sha256']:
            raise ValueError('Anatomical source changed while retaining it')
        retained[name] = {**copy.deepcopy(item), 'path': str(path.relative_to(root))}
        source['assets'].append({'id': 'anatomical-source-' + name, 'kind': 'reference',
                                'path': str(path.relative_to(root)), 'sha256': item['sha256']})
    trace = dependency_folder / 'source-mapping.npz'
    np.savez_compressed(trace, template_vertex_indices=anatomy['template_vertex_indices'][ancestry],
                        crop_vertices=original, crop_faces=anatomy['faces'], seam_source_vertices=ancestry,
                        semantic_vertices=anatomy['landmark_vertices'])
    source['assets'].append({'id': 'anatomical-source-mapping', 'kind': 'reference',
                            'path': str(trace.relative_to(root)), 'sha256': file_sha256(trace)})
    manifest_path = dependency_folder / 'upstream-manifest.json'
    shutil.copy2(package / 'manifest.json', manifest_path)
    source['assets'].append({'id': 'anatomical-source-manifest', 'kind': 'reference',
                            'path': str(manifest_path.relative_to(root)), 'sha256': file_sha256(manifest_path)})
    source['environment'] = {'type': 'constant', 'color': [.63, .69, .8], 'strength': .40}
    source['lights'] = [{'id': 'key', 'type': 'point', 'position': [-.3, -.55, .45],
                         'color': [1, .9, .8], 'intensity': .65},
                        {'id': 'rim', 'type': 'point', 'position': [.35, .3, .35],
                         'color': [.7, .82, 1], 'intensity': .38}]
    source['camera'].update(CAMERAS['front'])
    source['timeline'].update(duration=1.8, fps=12)
    provenance = {'sources': manifest['sources'][:2], 'retained': retained, 'mapping': record(trace),
        'template_sha256': anatomy['template_sha256'], 'crop': anatomy['crop'],
        'face_height_m': anatomy['face_height_m'], 'original_vertices': len(original),
        'retained_vertices': len(vertices), 'seam_appended_vertices': len(ancestry) - len(original),
        'original_triangles': len(anatomy['faces']), 'retained_triangles': len(faces),
        'source_corner_positions_exact': bool(np.array_equal(stored_anatomy['vertices'][stored_anatomy['faces']],
                                                            np.asarray(original, dtype=np.float32)[anatomy['faces']])),
        'corner_comparison': 'Saved PLY Float32 versus anatomical source coordinates packed Float32',
        'upstream_manifest': record(manifest_path),
        'uv_authoring': 'Cylindrical metric rest chart with appended duplicates only at the back seam'}
    path = uv[anatomy['landmark_vertices'][[280, 425, 423]]]
    stroke = {'stroke_id': 'right-cheek-copper', 'uv_path_m': path.tolist(), 'radius_m': .0045,
              'opacity': 1., 'base_color': [.55, .018, .008], 'roughness': .82}
    return source, provenance, stroke


def edit(service, action, field, requests):
    state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': [ENTITY],
        'action_id': action + '-owner', 'base_revision': service.store.source['revision']})
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, field: requests})


def author(service, output, stroke):
    source = service.store.snapshot(); part = active_geometry_parts(source['entities'][0])[0]
    retain(output / 'bind-domain.json', edit(service, 'bind-anatomical-rest-domain', 'surface_domains', [{
        'entity_id': ENTITY, 'part_id': 'anatomy', 'expected_mesh_sha256': part['artifact_sha256'],
        'uv_units': 'metres', 'metre_scale': [1, 1]}]))
    retain(output / 'rig.json', service.call('actor.rig', {'entity_id': ENTITY, 'actor_id': ACTOR,
        'body_plan': 'chain', 'joint_count': 2}))
    source = service.store.snapshot(); part = active_geometry_parts(source['entities'][0])[0]
    domain = read_surface_domain(service.store.project_dir, part['surface_domain'], entity_id=ENTITY, part_id='anatomy')
    retain(output / 'paint.json', edit(service, 'paint-owned-cheek', 'surface_strokes', [{
        'entity_id': ENTITY, 'part_id': 'anatomy', 'domain_id': domain['domain_id'],
        'expected_domain_sha256': part['surface_domain']['sha256'], 'op': 'add', 'stroke': stroke}]))
    motion = service.call('actor.retarget', {'actor_id': ACTOR, 'source_actor_id': ACTOR,
        'motion_id': 'two-joint-return', 'frames': [
            {'time': 0., 'pose': {}},
            {'time': .6, 'pose': {'joint_0': {'euler_deg': [2, -3, 2]}, 'joint_1': {'euler_deg': [6, 8, -6]}}},
            {'time': 1.2, 'pose': {'joint_0': {'euler_deg': [-2, 2, -2]}, 'joint_1': {'euler_deg': [-4, -6, 5]}}},
            {'time': 1.8, 'pose': {}}]})
    retain(output / 'motion.json', motion)
    source = service.store.snapshot(); target = _target(source, {'entity_id': ENTITY}, service.store.project_dir)
    fields = viseme_basis(target); names = ['open', 'round']; basis = np.array([fields[name] for name in names])
    weights = np.array([[0., 0.], [1., 0.], [.25, 1.], [0., 0.]])
    result = _author_clip(source, target, CONTROL_TIMES, basis, weights, names, service.store.project_dir,
        {'kind': 'authored-viseme-normal-mechanism', 'controls': 'Existing viseme_basis open and round',
         'speech_observation': False, 'source_template_sha256': TEMPLATE_SHA256},
        {'actor_id': ACTOR, 'body_motion_id': 'two-joint-return'})
    retain(output / 'viseme-authoring.json', result['result'])
    service.call('source.replace', {'source': result['source']})
    retain(output / 'normal-policy-bind.json', service.call('face.compose_body', {
        'actor_id': ACTOR, 'performance_id': result['result']['id'], 'body_motion_id': 'two-joint-return',
        'normal_policy': 'target_linear', 'expected_revision': service.store.source['revision']}))
    retain(output / 'authored-source.json', service.store.snapshot())


def inspect(source, snapshot, root):
    actor = source['actors'][ACTOR]; binding, arrays = read_composition(actor, root)
    # A retained native snapshot relocates its dependency paths. Evaluate the
    # declared source owner at that snapshot time, then compare the actual
    # retained PLY buffers. Do not mix source bindings with relocated records.
    context = dict(source, timeline=dict(source['timeline'], time=snapshot['timeline']['time']))
    rest, receipt = compose_actor_rest(actor, context, root)
    body_sample = receipt['body_sample']
    body = deform_mesh(actor['rest_mesh']['vertices'], actor['rest_mesh']['faces'], actor['rig'], actor['skin'],
        body_sample['pose'], normals=arrays['target_normals']['base'], root_translation=body_sample['root_translation'])
    entity = next(row for row in snapshot['entities'] if row['id'] == ENTITY)
    rows, checks, packed = [], {}, {}
    for part in active_geometry_parts(entity):
        value = _read(part, root); corners = np.asarray(part['actor_surface']['rest_vertex_indices'])
        protected = ~arrays['active'][corners]; label = part['id']
        p = np.asarray(body['vertices'], dtype=np.float32)[corners]
        n = np.asarray(body['normals'], dtype=np.float32)[corners]
        checks[label + '_protected_positions_exact'] = bool(np.array_equal(value['vertices'][protected], p[protected]))
        checks[label + '_protected_normals_exact'] = bool(np.array_equal(value['normals'][protected], n[protected]))
        material = snapshot['materials'][part['material']]
        maps = {key: file_sha256(Path(root) / spec['path']) for key, spec in material.get('textures', {}).items()}
        rows.append({'part_id': label, 'corners': len(corners), 'protected_corners': int(protected.sum()),
            'uv_sha256': digest(value['uv'].tolist()), 'rest_corners_sha256': digest(corners.tolist()),
            'position_sha256': digest(value['vertices'].tolist()), 'normal_sha256': digest(value['normals'].tolist()),
            'map_sha256': maps, 'material_id': part['material'],
            'body_only_max_displacement_m': float(np.linalg.norm(p - np.asarray(actor['rest_mesh']['vertices'])[corners], axis=1).max()),
            'face_only_max_displacement_m': float(np.linalg.norm(value['vertices'] - p, axis=1).max()),
            'protected_position_error_m': float(np.abs(value['vertices'][protected] - p[protected]).max()) if protected.any() else 0,
            'protected_normal_error': float(np.abs(value['normals'][protected] - n[protected]).max()) if protected.any() else 0})
        packed[label + '_positions'] = value['vertices']; packed[label + '_normals'] = value['normals']
        packed[label + '_uv'] = value['uv']; packed[label + '_rest_corners'] = corners
    uncontrolled = {}
    for entity in snapshot['entities']:
        if entity['id'] == ENTITY: continue
        for part in active_geometry_parts(entity):
            value = _read(part, root)
            uncontrolled[entity['id'] + '/' + str(part.get('id'))] = {
                'arrays': {key: digest(value[key].tolist()) for key in ('vertices', 'faces', 'normals', 'uv')},
                'material': part.get('material', entity.get('material'))}
    return {'source_revision': source['revision'], 'time_seconds': snapshot['timeline']['time'],
        'surface_binding_identity': actor['surface_binding']['identity'],
        'rest_mesh_sha256': digest(actor['rest_mesh']), 'skin_sha256': digest(actor['skin']),
        'normal_basis': copy.deepcopy(binding['normal_basis']), 'composition': receipt,
        'uncontrolled_source': copy.deepcopy(source['entities'][1:]), 'uncontrolled_compiled': uncontrolled, 'parts': rows,
        'checks': checks, 'passed': all(checks.values())}, packed


def render(service, output, label, camera):
    service.call('camera.set', camera); source = service.store.snapshot()
    job = service.call('render.start', {'settings': SETTINGS, 'wait': True, 'timeout': 360})
    if job['status'] != 'completed':
        raise AssertionError('Native render did not complete: ' + str(job))
    frame = service.call('frame.observe', {'job_id': job['id']}); directory = Path(job['output_dir'])
    shutil.copy2(frame['image_path'], output / (label + '.png'))
    shutil.copy2(directory / 'linear.exr', output / (label + '.exr'))
    retain(output / (label + '-source.json'), source)
    snapshot = json.loads((directory / 'snapshot.json').read_text())
    retain(output / (label + '-snapshot.json'), snapshot)
    retain(output / (label + '-native.json'), {'job': job, 'frame': frame, 'settings': SETTINGS, 'camera': camera})
    measured, arrays = inspect(source, snapshot, service.store.project_dir)
    retain(output / (label + '-measurement.json'), measured)
    np.savez_compressed(output / (label + '-arrays.npz'), **arrays)
    return measured


def worker(project, output, expected):
    if implementation_hash() != expected:
        raise ValueError('Portable worker application differs from the frozen source')
    service = StudioService(ProjectStore.open(project))
    try:
        measured = render(service, output, 'portable-front', CAMERAS['front'])
        source = service.store.snapshot()
        export = service.call('export.glb', {'path': str(output / 'portable-animated.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        retain(output / 'portable-export.json', export)
        samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, project, time=t)} for t in SAMPLE_TIMES]
        consumer = module('portable_face_normal_consumer', 'consume_face_normal_v051.py')
        geometry = consumer.compare_glb(source, samples, project, export['path'])
        material = consumer.compare_materials(source, samples[2]['snapshot'], project, export['path'])
        retain(output / 'portable-result.json', {'implementation_hash': implementation_hash(),
            'worker_pid': os.getpid(), 'measurement': measured, 'geometry_consumer': geometry,
            'material_consumer': material})
    finally:
        service.manager.close()


def run(output, expected):
    if implementation_hash() != expected:
        raise ValueError('Freeze the actual application before qualifying it')
    output.mkdir(parents=True, exist_ok=False); shutil.copy2(__file__, output / 'qualification-source.py')
    retain(output / 'contract.json', {'implementation_hash': expected, 'script': record(output / 'qualification-source.py'),
        'consumer_dependencies': [record(ROOT / 'tools' / name) for name in
            ('consume_face_normal_v051.py', 'qualify_surface_paint_v051.py', 'consume_asset_exports_v051.py')],
        'sample_times_seconds': SAMPLE_TIMES, 'control_times_seconds': CONTROL_TIMES,
        'settings': SETTINGS, 'cameras': CAMERAS, 'normal_policy': 'target_linear',
        'limits': {'position_max_m': .000001, 'normal_component_max': .000002,
                   'protected_position_max_m': 0., 'protected_normal_component_max': 0.,
                   'raw_return_mean': .00002, 'raw_return_max': .003},
        'clock': 'Existing timeline and composed actor APIs, authored viseme morph followed by two-joint skin',
        'scope': 'WP06 continuous shading-normal mechanism on one retained anatomical source',
        'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False})
    project = output / 'project'; source, provenance, stroke = specimen(project)
    retain(output / 'source-provenance.json', provenance); retain(output / 'stroke.json', stroke)
    service = StudioService(ProjectStore.create(project, source=source))
    try:
        author(service, output, stroke); source = service.store.snapshot()
        samples, measurements = [], []
        for index, time in enumerate(SAMPLE_TIMES):
            service.call('timeline.set', {'time': time})
            current = service.store.snapshot(); snapshot = prepare_snapshot(current, project)
            samples.append({'time_seconds': time, 'snapshot': snapshot})
            measurement, arrays = inspect(current, snapshot, project); measurements.append(measurement)
            retain(output / ('sample-' + str(index) + '-measurement.json'), measurement)
            retain(output / ('sample-' + str(index) + '-snapshot.json'), snapshot)
            np.savez_compressed(output / ('sample-' + str(index) + '-arrays.npz'), **arrays)
        retain(output / 'sample-measurements.json', measurements)
        for time, label in ((0., 'rest'), (.43, 'interior'), (.6, 'open'), (1.2, 'round'), (1.8, 'return')):
            service.call('timeline.set', {'time': time})
            render(service, output, label + '-front', CAMERAS['front'])
            if label == 'open': render(service, output, label + '-oblique', CAMERAS['oblique'])
        service.call('timeline.set', {'time': .43}); service.call('camera.set', CAMERAS['front'])
        export = service.call('export.glb', {'path': str(output / 'animated.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        retain(output / 'animated-export.json', export)
        posed = service.call('export.glb', {'path': str(output / 'posed.glb'),
            'export_mode': 'static_snapshot', 'candidate_only': True})
        retain(output / 'posed-export.json', posed)
        consumer = module('face_normal_consumer', 'consume_face_normal_v051.py')
        geometry = consumer.compare_glb(source, samples, project, export['path'])
        material = consumer.compare_materials(source, samples[2]['snapshot'], project, export['path'])
        retain(output / 'glb-consumer.json', geometry); retain(output / 'material-consumer.json', material)
        retain(output / 'video-source.json', service.store.snapshot())
        video = service.call('export.video', {'path': str(output / 'native-continuous.mp4'),
            'settings': {**SETTINGS, 'spp': 16, 'duration': 2., 'fps': 12, 'start': 0,
                'keep_linear': True, 'reconstruction': 'off', 'temporal_samples': 1},
            'wait': True, 'timeout': 1800})
        retain(output / 'video-export.json', video)
        if video['status'] not in {'completed', 'candidate'}:
            raise AssertionError('Native continuous export failed: ' + str(video))
        service.call('timeline.set', {'time': 1.8})
        bundled = service.call('project.bundle', {'path': str(output / 'face-normal.imaginery.zip'), 'candidate_only': True})
        retain(output / 'bundle.json', bundled)
        archive = module('face_normal_archive', 'consume_asset_exports_v051.py'); restored = output / 'portable-project'
        retain(output / 'portable-archive.json', archive.restore_archive(Path(bundled['path']), restored))
        env = dict(os.environ); env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
        with (output / 'portable-worker.log').open('w') as log:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(restored),
                '--output', str(output), '--expected-implementation', expected], env=env,
                cwd=restored, stdout=log, stderr=subprocess.STDOUT, timeout=420)
        if process.returncode:
            raise AssertionError('Fresh interpreter failed: see portable-worker.log')
        portable = json.loads((output / 'portable-result.json').read_text())
        first, last = measurements[0], measurements[-1]
        checks = {'source_corner_positions_exact': provenance['source_corner_positions_exact'],
            'native_protected_ownership': all(row['passed'] for row in measurements),
            'independent_off_key_glb': geometry['passed'], 'independent_glb_material': material['passed'],
            'portable_geometry': portable['geometry_consumer']['passed'],
            'portable_material': portable['material_consumer']['passed'],
            'fresh_worker': portable['worker_pid'] != os.getpid(),
            'implementation_unchanged': implementation_hash() == expected == portable['implementation_hash'],
            'native_video_complete': video['status'] in {'completed', 'candidate'},
            'body_motion_exercised': max(part['body_only_max_displacement_m'] for row in measurements for part in row['parts']) >= .005,
            'two_joint_rotations_exercised': any(all(np.linalg.norm(np.asarray(joint['rotation'])[:3]) > .01
                for joint in row['composition']['body_sample']['pose'].values()) for row in measurements),
            'visible_facial_displacement': max(row['composition']['max_facial_displacement_m'] for row in measurements) >= .005}
        for key in ('surface_binding_identity', 'rest_mesh_sha256', 'skin_sha256', 'normal_basis', 'uncontrolled_source', 'uncontrolled_compiled'):
            checks[key + '_through_time'] = all(row[key] == first[key] for row in measurements)
            checks['portable_' + key] = portable['measurement'][key] == last[key]
        for index, part in enumerate(first['parts']):
            label = part['part_id']
            for key in ('uv_sha256', 'rest_corners_sha256', 'map_sha256'):
                checks[label + '_' + key + '_through_time'] = all(row['parts'][index][key] == part[key] for row in measurements)
            for key in ('position_sha256', 'normal_sha256', 'uv_sha256', 'map_sha256'):
                checks[label + '_return_' + key] = last['parts'][index][key] == part[key]
                checks[label + '_portable_' + key] = portable['measurement']['parts'][index][key] == last['parts'][index][key]
        import mitsuba as mi
        raw = [np.asarray(mi.Bitmap(str(output / name))) for name in ('rest-front.exr', 'return-front.exr', 'portable-front.exr')]
        raw_comparisons = {}
        for label, image in zip(('return', 'portable'), raw[1:]):
            error = np.abs(image - raw[0]); raw_comparisons[label] = {'mean': float(error.mean()), 'max': float(error.max())}
            checks[label + '_raw_frame'] = float(error.mean()) <= .00002 and float(error.max()) <= .003
        result = {'passed': all(checks.values()), 'checks': checks, 'raw_comparisons': raw_comparisons,
            'implementation_hash': expected, 'tool_sha256': file_sha256(__file__),
            'scope': 'Continuous target-normal interpolation then two-joint skin, protected source paint, native frames and fresh portable GLB replay',
            'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False}
        retain(output / 'summary.json', result)
        if not result['passed']: raise AssertionError(checks)
        return result
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-implementation', required=True)
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args()
    if args.worker: worker(args.worker.resolve(), args.output.resolve(), args.expected_implementation)
    else: print(json.dumps(run(args.output.resolve(), args.expected_implementation)))


if __name__ == '__main__':
    main()

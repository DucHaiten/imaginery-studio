"""Observe a source-owned region extension through the ordinary Studio paths.

Every attempt pins its code, source, dependencies and explicit presentation
overrides. Native images, animated GLB, a fresh portable process and the actual
video decoder are consumers; no automated result assigns visual acceptance.
"""
from __future__ import annotations

import argparse
import copy
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np

from imaginery.provenance import DependencyClosure, file_sha256, freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json

TOOLS = Path(__file__).resolve().parent
HELPERS = ('consume_material_coordinates_v051.py', 'consume_face_normal_v051.py',
           'qualify_character_hair_v051.py', 'consume_asset_exports_v051.py',
           'qualify_character_refinement_v051.py', 'compare_character_appearance_reopen_v051.py',
           'qualify_ocular_region_v051.py', 'consume_oral_media_v051.py')


def require(value, message):
    if not value:
        raise ValueError(message)


def save(path, value):
    path = Path(path)
    require(not path.exists(), 'Retain earlier output and choose a fresh attempt: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def record(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


def helper(name):
    spec = importlib.util.spec_from_file_location('region_check_' + Path(name).stem, TOOLS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def begin(args):
    project, output = args.project.resolve(), args.output.resolve()
    require(implementation_hash() == args.expected_app, 'Application differs from the frozen implementation')
    require(not output.is_relative_to(project) and not project.is_relative_to(output),
            'Observation output must be separate from the authored project')
    output.mkdir(parents=True, exist_ok=False)
    source = ProjectStore.open(project).snapshot()
    config = json.loads(args.config.read_text())
    inputs = [record(__file__), record(args.config), record(project / 'project.json')]
    if (project / 'history/undo.json').is_file():
        inputs.append(record(project / 'history/undo.json'))
    inputs += [record(TOOLS / name) for name in HELPERS]
    inputs += DependencyClosure(source, project).manifest()
    basis = {'application_sha256': args.expected_app, 'operation': args.operation,
             'inputs': inputs, 'source': record(project / 'project.json'),
             'configuration': config, 'visual_acceptance_claimed': False}
    save(output / 'invocation.json', basis)
    return project, output, source, config, basis


def unchanged(basis):
    return (implementation_hash() == basis['application_sha256'] and
            all(Path(row['path']).is_file() and file_sha256(row['path']) == row['sha256']
                for row in basis['inputs']))


def author(args):
    """Apply the ordinary continuation and its related support placement."""
    original_project, output, source, config, basis = begin(args)
    project = output / 'project'
    captured = freeze_source(source, original_project, project / 'input')
    save(project / 'project.json', captured['source'])
    save(output / 'capture.json', {key: value for key, value in captured.items() if key != 'source'})
    service = StudioService(ProjectStore.open(project))
    try:
        before = service.store.snapshot()
        request = copy.deepcopy(config['extension_request'])
        actor_id = request['actor_id']
        old_actor = before['actors'][actor_id]
        request.update(expected_revision=before['revision'],
                       expected_rest_mesh_identity=old_actor['skin']['mesh_identity'])
        save(output / 'extension-request.json', request)
        result = service.call('actor.extend_region', request)
        save(output / 'extension-result.json', result)
        extended = service.store.snapshot()
        actor = extended['actors'][actor_id]
        count = len(old_actor['rest_mesh']['vertices'])
        faces = len(old_actor['rest_mesh']['faces'])
        from imaginery.face_body_composition import _read as read_face
        from imaginery.actor_region_extension import validate_extension
        from imaginery.actor_surface import evaluate_actor
        from imaginery.assets import _entity_matrix
        from imaginery.physics import entity_meshes, scene_transforms
        from imaginery.meshes import active_geometry_parts
        groups = validate_extension(actor, project)
        _, old_face = read_face(old_actor, project)
        _, new_face = read_face(actor, project)
        old_entity = next(e for e in before['entities'] if e['id'] == actor['entity_id'])
        new_entity = next(e for e in extended['entities'] if e['id'] == actor['entity_id'])
        checks = {
            'one_extension_revision': extended['revision'] == before['revision'] + 1,
            'old_faces_exact': actor['rest_mesh']['faces'][:faces] == old_actor['rest_mesh']['faces'],
            'old_parts_exact': actor['rest_mesh']['parts'][:-1] == old_actor['rest_mesh']['parts'],
            'old_geometry_parts_exact': active_geometry_parts(new_entity)[:-1] == active_geometry_parts(old_entity),
            'old_materials_exact': all(extended['materials'][k] == value for k, value in before['materials'].items()),
            'unrelated_entities_exact': [e for e in before['entities'] if e['id'] != actor['entity_id']] ==
                                        [e for e in extended['entities'] if e['id'] != actor['entity_id']],
            'attachments_exact': before.get('actor_attachments') == extended.get('actor_attachments'),
            'timeline_exact': before['timeline'] == extended['timeline'],
            'source_clock_exact': np.array_equal(old_face['times'], new_face['times']),
            'source_coefficients_exact': np.array_equal(old_face['weights'], new_face['weights']),
            'old_face_basis_exact': np.array_equal(old_face['basis'], new_face['basis'][:, :count]),
            'old_face_active_exact': np.array_equal(old_face['active'], new_face['active'][:count]),
        }
        for name in ('vertices', 'normals', 'uv'):
            checks['old_rest_' + name + '_exact'] = np.array_equal(actor['rest_mesh'][name][:count], old_actor['rest_mesh'][name])
        for name in ('joint_indices', 'weights'):
            checks['old_skin_' + name + '_exact'] = actor['skin'][name][:count] == old_actor['skin'][name]
        for name in ('rig', 'motions', 'pose', 'root_translation', 'deformation'):
            checks[name + '_exact'] = actor.get(name) == old_actor.get(name)
        require(all(checks.values()), 'Continuation changed retained authored source')
        new_part = next(p for p in actor['rest_mesh']['parts'] if p['id'] == request['part_id'])
        first, size = new_part['vertex_start'], new_part['vertex_count']
        matrix = _entity_matrix(new_entity)
        measurements = []
        for seconds in config['sample_times']:
            prior_context = dict(before, timeline=dict(before['timeline'], time=seconds))
            context = dict(extended, timeline=dict(extended['timeline'], time=seconds))
            prior = evaluate_actor(old_actor, prior_context, project)
            current = evaluate_actor(actor, context, project)
            positions, normals = np.asarray(current['vertices']), np.asarray(current['normals'])
            max_gap = max(float(np.linalg.norm(positions[group] - positions[group[0]], axis=1).max()) for group in groups)
            max_normal = max(float(np.abs(normals[group] - normals[group[0]]).max()) for group in groups)
            world = positions[first:first + size] @ matrix[:3, :3].T + matrix[:3, 3]
            row = {'time_seconds': seconds,
                   'old_posed_positions_exact': np.array_equal(positions[:count], prior['vertices']),
                   'maximum_join_gap_m': max_gap, 'maximum_join_normal_component_difference': max_normal,
                   'extension_minimum_world_z_m': float(world[:, 2].min()),
                   'extension_maximum_world_z_m': float(world[:, 2].max())}
            row['passed'] = row['old_posed_positions_exact'] and max_gap <= .000001 and max_normal <= .000001
            measurements.append(row)
            print(json.dumps({'stage': 'source-seam', **row}), flush=True)
        require(all(row['passed'] for row in measurements), 'Native source or seam continuity changed')
        # The retained diagnostic support is related to the new lower body.
        # Move only its root translation, keeping its geometry and material.
        support_id = config['support_entity_id']
        support = next(e for e in extended['entities'] if e['id'] == support_id)
        require(not support.get('parent') and support.get('visible', True), 'Support needs a visible root entity')
        transforms, _ = scene_transforms(extended)
        meshes, unsupported = entity_meshes(support, project)
        require(not unsupported and bool(meshes), 'Support geometry cannot be measured')
        transform = transforms[support_id]
        points = np.concatenate([np.asarray(mesh['vertices']) @ transform[:3, :3].T + transform[:3, 3] for mesh in meshes])
        top = float(points[:, 2].max())
        target = min(row['extension_minimum_world_z_m'] for row in measurements)
        position = list(support.get('position', [0., 0., 0.]))
        position[2] += target - top
        support_request = {'id': support_id, 'patch': {'position': position}, 'expected_revision': extended['revision']}
        save(output / 'support-request.json', support_request)
        support_result = service.call('entity.update', support_request)
        save(output / 'support-result.json', support_result)
        after = service.store.snapshot()
        expected = copy.deepcopy(extended)
        next(e for e in expected['entities'] if e['id'] == support_id)['position'] = position
        expected['revision'] = after['revision']
        require(after == expected, 'Support placement changed unrelated source')
        support_proof = {'support_entity_id': support_id, 'previous_top_z_m': top, 'final_top_z_m': target,
                         'vertical_translation_m': target - top, 'old_geometry_and_material_exact': True,
                         'placement_samples': [{**row, 'support_gap_m': row['extension_minimum_world_z_m'] - target}
                                               for row in measurements],
                         'source_owned_edit': 'entity.update root position only; support stays visible',
                         'sampled_nonpenetration': all(row['extension_minimum_world_z_m'] >= target - .000001 for row in measurements)}
        save(output / 'support-placement.json', support_proof)
        save(output / 'source-preservation.json', {'passed': True, 'checks': checks,
             'old_vertex_count': count, 'old_triangle_count': faces, 'seam_samples': measurements,
             'support_is_the_only_related_entity_change': True, 'support_geometry_and_material_exact': True})
        require(unchanged(basis), 'Predecessor or implementation changed during authoring')
        report = {'passed': True, 'project': str(project), 'source': record(project / 'project.json'),
                  'application_sha256': args.expected_app, 'extension': result,
                  'source_preservation': record(output / 'source-preservation.json'),
                  'support_placement': record(output / 'support-placement.json'),
                  'original_inputs_unchanged': True, 'visual_acceptance_claimed': False}
        save(output / 'result.json', report)
        return report
    finally:
        service.manager.close()


def observation(source, project, output, config):
    destination = output / 'observation-project'
    capture = freeze_source(source, project, destination / 'input')
    save(destination / 'project.json', capture['source'])
    save(output / 'capture.json', {key: value for key, value in capture.items() if key != 'source'})
    service = StudioService(ProjectStore.open(destination))
    before = service.store.snapshot()
    expected = copy.deepcopy(before)
    for entity_id in config.get('hidden_entities', []):
        entity = next((e for e in expected['entities'] if e['id'] == entity_id), None)
        require(entity is not None, 'Observation visibility override names a missing entity')
        service.call('entity.update', {'id': entity_id, 'patch': {'visible': False}})
        entity['visible'] = False
    after = service.store.snapshot()
    expected['revision'] = after['revision']
    require(after == expected, 'Visibility observation changed other source fields')
    save(output / 'presentation-overrides.json', {'hidden_entities': config.get('hidden_entities', []),
        'reason': config.get('presentation_reason'), 'only_visibility_and_revision_changed': True,
        'authored_source_unchanged': True})
    return service


def one_frame(service, output, item, settings):
    service.call('camera.set', item['camera'])
    service.call('timeline.set', {'patch': {'time': item['time_seconds'], 'evaluate': True}})
    render_source = service.store.snapshot()
    started = time.monotonic()
    result = service.call('render.start', {'settings': settings, 'wait': True, 'timeout': 900})
    save(output / 'job.json', result)
    require(result['status'] == 'completed', 'Native observation did not complete')
    frame = service.call('frame.observe', {'job_id': result['id']})
    directory = Path(result['output_dir'])
    shutil.copyfile(frame['image_path'], output / 'frame.png')
    shutil.copyfile(directory / 'linear.exr', output / 'linear.exr')
    metadata = json.loads((directory / 'frame.json').read_text())
    snapshot = json.loads((directory / 'snapshot.json').read_text())
    checks = {'finite': metadata['finite'] is True,
        'requested_threads': metadata['renderer']['thread_count'] == settings['threads']
            and metadata['renderer']['thread_configuration']['request_honored'] is True,
        'dimensions': metadata['dimensions'] == [settings['width'], settings['height']],
        'raw_native': metadata['settings']['denoise'] is False,
        'source_clock': snapshot['timeline']['time'] == item['time_seconds'],
        'source_camera': metadata['camera'] == snapshot['camera'] == render_source['camera'],
        'observation_preserved': render_source == service.store.snapshot()}
    receipt = {'passed': all(checks.values()), 'checks': checks, 'observation': item,
        'png': record(output / 'frame.png'), 'linear_exr': record(output / 'linear.exr'),
        'metadata': record(directory / 'frame.json'), 'snapshot': record(directory / 'snapshot.json'),
        'elapsed_seconds': time.monotonic() - started}
    save(output / 'receipt.json', receipt)
    require(receipt['passed'], 'Native observation differs from its requested conditions')
    return receipt


def render(args):
    project, output, source, config, basis = begin(args)
    service = None
    try:
        service = observation(source, project, output, config)
        rows = []
        for item in config['observations']:
            require(Path(item['name']).name == item['name'], 'Invalid observation name')
            row = one_frame(service, output / item['name'], item, config['settings'])
            rows.append(row)
            print(json.dumps({'observation': item['name'], 'seconds': row['elapsed_seconds']}), flush=True)
        result = {'passed': all(row['passed'] for row in rows) and unchanged(basis),
            'application_sha256': args.expected_app, 'source': basis['source'],
            'observations': rows, 'original_inputs_unchanged': unchanged(basis),
            'visual_acceptance_claimed': False}
        save(output / 'result.json', result)
        require(result['passed'], 'Render source or code changed during observation')
        return result
    finally:
        if service is not None:
            service.manager.close()


def samples(source, project, output, times):
    result = []
    for index, seconds in enumerate(times):
        snapshot = prepare_snapshot(source, project, time=seconds)
        save(output / ('snapshot-%02d.json' % index), snapshot)
        result.append({'time_seconds': seconds, 'snapshot': snapshot})
        print(json.dumps({'sample': index, 'time_seconds': seconds}), flush=True)
    return result


def compare_support(source, project, glb_path, support_id):
    """Decode the related rigid support from the actual animated delivery."""
    from pygltflib import GLTF2
    consumer = helper('consume_asset_exports_v051.py')
    support = next(e for e in source['entities'] if e['id'] == support_id)
    require(not support.get('parent'), 'Support comparison expects its declared root placement')
    projection = copy.deepcopy(source)
    projection.update(entities=[copy.deepcopy(support)], actors={}, actor_attachments={}, timeline={})
    expected_parts = consumer.source_geometry(projection, project)
    gltf = GLTF2().load(str(glb_path))
    nodes = consumer.gltf_nodes(gltf)
    consumed, reports = set(), []
    for index, node_row in nodes.items():
        node = node_row['node']
        if (node.extras or {}).get('imaginery_entity_id') != support_id:
            continue
        require(node.mesh is not None and node.skin is None, 'Support changed its rigid mesh ownership')
        ancestors, cursor = {index}, node_row['parent_index']
        while cursor is not None:
            ancestors.add(cursor); cursor = nodes[cursor]['parent_index']
        require(not any(channel.target.node in ancestors for animation in gltf.animations or []
                        for channel in animation.channels), 'Support unexpectedly has an animated placement')
        for primitive in gltf.meshes[node.mesh].primitives:
            extra = primitive.extras or {}
            key = (extra.get('source_entity_id'), extra.get('source_part_id'))
            require(key in expected_parts and key not in consumed and not primitive.targets
                    and primitive.mode in (None, 4), 'Support primitive correspondence changed')
            consumed.add(key); row = expected_parts[key]
            positions = consumer.accessor(gltf, primitive.attributes.POSITION)
            faces = consumer.accessor(gltf, primitive.indices).reshape(-1, 3)
            normals = consumer.accessor(gltf, primitive.attributes.NORMAL)
            uv = consumer.accessor(gltf, primitive.attributes.TEXCOORD_0)
            require(faces.shape == row['faces'].shape and faces.dtype.kind == 'u'
                    and int(faces.max()) < len(positions), 'Support triangle dimensions or indices changed')
            expected_matrix = consumer.CONVERSION @ row['world']
            expected = row['vertices'] @ expected_matrix[:3, :3].T + expected_matrix[:3, 3]
            actual_matrix = node_row['world']
            actual = positions @ actual_matrix[:3, :3].T + actual_matrix[:3, 3]
            expected_normals = row['normals'] @ np.linalg.inv(expected_matrix[:3, :3])
            actual_normals = normals @ np.linalg.inv(actual_matrix[:3, :3])
            expected_normals /= np.linalg.norm(expected_normals, axis=1)[:, None]
            actual_normals /= np.linalg.norm(actual_normals, axis=1)[:, None]
            checks = {
                'world_positions': consumer.compare_values(actual[faces], expected[row['faces']], .000001, vectors=True),
                'world_normals': consumer.compare_values(actual_normals[faces], expected_normals[row['faces']], .000002),
                'source_uv': consumer.compare_values(uv[faces], row['uv'][row['faces']], .0000001),
            }
            reports.append({'binding': list(key), 'source': consumer.source_record(row),
                            'node_index': index, 'checks': checks,
                            'passed': all(value['passed'] for value in checks.values())})
    passed = consumed == set(expected_parts) and all(row['passed'] for row in reports)
    return {'schema': 'imaginery.independent-region-support-consumer.v1', 'passed': passed,
            'support_entity_id': support_id, 'glb': record(glb_path), 'parts': reports,
            'complete_source_part_coverage': consumed == set(expected_parts),
            'scope': 'Source PLY decoded with Trimesh; GLB accessors and static world placement independently decoded inside the actual animated delivery. Material channels checked by the companion material consumer.'}


def reopen(args):
    request = json.loads(args.request.read_text())
    output = Path(request['output']); output.mkdir(parents=True, exist_ok=False)
    require(implementation_hash() == request['application_sha256'], 'Portable worker has a different application')
    project = output / 'project'
    archive = helper('consume_asset_exports_v051.py').restore_archive(Path(request['archive']), project)
    save(output / 'archive.json', archive)
    require(archive['passed'], 'Portable member verification failed')
    source = ProjectStore.open(project).snapshot()
    closure = DependencyClosure(source, project).manifest()
    require(all(Path(row['path']).is_relative_to(project) for row in closure), 'Portable source has external dependencies')
    speech = [file_sha256(project / item['alignment_path']) == item['alignment_sha256']
        and file_sha256(project / item['path']) == item['sha256']
        for item in source.get('media_assets', {}).values() if item.get('alignment_path')]
    require(speech and all(speech), 'Portable speech dependencies changed')
    rows = samples(source, project, output / 'samples', request['times'])
    fingerprinter = helper('qualify_character_refinement_v051.py').native_fingerprints
    fingerprints = [fingerprinter(row['snapshot'], project) for row in rows]
    service = observation(source, project, output / 'native', request['config'])
    try:
        rendered = one_frame(service, output / 'native' / 'portable',
            request['config']['portable_observation'], request['config']['settings'])
    finally:
        service.manager.close()
    result = {'passed': True, 'pid': os.getpid(), 'application_sha256': implementation_hash(),
        'project': str(project), 'archive_members': len(archive['members']), 'dependencies': closure,
        'speech_references_exact': True, 'native_fingerprints': fingerprints, 'render': rendered}
    save(output / 'result.json', result)
    return result


def delivery(args):
    project, output, source, config, basis = begin(args)
    service = None
    try:
        rows = samples(source, project, output / 'samples', config['sample_times'])
        service = StudioService(ProjectStore.open(project))
        glb = service.call('export.glb', {'path': str(output / 'extended-character.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        save(output / 'glb-export.json', glb)
        coordinates = helper('consume_material_coordinates_v051.py')
        hair = helper('qualify_character_hair_v051.py')
        consumers = {
            'parent': coordinates.compare_glb(source, rows, project, glb['path'], scope='parent_geometry_with_attachments'),
            'attachments': hair.compare_attachments(source, rows, project, glb['path']),
            'materials': hair.compare_card_materials(source, rows[0]['snapshot'], project, glb['path']),
            'support': compare_support(source, project, glb['path'], config['support_entity_id'])}
        for name, result in consumers.items():
            save(output / ('independent-' + name + '.json'), result)
        require(all(result['passed'] for result in consumers.values()), 'Independent GLB consumer failed')
        bundle = service.call('project.bundle', {'path': str(output / 'extended-character.imaginery.zip'),
            'candidate_only': True})
        save(output / 'bundle-export.json', bundle)
        request = {'application_sha256': args.expected_app, 'archive': bundle['path'],
            'output': str(output / 'reopened'), 'times': config['sample_times'], 'config': config}
        save(output / 'reopen-request.json', request)
        with (output / 'reopen.log').open('w') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'reopen',
                '--request', str(output / 'reopen-request.json')], stdout=log, stderr=subprocess.STDOUT,
                env=dict(os.environ))
            process.wait(timeout=1800)
        require(process.returncode == 0, 'Fresh portable process failed; inspect reopen.log')
        portable = json.loads((output / 'reopened/result.json').read_text())
        fingerprinter = helper('qualify_character_refinement_v051.py').native_fingerprints
        comparisons = [{'time_seconds': row['time_seconds'], 'exact': fingerprinter(row['snapshot'], project) == value}
            for row, value in zip(rows, portable['native_fingerprints'])]
        require(len(comparisons) == len(rows) and all(row['exact'] for row in comparisons), 'Portable native meshes or materials differ')
        observed = observation(source, project, output / 'native', config)
        try:
            original = one_frame(observed, output / 'native' / 'original', config['portable_observation'], config['settings'])
        finally:
            observed.manager.close()
        exact_images = {name: original[name]['sha256'] == portable['render'][name]['sha256'] for name in ('png', 'linear_exr')}
        checks = {'all_independent_glb_consumers': True, 'portable_native_arrays_and_materials_exact': True,
            'portable_png_and_exr_byte_exact': all(exact_images.values()),
            'fresh_process': portable['pid'] != os.getpid(), 'original_inputs_unchanged': unchanged(basis)}
        result = {'passed': all(checks.values()), 'checks': checks, 'application_sha256': args.expected_app,
            'source': basis['source'], 'glb': record(glb['path']), 'archive': record(bundle['path']),
            'sample_times': config['sample_times'], 'portable_comparisons': comparisons,
            'portable_image_checks': exact_images, 'portable_archive_members': portable['archive_members'],
            'portable_project': portable['project'], 'visual_acceptance_claimed': False}
        save(output / 'result.json', result)
        require(result['passed'], 'Portable delivery did not match the declared conditions')
        return result
    finally:
        if service is not None:
            service.manager.close()


def motion(args):
    project, output, source, config, basis = begin(args)
    service = None
    try:
        service = observation(source, project, output, config)
        service.call('camera.set', config['camera'])
        source_observed = service.store.snapshot()
        settings = config['settings']; fps = Fraction(str(settings['fps']))
        count = config['frame_count']; duration = Fraction(count, 1) / fps
        require(float(duration) == settings['duration'] and settings['start'] == 0, 'Motion clock differs')
        result = service.call('export.video', {'path': str(output / 'r2-motion.mp4'), 'settings': settings,
            'wait': True, 'timeout': 7200})
        save(output / 'export.json', result)
        require(result['status'] in ('candidate', 'completed'), 'Native R2 export failed')
        sequence = json.loads((output / 'r2-motion-frames/sequence.json').read_text())
        require(sequence['status'] == 'completed' and len(sequence['frames']) == count, 'Native frame count differs')
        media = helper('consume_oral_media_v051.py')
        speech = helper('qualify_ocular_region_v051.py').retained_audio(source, project)
        video = result.get('output_path') or result['result']['output_path']
        mux = media.mux_audio(video, speech, output / 'r2-motion-speech.mp4', float(duration))
        save(output / 'media.json', mux)
        require(mux['passed'], 'Actual picture/audio consumer failed')
        decoded = mux['decoded_native_video']
        require(decoded['frame_count'] == count, 'Actual decoded frame count differs')
        expected_parts = sum(len(actor['rest_mesh']['parts']) for actor in source['actors'].values()) + len(source.get('actor_attachments', {}))
        frames = []
        for index, (row, presented) in enumerate(zip(sequence['frames'], decoded['frames'])):
            metadata = json.loads(Path(row['metadata']).read_text())
            reconstruction = metadata['reconstruction']; guides = reconstruction['guides']
            clock = Fraction(index, 1) / fps
            checks = {'clock': row['time'] == float(clock),
                'presentation_clock': Fraction(presented['pts']) * Fraction(presented['time_base']) == clock,
                'finite': metadata['finite'] is True,
                'native_threads': metadata['renderer']['thread_count'] == settings['threads']
                    and metadata['renderer']['thread_configuration']['request_honored'] is True,
                'deforming_parts': index == 0 or len(guides['deforming_correspondences']) == expected_parts,
                'real_history_reuse': index == 0 or reconstruction['result']['temporal']['accepted_pixels'] > 0,
                'oidn_excluded_from_history': reconstruction['spatial_resolver']['history_feedback'] is False,
                'png_exact': file_sha256(metadata['paths']['png']) == row['sha256']}
            frames.append({'index': index, 'time_seconds': float(clock), 'passed': all(checks.values()),
                'checks': checks, 'metadata': record(row['metadata']), 'temporal': reconstruction['result']['temporal']})
        checks = {'all_frames': all(row['passed'] for row in frames), 'media': mux['passed'],
            'source_preserved': service.store.snapshot() == source_observed, 'original_inputs_unchanged': unchanged(basis)}
        report = {'passed': all(checks.values()), 'checks': checks, 'application_sha256': args.expected_app,
            'source': basis['source'], 'frames': frames, 'frame_count': count, 'fps': str(fps),
            'expected_deforming_parts': expected_parts, 'settings': settings,
            'speech_video': record(output / 'r2-motion-speech.mp4'), 'visual_acceptance_claimed': False}
        save(output / 'result.json', report)
        require(report['passed'], 'Motion consumer failed')
        return report
    finally:
        if service is not None:
            service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['author', 'render', 'delivery', 'motion', 'reopen'])
    parser.add_argument('--project', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--expected-app')
    parser.add_argument('--request', type=Path)
    args = parser.parse_args()
    try:
        result = globals()[args.operation](args)
        print(json.dumps({'passed': result['passed'], 'operation': args.operation}), flush=True)
    except Exception as error:
        if args.output and args.output.is_dir() and not (args.output / 'failure.json').exists():
            save(args.output / 'failure.json', {'type': type(error).__name__, 'message': str(error)})
        raise


if __name__ == '__main__':
    main()

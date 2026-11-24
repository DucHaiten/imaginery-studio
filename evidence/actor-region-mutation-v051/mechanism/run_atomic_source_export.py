#!/usr/bin/env python3
"""Actual bounded before/reject/after consumers; no application or test edits."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import time
import traceback

import numpy as np
from pygltflib import GLTF2

from imaginery.actor_normal_correction import read as read_normals
from imaginery.actor_region_extension import validate_extension
from imaginery.actors import forward_kinematics
from imaginery.provenance import DependencyClosure, implementation_hash
from imaginery.snapshot import prepare_snapshot
from imaginery.store import digest
from consume_face_normal_v051 import _accessor
from consume_material_coordinates_v051 import compare_glb
from test_actor_region_extension_v051 import full_source
from test_face_normal_v051 import composed_scene

ROOT = Path(__file__).resolve().parent
APP = Path('/home/agent/imaginery-0aea-fix')
PROJECT = ROOT / 'project'
EXPECTED_APP = 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'
TIMES = [0., .437, 1., 1.277, 2.]


def write(relative, value):
    path = ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    return path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size}


def inventory(root):
    return {str(p.relative_to(root)): {'sha256': sha(p), 'bytes': p.stat().st_size}
            for p in sorted(root.rglob('*')) if p.is_file()}


def take_state(service):
    source = service.store.snapshot()
    return {'source': source, 'history': copy.deepcopy(service.store.history),
            'redo': copy.deepcopy(service.store.redo_stack), 'files': inventory(PROJECT)}


def state_checks(service, before):
    current = service.store.snapshot()
    disk_source = json.loads((PROJECT / 'project.json').read_text())
    return {'source_exact': current == before['source'],
            'persisted_source_exact': disk_source == before['source'],
            'revision_exact': current['revision'] == before['source']['revision'],
            'timeline_exact': current['timeline'] == before['source']['timeline'],
            'history_exact': service.store.history == before['history'],
            'redo_exact': service.store.redo_stack == before['redo'],
            'all_project_files_exact': inventory(PROJECT) == before['files']}


def prepare_samples(service, phase):
    samples = []
    source = service.store.snapshot()
    for index, seconds in enumerate(TIMES):
        snapshot = prepare_snapshot(source, PROJECT, time=seconds)
        path = write(f'samples/{phase}-{index:02}.json', snapshot)
        samples.append({'time_seconds': seconds, 'snapshot': snapshot,
                        'snapshot_identity': identity(path)})
    return samples


def export_public(service, phase):
    arguments = {'path': str(ROOT / 'exports' / (phase + '.glb')),
                 'export_mode': 'animated', 'candidate_only': True}
    started = time.monotonic()
    response = service.call('export.glb', arguments)
    path = Path(response['path'])
    receipt = {'schema': 'imaginery.atomic-public-export.v1', 'passed': path.is_file(),
               'operation': 'StudioService.call(export.glb)', 'arguments': arguments,
               'elapsed_seconds': time.monotonic() - started, 'response': response,
               'artifact': identity(path), 'phase': phase}
    write(f'receipts/export-{phase}.json', receipt)
    if not receipt['passed']:
        raise AssertionError('Public export did not produce its actual GLB')
    return path, receipt


def operations(actor):
    fk = forward_kinematics(actor['rig'], root_translation=[.1, 0, 0])
    joint = actor['rig']['joints'][-1]['id']
    position = np.asarray(fk['world_matrices'][joint])[:3, 3].tolist()
    return [
        ('root_translation', 'actor.pose', {'actor_id': 'ribbon-actor', 'root_translation': [.1, 0, 0]}),
        ('joint_pose', 'actor.pose', {'actor_id': 'ribbon-actor', 'pose': {'joint_0': {'euler_deg': [4, 0, 0]}}}),
        ('sampled_motion_pose', 'actor.pose', {'actor_id': 'ribbon-actor', 'motion_id': 'bend', 'time': 1.}),
        ('ik', 'actor.ik', {'actor_id': 'ribbon-actor', 'targets': [{'joint_id': joint, 'position': position}],
                          'root_translation': [.1, 0, 0], 'accept_best': True}),
        ('deformation_backend', 'actor.deformation', {'actor_id': 'ribbon-actor', 'backend': 'd3d12', 'normal_policy': 'skin'}),
        ('deformation_normals', 'actor.deformation', {'actor_id': 'ribbon-actor', 'backend': 'cpu', 'normal_policy': 'geometry'}),
        ('retarget', 'actor.retarget', {'actor_id': 'ribbon-actor', 'source_actor_id': 'ribbon-actor',
                                      'motion_id': 'new-motion', 'frames': copy.deepcopy(actor['motions']['bend']['frames'])}),
        ('facial_clock', 'face.compose_body', {'actor_id': 'ribbon-actor',
            'performance_id': actor['facial_composition']['performance_id'], 'normal_policy': 'target_linear',
            'body_motion_id': 'bend', 'start_seconds': .25}),
        ('skin_producer', 'actor.skin', {'actor_id': 'ribbon-actor'}),
        ('facial_audio_producer', 'face.from_audio', {'entity_id': 'ribbon', 'audio': 'absent.wav'}),
    ]


def standard_fields(value):
    # glTF extras are application metadata. They are checked by compare_glb's
    # source ownership gates; the comparison here independently covers every
    # standard glTF field, all decoded accessors and every embedded image.
    if isinstance(value, dict):
        return {k: standard_fields(v) for k, v in value.items() if k != 'extras'}
    if isinstance(value, list):
        return [standard_fields(v) for v in value]
    return value


def json_differences(a, b, path='$'):
    if type(a) is not type(b):
        return [{'path': path, 'before': a, 'after': b}]
    if isinstance(a, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append({'path': path + '.' + key, 'before': a.get(key), 'after': b.get(key)})
            else:
                out += json_differences(a[key], b[key], path + '.' + key)
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [{'path': path, 'before_length': len(a), 'after_length': len(b)}]
        return [row for i, (x, y) in enumerate(zip(a, b)) for row in json_differences(x, y, f'{path}[{i}]')]
    return [] if a == b else [{'path': path, 'before': a, 'after': b}]


def decoded(path):
    payload = Path(path).read_bytes()
    magic, version, length = struct.unpack_from('<4sII', payload)
    if magic != b'glTF' or version != 2 or length != len(payload):
        raise ValueError('Invalid actual GLB header')
    chunks = []; cursor = 12
    while cursor < len(payload):
        size, kind = struct.unpack_from('<II', payload, cursor); cursor += 8
        if size % 4 or cursor + size > len(payload):
            raise ValueError('Invalid GLB chunk length')
        chunks.append((kind, payload[cursor:cursor + size])); cursor += size
    if cursor != len(payload) or [kind for kind, _ in chunks] != [0x4E4F534A, 0x004E4942]:
        raise ValueError('Expected exactly one JSON and one binary chunk')
    document = json.loads(chunks[0][1]); binary = chunks[1][1]
    gltf = GLTF2().load(str(path))
    arrays = []
    for index, accessor in enumerate(gltf.accessors):
        value = _accessor(gltf, index)
        arrays.append({'index': index, 'type': accessor.type, 'component_type': accessor.componentType,
                       'count': accessor.count, 'shape': list(value.shape), 'dtype': value.dtype.str,
                       'sha256': hashlib.sha256(value.tobytes()).hexdigest()})
    images = []
    for index, image in enumerate(gltf.images):
        if image.uri is not None or image.bufferView is None:
            raise ValueError('Actual fixture image must be embedded')
        view = gltf.bufferViews[image.bufferView]; start = view.byteOffset or 0
        if view.buffer != 0 or start < 0 or start + view.byteLength > len(binary):
            raise ValueError('Invalid embedded image range')
        data = binary[start:start + view.byteLength]
        images.append({'index': index, 'mime_type': image.mimeType, 'bytes': len(data),
                       'sha256': hashlib.sha256(data).hexdigest()})
    return document, {'artifact': identity(path), 'accessors': arrays, 'embedded_images': images,
        'standard_fields_sha256': digest(standard_fields(document)), 'full_document_sha256': digest(document),
        'binary_chunk_sha256': hashlib.sha256(binary).hexdigest(),
        'counts': {key: len(document.get(key, [])) for key in
                   ('meshes', 'materials', 'nodes', 'skins', 'animations', 'textures', 'images', 'accessors')}}


def main():
    if PROJECT.exists():
        raise RuntimeError('Fresh actual fixture directory required; prior evidence is immutable')
    assert implementation_hash() == EXPECTED_APP
    PROJECT.mkdir()
    service = None
    try:
        service, source, _, _ = composed_scene(PROJECT, policy='target_linear')
        source['timeline']['evaluate'] = False
        service.store.execute('source.replace', {'source': source}, service.store.source['revision'])
        source = service.store.snapshot()
        reference = full_source(PROJECT, source['actors']['ribbon-actor'])
        extension = service.call('actor.extend_region', {'actor_id': 'ribbon-actor', 'source_part_id': 'fabric',
            'part_id': 'continuation', 'profile': 'explicit', 'definition': {'source': reference},
            'bottom_z_m': -.61, 'base_joint_id': 'joint_0', 'rebind_existing_performance': True,
            'expected_revision': source['revision']})
        source = service.store.snapshot(); actor = source['actors']['ribbon-actor']
        validate_extension(actor, PROJECT); read_normals(actor, PROJECT)
        write('receipts/fixture-setup.json', {'schema': 'imaginery.atomic-extended-fixture.v1', 'passed': True,
            'fixture': 'tests/test_actor_region_admission_v051.py::extended_seed exact production setup',
            'project_id': source['id'], 'revision': source['revision'], 'extension_response': extension,
            'region_extension': actor['region_extension'], 'timeline': source['timeline'],
            'implementation_hash': implementation_hash()})
        write('source-before.json', source)
        closure = DependencyClosure(source, PROJECT).manifest()
        write('receipts/source-dependency-closure.json', {'source_sha256': digest(source), 'files': closure})
        samples_before = prepare_samples(service, 'before')
        before_glb, before_export = export_public(service, 'before')
        consumed_before = compare_glb(source, samples_before, PROJECT, before_glb)
        write('receipts/consumer-before.json', consumed_before)
        assert consumed_before['passed'], consumed_before['failures']
        baseline = take_state(service)
        assert baseline['source'] == source
        write('receipts/before-mutation-files.json', baseline['files'])
        write('receipts/before-mutation-history.json', {'history': baseline['history'], 'redo': baseline['redo']})
        rejection_rows = []
        for case, operation, arguments in operations(actor):
            arguments['expected_revision'] = source['revision']
            try:
                service.call(operation, arguments)
            except ValueError as error:
                failure = {'type': type(error).__name__, 'message': str(error)}
            else:
                raise AssertionError('Unsupported operation was not rejected: ' + case)
            checks = state_checks(service, baseline)
            checks['expected_extension_invariant_rejection'] = ('Region extension' in failure['message']
                                                               or 'region-extension rebind' in failure['message'])
            row = {'case': case, 'operation': operation, 'arguments': arguments,
                   'error': failure, 'checks': checks, 'passed': all(checks.values())}
            rejection_rows.append(row)
            write('receipts/rejections.json', {'schema': 'imaginery.atomic-region-rejections.v1',
                  'passed': all(item['passed'] for item in rejection_rows), 'operations': rejection_rows})
            assert row['passed'], row
        validate_extension(service.store.snapshot()['actors']['ribbon-actor'], PROJECT)
        read_normals(service.store.snapshot()['actors']['ribbon-actor'], PROJECT)
        write('source-after-rejections.json', service.store.snapshot())
        write('receipts/after-rejections-files.json', inventory(PROJECT))
        samples_after = prepare_samples(service, 'after')
        after_glb, after_export = export_public(service, 'after')
        consumed_after = compare_glb(service.store.snapshot(), samples_after, PROJECT, after_glb)
        write('receipts/consumer-after.json', consumed_after)
        assert consumed_after['passed'], consumed_after['failures']
        before_document, decoded_before = decoded(before_glb)
        after_document, decoded_after = decoded(after_glb)
        write('receipts/decoded-before.json', decoded_before)
        write('receipts/decoded-after.json', decoded_after)
        differences = json_differences(before_document, after_document)
        comparison = {'schema': 'imaginery.atomic-independent-glb-comparison.v1',
            'passed': False, 'checks': {
                'standard_gltf_document_exact': standard_fields(before_document) == standard_fields(after_document),
                'all_decoded_accessors_exact': decoded_before['accessors'] == decoded_after['accessors'],
                'all_embedded_images_exact': decoded_before['embedded_images'] == decoded_after['embedded_images'],
                'binary_chunk_exact': decoded_before['binary_chunk_sha256'] == decoded_after['binary_chunk_sha256'],
                'actual_skin_and_animation_present': decoded_before['counts']['skins'] == 1 and decoded_before['counts']['animations'] == 1,
                'both_independent_native_corner_and_material_consumers_passed': consumed_before['passed'] and consumed_after['passed']},
            'byte_equal': sha(before_glb) == sha(after_glb),
            'full_json_document_equal': before_document == after_document,
            'full_json_differences': differences, 'sample_times_seconds': TIMES,
            'extras_treatment': 'All standard glTF fields compared exactly; all application extras differences disclosed. Source ownership, original skin/morph/correction bytes and material identities checked independently in both consumer reports.',
            'visual_acceptance_claimed': False}
        comparison['passed'] = all(comparison['checks'].values())
        write('receipts/independent-comparison.json', comparison)
        assert comparison['passed'], comparison
        final_source = service.store.snapshot()
        closure_unchanged = all(identity(row['path']) == row for row in closure)
        checks = {
            'candidate_implementation_unchanged': implementation_hash() == EXPECTED_APP,
            'same_production_extended_fixture_created': True,
            'public_animated_export_before_rejections_succeeded': before_export['passed'],
            'actual_public_unsupported_mutations_rejected': len(rejection_rows) == 10 and all(row['passed'] for row in rejection_rows),
            'source_revision_history_redo_timeline_and_all_files_unchanged_by_rejections': all(all(row['checks'].values()) for row in rejection_rows),
            'original_extension_and_normal_correction_valid_after_rejections': True,
            'native_preparation_after_rejections_succeeded_at_all_declared_times': len(samples_after) == len(TIMES),
            'public_animated_export_after_rejections_succeeded': after_export['passed'],
            'before_independent_geometry_skin_normals_morph_animation_and_materials_passed': consumed_before['passed'],
            'after_independent_geometry_skin_normals_morph_animation_and_materials_passed': consumed_after['passed'],
            'decoded_before_after_geometry_materials_and_animation_exact': comparison['passed'],
            'source_and_history_unchanged_after_consumers': final_source == source and service.store.history == baseline['history'] and service.store.redo_stack == baseline['redo'],
            'original_declared_dependency_closure_unchanged': closure_unchanged,
        }
        result = {'schema': 'imaginery.actor-region-atomic-export.v1', 'passed': all(checks.values()),
            'candidate_implementation_hash': EXPECTED_APP, 'checks': checks,
            'task_id': 'P2-ACTOR-REGION-MUTATION-01', 'requirement_ids': ['P2-EXIT'],
            'scope': 'One exact production extended-actor fixture, animated GLB before ten real public rejections and after them, with independently decoded source/native/GLB checks.',
            'sample_times_seconds': TIMES, 'rejection_count': len(rejection_rows),
            'source': {'path': str(PROJECT / 'project.json'), 'project_id': source['id'], 'revision': source['revision'],
                       'canonical_sha256': digest(source), 'declared_dependency_count': len(closure)},
            'exports': {'before': identity(before_glb), 'after': identity(after_glb),
                        'route': 'StudioService.call(export.glb), export_mode=animated, candidate_only=true',
                        'studio_service_export_succeeded': True, 'byte_equal': comparison['byte_equal']},
            'receipt_paths': {name: str(ROOT / 'receipts' / filename) for name, filename in {
                'rejections': 'rejections.json', 'consumer_before': 'consumer-before.json',
                'consumer_after': 'consumer-after.json', 'comparison': 'independent-comparison.json',
                'dependency_closure': 'source-dependency-closure.json'}.items()},
            'limitations': ['Bounded fixture mechanism qualification only; this is not the retained large portrait.',
                           'Four retained large-portrait export failures and absent large GLB/portable/native-pair qualification remain unchanged.',
                           'No new visual acceptance, full motion rebind or finished-character qualification.',
                           'The existing 113-test count is unchanged; this separately executed scenario is not added to that suite.'],
            'visual_acceptance_claimed': False, 'historical_reviews_relabelled': False,
            'large_portrait_delivery_passed': False,
            'environment': {name: os.environ.get(name) for name in ('IMAGINERY_ROOT', 'PYTHONPATH', 'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MALLOC_ARENA_MAX')},
        }
        assert result['passed'], checks
        write('scenario-complete.json', result)
        print(json.dumps({'passed': result['passed'], 'rejections': len(rejection_rows),
                          'byte_equal': comparison['byte_equal'], 'checks': checks}), flush=True)
    except BaseException as error:
        write('scenario-failure.json', {'passed': False, 'type': type(error).__name__, 'reason': str(error),
              'traceback': traceback.format_exc(), 'implementation_hash': implementation_hash()})
        raise
    finally:
        if service is not None:
            service.manager.close()


if __name__ == '__main__':
    main()

"""Consume the completed portable room through real capsule paths and views.

The native room audit must exist before this tool runs. It opens a fresh copy
of that audit's exact archive, retains every public call and source snapshot,
opens the door through a manual authoring session, and renders two native views.
No host review, continuous path certificate or full product acceptance is made.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import zipfile

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.portability import verify_bundle
from imaginery.provenance import DependencyClosure, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest


ROOT = Path(__file__).resolve().parents[1]
DOOR = 'room-door-leaf'
TABLE = 'room-table-top'
FRONT_WALL = 'room-wall-front'
KEY_LIGHT = 'qualification-key'
WALK = {'start': [-1.1, -2.8, .001], 'end': [-1.1, -1.25, .001],
        'radius': .2, 'height': 1.7, 'max_step': .02}
WALL_WALK = {**WALK, 'start': [1.6, -2.8, .001], 'end': [1.6, -1.25, .001]}
SETTINGS = {'width': 640, 'height': 480, 'spp': 32, 'batch_spp': 8,
            'seed': 173, 'backend': 'mitsuba', 'device': 'cpu',
            'max_depth': 6, 'denoise': False, 'aov': False}
VIEWS = (
    ('outside-open-door', {'position': [-1.1, -3.15, 1.7], 'target': [.2, .65, 1.0],
                           'up': [0, 0, 1], 'fov': 62}),
    ('low-table', {'position': [1.85, -.8, .62], 'target': [.55, .55, .72],
                   'up': [0, 0, 1], 'fov': 64}),
)
SCOPE = ('One fresh portable-scene consumer: three bounded discrete FCL capsule paths and two native views. '
         'This does not establish a navmesh, continuous swept-capsule coverage, live-session relocation, '
         'full P1 acceptance or final visual quality.')


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(checks):
    failed = {key: value for key, value in checks.items() if value is not True}
    if failed:
        raise AssertionError(failed)


def entity(source, identity):
    found = [row for row in source['entities'] if row['id'] == identity]
    if len(found) != 1:
        raise ValueError('Portable room requires one source entity: ' + identity)
    return found[0]


def identity(state, action_id, **extra):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': action_id, **extra}


class Recorder:
    def __init__(self, service, output):
        self.service, self.output, self.calls = service, output, []

    def call(self, label, operation, arguments):
        before = self.service.store.snapshot()
        atomic_json(self.output / (label + '-source-before.json'), before)
        atomic_json(self.output / (label + '-request.json'), {'operation': operation, 'arguments': arguments})
        started = time.monotonic()
        try:
            result = self.service.call(operation, copy.deepcopy(arguments))
        except Exception as exc:
            atomic_json(self.output / (label + '-error.json'), {'type': type(exc).__name__, 'message': str(exc)})
            atomic_json(self.output / (label + '-source-after.json'), self.service.store.snapshot())
            raise
        after = self.service.store.snapshot()
        atomic_json(self.output / (label + '-result.json'), result)
        atomic_json(self.output / (label + '-source-after.json'), after)
        self.calls.append({'label': label, 'operation': operation, 'elapsed_seconds': time.monotonic() - started,
                           'source_before_sha256': digest(before), 'source_after_sha256': digest(after),
                           'request': label + '-request.json', 'receipt': label + '-result.json'})
        atomic_json(self.output / 'public-calls.json', self.calls)
        return result


def _inputs(native):
    audit_path = native / 'audit-summary.json'
    if not audit_path.is_file():
        raise FileNotFoundError('Run only after native_probe/audit-summary.json exists')
    audit = load(audit_path)
    checks = audit.get('checks', {})
    if (audit.get('phase') != 'room-mechanism-and-consumers-checked' or
            audit.get('producer_complete') is not True or not checks or
            any(value is not True for value in checks.values()) or
            audit.get('portable', {}).get('consumer_passed') is not True):
        raise ValueError('The retained native room audit has not passed its declared consumer checks')
    bundle = load(native / 'bundle-result.json')
    archive = Path(audit['portable']['path'])
    if not archive.is_absolute():
        archive = native / archive
    archive = archive.resolve()
    declared = Path(bundle['path'])
    if not declared.is_absolute():
        declared = native / declared
    if archive != declared.resolve():
        raise ValueError('Native audit and bundle receipt identify different archives')
    receipt = load(bundle['receipt_path'])
    if receipt.get('stale') is not False or sha(archive) != receipt['sha256']:
        raise ValueError('Portable archive differs from its current export receipt')
    manifest = verify_bundle(archive)
    if audit.get('implementation_hash') != implementation_hash():
        raise ValueError('The native room audit was produced by a different application implementation')
    return audit, archive, manifest


def _extract(archive, destination):
    if destination.exists():
        raise ValueError('Space consumer requires a fresh project copy; previous evidence is retained')
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            member = Path(entry.filename)
            kind = (entry.external_attr >> 16) & 0o170000
            if member.is_absolute() or '..' in member.parts or '\\' in entry.filename or kind == 0o120000:
                raise ValueError('Portable consumer requires regular relative archive paths')
        bundle.extractall(destination)


def _door_assembly(source):
    selected = {DOOR}
    while True:
        children = {row['id'] for row in source['entities'] if row.get('parent') in selected}
        if children <= selected:
            return sorted(selected)
        selected |= children


def _coverage(result, source):
    coverage = result.get('collider_coverage', {})
    entries = coverage.get('entries', [])
    return {'collider_coverage_complete': coverage.get('complete') is True,
            'no_unsupported_colliders': coverage.get('unsupported_entity_ids') == [],
            'no_excluded_entities': not any(row.get('status') == 'excluded' for row in entries),
            'all_source_entities_covered': {row['entity_id'] for row in entries if row.get('status') == 'covered'} ==
                                           {row['id'] for row in source['entities']}}


def _table_checks(source, root, expected):
    mesh = _read(entity(source, TABLE)['geometry'], root)
    return {name + '_identical': bool(np.array_equal(expected[name], mesh[name]))
            for name in ('vertices', 'faces', 'uv')}


def _render(recorder, state, label, camera, opened_source, table_expected):
    result = recorder.call(label, 'authoring.observe', identity(state, 'space-' + label,
                           camera=copy.deepcopy(camera), settings=copy.deepcopy(SETTINGS), timeout_seconds=300))
    image_path = recorder.output / (label + '.png')
    shutil.copy2(result['image_path'], image_path)
    root = recorder.service.store.project_dir
    render = root / 'renders' / result['job_id']
    snapshot = load(render / 'snapshot.json'); job = load(render / 'job.json')
    atomic_json(recorder.output / (label + '-native-snapshot.json'), snapshot)
    atomic_json(recorder.output / (label + '-native-job.json'), job)
    from PIL import Image
    with Image.open(image_path) as picture:
        dimensions = list(picture.size)
    mesh_path = Path(entity(snapshot, TABLE)['geometry']['path'])
    if not mesh_path.is_absolute():
        mesh_path = root / mesh_path
    # Read the exact retained native PLY independently of the source-path reader.
    from trimesh.exchange.ply import load_ply
    with mesh_path.open('rb') as stream:
        raw = load_ply(stream, fix_texture=False, skip_materials=True)
    raw_vertices = raw['metadata']['_ply_raw']['vertex']['data']
    uv = np.column_stack([raw_vertices['u'], raw_vertices['v']])
    checks = {
        'image_dimensions_640_by_480': dimensions == [640, 480],
        'image_matches_observation_hash': sha(image_path) == result['observation']['image_sha256'],
        'image_matches_native_frame': sha(image_path) == sha(render / 'frame.png'),
        'job_basis_matches_open_door_checkpoint': job['input_basis']['fingerprint'] == result['checkpoint']['basis']['fingerprint'],
        'native_snapshot_uses_open_door': entity(snapshot, DOOR)['rotation'] == [0, 0, 95],
        'native_snapshot_revision_matches': snapshot['revision'] == opened_source['revision'],
        'native_mesh_within_consumer_copy': mesh_path.resolve().is_relative_to(root.resolve()),
        'native_table_vertices_identical': bool(np.array_equal(raw['vertices'], table_expected['vertices'])),
        'native_table_faces_identical': bool(np.array_equal(raw['faces'], table_expected['faces'])),
        'native_table_uv_identical': bool(np.array_equal(uv, table_expected['uv'])),
        'observation_does_not_change_source': recorder.service.store.snapshot() == opened_source,
        'host_review_not_fabricated': result.get('review') is None,
    }
    require(checks)
    evidence = {'label': label, 'path': str(image_path), 'sha256': sha(image_path), 'dimensions': dimensions,
                'settings': SETTINGS, 'camera': result['observation']['camera'], 'job_id': result['job_id'],
                'session_id': result['session_id'], 'checkpoint_id': result['checkpoint_id'], 'checks': checks}
    atomic_json(recorder.output / (label + '-image-evidence.json'), evidence)
    return result, evidence


def run(native, output):
    audit, archive, manifest = _inputs(native)
    project = output / 'project'
    if project.exists():
        raise ValueError('Choose a new output directory; an existing consumer project must not be overwritten')
    output.mkdir(parents=True, exist_ok=True)
    implementation = implementation_hash()
    atomic_json(output / 'input-provenance.json', {'native_audit': str(native / 'audit-summary.json'),
                'native_audit_sha256': sha(native / 'audit-summary.json'), 'archive': str(archive),
                'archive_sha256': sha(archive), 'bundle_manifest': manifest,
                'implementation_hash': implementation, 'probe_sha256': sha(__file__), 'scope': SCOPE})
    _extract(archive, project)
    service = StudioService(ProjectStore.open(project))
    recorder = Recorder(service, output)
    try:
        initial = service.store.snapshot(); original = load(native / 'final-source.json')
        atomic_json(output / 'source-relocated-closed.json', initial)
        with np.load(native / 'edited-table.npz', allow_pickle=False) as data:
            table_expected = {key: data[key].copy() for key in ('vertices', 'faces', 'uv')}
        closure = DependencyClosure({'source': initial, 'history': {
            'undo': service.store.history, 'redo': service.store.redo_stack}}, project)
        checks = {
            'portable_identity_preserved': initial['id'] == original['id'],
            'portable_revision_preserved': initial['revision'] == original['revision'],
            'portable_camera_preserved': initial['camera'] == original['camera'],
            'portable_lights_preserved': initial['lights'] == original['lights'],
            'qualification_key_retained': any(light['id'] == KEY_LIGHT for light in initial['lights']),
            'portable_goal_preserved': initial.get('workflow') == original.get('workflow'),
            'portable_dependencies_within_copy': all(Path(path).is_relative_to(project) for path in closure.records),
            'source_door_initially_closed': entity(initial, DOOR)['rotation'] == [0, 0, 0],
            **{'portable_table_' + key: value for key, value in _table_checks(initial, project, table_expected).items()},
        }
        require(checks)
        closed = recorder.call('closed-door-sweep', 'physics.sweep', WALK)
        closed_checks = {**_coverage(closed, initial), 'closed_door_blocks_path': closed['blocked'] is True,
                         'door_leaf_is_collision_witness': any(hit['entity_id'] == DOOR for hit in closed['hits']),
                         'source_not_changed_by_query': service.store.snapshot() == initial}
        require(closed_checks)
        assembly = _door_assembly(initial)
        state = recorder.call('manual-door-session', 'authoring.create', {
            'producer': 'manual', 'owned_entity_ids': assembly,
            'protected_fields': ['/camera', '/lights', '/workflow', '/entities/' + TABLE],
            'base_revision': initial['revision'], 'action_id': 'space-create-door-session'})
        state = recorder.call('open-door-edit', 'authoring.edit', identity(state, 'space-open-door',
            patches=[{'target': 'entity:' + DOOR, 'patch': {'rotation': [0, 0, 95]}}]))
        opened = service.store.snapshot()
        atomic_json(output / 'source-open-door.json', opened)
        others_equal = all(entity(opened, row['id']) == row for row in initial['entities'] if row['id'] != DOOR)
        expected_door = copy.deepcopy(entity(initial, DOOR)); expected_door['rotation'] = [0, 0, 95]
        checks.update({
            'only_door_local_rotation_changed': others_equal and entity(opened, DOOR) == expected_door,
            'only_entities_and_revision_root_fields_changed': all(opened[key] == value for key, value in initial.items()
                                                                if key not in {'entities', 'revision'}),
            'source_revision_advanced_once': opened['revision'] == initial['revision'] + 1,
            **{'open_door_table_' + key: value for key, value in _table_checks(opened, project, table_expected).items()},
        })
        require(checks)
        opened_path = recorder.call('open-door-sweep', 'physics.sweep', WALK)
        open_checks = {**_coverage(opened_path, opened), 'open_door_path_clear': opened_path['blocked'] is False,
                       'path_reaches_requested_end': opened_path['position'] == WALK['end'],
                       'source_not_changed_by_query': service.store.snapshot() == opened}
        require(open_checks)
        wall = recorder.call('solid-wall-sweep', 'physics.sweep', WALL_WALK)
        wall_checks = {**_coverage(wall, opened), 'solid_wall_blocks_path': wall['blocked'] is True,
                       'front_wall_is_collision_witness': any(hit['entity_id'] == FRONT_WALL for hit in wall['hits']),
                       'source_not_changed_by_query': service.store.snapshot() == opened}
        require(wall_checks)
        paths = [{'label': name, 'request': request, 'result': result, 'checks': measured}
                 for name, request, result, measured in (
                     ('closed-door', WALK, closed, closed_checks), ('open-door', WALK, opened_path, open_checks),
                     ('solid-wall', WALL_WALK, wall, wall_checks))]
        atomic_json(output / 'capsule-paths.json', paths)
        images = []
        for label, camera in VIEWS:
            state, evidence = _render(recorder, state, label, camera, opened, table_expected)
            images.append(evidence)
        checks.update({'all_three_path_contracts_passed': all(all(row['checks'].values()) for row in paths),
                       'both_native_image_contracts_passed': len(images) == 2 and all(all(row['checks'].values()) for row in images),
                       'application_implementation_unchanged': implementation_hash() == implementation,
                       'original_archive_unchanged': sha(archive) == load(output / 'input-provenance.json')['archive_sha256'],
                       'source_still_preserves_original_camera_and_lights': service.store.snapshot()['camera'] == initial['camera'] and
                                                                           service.store.snapshot()['lights'] == initial['lights']})
        require(checks)
        result = {'phase': 'portable-space-consumer-checked', 'checks': checks,
                  'input_audit': str(native / 'audit-summary.json'), 'project': str(project),
                  'archive': str(archive), 'archive_sha256': sha(archive),
                  'source_basis_before': source_basis(initial, project), 'source_basis_open_door': source_basis(opened, project),
                  'manual_session_id': state['session_id'], 'owned_door_assembly_ids': assembly,
                  'paths': paths, 'images': images, 'public_calls': recorder.calls,
                  'probe_sha256': sha(__file__), 'implementation_hash': implementation,
                  'host_review_supplied': False, 'final_acceptance_supplied': False,
                  'full_p1_acceptance': False, 'live_authoring_session_relocated': False,
                  'continuous_capsule_path_certificate': False, 'navmesh_generated': False,
                  'scope': SCOPE}
        atomic_json(output / 'space-summary.json', result)
        return result
    except Exception as exc:
        atomic_json(output / 'failure-summary.json', {'type': type(exc).__name__, 'message': str(exc),
                    'public_calls': recorder.calls, 'scope': SCOPE, 'final_acceptance_supplied': False})
        raise
    finally:
        service.manager.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-probe', type=Path, default=ROOT / 'evidence' / 'continuous_room_v051' / 'native_probe')
    parser.add_argument('--output', type=Path, default=ROOT / 'evidence' / 'continuous_room_v051' / 'space_probe')
    args = parser.parse_args(argv)
    started = time.monotonic()
    result = run(args.native_probe.resolve(), args.output.resolve())
    print(json.dumps({'phase': result['phase'], 'summary': str(args.output.resolve() / 'space-summary.json'),
                      'checks_passed': all(result['checks'].values()), 'elapsed_seconds': time.monotonic() - started}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

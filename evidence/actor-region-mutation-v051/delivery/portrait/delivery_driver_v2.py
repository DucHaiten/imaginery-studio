"""Current candidate delivery orchestration adapted from the retained v4 driver.

Independent acceptance helpers and six original clocks are unchanged. Only
execution roots, application identity, compressed snapshot storage, task-local
asset deduplication, capture and retained-source mutation checks are added.
"""
from collections.abc import Mapping, Sequence
from pathlib import Path
import argparse
import gc
import gzip
import io
import shutil
import hashlib
import importlib.util
import json
import os
import sys
import time
import uuid

ROOT = Path('/home/agent/imaginery-0aea-fix')
BASE = Path('/home/agent/imaginery-0aea-delivery/portrait')
STORE = Path('/workspace/library-files/imaginery-task-0aea-delivery')
SOURCE = Path('/home/agent/imaginery-5e2d/portrait/source')
CONFIG = Path('/home/agent/imaginery-5e2d/portrait/region-contract.json')
APP = 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'
CONFIG_SHA = '21e15d92ca217372e8e872bdfd0d2099788881a5fb1c3f305874c1a25b0dfc57'
TIMES = [0.0, 0.317, 0.5208333333333334, 0.913, 1.3583673469387756, 1.8]
PROCESS_INSTANCE = uuid.uuid4().hex
HELPERS = {
    'qualify_region_extension_v051.py': 'd0bdd102ca2377e509da5c7c2b724016605b6624d756439eeb0da99e05000de3',
    'consume_material_coordinates_v051.py': '87ce76e0beda3b4f647168a07d29be5a4ab7792aae8d769db0e655d87b3e51a5',
    'qualify_character_hair_v051.py': '7e58ebfb3241c7ac3331ccbb71b8f8785adfd80848bed78daaebbe6ee84ba3c9',
    'qualify_character_refinement_v051.py': '5a22c850e1b2f90f83bd0bac1a75f7a6ba7d55ff30070b3e88236df7dbca111e',
    'consume_asset_exports_v051.py': '092e9f34893b3ee9a6dd68bccacf86a5deb618f651389b1cb7707d22a9b068f9',
    'consume_face_normal_v051.py': '9ceb7bbe1e38e930e09604fbededaec93648cec4b4605aec2515c31ae32debfe',
    'compare_character_appearance_reopen_v051.py': '5dd6e266ebb76934bc526eeac2e91d142930c343f2e568f971099bfcc50ea9b7',
}
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def rec(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size}


def load(path):
    path = Path(path)
    if path.suffix == '.gz':
        with gzip.open(path, 'rt', encoding='utf-8') as stream:
            return json.load(stream)
    with path.open() as stream:
        return json.load(stream)


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == '.gz':
        with path.open('xb') as raw:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as compressed:
                with io.TextIOWrapper(compressed, encoding='utf-8') as stream:
                    json.dump(value, stream, separators=(',', ':'), allow_nan=False)
                    stream.write('\n')
        return
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def helper(name):
    path = ROOT / 'tools' / name
    require(name in HELPERS and sha(path) == HELPERS[name], 'An independent consumer changed')
    spec = importlib.util.spec_from_file_location('v2_' + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guard():
    from imaginery.provenance import implementation_hash, verify_retained
    require(implementation_hash() == APP, 'Application differs from the final frozen build')
    require(Path(os.environ.get('IMAGINERY_ROOT', '')).resolve() == ROOT, 'Use the frozen IMAGINERY_ROOT')
    require(os.environ.get('IMAGINERY_RENDER_THREADS') == '2', 'Retain the two-thread resource bound')
    require(sha(CONFIG) == CONFIG_SHA and load(CONFIG)['sample_times'] == TIMES, 'The original six-pose contract changed')
    capture = load(BASE / 'capture.json')
    require(capture['application_sha256'] == APP, 'The existing source capture names another build')
    require(sha(SOURCE / 'project.json') == capture['source']['sha256'], 'The authored input source changed')
    require(sha(STORE / 'source/project.json') == capture['captured_source']['sha256'], 'The captured consumer source changed')
    verify_retained(capture['manifest'])
    for name, expected in HELPERS.items():
        require(sha(ROOT / 'tools' / name) == expected, 'An original helper changed: ' + name)
    paths = [CONFIG, SOURCE / 'project.json', STORE / 'source/project.json', BASE / 'capture.json']
    paths += [path for path in (SOURCE / 'history/undo.json', STORE / 'source/history/undo.json') if path.is_file()]
    return [rec(path) for path in paths]


def verify_files(records):
    for row in records:
        path = Path(row['path'])
        require(path.is_file() and path.stat().st_size == row['bytes'] and sha(path) == row['sha256'],
                'A pinned input or compiled sample changed: ' + str(path))


def project(portable=False):
    return STORE / 'reopened/project' if portable else STORE / 'source'


def sample_dir(index, portable=False):
    require(0 <= index < len(TIMES), 'Sample index must select one of the original six times')
    return STORE / ('portable-samples' if portable else 'samples') / ('sample-%02d' % index)


def sample(index, portable=False):
    from imaginery.snapshot import prepare_snapshot
    from imaginery.provenance import DependencyClosure
    root = project(portable)
    before = rec(root / 'project.json')
    source = load(root / 'project.json')
    source_id, revision = source['id'], source['revision']
    snapshot = prepare_snapshot(source, root, time=TIMES[index])
    del source
    gc.collect()
    output = sample_dir(index, portable)
    if not portable:
        save(output / 'snapshot.json.gz', snapshot)
    fingerprints = helper('qualify_character_refinement_v051.py').native_fingerprints(snapshot, root)
    save(output / 'native-fingerprints.json', fingerprints)
    dependencies = DependencyClosure(snapshot, root).manifest()
    require(snapshot['timeline']['time'] == TIMES[index], 'Prepared snapshot clock changed')
    require(sha(root / 'project.json') == before['sha256'], 'Sample preparation changed its authored source')
    preparation = {'passed': True, 'time_seconds': TIMES[index], 'index': index,
        'application_sha256': APP, 'config_sha256': CONFIG_SHA, 'source': before,
        'source_id': source_id, 'source_revision': revision,
        'snapshot': None if portable else rec(output / 'snapshot.json.gz'), 'fingerprints': rec(output / 'native-fingerprints.json'),
        'compiled_dependencies': dependencies, 'process_id': os.getpid(), 'process_instance': PROCESS_INSTANCE,
        'scope': 'Prepared snapshot and exact native geometry/material fingerprints; no GLB acceptance claimed here.'}
    save(output / 'preparation.json', preparation)
    if portable:
        original_dir = sample_dir(index)
        original = load(original_dir / 'preparation.json')
        verify_files([original['fingerprints']])
        expected = load(original_dir / 'native-fingerprints.json')
        checks = {'exact_native_meshes_and_materials': expected == fingerprints,
            'source_identity_retained': source_id == original['source_id'],
            'source_revision_retained': revision == original['source_revision'],
            'same_original_clock': original['time_seconds'] == TIMES[index],
            'different_interpreter_instance': original['process_instance'] != PROCESS_INSTANCE}
        save(output / 'result.json', {'passed': all(checks.values()), 'checks': checks,
            'time_seconds': TIMES[index], 'application_sha256': APP, 'process_id': os.getpid(),
            'process_instance': PROCESS_INSTANCE, 'original_fingerprints': original['fingerprints'],
            'portable_fingerprints': preparation['fingerprints']})
        require(all(checks.values()), 'Portable sample differs from the original prepared native sample')
    print(json.dumps({'portable': portable, 'sample': index, 'prepared': True}), flush=True)


class LazySampleRow(Mapping):
    """A time-only traversal never loads this row's large native snapshot."""
    def __init__(self, owner, index):
        self.owner, self.index = owner, index

    def __iter__(self):
        return iter(('time_seconds', 'snapshot'))

    def __len__(self):
        return 2

    def __getitem__(self, key):
        if key == 'time_seconds':
            return TIMES[self.index]
        if key != 'snapshot':
            raise KeyError(key)
        row = self.owner.records[self.index]
        verify_files([row['snapshot']])
        value = load(row['snapshot']['path'])
        require(value.get('timeline', {}).get('time') == TIMES[self.index], 'Lazy sample has a different clock')
        self.owner.snapshot_loads[self.index] += 1
        return value


class LazySamples(Sequence):
    """Small, re-iterable sequence with no retained decoded snapshot cache.

    The unchanged consumers iterate clocks repeatedly before requesting each
    snapshot. Both endpoints and off-key times remain present in every pass.
    Consumers may retain their current row locally; this sequence never keeps
    a decoded snapshot and does not assert a total renderer memory limit.
    """
    def __init__(self):
        self.records = [load(sample_dir(index) / 'preparation.json') for index in range(len(TIMES))]
        self.snapshot_loads = [0] * len(TIMES)
        capture = load(BASE / 'capture.json')
        for index, row in enumerate(self.records):
            require(row['passed'] and row['index'] == index and row['time_seconds'] == TIMES[index],
                    'Every original pose must have a complete prepared snapshot')
            require(row['application_sha256'] == APP and row['config_sha256'] == CONFIG_SHA,
                    'Prepared pose has a different implementation or contract')
            require(row['source']['sha256'] == capture['captured_source']['sha256'],
                    'Prepared poses do not share the exact captured source')
        self.verify()

    def __len__(self):
        return len(TIMES)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [LazySampleRow(self, i) for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return LazySampleRow(self, index)

    def verify(self):
        unique = {}
        for row in self.records:
            for entry in [row['snapshot'], row['fingerprints'], *row['compiled_dependencies']]:
                old = unique.setdefault(entry['path'], entry)
                require(old['sha256'] == entry['sha256'] and old['bytes'] == entry['bytes'],
                        'Prepared poses disagree about a shared dependency')
        verify_files(unique.values())


def export(kind):
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore
    root = project()
    before = rec(root / 'project.json')
    service = StudioService(ProjectStore.open(root))
    try:
        if kind == 'glb':
            result = service.call('export.glb', {'path': str(STORE / 'extended-character.glb'),
                'export_mode': 'animated', 'candidate_only': True})
        else:
            result = service.call('project.bundle', {'path': str(STORE / 'extended-character.imaginery.zip'),
                'candidate_only': True})
        require(sha(root / 'project.json') == before['sha256'], 'Export changed the captured source')
        save(BASE / (kind + '-export.json'), {'result': result, 'file': rec(result['path']),
            'application_sha256': APP, 'source_before': before, 'source_unchanged': True,
            'process_id': os.getpid(), 'process_instance': PROCESS_INSTANCE})
        print(json.dumps({'export': kind, 'path': result['path']}), flush=True)
    finally:
        service.manager.close()


def consume(name):
    root = project()
    source = load(root / 'project.json')
    rows = LazySamples()
    glb = load(BASE / 'glb-export.json')['file']
    verify_files([glb])
    if name == 'parent':
        result = helper('consume_material_coordinates_v051.py').compare_glb(
            source, rows, root, glb['path'], scope='parent_geometry_with_attachments')
    elif name == 'attachments':
        result = helper('qualify_character_hair_v051.py').compare_attachments(source, rows, root, glb['path'])
    elif name == 'support':
        result = helper('qualify_region_extension_v051.py').compare_support(
            source, root, glb['path'], load(CONFIG)['support_entity_id'])
    elif name == 'materials':
        result = helper('qualify_character_hair_v051.py').compare_card_materials(source, rows[0]['snapshot'], root, glb['path'])
    else:
        raise ValueError('Unknown original consumer')
    save(BASE / ('independent-' + name + '.json'), result)
    rows.verify()
    verify_files([glb])
    save(BASE / ('independent-' + name + '-invocation.json'), {
        'application_sha256': APP, 'sample_times': TIMES, 'config_sha256': CONFIG_SHA,
        'snapshots': [row['snapshot'] for row in rows.records], 'snapshot_load_counts': rows.snapshot_loads,
        'sequence_caches_decoded_snapshots': False, 'consumer_logic_changed': False,
        'process_id': os.getpid(), 'process_instance': PROCESS_INSTANCE,
        'report': rec(BASE / ('independent-' + name + '.json')), 'passed': result['passed']})
    require(result['passed'], 'The unchanged whole-sample consumer failed: ' + name)
    print(json.dumps({'consumer': name, 'passed': True, 'sample_times': TIMES}), flush=True)


def reopen():
    from imaginery.provenance import DependencyClosure
    archive = load(BASE / 'bundle-export.json')['file']
    verify_files([archive])
    root = project(True)
    report = helper('consume_asset_exports_v051.py').restore_archive(Path(archive['path']), root)
    save(BASE / 'reopened/archive.json', report)
    require(report['passed'], 'Independent portable archive member verification failed')
    source = load(root / 'project.json')
    closure = DependencyClosure(source, root).manifest()
    internal = all(Path(row['path']).is_relative_to(root) for row in closure)
    speech = [sha(root / item['alignment_path']) == item['alignment_sha256'] and
              sha(root / item['path']) == item['sha256']
              for item in source.get('media_assets', {}).values() if item.get('alignment_path')]
    require(internal and bool(speech) and all(speech), 'Portable dependencies or speech references changed')
    save(BASE / 'reopened/result.json', {'passed': True, 'application_sha256': APP,
        'pid': os.getpid(), 'process_instance': PROCESS_INSTANCE, 'archive_members': len(report['members']),
        'dependencies': closure, 'source': rec(root / 'project.json'), 'all_dependencies_internal': True,
        'speech_references_exact': True, 'archive': archive})
    print(json.dumps({'portable_restore': True, 'members': len(report['members'])}), flush=True)


def audit():
    rows = LazySamples()
    consumers = {name: load(BASE / ('independent-' + name + '.json'))
                 for name in ('parent', 'attachments', 'support', 'materials')}
    portable = [load(sample_dir(index, True) / 'result.json') for index in range(len(TIMES))]
    restored = load(BASE / 'reopened/result.json')
    checks = {'all_original_independent_consumers': all(row['passed'] for row in consumers.values()),
        'parent_both_endpoints': consumers['parent']['checks']['endpoint_samples'],
        'parent_off_key_samples': consumers['parent']['checks']['off_key_samples'],
        'attachments_off_key_sample': consumers['attachments']['checks']['off_key_sample_present'],
        'all_six_portable_fingerprints_exact': len(portable) == len(TIMES) and all(row['passed'] for row in portable),
        'all_six_clocks_preserved': [row['time_seconds'] for row in portable] == TIMES,
        'fresh_restore_process': restored['process_instance'] not in {row['process_instance'] for row in rows.records},
        'fresh_portable_sample_processes': not ({row['process_instance'] for row in portable} &
                                              {row['process_instance'] for row in rows.records}),
        'portable_dependencies_internal': restored['all_dependencies_internal'],
        'portable_speech_exact': restored['speech_references_exact']}
    result = {'passed': all(checks.values()), 'checks': checks, 'application_sha256': APP,
        'sample_times': TIMES, 'config_sha256': CONFIG_SHA,
        'consumers': {name: rec(BASE / ('independent-' + name + '.json')) for name in consumers},
        'portable_samples': [rec(sample_dir(index, True) / 'result.json') for index in range(len(TIMES))],
        'native_png_and_exr_comparison_required_separately': True,
        'full_original_delivery_complete': False, 'visual_acceptance_claimed': False,
        'scope': 'Original six-clock GLB consumers and fresh portable native fingerprints only; the matching critical native PNG/EXR pair is not implied.'}
    save(BASE / 'numeric-summary.json', result)
    require(result['passed'], 'Original numeric delivery checks failed')
    print(json.dumps({'numeric_delivery_passed': True, 'critical_native_pair_pending': True}), flush=True)



def capture():
    from imaginery.provenance import freeze_source, implementation_hash, DependencyClosure
    require(implementation_hash() == APP, 'Candidate implementation differs')
    require(sha(CONFIG) == CONFIG_SHA, 'Original contract changed')
    before = rec(SOURCE / 'project.json')
    source = load(SOURCE / 'project.json')
    original_dependencies = DependencyClosure(source, SOURCE).manifest()
    captured = freeze_source(source, SOURCE, project() / 'input')
    from imaginery.store import ProjectStore
    ProjectStore.create(project(), source=captured['source'])
    closure = DependencyClosure(captured['source'], project()).manifest()
    internal = all(Path(row['path']).is_relative_to(project()) for row in closure)
    require(internal, 'Captured dependency remains external')
    require(before == rec(SOURCE / 'project.json'), 'Original source changed')
    verify_files(original_dependencies)
    result = {'application_sha256': APP, 'source': before,
        'captured_source': rec(project() / 'project.json'), 'manifest': captured['manifest_path'],
        'dependencies': closure, 'original_dependencies': original_dependencies,
        'all_dependencies_internal': True, 'source_unchanged': True,
        'scope': 'Fresh dependency-only freeze_source capture; no original history tree copied.'}
    save(BASE / 'capture.json', result)
    deduplicate_task_assets('capture')
    print(json.dumps({'capture': True, 'dependencies': len(closure)}), flush=True)


def inventory(root):
    return {str(path.relative_to(root)): {'bytes': path.stat().st_size, 'sha256': sha(path)}
            for path in sorted(root.rglob('*')) if path.is_file()}


def transition():
    import copy
    from imaginery.store import ProjectStore, digest
    from imaginery.service import StudioService
    root = project()
    service = StudioService(ProjectStore.open(root))
    try:
        before = service.store.snapshot()
        original_history = copy.deepcopy((service.store.history, service.store.redo_stack))
        files_before = inventory(root)
        actor_id = load(CONFIG)['extension_request']['actor_id']
        original = before['actors'][actor_id]
        translation = list(original.get('root_translation', [0, 0, 0])); translation[0] += .1
        request = {'actor_id': actor_id, 'pose': copy.deepcopy(original.get('pose', {})),
            'root_translation': translation, 'expected_revision': before['revision']}
        error = None
        try:
            service.call('actor.pose', request)
        except ValueError as exc:
            error = {'type': type(exc).__name__, 'message': str(exc)}
        after = service.store.snapshot(); files_after = inventory(root)
        differences = [{'path': key, 'before': files_before.get(key), 'after': files_after.get(key)}
            for key in sorted(set(files_before) | set(files_after)) if files_before.get(key) != files_after.get(key)]
        # A failed recording event is an audit record, not an accepted source edit.
        audit_only = all(row['path'].startswith('recordings/') for row in differences)
        checks = {'rejected_existing_invariant': bool(error and 'retained motion or deformation controls' in error['message']),
            'source_exact': before == after, 'revision_exact': before['revision'] == after['revision'],
            'timeline_exact': before['timeline'] == after['timeline'],
            'history_and_redo_exact': original_history == (service.store.history, service.store.redo_stack),
            'normal_binding_exact': original.get('normal_correction') == after['actors'][actor_id].get('normal_correction'),
            'asset_files_exact': audit_only, 'source_file_exact': files_before['project.json'] == files_after['project.json']}
        result = {'schema': 'imaginery.retained-portrait-actor-mutation.v1', 'passed': all(checks.values()),
            'implementation_hash': APP, 'checks': checks, 'request': request, 'error': error,
            'source_hash_before': digest(before), 'source_hash_after': digest(after),
            'source': rec(root / 'project.json'), 'files_before': files_before, 'files_after': files_after,
            'file_differences': differences, 'failed_recording_event_only': bool(differences) and audit_only,
            'later_preparation_and_export_required': True,
            'positive_unchanged_pose_and_normal_rebake_scope': 'Measured separately in the existing 113 fixture-test receipt; no retained portrait rebake asserted.'}
        result['initial_lock_bootstrap_attempt'] = rec(BASE / 'source-transition.json')
        result['checks']['all_project_files_exact'] = not differences
        result['passed'] = all(result['checks'].values())
        save(BASE / 'source-transition-final.json', result)
        require(result['passed'], 'Actual retained portrait mutation did not preserve the source transaction')
        print(json.dumps({'retained_mutation_rejected': True, 'file_differences': len(differences)}), flush=True)
    finally:
        service.manager.close()


def deduplicate_task_assets(phase):
    """Share only byte-identical immutable asset files inside this new task."""
    known = {}; rows = []; cache = {}
    suffixes = {'.npz', '.ply', '.png', '.exr', '.jpg', '.jpeg', '.obj', '.wav', '.bin'}
    for path in sorted(STORE.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in suffixes or path.stat().st_size < 4096:
            continue
        stat = path.stat(); inode = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        identity = cache.get(inode)
        if identity is None:
            identity = sha(path); cache[inode] = identity
        key = (stat.st_size, identity)
        previous = known.get(key)
        if previous is None:
            known[key] = path
        elif previous.stat().st_ino != stat.st_ino:
            temporary = path.with_name(path.name + '.identical-task-link')
            os.link(previous, temporary); os.replace(temporary, path)
            rows.append({'path': str(path), 'identical_to': str(previous), 'bytes': stat.st_size, 'sha256': identity})
    save(BASE / 'asset-sharing' / (phase + '-' + PROCESS_INSTANCE + '.json'),
         {'scope': 'Only new task-owned equal-byte immutable assets. Frozen original directories are never linked or modified.', 'files': rows})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['capture', 'transition', 'glb', 'bundle', 'sample', 'consume', 'reopen', 'portable-sample', 'audit'])
    parser.add_argument('--index', type=int, default=0)
    parser.add_argument('--consumer', choices=['parent', 'attachments', 'support', 'materials'])
    args = parser.parse_args()
    if args.phase in ('sample', 'portable-sample'):
        require(0 <= args.index < len(TIMES), 'Sample index must be 0 through 5')
    if args.phase == 'consume':
        require(args.consumer is not None, 'Select one unchanged independent consumer')
    if args.phase == 'capture':
        capture()
        return
    inputs = guard()
    invocation = {'application_sha256': APP, 'phase': args.phase, 'index': args.index,
        'consumer': args.consumer, 'started_ns': time.time_ns(), 'process_id': os.getpid(),
        'process_instance': PROCESS_INSTANCE, 'harness': rec(__file__), 'inputs': inputs,
        'original_helper_hashes': HELPERS, 'status': 'running'}
    path = BASE / 'invocations' / (args.phase + '-' + PROCESS_INSTANCE + '.json')
    save(path, invocation)
    try:
        if args.phase == 'transition':
            transition()
        elif args.phase in ('glb', 'bundle'):
            export(args.phase)
        elif args.phase in ('sample', 'portable-sample'):
            sample(args.index, args.phase == 'portable-sample')
        elif args.phase == 'consume':
            consume(args.consumer)
        elif args.phase == 'reopen':
            reopen()
        else:
            audit()
        deduplicate_task_assets(args.phase)
        verify_files(inputs)
        guard()
        invocation.update(status='completed', completed_ns=time.time_ns())
    except BaseException as error:
        invocation.update(status='failed', error_type=type(error).__name__, error=str(error), completed_ns=time.time_ns())
        raise
    finally:
        # This invocation's status is the only intentionally updated evidence.
        with path.open('w') as stream:
            json.dump(invocation, stream, indent=2, allow_nan=False)
            stream.write('\n')


if __name__ == '__main__':
    main()

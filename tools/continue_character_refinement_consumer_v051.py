"""Complete the portable fingerprint stage of a retained numeric observation.

The original failed checker and its successful GLB/archive observations stay
unchanged. A separately pinned helper resolves project-relative texture paths.
This continuation consumes the original nineteen snapshots and export records;
it only prepares the three declared portable states whose comparison failed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

from imaginery.provenance import DependencyClosure, file_sha256, implementation_hash
from imaginery.snapshot import COMPILER_HASH, prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest


TOOLS = Path(__file__).resolve().parent
PORTABLE_INDICES = (6, 13, 17)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def record(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


class Inputs:
    """Pin every admitted byte and reject stale inputs before and after use."""

    def __init__(self):
        self.records = {}

    def add(self, path, expected=None):
        actual = record(path)
        if expected is not None:
            require(actual['sha256'] == expected['sha256'] and
                    ('bytes' not in expected or actual['bytes'] == expected['bytes']),
                    'Retained input differs from its pinned identity: ' + actual['path'])
        previous = self.records.get(actual['path'])
        require(previous is None or previous == actual,
                'Retained input changed during consumer admission: ' + actual['path'])
        self.records[actual['path']] = actual
        return actual

    def read(self, path, expected=None):
        self.add(path, expected)
        return json.loads(Path(path).read_text(encoding='utf-8'))

    def verify_unchanged(self):
        for expected in self.records.values():
            require(record(expected['path']) == expected,
                    'Retained input changed during continuation: ' + expected['path'])
        return True


def load_helper():
    path = TOOLS / 'qualify_character_refinement_v051.py'
    spec = importlib.util.spec_from_file_location('continued_refinement_fingerprints', path)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def check_snapshot(snapshot, source, seconds):
    """Admit only the original Python-native snapshot profile and source clock."""
    expected_compiler = digest({'python': COMPILER_HASH, 'ink': None})
    require(snapshot.get('source_hash') == digest(source), 'Retained snapshot has a stale source')
    require(snapshot.get('compiled_revision') == source['revision'], 'Retained snapshot revision changed')
    require(snapshot.get('compiler_identity', {}).get('scope') == 'python-native-only' and
            snapshot.get('compiler_hash') == expected_compiler and
            snapshot['compiler_identity'].get('sha256') == expected_compiler,
            'Retained snapshot has a different compiler profile or identity')
    require(snapshot.get('timeline', {}).get('time') == seconds, 'Retained snapshot clock changed')


def save(path, value):
    path = Path(path)
    require(not path.exists(), 'Preserve previous consumer output: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def continue_consumer(failed, project, output, implementation):
    failed, project, output, implementation = map(lambda p: Path(p).resolve(),
                                                (failed, project, output, implementation))
    require(not output.is_relative_to(failed) and not output.is_relative_to(project) and
            not failed.is_relative_to(output) and not project.is_relative_to(output),
            'Continuation output must be separate from retained evidence and source')
    output.mkdir(parents=True, exist_ok=False)
    inputs = Inputs()
    try:
        expected = inputs.read(implementation)['sha256']
        require(implementation_hash() == expected, 'Use the original frozen application')
        helper = load_helper()
        producers = [inputs.add(__file__), inputs.add(TOOLS / 'qualify_character_refinement_v051.py')]
        producers.extend(inputs.add(TOOLS / name) for name in helper.HELPERS)
        original = inputs.read(failed / 'invocation.json')
        failure = inputs.read(failed / 'failure.json')
        require(failure.get('type') == 'FileNotFoundError', 'This continuation requires the retained path-resolution failure')
        require(not (failed / 'result.json').exists(), 'The original numeric attempt already has a result')
        require(original['application_sha256'] == expected, 'Original observation used another application')
        for item in (original['source_files'] + original['source_assets'] +
                     [original['producer'], original['implementation_record']] + original['helpers']):
            inputs.add(item['path'], item)
        require(any(Path(item['path']).resolve() == project / 'project.json'
                    for item in original['source_files']), 'Project differs from the retained observation')
        source = inputs.read(project / 'project.json')
        clock = inputs.read(failed / 'clock.json')
        require(clock['times_seconds'] == helper.TIMES, 'The declared sample clock changed')
        reports = {name: inputs.read(failed / filename) for name, filename in (
            ('parent', 'independent-parent-consumer.json'),
            ('attachments', 'independent-attachment-consumer.json'),
            ('materials', 'independent-material-consumer.json'))}
        require(all(value.get('passed') is True and not value.get('failures') for value in reports.values()),
                'A retained independent GLB consumer did not pass')
        require(all([row['time_seconds'] for row in reports[name]['samples']] == helper.TIMES
                    for name in ('parent', 'attachments')), 'Retained consumers do not cover the declared clock')
        exported = inputs.read(failed / 'animated-export.json')
        require(exported['status'] in ('completed', 'candidate'), 'Original GLB export did not complete')
        glb = inputs.add(exported['path'], exported['result'])
        require(all(value['artifact']['sha256'] == glb['sha256'] for name, value in reports.items()
                    if name != 'attachments') and reports['attachments']['glb_sha256'] == glb['sha256'],
                'The retained consumers refer to another GLB')
        inputs.add(exported['receipt_path'])
        bundle = inputs.read(failed / 'portable-export.json')
        archive = inputs.add(bundle['path'], bundle)
        inputs.add(bundle['receipt_path'])
        restore = inputs.read(failed / 'portable-restore.json')
        require(restore.get('passed') is True and restore['artifact']['sha256'] == archive['sha256'],
                'The retained portable archive consumer did not pass on this archive')
        portable = Path(restore['destination']).resolve()
        require(portable.is_relative_to(failed), 'Portable project escaped the original observation')
        for member in restore['members']:
            path = (portable / member['path']).resolve()
            require(path.is_relative_to(portable), 'Portable member escaped its project')
            inputs.add(path, member)
        reopened = ProjectStore.open(portable).snapshot()
        alignment = []
        for asset_id, asset in reopened.get('media_assets', {}).items():
            if asset.get('alignment_path'):
                inputs.add(portable / asset['alignment_path'], {'sha256': asset['alignment_sha256']})
                inputs.add(portable / asset['path'], {'sha256': asset['sha256']})
                alignment.append({'id': asset_id, 'passed': True})
        require(bool(alignment), 'The portable source lost its speech alignment')
        samples = []
        for index, seconds in enumerate(helper.TIMES):
            path = failed / 'samples' / ('snapshot-' + str(index).zfill(2) + '.json')
            snapshot = inputs.read(path)
            check_snapshot(snapshot, source, seconds)
            for item in DependencyClosure(snapshot, project).manifest():
                inputs.add(item['path'], item)
            samples.append(snapshot)
        portable_dependencies = DependencyClosure(reopened, portable).manifest()
        require(all(Path(item['path']).resolve().is_relative_to(portable) for item in portable_dependencies),
                'The portable source still consumes an external dependency')
        for item in portable_dependencies:
            inputs.add(item['path'], item)
        save(output / 'admission.json', {
            'application_sha256': expected, 'original_failure': failure,
            'original_attempt': str(failed), 'original_invocation': record(failed / 'invocation.json'),
            'continuation_producers': producers, 'source': record(project / 'project.json'),
            'original_snapshot_count': len(samples), 'retained_glb_consumer_passes': list(reports),
            'portable_project': str(portable), 'inputs': list(inputs.records.values()),
            'scope': 'Byte-pinned admission of retained outputs. The original failed checker remains failed.'})
        rows = []
        for index in PORTABLE_INDICES:
            seconds = helper.TIMES[index]
            retained_sample = failed / 'portable-samples' / ('snapshot-' + str(index).zfill(2) + '.json')
            if retained_sample.is_file():
                snapshot = inputs.read(retained_sample)
                check_snapshot(snapshot, reopened, seconds)
                reused = True
            else:
                snapshot = prepare_snapshot(reopened, portable, time=seconds)
                check_snapshot(snapshot, reopened, seconds)
                save(output / 'portable-samples' / ('snapshot-' + str(index).zfill(2) + '.json'), snapshot)
                reused = False
            for item in DependencyClosure(snapshot, portable).manifest():
                inputs.add(item['path'], item)
            original_parts = helper.native_fingerprints(samples[index], project)
            portable_parts = helper.native_fingerprints(snapshot, portable)
            row = {'time_seconds': seconds, 'passed': original_parts == portable_parts,
                   'reused_retained_portable_snapshot': reused,
                   'original': original_parts, 'portable': portable_parts}
            rows.append(row)
            save(output / ('portable-state-' + str(index).zfill(2) + '.json'), row)
            require(row['passed'], 'The original and portable native fingerprints differ')
            print(json.dumps({'portable_state': index, 'passed': True}), flush=True)
        checks = {'original_glb_consumers_retained_pass': True, 'original_portable_archive_retained_pass': True,
                  'original_nineteen_sample_inputs_pinned': len(samples) == len(helper.TIMES),
                  'portable_alignment_identities': all(row['passed'] for row in alignment),
                  'portable_native_geometry_and_materials_exact': all(row['passed'] for row in rows),
                  'portable_dependencies_local': True, 'all_consumed_inputs_unchanged': inputs.verify_unchanged(),
                  'application_unchanged': implementation_hash() == expected}
        save(output / 'inputs.json', {'files': list(inputs.records.values())})
        result = {'schema': 'imaginery.character-refinement-consumer-continuation.v1',
                  'passed': all(checks.values()), 'checks': checks, 'original_attempt': str(failed),
                  'original_attempt_status': 'failed_checker_preserved',
                  'continuation_status': 'portable_fingerprint_stage_completed',
                  'original_sample_count': len(samples), 'portable_sample_count': len(rows),
                  'application_sha256': expected, 'continuation_producers': producers,
                  'glb': glb, 'archive': archive, 'portable_project': str(portable),
                  'portable_alignment_checks': alignment, 'visual_quality_accepted': False,
                  'product_accepted': False}
        save(output / 'result.json', result)
        require(result['passed'], 'Consumer continuation checks did not all pass')
        return result
    except Exception as exc:
        save(output / 'failure.json', {'type': type(exc).__name__, 'message': str(exc)})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--failed', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--implementation', type=Path, required=True)
    args = parser.parse_args()
    result = continue_consumer(args.failed, args.project, args.output, args.implementation)
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()

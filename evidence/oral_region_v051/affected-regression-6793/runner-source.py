"""Run the unrefreshed affected-scope complement on one frozen application."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

sys.dont_write_bytecode = True
WORK = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
OUT = Path(__file__).resolve().parent / 'attempt_a'
EXPECTED = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
MODULES = ['tests/test_actor_surface_v051.py', 'tests/test_actor_v050.py',
           'tests/test_surface_domain_deformation_v051.py', 'tests/test_portable_import_v051.py']


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(path):
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha(path)}


def dump(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def inputs():
    return {path.relative_to(WORK).as_posix(): {'sha256': sha(path), 'bytes': path.stat().st_size}
            for folder in ('app', 'tests', 'tools') for path in sorted((WORK / folder).rglob('*'))
            if path.is_file() and '__pycache__' not in path.parts and path.suffix not in ('.pyc', '.pyo')}


def main():
    if OUT.exists():
        raise SystemExit('Preserve the existing attempt; do not overwrite it.')
    os.environ['IMAGINERY_ROOT'] = str(WORK)
    sys.path[:0] = [str(WORK / 'app'), str(WORK / 'runtime/python')]
    from imaginery.provenance import implementation_hash
    before_hash = implementation_hash()
    assert before_hash == EXPECTED, before_hash
    before = inputs()
    old_path = WORK / 'qualification-receipts/e0c8-affected-111.json'
    focused_path = WORK / 'qualification-receipts/6793-focused.json'
    old = json.loads(old_path.read_text())
    focused = json.loads(focused_path.read_text())
    assert sha(focused_path) == '86af308239d8b80fb789921100e0e082023bbfa5619217dfa99c7d03aaeb956a'
    assert focused['implementation_hash'] == EXPECTED and focused['exit_code'] == 0 and focused['input_files_unchanged']
    assert all(before[path]['sha256'] == value for path, value in focused['inputs_before'].items())
    covered = [value for value in focused['command'] if value.startswith('tests/')]
    assert set(MODULES) == set(old['tests']) - set(covered)
    assert not set(MODULES) & set(covered)
    OUT.mkdir(parents=True)
    refs = OUT / 'reference-receipts'
    refs.mkdir()
    for path in (old_path, focused_path, Path(focused['stdout']['path'])):
        data = path.read_bytes()
        if path.suffix == '.log':
            assert hashlib.sha256(data).hexdigest() == focused['stdout']['sha256']
        (refs / path.name).write_bytes(data)
    dump('source-before.json', {'implementation_hash': before_hash, 'files': before,
                                'scope': 'All regular app/test/tool inputs, excluding interpreter caches.'})
    archive = OUT / 'source-before.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as retained:
        for path, entry in before.items():
            data = (WORK / path).read_bytes()
            assert hashlib.sha256(data).hexdigest() == entry['sha256']
            item = zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = ((WORK / path).stat().st_mode & 0xffff) << 16
            retained.writestr(item, data)
    env = dict(os.environ)
    configured = {'PYTHONPATH': 'app:runtime/python', 'IMAGINERY_ROOT': str(WORK),
                  'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1', 'PYTHONDONTWRITEBYTECODE': '1',
                  'QT_QPA_PLATFORM': 'offscreen', 'IMAGINERY_RESOURCE_STATE': str(OUT / 'resource-state')}
    env.update(configured)
    env.pop('PYTEST_ADDOPTS', None)
    env.pop('PYTEST_PLUGINS', None)
    command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
               '--basetemp', str(OUT / 'pytest-tmp'), '--junitxml', str(OUT / 'junit.xml'), *MODULES]
    contract = {'schema': 'imaginery.affected-regression-exact-basis.v1',
                'expected_application_hash': EXPECTED, 'cwd': str(WORK), 'command': command,
                'environment': configured, 'pytest_version': importlib.metadata.version('pytest'),
                'python': sys.version, 'selected_modules': MODULES,
                'prior_affected_scope': identity(old_path), 'separate_current_72_receipt': identity(focused_path),
                'already_current_modules_not_repeated': covered,
                'scope_choice': 'The exact prior affected-111 module complement of the already current 72-case oral/consumer/speech/face-normal receipt. Disjoint module scopes; prior counts are not added to this result.',
                'source_input_archive': identity(archive), 'input_file_count': len(before),
                'input_bytes': sum(value['bytes'] for value in before.values()),
                'harness': identity(Path(__file__)), 'started_at_utc': datetime.now(timezone.utc).isoformat()}
    dump('command.json', contract)
    print(json.dumps({'status': 'running', 'out': str(OUT), 'application_hash': before_hash,
                      'modules': MODULES, 'input_files': len(before)}), flush=True)
    began = time.monotonic()
    with (OUT / 'stdout.txt').open('w') as stream:
        process = subprocess.run(command, cwd=WORK, env=env, stdout=stream, stderr=subprocess.STDOUT)
    duration = time.monotonic() - began
    after_hash = implementation_hash()
    after = inputs()
    changed = [path for path in sorted(set(before) | set(after)) if before.get(path) != after.get(path)]
    dump('source-after.json', {'implementation_hash': after_hash, 'files': after, 'changed_paths': changed})
    cases = []
    if (OUT / 'junit.xml').is_file():
        document = ET.parse(OUT / 'junit.xml').getroot()
        for node in document.iter('testcase'):
            status = ('failed' if node.find('failure') is not None else 'error' if node.find('error') is not None
                      else 'skipped' if node.find('skipped') is not None else 'passed')
            cases.append({'class': node.attrib.get('classname'), 'name': node.attrib.get('name'),
                          'seconds': float(node.attrib.get('time', 0)), 'status': status})
    counts = Counter(case['status'] for case in cases)
    modules = {}
    for case in cases:
        row = modules.setdefault(case['class'], {'passed': 0, 'failed': 0, 'error': 0, 'skipped': 0})
        row[case['status']] += 1
    passed = process.returncode == 0 and bool(cases) and counts['failed'] == counts['error'] == 0 and not changed and after_hash == EXPECTED
    receipt = {'schema': 'imaginery.affected-regression-exact-basis-result.v1',
               'passed': passed, 'application_hash_before': before_hash, 'application_hash_after': after_hash,
               'application_unchanged': before_hash == after_hash == EXPECTED,
               'all_app_test_tool_inputs_unchanged': not changed, 'changed_paths': changed,
               'selected_modules': MODULES, 'exit_code': process.returncode, 'duration_seconds': duration,
               'counts': {name: counts[name] for name in ['passed', 'failed', 'error', 'skipped']},
               'module_results': modules, 'cases': cases, 'contract': identity(OUT / 'command.json'),
               'stdout': identity(OUT / 'stdout.txt'),
               'junit': identity(OUT / 'junit.xml') if (OUT / 'junit.xml').is_file() else None,
               'source_before': identity(OUT / 'source-before.json'),
               'source_after': identity(OUT / 'source-after.json'),
               'source_archive': identity(archive), 'separate_current_72_receipt': identity(refs / focused_path.name),
               'overlap_note': 'These four executed modules are disjoint from the separate final 72-case receipt. Historical 111 and other receipts are preserved with their original basis, not counted again.',
               'finished_at_utc': datetime.now(timezone.utc).isoformat()}
    dump('summary.json', receipt)
    print(json.dumps({key: receipt[key] for key in ['passed', 'application_hash_after', 'all_app_test_tool_inputs_unchanged', 'exit_code', 'duration_seconds', 'counts', 'module_results']}, indent=2), flush=True)
    print((OUT / 'stdout.txt').read_text()[-3500:], flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()

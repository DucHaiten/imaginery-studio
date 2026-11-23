"""Retain the original relative-root failure and verify only the staged fix."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent
OUT = BASE / 'verification'
MAIN = Path('/workspace/scratch/4e40bba42bb2/imaginery-studio')
ORAL = BASE.parent / 'oral_region_work'
EXPECTED_APP = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
VOICE = MAIN / 'runtime/models/piper-vi-vais1000'
OLD = BASE / 'historical/fetch_models_v050.py'
FIXED = BASE / 'overlay/tools/fetch_models_v050.py'
TEST = BASE / 'overlay/tests/test_fetch_models_root_v051.py'


def identity(path):
    path = Path(path)
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha}


def dump(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def app_hash(root):
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': 'app:runtime/python',
           'IMAGINERY_ROOT': str(root)}
    result = subprocess.run([sys.executable, '-c',
        'from imaginery.provenance import implementation_hash; print(implementation_hash())'],
        cwd=root, env=env, capture_output=True, text=True, check=True)
    value = result.stdout.strip()
    assert value == EXPECTED_APP, (str(root), value)
    return value


def capture():
    manifest = json.loads((VOICE / 'provenance.json').read_text())
    model_files = [VOICE / item['file'] for item in manifest['files']]
    stable = [*model_files, VOICE / 'provenance.json',
              BASE.parent / 'speech_route_audit_v051/published_fetch_models_v050.py', OLD,
              MAIN / 'tools/fetch_models_v050.py', FIXED, TEST]
    native = BASE.parent / 'oral_region_native/attempt_d'
    stable += [native / name for name in ['contract.json', 'qualification-source.py', 'runner-source.py']]
    return {'main_application_hash': app_hash(MAIN), 'oral_application_hash': app_hash(ORAL),
            'files': [identity(path) for path in stable]}


def run(name, command, cwd):
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
    env.pop('PYTEST_ADDOPTS', None)
    env.pop('PYTEST_PLUGINS', None)
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
    (OUT / (name + '.stdout.txt')).write_text(result.stdout)
    (OUT / (name + '.stderr.txt')).write_text(result.stderr)
    receipt = {'command': command, 'cwd': str(cwd), 'exit_code': result.returncode,
               'stdout': identity(OUT / (name + '.stdout.txt')),
               'stderr': identity(OUT / (name + '.stderr.txt'))}
    dump(name + '.json', receipt)
    return result, receipt


def main():
    if OUT.exists():
        raise SystemExit('Preserve the existing verification attempt.')
    old_data = OLD.read_bytes()
    assert identity(OLD)['sha256'] == 'f8ddb1ffdcac2b5b2680f7e6214a7ed5f24642f3de3edad72a82e3a9debbcd7c'
    assert FIXED.read_bytes() == old_data.replace(b'def fetch(root,verify_only=False):\n',
        b'def fetch(root,verify_only=False):\n    root=Path(root).resolve()\n')
    OUT.mkdir()
    before = capture()
    dump('inputs-before.json', before)
    original, old_receipt = run('original-relative-root-failure',
        [sys.executable, str(OLD), '--root', 'runtime/models/piper-vi-vais1000', '--verify'], MAIN)
    expected_failure = original.returncode != 0 and 'ValueError' in original.stderr and 'relative_to' in original.stderr
    dump('original-failure-description.json', {
        'observed_by': 'Root during final main integration; independently reproduced here with the exact historical script.',
        'mechanism': 'Each payload is resolved to an absolute path, but the unnormalized relative root is passed to path.relative_to when recording the first verified payload.',
        'relative_root': 'runtime/models/piper-vi-vais1000', 'expected_failure_reproduced': expected_failure,
        'script': identity(OLD), 'receipt': old_receipt})
    regression, test_receipt = run('focused-regression',
        [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
         '--basetemp', str(OUT / 'pytest-tmp'), '--junitxml', str(OUT / 'junit.xml'), str(TEST)], BASE / 'overlay')
    actual, actual_receipt = run('fixed-relative-root-actual-voice',
        [sys.executable, str(FIXED), '--root', 'runtime/models/piper-vi-vais1000', '--verify'], MAIN)
    actual_cli = json.loads(actual.stdout) if actual.returncode == 0 else None
    spec = importlib.util.spec_from_file_location('fixed_voice_fetcher_verification', FIXED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    actual_files = module.fetch(VOICE, verify_only=True)
    dump('fixed-absolute-root-actual-files.json', actual_files)
    after = capture()
    dump('inputs-after.json', after)
    cases = list(ET.parse(OUT / 'junit.xml').getroot().iter('testcase')) if (OUT / 'junit.xml').is_file() else []
    counts = {'passed': 0, 'failed': 0, 'errors': 0, 'skipped': 0}
    for case in cases:
        status = 'failed' if case.find('failure') is not None else 'errors' if case.find('error') is not None else 'skipped' if case.find('skipped') is not None else 'passed'
        counts[status] += 1
    unchanged = before == after
    passed = (expected_failure and regression.returncode == 0 and counts == {'passed': 3, 'failed': 0, 'errors': 0, 'skipped': 0}
              and actual.returncode == 0 and actual_cli == {'status': 'verified', 'files': 4, 'bytes': 63207012}
              and len(actual_files['files']) == 4 and actual_files['bytes'] == 63207012 and unchanged)
    result = {'schema': 'imaginery.model-fetcher-relative-root-fix.v1', 'passed': passed,
              'change': 'Normalize root once with Path(root).resolve() at the start of fetch; every other historical script byte is preserved.',
              'code': identity(FIXED), 'test': identity(TEST), 'historical_script': identity(OLD),
              'original_relative_root_failure_reproduced': expected_failure,
              'focused_regression': test_receipt, 'counts': counts,
              'actual_relative_root_verification': actual_receipt, 'actual_result': actual_cli,
              'actual_file_identities': actual_files, 'all_captured_inputs_unchanged': unchanged,
              'application_hash': EXPECTED_APP, 'main_and_oral_application_hash_unchanged': unchanged,
              'native_d_source_identities_unchanged': unchanged, 'installed_model_and_metadata_unchanged': unchanged,
              'download_performed': False, 'main_or_oral_source_edit_performed': False,
              'harness': identity(Path(__file__)), 'finished_at_utc': datetime.now(timezone.utc).isoformat()}
    dump('summary.json', result)
    print(json.dumps({'passed': passed, 'counts': counts, 'actual_result': actual_cli,
                      'original_failure_reproduced': expected_failure, 'all_inputs_unchanged': unchanged,
                      'code_sha256': result['code']['sha256'], 'test_sha256': result['test']['sha256'],
                      'summary': str(OUT / 'summary.json')}, indent=2))
    if not passed:
        print(original.stderr[-2000:])
        print(regression.stdout[-3000:])
        print(actual.stderr[-2000:])
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()

"""Repeat only the uncollected tests with the existing project pytest runtime."""
from __future__ import annotations
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent
OUT = BASE / 'verification_b'
SPEC = importlib.util.spec_from_file_location('retained_initial_verifier', BASE / 'verify_fix.py')
BASIS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BASIS)


def dump(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2) + '\n')


def main():
    if OUT.exists():
        raise SystemExit('Preserve the previous attempt.')
    initial = json.loads((BASE / 'verification/summary.json').read_text())
    assert initial['original_relative_root_failure_reproduced']
    assert initial['actual_result'] == {'status': 'verified', 'files': 4, 'bytes': 63207012}
    assert initial['all_captured_inputs_unchanged']
    assert initial['code'] == BASIS.identity(BASIS.FIXED)
    assert initial['test'] == BASIS.identity(BASIS.TEST)
    OUT.mkdir()
    before = BASIS.capture()
    dump('inputs-before.json', before)
    env = {**os.environ, 'PYTHONPATH': str(BASIS.MAIN / 'runtime/python'),
           'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
    env.pop('PYTEST_ADDOPTS', None)
    env.pop('PYTEST_PLUGINS', None)
    command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
               '--basetemp', str(OUT / 'pytest-tmp'), '--junitxml', str(OUT / 'junit.xml'), str(BASIS.TEST)]
    result = subprocess.run(command, cwd=BASE / 'overlay', env=env, capture_output=True, text=True)
    (OUT / 'stdout.txt').write_text(result.stdout)
    (OUT / 'stderr.txt').write_text(result.stderr)
    after = BASIS.capture()
    dump('inputs-after.json', after)
    cases = list(ET.parse(OUT / 'junit.xml').getroot().iter('testcase')) if (OUT / 'junit.xml').is_file() else []
    counts = {'passed': 0, 'failed': 0, 'errors': 0, 'skipped': 0}
    for case in cases:
        status = 'failed' if case.find('failure') is not None else 'errors' if case.find('error') is not None else 'skipped' if case.find('skipped') is not None else 'passed'
        counts[status] += 1
    passed = result.returncode == 0 and counts == {'passed': 3, 'failed': 0, 'errors': 0, 'skipped': 0} and before == after
    receipt = {'schema': 'imaginery.model-fetcher-relative-root-regression.v1', 'passed': passed,
               'command': command, 'cwd': str(BASE / 'overlay'),
               'environment': {key: env[key] for key in ['PYTHONPATH', 'PYTHONDONTWRITEBYTECODE', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD']},
               'exit_code': result.returncode, 'counts': counts, 'all_captured_inputs_unchanged': before == after,
               'application_hash': BASIS.EXPECTED_APP, 'code': BASIS.identity(BASIS.FIXED),
               'test': BASIS.identity(BASIS.TEST), 'original_verification_summary': BASIS.identity(BASE / 'verification/summary.json'),
               'original_verification_scope': 'The old relative-root failure and fixed four-file actual verification already succeeded. Initial test collection failed because pytest was absent from the unconfigured interpreter path; this fresh attempt changes only the test runtime path.',
               'actual_model_verification_not_repeated': True, 'harness': BASIS.identity(Path(__file__)),
               'stdout': BASIS.identity(OUT / 'stdout.txt'), 'stderr': BASIS.identity(OUT / 'stderr.txt')}
    dump('summary.json', receipt)
    print(json.dumps({'passed': passed, 'counts': counts, 'all_captured_inputs_unchanged': before == after,
                      'summary': str(OUT / 'summary.json')}, indent=2))
    print(result.stdout)
    print(result.stderr)
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()

"""Run the recorded SurfaceDomain regression plus paint and asset adoption.

Reuse the SurfaceDomain runner's input, runtime and JUnit readers. This wrapper
adds external evidence directories and explicit nongit checkout provenance.
No selection exclusions or fixture-dependent skip overrides are introduced.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import time
import traceback
import zipfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    'surface_domain_validation', ROOT / 'tools/validate_surface_domain_v051.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
PAINT_TESTS = ['tests/test_surface_paint' + suffix + '_v051.py'
               for suffix in ('', '_integration', '_qualification')]
PAINT_TESTS.append('tests/test_asset_adoption_v051.py')
base.TOOL_INPUTS += ['tools/validate_surface_paint_v051.py',
                     'tools/qualify_surface_paint_v051.py']


def archive_sources(out, label, groups):
    hashes = {name: value for group in groups.values() for name, value in group.items()}
    path, mismatches = out / (label + '-sources.zip'), []
    with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, expected in sorted(hashes.items()):
            payload = (ROOT / name).read_bytes()
            observed = hashlib.sha256(payload).hexdigest()
            if observed != expected:
                mismatches.append({'path': name, 'expected': expected, 'observed': observed})
            archive.writestr(name, payload)
    return {'path': str(path), 'sha256': base.sha(path), 'bytes': path.stat().st_size,
            'file_count': len(hashes), 'mismatches': mismatches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--expected-implementation', required=True)
    parser.add_argument('--basis-receipt', type=Path, required=True,
                        help='Original SurfaceDomain final-validation receipt')
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists():
        raise SystemExit('Preserve the existing attempt and choose a new output directory')
    basis = json.loads(args.basis_receipt.read_text())
    original = basis.get('test_modules') or [value for value in basis['command']
                                            if value.startswith('tests/') and value.endswith('.py')]
    expected_original = [*base.TEST_MODULES, 'tests/test_surface_domain_qualification_v051.py']
    if original != expected_original:
        raise SystemExit('The supplied receipt differs from the recorded 29-module regression scope')
    tests = [*original, *PAINT_TESTS]
    if any(not (ROOT / name).is_file() for name in tests):
        raise SystemExit('A required test module is unavailable')
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'runtime/python')]
    os.environ['IMAGINERY_ROOT'] = str(ROOT)
    from imaginery.provenance import implementation_hash
    implementation_before = implementation_hash()
    if implementation_before != args.expected_implementation:
        raise SystemExit('Application differs from coordinated frozen basis: ' + implementation_before)
    before, runtime_before = base.source_hashes(True), base.runtime_identity()
    out.mkdir(parents=True, exist_ok=False)
    (out / 'basis-receipt.json').write_bytes(args.basis_receipt.read_bytes())
    settings = {'PYTHONPATH': 'app:runtime/python', 'PYTHONDONTWRITEBYTECODE': '1',
                'IMAGINERY_ROOT': str(ROOT), 'QT_QPA_PLATFORM': 'offscreen',
                'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
    environment = {**os.environ, **settings}
    command = [sys.executable, '-m', 'pytest', '-q', '--disable-warnings',
               '--junitxml=' + str(out / 'results.xml'), *tests]
    shell_command = shlex.join(['env', *[key + '=' + value for key, value in settings.items()], *command])
    (out / 'command.txt').write_text(shell_command + '\n')
    archive_before = archive_sources(out, 'before', before)
    git = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, capture_output=True)
    summary = {'schema': 'imaginery.surface-paint-affected-validation.v051', 'status': 'preparing',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'started_at_utc': base.now(),
        'repository_root': str(ROOT), 'command': command, 'shell_command': shell_command,
        'runner_command': [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        'runner_sha256': base.sha(__file__), 'environment': settings, 'test_modules': tests,
        'basis_receipt': {'path': str(out / 'basis-receipt.json'), 'sha256': base.sha(out / 'basis-receipt.json')},
        'git_head': git.stdout.strip() if git.returncode == 0 else None,
        'checkout_kind': 'git' if git.returncode == 0 else 'retained_source_copy_without_git_metadata',
        'host': {'platform': platform.platform(), 'uname': dict(platform.uname()._asdict()),
                 'cpu_count': os.cpu_count(),
                 'cpu_affinity': sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None},
        'runtime_before': runtime_before, 'source_hashes_before': before,
        'source_archive_before': archive_before, 'implementation_hash_before': implementation_before,
        'expected_implementation_hash': args.expected_implementation, 'final_product_acceptance': False,
        'scope': 'The exact prior 29 affected SurfaceDomain modules plus three paint modules and explicit asset adoption; '
                 'original fixture skip semantics preserved. Linux CPU execution, no full product acceptance.'}
    base.atomic_json(out / 'summary.json', summary)
    if base.source_hashes(True) != before or implementation_hash() != implementation_before or archive_before['mismatches']:
        summary.update(status='invalidated_before_pytest', finished_at_utc=base.now())
        base.atomic_json(out / 'summary.json', summary)
        raise SystemExit('Inputs changed while preparing; pytest was not started')
    summary.update(status='running', pytest_started_at_utc=base.now())
    base.atomic_json(out / 'summary.json', summary)
    print(json.dumps({'event': 'started', 'test_modules': len(tests),
                      'implementation_hash': implementation_before}), flush=True)
    start, last, process, runner_error, code = time.monotonic(), 0, None, None, 1
    with (out / 'pytest.log').open('wb', buffering=0) as log:
        try:
            process = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
            while process.poll() is None:
                elapsed = time.monotonic() - start
                if elapsed - last >= 30:
                    raw = (out / 'pytest.log').read_bytes()
                    progress = {'event': 'running', 'elapsed_seconds': round(elapsed, 2),
                                'log_bytes': len(raw), 'latest_output': raw[-1200:].decode(errors='replace')}
                    base.atomic_json(out / 'progress.json', progress)
                    print(json.dumps(progress), flush=True)
                    last = elapsed
                time.sleep(1)
            code = process.returncode
        except BaseException:
            runner_error = traceback.format_exc()
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            code = process.returncode if process is not None else 1
            log.write(runner_error.encode())
    after, runtime_after = base.source_hashes(True), base.runtime_identity()
    implementation_after = implementation_hash()
    archive_after = archive_sources(out, 'after', after)
    changes = {group: sorted(name for name in set(before[group]) | set(after[group])
                            if before[group].get(name) != after[group].get(name)) for group in before}
    counts, failures, skipped, xml_error = base.read_results(out / 'results.xml')
    stable = (not any(changes.values()) and implementation_before == implementation_after
              and runtime_before == runtime_after and not archive_before['mismatches']
              and not archive_after['mismatches'])
    passed = code == 0 and runner_error is None and xml_error is None and counts['tests'] > 0 and not failures
    summary.update(status='passed' if passed and stable else 'invalidated' if passed else 'failed',
        finished_at_utc=base.now(), elapsed_seconds=time.monotonic() - start,
        exit_code=code, runner_error=runner_error, xml_error=xml_error,
        counts=counts, failures=failures, skipped=skipped,
        passed=counts['tests'] - counts['failures'] - counts['errors'] - counts['skipped'],
        source_hashes_after=after, source_archive_after=archive_after, changed_sources=changes,
        source_inputs_unchanged=not any(changes.values()), implementation_hash_after=implementation_after,
        implementation_unchanged=implementation_before == implementation_after,
        runtime_after=runtime_after, runtime_identity_unchanged=runtime_before == runtime_after,
        artifacts=[{'path': str(p), 'sha256': base.sha(p), 'bytes': p.stat().st_size}
                   for p in (Path(__file__).resolve(), out / 'basis-receipt.json', out / 'command.txt',
                             out / 'pytest.log', out / 'results.xml', out / 'before-sources.zip',
                             out / 'after-sources.zip') if p.is_file()])
    base.atomic_json(out / 'summary.json', summary)
    print(json.dumps({'event': 'finished', 'status': summary['status'], 'counts': counts,
        'passed': summary['passed'], 'elapsed_seconds': summary['elapsed_seconds'],
        'changed_sources': changes, 'implementation_hash': implementation_after}), flush=True)
    return code if code else 0 if summary['status'] == 'passed' else 2


if __name__ == '__main__':
    raise SystemExit(main())

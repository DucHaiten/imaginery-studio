"""Retain one affected SurfaceDomain regression attempt on an explicit basis.

Run from the repository's configured Python runtime. The output directory must
be new. Source, helper and fixture bytes are captured before and after pytest;
failures and skips remain in the original XML, log and summary.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[1]
TEST_MODULES = [
    'tests/test_' + name + '.py' for name in (
        'surface_domain_v051', 'surface_topology_v051',
        'surface_domain_integration_v051', 'surface_domain_deformation_v051',
        'authoring_geometry_v051', 'authoring_brush_v051', 'authoring_uv_v051',
        'authoring_topology_v051', 'authoring_session_v051',
        'authoring_spatial_session_v051', 'authoring_step_v051',
        'authoring_protocol_v051', 'authoring_task_v051', 'asset_topology_v051',
        'asset_authoring_v051', 'asset_consumer_v051',
        'asset_qualification_harness_v051', 'geometry_cache_relocation_v051',
        'procedural_authoring_v051', 'procedural_production_v051',
        'continuation_reconcile_v051', 'diagnosis_request_preflight_v051',
        'diagnosis_mesh_application_v051', 'physics_mesh_correspondence_v051',
    )
] + [
    'tests/test_assets.py', 'tests/test_assets_upgrade.py',
    'tests/test_animation_pipeline.py', 'tests/test_portable_import_v051.py',
]
TOOL_INPUTS = [
    'tools/validate_surface_domain_v051.py',
    'tools/consume_asset_exports_v051.py',
    'tools/qualify_asset_production_v051.py',
]
CONFIG_INPUTS = [
    'pytest.ini', 'pyproject.toml', 'setup.cfg', 'setup.py', 'tox.ini',
    'requirements-runtime.txt', 'requirements-runtime-v050.lock',
    'requirements-runtime-v050-windows.lock', 'requirements-build-windows.txt',
    'runtime/PACKAGE_MANIFEST.json', 'runtime/requirements.lock',
    'vendor/ink/package.json', 'vendor/ink/package-lock.json',
]
RUNTIME_PACKAGES = (
    'numpy', 'trimesh', 'python-fcl', 'mitsuba', 'drjit', 'pytest', 'Pillow',
    'pygltflib', 'jsonschema', 'scipy', 'PySide6', 'OpenEXR', 'imageio',
)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    temporary = Path(str(path) + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n')
    temporary.replace(path)


def visible_inputs(directory):
    return [p for p in directory.rglob('*') if p.is_file()
            and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts
            and p.suffix not in ('.pyc', '.pyo')]


def file_hashes(paths):
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(set(paths)) if p.is_file()}


def source_hashes(include_harness):
    tests = visible_inputs(ROOT / 'tests')
    tools = list(TOOL_INPUTS)
    if include_harness:
        tools.append('tools/qualify_surface_domain_v051.py')
    configs = [ROOT / name for name in CONFIG_INPUTS]
    fixtures = [p for p in tests if p.suffix != '.py']
    fixtures += [ROOT / 'examples/structured_assets/bench_vise.json']
    fixtures += visible_inputs(ROOT / 'assets/library/models/lee_perry_smith_original')
    if include_harness:
        fixtures += [ROOT / 'examples/structured_assets/surface_survey_compass.json']
        fixtures += visible_inputs(ROOT / 'examples/structured_assets/inputs')
        fixtures += visible_inputs(ROOT / 'assets/generation-inputs/dejavu')
    support = [ROOT / 'vendor/ink/worker.cjs']
    return {
        'application_sources': file_hashes(visible_inputs(ROOT / 'app')),
        'test_sources': file_hashes([p for p in tests if p.suffix == '.py'] + [ROOT / 'conftest.py']),
        'test_configuration': file_hashes(configs),
        'tool_sources': file_hashes([ROOT / name for name in tools]),
        'fixture_inputs': file_hashes(fixtures),
        'implementation_support': file_hashes(support),
    }


def retain_bytes(out, label, groups):
    hashes = {name: digest for group in groups.values() for name, digest in group.items()}
    mismatches = []
    archive = out / (label + '-sources.zip')
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED) as stream:
        for name, expected in sorted(hashes.items()):
            payload = (ROOT / name).read_bytes()
            observed = hashlib.sha256(payload).hexdigest()
            if observed != expected:
                mismatches.append({'path': name, 'expected': expected, 'observed': observed})
            stream.writestr(name, payload)
    return {'path': archive.relative_to(ROOT).as_posix(), 'sha256': sha(archive),
            'bytes': archive.stat().st_size, 'file_count': len(hashes), 'mismatches': mismatches}


def runtime_identity():
    packages = {}
    for name in RUNTIME_PACKAGES:
        try:
            dist = importlib.metadata.distribution(name)
            packages[name] = {'version': dist.version, 'location': str(dist.locate_file('').resolve())}
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    from imaginery.provenance import _native_implementation_files
    native = []
    for name, path in _native_implementation_files(ROOT / 'app/imaginery'):
        native.append({'identity': name, 'path': str(path.resolve()),
                       'sha256': sha(path), 'bytes': path.stat().st_size})
    executable = Path(sys.executable).resolve()
    return {
        'python': sys.version, 'python_executable': str(executable),
        'python_executable_sha256': sha(executable), 'python_prefix': sys.prefix,
        'runtime_python_path': str((ROOT / 'runtime/python').resolve()),
        'package_metadata': packages, 'native_implementation_inputs': native,
    }


def read_results(path):
    counts = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
    failures, skipped = [], []
    if not path.is_file():
        return counts, failures, skipped, 'pytest did not produce a JUnit XML document'
    try:
        tree = ET.parse(path).getroot()
        suites = [tree] if tree.tag == 'testsuite' else list(tree.findall('testsuite'))
        for suite in suites:
            for name in counts:
                counts[name] += int(suite.attrib.get(name, 0))
            for case in suite.findall('testcase'):
                for kind in ('failure', 'error', 'skipped'):
                    for issue in case.findall(kind):
                        value = {'classname': case.attrib.get('classname'),
                                 'name': case.attrib.get('name'), 'kind': kind,
                                 'message': issue.attrib.get('message'),
                                 'type': issue.attrib.get('type'), 'detail': issue.text}
                        (skipped if kind == 'skipped' else failures).append(value)
        return counts, failures, skipped, None
    except (ET.ParseError, ValueError) as exc:
        return counts, failures, skipped, str(exc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, help='New evidence attempt directory, relative to the repository')
    parser.add_argument('--expected-implementation', required=True)
    parser.add_argument('--include-surface-harness-test', action='store_true')
    parser.add_argument('--upstream-test-provenance', type=Path)
    args = parser.parse_args()
    out = (ROOT / args.out).resolve()
    if not out.is_relative_to(ROOT / 'evidence/surface_domain_v051'):
        raise SystemExit('Output must be a new SurfaceDomain evidence attempt')
    if out.exists():
        raise SystemExit('Evidence directory already exists; preserve it and choose a new attempt')
    tests = list(TEST_MODULES)
    if args.include_surface_harness_test:
        tests.append('tests/test_surface_domain_qualification_v051.py')
    missing = [name for name in tests if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit('Selected test files are missing: ' + ', '.join(missing))
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'runtime/python')]
    os.environ['IMAGINERY_ROOT'] = str(ROOT)
    from imaginery.provenance import implementation_hash
    implementation_before = implementation_hash()
    if implementation_before != args.expected_implementation:
        raise SystemExit('Application differs from coordinated frozen implementation: ' + implementation_before)
    before = source_hashes(args.include_surface_harness_test)
    runtime_before = runtime_identity()
    out.mkdir(parents=True, exist_ok=False)
    provenance = None
    if args.upstream_test_provenance:
        payload = args.upstream_test_provenance.read_bytes()
        (out / 'upstream-test-provenance.json').write_bytes(payload)
        provenance = {'path': (out / 'upstream-test-provenance.json').relative_to(ROOT).as_posix(),
                      'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload)}
    settings = {
        'PYTHONPATH': 'app:runtime/python', 'PYTHONDONTWRITEBYTECODE': '1',
        'IMAGINERY_ROOT': str(ROOT), 'QT_QPA_PLATFORM': 'offscreen',
        'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
    }
    environment = dict(os.environ)
    environment.update(settings)
    command = [sys.executable, '-m', 'pytest', '-q', '--disable-warnings',
               '--junitxml=' + str(out / 'results.xml'), *tests]
    shell_command = shlex.join(['env', *[key + '=' + value for key, value in settings.items()], *command])
    archive_before = retain_bytes(out, 'before', before)
    summary = {
        'schema': 'imaginery.surface-domain-affected-validation.v051', 'status': 'preparing',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'started_at_utc': now(),
        'command': command, 'shell_command': shell_command, 'environment': settings,
        'runner_command': [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        'runner_sha256': sha(__file__), 'test_modules': tests,
        'git_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'host': {'platform': platform.platform(), 'uname': dict(platform.uname()._asdict()),
                 'cpu_count': os.cpu_count(),
                 'cpu_affinity': sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None},
        'runtime_before': runtime_before, 'source_hashes_before': before,
        'source_archive_before': archive_before, 'upstream_test_provenance': provenance,
        'implementation_hash_before': implementation_before,
        'expected_implementation_hash': args.expected_implementation,
        'final_product_acceptance': False,
        'scope': str(len(tests)) + ' explicitly selected affected regression modules for retained rigid metric SurfaceDomain, its ordinary authoring routes, material consumers, export, relocation and existing deformation separation. Linux CPU execution; no full Studio or visual acceptance is inferred.',
        'source_scope': 'All non-cache application files; all Python test sources and conftest; pytest/build/runtime configuration; imported qualification and export helper scripts; original fixture/example/font inputs and the implementation worker. Source archives retain the hashed bytes.',
    }
    atomic_json(out / 'summary.json', summary)
    (out / 'command.txt').write_text(shell_command + '\n')
    current = source_hashes(args.include_surface_harness_test)
    if current != before or implementation_hash() != implementation_before or archive_before['mismatches']:
        summary.update(status='invalidated_before_pytest', finished_at_utc=now(), source_hashes_at_launch=current)
        atomic_json(out / 'summary.json', summary)
        raise SystemExit('Inputs changed while preparing the attempt; no pytest process was started')
    summary.update(status='running', pytest_started_at_utc=now())
    atomic_json(out / 'summary.json', summary)
    print(json.dumps({'event': 'started', 'test_modules': len(tests),
        'application_files': len(before['application_sources']),
        'test_source_files': len(before['test_sources']),
        'implementation_hash': implementation_before}), flush=True)
    start = time.monotonic()
    process = None
    runner_error = None
    code = 1
    with (out / 'pytest.log').open('wb', buffering=0) as log:
        try:
            process = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
            printed = 0.0
            while process.poll() is None:
                elapsed = time.monotonic() - start
                if elapsed - printed >= 30:
                    raw = (out / 'pytest.log').read_bytes()
                    progress = {'event': 'running', 'elapsed_seconds': round(elapsed, 2),
                        'log_bytes': len(raw), 'latest_output': raw[-1200:].decode('utf-8', errors='replace')}
                    atomic_json(out / 'progress.json', progress)
                    print(json.dumps(progress), flush=True)
                    printed = elapsed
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
            if process is not None:
                code = process.returncode
            log.write(runner_error.encode())
    elapsed = time.monotonic() - start
    after = source_hashes(args.include_surface_harness_test)
    implementation_after = implementation_hash()
    runtime_after = runtime_identity()
    archive_after = retain_bytes(out, 'after', after)
    changes = {group: sorted(name for name in set(before[group]) | set(after[group])
                           if before[group].get(name) != after[group].get(name)) for group in before}
    counts, failures, skipped, xml_error = read_results(out / 'results.xml')
    stable = (not any(changes.values()) and implementation_before == implementation_after
              and runtime_before == runtime_after and not archive_before['mismatches']
              and not archive_after['mismatches'])
    passed = (code == 0 and runner_error is None and xml_error is None
              and counts['tests'] > 0 and not counts['failures'] and not counts['errors'])
    summary.update(
        status='passed' if passed and stable else 'invalidated' if passed else 'failed',
        finished_at_utc=now(), elapsed_seconds=elapsed, exit_code=code,
        runner_error=runner_error, xml_error=xml_error, counts=counts, failures=failures,
        skipped=skipped, passed=counts['tests'] - counts['failures'] - counts['errors'] - counts['skipped'],
        source_hashes_after=after, source_archive_after=archive_after,
        changed_sources=changes, source_inputs_unchanged=not any(changes.values()),
        implementation_hash_after=implementation_after,
        implementation_unchanged=implementation_before == implementation_after,
        runtime_after=runtime_after, runtime_identity_unchanged=runtime_before == runtime_after,
        artifacts=[{'path': p.relative_to(ROOT).as_posix(), 'sha256': sha(p), 'bytes': p.stat().st_size}
                   for p in (Path(__file__).resolve(), out / 'command.txt', out / 'pytest.log',
                             out / 'results.xml', out / 'before-sources.zip', out / 'after-sources.zip',
                             out / 'upstream-test-provenance.json') if p.is_file()],
    )
    atomic_json(out / 'summary.json', summary)
    print(json.dumps({'event': 'finished', 'status': summary['status'], 'counts': counts,
        'passed': summary['passed'], 'elapsed_seconds': elapsed, 'changed_sources': changes,
        'implementation_hash': implementation_after, 'runtime_identity_unchanged': runtime_before == runtime_after}), flush=True)
    return code if code else 0 if summary['status'] == 'passed' else 2


if __name__ == '__main__':
    raise SystemExit(main())

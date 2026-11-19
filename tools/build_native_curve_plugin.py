#!/usr/bin/env python3
"""Build the pinned CPU B-spline plugin without changing the running runtime.

--output must name a new file outside runtime/. Installation is a separate,
explicit --install action after compilation. No network access is performed.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'runtime/sources/imaginery-bsplinecurve'
INSTALL_TARGET = ROOT / 'runtime/native/plugins/imaginery_bsplinecurve.so'
CURVE_MANIFEST = ROOT / 'runtime/native/CURVE_PLUGIN.json'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def under(base, relative):
    path = (base / relative).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError('Manifest path escapes its base: ' + str(relative))
    return path


def verify_inputs():
    manifest_path = SOURCE / 'SOURCES.json'
    manifest = json.loads(manifest_path.read_text())
    records = [(SOURCE, item) for item in manifest['files']]
    records.append((ROOT, manifest['build_tool']))
    runtime = json.loads((SOURCE / manifest['runtime_inputs']).read_text())
    records += [(ROOT, item) for item in runtime['files']]
    missing, changed = [], []
    for base, item in records:
        path = under(base, item['path'])
        if not path.is_file():
            missing.append(str(path))
        elif path.stat().st_size != item['bytes'] or sha(path) != item['sha256']:
            changed.append(str(path))
    if missing or changed:
        raise RuntimeError(json.dumps({'missing_source_inputs': missing,
                                       'changed_source_inputs': changed}, indent=2))
    return manifest, {'source_files': len(manifest['files']),
                      'runtime_input_files': len(runtime['files']),
                      'build_tool_hash_matches': True,
                      'manifest_sha256': sha(manifest_path),
                      'all_hashes_match': True}


def build_command(manifest, compiler, output):
    build = manifest['build']
    command = [compiler, *build['compile_flags']]
    command += ['-D' + value for value in build['defines']]
    for relative in build['runtime_include_directories']:
        command += ['-I', str(under(ROOT, relative))]
    for relative in build['source_include_directories']:
        command += ['-I', str(under(SOURCE, relative))]
    command.append(str(under(SOURCE, build['source'])))
    for relative in build['library_directories']:
        command += ['-L', str(under(ROOT, relative))]
    command += ['-l' + name for name in build['libraries']]
    command += ['-o', str(output)]
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        help='New candidate .so outside runtime; required for a build')
    parser.add_argument('--cxx', default='g++', help='C++ compiler executable; default g++')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='Verify inputs and print the command, without compiling or writing files')
    mode.add_argument('--verify-source', action='store_true', help='Only verify retained source and runtime-input SHA256 values')
    parser.add_argument('--install', action='store_true',
                        help='After a successful build, explicitly install the new plugin; never overwrite upstream bsplinecurve.so')
    parser.add_argument('--timeout', type=float, default=900,
                        help='Compiler timeout in seconds; default 900')
    args = parser.parse_args(argv)
    if args.install and (args.plan or args.verify_source):
        parser.error('--install cannot be combined with a read-only mode')
    if not (args.plan or args.verify_source) and args.output is None:
        parser.error('a build requires --output naming a new file outside runtime/')
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    output = args.output.resolve() if args.output else None
    if output and output.is_relative_to((ROOT / 'runtime').resolve()):
        parser.error('--output must be outside runtime/; use --install for installation after building')
    if output and output.exists():
        parser.error('--output already exists; select a new candidate path')
    manifest, verified = verify_inputs()
    if args.verify_source:
        print(json.dumps({'status': 'source_inputs_verified', **verified,
                          'compiler_executed': False, 'runtime_changed': False}, indent=2))
        return 0
    compiler = shutil.which(args.cxx)
    if not compiler:
        raise FileNotFoundError('C++ compiler not found: ' + args.cxx)
    command = build_command(manifest, compiler, output or '<requested-output.so>')
    if args.plan:
        print(json.dumps({'status': 'plan_only', **verified, 'command': command,
                          'shell_display_only': shlex.join(command), 'variant': 'llvm_ad_rgb',
                          'cpu_abi_baseline': 'haswell', 'compiler_executed': False,
                          'runtime_changed': False}, indent=2))
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    log_path = output.with_suffix(output.suffix + '.build.log')
    report_path = output.with_suffix(output.suffix + '.build.json')
    if log_path.exists() or report_path.exists():
        raise FileExistsError('Candidate log/report already exists; choose a new --output')
    report = {'schema_version': 1, 'status': 'building',
              'started_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'command': command, 'cwd': str(ROOT), 'inputs': verified,
              'variant': 'llvm_ad_rgb', 'cpu_abi_baseline': 'haswell',
              'output': str(output), 'build_log': str(log_path),
              'runtime_changed': False, 'runtime_manifest_changed': False,
              'curve_plugin_manifest_changed': False,
              'regression_tests_executed': False}
    started = time.monotonic()
    try:
        version = subprocess.run([compiler, '--version'], capture_output=True,
                                 text=True, check=True, timeout=15)
        report['compiler'] = {'path': compiler, 'version': version.stdout.splitlines()[0],
                              'sha256': sha(compiler)}
        with log_path.open('wb') as stream:
            completed = subprocess.run(command, cwd=ROOT, stdout=stream,
                                       stderr=subprocess.STDOUT, timeout=args.timeout)
        report['compiler_exit_code'] = completed.returncode
        if completed.returncode:
            raise RuntimeError('Compiler failed; see ' + str(log_path))
        with output.open('rb') as stream:
            if stream.read(4) != b'\x7fELF':
                raise RuntimeError('Compiler output is not an ELF shared library')
        # Verify again so concurrently edited inputs cannot be described as a
        # build of the pinned source set.
        _, after = verify_inputs()
        if after != verified:
            raise RuntimeError('Source manifest changed during the build')
        report.update(status='built', output_bytes=output.stat().st_size,
                      output_sha256=sha(output), inputs_unchanged_during_build=True)
        if args.install:
            INSTALL_TARGET.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if INSTALL_TARGET.is_file():
                old_sha = sha(INSTALL_TARGET)
                backup = output.parent / ('previous-imaginery-bsplinecurve-' + old_sha[:16] + '.so')
                if backup.exists() and sha(backup) != old_sha:
                    raise FileExistsError('Conflicting prior-plugin backup: ' + str(backup))
                if not backup.exists():
                    shutil.copy2(INSTALL_TARGET, backup)
                report['previous_plugin'] = {'sha256': old_sha, 'backup': str(backup)}
            if CURVE_MANIFEST.is_file():
                old_manifest_sha = sha(CURVE_MANIFEST)
                manifest_backup = output.parent / ('previous-CURVE_PLUGIN-' + old_manifest_sha[:16] + '.json')
                if manifest_backup.exists() and sha(manifest_backup) != old_manifest_sha:
                    raise FileExistsError('Conflicting prior-manifest backup: ' + str(manifest_backup))
                if not manifest_backup.exists():
                    shutil.copy2(CURVE_MANIFEST, manifest_backup)
                report['previous_plugin_manifest'] = {'sha256': old_manifest_sha,
                                                       'backup': str(manifest_backup)}
            installed_record = {
                'schema_version': 1, 'plugin': 'imaginery_bsplinecurve',
                'binary': INSTALL_TARGET.relative_to(ROOT).as_posix(),
                'bytes': report['output_bytes'], 'sha256': report['output_sha256'],
                'upstream': 'Mitsuba 3.9.1', 'variant': 'llvm_ad_rgb',
                'cpu_baseline': 'Haswell AVX2/FMA3, matching the pinned upstream wheel build defaults',
                'change': 'Clamp global-v endpoint segment index in BSplineCurve::partials to N-1, keeping local v=1',
                'source_manifest': (SOURCE / 'SOURCES.json').relative_to(ROOT).as_posix(),
                'source_manifest_sha256': verified['manifest_sha256'],
                'build_tool_sha256': manifest['build_tool']['sha256'],
                'built_at_utc': report['started_utc'],
                'regression_tests_executed': False,
                'validation_scope': 'Pinned source hashes and successful compiler/ELF output; native regressions are separate',
            }
            handle, temporary = tempfile.mkstemp(prefix='.imaginery-bsplinecurve-',
                                                 suffix='.so', dir=INSTALL_TARGET.parent)
            os.close(handle)
            temporary = Path(temporary)
            handle, manifest_temporary = tempfile.mkstemp(prefix='.curve-plugin-',
                                                          suffix='.json', dir=CURVE_MANIFEST.parent)
            os.close(handle)
            manifest_temporary = Path(manifest_temporary)
            binary_replaced = False
            try:
                shutil.copy2(output, temporary)
                if sha(temporary) != report['output_sha256']:
                    raise RuntimeError('Installation copy failed its SHA256 check')
                manifest_temporary.write_text(json.dumps(installed_record, indent=2) + '\n')
                os.replace(temporary, INSTALL_TARGET)
                binary_replaced = True
                os.replace(manifest_temporary, CURVE_MANIFEST)
            except Exception:
                if binary_replaced:
                    if backup is not None:
                        shutil.copy2(backup, INSTALL_TARGET)
                    else:
                        INSTALL_TARGET.unlink(missing_ok=True)
                raise
            finally:
                temporary.unlink(missing_ok=True)
                manifest_temporary.unlink(missing_ok=True)
            report.update(status='built_and_installed', installed_path=str(INSTALL_TARGET),
                          installed_manifest=str(CURVE_MANIFEST), runtime_changed=True,
                          curve_plugin_manifest_changed=True)
    except Exception as exc:
        report.update(status='failed', error=type(exc).__name__ + ': ' + str(exc))
    report['elapsed_seconds'] = time.monotonic() - started
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report['status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())

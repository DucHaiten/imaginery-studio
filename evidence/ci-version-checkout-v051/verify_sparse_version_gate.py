#!/usr/bin/env python3
"""Exercise version-only workflow checkout against a real filtered Git remote.

Uses the fetch, non-cone sparse setup and checkout ordering implemented by
actions/checkout v4. GitHub action orchestration itself requires the live run.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import time

import yaml


def run(command, cwd, env, **kwargs):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                            text=True, timeout=60, **kwargs)
    if result.returncode:
        raise RuntimeError(f"Command failed: {command!r}\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def read_version(data):
    return next(ast.literal_eval(node.value) for node in ast.parse(data).body
                if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == '__version__'
                    for target in node.targets))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--version-source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')
    report = {'schema': 'imaginery.ci-sparse-version-gate.v1', 'passed': False,
              'git_version': run(['git', '--version'], out, env), 'cases': [],
              'scope': 'Real Git protocol fetch and checkout plus exact workflow shell step; not a simulated GitHub Actions run'}
    repo = out/'source'; repo.mkdir()
    run(['git', 'init', '--initial-branch=main'], repo, env)
    run(['git', 'config', 'user.name', 'CI regression fixture'], repo, env)
    run(['git', 'config', 'user.email', 'ci-fixture@invalid.example'], repo, env)
    source = args.version_source.read_bytes()
    assert read_version(source) == '0.5.1'
    version_path = repo/'app/imaginery/__init__.py'
    version_path.parent.mkdir(parents=True)
    evidence = repo/'evidence/retained'; evidence.mkdir(parents=True)
    rng = random.Random(721)
    for number in range(4):
        (evidence/f'container-{number:04d}.zip').write_bytes(rng.randbytes(6*1024*1024))
    (repo/'README.md').write_text('This root file is not part of version checkout.\n')
    (repo/'app/imaginery/unrelated.py').write_text('raise RuntimeError("Must not import the application")\n')
    commits = {}
    for version in ['0.4.0', '0.5.0', '0.5.1', '9.9.9']:
        data = source.replace(b'0.5.1', version.encode(), 1)
        assert read_version(data) == version
        version_path.write_bytes(data)
        run(['git', 'add', '.'], repo, env)
        run(['git', 'commit', '-m', 'Version '+version], repo, env)
        commits[version] = run(['git', 'rev-parse', 'HEAD'], repo, env)
    remote = out/'remote.git'
    run(['git', 'clone', '--bare', '--no-local', str(repo), str(remote)], out, env)
    run(['git', 'config', 'uploadpack.allowFilter', 'true'], remote, env)
    run(['git', 'config', 'uploadpack.allowAnySHA1InWant', 'true'], remote, env)
    evidence_blobs = set(run(['git', 'ls-tree', '-r', '--format=%(objectname)',
                              'HEAD', 'evidence'], repo, env).splitlines())
    report.update({'synthetic_remote_main': commits['9.9.9'], 'source_commits': commits,
                   'unselected_evidence_bytes': sum(p.stat().st_size for p in evidence.iterdir()),
                   'evidence_blob_ids': sorted(evidence_blobs),
                   'source_version_sha256': hashlib.sha256(source).hexdigest()})
    for name, job_name, expected_guard in [
        ('application-update.yml', 'windows-update', '0.4.0'),
        ('complete-v050.yml', 'windows-complete', '0.5.0')]:
        rel = Path('.github/workflows')/name
        baseline = yaml.load((args.baseline/rel).read_text(), Loader=yaml.BaseLoader)
        candidate_bytes = (args.candidate/rel).read_bytes()
        candidate = yaml.load(candidate_bytes, Loader=yaml.BaseLoader)
        gate = candidate['jobs']['application-version']
        old_gate = baseline['jobs']['application-version']
        assert gate['timeout-minutes'] == '10'
        assert gate['runs-on'] == old_gate['runs-on'] == 'ubuntu-latest'
        assert gate['outputs'] == old_gate['outputs']
        assert gate['steps'][1:] == old_gate['steps'][1:]
        unchanged = json.loads(json.dumps(candidate))
        unchanged['jobs']['application-version'] = old_gate
        assert unchanged == baseline, 'Changes leaked outside application-version job'
        checkout = gate['steps'][0]
        inputs = checkout['with']
        assert checkout['uses'] == 'actions/checkout@v4'
        assert inputs['persist-credentials'] == 'false'
        assert inputs['ref'] == '${{ github.sha }}'
        assert inputs['fetch-depth'] == '1'
        assert inputs['sparse-checkout-cone-mode'] == 'false'
        assert inputs['sparse-checkout'] == '/app/imaginery/__init__.py'
        assert 'filter' not in inputs, 'Implicit sparse blob:none behavior must be exercised'
        assert candidate['jobs'][job_name]['if'] == (
            "needs.application-version.outputs.version == '"+expected_guard+"'")
        for version in ['0.4.0', '0.5.0', '0.5.1']:
            started = time.monotonic()
            work = out/(name.removesuffix('.yml')+'-'+version); work.mkdir()
            run(['git', 'init'], work, env)
            run(['git', 'remote', 'add', 'origin', remote.as_uri()], work, env)
            target = commits[version]
            run(['git', '-c', 'protocol.version=2', 'fetch', '--no-tags', '--prune',
                 '--no-recurse-submodules', '--filter=blob:none', '--depth='+inputs['fetch-depth'],
                 'origin', '+'+target+':refs/remotes/origin/main'], work, env)
            run(['git', 'config', 'core.sparseCheckout', 'true'], work, env)
            patterns = work/run(['git', 'rev-parse', '--git-path', 'info/sparse-checkout'], work, env)
            patterns.parent.mkdir(parents=True, exist_ok=True)
            patterns.write_text('\n'+inputs['sparse-checkout']+'\n')
            # The checkout operation is permitted to lazily fetch the selected blob.
            checkout_env = dict(env); checkout_env.pop('GIT_NO_LAZY_FETCH', None)
            run(['git', 'checkout', '--progress', '--force', '-B', 'main',
                 'refs/remotes/origin/main'], work, checkout_env)
            actual_head = run(['git', 'rev-parse', 'HEAD'], work, env)
            assert actual_head == target and actual_head != commits['9.9.9']
            materialized = sorted(p.relative_to(work).as_posix() for p in work.rglob('*')
                                  if p.is_file() and '.git' not in p.relative_to(work).parts)
            assert materialized == ['app/imaginery/__init__.py']
            objects = run(['git', 'cat-file', '--batch-all-objects',
                           '--batch-check=%(objectname) %(objecttype) %(objectsize)'], work, env)
            local_blobs = {row.split()[0]:int(row.split()[2]) for row in objects.splitlines()
                           if row.split()[1] == 'blob'}
            assert not (evidence_blobs & set(local_blobs)), 'An unselected evidence blob was fetched'
            expected_blob = run(['git', 'rev-parse', target+':app/imaginery/__init__.py'], repo, env)
            assert set(local_blobs) == {expected_blob}, 'Unexpected application or root blob fetched'
            output = out/(work.name+'-github-output.txt')
            step_env = dict(env, GITHUB_OUTPUT=str(output), GITHUB_SHA=target)
            run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c',
                 gate['steps'][1]['run']], work, step_env)
            assert output.read_text() == 'version='+version+'\n'
            packed = sum(p.stat().st_size for p in (work/'.git/objects').rglob('*') if p.is_file())
            report['cases'].append({'workflow': name, 'version': version, 'head': actual_head,
                                    'candidate_sha256': hashlib.sha256(candidate_bytes).hexdigest(),
                                    'only_version_file_materialized': True,
                                    'large_evidence_blobs_fetched': 0,
                                    'local_blob_count': len(local_blobs),
                                    'local_blob_bytes': sum(local_blobs.values()),
                                    'git_object_storage_bytes': packed,
                                    'github_output': output.read_text(),
                                    'legacy_windows_job_enabled': version == expected_guard,
                                    'seconds': time.monotonic()-started})
    report['passed'] = True
    (out/'report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()

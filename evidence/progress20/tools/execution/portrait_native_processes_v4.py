"""Bounded portrait observation using the retained Studio compiler and native worker.

Compilation and native rendering execute in separate processes to release the
large authored Python object graph before loading the renderer. Application,
source, cameras, clock, samples and material data remain the pinned inputs.
"""
from pathlib import Path
import argparse
import gc
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = Path('/home/agent/imaginery-5e2d/repo')
BASE = Path('/home/agent/imaginery-5e2d/portrait')
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def save(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Retain existing evidence: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w') as stream:
        json.dump(value, stream, indent=2); stream.write('\n')

def record(path):
    path = Path(path).resolve(strict=True)
    return dict(path=str(path), sha256=sha(path), bytes=path.stat().st_size)

def prepare(args):
    from imaginery.provenance import implementation_hash, freeze_source, DependencyClosure
    from imaginery.snapshot import prepare_snapshot
    assert implementation_hash() == APP
    root = args.project.resolve()
    source_path = root / 'project.json'
    source = json.loads(source_path.read_text())
    config = json.loads(args.config.read_text())
    item = next(row for row in config['observations'] if row['name'] == args.name)
    original = record(source_path)
    inputs = DependencyClosure(source, root).manifest()
    # These are explicitly recorded observation overrides, not authored writes.
    source['camera'] = item['camera']
    source['timeline'] = dict(source['timeline'], time=item['time_seconds'])
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / 'inspection-source.json', source)
    observation_root = args.output / 'project'
    captured = freeze_source(source, root, observation_root / 'input')
    source = captured['source']
    del captured
    save(observation_root / 'project.json', source)
    compiled = prepare_snapshot(source, observation_root, time=item['time_seconds'])
    del source
    gc.collect()
    # Authored inputs are already frozen inside the observation project and
    # generated geometry belongs to that same root. Pin the complete compiled
    # closure directly rather than deep-copying the large graph a second time.
    compiled_inputs = DependencyClosure(compiled, observation_root).manifest()
    assert all(Path(row['path']).is_relative_to(observation_root) for row in compiled_inputs)
    compiled_manifest = args.output / 'compiled-input-manifest.json'
    save(compiled_manifest, dict(files=compiled_inputs, all_dependencies_internal=True))
    save(args.output / 'snapshot.json', compiled)
    del compiled
    gc.collect()
    save(args.output / 'settings.json', config['settings'])
    assert sha(source_path) == original['sha256'] and implementation_hash() == APP
    save(args.output / 'prepare.json', dict(
        application_sha256=APP, source=original, config=record(args.config),
        harness=record(__file__), input_dependencies=inputs,
        observation=item, compiled_manifest=str(compiled_manifest), observation_project=str(observation_root),
        source_unchanged=True, app_unchanged=True,
        scope='Existing authored freeze_source and prepare_snapshot, with complete internal compiled dependency hashes; native worker runs after this process exits. Streaming serialization avoids a second large graph copy.'))

def deduplicate_assets(output, project):
    known = {}
    suffixes = {'.npz', '.ply', '.png', '.exr', '.jpg', '.jpeg', '.obj', '.wav'}
    output_device = (output / 'project').stat().st_dev
    # Same-byte immutable assets from this task may be shared even when the
    # read-only baseline lives on another filesystem. Foreign paths never
    # suppress a usable local match.
    for reference in (BASE / 'source', project):
        if not reference.is_relative_to(BASE):
            continue  # Keep original external inputs read-only, including link metadata.
        for p in reference.rglob('*'):
            if (p.is_file() and p.suffix.lower() in suffixes and p.stat().st_size >= 4096
                    and p.stat().st_dev == output_device):
                known.setdefault((p.stat().st_size, sha(p)), p)
    rows = []
    for p in (output / 'project').rglob('*'):
        if p.is_file() and p.suffix.lower() in suffixes and p.stat().st_size >= 4096:
            key = (p.stat().st_size, sha(p)); existing = known.get(key)
            if existing and existing.stat().st_dev == p.stat().st_dev and existing.stat().st_ino != p.stat().st_ino:
                temporary = p.with_name(p.name + '.verified-identical')
                os.link(existing, temporary); os.replace(temporary, p)
                rows.append(dict(path=str(p), identical_to=str(existing), sha256=key[1], bytes=key[0]))
            else:
                known.setdefault(key, p)
    save(output / 'immutable-input-sharing.json', dict(
        scope='Only immutable equal-byte prepared assets; source and compiled JSON stay independent.', files=rows))

def run(args):
    config = json.loads(args.config.read_text())
    rows = [row for row in config['observations'] if not args.name or row['name'] == args.name]
    args.output.mkdir(parents=True, exist_ok=True)
    completed = []
    for row in rows:
        output = args.output / row['name']
        command = [sys.executable, __file__, 'prepare', '--project', str(args.project),
                   '--config', str(args.config), '--name', row['name'], '--output', str(output)]
        start = time.monotonic()
        preparation = subprocess.run(command, cwd=ROOT, env=dict(os.environ), capture_output=True, text=True)
        save(args.output / (row['name'] + '-prepare-process.json'), dict(command=command,
            returncode=preparation.returncode, stdout=preparation.stdout, stderr=preparation.stderr))
        if preparation.returncode:
            raise RuntimeError('Preparation failed: ' + preparation.stderr[-2000:])
        deduplicate_assets(output, args.project)
        native = output / 'native'
        command = [sys.executable, '-m', 'imaginery.render_worker', '--snapshot', str(output / 'snapshot.json'),
                   '--project-dir', str(output / 'project'), '--output-dir', str(native), '--settings', str(output / 'settings.json')]
        with (output / 'native-worker.log').open('w') as log:
            process = subprocess.run(command, cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT)
        save(output / 'native-process.json', dict(command=command, returncode=process.returncode))
        if process.returncode:
            raise RuntimeError('Native worker failed: ' + str(process.returncode))
        metadata = json.loads((native / 'frame.json').read_text())
        snapshot = json.loads((output / 'snapshot.json').read_text())
        basis = json.loads((output / 'prepare.json').read_text())
        compiled_inputs = json.loads(Path(basis['compiled_manifest']).read_text())['files']
        from imaginery.provenance import implementation_hash
        checks = dict(
            compiled_dependencies_unchanged=all(sha(item['path']) == item['sha256'] for item in compiled_inputs),
            app_unchanged=implementation_hash() == APP,
            source_unchanged=sha(args.project / 'project.json') == basis['source']['sha256'],
            finite=metadata['finite'] is True,
            dimensions=metadata['dimensions'] == [config['settings']['width'], config['settings']['height']],
            native_threads=metadata['renderer']['thread_count'] == config['settings']['threads'] and metadata['renderer']['thread_configuration']['request_honored'] is True,
            raw_native=metadata['settings']['denoise'] is False,
            source_clock=snapshot['timeline']['time'] == row['time_seconds'],
            source_camera=metadata['camera'] == snapshot['camera'],
            dependencies_unchanged=all(sha(item['path']) == item['sha256'] for item in basis['input_dependencies']))
        receipt = dict(passed=all(checks.values()), checks=checks, application_sha256=APP,
            observation=row, png=record(native / 'frame.png'), linear_exr=record(native / 'linear.exr'),
            metadata=record(native / 'frame.json'), snapshot=record(output / 'snapshot.json'),
            elapsed_seconds=time.monotonic() - start, visual_acceptance_claimed=False)
        save(output / 'receipt.json', receipt)
        if not receipt['passed']:
            raise RuntimeError('Observation checks failed')
        completed.append(receipt)
        print(json.dumps(dict(observation=row['name'], passed=True, seconds=receipt['elapsed_seconds'])), flush=True)
    save(args.output / 'result.json', dict(passed=True, application_sha256=APP, observations=completed,
         harness=record(__file__), visual_acceptance_claimed=False))

parser = argparse.ArgumentParser()
parser.add_argument('phase', choices=['prepare', 'run'])
parser.add_argument('--project', type=Path, required=True)
parser.add_argument('--config', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--name')
args = parser.parse_args()
globals()[args.phase](args)

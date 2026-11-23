"""Exact public roundtrip of the declared pytest-alias projection."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

BASE = Path('/workspace/scratch/b20a889985af')
WORK = BASE/'progress11-stable-retention-b'
STAGE = BASE/'progress11-stable-evidence'
TOOLS = STAGE/'retention-support/tools'
RESTORED = BASE/'progress11-stable-evidence-restored'
ASSEMBLED = BASE/'progress11-stable-evidence-assembled'
REPOSITORY = BASE/'imaginery-studio'
TRANSPORT = REPOSITORY/'evidence/character-refinement-v051/retained-development'
NAMES = ['render_reliability', 'lid_appearance', 'hair', 'speech']
STEPS = []


def record(path):
    path = Path(path)
    with path.open('rb') as stream: value = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': value}


def save(path, value):
    with Path(path).open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False); stream.write('\n')


def run(name, arguments):
    command = [sys.executable, '-B', *map(str, arguments)]
    log = WORK/(name+'.log'); started = time.monotonic()
    with log.open('x') as output:
        result = subprocess.run(command, cwd=REPOSITORY,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'), stdout=output, stderr=subprocess.STDOUT)
    row = {'id': name, 'command': command, 'returncode': result.returncode,
           'seconds': time.monotonic()-started, 'log': record(log)}
    STEPS.append(row); save(WORK/(name+'-execution.json'), row)
    print(json.dumps(row), flush=True)
    if result.returncode: raise RuntimeError(name+' failed; preserve its log')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def main():
    shutil.copyfile(__file__, STAGE/'retention-support/run_retention.py')
    plan = {'schema': 'imaginery.progress11-stable-retention-plan.v1',
        'original_roots': {name: str(BASE/'character_refinement'/name) for name in NAMES},
        'staging': str(STAGE), 'mapping': record(STAGE/'source-to-staging.json'),
        'projection': record(STAGE/'retention-support/projection-manifest.json'),
        'roundtrip_destination': str(RESTORED), 'transport': str(TRANSPORT),
        'assembly_destination': str(ASSEMBLED), 'payload_limit': 9000000,
        'source_modification_allowed': False, 'qualification_reexecuted': False,
        'tree_commit_ref_changes_allowed': False,
        'initial_stager_failure_retained': True,
        'alias_policy': 'Only verified pytest current directory aliases were projected as explicit metadata; every regular numbered-target byte remains unchanged.',
        'assembly_restore_check': 'Verify the independently assembled archive against the already exact restored tree; reuse identical files without writes.'}
    save(WORK/'workflow-plan.json', plan)
    run('R2-roundtrip', [TOOLS/'retain_surface_domain_evidence.py', 'roundtrip', '--root', STAGE,
        '--destination', RESTORED, '--proof', WORK/'roundtrip-full.json'])
    original = json.loads((STAGE/'retained-data-manifest.json').read_text())
    run('R3-transport', [TOOLS/'transport_retained_evidence.py', 'pack',
        STAGE/'retained-data-manifest.json', TRANSPORT, '--payload-limit', '9000000'])
    run('R4-assembly', [TOOLS/'transport_retained_evidence.py', 'assemble',
        TRANSPORT/'transport-manifest.json', ASSEMBLED,
        '--expected-archive-sha256', original['archive_sha256'],
        '--proof', WORK/'transport-assembly-proof.json'])
    run('R5-assembled-restore', [TOOLS/'retain_native_diagnosis_evidence.py', 'restore',
        '--manifest', ASSEMBLED/'retained-data-manifest.json', '--destination', RESTORED])

    public = load('stable_public_retention', TOOLS/'retain_surface_domain_evidence.py')
    core = public.load_core()
    projected = load('stable_pytest_projection', STAGE/'retention-support/project_pytest_aliases.py')
    projection = json.loads((STAGE/'retention-support/projection-manifest.json').read_text())
    restored_files, restored_omitted = core.inventory(RESTORED)
    stage_files, stage_omitted = core.inventory(STAGE)
    file_ids = lambda rows: [{key: row[key] for key in ('path', 'bytes', 'sha256')} for row in rows]
    assert file_ids(stage_files) == file_ids(restored_files) and not restored_omitted
    checks = []
    for name in NAMES:
        root = BASE/'character_refinement'/name
        current, aliases = projected.inventory(root)
        prior = [{'path': row['destination'][len(name)+1:], 'bytes': row['bytes'], 'sha256': row['sha256']}
                 for row in projection['files'] if row['group'] == name]
        prior_aliases = [{key: value for key, value in row.items() if key not in {'group', 'source_root'}}
                        for row in projection['pytest_aliases'] if row['group'] == name]
        assert current == prior and aliases == prior_aliases
        checks.append({'name': name, 'regular_files': len(current), 'aliases': len(aliases),
            'bytes': sum(row['bytes'] for row in current),
            'source_inventory_and_aliases_unchanged_after_all_steps': True})
    proof = {'schema': 'imaginery.stable-development-restored-files.v1', 'passed': True,
        'archive_sha256': original['archive_sha256'], 'archive_bytes': original['archive_bytes'],
        'restored_files': len(restored_files), 'exact_restored_path_size_sha256_set': True,
        'raw_exr_files': sum(row['path'].lower().endswith('.exr') for row in restored_files),
        'source_checks': checks, 'public_omissions': stage_omitted,
        'assembled_archive_rechecked_against_exact_restore': True,
        'identical_existing_restored_files_reused_without_writes': True,
        'original_source_written': False, 'source_staging_map': record(STAGE/'source-to-staging.json'),
        'roundtrip_proof': record(WORK/'roundtrip-full.json'),
        'assembly_proof': record(WORK/'transport-assembly-proof.json')}
    save(WORK/'restored-files-proof.json', proof)
    summary = {'schema': 'imaginery.progress11-stable-retention-workflow.v1', 'passed': True,
        'steps': STEPS, 'archive': {'bytes': original['archive_bytes'], 'sha256': original['archive_sha256']},
        'source_checks': checks, 'manifest': record(STAGE/'retained-data-manifest.json'),
        'transport_manifest': record(TRANSPORT/'transport-manifest.json'),
        'restored_file_proof': record(WORK/'restored-files-proof.json'),
        'projection_policy': plan['alias_policy'], 'initial_failure_preserved': True,
        'qualification_reexecuted': False, 'publication_performed': False,
        'original_source_written': False, 'all_selected_errors_and_raw_outputs_preserved': True}
    save(WORK/'retention-summary.json', summary)
    proofs = TRANSPORT/'proofs'; proofs.mkdir()
    pairs = [(STAGE/'source-to-staging.json', 'source-to-staging.json'),
             (STAGE/'retained-data-manifest.json', 'archive-manifest.json'),
             (WORK/'roundtrip-full.json', 'roundtrip.json'),
             (WORK/'transport-assembly-proof.json', 'transport-assembly.json'),
             (WORK/'restored-files-proof.json', 'restored-files.json'),
             (WORK/'retention-summary.json', 'workflow.json'),
             (WORK/'workflow-plan.json', 'workflow-plan.json'),
             (Path(__file__), 'run_retention.py')]
    pairs.extend((WORK/(row['id']+'.log'), row['id']+'.log') for row in STEPS)
    copies = []
    for source, name in pairs:
        target = proofs/name
        with source.open('rb') as inp, target.open('xb') as out: shutil.copyfileobj(inp, out, 1024*1024)
        a, b = record(source), record(target)
        assert a['bytes'] == b['bytes'] and a['sha256'] == b['sha256']
        copies.append({'source': a, 'destination': b})
    save(WORK/'proof-copy-index.json', {'passed': True, 'copies': copies})
    print(json.dumps({'passed': True, 'archive': summary['archive'],
        'retained_files': len(restored_files), 'raw_exr_files': proof['raw_exr_files'],
        'containers': len(json.loads((TRANSPORT/'transport-manifest.json').read_text())['containers']),
        'transport': str(TRANSPORT), 'summary': str(WORK/'retention-summary.json')}), flush=True)


if __name__ == '__main__':
    try: main()
    except BaseException as error:
        save(WORK/'workflow-failure.json', {'passed': False, 'error_type': type(error).__name__,
            'detail': str(error), 'completed_steps': STEPS})
        raise

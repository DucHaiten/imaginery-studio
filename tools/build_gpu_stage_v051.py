#!/usr/bin/env python3
"""Build exact-source owned GPU workers in an isolated Windows v051 stage.

The retained v050 runtime installation is never modified. Only the six owned
GPU binary/build-receipt files in its staged copy may change; a new byte
manifest and baseline-to-candidate receipt precede platform qualification.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


PROFILES = ('deform', 'raster', 'transport')
OWNED_FILES = frozenset('bin/imaginery-gpu-'+name+suffix for name in PROFILES for suffix in ('.exe', '.json'))
RELEASE_BUILD_KEYS = frozenset(('runtime_manifest_sha256', 'runtime_bytes_inherited_without_modification',
    'inherited_runtime_manifest_sha256', 'runtime_preserved_except_owned_gpu_workers', 'owned_gpu_stage_build'))


def changed_owned_files(before, after):
    """Reject every unrelated runtime mutation, including additions/removals."""
    left = {row['path']: row for row in before}
    right = {row['path']: row for row in after}
    changed = sorted(name for name in set(left)|set(right) if left.get(name) != right.get(name))
    unexpected = set(changed)-OWNED_FILES
    if unexpected:
        raise ValueError('GPU stage build changed preserved runtime files: '+str(sorted(unexpected)))
    if not OWNED_FILES <= right.keys():
        raise ValueError('GPU stage build did not retain all three workers and identities')
    return [{'path': name, 'before': left.get(name), 'after': right.get(name)} for name in changed]


def validate_build_receipt(root, profile):
    """Validate a worker's exact consumed bytes independently of Windows execution."""
    from package_v050 import sha
    if profile not in PROFILES:
        raise ValueError('Unknown owned GPU worker profile: '+str(profile))
    root = Path(root).resolve()
    binary = root/'runtime/bin'/('imaginery-gpu-'+profile+'.exe')
    identity = json.loads(binary.with_suffix('.json').read_text(encoding='utf-8'))
    if identity.get('executable_sha256') != sha(binary):
        raise ValueError('GPU builder receipt differs from its executable')
    expected = {'app/imaginery/gpu_'+profile+'_native.cpp',
                'app/imaginery/shaders/'+('transport_queue' if profile == 'transport' else profile)+'.hlsl'}
    if profile in {'raster', 'transport'}:
        expected.add('app/imaginery/gpu_'+profile+'.py')
    if set(identity.get('source_files', {})) != expected:
        raise ValueError('GPU build receipt has an incomplete consumed-source inventory')
    for relative, fingerprint in identity['source_files'].items():
        if sha(root/relative) != fingerprint:
            raise ValueError('GPU build source bytes changed: '+relative)
    return identity


def build(root):
    root = Path(root).resolve()
    if platform.system() != 'Windows' or not shutil.which('cl'):
        raise RuntimeError('The v051 GPU stage build requires Windows with initialized MSVC and Windows SDK')
    from package_v050 import inventory, sha, verify_runtime
    from package_v051 import source_identity, file_record, write
    if (root/'.git').exists():
        raise ValueError('Build owned GPU workers only in an isolated package stage')
    release_path = root/'APPLICATION_RELEASE.json'
    release = json.loads(release_path.read_text(encoding='utf-8'))
    if release.get('application_version') != '0.5.1' or release.get('kind') != 'unqualified-application-stage':
        raise ValueError('GPU stage build requires an unqualified exact-source v0.5.1 stage')
    source = source_identity(root)
    baseline = verify_runtime(root)
    manifest_path = root/'runtime/PACKAGE_MANIFEST_v050.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    evidence = root/'evidence/v051-build'
    evidence.mkdir(parents=True, exist_ok=True)
    if (evidence/'gpu-build.json').exists():
        raise ValueError('Use a newly staged candidate for a new GPU build attempt')
    shutil.copy2(manifest_path, evidence/'runtime-before.json')
    builds = []
    for name in PROFILES:
        command = [sys.executable, str(root/'tools'/('build_gpu_'+name+'.py')), '--root', str(root)]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=600)
        (evidence/(name+'.stdout.txt')).write_text(completed.stdout, encoding='utf-8')
        (evidence/(name+'.stderr.txt')).write_text(completed.stderr, encoding='utf-8')
        if completed.returncode:
            raise RuntimeError('Owned '+name+' build failed; see retained stage build logs')
        binary = root/'runtime/bin'/('imaginery-gpu-'+name+'.exe')
        receipt = binary.with_suffix('.json')
        validate_build_receipt(root, name)
        builds.append({'profile': name, 'executable': file_record(binary, root),
                       'build_identity': file_record(receipt, root),
                       'host_sha256': sha(root/'app/imaginery'/('gpu_'+name+'.py'))})
    after = inventory(root/'runtime', {'PACKAGE_MANIFEST_v050.json'})
    changed = changed_owned_files(manifest['files'], after)
    if source_identity(root) != source:
        raise ValueError('Committed source changed while building GPU workers')
    manifest.update(files=after, file_count=len(after), bytes=sum(row['bytes'] for row in after))
    # Keep the runtime protocol version and every other baseline metadata field.
    write(manifest_path, manifest)
    candidate = verify_runtime(root)
    receipt = {'schema': 'imaginery.owned-gpu-stage-build.v051', 'status': 'built_unqualified',
               'source': source, 'baseline_runtime': baseline, 'candidate_runtime': candidate,
               'preserved_runtime_except_owned_gpu_workers': True, 'changes': changed, 'profiles': builds,
               'physical_gpu_qualification': 'not_established_by_build',
               'required_next_check': 'run_v051_checks with actual physical GPU positive readbacks'}
    write(evidence/'gpu-build.json', receipt)
    release.update(runtime_manifest_sha256=candidate['manifest_sha256'],
                   runtime_bytes_inherited_without_modification=False,
                   inherited_runtime_manifest_sha256=baseline['manifest_sha256'],
                   runtime_preserved_except_owned_gpu_workers=True,
                   owned_gpu_stage_build=file_record(evidence/'gpu-build.json', root))
    write(release_path, release)
    return receipt


def retain(root, destination):
    """Keep the exact workers to restore after qualification, without rebuilding."""
    from package_v050 import inventory, verify_runtime
    from package_v051 import source_identity, write
    root, destination = Path(root).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(root):
        raise ValueError('Retain the GPU stage into a new external evidence directory')
    evidence = root/'evidence/v051-build'
    receipt = json.loads((evidence/'gpu-build.json').read_text(encoding='utf-8'))
    if receipt['source'] != source_identity(root) or receipt['candidate_runtime'] != verify_runtime(root):
        raise ValueError('GPU candidate changed before retaining its exact build')
    destination.mkdir(parents=True)
    shutil.copytree(evidence, destination/'build-evidence')
    for name in sorted(OWNED_FILES):
        target = destination/'runtime'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root/'runtime'/name, target)
    shutil.copy2(root/'runtime/PACKAGE_MANIFEST_v050.json', destination/'runtime-manifest.json')
    release = json.loads((root/'APPLICATION_RELEASE.json').read_text(encoding='utf-8'))
    write(destination/'release-build.json', {key: release[key] for key in sorted(RELEASE_BUILD_KEYS)})
    manifest = {'schema': 'imaginery.retained-gpu-stage.v051', 'source': receipt['source'],
                'baseline_runtime': receipt['baseline_runtime'], 'candidate_runtime': receipt['candidate_runtime'],
                'files': inventory(destination, {'retained-manifest.json'}), 'qualification': 'not_established_by_build'}
    write(destination/'retained-manifest.json', manifest)
    return manifest


def restore(root, retained):
    """Restore exactly the six qualified-candidate files into a fresh baseline stage.

    Platform qualification is still checked by package_v051 against its retained
    report. This function only restores and verifies byte identities.
    """
    from package_v050 import inventory, sha, verify_runtime
    from package_v051 import source_identity, file_record, verify_files, relative_file, write
    root, retained = Path(root).resolve(), Path(retained).resolve()
    if (root/'.git').exists() or root == retained or retained.is_relative_to(root):
        raise ValueError('Restore GPU build bytes into an isolated fresh package stage')
    release_path = root/'APPLICATION_RELEASE.json'
    release = json.loads(release_path.read_text(encoding='utf-8'))
    if release.get('application_version') != '0.5.1' or release.get('kind') != 'unqualified-application-stage':
        raise ValueError('GPU restore requires an unqualified exact-source v051 stage')
    retained_manifest = json.loads((retained/'retained-manifest.json').read_text(encoding='utf-8'))
    if retained_manifest.get('schema') != 'imaginery.retained-gpu-stage.v051':
        raise ValueError('Unknown retained GPU stage schema')
    verify_files(retained, retained_manifest['files'])
    if inventory(retained, {'retained-manifest.json'}) != retained_manifest['files']:
        raise ValueError('Retained GPU build has additional or omitted files')
    if source_identity(root) != retained_manifest['source']:
        raise ValueError('Retained GPU candidate used different committed application source')
    baseline = verify_runtime(root)
    if baseline != retained_manifest['baseline_runtime']:
        raise ValueError('GPU restore requires the identical verified runtime baseline')
    receipt = json.loads((retained/'build-evidence/gpu-build.json').read_text(encoding='utf-8'))
    if (receipt['source'] != retained_manifest['source'] or receipt['baseline_runtime'] != baseline
            or receipt['candidate_runtime'] != retained_manifest['candidate_runtime']):
        raise ValueError('Retained GPU receipt identities disagree')
    before = json.loads((root/'runtime/PACKAGE_MANIFEST_v050.json').read_text(encoding='utf-8'))
    after = json.loads((retained/'runtime-manifest.json').read_text(encoding='utf-8'))
    changes = changed_owned_files(before['files'], after['files'])
    if changes != receipt['changes']:
        raise ValueError('Candidate runtime manifest differs from the recorded GPU changes')
    expected = {row['path']: row for row in after['files']}
    for name in sorted(OWNED_FILES):
        origin = relative_file(retained/'runtime', name)
        record = expected[name]
        if origin.stat().st_size != record['bytes'] or sha(origin) != record['sha256']:
            raise ValueError('Retained GPU payload differs from candidate runtime manifest')
    if sha(retained/'runtime-manifest.json') != retained_manifest['candidate_runtime']['manifest_sha256']:
        raise ValueError('Retained candidate manifest identity changed')
    fields = json.loads((retained/'release-build.json').read_text(encoding='utf-8'))
    if (set(fields) != RELEASE_BUILD_KEYS
            or fields.get('runtime_manifest_sha256') != retained_manifest['candidate_runtime']['manifest_sha256']
            or fields.get('inherited_runtime_manifest_sha256') != baseline['manifest_sha256']
            or fields.get('runtime_bytes_inherited_without_modification') is not False
            or fields.get('runtime_preserved_except_owned_gpu_workers') is not True):
        raise ValueError('Retained release build fields differ from the exact baseline/candidate contract')
    evidence = root/'evidence/v051-build'
    if evidence.exists():
        raise ValueError('Use a newly staged package before restoring GPU evidence')
    for name in sorted(OWNED_FILES):
        target = relative_file(root/'runtime', name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(retained/'runtime'/name, target)
    shutil.copy2(retained/'runtime-manifest.json', root/'runtime/PACKAGE_MANIFEST_v050.json')
    shutil.copytree(retained/'build-evidence', evidence)
    candidate = verify_runtime(root)
    if candidate != retained_manifest['candidate_runtime']:
        raise ValueError('Restored runtime differs from the qualified candidate bytes')
    fields['owned_gpu_stage_build'] = file_record(evidence/'gpu-build.json', root)
    release.update(fields); write(release_path, release)
    return {'status': 'restored_exact_candidate', 'source': source_identity(root), 'runtime': candidate,
            'qualification': 'requires_retained_platform_validation; restoration is not GPU execution'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--retain-to', type=Path)
    mode.add_argument('--restore-from', type=Path)
    args = parser.parse_args(argv)
    if args.restore_from:
        result = restore(args.root, args.restore_from)
    else:
        result = build(args.root)
        if args.retain_to:
            result['retained'] = retain(args.root, args.retain_to)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

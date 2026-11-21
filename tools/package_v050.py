#!/usr/bin/env python3
"""Package v0.5 source and its complete runtime, with byte-level verification."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[1]
QUALIFICATION_DIRECTORIES = ('app', 'tools', 'tests', 'vendor', 'assets')
QUALIFICATION_ROOT_PATTERNS = ('launch.py', 'run-studio*', 'requirements*.txt', 'requirements*.lock')
REQUIRED_CHECKS = {'native-model-media', 'all-tests', *('native-lifecycle-'+str(index) for index in range(1, 6))}
SOURCE_EVIDENCE = (
    'evidence/scope_v050/coverage.json',
    'evidence/cps_ncl_v050/qualification.xml',
    'evidence/resume_v050/*.json', 'evidence/resume_v050/*.xml', 'evidence/resume_v050/*.log',
    'evidence/render_execution_v050/r2_resume_v050_verified/*.json',
    'evidence/render_execution_v050/r2_resume_v050_verified/*.log',
    'evidence/runtime_v050/offline_assets_v050.json',
    'evidence/runtime_v050/font_clean_checkout_v050.json',
    'evidence/runtime_v050/windows_icu_collision.json',
)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def inventory(root, exclude=()):
    entries = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise RuntimeError('Portable package contains a symlink: ' + str(path))
        if (path.is_file() and path.name not in exclude and not {'__pycache__','.pytest_cache'}.intersection(path.parts)
                and path.suffix not in {'.pyc','.pyo'}):
            entries.append({'path':path.relative_to(root).as_posix(), 'bytes':path.stat().st_size, 'sha256':sha(path)})
    return entries


def runtime_manifest(root, **details):
    runtime = root/'runtime'
    entries = inventory(runtime, {'PACKAGE_MANIFEST_v050.json'})
    result = {'schema':'imaginery.portable-runtime.v2', 'version':'0.5.0',
        'platform':{'system':platform.system(),'architecture':platform.machine(),'python':platform.python_version()},
        'files':entries, 'file_count':len(entries), 'bytes':sum(item['bytes'] for item in entries),
        'development_environment_required':False, 'network_required_at_runtime':False, 'symlinks':[], **details}
    if 'distributions' in result:result['python_distributions'] = result.pop('distributions')
    (runtime/'PACKAGE_MANIFEST_v050.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def verify_runtime(root):
    manifest = json.loads((root/'runtime/PACKAGE_MANIFEST_v050.json').read_text())
    if manifest.get('schema') != 'imaginery.portable-runtime.v2' or manifest.get('version') != '0.5.0':
        raise RuntimeError('Expected the complete v0.5 runtime manifest')
    actual = inventory(root/'runtime', {'PACKAGE_MANIFEST_v050.json'})
    if actual != manifest['files']:
        expected = {entry['path']:entry for entry in manifest['files']}
        found = {entry['path']:entry for entry in actual}
        changed = sorted(name for name in set(expected)|set(found) if expected.get(name) != found.get(name))
        raise RuntimeError('Runtime changed after its manifest: ' + str(changed[:30]))
    size = sum(item['bytes'] for item in actual)
    if manifest.get('file_count') != len(actual) or manifest.get('bytes') != size:
        raise RuntimeError('Runtime manifest totals do not match its files')
    return {'status':'verified', 'files':len(actual), 'bytes':size,
            'manifest_sha256':sha(root/'runtime/PACKAGE_MANIFEST_v050.json')}


def qualification_identity(root):
    """Bind execution evidence to every application, test and runtime input.

    Reports and documentation are deliberately outside this executable basis so
    the receipt can be attached after the run. Bytecode and pytest caches are
    derived output, not shipped source. The runtime has its own complete byte
    inventory, which is verified separately before and after qualification.
    """
    root = Path(root).resolve()
    records = []
    for name in QUALIFICATION_DIRECTORIES:
        directory = root/name
        if not directory.is_dir():
            raise RuntimeError('Qualification input directory is missing: '+name)
        for entry in inventory(directory):
            records.append({**entry, 'path':name+'/'+entry['path']})
    selected = {}
    for pattern in QUALIFICATION_ROOT_PATTERNS:
        for path in root.glob(pattern):
            if path.is_symlink():
                raise RuntimeError('Qualification input contains a symlink: '+str(path))
            if path.is_file():
                selected[path.name] = path
    if 'launch.py' not in selected:
        raise RuntimeError('Qualification input is missing launch.py')
    records.extend({'path':name, 'bytes':path.stat().st_size, 'sha256':sha(path)}
                   for name,path in selected.items())
    records.sort(key=lambda entry:entry['path'])
    encoded = json.dumps(records, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return {'schema':'imaginery.qualification-identity.v1', 'files':records,
            'payload_sha256':hashlib.sha256(encoded).hexdigest(),
            'runtime_manifest_sha256':sha(root/'runtime/PACKAGE_MANIFEST_v050.json')}


def validate_qualification(root, receipt):
    if receipt.get('status') != 'passed' or receipt.get('version') != '0.5.0':
        raise RuntimeError('Full package validation did not pass for v0.5.0')
    if receipt.get('source_overlays'):
        raise RuntimeError('Qualification contains source overlays; qualify the exact committed release source')
    checks = receipt.get('checks', [])
    names = [check.get('name') for check in checks]
    if (len(names) != len(set(names)) or set(names) != REQUIRED_CHECKS or
            any(check.get('status') != 'passed' or check.get('exit_code') != 0 for check in checks)):
        raise RuntimeError('Complete native/model/media, lifecycle and application checks are required')
    before, after = receipt.get('identity_before'), receipt.get('identity_after')
    current = qualification_identity(root)
    if before != current or after != current:
        raise RuntimeError('Application or runtime bytes differ from the qualified payload')
    for name in ('runtime_before', 'runtime_after'):
        runtime = receipt.get(name, {})
        if runtime.get('status') != 'verified' or runtime.get('manifest_sha256') != current['runtime_manifest_sha256']:
            raise RuntimeError('Validation does not identify the verified runtime bytes')
    return current


def verify_full_package_archive(archive_path, manifest):
    """Check the compressed deliverable against its complete declared payload."""
    from verify_split_zip import SplitZipReader, _discover_parts
    parts, _ = _discover_parts(Path(archive_path))
    prefix = 'Imaginery-Studio/'
    expected = {prefix+entry['path']:entry for entry in manifest['files']}
    manifest_name = prefix+'FULL_PACKAGE_MANIFEST_v050.json'
    with SplitZipReader(parts) as stream, zipfile.ZipFile(stream) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != set(expected)|{manifest_name}:
            raise RuntimeError('Archive members differ from the complete package manifest')
        if json.loads(archive.read(manifest_name)) != manifest:
            raise RuntimeError('Archive contains a different package manifest')
        for name,entry in expected.items():
            if archive.getinfo(name).file_size != entry['bytes']:
                raise RuntimeError('Archived payload size differs from its manifest: '+name)
            with archive.open(name) as member:
                if hashlib.file_digest(member, 'sha256').hexdigest() != entry['sha256']:
                    raise RuntimeError('Archived payload bytes differ from their manifest: '+name)
    return {'status':'verified', 'files':len(expected), 'payload_hashes_verified':True}


def copy_release_evidence(source, destination):
    """Retain selected receipts without copying experimental projects or caches."""
    source,destination=Path(source).resolve(),Path(destination).resolve()
    copied=[]
    for pattern in SOURCE_EVIDENCE:
        for path in sorted(source.glob(pattern)):
            if not path.is_file():continue
            if path.is_symlink():raise RuntimeError('Release evidence must not be a symlink: '+str(path))
            relative=path.relative_to(source);target=destination/relative
            if path.resolve()!=target.resolve():
                target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
            copied.append(relative.as_posix())
    return copied


def stage(source, destination):
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError('A package stage must be outside its source tree')
    if destination.exists():
        raise FileExistsError('Use a new full-package stage: '+str(destination))
    destination.mkdir(parents=True)
    ignore = shutil.ignore_patterns('__pycache__','.pytest_cache','*.pyc','*.pyo','.git','node_modules')
    for name in ('app','runtime','vendor','assets','docs','tools','tests'):
        if (source/name).is_dir():
            shutil.copytree(source/name,destination/name,ignore=ignore)
    for pattern in ('launch.py','run-studio*','requirements*.txt','requirements*.lock','README*','LICENSE*','NOTICE*','APPLICATION_RELEASE.json'):
        for path in source.glob(pattern):
            if path.is_file():shutil.copy2(path,destination/path.name)
    if (destination/'run-studio.sh').is_file():
        (destination/'run-studio.sh').chmod(0o755)
    copy_release_evidence(source,destination)
    return destination


def package(root, output, source_commit, validation=None, part_bytes=1_500_000_000):
    from install_application_update import app_version
    if app_version(root) != '0.5.0':raise RuntimeError('Expected application version0.5.0')
    if (root/'.git').exists():
        raise RuntimeError('Release packaging requires an isolated stage, not a Git checkout')
    if not re.fullmatch(r'[0-9a-f]{40}', source_commit):
        raise ValueError('Source commit must be a full 40-character Git SHA')
    if type(part_bytes) is not int or part_bytes <= 0:
        raise ValueError('Archive part size must be a positive integer')
    if output.resolve().is_relative_to(root.resolve()):
        raise ValueError('Archive output must be outside the packaged tree')
    if validation is None:
        raise RuntimeError('A complete execution validation receipt is required before release packaging')
    check = verify_runtime(root)
    receipt = json.loads(validation.read_text())
    identity = validate_qualification(root, receipt)
    if receipt.get('source_commit') is not None and receipt['source_commit'] != source_commit:
        raise RuntimeError('Release source commit differs from the validation receipt')
    target = root/'evidence/v050-release';target.mkdir(parents=True,exist_ok=True)
    if validation.resolve() != (target/'VALIDATION.json').resolve():
        shutil.copy2(validation,target/'VALIDATION.json')
    for name in REQUIRED_CHECKS:
        for suffix in ('.stdout.txt','.stderr.txt','.xml'):
            source=validation.parent/(name+suffix)
            if source.is_file():shutil.copy2(source,target/source.name)
    native_evidence=validation.parent/'native-model-media'
    if native_evidence.is_dir() and native_evidence.resolve()!=(target/'native-model-media').resolve():
        shutil.copytree(native_evidence,target/'native-model-media',dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__','*kernel-cache*','.pytest_cache'))
    ui_evidence=validation.parent/'ui'
    if ui_evidence.is_dir():
        for source in sorted(ui_evidence.iterdir()):
            if source.is_file() and source.suffix.lower() in {'.json','.xml','.png','.jpg','.exr'}:
                destination=target/'ui'/source.name;destination.parent.mkdir(parents=True,exist_ok=True)
                if source.resolve()!=destination.resolve():shutil.copy2(source,destination)
    platform_name = 'Windows_x64' if (root/'runtime/cpython/python.exe').is_file() else 'Linux_x86_64'
    entries = inventory(root, {'FULL_PACKAGE_MANIFEST_v050.json'})
    manifest = {'schema':'imaginery.full-package.v1','version':'0.5.0','kind':'complete-application-and-runtime',
        'source_commit':source_commit,'platform':platform_name,'files':entries,'file_count':len(entries),
        'bytes':sum(item['bytes'] for item in entries),'runtime':check,
        'qualification_payload_sha256':identity['payload_sha256'],
        'validation':{'path':'evidence/v050-release/VALIDATION.json','sha256':sha(validation)} if validation else None}
    (root/'FULL_PACKAGE_MANIFEST_v050.json').write_text(json.dumps(manifest,indent=2)+'\n')
    from build_windows import make_archive
    output.mkdir(parents=True,exist_ok=True)
    archive=make_archive(root,output/('Imaginery_Studio_v0.5.0_'+platform_name+'.zip'),part_bytes=part_bytes)
    if inventory(root, {'FULL_PACKAGE_MANIFEST_v050.json'}) != entries:
        raise RuntimeError('Package source changed while creating the archive')
    archive_check=verify_full_package_archive(archive,manifest)
    if platform_name=='Linux_x86_64':
        restore=output/'Restore-Linux.sh';shutil.copy2(root/'tools/Restore-Linux.sh',restore);restore.chmod(0o755)
        for name in ('Restore-Windows.ps1','Restore-Windows.cmd'):
            (output/name).unlink(missing_ok=True)
    report={'status':'packaged_and_integrity_verified','version':'0.5.0','source_commit':source_commit,
        'platform':platform_name,'archive':str(archive),'stage':str(root),'file_count':len(entries),
        'bytes':manifest['bytes'],'runtime':check,'validation':manifest['validation'],
        'archive_payload':archive_check,'qualification_payload_sha256':identity['payload_sha256']}
    (output/'FULL_PACKAGE_v050.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2));return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--stage',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-commit',required=True)
    parser.add_argument('--validation',type=Path,required=True)
    parser.add_argument('--part-bytes',type=int,default=1_500_000_000)
    args=parser.parse_args();root=stage(args.root.resolve(),args.stage.resolve()) if args.stage else args.root.resolve()
    package(root,args.output.resolve(),args.source_commit,args.validation.resolve() if args.validation else None,args.part_bytes)

#!/usr/bin/env python3
"""Package v0.5 source and its complete runtime, with byte-level verification."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def inventory(root, exclude=()):
    entries = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise RuntimeError('Portable package contains a symlink: ' + str(path))
        if path.is_file() and path.name not in exclude and '__pycache__' not in path.parts and path.suffix not in {'.pyc','.pyo'}:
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
    actual = inventory(root/'runtime', {'PACKAGE_MANIFEST_v050.json'})
    if actual != manifest['files']:
        expected = {entry['path']:entry for entry in manifest['files']}
        found = {entry['path']:entry for entry in actual}
        changed = sorted(name for name in set(expected)|set(found) if expected.get(name) != found.get(name))
        raise RuntimeError('Runtime changed after its manifest: ' + str(changed[:30]))
    return {'status':'verified', 'files':len(actual), 'bytes':sum(item['bytes'] for item in actual)}


def stage(source, destination):
    if destination.exists():
        raise FileExistsError('Use a new full-package stage: '+str(destination))
    destination.mkdir(parents=True)
    ignore = shutil.ignore_patterns('__pycache__','*.pyc','*.pyo','.git','node_modules')
    for name in ('app','runtime','vendor','assets','docs','tools','tests'):
        if (source/name).is_dir():
            shutil.copytree(source/name,destination/name,ignore=ignore)
    for pattern in ('launch.py','run-studio*','requirements*.txt','requirements*.lock','README*','LICENSE*','NOTICE*','APPLICATION_RELEASE.json'):
        for path in source.glob(pattern):
            if path.is_file():shutil.copy2(path,destination/path.name)
    return destination


def package(root, output, source_commit, validation=None, part_bytes=1_500_000_000):
    from install_application_update import app_version
    if app_version(root) != '0.5.0':raise RuntimeError('Expected application version0.5.0')
    check = verify_runtime(root)
    if validation is not None:
        receipt = json.loads(validation.read_text())
        if receipt.get('status') != 'passed':raise RuntimeError('Full package validation did not pass')
        target = root/'evidence/v050-release';target.mkdir(parents=True,exist_ok=True)
        shutil.copy2(validation,target/'VALIDATION.json')
    platform_name = 'Windows_x64' if (root/'runtime/cpython/python.exe').is_file() else 'Linux_x86_64'
    entries = inventory(root, {'FULL_PACKAGE_MANIFEST_v050.json'})
    manifest = {'schema':'imaginery.full-package.v1','version':'0.5.0','kind':'complete-application-and-runtime',
        'source_commit':source_commit,'platform':platform_name,'files':entries,'file_count':len(entries),
        'bytes':sum(item['bytes'] for item in entries),'runtime':check,
        'validation':{'path':'evidence/v050-release/VALIDATION.json','sha256':sha(validation)} if validation else None}
    (root/'FULL_PACKAGE_MANIFEST_v050.json').write_text(json.dumps(manifest,indent=2)+'\n')
    from build_windows import make_archive
    output.mkdir(parents=True,exist_ok=True)
    archive=make_archive(root,output/('Imaginery_Studio_v0.5.0_'+platform_name+'.zip'),part_bytes=part_bytes)
    report={'status':'packaged_and_integrity_verified','version':'0.5.0','source_commit':source_commit,
        'platform':platform_name,'archive':str(archive),'stage':str(root),'file_count':len(entries),
        'bytes':manifest['bytes'],'runtime':check,'validation':manifest['validation']}
    (output/'FULL_PACKAGE_v050.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2));return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--stage',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-commit',required=True)
    parser.add_argument('--validation',type=Path)
    parser.add_argument('--part-bytes',type=int,default=1_500_000_000)
    args=parser.parse_args();root=stage(args.root.resolve(),args.stage.resolve()) if args.stage else args.root.resolve()
    package(root,args.output.resolve(),args.source_commit,args.validation.resolve() if args.validation else None,args.part_bytes)

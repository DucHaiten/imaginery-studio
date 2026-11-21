#!/usr/bin/env python3
"""Retain a qualified complete v0.5 package as durable draft release assets."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def gh(*arguments, check=True):
    result = subprocess.run(['gh', *map(str, arguments)], capture_output=True, text=True, encoding='utf-8')
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


def qualified_assets(dist, validation, source_commit):
    """Validate the exact source, executed tests and already verified ZIP bytes."""
    from package_v050 import validate_qualification, verify_runtime
    from verify_split_zip import _discover_parts

    report_path = dist/'FULL_PACKAGE_v050.json'
    report = json.loads(report_path.read_text(encoding='utf-8'))
    receipt = json.loads(validation.read_text(encoding='utf-8'))
    if (report.get('status') != 'packaged_and_integrity_verified' or report.get('version') != '0.5.0' or
            report.get('source_commit') != source_commit or receipt.get('source_commit') != source_commit or
            report.get('archive_payload', {}).get('payload_hashes_verified') is not True):
        raise RuntimeError('Publication requires the exact-source validated full package')
    root = Path(report['stage']).resolve()
    runtime = verify_runtime(root)
    identity = validate_qualification(root, receipt)
    if (identity['payload_sha256'] != report.get('qualification_payload_sha256') or
            runtime != report.get('runtime') or sha(validation) != report.get('validation', {}).get('sha256')):
        raise RuntimeError('Package evidence changed after qualification')
    archive = dist/Path(report['archive']).name
    integrity_path = archive.with_suffix(archive.suffix+'.integrity.json')
    integrity = json.loads(integrity_path.read_text(encoding='utf-8'))
    if (integrity.get('status') != 'passed' or integrity.get('sha256_verified') is not True or
            integrity.get('zip_crc_verified') is not True):
        raise RuntimeError('Archive integrity verification did not pass')
    parts, _ = _discover_parts(archive)
    retained = {entry['name']:entry for entry in integrity['parts']}
    # A single streamed .part001 was renamed to .zip after closing it.
    if len(parts) == 1 and len(retained) == 1:
        retained = {parts[0].name:next(iter(retained.values()))}
    if set(retained) != {part.name for part in parts}:
        raise RuntimeError('The retained archive part set changed')
    combined = hashlib.sha256()
    for part in parts:
        digest, count = hashlib.sha256(), 0
        with part.open('rb') as stream:
            while data := stream.read(1024*1024):
                digest.update(data); combined.update(data); count += len(data)
        entry = retained[part.name]
        if count != entry['bytes'] or digest.hexdigest() != entry['sha256']:
            raise RuntimeError('Release archive part changed: '+part.name)
    if combined.hexdigest() != integrity['archive_sha256']:
        raise RuntimeError('Release archive checksum changed')
    checksum = archive.with_suffix(archive.suffix+'.sha256')
    if checksum.read_text(encoding='utf-8').split()[0] != combined.hexdigest():
        raise RuntimeError('Release checksum sidecar differs from the verified archive')
    platform = report['platform']
    if platform not in {'Linux_x86_64', 'Windows_x64'}:
        raise RuntimeError('Unknown complete-package platform')
    prefix = 'Imaginery_Studio_v0.5.0_'+platform
    retained_dir = dist/'release-evidence'; retained_dir.mkdir(exist_ok=True)
    attachments = []
    for source, suffix in ((report_path, 'PACKAGE.json'), (validation, 'VALIDATION.json'),
                           (root/'FULL_PACKAGE_MANIFEST_v050.json', 'MANIFEST.json')):
        target = retained_dir/(prefix+'_'+suffix)
        shutil.copy2(source, target); attachments.append(target)
    files = [*parts, checksum, integrity_path, *attachments]
    for name in ('Restore-Windows.ps1', 'Restore-Windows.cmd', 'Restore-Linux.sh'):
        if (dist/name).is_file():
            files.append(dist/name)
    sums = retained_dir/('SHA256SUMS-'+platform+'.txt')
    sums.write_text(''.join(sha(path)+'  '+path.name+'\n' for path in files), encoding='utf-8')
    return report, [*files, sums]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--validation', type=Path, required=True)
    parser.add_argument('--notes', type=Path, default=Path('docs/RELEASE_v0.5.0.md'))
    args = parser.parse_args()
    repository, commit = os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_SHA']
    if repository != 'DucHaiten/imaginery-studio' or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise RuntimeError('Publication requires the authorized repository and full source SHA')
    if not args.notes.is_file():
        raise RuntimeError('The v0.5 release notes must exist before draft publication')
    report, files = qualified_assets(args.dist.resolve(), args.validation.resolve(), commit)
    # Drafts for different qualified commits do not overwrite one another.
    # Final release publication remains a separate explicit delivery action.
    tag = 'v0.5.0-build.'+commit[:12]
    previous = gh('release', 'view', tag, '--repo', repository, '--json',
                  'databaseId,isDraft,isPrerelease,targetCommitish,url', check=False)
    if previous.returncode == 0:
        release = json.loads(previous.stdout)
        if not release['isDraft'] or release['targetCommitish'] != commit:
            raise RuntimeError('Existing release is published or belongs to another source revision')
    else:
        gh('release', 'create', tag, '--repo', repository, '--target', commit, '--draft', '--prerelease',
           '--title', 'Imaginery Studio 0.5.0: '+commit[:12], '--notes-file', args.notes)
        release = json.loads(gh('release', 'view', tag, '--repo', repository, '--json',
                                'databaseId,isDraft,isPrerelease,targetCommitish,url').stdout)
    endpoint = f"repos/{repository}/releases/{release['databaseId']}/assets?per_page=100"
    def assets():
        return {item['name']:item for page in json.loads(gh('api', endpoint, '--paginate', '--slurp').stdout) for item in page}
    known = assets()
    for path in files:
        expected = 'sha256:'+sha(path)
        if path.name in known:
            current = known[path.name]
            if current.get('state') != 'uploaded' or current.get('size') != path.stat().st_size or current.get('digest') != expected:
                raise RuntimeError('Existing draft asset differs and was not replaced: '+path.name)
        else:
            gh('release', 'upload', tag, path, '--repo', repository)
    actual = assets()
    identities = []
    for path in files:
        item = actual.get(path.name, {})
        if item.get('state') != 'uploaded' or item.get('size') != path.stat().st_size or item.get('digest') != 'sha256:'+sha(path):
            raise RuntimeError('Server-side release asset digest did not match: '+path.name)
        identities.append({'name':path.name, 'bytes':item['size'], 'digest':item['digest'],
                           'download_url':item.get('browser_download_url')})
    result = {'status':'draft_assets_verified', 'version':'0.5.0', 'source_commit':commit,
              'platform':report['platform'], 'tag':tag, 'release_id':release['databaseId'],
              'url':release['url'], 'published':False, 'assets':identities}
    (args.dist/'DRAFT_RELEASE_v050.json').write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()

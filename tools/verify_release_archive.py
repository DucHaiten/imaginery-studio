#!/usr/bin/env python3
"""Extract a release into a new directory, verify all bytes and open its UI."""
from pathlib import Path
import argparse, datetime, hashlib, json, os, subprocess, tarfile, time
from urllib.parse import unquote, urlparse

from package_release import import_project_base


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def cli_source(state):
    """The `state` command emits the scene.read transaction envelope."""
    assert isinstance(state, dict) and state.get('ok') is True, ('CLI scene.read failed', state)
    source = state.get('result')
    assert isinstance(source, dict) and 'entities' in source and 'revision' in source, 'CLI result lacks source state'
    assert state.get('revision') == source['revision'], 'CLI envelope and source revisions disagree'
    return source


def verify_import_dependencies(root, files):
    """Byte manifests alone cannot reveal a file the collector forgot to add."""
    root = Path(root).resolve()
    recorded = {item['path']: item for item in files}
    archives, imports = set(), []

    def require(path, digest=None):
        path = path.resolve()
        assert path.is_relative_to(root), ('Dependency escapes release', str(path))
        relative = path.relative_to(root).as_posix()
        assert path.is_file() and relative in recorded, ('Missing declared dependency', relative)
        if digest:
            assert recorded[relative]['sha256'] == digest, ('Dependency differs from import record', relative)

    for path in root.rglob('import.json'):
        record = json.loads(path.read_text())
        base = import_project_base(path, record)
        if base is None:
            continue
        metadata = record['metadata']
        source = base / metadata['source_path']
        require(source)
        original = base / metadata.get('original_path', metadata['source_path'])
        require(original, metadata.get('source_sha256'))
        if metadata.get('original_path'):
            archives.add(original.resolve())
        for asset in record.get('assets', []):
            require(base / asset['path'], asset.get('sha256'))
        imports.append(path.relative_to(root).as_posix())
    gltf_count = 0
    for path in root.rglob('*.gltf'):
        if path.resolve() in archives:
            continue
        source = json.loads(path.read_text())
        for item in source.get('buffers', []) + source.get('images', []):
            uri = item.get('uri', '')
            if not uri or uri.startswith('data:'):
                continue
            parsed = urlparse(uri)
            assert not parsed.scheme and not parsed.netloc, ('Non-local glTF dependency', str(path), uri)
            require(path.parent / unquote(uri))
        gltf_count += 1
    return {'import_records': len(imports), 'canonical_and_other_gltf_sources': gltf_count,
            'archival_originals': len(archives), 'all_declared_dependencies_present': True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    archive, destination, report_path = args.archive.resolve(), args.destination.resolve(), args.report.resolve()
    if destination.exists():
        raise FileExistsError('Extraction needs a new directory: ' + str(destination))
    started = time.monotonic()
    destination.mkdir(parents=True)
    with tarfile.open(archive, 'r:gz') as tar:
        assert not any(member.islnk() or member.issym() for member in tar.getmembers()), 'Release must preserve independent editable files'
        tar.extractall(destination, filter='data')
    root = destination / 'Imaginery_Studio_VM'
    manifest = json.loads((root / 'RELEASE_MANIFEST.json').read_text())
    assert not manifest['missing_explicit_dependencies']
    assert not manifest.get('candidate_only_omitted_active_video'), 'Candidate with active output is not a final release'
    mismatches = []
    for record in manifest['files']:
        path = root / record['path']
        if not path.is_file():
            mismatches.append({'path': record['path'], 'error': 'missing'})
        elif path.stat().st_size != record['bytes'] or sha(path) != record['sha256']:
            mismatches.append({'path': record['path'], 'error': 'size or SHA256'})
    expected = {row['path'] for row in manifest['files']} | {'RELEASE_MANIFEST.json'}
    extras = [str(path.relative_to(root)) for path in root.rglob('*') if path.is_file() and str(path.relative_to(root)) not in expected]
    assert not mismatches and not extras, {'mismatches': mismatches, 'extra_files': extras}
    assert len(expected) == len(manifest['files']) + 1, 'Duplicate manifest paths'
    inodes = {(path.stat().st_dev, path.stat().st_ino) for path in (root / record['path'] for record in manifest['files'])}
    assert len(inodes) == len(manifest['files']), 'Extracted files share an inode'
    dependencies = verify_import_dependencies(root, manifest['files'])
    for relative in ['run-studio.sh', 'start-agent-mcp.sh', 'runtime/cpython/bin/python3.12', 'runtime/bin/node', 'runtime/bin/ffmpeg']:
        assert os.access(root / relative, os.X_OK), ('Executable mode missing', relative)
    build = json.loads((root / 'BUILD.json').read_text())
    for relative, expected_sha in build['application_code_files'].items():
        assert sha(root / relative) == expected_sha, relative
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PYTHON', 'IMAGINERY', 'QT_', 'DRJIT_')) and key != 'LD_LIBRARY_PATH'}
    env.update(PATH=str(root / 'runtime/bin') + ':/usr/bin:/bin', QT_QPA_PLATFORM='offscreen', IMAGINERY_RENDER_THREADS='2')
    checks = []
    source_hashes = {str(path.relative_to(root)): sha(path) for path in (root / 'projects').glob('*/project.json')}
    jobs_before = {str(path.relative_to(root)) for path in (root / 'projects').glob('*/renders/*/job.json')}
    for path in sorted((root / 'projects').glob('*/project.json')):
        command = ['/bin/sh', str(root / 'run-studio.sh'), '--cli', '--project', str(path.parent), 'state']
        result = subprocess.run(command, cwd=destination, env=env, capture_output=True, text=True, timeout=90)
        assert result.returncode == 0, {'project': path.parent.name, 'stderr': result.stderr[-4000:]}
        state = json.loads(result.stdout)
        source = cli_source(state)
        assert source == json.loads(path.read_text()), ('CLI did not reopen the complete packaged source', path.parent.name)
        checks.append({'project': path.parent.name, 'source_revision': source['revision'],
                       'entities': len(source['entities']), 'returncode': result.returncode})
    report_path.parent.mkdir(parents=True, exist_ok=True)
    screenshot = report_path.parent / 'studio-extracted.png'
    command = ['/bin/sh', str(root / 'run-studio.sh'), '--project', str(root / 'projects/06_portrait'),
               '--offscreen', '--smoke', str(screenshot)]
    result = subprocess.run(command, cwd=destination, env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0 and screenshot.is_file(), result.stderr[-4000:]
    jobs_after = {str(path.relative_to(root)) for path in (root / 'projects').glob('*/renders/*/job.json')}
    assert jobs_after == jobs_before, 'Opening retained frame created a new render job'
    assert all(sha(root / path) == digest for path, digest in source_hashes.items()), 'Opening changed source'
    report = {'schema_version': 1, 'status': 'passed', 'verified_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'archive': str(archive), 'archive_bytes': archive.stat().st_size, 'archive_sha256': sha(archive),
              'extracted_root': str(root), 'build_id': build['build_id'],
              'verified_manifest_files': len(manifest['files']), 'logical_uncompressed_bytes': manifest['uncompressed_bytes'],
              'manifest_mismatches': mismatches, 'extra_files_before_launch': extras,
              'bundled_executable_modes': 'passed', 'application_hashes_match_build': True,
              'independent_archive_files': True,
              'source_dependencies': dependencies,
              'project_cli_open': checks, 'qt_offscreen_screenshot': str(screenshot),
              'source_hashes_unchanged': True, 'new_render_jobs_from_open': 0,
              'provided_pythonpath': False, 'elapsed_seconds': time.monotonic() - started,
              'scope': 'Archive byte integrity and relocated application launch. Does not pass the 107 research-quality gates.'}
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

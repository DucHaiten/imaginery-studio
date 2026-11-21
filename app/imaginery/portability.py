"""Portable project archives using the same typed closure as retained jobs."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile
import zlib

from .provenance import DependencyClosure, RelocationPlan, _basis, _json_bytes
from .store import ProjectStore, RevisionConflict

RESERVED = {'project.json', 'history/undo.json', 'bundle-manifest.json', 'README.txt'}


def verify_bundle(path):
    """Check every archive member against CRC and the declared SHA manifest."""
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError('Project archive CRC verification failed')
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Project archive has duplicate member names')
        manifest = json.loads(archive.read('bundle-manifest.json'))
        expected = {item['path']: item for item in manifest['files']}
        if set(names) != set(expected) | {'bundle-manifest.json'}:
            raise ValueError('Project archive manifest does not cover its exact member set')
        for name, item in expected.items():
            p = Path(name)
            if p.is_absolute() or '..' in p.parts:
                raise ValueError('Project archive contains a nonportable path: ' + name)
            payload = archive.read(name)
            info = archive.getinfo(name)
            if len(payload) != item['bytes'] or hashlib.sha256(payload).hexdigest() != item['sha256'] or info.CRC != item['crc32']:
                raise ValueError('Project archive manifest verification failed: ' + name)
    return manifest


def bundle_project(store, output_path, expected_basis=None):
    """Package and reopen declared source/history dependencies before publish.

    Rendering dependencies and declared recipe inputs are retained. Inclusion of
    Python source alone never certifies arbitrary Python rebuild reproducibility.
    """
    store.execute('project.save')
    source = store.snapshot()
    history = {'undo': copy.deepcopy(store.history), 'redo': copy.deepcopy(store.redo_stack)}
    root = store.project_dir.resolve()
    output = Path(output_path).resolve()
    authored_recipes = []
    recipe_root = root / 'recipes'
    if recipe_root.is_dir():
        for path in recipe_root.rglob('*.py'):
            relative = path.relative_to(recipe_root)
            if not any(part in {'history', 'staging', 'runs'} for part in relative.parts[:-1]):
                authored_recipes.append({'path': str(path)})
    inputs = {'source': source, 'history': history, 'authored_recipes': authored_recipes}
    closure = DependencyClosure(inputs, root)
    # This basis uses the exact records and parsed bytes held by the producer,
    # not a second before/after read that could accept an asset ABA transition.
    input_basis = _basis(source, closure.manifest_for(source))
    expected = expected_basis.get('fingerprint') if isinstance(expected_basis, dict) else expected_basis
    if expected is not None and input_basis['fingerprint'] != expected:
        raise RevisionConflict('Bundle producer input basis differs from the requested candidate')
    if str(output) in closure.records:
        raise ValueError('Bundle output cannot replace a consumed project dependency')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.TemporaryDirectory(prefix='imaginery-bundle-') as directory:
            # TEMP can use a Windows short-path alias. Keep both sides of
            # relocation and containment in the same resolved namespace.
            temporary_root = Path(directory).resolve()
            virtual_root = temporary_root / 'portable'
            mapping, names = {}, {}
            for key, record in closure.records.items():
                path = Path(key)
                if path.is_relative_to(root):
                    name = path.relative_to(root).as_posix()
                    if name in RESERVED:
                        name = 'assets/bundle-inputs/' + record['sha256'][:16] + '-' + path.name
                else:
                    parent = hashlib.sha256(str(path.parent).encode()).hexdigest()[:16]
                    name = 'assets/external/' + parent + '/' + path.name
                if name in names:
                    raise ValueError('Portable dependency filename collision: ' + name)
                names[name] = key
                mapping[key] = virtual_root / name
            plan = RelocationPlan(closure, mapping, relative_to=virtual_root)
            payloads = {name: plan.payload(key) for name, key in names.items()}
            portable_source = plan.rewrite(source)
            portable_history = plan.rewrite(history)
            from .portable_import import capture_origin
            origin = capture_origin(store)
            if origin is not None:
                origin['relocation'] = {'path_map': {key: name for name, key in names.items()},
                                        'scope': 'Exact producer-verified dependency closure destinations'}
                origin_bytes = _json_bytes(origin)
                origin_sha = hashlib.sha256(origin_bytes).hexdigest()
                origin_name = 'history/origins/' + origin_sha + '.json.bin'
                payloads[origin_name] = origin_bytes
                portable_source.setdefault('portable_provenance', []).append({
                    'path': origin_name, 'sha256': origin_sha, 'immutable': True,
                    'role': 'original_goal_and_acceptance_obligations'})
                portable_source['workflow']['goal']['portable_import'] = {
                    'state': 'pending', 'origin_path': origin_name, 'origin_sha256': origin_sha,
                    'original_acceptance': 'NOT_TRANSFERRED'}
            payloads['project.json'] = _json_bytes(portable_source)
            payloads['history/undo.json'] = _json_bytes(portable_history)
            payloads['README.txt'] = (
                'Open this folder with Imaginery Studio. Editable source, metres, Z up.\n'
                'bundle-manifest.json covers every other archive member by SHA-256, bytes and CRC32.\n'
                'Declared recipe inputs are included. Arbitrary Python hidden I/O and native/runtime dependencies\n'
                'are not certified by file inclusion; see recipe reproducibility records before claiming a rebuild.\n'
            ).encode()
            manifest = {'schema_version': 1, 'kind': 'imaginery_portable_project',
                        'source_revision': source['revision'],
                        'input_basis': input_basis,
                        'history_scope': 'retained undo and redo states, arguments and their declared dependencies',
                        'manifest_scope': 'all archive members except this manifest; the final archive has a separate SHA-256 receipt',
                        'recipe_rebuild_scope': 'declared inputs retained; arbitrary Python rebuild has not been executed by bundling',
                        'files': [{'path': name, 'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload),
                                   'crc32': zlib.crc32(payload) & 0xffffffff} for name, payload in sorted(payloads.items())]}
            closure.verify_originals()
            fd, temp_name = tempfile.mkstemp(prefix=output.name + '.', suffix='.tmp', dir=output.parent)
            os.close(fd)
            temporary = Path(temp_name)
            with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
                for name, payload in sorted(payloads.items()):
                    archive.writestr(name, payload)
                archive.writestr('bundle-manifest.json', _json_bytes(manifest))
            verify_bundle(temporary)
            # Actual independent filesystem consumer: extract, reopen source and
            # history, and resolve their complete closure solely inside the ZIP.
            extracted = temporary_root / 'reopened'
            with zipfile.ZipFile(temporary) as archive:
                archive.extractall(extracted)
            extracted = extracted.resolve(strict=True)
            reopened = ProjectStore.open(extracted)
            consumed = DependencyClosure({'source': reopened.snapshot(), 'history': {'undo': reopened.history, 'redo': reopened.redo_stack}}, extracted)
            if any(not Path(key).is_relative_to(extracted) for key in consumed.records):
                raise ValueError('Portable project still consumes a path outside the extracted archive')
            closure.verify_originals()
            temporary.replace(output)
            temporary = None
        return {'path': str(output), 'revision': source['revision'], 'files': len(payloads) + 1,
                'dependency_files': len(closure.records), 'bytes': output.stat().st_size,
                'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'manifest': 'bundle-manifest.json',
                'input_basis': input_basis,
                'crc_verified': True, 'reopen_verified': True, 'dependency_closure_verified': True,
                'recipe_rebuild_status': 'not_executed; declared inputs retained; hidden Python I/O unverified'}
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

"""Native payload byte identity and actual render metadata regressions.

Payload mutation tests use isolated files, never execute altered native bytes,
and do not claim to qualify a native shutdown repair.
"""
import hashlib
import json
import os
from pathlib import Path
import platform

import pytest

import imaginery.provenance as provenance
import imaginery.runtime_paths as runtime_paths
from imaginery.store import ProjectStore, empty_project
from imaginery.workflow import ProjectWorkflow


@pytest.fixture
def implementation_payload(tmp_path, monkeypatch):
    module = tmp_path / 'application' / 'app' / 'imaginery'
    module.mkdir(parents=True)
    source = Path(provenance.__file__)
    (module / 'provenance.py').write_bytes(source.read_bytes())
    monkeypatch.setattr(provenance, '__file__', str(module / 'provenance.py'))
    # Isolate this identity test from a separately qualified process backend.
    # This stub supplies file locations only and makes no native PASS claim.
    monkeypatch.setattr(runtime_paths, 'native_core_identity', lambda: None)
    return module


def accepted_structure(project_dir):
    store = ProjectStore.create(project_dir, 'Native implementation identity')
    store.execute('entity.add', {'entity': {'id': 'box', 'kind': 'box', 'params': {'size': [1, 1, 1]}}})
    workflow = ProjectWorkflow(store)
    assert workflow.evaluate()['status'] == 'accepted'
    return store, workflow


@pytest.mark.parametrize('changed', ['binary', 'receipt', 'source'])
def test_current_platform_r2_bytes_invalidate_an_accepted_receipt(tmp_path, implementation_payload, changed):
    if platform.machine().lower() not in {'x86_64', 'amd64'}:
        pytest.skip('R2 native provider targets x86_64')
    name = '_r2_filter_windows.dll' if os.name == 'nt' else '_r2_filter_linux.so' if platform.system() == 'Linux' else None
    if name is None:
        pytest.skip('No R2 native provider on this platform')
    library = implementation_payload / name
    receipt = library.with_suffix('.json')
    source = implementation_payload / 'r2_filter_native.cpp'
    library.write_bytes(b'isolated native payload revision A')
    receipt.write_text(json.dumps({'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest()}))
    source.write_text('isolated R2 source identity A')
    store, workflow = accepted_structure(tmp_path / 'project')
    before = provenance.source_basis(store.snapshot(), store.project_dir)
    target = {'binary': library, 'receipt': receipt, 'source': source}[changed]
    stat = target.stat()
    old = target.read_bytes()
    target.write_bytes(old[:-1] + (b'B' if old[-1:] != b'B' else b'C'))
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    after = provenance.source_basis(store.snapshot(), store.project_dir)
    assert before['source_hash'] == after['source_hash']
    assert before['assets'] == after['assets']
    assert before['implementation_hash'] != after['implementation_hash']
    assert workflow.status()['status'] == 'pending'


def test_other_platform_r2_binary_does_not_invalidate_the_current_provider(tmp_path, implementation_payload):
    other = '_r2_filter_linux.so' if os.name == 'nt' else '_r2_filter_windows.dll'
    path = implementation_payload / other
    path.write_bytes(b'other platform native A')
    source = empty_project()
    before = provenance.source_basis(source, tmp_path)
    path.write_bytes(b'other platform native B')
    assert provenance.source_basis(source, tmp_path) == before


@pytest.mark.parametrize('changed', ['drjit-core.dll', 'nanothread.dll', 'DRJIT_WINDOWS.json'])
def test_selected_native_core_bytes_are_rehashed_not_only_the_load_receipt(tmp_path, implementation_payload, monkeypatch, changed):
    folder = implementation_payload / '_native' / 'windows'
    folder.mkdir(parents=True)
    dlls = []
    for name in ('drjit-core.dll', 'nanothread.dll'):
        path = folder / name
        path.write_bytes(('isolated ' + name + ' bytes A').encode())
        dlls.append({'name': name, 'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    receipt = folder / 'DRJIT_WINDOWS.json'
    receipt.write_text(json.dumps({'dlls': dlls}))
    identity = {'dlls': dlls, 'manifest_sha256': hashlib.sha256(receipt.read_bytes()).hexdigest()}
    monkeypatch.setattr(runtime_paths, 'active_drjit_core_path', lambda: folder / 'drjit-core.dll')
    monkeypatch.setattr(runtime_paths, 'native_core_identity', lambda: identity)
    store, workflow = accepted_structure(tmp_path / 'project')
    before = provenance.source_basis(store.snapshot(), store.project_dir)
    path = folder / changed
    stat = path.stat()
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + (b'B' if raw[-1:] != b'B' else b'C'))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert provenance.source_basis(store.snapshot(), store.project_dir)['implementation_hash'] != before['implementation_hash']
    assert workflow.status()['status'] == 'pending'


def test_actual_native_frame_records_the_verified_loaded_core(tmp_path):
    from imaginery.renderer import render_snapshot, release_native_resources
    source = empty_project('Actual native core identity')
    source['entities'] = [{'id': 'box', 'kind': 'box', 'material': 'default', 'params': {'size': [1, 1, 1]},
                           'position': [0, 0, .5], 'rotation': [0, 0, 0], 'scale': [1, 1, 1]}]
    try:
        expected = runtime_paths.native_core_identity()
        result = render_snapshot(source, tmp_path, tmp_path / 'frame', settings={
            'width': 32, 'height': 24, 'spp': 1, 'denoise': False, 'backend': 'mitsuba', 'device': 'cpu'})
        assert result['status'] == 'completed'
        actual = json.loads(Path(result['paths']['metadata']).read_text())
        assert actual['renderer']['native_core_identity'] == expected == runtime_paths.native_core_identity()
        if expected is not None:
            for item in expected['dlls']:
                assert provenance.file_sha256(item['path']) == item['sha256']
    finally:
        release_native_resources()

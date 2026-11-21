"""Relocated ZIPs and repeated retained captures use actual file consumers."""
import copy
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
from urllib.parse import quote
import zipfile

import pytest
from PIL import Image

from imaginery.assets import _read_gltf, import_model
from imaginery.portability import bundle_project, verify_bundle
from imaginery.provenance import DependencyClosure, freeze_source, source_basis, verify_retained
from imaginery.store import ProjectStore, empty_project


def extract(path, target):
    verify_bundle(path)
    with zipfile.ZipFile(path) as archive:
        archive.extractall(target)
    return ProjectStore.open(target)


def test_bundle_reopens_when_temp_directory_has_a_filesystem_alias(tmp_path, monkeypatch):
    from imaginery import portability
    real_temporary_directory = portability.tempfile.TemporaryDirectory

    @contextlib.contextmanager
    def aliased_temporary_directory(*args, **kwargs):
        with real_temporary_directory(*args, **kwargs) as directory:
            base = Path(directory)
            (base/'alias-parent').mkdir()
            # This is an actual path to the same directory, with a distinct
            # lexical spelling, like a Windows short-path TEMP alias.
            yield str(base/'alias-parent'/'..')

    monkeypatch.setattr(portability.tempfile, 'TemporaryDirectory', aliased_temporary_directory)
    original = tmp_path/'external.bin'
    original.write_bytes(b'portable dependency through canonical root')
    expected_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    source = empty_project()
    source['assets'] = [{'path': str(original)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    report = bundle_project(store, tmp_path/'portable.zip')
    original.unlink()
    reopened = extract(report['path'], tmp_path/'relocated')
    retained = reopened.resolve(reopened.source['assets'][0]['path'])
    assert hashlib.sha256(retained.read_bytes()).hexdigest() == expected_hash
    assert report['dependency_closure_verified'] and report['reopen_verified']
    assert all(Path(key).is_relative_to(reopened.project_dir.resolve())
               for key in DependencyClosure(reopened.snapshot(), reopened.project_dir).records)


def test_bundle_reopen_still_rejects_a_real_dependency_outside_archive(tmp_path, monkeypatch):
    from imaginery import portability
    original = tmp_path/'external.bin'
    original.write_bytes(b'must not remain an external consumption')
    source = empty_project()
    source['assets'] = [{'path': str(original)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    output = tmp_path/'previous.zip'
    output.write_bytes(b'previous accepted artifact')
    rewrite = portability.RelocationPlan.rewrite

    def retain_external_path(self, value, parent_key=None):
        result = rewrite(self, value, parent_key)
        if isinstance(result, dict) and 'entities' in result and result.get('assets'):
            result['assets'][0]['path'] = str(original)
        return result

    monkeypatch.setattr(portability.RelocationPlan, 'rewrite', retain_external_path)
    with pytest.raises(ValueError, match='outside the extracted archive'):
        bundle_project(store, output)
    assert output.read_bytes() == b'previous accepted artifact'


def test_simple_texture_string_is_declared_and_missing_bundle_cannot_publish(tmp_path):
    source = empty_project()
    source['materials']['default']['textures'] = {'base_color': 'textures/not_present.png'}
    store = ProjectStore.create(tmp_path/'project', source=source)
    output = tmp_path/'keep.zip'
    output.write_bytes(b'previous delivered archive')
    with pytest.raises(FileNotFoundError, match='not_present.png'):
        bundle_project(store, output)
    assert output.read_bytes() == b'previous delivered archive'


def test_explicit_pinned_hash_rejected_but_editable_asset_rehashes(tmp_path):
    path = tmp_path/'data.bin'
    path.write_bytes(b'first')
    source = empty_project()
    source['assets'] = [{'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]
    first = source_basis(source, tmp_path)
    path.write_bytes(b'changed')
    second = source_basis(source, tmp_path)
    assert first['fingerprint'] != second['fingerprint']
    source['assets'][0]['hash_policy'] = 'required'
    with pytest.raises(ValueError, match='hash mismatch'):
        source_basis(source, tmp_path)


def test_repeated_capture_compares_final_rewritten_json_and_does_not_rewrite(tmp_path):
    project = tmp_path/'project'
    project.mkdir()
    (project/'mesh.ply').write_bytes(b'geometry bytes')
    record = project/'import.json'
    record.write_text(json.dumps({'entities': [{'geometry': {'path': 'mesh.ply'}}]}))
    source = empty_project()
    source['assets'] = [{'path': record.name, 'sha256': hashlib.sha256(record.read_bytes()).hexdigest()}]
    first = freeze_source(source, project, tmp_path/'capture')
    retained = Path(first['source']['assets'][0]['path'])
    payload, mtime = retained.read_bytes(), retained.stat().st_mtime_ns
    assert first['source']['assets'][0]['sha256'] == hashlib.sha256(payload).hexdigest()
    second = freeze_source(source, project, tmp_path/'capture')
    assert retained.read_bytes() == payload and retained.stat().st_mtime_ns == mtime
    assert second['source'] == first['source']
    assert verify_retained(second['manifest_path']) == second['basis']


@pytest.mark.parametrize('uri_kind', [
    'escaped-relative',
    pytest.param('posix-absolute', marks=pytest.mark.skipif(
        os.name == 'nt', reason='Windows drive-letter paths are not supported glTF URIs')),
])
def test_external_gltf_relocates_nested_and_absolute_uris_and_reopens(tmp_path, uri_kind):
    external = tmp_path/'external'
    (external/'nested').mkdir(parents=True)
    (external/'nested/data.bin').write_bytes(b'buffer-data')
    Image.new('RGB', (1, 1), 'red').save(external/'space image.png')
    image_hash = hashlib.sha256((external/'space image.png').read_bytes()).hexdigest()
    image_uri = quote('space image.png') if uri_kind == 'escaped-relative' else str(external/'space image.png')
    model = external/'model.gltf'
    model.write_text(json.dumps({'asset': {'version': '2.0'}, 'buffers': [{'uri': 'nested/data.bin', 'byteLength': 11}], 'images': [{'uri': image_uri}]}))
    source = empty_project()
    source['assets'] = [{'path': str(model)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    report = bundle_project(store, tmp_path/'project.zip')
    shutil.rmtree(external)
    reopened = extract(report['path'], tmp_path/'relocated')
    path = reopened.resolve(reopened.source['assets'][0]['path'])
    _, buffers, images = _read_gltf(path)
    assert buffers[0] == b'buffer-data' and len(images) == 1
    assert hashlib.sha256(images[0]).hexdigest() == image_hash
    assert report['crc_verified'] and report['reopen_verified']
    assert all(Path(p).is_relative_to(reopened.project_dir) for p in DependencyClosure(reopened.source, reopened.project_dir).records)


def test_external_obj_mtl_texture_relationships_survive_delete_and_reimport(tmp_path):
    external = tmp_path/'external'
    for directory in ('models', 'materials', 'textures'):
        (external/directory).mkdir(parents=True)
    Image.new('RGB', (2, 2), 'green').save(external/'textures/face image.png')
    (external/'materials/body.mtl').write_text('newmtl body\nKd .2 .5 .8\nmap_Kd -s 1 1 1 "../textures/face image.png"\n')
    model = external/'models/head.obj'
    model.write_text('mtllib ../materials/body.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl body\nf 1/1 2/2 3/3\n')
    source = empty_project()
    source['assets'] = [{'path': str(model)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    report = bundle_project(store, tmp_path/'project.zip')
    shutil.rmtree(external)
    reopened = extract(report['path'], tmp_path/'relocated')
    record = import_model(reopened.resolve(reopened.source['assets'][0]['path']), reopened.project_dir)
    assert record['metadata']['geometry']['triangles'] == 1
    material = next(iter(record['materials'].values()))
    assert (reopened.project_dir/material['textures']['base_color']).is_file()


def test_original_gltf_is_opaque_by_metadata_before_asset_traversal(tmp_path):
    project = tmp_path/'project'
    project.mkdir()
    archive = project/'source-copy.gltf'
    archive.write_text(json.dumps({'asset': {'version': '2.0'}, 'buffers': [{'uri': 'unavailable-original-relative.bin', 'byteLength': 9}]}))
    (project/'retained.bin').write_bytes(b'canonical')
    canonical = project/'canonical.gltf'
    canonical.write_text(json.dumps({'asset': {'version': '2.0'}, 'buffers': [{'uri': 'retained.bin', 'byteLength': 9}]}))
    (project/'record.json').write_text(json.dumps({'metadata': {'original_path': archive.name, 'source_path': canonical.name}}))
    source = empty_project()
    source['assets'] = [{'path': archive.name}, {'path': 'record.json'}]
    store = ProjectStore.create(project, source=source)
    original = archive.read_bytes()
    report = bundle_project(store, tmp_path/'archive.zip')
    reopened = extract(report['path'], tmp_path/'relocated')
    assert reopened.resolve(reopened.source['assets'][0]['path']).read_bytes() == original
    doc = json.loads(reopened.resolve(reopened.source['assets'][1]['path']).read_text())
    assert _read_gltf(reopened.resolve(doc['metadata']['source_path']))[1][0] == b'canonical'


def test_history_dependency_is_closed_after_current_source_removes_it(tmp_path):
    external = tmp_path/'old.bin'
    external.write_bytes(b'undo dependency')
    source = empty_project()
    source['assets'] = [{'path': str(external)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    revised = store.snapshot()
    revised['assets'] = []
    store.execute('source.replace', {'source': revised})
    report = bundle_project(store, tmp_path/'history.zip')
    external.unlink()
    reopened = extract(report['path'], tmp_path/'relocated')
    reopened.execute('undo')
    assert reopened.resolve(reopened.source['assets'][0]['path']).read_bytes() == b'undo dependency'


def test_missing_mtl_texture_is_a_declared_failure(tmp_path):
    (tmp_path/'source.mtl').write_text('newmtl body\nmap_Pr missing.png\n')
    source = empty_project()
    source['assets'] = [{'path': 'source.mtl'}]
    store = ProjectStore.create(tmp_path, source=source)
    with pytest.raises(FileNotFoundError, match='missing.png'):
        bundle_project(store, tmp_path/'bad.zip')
    assert not (tmp_path/'bad.zip').exists()


def test_nested_retained_receipt_is_portable_and_verifiable(tmp_path):
    original = tmp_path/'outside.bin'
    original.write_bytes(b'captured data')
    source = empty_project()
    source['assets'] = [{'path': str(original)}]
    capture = freeze_source(source, tmp_path, tmp_path/'captured')
    project_source = empty_project()
    project_source['assets'] = [{'path': capture['manifest_path']}]
    store = ProjectStore.create(tmp_path/'project', source=project_source)
    report = bundle_project(store, tmp_path/'receipt.zip')
    original.unlink()
    shutil.rmtree(tmp_path/'captured')
    reopened = extract(report['path'], tmp_path/'relocated')
    manifest = reopened.resolve(reopened.source['assets'][0]['path'])
    assert verify_retained(manifest) == capture['basis']


def test_bundle_compares_actual_producer_basis_before_publication(tmp_path):
    asset = tmp_path/'editable.bin'
    asset.write_bytes(b'red')
    source = empty_project()
    source['assets'] = [{'path': str(asset)}]
    store = ProjectStore.create(tmp_path/'project', source=source)
    expected = source_basis(store.snapshot(), store.project_dir)
    result = bundle_project(store, tmp_path/'first.zip', expected_basis=expected)
    assert result['input_basis'] == expected
    asset.write_bytes(b'blue')
    from imaginery.store import RevisionConflict
    with pytest.raises(RevisionConflict, match='producer input basis'):
        bundle_project(store, tmp_path/'wrong.zip', expected_basis=expected)
    assert not (tmp_path/'wrong.zip').exists()


def test_double_capture_does_not_embed_previous_absolute_hierarchy(tmp_path):
    original = tmp_path/'deep'/'original.bin'
    original.parent.mkdir()
    original.write_bytes(b'data')
    source = empty_project()
    source['assets'] = [{'path': str(original)}]
    first = freeze_source(source, tmp_path, tmp_path/'one')
    second = freeze_source(first['source'], tmp_path, tmp_path/'two')
    for directory, capture in [('one', first), ('two', second)]:
        path = Path(capture['source']['assets'][0]['path'])
        assert len(path.relative_to(tmp_path/directory).parts) == 3
        assert path.read_bytes() == b'data'


def test_procedural_source_fingerprint_binds_actual_worker_dependency_bytes(tmp_path, monkeypatch):
    custom = tmp_path/'worker'
    custom.mkdir()
    worker = custom/'worker.cjs'
    dependency = custom/'dependency.cjs'
    worker.write_text("require('./dependency.cjs');\n")
    dependency.write_text('module.exports = 1;\n')
    monkeypatch.setenv('IMAGINERY_INK_WORKER', str(worker))
    source = empty_project()
    source['entities'] = [{'id': 'wall', 'kind': 'wall'}]
    first = source_basis({'authored': source}, tmp_path)
    dependency.write_text('module.exports = 2;\n')
    import os
    os.utime(dependency, (100, 100))
    second = source_basis({'authored': source}, tmp_path)
    assert first['source_hash'] == second['source_hash']
    assert first['geometry_compiler_sha256'] != second['geometry_compiler_sha256']
    assert first['content_fingerprint'] != second['content_fingerprint']

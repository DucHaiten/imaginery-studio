"""Release gates must bind passing evidence to the bytes actually shipped.

These small synthetic payloads exercise rejection and archive integrity only.
They are not native/runtime qualification evidence.
"""
import importlib.util
import hashlib
import json
from pathlib import Path
import zipfile

import pytest


TOOLS = Path(__file__).resolve().parents[1]/'tools'
SPEC = importlib.util.spec_from_file_location('package_v050_under_test', TOOLS/'package_v050.py')
PACKAGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKAGE)


@pytest.fixture
def payload(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    root = tmp_path/'payload'
    for name in (*PACKAGE.QUALIFICATION_DIRECTORIES, 'runtime'):
        (root/name).mkdir(parents=True)
    (root/'app/imaginery').mkdir()
    (root/'app/imaginery/__init__.py').write_text("__version__ = '0.5.0'\n")
    (root/'app/imaginery/operation.py').write_text('result = 1\n')
    (root/'tests/test_operation.py').write_text('def test_operation(): pass\n')
    (root/'launch.py').write_text('print("test fixture")\n')
    (root/'runtime/fixture.bin').write_bytes(b'runtime fixture')
    PACKAGE.runtime_manifest(root)
    identity = PACKAGE.qualification_identity(root)
    runtime = PACKAGE.verify_runtime(root)
    receipt = {'status':'passed', 'version':'0.5.0',
               'checks':[{'name':name, 'status':'passed', 'exit_code':0}
                         for name in sorted(PACKAGE.REQUIRED_CHECKS)],
               'identity_before':identity, 'identity_after':identity,
               'runtime_before':runtime, 'runtime_after':runtime}
    return root, receipt


@pytest.mark.parametrize('relative', ['app/imaginery/operation.py', 'tests/test_operation.py', 'launch.py'])
def test_source_change_cannot_reuse_old_passing_evidence(payload, relative):
    root, receipt = payload
    PACKAGE.validate_qualification(root, receipt)
    (root/relative).write_text('changed bytes after the run\n')
    with pytest.raises(RuntimeError, match='differ from the qualified payload'):
        PACKAGE.validate_qualification(root, receipt)


def test_runtime_extra_file_and_invalid_totals_are_not_accepted(payload):
    root, _ = payload
    extra = root/'runtime/undeclared.dll'
    extra.write_bytes(b'undeclared native payload')
    with pytest.raises(RuntimeError, match='changed after its manifest'):
        PACKAGE.verify_runtime(root)
    extra.unlink()
    path = root/'runtime/PACKAGE_MANIFEST_v050.json'
    manifest = json.loads(path.read_text())
    manifest['bytes'] += 1
    path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='totals'):
        PACKAGE.verify_runtime(root)


def test_new_runtime_manifest_does_not_requalify_changed_runtime(payload):
    root, receipt = payload
    (root/'runtime/fixture.bin').write_bytes(b'new unqualified runtime')
    PACKAGE.runtime_manifest(root)
    PACKAGE.verify_runtime(root)
    with pytest.raises(RuntimeError, match='differ from the qualified payload'):
        PACKAGE.validate_qualification(root, receipt)


def test_missing_or_incomplete_validation_cannot_be_packaged(payload, tmp_path):
    root, receipt = payload
    with pytest.raises(RuntimeError, match='receipt is required'):
        PACKAGE.package(root, tmp_path/'archive', '1'*40)
    receipt['checks'] = [check for check in receipt['checks'] if check['name'] != 'all-tests']
    with pytest.raises(RuntimeError, match='application checks are required'):
        PACKAGE.validate_qualification(root, receipt)


def test_full_archive_delivers_the_qualified_byte_inventory(payload, tmp_path):
    root, receipt = payload
    validation = tmp_path/'validation.json'
    validation.write_text(json.dumps(receipt))
    result = PACKAGE.package(root, tmp_path/'archive', '1'*40, validation)
    assert result['archive_payload']['payload_hashes_verified'] is True
    assert result['qualification_payload_sha256'] == receipt['identity_before']['payload_sha256']
    with zipfile.ZipFile(result['archive']) as archive:
        assert archive.read('Imaginery-Studio/runtime/fixture.bin') == b'runtime fixture'
        retained = json.loads(archive.read('Imaginery-Studio/evidence/v050-release/VALIDATION.json'))
        assert retained == receipt


def test_crc_valid_archive_with_wrong_member_bytes_is_rejected(payload, tmp_path):
    root, _ = payload
    entries = PACKAGE.inventory(root)
    manifest = {'files':entries}
    archive_path = tmp_path/'tampered.zip'
    with zipfile.ZipFile(archive_path, 'w') as archive:
        for entry in entries:
            data = (root/entry['path']).read_bytes()
            if entry['path'] == 'runtime/fixture.bin':
                data = b'x'*len(data)
            archive.writestr('Imaginery-Studio/'+entry['path'], data)
        archive.writestr('Imaginery-Studio/FULL_PACKAGE_MANIFEST_v050.json', json.dumps(manifest))
    with pytest.raises(RuntimeError, match='Archived payload bytes'):
        PACKAGE.verify_full_package_archive(archive_path, manifest)


def test_stage_cannot_recursively_copy_itself(payload):
    root, _ = payload
    with pytest.raises(ValueError, match='outside its source tree'):
        PACKAGE.stage(root, root/'nested')


def test_cairo_icu_aliases_cannot_shadow_the_windows_qt_abi():
    spec = importlib.util.spec_from_file_location('prepare_windows_v050_under_test', TOOLS/'prepare_windows_v050.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert not module.retained_cairo_dll('icuuc.dll')
    assert not module.retained_cairo_dll('ICUIN.DLL')
    for name in ('icuuc75.dll', 'icudt75.dll', 'icuin75.dll', 'cairo.dll', 'fontconfig-1.dll'):
        assert module.retained_cairo_dll(name)


def test_library_restore_keeps_exact_archive_bytes_and_the_existing_runtime(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    spec = importlib.util.spec_from_file_location('prepare_windows_update_base_under_test', TOOLS/'prepare_windows_update_base.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path/'base'
    (root/'runtime').mkdir(parents=True)
    (root/'runtime/preserved.dll').write_bytes(b'existing runtime')
    archive_path = tmp_path/'released.zip'
    source = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
    with zipfile.ZipFile(archive_path, 'w') as archive:
        archive.writestr('Imaginery-Studio/runtime/WINDOWS_BUILD.json', json.dumps({
            'version':'0.2.0', 'source_commit':'7b748b1a653c41fc7c723fde4602f3a6eecd279d',
            'hardware_validation':{'windows_cpu':'passed'}}))
        archive.writestr('Imaginery-Studio/runtime/preserved.dll', b'must not replace runtime')
        archive.writestr('Imaginery-Studio/assets/library/manifest.json', '{}')
        archive.writestr('Imaginery-Studio/assets/library/models/original/head.OBJ', source)
    archive_path.with_suffix('.zip.sha256').write_text(hashlib.sha256(archive_path.read_bytes()).hexdigest()+'  '+archive_path.name+'\n')
    result = module.restore_library(archive_path, root)
    assert result['library_files'] == 2
    assert (root/'assets/library/models/original/head.OBJ').read_bytes() == source
    assert (root/'runtime/preserved.dll').read_bytes() == b'existing runtime'
    record = json.loads((root/'LIBRARY_RESTORE_RECORD.json').read_text())
    assert record['archive_sha256_and_crc_verified'] is True
    (root/'assets/library/models/original/head.OBJ').write_bytes(b'local change')
    with pytest.raises(RuntimeError, match='Existing asset differs'):
        module.restore_library(archive_path, root)

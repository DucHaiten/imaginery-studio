"""Release gates must bind passing evidence to the bytes actually shipped.

These small synthetic payloads exercise rejection and archive integrity only.
They are not native/runtime qualification evidence.
"""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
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
    shutil.copy2(TOOLS/'Restore-Linux.sh', root/'tools/Restore-Linux.sh')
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


def test_integration_with_explicit_source_overlays_cannot_qualify_a_release(payload):
    root, receipt = payload
    receipt['source_overlays'] = {'base_commit': '4' * 40,
                                 'files': [{'path': 'tools/verify_owned_native.py', 'sha256': '5' * 64}]}
    with pytest.raises(RuntimeError, match='source overlays'):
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
    (root/'.pytest_cache').mkdir()
    (root/'.pytest_cache/test-cache.json').write_text('{"derived":true}')
    result = PACKAGE.package(root, tmp_path/'archive', '1'*40, validation)
    assert result['archive_payload']['payload_hashes_verified'] is True
    assert result['qualification_payload_sha256'] == receipt['identity_before']['payload_sha256']
    with zipfile.ZipFile(result['archive']) as archive:
        assert not any('/.pytest_cache/' in name for name in archive.namelist())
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


def test_release_assets_are_bound_to_the_tested_source_and_archive_bytes(payload, tmp_path):
    root, receipt = payload
    commit = '2'*40
    receipt['source_commit'] = commit
    validation = tmp_path/'validation.json'
    validation.write_text(json.dumps(receipt))
    dist = tmp_path/'dist'
    report = PACKAGE.package(root, dist, commit, validation)
    spec = importlib.util.spec_from_file_location('publish_v050_under_test', TOOLS/'publish_v050.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    retained, files = module.qualified_assets(dist, validation, commit)
    assert retained['source_commit'] == commit
    assert len({path.name for path in files}) == len(files)
    assert any(path.name.endswith('_VALIDATION.json') for path in files)
    assert any(path.name.startswith('SHA256SUMS-') for path in files)
    with pytest.raises(RuntimeError, match='exact-source'):
        module.qualified_assets(dist, validation, '3'*40)
    archive = Path(report['archive'])
    raw = bytearray(archive.read_bytes()); raw[len(raw)//2] ^= 1; archive.write_bytes(raw)
    with pytest.raises(RuntimeError, match='archive part changed'):
        module.qualified_assets(dist, validation, commit)


def test_offline_asset_gate_rejects_missing_corrupt_or_unsafe_sources_and_fonts(tmp_path):
    spec = importlib.util.spec_from_file_location('verify_runtime_v050_under_test', TOOLS/'verify_runtime_v050.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path/'application'
    library = root/'assets/library'
    library.mkdir(parents=True)
    raw = b'complete offline source bytes'
    entry = {'path':'models/source.obj', 'bytes':len(raw), 'sha256':hashlib.sha256(raw).hexdigest()}
    manifest = {'assets':{'example':{'files':[entry]}}, 'summary':{'asset_count':1, 'runtime_file_bytes':len(raw)}}
    manifest_path = library/'manifest.json'
    manifest_path.write_text(json.dumps(manifest))
    # The declared inventory can be internally consistent while all its bytes are absent.
    with pytest.raises(RuntimeError, match='asset file is missing'):
        module.verify_offline_assets(root)
    (library/'models').mkdir()
    (library/entry['path']).write_bytes(b'x'*len(raw))
    with pytest.raises(RuntimeError, match='byte identity differs'):
        module.verify_offline_assets(root)
    (library/entry['path']).write_bytes(raw)
    entry['path'] = '../escape.obj'
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='Unsafe offline asset path'):
        module.verify_offline_assets(root)
    entry['path'] = 'models/source.obj'
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='Bundled font is missing'):
        module.verify_offline_assets(root)
    fonts = root/'assets/fonts'
    fonts.mkdir()
    for name in ('DejaVuSans.ttf', 'DejaVuSans-Bold.ttf', 'DejaVuSansMono.ttf', 'DejaVu-LICENSE.txt'):
        shutil.copy2(TOOLS.parent/'assets/fonts'/name, fonts/name)
    result = module.verify_offline_assets(root)
    assert result['files'] == 1 and result['network_used'] is False
    assert len(result['fonts']) == 3 and all(font['decoded'] for font in result['fonts'])
    (fonts/'DejaVuSansMono.ttf').write_bytes(b'not a font')
    with pytest.raises(RuntimeError, match='font cannot be decoded'):
        module.verify_offline_assets(root)


@pytest.mark.skipif(os.name=='nt', reason='POSIX installation entry point is specific to the Linux package')
def test_linux_split_installation_verifies_bytes_and_restores_executable_files(tmp_path):
    downloads = tmp_path/'downloads'
    downloads.mkdir()
    shutil.copy2(TOOLS/'Restore-Linux.sh', downloads/'Restore-Linux.sh')
    archive_path = downloads/'Imaginery_Studio_v0.5.0_Linux_x86_64.zip'
    executables = ('run-studio.sh', 'runtime/cpython/bin/python3.12', 'runtime/bin/ffmpeg',
                   'runtime/bin/ffprobe', 'runtime/bin/node')
    with zipfile.ZipFile(archive_path, 'w') as archive:
        for relative in executables:
            archive.writestr('Imaginery-Studio/'+relative, '#!/bin/sh\nexit 0\n')
    raw = archive_path.read_bytes()
    archive_path.with_suffix('.zip.sha256').write_text(hashlib.sha256(raw).hexdigest()+'  '+archive_path.name+'\n')
    archive_path.unlink()
    part1 = downloads/(archive_path.name+'.part001')
    part2 = downloads/(archive_path.name+'.part002')
    middle = len(raw)//2
    part1.write_bytes(raw[:middle]);part2.write_bytes(raw[middle:])
    destination = tmp_path/'installed'
    result = subprocess.run(['sh',str(downloads/'Restore-Linux.sh'),str(destination)],capture_output=True,text=True)
    assert result.returncode == 0, result.stdout+result.stderr
    assert all(os.access(destination/'Imaginery-Studio'/relative, os.X_OK) for relative in executables)
    archive_path.unlink()
    part2.write_bytes(b'x'+raw[middle+1:])
    corrupt_destination = tmp_path/'corrupt-install'
    result = subprocess.run(['sh',str(downloads/'Restore-Linux.sh'),str(corrupt_destination)],capture_output=True,text=True)
    assert result.returncode != 0 and 'SHA-256 verification failed' in result.stderr
    assert not corrupt_destination.exists()

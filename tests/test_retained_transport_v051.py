"""Lossless transport and adversarial membership tests, without a raw restore."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import warnings
import zipfile

import pytest


TOOL = Path(__file__).resolve().parents[1] / 'tools/transport_retained_evidence.py'
spec = importlib.util.spec_from_file_location('retained_transport_under_test', TOOL)
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path.write_bytes((json.dumps(value, sort_keys=True, indent=2) + '\n').encode())


@pytest.fixture
def fixture(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    data = [bytes([index + 1]) * 700 for index in range(10)]
    archive_sha = sha(b''.join(data))
    rows = []
    for index, payload in enumerate(data):
        name = f'retained-data/{archive_sha}/archive.zip.part{index + 1:03d}'
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        rows.append({'path': name, 'bytes': len(payload), 'sha256': sha(payload)})
    manifest = source / 'retained-data-manifest.json'
    save(manifest, {'schema': transport.SOURCE_SCHEMA, 'archive_bytes': sum(map(len, data)),
                    'archive_sha256': archive_sha, 'parts': rows})
    packed = tmp_path / 'transport'
    original = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
    transport.pack(manifest, packed, payload_limit=manifest.stat().st_size + 100)
    return {'root': tmp_path, 'source': source, 'manifest': manifest, 'packed': packed,
            'transport': packed / transport.MANIFEST_NAME, 'archive_sha': archive_sha,
            'original': original, 'rows': rows}


def rewrite_container(fixture, index, transform):
    """Rebase outer container hashes to test the original manifest authority."""
    manifest = json.loads(fixture['transport'].read_text())
    container = manifest['containers'][index]
    path = fixture['packed'] / container['path']
    with zipfile.ZipFile(path) as archive:
        entries = [(info.filename, archive.read(info)) for info in archive.infolist()]
    entries = transform(entries, container, manifest)
    temporary = path.with_suffix('.rewritten')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        with zipfile.ZipFile(temporary, 'x', compression=zipfile.ZIP_STORED) as archive:
            for name, payload in entries:
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, payload)
    temporary.replace(path)
    payload = path.read_bytes()
    container.update(bytes=len(payload), sha256=sha(payload),
        base64_payload_bytes=4 * ((len(payload) + 2) // 3),
        source_payload_bytes=sum(row['bytes'] for row in container['members']))
    manifest['total_source_payload_bytes'] = sum(row['source_payload_bytes'] for row in manifest['containers'])
    save(fixture['transport'], manifest)


def part_container(fixture):
    value = json.loads(fixture['transport'].read_text())
    return next(i for i, container in enumerate(value['containers'])
                if all(row['role'] == 'part' for row in container['members']))


def test_deterministic_transport_and_exact_fresh_assembly(fixture):
    other = fixture['root'] / 'second-transport'
    callbacks = []

    def finalized(row):
        path = other / row['path']
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
        assert not path.with_name(path.name + '.partial').exists()
        callbacks.append(row)

    transport.pack(fixture['manifest'], other,
                   payload_limit=fixture['manifest'].stat().st_size + 100, on_container=finalized)
    assert (other / transport.MANIFEST_NAME).read_bytes() == fixture['transport'].read_bytes()
    for row in callbacks:
        assert (other / row['path']).read_bytes() == (fixture['packed'] / row['path']).read_bytes()
    destination = fixture['root'] / 'assembled'
    proof = transport.assemble(fixture['transport'], destination, expected_archive=fixture['archive_sha'])
    assert proof['passed'] and proof['part_count'] == 10 and proof['restored_file_count'] == 11
    assert proof['archive_sha256'] == fixture['archive_sha']
    actual = {str(p.relative_to(destination)): p.read_bytes() for p in destination.rglob('*') if p.is_file()}
    assert actual == fixture['original']
    assert {str(p.relative_to(fixture['source'])): p.read_bytes() for p in fixture['source'].rglob('*')
            if p.is_file()} == fixture['original']
    with pytest.raises(FileExistsError):
        transport.assemble(fixture['transport'], destination)


@pytest.mark.parametrize('operation', ['duplicate', 'missing'])
def test_duplicate_or_missing_zip_members_are_rejected_before_destination(fixture, operation):
    def modify(entries, container, manifest):
        return entries + [entries[0]] if operation == 'duplicate' else entries[1:]
    rewrite_container(fixture, part_container(fixture), modify)
    destination = fixture['root'] / 'bad-output'
    with pytest.raises(ValueError, match='duplicate, missing, unknown'):
        transport.assemble(fixture['transport'], destination)
    assert not destination.exists()


def test_unknown_member_cannot_be_legitimized_by_outer_manifest(fixture):
    def modify(entries, container, manifest):
        payload = b'new'
        container['members'].append({'path': 'unknown.part', 'bytes': len(payload),
                                     'sha256': sha(payload), 'role': 'part'})
        return entries + [('unknown.part', payload)]
    rewrite_container(fixture, 0, modify)
    with pytest.raises(ValueError, match='changed, missing or unknown original members'):
        transport.assemble(fixture['transport'], fixture['root'] / 'bad-output')


def test_changed_part_cannot_be_legitimized_by_outer_manifest(fixture):
    def modify(entries, container, manifest):
        name, payload = entries[0]
        payload = b'X' + payload[1:]
        container['members'][0]['sha256'] = sha(payload)
        return [(name, payload), *entries[1:]]
    rewrite_container(fixture, part_container(fixture), modify)
    with pytest.raises(ValueError, match='changed, missing or unknown original members'):
        transport.assemble(fixture['transport'], fixture['root'] / 'bad-output')


@pytest.mark.parametrize('name', ['.', '../escape', '/absolute', 'a/../escape', 'a\\escape', 'C:escape'])
def test_unsafe_member_paths_are_rejected(fixture, name):
    def modify(entries, container, manifest):
        container['members'][0]['path'] = name
        return [(name, entries[0][1]), *entries[1:]]
    rewrite_container(fixture, part_container(fixture), modify)
    with pytest.raises(ValueError, match='path must'):
        transport.assemble(fixture['transport'], fixture['root'] / 'bad-output')
    assert not (fixture['root'] / 'bad-output').exists()
    assert not (fixture['root'] / 'escape').exists()


def test_container_byte_corruption_is_rejected(fixture):
    value = json.loads(fixture['transport'].read_text())
    path = fixture['packed'] / value['containers'][0]['path']
    with path.open('ab') as stream:
        stream.write(b'changed container')
    with pytest.raises(ValueError, match='container bytes changed'):
        transport.assemble(fixture['transport'], fixture['root'] / 'bad-output')


def test_symlink_container_is_not_followed(fixture):
    value = json.loads(fixture['transport'].read_text())
    path = fixture['packed'] / value['containers'][0]['path']
    moved = fixture['root'] / 'outside.zip'
    path.rename(moved)
    path.symlink_to(moved)
    with pytest.raises(ValueError, match='symlinks'):
        transport.assemble(fixture['transport'], fixture['root'] / 'bad-output')


def test_original_manifest_part_order_controls_archive_hash(fixture):
    def modify(entries, container, manifest):
        name, payload = entries[0]
        source = json.loads(payload)
        source['parts'].reverse()
        payload = (json.dumps(source, sort_keys=True, indent=2) + '\n').encode()
        update = {'bytes': len(payload), 'sha256': sha(payload)}
        container['members'][0].update(update)
        manifest['original_manifest'].update(update)
        return [(name, payload), *entries[1:]]
    rewrite_container(fixture, 0, modify)
    destination = fixture['root'] / 'bad-output'
    with pytest.raises(ValueError, match='archive SHA256'):
        transport.assemble(fixture['transport'], destination, expected_archive=fixture['archive_sha'])
    assert not destination.exists()


def test_wrong_expected_archive_is_rejected_before_destination(fixture):
    destination = fixture['root'] / 'bad-output'
    with pytest.raises(ValueError, match='expected archive SHA256'):
        transport.assemble(fixture['transport'], destination, expected_archive='0' * 64)
    assert not destination.exists()


def test_symlink_source_part_is_not_followed(fixture):
    part = fixture['source'] / fixture['rows'][0]['path']
    moved = fixture['root'] / 'outside.part'
    part.rename(moved)
    part.symlink_to(moved)
    destination = fixture['root'] / 'bad-pack'
    with pytest.raises(ValueError, match='symlinks'):
        transport.pack(fixture['manifest'], destination)
    assert not destination.exists()


def test_progress_callback_cannot_change_authoritative_members(fixture):
    destination = fixture['root'] / 'callback-transport'

    def mutate_callback_copy(row):
        row['members'][0]['path'] = '../callback-mutation'
        row['members'][0]['sha256'] = '0' * 64

    transport.pack(fixture['manifest'], destination,
                   payload_limit=fixture['manifest'].stat().st_size + 100,
                   on_container=mutate_callback_copy)
    proof = transport.assemble(destination / transport.MANIFEST_NAME,
                               fixture['root'] / 'callback-assembled',
                               expected_archive=fixture['archive_sha'])
    assert proof['passed']


def test_manifest_replacement_after_captured_parse_is_detected(fixture, monkeypatch):
    captured = transport.capture_json
    fired = False

    def replace_after_capture(path):
        nonlocal fired
        value, identity = captured(path)
        if Path(path) == fixture['manifest'] and not fired:
            fired = True
            changed = json.loads(fixture['manifest'].read_text())
            changed['parts'].reverse()
            save(fixture['manifest'], changed)
        return value, identity

    monkeypatch.setattr(transport, 'capture_json', replace_after_capture)
    destination = fixture['root'] / 'racing-transport'
    with pytest.raises(ValueError, match='Member bytes differ'):
        transport.pack(fixture['manifest'], destination)
    assert not (destination / transport.MANIFEST_NAME).exists()

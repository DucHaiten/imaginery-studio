"""Lossless transport containers for an existing retained-evidence archive.

The original manifest and ordered archive parts are copied unchanged into
deterministic ZIP_STORED containers. Assembly restores those exact inputs; the
existing retain_native_diagnosis_evidence.py remains the full restore authority.
Only standard-library modules are used. Copies are bounded and destinations
must be fresh. A completed transport has transport-manifest.json; containers
reported before that file exists are immutable partial progress only.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import zipfile


SCHEMA = 'imaginery.retained-evidence-transport.v1'
SOURCE_SCHEMA = 'imaginery.native-diagnosis-retention.v1'
PAYLOAD_LIMIT = 9_000_000
CONTAINER_LIMIT = 12_000_000
JSON_LIMIT = 16 * 1024 * 1024
BLOCK = 256 * 1024
MANIFEST_NAME = 'transport-manifest.json'
HEX = re.compile(r'[0-9a-f]{64}')
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
ZIP_MODE = (stat.S_IFREG | 0o644) << 16


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2,
                       allow_nan=False) + '\n').encode('utf-8')


def relative(value):
    if not isinstance(value, str) or not value or any(c in value for c in ('\\', '\x00', ':')):
        raise ValueError('A member path must be a portable relative path')
    path = PurePosixPath(value)
    if (not path.parts or path.is_absolute() or path.as_posix() != value or
            any(part in {'.', '..'} for part in path.parts)):
        raise ValueError('A member path must not escape or change spelling: ' + value)
    return path


def checked_path(path, *, directory=False, fresh=False):
    path = Path(path).absolute()
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError('Transport paths may not traverse symlinks: ' + str(path))
    if fresh:
        if path.exists():
            raise FileExistsError('Keep the existing output and use a fresh destination: ' + str(path))
    elif not (path.is_dir() if directory else path.is_file()):
        raise ValueError('Missing regular transport input: ' + str(path))
    return path.resolve()


def member_path(root, name):
    path = Path(root).joinpath(*relative(name).parts)
    checked_path(path, fresh=not path.exists())
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('Member escapes its root: ' + name)
    return path


def positive_size(value, label):
    if type(value) is not int or value <= 0:
        raise ValueError('Expected a positive byte count: ' + label)
    return value


def digest_value(value, label):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError('Invalid SHA256: ' + label)
    return value


def record(path):
    path = checked_path(path)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'bytes': path.stat().st_size, 'sha256': digest}


def capture_json(path):
    path = checked_path(path)
    if path.stat().st_size > JSON_LIMIT:
        raise ValueError('Transport metadata exceeds the bounded JSON limit')
    with path.open('rb') as stream:
        payload = stream.read(JSON_LIMIT + 1)
    if len(payload) > JSON_LIMIT:
        raise ValueError('Transport metadata exceeded the bounded JSON limit during read')
    return json.loads(payload), {'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}


def read_json(path):
    return capture_json(path)[0]


def publish_file(temporary, destination):
    # Exclusive link creation never replaces another writer's destination.
    os.link(temporary, destination)
    Path(temporary).unlink()


def write_new(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix='.' + path.name + '.', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        publish_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def unique_paths(rows):
    names = [relative(row['path']).as_posix() for row in rows]
    if len(names) != len(set(names)):
        raise ValueError('Duplicate member path')
    known = set(names)
    if any(parent.as_posix() in known for name in names
           for parent in PurePosixPath(name).parents if parent.as_posix() != '.'):
        raise ValueError('A member file is also another member directory')


def source_definition(value):
    if not isinstance(value, dict) or value.get('schema') != SOURCE_SCHEMA:
        raise ValueError('Expected the existing retained-evidence manifest schema')
    digest_value(value.get('archive_sha256'), 'original archive')
    positive_size(value.get('archive_bytes'), 'original archive')
    parts = value.get('parts')
    if not isinstance(parts, list) or not parts:
        raise ValueError('The original archive needs an ordered nonempty part list')
    result = []
    for row in parts:
        result.append({'path': relative(row['path']).as_posix(),
            'bytes': positive_size(row.get('bytes'), 'original part'),
            'sha256': digest_value(row.get('sha256'), 'original part'), 'role': 'part'})
    unique_paths(result)
    if sum(row['bytes'] for row in result) != value['archive_bytes']:
        raise ValueError('Original part sizes do not sum to the archive size')
    return result


def stream_copy(source, output, expected, combined=None):
    digest, count = hashlib.sha256(), 0
    while block := source.read(BLOCK):
        count += len(block)
        if count > expected['bytes']:
            raise ValueError('Member exceeds its declared size: ' + expected['path'])
        digest.update(block)
        if combined is not None:
            combined.update(block)
        if output is not None:
            output.write(block)
    if count != expected['bytes'] or digest.hexdigest() != expected['sha256']:
        raise ValueError('Member bytes differ from their identity: ' + expected['path'])


def verify_original(manifest_path, expected_manifest=None, expected_archive=None):
    manifest_path = checked_path(manifest_path)
    definition, identity = capture_json(manifest_path)
    if expected_manifest is not None and identity != expected_manifest:
        raise ValueError('Original manifest bytes changed')
    parts = source_definition(definition)
    combined = hashlib.sha256()
    for row in parts:
        path = checked_path(member_path(manifest_path.parent, row['path']))
        with path.open('rb') as stream:
            stream_copy(stream, None, row, combined)
    if combined.hexdigest() != definition['archive_sha256']:
        raise ValueError('Ordered original parts do not reconstruct the archive SHA256')
    if expected_archive is not None and combined.hexdigest() != expected_archive:
        raise ValueError('Reconstructed archive differs from the supplied expected SHA256')
    if record(manifest_path) != identity:
        raise ValueError('Original manifest changed during verification')
    return {'manifest': identity, 'archive_sha256': combined.hexdigest(),
            'archive_bytes': definition['archive_bytes'], 'part_count': len(parts)}


def zip_size(rows):
    return 22 + sum(row['bytes'] + 76 + 2 * len(row['path'].encode('utf-8')) for row in rows)


def groups(rows, payload_limit):
    batch, size = [], 0
    for row in rows:
        if row['bytes'] > payload_limit or zip_size([row]) > CONTAINER_LIMIT:
            raise ValueError('One existing member exceeds the transport bound')
        if batch and (size + row['bytes'] > payload_limit or zip_size(batch + [row]) > CONTAINER_LIMIT):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += row['bytes']
    if batch:
        yield batch


def zip_info(name):
    info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = ZIP_MODE
    return info


def pack(manifest_path, destination, *, payload_limit=PAYLOAD_LIMIT, on_container=None):
    if type(payload_limit) is not int or not 1 <= payload_limit <= PAYLOAD_LIMIT:
        raise ValueError('Payload limit must be between one and 9000000 bytes')
    manifest_path = checked_path(manifest_path)
    destination = checked_path(destination, fresh=True)
    if destination.is_relative_to(manifest_path.parent):
        raise ValueError('Transport output must be outside the unchanged source archive root')
    definition, manifest_identity = capture_json(manifest_path)
    parts = source_definition(definition)
    original = {'path': manifest_path.name, **manifest_identity, 'role': 'manifest'}
    rows = [original, *parts]
    unique_paths(rows)
    batches = list(groups(rows, payload_limit))
    for row in rows:
        source = manifest_path if row['role'] == 'manifest' else member_path(manifest_path.parent, row['path'])
        if checked_path(source).stat().st_size != row['bytes']:
            raise ValueError('Original member size changed: ' + row['path'])
    destination.mkdir(parents=True, exist_ok=False)
    containers, combined = [], hashlib.sha256()
    for number, members in enumerate(batches, 1):
        name = 'container-' + str(number).zfill(4) + '.zip'
        target, temporary = destination / name, destination / (name + '.partial')
        with zipfile.ZipFile(temporary, 'x', compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
            for row in members:
                source = manifest_path if row['role'] == 'manifest' else member_path(manifest_path.parent, row['path'])
                with checked_path(source).open('rb') as stream, archive.open(zip_info(row['path']), 'w') as output:
                    stream_copy(stream, output, row, combined if row['role'] == 'part' else None)
        if temporary.stat().st_size != zip_size(members) or temporary.stat().st_size > CONTAINER_LIMIT:
            raise ValueError('Container size differs from bounded deterministic ZIP_STORED layout')
        publish_file(temporary, target)
        item = {'path': name, **record(target), 'source_payload_bytes': sum(row['bytes'] for row in members),
                'base64_payload_bytes': 4 * ((target.stat().st_size + 2) // 3), 'members': members}
        containers.append(item)
        if on_container is not None:
            on_container(copy.deepcopy(item))
    if combined.hexdigest() != definition['archive_sha256']:
        raise ValueError('Packed ordered parts differ from the original archive SHA256')
    verified = verify_original(manifest_path,
        expected_manifest={key: original[key] for key in ('bytes', 'sha256')},
        expected_archive=definition['archive_sha256'])
    transport = {'schema': SCHEMA, 'compression': 'ZIP_STORED',
        'source_schema': SOURCE_SCHEMA, 'source_payload_limit_bytes': payload_limit,
        'container_size_limit_bytes': CONTAINER_LIMIT, 'original_manifest': original,
        'original_archive': {'sha256': definition['archive_sha256'], 'bytes': definition['archive_bytes'],
                             'part_count': len(parts)},
        'container_count': len(containers), 'total_source_payload_bytes': original['bytes'] + definition['archive_bytes'],
        'containers': containers, 'original_members_rewritten': False,
        'full_restore_authority': 'tools/retain_native_diagnosis_evidence.py'}
    write_new(destination / MANIFEST_NAME, json_bytes(transport))
    return {'transport_manifest': str(destination / MANIFEST_NAME),
        'transport_manifest_identity': record(destination / MANIFEST_NAME),
        'container_count': len(containers), 'container_bytes': sum(row['bytes'] for row in containers),
        'largest_container_bytes': max(row['bytes'] for row in containers),
        'largest_base64_payload_bytes': max(row['base64_payload_bytes'] for row in containers),
        'original_source_verified_after_pack': verified,
        'scope': 'Exact existing manifest and archive parts in a transport wrapper; raw evidence is not reinterpreted.'}


def transport_definition(value):
    if not isinstance(value, dict) or value.get('schema') != SCHEMA or value.get('compression') != 'ZIP_STORED':
        raise ValueError('Unsupported retained-evidence transport')
    limit = value.get('source_payload_limit_bytes')
    if type(limit) is not int or not 1 <= limit <= PAYLOAD_LIMIT:
        raise ValueError('Invalid transport payload limit')
    original = value['original_manifest']
    relative(original['path'])
    if len(PurePosixPath(original['path']).parts) != 1 or original.get('role') != 'manifest':
        raise ValueError('The original manifest must be one regular root filename')
    positive_size(original['bytes'], 'original manifest')
    digest_value(original['sha256'], 'original manifest')
    containers = value.get('containers')
    if not isinstance(containers, list) or not containers or value.get('container_count') != len(containers):
        raise ValueError('Invalid transport container count')
    rows = []
    for number, container in enumerate(containers, 1):
        if container.get('path') != 'container-' + str(number).zfill(4) + '.zip':
            raise ValueError('Container names/order must match the deterministic transport')
        positive_size(container['bytes'], 'container')
        digest_value(container['sha256'], 'container')
        if container['bytes'] > CONTAINER_LIMIT:
            raise ValueError('Container exceeds its base64-safe request bound')
        members = container.get('members')
        if not isinstance(members, list) or not members:
            raise ValueError('A container must declare its exact nonempty member list')
        for row in members:
            relative(row['path'])
            positive_size(row['bytes'], 'member')
            digest_value(row['sha256'], 'member')
            if row.get('role') not in {'part', 'manifest'}:
                raise ValueError('Unknown transport member role')
        payload = sum(row['bytes'] for row in members)
        if (payload > limit or payload != container['source_payload_bytes'] or
                container.get('base64_payload_bytes') != 4 * ((container['bytes'] + 2) // 3)):
            raise ValueError('Container payload declaration differs from its members')
        rows.extend(members)
    unique_paths(rows)
    manifests = [row for row in rows if row['role'] == 'manifest']
    if manifests != [original]:
        raise ValueError('Transport must contain exactly its original manifest')
    if value.get('total_source_payload_bytes') != sum(row['bytes'] for row in rows):
        raise ValueError('Transport payload total differs from its exact members')
    return rows


def checked_members(archive, container):
    infos = archive.infolist()
    if archive.comment or [row.filename for row in infos] != [row['path'] for row in container['members']]:
        raise ValueError('Container has duplicate, missing, unknown or reordered ZIP members')
    for info, row in zip(infos, container['members']):
        relative(info.filename)
        if (info.is_dir() or info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1 or
                info.file_size != row['bytes'] or info.compress_size != row['bytes'] or
                info.create_system != 3 or info.external_attr != ZIP_MODE or info.date_time != ZIP_TIME or
                info.extra or info.comment):
            raise ValueError('ZIP member is not the declared deterministic regular stored file: ' + info.filename)
    return infos


def validate_transport(manifest_path, expected_archive=None):
    manifest_path = checked_path(manifest_path)
    transport, manifest_identity = capture_json(manifest_path)
    rows = transport_definition(transport)
    original_data = None
    for container in transport['containers']:
        path = checked_path(member_path(manifest_path.parent, container['path']))
        if record(path) != {key: container[key] for key in ('bytes', 'sha256')}:
            raise ValueError('Transport container bytes changed: ' + container['path'])
        with zipfile.ZipFile(path) as archive:
            infos = checked_members(archive, container)
            for info, row in zip(infos, container['members']):
                if row['role'] == 'manifest':
                    if row['bytes'] > JSON_LIMIT:
                        raise ValueError('Original manifest exceeds the bounded metadata size')
                    # A manifest is bounded metadata, not an unbounded archive payload.
                    with archive.open(info) as stream:
                        original_data = stream.read(JSON_LIMIT + 1)
                    if (len(original_data) != row['bytes'] or
                            hashlib.sha256(original_data).hexdigest() != row['sha256']):
                        raise ValueError('Original manifest member identity changed')
    if original_data is None:
        raise ValueError('Original manifest is missing')
    source = json.loads(original_data)
    parts = source_definition(source)
    expected = {row['path']: row for row in [transport['original_manifest'], *parts]}
    if len(expected) != len(parts) + 1 or {row['path']: row for row in rows} != expected:
        raise ValueError('Transport contains changed, missing or unknown original members')
    if transport['original_archive'] != {'sha256': source['archive_sha256'],
            'bytes': source['archive_bytes'], 'part_count': len(parts)}:
        raise ValueError('Transport archive identity differs from the original manifest')
    if expected_archive is not None and source['archive_sha256'] != expected_archive:
        raise ValueError('Transport does not bind the supplied expected archive SHA256')
    if record(manifest_path) != manifest_identity:
        raise ValueError('Transport manifest changed during preflight')
    return transport, source, manifest_identity


def assemble(manifest_path, destination, *, expected_archive=None):
    manifest_path = checked_path(manifest_path)
    destination = checked_path(destination, fresh=True)
    if (destination.is_relative_to(manifest_path.parent) or
            manifest_path.parent.is_relative_to(destination)):
        raise ValueError('Assembly destination must be outside the transport input tree')
    transport, source, manifest_identity = validate_transport(manifest_path, expected_archive)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=destination.name + '.assembling-', dir=destination.parent))
    try:
        count = 0
        for container in transport['containers']:
            path = checked_path(member_path(manifest_path.parent, container['path']))
            if record(path) != {key: container[key] for key in ('bytes', 'sha256')}:
                raise ValueError('Container changed after preflight: ' + container['path'])
            with zipfile.ZipFile(path) as archive:
                infos = checked_members(archive, container)
                for info, row in zip(infos, container['members']):
                    target = member_path(temporary, row['path'])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as stream, target.open('xb') as output:
                        stream_copy(stream, output, row)
                    count += 1
        original = transport['original_manifest']
        verified = verify_original(temporary / original['path'],
            expected_manifest={key: original[key] for key in ('bytes', 'sha256')},
            expected_archive=expected_archive or source['archive_sha256'])
        expected_paths = sorted([original['path'], *[row['path'] for row in source['parts']]])
        actual_paths = sorted(p.relative_to(temporary).as_posix() for p in temporary.rglob('*') if p.is_file())
        if actual_paths != expected_paths:
            raise ValueError('Assembly has missing or extra files')
        for container in transport['containers']:
            if record(manifest_path.parent / container['path']) != {key: container[key] for key in ('bytes', 'sha256')}:
                raise ValueError('Container changed during assembly: ' + container['path'])
        if record(manifest_path) != manifest_identity:
            raise ValueError('Transport manifest changed during assembly')
        if destination.exists() or destination.is_symlink():
            raise FileExistsError('Assembly destination was created concurrently')
        temporary.rename(destination)
        return {'schema': 'imaginery.retained-evidence-transport-assembly.v1', 'passed': True,
            'destination': str(destination), 'transport_manifest': str(manifest_path),
            'transport_manifest_identity': manifest_identity,
            'original_manifest': {'path': str(destination / original['path']), **verified['manifest']},
            'archive_sha256': verified['archive_sha256'], 'archive_bytes': verified['archive_bytes'],
            'part_count': verified['part_count'], 'restored_file_count': count,
            'container_count': len(transport['containers']),
            'checks': {'every_container_size_and_sha256_matches': True,
                'every_member_is_declared_safe_and_regular': True,
                'exact_original_manifest_bytes_restored': True,
                'all_original_part_sizes_and_sha256_match': True,
                'exact_original_member_set_restored': True,
                'ordered_archive_size_and_sha256_match': True,
                'transport_inputs_unchanged': True},
            'full_raw_restore_reexecuted': False,
            'full_restore_authority': 'tools/retain_native_diagnosis_evidence.py',
            'scope': 'Byte-exact reconstruction of existing full-restore inputs only.'}
    except Exception as error:
        write_new(temporary / 'assembly-failure.json', json_bytes({
            'passed': False, 'destination': str(destination), 'type': type(error).__name__,
            'detail': str(error), 'partial_assembly': str(temporary)}))
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('pack')
    create.add_argument('manifest', type=Path)
    create.add_argument('destination', type=Path)
    create.add_argument('--payload-limit', type=int, default=PAYLOAD_LIMIT)
    restore = commands.add_parser('assemble')
    restore.add_argument('manifest', type=Path)
    restore.add_argument('destination', type=Path)
    restore.add_argument('--expected-archive-sha256')
    restore.add_argument('--proof', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'pack':
        def progress(row):
            print(json.dumps({'immutable_container_ready': row['path'], 'bytes': row['bytes'],
                'sha256': row['sha256'], 'source_payload_bytes': row['source_payload_bytes'],
                'transport_complete': False}), flush=True)
        result = pack(args.manifest, args.destination, payload_limit=args.payload_limit, on_container=progress)
    else:
        result = assemble(args.manifest, args.destination, expected_archive=args.expected_archive_sha256)
        if args.proof is not None:
            proof = checked_path(args.proof, fresh=True)
            if proof.is_relative_to(Path(args.destination).resolve()):
                raise ValueError('Assembly proof must be outside the exact restored input tree')
            write_new(proof, json_bytes(result))
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

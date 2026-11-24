#!/usr/bin/env python3
"""Observe a retained editable portrait without reconstructing a new character.

Restore validates the complete portable bundle before extraction, then records
all visible geometry and pins a time-zero camera rig around the explicit actor
subject. Render labels are immutable observations through StudioService. A
successful render never assigns a visual review or portrait acceptance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import time
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {'width': 640, 'height': 640, 'spp': 24, 'batch_spp': 1,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'integrator': 'path', 'max_depth': 5, 'denoise': False, 'aov': False,
            'transparent_background': False}
DIRECTIONS = {'front': [0, -1, 0], 'profile': [1, 0, 0], 'back': [0, 1, 0],
              'elevated': [.2, -.7, .68]}
SUBJECT_ENTITY_IDS = ('anatomical-specimen', 'face-actor-scalp-hair', 'face-actor-eyebrows')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha(path)}


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def runtime():
    app = str(ROOT / 'app')
    if app not in sys.path:
        sys.path.insert(0, app)
    os.environ.setdefault('IMAGINERY_ROOT', str(ROOT))
    os.environ.setdefault('IMAGINERY_RENDER_THREADS', '2')
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(ROOT)


def member_path(name):
    if not isinstance(name, str) or not name or '\\' in name or '\x00' in name:
        raise ValueError('Bundle member needs a contained POSIX file path')
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != name or ':' in name:
        raise ValueError('Invalid bundle member path: ' + name)
    return path


def validate_bundle(archive):
    """Validate every byte and the exact member set before creating output."""
    original = record(archive)
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        names = [item.filename for item in infos]
        if len(names) != len(set(names)):
            raise ValueError('Duplicate bundle members')
        for item in infos:
            member_path(item.filename)
            kind = stat.S_IFMT(item.external_attr >> 16)
            if item.is_dir() or kind not in (0, stat.S_IFREG):
                raise ValueError('Bundle profile requires regular file members')
        manifest = json.loads(bundle.read('bundle-manifest.json'))
        rows = manifest.get('files')
        if manifest.get('kind') != 'imaginery_portable_project' or not isinstance(rows, list) or not rows:
            raise ValueError('Missing portable project file manifest')
        declared = []
        for row in rows:
            name = row['path']
            member_path(name)
            if (not isinstance(row.get('sha256'), str) or
                    re.fullmatch(r'[0-9a-f]{64}', row['sha256']) is None or
                    type(row.get('bytes')) is not int or row['bytes'] < 0 or
                    type(row.get('crc32')) is not int or not 0 <= row['crc32'] <= 4294967295):
                raise ValueError('Invalid manifest identity: ' + name)
            declared.append(name)
        if (len(declared) != len(set(declared)) or 'bundle-manifest.json' in declared or
                set(names) != set(declared) | {'bundle-manifest.json'} or 'project.json' not in declared):
            raise ValueError('Bundle membership differs from its complete manifest')
        for row in rows:
            digest, size, crc = hashlib.sha256(), 0, 0
            with bundle.open(row['path']) as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk); size += len(chunk); crc = zlib.crc32(chunk, crc)
            if (digest.hexdigest(), size, crc) != (row['sha256'], row['bytes'], row['crc32']):
                raise ValueError('Bundle content identity mismatch: ' + row['path'])
        source = json.loads(bundle.read('project.json'))
        if (source.get('schema_version') != 1 or source.get('units') != 'm' or
                source.get('up_axis') != 'Z' or source.get('revision') != manifest.get('source_revision')):
            raise ValueError('Bundle source identity or coordinate convention differs')
    if record(archive) != original:
        raise ValueError('Archive changed during validation')
    return original, manifest


def capture(source_root, destination):
    from imaginery.provenance import freeze_source
    from imaginery.store import atomic_json
    source_root = Path(source_root).resolve()
    original = record(source_root / 'project.json')
    source = load(source_root / 'project.json')
    destination.mkdir(parents=True, exist_ok=False)
    frozen = freeze_source(source, source_root, destination / 'input')
    atomic_json(destination / 'project.json', frozen['source'])
    if record(source_root / 'project.json') != original:
        raise ValueError('Authored source changed during capture')
    receipt = {'original_source': original, 'original_revision': source['revision'],
               'basis': frozen['basis'], 'frozen_source': record(destination / 'project.json'),
               'dependency_manifest': record(frozen['manifest_path'])}
    save(destination / 'capture.json', receipt)
    return frozen['source'], receipt


def pin_cameras(output):
    import numpy as np
    from imaginery.meshes import active_geometry_parts
    from imaginery.physics import entity_meshes, scene_transforms
    from imaginery.provenance import implementation_hash, source_basis
    from imaginery.snapshot import prepare_snapshot
    implementation = implementation_hash()
    source_root = output / 'project'
    project = output / 'camera-basis' / 'project'
    source, receipt = capture(source_root, project)
    snapshot = prepare_snapshot(source, project, time=0.)
    save(output / 'camera-basis' / 'snapshot.json', snapshot)
    transforms, visible = scene_transforms(snapshot)
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    subject_low, subject_high = np.full(3, np.inf), np.full(3, -np.inf)
    subject_seen = set()
    parts, hidden = [], []
    for entity in snapshot['entities']:
        if not visible[entity['id']]:
            hidden.append(entity['id'])
            continue
        meshes, unsupported = entity_meshes(entity, project)
        if unsupported:
            raise ValueError('Cannot bound every active geometry part: ' + entity['id'] + ': ' + unsupported)
        active = active_geometry_parts(entity)
        if len(meshes) != len(active):
            raise ValueError('Compiled geometry part coverage changed')
        transform = transforms[entity['id']]
        for mesh, part in zip(meshes, active):
            vertices = np.asarray(mesh['vertices']) @ transform[:3, :3].T + transform[:3, 3]
            if not len(vertices) or not np.isfinite(vertices).all():
                raise ValueError('Compiled geometry has no finite vertices')
            bounds = [vertices.min(axis=0), vertices.max(axis=0)]
            low, high = np.minimum(low, bounds[0]), np.maximum(high, bounds[1])
            subject = entity['id'] in SUBJECT_ENTITY_IDS
            if subject:
                subject_seen.add(entity['id'])
                subject_low = np.minimum(subject_low, bounds[0])
                subject_high = np.maximum(subject_high, bounds[1])
            parts.append({'entity_id': entity['id'], 'part_id': mesh.get('part_id'),
                          'vertices': len(vertices), 'triangles': len(mesh['faces']),
                          'included_in_subject_framing': subject,
                          'world_bounds_m': [row.tolist() for row in bounds],
                          'geometry': record(project / part['path']) if part.get('path') else {'scope': mesh['scope']}})
    if not parts:
        raise ValueError('Retained source has no active compiled geometry')
    if subject_seen != set(SUBJECT_ENTITY_IDS):
        raise ValueError('An explicit portrait subject entity is missing or hidden')
    center = (subject_low + subject_high) / 2
    radius = float(np.linalg.norm(subject_high - subject_low) / 2)
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError('Retained geometry has no finite positive extent')
    distance = 1.07 * radius / math.sin(math.radians(32 / 2))
    cameras = {}
    for view, direction in DIRECTIONS.items():
        unit = np.asarray(direction, dtype=float)
        unit /= np.linalg.norm(unit)
        cameras[view] = {'position': (center + distance * unit).tolist(), 'target': center.tolist(),
                         'up': [0, 0, 1], 'fov': 32., 'near_clip': max(radius / 5000, .000001),
                         'far_clip': distance + radius * 10, 'aperture_radius': 0.,
                         'focus_distance': distance, 'exposure': 0., 'profile': 'neutral',
                         'distortion': 0., 'chromatic_aberration': 0., 'grain': 0.,
                         'shutter': 0., 'vignette': 0.}
    if source_basis(load(source_root / 'project.json'), source_root) != receipt['basis']:
        raise ValueError('Initial source dependencies changed while pinning cameras')
    if implementation_hash() != implementation:
        raise ValueError('Application changed while pinning cameras')
    rig = {'schema': 'imaginery.retained-portrait-camera-rig.v1', 'seconds': 0.,
           'application_sha256': implementation, 'producer': record(__file__),
           'authored_source': receipt['original_source'], 'source_basis': receipt['basis'],
           'compiled_snapshot': record(output / 'camera-basis' / 'snapshot.json'),
           'bounds_m': [subject_low.tolist(), subject_high.tolist()],
           'all_scene_bounds_m': [low.tolist(), high.tolist()],
           'subject_entity_ids': list(SUBJECT_ENTITY_IDS),
           'framing_scope': 'Actor and surface attachments; support remains unchanged and rendered',
           'bounding_sphere_radius_m': radius,
           'fit_factor': 1.07, 'camera_distance_m': distance,
           'coverage': 'Every active compiled geometry part, with hierarchy transforms and visibility',
           'parts': parts, 'hidden_entities': hidden, 'cameras': cameras, 'settings': SETTINGS}
    save(output / 'camera-rig.json', rig)
    return rig


def restore(archive, output):
    for name in ('project', 'restore-project.pending', 'restore.json', 'camera-rig.json', 'camera-basis'):
        if (output / name).exists():
            raise ValueError('Use a fresh restore destination: ' + str(output / name))
    archive_record, manifest = validate_bundle(archive)
    output.mkdir(parents=True, exist_ok=True)
    temporary = output / 'restore-project.pending'
    temporary.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            path = temporary / member_path(item.filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, path.open('xb') as target:
                shutil.copyfileobj(source, target)
    for row in manifest['files']:
        actual = record(temporary / row['path'])
        if (actual['bytes'], actual['sha256']) != (row['bytes'], row['sha256']):
            raise ValueError('Extracted file differs from validated member: ' + row['path'])
    if record(archive) != archive_record:
        raise ValueError('Archive changed during restoration')
    temporary.rename(output / 'project')
    runtime()
    rig = pin_cameras(output)
    receipt = {'schema': 'imaginery.retained-portrait-restore.v1', 'archive': archive_record,
               'validated_before_extraction': True, 'exact_archive_member_set': True,
               'validated_files': len(manifest['files']), 'sha256_bytes_crc32_verified': True,
               'restored_files_sha256_bytes_verified': True,
               'source': record(output / 'project' / 'project.json'),
               'source_revision': manifest['source_revision'],
               'bundle_manifest': record(output / 'project' / 'bundle-manifest.json'),
               'camera_rig': record(output / 'camera-rig.json'),
               'application_sha256': rig['application_sha256'],
               'producer': record(__file__), 'visual_review': 'not_performed'}
    save(output / 'restore.json', receipt)
    return {'stage': 'restored', 'project': str(output / 'project'),
            'verified_files': len(manifest['files']), 'active_parts': len(rig['parts']),
            'camera_rig': str(output / 'camera-rig.json'), 'receipt': str(output / 'restore.json')}


def pinned(output):
    receipt = load(output / 'restore.json')
    if record(output / 'camera-rig.json') != receipt['camera_rig']:
        raise ValueError('Pinned camera rig changed')
    if record(output / 'project' / 'project.json') != receipt['source']:
        raise ValueError('Retained baseline changed; pass a separate --source-project candidate')
    return receipt, load(output / 'camera-rig.json')


def render(output, label, view, seconds, source_root=None):
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', label) is None:
        raise ValueError('Render label must be a simple unique file label')
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError('Observation time must be finite and nonnegative')
    restore_receipt, rig = pinned(output)
    runtime()
    from imaginery.provenance import implementation_hash, source_basis, verify_retained
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore
    implementation = implementation_hash()
    producer = record(__file__)
    source_root = (source_root or output / 'project').resolve()
    destination = output / 'observations' / label
    destination.mkdir(parents=True, exist_ok=False)
    project = destination / 'project'
    source, captured = capture(source_root, project)
    service = StudioService(ProjectStore.open(project))
    started = time.monotonic()
    try:
        service.call('camera.set', {'patch': rig['cameras'][view]})
        service.call('timeline.set', {'patch': {'time': seconds, 'evaluate': True}})
        save(destination / 'observation-source.json', service.store.snapshot())
        job = service.call('render.start', {'settings': SETTINGS, 'wait': True, 'timeout': 1800})
        save(destination / 'render-job.json', job)
        if job['status'] != 'completed':
            raise RuntimeError('Native observation did not complete: ' + str(job))
        observed = service.call('frame.observe', {'job_id': job['id']})
        job_root = Path(job['output_dir'])
        compiled = load(job_root / 'snapshot.json')
        if any(compiled['camera'].get(k) != v for k, v in rig['cameras'][view].items()):
            raise ValueError('Actual compiled camera differs from its pinned view')
        verify_retained(captured['dependency_manifest']['path'])
        if (record(source_root / 'project.json') != captured['original_source'] or
                source_basis(load(source_root / 'project.json'), source_root) != captured['basis']):
            raise ValueError('Authored source or dependencies changed during observation')
        if implementation_hash() != implementation or record(__file__) != producer:
            raise ValueError('Application or qualification producer changed during observation')
        for name, source_path in [('frame.png', Path(observed['image_path'])), ('linear.exr', job_root / 'linear.exr')]:
            shutil.copyfile(source_path, destination / name)
        receipt = {'schema': 'imaginery.retained-portrait-observation.v1', 'label': label,
                   'view': view, 'time_seconds': seconds, 'elapsed_seconds': time.monotonic() - started,
                   'source_capture': captured, 'application_sha256': implementation, 'producer': producer,
                   'camera_rig': restore_receipt['camera_rig'], 'camera': rig['cameras'][view],
                   'camera_basis_application_sha256': rig['application_sha256'], 'settings': SETTINGS,
                   'job': job, 'frame': observed, 'compiled_snapshot': record(job_root / 'snapshot.json'),
                   'observation_source': record(destination / 'observation-source.json'),
                   'image': record(destination / 'frame.png'), 'linear_exr': record(destination / 'linear.exr'),
                   'visual_review': 'pending_actual_review', 'product_accepted': False}
        save(destination / 'receipt.json', receipt)
        return {'stage': 'rendered', 'label': label, 'image': str(destination / 'frame.png'),
                'linear_exr': str(destination / 'linear.exr'), 'receipt': str(destination / 'receipt.json')}
    except Exception as error:
        save(destination / 'failure.json', {'type': type(error).__name__, 'message': str(error),
             'source_capture': captured, 'application_sha256': implementation, 'producer': producer,
             'view': view, 'time_seconds': seconds, 'settings': SETTINGS, 'visual_review': 'not_assigned'})
        raise
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--restore', type=Path, metavar='ARCHIVE')
    action.add_argument('--render', metavar='LABEL')
    action.add_argument('--report', action='store_true')
    parser.add_argument('--view', choices=DIRECTIONS, default='front')
    parser.add_argument('--seconds', type=float, default=0.)
    parser.add_argument('--source-project', type=Path, help='Candidate or reopened source; the initial rig stays fixed')
    args = parser.parse_args()
    output = args.output.resolve()
    if args.restore:
        result = restore(args.restore.resolve(), output)
    elif args.render:
        result = render(output, args.render, args.view, args.seconds, args.source_project)
    else:
        receipt, rig = pinned(output)
        result = {'stage': 'reported', 'source': receipt['source'], 'verified_files': receipt['validated_files'],
                  'application_sha256': receipt['application_sha256'], 'camera_rig': receipt['camera_rig'],
                  'bounds_m': rig['bounds_m'], 'active_parts': len(rig['parts']), 'settings': SETTINGS,
                  'all_scene_bounds_m': rig['all_scene_bounds_m'], 'subject_entity_ids': rig['subject_entity_ids'],
                  'views': list(rig['cameras']), 'observations': sorted(str(p) for p in (output / 'observations').glob('*/receipt.json')),
                  'visual_acceptance': 'not_assigned_by_harness'}
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()

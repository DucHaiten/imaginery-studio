"""Retained Ink observations of the ordinary compiled rigid authoring source.

ProjectStore remains the only writable source. This consumer deliberately uses
the existing snapshot and GLB paths; the pinned Ink importer's smaller preview
profile and measured losses are recorded separately from that exact input.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import subprocess
import time
import uuid

from .provenance import file_sha256, freeze_source, source_basis, verify_retained
from .store import RevisionConflict, atomic_json


DEFAULTS = {
    'width': 512, 'height': 512, 'spacing_m': .015, 'max_splats': 100000,
    'seed': 7, 'yaw_degrees': 30., 'pitch_degrees': 18.,
    'light_direction': [-.5, .8, .7], 'ambient': .36,
}


def _settings(value):
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('Ink observation has unknown settings')
    result = copy.deepcopy(DEFAULTS)
    result.update(copy.deepcopy(value))
    for key, low, high in [('width', 64, 1024), ('height', 64, 1024),
                           ('max_splats', 1, 100000), ('seed', 0, 2147483647)]:
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError(f'Ink {key} must be an integer from {low} to {high}')
    for key, low, high in [('spacing_m', .0001, 1.), ('yaw_degrees', -360., 360.),
                           ('pitch_degrees', -85., 85.), ('ambient', 0., 1.)]:
        number = result[key]
        if type(number) not in (float, int) or not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f'Ink {key} must be finite and between {low} and {high}')
    direction = result['light_direction']
    if (not isinstance(direction, list) or len(direction) != 3 or
            any(type(n) not in (float, int) or not math.isfinite(n) or abs(n) > 10000 for n in direction)
            or math.hypot(*direction) <= .000001):
        raise ValueError('Ink light_direction requires a finite nonzero Y-up vector')
    return result


def _selected(source, entity_id, part_id):
    from .actor_surface import native_owner
    from .meshes import active_geometry_parts, effective_material_id
    found = [e for e in source.get('entities', []) if e.get('id') == entity_id]
    if len(found) != 1:
        raise ValueError('Ink observation needs one existing entity_id')
    entity = copy.deepcopy(found[0])
    if entity.get('kind') != 'mesh' or entity.get('parent'):
        raise ValueError('Ink observation currently requires a root rigid mesh entity')
    if not entity.get('visible', True):
        raise ValueError('Ink observation cannot select an invisible entity')
    imported = entity.get('params', {}).get('import', {})
    if (native_owner(source, entity_id) is not None or imported.get('skin') is not None
            or imported.get('morph_targets', 0)):
        raise ValueError('Ink observation currently requires a rigid mesh without skin or morph ownership')
    parts = active_geometry_parts(entity)
    if part_id is not None:
        selected = [p for p in parts if p.get('id') == part_id]
        if len(selected) != 1:
            raise ValueError('Ink observation needs one existing part_id')
        parts = selected
        # Multipart material overrides own compiled paint. Resolve before
        # flattening the selected part into a single-part export entity.
        entity['material'] = effective_material_id(entity, parts[0]) or 'default'
        entity['geometry'] = copy.deepcopy(parts[0])
    if not parts:
        raise ValueError('Ink observation has no active mesh parts')
    material_ids = {effective_material_id(entity, p) or 'default' for p in parts}
    result = copy.deepcopy(source)
    result['entities'] = [entity]
    result['materials'] = {key: copy.deepcopy(source['materials'][key]) for key in material_ids}
    result['actors'] = {}
    result['actor_attachments'] = []
    return result, parts


def _artifact(directory, record, expected_name=None):
    if not isinstance(record, dict) or not isinstance(record.get('path'), str):
        raise ValueError('Ink worker returned no artifact identity')
    name = record['path']
    if expected_name is not None and name != expected_name:
        raise ValueError('Ink worker returned an unexpected artifact path')
    candidate = (directory / name).resolve()
    if not candidate.is_relative_to(directory.resolve()) or not candidate.is_file():
        raise ValueError('Ink worker artifact is missing or outside the observation')
    if record.get('sha256') != file_sha256(candidate) or record.get('bytes') != candidate.stat().st_size:
        raise ValueError('Ink worker artifact no longer matches its identity')
    return {**record, 'path': str(candidate)}


def observe(service, args):
    """Produce a current observation without modifying any authored field."""
    from PIL import Image
    from .assets import export_glb
    from .geometry import compiler_identity
    from .snapshot import prepare_snapshot

    if set(args) - {'entity_id', 'part_id', 'settings'}:
        raise ValueError('Ink observation received unknown arguments')
    entity_id, part_id = args.get('entity_id'), args.get('part_id')
    if not isinstance(entity_id, str) or not entity_id or len(entity_id) > 256:
        raise ValueError('Ink observation requires a stable entity_id')
    if part_id is not None and (not isinstance(part_id, str) or not part_id or len(part_id) > 256):
        raise ValueError('Ink observation part_id must be a nonempty identifier')
    settings = _settings(args.get('settings'))
    root = service.store.project_dir.resolve()
    source = service.store.snapshot()
    _selected(source, entity_id, part_id)
    # The pinned loader otherwise trusts mtime for its derived JS bundle.
    # Verify/rebuild exact bundle bytes before declaring this consumer identity.
    compiler = compiler_identity()
    basis = source_basis(source, root)
    identity = uuid.uuid4().hex
    directory = root / 'history' / 'ink-observations' / identity
    directory.mkdir(parents=True)
    started = time.monotonic()
    try:
        authored = freeze_source(source, root, directory / 'authored')
        if authored['basis'] != basis:
            raise RevisionConflict('Ink source dependencies changed before capture')
        atomic_json(directory / 'authored' / 'source.json', authored['source'])
        snapshot = prepare_snapshot(authored['source'], root)
        selected, parts = _selected(snapshot, entity_id, part_id)
        selected_source, source_parts = _selected(authored['source'], entity_id, part_id)
        captured = freeze_source({'authored': selected_source, 'compiled': selected},
                                 root, directory / 'consumer')
        atomic_json(directory / 'consumer' / 'snapshots.json', captured['source'])
        glb_path = directory / 'source.glb'
        exported = export_glb(captured['source']['compiled'], root, glb_path,
                              export_mode='static_snapshot',
                              source_snapshot=captured['source']['authored'],
                              require_material_fidelity=True)
        if glb_path.stat().st_size > 1048576:
            raise ValueError('Ink preview GLB exceeds its pinned 1 MB consumer budget')
        input_hash = file_sha256(glb_path)
        worker = Path(__file__).with_name('ink_observation_worker.cjs')
        worker_hash = file_sha256(worker)
        request = {'input_glb': str(glb_path), 'output_dir': str(directory), 'settings': settings}
        atomic_json(directory / 'request.json', request)
        completed = subprocess.run([compiler['node'], '--max-old-space-size=768', str(worker)],
                                   input=json.dumps(request, allow_nan=False), text=True,
                                   capture_output=True, timeout=120, check=False)
        if completed.returncode:
            raise ValueError('Ink observation consumer failed: ' + completed.stderr[-3000:])
        try:
            consumer = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError('Ink observation returned an invalid consumer receipt') from exc
        if (consumer.get('schema') != 'imaginery.ink-observation-worker.v051'
                or consumer.get('status') != 'completed' or consumer.get('settings') != settings
                or consumer.get('input', {}).get('sha256') != input_hash
                or file_sha256(glb_path) != input_hash or file_sha256(worker) != worker_hash):
            raise ValueError('Ink observation input or consumer implementation changed')
        dependencies = consumer.get('implementation', {}).get('files')
        if (not isinstance(dependencies, list) or not dependencies or
                not any(item.get('path') == str(worker.resolve()) and item.get('sha256') == worker_hash
                        for item in dependencies if isinstance(item, dict))):
            raise ValueError('Ink observation requires an actual worker dependency identity')
        image = _artifact(directory, consumer.get('output'), 'preview.png')
        asset = _artifact(directory, consumer.get('portable_asset'), 'portable-asset.json')
        with Image.open(image['path']) as decoded:
            decoded.load()
            if decoded.format != 'PNG' or decoded.size != (settings['width'], settings['height']):
                raise ValueError('Ink observation has unexpected decoded image dimensions')
        if (image.get('width'), image.get('height')) != (settings['width'], settings['height']):
            raise ValueError('Ink receipt dimensions differ from its decoded PNG')
        for record in compiler['files']:
            if not Path(record['file']).is_file() or file_sha256(record['file']) != record['sha256']:
                raise RevisionConflict('Ink dependency changed during observation')
        for record in dependencies:
            path = Path(record['path'])
            if not path.is_file() or file_sha256(path) != record['sha256']:
                raise RevisionConflict('Ink loaded implementation changed during observation')
        verify_retained(authored['manifest_path'])
        verify_retained(captured['manifest_path'])
        service.store.refresh()
        current = service.store.snapshot()
        if current != source or source_basis(current, root) != basis:
            raise RevisionConflict('Ink source changed during observation; output is retained as stale evidence')
        result = {
            'schema': 'imaginery.ink-observation.v1', 'status': 'completed',
            'observation_id': identity, 'source_revision': source['revision'],
            'source_basis': basis, 'entity_id': entity_id,
            'part_ids': [p.get('id') for p in source_parts],
            'source_parts': copy.deepcopy(source_parts),
            'compiled_parts': copy.deepcopy(parts),
            'source_manifest': authored['manifest_path'],
            'compiled_manifest': captured['manifest_path'],
            'glb': {'path': str(glb_path), 'sha256': input_hash, 'bytes': glb_path.stat().st_size},
            'image': image, 'portable_asset': asset,
            'export_report': exported, 'consumer': consumer,
            'consumer_compiler': compiler, 'worker_sha256': worker_hash,
            'settings': settings, 'source_unchanged': True,
            'elapsed_seconds': time.monotonic() - started,
            'receipt_path': str(directory / 'receipt.json'),
            'scope': 'Read-only selected rigid source observation; Ink preview losses are measured by its consumer. Native visual review and phase acceptance remain separate.',
        }
        atomic_json(directory / 'receipt.json', result)
        return result
    except Exception as exc:
        atomic_json(directory / 'failure.json', {'schema': 'imaginery.ink-observation-failure.v1',
            'observation_id': identity, 'source_basis': basis, 'source_revision': source['revision'],
            'entity_id': entity_id, 'part_id': part_id, 'settings': settings,
            'error_type': type(exc).__name__, 'error': str(exc),
            'elapsed_seconds': time.monotonic() - started, 'accepted': False})
        raise

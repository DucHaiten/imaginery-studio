"""Immutable, resumable checkpoints of the actual portrait producer.

The authoring session owns publication and its mutable head.  This module writes
only immutable dependency/checkpoint artifacts and returns source proposals.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import time
import uuid

import numpy as np

from .store import atomic_json, digest

STAGES = ('observations', 'fit', 'surfaces', 'contacts', 'detail', 'appearance')
_IMPLEMENTATION_FILES = (
    'portrait_progress.py', 'reconstruction_portrait.py', 'reconstruction.py',
    'reconstruction_surface.py', 'reconstruction_images.py', 'portrait_body_contact.py',
    'portrait_detail.py', 'portrait_observations.py', 'reconstruction_appearance.py',
    'reference.py', 'meshes.py', 'assets.py',
)


class PortraitProgressError(ValueError):
    def __init__(self, message, *, progress_id=None, checkpoint_id=None, stage=None, failure_path=None):
        super().__init__(message)
        self.progress_id = progress_id
        self.checkpoint_id = checkpoint_id
        self.stage = stage
        self.failure_path = failure_path


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _implementation():
    return {name: _sha(Path(__file__).with_name(name)) for name in _IMPLEMENTATION_FILES}


def _folder(root, progress_id):
    if not isinstance(progress_id, str) or re.fullmatch(r'[0-9a-f]{32}', progress_id) is None:
        raise ValueError('Invalid portrait progress ID')
    return Path(root) / 'history' / 'portrait_progress' / progress_id


def _local(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Portrait checkpoint dependency escaped the project')
    return path


def _array_identity(value):
    array = np.asarray(value)
    return {'dtype': array.dtype.str, 'shape': list(array.shape),
            'sha256': hashlib.sha256(array.tobytes(order='C')).hexdigest()}


def _encode(value, arrays):
    # Every mapping is tagged, so a user key cannot impersonate an array marker.
    if isinstance(value, np.ndarray):
        if value.dtype.hasobject:
            raise ValueError('Portrait checkpoints cannot contain object arrays')
        key = 'a' + str(len(arrays))
        arrays[key] = np.array(value, copy=True, order='C')
        return {'array': key}
    if isinstance(value, np.generic):
        return _encode(value.item(), arrays)
    if isinstance(value, dict):
        return {'mapping': [[_encode(k, arrays), _encode(v, arrays)] for k, v in value.items()]}
    if isinstance(value, (list, tuple)):
        return [_encode(v, arrays) for v in value]
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ValueError('Unsupported portrait checkpoint value: ' + type(value).__name__)


def _decode(value, arrays):
    if isinstance(value, list):
        return [_decode(v, arrays) for v in value]
    if isinstance(value, dict):
        if set(value) == {'array'}:
            return arrays[value['array']].copy()
        if set(value) == {'mapping'}:
            return {_decode(k, arrays): _decode(v, arrays) for k, v in value['mapping']}
        raise ValueError('Invalid portrait checkpoint encoding')
    return value


def _topology(vertices, faces):
    return digest({'vertex_count': len(vertices), 'faces': _array_identity(np.asarray(faces, np.int64))})


def _freeze_inputs(args, root, folder):
    from .reference import _resolve, _array
    frozen = copy.deepcopy(args)
    assets = []
    records = []
    inputs = folder / 'inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    for index, item in enumerate(args['images']):
        record = {'path': item} if isinstance(item, str) else copy.deepcopy(item)
        image_id = record.get('id', 'view_' + str(index))
        if not isinstance(image_id, str) or not image_id or '/' in image_id or '\\' in image_id:
            raise ValueError('Portrait view IDs must be nonempty local labels')
        for field in ('path', 'mask'):
            if field not in record:
                continue
            original = record[field]
            if field == 'mask' and not isinstance(original, (str, dict)):
                array = np.asarray(_array(original, root))
                target = inputs / ('mask-' + str(index) + '-' + digest(_array_identity(array))[:24] + '.npy')
                if not target.exists():
                    np.save(target, array, allow_pickle=False)
                provenance = 'supplied_array'
            else:
                source = _resolve(original['path'] if isinstance(original, dict) else original, root)
                expected = original.get('sha256') if isinstance(original, dict) else None
                actual = _sha(source)
                if expected is not None and actual != expected:
                    raise ValueError('Portrait input bytes differ from their supplied hash')
                target = inputs / (str(index) + '-' + field + '-' + actual[:24] + source.suffix.lower())
                if not target.exists():
                    shutil.copyfile(source, target)
                if _sha(target) != actual:
                    raise ValueError('Frozen portrait input copy differs from its source')
                provenance = str(source)
            relative = str(target.relative_to(root))
            asset = {'path': relative, 'sha256': _sha(target), 'kind': field,
                     'view_id': record.get('id', 'view_' + str(index)), 'original_location': provenance}
            assets.append(asset)
            record[field] = relative
        records.append(record)
    if not records:
        raise ValueError('Portrait progress needs source images')
    frozen['images'] = records
    return frozen, assets


def _check_dependencies(state, root):
    from .reconstruction_portrait import portrait_package
    if state['implementation'] != _implementation():
        raise ValueError('Portrait implementation changed since this checkpoint')
    _, manifest = portrait_package(state['args'].get('portrait_package'))
    if digest(manifest) != state['model_identity']:
        raise ValueError('Portrait model package changed since this checkpoint')
    for asset in state['input_assets'] + state.get('observation_assets', []) + state.get('geometry', []):
        path = _local(root, asset['path'])
        if not path.is_file() or _sha(path) != asset['sha256']:
            raise ValueError('Portrait checkpoint dependency is missing or changed: ' + asset['path'])


def _read(progress_id, root, checkpoint_id):
    if not isinstance(checkpoint_id, str) or re.fullmatch(r'[0-9a-f]{64}', checkpoint_id) is None:
        raise ValueError('An explicit immutable portrait checkpoint ID is required')
    folder = _folder(root, progress_id)
    envelope = json.loads((folder / 'checkpoints' / (checkpoint_id + '.json')).read_text())
    identity = {'state': envelope['state'], 'arrays': envelope['array_identities']}
    if (digest(identity) != checkpoint_id or envelope['checkpoint_id'] != checkpoint_id
            or envelope['progress_id'] != progress_id or envelope['schema'] != 'imaginery.portrait-progress/1'):
        raise ValueError('Portrait checkpoint identity changed')
    path = _local(root, envelope['arrays']['path'])
    if not path.is_file() or _sha(path) != envelope['arrays']['sha256']:
        raise ValueError('Portrait checkpoint array bytes are missing or changed')
    with np.load(path, allow_pickle=False) as data:
        if set(data.files) != set(envelope['array_identities']):
            raise ValueError('Portrait checkpoint arrays changed')
        arrays = {key: data[key].copy() for key in data.files}
    if any(_array_identity(array) != envelope['array_identities'][key] for key, array in arrays.items()):
        raise ValueError('Portrait checkpoint array identity changed')
    state = _decode(envelope['state'], arrays)
    return state


def _metadata(state, root, checkpoint_id):
    stage = state['stage']; index = STAGES.index(stage)
    return {'progress_id': state['progress_id'], 'checkpoint_id': checkpoint_id,
            'parent_checkpoint_id': state.get('parent_checkpoint_id'), 'stage': stage,
            'next_stage': STAGES[index + 1] if index + 1 < len(STAGES) else None,
            'complete': stage == 'appearance', 'status': 'complete' if stage == 'appearance' else 'paused',
            'measurements': copy.deepcopy(state.get('measurements', {})),
            'owned_entity_ids': [state['args'].get('entity_id', 'reconstructed_portrait')],
            'material_ids': copy.deepcopy(state.get('material_ids', [])),
            'geometry': copy.deepcopy(state.get('geometry', [])),
            'references': {'identity': state['reference_identity'],
                           'cameras': [{'id': v['id'], 'camera': copy.deepcopy(v['camera']),
                                        'camera_source': v.get('camera_source', 'estimated')}
                                       for v in state['context']['views']],
                           'input_assets': copy.deepcopy(state['input_assets'])},
            'checkpoint_path': str((_folder(root, state['progress_id']) / 'checkpoints' / (checkpoint_id + '.json')).relative_to(root)),
            'preview_camera': copy.deepcopy(state.get('preview_camera')),
            'visual_acceptance': 'pending_host_review', 'resume_status': 'ready',
            'geometry_precision': 'editable PLY Float32 positions; indexed topology retained'}


def _save(state, source, root):
    arrays = {}; encoded = _encode(state, arrays)
    identities = {key: _array_identity(value) for key, value in arrays.items()}
    checkpoint_id = digest({'state': encoded, 'arrays': identities})
    folder = _folder(root, state['progress_id']) / 'checkpoints'
    folder.mkdir(parents=True, exist_ok=True)
    array_path = folder / (checkpoint_id + '.npz')
    manifest_path = folder / (checkpoint_id + '.json')
    if not array_path.exists():
        from .file_io import atomic_output
        with atomic_output(array_path) as temporary:
            with temporary.open('wb') as stream:
                np.savez_compressed(stream, **arrays)
    envelope = {'schema': 'imaginery.portrait-progress/1', 'progress_id': state['progress_id'],
                'checkpoint_id': checkpoint_id, 'state': encoded, 'array_identities': identities,
                'arrays': {'path': str(array_path.relative_to(root)), 'sha256': _sha(array_path)}}
    if manifest_path.exists():
        _read(state['progress_id'], root, checkpoint_id)
    else:
        atomic_json(manifest_path, envelope)
        _read(state['progress_id'], root, checkpoint_id)
    proposal = copy.deepcopy(source)
    for entity in proposal.get('entities', []):
        if entity['id'] in {g['entity_id'] for g in state.get('geometry', [])}:
            entity['geometry'].setdefault('authoring', {})['portrait_progress'] = {
                'progress_id': state['progress_id'], 'checkpoint_id': checkpoint_id, 'stage': state['stage']}
    return {'source': proposal, 'result': _metadata(state, root, checkpoint_id)}


def inspect(progress_id, root, *, checkpoint_id=None):
    root = Path(root).resolve()
    state = _read(progress_id, root, checkpoint_id)
    result = _metadata(state, root, checkpoint_id)
    try:
        _check_dependencies(state, root)
        result['resume_status'] = 'ready'
    except (ValueError, OSError) as exc:
        result['resume_status'] = 'stale'; result['resume_error'] = str(exc)
    return result


def _stage_parts(state):
    context = state['context']
    if state['stage'] == 'fit':
        return {'anatomy': {'vertices': context['coarse_fitted'], 'faces': context['anatomy']['faces'],
                           'original_vertices': np.arange(len(context['coarse_fitted'])),
                           'method': 'current fitted anatomical control cage'}}
    if state['stage'] in ('surfaces', 'contacts'):
        return context['surface']['parts']
    if state['stage'] == 'detail':
        return context['output_parts']
    return {}


def _publish_geometry(state, source, root):
    from .assets import _read_mesh_source
    from .meshes import write_ply
    from .geometry_v050 import _normals
    from .reference import _persist_array
    proposal = copy.deepcopy(source); parts = _stage_parts(state)
    if not parts:
        return proposal
    entity_id = state['args'].get('entity_id', 'reconstructed_portrait')
    existing = next((e for e in proposal['entities'] if e['id'] == entity_id), None)
    previously_owned = {g['entity_id'] for g in state.get('geometry', [])}
    if existing and entity_id not in previously_owned and not state['args'].get('replace', False):
        raise ValueError('Portrait progress target entity already exists; select another ID or explicit replace')
    material_id = entity_id + '_progress_' + state['progress_id'][:8]
    if material_id not in proposal['materials']:
        proposal['materials'][material_id] = {**copy.deepcopy(proposal['materials'].get('default', {})),
                                             'id': material_id, 'name': 'Editable portrait geometry',
                                             'base_color': [.58, .60, .63], 'textures': {}, 'fields': {}}
    elif material_id not in state.get('material_ids', []):
        raise ValueError('Portrait preview material ID is owned by another source item')
    authored_bindings = {p['id']: p.get('material') for p in existing.get('geometry', {}).get('parts', [])} if existing else {}
    geometry = []; published = []
    for name, part in parts.items():
        vertices = np.asarray(part['vertices']); faces = np.asarray(part['faces'], np.int64)
        normals = _normals(vertices, faces)
        identity = digest({'vertices': _array_identity(vertices), 'faces': _array_identity(faces),
                           'uv': _array_identity(part['uv']) if part.get('uv') is not None else None})
        path = root / 'geometry' / 'portrait_progress' / (identity + '.ply')
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_ply(path, vertices, faces,
                      normals=normals if np.all(np.linalg.norm(normals, axis=1) > 0) else None,
                      uv=part.get('uv'))
        else:
            saved_vertices, saved_faces, _, saved_uv = _read_mesh_source(path)
            if (not np.array_equal(saved_vertices, vertices.astype(np.float32))
                    or not np.array_equal(saved_faces, faces)
                    or (part.get('uv') is not None and not np.array_equal(saved_uv, np.asarray(part['uv'], np.float32)))):
                raise ValueError('Immutable portrait geometry artifact has different contents')
        relative = str(path.relative_to(root))
        bound_material = authored_bindings.get(name, material_id)
        if bound_material not in proposal['materials']:
            raise ValueError('An authored portrait part material is missing')
        geometry.append({'entity_id': entity_id, 'part_id': name, 'path': relative, 'sha256': _sha(path),
                         'vertices': len(vertices), 'triangles': len(faces), 'topology_sha256': _topology(vertices, faces),
                         'material_id': bound_material})
        published.append({'id': name, 'name': name, 'path': relative, 'material': bound_material,
                          'artifact_sha256': _sha(path)})
    anatomy = state['context']['anatomy'] if state['stage'] == 'fit' else state['context']['surface']['anatomy']
    anchors = np.asarray(anatomy['landmark_vertices'])
    entity = {'id': entity_id, 'name': 'Editable portrait', 'kind': 'mesh', 'visible': True,
              'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
              'material': material_id, 'params': {}, 'tags': ['portrait', 'editable_checkpoint'],
              'geometry': {'parts': published, 'render_parts': True,
                           'authoring': {'type': 'portrait_progress',
                                         'semantic_landmarks': {'face_' + str(i): {'part_id': 'anatomy', 'vertex': int(v)} for i, v in enumerate(anchors)}}}}
    if existing:
        for key, value in existing.items():
            if key not in {'id', 'kind', 'geometry', 'params', 'position', 'rotation', 'scale', 'parent'}:
                entity[key] = copy.deepcopy(value)
    proposal['entities'] = [e for e in proposal['entities'] if e['id'] != entity_id] + [entity]
    views = copy.deepcopy(state['context']['views'])
    for view in views:
        view['mask'] = _persist_array(view['mask'], root, view['id'] + '-progress-mask')
        for point in view.get('landmarks', []):
            point['entity_id'] = entity_id; point['part_id'] = 'anatomy'
    proposal['reference_pipeline'] = {'schema': 'imaginery.reference.v1', 'targets': [entity_id], 'views': views,
                                     'criteria': copy.deepcopy(state['args'].get('criteria', {})),
                                     'fit_options': {}, 'assumptions': [{'stage': state['stage'], 'visual_acceptance': 'pending_host_review'}]}
    state['published_reference_identity'] = digest(proposal['reference_pipeline'])
    target = np.asarray(parts['anatomy']['vertices']).mean(0)
    if state.get('preview_camera') is None:
        state['preview_camera'] = {**state['preview_base'], 'position': [float(target[0]), float(target[1] - .85), float(target[2] + .015)],
                                   'target': target.tolist(), 'fov': 28, 'near_clip': .001, 'focus_distance': .85}
    if not previously_owned and state['args'].get('set_camera', True):
        proposal['camera'] = copy.deepcopy(state['preview_camera'])
    state['geometry'] = geometry; state['material_ids'] = [material_id]
    state['published_materials'] = {mid: copy.deepcopy(proposal['materials'][mid]) for mid in {g['material_id'] for g in geometry}}
    return proposal


def _consume_geometry(state, source, root):
    from .assets import _read_mesh_source
    from .geometry_v050 import _normals
    from .meshes import validate_mesh_arrays
    from .physics import scene_transforms
    parts = _stage_parts(state); observations = []
    if (state.get('published_reference_identity') is not None
            and digest(source.get('reference_pipeline')) != state['published_reference_identity']):
        raise ValueError('Portrait reference observations changed; a new input checkpoint is required')
    edited_materials = set(state.get('authored_material_ids', []))
    for mid, previous in state.get('published_materials', {}).items():
        if mid in source['materials'] and source['materials'][mid] != previous:
            edited_materials.add(mid)
    state['authored_material_ids'] = sorted(edited_materials)
    matrices = scene_transforms(source)[0]
    for record in state.get('geometry', []):
        entity = next((e for e in source['entities'] if e['id'] == record['entity_id']), None)
        if entity is None:
            raise ValueError('Editable portrait entity is missing from the current source')
        if entity.get('kind') != 'mesh' or entity.get('params'):
            raise ValueError('Portrait progress consumes explicit editable mesh parts, not deferred primitive/source-mesh parameters')
        source_parts = entity.get('geometry', {}).get('parts', [])
        if {p['id'] for p in source_parts} != set(parts):
            raise ValueError('Editable portrait part ownership or topology changed')
        source_part = next(p for p in source_parts if p['id'] == record['part_id'])
        if source_part.get('material') != record.get('material_id'):
            state.setdefault('authored_part_materials', {})[record['part_id']] = source_part.get('material')
        path = _local(root, source_part['path'])
        actual_hash = _sha(path)
        if source_part.get('artifact_sha256', actual_hash) != actual_hash:
            raise ValueError('Editable portrait part bytes differ from the source receipt')
        vertices, faces, _, uv = _read_mesh_source(path)
        if _topology(vertices, faces) != record['topology_sha256']:
            raise ValueError('Portrait edits must retain vertex and triangle correspondence')
        matrix = matrices[record['entity_id']]
        transformed = not np.allclose(matrix, np.eye(4), rtol=0, atol=.000000000001)
        if transformed and any(e.get('parent') == record['entity_id'] for e in source['entities']):
            raise ValueError('Baking an edited portrait transform requires independent ownership of its child entities')
        vertices = np.asarray(vertices) @ matrix[:3, :3].T + matrix[:3, 3]
        validate_mesh_arrays(vertices, faces)
        original = parts[record['part_id']]
        old_positions = np.asarray(original['vertices'])
        changed = np.linalg.norm(vertices - old_positions, axis=1)
        original['vertices'] = vertices
        original['normals'] = _normals(vertices, np.asarray(faces))
        if original.get('uv') is not None and uv is not None:
            original['uv'] = np.asarray(uv)
        observations.append({'entity_id': record['entity_id'], 'part_id': record['part_id'],
                             'path': source_part['path'], 'sha256': actual_hash,
                             'topology_sha256': record['topology_sha256'],
                             'max_input_change_m': float(changed.max()) if len(changed) else 0.,
                             'baked_world_transform': matrix.tolist() if transformed else None,
                             'transform_policy': 'consume world positions and emit identity transform',
                             'consumed_positions_sha256': _array_identity(vertices)['sha256']})
    if state['stage'] == 'fit':
        state['context']['coarse_fitted'] = parts['anatomy']['vertices']
        if any(row['sha256'] != old['sha256'] or row['baked_world_transform'] is not None
               for row, old in zip(observations, state.get('geometry', []))):
            state['context']['fit']['post_fit_authoring'] = {
                'consumed_geometry': copy.deepcopy(observations),
                'solver_measurements_scope': 'historical fit before authored edits; final reference evaluation uses current geometry'}
    elif parts:
        # Canonical anatomy is retained separately. Current positions drive the
        # frame/landmark computations of downstream detail and appearance.
        body = parts['anatomy']; fitted = state['context']['surface']['fitted'].copy()
        indices = np.asarray(body.get('original_vertices', np.arange(len(body['vertices']))), int)
        valid = (indices >= 0) & (indices < len(fitted))
        fitted[indices[valid]] = np.asarray(body['vertices'])[valid]
        state['context']['surface']['fitted'] = fitted
        for name, part in parts.items():
            if name in state['context']['surface']['parts']:
                state['context']['surface']['parts'][name] = part
    return observations


def begin(args, source, root):
    from .reconstruction_portrait import prepare_portrait_observations, portrait_package
    root = Path(root).resolve(); progress_id = uuid.uuid4().hex
    folder = _folder(root, progress_id)
    frozen, assets = _freeze_inputs(args, root, folder)
    _, manifest = portrait_package(frozen.get('portrait_package'))
    context = prepare_portrait_observations(frozen, root, folder / 'observations')
    observations = []
    for view in context['views']:
        observations.extend(copy.deepcopy(v) for v in view.values() if isinstance(v, dict) and 'path' in v and 'sha256' in v)
    reference_identity = digest({'inputs': [{k: v for k, v in a.items() if k != 'original_location'} for a in assets],
                                 'views': [{'id': v['id'], 'role': v['role'], 'camera': v['camera']} for v in context['views']]})
    state = {'progress_id': progress_id, 'stage': 'observations', 'parent_checkpoint_id': None,
             'args': frozen, 'context': context, 'input_assets': assets, 'observation_assets': observations,
             'reference_identity': reference_identity, 'model_identity': digest(manifest),
             'implementation': _implementation(), 'geometry': [], 'material_ids': [],
             'preview_base': copy.deepcopy(source['camera']), 'preview_camera': None,
             'measurements': {'observation_views': len(context['views']), 'source_pixels_retained': True}}
    return _save(state, source, root)


def advance(progress_id, source, root, *, expected_checkpoint=None):
    from .reconstruction_portrait import (fit_portrait_observations, prepare_portrait_surfaces,
        finish_portrait_contacts, build_portrait_detail_stage, complete_portrait_appearance)
    root = Path(root).resolve()
    state = _read(progress_id, root, expected_checkpoint)
    _check_dependencies(state, root)
    if state['stage'] == 'appearance':
        raise ValueError('Portrait producer is already complete')
    previous_stage = state['stage']; next_stage = STAGES[STAGES.index(previous_stage) + 1]
    started = time.perf_counter()
    consumed = _consume_geometry(state, source, root)
    context = state['context']; args = state['args']
    try:
        if next_stage == 'fit':
            context = fit_portrait_observations(context, args)
        elif next_stage == 'surfaces':
            context['surface'] = prepare_portrait_surfaces(context['anatomy'], context['coarse_fitted'], context['views'], context['categories'], options=args)
        elif next_stage == 'contacts':
            context['surface'] = finish_portrait_contacts(context['surface'])
        elif next_stage == 'detail':
            context = build_portrait_detail_stage(context, args, root)
        elif next_stage == 'appearance':
            final_source = copy.deepcopy(source)
            entity_id = args.get('entity_id', 'reconstructed_portrait')
            authored = next(e for e in source['entities'] if e['id'] == entity_id)
            overrides = {'entity': {k: copy.deepcopy(v) for k, v in authored.items()
                                    if k not in {'id', 'kind', 'geometry', 'params', 'position', 'rotation', 'scale', 'parent'}},
                         'part_materials': {p['id']: p.get('material') for p in authored['geometry']['parts']
                                            if p['id'] in state.get('authored_part_materials', {})
                                            or p.get('material') in state.get('authored_material_ids', [])}}
            response = complete_portrait_appearance(context, {**args, 'replace': True, 'set_camera': False}, final_source, root,
                                                    authoring_overrides=overrides)
            source = response['source']
            state['final_result'] = response['result']
        context['timing']['progress_' + next_stage] = time.perf_counter() - started
        state['context'] = context; state['stage'] = next_stage; state['parent_checkpoint_id'] = expected_checkpoint
        state['measurements'] = {'consumed_geometry': consumed, 'elapsed_seconds': time.perf_counter() - started,
                                 'same_reference_identity': state['reference_identity'], 'visual_acceptance': 'pending_host_review'}
        if next_stage == 'fit':
            state['measurements']['fit'] = {k: v for k, v in context['fit'].items() if k not in ('vertices', 'faces')}
        if next_stage in ('surfaces', 'contacts'):
            state['measurements']['face_envelope'] = copy.deepcopy(context['surface']['face_envelope_receipt'])
        if next_stage == 'detail':
            state['measurements']['detail'] = copy.deepcopy(context['detail']['report'])
        if next_stage != 'appearance':
            source = _publish_geometry(state, source, root)
        else:
            from .assets import _read_mesh_source
            entity_id = args.get('entity_id', 'reconstructed_portrait')
            entity = next(e for e in source['entities'] if e['id'] == entity_id)
            state['geometry'] = []
            for part in entity['geometry']['parts']:
                path = _local(root, part['path']); vertices, faces, _, _ = _read_mesh_source(path)
                state['geometry'].append({'entity_id': entity_id, 'part_id': part['id'], 'path': part['path'], 'sha256': _sha(path),
                                          'vertices': len(vertices), 'triangles': len(faces), 'topology_sha256': _topology(vertices, faces)})
            state['material_ids'] = sorted({p['material'] for p in entity['geometry']['parts']})
            state['measurements']['final_evaluation'] = copy.deepcopy(response['result']['evaluation'])
        return _save(state, source, root)
    except Exception as exc:
        failure = {'progress_id': progress_id, 'checkpoint_id': expected_checkpoint, 'attempted_stage': next_stage,
                   'error_type': type(exc).__name__, 'error': str(exc), 'consumed_geometry': consumed,
                   'elapsed_seconds': time.perf_counter() - started, 'checkpoint_and_source_advanced': False}
        path = _folder(root, progress_id) / 'failures' / (digest(failure) + '.json')
        atomic_json(path, failure)
        raise PortraitProgressError('Portrait ' + next_stage + ' is blocked: ' + str(exc), progress_id=progress_id,
                                    checkpoint_id=expected_checkpoint, stage=next_stage,
                                    failure_path=str(path.relative_to(root))) from exc

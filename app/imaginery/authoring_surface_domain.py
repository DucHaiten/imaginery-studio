"""Owned metric material coordinates and shared renderer/export compilation.

The authored PLY keeps its presentation UV and edit history. A native material
consumer uses a content-addressed derivative with the same positions, normals
and triangles and the retained surface coordinates as its material UV.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re

from .authoring_geometry import AuthoringMeshError, _owner_check
from .authoring_uv import retained_surface, _stable_input
from .meshes import active_geometry_parts


def _mesh_ref(arrays):
    return {'path': arrays['path'], 'sha256': arrays['sha256'], 'immutable': True}


def _surface_owner_check(source, entity, root):
    """The admitted material domain belongs to an editable rigid source mesh."""
    _owner_check(source, entity)
    info = entity.get('params', {}).get('import', {})
    if info.get('skin') is not None or info.get('morph_targets', 0):
        raise AuthoringMeshError('Imported deformation owns this surface; bind an explicit rigid mesh source')
    # An otherwise rigid primitive can share an imported asset with a skin,
    # morph or animation. Source-mode export preserves that entire asset, so
    # looking only at this primitive's flags would silently restore old UVs.
    geometry = entity.get('geometry', {})
    records = {part['import_record'] for part in [geometry, *active_geometry_parts(entity)]
               if part.get('import_record')}
    root = Path(root).resolve()
    for name in records:
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise AuthoringMeshError('Imported surface record is outside or missing from the project')
        record = json.loads(path.read_text())
        metadata = record.get('metadata', {}) if isinstance(record, dict) else {}
        retained = metadata.get('source_path')
        if not isinstance(retained, str):
            raise AuthoringMeshError('Imported surface record has no retained source')
        source_path = (root / retained).resolve()
        if not source_path.is_relative_to(root) or not source_path.is_file():
            raise AuthoringMeshError('Imported surface source is outside or missing from the project')
        if source_path.suffix.lower() not in {'.gltf', '.glb'}:
            continue
        if source_path.suffix.lower() == '.gltf':
            document = json.loads(source_path.read_text())
        else:
            from .assets import _read_gltf
            document, _, _ = _read_gltf(source_path)
        if (document.get('skins') or document.get('animations') or
                any(primitive.get('targets') for mesh in document.get('meshes', [])
                    for primitive in mesh.get('primitives', []))):
            raise AuthoringMeshError('Imported deformation owns this surface; bind an explicit rigid mesh source')


def apply_surface_domains(source, root, requests):
    """Bind declared metric UVs without changing a source mesh or material."""
    from .surface_domain import prepare_surface_domain_binding, persist_surface_domain, measure_surface_domain
    if not isinstance(requests, list) or not requests:
        raise AuthoringMeshError('surface_domains must be a nonempty list')
    proposal = copy.deepcopy(source)
    groups, seen = [], set()
    allowed = {'entity_id', 'part_id', 'expected_mesh_sha256', 'uv_units', 'metre_scale'}
    required = allowed - {'part_id'}
    for request in requests:
        if not isinstance(request, dict) or set(request) - allowed or not required <= set(request):
            raise AuthoringMeshError('Surface binding requires entity_id, expected_mesh_sha256, uv_units and metre_scale')
        expected = request['expected_mesh_sha256']
        if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
            raise AuthoringMeshError('Surface binding requires a SHA256 mesh identity')
        entity, part, original = retained_surface(proposal, root, request['entity_id'], request.get('part_id'), expected)
        _surface_owner_check(proposal, entity, root)
        key = (entity['id'], part.get('id'))
        if key in seen:
            raise AuthoringMeshError('Select a part only once per surface binding transaction')
        if part.get('surface_domain') is not None:
            raise AuthoringMeshError('Part already has a retained surface domain')
        seen.add(key)
        document = prepare_surface_domain_binding(root, _mesh_ref(original), entity_id=entity['id'],
            part_id=part.get('id'), uv_units=request['uv_units'], metre_scale=request['metre_scale'])
        groups.append((entity, part, original, document))
    # All targets, units and source charts are validated before creating files.
    for _, _, original, _ in groups:
        _stable_input(root, original)
    measurements = []
    for entity, part, original, document in groups:
        reference = persist_surface_domain(root, document)
        part['surface_domain'] = reference
        measurement = measure_surface_domain(root, reference, _mesh_ref(original),
            entity_id=entity['id'], part_id=part.get('id'))
        measurements.append({'operation': 'bind_surface_domain', 'entity_id': entity['id'],
            'part_id': part.get('id'), 'source_mesh': _mesh_ref(original),
            'surface_domain': copy.deepcopy(reference), 'geometry_unchanged': True,
            'presentation_uv_unchanged': True, 'measurement': measurement,
            'scope': 'Retained metric material coordinates; visual quality requires the actual consumer'})
    return {'source': proposal, 'measurements': measurements}


def compile_surface_domains(snapshot, source, root):
    """Use the same material-coordinate derivatives in rendering and GLB export.

    Inline source-mesh compilation replaces geometry metadata. The retained
    binding is therefore resolved from the authored source, then validated
    against the current compiled mesh. Unsupported geometry owners are never
    silently given an outdated domain.
    """
    from .authoring_geometry import _read
    from .surface_domain import material_consumer_mesh
    compiled = {entity['id']: entity for entity in snapshot.get('entities', [])}
    reports = []
    for authored in source.get('entities', []):
        original_parts = active_geometry_parts(authored)
        bound = [part for part in original_parts if part.get('surface_domain') is not None]
        if not bound:
            continue
        from .actor_surface import native_owner, compile_surface
        if native_owner(source, authored['id']) is not None:
            reports.extend(compile_surface(snapshot, source, root, authored['id']))
            continue
        _surface_owner_check(source, authored, root)
        if authored.get('kind') != 'mesh' or authored['id'] not in compiled:
            raise AuthoringMeshError('Surface domain requires its retained mesh owner')
        entity = compiled[authored['id']]
        parts = active_geometry_parts(entity)
        for original_part in bound:
            if len(original_parts) == len(parts) == 1:
                part = parts[0]
            else:
                matches = [part for part in parts if part.get('id') == original_part.get('id')]
                if original_part.get('id') is None or len(matches) != 1:
                    raise AuthoringMeshError('Compiled surface domain lost its stable part identity')
                part = matches[0]
            original = _read(part, root)
            outcome = material_consumer_mesh(root, original_part['surface_domain'], _mesh_ref(original),
                entity_id=authored['id'], part_id=original_part.get('id'))
            consumer = _read(outcome, root)
            for name in ('binary_path', 'glb_path', 'manifest_path', 'artifact_hashes', 'manifest_payload_sha256'):
                part.pop(name, None)
            part.update(path=consumer['path'], artifact_sha256=consumer['sha256'], format='ply',
                vertices=len(consumer['vertices']), triangles=len(consumer['faces']),
                bounds=consumer['report']['bounds'], mesh_validation=consumer['report'],
                surface_domain=copy.deepcopy(original_part['surface_domain']), uv_units='m')
            if original_part.get('id') is not None:
                part['id'] = original_part['id']
            if 'sha256' in part:
                part['sha256'] = consumer['sha256']
            reports.append({'entity_id': authored['id'], 'part_id': original_part.get('id'),
                'type': 'surface_domain', 'status': 'pass', 'consumer': copy.deepcopy(outcome)})
        if parts != [entity['geometry']]:
            for name in ('path', 'binary_path', 'glb_path', 'manifest_path', 'artifact_sha256',
                         'artifact_hashes', 'manifest_payload_sha256'):
                entity['geometry'].pop(name, None)
    return reports

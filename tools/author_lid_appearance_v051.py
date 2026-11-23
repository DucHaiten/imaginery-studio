"""Produce ordinary authoring edits for the declared rectangular lid atlas.

build_edits writes only new immutable input artifacts. The caller applies the
returned patches and material_coordinates through its own AuthoringSession.
The command-line entry point demonstrates that path on a fresh source capture.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from PIL import Image

from imaginery.appearance_makehuman import makehuman_coordinates
from imaginery.appearance_texture import extend_periocular_texture
from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, effective_material_id
from imaginery.provenance import freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Retain the earlier artifact and select a new path: '+str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n')


def ref(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha(path), 'immutable': True}


def build_edits(source, root, output, actor_id='face-actor'):
    """Return public authoring.edit payload fields; do not mutate source."""
    root, output = Path(root).resolve(), Path(output).resolve()
    output.relative_to(root)
    before = copy.deepcopy(source)
    actor = source['actors'][actor_id]
    entity = next(item for item in source['entities'] if item['id'] == actor['entity_id'])
    identifiers = [lid['part_id'] for eye in actor['ocular_region']['eyes'] for lid in eye['lids']]
    parts = {part['id']: part for part in active_geometry_parts(entity)}
    material_ids = {effective_material_id(entity, parts[identifier]) for identifier in identifiers}
    if len(material_ids) != 1:
        raise ValueError('This lid atlas producer requires the retained shared lid skin material')
    material_id = material_ids.pop()
    image_ref = entity['params']['appearance_source']['inputs']['skin_diffuse']
    image = (root/image_ref['path']).resolve()
    image.relative_to(root)
    if sha(image) != image_ref['sha256']:
        raise ValueError('Retained source skin diffuse changed')
    with Image.open(image) as opened:
        dimensions = list(opened.size)
    output.mkdir(parents=True, exist_ok=False)
    coordinates, adapter = makehuman_coordinates(actor, root, identifiers,
        lid_chart_layout='rectangular_v2', source_image_dimensions=dimensions)
    save(output/'coordinate-adapter.json', adapter)
    atlas_path = output/'authored-lids-v2.png'
    texture = extend_periocular_texture(image, image_ref['sha256'], adapter, atlas_path)
    save(output/'texture-receipt.json', texture)
    references = {'source_diffuse': ref(image, root),
                  'coordinate_adapter': ref(output/'coordinate-adapter.json', root),
                  'texture_recipe': ref(output/'texture-receipt.json', root),
                  'authored_atlas': ref(atlas_path, root)}
    operations = []
    for identifier in identifiers:
        mesh = _read(parts[identifier], root)
        path = output/(identifier+'-coordinates.npz')
        np.savez_compressed(path, uv_corners=coordinates[identifier])
        operations.append({'entity_id': entity['id'], 'part_id': identifier,
                           'expected_mesh_sha256': mesh['sha256'], 'coordinate_file': ref(path, root)})
    textures = copy.deepcopy(source['materials'][material_id]['textures'])
    textures['base_color'].update(path=references['authored_atlas']['path'],
                                  sha256=references['authored_atlas']['sha256'])
    edits = {'patches': [
        {'target': 'material:'+material_id, 'patch': {'textures': textures}},
        {'target': 'entity:'+entity['id'], 'patch': {'params': {'lid_appearance_source': {
            'schema': 'imaginery.lid-appearance-inputs.v2', 'inputs': references,
            'ownership': 'Four lid material-coordinate bindings and their shared base-colour texture. Source collar pixels retained; new tissue appearance authored from supported exterior skin donors.',
            'attachment_filtering': 'Bounded sampled error recorded separately from exact source-block texels and coupled canthus/contact samples'}}}}],
        'material_coordinates': operations}
    if source != before:
        raise AssertionError('Lid appearance producer changed its input source')
    save(output/'authoring-edits.json', edits)
    return edits


def author(predecessor, destination):
    predecessor, destination = Path(predecessor).resolve(), Path(destination).resolve()
    old_path = predecessor/'project.json'
    old = json.loads(old_path.read_text())
    destination.mkdir(parents=True, exist_ok=False)
    project = destination/'project'
    retained = freeze_source(old, predecessor, project/'input')
    source = retained['source']
    save(project/'project.json', source)
    save(destination/'capture.json', {key: value for key, value in retained.items() if key != 'source'})
    save(destination/'before-source.json', source)
    save(destination/'implementation.json', {'sha256': implementation_hash(), 'producer_sha256': sha(__file__),
        'predecessor_source_sha256': sha(old_path), 'source_root': str(predecessor)})
    edits = build_edits(source, project, project/'references/lid_appearance_v2')
    actor = source['actors']['face-actor']
    entity_id = actor['entity_id']
    material_id = edits['patches'][0]['target'].split(':', 1)[1]
    service = StudioService(ProjectStore.open(project))
    try:
        session = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': [entity_id],
            'editable_material_ids': [material_id], 'action_id': 'lid-appearance-v2-owner', 'base_revision': source['revision']})
        request = {'session_id': session['session_id'], 'expected_checkpoint': session['checkpoint_id'],
                   'base_revision': session['base_revision'], 'action_id': 'rectangular-lid-atlas', **edits}
        save(destination/'authoring-request.json', request)
        started = time.monotonic()
        result = service.call('authoring.edit', request)
        save(destination/'authoring-result.json', {'elapsed_seconds': time.monotonic()-started, **result})
        after = service.store.snapshot()
        comparison = copy.deepcopy(after)
        current_entity = next(item for item in comparison['entities'] if item['id'] == entity_id)
        original_entity = next(item for item in source['entities'] if item['id'] == entity_id)
        current_entity['params'].pop('lid_appearance_source')
        original_parts = {part['id']: part for part in active_geometry_parts(original_entity)}
        identifiers = {row['part_id'] for row in edits['material_coordinates']}
        for part in active_geometry_parts(current_entity):
            if part['id'] in identifiers:
                part['material_coordinates'] = copy.deepcopy(original_parts[part['id']]['material_coordinates'])
        comparison['materials'][material_id] = copy.deepcopy(source['materials'][material_id])
        comparison['revision'] = source['revision']
        checks = {'only_owned_fields_changed': comparison == source,
                  'entire_actor_exact': after['actors'] == source['actors'],
                  'face_performances_exact': after['face_performances'] == source['face_performances'],
                  'timeline_exact': after['timeline'] == source['timeline'],
                  'source_project_file_unchanged': sha(old_path) == json.loads((destination/'implementation.json').read_text())['predecessor_source_sha256']}
        save(destination/'source-preservation.json', {'passed': all(checks.values()), 'checks': checks,
            'owned_writes': 'Four shader-coordinate records, one same-ID lid material base-colour reference, one appearance provenance record'})
        if not all(checks.values()):
            raise AssertionError('Lid authoring changed protected source fields')
        service.call('project.save')
        return {'project': str(project), 'source_sha256': sha(project/'project.json'), 'preservation': checks}
    finally:
        service.manager.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--predecessor', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(author(args.predecessor, args.output)), flush=True)

"""Ordinary public authoring of source-owned opaque eye surface detail."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import time

import numpy as np

from imaginery.appearance_eye import makehuman_eye_appearance
from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, effective_material_id
from imaginery.provenance import freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, data):
    path = Path(path)
    if path.exists():
        raise ValueError('Keep previous eye evidence: '+str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)+'\n')


def ref(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha(path), 'immutable': True}


def build_edits(source, project, output, assets, actor_id='face-actor'):
    """Write new inputs and return public authoring.edit payload fields."""
    project, output, assets = map(lambda p: Path(p).resolve(), (project, output, assets))
    output.relative_to(project)
    original = copy.deepcopy(source)
    actor = source['actors'][actor_id]
    entity = next(item for item in source['entities'] if item['id'] == actor['entity_id'])
    parts = {part['id']: part for part in active_geometry_parts(entity)}
    eyes = actor['ocular_region']['eyes']
    sclera_ids = [eye['sphere_part_id'] for eye in eyes]
    iris_ids = [cap['part_id'] for eye in eyes for cap in eye['caps'] if cap['part_id'].endswith('-iris')]
    pupil_ids = [cap['part_id'] for eye in eyes for cap in eye['caps'] if cap['part_id'].endswith('-pupil')]
    sclera_materials = {effective_material_id(entity, parts[name]) for name in sclera_ids}
    iris_materials = {effective_material_id(entity, parts[name]) for name in iris_ids}
    pupil_materials = {effective_material_id(entity, parts[name]) for name in pupil_ids}
    if len(sclera_materials) != 1 or len(iris_materials) != 1 or (sclera_materials|iris_materials)&pupil_materials:
        raise ValueError('Eye appearance needs separate existing sclera/iris materials and protected pupil materials')
    material_ids = sorted(sclera_materials|iris_materials)
    posterior = source['materials'][next(iter(sclera_materials))]['base_color']
    output.mkdir(parents=True, exist_ok=False)
    selected = {'obj': 'assets/eyes/high-poly/high-poly.obj', 'mhclo': 'assets/eyes/high-poly/high-poly.mhclo',
                'diffuse': 'assets/eyes/materials/green_eye.png', 'material': 'assets/eyes/materials/green.mhmat',
                'license': 'LICENSE.ASSETS.md'}
    sources = {}
    for name, relative in selected.items():
        origin = assets/relative
        destination = output/'source'/origin.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, destination)
        if sha(origin) != sha(destination):
            raise ValueError('Eye source asset changed during copying')
        sources[name] = ref(destination, project)
    atlas = output/'authored-eye-atlas.png'
    coordinates, report = makehuman_eye_appearance(actor, project, sources, posterior, atlas)
    save(output/'surface-transfer.json', report)
    atlas_ref = ref(atlas, project)
    operations = []
    for identifier, uv in coordinates.items():
        path = output/(identifier+'-coordinates.npz')
        np.savez_compressed(path, uv_corners=uv)
        operations.append({'entity_id': entity['id'], 'part_id': identifier,
            'expected_mesh_sha256': _read(parts[identifier], project)['sha256'], 'coordinate_file': ref(path, project)})
    patches = []
    for material_id in material_ids:
        textures = copy.deepcopy(source['materials'][material_id].get('textures', {}))
        textures['base_color'] = {'path': atlas_ref['path'], 'sha256': atlas_ref['sha256'],
            'uv_scale': [1., 1.], 'uv_offset': [0., 0.], 'wrap': 'clamp', 'filter': 'bilinear', 'color_space': 'sRGB'}
        patches.append({'target': 'material:'+material_id, 'patch': {'base_color': [1., 1., 1.], 'textures': textures}})
    patches.append({'target': 'entity:'+entity['id'], 'patch': {'params': {'eye_appearance_source': {
        'schema': 'imaginery.eye-appearance-inputs.v1', 'inputs': {**sources,
            'atlas': atlas_ref, 'surface_transfer': ref(output/'surface-transfer.json', project)},
        'prior_sclera_linear_rgb': list(posterior),
        'scope': 'Opaque source RGB detail on existing sclera and iris; declared prior-colour posterior fill; pupil source unchanged',
        'optical_equivalence': 'No source alpha, SSS, litsphere shader or corneal optical equivalence'}}}})
    edits = {'patches': patches, 'material_coordinates': operations}
    if source != original:
        raise AssertionError('Eye appearance preparation changed source')
    save(output/'authoring-edits.json', edits)
    return edits


def author(predecessor, assets, destination):
    predecessor, assets, destination = map(lambda p: Path(p).resolve(), (predecessor, assets, destination))
    before_path = predecessor/'project.json'
    before_hash = sha(before_path)
    destination.mkdir(parents=True, exist_ok=False)
    project = destination/'project'
    frozen = freeze_source(json.loads(before_path.read_text()), predecessor, project/'input')
    source = frozen['source']
    save(project/'project.json', source)
    save(destination/'before-source.json', source)
    save(destination/'capture.json', {key: value for key, value in frozen.items() if key != 'source'})
    save(destination/'implementation.json', {'sha256': implementation_hash(), 'helper_sha256': sha(__file__),
        'predecessor_source_sha256': before_hash, 'predecessor': str(predecessor)})
    edits = build_edits(source, project, project/'references/eye_appearance', assets)
    entity_id = source['actors']['face-actor']['entity_id']
    material_ids = [row['target'].split(':',1)[1] for row in edits['patches'] if row['target'].startswith('material:')]
    service = StudioService(ProjectStore.open(project))
    try:
        state = service.call('authoring.create', {'producer':'manual', 'owned_entity_ids':[entity_id],
            'editable_material_ids':material_ids, 'action_id':'eye-surface-appearance', 'base_revision':source['revision']})
        request = {'session_id':state['session_id'], 'expected_checkpoint':state['checkpoint_id'],
                   'base_revision':state['base_revision'], 'action_id':'source-eye-texture', **edits}
        save(destination/'authoring-request.json', request)
        started = time.monotonic()
        result = service.call('authoring.edit', request)
        save(destination/'authoring-result.json', {'elapsed_seconds':time.monotonic()-started, **result})
        after = service.store.snapshot()
        comparison = copy.deepcopy(after)
        current = next(e for e in comparison['entities'] if e['id']==entity_id)
        previous = next(e for e in source['entities'] if e['id']==entity_id)
        current['params'].pop('eye_appearance_source')
        old_parts = {part['id']:part for part in active_geometry_parts(previous)}
        owned = {row['part_id'] for row in edits['material_coordinates']}
        for part in active_geometry_parts(current):
            if part['id'] in owned:
                part.pop('material_coordinates', None)
                if 'material_coordinates' in old_parts[part['id']]:
                    part['material_coordinates'] = copy.deepcopy(old_parts[part['id']]['material_coordinates'])
        for identifier in material_ids:
            comparison['materials'][identifier] = copy.deepcopy(source['materials'][identifier])
        comparison['revision'] = source['revision']
        checks = {'only_declared_fields_changed':comparison==source, 'entire_actor_exact':after['actors']==source['actors'],
                  'face_performances_exact':after['face_performances']==source['face_performances'],
                  'timeline_exact':after['timeline']==source['timeline'], 'predecessor_file_unchanged':sha(before_path)==before_hash}
        save(destination/'source-preservation.json', {'passed':all(checks.values()), 'checks':checks,
            'owned_writes':'Four sclera/iris material coordinate records, two same-ID base-colour materials, one eye appearance provenance record'})
        if not all(checks.values()):
            raise AssertionError('Eye appearance changed protected source fields')
        service.call('project.save')
        return {'project':str(project), 'source_sha256':sha(project/'project.json'), 'checks':checks}
    finally:
        service.manager.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--predecessor',type=Path,required=True)
    parser.add_argument('--assets',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(author(args.predecessor,args.assets,args.output)),flush=True)

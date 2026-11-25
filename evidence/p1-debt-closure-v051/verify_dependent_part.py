from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

import numpy as np
from pygltflib import GLTF2

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, effective_material_id
from imaginery.provenance import implementation_hash


def read_committed_case(directory):
    project = directory / 'project'
    path = project / 'history/journal.ndjson'
    commits = [json.loads(line) for line in path.read_text().splitlines()]
    before, after = (record['state'] for record in commits[-2:])

    def read_leg(scene):
        entity = next(row for row in scene['entities'] if row['id'] == 'room-table-leg-0')
        part, = active_geometry_parts(entity)
        mesh = _read(part, project)
        return {'id': part['id'], 'material': effective_material_id(entity, part),
                'face_normals': part.get('face_normals', False),
                'ply_sha256': mesh['sha256'], 'triangles': len(mesh['faces']),
                'height_m': float(np.ptp(mesh['vertices'][:, 2]))}

    return {'edited_revision': before['revision'], 'regenerated_revision': after['revision'],
            'edited_source_sha256': commits[-2]['state_hash'],
            'regenerated_source_sha256': commits[-1]['state_hash'],
            'edited_part': read_leg(before), 'regenerated_part': read_leg(after)}


def asset_identity(path):
    payload = path.read_bytes()
    return {'path': path.name, 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}


parser = ArgumentParser()
parser.add_argument('baseline', type=Path)
parser.add_argument('fixed', type=Path)
parser.add_argument('baseline_xml', type=Path)
parser.add_argument('fixed_xml', type=Path)
parser.add_argument('output', type=Path)
args = parser.parse_args()

baseline = read_committed_case(args.baseline)
fixed = read_committed_case(args.fixed)
glb = args.fixed / 'regenerated.glb'
gltf = GLTF2().load(str(glb))
primitive, = [p for mesh in gltf.meshes for p in mesh.primitives
              if (p.extras or {}).get('source_entity_id') == 'room-table-leg-0']
material = gltf.materials[primitive.material]
decoded = {'part_id': primitive.extras['source_part_id'],
           'material': material.extras['imaginery_material_id'],
           'base_color': material.pbrMetallicRoughness.baseColorFactor,
           'roughness': material.pbrMetallicRoughness.roughnessFactor,
           'normal_count': gltf.accessors[primitive.attributes.NORMAL].count}
before, after = fixed['edited_part'], fixed['regenerated_part']
failure = ET.parse(args.baseline_xml).find('.//testcase/failure')
assert failure is not None and 'room-material-wood' in failure.attrib['message']
fixed_test, = [test for test in ET.parse(args.fixed_xml).findall('.//testcase')
               if test.attrib['name'] == 'test_public_structure_rebuild_preserves_manual_part_material_and_normals']
assert not list(fixed_test)
checks = {
    'baseline_public_commit_reproduces_override_loss':
        baseline['edited_part']['material'] == 'default'
        and baseline['regenerated_part']['material'] == 'room-material-wood'
        and baseline['edited_part']['face_normals'] and not baseline['regenerated_part']['face_normals'],
    'public_commit_preserves_part_material': before['id'] == after['id'] and before['material'] == after['material'] == 'default',
    'public_commit_preserves_face_normal_policy': before['face_normals'] and after['face_normals'],
    'dependent_geometry_updated': before['ply_sha256'] != after['ply_sha256']
        and abs(after['height_m'] - before['height_m'] - .04) < .000001,
    'independent_glb_preserves_part_material_and_normals': decoded['part_id'] == after['id']
        and decoded['material'] == 'default' and abs(decoded['roughness'] - .65) < .000001
        and decoded['normal_count'] == after['triangles'] * 3,
}
assert all(checks.values()), checks
args.output.mkdir(parents=True, exist_ok=True)
published_glb = args.output / 'room-dependent-part.glb'
shutil.copyfile(glb, published_glb)
report = {'schema': 'imaginery.p1-dependent-part-material.v1',
          'implementation_hash': implementation_hash(),
          'baseline_commit': '080a92108bf659e0920e345717ab92a31d1bd36a',
          'test_case': fixed_test.attrib['name'],
          'baseline_failure': failure.attrib['message'],
          'baseline': baseline, 'fixed': fixed,
          'checks': checks, 'glb': {**asset_identity(published_glb), **decoded},
          'scope': 'Public procedural authoring edits and commit, reopened editable source, and independent public GLB decoding.'}
(args.output / 'room-dependent-part.json').write_text(json.dumps(report, indent=2) + '\n')

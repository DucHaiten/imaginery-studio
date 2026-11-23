import copy
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from imaginery import face_body_composition as face
from imaginery.actor_normal_correction import _input_identity, read
from imaginery.actor_surface import evaluate_actor
from imaginery.authoring_geometry import _read as read_mesh
from imaginery.meshes import active_geometry_parts
from imaginery.snapshot import prepare_snapshot
from imaginery.store import digest


root = Path(__file__).parent
project = root / 'project'
source = json.loads((root / 'source.json').read_text())
initial = copy.deepcopy(source)
actor = source['actors']['ribbon-actor']
binding, arrays = read(actor, project)
report = {'binding_identity': binding['identity'], 'source_input_identity': _input_identity(actor),
          'source_clock': arrays['times'].tolist(), 'samples': []}
original_read = face._read
calls = []


def counted(*args, **kwargs):
    calls.append(bool(kwargs.get('_capture_admission', False)))
    return original_read(*args, **kwargs)


face._read = counted
for seconds in (0., .173, .437, 1., 1.669, 2., 2.4):
    staged = copy.deepcopy(source)
    staged['timeline']['time'] = seconds
    actor = staged['actors']['ribbon-actor']
    calls.clear()
    rest, receipt = face.compose_actor_rest(actor, staged, project)
    count = len(calls)
    posed = evaluate_actor(actor, staged, project)
    report['samples'].append({'seconds': seconds, 'rest_sha256': digest(rest),
        'posed_sha256': digest(posed), 'body_sample_sha256': digest(receipt['body_sample']),
        'pre_skin_normal_sha256': hashlib.sha256(np.asarray(rest['normals']).tobytes()).hexdigest(),
        'posed_normal_sha256': hashlib.sha256(np.asarray(posed['normals']).tobytes()).hexdigest(),
        'compose_face_reads': count, 'compose_and_surface_face_reads': len(calls)})
calls.clear()
prepared = prepare_snapshot(source, project, time=.437)
report['prepare_face_reads'] = len(calls)
entity = next(row for row in prepared['entities'] if row['id'] == 'ribbon')
report['prepared_parts'] = []
for part in active_geometry_parts(entity):
    values = read_mesh(part, project)
    report['prepared_parts'].append({'name':part['name'], 'ply_sha256':values['sha256'],
        'arrays':{key:hashlib.sha256(np.ascontiguousarray(values[key]).tobytes()).hexdigest()
                  for key in ('vertices', 'normals', 'faces', 'uv')}})
report['source_unchanged'] = source == initial
report['implementation'] = {
    name:hashlib.sha256((Path(face.__file__).parent / name).read_bytes()).hexdigest()
    for name in ('face_body_composition.py', 'actor_normal_correction.py')}
Path(sys.argv[1]).write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({'report':sys.argv[1], 'source_unchanged':report['source_unchanged'],
    'compose_face_reads':report['samples'][0]['compose_face_reads'],
    'prepare_face_reads':report['prepare_face_reads']}))

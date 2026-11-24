"""Verify ordinary commits on captured real retained non-portrait projects."""
from pathlib import Path
import copy
import hashlib
import json
import sys

from imaginery.provenance import freeze_source, implementation_hash, file_sha256, source_basis
from imaginery.store import ProjectStore, atomic_json
from imaginery.service import StudioService

SOURCES = {
    'p1': '/home/agent/imaginery-5e2d/prerequisites/p1-fresh/portable-reopened',
    'ink': '/home/agent/imaginery-5e2d/prerequisites/ink-fresh/project',
    'cloth_surface': '/home/agent/imaginery-5e2d/prerequisites/cloth-fresh/project',
    'cloth_normals': '/workspace/library-files/imaginery-task-565b/repo/evidence/cloth-normal-v051/current/normal-final/project',
}

def stable(source):
    value = copy.deepcopy(source)
    value.pop('revision', None)
    return value

name = sys.argv[1]
original = Path(SOURCES[name])
out = Path(__file__).parent / (name + '-attempt-b')
out.mkdir(exist_ok=True)
source_path = (original.parent / 'retained-project-source.json') if name == 'p1' else original / 'project.json'
source = json.loads(source_path.read_text())
original_sha = file_sha256(source_path)
capture = freeze_source(source, original, out / 'capture')
project = out / 'project'
store = ProjectStore.create(project, name='Current source transition check')
store.execute('source.replace', {'source': capture['source']}, store.source['revision'])
service = StudioService(store)
try:
    before = store.snapshot()
    closure_before = source_basis(before, project)
    service.call('source.replace', {'source': before, 'expected_revision': before['revision']})
    same_source = store.snapshot()
    assert stable(same_source) == stable(before)
    assert same_source['revision'] == before['revision'] + 1
    target = same_source['entities'][0]
    original_name = target.get('name', target['id'])
    service.call('entity.update', {'id': target['id'], 'patch': {'name': original_name + ' retained admission'},
                                  'expected_revision': same_source['revision']})
    changed = store.snapshot()
    assert next(e for e in changed['entities'] if e['id'] == target['id'])['name'] == original_name + ' retained admission'
    service.call('undo', {'expected_revision': changed['revision']})
    restored = store.snapshot()
    assert stable(restored) == stable(before)
    assert restored['timeline'] == before['timeline']
    assert restored.get('actors', {}) == before.get('actors', {})
    closure_after = source_basis(restored, project)
    assert closure_before['assets'] == closure_after['assets']
    assert file_sha256(source_path) == original_sha
    result = {
        'schema': 'imaginery.current-retained-source-transition.v1',
        'source': name, 'implementation_hash': implementation_hash(),
        'original_project': str(original), 'original_source_path': str(source_path),
        'original_source_sha256': original_sha,
        'capture_manifest': str(capture['manifest_path']),
        'capture_manifest_sha256': file_sha256(capture['manifest_path']),
        'same_source_replace_committed_once': True, 'ordinary_entity_edit_committed': True,
        'undo_restores_all_source_except_revision': True,
        'timeline_and_actor_controls_preserved': True, 'dependency_bytes_preserved': True,
        'original_source_unchanged': True, 'revision_before': before['revision'],
        'revision_after': restored['revision'], 'passed': True,
    }
    atomic_json(out / 'result.json', result)
    print(json.dumps(result))
finally:
    service.manager.close()

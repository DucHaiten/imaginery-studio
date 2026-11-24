"""Freeze the unchanged authored source into an isolated disk-backed consumer."""
from pathlib import Path
import hashlib
import json
from imaginery.provenance import freeze_source, implementation_hash, DependencyClosure
from imaginery.store import ProjectStore

SOURCE = Path('/home/agent/imaginery-5e2d/portrait/source')
BASE = Path('/workspace/library-files/imaginery-task-5e2d/portrait-delivery-final')
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'

def record(path):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'sha256': digest, 'bytes': path.stat().st_size}

assert implementation_hash() == APP and not BASE.exists()
before = record(SOURCE / 'project.json')
with (SOURCE / 'project.json').open() as stream:
    source = json.load(stream)
captured = freeze_source(source, SOURCE, BASE / 'source/input')
ProjectStore.create(BASE / 'source', source=captured['source'])
closure = DependencyClosure(captured['source'], BASE / 'source').manifest()
assert all(Path(row['path']).is_relative_to(BASE / 'source') for row in closure)
assert before == record(SOURCE / 'project.json') and implementation_hash() == APP
report = {'application_sha256': APP, 'source': before,
          'captured_source': record(BASE / 'source/project.json'),
          'manifest': captured['manifest_path'], 'dependencies': closure,
          'all_dependencies_internal': True, 'source_unchanged': True,
          'scope': 'Fresh read-only consumer capture on disk after the prior RAM-backed ordinary GLB attempt was killed. Original source, archive and failed invocation remain retained.'}
with (BASE / 'capture.json').open('x') as stream:
    json.dump(report, stream, indent=2); stream.write('\n')
print(json.dumps({'capture': str(BASE / 'capture.json'), 'source': before['sha256'],
                  'captured_source': report['captured_source']['sha256'],
                  'dependencies': len(closure)}), flush=True)

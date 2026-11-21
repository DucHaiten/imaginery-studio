"""Ordinary API routes exercise producers, goal admission and final publication."""
import hashlib
import io
import json
from pathlib import Path

import pytest

from imaginery.assets import _read_gltf
from imaginery.provenance import source_basis
from imaginery.service import StudioService, serve_mcp, tool_definitions
from imaginery.store import ProjectStore, RevisionConflict


@pytest.fixture
def service(tmp_path):
    value = StudioService(ProjectStore.create(tmp_path / 'project'))
    value.call('entity.add', {'entity': {'id': 'head', 'kind': 'box', 'params': {'size': [.16, .18, .22]}}})
    try:
        yield value
    finally:
        value.manager.close()


def test_default_glb_export_runs_native_invariants_and_real_consumer(service, tmp_path):
    output = tmp_path / 'release.glb'
    result = service.call('export.glb', {'path': str(output)})
    assert result['status'] == 'completed', result
    assert Path(result['path']) == output
    document, buffers, _ = _read_gltf(output)
    assert document['meshes'] and buffers
    receipt = json.loads(Path(result['receipt_path']).read_text())
    assert receipt['sha256'] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert {c['id'] for c in receipt['acceptance']['criteria']} >= {'source.structure', 'source.dependencies', 'source.geometry'}
    assert service.call('workflow.status')['status'] == 'accepted'


def test_missing_required_neck_cannot_overwrite_accepted_export(service, tmp_path):
    output = tmp_path / 'release.glb'
    previous = service.call('export.glb', {'path': str(output)})
    old = output.read_bytes()
    service.call('workflow.configure', {'goal': {'intent': 'Head with the neck', 'required_parts': ['head', 'neck']}})
    rejected = service.call('export.glb', {'path': str(output)})
    assert rejected['status'] == 'candidate', rejected
    assert Path(rejected['path']).is_file() and Path(rejected['path']) != output
    assert output.read_bytes() == old
    part = next(c for c in rejected['acceptance']['criteria'] if c['kind'] == 'parts')
    assert part['outcome'] == 'FAIL' and part['measurement']['missing_parts'] == ['neck']
    service.call('entity.add', {'entity': {'id': 'neck', 'kind': 'cylinder', 'position': [0, 0, -.16], 'params': {'radius': .045, 'height': .12}}})
    accepted = service.call('export.glb', {'path': str(output)})
    assert accepted['status'] == 'completed', accepted
    assert Path(accepted['path']) == output and output.read_bytes() != old
    assert len(_read_gltf(output)[0]['meshes']) == 2


def test_stale_queued_export_is_rejected_before_observation(service, tmp_path, monkeypatch):
    before = service.store.source['revision']
    service.call('camera.set', {'patch': {'fov': 41}})
    calls = []
    monkeypatch.setattr(service.workflow, 'ensure_observations', lambda manager: calls.append('unexpected compute'))
    with pytest.raises(RevisionConflict):
        service.call('export.glb', {'path': str(tmp_path / 'out.glb'), 'expected_revision': before})
    assert not calls and not (tmp_path / 'out.glb').exists()


def test_same_revision_asset_mutation_rejected_at_normal_export(service, tmp_path, monkeypatch):
    asset = service.store.project_dir / 'data.bin'
    asset.write_bytes(b'first')
    service.call('asset.register', {'path': 'data.bin', 'kind': 'reference'})
    revision = service.store.source['revision']
    basis = source_basis(service.store.snapshot(), service.store.project_dir)['fingerprint']
    asset.write_bytes(b'other')
    monkeypatch.setattr(service.workflow, 'ensure_observations', lambda manager: pytest.fail('admission must precede native work'))
    with pytest.raises(RevisionConflict):
        service.call('export.glb', {'path': str(tmp_path / 'out.glb'), 'expected_revision': revision, 'expected_basis': basis})
    assert service.store.source['revision'] == revision


@pytest.mark.parametrize('faces,uv', [([], None), ([[0, 0, 1]], None), ([[0, 1.5, 2]], None), ([[0, 1, 2]], [[0, 0]])])
def test_mesh_api_validates_before_writing_or_committing(service, faces, uv):
    revision = service.store.source['revision']
    files = set((service.store.project_dir / 'geometry').iterdir())
    with pytest.raises(ValueError):
        service.call('mesh.create', {'id': 'invalid', 'vertices': [[0, 0, 0], [1, 0, 0], [0, 1, 0]], 'faces': faces, 'uv': uv})
    assert service.store.source['revision'] == revision
    assert set((service.store.project_dir / 'geometry').iterdir()) == files


def test_retimed_import_exports_actual_scene_time_clip(service, tmp_path):
    from test_assets import fixture
    model = tmp_path / 'animated.glb'
    fixture(model, animated=True)
    service.call('model.import', {'path': str(model), 'asset_id': 'actor'})
    binding = service.store.source['timeline']['clips'][0]
    service.call('timeline.clip', {'id': binding['id'], 'patch': {'speed': 2}})
    target = tmp_path / 'animation.glb'
    target.write_bytes(b'previous approved artifact')
    service.call('export.glb', {'path': str(target)})
    from imaginery.assets import _read_gltf, _read_ply, _entity_matrix, import_model, evaluate_imported_clip
    from imaginery.snapshot import prepare_snapshot
    doc, buffers, _ = _read_gltf(target)
    assert len(doc['animations']) == 1
    # The retimed skeleton must reach the source half-second pose at .25 s.
    posed = prepare_snapshot(service.store.snapshot(), service.store.project_dir, time=.25)
    consumer = tmp_path / 'consumer'
    imported = import_model(target, consumer, asset_id='consumer')
    replay = evaluate_imported_clip(imported, consumer, .25, clip=0, loop=False)
    import numpy as np
    expected_entity = next(entity for entity in posed['entities'] if entity.get('params', {}).get('import', {}).get('asset_id') == 'actor')
    expected = _read_ply(service.store.project_dir / expected_entity['geometry']['path'])[0]
    matrix = _entity_matrix(expected_entity)
    expected = expected @ matrix[:3, :3].T + matrix[:3, 3]
    actual = _read_ply(consumer / replay['entities'][0]['geometry']['path'])[0]
    assert np.allclose(actual, expected, atol=.00004)


def test_mcp_advertised_narrative_and_repair_arguments_execute(service):
    schemas = {item['name']: item['inputSchema'] for item in tool_definitions()}
    assert 'event_id' in schemas['ncl_commit']['required']
    assert 'contract' in schemas['repair_begin']['required']
    assert 'wait' in schemas['export_video']['properties']
    assert 'expected_basis' in schemas['project_bundle']['properties']
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'ncl_commit', 'arguments': {'event_id': 'authored-1', 'kind': 'authored_canon', 'expected_version': 0, 'delta': {'location': 'studio'}}}},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'ncl_replay', 'arguments': {}}},
    ]
    output = io.StringIO()
    serve_mcp(service, io.StringIO('\n'.join(json.dumps(r) for r in requests)), output)
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    from imaginery import __version__
    assert responses[0]['result']['serverInfo']['version'] == __version__
    assert not responses[1]['result']['isError'], responses[1]
    assert not responses[2]['result']['isError'], responses[2]
    replay = json.loads(responses[2]['result']['content'][0]['text'])['result']
    assert replay['canon']['location'] == 'studio' and replay['model_calls'] == 0

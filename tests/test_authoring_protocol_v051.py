"""Public authoring CLI/MCP contracts and exact native observation bytes.

The staged bridge fixture checks process disposition only; the native frame
test uses the actual bundled CPU renderer, without claiming portrait quality.
"""
import base64
import hashlib
import io
import json
from pathlib import Path

import pytest

from imaginery import cli
from imaginery.service import serve_mcp, tool_definitions
from test_authoring_session_v051 import authoring_service, manual, request
from test_authoring_task_v051 import staged_task


def test_all_authoring_routes_have_discoverable_contracts_and_read_permissions():
    definitions = {row['name']: row for row in tool_definitions() if row['name'].startswith('authoring_')}
    names = {'create', 'read', 'inspect', 'edit', 'step', 'observe', 'read_image', 'review', 'advance', 'pause', 'continue', 'produce', 'resume'}
    assert set(definitions) == {'authoring_' + name for name in names}
    for name, definition in definitions.items():
        schema = definition['inputSchema']
        assert schema['type'] == 'object' and schema['properties']
        assert set(schema['required']) <= set(schema['properties'])
        assert definition['annotations']['readOnlyHint'] == (name in {'authoring_read', 'authoring_read_image', 'authoring_inspect'})
    for name in ('edit', 'step', 'observe', 'review', 'advance', 'pause', 'continue'):
        assert {'session_id', 'base_revision', 'expected_checkpoint', 'action_id'} <= set(definitions['authoring_' + name]['inputSchema']['required'])
    read = definitions['authoring_read']['inputSchema']['properties']['geometry']['properties']
    assert {'entity_id', 'part_id', 'vertex_indices', 'face_indices', 'offset', 'limit', 'include_faces'} <= set(read)
    assert definitions['authoring_resume']['inputSchema']['required'] == ['session_id']


def test_discoverable_relation_contract_requires_the_matching_bound():
    from imaginery.authoring_relations import _normalize

    definitions = {row['name']: row['inputSchema'] for row in tool_definitions()}
    schema = definitions['authoring_create']['properties']['spatial_relations']
    assert schema['type'] == 'array' and schema['maxItems'] == 128
    relation = schema['items']
    assert set(relation['required']) == {'id', 'kind', 'a', 'b'}
    assert relation['additionalProperties'] is False
    branches = {branch['properties']['kind']['const']: branch for branch in relation['oneOf']}
    assert set(branches) == {'clearance', 'surface_gap', 'swept_clearance'}
    for kind, required, forbidden in [('clearance', 'min_m', 'max_m'), ('surface_gap', 'max_m', 'min_m')]:
        assert branches[kind]['required'] == [required]
        assert branches[kind]['not'] == {'anyOf': [{'required': [forbidden]}, {'required': ['motion']}]}
    assert branches['swept_clearance']['required'] == ['min_m', 'motion']
    assert branches['swept_clearance']['not'] == {'required': ['max_m']}
    assert relation['properties']['min_m'] == {'type': 'number', 'exclusiveMinimum': 0}
    assert relation['properties']['max_m'] == {'type': 'number', 'minimum': 0}
    endpoints = {'id': 'spacing', 'a': {'entity_id': 'subject'}, 'b': {'entity_id': 'neighbour'}}
    assert _normalize([{**endpoints, 'kind': 'clearance', 'min_m': .01}])[0]['min_m'] == .01
    assert _normalize([{**endpoints, 'kind': 'surface_gap', 'max_m': 0}])[0]['max_m'] == 0
    for invalid in [
        {'kind': 'clearance'},
        {'kind': 'clearance', 'max_m': .01},
        {'kind': 'clearance', 'min_m': .01, 'max_m': .02},
        {'kind': 'clearance', 'min_m': 0},
        {'kind': 'surface_gap'},
        {'kind': 'surface_gap', 'min_m': .01},
        {'kind': 'surface_gap', 'min_m': .01, 'max_m': .02},
        {'kind': 'surface_gap', 'max_m': -.01},
    ]:
        with pytest.raises(ValueError):
            _normalize([{**endpoints, **invalid}])
    full = [{**endpoints, 'id': 'spacing-' + str(i), 'kind': 'clearance', 'min_m': .01} for i in range(128)]
    assert len(_normalize(full)) == 128
    with pytest.raises(ValueError, match='at most 128'):
        _normalize(full + [{**endpoints, 'id': 'spacing-128', 'kind': 'clearance', 'min_m': .01}])


def test_native_and_authoring_roi_schemas_accept_signed_pixel_origins():
    definitions = {row['name']: row['inputSchema'] for row in tool_definitions()}
    roi_schemas = [definitions[name]['properties']['roi'] for name in ('frame_observe', 'authoring_observe')]
    roi_schemas.append(definitions['authoring_step']['properties']['observation']['properties']['roi'])
    for schema in roi_schemas:
        assert schema['type'] == 'array' and schema['minItems'] == schema['maxItems'] == 4
        assert schema['items'] == {'type': 'integer'}
    assert definitions['authoring_step']['properties']['base_revision']['minimum'] == 0


def test_stdio_observe_emits_exact_native_png_while_retaining_needs_review(authoring_service):
    service = authoring_service
    state = manual(service)
    messages = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'authoring_observe',
            'arguments': request(state, 'mcp-native-observe', settings={
                'width': 24, 'height': 24, 'spp': 2, 'backend': 'mitsuba', 'device': 'cpu',
                'max_depth': 2, 'denoise': False}, camera={
                'position': [2, -4, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45}, timeout_seconds=60)}},
    ]
    output = io.StringIO()
    serve_mcp(service, io.StringIO(''.join(json.dumps(message) + '\n' for message in messages)), output)
    responses = {row['id']: row for row in map(json.loads, output.getvalue().splitlines())}
    result = responses[2]['result']
    assert result['isError'] is False
    answer = json.loads(next(row['text'] for row in result['content'] if row['type'] == 'text'))
    image = next(row for row in result['content'] if row['type'] == 'image')
    assert answer['status'] == 'needs_review' and answer['goal_status'] == 'not_assessed'
    assert not answer['can_advance'] and answer['review'] is None
    assert image['mimeType'] == 'image/png'
    payload = base64.b64decode(image['data'], validate=True)
    assert payload == Path(answer['image_path']).read_bytes()
    assert hashlib.sha256(payload).hexdigest() == answer['observation']['image_sha256']
    page = service.call('authoring.read_image', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'observation_id': answer['observation']['id']})
    assert page['complete'] and base64.b64decode(page['data']) == payload


def test_cli_unreviewed_session_is_incomplete_but_read_is_a_successful_query(authoring_service, capsys):
    service = authoring_service
    from test_authoring_session_v051 import VERTICES, FACES
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    args = {'producer': 'manual', 'owned_entity_ids': ['subject'],
            'base_revision': service.store.source['revision'], 'action_id': 'cli-create'}
    code = cli.main(['--project', str(service.store.project_dir), 'command', 'authoring.create', '--args', json.dumps(args)])
    state = json.loads(capsys.readouterr().out)
    assert code == 3 and state['status'] == 'needs_observation'
    code = cli.main(['--project', str(service.store.project_dir), 'command', 'authoring.read',
                     '--args', json.dumps({'session_id': state['session_id']})])
    current = json.loads(capsys.readouterr().out)
    assert code == 0 and current['status'] == 'needs_observation'


def test_cli_bridge_waiting_for_host_is_not_an_operation_completion(staged_task, capsys):
    service, provider, image = staged_task
    args = {'entity_id': 'subject', 'images': [{'id': 'fixture', 'path': str(image)}], 'provider': 'portrait'}
    code = cli.main(['--project', str(service.store.project_dir), 'command', 'authoring.produce', '--args', json.dumps(args)])
    state = json.loads(capsys.readouterr().out)
    assert state['status'] == 'waiting_host' and state['producer_complete'] is False
    assert len(provider.calls) == 1
    assert code == 3
    code = cli.main(['--project', str(service.store.project_dir), 'command', 'authoring.resume',
                     '--args', json.dumps({'session_id': state['session_id']})])
    resumed = json.loads(capsys.readouterr().out)
    assert resumed['status'] == 'waiting_host' and len(provider.calls) == 1
    assert code == 3

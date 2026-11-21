"""Public authoring CLI/MCP contracts and exact native observation bytes.

The staged bridge fixture checks process disposition only; the native frame
test uses the actual bundled CPU renderer, without claiming portrait quality.
"""
import base64
import hashlib
import io
import json
from pathlib import Path

from imaginery import cli
from imaginery.service import serve_mcp, tool_definitions
from test_authoring_session_v051 import authoring_service, manual, request
from test_authoring_task_v051 import staged_task


def test_all_nine_authoring_routes_have_discoverable_contracts_and_read_permissions():
    definitions = {row['name']: row for row in tool_definitions() if row['name'].startswith('authoring_')}
    names = {'create', 'read', 'edit', 'observe', 'read_image', 'review', 'advance', 'produce', 'resume'}
    assert set(definitions) == {'authoring_' + name for name in names}
    for name, definition in definitions.items():
        schema = definition['inputSchema']
        assert schema['type'] == 'object' and schema['properties']
        assert set(schema['required']) <= set(schema['properties'])
        assert definition['annotations']['readOnlyHint'] == (name in {'authoring_read', 'authoring_read_image'})
    for name in ('edit', 'observe', 'review', 'advance'):
        assert {'session_id', 'base_revision', 'expected_checkpoint', 'action_id'} <= set(definitions['authoring_' + name]['inputSchema']['required'])
    read = definitions['authoring_read']['inputSchema']['properties']['geometry']['properties']
    assert {'entity_id', 'part_id', 'vertex_indices', 'face_indices', 'offset', 'limit', 'include_faces'} <= set(read)
    assert definitions['authoring_resume']['inputSchema']['required'] == ['session_id']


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

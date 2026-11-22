"""Compound edit/observe uses real authoring commits and native image bytes."""
import base64
import copy
import hashlib
import io
import json
from pathlib import Path

import pytest

from imaginery import authoring_step
from imaginery.authoring_session import AuthoringSession
from imaginery.service import serve_mcp
from imaginery.store import digest
from test_authoring_session_v051 import authoring_service, manual, request


OBSERVATION = {'settings': {'width': 24, 'height': 24, 'spp': 2, 'backend': 'mitsuba',
                          'device': 'cpu', 'max_depth': 2, 'denoise': False},
               'camera': {'position': [2, -4, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45},
               'timeout_seconds': 60}


def command(state, identity='one-step', **extra):
    return request(state, identity,
                   patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}],
                   observation=copy.deepcopy(OBSERVATION), **extra)


def render_jobs(service):
    return sorted((service.store.project_dir / 'renders').glob('render_*/job.json'))


def mcp_call(service, operation, arguments):
    messages = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
         'params': {'name': operation.replace('.', '_'), 'arguments': arguments}},
    ]
    output = io.StringIO()
    serve_mcp(service, io.StringIO(''.join(json.dumps(message) + '\n' for message in messages)), output)
    return next(json.loads(line)['result'] for line in output.getvalue().splitlines() if json.loads(line)['id'] == 2)


def test_native_step_returns_exact_image_and_replays_without_duplicate_work(authoring_service):
    service = authoring_service
    state = manual(service)
    original_source = copy.deepcopy(service.store.source)
    args = command(state)
    result = service.call('authoring.step', args)
    assert result['status'] == 'needs_review'
    assert result['goal_status'] == 'not_assessed'
    assert result['review'] is None and not result['can_advance']
    assert result['source_committed'] and result['edit_committed']
    assert result['step']['phase'] == 'observed'
    assert result['step']['host_review_supplied'] is False
    assert result['step']['edit_checkpoint_id'] == result['checkpoint_id']
    assert result['base_revision'] == state['base_revision'] + 1
    payload = Path(result['image_path']).read_bytes()
    assert hashlib.sha256(payload).hexdigest() == result['observation']['image_sha256']
    assert len(render_jobs(service)) == 1
    assert service.store.source['workflow'] == original_source['workflow']
    assert service.store.source['entities'][0] == original_source['entities'][0]
    first_source = digest(service.store.source)
    replay = service.call('authoring.step', args)
    assert replay == {**result, 'replayed': True}
    assert replay['job_id'] == result['job_id'] and len(render_jobs(service)) == 1
    assert digest(service.store.source) == first_source
    drift = copy.deepcopy(args)
    drift['patches'][0]['patch']['position'][2] = .25
    with pytest.raises(ValueError, match='different request'):
        service.call('authoring.step', drift)
    assert digest(service.store.source) == first_source


def test_mcp_step_delivers_the_exact_native_image_and_pending_review(authoring_service):
    service = authoring_service
    state = manual(service)
    response = mcp_call(service, 'authoring.step', command(state, 'native-mcp-step'))
    assert response['isError'] is False
    answer = json.loads(next(item['text'] for item in response['content'] if item['type'] == 'text'))
    image = next(item for item in response['content'] if item['type'] == 'image')
    assert image['mimeType'] == 'image/png'
    assert base64.b64decode(image['data']) == Path(answer['image_path']).read_bytes()
    assert hashlib.sha256(base64.b64decode(image['data'])).hexdigest() == answer['observation']['image_sha256']
    assert answer['status'] == 'needs_review' and answer['review'] is None
    assert answer['goal_status'] == 'not_assessed' and answer['step']['final_acceptance_supplied'] is False


@pytest.mark.parametrize('operation', ['authoring.step', 'authoring.observe'])
def test_mcp_authoring_replay_rejects_changed_native_image_bytes(authoring_service, operation):
    from PIL import Image
    service = authoring_service
    state = manual(service)
    args = (command(state, 'native-image-integrity') if operation == 'authoring.step' else
            request(state, 'native-image-integrity', **copy.deepcopy(OBSERVATION)))
    observed = service.call(operation, args)
    path = Path(observed['image_path'])
    original = path.read_bytes()
    Image.new('RGB', (24, 24), (255, 0, 0)).save(path)
    assert path.read_bytes() != original
    response = mcp_call(service, operation, args)
    assert response['isError'] is True
    assert all(item['type'] != 'image' for item in response['content'])
    error = json.loads(response['content'][0]['text'])
    assert error['error'] == 'ValueError' and 'image bytes changed' in error['message']
    assert len(render_jobs(service)) == 1


@pytest.mark.parametrize('operation', ['authoring.step', 'authoring.observe'])
def test_mcp_authoring_image_requires_retained_hash(authoring_service, monkeypatch, operation):
    service = authoring_service
    state = manual(service)
    args = (command(state, 'missing-image-hash') if operation == 'authoring.step' else
            request(state, 'missing-image-hash', **copy.deepcopy(OBSERVATION)))
    observed = service.call(operation, args)
    original = Path(observed['image_path']).read_bytes()
    call = service.call

    def missing_hash(name, arguments):
        result = call(name, arguments)
        if name == operation:
            result['observation'].pop('sha256', None)
            result['observation'].pop('image_sha256', None)
        return result

    monkeypatch.setattr(service, 'call', missing_hash)
    response = mcp_call(service, operation, args)
    assert response['isError'] is True
    assert all(item['type'] != 'image' for item in response['content'])
    error = json.loads(response['content'][0]['text'])
    assert error['error'] == 'ValueError' and 'image hash is missing' in error['message']
    assert Path(observed['image_path']).read_bytes() == original
    assert len(render_jobs(service)) == 1


@pytest.mark.parametrize('observation', [
    {'session_id': 'foreign-session'},
    {'expected_checkpoint': 'foreign-checkpoint'},
    {'action_id': 'foreign-action'},
    {'settings': []},
    {'settings': {'width': 0}},
    {'settings': {'backend': 'missing-renderer'}},
    {'settings': {'device': 'missing-device'}},
    {'camera': []},
    {'camera': {'position': [0, 0, 0], 'target': [0, 0, 0]}},
    {'camera': {'profile': 'unsupported-profile'}},
    {'camera': {'near_clip': 10, 'far_clip': 1}},
    {'camera': {'near_clip': 1, 'far_clip': 1}},
    {'timeout_seconds': 0},
    {'pick': 'true'},
    {'pick': True, 'x': -1},
    {'roi': [0, 0, 0, 10]},
    {'roi': [10000, 0, 10, 10]},
    {'roi': [-100, 0, 1, 1]},
    {'roi': [0, -100, 1, 1]},
    {'roi': [-10, 0, 10, 10]},
    {'roi': [0, -10, 10, 10]},
])
def test_bad_observation_options_do_not_commit_the_edit(authoring_service, observation):
    service = authoring_service
    state = manual(service)
    before = (service.store.project_dir / 'project.json').read_bytes()
    args = command(state)
    args['observation'] = observation
    with pytest.raises((ValueError, RuntimeError, TypeError)):
        service.call('authoring.step', args)
    assert (service.store.project_dir / 'project.json').read_bytes() == before
    current = service.call('authoring.read', {'session_id': state['session_id']})
    assert current['checkpoint_id'] == state['checkpoint_id']
    assert len(render_jobs(service)) == 0


def test_native_frame_roi_clips_original_pixel_bounds_without_shifting(authoring_service):
    from PIL import Image

    service = authoring_service
    state = manual(service)
    args = command(state, 'partly-overlapping-roi')
    args['observation']['roi'] = [-4, -6, 10, 12]
    result = service.call('authoring.step', args)
    assert result['source_committed'] and result['status'] == 'needs_review'
    assert result['observation']['dimensions'] == [6, 6]
    assert result['observation']['frame']['roi'] == [0, 0, 6, 6]

    original = service.call('frame.observe', {'job_id': result['job_id']})
    with Image.open(original['image_path']) as picture:
        picture.load()
        for requested, expected in [
            ([-4, -6, 10, 12], [0, 0, 6, 6]),
            ([-4, 5, 10, 8], [0, 5, 6, 13]),
            ([5, -6, 9, 12], [5, 0, 14, 6]),
            ([20, 20, 10, 10], [20, 20, 24, 24]),
        ]:
            cropped = service.call('frame.observe', {'job_id': result['job_id'], 'roi': requested})
            assert cropped['roi'] == expected
            with Image.open(cropped['image_path']) as delivered:
                assert delivered.size == (expected[2] - expected[0], expected[3] - expected[1])
                assert delivered.tobytes() == picture.crop(expected).tobytes()
        for requested in ([-100, 0, 1, 1], [0, -100, 1, 1], [-10, 0, 10, 10], [0, -10, 10, 10]):
            with pytest.raises(ValueError, match='overlap'):
                service.call('frame.observe', {'job_id': result['job_id'], 'roi': requested})
    assert len(render_jobs(service)) == 1


@pytest.mark.parametrize('extra', [{'adopt_current': True}, {'protect_fields': ['/camera/fov']}, {'spatial_relations': []}])
def test_compound_step_cannot_replace_ownership_or_constraints(authoring_service, extra):
    service = authoring_service
    state = manual(service)
    before = digest(service.store.source)
    with pytest.raises(ValueError, match='owned basis'):
        service.call('authoring.step', {**command(state), **extra})
    assert digest(service.store.source) == before


def test_rejected_edit_retains_head_and_does_not_render(authoring_service):
    service = authoring_service
    state = manual(service)
    args = command(state)
    args['patches'][0]['target'] = 'entity:protected'
    before = (service.store.project_dir / 'project.json').read_bytes()
    result = service.call('authoring.step', args)
    assert result['status'] == 'edit_rejected'
    assert result['committed'] is False and result['source_committed'] is False
    assert result['checkpoint_id'] == state['checkpoint_id']
    assert result['base_revision'] == state['base_revision']
    assert result['error']['type'] == 'ValueError'
    assert (service.store.project_dir / 'project.json').read_bytes() == before
    assert len(render_jobs(service)) == 0
    assert service.call('authoring.step', args) == {**result, 'replayed': True}


def test_spatial_rejection_details_are_returned_without_publication(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    report = {'status': 'fail', 'checks': [{'id': 'collar-clearance', 'status': 'fail'}]}

    def rejected(_self, _request):
        exc = ValueError('Declared relation failed')
        exc.report = report
        raise exc

    monkeypatch.setattr(AuthoringSession, 'edit', rejected)
    result = service.call('authoring.step', command(state))
    assert result['status'] == 'edit_rejected'
    assert result['candidate_spatial_report'] == report
    assert result['error']['spatial_report'] == report
    assert result['spatial_report'] == state['spatial_report']
    assert result['spatial_report_current'] is True
    assert result['checkpoint_id'] == state['checkpoint_id']
    assert len(render_jobs(service)) == 0


def test_failed_observation_retries_the_same_committed_edit_once(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    args = command(state)
    native_observe = AuthoringSession.observe
    calls = []

    def interrupted(self, requested):
        calls.append(copy.deepcopy(requested))
        if len(calls) == 1:
            raise RuntimeError('Native worker unavailable in this attempt')
        return native_observe(self, requested)

    monkeypatch.setattr(AuthoringSession, 'observe', interrupted)
    failure = service.call('authoring.step', args)
    assert failure['status'] == 'needs_observation' and failure['edit_committed']
    assert failure['base_revision'] == state['base_revision'] + 1
    assert failure['step']['phase'] == 'observation_failed'
    assert len(render_jobs(service)) == 0
    result = service.call('authoring.step', args)
    assert result['status'] == 'needs_review'
    assert result['checkpoint_id'] == failure['checkpoint_id']
    assert result['base_revision'] == failure['base_revision']
    assert calls[0] == calls[1]
    assert len(render_jobs(service)) == 1
    assert result['review'] is None and result['goal_status'] == 'not_assessed'


def test_concurrent_edit_does_not_substitute_a_different_observation(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    args = command(state)
    native_observe = AuthoringSession.observe

    def unavailable(_self, _request):
        raise RuntimeError('Fixture unavailable native worker')

    monkeypatch.setattr(AuthoringSession, 'observe', unavailable)
    failure = service.call('authoring.step', args)
    changed = service.call('authoring.edit', request(failure, 'separate-later-edit',
        patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .5]}}]))
    monkeypatch.setattr(AuthoringSession, 'observe', native_observe)
    result = service.call('authoring.step', args)
    assert result['step']['phase'] == 'observation_failed'
    assert result['error']['type'] == 'RevisionConflict'
    assert result['step']['edit_checkpoint_id'] == failure['checkpoint_id']
    assert result['checkpoint_id'] == changed['checkpoint_id']
    assert result['base_revision'] == changed['base_revision']
    assert len(render_jobs(service)) == 0
    assert 'image_path' not in result


def test_crash_after_edit_before_step_record_resumes_without_displacing_again(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    args = request(state, 'interrupted-step', geometry_edits=[{
        'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7], 'displacement_m': [0, 0, .125]}],
        observation=copy.deepcopy(OBSERVATION))
    write = authoring_step.atomic_json
    failed = []

    def interrupted(path, value):
        if value.get('schema') == authoring_step.SCHEMA and value.get('phase') == 'edited' and not failed:
            failed.append(True)
            raise RuntimeError('Fixture process stopped after durable edit')
        return write(path, value)

    monkeypatch.setattr(authoring_step, 'atomic_json', interrupted)
    with pytest.raises(RuntimeError, match='after durable edit'):
        service.call('authoring.step', args)
    revision = service.store.source['revision']
    assert revision == state['base_revision'] + 1
    result = service.call('authoring.step', args)
    assert result['base_revision'] == revision
    assert result['status'] == 'needs_review'
    assert result['edit']['replayed'] is True
    mesh = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
        'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7]}})['geometry']
    assert [vertex[2] for vertex in mesh['vertices']] == [.625] * 4
    assert len(render_jobs(service)) == 1
    journal = [json.loads(line) for line in (service.store.project_dir / 'history' / 'journal.ndjson').read_text().splitlines()]
    child_id = result['step']['edit_action_id']
    assert len([row for row in journal if row.get('args', {}).get('script', '').endswith(':' + child_id)]) == 1


def test_crash_before_store_commit_cannot_replay_as_a_successful_step(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    edits = [{'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7],
              'displacement_m': [0, 0, .125]}]
    args = request(state, 'interrupted-before-commit', geometry_edits=edits,
                   observation=copy.deepcopy(OBSERVATION))
    project = service.store.project_dir / 'project.json'
    original_bytes = project.read_bytes()
    execute = service.store.execute

    def interrupted(name, *values, **options):
        if name == 'source.replace':
            raise RuntimeError('Fixture process stopped before Store commit')
        return execute(name, *values, **options)

    monkeypatch.setattr(service.store, 'execute', interrupted)
    with pytest.raises(RuntimeError, match='before Store commit'):
        service.call('authoring.step', args)
    assert project.read_bytes() == original_bytes
    monkeypatch.setattr(service.store, 'execute', execute)

    rejected = service.call('authoring.step', args)
    assert rejected['status'] == 'edit_rejected'
    assert rejected['committed'] is False
    assert rejected['source_committed'] is False and rejected['edit_committed'] is False
    assert rejected['error']['type'] == 'InterruptedStage'
    assert rejected['edit']['status'] == 'stage_failed'
    assert rejected['checkpoint_id'] == state['checkpoint_id']
    assert rejected['base_revision'] == state['base_revision']
    assert rejected['step']['phase'] == 'edit_rejected'
    assert rejected['step']['edit_checkpoint_id'] is None
    assert 'image_path' not in rejected and len(render_jobs(service)) == 0
    assert service.call('authoring.step', args) == {**rejected, 'replayed': True}
    assert project.read_bytes() == original_bytes

    # The unchanged scene remains editable. A new action performs exactly one
    # displacement after the interrupted action has been recorded as rejected.
    retried = service.call('authoring.step', request(rejected, 'retry-uncommitted-edit',
        geometry_edits=edits, observation=copy.deepcopy(OBSERVATION)))
    assert retried['status'] == 'needs_review' and retried['edit_committed']
    assert retried['base_revision'] == state['base_revision'] + 1
    assert retried['checkpoint_id'] != state['checkpoint_id']
    mesh = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
        'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7]}})['geometry']
    assert [vertex[2] for vertex in mesh['vertices']] == [.625] * 4
    assert len(render_jobs(service)) == 1


@pytest.mark.parametrize('interrupt', [KeyboardInterrupt, SystemExit])
def test_process_interrupt_is_not_converted_to_a_normal_observation_failure(authoring_service, monkeypatch, interrupt):
    service = authoring_service
    state = manual(service)

    def stop(_self, _request):
        raise interrupt()

    monkeypatch.setattr(AuthoringSession, 'observe', stop)
    with pytest.raises(interrupt):
        service.call('authoring.step', command(state))
    assert service.store.source['revision'] == state['base_revision'] + 1
    assert len(render_jobs(service)) == 0

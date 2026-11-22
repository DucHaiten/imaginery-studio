"""Real Store/native observations plus bounded staged-adapter ownership tests.

The small staged fixture tests publication and retry contracts. It is not a
replacement portrait producer or a visual/product acceptance claim.
"""
import base64
import copy
import hashlib
import json
from pathlib import Path

import pytest

from imaginery.authoring_session import AuthoringSession
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore, RevisionConflict, digest


VERTICES = [[-.5, -.5, -.5], [.5, -.5, -.5], [.5, .5, -.5], [-.5, .5, -.5],
            [-.5, -.5, .5], [.5, -.5, .5], [.5, .5, .5], [-.5, .5, .5]]
FACES = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
         [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]


@pytest.fixture
def authoring_service(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        service.call('workflow.configure', {'goal': {'intent': 'Edit the retained intermediate cube while preserving the other entity',
                                                    'required_parts': ['subject', 'protected']}})
        service.call('entity.add', {'id': 'protected', 'kind': 'box', 'position': [3, 0, 0]})
        yield service
    finally:
        service.manager.close()


def request(state, action_id, **extra):
    return {'session_id': state['session_id'], 'base_revision': state['base_revision'],
            'expected_checkpoint': state['checkpoint_id'], 'action_id': action_id, **extra}


def manual(service, **extra):
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    return service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': ['subject'],
        'base_revision': service.store.source['revision'], 'action_id': 'create-manual', **extra})


def observe(service, state, identity='observe'):
    return service.call('authoring.observe', request(state, identity, settings={
        'width': 24, 'height': 24, 'spp': 2, 'backend': 'mitsuba', 'device': 'cpu',
        'max_depth': 2, 'denoise': False}, camera={
        'position': [2, -4, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45},
        timeout_seconds=60, pick=True, x=12, y=12))


def review(service, state, identity='review'):
    return service.call('authoring.review', request(state, identity,
        observation_ids=[state['observations'][-1]['id']], decision='advance',
        reviewer='bounded-adapter-test', notes='The native fixture frame is available for this exact checkpoint; authorize one stage only.'))


def test_public_session_edits_observes_and_reopens_the_same_mesh(authoring_service):
    service = authoring_service
    state = manual(service)
    goal = copy.deepcopy(service.store.source['workflow']['goal'])
    protected = copy.deepcopy(next(row for row in service.store.source['entities'] if row['id'] == 'protected'))
    original_checkpoint = state['checkpoint_id']
    first = observe(service, state)
    assert first['status'] == 'needs_review'
    assert first['observation']['frame']['pick']['entity_id'] == 'subject'
    image = service.call('authoring.read_image', {
        'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
        'observation_id': first['observation']['id']})
    assert image['complete']
    assert hashlib.sha256(base64.b64decode(image['data'])).hexdigest() == first['observation']['image_sha256']
    approved = review(service, first)
    edited = service.call('authoring.edit', request(approved, 'edit-geometry', geometry_edits=[{
        'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7], 'displacement_m': [0, 0, .2]}]))
    assert edited['checkpoint_id'] != original_checkpoint
    assert edited['base_revision'] == state['base_revision'] + 1
    assert edited['status'] == 'needs_observation' and edited['review'] is None
    assert edited['observations'] == []
    with pytest.raises(RevisionConflict):
        service.call('authoring.review', request(first, 'stale-review', observation_ids=[first['observation']['id']],
                     decision='advance', reviewer='test', notes='This stale frame must not authorize the changed mesh.'))
    with pytest.raises(RevisionConflict):
        service.call('authoring.read_image', {'session_id': state['session_id'], 'expected_checkpoint': original_checkpoint,
                                            'observation_id': first['observation']['id']})
    second = observe(service, edited, 'observe-edited')
    assert second['observation']['image_sha256'] != first['observation']['image_sha256']
    geometry = service.call('authoring.read', {'session_id': state['session_id'],
        'geometry': {'entity_id': 'subject', 'vertex_indices': [4, 5, 6, 7]}})['geometry']
    assert all(abs(vertex[2] - .7) < .000001 for vertex in geometry['vertices'])
    assert service.store.source['workflow']['goal'] == goal
    assert next(row for row in service.store.source['entities'] if row['id'] == 'protected') == protected
    assert 'source' not in second['current']
    reopened = StudioService(ProjectStore.open(service.store.project_dir))
    try:
        recovered = reopened.call('authoring.read', {'session_id': state['session_id']})
        assert recovered['checkpoint_id'] == edited['checkpoint_id']
        assert recovered['current']['matches_checkpoint']
        assert recovered['observations'][-1]['image_sha256'] == second['observation']['image_sha256']
    finally:
        reopened.manager.close()


def test_scopes_stale_edits_and_explicit_adoption_keep_original_goal(authoring_service):
    service = authoring_service
    state = manual(service, protected_fields=['/entities/subject/rotation'])
    before = service.store.snapshot()
    for patches in ([{'target': 'entity:protected', 'patch': {'position': [9, 0, 0]}}],
                    [{'target': 'entity:subject', 'patch': {'rotation': [0, 0, 20]}}]):
        with pytest.raises(ValueError):
            service.call('authoring.edit', request(state, 'invalid-' + digest(patches)[:8], patches=patches))
        assert service.store.snapshot() == before
    service.call('entity.update', {'id': 'subject', 'patch': {'position': [0, 0, .1]}, 'expected_revision': before['revision']})
    stale = service.call('authoring.read', {'session_id': state['session_id']})
    assert stale['status'] == 'requires_adoption' and not stale['can_advance']
    with pytest.raises(RevisionConflict):
        service.call('authoring.edit', request(state, 'old-revision', patches=[{'target': 'entity:subject', 'patch': {'position': [9, 0, 0]}}]))
    adopted = service.call('authoring.edit', request(stale, 'adopt-ui', adopt_current=True))
    assert adopted['base_revision'] == before['revision'] + 1
    assert adopted['current']['matches_checkpoint']
    assert adopted['current']['entities'][0]['position'] == [0, 0, .1]
    assert service.store.source['workflow'] == before['workflow']


class TinyStagedFixture:
    """Pure append-only provider fixture; native observation remains real."""
    def __init__(self):
        self.records = {}
        self.calls = []
        self.fail = False
        self.before_return = None

    def _outcome(self, source, stage, parent=None):
        identity = digest({'stage': stage, 'source': source, 'parent': parent})
        record = {'progress_id': 'fixture-progress', 'checkpoint_id': identity, 'parent_checkpoint_id': parent,
                  'stage': stage, 'next_stage': {'observations': 'fit', 'fit': 'surfaces', 'surfaces': None}[stage],
                  'complete': stage == 'surfaces', 'status': 'complete' if stage == 'surfaces' else 'paused',
                  'measurements': {'position_consumed': copy.deepcopy(source['entities'][-1].get('position'))},
                  'owned_entity_ids': ['subject'], 'material_ids': []}
        self.records[identity] = copy.deepcopy(record)
        return {'source': source, 'result': record}

    def begin(self, args, source, root):
        return self._outcome(copy.deepcopy(source), 'observations')

    def inspect(self, progress_id, root, *, checkpoint_id):
        return copy.deepcopy(self.records[checkpoint_id])

    def advance(self, progress_id, source, root, *, expected_checkpoint):
        self.calls.append(expected_checkpoint)
        if self.fail:
            raise ValueError('Fixture stage cannot complete the current candidate')
        proposal = copy.deepcopy(source)
        stage = self.records[expected_checkpoint]['next_stage']
        if stage == 'fit':
            from imaginery.reference import _write_mesh_entity
            proposal['entities'].append(_write_mesh_entity(VERTICES, FACES, root, 'subject'))
        else:
            next(entity for entity in proposal['entities'] if entity['id'] == 'subject')['name'] = 'Edited geometry consumed by next stage'
        if self.before_return:
            self.before_return()
        return self._outcome(proposal, stage, expected_checkpoint)


def fixture_session(service, monkeypatch):
    provider = TinyStagedFixture()
    monkeypatch.setattr('imaginery.authoring_session._provider', lambda: provider)
    state = service.call('authoring.create', {'producer': 'portrait', 'producer_args': {'entity_id': 'subject'},
        'owned_entity_ids': ['subject'], 'base_revision': service.store.source['revision'], 'action_id': 'create-staged'})
    assert not state['has_geometry'] and state['can_advance']
    fitted = service.call('authoring.advance', request(state, 'fit'))
    assert fitted['stage'] == 'fit' and fitted['status'] == 'needs_observation'
    assert not fitted['can_advance']
    return provider, fitted


def test_one_review_one_stage_failure_is_recoverable_and_consumes_current_edit(authoring_service, monkeypatch):
    service = authoring_service
    provider, fitted = fixture_session(service, monkeypatch)
    with pytest.raises(ValueError, match='needs observation'):
        service.call('authoring.advance', request(fitted, 'unreviewed'))
    approved = review(service, observe(service, fitted))
    provider.fail = True
    before = service.store.snapshot()
    failed_request = request(approved, 'surface-failure')
    failed = service.call('authoring.advance', failed_request)
    assert failed['status'] == 'stage_failed'
    assert failed['checkpoint_id'] == fitted['checkpoint_id'] and service.store.snapshot() == before
    assert not failed['can_advance']
    count = len(provider.calls)
    replay = service.call('authoring.advance', failed_request)
    assert replay['replayed'] and len(provider.calls) == count
    edited = service.call('authoring.edit', request(failed, 'repair-position',
        patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}]))
    approved_edit = review(service, observe(service, edited, 'observe-repair'), 'review-repair')
    provider.fail = False
    complete = service.call('authoring.advance', request(approved_edit, 'resume-surfaces'))
    assert complete['producer_complete'] and complete['goal_status'] == 'not_assessed'
    assert complete['producer']['measurements']['position_consumed'] == [0, 0, .125]
    assert complete['base_revision'] == edited['base_revision'] + 1
    assert service.call('workflow.status')['status'] != 'accepted'


def test_concurrent_source_change_wins_over_a_computed_stage(authoring_service, monkeypatch):
    service = authoring_service
    provider = TinyStagedFixture()
    monkeypatch.setattr('imaginery.authoring_session._provider', lambda: provider)
    state = service.call('authoring.create', {'producer': 'portrait', 'producer_args': {'entity_id': 'subject'},
        'base_revision': service.store.source['revision'], 'action_id': 'create-concurrent'})
    provider.before_return = lambda: service.call('entity.update', {'id': 'protected', 'patch': {'position': [4, 0, 0]}})
    result = service.call('authoring.advance', request(state, 'concurrent-fit'))
    assert result['status'] == 'requires_adoption'
    assert result['checkpoint_id'] == state['checkpoint_id']
    assert result['last_error']['type'] == 'RevisionConflict'
    assert all(entity['id'] != 'subject' for entity in service.store.source['entities'])
    assert service.store.source['entities'][0]['position'] == [4, 0, 0]


def test_hiding_existing_geometry_does_not_bypass_the_observation_review_gate(authoring_service, monkeypatch):
    service = authoring_service
    provider, fitted = fixture_session(service, monkeypatch)
    hidden = service.call('authoring.edit', request(fitted, 'hide-geometry',
        patches=[{'target': 'entity:subject', 'patch': {'visible': False}}]))
    assert hidden['has_geometry'] and hidden['needs_observation']
    assert not hidden['can_advance']
    with pytest.raises(ValueError, match='needs observation'):
        service.call('authoring.advance', request(hidden, 'hidden-advance'))
    assert len(provider.calls) == 1


@pytest.mark.parametrize('boundary', ['before_head_publication', 'after_head_publication'])
def test_durable_store_commit_reconciles_without_reapplying_action(authoring_service, monkeypatch, boundary):
    service = authoring_service
    state = manual(service)
    original = AuthoringSession._publish
    invocations = []

    def interrupted_publish(self, record, head, protected_fields=None):
        invocations.append(head['id'])
        if len(invocations) == 1:
            if boundary == 'after_head_publication':
                original(self, record, head, protected_fields)
            raise RuntimeError('Fixture interruption after durable Store commit')
        return original(self, record, head, protected_fields)

    monkeypatch.setattr(AuthoringSession, '_publish', interrupted_publish)
    args = request(state, 'durable-edit', patches=[{'target': 'entity:subject', 'patch': {'position': [0, .25, 0]}}])
    # First dispatch raises after Store has persisted; a new reader recovers the exact journal entry.
    with pytest.raises(RuntimeError, match='Fixture interruption'):
        service.call('authoring.edit', args)
    recovered = service.call('authoring.read', {'session_id': state['session_id']})
    assert recovered['base_revision'] == state['base_revision'] + 1
    assert recovered['checkpoint_id'] != state['checkpoint_id']
    replay = service.call('authoring.edit', args)
    assert replay['replayed'] and replay['recovered']
    assert service.store.source['revision'] == state['base_revision'] + 1
    rows = [json.loads(line) for line in (service.store.project_dir / 'history' / 'journal.ndjson').read_text().splitlines()]
    assert len([row for row in rows if row.get('args', {}).get('script', '').endswith(':durable-edit')]) == 1


def test_asset_change_during_checkpoint_retention_cannot_publish_a_new_head(authoring_service, monkeypatch):
    service = authoring_service
    state = manual(service)
    entity = next(row for row in service.store.source['entities'] if row['id'] == 'subject')
    path = service.store.resolve(entity['geometry']['path'])
    original = AuthoringSession._checkpoint

    def capture_then_change_input(self, record, source, producer, action_id, **options):
        head = original(self, record, source, producer, action_id, **options)
        with path.open('ab') as stream:
            stream.write(b'\n')
        return head

    monkeypatch.setattr(AuthoringSession, '_checkpoint', capture_then_change_input)
    with pytest.raises(RevisionConflict, match='while retaining'):
        service.call('authoring.edit', request(state, 'asset-race',
            patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .1]}}]))
    current = service.call('authoring.read', {'session_id': state['session_id']})
    assert current['checkpoint_id'] == state['checkpoint_id']
    assert current['base_revision'] == state['base_revision']
    assert current['status'] == 'requires_adoption'


def test_live_creation_serializes_a_second_service_read_and_edit(authoring_service, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    service = authoring_service
    service.call('mesh.create', {'id': 'subject', 'vertices': VERTICES, 'faces': FACES})
    observer = StudioService(ProjectStore.open(service.store.project_dir))
    provider = TinyStagedFixture()
    begin_entered, release_begin, reader_entered = Event(), Event(), Event()
    original_begin = provider.begin

    def blocked_begin(args, source, root):
        begin_entered.set()
        if not release_begin.wait(10):
            raise RuntimeError('Timed out waiting for concurrent creation test')
        return original_begin(args, source, root)

    monkeypatch.setattr(provider, 'begin', blocked_begin)
    monkeypatch.setattr('imaginery.authoring_session._provider', lambda: provider)
    create_args = {'producer': 'portrait', 'producer_args': {'entity_id': 'subject'},
                   'owned_entity_ids': ['subject'], 'base_revision': service.store.source['revision'],
                   'action_id': 'create-with-concurrent-reader'}

    def read_then_edit(identity):
        reader_entered.set()
        current = observer.call('authoring.read', {'session_id': identity})
        edited = observer.call('authoring.edit', request(current, 'edit-after-live-create',
            patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}]))
        return current, edited

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            creating = executor.submit(service.call, 'authoring.create', create_args)
            try:
                assert begin_entered.wait(10)
                state_path = next((service.store.project_dir / 'history' / 'authoring').glob('*/session.json'))
                session_id = state_path.parent.name
                reading = executor.submit(read_then_edit, session_id)
                assert reader_entered.wait(10)
                # The reader may see the published session ID, but it must wait
                # for creation to release ownership before recovery or edits.
                from concurrent.futures import TimeoutError
                with pytest.raises(TimeoutError):
                    reading.result(timeout=.15)
            finally:
                release_begin.set()
            created = creating.result(timeout=10)
            observed, edited = reading.result(timeout=10)
        assert observed['status'] == 'needs_observation' and observed['stage_error'] is None
        assert observed['checkpoint_id'] == created['checkpoint_id']
        assert edited['checkpoint']['parent_id'] == created['checkpoint_id']
        assert edited['base_revision'] == created['base_revision'] + 1
        latest = service.call('authoring.read', {'session_id': session_id})
        assert latest['checkpoint_id'] == edited['checkpoint_id']
        assert latest['current']['matches_checkpoint'] and latest['stage_error'] is None
        assert next(entity for entity in service.store.source['entities'] if entity['id'] == 'subject')['position'] == [0, 0, .125]
        retained = json.loads(state_path.read_text())
        assert {'create-with-concurrent-reader', 'edit-after-live-create'} <= set(retained['actions'])
        replay = service.call('authoring.edit', request(observed, 'edit-after-live-create',
            patches=[{'target': 'entity:subject', 'patch': {'position': [0, 0, .125]}}]))
        assert replay['replayed'] and replay['checkpoint_id'] == edited['checkpoint_id']
    finally:
        release_begin.set()
        observer.manager.close()


def test_interrupted_creation_releases_the_session_for_actual_recovery(authoring_service, monkeypatch):
    service = authoring_service
    provider = TinyStagedFixture()

    def interrupted_begin(args, source, root):
        raise KeyboardInterrupt('Fixture interrupted initial producer')

    monkeypatch.setattr(provider, 'begin', interrupted_begin)
    monkeypatch.setattr('imaginery.authoring_session._provider', lambda: provider)
    before = (service.store.project_dir / 'project.json').read_bytes()
    args = {'producer': 'portrait', 'producer_args': {'entity_id': 'subject'},
            'owned_entity_ids': ['subject'], 'base_revision': service.store.source['revision'],
            'action_id': 'interrupted-create'}
    with pytest.raises(KeyboardInterrupt, match='initial producer'):
        service.call('authoring.create', args)
    state_path = next((service.store.project_dir / 'history' / 'authoring').glob('*/session.json'))
    recovered = service.call('authoring.read', {'session_id': state_path.parent.name})
    assert recovered['status'] == 'stage_failed'
    assert recovered['stage_error']['type'] == 'InterruptedStage'
    assert recovered['current']['matches_checkpoint']
    assert (service.store.project_dir / 'project.json').read_bytes() == before
    assert service.call('authoring.create', args)['checkpoint_id'] == recovered['checkpoint_id']

"""Recording contracts exercised through the ordinary public service routes."""
import json
from pathlib import Path

import pytest

from imaginery.service import StudioService, tool_definitions
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    yield service
    if service.recording.status().get('status') in {'recording', 'finalizing'}:
        service.recording.stop()
    service.manager.close()


def test_record_process_goal_captures_configuration_and_actual_source_edits(studio):
    result = studio.call('workflow.configure', {'goal': {
        'intent': 'Record the actual creation of this object', 'record_process': True}})
    started = studio.call('recording.status')
    assert started['status'] == 'recording' and started['provider'] == 'service'
    studio.call('entity.add', {'id': 'recorded-object', 'kind': 'sphere'})
    stopped = studio.call('recording.stop', {'session_id': started['id']})
    assert stopped['status'] == 'completed', stopped
    assert stopped['media']['validation']['decoded_frames'] > 0
    folder = Path(stopped['manifest_path']).parent
    events = [json.loads(line) for line in (folder / 'events.jsonl').read_text().splitlines()]
    operations = [event['payload']['name'] for event in events if event['event'] == 'operation.begin']
    assert operations == ['workflow.configure', 'entity.add']
    evidence = studio.call('recording.verify', {'session_id': started['id'],
        'required_provider': 'service_timeline', 'minimum_revision': studio.store.source['revision']})
    assert evidence['status'] == 'PASS' and evidence['passed'] is True, evidence


def test_recording_schema_names_reach_the_same_real_capture_provider(studio):
    schema = next(row['inputSchema'] for row in tool_definitions() if row['name'] == 'recording_start')
    assert {'service', 'qt_widget', 'service_timeline', 'qt_window'} <= set(schema['properties']['provider']['enum'])
    active = studio.call('recording.start', {'provider': 'service_timeline', 'fps': 2, 'width': 320, 'height': 240})
    repeated = studio.call('recording.start', {'provider': 'service'})
    assert repeated['id'] == active['id'] and active['provider'] == 'service'
    stopped = studio.call('recording.stop')
    assert stopped['status'] == 'completed', stopped
    assert studio.call('recording.verify', {'session_id': active['id'], 'required_provider': 'service'})['passed']


def test_qt_recording_without_a_widget_rejects_before_starting_a_session(studio):
    for provider in ('qt_widget', 'qt_window'):
        with pytest.raises(ValueError, match='attached application widget'):
            studio.call('recording.start', {'provider': provider})
        assert studio.call('recording.status')['status'] == 'inactive'


def test_record_process_goal_uses_actual_window_when_one_is_attached(studio):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])
    widget = QLabel('Original source');widget.resize(320,240);widget.show();app.processEvents()
    studio.recording.attach_widget(widget)
    try:
        studio.call('workflow.configure', {'goal': {'intent': 'Record this editing session', 'record_process': True}})
        assert studio.call('recording.status')['provider'] == 'qt_widget'
        widget.setText('Changed source');QTest.qWait(600)
        stopped = studio.call('recording.stop')
        assert stopped['status'] == 'completed', stopped
        assert len({capture['sha256'] for capture in stopped['captures']}) >= 2
        evidence = studio.call('recording.verify', {'session_id': stopped['id'], 'required_provider': 'qt_window'})
        assert evidence['passed'] is True, evidence
    finally:
        if studio.recording.status().get('status') in {'recording', 'finalizing'}:studio.recording.stop()
        widget.close();app.processEvents()


def test_recorded_content_basis_detects_external_asset_changes_without_a_revision(studio):
    from imaginery.provenance import source_basis
    studio.call('recording.start', {'fps': 2, 'width': 320, 'height': 240})
    vector = studio.call('media.vector', {'width': 32, 'height': 32, 'shapes': [
        {'type': 'rect', 'x': 2, 'y': 2, 'width': 20, 'height': 20, 'fill': '#2277bb'}]})
    stopped = studio.call('recording.stop')
    revision = studio.store.source['revision']
    current = source_basis(studio.store.snapshot(), studio.store.project_dir)['content_fingerprint']
    assert studio.recording.verify(stopped['id'], required_content_fingerprint=current)['passed']
    path = Path(vector['path']);path.write_bytes(path.read_bytes() + b'\n<!-- externally changed -->\n')
    assert studio.store.source['revision'] == revision
    changed = source_basis(studio.store.snapshot(), studio.store.project_dir)['content_fingerprint']
    assert changed != current
    evidence = studio.recording.verify(stopped['id'], required_content_fingerprint=changed)
    assert evidence['passed'] is False and 'required_content_not_recorded' in evidence['reasons']
    assert studio.recording.verify(stopped['id'])['passed'] is True


def test_finalization_retains_events_committed_by_another_owner(studio, monkeypatch):
    """A late GUI observer callback must survive a background encoder commit."""
    from PySide6.QtWidgets import QApplication, QLabel
    from imaginery.recording import RecordingSession
    import imaginery.video as video

    app = QApplication.instance() or QApplication([])
    widget = QLabel('Recording a real window');widget.resize(320,240);widget.show();app.processEvents()
    studio.recording.attach_widget(widget)
    started = studio.call('recording.start', {'provider':'qt_widget','width':320,'height':240,'fps':2})
    peer = RecordingSession(ProjectStore.open(studio.store.project_dir))
    actual_validation = video.validate_encoded_video
    committed = []

    def validate_then_observe(*args, **kwargs):
        result = actual_validation(*args, **kwargs)
        if Path(args[0]).name == 'session.candidate.mp4':
            assert peer.status(started['id'])['status'] == 'finalizing'
            committed.append(peer.record_state_change({'kind':'external_observer_refresh'}))
        return result

    monkeypatch.setattr(video, 'validate_encoded_video', validate_then_observe)
    try:
        stopped = studio.call('recording.stop')
        assert stopped['status'] == 'completed', stopped
        assert len(committed) == 1 and committed[0] is not None
        events = [json.loads(line) for line in
                  (Path(stopped['manifest_path']).parent/'events.jsonl').read_text().splitlines()]
        assert events[-1]['hash'] == committed[0]['hash'] == stopped['event_chain']
        assert len(events) == stopped['event_count']
        assert studio.call('recording.verify', {'session_id':started['id']})['passed']
    finally:
        widget.close();app.processEvents()

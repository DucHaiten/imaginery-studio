"""Exercise the native window's v0.5 background work and presentation lifecycle."""
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import pytest

from imaginery.store import ProjectStore
from imaginery.ui import StudioWindow, TERMINAL, service_result_from_output


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    store = ProjectStore.create(tmp_path / 'project', 'v0.5 desktop regression')
    view = StudioWindow(store, auto_render=False)
    view.live.setChecked(False)
    view.show()
    QTest.qWait(25)
    yield app, view
    view.close()
    app.processEvents()


def test_native_logs_do_not_replace_a_structured_service_result():
    value = {'path': '/output/result.svg', 'revision': 1, 'nested': {'ok': True}}
    assert service_result_from_output('native library initialized\n' + json.dumps(value, indent=2) + '\n') == value
    with pytest.raises(ValueError):
        service_result_from_output('native library initialized, no result\n')
    with pytest.raises(ValueError):
        service_result_from_output('{"status":"completed"}\ntrailing crash diagnostic')


def test_vector_console_runs_in_owned_process_and_gui_keeps_servicing_events(window):
    app, view = window
    view.command_input.setPlainText(json.dumps({'name': 'media.vector', 'args': {
        'width': 192, 'height': 128,
        'shapes': [{'type': 'rect', 'x': 8, 'y': 10, 'width': 120, 'height': 90, 'fill': '#2078ac'}],
    }}))
    pulses = []
    timer = QTimer()
    timer.setInterval(5)
    timer.timeout.connect(lambda: pulses.append(time.monotonic()))
    timer.start()
    started = time.monotonic()
    QTest.mouseClick(view.findChild(type(view.save_button), 'runCommand'), Qt.LeftButton)
    assert time.monotonic() - started < 1.5
    assert len(view.export_jobs) == 1
    job = next(iter(view.export_jobs.values()))
    deadline = time.monotonic() + 60
    while job['status'] not in TERMINAL and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(10)
    timer.stop()
    assert job['status'] == 'completed', job
    assert len(pulses) >= 2
    result = job['result']
    assert Path(result['path']).is_file() and Path(result['preview']).is_file()
    assert result['editable'] is True and result['shape_count'] == 1
    assert view.store.source['revision'] == result['revision'] == 1
    assert view.store.source['media_assets']


def test_minimized_timeline_keeps_pose_without_scheduling_preview(window):
    app, view = window
    view.seek(1.5)
    view.toggle_play()
    assert view.play_timer.isActive()
    view.showMinimized()
    app.processEvents()
    assert view.isMinimized() and not view.play_timer.isActive()
    playhead = view.playhead
    with patch.object(view, 'render_scene') as submit:
        view.live.setChecked(True)
        view._play_tick()
        view._auto_preview()
        assert view.playhead == playhead
        submit.assert_not_called()
        view.showNormal()
        app.processEvents()
        assert view.play_timer.isActive()
        assert abs((time.monotonic() - view._play_start) - playhead) < .3
    view.toggle_play()


def test_recorded_task_runs_across_native_window_and_background_process(window):
    app, view = window
    task = view.service.call('task.create', {'intent': 'Create an editable vector and record its actual Studio session',
        'operation': 'media.vector', 'args': {'width': 96, 'height': 64,
            'shapes': [{'type': 'rect', 'x': 4, 'y': 6, 'width': 70, 'height': 45, 'fill': '#2188cc'}]},
        'goal': {'record_process': True}})
    started = view.service.call('recording.status')
    assert started['provider'] == 'qt_widget' and started['status'] == 'recording'
    view.command_input.setPlainText(json.dumps({'name': 'task.run', 'args': {'task_id': task['id']}}))
    pulses = []
    timer = QTimer();timer.setInterval(10);timer.timeout.connect(lambda: pulses.append(time.monotonic()));timer.start()
    QTest.mouseClick(view.findChild(type(view.save_button), 'runCommand'), Qt.LeftButton)
    job = next(iter(view.export_jobs.values()))
    try:
        deadline = time.monotonic() + 90
        while job['status'] not in TERMINAL and time.monotonic() < deadline:
            app.processEvents();QTest.qWait(10)
        assert job['status'] == 'completed', job
        assert job['result']['status'] == 'completed'
        assert job['result']['acceptance']['status'] == 'accepted'
        assert len(pulses) >= 2
        recording = view.service.call('recording.status', {'session_id': started['id']})
        assert recording['status'] == 'completed' and recording['provider'] == 'qt_widget'
        assert recording['media']['validation']['decoded_frames'] > 0
        assert view.service.call('recording.verify', {'session_id': started['id'], 'required_provider': 'qt_window'})['passed']
        assert view.store.source['media_assets']
    finally:
        timer.stop()
        if job['status'] not in TERMINAL:view.cancel_export(job['id'])
        if view.service.recording.status().get('status') in {'recording','finalizing'}:view.service.recording.stop()


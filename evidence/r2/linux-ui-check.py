#!/usr/bin/env python3
"""Offscreen Qt functional check; no native rendering and no source edits."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--phase', choices=['write', 'reopen', 'relocated'], required=True)
    args = parser.parse_args()
    root, project, output = args.root.resolve(), args.project.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path[:0] = [str(root / 'app'), str(root / 'runtime/python')]
    os.environ['IMAGINERY_ROOT'] = str(root)
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QScrollArea
    from imaginery import __version__, ui
    from imaginery.store import ProjectStore, empty_project
    from imaginery.r2_filter import availability

    app = QApplication(['imaginery-r2-ui-functional-check'])
    app.setStyle('Fusion')
    app.setQuitOnLastWindowClosed(False)
    if args.phase == 'write':
        source = empty_project('Kiểm tra thiết lập video R2')
        source['render'].update(backend='mitsuba', device='cpu', width=64, height=48, spp=2)
        store = ProjectStore.create(project, source=source)
    else:
        store = ProjectStore.open(project)
    window = ui.StudioWindow(store, auto_render=False)
    window.live.setChecked(False)
    window.show()
    report = {'status': 'running', 'phase': args.phase, 'application_version': __version__,
              'qt_platform': app.platformName(), 'root': str(root), 'project': str(project),
              'python_executable': sys.executable, 'python_prefix': sys.prefix,
              'ui_module': str(Path(ui.__file__).resolve()),
              'ui_source_sha256': hashlib.sha256(Path(ui.__file__).read_bytes()).hexdigest(),
              'native_render_executed': False, 'checks': {}}
    started = time.monotonic()
    expected = {'video_width': 64, 'video_height': 48, 'video_spp': 12,
                'fps': 24, 'duration': .25, 'video_reconstruction': 'r2',
                'video_temporal_samples': 6, 'video_warmup_frames': 7}

    def read_disk():
        return json.loads((project / 'project.json').read_text(encoding='utf-8'))

    def wait_discovery():
        app.processEvents()
        if not window.device_refresh_button.isEnabled():
            if time.monotonic() - started > 90:
                finish(RuntimeError('Native device discovery timed out'))
                return
            QTimer.singleShot(25, wait_discovery)
            return
        perform()

    def perform():
        try:
            choices = [(window.video_reconstruction.itemText(index),
                        window.video_reconstruction.itemData(index))
                       for index in range(window.video_reconstruction.count())]
            assert choices == [('R2 temporal stability', 'r2'),
                               ('OIDN per frame', 'oidn'), ('Raw native samples', 'off')], choices
            report['checks']['visible_choices'] = choices
            if args.phase == 'write':
                assert window.video_reconstruction.currentData() == 'r2'
                assert window.video_temporal_samples.value() == 4
                assert window.video_warmup_frames.value() == 4
                report['checks']['new_project_defaults'] = {'reconstruction': 'r2', 'shutter_samples': 4, 'warmup_frames': 4}
                for key in ('video_width', 'video_height', 'video_spp', 'fps'):
                    window.export_fields[key].setValue(expected[key])
                window.export_duration.setValue(expected['duration'])
                window.video_temporal_samples.setValue(expected['video_temporal_samples'])
                window.video_warmup_frames.setValue(expected['video_warmup_frames'])
                persisted = []
                for mode in ['oidn', 'off', 'r2']:
                    window.video_reconstruction.setCurrentIndex(window.video_reconstruction.findData(mode))
                    window.export_save_button.click()
                    actual = read_disk()['exports']
                    for key, value in expected.items():
                        assert actual[key] == (mode if key == 'video_reconstruction' else value), (key, actual)
                    persisted.append({'mode': mode, 'source_revision': read_disk()['revision']})
                report['checks']['saved_via_real_button_and_reread_json'] = persisted
                window.camera_scalars['shutter'].setValue(.0125)
                camera_buttons = [item for item in window.findChildren(QPushButton) if item.text() == 'Apply camera']
                assert len(camera_buttons) == 1
                camera_buttons[0].click()
                assert read_disk()['camera']['shutter'] == .0125
                report['checks']['camera_shutter_saved_seconds'] = .0125
            else:
                actual = read_disk()['exports']
                for key, value in expected.items():
                    assert actual[key] == value, (key, actual[key], value)
                assert window.video_reconstruction.currentData() == expected['video_reconstruction']
                assert window.video_temporal_samples.value() == expected['video_temporal_samples']
                assert window.video_warmup_frames.value() == expected['video_warmup_frames']
                assert window.camera_scalars['shutter'].value() == .0125
                report['checks']['fresh_process_restored_controls'] = dict(expected, shutter_seconds=.0125)
                dispatched = []
                old_dialog, old_export = QFileDialog.getSaveFileName, window.start_export
                try:
                    QFileDialog.getSaveFileName = lambda *a, **k: (str(output / 'dispatch-only.mp4'), 'MP4 (*.mp4)')
                    window.start_export = lambda name, values: dispatched.append({'name': name, 'args': values})
                    actions = [action for action in window.findChildren(ui.QAction) if action.text() == 'Export timeline MP4…']
                    assert len(actions) == 1
                    actions[0].trigger()
                finally:
                    QFileDialog.getSaveFileName, window.start_export = old_dialog, old_export
                assert len(dispatched) == 1 and dispatched[0]['name'] == 'export.video'
                settings = dispatched[0]['args']['settings']
                for key, value in {'width': 64, 'height': 48, 'spp': 12, 'fps': 24,
                                   'duration': .25, 'reconstruction': 'r2',
                                   'temporal_samples': 6, 'warmup_frames': 7}.items():
                    assert settings[key] == value, (key, settings)
                report['checks']['export_menu_request_at_worker_boundary'] = dispatched[0]
                report['checks']['export_dispatch_scope'] = 'Actual menu action and persisted controls; file dialog and worker dispatch captured; no film render launched'
            assert not window.manager.list_jobs()
            assert not window.export_jobs
            window.main_split.setSizes([230, 880, 460])
            window.inspector_tabs.setCurrentIndex(3)
            app.processEvents()
            scroll = window.inspector_tabs.currentWidget()
            assert isinstance(scroll, QScrollArea)
            scroll.ensureWidgetVisible(window.export_save_button, 0, 20)
            app.processEvents()
            capture = window.grab()
            screenshot = output / (args.phase + '-ui.png')
            assert capture.save(str(screenshot))
            report['screenshot'] = str(screenshot)
            report['inspector_width'] = window.inspector_tabs.width()
            controls = {}
            for control in [window.video_reconstruction, window.video_temporal_samples,
                            window.video_warmup_frames, window.export_save_button]:
                position = control.mapTo(scroll.viewport(), control.rect().topLeft())
                rect = control.rect().translated(position)
                assert control.isVisibleTo(window) and scroll.viewport().rect().contains(rect), (control.objectName(), rect)
                controls[control.objectName()] = {'visible': True, 'width': rect.width(), 'height': rect.height()}
            report['checks']['controls_visible_after_scroll'] = controls
            report['window_dimensions'] = [capture.width(), capture.height()]
            report['checks']['native_helper'] = availability()
            assert report['checks']['native_helper']['available']
            assert Path(ui.__file__).resolve().is_relative_to(root)
            assert Path(sys.executable).resolve().is_relative_to(root)
            assert Path(sys.prefix).resolve().is_relative_to(root)
            report['checks']['native_library_path'] = os.environ.get('LD_LIBRARY_PATH')
            report['checks']['device_discovery_completed'] = True
            report['checks']['device_summary'] = window.device_info.text()
            report['checks']['source_file_sha256'] = hashlib.sha256((project / 'project.json').read_bytes()).hexdigest()
            report['status'] = 'passed'
            finish()
        except BaseException as exc:
            finish(exc)

    def finish(error=None):
        if error is not None:
            report.update(status='failed', error=str(error), traceback=traceback.format_exc())
        window.close()
        report['checks']['window_closed'] = not window.isVisible()
        report['seconds'] = time.monotonic() - started
        (output / (args.phase + '-ui.json')).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        QTimer.singleShot(0, lambda: app.exit(0 if report['status'] == 'passed' else 1))

    QTimer.singleShot(50, wait_discovery)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())

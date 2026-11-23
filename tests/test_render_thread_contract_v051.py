"""Actual native pool/request evidence through direct and public video routes."""
import copy
import json
import os
from pathlib import Path

import drjit as dr
import pytest

from imaginery.renderer import RendererError, render_snapshot
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project
from imaginery.video import export_video


def scene():
    source = empty_project('Native thread request')
    source['render'].update(backend='mitsuba', device='cpu', max_depth=4)
    source['camera'].update(aperture_radius=0, shutter=0,
                            position=[2, -3, 1.5], target=[0, 0, .5])
    source['entities'] = [{'id': 'ball', 'name': 'Ball', 'kind': 'sphere',
        'material': 'default', 'position': [0, 0, .5], 'rotation': [0, 0, 0],
        'scale': [1, 1, 1], 'visible': True, 'params': {'radius': .5}, 'geometry': {}}]
    return source


def settings(**extra):
    return {'width': 32, 'height': 24, 'spp': 2, 'batch_spp': 2,
            'aov': False, 'denoise': False, **extra}


def test_direct_native_request_is_observed_without_source_or_environment_changes(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '8')
    source = scene()
    source['render']['threads'] = 3
    original = copy.deepcopy(source)
    frame = render_snapshot(source, tmp_path, tmp_path / 'native', settings(threads=2))
    assert frame['status'] == 'completed' and frame['finite'] is True
    assert dr.thread_count() == frame['renderer']['thread_count'] == 2
    assert frame['renderer']['thread_configuration']['requested'] == 2
    assert frame['renderer']['thread_configuration']['request_source'] == 'settings'
    assert frame['renderer']['thread_configuration']['request_honored'] is True
    assert 'threads' not in frame['settings']
    assert source == original
    assert os.environ['IMAGINERY_RENDER_THREADS'] == '8'


def test_reused_native_runtime_honors_each_call_and_does_not_leak_request(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '4')
    source = scene()
    for index, requested in enumerate((2, 3, None)):
        opts = settings(**({'threads': requested} if requested is not None else {}))
        frame = render_snapshot(source, tmp_path, tmp_path / str(index), opts)
        expected = requested if requested is not None else 4
        assert frame['renderer']['thread_count'] == dr.thread_count() == expected
        assert frame['renderer']['thread_configuration']['requested'] == requested
        if index:
            assert frame['scene_audit']['scene_cache']['hit'] is True
    assert os.environ['IMAGINERY_RENDER_THREADS'] == '4'


def test_existing_worker_environment_limit_is_preserved_and_reported(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '2')
    frame = render_snapshot(scene(), tmp_path, tmp_path / 'capped', settings(threads=3))
    assert dr.thread_count() == frame['renderer']['thread_count'] == 2
    policy = frame['renderer']['thread_configuration']
    assert policy['requested'] == 3 and policy['environment_limit'] == 2
    assert policy['configured'] == 2 and policy['request_honored'] is False
    assert os.environ['IMAGINERY_RENDER_THREADS'] == '2'


@pytest.mark.parametrize('threads', [0, -1, True, 1.5, '2', float('nan')])
def test_invalid_thread_request_fails_before_native_output(tmp_path, threads):
    with pytest.raises(RendererError, match='threads must be'):
        render_snapshot(scene(), tmp_path, tmp_path / 'invalid', settings(threads=threads))
    assert not (tmp_path / 'invalid').exists()


@pytest.mark.parametrize('request_from_source', [False, True])
def test_public_video_forwards_each_native_frame_request(tmp_path, monkeypatch, request_from_source):
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '8')
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    source = scene()
    opts = settings(fps=2, duration=1, reconstruction='off', warmup_frames=0, keep_linear=True)
    if request_from_source:
        source['render']['threads'] = 2
    else:
        opts['threads'] = 2
    store = ProjectStore.create(tmp_path / 'project', source=source)
    service = StudioService(store)
    before = (store.project_dir / 'project.json').read_bytes()
    try:
        result = service.call('export.video', {'path': str(tmp_path / 'review.mp4'),
                                               'settings': opts, 'wait': True})
        assert result['status'] in ('completed', 'candidate'), result
        report = result['result']
        assert report['media_validation']['status'] == 'passed'
        assert report['completed_frames'] == 2 and report['settings']['threads'] == 2
        for row in report['frames']:
            frame = json.loads(Path(row['metadata']).read_text())
            assert frame['renderer']['thread_count'] == 2
            assert frame['renderer']['thread_configuration']['requested'] == 2
            assert frame['renderer']['thread_configuration']['request_honored'] is True
            assert 'threads' not in frame['settings']
            assert Path(frame['paths']['linear_exr']).is_file()
        assert (store.project_dir / 'project.json').read_bytes() == before
        assert os.environ['IMAGINERY_RENDER_THREADS'] == '8'
    finally:
        service.manager.close()


def test_motion_blur_subframes_keep_the_declared_pool(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '8')
    opts = settings(threads=2, fps=1, duration=1, shutter=.1, temporal_samples=2,
                    reconstruction='off', warmup_frames=0, keep_linear=True)
    result = export_video(scene(), tmp_path, tmp_path / 'shutter.mp4', opts)
    assert result['status'] == 'completed', result
    frame = json.loads(Path(result['frames'][0]['metadata']).read_text())
    assert len(frame['motion_blur']['samples']) == 2
    for sample in frame['motion_blur']['samples']:
        assert sample['renderer']['thread_count'] == 2
        assert sample['renderer']['thread_configuration']['requested'] == 2

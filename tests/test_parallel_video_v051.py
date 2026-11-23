"""Real raw-frame equivalence plus bounded ownership and recovery checks."""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from imaginery.jobs import _process_identity
from imaginery.parallel_video import validate_frame_workers
from imaginery.provenance import verify_retained
from imaginery.resource_pool import ResourcePool
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project
from imaginery.video import export_video


def scene():
    source = empty_project('Parallel raw native verification')
    source['seed'] = 183
    source['render'].update(backend='mitsuba', device='cpu', threads=1, max_depth=3, batch_spp=1)
    source['camera'].update(position=[2, -3, 1.5], target=[0, 0, .5],
                            aperture_radius=0, shutter=0, profile='neutral')
    source['entities'] = [{'id': 'ball', 'name': 'Moving ball', 'kind': 'sphere',
        'material': 'default', 'position': [0, 0, .5], 'rotation': [0, 0, 0],
        'scale': [1, 1, 1], 'visible': True, 'params': {'radius': .4}, 'geometry': {}}]
    source['timeline']['tracks'] = [{'target': 'ball', 'property': 'position', 'keyframes': [
        {'time': 0, 'value': [-.4, 0, .5]}, {'time': 1, 'value': [.4, 0, .5]}]}]
    return source


def settings(**extra):
    return {'width': 64, 'height': 48, 'spp': 4, 'batch_spp': 1, 'fps': 4, 'duration': 1,
        'backend': 'mitsuba', 'device': 'cpu', 'threads': 1, 'max_depth': 3,
        'reconstruction': 'off', 'temporal_samples': 1, 'shutter': 0,
        'warmup_frames': 0, 'keep_linear': True, 'aov': False, **extra}


@pytest.fixture(autouse=True)
def resource_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '1')
    monkeypatch.setenv('OPENBLAS_NUM_THREADS', '1')


def test_public_parallel_raw_frames_match_sequential_exr_png_and_clocks(tmp_path):
    store = ProjectStore.create(tmp_path / 'project', source=scene())
    original = (store.project_dir / 'project.json').read_bytes()
    service = StudioService(store)
    results = []
    try:
        for workers, name in [(1, 'sequential'), (2, 'parallel')]:
            result = service.call('export.video', {'path': str(tmp_path / (name + '.mp4')),
                'settings': settings(frame_workers=workers), 'wait': True, 'timeout': 180})
            assert result['status'] in ('completed', 'candidate'), result
            results.append(result['result'])
    finally:
        service.manager.close()
    assert (store.project_dir / 'project.json').read_bytes() == original
    for first, second in zip(results[0]['frames'], results[1]['frames']):
        a = json.loads(Path(first['metadata']).read_text())
        b = json.loads(Path(second['metadata']).read_text())
        assert a['settings'] == b['settings']
        assert first['index'] == second['index']
        assert first['time'] == second['time'] == first['index'] / 4
        assert first['camera'] == second['camera']
        assert first['sha256'] == second['sha256']
        for channel in ('linear_exr', 'png'):
            assert Path(a['paths'][channel]).read_bytes() == Path(b['paths'][channel]).read_bytes()
        assert b['renderer']['thread_count'] == b['renderer']['thread_configuration']['requested'] == 1
        assert b['renderer']['thread_configuration']['request_honored'] is True
        for record in (first, second):
            verify_retained(record['retained_compiled_manifest'])
        aa = json.loads(Path(a['paths']['snapshot']).read_text())
        bb = json.loads(Path(b['paths']['snapshot']).read_text())
        for key in ('entities', 'camera', 'timeline', 'source_hash', 'compiler_hash'):
            assert aa[key] == bb[key], key
        admission = json.loads(Path(b['video_execution']['resource_admission']).read_text())
        assert admission['lease']['resources']['cpu'] == 1
        assert admission['lease']['resources']['ram_bytes'] > 0
    assert len({row['sha256'] for row in results[0]['frames']}) == 4
    assert results[0]['settings'] == results[1]['settings']
    execution = results[1]['frame_execution']['attempts'][0]
    assert execution['maximum_live_children'] == 2
    assert execution['maximum_outstanding_frames'] == 2
    assert all(row['status'] == 'completed' and row['exit_code'] == 0 for row in execution['workers'])
    assert results[1]['media_validation']['decoded_frames'] == 4
    assert ResourcePool().status()['leases'] == {}


def test_parallel_cancel_retires_children_and_resumes_only_committed_prefix(tmp_path):
    source, cancel, output = scene(), tmp_path / 'cancel', tmp_path / 'resume.mp4'
    def stop(event):
        if event.get('phase') == 'video' and event['completed'] == 1:
            cancel.touch()
    first = export_video(source, tmp_path, output, settings(frame_workers=2), cancel, stop)
    assert first['status'] == 'cancelled' and first['completed_frames'] == 1
    kept = copy.deepcopy(first['frames'][0])
    png = tmp_path / 'resume-frames/frame_000000.png'
    original = png.read_bytes()
    assert all(_process_identity(row['pid']) is None for row in first['frame_execution']['attempts'][0]['workers'])
    assert ResourcePool().status()['leases'] == {}
    cancel.unlink()
    final = export_video(source, tmp_path, output, settings(frame_workers=2, resume=True))
    assert final['status'] == 'completed' and final['completed_frames'] == 4
    assert final['frames'][0] == kept and png.read_bytes() == original
    assert [row['index'] for row in final['frames']] == list(range(4))
    assert final['resume_count'] == 1
    assert len(final['frame_execution']['attempts']) == 2
    assert ResourcePool().status()['leases'] == {}


def test_real_child_renderer_failure_propagates_without_frame_publication(tmp_path):
    source = scene()
    source['materials']['default']['type'] = 'unregistered-native-bsdf'
    with pytest.raises(RuntimeError, match='Parallel frame .* failed'):
        export_video(source, tmp_path, tmp_path / 'failed.mp4', settings(frame_workers=2))
    sequence = json.loads((tmp_path / 'failed-frames/sequence.json').read_text())
    assert sequence['status'] == 'failed' and sequence['completed_frames'] == 0
    assert not (tmp_path / 'failed.mp4').exists()
    results = list((tmp_path / 'failed-frames/parallel-attempts').glob('*/render_*/worker-result.json'))
    assert results and any(json.loads(p.read_text()).get('status') == 'failed' for p in results)
    assert ResourcePool().status()['leases'] == {}


def test_impossible_aggregate_cpu_admission_starts_no_children(tmp_path):
    ResourcePool(capacity={'cpu': 2, 'ram_bytes': 6000000000, 'vram_bytes': 0})
    with pytest.raises(ValueError, match='CPU capacity'):
        export_video(scene(), tmp_path, tmp_path / 'capacity.mp4', settings(frame_workers=2))
    sequence = json.loads((tmp_path / 'capacity-frames/sequence.json').read_text())
    assert sequence['status'] == 'failed' and sequence['completed_frames'] == 0
    assert not (tmp_path / 'capacity-frames/parallel-attempts').exists()
    assert ResourcePool().status()['leases'] == {}


@pytest.mark.parametrize('workers, mode, samples, shutter, overrides', [
    (True, 'off', 1, 0, {}), (5, 'off', 1, 0, {}),
    (2, 'r2', 1, 0, {}), (2, 'oidn', 1, 0, {}),
    (2, 'off', 2, 0, {}), (2, 'off', 1, .1, {}),
    (2, 'off', 1, 0, {'device': 'gpu'}),
    (2, 'off', 1, 0, {'backend': 'auto'}),
])
def test_unsupported_parallel_modes_fail_explicitly(workers, mode, samples, shutter, overrides):
    with pytest.raises(ValueError):
        validate_frame_workers(workers, settings(**overrides), mode, samples, shutter)

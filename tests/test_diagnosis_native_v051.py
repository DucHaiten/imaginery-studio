"""Actual isolated native probes and their target-free measurement boundary."""
import copy
import json
import os
from pathlib import Path

import pytest

from imaginery.capabilities import ToolFactory
from imaginery.diagnosis_render_worker import run, validate_measurements, validate_render
from imaginery.provenance import file_sha256
from imaginery.store import ProjectStore, atomic_json, digest, empty_project


CAMERA = {'position': [0, -3, .25], 'target': [0, 0, .25], 'up': [0, 0, 1],
          'fov': 45, 'exposure': 0, 'aperture_radius': 0, 'shutter': 0,
          'profile': 'neutral', 'grain': 0, 'distortion': 0, 'chromatic_aberration': 0}
RENDER = {'camera': CAMERA, 'settings': {'width': 32, 'height': 32, 'spp': 8,
          'seed': 719, 'max_depth': 3, 'batch_spp': 8}}
MEASUREMENTS = [{'id': name, 'roi': [0, 0, 32, 32], 'metric': metric} for name, metric in
                [('full', 'mean_linear_luminance'), ('red', 'mean_linear_red'),
                 ('green', 'mean_linear_green'), ('blue', 'mean_linear_blue')]]


def source_scene():
    source = empty_project('Native diagnosis fixture')
    source['materials']['default'].update(type='diffuse', base_color=[.8, .1, .1])
    source['entities'] = [
        {'id': 'subject', 'kind': 'box', 'material': 'default', 'position': [0, 0, .25],
         'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True, 'params': {'size': [1, .5, 1]}},
        {'id': 'floor', 'kind': 'mesh', 'material': 'default', 'position': [0, 0, -.5],
         'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'visible': True,
         'params': {'source_mesh': {'vertices': [[-3, -3, 0], [3, -3, 0], [3, 3, 0], [-3, 3, 0]],
                                    'faces': [[0, 1, 2], [0, 2, 3]]}}},
    ]
    source['environment'] = {'type': 'constant', 'color': [0, 0, 0], 'strength': 0}
    source['lights'] = [{'id': 'key', 'type': 'point', 'position': [0, -2, 2],
                         'rotation': [0, 0, 0], 'scale': [1, 1, 1],
                         'color': [1, 1, 1], 'intensity': 30}]
    source['camera'] = copy.deepcopy(CAMERA)
    return source


@pytest.fixture(scope='module')
def native_probes(tmp_path_factory):
    folder = tmp_path_factory.mktemp('native-diagnosis')
    store = ProjectStore.create(folder / 'project', source=source_scene())
    path = folder / 'retained-source.json'
    atomic_json(path, store.snapshot())
    before = file_sha256(path)
    request = {'source': str(path), 'project_dir': str(store.project_dir), 'patch': None,
               'points': [{'id': 'center', 'entity_id': 'subject', 'local_point': [0, 0, 0]}],
               'measurements': copy.deepcopy(MEASUREMENTS), 'render': copy.deepcopy(RENDER),
               'output_dir': str(folder / 'baseline')}
    worker = Path(__file__).resolve().parents[1] / 'app/imaginery/diagnosis_render_worker.py'
    factory = ToolFactory(store)
    results = {}
    for name, patch in [
        ('baseline', None),
        ('light', {'target': 'light:key', 'field': 'intensity', 'value': 60}),
        ('material', {'target': 'material:default', 'field': 'base_color', 'value': [.1, .8, .1]}),
        ('geometry', {'target': 'entity:subject', 'field': 'params.size', 'value': [1.8, .5, 1]}),
    ]:
        args = {**copy.deepcopy(request), 'patch': patch, 'output_dir': str(folder / name)}
        output, receipt = factory._run(worker, args, timeout=120,
                                      resources={'cpu': 2, 'ram_bytes': 1500000000})
        results[name] = {'output': output, 'receipt': receipt, 'request': args}
    return {'results': results, 'source': path, 'source_before': before, 'store': store,
            'folder': folder, 'request': request, 'worker': worker, 'factory': factory}


def test_actual_native_light_material_and_geometry_interventions(native_probes):
    results = native_probes['results']
    original = results['baseline']['output']['values']
    light = results['light']['output']['values']
    material = results['material']['output']['values']
    geometry = results['geometry']['output']['values']
    assert original['full'] > 0
    # Transport is linear in the one source's intensity at the same sample
    # paths. This is an independent physical witness, not a stored answer.
    assert light['full'] == pytest.approx(2 * original['full'], rel=1e-6)
    assert material['red'] < original['red'] / 2
    assert material['green'] > original['green'] * 2
    assert abs(geometry['full'] - original['full']) > original['full'] * .1
    assert all(result['output']['points']['center'] == [0., 0., .25] for result in results.values())


def test_worker_has_actual_process_and_hash_bound_raw_measurements(native_probes):
    from PIL import Image
    results = native_probes['results']
    expected_conditions = results['baseline']['output']['render_conditions_sha256']
    for result in results.values():
        output, receipt = result['output'], result['receipt']
        assert output['process_id'] != os.getpid()
        assert receipt['worker_admission']['worker_pid'] == output['process_id']
        assert output['prediction_or_target_received'] is False
        assert output['received_fields'] == sorted(result['request'])
        assert output['native_provider']['backend'] == 'mitsuba'
        assert output['native_provider']['device_type'] == 'cpu'
        assert output['native_provider']['thread_count'] == receipt['resource_admission']['resources']['cpu']
        assert output['render_conditions_sha256'] == expected_conditions
        assert output['source_sha256'] == native_probes['source_before']
        assert output['frame_camera'] == CAMERA
        assert output['frame_settings']['denoise'] is False
        assert output['frame_settings']['spp'] == 8
        assert set(a['kind'] for a in output['artifacts']) >= {'png', 'linear_exr', 'frame', 'measurement', 'dependencies'}
        for artifact in output['artifacts']:
            assert file_sha256(artifact['path']) == artifact['sha256']
            assert Path(artifact['path']).stat().st_size == artifact['bytes']
        assert Image.open(output['image_path']).size == (32, 32)
        frame_path = next(a['path'] for a in output['artifacts'] if a['kind'] == 'frame')
        frame = json.loads(Path(frame_path).read_text())
        assert frame['sampling']['complete_pixel_samples'] == 32 * 32 * 8
        assert frame['renderer']['device_selection']['hardware_render_verified'] is True


def test_compilation_and_candidate_writes_stay_in_private_probe(native_probes):
    store = native_probes['store']
    assert file_sha256(native_probes['source']) == native_probes['source_before']
    assert store.snapshot() == json.loads(native_probes['source'].read_text())
    assert not list((store.project_dir / 'geometry').iterdir())
    for result in native_probes['results'].values():
        output = Path(result['request']['output_dir'])
        compiled = list((output / 'input' / 'geometry').glob('mesh-*.ply'))
        assert compiled, 'The inline mesh must be compiled under the isolated root'
        assert all(Path(a['path']).is_relative_to(output) for a in result['output']['artifacts'])
        assert digest(json.loads((output / 'source.json').read_text())) == result['output']['intervened_source_sha256']


def test_frozen_camera_survives_evaluated_source_camera_track(native_probes):
    folder = native_probes['folder']
    source = json.loads(native_probes['source'].read_text())
    source['timeline'].update(evaluate=True, time=.5, tracks=[{
        'target': 'camera', 'property': 'position', 'interpolation': 'linear',
        'keyframes': [{'time': 0, 'value': [9, 9, 9]}, {'time': 1, 'value': [10, 10, 10]}]}])
    path = folder / 'camera-timeline-source.json'; atomic_json(path, source)
    request = {**copy.deepcopy(native_probes['request']), 'source': str(path),
               'output_dir': str(folder / 'camera-timeline')}
    request['render']['time'] = .25
    output, _ = native_probes['factory']._run(native_probes['worker'], request,
        timeout=120, resources={'cpu': 2, 'ram_bytes': 1500000000})
    assert output['frame_camera'] == CAMERA
    assert output['values'] == native_probes['results']['baseline']['output']['values']
    assert output['render_conditions']['timeline']['time'] == .25
    assert output['evaluated_time_s'] == .25
    assert output['timeline_evaluated'] is True


def test_disabled_timeline_keeps_authored_geometry_despite_explicit_time_and_tracks(native_probes):
    folder = native_probes['folder']
    source = json.loads(native_probes['source'].read_text())
    source['timeline'].update(evaluate=False, time=.75, tracks=[{
        'target': 'subject', 'property': 'position', 'interpolation': 'linear',
        'keyframes': [{'time': 0, 'value': [2, 0, .25]}, {'time': 1, 'value': [3, 0, .25]}]}])
    path = folder / 'authored-geometry-source.json'; atomic_json(path, source)
    request = {**copy.deepcopy(native_probes['request']), 'source': str(path),
               'output_dir': str(folder / 'authored-geometry')}
    request['render'].update(time=1., evaluate=False)
    output, _ = native_probes['factory']._run(native_probes['worker'], request,
        timeout=120, resources={'cpu': 2, 'ram_bytes': 1500000000})
    assert output['points']['center'] == [0., 0., .25]
    assert output['values'] == native_probes['results']['baseline']['output']['values']
    assert output['render_conditions']['timeline']['time'] == 1.
    assert output['evaluated_time_s'] == 1.
    assert output['timeline_evaluated'] is False


@pytest.mark.parametrize('addition', [{'hypotheses': []}, {'expected': 1}, {'predictions': {}}])
def test_worker_rejects_predictor_or_answer_fields_before_render(tmp_path, addition):
    request = {'source': '/missing', 'project_dir': '/missing', 'patch': None,
               'points': [], 'measurements': [], 'render': {}, 'output_dir': str(tmp_path / 'probe'), **addition}
    with pytest.raises(ValueError, match='undeclared data'):
        run(request)
    assert not (tmp_path / 'probe').exists()


@pytest.mark.parametrize('roi', [[-1, 0, 8, 8], [0, 0, 0, 8], [30, 0, 3, 3], [0, 0, 32., 32]])
def test_roi_is_never_clamped_or_resized_to_make_it_pass(roi):
    render = validate_render(RENDER)
    with pytest.raises(ValueError, match='ROI'):
        validate_measurements([{'id': 'bad', 'roi': roi, 'metric': 'mean_linear_luminance'}], render)


@pytest.mark.parametrize('settings', [{'width': 513}, {'spp': 129}, {'max_depth': -1},
                                      {'seed': True}, {'backend': 'auto'}, {'denoise': True},
                                      {'exposure': 3}, {'device': 'cuda'}, {'batch_spp': 129}])
def test_render_budget_and_raw_sampling_contract_reject_unsupported_changes(settings):
    with pytest.raises(ValueError):
        validate_render({'camera': CAMERA, 'settings': {**RENDER['settings'], **settings}})


def test_measurement_targets_never_enter_native_worker():
    with pytest.raises(ValueError, match='targets and hypotheses'):
        validate_measurements([{**MEASUREMENTS[0], 'bounds': [0, 1]}], validate_render(RENDER))


@pytest.mark.parametrize('time', [-1, True, float('nan'), float('inf'), '1'])
def test_probe_time_is_an_explicit_finite_measurement_condition(time):
    with pytest.raises(ValueError, match='time'):
        validate_render({**RENDER, 'time': time})


@pytest.mark.parametrize('evaluate', ['false', 0, 1, None, []])
def test_probe_evaluation_mode_requires_a_boolean(evaluate):
    with pytest.raises(ValueError, match='evaluate'):
        validate_render({**RENDER, 'evaluate': evaluate})


def test_probe_evaluation_default_keeps_source_mode_unless_time_is_explicit():
    source = source_scene(); source['timeline']['evaluate'] = True
    assert validate_render(RENDER, source)['evaluate'] is True
    source['timeline']['evaluate'] = False
    assert validate_render(RENDER, source)['evaluate'] is False
    assert validate_render({**RENDER, 'time': 0}, source)['evaluate'] is True
    assert validate_render({**RENDER, 'time': 0, 'evaluate': False}, source)['evaluate'] is False


def test_old_probe_output_cannot_be_overwritten(native_probes, monkeypatch):
    monkeypatch.setenv('OMP_NUM_THREADS', '2')
    request = copy.deepcopy(native_probes['request'])
    with pytest.raises(FileExistsError):
        run(request)


def test_larger_batch_cap_keeps_the_exact_total_native_sample_count(native_probes):
    request = copy.deepcopy(native_probes['request'])
    request['render']['settings'].update(spp=4, batch_spp=8)
    request['output_dir'] = str(native_probes['folder'] / 'partial-final-batch')
    output, _ = native_probes['factory']._run(native_probes['worker'], request,
        timeout=120, resources={'cpu': 2, 'ram_bytes': 1500000000})
    frame_path = next(a['path'] for a in output['artifacts'] if a['kind'] == 'frame')
    frame = json.loads(Path(frame_path).read_text())
    assert output['frame_settings']['spp'] == 4
    assert output['frame_settings']['batch_spp'] == 8
    assert frame['sampling']['complete_pixel_samples'] == 32 * 32 * 4
    assert frame['sampling']['native_batches'] == 1


def test_single_cpu_allocation_fails_before_loading_or_starting_native_work(tmp_path, monkeypatch):
    monkeypatch.setenv('OMP_NUM_THREADS', '1')
    monkeypatch.setenv('IMAGINERY_RENDER_THREADS', '8')
    request = {'source': '/missing', 'project_dir': '/missing', 'patch': None,
               'points': [], 'measurements': [], 'render': {}, 'output_dir': str(tmp_path / 'probe')}
    import builtins
    original_import = builtins.__import__
    def forbid_native_import(name, *args, **kwargs):
        if name in {'numpy', 'imaginery.renderer', 'imaginery.snapshot', 'imaginery.physics'}:
            raise AssertionError('Native module was loaded before rejecting the unsupported allocation')
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', forbid_native_import)
    with pytest.raises(ValueError, match='at least two admitted CPU threads'):
        run(request)
    assert not (tmp_path / 'probe').exists()

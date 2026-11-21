"""Measured, resumable native Monte Carlo convergence.

Every level is rendered twice with independent random streams.  Acceptance uses
unexposed linear EXR pixels, both inter-stream error and changes between sample
levels, for every requested region.  The encoded display image is never used as
a convergence measurement.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import numpy as np

from .file_lock import exclusive_file_lock
from .provenance import file_sha256, freeze_source, source_basis, verify_retained
from .store import atomic_json, digest

TERMINAL = {'converged', 'budget_exhausted', 'cancelled', 'failed', 'interrupted'}


def _positive(value, name, *, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(name + ' must be positive and finite')
    if integer and int(value) != value:
        raise ValueError(name + ' must be an integer')
    return int(value) if integer else float(value)


def _read_rgb(path):
    # Bitmap I/O does not create a second render scene or select a GPU variant.
    import mitsuba as mi
    pixels = np.array(mi.Bitmap(str(path)), dtype=np.float64)
    if pixels.ndim != 3 or pixels.shape[2] < 3 or not np.isfinite(pixels).all():
        raise ValueError('Invalid native linear RGB radiance: ' + str(path))
    return pixels[:, :, :3]


def radiance_metrics(first, second, mask, *, absolute_floor=0.001):
    """Region statistics in the renderer's linear-radiance working units."""
    first = np.asarray(first, dtype=float)
    second = np.asarray(second, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    if first.shape != second.shape or first.shape[:2] != mask.shape or first.shape[-1] != 3:
        raise ValueError('Radiance arrays and ROI dimensions must match')
    if not mask.any() or not np.isfinite(first).all() or not np.isfinite(second).all():
        raise ValueError('ROI is empty or radiance is nonfinite')
    a, b = first[mask], second[mask]
    error = np.sqrt(np.mean((a - b) ** 2, axis=1))
    luminance = ((a + b) * 0.5) @ np.array([.2126, .7152, .0722])
    scale = max(float(np.sqrt(np.mean(luminance ** 2))), float(absolute_floor))
    return {
        'pixel_count': int(mask.sum()),
        'rmse': float(np.sqrt(np.mean(error ** 2))),
        'relative_rmse': float(np.sqrt(np.mean(error ** 2)) / scale),
        'p95_absolute_error': float(np.quantile(error, .95)),
        'p99_absolute_error': float(np.quantile(error, .99)),
        'maximum_absolute_error': float(error.max()),
        'mean_luminance': float(luminance.mean()),
        'normalization_rms_luminance': scale,
    }


def _validate_request(request, source):
    request = copy.deepcopy(request)
    settings = {**source.get('render', {}), **request.get('settings', {})}
    width = _positive(settings.get('width', 960), 'width', integer=True)
    height = _positive(settings.get('height', 540), 'height', integer=True)
    settings.update(width=width, height=height, denoise=False)
    # AOVs are optional; the native linear EXR is always the measurement source.
    settings.setdefault('aov', False)
    initial = _positive(request.get('initial_spp', 8), 'initial_spp', integer=True)
    maximum = _positive(request.get('max_spp', 1024), 'max_spp', integer=True)
    growth = _positive(request.get('growth', 2), 'growth')
    if growth <= 1 or maximum <= initial:
        raise ValueError('Convergence needs increasing sampling levels and max_spp > initial_spp')
    seeds = request.get('seeds', [int(settings.get('seed', 1)), (int(settings.get('seed', 1)) + 2147483647) & 0xFFFFFFFF])
    if not isinstance(seeds, list) or len(seeds) != 2 or any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in seeds) or seeds[0] == seeds[1]:
        raise ValueError('Exactly two distinct unsigned 32-bit seeds are required')
    thresholds = {'relative_rmse': .03, 'p95_absolute_error': .02, **request.get('thresholds', {})}
    if not thresholds or set(thresholds) - {'relative_rmse', 'rmse', 'p95_absolute_error', 'p99_absolute_error', 'maximum_absolute_error'}:
        raise ValueError('Unknown or empty convergence thresholds')
    for key, value in thresholds.items():
        _positive(value, 'threshold ' + key)
    regions = request.get('regions') or [{'id': 'full_frame', 'rect': [0, 0, width, height]}]
    ids = [region.get('id') for region in regions]
    if any(not isinstance(value, str) or not value for value in ids) or len(ids) != len(set(ids)):
        raise ValueError('Convergence regions need unique nonempty IDs')
    for region in regions:
        if ('rect' in region) == ('mask_path' in region):
            raise ValueError('Each region needs exactly one pixel rectangle or binary mask')
        if 'rect' in region:
            rect = region['rect']
            if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
                raise ValueError('ROI rect must be integer [x, y, width, height]')
            x, y, w, h = rect
            if x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > width or y+h > height:
                raise ValueError('ROI rectangle lies outside the render')
        for key, value in region.get('thresholds', {}).items():
            if key not in thresholds:
                raise ValueError('Region threshold key must be declared globally')
            _positive(value, 'region threshold ' + key)
    consecutive = _positive(request.get('consecutive_levels', 2), 'consecutive_levels', integer=True)
    if consecutive < 2:
        raise ValueError('Raw convergence requires passing measurements across two sample increases')
    return {
        'settings': settings, 'initial_spp': initial, 'max_spp': maximum, 'growth': growth,
        'seeds': seeds, 'thresholds': thresholds, 'regions': regions,
        'absolute_floor': _positive(request.get('absolute_floor', .001), 'absolute_floor'),
        'max_seconds': _positive(request.get('max_seconds', 3600), 'max_seconds'),
        'max_pixel_samples': _positive(request.get('max_pixel_samples', width*height*maximum*8), 'max_pixel_samples', integer=True),
        'consecutive_levels': consecutive,
    }


class ConvergenceRunner:
    def __init__(self, store, manager=None):
        self.store = store
        self.manager = manager
        self.root = store.project_dir / 'convergence'
        self.root.mkdir(parents=True, exist_ok=True)

    def _folder(self, run_id):
        if not re.fullmatch(r'convergence_[a-f0-9]{12}', str(run_id)):
            raise ValueError('Invalid convergence run ID')
        return self.root / run_id

    def _state(self, folder):
        return json.loads((folder / 'state.json').read_text(encoding='utf-8'))

    def _save(self, folder, value):
        atomic_json(folder / 'state.json', value)

    def start(self, request=None, *, wait=False):
        request = dict(request or {})
        self.store.refresh()
        original = self.store.snapshot()
        config = _validate_request(request, original)
        run_id = 'convergence_' + uuid.uuid4().hex[:12]
        folder = self._folder(run_id)
        folder.mkdir()
        retained = freeze_source(original, self.store.project_dir, folder / 'input')
        verify_retained(retained['manifest_path'])
        atomic_json(folder / 'source.json', retained['source'])
        for index, region in enumerate(config['regions']):
            if 'mask_path' in region:
                from PIL import Image
                path = self.store.resolve(region['mask_path'])
                mask = np.asarray(Image.open(path).convert('L')) > 0
                if mask.shape != (config['settings']['height'], config['settings']['width']) or not mask.any():
                    raise ValueError('ROI mask must match render dimensions and contain pixels')
                target = folder / ('roi_%03d.png' % index)
                Image.fromarray(mask.astype(np.uint8)*255).save(target)
                region['mask_path'] = str(target)
                region['mask_sha256'] = file_sha256(target)
        atomic_json(folder / 'request.json', config)
        state = {'schema_version': 1, 'id': run_id, 'kind': 'raw_radiance_convergence',
                 'status': 'queued', 'project_dir': str(self.store.project_dir), 'input_basis': retained['basis'],
                 'input_manifest': retained['manifest_path'], 'request_hash': digest(config),
                 'created_at': time.time(), 'started_at': None, 'finished_at': None,
                 'owner_pid': None, 'owner_identity': None, 'attempt': 1, 'stages': [],
                 'pixel_samples_spent': 0, 'thresholds_met': False, 'error': None,
                 'measurement_space': 'native linear EXR RGB before exposure, display transform, denoising or reconstruction'}
        self._save(folder, state)
        if wait:
            return self._execute(folder)
        self._launch(folder)
        return self.status(run_id)

    def run(self, request=None):
        request = dict(request or {})
        return self.start(request, wait=bool(request.pop('wait', True)))

    def _launch(self, folder):
        from .jobs import _process_identity
        from .process_utils import process_group_options
        env = dict(os.environ)
        env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys([str(Path(__file__).parents[1])] + [p for p in sys.path if p]))
        with (folder / 'owner.log').open('a', encoding='utf-8') as log:
            process = subprocess.Popen([sys.executable, '-m', 'imaginery.convergence', '--run', str(folder)],
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, **process_group_options())
        state = self._state(folder)
        state.update(owner_pid=process.pid, owner_identity=_process_identity(process.pid))
        self._save(folder, state)
        (folder / ('start-%d.request' % state['attempt'])).touch()

    def status(self, run_id):
        from .jobs import owner_alive
        folder = self._folder(run_id)
        state = self._state(folder)
        self.store.refresh()
        state['is_current'] = source_basis(self.store.snapshot(), self.store.project_dir)['fingerprint'] == state['input_basis']['fingerprint']
        state['owner_alive'] = owner_alive(state)
        if state['status'] not in TERMINAL and state.get('owner_pid') and state['owner_alive'] is False:
            state['status'] = 'interrupted'
        state['report_path'] = str(folder / 'state.json')
        return state

    def cancel(self, run_id):
        folder = self._folder(run_id)
        state = self._state(folder)
        if state['status'] not in TERMINAL:
            (folder / ('cancel-%d.request' % state['attempt'])).touch()
        return self.status(run_id)

    def resume(self, run_id, *, wait=False, max_spp=None, max_seconds=None):
        folder = self._folder(run_id)
        with exclusive_file_lock(folder / 'resume.lock'):
            state = self.status(run_id)
            if state['status'] not in TERMINAL:
                raise ValueError('Cannot resume a running convergence owner')
            if not state['is_current']:
                raise ValueError('Cannot resume: source, dependencies or implementation changed')
            self.verify(run_id, require_converged=False)
            if state['status'] == 'converged':
                return state
            config = json.loads((folder / 'request.json').read_text())
            if max_spp is not None:
                if _positive(max_spp, 'max_spp', integer=True) < config['max_spp']:
                    raise ValueError('Resume cannot reduce max_spp')
                config['max_spp'] = int(max_spp)
            if max_seconds is not None:
                config['max_seconds'] = _positive(max_seconds, 'max_seconds')
            atomic_json(folder / ('attempt-%d.json' % state['attempt']), state)
            state.update(status='queued', attempt=state['attempt']+1, owner_pid=None, owner_identity=None,
                         finished_at=None, error=None, request_hash=digest(config))
            atomic_json(folder / 'request.json', config)
            self._save(folder, state)
        if wait:
            return self._execute(folder)
        self._launch(folder)
        return self.status(run_id)

    def _masks(self, config):
        from PIL import Image
        masks = []
        width, height = config['settings']['width'], config['settings']['height']
        for region in config['regions']:
            if 'rect' in region:
                mask = np.zeros((height, width), dtype=bool)
                x, y, w, h = region['rect']; mask[y:y+h, x:x+w] = True
            else:
                if file_sha256(region['mask_path']) != region['mask_sha256']:
                    raise ValueError('Convergence ROI mask changed')
                mask = np.asarray(Image.open(region['mask_path']).convert('L')) > 0
            masks.append(mask)
        return masks

    def _execute(self, folder):
        from .jobs import RenderManager, _process_identity
        owned_manager = self.manager is None
        manager = self.manager or RenderManager(self.store.project_dir)
        state = self._state(folder)
        config = json.loads((folder / 'request.json').read_text())
        source = json.loads((folder / 'source.json').read_text())
        cancel = folder / ('cancel-%d.request' % state['attempt'])
        start = time.monotonic()
        state.update(status='running', owner_pid=os.getpid(), owner_identity=_process_identity(os.getpid()), started_at=time.time())
        self._save(folder, state)
        active_job = None
        try:
            verify_retained(state['input_manifest'])
            masks = self._masks(config)
            previous = None
            previous_streams = [None, None]
            previous_spp = 0
            if state['stages']:
                final = state['stages'][-1]
                previous_streams = [_read_rgb(item['linear_exr']) for item in final['samples']]
                previous = np.mean(previous_streams, axis=0)
                previous_spp = final['spp']
                spp = min(config['max_spp'], max(final['spp']+1, math.ceil(final['spp']*config['growth'])))
                if final['spp'] >= config['max_spp'] and not state.get('partial_stage'):
                    state['status'] = 'budget_exhausted'
                    return state
            else:
                spp = config['initial_spp']
            if state.get('partial_stage'):
                spp = state['partial_stage']['spp']
            consecutive = 0
            for completed in reversed(state['stages']):
                if not completed['passed']: break
                consecutive += 1
            while spp <= config['max_spp']:
                if cancel.exists():
                    raise InterruptedError('Convergence cancelled')
                partial = state.get('partial_stage', {'spp': spp, 'samples': []})
                if partial['spp'] != spp:
                    raise ValueError('Partial convergence checkpoint has a different sampling level')
                increment = spp-previous_spp
                work = (2-len(partial['samples'])) * increment * config['settings']['width'] * config['settings']['height']
                if time.monotonic()-start >= config['max_seconds'] or state['pixel_samples_spent']+work > config['max_pixel_samples']:
                    state.update(status='budget_exhausted', budget_reason='time or total pixel sample admission')
                    break
                samples = copy.deepcopy(partial['samples'])
                arrays = [_read_rgb(sample['linear_exr']) for sample in samples]
                for stream_index, stream_seed in enumerate(config['seeds']):
                    if any(sample['stream_seed']==stream_seed for sample in samples):
                        continue
                    seed = (stream_seed+len(state['stages'])*2654435761) & 0xFFFFFFFF
                    used={sample['seed'] for completed in state['stages'] for sample in completed['samples']}
                    used.update(sample['seed'] for sample in samples)
                    while seed in used:seed=(seed+1)&0xFFFFFFFF
                    settings = {**config['settings'], 'spp': increment, 'seed': seed, 'denoise': False}
                    active_job = manager.submit(source, self.store.project_dir, settings)
                    state['active_job_id'] = active_job
                    self._save(folder, state)
                    while True:
                        job = manager.status(active_job)
                        if job['status'] in {'completed', 'completed_stale', 'failed', 'cancelled', 'interrupted'}:
                            break
                        if cancel.exists() or time.monotonic()-start >= config['max_seconds']:
                            manager.cancel(active_job)
                            manager.wait(active_job, timeout=15)
                            if cancel.exists():
                                raise InterruptedError('Convergence cancelled')
                            raise TimeoutError('Convergence wall-clock budget exhausted')
                        time.sleep(.03)
                    job = manager.wait(active_job, timeout=15)
                    active_job = None
                    if job['status'] not in {'completed', 'completed_stale'}:
                        raise RuntimeError('Native convergence render failed: ' + str(job.get('error') or job['status']))
                    result = job['result']
                    if result.get('settings', {}).get('denoise'):
                        raise ValueError('Convergence producer unexpectedly enabled denoising')
                    batch_path = result['paths']['linear_exr']
                    batch_pixels = _read_rgb(batch_path)
                    prior = previous_streams[stream_index]
                    pixels = batch_pixels if prior is None else (prior*previous_spp+batch_pixels*increment)/spp
                    if pixels.shape[:2] != masks[0].shape:
                        raise ValueError('Native frame dimensions differ from requested convergence grid')
                    import mitsuba as mi
                    path=folder/('level_%03d_stream_%d.exr' % (len(state['stages']),stream_index))
                    mi.Bitmap(pixels.astype(np.float32)).write(str(path))
                    # Measurements use exactly the retained aggregate bytes,
                    # including their known float32 storage rounding.
                    pixels=_read_rgb(path)
                    arrays.append(pixels)
                    samples.append({'seed': seed, 'stream_seed':stream_seed,'stream_index':stream_index,
                                    'spp': spp,'batch_spp':increment,'previous_spp':previous_spp,
                                    'job_id': job['id'], 'linear_exr': str(path),
                                    'sha256': file_sha256(path), 'frame_metadata': str(Path(job['output_dir'])/'frame.json'),
                                    'frame_metadata_sha256': file_sha256(Path(job['output_dir'])/'frame.json'),
                                    'batch_linear_exr':batch_path,'batch_sha256':file_sha256(batch_path),
                                    'input_manifest': job['input_manifest'], 'compiled_manifest': job['compiled_manifest'],
                                    'render_seconds': result.get('timing', {}).get('total_seconds')})
                    state['pixel_samples_spent'] += increment * config['settings']['width'] * config['settings']['height']
                    state['partial_stage'] = {'spp': spp, 'samples': copy.deepcopy(samples)}
                    self._save(folder, state)
                average = (arrays[0]+arrays[1])*.5
                measurements = []
                for region, mask in zip(config['regions'], masks):
                    pair = radiance_metrics(arrays[0], arrays[1], mask, absolute_floor=config['absolute_floor'])
                    change = radiance_metrics(previous, average, mask, absolute_floor=config['absolute_floor']) if previous is not None else None
                    thresholds = {**config['thresholds'], **region.get('thresholds', {})}
                    passed = change is not None and all(pair[k] <= v and change[k] <= v for k, v in thresholds.items())
                    measurements.append({'region_id': region['id'], 'independent_stream_error': pair,
                                         'successive_level_error': change, 'thresholds': thresholds, 'passed': passed})
                stage = {'level': len(state['stages']), 'spp': spp, 'samples': samples, 'regions': measurements,
                         'passed': all(m['passed'] for m in measurements), 'finished_at': time.time()}
                state['stages'].append(stage)
                state.pop('partial_stage', None)
                consecutive = consecutive+1 if stage['passed'] else 0
                self._save(folder, state)
                if consecutive >= config['consecutive_levels']:
                    from .renderer import display_transform
                    import mitsuba as mi
                    from PIL import Image
                    final_exr, final_png = folder/'converged.exr', folder/'converged.png'
                    mi.Bitmap(average.astype(np.float32)).write(str(final_exr))
                    Image.fromarray(display_transform(average, source['camera'], config['seeds'][0])).save(final_png)
                    state.update(status='converged', thresholds_met=True,
                                 output={'linear_exr': str(final_exr), 'linear_sha256': file_sha256(final_exr),
                                         'png': str(final_png), 'png_sha256': file_sha256(final_png),
                                         'method': 'arithmetic mean of two independent native radiance estimates', 'effective_spp': spp*2})
                    break
                if spp == config['max_spp']:
                    state.update(status='budget_exhausted', budget_reason='maximum samples per stream')
                    break
                previous = average
                previous_streams = arrays
                previous_spp = spp
                spp = min(config['max_spp'], max(spp+1, math.ceil(spp*config['growth'])))
        except InterruptedError as exc:
            state.update(status='cancelled', error=str(exc))
        except TimeoutError as exc:
            state.update(status='budget_exhausted', budget_reason=str(exc))
        except Exception as exc:
            state.update(status='failed', error=str(exc))
        finally:
            if active_job is not None:
                manager.cancel(active_job)
            if owned_manager:
                manager.close()
            state.pop('active_job_id', None)
            state['finished_at'] = time.time()
            state['attempt_elapsed_seconds'] = time.monotonic()-start
            self._save(folder, state)
        return self.status(state['id'])

    def verify(self, run_id, *, require_converged=True):
        """Recompute acceptance from retained pixels, never trust stored PASS."""
        folder = self._folder(run_id)
        state = self.status(run_id)
        config = json.loads((folder/'request.json').read_text())
        if digest(config) != state['request_hash']:
            raise ValueError('Convergence request identity changed')
        verify_retained(state['input_manifest'])
        masks = self._masks(config)
        partial = state.get('partial_stage')
        if partial:
            if len(partial.get('samples', [])) not in {1, 2}:
                raise ValueError('Invalid partial convergence checkpoint')
            for sample in partial['samples']:
                if sample['stream_seed'] not in config['seeds'] or sample['spp']!=partial['spp']:
                    raise ValueError('Partial convergence sampling contract changed')
                if file_sha256(sample['linear_exr'])!=sample['sha256'] or file_sha256(sample['frame_metadata'])!=sample['frame_metadata_sha256'] or file_sha256(sample['batch_linear_exr'])!=sample['batch_sha256']:
                    raise ValueError('Partial convergence evidence bytes changed')
                verify_retained(sample['input_manifest']);verify_retained(sample['compiled_manifest'])
        previous, passing, stages, previous_spp = None, 0, [], 0
        previous_streams=[None,None]
        used_seeds=set()
        total_work=0
        for stage in state['stages']:
            if stage['spp'] <= previous_spp:
                raise ValueError('Convergence sample levels must strictly increase')
            samples = stage['samples']
            if len(samples) != 2 or [sample['stream_seed'] for sample in samples] != config['seeds']:
                raise ValueError('Convergence needs both independent native streams')
            arrays = []
            for stream_index,sample in enumerate(samples):
                if sample['seed'] in used_seeds:
                    raise ValueError('A convergence batch reused an earlier random seed')
                used_seeds.add(sample['seed'])
                increment=stage['spp']-previous_spp
                if sample['batch_spp']!=increment or sample['previous_spp']!=previous_spp:
                    raise ValueError('Cumulative native sample weights changed')
                if file_sha256(sample['linear_exr']) != sample['sha256'] or file_sha256(sample['frame_metadata']) != sample['frame_metadata_sha256'] or file_sha256(sample['batch_linear_exr'])!=sample['batch_sha256']:
                    raise ValueError('Convergence native evidence bytes changed')
                verify_retained(sample['input_manifest']); verify_retained(sample['compiled_manifest'])
                meta = json.loads(Path(sample['frame_metadata']).read_text())
                if meta.get('settings', {}).get('seed') != sample['seed'] or meta.get('settings', {}).get('spp') != increment or meta.get('settings', {}).get('denoise'):
                    raise ValueError('Convergence frame metadata does not match sampling contract')
                aggregate=_read_rgb(sample['linear_exr']);batch=_read_rgb(sample['batch_linear_exr'])
                prior=previous_streams[stream_index]
                expected=batch if prior is None else (prior*previous_spp+batch*increment)/stage['spp']
                if not np.allclose(aggregate,expected,rtol=1e-6,atol=1e-7):
                    raise ValueError('Retained aggregate is not the weighted native radiance estimate')
                arrays.append(aggregate)
                total_work+=increment*config['settings']['width']*config['settings']['height']
            average = np.mean(arrays, axis=0)
            measures = []
            for region, mask in zip(config['regions'], masks):
                pair = radiance_metrics(*arrays, mask, absolute_floor=config['absolute_floor'])
                change = radiance_metrics(previous, average, mask, absolute_floor=config['absolute_floor']) if previous is not None else None
                thresholds = {**config['thresholds'], **region.get('thresholds', {})}
                passed = change is not None and all(pair[k] <= v and change[k] <= v for k, v in thresholds.items())
                measures.append({'region_id': region['id'], 'independent_stream_error': pair,
                                 'successive_level_error': change, 'passed': passed})
            all_pass = all(item['passed'] for item in measures)
            passing = passing+1 if all_pass else 0
            stages.append({'spp': stage['spp'], 'regions': measures, 'passed': all_pass})
            previous = average
            previous_streams=arrays
            previous_spp=stage['spp']
        if total_work>state['pixel_samples_spent']:
            raise ValueError('Convergence work receipt understates native sample count')
        output = state.get('output')
        if output:
            if file_sha256(output['linear_exr']) != output['linear_sha256'] or file_sha256(output['png']) != output['png_sha256']:
                raise ValueError('Convergence output bytes changed')
            if not np.allclose(_read_rgb(output['linear_exr']), previous, atol=1e-6, rtol=1e-6):
                raise ValueError('Convergence output is not the measured native mean')
        passed = bool(state['is_current'] and output and state['status']=='converged' and passing >= config['consecutive_levels'])
        if require_converged and not passed:
            return {'status': 'FAIL', 'passed': False, 'run_id': run_id, 'reason': state['status'] if state['is_current'] else 'stale_source', 'stages': stages}
        return {'status': 'PASS' if passed else 'NOT_CONVERGED', 'passed': passed, 'run_id': run_id,
                'input_basis': state['input_basis'], 'stages': stages, 'output': output,
                'pixel_samples_spent': state['pixel_samples_spent'], 'report_path': str(folder/'state.json')}


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True)
    args = parser.parse_args()
    folder = Path(args.run).resolve()
    state = json.loads((folder/'state.json').read_text())
    deadline = time.monotonic()+30
    while not (folder/('start-%d.request' % state['attempt'])).is_file():
        if time.monotonic() > deadline:
            raise RuntimeError('Convergence owner handoff did not complete')
        time.sleep(.02)
    from .store import ProjectStore
    runner = ConvergenceRunner(ProjectStore.open(state['project_dir']))
    result = runner._execute(folder)
    print(json.dumps({'id': result['id'], 'status': result['status']}))


if __name__ == '__main__':
    _main()

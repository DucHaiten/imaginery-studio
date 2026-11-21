"""Bounded material and light estimation through the real native renderer.

The optimizer keeps geometry/cameras fixed, renders every sampled parameter
vector, differentiates those pixels, and validates on held-out observations.
An interrupt never turns the last trial into an accepted fit. Retained native
frames and numerical Jacobians make the fit and its ambiguity reproducible.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

import numpy as np

from .convergence import _positive, _read_rgb
from .file_lock import exclusive_file_lock
from .provenance import file_sha256, freeze_source, implementation_hash, verify_retained
from .store import atomic_json, digest

TERMINAL = {'converged', 'not_converged', 'ambiguous', 'budget_exhausted', 'cancelled', 'failed', 'interrupted'}
MATERIAL_FIELDS = {'base_color', 'roughness', 'metallic', 'ior', 'opacity', 'anisotropic', 'clearcoat',
                   'sheen', 'transmission', 'emission_color', 'native', 'medium', 'texture_factors'}
LIGHT_FIELDS = {'intensity', 'color', 'position', 'rotation', 'size'}


def _object(source, target):
    if target == 'environment':
        return source['environment'], {'strength', 'color', 'rotation_z'}
    if target.startswith('material:'):
        return source['materials'][target.split(':', 1)[1]], MATERIAL_FIELDS
    name = target.split(':', 1)[1] if target.startswith('light:') else target
    item = next((light for light in source.get('lights', []) if light['id'] == name), None)
    if item is None:
        raise ValueError('Fitting target must be a material, light or environment: ' + target)
    return item, LIGHT_FIELDS


def _leaf(source, spec):
    value, allowed = _object(source, spec['target'])
    parts = spec['property'].split('.')
    if parts[0] not in allowed:
        raise ValueError('Fitting cannot edit this channel: ' + spec['property'])
    for key in parts[:-1]:
        value = value[key]
    return value, parts[-1]


def _parameters(source, raw):
    if not isinstance(raw, list) or not raw:
        raise ValueError('Material fitting needs declared numeric parameters and bounds')
    specs, initial, seen = [], [], set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get('target'), str) or not isinstance(item.get('property'), str):
            raise ValueError('Fitting parameters require target and property')
        parent, key = _leaf(source, item)
        value = parent[key]
        indices = [item['component']] if 'component' in item else list(range(len(value))) if isinstance(value, list) else [None]
        bounds = item.get('bounds')
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise ValueError('Each parameter needs explicit [lower, upper] bounds')
        for component in indices:
            if component is not None and (type(component) is not int or not isinstance(value, list) or not 0 <= component < len(value)):
                raise ValueError('Fitting parameter component is outside its numeric vector')
            number = value if component is None else value[component]
            lo, hi = (bound[component] if isinstance(bound, list) and component is not None else bound for bound in bounds)
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (number, lo, hi)) or not lo <= number <= hi or lo >= hi:
                raise ValueError('Finite ordered bounds must contain the initial parameter')
            identity = (item['target'], item['property'], component)
            if identity in seen:
                raise ValueError('Duplicate fitting parameter component')
            seen.add(identity)
            step = _positive(item.get('derivative_step', max((hi-lo)*.005, .0001)), 'derivative_step')
            specs.append({'target': item['target'], 'property': item['property'], 'component': component,
                          'lower': float(lo), 'upper': float(hi), 'derivative_step': min(step, hi-lo)})
            initial.append(float(number))
    return specs, initial


def apply_parameters(source, parameters, values):
    result = copy.deepcopy(source)
    if len(parameters) != len(values):
        raise ValueError('Fitted parameter dimensions changed')
    for spec, value in zip(parameters, values):
        if not math.isfinite(value) or not spec['lower'] <= value <= spec['upper']:
            raise ValueError('Fitted parameter lies outside its declared bounds')
        parent, key = _leaf(result, spec)
        if spec['component'] is None:
            parent[key] = float(value)
        else:
            parent[key][spec['component']] = float(value)
    return result


def _semantic_source(source):
    result = copy.deepcopy(source)
    for field in ('revision', 'workflow', 'selection', 'annotations', 'exports'):
        result.pop(field, None)
    return result


def _resolve(path, root):
    path = Path(path['path'] if isinstance(path, dict) else path)
    return path if path.is_absolute() else Path(root)/path


def _image(path):
    from PIL import Image
    if path.suffix.lower() in {'.exr', '.hdr'}:
        return _read_rgb(path)
    if path.suffix.lower() == '.npy':
        return np.asarray(np.load(path, allow_pickle=False), dtype=float)
    with Image.open(path) as picture:
        return np.asarray(picture.convert('RGB'), dtype=float)/255


def _measurement(linear, view):
    if view['color_space'] == 'linear':
        return linear
    if view['color_space'] == 'srgb':
        value = np.clip(linear, 0, 1)
        return np.where(value <= .0031308, value*12.92, 1.055*np.power(value, 1/2.4)-.055)
    from .renderer import display_transform
    return display_transform(linear, view['camera'], seed=view['seed']).astype(float)/255


def _metrics(pixels, target, mask):
    error = pixels[mask]-target[mask]
    return {'rmse': float(np.sqrt(np.mean(error*error))), 'mae': float(np.abs(error).mean()),
            'p95_absolute_error': float(np.quantile(np.abs(error), .95)), 'pixels': int(mask.sum())}


class MaterialFitter:
    def __init__(self, store, manager=None):
        self.store, self.manager = store, manager
        self.root = store.project_dir/'material_fits'
        self.root.mkdir(parents=True, exist_ok=True)

    def _folder(self, run_id):
        if not re.fullmatch(r'material_fit_[a-f0-9]{12}', str(run_id)):
            raise ValueError('Invalid material fit ID')
        return self.root/run_id

    def _read(self, folder):
        return json.loads((folder/'state.json').read_text())

    def _save(self, folder, state):
        atomic_json(folder/'state.json', state)

    def start(self, request=None, *, wait=False):
        request = copy.deepcopy(request or {})
        self.store.refresh()
        original = self.store.snapshot()
        parameters, initial = _parameters(original, request.get('parameters'))
        views = request.get('views', original.get('reference_pipeline', {}).get('views', []))
        if not views or len({view['id'] for view in views}) != len(views):
            raise ValueError('Fitting requires uniquely named reference views')
        if not any(view.get('role', 'fit') == 'fit' for view in views):
            raise ValueError('At least one training view is required')
        require_heldout = bool(request.get('require_heldout', True))
        if require_heldout and not any(view.get('role') == 'heldout' for view in views):
            raise ValueError('Held-out material fitting requires an independent heldout view')
        folder = self.root/('material_fit_'+uuid.uuid4().hex[:12])
        folder.mkdir()
        retained = freeze_source(original, self.store.project_dir, folder/'input')
        atomic_json(folder/'source.json', retained['source'])
        atomic_json(folder/'original_source.json', original)
        settings = {**original.get('render', {}), **request.get('settings', {}), 'denoise': False, 'aov': False}
        settings.setdefault('spp', 32)
        normalized = []
        from PIL import Image
        for index, raw in enumerate(views):
            if raw.get('role', 'fit') not in {'fit', 'heldout', 'observation'}:
                raise ValueError('Fitting view role must be fit, heldout or observation')
            if raw.get('role') == 'observation':
                continue
            path = _resolve(raw['image'], self.store.project_dir)
            copied = folder/('reference_%03d' % index + path.suffix.lower())
            shutil.copyfile(path, copied)
            target = _image(copied)
            if target.ndim != 3 or target.shape[2] < 3 or not np.isfinite(target).all():
                raise ValueError('Fitting reference must contain finite RGB pixels')
            target = target[:, :, :3]
            h, w = target.shape[:2]
            mask = np.ones((h, w), dtype=bool)
            if raw.get('mask') is not None:
                value = raw['mask']
                if isinstance(value, (str, dict)):
                    mask_path = _resolve(value, self.store.project_dir)
                    mask = np.load(mask_path, allow_pickle=False).astype(bool) if mask_path.suffix == '.npy' else np.asarray(Image.open(mask_path).convert('L')) > 0
                else:
                    mask = np.asarray(value, dtype=bool)
                if mask.shape != (h, w) or not mask.any():
                    raise ValueError('Fitting mask must cover reference pixels in the same image grid')
            maximum = int(request.get('max_dimension', max(h, w)))
            if maximum < 2:
                raise ValueError('max_dimension must be at least two pixels')
            if max(h, w) > maximum:
                scale = maximum/max(h, w); size = (max(2, round(w*scale)), max(2, round(h*scale)))
                target = np.stack([np.asarray(Image.fromarray(target[:, :, c].astype(np.float32), 'F').resize(size, Image.Resampling.BOX)) for c in range(3)], axis=2)
                mask = np.asarray(Image.fromarray(mask.astype(np.uint8)*255).resize(size, Image.Resampling.NEAREST)) > 0
            camera = copy.deepcopy(raw.get('camera', original['camera']))
            if 'world_to_camera' in camera or any(key in camera for key in ('fx', 'fy', 'cx', 'cy')) or camera.get('projection') == 'orthographic':
                from .reconstruction import camera_model
                calibrated = camera_model(camera, w, h)
                camera = {**camera, **calibrated}
            camera.setdefault('profile', 'neutral')
            space = raw.get('color_space', 'linear' if path.suffix.lower() in {'.exr', '.hdr', '.npy'} else 'native_display')
            if space not in {'linear', 'srgb', 'native_display'}:
                raise ValueError('Unknown reference pixel color space')
            target_path, mask_path = folder/('target_%03d.npy' % index), folder/('mask_%03d.npy' % index)
            np.save(target_path, target.astype(np.float64), allow_pickle=False)
            np.save(mask_path, mask, allow_pickle=False)
            normalized.append({'id': raw['id'], 'role': raw.get('role', 'fit'), 'camera': camera,
                'weight': _positive(raw.get('weight', 1), 'view weight'), 'color_space': space,
                'seed': int(raw.get('seed', settings.get('seed', 1))), 'width': target.shape[1], 'height': target.shape[0],
                'target': str(target_path), 'target_sha256': file_sha256(target_path), 'mask': str(mask_path), 'mask_sha256': file_sha256(mask_path),
                'original_image': str(copied), 'original_image_sha256': file_sha256(copied)})
        config = {'parameters': parameters, 'initial': initial, 'views': normalized, 'settings': settings,
            'max_evaluations': _positive(request.get('max_evaluations', 80), 'max_evaluations', integer=True),
            'max_renders': _positive(request.get('max_renders', 240), 'max_renders', integer=True),
            'max_seconds': _positive(request.get('max_seconds', 900), 'max_seconds'),
            'iterations': _positive(request.get('iterations', 12), 'iterations', integer=True),
            'max_rmse': _positive(request.get('max_rmse', .03), 'max_rmse'),
            'heldout_max_rmse': _positive(request.get('heldout_max_rmse', request.get('max_rmse', .03)), 'heldout_max_rmse'),
            'min_improvement': max(0, float(request.get('min_improvement', .01))),
            'require_heldout': require_heldout, 'require_identifiable': bool(request.get('require_identifiable', True)),
            'rank_relative_threshold': _positive(request.get('rank_relative_threshold', .0001), 'rank_relative_threshold'),
            'damping': _positive(request.get('damping', .000001), 'damping'),
            'maximum_step_fraction': _positive(request.get('maximum_step_fraction', .5), 'maximum_step_fraction')}
        atomic_json(folder/'request.json', config)
        state = {'schema_version': 1, 'kind': 'native_material_light_fit', 'id': folder.name, 'status': 'queued',
            'input_basis': retained['basis'], 'input_manifest': retained['manifest_path'], 'request_hash': digest(config),
            'project_dir': str(self.store.project_dir), 'created_at': time.time(), 'attempt': 1,
            'owner_pid': None, 'owner_identity': None, 'render_count': 0, 'evaluation_count': 0,
            'evaluations': [], 'iterations': [], 'best_parameters': initial, 'best_objective': None,
            'passed': False, 'error': None, 'scoped_parameters': parameters,
            'protected_source_sha256': digest(_semantic_source(original))}
        self._save(folder, state)
        if wait:
            return self._execute(folder)
        self._launch(folder)
        return self.status(folder.name)

    def run(self, request=None):
        request = dict(request or {})
        return self.start(request, wait=bool(request.pop('wait', True)))

    def _launch(self, folder):
        from .jobs import _process_identity
        from .process_utils import process_group_options
        env = dict(os.environ)
        env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys([str(Path(__file__).parents[1])]+[p for p in sys.path if p]))
        with (folder/'owner.log').open('a') as log:
            process = subprocess.Popen([sys.executable, '-m', 'imaginery.inverse_material', '--run', str(folder)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, **process_group_options())
        state = self._read(folder)
        state.update(owner_pid=process.pid, owner_identity=_process_identity(process.pid))
        self._save(folder, state)
        (folder/('start-%d.request' % state['attempt'])).touch()

    def status(self, run_id):
        from .jobs import owner_alive
        folder = self._folder(run_id); state = self._read(folder)
        self.store.refresh()
        current = _semantic_source(self.store.snapshot())
        initial = _semantic_source(json.loads((folder/'original_source.json').read_text()))
        config = json.loads((folder/'request.json').read_text())
        candidate = _semantic_source(apply_parameters(initial, config['parameters'], state['best_parameters']))
        state['is_current'] = (current == initial or current == candidate) and implementation_hash() == state['input_basis']['implementation_hash']
        state['owner_alive'] = owner_alive(state)
        if state['status'] not in TERMINAL and state.get('owner_pid') and state['owner_alive'] is False:
            state['status'] = 'interrupted'
        state['report_path'] = str(folder/'state.json')
        return state

    def cancel(self, run_id):
        folder = self._folder(run_id); state = self._read(folder)
        if state['status'] not in TERMINAL:
            (folder/('cancel-%d.request' % state['attempt'])).touch()
        return self.status(run_id)

    def resume(self, run_id, *, wait=False, max_evaluations=None, max_renders=None, max_seconds=None):
        folder = self._folder(run_id)
        with exclusive_file_lock(folder/'resume.lock'):
            state = self.status(run_id)
            if state['status'] not in TERMINAL:
                raise ValueError('Cannot resume an active material fitting owner')
            if not state['is_current']:
                raise ValueError('Cannot resume material fitting after its source changed')
            self.verify(run_id, require_converged=False)
            config = json.loads((folder/'request.json').read_text())
            for key, value in [('max_evaluations', max_evaluations), ('max_renders', max_renders), ('max_seconds', max_seconds)]:
                if value is not None:
                    config[key] = _positive(value, key, integer=key != 'max_seconds')
            atomic_json(folder/'request.json', config)
            state.update(status='queued', attempt=state['attempt']+1, owner_pid=None, owner_identity=None,
                         error=None, passed=False, request_hash=digest(config))
            self._save(folder, state)
            if not wait:
                self._launch(folder)
                return self.status(run_id)
        return self._execute(folder)

    def proposal(self, run_id):
        folder = self._folder(run_id); state = self._read(folder)
        config = json.loads((folder/'request.json').read_text())
        return apply_parameters(json.loads((folder/'original_source.json').read_text()), config['parameters'], state['best_parameters'])

    def _execute(self, folder):
        from .jobs import RenderManager, _process_identity
        config = json.loads((folder/'request.json').read_text()); state = self._read(folder)
        if digest(config) != state['request_hash']:
            raise ValueError('Material fit request identity changed')
        verify_retained(state['input_manifest'])
        source = json.loads((folder/'source.json').read_text())
        cancel = folder/('cancel-%d.request' % state['attempt'])
        manager = self.manager or RenderManager(self.store.project_dir)
        owned = self.manager is None
        active_job = None
        started = time.monotonic()
        state.update(status='running', started_at=time.time(), finished_at=None, owner_pid=os.getpid(), owner_identity=_process_identity(os.getpid()))
        self._save(folder, state)
        train = [view for view in config['views'] if view['role'] == 'fit']
        heldout = [view for view in config['views'] if view['role'] == 'heldout']
        targets, masks = {}, {}
        for view in config['views']:
            targets[view['id']] = np.load(view['target'], allow_pickle=False)
            masks[view['id']] = np.load(view['mask'], allow_pickle=False)
        evaluation_cache = {}
        for entry in state['evaluations']:
            evaluation_cache[digest(entry['parameters'])] = entry

        def admission():
            if cancel.exists():
                raise InterruptedError('Material fitting cancelled')
            if time.monotonic()-started >= config['max_seconds']:
                raise TimeoutError('Material fitting time budget exhausted')

        def render(values, view, validation=False):
            nonlocal active_job
            admission()
            key = digest({'parameters': values, 'view': view['id'], 'seed': view['seed']})
            receipt_path = folder/('sample_'+key+'.json')
            if receipt_path.is_file():
                receipt = json.loads(receipt_path.read_text())
                if file_sha256(receipt['linear_exr']) != receipt['linear_sha256'] or file_sha256(receipt['frame_metadata']) != receipt['frame_metadata_sha256']:
                    raise ValueError('Cached material fitting native evidence changed')
                pixels = _measurement(_read_rgb(receipt['linear_exr']), view)
                return pixels, receipt
            reserve = 0 if validation else len(heldout)
            if state['render_count']+reserve >= config['max_renders']:
                raise TimeoutError('Material fitting native render budget exhausted')
            candidate = apply_parameters(source, config['parameters'], values)
            settings = {**config['settings'], 'width': view['width'], 'height': view['height'], 'seed': view['seed'], 'denoise': False}
            active_job = manager.submit(candidate, self.store.project_dir, settings, camera_override=view['camera'])
            state['active_job_id'] = active_job; self._save(folder, state)
            while True:
                job = manager.status(active_job)
                if job['status'] in {'completed', 'completed_stale', 'failed', 'cancelled', 'interrupted'}:
                    break
                try:
                    admission()
                except (InterruptedError, TimeoutError):
                    manager.cancel(active_job); manager.wait(active_job, timeout=30)
                    raise
                time.sleep(.02)
            job = manager.wait(active_job, timeout=30)
            active_job = None
            if job['status'] not in {'completed', 'completed_stale'}:
                raise RuntimeError('Native material fit render failed: '+str(job.get('error') or job['status']))
            result = job['result']; path = result['paths']['linear_exr']; metadata = Path(job['output_dir'])/'frame.json'
            receipt = {'view_id': view['id'], 'parameters': values, 'job_id': job['id'], 'linear_exr': path,
                'linear_sha256': file_sha256(path), 'frame_metadata': str(metadata), 'frame_metadata_sha256': file_sha256(metadata),
                'input_manifest': job['input_manifest'], 'compiled_manifest': job['compiled_manifest'],
                'seed': settings['seed'], 'spp': settings['spp'], 'denoise': False,
                'native_seconds': result.get('timing', {}).get('total_seconds')}
            requested_source = Path(job['output_dir'])/'requested_source.json'
            receipt.update(requested_source=str(requested_source), requested_source_sha256=file_sha256(requested_source))
            atomic_json(receipt_path, receipt)
            state['render_count'] += 1; state['active_job_id'] = None
            self._save(folder, state)
            return _measurement(_read_rgb(path), view), receipt

        def evaluate(values):
            values = np.asarray(values, dtype=float).tolist(); key = digest(values)
            admission()
            if key not in evaluation_cache and state['evaluation_count'] >= config['max_evaluations']:
                raise TimeoutError('Material fitting parameter evaluation budget exhausted')
            chunks, reports = [], []
            for view in train:
                pixels, receipt = render(values, view)
                mask = masks[view['id']]
                chunks.append((pixels[mask]-targets[view['id']][mask]).ravel()*math.sqrt(view['weight']/(mask.sum()*3)))
                reports.append({'id': view['id'], 'role': view['role'], 'metrics': _metrics(pixels, targets[view['id']], mask), 'receipt': receipt})
            residual = np.concatenate(chunks); objective = float(np.mean(residual*residual))
            if key not in evaluation_cache:
                entry = {'parameters': values, 'objective': objective, 'views': reports, 'timestamp': time.time()}
                state['evaluations'].append(entry); state['evaluation_count'] += 1; evaluation_cache[key] = entry
                if state['best_objective'] is None or objective < state['best_objective']:
                    state.update(best_parameters=values, best_objective=objective)
                    atomic_json(folder/'proposal.json', self.proposal_from_state(folder, config, state))
                self._save(folder, state)
            return residual, reports

        try:
            initial_r, initial_reports = evaluate(config['initial'])
            baseline_heldout = []
            for view in heldout:
                pixels, receipt = render(config['initial'], view, validation=True)
                baseline_heldout.append({'id': view['id'], 'role': 'heldout', 'metrics': _metrics(pixels, targets[view['id']], masks[view['id']]), 'receipt': receipt})
            state['baseline'] = initial_reports+baseline_heldout
            lo = np.array([p['lower'] for p in config['parameters']]); hi = np.array([p['upper'] for p in config['parameters']]); span = hi-lo
            x = np.array(state['best_parameters'])
            for iteration in range(config['iterations']):
                admission(); residual, reports = evaluate(x)
                columns = []
                for index, spec in enumerate(config['parameters']):
                    trial = x.copy(); step = min(spec['derivative_step'], hi[index]-x[index])
                    if step < spec['derivative_step']*.1:
                        step = -min(spec['derivative_step'], x[index]-lo[index])
                    trial[index] += step
                    perturbed, _ = evaluate(trial)
                    columns.append((perturbed-residual)/step*span[index])
                jacobian = np.column_stack(columns)
                singular = np.linalg.svd(jacobian, compute_uv=False)
                threshold = max(float(singular[0])*config['rank_relative_threshold'], .0000000001)
                rank = int((singular > threshold).sum())
                identity = {'rank': rank, 'parameter_count': len(x), 'singular_values': singular.tolist(),
                    'condition_number': float(singular[0]/singular[-1]) if singular[-1] > threshold else None,
                    'status': 'identified' if rank == len(x) else 'ambiguous', 'at_parameters': x.tolist(),
                    'method': 'SVD of native pixel finite differences scaled by declared parameter ranges'}
                jacobian_path = folder/('jacobian_%03d.npy' % len(state['iterations']))
                np.save(jacobian_path, jacobian, allow_pickle=False)
                identity.update(path=str(jacobian_path), sha256=file_sha256(jacobian_path))
                state['identifiability'] = identity
                record = {'iteration': len(state['iterations']), 'parameters': x.tolist(), 'objective': float(np.mean(residual*residual)), 'identifiability': identity}
                state['iterations'].append(record); self._save(folder, state)
                if max(item['metrics']['rmse'] for item in reports) <= config['max_rmse']:
                    break
                step = np.linalg.solve(jacobian.T@jacobian+np.eye(len(x))*config['damping'], -jacobian.T@residual)
                largest = np.max(np.abs(step))
                if largest > config['maximum_step_fraction']:
                    step *= config['maximum_step_fraction']/largest
                accepted = False
                for factor in (1, .5, .25, .125):
                    trial = np.clip(x+factor*step*span, lo, hi)
                    if np.max(np.abs((trial-x)/span)) < .0000001:
                        continue
                    candidate, _ = evaluate(trial)
                    if np.dot(candidate, candidate) < np.dot(residual, residual)*(1-.0000001):
                        x = trial; accepted = True; break
                if not accepted:
                    break
            final_x = state['best_parameters']
            _, final_reports = evaluate(final_x)
            final_heldout = []
            for view in heldout:
                pixels, receipt = render(final_x, view, validation=True)
                final_heldout.append({'id': view['id'], 'role': 'heldout', 'metrics': _metrics(pixels, targets[view['id']], masks[view['id']]), 'receipt': receipt})
            state['final'] = final_reports+final_heldout
            state['proposal_path'] = str(folder/'proposal.json')
            atomic_json(folder/'proposal.json', self.proposal_from_state(folder, config, state))
            state['proposal_sha256'] = file_sha256(folder/'proposal.json')
            result = self._accept(config, state)
            state.update(result)
        except InterruptedError as exc:
            state.update(status='cancelled', error=str(exc), passed=False)
        except TimeoutError as exc:
            state.update(status='budget_exhausted', error=str(exc), passed=False)
        except Exception as exc:
            state.update(status='failed', error=type(exc).__name__+': '+str(exc), passed=False)
        finally:
            if active_job:
                manager.cancel(active_job)
            if owned:
                manager.close()
            state.update(active_job_id=None, finished_at=time.time(), attempt_seconds=time.monotonic()-started)
            self._save(folder, state)
        return self.status(folder.name)

    @staticmethod
    def proposal_from_state(folder, config, state):
        return apply_parameters(json.loads((folder/'original_source.json').read_text()), config['parameters'], state['best_parameters'])

    @staticmethod
    def _accept(config, state):
        final = state.get('final', [])
        baseline = {view['id']: view for view in state.get('baseline', [])}
        training, heldout = [v for v in final if v['role'] == 'fit'], [v for v in final if v['role'] == 'heldout']
        measured = bool(training) and (bool(heldout) or not config['require_heldout'])
        thresholds = measured and all(v['metrics']['rmse'] <= (config['max_rmse'] if v['role'] == 'fit' else config['heldout_max_rmse']) for v in final)
        improvement = measured and all(v['metrics']['rmse'] <= baseline[v['id']]['metrics']['rmse']+.000001 for v in final)
        initial = np.mean([v['metrics']['rmse'] for v in baseline.values() if v['role'] == 'fit']) if baseline else 0
        after = np.mean([v['metrics']['rmse'] for v in training]) if training else 0
        relative = float((initial-after)/max(initial, .00000001))
        improvement = improvement and (initial <= config['max_rmse'] or relative >= config['min_improvement'])
        identified = state.get('identifiability', {}).get('status') == 'identified'
        passed = bool(thresholds and improvement and (identified or not config['require_identifiable']))
        return {'status': 'converged' if passed else 'ambiguous' if thresholds and not identified else 'not_converged',
                'passed': passed, 'thresholds_met': bool(thresholds), 'relative_training_improvement': relative,
                'heldout_checked': bool(heldout), 'geometry_changed': False}

    def verify(self, run_id, *, require_converged=True):
        folder = self._folder(run_id); state = self.status(run_id)
        config = json.loads((folder/'request.json').read_text())
        if digest(config) != state['request_hash']:
            raise ValueError('Material fitting request identity changed')
        verify_retained(state['input_manifest'])
        views = {view['id']: view for view in config['views']}
        for view in views.values():
            for key in ('target', 'mask', 'original_image'):
                if file_sha256(view[key]) != view[key+'_sha256']:
                    raise ValueError('Material fitting reference bytes changed')
        measured = copy.deepcopy(state)
        all_reports = [report for entry in state['evaluations'] for report in entry['views']]
        all_reports += state.get('baseline', [])+state.get('final', [])
        checked = {}
        retained_source = json.loads((folder/'source.json').read_text())
        for report in all_reports:
            receipt = report['receipt']; view = views[report['id']]
            if receipt['job_id'] not in checked:
                if file_sha256(receipt['linear_exr']) != receipt['linear_sha256'] or file_sha256(receipt['frame_metadata']) != receipt['frame_metadata_sha256']:
                    raise ValueError('Material fitting native frame bytes changed')
                verify_retained(receipt['input_manifest']); verify_retained(receipt['compiled_manifest'])
                if file_sha256(receipt['requested_source']) != receipt['requested_source_sha256']:
                    raise ValueError('Material fitting producer source bytes changed')
                expected = apply_parameters(retained_source, config['parameters'], receipt['parameters'])
                if json.loads(Path(receipt['requested_source']).read_text()) != expected:
                    raise ValueError('Material fitting render changed protected source outside declared channels')
                native = json.loads(Path(receipt['frame_metadata']).read_text())
                if native['settings']['denoise'] or native['settings']['seed'] != view['seed'] or native['settings']['spp'] != receipt['spp']:
                    raise ValueError('Material fitting producer sampling contract changed')
                if native['camera'] != {**expected.get('camera', {}), **view['camera']}:
                    raise ValueError('Material fitting frame camera differs from its calibrated reference')
                pixels = _measurement(_read_rgb(receipt['linear_exr']), view)
                checked[receipt['job_id']] = _metrics(pixels, np.load(view['target'], allow_pickle=False), np.load(view['mask'], allow_pickle=False))
            recomputed = checked[receipt['job_id']]
            if any(not math.isclose(recomputed[key], report['metrics'][key], rel_tol=.000001, abs_tol=.000000001) for key in recomputed):
                raise ValueError('Material fitting stored measurement differs from native pixels')
        for entry in state.get('iterations', []):
            identity = entry['identifiability']
            if file_sha256(identity['path']) != identity['sha256']:
                raise ValueError('Material fitting Jacobian bytes changed')
            values = np.linalg.svd(np.load(identity['path'], allow_pickle=False), compute_uv=False)
            rank = int((values > max(float(values[0])*config['rank_relative_threshold'], .0000000001)).sum())
            if rank != identity['rank'] or not np.allclose(values, identity['singular_values']):
                raise ValueError('Material fitting identifiability report changed')
        if state.get('proposal_path'):
            if file_sha256(state['proposal_path']) != state['proposal_sha256'] or json.loads(Path(state['proposal_path']).read_text()) != self.proposal(run_id):
                raise ValueError('Material fitting source proposal changed outside its scoped parameters')
        result = self._accept(config, measured) if state.get('final') else {'passed': False, 'status': state['status']}
        passed = bool(state['is_current'] and state['status'] == 'converged' and result['passed'])
        return {'status': 'PASS' if passed else 'FAIL' if require_converged else 'NOT_CONVERGED', 'passed': passed,
            'run_id': run_id, 'reason': result['status'] if state['is_current'] else 'stale_source',
            'input_basis': state['input_basis'], 'views': state.get('final', []),
            'identifiability': state.get('identifiability'), 'render_count': state['render_count'],
            'report_path': str(folder/'state.json'), 'proposal_path': state.get('proposal_path')}


def fit_material(source, args, project_dir, manager=None):
    """Service adapter: return one editable proposal for its normal transaction."""
    class SourceView:
        def __init__(self):
            self.project_dir = Path(project_dir).resolve()
        def refresh(self):
            return None
        def snapshot(self):
            return copy.deepcopy(source)
    runner = MaterialFitter(SourceView(), manager)
    result = runner.start(args, wait=True)
    return {'source': runner.proposal(result['id']), 'result': result, 'evidence': runner.verify(result['id'])}


def _main():
    parser = argparse.ArgumentParser(); parser.add_argument('--run', required=True); args = parser.parse_args()
    folder = Path(args.run).resolve(); state = json.loads((folder/'state.json').read_text())
    marker = folder/('start-%d.request' % state['attempt'])
    deadline = time.monotonic()+20
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    if not marker.exists():
        raise RuntimeError('Material fitting owner did not receive launch handoff')
    from .store import ProjectStore
    MaterialFitter(ProjectStore(state['project_dir']))._execute(folder)


if __name__ == '__main__':
    _main()

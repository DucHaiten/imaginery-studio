from pathlib import Path
import hashlib
import json
import os
import sys
import time
import traceback

ROOT = Path('/home/agent/imaginery-5e2d/repo')
OUTPUT = Path('/home/agent/imaginery-5e2d/prerequisites/cloth-fresh')
DRIVER = Path(__file__).resolve().parent
EXPECTED = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
os.environ.update({'IMAGINERY_ROOT': str(ROOT), 'IMAGINERY_RENDER_THREADS': '2',
                   'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(DRIVER / 'system-temp'),
                   'IMAGINERY_RESOURCE_STATE': str(OUTPUT / 'resources')})
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
import qualify_cloth_surface_v051 as h

started = time.monotonic()
before = h.implementation_hash()
h.require({'exact_frozen_application': before == EXPECTED})
h.assert_basis(OUTPUT)
original_state = h.load(OUTPUT / 'state.json')
original_source = h.load(OUTPUT / 'bind-domain-source.json')
failed_request = h.load(OUTPUT / 'coarse-unpainted-front-request.json')
invocation = {'schema': 'imaginery.cloth-start-continuation.v1',
    'reason': 'Original first preview completed native film but its denoise worker exited with SIGKILL. Original request, error, job, raw film, and initial invocation remain retained. Root recovered reproducible pip cache memory before this continuation.',
    'scope': 'Resume the same owned session using the original helper functions and the unchanged remainder of start. Only the retry observation label is new; render settings and every original check are preserved.',
    'implementation_before': before, 'harness': h.record(h.__file__),
    'driver': h.record(__file__), 'original_failed_phase': h.record(DRIVER / '01-start-result.json'),
    'failed_request': h.record(OUTPUT / 'coarse-unpainted-front-request.json'),
    'failed_error': h.record(OUTPUT / 'coarse-unpainted-front-error.json'),
    'command': [sys.executable, str(Path(__file__).resolve())], 'cwd': str(ROOT),
    'retry_label': 'coarse-unpainted-front-resource-retry',
    'settings': h.PREVIEW, 'environment': {k: os.environ[k] for k in
        ('IMAGINERY_ROOT', 'IMAGINERY_RENDER_THREADS', 'IMAGINERY_RESOURCE_STATE', 'PYTHONDONTWRITEBYTECODE', 'TMPDIR')}}
h.retain(DRIVER / '01b-resume-start-invocation.json', invocation)
service = h.StudioService(h.ProjectStore.open(OUTPUT / 'project'))
error = None
try:
    state = h.current(service, OUTPUT)
    h.require({'same_owned_session': state['session_id'] == original_state['session_id'],
               'same_checkpoint': state['checkpoint_id'] == original_state['checkpoint_id'],
               'same_revision': state['base_revision'] == original_state['base_revision'],
               'original_bound_source_unchanged': service.store.snapshot() == original_source,
               'same_preview_settings': failed_request['arguments']['settings'] == h.PREVIEW,
               'coarse_paint_not_yet_done': not (OUTPUT / 'coarse-painted-source.json').exists()})
    state = h.observe(service, OUTPUT, state, 'coarse-unpainted-front-resource-retry', h.CAMERAS['front'], h.PREVIEW)
    p = h.part(service.store.snapshot()); d = h.domain(service.store.snapshot(), service.store.project_dir)
    state = h.edit(service, OUTPUT, state, 'paint-cloth', surface_strokes=[{
        'entity_id': h.ENTITY, 'part_id': h.PART, 'domain_id': d['domain_id'],
        'expected_domain_sha256': p['surface_domain']['sha256'], 'op': 'add', 'stroke': stroke} for stroke in h.STROKES])
    source = service.store.snapshot(); geometry = h._read(h.part(source), service.store.project_dir)
    nu, nv = h.obj(source)['params']['room_authoring']['grid']
    center = (nv // 2) * (nu + 1) + nu // 2
    n = len(geometry['vertices']) // 2
    state = h.edit(service, OUTPUT, state, 'nudge-paired-coarse-samples', geometry_edits=[{
        'entity_id': h.ENTITY, 'part_id': h.PART, 'expected_mesh_sha256': h.part(source)['artifact_sha256'],
        'vertex_indices': [center, n + center], 'displacement_m': [.014, -.008, 0]}])
    source = service.store.snapshot(); geometry = h._read(h.part(source), service.store.project_dir)
    material_maps, material = h.maps(source, service.store.project_dir)
    h.retain(OUTPUT / 'coarse-painted-source.json', source)
    h.retain(OUTPUT / 'coarse-painted-domain.json', h.domain(source, service.store.project_dir))
    h.retain(OUTPUT / 'coarse-painted-maps.json', material_maps)
    h.retain(OUTPUT / 'coarse-painted-material.json', material)
    h.np.savez(OUTPUT / 'coarse-painted-arrays.npz', **{key: geometry[key] for key in ('vertices', 'faces', 'uv')})
    state = h.observe(service, OUTPUT, state, 'coarse-painted-front', h.CAMERAS['front'], h.PREVIEW)
    state = h.observe(service, OUTPUT, state, 'coarse-painted-back', h.CAMERAS['back'], h.PREVIEW)
except Exception as exc:
    error = {'type': type(exc).__name__, 'detail': str(exc), 'traceback': traceback.format_exc()}
finally:
    service.manager.close()
    after = h.implementation_hash()
    receipt = {**invocation, 'implementation_after': after, 'elapsed_seconds': time.monotonic() - started,
        'passed': error is None and after == before and h.record(h.__file__) == invocation['harness'],
        'error': error, 'state': h.record(OUTPUT / 'state.json')}
    h.retain(DRIVER / '01b-resume-start-result.json', receipt)
    print(json.dumps({k: receipt[k] for k in ('passed', 'error', 'elapsed_seconds', 'implementation_after')}), flush=True)
if not receipt['passed']:
    raise SystemExit(1)

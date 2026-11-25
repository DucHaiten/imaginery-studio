"""Measure retained room continuation against an independent clean build."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

from consume_asset_exports_v051 import compare_glb, compare_relocated_source, file_record
from imaginery import procedural_progress
from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json, digest, empty_project


RECIPE = {'recipe': 'room', 'prefix': 'room',
          'room': {'width_m': 4.8, 'depth_m': 4.6, 'height_m': 2.9}}
STAGES = ('room:blockout', 'room:structure', 'room:detail')
TABLE = 'room-table-top'
WOOD = 'room-material-wood'
CAMERA = {'position': [1.68, -1.472, 1.65], 'target': [0, .55, 1.1],
          'up': [0, 0, 1], 'fov': 66}
QUALITY = {'width': 384, 'height': 288, 'spp': 64, 'batch_spp': 16,
           'seed': 173, 'max_depth': 6, 'integrator': 'path', 'backend': 'mitsuba',
           'device': 'cpu', 'denoise': False, 'aov': False, 'threads': 2}
WALK = {'start': [-1.1, -2.8, .001], 'end': [-1.1, -1.25, .001],
        'radius': .2, 'height': 1.7, 'max_step': .02}
WALL_WALK = {**WALK, 'start': [1.6, -2.8, .001], 'end': [1.6, -1.25, .001]}


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def entities(store):
    return {row['id']: row for row in store.snapshot()['entities']}


def geometry_bytes(store):
    return {identity: {part['id']: file_sha256(store.project_dir / part['path'])
                       for part in active_geometry_parts(entity)}
            for identity, entity in entities(store).items()}


def ply_projection(store):
    source = store.snapshot()
    # The existing independent reader accepts explicit PLY mesh descriptors.
    # The room's wall and frame descriptors already own authored PLY parts.
    # Just tell the reader to decode those same paths without recompiling them.
    for entity in source['entities']:
        if entity['kind'] in {'wall', 'frame'}:
            parts = active_geometry_parts(entity)
            if not parts or any(not part['path'].endswith('.ply') for part in parts):
                raise AssertionError('Room structure has no retained PLY payload: ' + entity['id'])
            entity['kind'] = 'mesh'
    return source


def run_stages(store, state, stages):
    receipts = []
    for stage in stages:
        if state['next_stage'] != stage:
            raise AssertionError({'expected_stage': stage, 'actual': state['next_stage']})
        before = store.snapshot()
        result = procedural_progress.advance(state['progress_id'], before, store.project_dir,
                                             expected_checkpoint=state['checkpoint_id'])
        state = result['result']
        if state['executed_chunk_id'] != stage:
            raise AssertionError(state)
        store.execute('source.replace', {'source': result['source'], 'script': stage}, before['revision'])
        receipts.append({key: state[key] for key in ('checkpoint_id', 'parent_checkpoint_id',
            'plan_fingerprint', 'executed_chunk_id', 'reused_chunk_ids', 'chunks', 'measurements')})
    return state, receipts


def edit_table(store):
    service = StudioService(store)
    try:
        source = store.snapshot()
        mesh = _read(entities(store)[TABLE]['geometry'], store.project_dir)
        vertices = mesh['vertices']
        top = np.flatnonzero(np.isclose(vertices[:, 2], vertices[:, 2].max()))
        corner = vertices[top[np.argmax(vertices[top, 0] - vertices[top, 1])]]
        protected = np.flatnonzero(~np.all(vertices == corner, axis=1)).tolist()
        state = service.call('authoring.create', {'action_id': 'p1-rebuild-edit-session',
            'base_revision': source['revision'], 'producer': 'manual',
            'owned_entity_ids': [TABLE], 'editable_material_ids': [WOOD]})
        request = {'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
            'base_revision': source['revision'], 'action_id': 'p1-rebuild-edited-input',
            'patches': [{'target': 'material:' + WOOD, 'patch': {'base_color': [.29, .14, .055], 'roughness': .48}}],
            'geometry_brushes': [{'entity_id': TABLE, 'space': 'entity_local', 'center_m': corner.tolist(),
                'radius_m': .08, 'displacement_m': [0, 0, .04], 'falloff': 'smoothstep',
                'protected_vertex_indices': protected}]}
        response = service.call('authoring.edit', request)
        after = _read(entities(store)[TABLE]['geometry'], store.project_dir)
        displacement = after['vertices'] - vertices
        changed = np.flatnonzero(np.any(displacement != 0, axis=1))
        if (not len(changed) or not np.allclose(displacement[changed], [0, 0, .04], rtol=0, atol=.000001)
                or not np.array_equal(vertices[protected], after['vertices'][protected])
                or not np.array_equal(mesh['faces'], after['faces']) or not np.array_equal(mesh['uv'], after['uv'])):
            raise AssertionError('The specified tabletop edit did not reach the authored source')
        edited = store.snapshot()
        bound_input = {'table': entities(store)[TABLE], 'table_payload': geometry_bytes(store)[TABLE],
                       'material': edited['materials'][WOOD], 'source_seed': edited['seed'],
                       'camera': edited['camera'], 'render_settings': QUALITY}
        return {'request': request, 'input': bound_input, 'input_sha256': digest(bound_input),
                'edit_checkpoint_id': response['checkpoint_id'], 'edited_revision': edited['revision'],
                'changed_vertex_indices': changed.tolist(),
                'maximum_displacement_m': float(np.linalg.norm(displacement, axis=1).max())}
    finally:
        service.manager.close()


def consume(store, folder):
    from pygltflib import GLTF2

    service = StudioService(store)
    try:
        delivered = service.call('export.glb', {'path': str(folder / 'room.glb'),
            'export_mode': 'source', 'require_material_fidelity': True})
        glb = Path(delivered['path'])
        independent = compare_glb(ply_projection(store), store.project_dir, glb)
        materials = [material.to_dict() for material in GLTF2().load(str(glb)).materials]
        walk = service.call('physics.sweep', WALK)
        wall_walk = service.call('physics.sweep', WALL_WALK)
        native = service.call('render.start', {'settings': QUALITY, 'wait': True, 'timeout': 240})
        if native['status'] != 'completed':
            raise RuntimeError(native)
        frame = Path(native['output_dir']) / 'frame.json'
        metadata = load(frame)
        for key, name in [('png', 'frame.png'), ('linear_exr', 'linear.exr')]:
            shutil.copyfile(metadata['paths'][key], folder / name)
        return {'glb': file_record(glb), 'materials': materials,
                'geometry': {key: independent.get(key) for key in ('passed', 'counts', 'tolerances', 'failures')},
                'walk': walk, 'wall_walk': wall_walk, 'native_job_id': native['id'],
                'native_settings': metadata['settings'], 'native_renderer': metadata['renderer'],
                'png': file_record(folder / 'frame.png'), 'linear_exr': file_record(folder / 'linear.exr')}
    finally:
        service.manager.close()


def prepare_continuation(output):
    folder = output / 'continued'
    store = ProjectStore.create(folder / 'project', source=load(output / 'initial-source.json'))
    prepared = procedural_progress.begin(RECIPE, store.snapshot(), store.project_dir)['result']
    last, baseline = run_stages(store, prepared, STAGES)
    baseline_payloads = geometry_bytes(store)
    edit = edit_table(store)
    checkpoint = procedural_progress.reconcile(last['progress_id'], store.snapshot(), store.project_dir,
                                               expected_checkpoint=last['checkpoint_id'])['result']
    atomic_json(folder / 'resume.json', {'pid': os.getpid(), 'producer': checkpoint,
        'source_hash': digest(store.snapshot()), 'source_revision': store.snapshot()['revision'],
        'original_build': baseline, 'baseline_payloads': baseline_payloads, 'edit': edit})


def run_branch(output, branch):
    folder = output / branch
    if branch == 'continued':
        restart = load(folder / 'resume.json')
        store = ProjectStore.open(folder / 'project')
        if digest(store.snapshot()) != restart['source_hash'] or os.getpid() == restart['pid']:
            raise AssertionError('Resume requires a fresh interpreter and the exact edited source')
        state, receipts = run_stages(store, restart['producer'], STAGES[1:])
        edit = restart['edit']
    else:
        store = ProjectStore.create(folder / 'project', source=load(output / 'initial-source.json'))
        prepared = procedural_progress.begin(RECIPE, store.snapshot(), store.project_dir)['result']
        first, initial_run = run_stages(store, prepared, STAGES[:1])
        edit = edit_table(store)
        state, continuation = run_stages(store, first, STAGES[1:])
        receipts = initial_run + continuation
    if not state['complete'] or not receipts:
        raise AssertionError(state)
    atomic_json(folder / 'measurement.json', {'pid': os.getpid(), 'implementation_hash': implementation_hash(),
        'executions': receipts, 'final_producer': state, 'geometry_payloads': geometry_bytes(store),
        'edit': edit, 'consumers': consume(store, folder)})


def path_result(result):
    return {key: result[key] for key in ('blocked', 'hits', 'position', 'distance', 'steps', 'max_step_m')}


def qualify(output):
    output.mkdir(parents=True, exist_ok=False)
    source = empty_project('Ordinary P1 edited room rebuild comparison')
    source['seed'] = QUALITY['seed']
    source['camera'].update(CAMERA)
    source['lights'].append({'id': 'qualification-key', 'name': 'P1 key light', 'type': 'point',
        'enabled': True, 'position': [1.1, -1.5, 2.65], 'rotation': [0, 0, 0],
        'color': [1, .95, .88], 'intensity': 55})
    atomic_json(output / 'initial-source.json', source)
    for phase in ('prepare', 'continued', 'clean'):
        with (output / (phase + '.log')).open('w', encoding='utf-8') as log:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), '--output', str(output),
                            '--phase', phase], check=True, stdout=log, stderr=subprocess.STDOUT)
    continued = load(output / 'continued/measurement.json')
    clean = load(output / 'clean/measurement.json')
    restart = load(output / 'continued/resume.json')
    a = ProjectStore.open(output / 'continued/project')
    b = ProjectStore.open(output / 'clean/project')
    source_comparison = compare_relocated_source(ply_projection(a), a.project_dir, ply_projection(b), b.project_dir)
    left, right = continued['consumers'], clean['consumers']
    continued_runs = [row['executed_chunk_id'] for row in continued['executions']]
    clean_runs = [row['executed_chunk_id'] for row in clean['executions']]
    base_rows = {row['id']: row for row in restart['original_build'][-1]['chunks']}
    current_rows = {row['id']: row for row in continued['final_producer']['chunks']}
    clean_rows = {row['id']: row for row in clean['final_producer']['chunks']}
    retained = [identity for identity, hash_ in restart['baseline_payloads'].items()
                if continued['geometry_payloads'].get(identity) == hash_]
    impacted = {identity for row in continued['executions'] for chunk in row['chunks']
                if chunk['id'] == row['executed_chunk_id'] for identity in chunk['writes']}
    unaffected = set(restart['baseline_payloads']) - impacted - {TABLE}
    checks = {
        'same_authored_edit_seed_and_quality': continued['edit']['input'] == clean['edit']['input']
            and left['native_settings'] == right['native_settings'],
        'same_recipe': continued['final_producer']['plan_fingerprint'] == clean['final_producer']['plan_fingerprint'],
        'resume_with_fresh_process': len({restart['pid'], continued['pid'], clean['pid']}) == 3,
        'continued_executed_only_dirty_chunks': continued_runs == list(STAGES[1:])
            and restart['producer']['dirty_chunk_ids'] == list(STAGES[1:])
            and all(current_rows[key]['execution_count'] - base_rows[key]['execution_count'] == (key in continued_runs)
                    for key in STAGES),
        'clean_rebuilt_all_chunks': clean_runs == list(STAGES)
            and all(clean_rows[key]['execution_count'] == 1 for key in STAGES),
        'blockout_generation_reused': STAGES[0] in restart['producer']['reused_chunk_ids']
            and current_rows[STAGES[0]]['generation_fingerprint'] == base_rows[STAGES[0]]['generation_fingerprint'],
        'unaffected_mesh_payloads_retained': bool(unaffected) and unaffected <= set(retained),
        'authored_geometry_and_materials_equivalent': source_comparison['passed'],
        'independent_glb_geometry_and_materials_equivalent': left['geometry']['passed'] and right['geometry']['passed']
            and left['materials'] == right['materials'],
        'collider_sweeps_equivalent': left['walk']['blocked'] and left['wall_walk']['blocked']
            and all(path_result(left[key]) == path_result(right[key]) for key in ('walk', 'wall_walk')),
        'native_png_and_linear_exr_exact': all(left[key]['sha256'] == right[key]['sha256']
                                              for key in ('png', 'linear_exr')),
    }
    report = {'schema': 'imaginery.p1-edited-room-clean-rebuild.v1', 'basis_kind': 'application',
              'implementation_hash': implementation_hash(), 'passed': all(checks.values()), 'checks': checks,
              'execution_counts': {'continued': len(continued_runs), 'clean': len(clean_runs)},
              'executed_chunks': {'continued': continued_runs, 'clean': clean_runs},
              'unaffected_mesh_ids': sorted(unaffected), 'retained_mesh_payload_ids': sorted(retained),
              'branch_sources': {'continued': digest(a.snapshot()), 'clean': digest(b.snapshot())},
              'part_comparison': {'checks': source_comparison['checks'], 'part_count': len(source_comparison['parts']),
                                  'failures': source_comparison['failures']},
              'branch_measurements': {name: file_record(output / name / 'measurement.json')
                                      for name in ('continued', 'clean')},
              'scope': 'One edited P1 procedural room, ordinary producer scheduling and actual Linux CPU consumers.'}
    atomic_json(output / 'qualification.json', report)
    if not report['passed']:
        raise AssertionError({name: value for name, value in checks.items() if not value})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--phase', choices=('prepare', 'continued', 'clean'))
    args = parser.parse_args()
    output = args.output.resolve()
    if args.phase is None:
        qualify(output)
    elif args.phase == 'prepare':
        prepare_continuation(output)
    else:
        run_branch(output, args.phase)


if __name__ == '__main__':
    main()

"""Exercise one retained cloth normal repair with native and delivered consumers.

The ordinary edit, source correspondence, raw films, decoded delivery and fresh
portable process have separate receipts. Image acceptance is supplied by an
actual host review after the images exist. Prior evidence is never overwritten.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

import numpy as np

from imaginery import renderer
from imaginery.authoring_geometry import _read
from imaginery.cloth_normals import POLICY
from imaginery.meshes import effective_material_id, topology_report, write_ply
from imaginery.portability import verify_bundle
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, digest
from imaginery.surface_domain import read_surface_domain
from consume_asset_exports_v051 import (CONVERSION, accessor, compare_relocated_source,
                                       restore_archive)
from qualify_cloth_surface_v051 import (CAMERAS, ENTITY, LIGHTS, PART, SETTINGS, WALLS,
    embedded_materials, maps, obj, part, room_glb_comparison, room_reader_projection)


ROOT = Path(__file__).resolve().parents[1]
PROCESS = uuid.uuid4().hex
EXITS = ('cloth_grazing_failure_causally_repaired', 'cloth_smooth_normal_policy_retained',
         'cloth_native_glb_normal_fidelity', 'cloth_domain_paint_geometry_preserved',
         'cloth_normal_portable_replay_verified')


def load(path):
    return json.loads(Path(path).read_text())


def retain(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain the earlier result; select a new attempt: ' + str(path))
    atomic_json(path, value)
    return value


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def require(checks):
    failed = {key: value for key, value in checks.items() if value is not True}
    if failed:
        raise AssertionError(failed)


def sealed(output):
    contract = load(output / 'contract.json')
    require({'same_application': implementation_hash() == contract['implementation_hash'],
             'same_harness': file_sha256(__file__) == contract['harness']['sha256']})
    for row in contract['helper_files']:
        require({'same_helper_' + Path(row['path']).name: file_sha256(row['path']) == row['sha256']})
    return contract


def call(service, output, label, operation, arguments):
    retain(output / (label + '-request.json'), {'operation': operation, 'arguments': arguments})
    started = time.monotonic()
    try:
        result = service.call(operation, copy.deepcopy(arguments))
    except Exception as exc:
        retain(output / (label + '-failure.json'), {'type': type(exc).__name__, 'detail': str(exc)})
        raise
    retain(output / (label + '-result.json'), result)
    retain(output / (label + '-timing.json'), {'elapsed_seconds': time.monotonic() - started,
                                             'process': PROCESS, 'pid': os.getpid()})
    return result


def domain(source, project):
    return read_surface_domain(project, part(source)['surface_domain'], entity_id=ENTITY,
                               part_id=PART, mesh_ref=part(source))


def raw(path):
    mi, _ = renderer._runtime()
    return np.asarray(mi.Bitmap(str(path)))


def inspection(source, project, camera, light, *, neutral=False):
    """Explicit read-only inspection projection; full authored scene is kept."""
    snapshot = prepare_snapshot(copy.deepcopy(source), project)
    if neutral:
        target = obj(snapshot)
        entities = {entity['id']: entity for entity in snapshot['entities']}
        parent_id = target.get('parent')
        while parent_id:
            ancestor = entities[parent_id]
            require({'neutral_ancestor_has_identity_transform':
                ancestor.get('position', [0, 0, 0]) == [0, 0, 0]
                and ancestor.get('rotation', [0, 0, 0]) == [0, 0, 0]
                and ancestor.get('scale', [1, 1, 1]) == [1, 1, 1],
                'neutral_ancestor_was_visible': ancestor.get('visible', True) is True})
            parent_id = ancestor.get('parent')
        # This fixture has identity ancestors. Detaching only this read-only
        # projection keeps its world transform while other shapes are hidden.
        target['parent'] = None
    for entity in snapshot['entities']:
        if entity['id'] in WALLS or neutral and entity['id'] != ENTITY:
            entity['visible'] = False
    snapshot['camera'].update(copy.deepcopy(CAMERAS[camera]))
    snapshot['lights'][0].update(copy.deepcopy(LIGHTS[light]))
    if neutral:
        target = obj(snapshot)
        mid = effective_material_id(target, part(snapshot))
        snapshot['materials'][mid] = {**snapshot['materials'][mid], 'base_color': [.4, .4, .4],
            'roughness': .7, 'metallic': 0., 'textures': {}, 'texture_factors': {}, 'fields': {}}
    return snapshot


def render_view(source, project, output, label, camera='edge', light='A', *, neutral=False, decoded=None):
    folder = output / label
    folder.mkdir(parents=True, exist_ok=False)
    snapshot = inspection(source, project, camera, light, neutral=neutral)
    if decoded is not None:
        target = obj(snapshot)
        target.update(parent=None, position=[0, 0, 0], rotation=[0, 0, 0], scale=[1, 1, 1])
        target['geometry'] = {'path': str(decoded), 'format': 'ply', 'render_parts': False}
    retain(folder / 'inspection-source.json', snapshot)
    started = time.monotonic()
    result = renderer.render_snapshot(snapshot, project, folder / 'native', SETTINGS)
    require({'native_render_completed': result['status'] == 'completed' and result.get('finite') is True})
    require({'cloth_shape_is_rendered': any(ENTITY in identity
        for identity in result['scene_audit']['shapes'])})
    receipt = {'implementation_hash': implementation_hash(), 'source_revision': source['revision'],
        'source_digest': digest(source), 'camera': camera, 'light': light, 'settings': SETTINGS,
        'projection': {'hidden_ids': [entity['id'] for entity in snapshot['entities']
                                     if entity.get('visible') is False],
                       'neutral_normal_isolation': neutral,
                       'identity_ancestors_detached_for_neutral_view': neutral,
                       'light_override': LIGHTS[light], 'source_written': False},
        'decoded_mesh': record(decoded) if decoded is not None else None,
        'snapshot': record(folder / 'inspection-source.json'),
        'image': record(result['paths']['png']), 'raw': record(result['paths']['linear_exr']),
        'elapsed_seconds': time.monotonic() - started, 'result': result}
    retain(folder / 'receipt.json', receipt)
    return receipt


def rays(source, project, evidence, diagnosis):
    snapshot = inspection(source, project, 'edge', 'A')
    scene, _, _ = renderer._build(snapshot, project, SETTINGS)
    mi, dr = renderer._runtime()
    retained = [row['pixel'] for row in diagnosis['native_primary_ray_samples']]
    require({'exact_retained_33_rays': len(retained) == 33})
    pixels = retained + [[x, y] for y in (100, 400, 700) for x in range(390, 456)]
    pixels = np.asarray(pixels, dtype=np.int32)
    ray, _ = scene.sensors()[0].sample_ray(0., .5,
        mi.Point2f((pixels[:, 0].astype(np.float32) + .5) / 640,
                   (pixels[:, 1].astype(np.float32) + .5) / 800), mi.Point2f(.5, .5))
    si = scene.ray_intersect(ray)
    valid = np.asarray(si.is_valid())
    geo = np.asarray(dr.dot(-ray.d, si.n))
    smooth = np.asarray(dr.dot(-ray.d, si.sh_frame.n))
    positions = np.asarray(si.p).T
    geometric = np.asarray(si.n).T
    normal = np.asarray(si.sh_frame.n).T
    rgb = raw(evidence['raw']['path'])
    rows = []
    for i, (x, y) in enumerate(pixels):
        shape = si.shape[i].id() if valid[i] else None
        cloth = bool(valid[i] and ENTITY in str(shape))
        rows.append({'pixel': [int(x), int(y)], 'set': 'retained' if i < len(retained) else 'scan',
            'valid': bool(valid[i]), 'cloth_hit': cloth, 'shape': shape,
            'primitive': int(np.asarray(si.prim_index)[i]) if cloth else None,
            'position_m': positions[i].tolist() if cloth else None,
            'geometric_normal': geometric[i].tolist() if cloth else None,
            'shading_normal': normal[i].tolist() if cloth else None,
            'geometric_view_cosine': float(geo[i]) if cloth else None,
            'shading_view_cosine': float(smooth[i]) if cloth else None,
            'linear_rgb': rgb[y, x, :3].tolist(),
            'normal_horizon_failure': bool(cloth and geo[i] > 0 and smooth[i] <= 0)})
    return {'rows': rows, 'retained_count': len(retained),
            'normal_horizon_failures': sum(row['normal_horizon_failure'] for row in rows),
            'zero_radiance_cloth_hits': sum(row['cloth_hit'] and max(row['linear_rgb']) == 0 for row in rows)}


def correspondence(before, after, project, measurement):
    original = _read(part(before), project)
    updated = _read(part(after), project)
    old_domain, new_domain = domain(before, project), domain(after, project)
    # An independent direct lattice index construction, not the producer stencil.
    old_nu, nv = 48, 64
    nu = 384
    old_half = len(original['vertices']) // 2
    new_half = len(updated['vertices']) // 2
    indices = []
    for side in range(2):
        indices.extend(side * new_half + j * (nu + 1) + i * 8
                       for j in range(nv + 1) for i in range(old_nu + 1))
        offset = (nu + 1) * (nv + 1)
        for edge in range(4):
            old_count, new_count, stride = (old_nu, nu, 8) if edge % 2 == 0 else (nv, nv, 1)
            indices.extend(side * new_half + offset + i * stride for i in range(old_count + 1))
            offset += new_count + 1
    indices = np.asarray(indices)
    before_maps, _ = maps(before, project)
    after_maps, _ = maps(after, project)
    before_other = [e for e in before['entities'] if e['id'] != ENTITY]
    after_other = [e for e in after['entities'] if e['id'] != ENTITY]
    old_pair = original['vertices'][:old_half] - original['vertices'][old_half:]
    new_pair = updated['vertices'][:new_half] - updated['vertices'][new_half:]
    checks = {'all_6826_samples_kept': len(indices) == 6826,
        'source_positions_exact': np.array_equal(updated['vertices'][indices], original['vertices']),
        'source_uv_exact': np.array_equal(updated['uv'][indices], original['uv']),
        'material_coordinates_exact': np.array_equal(np.asarray(new_domain['uv_m'])[indices], old_domain['uv_m']),
        'producer_correspondence_agrees': indices.tolist() == measurement['coarse_to_fine'],
        'same_domain_identity': new_domain['domain_id'] == old_domain['domain_id'],
        'same_six_chart_identities': new_domain['chart_ids'] == old_domain['chart_ids'] and len(new_domain['chart_ids']) == 6,
        'paint_stack_exact': obj(before)['params']['surface_paint'] == obj(after)['params']['surface_paint'],
        'compiled_maps_exact': {k: v['sha256'] for k, v in before_maps.items()} == {k: v['sha256'] for k, v in after_maps.items()},
        'other_entities_exact': before_other == after_other,
        'scene_fields_exact': all(before.get(key) == after.get(key) for key in
            ('camera', 'lights', 'materials', 'timeline', 'clock', 'actors', 'actor_attachments')),
        'closed_shell': topology_report(updated['vertices'], updated['faces'])['closed'],
        'paired_thickness_preserved': bool(np.max(np.abs(new_pair[:, 1] - .003)) < .000001
            and np.max(np.abs(new_pair[:, [0, 2]])) < .000001),
        'original_paired_thickness_valid': bool(np.max(np.abs(old_pair[:, 1] - .003)) < .000001),
        'stored_view_independent_policy': obj(after)['params']['room_authoring']['normal_refinement']['normal_policy'] == POLICY}
    checks = {key: bool(value) for key, value in checks.items()}
    require(checks)
    return {'passed': True, 'checks': checks, 'old_vertices': len(original['vertices']),
        'new_vertices': len(updated['vertices']), 'new_triangles': len(updated['faces']),
        'before_material_maps': before_maps, 'after_material_maps': after_maps}


def run(output, bundle, diagnosis_path):
    output.mkdir(parents=True, exist_ok=False)
    shutil.copy2(bundle, output / 'input.imaginery.zip')
    shutil.copy2(diagnosis_path, output / 'inherited-diagnosis.json')
    shutil.copy2(__file__, output / 'executed_harness.py')
    retain(output / 'contract.json', {'schema': 'imaginery.cloth-normal-qualification.v1',
        'task_id': 'P2-CLOTH-NORMAL-01', 'implementation_hash': implementation_hash(),
        'harness': record(__file__), 'helper_files': [record(ROOT / 'tools' / name) for name in
            ('qualify_cloth_surface_v051.py', 'consume_asset_exports_v051.py')],
        'input_bundle': record(output / 'input.imaginery.zip'), 'diagnosis': record(output / 'inherited-diagnosis.json'),
        'process_instance': PROCESS, 'settings': SETTINGS, 'cameras': CAMERAS, 'lights': LIGHTS,
        'candidate': {'grid': [384, 64], 'policy': POLICY}, 'exit_checks': EXITS,
        'visual_review_automatically_generated': False})
    project = output / 'project'
    restore_archive(output / 'input.imaginery.zip', project)
    service = StudioService(ProjectStore.open(project))
    try:
        before = service.store.snapshot()
        retain(output / 'before-source.json', before)
        baseline = render_view(before, project, output, 'baseline-edge-A')
        diagnosis = load(output / 'inherited-diagnosis.json')
        before_rays = rays(before, project, baseline, diagnosis)
        retain(output / 'baseline-rays.json', before_rays)
        old_black = {tuple(row['pixel']) for row in diagnosis['native_primary_ray_samples']
                     if max(row['raw_linear_rgb']) == 0}
        require({'exact_17_original_black_pixels': len(old_black) == 17,
                 'exact_scan_pixel_count': len(before_rays['rows']) == 33 + 198})
        require({'original_17_black_rays_reproduced': all(row['normal_horizon_failure']
            and max(row['linear_rgb']) == 0 for row in before_rays['rows'][:33] if tuple(row['pixel']) in old_black)})
        state = call(service, output, 'create-owned-session', 'authoring.create', {
            'producer': 'manual', 'owned_entity_ids': [ENTITY], 'editable_material_ids': [],
            'base_revision': before['revision'], 'action_id': 'cloth-normal-session'})
        request = {'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
            'base_revision': state['base_revision'], 'action_id': 'refine-smooth-cloth',
            'cloth_refinements': [{'entity_id': ENTITY, 'part_id': PART,
                'expected_mesh_sha256': part(before)['artifact_sha256'],
                'expected_domain_sha256': part(before)['surface_domain']['sha256'], 'to_grid': [384, 64]}]}
        changed = call(service, output, 'refine', 'authoring.edit', request)
        after = service.store.snapshot()
        retain(output / 'after-source.json', after)
        replay = call(service, output, 'replay', 'authoring.edit', request)
        require({'idempotent_action': replay.get('replayed') is True
            and replay['checkpoint_id'] == changed['checkpoint_id']
            and replay['base_revision'] == changed['base_revision']
            and service.store.snapshot() == after})
        retain(output / 'correspondence.json', correspondence(before, after, project, changed['cloth_measurements'][0]))
        # A real ordinary observation exercises the public checkpoint consumer.
        observed = call(service, output, 'ordinary-observe', 'authoring.observe', {
            'session_id': changed['session_id'], 'expected_checkpoint': changed['checkpoint_id'],
            'base_revision': changed['base_revision'], 'action_id': 'observe-normal-room',
            'camera': CAMERAS['room'], 'settings': {**SETTINGS, 'width': 640, 'height': 480}, 'timeout_seconds': 600})
        job = service.manager.status(observed['job_id'])
        retain(output / 'ordinary-observation-job.json', job)
        require({'ordinary_observation_completed': job['status'] == 'completed',
                 'observation_source_unchanged': service.store.snapshot() == after})
        views = {}
        for light in ('A', 'B'):
            for camera in ('front', 'back', 'grazing', 'edge'):
                label = f'{camera}-{light}'
                views[label] = render_view(after, project, output, label, camera, light)
        retain(output / 'views.json', views)
        after_rays = rays(after, project, views['edge-A'], diagnosis)
        retain(output / 'repaired-rays.json', after_rays)
        require({'same_selected_ray_hit_set': [r['cloth_hit'] for r in before_rays['rows']] ==
                     [r['cloth_hit'] for r in after_rays['rows']],
                 'no_pinned_normal_horizon_failures': after_rays['normal_horizon_failures'] == 0,
                 'no_pinned_zero_radiance_cloth_hits': after_rays['zero_radiance_cloth_hits'] == 0})
        glb = call(service, output, 'export-glb', 'export.glb', {'path': str(output / 'cloth-normal.glb'),
            'export_mode': 'source', 'candidate_only': True})
        material = embedded_materials(after, project, glb['path'])
        retain(output / 'embedded-materials.json', material)
        independent, projection = room_glb_comparison(after, project, glb['path'], material)
        retain(output / 'independent-glb.json', independent)
        retain(output / 'consumer-projection.json', projection)
        require({'independent_glb_passed': independent['passed'],
                 'all_37_parts_within_one_micrometre': len(independent['parts']) == 37
                    and all(row['measurements']['raw_world_positions']['maximum_error'] <= .000001
                            for row in independent['parts'])})
        neutral_delivery(after, project, output, Path(glb['path']))
        bundle_result = call(service, output, 'export-portable', 'project.bundle', {
            'path': str(output / 'cloth-normal.imaginery.zip'), 'candidate_only': True})
        retain(output / 'portable-verification.json', verify_bundle(bundle_result['path']))
        restore_archive(bundle_result['path'], output / 'portable-project')
        require({'exports_preserve_source': service.store.snapshot() == after})
    finally:
        service.manager.close()
    child = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'reopen', '--output', str(output)],
        capture_output=True, text=True, env=os.environ.copy(), timeout=900)
    retain(output / 'fresh-process.json', {'exit_code': child.returncode, 'stdout': child.stdout,
        'stderr': child.stderr, 'parent_process': PROCESS})
    require({'portable_child_succeeded': child.returncode == 0})
    sealed(output)
    retain(output / 'automatic-results.json', {'implementation_hash': implementation_hash(),
        'results': {EXITS[0]: True, EXITS[1]: None, EXITS[2]: True, EXITS[3]: True, EXITS[4]: True},
        'actual_host_visual_review_required': True, 'full_P2_complete': False, 'product_accepted': False})
    print(json.dumps({'output': str(output), 'state': 'automatic_checks_passed_actual_image_review_pending'}))


def neutral_delivery(source, project, output, glb_path):
    from pygltflib import GLTF2
    gltf = GLTF2().load(str(glb_path))
    require({'delivered_positions_bake_world_transforms': (gltf.extras or {}).get('export_mode') in {'source', 'static_snapshot'},
             'delivered_nodes_have_identity_transforms': all(not node.matrix and not node.translation
                 and not node.rotation and not node.scale for node in gltf.nodes)})
    candidates = [p for mesh in gltf.meshes for p in mesh.primitives
                  if (p.extras or {}).get('source_entity_id') == ENTITY]
    require({'one_decoded_cloth_primitive': len(candidates) == 1})
    primitive = candidates[0]
    vertices = accessor(gltf, primitive.attributes.POSITION) @ CONVERSION[:3, :3]
    normals = accessor(gltf, primitive.attributes.NORMAL) @ CONVERSION[:3, :3]
    faces = accessor(gltf, primitive.indices).reshape(-1, 3)
    uv = accessor(gltf, primitive.attributes.TEXCOORD_0)
    decoded = output / 'independently-decoded-cloth.ply'
    write_ply(decoded, vertices, faces, normals, uv)
    results = {}
    for camera in ('front', 'edge'):
        native = render_view(source, project, output, 'neutral-source-' + camera, camera, 'A', neutral=True)
        delivered = render_view(source, project, output, 'neutral-glb-' + camera, camera, 'A', neutral=True, decoded=decoded)
        a, b = raw(native['raw']['path'])[:, :, :3], raw(delivered['raw']['path'])[:, :, :3]
        error = np.abs(a.astype(float) - b.astype(float))
        results[camera] = {'native': native, 'decoded': delivered,
            'mean_absolute_linear_error': float(error.mean()), 'maximum_linear_error': float(error.max()),
            'source_zero_rgb_pixels': int(np.count_nonzero(np.max(a, axis=2) == 0)),
            'decoded_zero_rgb_pixels': int(np.count_nonzero(np.max(b, axis=2) == 0)),
            'scope': 'Matched native rendering from independently decoded GLB normals and world geometry; numerical agreement is measured separately from source array tolerances.'}
        require({'neutral_delivery_mean_linear_agreement': float(error.mean()) < .001})
    retain(output / 'neutral-delivery.json', results)


def reopen(output):
    contract = sealed(output)
    project = output / 'portable-project'
    service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot()
        original = load(output / 'after-source.json')
        a, _ = room_reader_projection(original, output / 'project')
        b, _ = room_reader_projection(source, project)
        comparison = compare_relocated_source(a, output / 'project', b, project)
        retain(output / 'portable-source-comparison.json', comparison)
        views = load(output / 'views.json')
        view = render_view(source, project, output, 'portable-edge-A', 'edge', 'A')
        before_maps, _ = maps(original, output / 'project')
        after_maps, _ = maps(source, project)
        checks = {'independent_source_comparison': comparison['passed'],
            'policy_retained': obj(source)['params']['room_authoring']['normal_refinement']['normal_policy'] == POLICY,
            'maps_rebuilt_exact': {k: v['sha256'] for k, v in before_maps.items()} == {k: v['sha256'] for k, v in after_maps.items()},
            'png_bytes_exact': view['image']['sha256'] == views['edge-A']['image']['sha256'],
            'raw_pixels_exact': np.array_equal(raw(view['raw']['path']), raw(views['edge-A']['raw']['path'])),
            'different_process': PROCESS != contract['process_instance'],
            'current_application': implementation_hash() == contract['implementation_hash'],
            'source_unchanged': source == service.store.snapshot()}
        checks = {key: bool(value) for key, value in checks.items()}
        require(checks)
        retain(output / 'portable-reopen-summary.json', {'passed': True, 'checks': checks,
            'process_instance': PROCESS, 'implementation_hash': implementation_hash()})
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('run', 'reopen'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--diagnosis', type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    os.environ['IMAGINERY_RESOURCE_STATE'] = str(output / 'resources')
    if args.phase == 'run':
        if not args.bundle or not args.diagnosis:
            parser.error('run requires --bundle and --diagnosis')
        run(output, args.bundle.resolve(), args.diagnosis.resolve())
    else:
        reopen(output)


if __name__ == '__main__':
    main()

"""Qualify a bounded shared editable source through native and pinned Ink consumers.

Run: PYTHONPATH=app python tools/qualify_ink_surface_v051.py run --output NEW_DIR
The portable check launches this same file in a fresh Python process. Every
image, source edit and failed attempt is retained. This runner measures source
and consumer correspondence; it never invents a visual review or full P2 exit.
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import zipfile

import numpy as np
from PIL import Image, ImageDraw

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, effective_material_id, write_ply
from imaginery.portability import verify_bundle
from imaginery.provenance import DependencyClosure, file_sha256, implementation_hash, source_basis
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json, empty_project
from imaginery.surface_domain import read_surface_domain


ROOT = Path(__file__).resolve().parents[1]
ENTITY = 'instrument'
PANEL = 'face-panel'
PROCESS_INSTANCE = uuid.uuid4().hex
INK_SETTINGS = {'width': 512, 'height': 384, 'spacing_m': .008,
    'max_splats': 50000, 'seed': 173, 'yaw_degrees': 24,
    'pitch_degrees': 12, 'light_direction': [-.4, .8, .7], 'ambient': .35}
NATIVE_SETTINGS = {'width': 640, 'height': 480, 'spp': 48, 'batch_spp': 16,
    'seed': 173, 'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 5,
    'denoise': True, 'aov': False, 'threads': 2, 'memory_budget_bytes': 2000000000}
CAMERA = {'position': [.68, -1.05, .69], 'target': [0, 0, .245], 'up': [0, 0, 1], 'fov': 37}
STROKE = {'stroke_id': 'red-inspection-stripe',
    'uv_path_m': [[.026, .052], [.34, .052]], 'radius_m': .013,
    'opacity': 1, 'falloff': 'smoothstep',
    'base_color': [.75, .018, .012], 'roughness': .82}


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def retain(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain earlier evidence; choose a fresh output: ' + str(path))
    atomic_json(path, value)
    return value


def require(checks):
    failed = {key: value for key, value in checks.items() if value is not True}
    if failed:
        raise AssertionError(failed)


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def target(source):
    return next(entity for entity in source['entities'] if entity['id'] == ENTITY)


def panel(source):
    return next(part for part in active_geometry_parts(target(source)) if part['id'] == PANEL)


def domain(source, root):
    return read_surface_domain(root, panel(source)['surface_domain'], entity_id=ENTITY, part_id=PANEL)


def material_maps(source, root):
    snapshot = prepare_snapshot(source, root)
    part = panel(snapshot)
    value = snapshot['materials'][effective_material_id(target(snapshot), part)]
    return {name: record(Path(root) / (spec['path'] if isinstance(spec, dict) else spec))
            for name, spec in value.get('textures', {}).items() if spec}


def dependency_hashes(source, root):
    return {path: value['sha256'] for path, value in DependencyClosure(source, root).records.items()}


def call(service, output, label, operation, arguments):
    retain(output / (label + '-request.json'), {'operation': operation, 'arguments': arguments})
    started = time.monotonic()
    try:
        result = service.call(operation, copy.deepcopy(arguments))
    except Exception as exc:
        retain(output / (label + '-error.json'), {'type': type(exc).__name__, 'detail': str(exc),
            'elapsed_seconds': time.monotonic() - started, 'process_instance': PROCESS_INSTANCE})
        raise
    retain(output / (label + '-result.json'), result)
    retain(output / (label + '-timing.json'), {'elapsed_seconds': time.monotonic() - started,
        'process_id': os.getpid(), 'process_instance': PROCESS_INSTANCE})
    return result


def edit(service, output, state, label, **arguments):
    result = call(service, output, label, 'authoring.edit', {
        'session_id': state['session_id'], 'base_revision': state['base_revision'],
        'expected_checkpoint': state['checkpoint_id'], 'action_id': label, **arguments})
    atomic_json(output / 'state.json', result)
    retain(output / (label + '-source.json'), service.store.snapshot())
    return result


def mesh_part(project, name, vertices, faces, normals, uv, material):
    relative = 'geometry/source/' + name + '.ply'
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    write_ply(path, vertices, faces, normals, uv)
    return {'id': name, 'path': relative, 'format': 'ply', 'material': material,
            'artifact_sha256': file_sha256(path)}


def box_part(project, name, low, high, material):
    x, y, z = low
    X, Y, Z = high
    quads = [([(x, y, z), (X, y, z), (X, y, Z), (x, y, Z)], [0, -1, 0]),
             ([(X, Y, z), (x, Y, z), (x, Y, Z), (X, Y, Z)], [0, 1, 0]),
             ([(x, Y, z), (x, y, z), (x, y, Z), (x, Y, Z)], [-1, 0, 0]),
             ([(X, y, z), (X, Y, z), (X, Y, Z), (X, y, Z)], [1, 0, 0]),
             ([(x, y, Z), (X, y, Z), (X, Y, Z), (x, Y, Z)], [0, 0, 1]),
             ([(x, Y, z), (X, Y, z), (X, y, z), (x, y, z)], [0, 0, -1])]
    vertices, faces, normals, uv = [], [], [], []
    for points, normal in quads:
        start = len(vertices)
        vertices.extend(points)
        normals.extend([normal] * 4)
        uv.extend([[0, 0], [1, 0], [1, 1], [0, 1]])
        faces.extend([[start, start + 1, start + 2], [start, start + 2, start + 3]])
    return mesh_part(project, name, vertices, faces, normals, uv, material)


def make_source(project):
    """One authored multi-part instrument; patterned maps are source inputs."""
    project.mkdir(parents=True)
    source = empty_project('Ink shared-source instrument housing')
    source['camera'].update(CAMERA)
    source['environment'].update(color=[.68, .75, .86], strength=.7)
    source['lights'] = [{'id': 'key', 'type': 'point', 'position': [.45, -.65, .95],
                         'color': [1, .92, .79], 'intensity': 12}]
    for name, color, roughness, metallic in [
        ('shell', [.025, .23, .27], .34, .28),
        ('trim', [.56, .59, .60], .28, .65),
        ('rubber', [.025, .033, .041], .76, 0),
        ('panel', [1, 1, 1], .48, 0),
        ('floor', [.13, .15, .18], .85, 0),
    ]:
        source['materials'][name] = {**copy.deepcopy(source['materials']['default']),
            'id': name, 'name': name, 'base_color': color, 'roughness': roughness, 'metallic': metallic}
    textures = project / 'textures/source'
    textures.mkdir(parents=True)
    image = Image.new('RGB', (128, 96), (211, 207, 181))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((6, 7, 121, 67), radius=7, outline=(55, 65, 63), width=2)
    draw.arc((34, 12, 93, 65), 192, 348, fill=(32, 43, 45), width=2)
    for angle in range(198, 346, 14):
        theta = math.radians(angle)
        draw.line([(63 + 25 * math.cos(theta), 40 + 25 * math.sin(theta)),
                   (63 + 22 * math.cos(theta), 40 + 22 * math.sin(theta))], fill=(30, 38, 39), width=1)
    draw.line((63, 40, 82, 22), fill=(153, 55, 31), width=2)
    draw.ellipse((59, 36, 67, 44), fill=(40, 47, 48))
    for x in range(10, 120, 8):
        draw.line((x, 87, x, 92 if x % 16 == 10 else 90), fill=(60, 65, 60))
    image.save(textures / 'panel-albedo.png')
    Image.new('L', (128, 96), 132).save(textures / 'panel-roughness.png')
    Image.new('RGB', (128, 96), (128, 128, 255)).save(textures / 'panel-normal.png')
    source['materials']['panel']['textures'] = {
        channel: {'path': 'textures/source/panel-' + suffix + '.png',
                  'uv_scale': [1 / .38, 1 / .26], 'wrap': 'clamp', 'filter': 'bilinear'}
        for channel, suffix in [('base_color', 'albedo'), ('roughness', 'roughness'), ('normal', 'normal')]}
    parts = [box_part(project, 'housing-shell', [-.21, -.055, .07], [.21, .065, .37], 'shell')]
    vertices, uv, faces = [], [], []
    nx, nz = 12, 8
    for row in range(nz + 1):
        for column in range(nx + 1):
            u, v = .38 * column / nx, .26 * row / nz
            vertices.append([u - .19, -.061, v + .09])
            uv.append([u, v])
    for row in range(nz):
        for column in range(nx):
            i = row * (nx + 1) + column
            faces.extend([[i, i + 1, i + nx + 2], [i, i + nx + 2, i + nx + 1]])
    parts.append(mesh_part(project, PANEL, vertices, faces, [[0, -1, 0]] * len(vertices), uv, 'panel'))
    for name, low, high, material in [
        ('trim-left', [-.207, -.069, .075], [-.191, -.051, .365], 'trim'),
        ('trim-right', [.191, -.069, .075], [.207, -.051, .365], 'trim'),
        ('trim-top', [-.191, -.069, .351], [.191, -.051, .367], 'trim'),
        ('trim-bottom', [-.191, -.069, .073], [.191, -.051, .089], 'trim'),
        ('foot-left', [-.17, -.047, 0], [-.095, .057, .073], 'rubber'),
        ('foot-right', [.095, -.047, 0], [.17, .057, .073], 'rubber'),
        ('handle-left', [-.139, -.01, .365], [-.112, .035, .447], 'rubber'),
        ('handle-right', [.112, -.01, .365], [.139, .035, .447], 'rubber'),
        ('handle-top', [-.139, -.01, .447], [.139, .035, .474], 'rubber'),
        ('button-left', [-.17, -.076, .29], [-.137, -.06, .325], 'rubber'),
        ('button-right', [.137, -.076, .29], [.17, -.06, .325], 'rubber'),
    ]:
        parts.append(box_part(project, name, low, high, material))
    entity = {'id': ENTITY, 'kind': 'mesh', 'name': 'Inspection instrument', 'material': 'shell',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'params': {}, 'geometry': {'parts': parts, 'render_parts': True}}
    floor = box_part(project, 'ground', [-.85, -.8, -.025], [.85, .8, 0], 'floor')
    source['entities'] = [entity, {'id': 'ground', 'kind': 'mesh', 'name': 'Ground', 'material': 'floor',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'params': {}, 'geometry': floor}]
    return source


def observe_ink(service, output, label, settings=None):
    source = service.store.snapshot()
    hashes = dependency_hashes(source, service.store.project_dir)
    result = call(service, output, label, 'ink.observe', {'entity_id': ENTITY,
        'expected_revision': source['revision'],
        'expected_basis': source_basis(source, service.store.project_dir)['fingerprint'],
        'settings': copy.deepcopy(settings or INK_SETTINGS)})
    checks = {'source_fields_unchanged': service.store.snapshot() == source,
        'source_dependencies_unchanged': all(file_sha256(path) == sha for path, sha in hashes.items()),
        'reported_source_unchanged': result['source_unchanged'] is True,
        'png_hash_matches': file_sha256(result['image']['path']) == result['image']['sha256'],
        'glb_hash_matches': file_sha256(result['glb']['path']) == result['glb']['sha256']}
    require(checks)
    shutil.copy2(result['image']['path'], output / (label + '.png'))
    retain(output / (label + '-checks.json'), checks)
    return result


def observe_native(service, output, state, label):
    before = service.store.snapshot()
    result = call(service, output, label, 'authoring.observe', {
        'session_id': state['session_id'], 'base_revision': state['base_revision'],
        'expected_checkpoint': state['checkpoint_id'], 'action_id': label,
        'camera': CAMERA, 'settings': NATIVE_SETTINGS, 'timeout_seconds': 600})
    job = service.manager.status(result['job_id'])
    raw = Path(job['output_dir']) / 'linear.exr'
    require({'native_completed': job['status'] == 'completed', 'raw_film_exists': raw.is_file(),
             'source_fields_unchanged': service.store.snapshot() == before})
    shutil.copy2(result['image_path'], output / (label + '.png'))
    shutil.copy2(raw, output / (label + '.exr'))
    retain(output / (label + '-job.json'), job)
    atomic_json(output / 'state.json', result)
    return result


def compare_images(first, second):
    a = np.asarray(Image.open(first).convert('RGB'), dtype=np.int16)
    b = np.asarray(Image.open(second).convert('RGB'), dtype=np.int16)
    if a.shape != b.shape:
        raise AssertionError('Image comparison needs equal dimensions')
    error = np.abs(a - b)
    return {'first': record(first), 'second': record(second),
        'changed_pixels': int(np.count_nonzero(error.max(axis=2) > 2)),
        'maximum_channel_difference': int(error.max()),
        'mean_channel_difference': float(error.mean()), 'encoded_channel_threshold': 2}


def glb_correspondence(source, root, path):
    """Decode glTF arrays and embedded pixels without Studio's GLB reader."""
    from pygltflib import GLTF2
    doc = GLTF2().load(str(path))
    binary = doc.binary_blob()
    def array(index):
        accessor = doc.accessors[index]
        view = doc.bufferViews[accessor.bufferView]
        width = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[accessor.type]
        dtype = np.dtype({5126: '<f4', 5125: '<u4', 5123: '<u2', 5121: 'u1'}[accessor.componentType])
        return np.ndarray((accessor.count, width), dtype=dtype, buffer=binary,
            offset=(view.byteOffset or 0) + (accessor.byteOffset or 0),
            strides=(view.byteStride or width * dtype.itemsize, dtype.itemsize)).copy()
    compiled = prepare_snapshot(source, root)
    parts = {p['id']: p for p in active_geometry_parts(target(compiled))}
    rows, seen = [], set()
    for mesh in doc.meshes:
        for primitive in mesh.primitives:
            extra = primitive.extras or {}
            if extra.get('source_entity_id') != ENTITY:
                raise AssertionError('Selected Ink GLB contains another source entity')
            pid = extra['source_part_id']
            expected = _read(parts[pid], root)
            position = array(primitive.attributes.POSITION)
            face = array(primitive.indices).reshape(-1, 3)
            uv = array(primitive.attributes.TEXCOORD_0)
            wanted = expected['vertices'][:, [0, 2, 1]] * [1, 1, -1]
            error = float(np.abs(position - wanted).max())
            checks = {'positions_within_2_um': error <= .000002,
                'faces_exact': bool(np.array_equal(face, expected['faces'])),
                'material_coordinates_exact': bool(np.array_equal(uv, expected['uv']))}
            row = {'part_id': pid, 'vertices': len(position), 'triangles': len(face),
                   'maximum_position_error_m': error, 'checks': checks}
            if pid == PANEL:
                material = compiled['materials'][effective_material_id(target(compiled), parts[pid])]
                info = doc.materials[primitive.material].pbrMetallicRoughness.baseColorTexture
                image = doc.images[doc.textures[info.index].source]
                view = doc.bufferViews[image.bufferView]
                payload = binary[(view.byteOffset or 0):(view.byteOffset or 0) + view.byteLength]
                actual = np.asarray(Image.open(io.BytesIO(payload)).convert('RGB'))
                spec = material['textures']['base_color']
                original = np.asarray(Image.open(Path(root) / spec['path']).convert('RGB'))
                checks['embedded_base_color_pixels_exact'] = bool(np.array_equal(actual, original))
                row['embedded_dimensions'] = list(Image.open(io.BytesIO(payload)).size)
            require(checks)
            rows.append(row)
            seen.add(pid)
    require({'all_source_parts_consumed': seen == set(parts)})
    return {'consumer': 'pygltflib with independent NumPy accessors and Pillow pixels',
            'passed': True, 'glb': record(path), 'parts': rows,
            'scope': 'Exact GLB input to Ink. The subsequent Ink importer has separately measured preview losses.'}


def validate_reopened(output, project):
    before = load(output / 'final-source.json')
    service = StudioService(ProjectStore.open(project))
    try:
        source = service.store.snapshot()
        maps = material_maps(source, project)
        original_maps = load(output / 'final-material-maps.json')
        closure = DependencyClosure(source, project)
        result = observe_ink(service, output, 'ink-portable-reopened')
        original = load(output / 'ink-final-result.json')
        old_domain = load(output / 'final-domain.json')
        current = domain(source, project)
        checks = {'project_identity_retained': source['id'] == before['id'],
            'source_revision_retained': source['revision'] == before['revision'],
            'surface_paint_retained': target(source)['params']['surface_paint'] == target(before)['params']['surface_paint'],
            'metric_domain_id_retained': current['domain_id'] == old_domain['domain_id'],
            'metric_domain_coordinates_exact': np.asarray(current['uv_m'], np.float32).tobytes() == np.asarray(old_domain['uv_m'], np.float32).tobytes(),
            'compiled_material_pixels_retained': {k: r['sha256'] for k, r in maps.items()} == {k: r['sha256'] for k, r in original_maps.items()},
            'all_dependencies_inside_relocated_project': all(Path(p).is_relative_to(project) for p in closure.records),
            'ink_png_bitwise_equal': result['image']['sha256'] == original['image']['sha256'],
            'distinct_interpreter_instance': PROCESS_INSTANCE != load(output / 'contract.json')['process_instance']}
        require(checks)
        return retain(output / 'portable-reopen-summary.json', {'passed': True, 'checks': checks,
            'process_id': os.getpid(), 'process_instance': PROCESS_INSTANCE, 'project': str(project),
            'ink_receipt': result['receipt_path'], 'implementation_hash': implementation_hash()})
    finally:
        service.manager.close()


def run(output, native=True):
    output.mkdir(parents=True, exist_ok=False)
    retain(output / 'contract.json', {'schema': 'imaginery.ink-surface-qualification.v1',
        'goal_id': 'IS-MASTER-2026-11-22-R1', 'task_id': 'INK-SOURCE-01',
        'implementation_hash': implementation_hash(), 'harness': record(__file__),
        'process_instance': PROCESS_INSTANCE, 'ink_settings': INK_SETTINGS,
        'native_settings': NATIVE_SETTINGS, 'native_camera': CAMERA, 'stroke': STROKE,
        'native_requested': native, 'part_addition_after_paint_required': True,
        'scope': 'One rigid authored multi-part object and its shared surface source through part addition, atlas, mesh edits and consumer rebuild.',
        'visual_review_supplied': False, 'full_P2_complete': False, 'product_accepted': False})
    project = output / 'project'
    source = make_source(project)
    service = StudioService(ProjectStore.create(project, source=source))
    try:
        state = call(service, output, 'create-session', 'authoring.create', {
            'producer': 'manual', 'owned_entity_ids': [ENTITY],
            'base_revision': source['revision'], 'action_id': 'ink-shared-source'})
        p = panel(service.store.snapshot())
        state = edit(service, output, state, 'bind-domain', surface_domains=[{
            'entity_id': ENTITY, 'part_id': PANEL, 'expected_mesh_sha256': p['artifact_sha256'],
            'uv_units': 'metres', 'metre_scale': [1, 1]}])
        unpainted = observe_ink(service, output, 'ink-unpainted')
        if native:
            state = observe_native(service, output, state, 'native-unpainted')
        p = panel(service.store.snapshot())
        d = domain(service.store.snapshot(), project)
        state = edit(service, output, state, 'paint-stripe', surface_strokes=[{
            'entity_id': ENTITY, 'part_id': PANEL, 'domain_id': d['domain_id'],
            'expected_domain_sha256': p['surface_domain']['sha256'], 'op': 'add', 'stroke': STROKE}])
        painted_source = service.store.snapshot()
        painted = observe_ink(service, output, 'ink-painted')
        if native:
            state = observe_native(service, output, state, 'native-painted')
        stripe = compare_images(output / 'ink-unpainted.png', output / 'ink-painted.png')
        require({'ink_paint_visibly_changes_pixels': stripe['changed_pixels'] >= 10})
        retain(output / 'ink-paint-comparison.json', stripe)
        if native:
            native_stripe = compare_images(output / 'native-unpainted.png', output / 'native-painted.png')
            require({'native_paint_visibly_changes_pixels': native_stripe['changed_pixels'] >= 10})
            retain(output / 'native-paint-comparison.json', native_stripe)
        stack = copy.deepcopy(target(painted_source)['params']['surface_paint'])
        original_maps = material_maps(painted_source, project)
        original_domain = domain(painted_source, project)
        original_mesh = _read(panel(painted_source), project)
        prior_parts = copy.deepcopy(active_geometry_parts(target(painted_source)))
        prior_dependencies = dependency_hashes(painted_source, project)
        extra = box_part(project, 'service-side-tab', [.207, -.005, .195], [.224, .035, .24], 'trim')
        state = edit(service, output, state, 'add-service-tab', patches=[{
            'target': 'entity:' + ENTITY,
            'patch': {'geometry': {'parts': prior_parts + [extra], 'render_parts': True}}}])
        added_source = service.store.snapshot()
        added_parts = active_geometry_parts(target(added_source))
        added_domain = domain(added_source, project)
        added_maps = material_maps(added_source, project)
        addition_checks = {
            'revision_advanced_once': added_source['revision'] == painted_source['revision'] + 1,
            'one_explicit_part_added': len(added_parts) == len(prior_parts) + 1 and added_parts[-1] == extra,
            'all_existing_part_metadata_exact': added_parts[:-1] == prior_parts,
            'all_existing_dependency_bytes_exact': all(file_sha256(path) == sha for path, sha in prior_dependencies.items()),
            'paint_stack_exact': target(added_source)['params']['surface_paint'] == stack,
            'metric_domain_document_exact': added_domain == original_domain,
            'source_materials_exact': added_source['materials'] == painted_source['materials'],
            'compiled_material_maps_exact': {k: r['sha256'] for k, r in added_maps.items()} == {k: r['sha256'] for k, r in original_maps.items()},
            'other_entity_exact': added_source['entities'][1] == painted_source['entities'][1],
        }
        require(addition_checks)
        added = observe_ink(service, output, 'ink-added-part')
        added_glb = glb_correspondence(added_source, project, added['glb']['path'])
        extra_rows = [row for row in added_glb['parts'] if row['part_id'] == extra['id']]
        addition_checks['new_part_independently_consumed'] = (
            len(extra_rows) == 1 and extra_rows[0]['vertices'] == 24 and extra_rows[0]['triangles'] == 12)
        addition_checks['ink_receipt_names_new_part'] = extra['id'] in added['part_ids']
        require(addition_checks)
        retain(output / 'part-addition-independent-glb.json', added_glb)
        retain(output / 'part-addition-retention.json', {'passed': True, 'checks': addition_checks,
            'before_revision': painted_source['revision'], 'after_revision': added_source['revision'],
            'before_part_count': len(prior_parts), 'after_part_count': len(added_parts),
            'added_part': extra, 'existing_dependency_count': len(prior_dependencies),
            'ink_receipt': added['receipt_path'], 'independent_glb': 'part-addition-independent-glb.json'})
        protected_parts = {p['id']: copy.deepcopy(p) for p in added_parts if p['id'] != PANEL}
        protected_files = {p['path']: file_sha256(project / p['path']) for p in protected_parts.values()}
        state = edit(service, output, state, 'make-atlas', uv_atlas=[{
            'entity_id': ENTITY, 'part_id': PANEL,
            'expected_mesh_sha256': panel(added_source)['artifact_sha256'], 'padding': .01}])
        atlas_source = service.store.snapshot()
        atlas_mesh = _read(panel(atlas_source), project)
        atlas_domain = domain(atlas_source, project)
        correspondence = {tuple(v): np.asarray(uv, np.float32) for v, uv in zip(original_mesh['vertices'], original_domain['uv_m'])}
        atlas_checks = {'metric_domain_id_retained': atlas_domain['domain_id'] == original_domain['domain_id'],
            'every_atlas_vertex_has_exact_original_metric_coordinates': all(
                np.array_equal(correspondence[tuple(v)], np.asarray(uv, np.float32))
                for v, uv in zip(atlas_mesh['vertices'], atlas_domain['uv_m'])),
            'paint_stack_exact': target(atlas_source)['params']['surface_paint'] == stack}
        require(atlas_checks)
        atlas_observation = observe_ink(service, output, 'ink-atlas')
        atlas_checks['same_added_part_in_comparison'] = atlas_observation['part_ids'] == added['part_ids']
        atlas_checks['ink_image_exact_before_after_atlas'] = atlas_observation['image']['sha256'] == added['image']['sha256']
        require(atlas_checks)
        retain(output / 'atlas-retention.json', atlas_checks)
        uv_centers = np.asarray(atlas_domain['uv_m'])[atlas_mesh['faces']].mean(axis=1)
        selected_faces = np.flatnonzero(np.linalg.norm(uv_centers - [.29, .052], axis=1) < .038).tolist()
        require({'local_refinement_has_selected_faces': len(selected_faces) > 0})
        old_count = len(atlas_mesh['vertices'])
        state = edit(service, output, state, 'refine-panel', topology_refinements=[{
            'entity_id': ENTITY, 'part_id': PANEL,
            'expected_mesh_sha256': panel(atlas_source)['artifact_sha256'],
            'face_indices': selected_faces, 'max_surface_error_m': .000001}])
        refined_source = service.store.snapshot()
        refined_mesh = _read(panel(refined_source), project)
        refined_domain = domain(refined_source, project)
        new_vertices = list(range(old_count, len(refined_mesh['vertices'])))
        require({'refinement_adds_local_vertices': bool(new_vertices)})
        state = edit(service, output, state, 'raise-inspection-region', geometry_edits=[{
            'entity_id': ENTITY, 'part_id': PANEL,
            'expected_mesh_sha256': panel(refined_source)['artifact_sha256'],
            'vertex_indices': new_vertices, 'displacement_m': [0, -.012, 0],
            'protected_vertex_indices': list(range(old_count))}])
        final_source = service.store.snapshot()
        final_mesh = _read(panel(final_source), project)
        final_domain = domain(final_source, project)
        final_maps = material_maps(final_source, project)
        protected_after = {p['id']: p for p in active_geometry_parts(target(final_source)) if p['id'] != PANEL}
        checks = {'paint_stack_exact': target(final_source)['params']['surface_paint'] == stack,
            'source_materials_exact': final_source['materials'] == painted_source['materials'],
            'other_entity_exact': final_source['entities'][1] == painted_source['entities'][1],
            'unselected_parts_exact': protected_after == protected_parts,
            'unselected_geometry_files_exact': all(file_sha256(project / p) == sha for p, sha in protected_files.items()),
            'protected_vertices_exact': np.array_equal(final_mesh['vertices'][:old_count], atlas_mesh['vertices']),
            'protected_metric_coordinates_exact': np.array_equal(np.asarray(final_domain['uv_m'][:old_count], np.float32), np.asarray(atlas_domain['uv_m'], np.float32)),
            'sculpt_keeps_all_metric_coordinates': np.array_equal(np.asarray(final_domain['uv_m'], np.float32), np.asarray(refined_domain['uv_m'], np.float32)),
            'sculpt_keeps_faces_and_uv': np.array_equal(final_mesh['faces'], refined_mesh['faces']) and np.array_equal(final_mesh['uv'], refined_mesh['uv']),
            'compiled_material_maps_exact': {k: r['sha256'] for k, r in final_maps.items()} == {k: r['sha256'] for k, r in original_maps.items()},
            'measured_displacement_12_mm': abs(float(np.linalg.norm(final_mesh['vertices'] - refined_mesh['vertices'], axis=1).max()) - .012) < .000001}
        checks = {name: bool(value) for name, value in checks.items()}
        require(checks)
        retain(output / 'surface-retention.json', {'passed': True, 'checks': checks,
            'selected_faces': selected_faces, 'inserted_vertices': new_vertices,
            'protected_vertex_count': old_count, 'domain_id': final_domain['domain_id']})
        np.savez(output / 'retained-arrays.npz', atlas_vertices=atlas_mesh['vertices'],
            refined_vertices=refined_mesh['vertices'], final_vertices=final_mesh['vertices'],
            final_faces=final_mesh['faces'], final_uv=final_mesh['uv'], metric_uv_m=np.asarray(final_domain['uv_m'], np.float32))
        final = observe_ink(service, output, 'ink-final')
        if native:
            state = observe_native(service, output, state, 'native-final')
        variants = {}
        for name, changes in [('coarse', {'spacing_m': .018}), ('fine', {'spacing_m': .006}),
                              ('camera', {'yaw_degrees': -35, 'pitch_degrees': 24}),
                              ('lighting', {'light_direction': [.8, .3, -.5], 'ambient': .18})]:
            variants[name] = observe_ink(service, output, 'ink-' + name, {**INK_SETTINGS, **changes})
        variant_checks = {'all_variants_share_authoritative_source': all(row['source_basis'] == final['source_basis'] for row in variants.values()),
            'coarse_has_fewer_splats_than_fine': variants['coarse']['consumer']['sampling']['splat_count'] < variants['fine']['consumer']['sampling']['splat_count'],
            'camera_changes_actual_pixels': variants['camera']['image']['sha256'] != final['image']['sha256'],
            'light_changes_actual_pixels': variants['lighting']['image']['sha256'] != final['image']['sha256']}
        require(variant_checks)
        retain(output / 'variant-checks.json', variant_checks)
        independent = glb_correspondence(final_source, project, final['glb']['path'])
        retain(output / 'independent-glb.json', independent)
        retain(output / 'final-source.json', final_source)
        retain(output / 'final-domain.json', final_domain)
        retain(output / 'final-material-maps.json', final_maps)
        bundle = call(service, output, 'portable-export', 'project.bundle', {
            'path': str(output / 'instrument.imaginery.zip'), 'candidate_only': True})
        manifest = verify_bundle(bundle['path'])
        relocated = output / 'portable-project'
        with zipfile.ZipFile(bundle['path']) as archive:
            archive.extractall(relocated)
        retain(output / 'portable-manifest.json', manifest)
        require({'bundle_keeps_source': service.store.snapshot() == final_source})
    finally:
        service.manager.close()
    environment = os.environ.copy()
    environment['PYTHONPATH'] = str(ROOT / 'app') + (os.pathsep + environment['PYTHONPATH'] if environment.get('PYTHONPATH') else '')
    child = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'reopen',
        '--output', str(output), '--project', str(relocated)], capture_output=True, text=True,
        timeout=180, env=environment, cwd=ROOT)
    retain(output / 'fresh-process-result.json', {'exit_code': child.returncode,
        'stdout': child.stdout, 'stderr': child.stderr, 'parent_process_instance': PROCESS_INSTANCE})
    if child.returncode:
        raise AssertionError('Portable fresh-process check failed: ' + child.stderr[-3000:])
    reopened = load(output / 'portable-reopen-summary.json')
    summary = {'schema': 'imaginery.ink-shared-source-proof.v1',
        'implementation_hash': implementation_hash(), 'source_revision': final_source['revision'],
        'source_id': final_source['id'], 'parts': len(active_geometry_parts(target(final_source))),
        'results': {'editable_source_splat_mesh_join': independent['passed'] and all(variant_checks.values()),
                    'surface_edit_retention': all(checks.values()) and all(addition_checks.values()) and reopened['passed']},
        'source_bound_observations': {'before': unpainted['receipt_path'], 'painted': painted['receipt_path'], 'final': final['receipt_path'],
                                    'added_part': added['receipt_path'],
                                    **{name: row['receipt_path'] for name, row in variants.items()}},
        'native_images': ['native-unpainted.png', 'native-painted.png', 'native-final.png'] if native else [],
        'source_glb': final['glb'], 'portable_project': bundle,
        'surface_retention': 'surface-retention.json', 'independent_glb': 'independent-glb.json',
        'part_addition': 'part-addition-retention.json',
        'part_addition_counters': {'before': len(prior_parts), 'after': len(added_parts),
                                   'added_vertices': extra_rows[0]['vertices'], 'added_triangles': extra_rows[0]['triangles']},
        'fresh_process': 'portable-reopen-summary.json',
        'native_executed': native, 'visual_review_supplied': False,
        'full_P2_complete': False, 'product_accepted': False,
        'scope': 'Measured shared rigid source and metric paint through native/Ink observations, part addition, atlas, local refinement, geometric edit and portable rebuild/reopen. Ink preview reductions remain declared in each consumer receipt.'}
    require(summary['results'])
    return retain(output / 'qualification-summary.json', summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['run', 'reopen'])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--project', type=Path)
    parser.add_argument('--skip-native', action='store_true', help='Source/Ink development probe only; never qualifies native observations.')
    args = parser.parse_args()
    output = args.output.resolve()
    if args.phase == 'reopen' and not args.project:
        parser.error('reopen requires --project')
    try:
        result = run(output, native=not args.skip_native) if args.phase == 'run' else validate_reopened(output, args.project.resolve())
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except Exception as exc:
        if output.is_dir():
            path = output / ('failure-' + args.phase + '-' + PROCESS_INSTANCE + '.json')
            retain(path, {'phase': args.phase, 'type': type(exc).__name__, 'detail': str(exc),
                'implementation_hash': implementation_hash(), 'process_instance': PROCESS_INSTANCE})
        raise


if __name__ == '__main__':
    main()

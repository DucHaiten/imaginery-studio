"""Author licensed editable cards and independently consume their live binding.

No rendering or visual acceptance is performed by this tool. It retains the
actual source transaction, native packets, GLB and raw consumer measurements.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
from pathlib import Path
import shutil

import numpy as np

from imaginery.provenance import DependencyClosure, file_sha256, freeze_source, implementation_hash
from imaginery.store import ProjectStore, atomic_json, digest


ROOT = Path(__file__).resolve().parents[1]
CONVERSION = np.array([[1., 0, 0], [0, 0, 1.], [0, -1., 0]])
LIMITS = {'position_m': .000001, 'normal_component': .000002}


def save(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Preserve the previous result and choose a new output: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True); atomic_json(path, value)


def _decoder():
    path = ROOT / 'tools' / 'consume_face_normal_v051.py'
    spec = importlib.util.spec_from_file_location('independent_hair_glb_decoder', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def _checked(reference, root):
    path = (root / reference['path']).resolve()
    if not path.is_relative_to(root) or not path.is_file() or file_sha256(path) != reference['sha256']:
        raise ValueError('Independent attachment input byte identity failed')
    return path


def _rest(decoder, entity, root):
    vertices, faces, normals, uv, records = [], [], [], [], []
    count = 0
    for part in decoder._parts(entity):
        v, f, n, t = decoder._native_arrays(part, root)
        records.append({'id': part['id'], 'vertex_start': count, 'vertex_count': len(v),
                        'faces': f, 'uv': t})
        vertices.extend(v); faces.extend(f + count); normals.extend(n); uv.extend(t); count += len(v)
    return {'vertices': np.asarray(vertices), 'faces': np.asarray(faces, np.int64),
            'normals': np.asarray(normals), 'uv': np.asarray(uv), 'parts': records}


def _normals(vertices, faces):
    points = vertices[faces]; values = np.zeros_like(vertices, dtype=float)
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    for corner in range(3):
        np.add.at(values, faces[:, corner], cross)
    length = np.linalg.norm(values, axis=1)
    if np.any(length == 0):
        raise ValueError('Independent card normal has zero direction')
    return values / length[:, None]


def _normal_targets(rest, basis):
    base = np.asarray(rest['normals'], float)
    base = np.asarray(base / np.linalg.norm(base, axis=1)[:, None], dtype='<f4')
    active = np.any(basis != 0, axis=(0, 2)); faces = rest['faces']
    targets = np.zeros(basis.shape, dtype='<f4')
    for index, delta in enumerate(basis):
        affected = np.any(np.any(delta != 0, axis=1)[faces], axis=1)
        owned = np.zeros(len(base), bool); owned[faces[affected].ravel()] = True; owned &= active
        endpoint = np.asarray(_normals(rest['vertices'] + delta, faces), dtype='<f4')
        targets[index, owned] = np.asarray(endpoint[owned].astype(float) - base[owned].astype(float), '<f4')
    return base, targets


def _node(gltf, entity_id):
    matches = [i for i, node in enumerate(gltf.nodes)
               if (node.extras or {}).get('imaginery_entity_id') == entity_id]
    if len(matches) != 1:
        raise ValueError('Independent GLB entity ownership is missing or ambiguous')
    return matches[0]


def _source_fields(doc, data, actor, part, count):
    """Reconstruct the declared attachment fields independently from source bytes."""
    anchors = data['anchor_vertex_indices'].copy()
    old_anchor = data['anchor_rest_positions'].copy()
    offsets, old_child = data['rest_offsets'], data['child_rest_positions']
    if (anchors.dtype.kind not in 'iu' or np.any(anchors < 0)
            or np.any(anchors >= part['vertex_count'])
            or old_anchor.shape != (count, 3) or old_child.shape != (count, 3)
            or offsets.shape != (count, 3)
            or not all(np.isfinite(v).all() for v in (old_anchor, old_child, offsets))
            or not np.array_equal(offsets, old_child - old_anchor)):
        raise ValueError('Independent original anchor/offset proof failed')
    profile = (doc['schema'], doc['profile'])
    bary = None
    if profile == ('imaginery.actor-vertex-attachment.v1', 'vertex_lbs'):
        if anchors.shape != (count,):
            raise ValueError('Independent vertex attachment dimensions changed')
    elif profile == ('imaginery.actor-surface-weight-attachment.v1', 'surface_weight_lbs'):
        bary = data['anchor_barycentric_weights'].copy()
        face_ids = data['anchor_face_indices']
        old_triangle = data['anchor_triangle_rest_positions']
        first, end = part['face_start'], part['face_start'] + part['face_count']
        faces = np.asarray(actor['rest_mesh']['faces'], np.int64)[first:end] - part['vertex_start']
        eligible = data['eligible_parent_vertices']
        if (anchors.shape != (count, 3) or bary.shape != (count, 3)
                or face_ids.dtype.kind not in 'iu' or face_ids.shape != (count,)
                or np.any(face_ids < 0) or np.any(face_ids >= len(faces))
                or not np.array_equal(anchors, faces[face_ids])
                or not np.isfinite(bary).all() or np.any(bary < 0) or np.any(bary > 1)
                or not np.allclose(bary.sum(axis=1), 1., rtol=0, atol=.000000000001)
                or old_triangle.shape != (count, 3, 3) or not np.isfinite(old_triangle).all()
                or eligible.dtype != bool or eligible.shape != (part['vertex_count'],)
                or not eligible[anchors].all()
                or not np.array_equal(old_anchor, np.einsum('ni,nij->nj', bary, old_triangle))):
            raise ValueError('Independent surface attachment coordinates failed')
    else:
        raise ValueError('Unsupported independent attachment source profile')
    anchors += part['vertex_start']
    parent_points = np.asarray(actor['rest_mesh']['vertices'])[anchors]
    indices = np.asarray(actor['skin']['joint_indices'])[anchors]
    weights = np.asarray(actor['skin']['weights'], float)[anchors]
    if bary is not None:
        parent_points = np.einsum('ni,nij->nj', bary, parent_points)
        # Accumulate each current joint's complete 3x4 support. Zero padding is
        # assigned to joint zero; a fifth nonzero joint cannot be omitted.
        accumulated = np.stack([np.sum(np.where(indices == joint,
            weights * bary[:, :, None], 0.), axis=(1, 2))
            for joint in range(len(actor['rig']['joints']))], axis=1)
        if np.any(np.count_nonzero(accumulated, axis=1) > 4):
            raise ValueError('Independent surface attachment exceeds four exact influences')
        ranked = np.argsort(-accumulated, axis=1, kind='stable')[:, :4]
        shares = np.take_along_axis(accumulated, ranked, axis=1)
        indices = np.zeros((count, 4), np.int64)
        weights = np.zeros((count, 4), float)
        indices[:, :ranked.shape[1]], weights[:, :ranked.shape[1]] = ranked, shares
        indices[weights == 0] = 0
    return anchors, bary, old_anchor, parent_points, indices, weights


def compare_attachments(source, samples, root, glb_path):
    """Read actual source/NPZ/PLY/GLB bytes without the attachment producer."""
    from pygltflib import GLTF2
    root = Path(root).resolve(); glb_path = Path(glb_path).resolve(); decoder = _decoder()
    before = digest(source); closure = DependencyClosure(source, root).manifest()
    report = {'schema': 'imaginery.actor-attachment-independent-consumer.v1',
        'passed': False, 'glb_sha256': file_sha256(glb_path), 'limits': LIMITS,
        'checks': {}, 'attachments': [], 'failures': [], 'samples': []}
    try:
        gltf = GLTF2().load(str(glb_path))
        if len(gltf.animations) != 1 or not source.get('actor_attachments'):
            raise ValueError('Consumer needs actual attachments and one composed GLB clip')
        entities = {e['id']: e for e in source['entities']}; ready = []
        all_targets = {(c.target.node, c.target.path): c for c in gltf.animations[0].channels}
        if len(all_targets) != len(gltf.animations[0].channels):
            raise ValueError('Multiple GLB channels write one property')
        for attachment_id, ref in source['actor_attachments'].items():
            doc = json.loads(_checked(ref, root).read_text())
            actor = source['actors'][doc['parent_actor_id']]; parent_rest = actor['rest_mesh']
            part = next(p for p in parent_rest['parts'] if p['id'] == doc['parent_part_id'])
            child_entity = entities[doc['entity_id']]; rest = _rest(decoder, child_entity, root)
            with np.load(_checked(doc['coordinates'], root), allow_pickle=False) as data:
                anchors, bary, old_anchor, parent_points, child_joints, child_weights = _source_fields(
                    doc, data, actor, part, len(rest['vertices']))
            rest['vertices'] = np.asarray(rest['vertices'] + parent_points - old_anchor, '<f4').astype(float)
            child_node = _node(gltf, doc['entity_id']); parent_node = _node(gltf, actor['entity_id'])
            mesh = gltf.meshes[gltf.nodes[child_node].mesh]; skin = gltf.skins[gltf.nodes[child_node].skin]
            parent_skin = gltf.skins[gltf.nodes[parent_node].skin]
            if len(skin.joints) != len(parent_skin.joints) or len(skin.joints) != len(actor['rig']['joints']):
                raise ValueError('Independent attachment joint count changed')
            inverse = decoder._accessor(gltf, skin.inverseBindMatrices)
            if not np.array_equal(inverse, decoder._accessor(gltf, parent_skin.inverseBindMatrices)):
                raise ValueError('Attachment inverse binds differ from its live parent')
            inverse = inverse.reshape(-1, 4, 4).transpose(0, 2, 1)
            for index, (child_joint, parent_joint) in enumerate(zip(skin.joints, parent_skin.joints)):
                name = actor['rig']['joints'][index]['id']
                if any((gltf.nodes[n].extras or {}).get('imaginery_joint_id') != name for n in (child_joint, parent_joint)):
                    raise ValueError('Attachment joint order differs from original rig order')
                for property_name in ('translation', 'rotation', 'scale'):
                    if getattr(gltf.nodes[child_joint], property_name) != getattr(gltf.nodes[parent_joint], property_name):
                        raise ValueError('Attachment initial joint transform differs from its parent')
                    first = all_targets.get((parent_joint, property_name)); second = all_targets.get((child_joint, property_name))
                    if bool(first) != bool(second):
                        raise ValueError('Attachment dropped a live parent joint channel')
                    if first:
                        a, b = [gltf.animations[0].samplers[c.sampler] for c in (first, second)]
                        if a.interpolation != b.interpolation or any(not np.array_equal(
                                decoder._accessor(gltf, getattr(a, k)), decoder._accessor(gltf, getattr(b, k)))
                                for k in ('input', 'output')):
                            raise ValueError('Attachment joint clock or values differ from its parent')
            face = actor.get('facial_composition')
            if face is None:
                raise ValueError('This actual consumer profile requires a parent facial clip')
            with np.load(_checked(face['deformation'], root), allow_pickle=False) as arrays:
                basis = arrays['basis'][:, anchors].copy(); times = arrays['times'].copy() + face['start_seconds']
                weights = arrays['weights'].copy()
            if bary is not None:
                basis = np.einsum('ni,knij->knj', bary, basis)
            if times[0] > 0:
                previous = float(np.nextafter(np.float32(times[0]), np.float32(-np.inf)))
                head = [0., previous] if previous > 0 else [0.]
                times = np.r_[head, times]; weights = np.vstack([np.zeros((len(head), weights.shape[1])), weights])
            if len(mesh.weights) != len(basis):
                raise ValueError('Attachment morph count differs from current parent targets')
            base, normal_targets = _normal_targets(rest, basis)
            selected = copy.deepcopy(gltf)
            selected.animations[0].channels = [c for c in selected.animations[0].channels
                if c.target.path != 'weights' or c.target.node == child_node]
            channels = decoder._channels(selected, child_node, len(basis))
            morph_channel = next(c for c in channels if c[0] == child_node and c[1] == 'weights')
            if not np.array_equal(morph_channel[2], np.asarray(times, '<f4')) or not np.array_equal(morph_channel[3], np.asarray(weights, '<f4')):
                raise ValueError('Attachment facial weights or clock differ from current source')
            primitives = {}; parts = {p['id']: p for p in rest['parts']}
            for primitive in mesh.primitives:
                pid = (primitive.extras or {}).get('source_part_id')
                if pid not in parts or pid in primitives or primitive.mode not in (None, 4):
                    raise ValueError('Attachment GLB part correspondence changed')
                p = parts[pid]; first, end = p['vertex_start'], p['vertex_start'] + p['vertex_count']
                attr = primitive.attributes
                arrays = {name: decoder._accessor(gltf, getattr(attr, name)) for name in
                          ('POSITION', 'NORMAL', 'TEXCOORD_0', 'JOINTS_0', 'WEIGHTS_0')}
                faces = decoder._accessor(gltf, primitive.indices).reshape(-1, 3)
                wanted = {'POSITION': np.asarray(rest['vertices'][first:end] @ CONVERSION.T, '<f4'),
                    'NORMAL': np.asarray(base[first:end] @ CONVERSION.T, '<f4'),
                    'TEXCOORD_0': np.asarray(rest['uv'][first:end], '<f4'),
                    'JOINTS_0': child_joints[first:end],
                    'WEIGHTS_0': np.asarray(child_weights[first:end], '<f4')}
                if not np.array_equal(faces, p['faces']) or any(not np.array_equal(arrays[k], v) for k, v in wanted.items()):
                    raise ValueError('Attachment raw geometry, UV, skin or base normal bytes differ from source')
                if len(primitive.targets) != len(basis):
                    raise ValueError('Attachment targets are missing or duplicated')
                deltas, normals = [], []
                for index, target in enumerate(primitive.targets):
                    delta = decoder._accessor(gltf, decoder._attribute(target, 'POSITION'))
                    normal = decoder._accessor(gltf, decoder._attribute(target, 'NORMAL'))
                    if (not np.array_equal(delta, np.asarray(basis[index, first:end] @ CONVERSION.T, '<f4'))
                            or not np.array_equal(normal, np.asarray(normal_targets[index, first:end] @ CONVERSION.T, '<f4'))):
                        raise ValueError('Attachment morph position or normal bytes differ from independently reconstructed source')
                    deltas.append(delta); normals.append(normal)
                primitives[pid] = {**arrays, 'faces': faces, 'deltas': np.asarray(deltas), 'normal_deltas': np.asarray(normals)}
            if set(primitives) != set(parts):
                raise ValueError('Attachment export omitted a source part')
            ready.append((doc, child_node, mesh, skin, inverse, channels, primitives))
            report['attachments'].append({'attachment_id': attachment_id, 'entity_id': doc['entity_id'],
                'profile': doc['profile'], 'vertices': len(anchors), 'targets': len(basis), 'parts': len(parts),
                'raw_source_geometry_uv_skin_and_morphs_exact': True,
                'parent_joint_channels_exact': True, 'parent_face_clock_exact': True,
                'rest_offset_distance_m': doc['rest_offset_distance_m'], 'ownership_policy': doc['ownership_policy']})
        for sample in samples:
            seconds = float(sample['time_seconds']); snapshot = sample['snapshot']
            if snapshot['timeline']['time'] != seconds:
                raise ValueError('Native snapshot has another source clock')
            row = {'time_seconds': seconds, 'parts': []}; report['samples'].append(row)
            for doc, node, mesh, skin, inverse, channels, primitives in ready:
                nodes = decoder._sample_nodes(gltf, channels, seconds); worlds = decoder._worlds(gltf, nodes)
                world = worlds[node]; inv_world = np.linalg.inv(world)
                palette = np.asarray([inv_world @ worlds[index] @ inverse[i] for i, index in enumerate(skin.joints)])
                morph = np.asarray(nodes[node].weights if nodes[node].weights is not None else mesh.weights)
                entity = next(e for e in snapshot['entities'] if e['id'] == doc['entity_id'])
                native_parts = {}
                for native_part in decoder._parts(entity):
                    pid = native_part.get('name', native_part.get('id'))
                    if (pid in native_parts or native_part.get('id') not in {pid, doc['entity_id'] + '/' + pid}):
                        raise ValueError('Native attachment has ambiguous or foreign part ownership')
                    native_parts[pid] = native_part
                native_world = decoder._native_world(snapshot, doc['entity_id'])
                if set(native_parts) != set(primitives):
                    raise ValueError('Native attachment part ownership changed')
                for pid, part in primitives.items():
                    positions = part['POSITION'] + np.einsum('k,knj->nj', morph, part['deltas'])
                    normals = part['NORMAL'] + np.einsum('k,knj->nj', morph, part['normal_deltas'])
                    joints, shares = part['JOINTS_0'], part['WEIGHTS_0']
                    p = np.einsum('nk,nkij,nj->ni', shares, palette[joints], np.c_[positions, np.ones(len(positions))])[:, :3]
                    n = np.einsum('nk,nkij,nj->ni', shares, palette[joints, :3, :3], normals)
                    p = p @ world[:3, :3].T + world[:3, 3]; n = decoder._unit(n @ np.linalg.inv(world[:3, :3]))
                    nv, nf, nn, nuv = decoder._native_arrays(native_parts[pid], root)
                    wanted_p = (nv @ native_world[:3, :3].T + native_world[:3, 3]) @ CONVERSION.T
                    wanted_n = decoder._unit(nn @ np.linalg.inv(native_world[:3, :3])) @ CONVERSION.T
                    corners, native_corners = part['faces'].ravel(), nf.ravel()
                    position_error = float(np.linalg.norm(p[corners] - wanted_p[native_corners], axis=1).max())
                    normal_error = float(np.abs(n[corners] - wanted_n[native_corners]).max())
                    checks = {'position': position_error <= LIMITS['position_m'],
                        'normal': normal_error <= LIMITS['normal_component'],
                        'uv_exact': bool(np.array_equal(part['TEXCOORD_0'][corners], nuv[native_corners]))}
                    row['parts'].append({'entity_id': doc['entity_id'], 'part_id': pid,
                        'position_max_m': position_error, 'normal_component_max': normal_error, 'checks': checks})
                    if not all(checks.values()):
                        raise ValueError('Decoded GLB attachment differs from actual native triangle corners')
        report['checks']['native_glb_actual_corners'] = bool(samples)
        report['checks']['raw_source_binding_exact'] = bool(ready)
        report['checks']['off_key_sample_present'] = any(not any(np.isclose(float(s['time_seconds']), key, rtol=0, atol=.00000001)
            for key in times) for s in samples)
        report['checks']['current_source_unchanged'] = digest(source) == before
        report['checks']['dependency_bytes_unchanged'] = all(Path(item['path']).stat().st_size == item['bytes']
            and file_sha256(item['path']) == item['sha256'] for item in closure)
        report['passed'] = all(report['checks'].values())
    except (ValueError, KeyError, TypeError, IndexError, OSError) as error:
        report['failures'].append({'type': type(error).__name__, 'reason': str(error)})
    return report


def compare_card_materials(source, snapshot, root, glb_path):
    """Admit the native compiler's explicit part alias before pixel checks."""
    path = ROOT / 'tools' / 'consume_material_coordinates_v051.py'
    spec = importlib.util.spec_from_file_location('independent_card_material_pixels', path)
    helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
    root = Path(root).resolve(); decoder = _decoder(); before = digest(snapshot)
    normalized = copy.deepcopy(snapshot); aliases = []
    for reference in source.get('actor_attachments', {}).values():
        binding = json.loads(_checked(reference, root).read_text()); eid = binding['entity_id']
        original = next(e for e in source['entities'] if e['id'] == eid)
        observed = next(e for e in normalized['entities'] if e['id'] == eid)
        expected = {part['id'] for part in decoder._parts(original)}; seen = set()
        for part in decoder._parts(observed):
            name = part.get('name', part.get('id'))
            if name not in expected or name in seen or part['id'] not in {name, eid + '/' + name}:
                raise ValueError('Native material alias has no exact original attachment part')
            decoder._native_arrays(part, root)
            seen.add(name); aliases.append({'entity_id': eid, 'compiled_part_id': part['id'], 'source_part_id': name})
            part['id'] = name
        if seen != expected:
            raise ValueError('Native material aliases omit an original attachment part')
    report = helper.compare_materials(source, normalized, root, glb_path)
    report['native_attachment_part_aliases'] = aliases
    report['pixel_consumer_sha256'] = file_sha256(path)
    report['original_snapshot_unchanged'] = digest(snapshot) == before
    report['passed'] = report['passed'] and report['original_snapshot_unchanged']
    return report


def author(predecessor, assets, output, actor_id='face-actor', parent_part_id='anatomy'):
    from imaginery.service import StudioService
    predecessor, assets, output = Path(predecessor).resolve(), Path(assets).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False); project = output / 'project'; project.mkdir()
    original = json.loads((predecessor / 'project.json').read_text())
    captured = freeze_source(original, predecessor, project / 'input')
    atomic_json(project / 'project.json', captured['source'])
    save(output / 'capture.json', {k: v for k, v in captured.items() if k != 'source'})
    save(output / 'before-source.json', captured['source'])
    save(output / 'implementation.json', {'application_sha256': implementation_hash(),
        'producer_sha256': file_sha256(__file__), 'predecessor_sha256': file_sha256(predecessor / 'project.json'),
        'source_assets_manifest_sha256': file_sha256(assets / 'manifest.json'),
        'qualification': 'development source authoring only; visible quality is unassessed'})
    selected = {'scalp-hair': ('hair/short02', 'short02', 'short02_diffuse.png'),
                'eyebrows': ('eyebrows/eyebrow001', 'eyebrow001', 'eyebrow001.png')}
    copied = {}; target = project / 'references' / 'hair_sources'; target.mkdir(parents=True)
    for label, (folder, stem, image) in selected.items():
        paths = {'obj': Path('assets') / folder / (stem + '.obj'),
                 'mhclo': Path('assets') / folder / (stem + '.mhclo'),
                 'material': Path('assets') / folder / (stem + '.mhmat'),
                 'diffuse': Path('assets') / folder / image, 'license': Path('LICENSE.ASSETS.md')}
        if label == 'scalp-hair':
            paths['normal'] = Path('assets') / folder / 'short02_normal.png'
        copied[label] = {}
        for key, relative in paths.items():
            origin, destination = assets / relative, target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                shutil.copyfile(origin, destination)
            if file_sha256(origin) != file_sha256(destination):
                raise ValueError('Licensed source changed during retention')
            copied[label][key] = {'path': destination.relative_to(project).as_posix(),
                                  'sha256': file_sha256(destination), 'immutable': True}
    service = StudioService(ProjectStore.open(project))
    try:
        parent = captured['source']['actors'][actor_id]
        excluded = [joint['id'] for joint in parent['rig']['joints']
                    if joint.get('role') == 'oral_jaw' or str(joint.get('role', '')).startswith('ocular_')]
        results = []
        for label in selected:
            result = service.call('actor.attach_surface', {'actor_id': actor_id,
                'parent_part_id': parent_part_id, 'entity_id': actor_id + '-' + label,
                'attachment_id': actor_id + '-' + label, 'profile': 'makehuman_hm08_cards',
                'sources': copied[label], 'exclude_joint_ids': excluded,
                'roughness': .62 if label == 'scalp-hair' else .7,
                'expected_revision': service.store.source['revision']})
            results.append(result); save(output / (label + '-operation.json'), result)
        source = service.store.snapshot(); service.call('project.save')
        expected = copy.deepcopy(source)
        expected['entities'] = [entity for entity in expected['entities'] if entity['id'] not in {r['entity_id'] for r in results}]
        for result in results:
            expected['materials'].pop(result['entity_id'] + '-material')
        expected.pop('actor_attachments'); expected['revision'] = captured['source']['revision']
        if expected != captured['source']:
            raise ValueError('Attachment authoring changed unrelated retained source')
        save(output / 'source-preservation.json', {'passed': True,
            'actors_rigs_skins_face_arrays_and_clocks_unchanged': source['actors'] == captured['source']['actors'],
            'original_source_unchanged': file_sha256(predecessor / 'project.json') == json.loads((output / 'implementation.json').read_text())['predecessor_sha256'],
            'only_new_entities_materials_and_attachment_owners_added': True,
            'new_entities': [result['entity_id'] for result in results],
            'source_sha256': file_sha256(project / 'project.json')})
        save(output / 'after-source.json', source)
        return {'project': str(project), 'operations': results, 'source_preservation_passed': True,
                'rendered': False, 'visual_quality_accepted': False}
    finally:
        service.manager.close()


def consume(project, output, times):
    from imaginery.assets import export_glb
    from imaginery.snapshot import prepare_snapshot
    project, output = Path(project).resolve(), Path(output).resolve(); output.mkdir(parents=True, exist_ok=False)
    source = ProjectStore.open(project).snapshot(); samples = []
    save(output / 'implementation.json', {'application_sha256': implementation_hash(), 'consumer_sha256': file_sha256(__file__),
        'decoder_sha256': file_sha256(ROOT / 'tools' / 'consume_face_normal_v051.py'), 'source_sha256': file_sha256(project / 'project.json')})
    for index, time in enumerate(times):
        snapshot = prepare_snapshot(source, project, time=time)
        save(output / ('snapshot-' + str(index) + '.json'), snapshot)
        samples.append({'time_seconds': time, 'snapshot': snapshot})
    path = output / 'character-with-hair.glb'
    delivery = export_glb(samples[0]['snapshot'], project, path, export_mode='animated', source_snapshot=source, require_material_fidelity=True)
    save(output / 'export.json', delivery)
    result = compare_attachments(source, samples, project, path); save(output / 'independent-consumer.json', result)
    materials = compare_card_materials(source, samples[0]['snapshot'], project, path)
    save(output / 'independent-materials.json', materials)
    return {'passed': result['passed'] and materials['passed'], 'geometry': result, 'materials': materials,
            'path': str(path), 'visual_quality_accepted': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__); sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('author'); create.add_argument('--predecessor', required=True); create.add_argument('--assets', required=True)
    create.add_argument('--output', required=True); create.add_argument('--actor-id', default='face-actor'); create.add_argument('--parent-part-id', default='anatomy')
    check = sub.add_parser('consume'); check.add_argument('--project', required=True); check.add_argument('--output', required=True)
    check.add_argument('--times', nargs='+', type=float, default=[0., .317, .6, 1.371, 1.8])
    args = parser.parse_args()
    output_existed = Path(args.output).exists()
    try:
        result = author(args.predecessor, args.assets, args.output, args.actor_id, args.parent_part_id) if args.command == 'author' else consume(args.project, args.output, args.times)
        save(Path(args.output) / 'result.json', result)
        print(json.dumps({'passed': result.get('passed'), 'project': result.get('project'), 'output': args.output,
                          'visual_quality_accepted': False}, ensure_ascii=False))
        if result.get('passed') is False:
            raise SystemExit(1)
    except Exception as error:
        target = Path(args.output) / 'failure.json'
        if not output_existed and target.parent.exists() and not target.exists():
            save(target, {'type': type(error).__name__, 'error': str(error), 'helper_sha256': file_sha256(__file__)})
        raise


if __name__ == '__main__':
    main()

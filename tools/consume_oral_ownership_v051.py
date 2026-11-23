"""Independently consume retained oral position and normal ownership.

This checker reads the exact source, target arrays and observed native PLYs.
It never regenerates geometry or renders a replacement frame. Position and
normal ownership use their respective existing contracts; no tolerance is
introduced for protected values. A later correction preserves the original
qualification summary or an explicitly separate post-video continuation. A
runtime-aborted original attempt remains without a qualification summary.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

HELPER_PATH = Path(__file__).with_name('consume_face_normal_v051.py')
_SPEC = importlib.util.spec_from_file_location('_oral_ownership_ply_decoder', HELPER_PATH)
face = importlib.util.module_from_spec(_SPEC); _SPEC.loader.exec_module(face)
SCHEMA = 'imaginery.independent-oral-ownership-consumer.v051'
NATIVE_STILLS = ('rest-front', 'rest-mouth', 'interior-mouth', 'peak-mouth', 'peak-oblique', 'round-mouth', 'return-front')
PORTABLE_STILLS = ('portable-front', 'portable-interior-mouth')
FOLLOW_ON_SCHEMA = 'imaginery.oral-post-video-follow-on.v051'
FOLLOW_ON_CHECKS = frozenset((
    'public_speech_consumes_stored_binding', 'actual_opening_exposes_upper_lower_and_tongue',
    'native_protected_positions', 'native_protected_normals', 'all_34_lining_transition_triangles',
    'genuine_interior_time', 'uniform_video_records_open', 'independent_geometry',
    'independent_material', 'independent_oral', 'portable_geometry', 'portable_material',
    'portable_oral', 'portable_clock_exact', 'fresh_portable_interpreter',
    'implementation_unchanged', 'return_raw_frame', 'portable_return_raw_frame',
    'portable_interior_raw_frame'))
FOLLOW_ON_ADDITIONAL_CHECKS = frozenset((
    'actual_media_consumer', 'copied_authoritative_actor_identity', 'parent_files_unchanged',
    'original_parent_summary_remains_absent', 'frozen_parent_code_inputs_unchanged'))
FINALIZATION_TRANSFORMATION = 'Convert the three raw-frame comparison results to builtin bool without changing numeric metrics or thresholds'


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _array_hash(value):
    return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()


def _record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': face._sha(path)}


def _dependency(reference, project, observed):
    path = (project / reference['path']).resolve()
    if not path.is_relative_to(project) or not path.is_file():
        raise ValueError('Ownership dependency is absent or outside the retained project')
    record = _record(path)
    expected = reference.get('sha256') or reference.get('artifact_sha256')
    if expected is not None and record['sha256'] != expected:
        raise ValueError('Ownership dependency differs from its declared bytes')
    observed[str(path)] = record
    return path


def _arrays(reference, project, observed):
    with np.load(_dependency(reference, project, observed), allow_pickle=False) as archive:
        return {key: archive[key].copy() for key in archive.files}


def _area_normals(vertices, faces):
    area = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]],
                    vertices[faces[:, 2]] - vertices[faces[:, 0]])
    result = np.zeros_like(vertices, dtype=float)
    for corner in range(3):
        np.add.at(result, faces[:, corner], area)
    length = np.linalg.norm(result, axis=1)
    result[length > 0] /= length[length > 0, None]
    result[length == 0] = [0, 0, 1]
    return result


def _canonical_normals(actor, data):
    rest, faces, offsets = data['rest'], data['faces'], data['basis']
    raw = np.asarray(actor['rest_mesh']['normals'], dtype=float)
    base = (raw / np.linalg.norm(raw, axis=1)[:, None]).astype('<f4')
    support = np.zeros(offsets.shape[:2], dtype=bool)
    deltas = np.zeros(offsets.shape, dtype='<f4')
    for target, delta in enumerate(offsets):
        moved = np.any(delta != 0, axis=1)
        incident = np.unique(faces[np.any(moved[faces], axis=1)].ravel())
        support[target, incident] = True
        support[target] &= data['active']
        endpoint = _area_normals(rest + delta, faces).astype('<f4')
        owned = support[target]
        deltas[target, owned] = (endpoint[owned].astype(float) - base[owned].astype(float)).astype('<f4')
    return base, deltas, support


def protected_masks(jaw_fraction, soft_weights, target_normal_support):
    """Existing old-vertex position and canonical shading-normal ownership."""
    jaw = np.asarray(jaw_fraction); soft = np.asarray(soft_weights)
    support = np.asarray(target_normal_support)
    if (jaw.ndim != 1 or soft.ndim != 1 or len(soft) < len(jaw)
            or support.ndim != 2 or support.shape[1] < len(jaw) or support.dtype.kind != 'b'):
        raise ValueError('Protected ownership masks have incompatible source dimensions')
    return {'position': (jaw == 0) & (soft[:len(jaw)] == 0),
            'normal': (jaw == 0) & ~support.any(axis=0)[:len(jaw)]}


def _rotation(value):
    if value is None:
        return Rotation.identity(), np.zeros(3)
    if isinstance(value, dict):
        translation = np.asarray(value.get('translation', [0, 0, 0]), dtype=float)
        if 'euler_deg' in value:
            return Rotation.from_euler('xyz', value['euler_deg'], degrees=True), translation
        value = value.get('rotation', [0, 0, 0, 1])
    else:
        translation = np.zeros(3)
    return Rotation.from_quat(value), translation


def _body_sample(actor, seconds):
    frames = actor['motions'][actor['facial_composition']['body_motion_id']]['frames']
    times = np.asarray([row['time'] for row in frames])
    seconds = float(np.clip(seconds, times[0], times[-1]))
    right = int(np.searchsorted(times, seconds, side='right'))
    if right == len(frames):
        return copy.deepcopy(frames[-1])
    a, b = frames[right - 1], frames[right]
    fraction = (seconds - times[right - 1]) / (times[right] - times[right - 1])
    pose = {}
    for joint in actor['rig']['joints']:
        r0, t0 = _rotation(a.get('pose', {}).get(joint['id']))
        r1, t1 = _rotation(b.get('pose', {}).get(joint['id']))
        rotation = Slerp([0, 1], Rotation.from_quat([r0.as_quat(), r1.as_quat()]))([fraction])[0]
        pose[joint['id']] = {'rotation': rotation.as_quat().tolist(),
                            'translation': ((1 - fraction) * t0 + fraction * t1).tolist()}
    translation = ((1 - fraction) * np.asarray(a.get('root_translation', [0, 0, 0]))
                   + fraction * np.asarray(b.get('root_translation', [0, 0, 0])))
    return {'pose': pose, 'root_translation': translation.tolist()}


def _palette(actor, body, jaw_angle):
    pose = copy.deepcopy(body.get('pose', {}))
    pose[actor['oral_region']['jaw']['joint_id']] = {'euler_deg': [jaw_angle, 0, 0]}
    worlds, palette = {}, []
    for joint in actor['rig']['joints']:
        rotation, translation = _rotation(pose.get(joint['id']))
        local = np.eye(4)
        local[:3, :3] = Rotation.from_quat(joint['rest_local_rotation']).as_matrix() @ rotation.as_matrix()
        local[:3, 3] = np.asarray(joint['rest_local_translation']) + translation
        world = worlds[joint['parent']] @ local if joint.get('parent') else local
        if not joint.get('parent'):
            world[:3, 3] += body.get('root_translation', [0, 0, 0])
        worlds[joint['id']] = world
        palette.append(world @ np.asarray(joint['inverse_bind_matrix']))
    return np.asarray(palette)


def _sample(actor, data, seconds):
    binding = actor['facial_composition']; local = seconds - binding['start_seconds']
    if local < data['times'][0]:
        return np.zeros(data['weights'].shape[1]), {'pose': actor.get('pose', {}),
                                                   'root_translation': actor.get('root_translation', [0, 0, 0])}
    if binding.get('loop'):
        local = data['times'][0] + (local - data['times'][0]) % (data['times'][-1] - data['times'][0])
    weights = np.asarray([np.interp(local, data['times'], column) for column in data['weights'].T])
    return weights, _body_sample(actor, local)


def _normals(normals, palette, indices, weights):
    result = np.einsum('nk,nkij,nj->ni', weights, palette[indices, :3, :3], normals.astype(np.float32))
    return result / np.linalg.norm(result, axis=1)[:, None]


def compare_ownership(source, samples, project_dir):
    """Read actual native corners against unchanged position/normal contracts."""
    project = Path(project_dir).resolve(); dependencies = {}
    report = {'schema': SCHEMA, 'passed': False, 'checks': {}, 'samples': [], 'failures': [],
              'source_semantic_sha256': _hash(source), 'limits': {'protected_position_m': 0., 'protected_normal_component': 0.},
              'scope': 'Original position support and canonical target_linear incident normal support, with exact same-time body-only comparison of observed Float32 PLY corners.',
              'visual_acceptance_claimed': False, 'regenerated_native_artifacts': False}
    try:
        if len(source.get('actors', {})) != 1 or not samples:
            raise ValueError('Ownership consumption requires one actor and observed native samples')
        actor_id, actor = next(iter(source['actors'].items()))
        binding, oral = actor['facial_composition'], actor['oral_region']
        if binding.get('normal_policy') != 'target_linear':
            raise ValueError('Ownership correction requires the existing target_linear policy')
        data = _arrays(binding['deformation'], project, dependencies)
        oral_support = _arrays(oral['support'], project, dependencies)
        rest = np.asarray(actor['rest_mesh']['vertices']); faces = np.asarray(actor['rest_mesh']['faces'])
        if not np.array_equal(data['faces'], faces) or not np.array_equal(data['rest'], rest):
            raise ValueError('Facial source arrays have different retained vertex or face correspondence')
        base, deltas, support = _canonical_normals(actor, data)
        basis_hashes = {key: _array_hash(value) for key, value in
                        [('base_sha256', base), ('target_deltas_sha256', deltas),
                         ('active_sha256', data['active']), ('support_sha256', support)]}
        report['normal_basis_hashes'] = basis_hashes
        report['checks']['canonical_basis_identity'] = all(binding['normal_basis'].get(key) == value for key, value in basis_hashes.items())
        if not report['checks']['canonical_basis_identity']:
            raise ValueError('Reconstructed canonical source normal basis differs from its frozen identity')
        n = oral['old_vertex_count']; union = support.any(axis=0)
        masks = protected_masks(oral_support['jaw_fraction'], oral_support['soft_weights'], support)
        position_mask = np.r_[masks['position'], np.zeros(len(rest) - n, dtype=bool)]
        normal_mask = np.r_[masks['normal'], np.zeros(len(rest) - n, dtype=bool)]
        false_normal_protection = position_mask & union
        parts = {row['id']: row for row in actor['rest_mesh']['parts']}
        visible = np.zeros(len(rest), dtype=bool); visible[faces.ravel()] = True
        report['ownership'] = {'old_vertices': n, 'position_protected_source_vertices': int(position_mask.sum()),
            'normal_protected_source_vertices': int(normal_mask.sum()),
            'position_protected_rendered_vertices': int(np.count_nonzero(position_mask & visible)),
            'normal_protected_rendered_vertices': int(np.count_nonzero(normal_mask & visible)),
            'old_position_mask_inside_canonical_normal_support': int(false_normal_protection.sum()),
            'unreferenced_source_vertices': np.flatnonzero(~visible).tolist(),
            'unreferenced_scope': 'No observed triangle corner exists for these source rows; only the source equation is evaluated there.',
            'target_support_vertex_counts': support.sum(axis=1).tolist()}
        indices = np.asarray(actor['skin']['joint_indices']); skin_weights = np.asarray(actor['skin']['weights'])
        homogeneous = np.c_[rest.astype(np.float32).astype(float), np.ones(len(rest))]
        for sample in samples:
            seconds = float(sample['time_seconds']); snapshot = sample['snapshot']
            if snapshot['actors'][actor_id] != actor:
                raise ValueError('Observed native snapshot has a different source actor')
            facial_weights, body = _sample(actor, data, seconds)
            angle = float(facial_weights @ np.asarray(binding['oral_control']['angles_deg']))
            neutral_palette, full_palette = _palette(actor, body, 0.), _palette(actor, body, angle)
            neutral_positions = np.einsum('nk,nkij,nj->ni', skin_weights, neutral_palette[indices], homogeneous)[:, :3].astype(np.float32)
            neutral_normals = _normals(base, neutral_palette, indices, skin_weights)
            blended = base.astype(float) + np.einsum('k,knj->nj', facial_weights, deltas.astype(float))
            expected_normals = _normals(blended, full_palette, indices, skin_weights)
            source_normal_error = float(np.abs(expected_normals[normal_mask] - neutral_normals[normal_mask]).max())
            entity = next(row for row in snapshot['entities'] if row['id'] == actor['entity_id'])
            native = face._parts(entity)
            if len(native) != len(parts) or {row['id'] for row in native} != set(parts):
                raise ValueError('Native sample has missing or duplicated retained actor parts')
            row = {'time_seconds': seconds, 'jaw_angle_deg': angle, 'weights': facial_weights.tolist(),
                   'snapshot_semantic_sha256': _hash(snapshot), 'parts': [],
                   'source_protected_normal_component_max': source_normal_error}
            changed_false = set(); changed_outside_current_support = set()
            selected_support = support[facial_weights != 0].any(axis=0) if np.any(facial_weights != 0) else np.zeros(len(rest), dtype=bool)
            for part in native:
                original = parts[part['id']]; trace = part.get('actor_surface', {})
                if (trace.get('actor_id') != actor_id or trace.get('rest_part_id') != part['id']
                        or trace.get('binding_identity') != actor['surface_binding']['identity']):
                    raise ValueError('Native part lost its original actor-surface ownership')
                _dependency(part, project, dependencies)
                pv, pf, pn, _ = face._native_arrays(part, project)
                mapping = np.asarray(trace['rest_vertex_indices'])
                first, end = original['face_start'], original['face_start'] + original['face_count']
                if (mapping.shape != (len(pv),) or mapping.dtype.kind not in 'iu'
                        or not np.array_equal(np.asarray(trace['rest_face_indices']), np.arange(first, end))
                        or not np.array_equal(mapping[pf.ravel()], faces[first:end].ravel())):
                    raise ValueError('Native corner-to-source mapping differs from actual retained triangles')
                corner_ids = mapping[pf.ravel()]; position_selected = position_mask[corner_ids]; normal_selected = normal_mask[corner_ids]
                observed_position = pv[pf.ravel()]; observed_normal = pn[pf.ravel()]
                baseline_normal = neutral_normals.astype(np.float32)[corner_ids]
                difference = observed_normal - baseline_normal
                bad = np.any(difference != 0, axis=1) & position_mask[corner_ids]
                changed_false.update(corner_ids[bad].tolist())
                changed_outside_current_support.update(corner_ids[bad & ~selected_support[corner_ids]].tolist())
                position_error = float(np.abs(observed_position[position_selected] - neutral_positions[corner_ids][position_selected]).max()) if np.any(position_selected) else 0.
                normal_error = float(np.abs(difference[normal_selected]).max()) if np.any(normal_selected) else 0.
                full_normal_error = float(np.abs(observed_normal - expected_normals.astype(np.float32)[corner_ids]).max())
                row['parts'].append({'part_id': part['id'], 'observed_triangle_corners': len(corner_ids),
                    'protected_position_corners': int(position_selected.sum()), 'protected_normal_corners': int(normal_selected.sum()),
                    'protected_position_max_m': position_error, 'protected_normal_component_max': normal_error,
                    'declared_source_normal_component_max': full_normal_error,
                    'passed': position_error == normal_error == full_normal_error == 0.})
            row.update(changed_old_position_mask_normal_vertices=sorted(changed_false),
                changes_outside_current_canonical_support=sorted(changed_outside_current_support),
                passed=source_normal_error == 0. and not changed_outside_current_support and all(part['passed'] for part in row['parts']))
            report['samples'].append(row)
        report['checks']['protected_positions_exact'] = all(part['protected_position_max_m'] == 0. for row in report['samples'] for part in row['parts'])
        report['checks']['protected_normals_exact'] = all(part['protected_normal_component_max'] == 0. for row in report['samples'] for part in row['parts'])
        report['checks']['every_native_normal_matches_declared_source'] = all(part['declared_source_normal_component_max'] == 0. for row in report['samples'] for part in row['parts'])
        report['checks']['source_only_protected_normals_exact'] = all(row['source_protected_normal_component_max'] == 0. for row in report['samples'])
        report['checks']['old_mask_changes_are_canonically_owned'] = all(not row['changes_outside_current_canonical_support'] for row in report['samples'])
        report['checks']['input_dependencies_unchanged'] = all(_record(Path(path)) == record for path, record in dependencies.items())
        report['passed'] = all(report['checks'].values()) and all(row['passed'] for row in report['samples'])
    except (ValueError, KeyError, IndexError, TypeError, OSError, StopIteration, np.linalg.LinAlgError) as error:
        report['failures'].append({'type': type(error).__name__, 'reason': str(error)})
    report['input_dependencies'] = list(dependencies.values())
    report['checker'] = _record(Path(__file__)); report['ply_decoder'] = _record(HELPER_PATH)
    return report


def project_captured_actors(source, snapshot, project_dir, dependencies):
    """Prove each actor reference before projecting render-capture metadata.

    Native PLY paths and bytes are never projected. The only non-byte-identical
    dependency permitted here is the declared surface-domain JSON whose sole
    document change is its mesh.path, backed by identical mesh bytes.
    """
    project = Path(project_dir).resolve(); references = []; domains = []
    original_actors, captured_actors = source.get('actors', {}), snapshot.get('actors', {})
    if original_actors.keys() != captured_actors.keys():
        raise ValueError('Captured actor IDs differ from their original owners')
    def prove(a, b, trail, part_id=None):
        role = '.'.join(trail)
        if isinstance(a, dict):
            if not isinstance(b, dict) or a.keys() != b.keys():
                raise ValueError('Captured actor metadata fields differ at ' + role)
            owner = a.get('part_id', part_id)
            if 'path' in a:
                pa, pb = _dependency(a, project, dependencies), _dependency(b, project, dependencies)
                ra, rb = dependencies[str(pa)], dependencies[str(pb)]
                if ra['sha256'] == rb['sha256']:
                    for key in a.keys() - {'path'}:
                        prove(a[key], b[key], (*trail, key), owner)
                    references.append({'role': role, 'actor_id': trail[1], 'part_id': owner,
                        'source': ra, 'captured': rb, 'bytes_exact': ra['bytes'] == rb['bytes'],
                        'nonpath_fields_exact': True})
                    return
                is_domain = (len(trail) == 6 and trail[2:4] == ('surface_binding', 'parts')
                             and trail[-1] == 'surface_domain' and {'path', 'sha256'} <= a.keys())
                if not is_domain:
                    raise ValueError('Captured actor dependency bytes differ at ' + role)
                for key in a.keys() - {'path', 'sha256'}:
                    prove(a[key], b[key], (*trail, key), owner)
                da, db = json.loads(pa.read_text()), json.loads(pb.read_text())
                if (da.get('schema') != 'imaginery.surface-domain.v051' or da.keys() != db.keys()
                        or {key: value for key, value in da.items() if key != 'mesh'}
                           != {key: value for key, value in db.items() if key != 'mesh'}
                        or not isinstance(da.get('mesh'), dict) or not isinstance(db.get('mesh'), dict)):
                    raise ValueError('Captured surface-domain content differs beyond mesh.path at ' + role)
                ma, mb = _dependency(da['mesh'], project, dependencies), _dependency(db['mesh'], project, dependencies)
                mra, mrb = dependencies[str(ma)], dependencies[str(mb)]
                if (mra['sha256'] != mrb['sha256'] or mra['bytes'] != mrb['bytes']
                        or {key: value for key, value in da['mesh'].items() if key != 'path'}
                           != {key: value for key, value in db['mesh'].items() if key != 'path'}):
                    raise ValueError('Captured surface-domain mesh identity differs at ' + role)
                domains.append({'role': role, 'actor_id': trail[1], 'part_id': owner,
                    'source_domain': ra, 'captured_domain': rb, 'source_mesh': mra, 'captured_mesh': mrb,
                    'all_domain_fields_except_mesh_path_exact': True, 'mesh_reference_nonpath_fields_exact': True,
                    'actual_mesh_bytes_exact': True, 'actor_reference_nonpath_fields_except_derived_sha_exact': True})
                return
            for key in a:
                prove(a[key], b[key], (*trail, key), owner)
        elif isinstance(a, list):
            if not isinstance(b, list) or len(a) != len(b):
                raise ValueError('Captured actor metadata sequence differs at ' + role)
            for index, (first, second) in enumerate(zip(a, b)):
                prove(first, second, (*trail, str(index)), part_id)
        elif a != b:
            raise ValueError('Captured actor nonpath metadata differs at ' + role)
    for actor_id, actor in original_actors.items():
        prove(actor, captured_actors[actor_id], ('actors', actor_id))
    projected = copy.deepcopy(snapshot); projected['actors'] = copy.deepcopy(original_actors)
    return projected, {'original_snapshot_semantic_sha256': _hash(snapshot),
        'projected_snapshot_semantic_sha256': _hash(projected), 'actor_ids': list(original_actors),
        'verified_file_references': references, 'verified_domain_mesh_path_rewrites': domains,
        'all_other_actor_fields_exact': True, 'native_entity_geometry_unmodified': projected['entities'] == snapshot['entities'],
        'scope': 'Per-owner actor metadata projection after exact file identities and the explicitly proven nested surface-domain mesh.path rewrite; actual native geometry remains the observed input.'}


def _actor_content_identity(source, project, dependencies):
    """Compare the retained actor, painted entity and materials across relocation."""
    if len(source.get('actors', {})) != 1:
        raise ValueError('Portable ownership lineage requires the original single actor')
    actor = next(iter(source['actors'].values()))
    entity = next(row for row in source['entities'] if row['id'] == actor['entity_id'])
    project = Path(project).resolve()
    def content(value):
        if isinstance(value, dict):
            result = {key: content(item) for key, item in value.items() if key != 'path'}
            if 'path' in value:
                path = _dependency(value, project, dependencies)
                result['path_content_sha256'] = dependencies[str(path)]['sha256']
            return result
        if isinstance(value, list):
            return [content(item) for item in value]
        return value
    return _hash(content({'actors': source['actors'], 'entity': entity, 'materials': source['materials']}))


def _finalization_basis(summary, continuation, records):
    """Retain the actual later producer and its original serialization failure."""
    value = summary.get('finalization')
    if value is None:
        return
    if (value.get('schema') != 'imaginery.oral-summary-scalar-finalization.v1'
            or value.get('original_continuation_exit_code') != 1
            or value.get('summary_absent_before') is not True
            or value.get('temporary_json_survived') is not False
            or value.get('native_artifacts_regenerated') is not False
            or value.get('transformation') != FINALIZATION_TRANSFORMATION
            or value.get('original_continuation_script') != records['continuation/continuation-source.py']):
        raise ValueError('Later summary finalization does not retain the original failed continuation scope')
    for field, name in (('script', 'finalization-source.py'), ('failed_run', 'serialization-failure.json')):
        actual = _record(continuation / name)
        if value.get(field) != actual:
            raise ValueError('Later summary finalization identity differs from retained bytes: ' + field)
        records['continuation/' + name] = actual
    failure = json.loads((continuation / 'serialization-failure.json').read_text())
    traceback = _record(continuation / 'serialization-failure.log')
    if (failure.get('original_continuation_exit_code') != 1
            or failure.get('original_continuation_script') != records['continuation/continuation-source.py']
            or failure.get('traceback') != traceback or failure.get('summary_absent') is not True
            or failure.get('temporary_json_survived') is not False):
        raise ValueError('Later finalization rewrote or lost the original serialization failure')
    records['continuation/serialization-failure.log'] = traceback


def _follow_on(parent, continuation, records, contract, basis):
    """Validate a later packet without manufacturing an original summary."""
    if (continuation.is_relative_to(parent) or parent.is_relative_to(continuation)
            or (parent / 'summary.json').exists()):
        raise ValueError('A post-video continuation must be separate and the original summary must remain absent')
    for name in ('summary.json', 'contract.json', 'parent-inventory.json', 'continuation-source.py', 'portable-result.json'):
        records['continuation/' + name] = _record(continuation / name)
    summary = json.loads((continuation / 'summary.json').read_text())
    continued_contract = json.loads((continuation / 'contract.json').read_text())
    inventory = json.loads((continuation / 'parent-inventory.json').read_text())
    if (summary.get('schema') != FOLLOW_ON_SCHEMA or summary.get('scope') != 'post_video_follow_on'
            or Path(summary.get('parent_attempt', '')).resolve() != parent
            or summary.get('implementation_hash') != contract.get('implementation_hash')
            or basis.get('implementation_hash') != contract.get('implementation_hash')
            or summary.get('script_sha256') != records['continuation/continuation-source.py']['sha256']
            or summary.get('parent_qualifier_sha256') != records['qualification-source.py']['sha256']
            or summary.get('original_parent_summary_absent') is not True
            or summary.get('native_video_rendered_in_this_run') is not False
            or contract['script']['sha256'] != records['qualification-source.py']['sha256']):
        raise ValueError('Continuation summary does not bind its own script and the frozen original source')
    if (continued_contract.get('schema') != 'imaginery.oral-post-video-follow-on-contract.v051'
            or continued_contract.get('scope') != 'post_video_follow_on'
            or continued_contract.get('parent_attempt') != str(parent)
            or continued_contract.get('implementation_hash') != contract['implementation_hash']
            or continued_contract.get('script') != records['continuation/continuation-source.py']
            or continued_contract.get('parent_inputs') != summary.get('parent_inputs')
            or continued_contract.get('parent_qualifier_sha256') != summary['parent_qualifier_sha256']
            or continued_contract.get('original_parent_summary_absent') is not True
            or continued_contract.get('native_video_rendered_in_this_run') is not False
            or inventory.get('parent_attempt') != str(parent) or inventory.get('summary_absent') is not True):
        raise ValueError('Continuation contract or original-file inventory has a different source basis')
    _finalization_basis(summary, continuation, records)
    checks = summary.get('checks', {})
    if (not (FOLLOW_ON_CHECKS | FOLLOW_ON_ADDITIONAL_CHECKS) <= checks.keys()
            or any(type(value) is not bool for value in checks.values())):
        raise ValueError('Continuation summary omits a required qualification predicate')
    references = summary.get('parent_inputs', {})
    required = {'contract.json', 'authored-source.json', 'clock.json', 'sample-measurements.json',
                'video-export.json', 'consumers.json', 'public-speech.wav', 'runner-result.json',
                'public-speech-to-face.json', 'qualification-source.py', 'qualification-code/basis.json'}
    if not required <= references.keys():
        raise ValueError('Continuation packet omits an original source or runtime-failure input')
    clock = json.loads((parent / 'clock.json').read_text())
    required.update(f'sample-{i}-snapshot.json' for i in range(len(clock['sample_times_seconds'])))
    required.update(label + suffix for label in NATIVE_STILLS for suffix in ('-source.json', '-snapshot.json'))
    inventory_files = inventory.get('files', {})
    if not (required | references.keys()) <= inventory_files.keys():
        raise ValueError('Continuation inventory omits an original native source/snapshot pair')
    for name in sorted(required | references.keys()):
        reference = inventory_files[name]
        if name in references and references[name] != reference:
            raise ValueError('Continuation parent input differs from its initial inventory: ' + name)
        relative = Path(name); path = (parent / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(parent) or _record(path) != reference:
            raise ValueError('Continuation parent input differs from its exact original bytes: ' + name)
        records[name] = reference
    runner = json.loads((parent / 'runner-result.json').read_text())
    if (type(runner.get('exit_code')) is not int or runner['exit_code'] == 0
            or runner.get('implementation_hash') != contract['implementation_hash']):
        raise ValueError('Continuation no longer retains the original failed runtime outcome')
    video = json.loads((parent / 'video-export.json').read_text())
    video_path = Path(video['output_path'])
    video_path = (video_path if video_path.is_absolute() else parent / video_path).resolve()
    if not video_path.is_relative_to(parent) or video_path.relative_to(parent).as_posix() not in references:
        raise ValueError('Continuation packet does not pin the exact original native video')
    if (video.get('status') not in ('completed', 'candidate')
            or video.get('frame_count') != clock['video_frame_count']
            or video.get('completed_frames') != clock['video_frame_count']
            or summary.get('clock') != clock):
        raise ValueError('Continuation video or clock differs from the completed original sequence')
    speech = json.loads((parent / 'public-speech-to-face.json').read_text())['speech']
    audio_path = Path(speech['path'])
    audio_path = (audio_path if audio_path.is_absolute() else parent / 'project' / audio_path).resolve()
    if (not audio_path.is_relative_to(parent / 'project')
            or _record(audio_path)['sha256'] != speech['sha256']
            or records['public-speech.wav']['sha256'] != speech['sha256']):
        raise ValueError('Continuation WAV differs from the actual public speech source')
    records[audio_path.relative_to(parent).as_posix()] = _record(audio_path)
    measured = json.loads((parent / 'sample-measurements.json').read_text())
    if ([row['time_seconds'] for row in measured] != clock['sample_times_seconds']
            or checks['native_protected_normals'] is not all(row['protected_normal_component_max'] == 0 for row in measured)):
        raise ValueError('Continuation rewrote the original diagnosed normal-mask result')
    consumed = json.loads((parent / 'consumers.json').read_text())
    portable = json.loads((continuation / 'portable-result.json').read_text())
    for key in ('geometry', 'material', 'oral'):
        if (checks['independent_' + key] is not consumed[key]['passed']
                or checks['portable_' + key] is not portable['consumers'][key]['passed']):
            raise ValueError('Continuation consumer predicate differs from its retained result')
    if portable.get('implementation_hash') != contract['implementation_hash']:
        raise ValueError('Portable continuation used a different application')
    return summary, runner


def retain_correction(parent_attempt, output, continuation_attempt=None):
    """Publish a later scope without rewriting the original failed predicate."""
    parent = Path(parent_attempt).resolve(); output = Path(output).resolve()
    continuation = Path(continuation_attempt).resolve() if continuation_attempt is not None else None
    if (output.is_relative_to(parent) or output.exists()
            or continuation is not None and (output.is_relative_to(continuation) or continuation.is_relative_to(output))):
        raise ValueError('Use a new correction destination outside the original attempt')
    names = ['authored-source.json', 'clock.json', 'contract.json',
             'sample-measurements.json', 'qualification-source.py', 'qualification-code/basis.json']
    if continuation is None:
        names.append('summary.json')
    records = {name: _record(parent / name) for name in names}
    source = json.loads((parent / 'authored-source.json').read_text())
    clock = json.loads((parent / 'clock.json').read_text())
    contract = json.loads((parent / 'contract.json').read_text())
    basis = json.loads((parent / 'qualification-code/basis.json').read_text())
    if continuation is not None:
        original, runner = _follow_on(parent, continuation, records, contract, basis)
    else:
        original = json.loads((parent / 'summary.json').read_text())
    if continuation is None and ('native_protected_normals' not in original.get('checks', {})
            or original.get('implementation_hash') != contract.get('implementation_hash')
            or basis.get('implementation_hash') != contract.get('implementation_hash')
            or original.get('script_sha256') != records['qualification-source.py']['sha256']
            or contract['script']['sha256'] != records['qualification-source.py']['sha256']):
        raise ValueError('Original summary does not bind the expected frozen normal-mask scope')
    samples = []
    for index, seconds in enumerate(clock['sample_times_seconds']):
        name = f'sample-{index}-snapshot.json'; records[name] = _record(parent / name)
        samples.append({'time_seconds': seconds, 'snapshot': json.loads((parent / name).read_text())})
    report = compare_ownership(source, samples, parent / 'project')
    rendered = {}
    lineage_dependencies = {}
    parent_content = (_actor_content_identity(source, parent / 'project', lineage_dependencies)
                      if continuation is not None else None)
    portable_content = {}
    for label in (*NATIVE_STILLS, *PORTABLE_STILLS):
        origin = continuation if continuation is not None and label in PORTABLE_STILLS else parent
        prefix = 'continuation/' if origin == continuation else ''
        source_name, snapshot_name = label + '-source.json', label + '-snapshot.json'
        records[prefix + source_name] = _record(origin / source_name)
        records[prefix + snapshot_name] = _record(origin / snapshot_name)
        rendered_source = json.loads((origin / source_name).read_text())
        rendered_snapshot = json.loads((origin / snapshot_name).read_text())
        seconds = float(rendered_snapshot['timeline']['time'])
        project = origin / ('portable-project' if label in PORTABLE_STILLS else 'project')
        if continuation is not None and label in PORTABLE_STILLS:
            portable_content[label] = _actor_content_identity(rendered_source, project, lineage_dependencies)
            if portable_content[label] != parent_content:
                raise ValueError('Portable source has different actor, paint or material content from the original attempt')
        projected_snapshot, capture = project_captured_actors(rendered_source, rendered_snapshot, project, lineage_dependencies)
        rendered[label] = compare_ownership(rendered_source,
            [{'time_seconds': seconds, 'snapshot': projected_snapshot}], project)
        rendered[label]['actor_capture_correspondence'] = capture
        for suffix in ('-native.json', '-oral-measurement.json', '.png', '.exr'):
            name = label + suffix
            if (origin / name).is_file():
                records[prefix + name] = _record(origin / name)
    # Retain the original related receipts when present, including the portable
    # measurement with the same historical mask. Their values are not rewritten.
    for name in ('consumers.json', 'portable-result.json', 'video-export.json', 'speech-review-mux.json',
                 'animated-export.json', 'posed-export.json', 'portable-export.json', 'bundle.json'):
        for prefix, origin in [('', parent)] + ([('continuation/', continuation)] if continuation is not None else []):
            if (origin / name).is_file():
                records[prefix + name] = _record(origin / name)
    all_reports = [report, *rendered.values()]
    native_dependencies = {row['path']: row for result in all_reports for row in result['input_dependencies']}
    native_dependencies.update(lineage_dependencies)
    unchanged = (all(_record(Path(record['path'])) == record for record in records.values())
                 and all(_record(Path(path)) == record for path, record in native_dependencies.items()))
    if continuation is not None:
        if (parent / 'summary.json').exists():
            raise ValueError('An original summary appeared during separate ownership consumption')
    ownership_passed = all(result['passed'] for result in all_reports)
    inherited = {key: value for key, value in original['checks'].items() if key != 'native_protected_normals'}
    correction = {'schema': 'imaginery.separate-oral-normal-ownership-correction.v051',
        'passed': ownership_passed and unchanged and all(inherited.values()),
        'replaces_only_predicate': 'native_protected_normals',
        'replacement': {'passed': ownership_passed, 'ownership': report.get('ownership'), 'checks': report['checks'],
                        'original_sample_count': len(samples),
                        'native_still_checks': {label: rendered[label]['passed'] for label in NATIVE_STILLS},
                        'portable_still_checks': {label: rendered[label]['passed'] for label in PORTABLE_STILLS}},
        'inherited_checks_unchanged': inherited,
        'other_original_failed_checks': [key for key, value in inherited.items() if not value],
        'all_pinned_original_inputs_unchanged': unchanged, 'original_input_records': records,
        'native_dependency_records': native_dependencies,
        'implementation_hash': contract['implementation_hash'], 'checker': _record(Path(__file__)),
        'visual_acceptance_claimed': False,
        'scope': 'Later canonical-normal ownership verification of the same retained native samples; original failed summary is preserved verbatim.'}
    if continuation is None:
        correction['original_summary'] = {'record': records['summary.json'], 'value': original}
    else:
        correction.update(schema='imaginery.separate-oral-follow-on-ownership-correction.v051',
            original_summary={'path': str(parent / 'summary.json'), 'present': False},
            original_runtime_outcome={'record': records['runner-result.json'], 'value': runner},
            continuation_summary={'record': records['continuation/summary.json'], 'value': original},
            replacement_applies_to='continuation_summary.checks.native_protected_normals',
            other_continuation_failed_checks=correction.pop('other_original_failed_checks'),
            portable_parent_content_identity={'original': parent_content, 'portable': portable_content},
            scope='Canonical-normal ownership of unchanged original native artifacts and separately produced portable artifacts; the original runtime failure and absence of an original qualification summary remain unchanged.')
        if 'finalization' in original:
            correction['continuation_finalization'] = copy.deepcopy(original['finalization'])
            correction['original_continuation_outcome'] = {
                'record': records['continuation/serialization-failure.json'],
                'value': json.loads((continuation / 'serialization-failure.json').read_text())}
    output.mkdir(parents=True, exist_ok=False)
    (output / 'ownership-consumer.json').write_text(json.dumps(report, indent=2) + '\n')
    (output / 'rendered-pairs-consumer.json').write_text(json.dumps(rendered, indent=2) + '\n')
    (output / 'correction-summary.json').write_text(json.dumps(correction, indent=2) + '\n')
    shutil.copy2(Path(__file__), output / 'consumer-source.py')
    shutil.copy2(HELPER_PATH, output / 'ply-decoder-source.py')
    return correction


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent-attempt', type=Path, required=True)
    parser.add_argument('--continuation-attempt', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = retain_correction(args.parent_attempt, args.output, args.continuation_attempt)
    print(json.dumps(result, indent=2))
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

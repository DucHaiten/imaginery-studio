"""Independent read-only support/FK reconstruction over actual retained D PLYs."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np

ATTEMPT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_d')
PROJECT = ATTEMPT / 'project'
OUT = Path(__file__).resolve().parent
INPUTS = {}


def file(path):
    path = path.resolve(); INPUTS[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path


def read_json(path):
    return json.loads(file(path).read_text())


def array_sha(value):
    return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()


def load_arrays(reference):
    path = file(PROJECT / reference['path'])
    assert INPUTS[str(path)] == reference['sha256']
    with np.load(path, allow_pickle=False) as archive:
        return {key: archive[key].copy() for key in archive.files}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, file(path))
    loaded = importlib.util.module_from_spec(spec); spec.loader.exec_module(loaded)
    return loaded


def area_normals(vertices, faces):
    face_vectors = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]],
                            vertices[faces[:, 2]] - vertices[faces[:, 0]])
    directions = np.zeros_like(vertices, dtype=float)
    for column in range(3):
        np.add.at(directions, faces[:, column], face_vectors)
    lengths = np.linalg.norm(directions, axis=1)
    directions[lengths > 0] /= lengths[lengths > 0, None]
    directions[lengths == 0] = [0, 0, 1]
    return directions


def canonical_normals(actor, data):
    raw = np.asarray(actor['rest_mesh']['normals'], dtype=np.float64)
    base = (raw / np.linalg.norm(raw, axis=1)[:, None]).astype('<f4')
    support = np.zeros(data['basis'].shape[:2], dtype=bool)
    deltas = np.zeros(data['basis'].shape, dtype='<f4')
    for target, offsets in enumerate(data['basis']):
        displaced = np.any(offsets != 0, axis=1)
        affected_faces = np.any(displaced[data['faces']], axis=1)
        incident = np.unique(data['faces'][affected_faces].ravel())
        support[target, incident] = True
        support[target] &= data['active']
        endpoint = area_normals(data['rest'] + offsets, data['faces']).astype('<f4')
        owned = support[target]
        deltas[target, owned] = (endpoint[owned].astype(float) - base[owned].astype(float)).astype('<f4')
    return base, deltas, support


def skin_normals(normals, palette, indices, weights):
    # Native input validation packs each authored/morphed normal to Float32,
    # transforms and blends its direction, then normalizes in Float64.
    packed = normals.astype(np.float32)
    result = np.einsum('nk,nkij,nj->ni', weights, palette[indices, :3, :3], packed)
    return result / np.linalg.norm(result, axis=1)[:, None]


def main():
    source = read_json(ATTEMPT / 'authored-source.json')
    clock = read_json(ATTEMPT / 'clock.json')
    historical = read_json(ATTEMPT / 'sample-measurements.json')
    contract = read_json(ATTEMPT / 'contract.json')
    file(ATTEMPT / 'qualification-source.py')
    actor = source['actors']['face-actor']; binding = actor['facial_composition']
    data = load_arrays(binding['deformation']); oral = actor['oral_region']
    oral_support = load_arrays(oral['support'])
    body_math = module('retained_independent_body_math',
                       Path('/workspace/scratch/fd1dccedd6db/oral_jaw_transfer_diagnostic_a/measure.py'))
    decoder = module('retained_d_normal_ply_decoder',
                     ATTEMPT / 'qualification-code/tools/consume_face_normal_v051.py')
    base, deltas, support = canonical_normals(actor, data)
    basis_hashes = {key: array_sha(value) for key, value in
                    [('base_sha256', base), ('target_deltas_sha256', deltas),
                     ('active_sha256', data['active']), ('support_sha256', support)]}
    basis_exact = {key: digest == binding['normal_basis'][key] for key, digest in basis_hashes.items()}
    assert all(basis_exact.values())
    n = oral['old_vertex_count']; normal_union = support.any(axis=0)
    old_position_mask = (oral_support['jaw_fraction'] == 0) & (oral_support['soft_weights'][:n] == 0)
    canonical_mask = (oral_support['jaw_fraction'] == 0) & ~normal_union[:n]
    misclassified = old_position_mask & normal_union[:n]
    indices = np.asarray(actor['skin']['joint_indices']); weights = np.asarray(actor['skin']['weights'])
    dense_weights = body_math.dense_skin(actor)
    positions = np.asarray(actor['rest_mesh']['vertices']).astype(np.float32).astype(float)
    faces = np.asarray(actor['rest_mesh']['faces'])
    rows = []; saved = {'normal_base': base, 'normal_deltas': deltas, 'normal_support': support,
                        'old_position_mask': old_position_mask, 'canonical_protected_normal_mask': canonical_mask,
                        'position_mask_vertices_inside_normal_support': np.flatnonzero(misclassified)}
    for number, seconds in enumerate(clock['sample_times_seconds']):
        facial_weights = np.array([np.interp(seconds, data['times'], data['weights'][:, i])
                                   for i in range(data['weights'].shape[1])])
        angle = float(facial_weights @ np.asarray(binding['oral_control']['angles_deg']))
        body_palette = body_math.palette(actor, seconds, 0.)
        full_palette = body_math.palette(actor, seconds, angle)
        neutral = skin_normals(base, body_palette, indices, weights)
        blended = base.astype(float) + np.einsum('k,knj->nj', facial_weights, deltas.astype(float))
        reconstructed = skin_normals(blended, full_palette, indices, weights)
        neutral_positions = body_math.deform(positions, dense_weights, body_palette).astype(np.float32)
        snapshot = read_json(ATTEMPT / f'sample-{number}-snapshot.json')
        entity = next(row for row in snapshot['entities'] if row['id'] == actor['entity_id'])
        native = {row['id']: row for row in decoder._parts(entity)}
        observed_normals = np.full_like(reconstructed, np.nan)
        observed_positions = np.full_like(reconstructed, np.nan)
        max_normal_reconstruction_error = 0.
        for part in actor['rest_mesh']['parts']:
            observed_part = native[part['id']]; file(PROJECT / observed_part['path'])
            pv, pf, pn, _ = decoder._native_arrays(observed_part, PROJECT)
            first, end = part['face_start'], part['face_start'] + part['face_count']
            corners = faces[first:end].ravel()
            observed_normals[corners] = pn[pf.ravel()]
            observed_positions[corners] = pv[pf.ravel()]
            max_normal_reconstruction_error = max(max_normal_reconstruction_error,
                float(np.abs(reconstructed[corners].astype(np.float32) - pn[pf.ravel()]).max()))
        observed_mask = np.isfinite(observed_normals).all(axis=1)
        expected_observed = np.zeros(len(base), dtype=bool); expected_observed[faces.ravel()] = True
        assert np.array_equal(observed_mask, expected_observed)
        observed_protected = canonical_mask & observed_mask[:n]
        observed_position_mask = old_position_mask & observed_mask[:n]
        observed_difference = observed_normals - neutral.astype(np.float32)
        source_difference = reconstructed - neutral
        observed_changed = np.any(observed_difference[:n] != 0, axis=1) & observed_mask[:n]
        changed_inside_old_position_mask = observed_changed & old_position_mask
        selected_support = np.any(support[facial_weights != 0], axis=0) if np.any(facial_weights != 0) else np.zeros(len(base), dtype=bool)
        canonical_error = float(np.abs(observed_difference[:n][observed_protected]).max())
        old_source_error = float(np.abs(source_difference[:n][old_position_mask]).max())
        old_observed_error = float(np.abs(observed_difference[:n][observed_position_mask]).max())
        outside_selected = changed_inside_old_position_mask & ~selected_support[:n]
        row = {
            'time_seconds': seconds, 'jaw_angle_deg': angle, 'weights': facial_weights.tolist(),
            'actual_native_normals_vs_independent_reconstruction_max_component_error': max_normal_reconstruction_error,
            'historical_wrong_mask_normal_max_component_error': historical[number]['protected_normal_component_max'],
            'reconstructed_same_wrong_mask_normal_max_component_error': old_source_error,
            'actual_ply_same_wrong_mask_normal_max_component_error': old_observed_error,
            'wrongly_classified_actual_changed_normal_vertices': int(changed_inside_old_position_mask.sum()),
            'all_misclassified_changes_inside_current_target_support': not bool(outside_selected.any()),
            'outside_current_target_support_misclassified_changes': int(outside_selected.sum()),
            'actual_canonical_protected_normal_max_component_error': canonical_error,
            'actual_canonical_protected_normal_exact': np.array_equal(
                observed_normals[:n][observed_protected], neutral.astype(np.float32)[:n][observed_protected]),
            'source_canonical_protected_normal_max_component_error': float(np.abs(source_difference[:n][canonical_mask]).max()),
            'actual_original_protected_position_max_m': float(np.abs(observed_positions[:n][observed_position_mask] - neutral_positions[:n][observed_position_mask]).max()),
            'observed_protected_normal_vertices': int(observed_protected.sum()),
            'unreferenced_source_vertices_without_native_corners': np.flatnonzero(~observed_mask).tolist(),
            'changed_wrongly_classified_vertex_ids': np.flatnonzero(changed_inside_old_position_mask).tolist(),
        }
        assert row['actual_canonical_protected_normal_exact']
        assert row['all_misclassified_changes_inside_current_target_support']
        assert max_normal_reconstruction_error == 0
        rows.append(row)
        if angle > 0:
            saved[f'sample_{number}_actual_native_normals'] = observed_normals.astype(np.float32)
            saved[f'sample_{number}_body_only_normals'] = neutral.astype(np.float32)
    unchanged = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest
                 for path, digest in INPUTS.items()}
    assert all(unchanged.values())
    report = {
        'schema': 'imaginery.read-only-canonical-normal-support-diagnostic.v051',
        'scope': 'Independent topology, endpoint normal and source body/skin reconstruction against exact observed D PLY normals. No Studio evaluator or renderer called; no historical receipts changed.',
        'implementation_hash': contract['implementation_hash'],
        'historical_qualifier_sha256': INPUTS[str((ATTEMPT / 'qualification-source.py').resolve())],
        'normal_basis_hashes': basis_hashes, 'normal_basis_matches_declared_identity': basis_exact,
        'old_vertex_count': n,
        'old_position_mask_vertices': int(old_position_mask.sum()),
        'normal_support_vertices_per_target': dict(zip(binding['oral_control']['names'], support.sum(1).tolist())),
        'normal_support_union_old_vertices': int(normal_union[:n].sum()),
        'position_mask_vertices_inside_canonical_normal_support': int(misclassified.sum()),
        'canonical_protected_normal_vertices': int(canonical_mask.sum()),
        'native_observed_protected_normal_vertices': int(observed_protected.sum()),
        'unreferenced_source_vertices_without_native_corners': np.flatnonzero(~observed_mask).tolist(),
        'canonical_normal_protection_rule': 'No jaw skin influence and outside the union of canonical target_linear normal support. Position protection remains its original jaw/soft zero mask.',
        'normal_support_rule': 'For each actual displacement target, active vertices incident to a triangle containing any displaced vertex.',
        'samples': rows,
        'conclusion': 'The historical position-only mask mislabeled canonically owned incident-topology normals as protected. Every actual normal change on that mask is inside the current active target support. Canonically protected actual PLY normals equal body-only Float32 normals exactly at every sample.',
        'input_files_unchanged': all(unchanged.values()), 'input_count': len(INPUTS),
        'visual_acceptance': None,
    }
    np.savez_compressed(OUT / 'canonical-support-and-observed-normals.npz', **saved)
    (OUT / 'measurements.json').write_text(json.dumps(report, indent=2) + '\n')
    (OUT / 'input-identities.json').write_text(json.dumps({'files': INPUTS, 'unchanged_after': unchanged}, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'samples'}, indent=2))
    print(json.dumps([{key: value for key, value in row.items() if key != 'changed_wrongly_classified_vertex_ids'}
                      for row in rows], indent=2))


if __name__ == '__main__':
    main()

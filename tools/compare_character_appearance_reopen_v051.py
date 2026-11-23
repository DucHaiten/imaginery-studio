"""Compare actual retained native observations after a portable source reopen.

Input identity and display pixels are evaluated separately from raw floating
point identity. An EXR discrepancy is measured and retained, never relabeled
as an exact match or replaced by a more convenient repeated render.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

import mitsuba as mi
import numpy as np

from imaginery.meshes import active_geometry_parts, effective_material_id


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def shader(material):
    result = copy.deepcopy(material)
    for key in ('id', 'name', 'surface_paint'):
        result.pop(key, None)
    for value in result.get('textures', {}).values():
        if value:
            if not isinstance(value, dict):
                raise ValueError('Observation requires explicit compiled texture sampling')
            identity = sha(value['path'])
            if value.get('sha256', identity) != identity:
                raise ValueError('A compiled texture changed after its native observation')
            value['path'] = 'sha256:' + identity
    return result


def inspect(path):
    path = Path(path)
    record = json.loads(path.read_text())
    job = record['job']; native = job['result']
    if job['status'] != 'completed' or native['status'] != 'completed' or native['finite'] is not True:
        raise ValueError('Portable comparison requires completed finite native observations')
    snapshot_path = Path(native['paths']['snapshot'])
    snapshot = json.loads(snapshot_path.read_text())
    canonical_snapshot = hashlib.sha256(json.dumps(snapshot, sort_keys=True,
        ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    if canonical_snapshot != native['snapshot_sha256']:
        raise ValueError('The consumed native snapshot changed')
    parts = {}
    for entity in snapshot['entities']:
        for part in active_geometry_parts(entity):
            key = (entity['id'], part.get('id'))
            if key in parts:
                raise ValueError('Native part ownership is ambiguous')
            material = snapshot['materials'][effective_material_id(entity, part)]
            identity = sha(part['path'])
            if part.get('artifact_sha256', identity) != identity:
                raise ValueError('The consumed native mesh changed')
            parts[key] = {'ply_sha256': identity, 'shader': shader(material)}
    image_path = Path(record['frame']['image_path'])
    linear_path = Path(native['paths']['linear_exr'])
    if sha(image_path) != record['png_sha256'] or sha(linear_path) != record['exr_sha256']:
        raise ValueError('An observed native image changed')
    linear = np.asarray(mi.Bitmap(str(linear_path))).copy()
    if linear.dtype != np.float32 or not np.isfinite(linear).all() or np.any(linear < 0):
        raise ValueError('Raw comparison requires finite nonnegative Float32 RGB')
    return record, parts, image_path, linear_path, linear


def compare(source_record, portable_record, output):
    output = Path(output)
    if output.exists():
        raise ValueError('Keep the prior comparison and choose a new output')
    first = inspect(source_record); second = inspect(portable_record)
    a, parts_a, png_a, exr_a, pixels_a = first
    b, parts_b, png_b, exr_b, pixels_b = second
    if set(parts_a) != set(parts_b) or pixels_a.shape != pixels_b.shape:
        raise ValueError('Portable observations have different ownership or image dimensions')
    rows = [{'entity_id': key[0], 'part_id': key[1],
             'mesh_bytes_exact': parts_a[key]['ply_sha256'] == parts_b[key]['ply_sha256'],
             'shader_and_texture_bytes_exact': parts_a[key]['shader'] == parts_b[key]['shader']}
            for key in parts_a]
    controls = {key: a[key] == b[key] for key in ('camera', 'settings', 'time_seconds')}
    controls['actual_renderer_threads'] = a['job']['result']['renderer']['thread_count'] == b['job']['result']['renderer']['thread_count']
    changed = np.argwhere(pixels_a != pixels_b)
    difference = np.abs(pixels_a.astype(float) - pixels_b.astype(float))
    ulp = np.abs(pixels_a.view(np.uint32).astype(np.int64) - pixels_b.view(np.uint32).astype(np.int64))
    png_exact = sha(png_a) == sha(png_b)
    input_exact = all(controls.values()) and all(row['mesh_bytes_exact'] and row['shader_and_texture_bytes_exact'] for row in rows)
    result = {'schema': 'imaginery.character-appearance-reopen-consumer.v1',
        'implementation_sha256': sha(__file__),
        'source_record': {'path': str(source_record), 'sha256': sha(source_record)},
        'portable_record': {'path': str(portable_record), 'sha256': sha(portable_record)},
        'portable_native_inputs_exact': input_exact, 'controls': controls, 'parts': rows,
        'png_byte_exact': png_exact, 'exr_file_byte_exact': sha(exr_a) == sha(exr_b),
        'exr_values_exact': bool(np.array_equal(pixels_a, pixels_b)),
        'exr_different_channel_values': len(changed), 'exr_total_channel_values': pixels_a.size,
        'exr_max_absolute_difference': float(difference.max()), 'exr_max_ulp_distance': int(ulp.max()),
        'exr_source_pixels_sha256': hashlib.sha256(pixels_a.tobytes()).hexdigest(),
        'exr_portable_pixels_sha256': hashlib.sha256(pixels_b.tobytes()).hexdigest(),
        'different_values': [{'index': index.tolist(), 'source': float(pixels_a[tuple(index)]),
                              'portable': float(pixels_b[tuple(index)]), 'ulp_distance': int(ulp[tuple(index)])}
                             for index in changed[:128]],
        'exact_raw_exr_gate_passed': bool(np.array_equal(pixels_a, pixels_b)),
        'source_continuation_and_display_match': input_exact and png_exact,
        'scope': 'Exact consumed geometry/material inputs and display image; raw EXR discrepancies reported separately. No tolerance changes, selected rerun or final product acceptance.',
        'product_accepted': False}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False); stream.write('\n')
    if not result['source_continuation_and_display_match']:
        raise AssertionError('Portable native source inputs or display pixels differ')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--portable', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.source, args.portable, args.output)
    print(json.dumps({key: result[key] for key in ('source_continuation_and_display_match',
        'png_byte_exact', 'exr_values_exact', 'exr_different_channel_values', 'exr_max_ulp_distance')}))


if __name__ == '__main__':
    main()

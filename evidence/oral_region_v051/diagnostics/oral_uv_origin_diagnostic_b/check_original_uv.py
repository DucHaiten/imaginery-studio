"""Later checker applied to B's actual retained source PLYs, read-only.

No GLB is asserted here. The original-source UV comparison is invoked directly
to isolate an omitted conversion independently of native/GLB agreement.
"""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np

ROOT = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
ATTEMPT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_b')
PROJECT = ATTEMPT / 'project'
OUT = Path(__file__).resolve().parent
TOOL = ROOT / 'tools/consume_oral_region_v051.py'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    spec = importlib.util.spec_from_file_location('updated_oral_source_checker', TOOL)
    consumer = importlib.util.module_from_spec(spec); spec.loader.exec_module(consumer)
    source_path = ATTEMPT / 'authored-source.json'
    source = json.loads(source_path.read_text())
    actor = source['actors']['face-actor']
    declaration = {'source_convention': 'OBJ bottom-origin V',
                   'retained_convention': 'native bitmap/PLY and glTF top-origin V',
                   'operation': 'v = 1 - source_v', 'source_uv_preserved': True}
    identities = {str(path): sha(path) for path in (source_path, TOOL)}
    rows = []
    for component in actor['oral_region']['components']:
        metadata = component['source']
        obj = PROJECT / metadata['obj']['path']
        image = PROJECT / metadata['texture']['path']
        trace_path = PROJECT / metadata['correspondence']['path']
        ply = PROJECT / component['source_mesh']['path']
        for path in (obj, image, trace_path, ply):
            identities.setdefault(str(path), sha(path))
        _, raw_uv, _, charts, _ = consumer._obj(obj)
        with np.load(trace_path, allow_pickle=False) as archive:
            trace = {key: archive[key].copy() for key in archive.files}
        original_trace_keys = sorted(trace)
        # Derive a complete source trace only in memory so the negative is the
        # retained UV error, not absent new metadata in the historical attempt.
        trace['source_uv'] = raw_uv[trace['source_uv_indices']].copy()
        _, faces, _, retained_uv = consumer.face._native_arrays({'path': str(ply.relative_to(PROJECT)),
                                                               'sha256': sha(ply)}, PROJECT)
        native = {'uv': retained_uv, 'faces': faces}
        consistent_export_arrays = copy.deepcopy(native)
        current = consumer._original_corner_uvs(consistent_export_arrays, raw_uv, charts,
                                                trace['source_face_indices'], trace, declaration)
        converted = trace['source_uv'].copy(); converted[:, 1] = 1 - converted[:, 1]
        alternative = {'uv': converted.astype(np.float32), 'faces': faces}
        corrected = consumer._original_corner_uvs(alternative, raw_uv, charts,
                                                  trace['source_face_indices'], trace, declaration)
        assert np.array_equal(native['uv'][faces], consistent_export_arrays['uv'][faces])
        assert not current['passed'] and not current['corner_uv_exact']
        assert current['source_uv_trace_exact'] and current['uv_conversion_declared']
        assert corrected['passed']
        rows.append({'part_id': component['part_id'], 'role': component['role'],
                     'original_trace_keys': original_trace_keys,
                     'actual_source_obj_sha256': sha(obj), 'actual_retained_ply_sha256': sha(ply),
                     'unchanged_original_texture_sha256': sha(image),
                     'identical_native_and_export_uv_arrays': True,
                     'actual_b_unconverted_source_correspondence': current,
                     'in_memory_v_conversion_source_correspondence': corrected})
    report = {'scope': 'Later independent source-UV checker, directly invoked on B actual retained source PLY arrays. No GLB export or new rendering is asserted.',
              'original_attempt': str(ATTEMPT), 'current_checker_sha256': sha(TOOL),
              'diagnostic_only_fields': 'Original OBJ UV values and conversion declaration are supplied in memory to isolate the coordinate defect from historical missing metadata. B files are never edited.',
              'parts': rows, 'input_identities': identities,
              'all_inspected_inputs_unchanged': all(sha(Path(path)) == digest for path, digest in identities.items())}
    (OUT / 'later-source-correspondence-check.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'parts': rows, 'current_checker_sha256': sha(TOOL)}, indent=2))


if __name__ == '__main__':
    main()

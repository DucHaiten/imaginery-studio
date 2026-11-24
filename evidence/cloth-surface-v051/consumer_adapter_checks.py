"""Exercise the room reader adapter against retained output and invalid inputs."""
from pathlib import Path
import copy
import json
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
import qualify_cloth_surface_v051 as q


def main():
    output = ROOT / 'evidence/cloth-surface-v051/attempt_d'
    result_path = Path(__file__).with_name('consumer-adapter-checks.json')
    assert not result_path.exists()
    source = q.load(output / 'final-source.json')
    before = copy.deepcopy(source)
    immutable = [output / name for name in ['contract.json', 'final-source.json',
        'independent-glb.json', 'embedded-materials.json', 'project/project.json',
        'qualify_cloth_surface_v051.executed.py']]
    hashes = {str(path): q.file_sha256(path) for path in immutable}
    material = q.load(output / 'embedded-materials.json')
    export = q.load(output / 'export-glb-result.json')
    glb, projection = q.room_glb_comparison(source, output / 'project', export['path'], material)
    assert glb['passed'] and len(glb['parts']) == 37 and len(projection['kind_changes']) == 6
    rejected = []
    for label in ['stale_params', 'wrong_source_identity', 'unsupported_kind',
                  'inactive_parts', 'wrong_part_owner', 'external_ply']:
        malformed = copy.deepcopy(source)
        wall = next(e for e in malformed['entities'] if e['id'] == 'room-wall-front')
        if label == 'stale_params':
            wall['params']['width'] += .25
        elif label == 'wrong_source_identity':
            wall['geometry']['source']['id'] = 'unrelated-wall'
        elif label == 'unsupported_kind':
            wall['kind'] = 'box'
        elif label == 'inactive_parts':
            wall['geometry']['render_parts'] = False
        elif label == 'wrong_part_owner':
            wall['geometry']['parts'][0]['source_entity_id'] = 'unrelated-wall'
        else:
            outside = next((ROOT / 'evidence/cloth-surface-v051/p1-current/attempt_a/project/geometry').rglob('*.ply'))
            wall['geometry']['parts'][0]['path'] = str(outside)
        preserved = copy.deepcopy(malformed)
        try:
            q.room_reader_projection(malformed, output / 'project')
        except (AssertionError, ValueError) as exc:
            assert malformed == preserved
            rejected.append({'case': label, 'error_type': type(exc).__name__,
                             'detail': str(exc), 'source_unchanged': True})
        else:
            raise AssertionError('Unsafe projection accepted: ' + label)
    try:
        q.assert_basis(output)
    except ValueError:
        earlier_phase_rebind_rejected = True
    else:
        raise AssertionError('Changed harness accepted without a phase-bound continuation')
    try:
        q.assert_basis(output, phase='reopen')
    except FileNotFoundError:
        missing_continuation_rejected = True
    else:
        raise AssertionError('Changed harness accepted without explicit continuation record')
    assert source == before
    assert hashes == {str(path): q.file_sha256(path) for path in immutable}
    report = {'schema': 'imaginery.cloth-consumer-adapter-checks.v1',
        'implementation_hash': q.implementation_hash(), 'harness': q.record(q.__file__),
        'checker': q.record(__file__), 'source': q.record(output / 'final-source.json'),
        'glb': q.record(export['path']), 'material_proof': q.record(output / 'embedded-materials.json'),
        'results': {'actual_full_room_glb_passes': glb['passed'],
            'all_37_parts_pass': len(glb['parts']) == 37 and all(p['passed'] for p in glb['parts']),
            'six_semantic_kinds_retained': len(projection['kind_changes']) == 6,
            'six_invalid_inputs_rejected_without_source_mutation': len(rejected) == 6,
            'earlier_phase_rebind_rejected': earlier_phase_rebind_rejected,
            'missing_continuation_rejected': missing_continuation_rejected,
            'source_and_existing_evidence_unchanged': True},
        'counts': glb['counts'], 'rejections': rejected,
        'scope': 'Read-only actual GLB adapter and refusal cases. Portable export/reopen is executed separately by the explicitly pinned consumer continuation.'}
    q.retain(result_path, report)
    print(json.dumps({'path': str(result_path), 'results': report['results'], 'counts': glb['counts']}))


if __name__ == '__main__':
    main()

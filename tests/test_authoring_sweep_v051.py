"""The door's full angular path is checked, including unsampled narrow hazards."""
import copy
import math

import pytest

from imaginery.authoring_relations import evaluate_relations, validate_relations
from imaginery.store import empty_project


def box(identity, position, size, **extra):
    return {'id': identity, 'kind': 'box', 'position': list(position), 'rotation': [0, 0, 0],
            'scale': [1, 1, 1], 'visible': True, 'parent': None,
            'params': {'size': list(size)}, 'material': 'default', 'tags': [], **extra}


def scene(obstacle=(3, 3, 1), obstacle_size=(.3, .3, 1)):
    s = empty_project('Door sweep')
    s['entities'] = [box('leaf', (.5, 0, 1), (1, .02, 2)),
                     box('obstacle', obstacle, obstacle_size)]
    return s


def relation(**motion):
    return {'id': 'door-space', 'kind': 'swept_clearance',
            'a': {'entity_id': 'leaf'}, 'b': {'entity_id': 'obstacle'}, 'min_m': .005,
            'motion': {'axis_world': [0, 0, 1], 'pivot_local': [-.5, 0, 0],
                       'from_degrees': 0, 'to_degrees': 90, 'max_step_degrees': 30,
                       'max_samples': 256, **motion}}


def test_far_obstacle_has_proven_coverage_of_entire_interval_and_cached_dependencies(tmp_path):
    source = scene(); untouched = copy.deepcopy(source)
    report = evaluate_relations(source, tmp_path, [relation()])
    assert report['status'] == 'pass'
    evidence = report['checks'][0]['measurement']
    covered = sorted(x['interval_degrees'] for x in evidence['covered_intervals'])
    assert covered[0][0] == 0 and covered[-1][1] == 90
    assert all(a[1] == b[0] for a, b in zip(covered, covered[1:]))
    assert evidence['minimum_proven_clearance_m'] >= .005
    assert not evidence['unresolved_intervals']
    assert source == untouched
    source['camera']['position'] = [8, -6, 4]
    reused = evaluate_relations(source, tmp_path, [relation()], report)
    assert reused['reused_count'] == 1 and reused['status'] == 'pass'
    source['entities'][1]['position'] = [.5, .5, 1]
    blocked = evaluate_relations(source, tmp_path, [relation()], reused)
    assert blocked['status'] == 'fail' and blocked['reused_count'] == 0
    assert blocked['checks'][0]['measurement']['collision_witness']


def test_narrow_obstacle_between_regular_poses_never_passes_by_sparse_sampling(tmp_path):
    # The requested coarse midpoint samples are 15, 45 and 75 degrees.
    # A thin pole at 22 degrees lies between them and between the endpoints.
    angle = math.radians(22)
    source = scene((.8 * math.cos(angle), .8 * math.sin(angle), 1), (.004, .004, .4))
    result = evaluate_relations(source, tmp_path, [relation()])
    assert result['status'] == 'fail'
    witness = result['checks'][0]['measurement']['collision_witness']
    assert 19 < witness['angle_degrees'] < 25
    assert witness['measurement']['gap_interval_m'][1] < .005


def test_exhausted_budget_reports_unknown_and_never_reuses_it_as_pass(tmp_path):
    source = scene()
    result = evaluate_relations(source, tmp_path, [relation(max_samples=1)])
    assert result['status'] == 'unknown'
    assert result['checks'][0]['measurement']['unresolved_intervals']
    assert result['checks'][0]['measurement']['minimum_proven_clearance_m'] is None
    retried = evaluate_relations(source, tmp_path, [relation(max_samples=1)], result)
    assert retried['measured_count'] == 1 and retried['reused_count'] == 0


def test_local_hinge_tracks_parent_translation_without_mutating_source(tmp_path):
    source = scene((10.5, 20.5, 1), (.3, .3, 1))
    source['entities'].append(box('mount', (10, 20, 0), (.1, .1, .1)))
    source['entities'][0]['parent'] = 'mount'
    before = copy.deepcopy(source)
    report = evaluate_relations(source, tmp_path, [relation()])
    assert report['status'] == 'fail'
    assert report['checks'][0]['measurement']['pivot_world_m'] == pytest.approx([10, 20, 1])
    assert source == before


def test_future_relations_are_deferred_only_for_explicitly_owned_missing_entities(tmp_path):
    source = empty_project('Planned')
    rule = relation()
    normalized = validate_relations([rule], source, future_entity_ids=['leaf', 'obstacle'])
    planned = evaluate_relations(source, tmp_path, normalized, defer_missing_owned=['leaf', 'obstacle'])
    assert planned['status'] == 'deferred'
    assert planned['checks'][0]['missing_entity_ids'] == ['leaf', 'obstacle']
    assert evaluate_relations(source, tmp_path, normalized)['status'] == 'fail'
    assert evaluate_relations(source, tmp_path, normalized, defer_missing_owned=['leaf'])['status'] == 'fail'
    with pytest.raises(ValueError):
        validate_relations([rule], source, future_entity_ids=['leaf'])


def test_missing_part_on_existing_entity_is_not_deferred(tmp_path):
    rule = relation(); rule['a']['part_id'] = 'absent'
    with pytest.raises(ValueError):
        validate_relations([rule], scene(), future_entity_ids=['leaf', 'obstacle'])
    result = evaluate_relations(scene(), tmp_path, [rule], defer_missing_owned=['leaf', 'obstacle'])
    assert result['status'] == 'fail'


def test_existing_missing_part_is_rejected_even_while_the_other_endpoint_is_future(tmp_path):
    source = scene(); source['entities'] = source['entities'][1:]
    rule = relation(); rule['b']['part_id'] = 'absent'
    result = evaluate_relations(source, tmp_path, [rule], defer_missing_owned=['leaf'])
    assert result['status'] == 'fail'
    assert result['checks'][0]['reason'] == 'selected_geometry_missing'


def test_unrelated_invalid_opening_does_not_block_a_scoped_relation(tmp_path):
    source = scene()
    source['entities'].append(box('unrelated', (30, 0, 0), (1, 1, 1),
        params={'opening_binding': {'wall_id': 'missing-wall', 'opening_id': 'missing-opening'}}))
    result = evaluate_relations(source, tmp_path, [relation()])
    assert result['status'] == 'pass'


@pytest.mark.parametrize('step', [.000000001, float.fromhex('0x0.0000000000001p-1022')])
def test_extreme_angular_precision_returns_unknown_without_unbounded_partition(tmp_path, monkeypatch, step):
    import imaginery.authoring_sweep as sweep
    def no_unbounded_partition(*args, **kwargs):
        raise AssertionError('A partition beyond the query budget must not be allocated')
    monkeypatch.setattr(sweep.np, 'linspace', no_unbounded_partition)
    result = evaluate_relations(scene(), tmp_path, [relation(max_step_degrees=step, max_samples=1)])
    assert result['status'] == 'unknown'
    evidence = result['checks'][0]['measurement']
    assert evidence['sample_count'] == 0
    assert evidence['unresolved_intervals'] == [{'interval_degrees': [0, 90],
        'reason': 'initial_partition_exceeds_sweep_query_budget'}]


@pytest.mark.parametrize('motion', [
    {'axis_world': [0, 0, 0]}, {'pivot_local': [0, float('nan'), 0]},
    {'from_degrees': True}, {'to_degrees': 361}, {'max_step_degrees': 0},
    {'max_step_degrees': 31}, {'max_samples': 0}, {'max_samples': True},
    {'max_samples': 4097}, {'unrecognized': 3},
])
def test_invalid_motion_contract_is_rejected_before_measurement(motion):
    with pytest.raises(ValueError):
        validate_relations([relation(**motion)], scene())

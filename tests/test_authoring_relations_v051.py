"""Declared relations use real native geometry, exact selectors and dependencies."""
import copy
import hashlib
import json

import numpy as np
import pytest

from imaginery.authoring_relations import evaluate_relations, validate_relations
from imaginery.meshes import primitive_mesh_arrays, write_ply
from imaginery.store import empty_project


def box(identity, position=(0, 0, 0), size=(1, 1, 1), **extra):
    return {'id': identity, 'kind': 'box', 'position': list(position), 'rotation': [0, 0, 0],
            'scale': [1, 1, 1], 'visible': True, 'parent': None, 'params': {'size': list(size)},
            'material': 'default', 'tags': [], **extra}


def scene(*entities):
    source = empty_project('Measured authoring relations'); source['entities'] = list(entities)
    return source


def clearance(a='a', b='b', minimum=.1, identity='space'):
    return {'id': identity, 'kind': 'clearance', 'a': {'entity_id': a},
            'b': {'entity_id': b}, 'min_m': minimum}


def gap(a='a', b='b', maximum=.1):
    return {'id': 'contact', 'kind': 'surface_gap', 'a': {'entity_id': a},
            'b': {'entity_id': b}, 'max_m': maximum}


def test_separated_overlap_and_full_containment_have_distinct_native_evidence(tmp_path):
    source = scene(box('a'), box('b', (2, 0, 0)))
    first = evaluate_relations(source, tmp_path, [clearance()])
    assert first['status'] == 'pass'
    assert first['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(1.)
    source['entities'][1]['position'] = [.75, 0, 0]
    overlap = evaluate_relations(source, tmp_path, [clearance()], first)
    assert overlap['status'] == 'fail'
    assert overlap['checks'][0]['measurement']['surfaces_intersect']
    assert overlap['checks'][0]['violation_margin_m'] > .09
    source['entities'][0]['params']['size'] = [4, 4, 4]
    source['entities'][1]['position'] = [0, 0, 0]
    contained = evaluate_relations(source, tmp_path, [clearance()], overlap)
    assert contained['status'] == 'fail'
    measurement = contained['checks'][0]['measurement']
    assert measurement['minimum_gap_m'] == pytest.approx(1.5)
    assert not measurement['surfaces_intersect'] and measurement['b_component_inside_a']
    assert contained['checks'][0]['reason'] == 'closed_solids_overlap'
    json.dumps(contained, allow_nan=False)


def test_parent_rotation_scale_and_visibility_are_measured_not_skipped(tmp_path):
    source = scene(box('parent', (4, 0, 0), rotation=[0, 0, 90], scale=[2, 1, 1]),
                   box('a', (1, 0, 0), parent='parent', visible=False, tags=['no_collision']),
                   box('b', (4, 4, 0)))
    result = evaluate_relations(source, tmp_path, [clearance()])
    assert result['status'] == 'pass'
    assert result['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(.5)
    source['entities'][0]['position'] = [4, 1, 0]
    changed = evaluate_relations(source, tmp_path, [clearance()], result)
    assert changed['status'] == 'fail' and changed['reused_count'] == 0


def test_exact_entity_and_part_selectors_do_not_match_other_duplicate_part_names(tmp_path):
    v, f, n, uv = primitive_mesh_arrays('box', {})
    write_ply(tmp_path/'unit.ply', v, f, n, uv)
    write_ply(tmp_path/'right.ply', v + [2, 0, 0], f, n, uv)
    write_ply(tmp_path/'left.ply', v + [-2, 0, 0], f, n, uv)
    a = box('a', kind='mesh', params={}, geometry={'render_parts': True, 'parts': [
        {'id': 'common', 'path': 'unit.ply'}, {'id': 'right', 'path': 'right.ply'}]})
    b = box('b', kind='mesh', params={}, geometry={'render_parts': True, 'parts': [
        {'id': 'common', 'path': 'left.ply'}]})
    source = scene(a, b)
    rule = {**clearance(), 'a': {'entity_id': 'a', 'part_id': 'common'},
            'b': {'entity_id': 'b', 'part_id': 'common'}}
    result = evaluate_relations(source, tmp_path, [rule])
    assert result['status'] == 'pass'
    assert result['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(1.)
    cross = {**clearance('a', 'a'), 'a': {'entity_id': 'a', 'part_id': 'common'},
             'b': {'entity_id': 'a', 'part_id': 'right'}}
    assert evaluate_relations(source, tmp_path, [cross])['status'] == 'pass'
    write_ply(tmp_path/'right.ply', v + [.75, 0, 0], f, n, uv)
    assert evaluate_relations(source, tmp_path, [cross])['status'] == 'fail'


def test_surface_gap_measures_contact_without_asserting_nonpenetration(tmp_path):
    source = scene(box('a'), box('b', (1.05, 0, 0)))
    result = evaluate_relations(source, tmp_path, [gap(maximum=.06)])
    assert result['status'] == 'pass'
    assert result['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(.05, abs=.000001)
    assert 'penetration is not constrained' in result['checks'][0]['scope']
    source['entities'][1]['position'] = [1.2, 0, 0]
    assert evaluate_relations(source, tmp_path, [gap(maximum=.06)])['status'] == 'fail'
    source['entities'][1]['position'] = [.5, 0, 0]
    intersection = evaluate_relations(source, tmp_path, [gap(maximum=0)])
    assert intersection['status'] == 'pass'
    assert intersection['checks'][0]['measurement']['solid_overlap']


def test_open_mesh_is_unknown_for_solid_clearance_but_usable_for_surface_gap(tmp_path):
    source = scene(box('a', kind='rectangle', params={'size': [1, 1]}),
                   box('b', (0, 0, .2), kind='rectangle', params={'size': [1, 1]}))
    report = evaluate_relations(source, tmp_path, [clearance(), gap(maximum=.3)])
    assert report['status'] == 'unknown'
    assert report['checks'][0]['reason'] == 'clearance_requires_closed_orientable_surfaces'
    assert report['checks'][1]['status'] == 'pass'


def test_unrelated_camera_material_and_geometry_changes_reuse_only_unaffected_checks(tmp_path):
    source = scene(box('a'), box('b', (2, 0, 0)), box('c', (8, 0, 0)), box('unrelated', (50, 0, 0)))
    rules = [clearance(), clearance('b', 'c', identity='second')]
    initial = evaluate_relations(source, tmp_path, rules)
    source['camera']['position'] = [9, -9, 9]
    source['materials']['default']['roughness'] = .1
    source['entities'][3]['position'] = [60, 0, 0]
    reused = evaluate_relations(source, tmp_path, rules, initial)
    assert reused['reused_count'] == 2 and reused['measured_count'] == 0
    source['entities'][0]['position'] = [.2, 0, 0]
    changed = evaluate_relations(source, tmp_path, rules, reused)
    assert changed['reused_count'] == 1 and changed['measured_count'] == 1
    assert not changed['checks'][0]['reused'] and changed['checks'][1]['reused']
    # Visibility changes invalidate the record, but an explicit hidden object
    # remains a measured constraint target rather than silently disappearing.
    source['entities'][0]['visible'] = False
    hidden = evaluate_relations(source, tmp_path, rules, changed)
    assert not hidden['checks'][0]['reused'] and hidden['checks'][0]['status'] == 'pass'


def test_file_bytes_and_declared_identity_are_checked_even_when_path_is_unchanged(tmp_path):
    v, f, n, uv = primitive_mesh_arrays('box', {})
    write_ply(tmp_path/'a.ply', v, f, n, uv)
    source = scene(box('a', kind='mesh', params={}, geometry={'path': 'a.ply'}), box('b', (2, 0, 0)))
    initial = evaluate_relations(source, tmp_path, [clearance()])
    write_ply(tmp_path/'a.ply', v + [1.5, 0, 0], f, n, uv)
    changed = evaluate_relations(source, tmp_path, [clearance()], initial)
    assert changed['status'] == 'fail' and changed['reused_count'] == 0
    source['entities'][0]['geometry']['artifact_sha256'] = '0' * 64
    invalid = evaluate_relations(source, tmp_path, [clearance()], changed)
    assert invalid['status'] == 'unknown' and invalid['reused_count'] == 0


def test_authoritative_source_mesh_is_measured_instead_of_stale_compiled_asset(tmp_path):
    v, f, n, uv = primitive_mesh_arrays('box', {})
    write_ply(tmp_path/'old.ply', v, f, n, uv)
    authored = {'vertices': (v + [1.5, 0, 0]).tolist(), 'faces': f.tolist()}
    source = scene(box('a', kind='mesh', params={'source_mesh': authored}, geometry={'path': 'old.ply'}),
                   box('b', (2, 0, 0)))
    report = evaluate_relations(source, tmp_path, [clearance()])
    assert report['status'] == 'fail'
    assert report['checks'][0]['coverage']['a'][0]['scope'] == 'authoritative_source_mesh'


@pytest.mark.parametrize('change', [
    {'min_m': float('nan')}, {'min_m': True}, {'min_m': 0}, {'min_m': -1},
    {'kind': 'magic_clearance'}, {'unexpected': True},
    {'a': {'entity_id': 'a', 'part_id': None}}, {'b': {'entity_id': 'a'}},
])
def test_malformed_or_ambiguous_relation_is_rejected(tmp_path, change):
    source = scene(box('a'), box('b', (2, 0, 0)))
    with pytest.raises(ValueError):
        validate_relations([{**clearance(), **change}], source)


def test_rule_ids_missing_endpoints_and_invalidated_coverage(tmp_path):
    source = scene(box('a'), box('b', (2, 0, 0)))
    with pytest.raises(ValueError, match='unique'):
        validate_relations([clearance(), clearance()], source)
    with pytest.raises(ValueError):
        validate_relations([clearance('a', 'absent')], source)
    first = evaluate_relations(source, tmp_path, [clearance()])
    source['entities'].pop()
    absent = evaluate_relations(source, tmp_path, [clearance()], first)
    assert absent['status'] == 'fail' and absent['checks'][0]['reason'] == 'selected_geometry_missing'
    source['entities'].append(box('b', (2, 0, 0), kind='curves'))
    unknown = evaluate_relations(source, tmp_path, [clearance()], first)
    assert unknown['status'] == 'unknown'


def test_dynamic_or_uncompiled_shape_is_unknown_and_empty_rules_do_not_scan_scene(tmp_path):
    source = scene(box('a'), box('b', (2, 0, 0)))
    source['entities'][0]['params']['geometry_operations'] = [{'op': 'anything'}]
    assert evaluate_relations(source, tmp_path, [clearance()])['status'] == 'unknown'
    source['entities'][0]['params'].pop('geometry_operations')
    source['timeline']['evaluate'] = True
    assert evaluate_relations(source, tmp_path, [clearance()])['status'] == 'unknown'
    assert evaluate_relations(source, tmp_path, [])['status'] == 'pass'


def test_bounds_near_float32_measurement_precision_are_not_false_passes(tmp_path):
    source = scene(box('a'), box('b', (2.00000001, 0, 0)))
    report = evaluate_relations(source, tmp_path, [clearance(minimum=1.000000005)])
    assert report['status'] == 'unknown'
    measured = report['checks'][0]['measurement']
    assert measured['gap_interval_m'][0] < 1.000000005 < measured['gap_interval_m'][1]


def test_closed_disconnected_component_containment_checks_every_component(tmp_path):
    v, f, *_ = primitive_mesh_arrays('box', {})
    vertices = np.concatenate([v + [8, 0, 0], v])
    faces = np.concatenate([f, f + len(v)])
    write_ply(tmp_path/'split.ply', vertices, faces)
    source = scene(box('a', kind='mesh', params={}, geometry={'path': 'split.ply'}), box('b', size=(4, 4, 4)))
    report = evaluate_relations(source, tmp_path, [clearance()])
    assert report['status'] == 'fail'
    assert report['checks'][0]['measurement']['a_component_inside_b']


def test_curved_primitive_tessellation_has_a_declared_bound_instead_of_false_precision(tmp_path):
    source = scene(box('a', kind='cylinder', params={'radius': .5, 'length': 1}),
                   box('b', (2, 0, 0), kind='cylinder', params={'radius': .5, 'length': 1}))
    report = evaluate_relations(source, tmp_path, [clearance(minimum=.9)])
    assert report['status'] == 'pass'
    measured = report['checks'][0]['measurement']
    assert measured['analytic_surface_bound_m'] > 0
    assert measured['gap_interval_m'][0] < 1 < measured['gap_interval_m'][1]
    exact_threshold = evaluate_relations(source, tmp_path, [clearance(minimum=1)])
    assert exact_threshold['status'] == 'unknown'


def test_opening_bound_pane_uses_resolved_shape_and_world_position_without_source_mutation(tmp_path):
    wall = box('wall', (3, 0, 0))
    wall['params']['openings'] = [{'id': 'door', 'width': 1, 'height': 1, 'x': 0, 'z': -.5}]
    pane = box('a', (0, 0, 0))
    pane['params']['opening_binding'] = {
        'wall_id': 'wall', 'opening_id': 'door', 'role': 'glass_pane', 'offset_y': 0,
    }
    source = scene(pane, box('b', (3, 0, 0)), wall)
    original = copy.deepcopy(source)
    # The authored boxes are 2 m apart. Native opening evaluation moves and
    # resizes the pane inside B; its nearest surface is 5 mm from B's side.
    overlap = evaluate_relations(source, tmp_path, [clearance()])
    assert source == original
    assert overlap['status'] == 'fail'
    measured = overlap['checks'][0]['measurement']
    assert measured['minimum_gap_m'] == pytest.approx(.005, abs=.000001)
    assert measured['a_component_inside_b']
    # Changing only the host opening moves the rendered pane and must invalidate
    # the prior measurement even though the pane's own source fields are equal.
    source['entities'][2]['params']['openings'][0]['x'] = 2
    separated = evaluate_relations(source, tmp_path, [clearance()], overlap)
    assert separated['status'] == 'pass' and separated['reused_count'] == 0
    assert separated['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(1.005, abs=.000001)


def test_opening_bound_ancestor_transforms_are_resolved_before_child_measurement(tmp_path):
    wall = box('wall', (4, 0, 0))
    wall['params']['openings'] = [{'id': 'opening', 'width': 1, 'height': 1, 'x': 0, 'z': -.5}]
    mount = box('mount')
    mount['params']['opening_binding'] = {
        'wall_id': 'wall', 'opening_id': 'opening', 'role': 'glass_pane', 'offset_y': 0,
    }
    source = scene(box('a', parent='mount'), box('b', (4, 0, 0)), mount, wall)
    original = copy.deepcopy(source)
    report = evaluate_relations(source, tmp_path, [clearance()])
    assert source == original
    assert report['status'] == 'fail'
    assert report['checks'][0]['measurement']['surfaces_intersect']
    source['entities'][3]['position'] = [6, 0, 0]
    moved = evaluate_relations(source, tmp_path, [clearance()], report)
    assert moved['status'] == 'pass' and moved['reused_count'] == 0
    assert moved['checks'][0]['measurement']['minimum_gap_m'] == pytest.approx(1)


def test_invalid_opening_binding_cannot_reuse_a_previous_pass(tmp_path):
    source = scene(box('a'), box('b', (2, 0, 0)))
    previous = evaluate_relations(source, tmp_path, [clearance()])
    assert previous['status'] == 'pass'
    source['entities'][0]['params']['opening_binding'] = {
        'wall_id': 'missing', 'opening_id': 'door', 'role': 'glass_pane',
    }
    report = evaluate_relations(source, tmp_path, [clearance()], previous)
    assert report['status'] == 'unknown' and report['reused_count'] == 0
    assert 'Opening binding could not be evaluated' in report['checks'][0]['message']
    assert evaluate_relations(source, tmp_path, [])['status'] == 'pass'


def test_native_parent_transform_rounding_cannot_false_pass_clearance(tmp_path):
    from imaginery.geometry_v050 import contact_measurement
    from imaginery.renderer import _transform

    parent = box('parent', (999999.97, 0, 0))
    a = box('a', (-.03, 0, 0), parent='parent')
    b = box('b', (1000001, 0, 0))
    source = scene(parent, a, b)
    # Float64 source composition puts A 62.5 mm from B after vertex casting.
    # The native parent's Float32 translation rounds first, and the native
    # composed child translation rounds again, leaving the actual boxes touching.
    matrix_a = np.asarray((_transform(parent) @ _transform(a)).matrix, dtype=float)
    matrix_b = np.asarray(_transform(b).matrix, dtype=float)
    vertices, faces, *_ = primitive_mesh_arrays('box', {})
    av = vertices @ matrix_a[:3, :3].T + matrix_a[:3, 3]
    bv = vertices @ matrix_b[:3, :3].T + matrix_b[:3, 3]
    native = contact_measurement(av, faces, bv, faces)
    assert native['minimum_gap_m'] == 0 and native['surfaces_intersect']
    report = evaluate_relations(source, tmp_path, [clearance(minimum=.04)])
    assert report['status'] == 'unknown'
    measured = report['checks'][0]['measurement']
    assert measured['native_transform_bound_m'] > .05
    assert measured['gap_interval_m'][0] <= native['minimum_gap_m'] <= measured['gap_interval_m'][1]
    json.dumps(report, allow_nan=False)


def test_unavailable_native_transform_never_reuses_a_previous_measurement(tmp_path, monkeypatch):
    import imaginery.renderer as renderer

    source = scene(box('a'), box('b', (2, 0, 0)))
    previous = evaluate_relations(source, tmp_path, [clearance()])
    assert previous['status'] == 'pass'

    def unavailable(entity):
        raise renderer.RendererError('native transform provider unavailable')

    monkeypatch.setattr(renderer, '_transform', unavailable)
    report = evaluate_relations(source, tmp_path, [clearance()], previous)
    assert report['status'] == 'unknown' and report['reused_count'] == 0
    assert 'native transform provider unavailable' in report['checks'][0]['message']

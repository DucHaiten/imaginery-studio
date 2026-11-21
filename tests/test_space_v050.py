import copy
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from imaginery.space_tools import solve_rooms, infer_floorplan, dispatch_space, measure_connectivity
from imaginery.store import empty_project, ProjectStore, RevisionConflict
from imaginery.snapshot import prepare_snapshot


def service(tmp_path):
    store = ProjectStore(tmp_path, empty_project('spaces')); store.save(); return SimpleNamespace(store=store)


def programme():
    return [{'id': 'hall', 'size': [3, 4]}, {'id': 'work', 'size': [3, 4]}, {'id': 'bed', 'size': [3, 4]}]


def plan_image(path, *, doorway=True):
    image = Image.new('L', (240, 140), 255); draw = ImageDraw.Draw(image)
    draw.rectangle([20, 20, 220, 120], outline=0, width=5)
    draw.line([120, 20, 120, 120], fill=0, width=5)
    if doorway:
        draw.rectangle([115, 60, 125, 80], fill=255)
    draw.rectangle([15, 60, 25, 80], fill=255)
    image.save(path)


def test_layout_solves_middle_adjacency_and_rejects_impossible_allocation():
    solved = solve_rooms(programme(), bounds=[0, 0, 9, 4], adjacency=[['hall', 'work'], ['work', 'bed']])
    assert solved['status'] == 'solved' and solved['area_m2'] == 36
    by_id = {r['id']: r for r in solved['rooms']}
    assert by_id['work']['rect'] == [3, 0, 3, 4]
    impossible = solve_rooms(programme(), bounds=[0, 0, 5, 4])
    assert impossible['status'] == 'unsolved'
    fixed_bad = solve_rooms(programme(), bounds=[0, 0, 9, 4], fixed={'hall': [0, 0, 3, 4], 'work': [0, 0, 3, 4]})
    assert fixed_bad['status'] == 'unsolved'


def test_generated_layout_has_native_holes_and_blocking_geometry_invalidates_route(tmp_path):
    svc = service(tmp_path)
    result = dispatch_space(svc, 'space.generate', {'layout_id': 'home', 'programme': programme(), 'bounds': [0, 0, 9, 4],
        'adjacency': [['hall', 'work'], ['work', 'bed']]})
    assert result['committed'] and result['layout']['connectivity']['reachable_room_count'] == 3
    layout = result['layout']; internal = next(p for p in layout['portals'] if p['room_b'])
    source = svc.store.snapshot(); wall = next(e for e in source['entities'] if e['id'] == internal['wall_entity_id'])
    assert wall['params']['openings']
    wall['params']['openings'] = []
    actual = measure_connectivity(prepare_snapshot(source, tmp_path), layout, tmp_path)
    assert actual['status'] == 'fail'
    blocked = next(c for c in actual['portal_checks'] if c['portal_id'] == internal['id'])
    assert blocked['status'] == 'blocked' and blocked['hits']


def test_spatial_edit_is_atomic_and_preserves_unchanged_entity_ids(tmp_path):
    svc = service(tmp_path)
    result = dispatch_space(svc, 'space.generate', {'layout_id': 'home', 'programme': programme(), 'bounds': [0, 0, 9, 4]})
    portal = result['layout']['portals'][0]; revision = result['revision']; before = svc.store.snapshot()
    narrow = dispatch_space(svc, 'space.edit', {'layout_id': 'home', 'portals': {portal['id']: {'width_m': .2}}})
    assert not narrow['committed'] and svc.store.snapshot() == before
    changed = dispatch_space(svc, 'space.edit', {'layout_id': 'home', 'portals': {portal['id']: {'width_m': 1.1}}})
    assert changed['committed'] and set(changed['layout']['entity_ids']) == set(result['layout']['entity_ids'])
    with pytest.raises(RevisionConflict):
        dispatch_space(svc, 'space.edit', {'layout_id': 'home', 'expected_revision': revision})
    svc.store.undo(); assert svc.store.source['spaces']['home']['portals'][0]['width_m'] == portal['width_m']


def test_raw_plan_pixels_produce_editable_rooms_observed_openings_and_native_reachability(tmp_path):
    path = tmp_path / 'plan.png'; plan_image(path)
    inferred = infer_floorplan(path, meters_per_pixel=.05)
    assert len(inferred['rooms']) == 2 and len(inferred['observed_portals']) == 2
    assert inferred['provenance']['mode'] == 'raw_floorplan_inference'
    svc = service(tmp_path)
    result = dispatch_space(svc, 'space.from_floorplan', {'layout_id': 'observed', 'image': str(path), 'meters_per_pixel': .05})
    assert result['committed'] and result['layout']['connectivity']['reachable_room_count'] == 2
    assert all(p['provenance']['kind'] == 'observed_wall_gap' for p in result['layout']['portals'])
    source = svc.store.snapshot(); assert all(r['floor_entity_id'] for r in source['spaces']['observed']['rooms'])
    with pytest.raises(ValueError, match='metric scale'):
        infer_floorplan(path)


def test_observed_closed_divider_does_not_invent_door_to_make_graph_pass(tmp_path):
    path = tmp_path / 'closed.png'; plan_image(path, doorway=False); svc = service(tmp_path)
    result = dispatch_space(svc, 'space.from_floorplan', {'image': str(path), 'meters_per_pixel': .05})
    assert not result['committed'] and result['connectivity']['reachable_room_count'] == 1
    assert len(result['candidate']['portals']) == 1
    assert svc.store.source['revision'] == 0


def test_site_reserves_real_street_ramp_and_upper_floor_interfaces(tmp_path):
    svc = service(tmp_path)
    buildings = [{'id': 'office', 'size': [6, 4], 'floor_count': 2,
                  'programme': [{'id': 'one', 'size': [3, 4]}, {'id': 'two', 'size': [3, 4]}]},
                 {'id': 'annex', 'size': [3, 4], 'programme': [{'id': 'one', 'size': [3, 4]}]}]
    made = dispatch_space(svc, 'space.generate', {'layout_id': 'site', 'buildings': buildings})
    layout = made['layout']; assert made['committed'] and layout['connectivity']['reachable_room_count'] == 5
    assert len(layout['hierarchy']['buildings']) == 2 and len(layout['hierarchy']['floors']) == 3
    upper = next(p for p in layout['portals'] if p.get('vertical_access'))
    assert upper['vertical_access']['rise_m'] == pytest.approx(3.1)
    assert upper['vertical_access']['run_m'] == pytest.approx(15.5)
    before = svc.store.snapshot(); untouched = {e['id']: e for e in before['entities'] if ':annex:' in e['id']}
    moved = dispatch_space(svc, 'space.edit', {'layout_id': 'site', 'portals': {upper['id']: {'along': upper['along'] + .05}}})
    assert moved['committed']
    assert {e['id']: e for e in svc.store.source['entities'] if ':annex:' in e['id']} == untouched
    source = svc.store.snapshot(); ramp = next(e for e in source['entities'] if e['id'] == upper['vertical_access']['ramp_entity_id']); ramp['visible'] = False
    broken = measure_connectivity(prepare_snapshot(source, tmp_path), moved['layout'], tmp_path)
    assert broken['status'] == 'fail'
    assert any(c['unsupported_samples'] for c in broken['portal_checks'])
    revision = svc.store.source['revision']
    with pytest.raises(ValueError, match='parent reserve'):
        dispatch_space(svc, 'space.edit', {'layout_id': 'site', 'site_bounds': [0, 0, 10, 10]})
    assert svc.store.source['revision'] == revision

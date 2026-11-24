"""Closed cloth owns distinct material charts through its ordinary producer.

These tests exercise source transactions, retained geometry and actual compiled
material consumers. They do not fabricate authoring reviews or accept images;
the qualification runner records the separate native/export/reopen reviews.
"""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.authoring_geometry import _read, apply_mesh_edits
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.meshes import active_geometry_parts, effective_material_id, topology_report
from imaginery.provenance import file_sha256, freeze_source, verify_retained
from imaginery.room_authoring import build_plan, execute_chunk
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project
from imaginery.surface_domain import SurfaceDomainError, read_surface_domain
from imaginery.surface_paint import stroke_mask


ENTITY = 'room-curtain'
PART = 'curtain'


def entity(source, identity=ENTITY):
    return next(row for row in source['entities'] if row['id'] == identity)


def part(source):
    return next(row for row in active_geometry_parts(entity(source)) if row['id'] == PART)


def domain(source, root):
    return read_surface_domain(root, part(source)['surface_domain'],
                               entity_id=ENTITY, part_id=PART, mesh_ref=part(source))


def edit(service, state, action, **changes):
    return service.call('authoring.edit', {'session_id': state['session_id'],
        'expected_checkpoint': state['checkpoint_id'], 'base_revision': state['base_revision'],
        'action_id': action, **changes})


def bind(service, state, action='bind-cloth'):
    return edit(service, state, action, surface_domains=[{
        'entity_id': ENTITY, 'part_id': PART,
        'expected_mesh_sha256': part(service.store.snapshot())['artifact_sha256'],
        'uv_units': 'metres', 'metre_scale': [1, 1]}])


def stroke_request(source, root, stroke):
    return {'entity_id': ENTITY, 'part_id': PART, 'domain_id': domain(source, root)['domain_id'],
            'expected_domain_sha256': part(source)['surface_domain']['sha256'],
            'op': 'add', 'stroke': stroke}


def ready_room(root, args=None):
    source = empty_project('Closed cloth material continuation')
    source['entities'].append({'id': 'untouched', 'kind': 'box', 'name': 'Unrelated source',
        'visible': True, 'position': [9, 0, .5], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
        'parent': None, 'material': 'default', 'params': {'size': [.2, .3, .4]},
        'geometry': {}, 'tags': ['retain-verbatim']})
    plan = build_plan(args or {}, source)
    for chunk in plan['chunks'][:2]:
        source = execute_chunk(chunk, source, root)['source']
    return source, plan


@pytest.fixture
def owned_cloth(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    root = tmp_path / 'project'
    source, plan = ready_room(root)
    service = StudioService(ProjectStore.create(root, source=source))
    state = service.call('authoring.create', {'producer': 'manual',
        'owned_entity_ids': [ENTITY], 'editable_material_ids': ['room-material-cloth'],
        'protected_fields': ['/entities/untouched'],
        'base_revision': service.store.source['revision'], 'action_id': 'cloth-session'})
    try:
        yield root, service, state, plan
    finally:
        service.manager.close()


def compiled_cloth(source, root):
    snapshot = prepare_snapshot(source, root)
    target = entity(snapshot)
    geometry = active_geometry_parts(target)[0]
    material = snapshot['materials'][effective_material_id(target, geometry)]
    hashes = {key: file_sha256(Path(root) / value['path'])
              for key, value in material.get('textures', {}).items() if value}
    return _read(geometry, root), material, hashes


def signed_uv_areas(uv, faces):
    a, b, c = np.asarray(uv, dtype=np.float64)[np.asarray(faces)].transpose(1, 0, 2)
    ab, ac = b - a, c - a
    return (ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]) / 2


def interpolate_grid(values, old=(12, 16), new=(48, 64)):
    """Independent tensor-product oracle for one regular cloth surface."""
    nu, nv = old; du, dv = new
    grid = np.asarray(values, dtype=np.float64).reshape(nv + 1, nu + 1, -1)
    result = np.empty((dv + 1, du + 1, grid.shape[-1]), dtype=np.float32)
    for j in range(dv + 1):
        y = j * nv / dv; j0 = min(int(y), nv - 1); v = y - j0
        for i in range(du + 1):
            x = i * nu / du; i0 = min(int(x), nu - 1); u = x - i0
            result[j, i] = ((1 - v) * ((1 - u) * grid[j0, i0] + u * grid[j0, i0 + 1])
                            + v * ((1 - u) * grid[j0 + 1, i0] + u * grid[j0 + 1, i0 + 1]))
    return result.reshape(-1, grid.shape[-1])


def example_strokes(source, root):
    cloth = entity(source)['params']['room_authoring']['cloth']
    width, height = cloth['width_m'], cloth['height_m']
    return [
        {'stroke_id': 'front-red', 'uv_path_m': [[width * .43, height * .52], [width * .57, height * .52]],
         'radius_m': .14, 'base_color': [.82, .045, .018]},
        {'stroke_id': 'back-roughness', 'uv_path_m': [[width * 1.5 + .05, height * .5]],
         'radius_m': .18, 'roughness': .12},
        {'stroke_id': 'top-edge-blue',
         'uv_path_m': [[width * .5 + width / 144, height + .05 + cloth['thickness_m'] / 2]],
         'radius_m': .008, 'base_color': [.025, .06, .85]},
    ]


def test_owned_binding_has_six_disjoint_metric_charts_and_closed_thickness(owned_cloth):
    root, service, state, _ = owned_cloth
    before = service.store.snapshot()
    state = bind(service, state)
    source = service.store.snapshot()
    mesh = _read(part(source), root)
    doc = domain(source, root)
    assert doc['source_uv_units'] == 'metres' and doc['metre_scale'] == [1., 1.]
    assert len(doc['chart_ids']) == 6
    assert len(set(doc['face_chart_ids'])) == 6
    assert np.all(np.abs(signed_uv_areas(doc['uv_m'], mesh['faces'])) > 0)
    assert topology_report(mesh['vertices'], mesh['faces'])['closed']
    count = len(mesh['vertices']) // 2
    assert np.array_equal(mesh['vertices'][:count, [0, 2]], mesh['vertices'][count:, [0, 2]])
    assert np.allclose(mesh['vertices'][:count, 1] - mesh['vertices'][count:, 1], .003, atol=.00000002)
    charts = []
    for chart in range(6):
        selected = mesh['faces'][np.asarray(doc['face_chart_ids']) == chart]
        coordinates = np.asarray(doc['uv_m'])[np.unique(selected)]
        charts.append((coordinates.min(axis=0), coordinates.max(axis=0)))
    for i, (low, high) in enumerate(charts):
        for other_low, other_high in charts[i + 1:]:
            assert np.any(np.minimum(high, other_high) - np.maximum(low, other_low) <= 0)
    assert part(source)['artifact_sha256'] == part(before)['artifact_sha256']
    assert source['materials'] == before['materials']
    assert all(entity(source, row['id']) == row for row in before['entities'] if row['id'] != ENTITY)
    assert state['surface_measurements'][0]['geometry_unchanged']


def test_owned_paint_geometry_and_presentation_uv_survive_detail_and_replay(owned_cloth):
    root, service, state, plan = owned_cloth
    initial = service.store.snapshot(); mesh = _read(part(initial), root)
    center = 8 * 13 + 6; count = len(mesh['vertices']) // 2
    # A pre-binding UV edit belongs to the metric source. A later presentation
    # edit is deliberately different, so copying final mesh UV cannot pass.
    uv = mesh['uv'][center] + [.006, -.004]
    state = edit(service, state, 'authored-domain-shape', uv_edits=[{
        'entity_id': ENTITY, 'part_id': PART, 'vertex_indices': [center], 'uv': [uv.tolist()]}])
    state = bind(service, state)
    bound = service.store.snapshot(); original_domain = domain(bound, root)
    strokes = example_strokes(bound, root)
    state = edit(service, state, 'three-owned-strokes',
                 surface_strokes=[stroke_request(bound, root, stroke) for stroke in strokes])
    state = edit(service, state, 'paired-shape-edit', geometry_edits=[{
        'entity_id': ENTITY, 'part_id': PART, 'vertex_indices': [center, count + center],
        'displacement_m': [.012, .006, -.003]}])
    current = service.store.snapshot(); mesh = _read(part(current), root)
    state = edit(service, state, 'independent-presentation-uv', uv_edits=[{
        'entity_id': ENTITY, 'part_id': PART, 'vertex_indices': [center],
        'uv': [(mesh['uv'][center] + [.017, .009]).tolist()]}])
    coarse = service.store.snapshot(); coarse_before = copy.deepcopy(coarse)
    coarse_mesh = _read(part(coarse), root)
    _, _, before_maps = compiled_cloth(coarse, root)
    result = execute_chunk(plan['chunks'][2], coarse, root)
    final = result['source']; fine_mesh = _read(part(final), root); fine_domain = domain(final, root)
    meta = entity(final)['params']['room_authoring']
    mapping = meta['refinement']['coarse_to_fine']
    assert coarse == coarse_before and service.store.snapshot() == coarse_before
    assert np.array_equal(fine_mesh['vertices'][mapping], coarse_mesh['vertices'])
    assert np.array_equal(fine_mesh['uv'][mapping], coarse_mesh['uv'])
    assert np.array_equal(np.asarray(fine_domain['uv_m'])[mapping], original_domain['uv_m'])
    assert fine_domain['domain_id'] == original_domain['domain_id']
    assert fine_domain['chart_ids'] == original_domain['chart_ids']
    assert fine_domain['generation'] == original_domain['generation'] + 1
    assert fine_domain['root'] == part(bound)['surface_domain']
    assert entity(final)['params']['surface_paint'] == entity(coarse)['params']['surface_paint']
    coarse_grid_count, fine_grid_count = 13 * 17, 49 * 65
    fine_half = len(fine_mesh['vertices']) // 2
    for old_start, new_start in [(0, 0), (count, fine_half)]:
        section = slice(old_start, old_start + coarse_grid_count)
        target = slice(new_start, new_start + fine_grid_count)
        assert np.array_equal(np.asarray(fine_domain['uv_m'])[target],
                              interpolate_grid(np.asarray(original_domain['uv_m'])[section]))
        assert np.array_equal(fine_mesh['uv'][target], interpolate_grid(coarse_mesh['uv'][section]))
    assert not np.array_equal(fine_mesh['uv'], fine_domain['uv_m'])
    consumer, _, final_maps = compiled_cloth(final, root)
    assert final_maps == before_maps
    assert np.array_equal(consumer['uv'], fine_domain['uv_m'])
    assert np.array_equal(consumer['vertices'], fine_mesh['vertices'])
    assert np.array_equal(consumer['faces'], fine_mesh['faces'])
    assert topology_report(fine_mesh['vertices'], fine_mesh['faces'])['closed']
    assert result['measurements']['curtain_refinement']['preserved_samples_max_error_m'] == 0
    assert final['materials'] == coarse['materials']
    assert all(entity(final, row['id']) == row for row in coarse['entities'] if row['id'] != ENTITY)
    repeated = execute_chunk(plan['chunks'][2], final, root)['source']
    assert repeated == final
    # A newer domain generation invalidates an earlier stroke envelope even
    # though its stable domain and part identities have intentionally survived.
    stale = stroke_request(bound, root, {'stroke_id': 'stale', 'uv_path_m': [[.3, .3]],
                                       'radius_m': .03, 'roughness': .5})
    with pytest.raises(ValueError, match='stale|different'):
        apply_surface_strokes(final, root, [stale])
    assert final == repeated


def test_front_back_and_edge_strokes_sample_independent_material_regions(owned_cloth):
    root, service, state, plan = owned_cloth
    state = bind(service, state)
    source = service.store.snapshot(); strokes = example_strokes(source, root)
    state = edit(service, state, 'paint-separate-charts',
                 surface_strokes=[stroke_request(source, root, stroke) for stroke in strokes])
    source = service.store.snapshot(); original = copy.deepcopy(source)
    final = execute_chunk(plan['chunks'][2], source, root)['source']
    mesh = _read(part(final), root); doc = domain(final, root)
    face_uv = np.asarray(doc['uv_m'], dtype=np.float64)[mesh['faces']].mean(axis=1)
    chart = np.asarray(doc['face_chart_ids'])
    hit_charts = []
    for stroke in strokes:
        mask = stroke_mask(stroke, face_uv[:, 0], face_uv[:, 1])
        hits = np.flatnonzero(mask > 0)
        assert len(hits) > 0
        assert len(set(chart[hits])) == 1
        hit_charts.append(int(chart[hits[0]]))
    assert len(set(hit_charts)) == 3
    _, material, _ = compiled_cloth(final, root)
    # Decode the actual retained textures and sample the source mapping. These
    # assertions would fail if paint were merely recorded without compilation.
    for stroke, channel in [(strokes[0], 'base_color'), (strokes[1], 'roughness'),
                            (strokes[2], 'base_color')]:
        spec = material['textures'][channel]
        import mitsuba as mi
        values = np.asarray(mi.Bitmap(str(root / spec['path'])))
        if values.dtype.kind in 'ui':
            values = values / np.iinfo(values.dtype).max
        u, v = np.asarray(stroke['uv_path_m']).mean(axis=0) * spec['uv_scale'] + spec['uv_offset']
        x = min(values.shape[1] - 1, max(0, int(u * values.shape[1])))
        y = min(values.shape[0] - 1, max(0, int(v * values.shape[0])))
        pixel = values[y, x]
        if stroke['stroke_id'] == 'front-red':
            assert pixel[0] > pixel[1] * 2 and pixel[0] > pixel[2] * 2
        elif stroke['stroke_id'] == 'top-edge-blue':
            assert pixel[2] > pixel[0] * 2 and pixel[2] > pixel[1] * 2
        else:
            assert float(np.asarray(pixel).reshape(-1)[0]) < .25
    assert source == original


def test_cloth_domain_and_paint_recompile_after_content_closure_relocation(owned_cloth, tmp_path):
    root, service, state, plan = owned_cloth
    state = bind(service, state)
    source = service.store.snapshot()
    state = edit(service, state, 'paint-before-relocation',
                 surface_strokes=[stroke_request(source, root, example_strokes(source, root)[0])])
    final = execute_chunk(plan['chunks'][2], service.store.snapshot(), root)['source']
    expected_mesh, _, expected_maps = compiled_cloth(final, root)
    original_domain = domain(final, root)
    capture = freeze_source(final, root, tmp_path / 'relocated-content')
    assert verify_retained(capture['manifest_path']) == capture['basis']
    relocated = capture['source']; relocated_root = Path(capture['manifest_path']).parent
    moved_domain = domain(relocated, relocated_root)
    actual_mesh, _, actual_maps = compiled_cloth(relocated, relocated_root)
    for key in ('vertices', 'faces', 'normals', 'uv'):
        assert np.array_equal(actual_mesh[key], expected_mesh[key])
    for key in ('uv_m', 'domain_id', 'chart_ids', 'face_chart_ids', 'generation'):
        assert moved_domain[key] == original_domain[key]
    assert actual_maps == expected_maps
    assert entity(relocated)['params']['surface_paint'] == entity(final)['params']['surface_paint']


@pytest.mark.parametrize('mutation', ['wrong-domain-sha', 'changed-domain-bytes', 'wrong-topology'])
def test_invalid_bound_cloth_rejected_without_changing_producer_source(owned_cloth, mutation):
    root, service, state, plan = owned_cloth
    state = bind(service, state); source = service.store.snapshot()
    if mutation == 'wrong-domain-sha':
        part(source)['surface_domain']['sha256'] = '0' * 64
    elif mutation == 'changed-domain-bytes':
        path = root / part(source)['surface_domain']['path']
        path.write_bytes(path.read_bytes() + b' ')
    else:
        from imaginery.authoring_uv import apply_uv_atlas
        source = apply_uv_atlas(source, root, [{'entity_id': ENTITY, 'part_id': PART,
            'expected_mesh_sha256': part(source)['artifact_sha256'], 'padding': .02}])['source']
    before = copy.deepcopy(source)
    with pytest.raises(ValueError):
        execute_chunk(plan['chunks'][2], source, root)
    assert source == before


def test_split_seam_edit_is_rejected_by_closed_cloth_refinement(owned_cloth):
    root, service, state, plan = owned_cloth
    state = bind(service, state)
    source = service.store.snapshot()
    changed = apply_mesh_edits(source, root, [{'entity_id': ENTITY, 'part_id': PART,
        'vertex_indices': [0], 'displacement_m': [.001, .002, 0]}])['source']
    before = copy.deepcopy(changed)
    assert not topology_report(_read(part(changed), root)['vertices'], _read(part(changed), root)['faces'])['closed']
    with pytest.raises(ValueError):
        execute_chunk(plan['chunks'][2], changed, root)
    assert changed == before


@pytest.mark.parametrize('field', ['uv_m', 'chart_ids', 'face_chart_ids', 'generation', 'coarse_to_fine'])
def test_rehashed_cloth_witness_forgery_cannot_be_consumed(owned_cloth, field):
    root, service, state, plan = owned_cloth
    state = bind(service, state)
    final = execute_chunk(plan['chunks'][2], service.store.snapshot(), root)['source']
    doc = domain(final, root)
    if field == 'uv_m':
        doc[field][17][0] += .001
    elif field == 'chart_ids':
        doc[field][0] += '-forged'
    elif field == 'face_chart_ids':
        doc[field][0] = (doc[field][0] + 1) % 6
    elif field == 'generation':
        doc[field] = float(doc[field])
    else:
        doc['mapping']['coarse_to_fine'][0] = 1
    path = root / ('forged-' + field + '.json')
    path.write_text(json.dumps(doc))
    reference = {'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'immutable': True}
    before = {p.name for p in (root / 'geometry/surface_domains').iterdir()}
    with pytest.raises(SurfaceDomainError):
        read_surface_domain(root, reference, entity_id=ENTITY, part_id=PART, mesh_ref=part(final))
    assert {p.name for p in (root / 'geometry/surface_domains').iterdir()} == before


@pytest.mark.parametrize('changed_module', [
    'surface_domain.py', 'authoring_surface_paint.py', 'surface_paint.py',
])
def test_room_checkpoint_rejects_changed_cloth_helper_before_source_write(tmp_path, monkeypatch, changed_module):
    from imaginery import procedural_progress

    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        service.call('entity.add', {'id': 'unrelated', 'kind': 'box', 'position': [9, 0, .5]})
        state = service.call('authoring.create', {'producer': 'procedural',
            'producer_args': {'recipe': 'room'}, 'protected_fields': ['/entities/unrelated'],
            'base_revision': service.store.source['revision'], 'action_id': 'retain-room-checkpoint'})
        before = service.store.snapshot()
        geometry_files = {str(path.relative_to(service.store.project_dir)): file_sha256(path)
                          for path in (service.store.project_dir / 'geometry').rglob('*') if path.is_file()}
        checkpoint = state['checkpoint_id']
        producer_checkpoint = state['producer']['checkpoint_id']
        real_hash = procedural_progress.file_sha256
        # Model replacement of one helper's bytes without changing any source
        # file or the recipe/coordinator bodies. The ordinary service operation
        # must reject that new implementation before publishing its blockout.
        monkeypatch.setattr(procedural_progress, 'file_sha256',
            lambda path: '0' * 64 if Path(path).name == changed_module else real_hash(path))
        blocked = service.call('authoring.advance', {
            'session_id': state['session_id'], 'expected_checkpoint': checkpoint,
            'base_revision': state['base_revision'], 'action_id': 'reject-changed-helper'})
        assert blocked['status'] == 'stage_failed'
        assert blocked['stage_error']['message'] == 'Procedural implementation changed since this checkpoint'
        assert blocked['checkpoint_id'] == checkpoint
        assert blocked['producer']['checkpoint_id'] == producer_checkpoint
        assert service.store.snapshot() == before
        assert {str(path.relative_to(service.store.project_dir)): file_sha256(path)
                for path in (service.store.project_dir / 'geometry').rglob('*') if path.is_file()} == geometry_files

        # Restoring the admitted implementation permits this exact checkpoint
        # to continue; rejection must not consume it or damage unrelated data.
        monkeypatch.setattr(procedural_progress, 'file_sha256', real_hash)
        resumed = service.call('authoring.advance', {
            'session_id': state['session_id'], 'expected_checkpoint': checkpoint,
            'base_revision': state['base_revision'], 'action_id': 'resume-original-helper'})
        assert resumed['stage'] == 'room:blockout'
        assert resumed['spatial_report']['status'] == 'pass'
        assert entity(service.store.snapshot(), 'unrelated') == entity(before, 'unrelated')
    finally:
        service.manager.close()

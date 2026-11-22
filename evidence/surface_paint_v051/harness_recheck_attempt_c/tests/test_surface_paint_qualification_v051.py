"""Independent authored-map and exported-material checks for the paint harness."""
import copy
import importlib.util
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.assets import export_glb
from imaginery.authoring_surface_domain import apply_surface_domains
from imaginery.authoring_surface_paint import apply_surface_strokes
from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, empty_project


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'qualify_surface_paint_v051.py'
spec = importlib.util.spec_from_file_location('surface_paint_qualification', SCRIPT)
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


def painted_fixture(root):
    root.mkdir()
    size = 128
    y, x = np.mgrid[:size, :size]
    base = np.stack((150 + x // 3, 180 - y // 4, 100 + (x + y) // 8), axis=-1).astype('uint8')
    roughness = (60 + (x + y) % 45).astype('uint8')
    normal = np.full((size, size, 3), [128, 128, 255], dtype='uint8')
    maps = {}
    for name, pixels in [('base_color', base), ('roughness', roughness), ('normal', normal)]:
        path = root / (name + '.png')
        Image.fromarray(pixels).save(path)
        maps[name] = {'path': path.name, 'sha256': file_sha256(path),
                      'uv_scale': [6.25, 6.25], 'uv_offset': [.5, .5],
                      'color_space': 'sRGB' if name == 'base_color' else 'linear',
                      'wrap': 'clamp', 'filter': 'bilinear'}
    vertices = [[-.08, -.08, .03], [.08, -.08, .03], [.08, .08, .03], [-.08, .08, .03]]
    write_ply(root / 'dial.ply', vertices, [[0, 1, 2], [0, 2, 3]], [[0, 0, 1]] * 4,
              [[v[0], v[1]] for v in vertices])
    geometry = {'path': 'dial.ply', 'id': 'face', 'format': 'ply', 'artifact_sha256': file_sha256(root / 'dial.ply')}
    source = empty_project('Material consumer test fixture')
    source['materials'][harness.MATERIAL] = {'id': harness.MATERIAL, 'type': 'principled',
        'name': 'Authored map fixture', 'base_color': [.7, .7, .7], 'roughness': .4,
        'metallic': 0, 'textures': maps, 'fields': {}, 'native': {}}
    source['entities'] = [{'id': harness.DIAL, 'kind': 'mesh', 'name': 'Fixture dial',
        'geometry': geometry, 'material': harness.MATERIAL, 'params': {},
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1]}]
    source = apply_surface_domains(source, root, [{'entity_id': harness.DIAL, 'part_id': 'face',
        'expected_mesh_sha256': geometry['artifact_sha256'], 'uv_units': 'metres', 'metre_scale': [1, 1]}])['source']
    domain = harness.domain.read_domain(source, root)
    request = harness.stroke_request(source, 'add', harness.STROKE)
    request['domain_id'] = domain['domain_id']
    return apply_surface_strokes(source, root, [request])['source']


def test_independent_polyline_equation_resolves_endpoints_segments_and_support():
    stroke = {'uv_path_m': [[0, 0], [.01, 0], [.01, .01]], 'radius_m': .002,
              'opacity': .8, 'falloff': 'smoothstep'}
    points = [[0, 0], [.005, 0], [.01, .005], [.005, .001], [.005, .003]]
    assert np.allclose(harness.stroke_weight(points, stroke), [.8, .8, .8, .4, 0])


def test_compiled_material_proof_uses_authored_maps_and_rejects_wrong_strokes(tmp_path):
    root = tmp_path / 'project'
    source = painted_fixture(root)
    original = copy.deepcopy(source)
    snapshot = prepare_snapshot(source, root)
    proof = harness.verify_compiled_material(source, snapshot, root)
    assert proof['passed'], proof
    assert proof['channels']['base_color']['affected_texels'] > 0
    assert proof['channels']['base_color']['unaffected_texels'] > proof['channels']['base_color']['affected_texels']
    assert source == original
    wrong = copy.deepcopy(source)
    wrong['entities'][0]['params']['surface_paint']['parts'][0]['strokes'][0]['base_color'] = [.9, .9, .9]
    incorrect = harness.verify_compiled_material(wrong, snapshot, root)
    assert not incorrect['passed']
    assert not incorrect['checks']['base_color_authored_stroke_equation']
    assert incorrect['checks']['roughness_authored_stroke_equation']
    moved = copy.deepcopy(snapshot)
    material = moved['materials'][moved['entities'][0]['material']]
    material['textures']['base_color']['uv_offset'] = [.52, .5]
    incorrect = harness.verify_compiled_material(source, moved, root)
    assert not incorrect['passed'] and not incorrect['checks']['base_color_transform']


def test_glb_embedded_material_verifier_reads_real_texture_transform_and_authored_equation(tmp_path):
    from pygltflib import GLTF2
    root = tmp_path / 'project'
    source = painted_fixture(root)
    snapshot = prepare_snapshot(source, root)
    target = tmp_path / 'painted.glb'
    export_glb(snapshot, root, target)
    geometry = harness.consumer.compare_glb(snapshot, root, target)
    assert geometry['passed'], geometry
    proof = harness.verify_glb_material(source, snapshot, root, target)
    assert proof['passed'], proof
    assert proof['channels']['base_color']['sample_maximum_error'] < .009
    assert proof['checks']['retained_normal_texels']
    gltf = GLTF2().load(str(target))
    material_id = snapshot['entities'][0]['material']
    material = next(row for row in gltf.materials if (row.extras or {}).get('imaginery_material_id') == material_id)
    material.pbrMetallicRoughness.baseColorTexture.extensions['KHR_texture_transform']['offset'] = [.51, .5]
    invalid = tmp_path / 'moved.glb'
    gltf.save_binary(str(invalid))
    rejected = harness.verify_glb_material(source, snapshot, root, invalid)
    assert not rejected['passed']
    assert not rejected['checks']['base_color_transform']
    assert rejected['checks']['roughness_transform']


def candidate_export(tmp_path, monkeypatch):
    """Exercise the actual dependency-freezing export boundary."""
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    root = tmp_path / 'project';source = painted_fixture(root)
    other = copy.deepcopy(source['entities'][0])
    other.update(id='unselected-case', params={})
    other['geometry'].pop('surface_domain');other['geometry']['id'] = 'case'
    source['entities'].append(other)
    snapshot = prepare_snapshot(source, root)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        result = service.call('export.glb', {'path': str(tmp_path / 'candidate.glb'), 'candidate_only': True})
        assert service.store.snapshot() == source
    finally:
        service.manager.close()
    return root, source, snapshot, Path(result['path'])


def test_public_candidate_export_resolves_owner_despite_frozen_derived_cache_id(tmp_path, monkeypatch):
    root, source, snapshot, target = candidate_export(tmp_path, monkeypatch)
    before = copy.deepcopy(snapshot)
    strict = harness.consumer.compare_glb(snapshot, root, target)
    assert not strict['passed']
    compared = harness.compare_painted_glb(source, snapshot, root, target)
    assert compared['geometry']['passed'], compared
    assert compared['projection']['unselected_aliases'] == []
    assert compared['projection']['owner'] == {'entity_id': harness.DIAL, 'part_id': 'face'}
    assert compared['projection']['changed_pointer'] == '/entities/' + harness.DIAL + '/material'
    assert compared['projection']['expected_source_unchanged'] and snapshot == before
    proof = harness.verify_glb_material(source, snapshot, root, target)
    assert proof['passed'], proof
    assignment = proof['assignment']
    assert assignment['source_entity_id'] == harness.DIAL and assignment['source_part_id'] == 'face'
    assert assignment['exported_material_id'] != assignment['local_compiled_material_id']
    assert assignment['source_material_id'] == harness.MATERIAL
    assert len(assignment['unselected']) == 1 and assignment['unselected'][0]['passed']
    assert proof['checks']['dial_material_isolated'] and proof['checks']['unselected_material_assignments_exact']
    assert proof['checks']['base_color_independent_texels'] and proof['checks']['roughness_independent_texels']


@pytest.mark.parametrize('mutation', [
    'unpainted_assignment', 'wrong_part_assignment', 'spillover_assignment', 'wrong_part_binding', 'duplicate_binding',
])
def test_public_glb_checker_rejects_wrong_material_owners_and_duplicate_bindings(tmp_path, monkeypatch, mutation):
    from pygltflib import GLTF2
    root, source, snapshot, target = candidate_export(tmp_path, monkeypatch)
    gltf = GLTF2().load(str(target))
    primitives = [primitive for mesh in gltf.meshes for primitive in mesh.primitives]
    dial = next(row for row in primitives if row.extras['source_entity_id'] == harness.DIAL)
    other = next(row for row in primitives if row.extras['source_entity_id'] == 'unselected-case')
    if mutation == 'unpainted_assignment':
        dial.material = other.material
    elif mutation == 'wrong_part_assignment':
        dial.material, other.material = other.material, dial.material
    elif mutation == 'spillover_assignment':
        other.material = dial.material
    elif mutation == 'wrong_part_binding':
        dial.extras['source_part_id'] = 'case'
    else:
        gltf.meshes[0].primitives.append(copy.deepcopy(dial))
    invalid = tmp_path / (mutation + '.glb');gltf.save_binary(str(invalid))
    if mutation in ('wrong_part_binding', 'duplicate_binding'):
        with pytest.raises(ValueError, match='exactly one primitive.*owner'):
            harness.verify_glb_material(source, snapshot, root, invalid)
        with pytest.raises(ValueError, match='exactly one primitive.*owner'):
            harness.compare_painted_glb(source, snapshot, root, invalid)
        return
    proof = harness.verify_glb_material(source, snapshot, root, invalid)
    assert not proof['passed']
    before = copy.deepcopy(snapshot)
    with pytest.raises(ValueError, match='no geometry ID projection'):
        harness.compare_painted_glb(source, snapshot, root, invalid)
    assert snapshot == before
    if mutation == 'spillover_assignment':
        assert not proof['checks']['dial_material_isolated']
        assert not proof['checks']['unselected_material_assignments_exact']
        assert proof['checks']['base_color_independent_texels'] and proof['checks']['roughness_independent_texels']
    else:
        assert not proof['checks']['dial_material_is_derived']
        assert not proof['checks']['base_color_independent_texels']
        if mutation == 'wrong_part_assignment':
            assert not proof['checks']['unselected_material_assignments_exact']


@pytest.mark.parametrize('mutation,failed_check', [
    ('nearest', 'base_color_sampler'),
    ('repeat', 'base_color_sampler'),
    ('texcoord', 'base_color_coordinate_set'),
    ('transform_texcoord', 'base_color_coordinate_set'),
    ('undeclared_transform', 'base_color_transform_extension_declared'),
    ('normal_scale', 'retained_normal_scale'),
])
def test_correct_embedded_pixels_cannot_hide_wrong_glb_sampling(tmp_path, mutation, failed_check):
    from pygltflib import GLTF2
    root = tmp_path / 'project'
    source = painted_fixture(root)
    snapshot = prepare_snapshot(source, root)
    target = tmp_path / 'painted.glb'
    export_glb(snapshot, root, target)
    gltf = GLTF2().load(str(target))
    material_id = snapshot['entities'][0]['material']
    material = next(row for row in gltf.materials if (row.extras or {}).get('imaginery_material_id') == material_id)
    info = material.pbrMetallicRoughness.baseColorTexture
    sampler = gltf.samplers[gltf.textures[info.index].sampler]
    if mutation == 'nearest':
        sampler.magFilter = 9728
        sampler.minFilter = 9984
    elif mutation == 'repeat':
        sampler.wrapS = 10497
    elif mutation == 'texcoord':
        info.texCoord = 1
    elif mutation == 'transform_texcoord':
        info.extensions['KHR_texture_transform']['texCoord'] = 1
    elif mutation == 'undeclared_transform':
        gltf.extensionsUsed.remove('KHR_texture_transform')
    else:
        material.normalTexture.scale = 0
    gltf.save_binary(str(target))
    proof = harness.verify_glb_material(source, snapshot, root, target)
    assert not proof['passed'] and not proof['checks'][failed_check]
    assert proof['checks']['base_color_independent_texels']
    assert proof['checks']['roughness_independent_texels']


def test_compiled_isolation_detects_spillover_with_unchanged_authored_source(tmp_path):
    root = tmp_path / 'project'
    source = painted_fixture(root)
    other = copy.deepcopy(source['entities'][0])
    other['id'] = 'unselected-case'
    other['params'] = {}
    del other['geometry']['surface_domain']
    source['entities'].append(other)
    unpainted = copy.deepcopy(source)
    del unpainted['entities'][0]['params']['surface_paint']
    before = prepare_snapshot(unpainted, root)
    after = prepare_snapshot(source, root)
    proof = harness.compiled_isolation(before, after)
    assert proof['passed'] and proof['unselected_entity_count'] == 1
    spillover = copy.deepcopy(after)
    spillover['entities'][1]['material'] = spillover['entities'][0]['material']
    proof = harness.compiled_isolation(before, spillover)
    assert not proof['passed'] and not proof['checks']['other_compiled_entities_exact']
    changed_material = copy.deepcopy(after)
    changed_material['materials'][harness.MATERIAL]['roughness'] = .93
    proof = harness.compiled_isolation(before, changed_material)
    assert not proof['passed'] and not proof['checks']['existing_compiled_materials_exact']


def test_compiled_material_sampling_cannot_change_with_correct_texture_bytes(tmp_path):
    root = tmp_path / 'project'
    source = painted_fixture(root)
    snapshot = prepare_snapshot(source, root)
    material = snapshot['materials'][snapshot['entities'][0]['material']]
    material['textures']['base_color']['filter'] = 'nearest'
    proof = harness.verify_compiled_material(source, snapshot, root)
    assert not proof['passed'] and not proof['checks']['base_color_sampling']
    assert proof['checks']['base_color_authored_stroke_equation']


def test_compiled_isolation_compares_frozen_dependency_bytes_instead_of_job_paths(tmp_path):
    from imaginery.provenance import freeze_source
    root = tmp_path / 'project'
    source = painted_fixture(root)
    other = copy.deepcopy(source['entities'][0])
    other['id'] = 'unselected-case'
    other['params'] = {}
    del other['geometry']['surface_domain']
    source['entities'].append(other)
    unpainted = copy.deepcopy(source)
    del unpainted['entities'][0]['params']['surface_paint']
    before = prepare_snapshot(unpainted, root)
    after = prepare_snapshot(source, root)
    frozen_before = freeze_source(before, root, tmp_path / 'native-job-a')['source']
    frozen_after = freeze_source(after, root, tmp_path / 'native-job-b')['source']
    assert not harness.compiled_isolation(frozen_before, frozen_after)['passed']
    assert harness.compiled_isolation(frozen_before, frozen_after, root)['passed']
    changed = Path(frozen_after['entities'][1]['geometry']['path'])
    changed.write_bytes(changed.read_bytes() + b'\nchanged geometry bytes\n')
    rejected = harness.compiled_isolation(frozen_before, frozen_after, root)
    assert not rejected['passed'] and not rejected['checks']['other_compiled_entities_exact']


def test_compiled_dependency_projection_never_hides_material_assignment_changes(tmp_path):
    (tmp_path / 'material-a').write_bytes(b'identical bytes')
    (tmp_path / 'material-b').write_bytes(b'identical bytes')
    before = {'entities': [{'id': 'unselected', 'material': 'material-a'}],
              'materials': {'material-a': {'id': 'material-a'}, 'material-b': {'id': 'material-b'}}}
    after = copy.deepcopy(before)
    after['entities'][0]['material'] = 'material-b'
    rejected = harness.compiled_isolation(before, after, tmp_path)
    assert not rejected['passed'] and not rejected['checks']['other_compiled_entities_exact']


def test_portable_worker_refuses_wrong_implementation_before_opening_project(tmp_path, monkeypatch):
    request = tmp_path / 'request.json'
    harness.retain(request, {'project': str(tmp_path / 'absent'), 'output': str(tmp_path / 'output'),
                             'implementation_hash': 'expected'})
    monkeypatch.setattr(harness, 'implementation_hash', lambda: 'changed')
    with pytest.raises(ValueError, match='implementation differs'):
        harness.portable_worker(request)
    assert not (tmp_path / 'output').exists()


def test_seed_receipt_mismatch_fails_before_creating_qualification_output(tmp_path, monkeypatch):
    seed = tmp_path / 'seed.zip'
    seed.write_bytes(b'not the retained compass')
    receipt = tmp_path / 'receipt.json'
    harness.retain(receipt, {'path': str(seed), 'sha256': '0' * 64})
    monkeypatch.setattr(harness, 'implementation_hash', lambda: 'frozen')
    out = tmp_path / 'evidence'
    with pytest.raises(ValueError, match='receipt'):
        harness.start(out, receipt, 'frozen')
    assert not out.exists()


def test_consumer_parent_record_requires_actual_matching_bytes_and_containment(tmp_path):
    parent = tmp_path / 'parent';parent.mkdir()
    artifact = parent / 'candidate.glb';artifact.write_bytes(b'retained candidate')
    reference = harness.record(artifact)
    assert harness.verified_record(reference, parent) == reference
    artifact.write_bytes(b'replaced candidate')
    with pytest.raises(ValueError, match='declared bytes'):
        harness.verified_record(reference, parent)
    outside = tmp_path / 'other.glb';outside.write_bytes(b'retained candidate')
    with pytest.raises(ValueError, match='outside'):
        harness.verified_record(harness.record(outside), parent)


def test_consumer_follow_on_rejects_changed_parent_application_before_output(tmp_path, monkeypatch):
    parent = tmp_path / 'parent';parent.mkdir()
    harness.retain(parent / 'contract.json', {'implementation_hash': 'old'})
    monkeypatch.setattr(harness, 'implementation_hash', lambda: 'current')
    output = tmp_path / 'follow-on'
    with pytest.raises(ValueError, match='parent application'):
        harness.consume_retained(output, parent, 'current')
    assert not output.exists()


def test_consumer_follow_on_cannot_write_inside_or_replace_parent(tmp_path):
    parent = tmp_path / 'parent';parent.mkdir()
    with pytest.raises(ValueError, match='fresh output outside'):
        harness.consume_retained(parent / 'follow-on', parent, 'same')
    assert not list(parent.iterdir())


def test_consumer_follow_on_retains_final_summary_once_after_parent_checks(tmp_path, monkeypatch):
    # Isolate the immutable-receipt boundary; native decoding is exercised by
    # the real candidate tests and the actual retained-parent qualification.
    parent = tmp_path / 'parent';parent.mkdir()
    contract = parent / 'contract.json';harness.retain(contract, {'implementation_hash': 'same'})
    candidate = parent / 'candidate.glb';candidate.write_bytes(b'retained test candidate')
    archive = parent / 'candidate.zip';archive.write_bytes(b'retained test archive')
    verified = {'historical_harness': harness.record(contract), 'inputs': [harness.record(contract)],
        'basis': {'fingerprint': 'unit-test-basis'}, 'glb': harness.record(candidate),
        'archive': harness.record(archive), 'checks': {'parent_verified': True},
        'native_material': {'passed': True}, 'source': {}, 'snapshot': {}}
    monkeypatch.setattr(harness, 'verified_parent', lambda *_: verified)
    monkeypatch.setattr(harness, 'implementation_hash', lambda: 'same')
    published = []
    def consume(output, *args, publish_summary=True, **kwargs):
        published.append(publish_summary)
        result = {'passed': True, 'checks': {'independent_consumer': True}}
        if publish_summary:
            harness.retain(output / 'consumer-summary.json', result)
        return result
    monkeypatch.setattr(harness, 'consume_candidates', consume)
    output = tmp_path / 'follow-on'
    result = harness.consume_retained(output, parent, 'same')
    assert published == [False]
    assert harness.load(output / 'consumer-summary.json') == result
    assert result['passed'] and result['checks']['parent_inputs_unchanged']
    assert result['checks']['current_tools_unchanged'] and result['checks']['implementation_unchanged']
    assert result['native_producer_rerun'] is False

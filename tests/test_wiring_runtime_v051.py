"""Adapter contracts and CPU controls; D3D12 execution is a separate domain."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from imaginery.actors import make_rig, mesh_identity, forward_kinematics, deform_mesh
from imaginery.gpu_actor_adapter import actor_request
from imaginery.gpu_deform import prepare as prepare_deform, cpu_oracle
from imaginery.gpu_preview import raster_request, preview_camera, dispatch_preview, PreviewProfileError
from imaginery.gpu_queue import encode_work_items, decode_work_items, dispatch_queue
from imaginery.store import empty_project, ProjectStore

ROOT = Path(__file__).resolve().parents[1]


def bound_actor():
    vertices = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    faces = [[0, 1, 2], [0, 2, 3]]
    rig = make_rig([{'id': 'root', 'parent': None, 'position': [.2, -.3, .1]},
                    {'id': 'tip', 'parent': 'root', 'position': [.2, 1.3, .1]}])
    skin = {'mesh_identity': mesh_identity(vertices, faces), 'rig_identity': rig['identity'],
            'joint_order': ['root', 'tip'], 'joint_indices': [[0, 1, 0, 1]]*4,
            'weights': [[.7, .3, 0, 0], [.4, .6, 0, 0], [.2, .8, 0, 0], [.5, .5, 0, 0]]}
    return vertices, faces, rig, skin


def preview_source():
    source = empty_project('raster preview adapter')
    source['camera'].update(position=[0, 0, 3], target=[0, 0, 0], up=[0, 1, 0], fov=60)
    source['entities'] = [{'id': 'box', 'kind': 'box', 'params': {'size': [1, 1, 1]},
                           'material': 'default', 'position': [.2, 0, 0], 'rotation': [0, 0, 15],
                           'scale': [1, 1.5, 1], 'visible': True}]
    source['lights'] = [{'id': 'sun', 'type': 'directional', 'rotation': [180, 0, 0], 'intensity': 2, 'color': [1, .8, .5]}]
    return source


def queue_arguments():
    return {'profile': 'u32_work_items_v1',
            'items': [{'id': 'a', 'value_u32': 0xffffffff, 'active': True},
                      {'id': 'b', 'value_u32': 24, 'active': False},
                      {'id': 'c', 'value_u32': 17, 'active': True}],
            'operation': 'add_u32', 'operand': 2, 'queue_generation': 9, 'expected_queue_generation': 9,
            'backend': 'd3d12_warp'}


def test_actor_csr_frame_and_morph_match_independent_cpu_skinning():
    vertices, faces, rig, skin = bound_actor()
    pose = {'root': {'euler_deg': [10, 0, 23]}, 'tip': {'euler_deg': [0, 12, 0]}}
    delta = np.zeros((4, 3)); delta[2, 2] = .19
    fk = forward_kinematics(rig, pose, root_translation=[.3, -.1, .2])
    request, identity = actor_request(vertices, faces, rig, skin, fk, morph_offsets=delta)
    assert request['influences']['offsets'] == [0, 4, 8, 12, 16]
    assert len(request['influences']['weights']) == 16
    assert request['influences']['weights'] == np.asarray(skin['weights']).reshape(-1).tolist()
    assert identity['rest_mesh_identity'] == skin['mesh_identity']
    cpu = deform_mesh(vertices, faces, rig, skin, pose, root_translation=[.3, -.1, .2], morph_offsets=delta)
    np.testing.assert_allclose(cpu_oracle(prepare_deform(request)), cpu['vertices'], rtol=0, atol=3e-6)
    moved = copy.deepcopy(fk); moved['world_matrices']['tip'][0][3] += .2
    changed, changed_identity = actor_request(vertices, faces, rig, skin, moved, morph_offsets=delta)
    assert changed['mesh_generation'] == request['mesh_generation']
    assert changed['palette_generation'] != request['palette_generation']
    assert changed_identity['palette_content_sha256'] != identity['palette_content_sha256']
    # The source skin binding must still be checked on the original rest mesh.
    with pytest.raises(ValueError, match='stale'):
        actor_request((np.asarray(vertices)+delta).tolist(), faces, rig, skin, fk)


def test_actor_normal_policy_does_not_substitute_geometric_normals(monkeypatch):
    vertices, faces, rig, skin = bound_actor(); authored = [[0, .6, .8]]*4
    from imaginery.geometry_v050 import _normals
    def oracle_result(request, root, output_dir=None):
        prepared = prepare_deform(request); positions = cpu_oracle(prepared)
        return {'status': 'completed', 'positions': positions.tolist(), 'normals': _normals(positions, np.asarray(faces)).tolist(),
                'receipt': {'input_sha256': prepared['input_sha256'], 'proof_domains': ['actualCPU'],
                            'test_control': 'CPU adapter oracle; no native/GPU execution'}}
    monkeypatch.setattr('imaginery.gpu_deform.execute', oracle_result)
    skin_result = deform_mesh(vertices, faces, rig, skin, normals=authored, backend='d3d12_warp')
    geometry_result = deform_mesh(vertices, faces, rig, skin, normals=authored, backend='d3d12_warp', normal_policy='geometry')
    np.testing.assert_allclose(skin_result['normals'], authored, atol=1e-6)
    np.testing.assert_allclose(geometry_result['normals'], [[0, 0, 1]]*4, atol=1e-6)
    assert skin_result['deformation']['normal_execution'] == 'CPU authored skin transform'
    assert skin_result['deformation']['native_receipt']['proof_domains'] == ['actualCPU']


def test_actor_deformation_route_changes_configuration_and_snapshot_identity(tmp_path):
    from imaginery.service import StudioService
    from imaginery.snapshot import prepare_snapshot
    service = StudioService(ProjectStore.create(tmp_path/'actor'))
    try:
        service.call('actor.rig', {'actor_id': 'actor', 'height_m': 1, 'joint_count': 3})
        first = prepare_snapshot(service.store.snapshot(), service.store.project_dir)
        configured = service.call('actor.deformation', {'actor_id': 'actor', 'backend': 'cpu', 'normal_policy': 'geometry'})
        assert configured['status'] == 'configured'
        second = prepare_snapshot(service.store.snapshot(), service.store.project_dir)
        assert second['actor_geometry_results'][0]['deformation']['normal_policy'] == 'geometry'
        assert first['actor_geometry_results'][0]['identity'] != second['actor_geometry_results'][0]['identity']
    finally:
        service.manager.close()


@pytest.mark.parametrize('projection', ['perspective', 'orthographic'])
def test_preview_camera_pixel_centres_and_d3d_depth_are_analytic(projection):
    camera = {'position': [0, 0, 3], 'target': [0, 0, 0], 'up': [0, 1, 0],
              'projection': projection, 'fov': 60, 'world_height_m': 2, 'near_clip': .2, 'far_clip': 20}
    result, model = preview_camera(camera, 80, 60)
    world = np.array([[0, 0, 0, 1], [.2, .4, 0, 1], [0, 0, 2.8, 1], [0, 0, -17, 1]])
    clip = world @ np.asarray(result['view_projection']).T
    ndc = clip[:, :3]/clip[:, 3:4]
    pixels = np.column_stack([(ndc[:, 0]+1)*40-.5, (1-ndc[:, 1])*30-.5])
    np.testing.assert_allclose(pixels[0], [39.5, 29.5], atol=1e-8)
    scale = 30/np.tan(np.pi/6)/3 if projection == 'perspective' else 30
    np.testing.assert_allclose(pixels[1], [39.5+.2*scale, 29.5-.4*scale], atol=1e-8)
    np.testing.assert_allclose(ndc[2:, 2], [0, 1], atol=1e-8)


def test_snapshot_raster_request_preserves_mesh_transform_material_and_lineage(tmp_path):
    from imaginery.physics import matrix
    from imaginery.gpu_raster import prepare
    source = preview_source(); request, audit = raster_request(source, tmp_path, {'width': 32, 'height': 24})
    packed = prepare(request)
    np.testing.assert_allclose(request['meshes'][0]['transform'], matrix(source['entities'][0]), atol=1e-8)
    assert audit['mesh_lineage'][0]['entity_id'] == 'box'
    assert audit['packed_input_sha256'] == packed['input_sha256']
    assert audit['profile']['path_traced_frame'] is False
    assert audit['profile']['temporal_guides'] is False
    assert request['materials'][0]['closure']['roughness'] == source['materials']['default']['roughness']
    np.testing.assert_allclose(request['lighting']['direction'], [0, 0, -1], atol=1e-7)
    changed = copy.deepcopy(source); changed['materials']['default']['roughness'] = .8
    other, _ = raster_request(changed, tmp_path, {'width': 32, 'height': 24})
    assert other['materials_generation'] != request['materials_generation']


@pytest.mark.parametrize('feature', ['area', 'transmission', 'normal_map', 'depth_of_field'])
def test_preview_rejects_unsupported_source_semantics_before_worker(feature, tmp_path, monkeypatch):
    source = preview_source()
    if feature == 'area': source['lights'][0]['type'] = 'area'
    elif feature == 'transmission': source['materials']['default']['transmission'] = .5
    elif feature == 'normal_map': source['materials']['default']['textures'] = {'normal': {'path': 'unread.png'}}
    else: source['camera']['aperture_radius'] = .02
    monkeypatch.setattr('imaginery.gpu_raster._worker', lambda _: pytest.fail('Unsupported scene reached GPU'))
    with pytest.raises(PreviewProfileError):
        raster_request(source, tmp_path)


def test_preview_service_prepare_has_real_retained_request_and_no_gpu_claim(tmp_path):
    from imaginery.service import StudioService
    store = ProjectStore(tmp_path/'preview', preview_source()); store.save(); service = StudioService(store)
    try:
        result = service.call('gpu.preview', {'width': 32, 'height': 24, 'prepare_only': True})
        assert result['status'] == 'prepared' and result['execution'] == 'not_run'
        assert result['is_current'] is True
        assert 'receipt' not in result and 'preview' not in result['paths']
        request = json.loads(Path(result['paths']['request']).read_text())
        assert len(request['meshes']) == 1
        assert Path(result['paths']['metadata']).is_file()
    finally:
        service.manager.close()


def test_typed_queue_codec_owns_layout_stable_order_and_uint32_overflow():
    args = queue_arguments(); request, contract = encode_work_items(args)
    assert all(len(row) == 48 and row[3:] == [0]*45 for row in request['records_u32'])
    assert contract['layout']['optical_transport'] is False
    indices = [0, 2]; dense = [request['records_u32'][i] for i in indices]
    following = copy.deepcopy(dense)
    following[0][2] = 1; following[1][2] = 19
    result = {'status': 'completed', 'source_indices': indices, 'processed_count': 2,
              'dense_records_u32': dense, 'next_records_u32': following}
    assert decode_work_items(args, request, result) == [{'id': 'a', 'source_index': 0, 'value_u32': 1},
                                                     {'id': 'c', 'source_index': 2, 'value_u32': 19}]
    broken = copy.deepcopy(result); broken['next_records_u32'][1][3] = 1
    with pytest.raises(ValueError, match='codec'):
        decode_work_items(args, request, broken)
    assert decode_work_items(args, request, {'status': 'incomplete', 'next_records_u32': None, 'dense_records_u32': None}) is None


@pytest.mark.parametrize('damage', ['duplicate', 'stale', 'extra', 'float', 'copy_operand'])
def test_typed_queue_rejects_undefined_or_stale_records(damage):
    args = queue_arguments()
    if damage == 'duplicate': args['items'][1]['id'] = 'a'
    elif damage == 'stale': args['expected_queue_generation'] = 8
    elif damage == 'extra': args['items'][0]['radiance'] = [1, 2, 3]
    elif damage == 'float': args['items'][0]['value_u32'] = 1.2
    else: args['operation'] = 'copy'
    with pytest.raises(ValueError): encode_work_items(args)


def test_queue_route_prepares_typed_items_without_execution(tmp_path):
    from imaginery.service import StudioService
    service = StudioService(ProjectStore.create(tmp_path/'queue'))
    try:
        result = service.call('gpu.queue', {**queue_arguments(), 'prepare_only': True})
        assert result['status'] == 'prepared' and result['items'] is None and result['execution'] == 'not_run'
        assert Path(result['paths']['request']).is_file()
    finally:
        service.manager.close()


def test_v051_stage_builder_allows_only_owned_gpu_runtime_changes():
    spec = importlib.util.spec_from_file_location('stage_gpu_builder', ROOT/'tools/build_gpu_stage_v051.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    baseline = [{'path': name, 'sha256': 'before', 'bytes': 3} for name in sorted(module.OWNED_FILES)]
    baseline += [{'path': 'python/drjit/core.dll', 'sha256': 'retained', 'bytes': 6}]
    candidate = copy.deepcopy(baseline); candidate[0]['sha256'] = 'after'
    assert len(module.changed_owned_files(baseline, candidate)) == 1
    candidate[-1]['sha256'] = 'changed-core'
    with pytest.raises(ValueError, match='preserved runtime'):
        module.changed_owned_files(baseline, candidate)
    if sys.platform != 'win32':
        with pytest.raises(RuntimeError, match='Windows'):
            module.build(ROOT)


@pytest.mark.parametrize('profile,source_names', [
    ('deform', ('gpu_deform_native.cpp', 'shaders/deform.hlsl')),
    ('raster', ('gpu_raster_native.cpp', 'shaders/raster.hlsl', 'gpu_raster.py')),
    ('transport', ('gpu_transport_native.cpp', 'shaders/transport_queue.hlsl', 'gpu_transport.py')),
])
def test_gpu_builder_receipt_contract_with_compiler_fixture(profile, source_names, tmp_path, monkeypatch):
    """Use each real receipt writer; the compiler output is explicitly fixture bytes."""
    import importlib
    import subprocess
    monkeypatch.syspath_prepend(str(ROOT/'tools'))
    from build_gpu_stage_v051 import validate_build_receipt
    builder = importlib.import_module('build_gpu_'+profile)
    for name in source_names:
        target = tmp_path/'app/imaginery'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(('fixture consumed source '+name).encode())
    def compiler_fixture(command, **kwargs):
        output = Path(next(value[4:] for value in command if value.startswith('/Fe:')))
        output.write_bytes(b'fixture executable; no MSVC or GPU execution')
        return subprocess.CompletedProcess(command, 0, 'fixture compiler output', '')
    monkeypatch.setattr(builder.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(builder.shutil, 'which', lambda name: 'fixture-cl')
    monkeypatch.setattr(builder.subprocess, 'run', compiler_fixture)
    monkeypatch.setattr(sys, 'argv', ['fixture-builder', '--root', str(tmp_path)])
    builder.main()
    identity = validate_build_receipt(tmp_path, profile)
    assert set(identity['source_files']) == {'app/imaginery/'+name for name in source_names}
    binary = tmp_path/'runtime/bin'/('imaginery-gpu-'+profile+'.exe')
    receipt_path = binary.with_suffix('.json')
    if profile in {'raster', 'transport'}:
        incomplete = copy.deepcopy(identity)
        incomplete['source_files'].pop('app/imaginery/gpu_'+profile+'.py')
        receipt_path.write_text(json.dumps(incomplete), encoding='utf-8')
        with pytest.raises(ValueError, match='consumed-source inventory'):
            validate_build_receipt(tmp_path, profile)
        receipt_path.write_text(json.dumps(identity), encoding='utf-8')
    source_path = tmp_path/'app/imaginery'/source_names[0]
    original = source_path.read_bytes(); source_path.write_bytes(b'changed source')
    with pytest.raises(ValueError, match='source bytes changed'):
        validate_build_receipt(tmp_path, profile)
    source_path.write_bytes(original); binary.write_bytes(b'changed executable')
    with pytest.raises(ValueError, match='differs from its executable'):
        validate_build_receipt(tmp_path, profile)


def test_stage_gpu_retain_restore_keeps_exact_candidate_and_rejects_changed_bundle(tmp_path, monkeypatch):
    """Tiny byte fixtures exercise package integrity, not native execution."""
    import shutil
    monkeypatch.syspath_prepend(str(ROOT/'tools'))
    from package_v050 import runtime_manifest, verify_runtime, inventory
    from package_v051 import write, file_record, source_identity
    from build_gpu_stage_v051 import OWNED_FILES, changed_owned_files, retain, restore
    candidate = tmp_path/'candidate'; candidate.mkdir()
    for name in ('app/imaginery/__init__.py', 'app/imaginery/upgrade_contract.py',
                 'app/imaginery/specs/upgrade_scope_v050.json.gz', 'app/imaginery/specs/upgrade_v051_contract.json',
                 'tools/package_v051.py', 'tools/run_v051_checks.py'):
        target = candidate/name; target.parent.mkdir(parents=True, exist_ok=True); target.write_text('fixture source '+name)
    source_rows = inventory(candidate)
    core = candidate/'runtime/python/core.bin'; core.parent.mkdir(parents=True); core.write_bytes(b'preserved-core')
    for name in OWNED_FILES:
        target = candidate/'runtime'/name; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(b'baseline-'+name.encode())
    before_manifest = runtime_manifest(candidate)
    baseline = verify_runtime(candidate)
    release = {'application_version': '0.5.1', 'kind': 'unqualified-application-stage', 'source_commit': 'a'*40,
               'source_snapshot': source_rows, 'runtime_manifest_sha256': baseline['manifest_sha256'],
               'runtime_bytes_inherited_without_modification': True}
    write(candidate/'APPLICATION_RELEASE.json', release)
    fresh = tmp_path/'fresh'; shutil.copytree(candidate, fresh)
    fresh_broken = tmp_path/'fresh-broken'; shutil.copytree(candidate, fresh_broken)
    evidence = candidate/'evidence/v051-build'; evidence.mkdir(parents=True)
    shutil.copy2(candidate/'runtime/PACKAGE_MANIFEST_v050.json', evidence/'runtime-before.json')
    for name in OWNED_FILES:
        (candidate/'runtime'/name).write_bytes(b'candidate-'+name.encode())
    after_manifest = runtime_manifest(candidate)
    after = verify_runtime(candidate)
    receipt = {'schema': 'imaginery.owned-gpu-stage-build.v051', 'status': 'built_unqualified',
               'source': source_identity(candidate), 'baseline_runtime': baseline, 'candidate_runtime': after,
               'changes': changed_owned_files(before_manifest['files'], after_manifest['files']),
               'physical_gpu_qualification': 'not_established_by_build'}
    write(evidence/'gpu-build.json', receipt)
    release.update(runtime_manifest_sha256=after['manifest_sha256'], runtime_bytes_inherited_without_modification=False,
                   inherited_runtime_manifest_sha256=baseline['manifest_sha256'], runtime_preserved_except_owned_gpu_workers=True,
                   owned_gpu_stage_build=file_record(evidence/'gpu-build.json', candidate))
    write(candidate/'APPLICATION_RELEASE.json', release)
    bundle = tmp_path/'bundle'; retain(candidate, bundle)
    result = restore(fresh, bundle)
    assert result['status'] == 'restored_exact_candidate' and verify_runtime(fresh) == after
    assert (fresh/'runtime/python/core.bin').read_bytes() == b'preserved-core'
    assert (fresh/'runtime/PACKAGE_MANIFEST_v050.json').read_bytes() == (candidate/'runtime/PACKAGE_MANIFEST_v050.json').read_bytes()
    one = sorted(OWNED_FILES)[0]; (bundle/'runtime'/one).write_bytes(b'tampered')
    with pytest.raises(ValueError, match='bytes changed'):
        restore(fresh_broken, bundle)
    assert verify_runtime(fresh_broken) == baseline


@pytest.mark.skipif(sys.platform == 'win32', reason='This control observes actual unavailability on non-Windows')
def test_explicit_native_adapters_do_not_substitute_cpu_on_linux(tmp_path):
    vertices, faces, rig, skin = bound_actor()
    with pytest.raises(RuntimeError, match='Windows'):
        deform_mesh(vertices, faces, rig, skin, backend='d3d12')
    service = SimpleNamespace(store=ProjectStore.create(tmp_path/'unavailable'))
    with pytest.raises(RuntimeError, match='Windows'):
        dispatch_queue(service, queue_arguments())


@pytest.mark.skipif(sys.platform != 'win32', reason='Actual adapter readback requires the Windows D3D12 worker')
def test_actor_adapter_real_warp_matches_cpu(tmp_path):
    vertices, faces, rig, skin = bound_actor()
    pose = {'root': {'euler_deg': [0, 15, 12]}}
    cpu = deform_mesh(vertices, faces, rig, skin, pose)
    native = deform_mesh(vertices, faces, rig, skin, pose, backend='d3d12_warp', output_dir=tmp_path/'readback')
    np.testing.assert_allclose(native['vertices'], cpu['vertices'], rtol=0, atol=3e-6)
    assert native['deformation']['native_receipt']['proof_domains'] == ['actualCPU', 'native']


@pytest.mark.skipif(sys.platform != 'win32', reason='Actual typed queue readback requires the Windows D3D12 worker')
def test_typed_queue_real_warp_retains_codec_and_native_proof(tmp_path):
    service = SimpleNamespace(store=ProjectStore.create(tmp_path/'typed-native'))
    result = dispatch_queue(service, queue_arguments())
    assert result['status'] == 'completed'
    assert [item['value_u32'] for item in result['items']] == [1, 19]
    assert result['receipt']['proof_domains'] == ['actualCPU', 'native']


@pytest.mark.skipif(sys.platform != 'win32', reason='Actual raster preview readback requires the Windows D3D12 worker')
def test_snapshot_preview_real_warp_retains_independent_output_contract(tmp_path):
    store = ProjectStore(tmp_path/'native-preview', preview_source()); store.save()
    result = dispatch_preview(SimpleNamespace(store=store), {'width': 32, 'height': 24, 'backend': 'd3d12_warp'})
    assert result['status'] == 'completed' and Path(result['paths']['preview']).is_file()
    assert result['adapter']['profile']['path_traced_frame'] is False
    assert result['receipt']['proof_domains'] == ['actualCPU', 'native']

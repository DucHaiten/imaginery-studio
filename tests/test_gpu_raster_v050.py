"""Independent image/geometry/compositing witnesses for the owned raster path."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from imaginery.gpu_raster import (PhysicalTransportRequired, compile_materials, decode_texture,
                                  execute, mip_chain, prepare, probe)

ROOT = Path(__file__).resolve().parents[1]
native = pytest.mark.skipif(sys.platform != 'win32', reason='Actual owned D3D12 execution requires Windows; Linux host checks are separate')


def triangle(name='surface', depth=.4, material=0, transform=None):
    return {'semantic_id': name, 'positions': [[-.8, -.8, depth], [.8, -.8, depth], [0, .8, depth]],
            'faces': [[0, 1, 2]], 'uv': [[0, 1], [1, 1], [.5, 0]], 'material': material,
            'transform': np.eye(4).tolist() if transform is None else transform}


def scene(color=(2, .25, .125, 1)):
    return {'width': 32, 'height': 32, 'scene_generation': 3, 'expected_scene_generation': 3,
            'materials_generation': 2, 'expected_materials_generation': 2, 'backend': 'd3d12_warp',
            'materials': [{'closure': {'op': 'constant', 'rgba': list(color)}}], 'meshes': [triangle()]}


def strict_triangle_masks(width, height):
    y, x = np.indices((height, width)); px = 2 * (x + .5) / width - 1; py = 1 - 2 * (y + .5) / height
    # Independent analytic barycentrics, away from raster subpixel edge rules.
    upper = (py + .8) / 1.6; right = (px + .8 - .8 * upper) / 1.6; left = 1 - upper - right
    barycentric = np.stack([upper, right, left], axis=-1)
    return np.all(barycentric > .02, axis=-1), np.any(barycentric < -.02, axis=-1)


def independent_triangle_sample(request,x,y):
    """Solve barycentrics from the documented 1/256-pixel raster grid.

    D3D11.3 section 3.4.1, inherited by D3D12, requires exactly eight
    fractional bits for coordinate snapping before attribute interpolation.
    This oracle reads the original input only, never the native output or the
    provider's packed buffers. Existing floating-point tolerances are unchanged.
    https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm
    """
    mesh=request['meshes'][0]
    positions=np.asarray(mesh['positions'],dtype=np.float32).astype(float)
    transform=np.asarray(mesh['transform'],dtype=np.float32).astype(float)
    world=np.column_stack([positions,np.ones(len(positions))])@transform.T
    projection=np.asarray(request.get('camera',{}).get('view_projection',np.eye(4)),dtype=np.float32).astype(float)
    clip=world@projection.T;ndc=clip[:,:3]/clip[:,3:4]
    screen=np.column_stack([(ndc[:,0]+1)*request['width']/2,(1-ndc[:,1])*request['height']/2])
    snapped=np.rint(screen*256)/256
    barycentric=np.linalg.solve(np.vstack([snapped.T,np.ones(3)]),[x+.5,y+.5,1])
    depth=float(barycentric@ndc[:,2])
    perspective=barycentric/clip[:,3];perspective/=perspective.sum()
    return perspective@world[:,:3],depth


def test_image_provider_checks_real_format_bytes_and_truncation(tmp_path):
    pixels = np.array([[[20, 40, 60, 255], [80, 100, 120, 128]],
                       [[140, 160, 180, 64], [200, 220, 240, 0]]], dtype=np.uint8)
    path = tmp_path / 'known.png'; Image.fromarray(pixels).save(path)
    texture = decode_texture({'path': str(path), 'pixel_format': 'RGBA8', 'transfer': 'linear'})
    expected = pixels.astype(float) / 255; expected[..., :3] *= expected[..., 3:4]
    np.testing.assert_allclose(texture['levels'][0], expected, atol=3e-8, rtol=0)
    assert texture['provider']['row_bytes'] == 8 and texture['provider']['decoded_bytes'] == 16
    with pytest.raises(ValueError, match='pixel format'):
        decode_texture({'path': str(path), 'pixel_format': 'RGB8'})
    with pytest.raises(ValueError, match='byte identity'):
        decode_texture({'path': str(path), 'sha256': '0' * 64})
    broken = tmp_path / 'truncated.png'; broken.write_bytes(path.read_bytes()[:40])
    with pytest.raises((OSError, ValueError)):
        decode_texture({'path': str(broken)})


def test_odd_even_mips_preserve_every_texel_and_association():
    pixels = np.zeros((3, 5, 4)); pixels[..., 3] = 1; pixels[..., 0] = np.arange(15).reshape(3, 5)
    levels = mip_chain(pixels)
    assert [x.shape[:2] for x in levels] == [(3, 5), (1, 2), (1, 1)]
    # First destination spans 2.5 source columns and all three source rows.
    expected_left = (pixels[:, :2, 0].sum() + .5 * pixels[:, 2, 0].sum()) / 7.5
    expected_right = (.5 * pixels[:, 2, 0].sum() + pixels[:, 3:, 0].sum()) / 7.5
    np.testing.assert_allclose(levels[1][0, :, 0], [expected_left, expected_right], atol=1e-6, rtol=0)
    assert levels[-1][0, 0, 0] == 7
    transparent = np.array([[[8., 0, 0, 0], [0, 2, 0, 1]], [[0, 2, 0, 1], [0, 0, 0, 0]]])
    before = transparent.copy(); filtered = mip_chain(transparent)[-1][0, 0]
    np.testing.assert_array_equal(transparent, before)
    np.testing.assert_array_equal(filtered, [0, 1, 0, .5])


def test_srgb_color_and_data_follow_distinct_explicit_rules():
    pixels = np.array([[[.5, .5, .5, 1.]]])
    color = mip_chain(pixels, transfer='srgb')[0][0, 0]
    data = mip_chain(pixels, semantic='data', association='none')[0][0, 0]
    np.testing.assert_allclose(color[:3], [((.5 + .055) / 1.055) ** 2.4] * 3, rtol=0, atol=1e-8)
    np.testing.assert_array_equal(data, [.5, .5, .5, 1])
    with pytest.raises(ValueError, match='Data textures'):
        mip_chain(pixels, semantic='data', transfer='srgb', association='none')


def test_draw_groups_preserve_actual_single_and_multi_material_semantics():
    request = scene(); request['materials'].append(copy.deepcopy(request['materials'][0]))
    mesh = request['meshes'][0]
    mesh['groups'] = [{'start': 0, 'count': 3, 'material_index': 0}, {'start': 0, 'count': 3, 'material_index': 1}]
    assert len(prepare(request)['draws']) == 1
    mesh['material'] = [0, 1]
    checked = prepare(request)
    assert checked['draws'] == [(0, 3, 0, 1), (0, 3, 0, 1)]
    assert [row['material'] for row in checked['lineage']] == [0, 1]
    mesh['faces'] = [[0, 1, 2], [0, 1, 2]]; mesh['groups'][1]['count'] = 6
    mesh['draw_range'] = {'start': 3, 'count': 3}
    checked = prepare(request)
    assert checked['draws'] == [(3, 3, 0, 1)] and checked['lineage'][0]['material'] == 1


def grouped_box():
    return {'semantic_id': 'box', 'positions': [[-.5, -.5, -.5], [.5, -.5, -.5], [.5, .5, -.5], [-.5, .5, -.5],
                                               [-.5, -.5, .5], [.5, -.5, .5], [.5, .5, .5], [-.5, .5, .5]],
            'faces': [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                      [3, 7, 6], [3, 6, 2], [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5]],
            'material': 0, 'groups': [{'start': face * 6, 'count': 6, 'material_index': face} for face in range(6)]}


def test_single_material_grouped_box_uses_complete_geometry_and_defined_corner_normals():
    request = scene(); request['meshes'] = [grouped_box()]
    checked = prepare(request)
    assert checked['draws'] == [(0, 36, 0, 1)]
    assert checked['indices'].size == 36 and len(checked['vertices']) == 8
    corners = np.asarray(request['meshes'][0]['positions'])
    request['meshes'][0]['normals'] = (corners / np.linalg.norm(corners, axis=1)[:, None]).tolist()
    checked = prepare(request)
    normals = checked['vertices'][:, 3:6].astype(float)
    face = checked['indices'].reshape(-1, 3)
    assert np.any(np.einsum('tc,tc->t', normals[face[:, 0]], normals[face[:, 2]]) < 0)
    np.testing.assert_allclose(np.linalg.norm(normals, axis=1), np.ones(8), rtol=0, atol=1e-7)
    broken = scene(); broken['meshes'][0]['normals'] = [[1, 0, 0], [-.5, np.sqrt(.75), 0], [-.5, -np.sqrt(.75), 0]]
    with pytest.raises(ValueError, match='nonzero hemisphere'):
        prepare(broken)


def test_semantic_tokens_survive_mesh_reorder_and_packed_transforms():
    request = scene(); request['meshes'] = [triangle('z'), triangle('a')]
    transform = np.eye(4); transform[0, 0] = -2; transform[1, 1] = 3
    request['meshes'][0]['transform'] = transform.tolist()
    first = prepare(request); request['meshes'].reverse(); second = prepare(request)
    assert first['semantic_tokens'] == second['semantic_tokens'] == {'a': 1, 'z': 2}
    matrix = np.frombuffer(first['instances'][0], '<f4', 28).reshape(7, 4)
    np.testing.assert_array_equal(matrix[:4], transform)
    np.testing.assert_allclose(matrix[4:, :3], np.linalg.inv(transform[:3, :3]).T, atol=1e-8)
    assert struct.unpack_from('<4I', first['instances'][0], 112) == (2, 0, 0, 1)


@pytest.mark.parametrize('mutation,match', [
    (lambda r: r['meshes'][0]['faces'][0].__setitem__(2, 8000), 'late invalid'),
    (lambda r: r.__setitem__('expected_scene_generation', 4), 'stale'),
    (lambda r: r.__setitem__('expected_materials_generation', True), 'stale'),
    (lambda r: r['materials'][0].__setitem__('closure', {'op': 'unknown_custom_shader'}), 'No admitted'),
    (lambda r: r['meshes'][0].__setitem__('transform', [[1, 1, 0, 0], [1, 1.00000001, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]), 'singular after'),
    (lambda r: r.__setitem__('fragment_capacity', 8000001), 'fragment capacity'),
])
def test_invalid_complete_inputs_reject_before_native_work(mutation, match):
    request = scene(); mutation(request)
    with pytest.raises(ValueError, match=match): prepare(request)


def test_required_physical_transport_has_explicit_native_route():
    request = scene(); request['required_transport'] = ['lens', 'volume']
    with pytest.raises(PhysicalTransportRequired) as error: prepare(request)
    assert error.value.route == 'render.start'


def test_material_graph_compiles_real_typed_operations_without_external_code():
    texture = decode_texture({'pixels': [[[.4, .2, .1, .5]]], 'transfer': 'linear'})
    closure = {'op': 'over', 'front': {'op': 'multiply', 'a': {'op': 'texture', 'index': 0},
                                   'b': {'op': 'constant', 'rgba': [.2, .3, .4, .6]}},
               'back': {'op': 'standard', 'base': {'op': 'constant', 'rgba': [.1, .2, .3, .8]}, 'roughness': .3}}
    body, identities = compile_materials([{'closure': closure}], [texture])
    assert 'Images[0].SampleLevel' in body and 'AssociatedOver' in body and 'StandardClosure' in body
    assert identities[0]['mode'] == 'blend' and identities[0]['alpha_range'][0] == pytest.approx(.86)
    data = decode_texture({'pixels': [[[.4, .2, .1, .5]]], 'semantic': 'data'})
    with pytest.raises(ValueError, match='data texture'):
        compile_materials([{'closure': {'op': 'texture', 'index': 0}}], [data])


def test_material_intermediate_overflow_rejects_before_shader_execution():
    node = {'op': 'constant', 'rgba': [1000000, 1000000, 1000000, 1]}
    for _ in range(3): node = {'op': 'multiply', 'a': copy.deepcopy(node), 'b': copy.deepcopy(node)}
    with pytest.raises(ValueError, match='finite radiance'):
        compile_materials([{'closure': node}], [])


@native
def test_actual_d3d12_triangle_depth_normal_id_hdr_and_reflection(tmp_path, record_property):
    result = execute(scene(), ROOT, output_dir=tmp_path / 'native-raster')
    assert result['status'] == 'completed'
    color = np.asarray(result['color']); nd = np.asarray(result['normal_depth']); ids = np.asarray(result['object_ids'])
    inside, outside = strict_triangle_masks(32, 32)
    np.testing.assert_allclose(color[inside], np.broadcast_to([2, .25, .125, 1], (inside.sum(), 4)), atol=2e-6, rtol=0)
    np.testing.assert_allclose(nd[inside], np.broadcast_to([0, 0, 1, .4], (inside.sum(), 4)), atol=2e-6, rtol=0)
    assert np.all(ids[inside] == 1) and np.all(ids[outside] == 0)
    native_receipt = result['receipt']['native']
    assert native_receipt['mrt_count'] == 3 and native_receipt['opaque_draws'] == 1
    assert native_receipt['readback_after_fence'] and native_receipt['fence_completed'] >= 1
    assert not native_receipt['hardware_gpu'] and 'gpu' not in result['receipt']['proof_domains']
    reflection = {row['entry']: row for row in native_receipt['reflection']}
    assert set(reflection) == {'VertexMain', 'OpaqueMain', 'CaptureMain', 'ResolveMain'}
    assert reflection['VertexMain']['constant_buffers'][0]['bytes'] == 144
    frame = {x['name']: x for x in reflection['VertexMain']['constant_buffers'][0]['variables']}
    assert frame['Frame']['offset'] == 112 and frame['Background']['offset'] == 128
    record_property('native_warp_raster_execution', json.dumps(result['receipt'], sort_keys=True))


@native
def test_actual_clip_cull_and_mirrored_winding_controls():
    request = scene(); transform = np.eye(4); transform[0, 0] = -1
    request['meshes'][0]['transform'] = transform.tolist()
    mirrored = execute(request, ROOT); assert mirrored['object_ids'][16][16] == 1
    request['meshes'][0]['cull'] = 'front'
    culled = execute(request, ROOT); assert not np.asarray(culled['object_ids']).any()
    request = scene(); request['meshes'][0]['positions'] = [[x, y, -.2] for x, y, _ in request['meshes'][0]['positions']]
    clipped = execute(request, ROOT); assert not np.asarray(clipped['object_ids']).any()
    request = scene(); transform = np.eye(4); transform[0, 3] = 3; request['meshes'][0]['transform'] = transform.tolist()
    offscreen = execute(request, ROOT); assert not np.asarray(offscreen['object_ids']).any()


@native
def test_actual_complete_transparency_matches_independent_depth_sorted_over():
    colors = [[2, 0, 0, .25], [0, 1, 0, .5], [0, 0, 3, .125]]
    request = scene(); request['materials'] = [{'closure': {'op': 'constant', 'rgba': color}} for color in colors]
    request['meshes'] = [triangle('near', .2, 2), triangle('far', .8, 0), triangle('middle', .6, 1)]
    expected = np.zeros(4)
    for color in colors:
        associated = np.array(color, float); associated[:3] *= associated[3]
        expected = associated + expected * (1 - color[3])
    first = execute(request, ROOT); request['meshes'].reverse(); second = execute(request, ROOT)
    for result in (first, second):
        assert result['status'] == 'completed' and result['fragment_counts'][16][16] == 3
        np.testing.assert_allclose(result['color'][16][16], expected, rtol=0, atol=2e-6)
        assert result['object_ids'][16][16] == result['receipt']['semantic_tokens']['near']
        assert result['normal_depth'][16][16][3] == pytest.approx(.2, abs=2e-6)
        assert result['receipt']['fragments']['allocated'] == np.asarray(result['fragment_counts']).sum()
    np.testing.assert_array_equal(first['color'], second['color'])


@native
def test_actual_opaque_depth_prevents_hidden_fragment_allocation():
    request = scene(); request['materials'].append({'closure': {'op': 'constant', 'rgba': [0, 7, 0, .5]}})
    request['meshes'].append(triangle('hidden', .8, 1))
    result = execute(request, ROOT)
    assert result['fragment_counts'][16][16] == 0
    np.testing.assert_allclose(result['color'][16][16], [2, .25, .125, 1], rtol=0, atol=2e-6)


@native
def test_actual_duplicate_groups_preserve_equal_depth_draw_order():
    request = scene(); request['materials'] = [
        {'closure': {'op': 'constant', 'rgba': [2, 0, 0, .5]}},
        {'closure': {'op': 'constant', 'rgba': [0, 0, 3, .25]}}]
    request['meshes'][0].update(material=[0, 1], groups=[{'start': 0, 'count': 3, 'material_index': 0},
                                                      {'start': 0, 'count': 3, 'material_index': 1}])
    result = execute(request, ROOT)
    assert result['fragment_counts'][16][16] == 2
    np.testing.assert_allclose(result['color'][16][16], [.75, 0, .75, .625], atol=2e-6, rtol=0)


@native
@pytest.mark.parametrize('limit', ['global', 'per_pixel'])
def test_actual_fragment_excess_returns_incomplete_without_publishing_image(tmp_path, limit):
    request = scene([2, 0, 0, .5]); request['meshes'] = [triangle('a', .2), triangle('b', .4), triangle('c', .6)]
    if limit == 'global': request['fragment_capacity'] = 1
    else: request['max_layers_per_pixel'] = 2
    output = tmp_path / 'unpublished'; result = execute(request, ROOT, output_dir=output)
    assert result['status'] == 'incomplete' and result['receipt']['fragments']['overflow'] > 0
    assert 'color' not in result and not output.exists()


@native
def test_actual_provider_texture_mip_and_generated_composition(tmp_path):
    pixels = np.array([[[10, 20, 30, 255], [40, 50, 60, 255], [70, 80, 90, 255]],
                       [[100, 110, 120, 255], [130, 140, 150, 255], [160, 170, 180, 255]],
                       [[190, 200, 210, 255], [220, 230, 240, 255], [250, 240, 230, 255]]], dtype=np.uint8)
    path = tmp_path / 'native-texture.png'; Image.fromarray(pixels).save(path)
    request = scene(); request['textures'] = [{'path': str(path), 'transfer': 'linear', 'pixel_format': 'RGBA8'}]
    request['materials'][0]['closure'] = {'op': 'over', 'front': {'op': 'multiply',
        'a': {'op': 'texture', 'index': 0, 'lod': 1}, 'b': {'op': 'constant', 'rgba': [.5, .75, 1, .25]}},
        'back': {'op': 'constant', 'rgba': [.2, .3, .4, .5]}}
    result = execute(request, ROOT)
    texel = pixels.astype(float).mean(axis=(0, 1)) / 255
    front = texel * np.array([.5 * .25, .75 * .25, .25, .25]); back = np.array([.1, .15, .2, .5])
    expected = front + back * (1 - front[3])
    np.testing.assert_allclose(result['color'][16][16], expected, rtol=0, atol=2e-6)
    assert result['receipt']['texture_identities'][0]['source']['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()


@native
def test_actual_standard_closure_and_inverse_transpose_match_double_oracle():
    request = scene(); transform = np.eye(4); transform[0, 2] = .2; transform[2, 0] = .4
    request['meshes'][0]['transform'] = transform.tolist()
    request['materials'][0]['closure'] = {'op': 'standard', 'base': {'op': 'constant', 'rgba': [.3, .4, .5, 1]},
                                        'roughness': .5, 'metalness': .3}
    request['lighting'] = {'direction': [0, 0, -1], 'radiance': [1.2, .8, .4], 'ambient': .05}
    result = execute(request, ROOT)
    n = np.linalg.inv(transform[:3, :3]).T @ [0, 0, 1]; n /= np.linalg.norm(n)
    world,expected_depth = independent_triangle_sample(request,16,16)
    v = np.array([0, 0, 2]) - world; v /= np.linalg.norm(v)
    light = np.array([0, 0, 1.]); half = v + light; half /= np.linalg.norm(half)
    nv, nl, nh, vh = [max(0, float(x)) for x in [n @ v, n @ light, n @ half, v @ half]]
    roughness = .5; metalness = .3; albedo = np.array([.3, .4, .5]); alpha2 = roughness ** 4
    distribution = alpha2 / (np.pi * (nh * nh * (alpha2 - 1) + 1) ** 2)
    k = (roughness + 1) ** 2 / 8
    geometry = (nv / (nv * (1 - k) + k)) * (nl / (nl * (1 - k) + k))
    f0 = .04 * (1 - metalness) + albedo * metalness; fresnel = f0 + (1 - f0) * (1 - vh) ** 5
    specular = distribution * geometry * fresnel / max(4 * nv * nl, .00000001)
    diffuse = (1 - fresnel) * (1 - metalness) * albedo / np.pi
    expected = (diffuse + specular) * [1.2, .8, .4] * nl + albedo * .05
    np.testing.assert_allclose(result['color'][16][16], [*expected, 1], rtol=0, atol=2e-6)
    np.testing.assert_allclose(result['normal_depth'][16][16], [*n, expected_depth], rtol=0, atol=2e-6)


@native
def test_raw_native_abi_rejects_late_index_before_shader_or_device(tmp_path):
    checked = prepare(scene()); raw = bytearray(checked['payload'])
    struct.pack_into('<I', raw, 208 + len(checked['vertices']) * 32 + 8, len(checked['vertices']))
    source = tmp_path / 'invalid.bin'; source.write_bytes(raw); output = tmp_path / 'absent.bin'
    process = subprocess.run([str(ROOT / 'runtime/bin/imaginery-gpu-raster.exe'), str(source), str(output),
                              str(ROOT / 'app/imaginery/shaders/raster.hlsl'), 'd3d12_warp'],
                             capture_output=True, text=True, timeout=30)
    assert process.returncode != 0 and 'Late index' in process.stderr and not output.exists()


@native
def test_physical_adapter_request_cannot_accept_warp_identity():
    adapters = probe(ROOT)['adapters']
    for adapter in adapters:
        if (adapter['vendor_id'], adapter['device_id']) == (0x1414, 0x8c): assert not adapter['hardware_gpu']
    if not any(adapter['hardware_gpu'] for adapter in adapters):
        request = scene(); request['backend'] = 'd3d12'
        with pytest.raises(RuntimeError, match='No physical'):
            execute(request, ROOT)


@native
def test_actual_physical_gpu_triangle_readback_positive(tmp_path, record_property):
    adapters = probe(ROOT)['adapters']
    if not any(adapter['hardware_gpu'] for adapter in adapters):
        pytest.skip('Required physical GPU substrate is absent; WARP does not satisfy this positive domain')
    request = scene(); request['backend'] = 'd3d12'
    result = execute(request, ROOT, output_dir=tmp_path / 'physical-gpu-raster')
    assert result['status'] == 'completed' and result['receipt']['native']['hardware_gpu'] is True
    assert 'gpu' in result['receipt']['proof_domains']
    inside, outside = strict_triangle_masks(32, 32)
    color = np.asarray(result['color']); ids = np.asarray(result['object_ids'])
    np.testing.assert_allclose(color[inside], np.broadcast_to([2, .25, .125, 1], (inside.sum(), 4)), atol=2e-6, rtol=0)
    assert np.all(ids[inside] == 1) and np.all(ids[outside] == 0)
    record_property('physical_gpu_raster_execution', json.dumps(result['receipt'], sort_keys=True))

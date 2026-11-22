"""Numerical and actual-image consumers for retained metric material strokes."""
import copy
import hashlib
import json

import numpy as np
import pytest
from PIL import Image

from imaginery.surface_paint import (
    SurfacePaintError, apply_stroke_operations, bake_surface_paint_material,
    preflight_surface_paint_material, stroke_mask, validate_baked_surface_paint_material,
    validate_strokes,
)


def stroke(**changes):
    return {'stroke_id': 'mark', 'uv_path_m': [[.5, .5]], 'radius_m': .25,
            'opacity': .5, 'base_color': [1, 0, 0], 'roughness': .2, **changes}


def material(root, *, size=(9, 9), rough_size=None, **changes):
    Image.fromarray(np.full((size[1], size[0], 3), 128, dtype=np.uint8)).save(root / 'base.png')
    rough_size = rough_size or size
    Image.fromarray(np.full((rough_size[1], rough_size[0]), 128, dtype=np.uint8)).save(root / 'rough.png')
    Image.fromarray(np.full((5, 7, 3), [128, 128, 255], dtype=np.uint8)).save(root / 'normal.png')
    return {'id': 'shared', 'type': 'principled', 'textures': {
        'base_color': {'path': 'base.png', 'color_space': 'sRGB', 'wrap': 'clamp'},
        'roughness': {'path': 'rough.png', 'color_space': 'linear', 'wrap': 'clamp'},
        'normal': {'path': 'normal.png', 'color_space': 'linear', 'uv_scale': [2, 3],
                   'uv_offset': [.1, .2], 'uv_rotation': 11, 'normal_convention': 'native_metric_uv'}}, **changes}


def bake(mat, root, strokes=None, bounds=None, **kwargs):
    return bake_surface_paint_material(mat, root, strokes or [stroke()], 'surface-test',
                                       bounds or [[0, 0], [1, 1]], **kwargs)


def pixels(root, result, channel):
    path = root / result['material']['textures'][channel]['path']
    if path.suffix == '.exr':
        import mitsuba as mi
        return np.asarray(mi.Bitmap(str(path))).copy()
    with Image.open(path) as image:
        return np.asarray(image).copy()


def test_stack_operations_are_ordered_reversible_and_leave_inputs_unchanged():
    original = [stroke()]
    before = copy.deepcopy(original)
    added = apply_stroke_operations(original, [{'op': 'add', 'stroke': stroke(stroke_id='second')}])
    replaced = apply_stroke_operations(added, [{'op': 'replace', 'stroke': stroke(opacity=.9)}])
    assert [s['stroke_id'] for s in replaced] == ['mark', 'second']
    assert replaced[0]['opacity'] == .9
    restored = apply_stroke_operations(replaced, [{'op': 'remove', 'stroke_id': 'second'},
                                                  {'op': 'replace', 'stroke': stroke()}])
    assert restored == validate_strokes(original)
    assert original == before
    with pytest.raises(SurfacePaintError):
        apply_stroke_operations(original, [{'op': 'remove', 'stroke_id': 'mark'},
                                           {'op': 'remove', 'stroke_id': 'missing'}])
    assert original == before


@pytest.mark.parametrize('change', [
    {'radius_m': 0}, {'radius_m': True}, {'radius_m': float('inf')}, {'opacity': -1},
    {'uv_path_m': []}, {'uv_path_m': [[0, float('nan')]]}, {'uv_path_m': [[False, 0]]},
    {'base_color': [1, 2, 0]}, {'roughness': '0.2'}, {'falloff': 'unknown'}, {'surprise': 1},
])
def test_invalid_strokes_have_no_normalized_success(change):
    with pytest.raises(SurfacePaintError):
        validate_strokes([stroke(**change)])


@pytest.mark.parametrize('operation', [
    {'op': 'add', 'stroke': stroke()}, {'op': 'replace', 'stroke': stroke(stroke_id='absent')},
    {'op': 'remove', 'stroke_id': 'absent'}, {'op': 'remove', 'stroke_id': 'mark', 'stroke': {}},
    {'op': 'multiply', 'stroke': stroke()},
])
def test_invalid_stack_operation_is_pure(operation):
    existing = [stroke()]
    before = copy.deepcopy(existing)
    with pytest.raises(SurfacePaintError):
        apply_stroke_operations(existing, [operation])
    assert existing == before


def test_capsule_mask_has_compact_smooth_boundary_and_no_junction_accumulation():
    s = stroke(uv_path_m=[[0, 0], [1, 0], [1, 0], [1, 1]], radius_m=.2, opacity=.8)
    values = stroke_mask(s, [0, .5, .5, .5, 1, 1.2], [0, .1, .2, .3, 0, 0])
    assert values == pytest.approx([.8, .4, 0, 0, .8, 0], abs=.000000000001)


def test_native_texel_centres_linear_colour_and_same_metric_roughness_mask(tmp_path):
    mat = material(tmp_path, rough_size=(11, 7))
    original = copy.deepcopy(mat)
    source_bytes = {p.name: p.read_bytes() for p in tmp_path.glob('*.png')}
    result = bake(mat, tmp_path)
    colour = pixels(tmp_path, result, 'base_color')
    rough = pixels(tmp_path, result, 'roughness')
    base_linear = ((128 / 255 + .055) / 1.055) ** 2.4
    expected_linear = .5 * np.array([base_linear] * 3) + .5 * np.array([1, 0, 0])
    expected_srgb = 1.055 * expected_linear ** (1 / 2.4) - .055
    assert colour[4, 4].tolist() == np.rint(expected_srgb * 255).astype(int).tolist()
    assert rough[3, 5] == round((128 / 255 * .5 + .2 * .5) * 255)
    assert colour[0, 0].tolist() == [128] * 3
    assert rough[0, 0] == 128
    assert colour.shape == (9, 9, 3) and rough.shape == (7, 11)
    assert mat == original
    assert result['material']['textures']['normal'] == original['textures']['normal']
    assert all((tmp_path / p).read_bytes() == data for p, data in source_bytes.items())
    assert all(r['outside_mask_decoded_texels_exact'] for r in result['manifest']['channels'].values())
    validate_baked_surface_paint_material(result['material'], tmp_path)


def test_srgb_and_declared_linear_png_have_different_correct_blends(tmp_path):
    mat = material(tmp_path)
    first = bake(mat, tmp_path)
    mat['textures']['base_color']['color_space'] = 'linear'
    second = bake(mat, tmp_path)
    assert pixels(tmp_path, second, 'base_color')[4, 4].tolist() == [192, 64, 64]
    assert not np.array_equal(pixels(tmp_path, first, 'base_color')[4, 4], pixels(tmp_path, second, 'base_color')[4, 4])


def test_rotated_native_mapping_places_mark_at_expected_bitmap_row_and_column(tmp_path):
    mat = material(tmp_path, size=(10, 10))
    spec = mat['textures']['base_color']
    spec.update(uv_scale=[1, 1], uv_rotation=90, uv_offset=[1, 0], filter='nearest')
    s = stroke(uv_path_m=[[.35, .55]], radius_m=.04, opacity=1)
    del s['roughness']
    result = bake(mat, tmp_path, [s])
    data = pixels(tmp_path, result, 'base_color')
    changed = np.argwhere(np.any(data != 128, axis=2))
    assert changed.tolist() == [[3, 4]]
    assert data[3, 4].tolist() == [255, 0, 0]
    output = result['material']['textures']['base_color']
    assert all(output[key] == spec[key] for key in ['uv_scale', 'uv_rotation', 'uv_offset', 'filter', 'wrap'])


@pytest.mark.parametrize('wrap,tile,expected', [('repeat', 2, [1, 0]), ('mirror', 3, [0, 1])])
def test_single_repeat_or_mirror_tile_preserves_native_sampling(tmp_path, wrap, tile, expected):
    mat = material(tmp_path, size=(2, 2))
    mat['textures']['base_color']['wrap'] = wrap
    s = stroke(uv_path_m=[[tile + .25, tile + .75]], radius_m=.1, opacity=1)
    del s['roughness']
    result = bake(mat, tmp_path, [s], bounds=[[tile, tile], [tile + 1, tile + 1]])
    changed = np.argwhere(np.any(pixels(tmp_path, result, 'base_color') != 128, axis=2))
    assert changed.tolist() == [expected]


def test_negative_scale_preserves_orientation(tmp_path):
    mat = material(tmp_path, size=(2, 2))
    mat['textures']['base_color'].update(uv_scale=[-1, 1], uv_offset=[1, 0])
    s = stroke(uv_path_m=[[.25, .75]], radius_m=.1, opacity=1)
    del s['roughness']
    result = bake(mat, tmp_path, [s])
    assert np.argwhere(np.any(pixels(tmp_path, result, 'base_color') != 128, axis=2)).tolist() == [[1, 1]]


@pytest.mark.parametrize('mapping,changed_pixel', [
    ({'uv_scale': [1, 1], 'uv_offset': [0, 0]}, [5, 3]),
    ({'uv_scale': [1, 1], 'uv_offset': [1, 0], 'uv_rotation': 90}, [3, 4]),
    ({'uv_scale': [-1, 1], 'uv_offset': [1, 0]}, [5, 6]),
])
def test_extended_clamp_keeps_boundary_native_samples_and_glb_maps(tmp_path, mapping, changed_pixel):
    import io
    from pygltflib import GLTF2
    from imaginery.assets import export_glb
    from imaginery.renderer import _runtime, _texture
    from imaginery.store import empty_project

    mat = material(tmp_path, size=(10, 10))
    y, x = np.mgrid[:10, :10]
    original = np.stack((10 + x * 19, 20 + y * 17, 60 + (x + y) * 8), axis=-1).astype('uint8')
    Image.fromarray(original).save(tmp_path / 'base.png')
    spec = mat['textures']['base_color']
    spec.update(**mapping, filter='bilinear')
    mark = stroke(uv_path_m=[[.35, .55]], radius_m=.04, opacity=1)
    del mark['roughness']
    before = copy.deepcopy(mat)
    source_bytes = (tmp_path / 'base.png').read_bytes()
    result = bake(mat, tmp_path, [mark], bounds=[[-2, -3], [4, 3]])
    actual = pixels(tmp_path, result, 'base_color')
    assert actual.shape == original.shape
    assert np.argwhere(np.any(actual != original, axis=2)).tolist() == [changed_pixel]
    report = result['manifest']['channels']['base_color']
    assert report['clamped_exterior_border_texels_exact'] is True
    assert report['mapping']['clamped_exterior']['half_texel_margin_uv'] == [.05, .05]
    assert mat == before and (tmp_path / 'base.png').read_bytes() == source_bytes

    # Query the renderer's actual bitmap path outside all four image edges.
    # Invert the authored map so these probes also cover rotation/negative scale.
    exterior_uv = np.array([[-2, .35], [3, .65], [.35, -2], [.65, 3], [-2, -2], [3, 3]])
    transform = report['mapping']
    query = (exterior_uv - transform['offset']) @ np.asarray(transform['inverse']).T
    mi, _ = _runtime()
    interaction = mi.SurfaceInteraction3f()
    interaction.uv = mi.Point2f(query[:, 0], query[:, 1])
    old_native = _texture(mat, 'base_color', tmp_path, [.5, .5, .5], cache={})
    new_native = _texture(result['material'], 'base_color', tmp_path, [.5, .5, .5], cache={})
    assert np.array_equal(np.asarray(old_native.eval_3(interaction)), np.asarray(new_native.eval_3(interaction)))

    def exported(material_value, label):
        scene = empty_project('Extended clamped material')
        scene['materials'] = {material_value['id']: material_value}
        scene['entities'] = [{'id': 'surface', 'kind': 'rectangle', 'material': material_value['id'],
            'params': {}, 'geometry': {}, 'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1]}]
        path = tmp_path / (label + '.glb')
        export_glb(scene, tmp_path, path)
        document = GLTF2().load(str(path))
        exported_mat = document.materials[document.meshes[0].primitives[0].material]
        info = exported_mat.pbrMetallicRoughness.baseColorTexture
        texture = document.textures[info.index]
        image = document.images[texture.source]
        view = document.bufferViews[image.bufferView]
        offset = view.byteOffset or 0
        payload = document.binary_blob()[offset:offset + view.byteLength]
        with Image.open(io.BytesIO(payload)) as bitmap:
            values = np.asarray(bitmap.convert('RGB')).copy()
        return values, info.extensions, document.samplers[texture.sampler].to_dict()

    old_glb, old_transform, old_sampler = exported(mat, 'unpainted')
    new_glb, new_transform, new_sampler = exported(result['material'], 'painted')
    assert old_transform == new_transform and old_sampler == new_sampler
    assert np.array_equal(old_glb[0], new_glb[0]) and np.array_equal(old_glb[-1], new_glb[-1])
    assert np.array_equal(old_glb[:, 0], new_glb[:, 0]) and np.array_equal(old_glb[:, -1], new_glb[:, -1])
    assert np.argwhere(np.any(old_glb != new_glb, axis=2)).tolist() == [changed_pixel]


@pytest.mark.parametrize('changes', [
    {'uv_path_m': [[.05, .5]], 'radius_m': .04},
    {'uv_path_m': [[-.1, .5]], 'radius_m': .05},
    {'uv_path_m': [[.5, .95]], 'radius_m': .04},
])
def test_extended_clamp_rejects_support_touching_border_before_writes(tmp_path, changes):
    mat = material(tmp_path, size=(10, 10))
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    with pytest.raises(SurfacePaintError, match='half-texel border'):
        preflight_surface_paint_material(mat, tmp_path, [stroke(**changes)], 'd', [[-2, -2], [3, 3]])
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_extended_clamp_checks_every_active_channel_mapping(tmp_path):
    mat = material(tmp_path, size=(10, 10))
    mat['textures']['roughness']['uv_offset'] = [.6, 0]
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    with pytest.raises(SurfacePaintError, match='half-texel border'):
        preflight_surface_paint_material(mat, tmp_path, [stroke(radius_m=.1)], 'd', [[-2, -2], [3, 3]])
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize('change,bounds', [
    ({'uv_scale': [0, 1]}, [[0, 0], [1, 1]]),
    ({'uv_scale': [2, 1], 'wrap': 'repeat'}, [[0, 0], [1, 1]]),
    ({'uv_scale': [2, 1], 'wrap': 'mirror'}, [[0, 0], [1, 1]]),
])
def test_mapping_rejection_happens_in_pure_preflight(tmp_path, change, bounds):
    mat = material(tmp_path)
    mat['textures']['base_color'].update(change)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SurfacePaintError, match='mapping|scale|tile'):
        preflight_surface_paint_material(mat, tmp_path, [stroke()], 'd', bounds)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_float32_metric_boundaries_fit_the_intended_native_image_tile(tmp_path):
    mat = material(tmp_path)
    for channel in ('base_color', 'roughness'):
        mat['textures'][channel]['uv_scale'] = [2.5, 10 / 3]
    bounds = [[0, 0], np.array([.4, .3], dtype=np.float32).astype(float).tolist()]
    result = preflight_surface_paint_material(mat, tmp_path, [stroke()], 'd', bounds)
    assert result['channels']['base_color']['mapping']['tile'] == [0, 0]
    assert result['channels']['base_color']['mapping']['tile_boundary_tolerance'] < .000001


def test_cache_reuses_exact_output_and_reconstructs_corruption(tmp_path):
    mat = material(tmp_path)
    first = bake(mat, tmp_path)
    path = tmp_path / first['material']['textures']['base_color']['path']
    data, mtime = path.read_bytes(), path.stat().st_mtime_ns
    second = bake(mat, tmp_path)
    assert second['cache_hit'] is True
    assert path.read_bytes() == data and path.stat().st_mtime_ns == mtime
    path.write_bytes(b'corrupt generated derivative')
    with pytest.raises(SurfacePaintError, match='output'):
        validate_baked_surface_paint_material(first['material'], tmp_path)
    repaired = bake(mat, tmp_path)
    assert repaired['cache_hit'] is False and path.read_bytes() == data
    assert repaired['manifest_ref']['sha256'] == first['manifest_ref']['sha256']


def test_cache_identity_tracks_source_stroke_domain_and_mapping(tmp_path):
    mat = material(tmp_path)
    first = bake(mat, tmp_path)
    changed_stroke = bake(mat, tmp_path, [stroke(radius_m=.3)])
    changed_domain = bake_surface_paint_material(mat, tmp_path, [stroke()], 'other-domain', [[0, 0], [1, 1]])
    Image.fromarray(np.full((9, 9, 3), 120, dtype=np.uint8)).save(tmp_path / 'base.png')
    with pytest.raises(SurfacePaintError, match='source bytes'):
        validate_baked_surface_paint_material(first['material'], tmp_path)
    changed_source = bake(mat, tmp_path)
    keys = [r['manifest']['cache_key'] for r in [first, changed_stroke, changed_domain, changed_source]]
    assert len(set(keys)) == 4


def test_manifest_input_tampering_is_detected(tmp_path):
    result = bake(material(tmp_path), tmp_path)
    path = tmp_path / result['manifest_ref']['path']
    manifest = json.loads(path.read_text())
    manifest['domain_id'] = 'forged'
    path.write_text(json.dumps(manifest))
    with pytest.raises(SurfacePaintError, match='content-addressed'):
        validate_baked_surface_paint_material(result['material'], tmp_path)


def test_declared_source_hash_cannot_be_silently_rebased(tmp_path):
    mat = material(tmp_path)
    mat['textures']['base_color']['sha256'] = '0' * 64
    with pytest.raises(SurfacePaintError, match='SHA256'):
        bake(mat, tmp_path)
    assert not (tmp_path / 'textures').exists()


def test_generated_float_maps_preserve_scalar_fallback_and_other_channels(tmp_path):
    source = {'id': 'flat', 'base_color': [.12345, .23456, .34567], 'roughness': .4321,
              'texture_factors': {'base_color': .4, 'roughness': .6, 'metallic': .2}}
    before = copy.deepcopy(source)
    result = bake(source, tmp_path, resolution=9)
    assert pixels(tmp_path, result, 'base_color')[0, 0] == pytest.approx(source['base_color'])
    assert float(pixels(tmp_path, result, 'roughness')[0, 0]) == pytest.approx(.4321)
    assert result['material']['texture_factors'] == {'base_color': 1, 'roughness': 1, 'metallic': .2}
    assert source == before


@pytest.mark.parametrize('channel,companion,packed_slot', [
    ('base_color', 'opacity', 3), ('roughness', 'metallic', 2),
])
@pytest.mark.parametrize('inherited_mapping', [False, True])
def test_generated_channel_preserves_companion_mapping_and_exported_pixels(
        tmp_path, channel, companion, packed_slot, inherited_mapping):
    import io
    from pygltflib import GLTF2
    from imaginery.assets import export_glb
    from imaginery.store import empty_project

    y, x = np.mgrid[:11, :13]
    companion_pixels = (30 + x * 9 + y * 7).astype('uint8')
    companion_path = tmp_path / (companion + '.png')
    Image.fromarray(companion_pixels).save(companion_path)
    original_bytes = companion_path.read_bytes()
    mapping = {'uv_scale': [.5, .6], 'uv_offset': [.25, .15],
               'wrap': 'clamp', 'filter': 'nearest'}
    spec = {'path': companion_path.name, 'color_space': 'linear', **mapping}
    source = {'id': 'paired', 'type': 'principled', 'base_color': [.12345, .23456, .34567],
              'roughness': .4321, 'textures': {companion: spec},
              'texture_factors': {channel: .4, companion: .7}}
    if inherited_mapping:
        source['texture_scale'] = spec.pop('uv_scale')
        source['texture_offset'] = spec.pop('uv_offset')
    before = copy.deepcopy(source)

    def consume(mat, label):
        scene = empty_project('Paired paint channel')
        scene['materials'] = {mat['id']: mat}
        scene['entities'] = [{'id': 'surface', 'kind': 'rectangle', 'material': mat['id'],
            'params': {}, 'geometry': {}, 'position': [0, 0, 0], 'rotation': [0, 0, 0],
            'scale': [1, 1, 1]}]
        path = tmp_path / (label + '.glb')
        export_glb(scene, tmp_path, path)
        document = GLTF2().load(str(path))
        index = document.meshes[0].primitives[0].material
        pbr = document.materials[index].pbrMetallicRoughness
        info = pbr.baseColorTexture if channel == 'base_color' else pbr.metallicRoughnessTexture
        image = document.images[document.textures[info.index].source]
        view = document.bufferViews[image.bufferView]
        offset = view.byteOffset or 0
        data = document.binary_blob()[offset:offset + view.byteLength]
        with Image.open(io.BytesIO(data)) as packed:
            values = np.asarray(packed.convert('RGBA')).copy()
        return values, info.extensions

    unpainted, original_transform = consume(source, 'original')
    mark = stroke(radius_m=.18, opacity=.9)
    mark.pop('roughness' if channel == 'base_color' else 'base_color')
    result = bake(source, tmp_path, [mark], resolution=8)
    painted, painted_transform = consume(result['material'], 'painted')
    assert painted.shape == unpainted.shape == (11, 13, 4)
    assert painted_transform == original_transform
    assert np.array_equal(painted[..., packed_slot], unpainted[..., packed_slot])
    assert result['material']['textures'][companion] == source['textures'][companion]
    assert companion_path.read_bytes() == original_bytes
    assert result['material']['texture_factors'][companion] == .7
    assert result['material']['texture_factors'][channel] == 1
    channel_pixels = pixels(tmp_path, result, channel)
    fallback = np.asarray(source[channel], dtype=np.float32)
    assert np.array_equal(channel_pixels[0, 0], fallback)
    u = ((x + .5) / 13 - .25) / .5
    v = ((y + .5) / 11 - .15) / .6
    outside = np.hypot(u - .5, v - .5) >= mark['radius_m']
    assert np.all(channel_pixels[outside] == fallback)
    assert np.array_equal(painted[outside], unpainted[outside])
    changed = np.any(channel_pixels != fallback, axis=2) if channel == 'base_color' else channel_pixels != fallback
    assert 0 < np.count_nonzero(changed) < changed.size // 4
    assert source == before


def test_existing_texture_factors_remain_in_force_and_channels_are_prefactor(tmp_path):
    mat = material(tmp_path, texture_factors={'base_color': [.5, .6, .7], 'roughness': .8})
    result = bake(mat, tmp_path)
    assert result['material']['texture_factors'] == mat['texture_factors']
    assert 'before' in result['manifest']['channel_values']


@pytest.mark.parametrize('factors', [[], {'base_color': -1}, {'roughness': [1, 1, 1]},
                                     {'base_color': [1, float('nan'), 1]}])
def test_invalid_texture_factor_rejects_before_cache_writes(tmp_path, factors):
    mat = material(tmp_path, texture_factors=factors)
    with pytest.raises(SurfacePaintError, match='factor|finite JSON'):
        bake(mat, tmp_path)
    assert not (tmp_path / 'textures').exists()


def test_uint16_roughness_and_rgba_alpha_are_retained(tmp_path):
    mat = material(tmp_path)
    rgba = np.full((9, 9, 4), [128, 128, 128, 71], dtype=np.uint8)
    Image.fromarray(rgba).save(tmp_path / 'base.png')
    Image.fromarray(np.full((9, 9), 30001, dtype=np.uint16)).save(tmp_path / 'rough.png')
    result = bake(mat, tmp_path)
    assert np.array_equal(pixels(tmp_path, result, 'base_color')[..., 3], rgba[..., 3])
    rough = pixels(tmp_path, result, 'roughness')
    assert rough[0, 0] == 30001
    assert rough[4, 4] == round(30001 * .5 + .2 * 65535 * .5)


def test_fields_preflight_predicts_mapping_without_baking_and_parent_witness_is_retained(tmp_path):
    from imaginery.fields import bake_field_material, validate_baked_field_material
    source = {'id': 'field', 'base_color': [.4, .3, .2], 'roughness': .6,
              'fields': {'grain': {'amount': .1, 'scale_m': .1}}, 'field_resolution': 16}
    preflight = preflight_surface_paint_material(source, tmp_path, [stroke()], 'd', [[0, 0], [2, 2]])
    assert preflight['pending_field_compilation'] is True
    assert preflight['channels']['base_color']['mapping']['scale'] == [.5, .5]
    assert list(tmp_path.iterdir()) == []
    compiled = bake_field_material(source, tmp_path, resolution=16)
    result = bake_surface_paint_material(compiled, tmp_path, [stroke()], 'd', [[0, 0], [2, 2]])
    assert 'field_manifest' not in result['material']
    assert result['manifest']['parents']['field_manifest']['path'] == compiled['field_manifest']
    validate_baked_field_material(compiled, tmp_path)
    validate_baked_surface_paint_material(result['material'], tmp_path)

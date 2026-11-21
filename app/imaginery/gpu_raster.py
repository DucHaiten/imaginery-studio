"""Owned static-triangle D3D12 raster provider with explicit finite contracts.

Inputs and texture bytes are captured before native work. The software WARP
substrate remains separately named. Physical transport and physical GPU
qualification are not established by a raster result or by a build receipt.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import platform
import struct
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image

from .file_io import open_shared
from .provenance import file_sha256
from .store import atomic_json, digest

SCHEMA = 'imaginery.gpu-raster.v1'
INPUT_MAGIC = b'IMRAST01'
OUTPUT_MAGIC = b'IMRAOUT1'
MAX_VERTICES = 2000000
MAX_INDICES = 6000000
MAX_DRAWS = 65536
MAX_TEXTURES = 8
MAX_PIXELS = 1048576
MAX_FRAGMENTS = 8000000
MAX_LAYERS = 64
WORKER_RAM = 1073741824


class PhysicalTransportRequired(ValueError):
    route = 'render.start'


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(name + ' is outside its bounded integer domain')
    return value


def _shape(value, shape, name):
    """Check logical dimensions without converting or copying caller arrays."""
    if isinstance(value, np.ndarray):
        if value.shape != shape or value.dtype.kind not in 'biuf':
            raise ValueError(name + ' has invalid shape or numeric element type')
        return
    if not shape:
        if not isinstance(value, (int, float, np.integer, np.floating)):
            raise ValueError(name + ' has a nonnumeric scalar')
        return
    if not isinstance(value, (list, tuple)) or len(value) != shape[0]:
        raise ValueError(name + ' has invalid shape')
    for item in value:
        _shape(item, shape[1:], name)


def _pixel_dimensions(pixels):
    if isinstance(pixels, np.ndarray):
        if pixels.ndim != 3:
            raise ValueError('Texture pixels require a bounded nonempty HxWx4 image')
        height, width = pixels.shape[:2]
    elif isinstance(pixels, (list, tuple)) and pixels and isinstance(pixels[0], (list, tuple)):
        height, width = len(pixels), len(pixels[0])
    else:
        raise ValueError('Texture pixels require a bounded nonempty HxWx4 image')
    if not 1 <= height * width <= MAX_PIXELS or max(height, width) > 4096:
        raise ValueError('Texture pixels require a bounded nonempty HxWx4 image')
    _shape(pixels, (height, width, 4), 'texture pixels')
    return height, width


def _mip_bytes(height, width):
    total = 0
    while True:
        total += height * width * 16
        if (height, width) == (1, 1):
            return total
        height, width = max(1, height // 2), max(1, width // 2)


def _float_array(value, shape, name, bound=1000000):
    _shape(value, shape, name)
    raw = np.asarray(value, dtype=np.float64)
    if raw.shape != shape or not np.isfinite(raw).all() or np.any(np.abs(raw) > bound):
        raise ValueError(name + ' has invalid shape, magnitude or nonfinite values')
    with np.errstate(over='ignore', invalid='ignore'):
        packed = raw.astype('<f4')
    if not np.isfinite(packed).all():
        raise ValueError(name + ' is not representable as float32')
    return packed


def _matrix(value, name, affine=False):
    packed = _float_array(value, (4, 4), name)
    if affine and not np.array_equal(packed[3], [0, 0, 0, 1]):
        raise ValueError(name + ' must be affine with column-vector convention')
    matrix = packed[:3, :3] if affine else packed
    singular = np.linalg.svd(matrix.astype(float), compute_uv=False)
    if singular[-1] <= 1e-8 * max(1., singular[0]):
        raise ValueError(name + ' is singular after float32 packing or exceeds the conditioning profile')
    return packed


def mip_chain(pixels, *, transfer='linear', association='straight', semantic='color'):
    """Area-box mips, floor dimensions, complete odd-edge coverage.

    Color is decoded to linear and associated before filtering. Data channels
    use arithmetic means without transfer decoding or alpha association.
    The finite profile stores RGBA32F; the final level is always 1 by 1.
    """
    _pixel_dimensions(pixels)
    raw = np.asarray(pixels, dtype=np.float64).copy()
    if (raw.ndim != 3 or raw.shape[2] != 4 or not 1 <= raw.shape[0] * raw.shape[1] <= MAX_PIXELS
            or max(raw.shape[:2]) > 4096):
        raise ValueError('Texture pixels require a bounded nonempty HxWx4 image')
    if not np.isfinite(raw).all() or np.any(np.abs(raw) > 1000000):
        raise ValueError('Texture pixels are outside the finite profile')
    if semantic not in {'color', 'data'} or transfer not in {'linear', 'srgb'}:
        raise ValueError('Unknown texture semantic or transfer function')
    if association not in {'straight', 'premultiplied', 'none'}:
        raise ValueError('Unknown texture association')
    if semantic == 'data':
        if transfer != 'linear' or association != 'none':
            raise ValueError('Data textures require linear transfer and no alpha association')
    else:
        if association == 'none' or np.any(raw < 0) or np.any(raw[..., 3] > 1):
            raise ValueError('Color texture has invalid alpha, negative color or missing association')
        if transfer == 'srgb':
            if association != 'straight' or np.any(raw[..., :3] > 1):
                raise ValueError('sRGB decoding requires straight normalized color values')
            rgb = raw[..., :3]
            raw[..., :3] = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
        if association == 'straight':
            raw[..., :3] *= raw[..., 3:4]
    levels = [raw.astype('<f4')]
    while levels[-1].shape[:2] != (1, 1):
        previous = levels[-1].astype(float)
        height, width = previous.shape[:2]
        new_height, new_width = max(1, height // 2), max(1, width // 2)
        result = np.zeros((new_height, new_width, 4), dtype=np.float64)
        for y in range(new_height):
            y0, y1 = y * height / new_height, (y + 1) * height / new_height
            for x in range(new_width):
                x0, x1 = x * width / new_width, (x + 1) * width / new_width
                for sy in range(math.floor(y0), math.ceil(y1)):
                    wy = min(y1, sy + 1) - max(y0, sy)
                    for sx in range(math.floor(x0), math.ceil(x1)):
                        wx = min(x1, sx + 1) - max(x0, sx)
                        result[y, x] += previous[sy, sx] * (wx * wy)
                result[y, x] /= (x1 - x0) * (y1 - y0)
        levels.append(result.astype('<f4'))
    return levels


def decode_texture(spec):
    """Run the admitted Pillow native decoder and bind complete encoded bytes."""
    source = None
    if 'path' in spec:
        path = Path(spec['path']).resolve(strict=True)
        with open_shared(path, 'rb') as stream:
            encoded = stream.read(67108865)
        if len(encoded) > 67108864:
            raise ValueError('Encoded image exceeds the provider input budget')
        sha = hashlib.sha256(encoded).hexdigest()
        if spec.get('sha256', sha) != sha:
            raise ValueError('Texture source changed from its requested byte identity')
        with Image.open(io.BytesIO(encoded)) as image:
            if image.format not in {'PNG', 'JPEG'} or image.mode not in {'RGB', 'RGBA'}:
                raise ValueError('Only decoded RGB/RGBA PNG or JPEG is admitted by this provider')
            if image.width * image.height > MAX_PIXELS or max(image.width, image.height) > 4096:
                raise ValueError('Decoded image exceeds the finite pixel budget')
            if spec.get('pixel_format', image.mode + '8') != image.mode + '8':
                raise ValueError('Declared image pixel format differs from the native decoder')
            image.load()
            pixels = np.asarray(image.convert('RGBA'), dtype=np.uint8).copy()
            if pixels.nbytes != image.width * image.height * 4:
                raise ValueError('Decoded row/subresource byte count is invalid')
            provider = {'name': 'Pillow native image decoder', 'format': image.format,
                        'decoded_pixel_format': 'RGBA8', 'row_bytes': image.width * 4,
                        'decoded_bytes': pixels.nbytes}
        pixels = pixels.astype(float) / 255
        source = {'path': str(path), 'sha256': sha, 'bytes': len(encoded)}
    else:
        _pixel_dimensions(spec['pixels'])
        pixels = spec['pixels']
        provider = {'name': 'owned typed RGBA32F input', 'decoded_pixel_format': 'RGBA32F'}
    semantic = spec.get('semantic', 'color')
    transfer = spec.get('transfer', 'srgb' if source and semantic == 'color' else 'linear')
    association = spec.get('association', 'none' if semantic == 'data' else 'straight')
    levels = mip_chain(pixels, transfer=transfer, association=association, semantic=semantic)
    return {'levels': levels, 'semantic': semantic, 'source': source, 'provider': provider,
            'source_transfer': transfer, 'stored_transfer': 'linear',
            'stored_association': 'premultiplied' if semantic == 'color' else 'none',
            'mip_rule': 'area-box, floor-halved dimensions, every odd-edge texel contributes',
            'sha256': hashlib.sha256(b''.join(level.tobytes() for level in levels)).hexdigest()}


def _number(value):
    # Emit only finite parsed numeric literals, never caller-supplied shader text.
    value = float(np.float32(value))
    if not math.isfinite(value):
        raise ValueError('Shader constant is nonfinite')
    return format(value, '.9g') + ('f' if '.' in format(value, '.9g') or 'e' in format(value, '.9g') else '.0f')


def compile_materials(materials, textures):
    """Compile a finite typed color closure graph into actual HLSL bodies."""
    if not isinstance(materials, list) or not 1 <= len(materials) <= 256:
        raise ValueError('Materials require a bounded nonempty closure list')
    functions = []
    closures = []
    nodes = 0

    def emit(node, depth=0):
        nonlocal nodes
        nodes += 1
        if depth > 24 or nodes > 4096 or not isinstance(node, dict):
            raise ValueError('Material closure exceeds its finite body budget')
        op = node.get('op')
        if op == 'constant':
            rgba = _float_array(node['rgba'], (4,), 'material color')
            if np.any(rgba < 0) or rgba[3] > 1:
                raise ValueError('Material constant requires nonnegative linear RGB and alpha in [0,1]')
            rgba[:3] *= rgba[3]
            return ('float4(' + ','.join(_number(x) for x in rgba) + ')',
                    (float(rgba[3]), float(rgba[3])), float(rgba[:3].max()))
        if op == 'texture':
            index = _integer(node['index'], 0, len(textures) - 1, 'texture index')
            texture = textures[index]
            if texture['semantic'] != 'color':
                raise ValueError('A data texture cannot silently acquire color/alpha semantics')
            lod = float(node.get('lod', 0))
            if not math.isfinite(lod) or not 0 <= lod <= len(texture['levels']) - 1:
                raise ValueError('Explicit mip level is outside the actual texture')
            alpha = texture['levels'][0][..., 3]
            return (f'Images[{index}].SampleLevel(ImageSampler,uv,{_number(lod)})',
                    (float(alpha.min()), float(alpha.max())), float(texture['levels'][0][..., :3].max()))
        if op in {'multiply', 'over'}:
            names = ('a', 'b') if op == 'multiply' else ('front', 'back')
            a, ar, amax = emit(node[names[0]], depth + 1)
            b, br, bmax = emit(node[names[1]], depth + 1)
            if op == 'multiply':
                maximum = amax * bmax
                if maximum >= float(np.finfo(np.float32).max) / 16: raise ValueError('Material node exceeds its finite radiance domain')
                return f'(({a})*({b}))', (ar[0] * br[0], ar[1] * br[1]), maximum
            maximum = amax + bmax * (1 - ar[0])
            if maximum >= float(np.finfo(np.float32).max) / 16: raise ValueError('Material node exceeds its finite radiance domain')
            return (f'AssociatedOver({a},{b})',
                    (ar[0] + br[0] * (1 - ar[0]), ar[1] + br[1] * (1 - ar[1])), maximum)
        if op == 'standard':
            base, alpha, base_max = emit(node['base'], depth + 1)
            roughness = float(node.get('roughness', .5)); metalness = float(node.get('metalness', 0))
            if not .04 <= roughness <= 1 or not 0 <= metalness <= 1:
                raise ValueError('Standard closure roughness/metalness exceeds its declared domain')
            if alpha[0] <= 0 or base_max > alpha[0]:
                raise ValueError('Standard reflectance needs positive coverage and a proven straight RGB bound of one')
            # Bound the BRDF denominator for the declared roughness interval.
            # Light magnitudes are bounded separately in the frame contract.
            maximum = (2 + 1 / (math.pi * roughness ** 4) * 100000000) * 1000000
            if not math.isfinite(maximum) or maximum >= float(np.finfo(np.float32).max) / 16:
                raise ValueError('Standard closure exceeds its finite intermediate domain')
            return f'StandardClosure({base},normal,world,{_number(roughness)},{_number(metalness)})', alpha, maximum
        raise ValueError('No admitted typed shader body for material operation: ' + str(op))

    for index, material in enumerate(materials):
        expression, alpha, maximum = emit(material['closure'])
        mode = material.get('mode', 'opaque' if alpha[0] == 1 else 'blend')
        if mode not in {'opaque', 'blend'} or (mode == 'opaque' and alpha != (1, 1)):
            raise ValueError('Opaque material must be fully opaque over its complete declared input domain')
        functions.append(f'float4 Material{index}(float2 uv,float3 normal,float3 world) {{ return {expression}; }}')
        closures.append({'mode': mode, 'alpha_range': list(alpha), 'body_sha256': hashlib.sha256(expression.encode()).hexdigest()})
    functions.append('float4 EvaluateMaterial(uint id,float2 uv,float3 normal,float3 world) { switch(id) {')
    functions += [f'case {index}: return Material{index}(uv,normal,world);' for index in range(len(materials))]
    functions.append('default: return float4(0,0,0,0); } }')
    return '\n'.join(functions), closures


def _ranges(mesh, index_count, material_count):
    draw_range = mesh.get('draw_range', {'start': 0, 'count': index_count})
    start = _integer(draw_range.get('start', 0), 0, index_count, 'drawRange start')
    count = _integer(draw_range.get('count', index_count - start), 0, index_count - start, 'drawRange count')
    if start % 3 or count % 3:
        raise ValueError('Triangle drawRange must be aligned to complete index triples')
    material = mesh.get('material', 0)
    if type(material) is int:
        # A single material is one draw; geometry groups must not duplicate it.
        return [(start, count, _integer(material, 0, material_count - 1, 'material slot'))] if count else []
    if not isinstance(material, list) or not 1 <= len(material) <= 256:
        raise ValueError('Mesh material must be one slot or a nonempty slot array')
    slots = [_integer(x, 0, material_count - 1, 'material slot') for x in material]
    result = []
    groups = mesh.get('groups', [])
    if not isinstance(groups, list) or len(groups) > MAX_DRAWS:
        raise ValueError('Complete draw group inventory exceeds its finite budget')
    for group in groups:
        gs = _integer(group['start'], 0, index_count, 'group start')
        gc = _integer(group['count'], 0, index_count - gs, 'group count')
        mi = _integer(group['material_index'], 0, len(slots) - 1, 'group material index')
        if gs % 3 or gc % 3:
            raise ValueError('Triangle groups must contain complete index triples')
        begin, end = max(start, gs), min(start + count, gs + gc)
        if begin < end:
            result.append((begin, end - begin, slots[mi]))
    return result


def _preflight(request, width, height, capacity, texture_specs):
    """Account complete native allocations before array copies or image decode."""
    materials = request['materials']
    if not isinstance(materials, list) or not 1 <= len(materials) <= 256:
        raise ValueError('Materials require a bounded nonempty closure list')
    meshes = request['meshes']
    if not isinstance(meshes, list) or not 1 <= len(meshes) <= MAX_DRAWS:
        raise ValueError('Raster requires a bounded nonempty static mesh inventory')
    vertices = indices = draws = 0
    for mesh in meshes:
        positions, faces = mesh['positions'], mesh['faces']
        count, triangles = len(positions), len(faces)
        vertices += count; indices += triangles * 3
        if not 1 <= count <= MAX_VERTICES or not 1 <= triangles <= MAX_INDICES // 3:
            raise ValueError('Mesh counts exceed the finite allocation budget')
        if vertices > MAX_VERTICES or indices > MAX_INDICES:
            raise ValueError('Complete mesh inventory exceeds the finite allocation budget')
        _shape(positions, (count, 3), 'positions')
        _shape(faces, (triangles, 3), 'faces')
        if 'normals' in mesh: _shape(mesh['normals'], (count, 3), 'normals')
        if 'uv' in mesh: _shape(mesh['uv'], (count, 2), 'UV')
        draws += len(_ranges(mesh, triangles * 3, len(materials)))
        if draws > MAX_DRAWS:
            raise ValueError('Complete draw group inventory exceeds its finite budget')
    if not draws:
        raise ValueError('Complete vertex/index/draw inventory exceeds its finite budget or has no draws')
    texture_bytes = 0
    for spec in texture_specs:
        if 'path' in spec:
            path = Path(spec['path']).resolve(strict=True)
            if path.stat().st_size > 67108864:
                raise ValueError('Encoded image exceeds the provider input budget')
            # Pillow reads only the format header here. The later decoder binds
            # the complete encoded byte image and checks all actual dimensions.
            with open_shared(path, 'rb') as stream, Image.open(stream) as image:
                h, w = image.height, image.width
                if not 1 <= h * w <= MAX_PIXELS or max(h, w) > 4096:
                    raise ValueError('Decoded image exceeds the finite pixel budget')
        else:
            h, w = _pixel_dimensions(spec['pixels'])
        texture_bytes += _mip_bytes(h, w)
    payload_bytes = 208 + 32 * vertices + 4 * indices + 144 * draws + 16 * len(texture_specs) + texture_bytes
    known = 3 * payload_bytes + capacity * 48 + width * height * 176 + 32 * 65536 + 2 * texture_bytes
    if known + 192000000 > WORKER_RAM:
        raise ValueError('Raster resources exceed the admitted worker RAM allocation budget')
    return known


def prepare(request):
    physical = request.get('required_transport', [])
    if physical:
        raise PhysicalTransportRequired('Physical transport requirements need the native transport route: ' + ', '.join(map(str, physical)))
    width = _integer(request.get('width', 128), 1, 4096, 'width')
    height = _integer(request.get('height', 128), 1, 4096, 'height')
    if width * height > MAX_PIXELS:
        raise ValueError('Raster target exceeds the finite pixel budget')
    capacity = _integer(request.get('fragment_capacity', width * height * 4), 1, MAX_FRAGMENTS, 'fragment capacity')
    max_layers = _integer(request.get('max_layers_per_pixel', 32), 1, MAX_LAYERS, 'maximum transparent layers')
    for label in ('scene', 'materials'):
        generation = request.get(label + '_generation')
        expected = request.get('expected_' + label + '_generation')
        if type(generation) is not int or generation < 0 or type(expected) is not int or expected != generation:
            raise ValueError(label + ' generation is missing or stale')
    texture_specs = request.get('textures', [])
    if not isinstance(texture_specs, list) or len(texture_specs) > MAX_TEXTURES:
        raise ValueError('Texture descriptor inventory exceeds the root signature')
    preflight_bytes = _preflight(request, width, height, capacity, texture_specs)
    textures = [decode_texture(spec) for spec in texture_specs]
    material_body, materials = compile_materials(request['materials'], textures)
    meshes = request['meshes']
    if not isinstance(meshes, list) or not 1 <= len(meshes) <= MAX_DRAWS:
        raise ValueError('Raster requires a bounded nonempty static mesh inventory')
    ids = [mesh.get('semantic_id') for mesh in meshes]
    if any(not isinstance(x, str) or not x or len(x) > 512 for x in ids) or len(set(ids)) != len(ids):
        raise ValueError('Every mesh needs its unique stable semantic lineage identifier')
    token_map = {name: index + 1 for index, name in enumerate(sorted(ids))}
    vertices = []; indices = []; instances = []; draws = []; lineage = []
    vertex_count = 0; index_count = 0
    for mesh in meshes:
        if mesh.get('kind', 'static_triangles') != 'static_triangles':
            raise ValueError('This raster profile requires actual static triangles')
        position = np.asarray(mesh['positions'])
        if position.ndim != 2 or position.shape[1] != 3 or not 1 <= len(position) <= MAX_VERTICES:
            raise ValueError('Mesh positions require a nonempty Nx3 array')
        position = _float_array(position, (len(position), 3), 'positions')
        faces = np.asarray(mesh['faces'])
        if (faces.ndim != 2 or faces.shape[1] != 3 or not 1 <= len(faces) <= MAX_INDICES // 3 or faces.dtype.kind not in 'iu'
                or np.any(faces < 0) or np.any(faces >= len(position))):
            raise ValueError('Mesh has a missing or late invalid triangle index')
        if vertex_count + len(position) > MAX_VERTICES or index_count + faces.size > MAX_INDICES:
            raise ValueError('Complete mesh inventory exceeds the finite allocation budget')
        faces = faces.astype('<u4')
        geometric = np.cross(position[faces[:, 1]].astype(float) - position[faces[:, 0]],
                             position[faces[:, 2]].astype(float) - position[faces[:, 0]])
        if np.any(np.linalg.norm(geometric, axis=1) <= 1e-12):
            raise ValueError('Triangle is degenerate after float32 packing')
        if 'normals' in mesh:
            normal = _float_array(mesh['normals'], (len(position), 3), 'normals')
        else:
            normal = np.zeros_like(position, dtype=float)
            for axis in range(3): np.add.at(normal, faces[:, axis], geometric)
        lengths = np.linalg.norm(normal, axis=1)
        if np.any(lengths <= 1e-12):
            raise ValueError('An actual mesh normal is undefined')
        normal = (normal / lengths[:, None]).astype('<f4')
        # One separating direction proves that every barycentric interpolation
        # is nonzero. Pairwise positive dot products would incorrectly exclude
        # valid shared corner normals on a box, whose face diagonals may differ
        # by more than 90 degrees while keeping the same outward component.
        face_direction = geometric / np.linalg.norm(geometric, axis=1)[:, None]
        projection = np.einsum('tvc,tc->tv', normal[faces].astype(float), face_direction)
        if np.any(~(np.all(projection > 1e-8, axis=1) | np.all(projection < -1e-8, axis=1))):
            raise ValueError('Face normal interpolation has no admitted nonzero hemisphere witness')
        uv = _float_array(mesh.get('uv', np.zeros((len(position), 2))), (len(position), 2), 'UV')
        matrix = _matrix(mesh.get('transform', np.eye(4)), 'instance transform', affine=True)
        normal_matrix = np.linalg.inv(matrix[:3, :3].astype(float)).T.astype('<f4')
        if not np.allclose(matrix[:3, :3].astype(float).T @ normal_matrix.astype(float), np.eye(3), rtol=0, atol=1e-4):
            raise ValueError('Packed inverse-transpose exceeds the admitted normal transform error')
        mirror = int(np.linalg.det(matrix[:3, :3].astype(float)) < 0)
        cull = mesh.get('cull', 'back')
        if cull not in {'none', 'back', 'front'}:
            raise ValueError('Unknown raster cull policy')
        vertices.append(np.concatenate([position, normal, uv], axis=1).astype('<f4'))
        indices.append((faces.reshape(-1) + vertex_count).astype('<u4'))
        for start, count, material in _ranges(mesh, faces.size, len(materials)):
            order = len(draws)
            instance = bytearray(matrix.tobytes())
            normal_rows = np.zeros((3, 4), dtype='<f4'); normal_rows[:, :3] = normal_matrix
            instance += normal_rows.tobytes()
            instance += struct.pack('<4I', token_map[mesh['semantic_id']], material, order, mirror)
            instances.append(bytes(instance))
            draws.append((index_count + start, count, int(materials[material]['mode'] == 'blend'),
                          {'none': 0, 'back': 1, 'front': 2}[cull]))
            lineage.append({'draw': order, 'semantic_id': mesh['semantic_id'], 'token': token_map[mesh['semantic_id']],
                            'index_start': index_count + start, 'index_count': count, 'material': material,
                            'mirrored': bool(mirror), 'source_group_order': order})
        vertex_count += len(position); index_count += faces.size
    if vertex_count > MAX_VERTICES or index_count > MAX_INDICES or not 1 <= len(draws) <= MAX_DRAWS:
        raise ValueError('Complete vertex/index/draw inventory exceeds its finite budget or has no draws')
    vertex = np.concatenate(vertices); index = np.concatenate(indices)
    camera = request.get('camera', {})
    view_projection = _matrix(camera.get('view_projection', np.eye(4)), 'view projection')
    camera_position = _float_array(camera.get('position', [0, 0, 2]), (3,), 'camera position')
    lighting = request.get('lighting', {})
    light_direction = _float_array(lighting.get('direction', [0, 0, -1]), (3,), 'light direction')
    length = np.linalg.norm(light_direction)
    if length <= 1e-12: raise ValueError('Light direction must be defined')
    light_direction /= length
    light_color = _float_array(lighting.get('radiance', [1, 1, 1]), (3,), 'light radiance')
    ambient = float(lighting.get('ambient', .05))
    if np.any(light_color < 0) or not math.isfinite(ambient) or not 0 <= ambient <= 1000000:
        raise ValueError('Lighting radiance must be finite and nonnegative')
    background = _float_array(request.get('background', [0, 0, 0, 0]), (4,), 'background')
    if np.any(background < 0) or background[3] > 1: raise ValueError('Background must be straight linear RGBA')
    background[:3] *= background[3]
    frame = (view_projection.tobytes() + struct.pack('<4f', *light_direction, 0) + struct.pack('<4f', *light_color, 0)
             + struct.pack('<4f', *camera_position, ambient) + struct.pack('<4I', width, height, capacity, max_layers)
             + background.tobytes())
    assert len(frame) == 144
    header = INPUT_MAGIC + struct.pack('<14I', 1, width, height, vertex_count, index_count, len(draws),
                                      len(textures), capacity, max_layers, 144, 32, 128, len(materials), 0)
    payload = header + frame + vertex.tobytes() + index.tobytes() + b''.join(instances) + np.asarray(draws, dtype='<u4').tobytes()
    for texture in textures:
        levels = texture['levels']; height0, width0 = levels[0].shape[:2]
        payload += struct.pack('<4I', width0, height0, len(levels), sum(level.size for level in levels))
        payload += b''.join(level.tobytes() for level in levels)
    texture_bytes = sum(sum(level.nbytes for level in texture['levels']) for texture in textures)
    # Includes input ownership, upload/default copies, 64-KiB texture alignment,
    # MRT/DSV, exact node pool, resolved buffers and readback, plus driver allowance.
    known = 3 * len(payload) + capacity * 48 + width * height * 176 + 32 * 65536 + 2 * texture_bytes
    if known != preflight_bytes:
        raise ValueError('Prepared native allocations differ from the admitted logical input counts')
    driver_allowance = 192000000
    if known + driver_allowance > WORKER_RAM:
        raise ValueError('Raster resources exceed the admitted worker RAM allocation budget')
    return {'payload': payload, 'material_body': material_body, 'materials': materials, 'textures': textures,
            'vertices': vertex, 'indices': index, 'instances': instances, 'draws': draws, 'frame': frame,
            'width': width, 'height': height, 'fragment_capacity': capacity, 'max_layers': max_layers,
            'lineage': lineage, 'semantic_tokens': token_map,
            'input_sha256': hashlib.sha256(payload).hexdigest(), 'material_body_sha256': hashlib.sha256(material_body.encode()).hexdigest(),
            'generation': {key: request[key + '_generation'] for key in ('scene', 'materials')},
            'resource_contract': {'worker_reserved_ram_bytes': WORKER_RAM, 'known_native_allocation_bytes': known,
                                  'allocation_preflight': 'complete geometry, draws and texture mips before array copies and pixel decoding',
                                  'driver_and_compiler_allowance_bytes': driver_allowance,
                                  'resident_monitor': 'sampled, not an OS allocation guarantee'}}


def _worker(root):
    root = Path(root); path = root / 'runtime/bin/imaginery-gpu-raster.exe'
    if platform.system() != 'Windows' or not path.is_file():
        raise RuntimeError('The owned Windows Direct3D12 raster worker is unavailable')
    identity = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    if identity.get('schema') != 'imaginery.native-raster-build.v1' or identity.get('executable_sha256') != file_sha256(path):
        raise ValueError('Native raster executable does not match its build identity')
    for relative, sha in identity['source_files'].items():
        if file_sha256(root / relative) != sha:
            raise ValueError('Native raster source or shader changed after its build')
    return path, identity


def probe(root):
    path, identity = _worker(root)
    result = subprocess.run([str(path), '--probe'], capture_output=True, text=True, timeout=30, check=True)
    return {**json.loads(result.stdout), 'build_identity': identity}


def execute(request, root, *, output_dir=None):
    checked = prepare(request); path, build = _worker(root)
    backend = request.get('backend', 'd3d12')
    if backend not in {'d3d12', 'd3d12_warp'}:
        raise ValueError('Choose actual physical D3D12 or the explicit software WARP substrate')
    timeout = float(request.get('timeout_seconds', 120))
    if not math.isfinite(timeout) or not 0 < timeout <= 300:
        raise ValueError('Native raster timeout must be positive, finite and at most 300 seconds')
    template = (Path(root) / 'app/imaginery/shaders/raster.hlsl').read_text(encoding='utf-8')
    if template.count('// OWNED_MATERIAL_BODY') != 1:
        raise ValueError('Raster shader template has no unique material compilation site')
    shader_text = template.replace('// OWNED_MATERIAL_BODY', checked['material_body'])
    started = time.perf_counter(); peak = 0
    with tempfile.TemporaryDirectory(prefix='imaginery-raster-') as folder:
        folder = Path(folder); input_path = folder / 'input.bin'; output_path = folder / 'output.bin'; shader = folder / 'raster.hlsl'
        input_path.write_bytes(checked['payload']); shader.write_text(shader_text, encoding='utf-8')
        from .process_utils import process_group_options, terminate_process_tree
        from .resource_pool import admitted, resident_bytes
        budget = checked['resource_contract']['worker_reserved_ram_bytes']
        with admitted({'cpu': 1, 'ram_bytes': budget}, label='native:gpu.raster') as lease:
            worker = subprocess.Popen([str(path), str(input_path), str(output_path), str(shader), backend],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **process_group_options())
            deadline = time.monotonic() + timeout
            try:
                lease.bind_process(worker.pid, owns_process_group=True)
                while True:
                    resident = resident_bytes(worker.pid); peak = max(peak, resident or 0)
                    if resident is not None and resident > budget: raise MemoryError('Native raster exceeded its admitted RAM')
                    if time.monotonic() > deadline: raise TimeoutError('Native raster exceeded its execution deadline')
                    try: stdout, stderr = worker.communicate(timeout=.025); break
                    except subprocess.TimeoutExpired: continue
            except BaseException:
                terminate_process_tree(worker); worker.communicate(); raise
            finally:
                lease.measured(pid=worker.pid, peak_rss_bytes=peak)
        if worker.returncode or not output_path.is_file():
            raise RuntimeError('Native raster failed: ' + stderr[-3000:])
        native = json.loads(stdout); raw = output_path.read_bytes()
    width, height = checked['width'], checked['height']; pixels = width * height
    if len(raw) != 40 + pixels * 40 or raw[:8] != OUTPUT_MAGIC:
        raise ValueError('Raster output ABI or complete readback length is invalid')
    version, ow, oh, incomplete, used, overflow, maximum, reserved = struct.unpack_from('<8I', raw, 8)
    if (version, ow, oh, reserved) != (1, width, height, 0):
        raise ValueError('Raster output dimensions or ABI differ from the owned input')
    hardware = native.get('hardware_gpu') is True; adapter = native.get('adapter', {})
    if hardware and (adapter.get('software_flag') or (adapter.get('vendor_id'), adapter.get('device_id')) == (0x1414, 0x8c)):
        raise ValueError('Native adapter identity contradicts physical GPU execution')
    if backend == 'd3d12' and not hardware:
        raise ValueError('A physical GPU request was substituted by software')
    if native.get('fence_completed', 0) < native.get('fence_submitted', 1) or native.get('readback_after_fence') is not True:
        raise ValueError('Raster output was not read after the native fence')
    receipt = {'input_sha256': checked['input_sha256'], 'output_sha256': hashlib.sha256(raw).hexdigest(),
               'shader_sha256': hashlib.sha256(shader_text.encode()).hexdigest(), 'build_identity': build, 'native': native,
               'proof_domains': ['actualCPU', 'native'] + (['gpu'] if hardware else []),
               'generation': checked['generation'], 'semantic_tokens': checked['semantic_tokens'], 'draw_lineage': checked['lineage'],
               'fragments': {'allocated': used, 'capacity': checked['fragment_capacity'], 'overflow': overflow,
                             'max_per_pixel': maximum, 'admitted_max_per_pixel': checked['max_layers']},
               'texture_identities': [{key: value for key, value in texture.items() if key != 'levels'} for texture in checked['textures']],
               'material_bodies': checked['materials'], 'resource_contract': checked['resource_contract'],
               'peak_worker_rss_bytes': peak, 'wall_seconds': time.perf_counter() - started,
               'profiles': {'geometry': 'static indexed triangles with per-draw instances', 'samples_per_pixel': 1,
                            'lighting': 'directional GGX and explicit ambient; no physical indirect transport',
                            'color': 'scene-linear associated RGBA32F', 'texture_filter': 'bilinear clamp, explicit mip LOD',
                            'transparency': 'complete bounded per-pixel lists, descending depth then draw/primitive order',
                            'depth': 'D3D clip z in [0,w], D32_FLOAT, LESS for opaque and LESS_EQUAL transparent'}}
    if incomplete or overflow or used > checked['fragment_capacity'] or maximum > checked['max_layers']:
        return {'schema': SCHEMA, 'status': 'incomplete', 'reason': 'exact_fragment_capacity_exceeded', 'receipt': receipt}
    color = np.frombuffer(raw, '<f4', pixels * 4, 40).reshape(height, width, 4)
    normal_depth = np.frombuffer(raw, '<f4', pixels * 4, 40 + pixels * 16).reshape(height, width, 4)
    tokens = np.frombuffer(raw, '<u4', pixels, 40 + pixels * 32).reshape(height, width)
    counts = np.frombuffer(raw, '<u4', pixels, 40 + pixels * 36).reshape(height, width)
    if not np.isfinite(color).all() or not np.isfinite(normal_depth).all() or np.any(color[..., 3] < 0) or np.any(color[..., 3] > 1):
        raise ValueError('Native raster returned invalid finite linear/alpha output')
    if np.any(tokens > len(checked['semantic_tokens'])) or int(counts.sum(dtype=np.uint64)) != used:
        raise ValueError('Raster semantic identity or complete fragment accounting is invalid')
    for texture in checked['textures']:
        if texture['source'] and file_sha256(texture['source']['path']) != texture['source']['sha256']:
            raise ValueError('Texture dependency changed before raster publication')
    result = {'schema': SCHEMA, 'status': 'completed', 'color': color.tolist(),
              'normal_depth': normal_depth.tolist(), 'object_ids': tokens.tolist(),
              'fragment_counts': counts.tolist(), 'receipt': receipt}
    if output_dir is not None:
        output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / 'input.bin').write_bytes(checked['payload']); (output_dir / 'output.bin').write_bytes(raw)
        (output_dir / 'raster.hlsl').write_text(shader_text, encoding='utf-8')
        atomic_json(output_dir / 'result.json', result); result['receipt_path'] = str(output_dir / 'result.json')
    return result

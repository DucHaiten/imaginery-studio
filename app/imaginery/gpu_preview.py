"""Compile a source snapshot into the finite raster-preview contract.

This preview has directional GGX lighting, explicit ambient and a constant
background. It is not a path-traced frame or a source of temporal motion AOVs.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
from pathlib import Path
import uuid

import numpy as np

from .store import atomic_json, digest


class PreviewProfileError(ValueError):
    route = 'render.start'


def _finite(value, name, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name+' must be a finite number')
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise ValueError(name+' is outside the supported preview range')
    return float(value)


def preview_camera(camera, width, height):
    """Map the Studio pixel-centre camera to D3D z in [0,w]."""
    from .reconstruction import camera_model
    for key in ('aperture_radius', 'distortion', 'chromatic_aberration', 'shutter'):
        if camera.get(key, 0):
            raise PreviewProfileError('Raster preview does not evaluate camera '+key)
    if camera.get('width', width) != width or camera.get('height', height) != height:
        raise PreviewProfileError('Calibrated camera dimensions must match the preview target')
    model = camera_model(camera, width, height)
    if any(model['distortion_coefficients']):
        raise PreviewProfileError('Raster preview needs an undistorted camera')
    near = _finite(camera.get('near_clip', model['near_m']), 'near clip', 0.000001)
    far = _finite(camera.get('far_clip', 1000), 'far clip', near)
    if far <= near:
        raise ValueError('Far clip must be greater than near clip')
    projection = np.zeros((4, 4), dtype=float)
    projection[0, 0] = 2*model['fx']/width
    projection[1, 1] = -2*model['fy']/height
    offsets = [2*(model['cx']+.5)/width-1, 1-2*(model['cy']+.5)/height]
    if model['projection'] == 'perspective':
        projection[0, 2], projection[1, 2] = offsets
        projection[2, 2], projection[2, 3], projection[3, 2] = far/(far-near), -far*near/(far-near), 1
    else:
        projection[0, 3], projection[1, 3] = offsets
        projection[2, 2], projection[2, 3], projection[3, 3] = 1/(far-near), -near/(far-near), 1
    world_to_camera = np.asarray(model['world_to_camera'])
    return {'view_projection': (projection @ world_to_camera).tolist(),
            'position': np.linalg.inv(world_to_camera)[:3, 3].tolist()}, model


def _material(material, project, textures, texture_index):
    kind = material.get('type', 'principled')
    if kind not in {'principled', 'diffuse'}:
        raise PreviewProfileError('Raster preview material type is unsupported: '+str(kind))
    for key in ('transmission', 'clearcoat', 'anisotropic', 'sheen', 'subsurface', 'emission_strength'):
        if material.get(key, 0):
            raise PreviewProfileError('Raster preview does not evaluate material '+key)
    if material.get('fields') or material.get('layers') or material.get('displacement'):
        raise PreviewProfileError('Raster preview requires baked, single-layer material inputs')
    native = material.get('native', {})
    if set(native)-{'two_sided'}:
        raise PreviewProfileError('Raster preview does not consume native material overrides')
    ior = _finite(material.get('ior', 1.5), 'material ior', 1)
    if kind == 'principled' and not math.isclose(ior, 1.5, rel_tol=0, abs_tol=1e-8):
        raise PreviewProfileError('Raster GGX profile requires IOR 1.5')
    maps = material.get('textures', {})
    if set(maps)-{'base_color'}:
        raise PreviewProfileError('Raster preview only consumes a base_color map')
    factors = material.get('texture_factors', {})
    if set(factors)-{'base_color'}:
        raise PreviewProfileError('Raster preview only consumes a base_color texture factor')
    opacity = _finite(material.get('opacity', 1), 'opacity', 0, 1)
    base = np.asarray(material.get('base_color', [.5, .5, .5]), dtype=float)
    if base.shape != (3,) or not np.isfinite(base).all() or np.any((base < 0) | (base > 1)):
        raise ValueError('Raster reflectance requires three linear components in [0,1]')
    uv_transform = {'scale': [1, 1], 'offset': [0, 0], 'rotation': 0}
    if maps.get('base_color'):
        spec = maps['base_color']; spec = {'path': spec} if isinstance(spec, str) else copy.deepcopy(spec)
        if set(spec)-{'path', 'sha256', 'color_space', 'uv_scale', 'uv_offset', 'uv_rotation', 'wrap', 'filter'}:
            raise PreviewProfileError('Unknown raster texture property')
        if spec.get('wrap', 'repeat') != 'clamp' or spec.get('filter', 'bilinear') != 'bilinear':
            raise PreviewProfileError('Raster texture profile requires explicit clamp and bilinear filtering')
        path = Path(spec['path']); path = path if path.is_absolute() else project/path
        path = path.resolve(strict=True); sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if spec.get('sha256', sha) != sha:
            raise ValueError('Preview texture dependency changed')
        transfer = str(spec.get('color_space', 'sRGB')).lower()
        if transfer not in {'linear', 'srgb'}:
            raise PreviewProfileError('Unknown preview texture transfer')
        key = (str(path), sha, transfer)
        if key not in texture_index:
            texture_index[key] = len(textures)
            textures.append({'path': str(path), 'sha256': sha, 'transfer': transfer,
                             'association': 'straight', 'semantic': 'color'})
        factor = np.asarray(factors.get('base_color', [1, 1, 1]), dtype=float)
        if factor.shape == ():
            factor = np.repeat(factor, 3)
        if factor.shape != (3,) or not np.isfinite(factor).all() or np.any((factor < 0) | (factor > 1)):
            raise PreviewProfileError('Preview texture factor must be RGB in [0,1]')
        closure = {'op': 'multiply', 'a': {'op': 'texture', 'index': texture_index[key], 'lod': 0},
                   'b': {'op': 'constant', 'rgba': [*factor.tolist(), opacity]}}
        uv_transform = {'scale': spec.get('uv_scale', material.get('texture_scale', [1, 1])),
                        'offset': spec.get('uv_offset', material.get('texture_offset', [0, 0])),
                        'rotation': spec.get('uv_rotation', 0)}
    else:
        closure = {'op': 'constant', 'rgba': [*base.tolist(), opacity]}
    # Both source types have an explicitly named raster approximation. A
    # diffuse source uses the same bounded GGX closure with metalness zero.
    rough = _finite(material.get('roughness', .5), 'roughness', .04, 1)
    metal = _finite(material.get('metallic', 0), 'metallic', 0, 1)
    if kind == 'diffuse':
        metal = 0
    return {'closure': {'op': 'standard', 'base': closure, 'roughness': rough, 'metalness': metal}}, uv_transform


def raster_request(snapshot, project_dir, settings=None):
    """Return (complete low-level request, source/profile mapping), without GPU work."""
    from .assets import _read_mesh_source
    from .meshes import active_geometry_parts, primitive_mesh_arrays, validate_mesh_arrays
    from .physics import scene_transforms, matrix
    settings = dict(settings or {}); project = Path(project_dir).resolve()
    width, height = settings.get('width', 640), settings.get('height', 360)
    for name, value in (('width', width), ('height', height)):
        if type(value) is not int or not 2 <= value <= 4096:
            raise ValueError(name+' must be an integer in [2,4096]')
    camera, model = preview_camera(snapshot['camera'], width, height)
    if snapshot.get('volumes') or snapshot.get('medium'):
        raise PreviewProfileError('Raster preview does not evaluate participating media')
    environment = snapshot.get('environment', {})
    if environment.get('type', 'constant') != 'constant':
        raise PreviewProfileError('Raster preview supports a constant background only')
    strength = _finite(environment.get('strength', 1), 'environment strength', 0)
    background = np.asarray(environment.get('color', [0, 0, 0]), dtype=float)*strength
    if background.shape != (3,) or not np.isfinite(background).all() or np.any(background < 0):
        raise ValueError('Preview background must be finite nonnegative RGB')
    lights = [light for light in snapshot.get('lights', []) if light.get('enabled', True)]
    if len(lights) > 1 or any(light.get('type', 'area') != 'directional' for light in lights):
        raise PreviewProfileError('Raster preview supports at most one directional light; use render.start for this scene')
    lighting = {'direction': [0, 0, -1], 'radiance': [0, 0, 0], 'ambient': _finite(settings.get('ambient', 0), 'ambient', 0, 1000000)}
    if lights:
        light = lights[0]
        direction = matrix(light)[:3, :3] @ np.array([0, 0, 1.])
        power = _finite(light.get('intensity', 1), 'light intensity', 0)
        color = np.asarray(light.get('color', [1, 1, 1]), dtype=float)*power
        if color.shape != (3,) or not np.isfinite(color).all() or np.any(color < 0):
            raise ValueError('Preview light must have finite nonnegative RGB')
        lighting.update(direction=direction.tolist(), radiance=color.tolist())
    transforms, visible = scene_transforms(snapshot)
    materials, textures, meshes, lineage, texture_index, material_cache = [], [], [], [], {}, {}
    for entity in snapshot['entities']:
        if not visible[entity['id']]:
            continue
        if entity.get('medium') or entity.get('interior') or entity['kind'] == 'curves':
            raise PreviewProfileError('Raster preview requires triangle geometry without media')
        for index, part in enumerate(active_geometry_parts(entity)):
            if part.get('path'):
                path = Path(part['path']); path = path if path.is_absolute() else project/path
                if path.suffix.lower() not in {'.ply', '.obj'}:
                    raise PreviewProfileError('Raster snapshot adapter supports PLY/OBJ triangle parts only')
                arrays = _read_mesh_source(path)
            elif entity['kind'] in {'box', 'sphere', 'cylinder', 'rectangle', 'disk'}:
                arrays = primitive_mesh_arrays(entity['kind'], entity.get('params', {}))
            else:
                raise PreviewProfileError('Raster preview requires compiled geometry: '+entity['id'])
            checked = validate_mesh_arrays(*arrays)
            mid = part.get('material') or entity.get('material', 'default')
            if mid not in snapshot['materials']:
                raise ValueError('Preview material is missing: '+str(mid))
            if mid not in material_cache:
                body, uv_transform = _material(snapshot['materials'][mid], project, textures, texture_index)
                material_cache[mid] = (len(materials), uv_transform)
                materials.append(body)
            slot, uv_transform = material_cache[mid]
            uv = checked['uv']
            if snapshot['materials'][mid].get('textures', {}).get('base_color'):
                if uv is None:
                    raise PreviewProfileError('Textured preview geometry needs authored UV coordinates')
                scale, offset = np.asarray(uv_transform['scale'], dtype=float), np.asarray(uv_transform['offset'], dtype=float)
                if scale.shape != (2,) or offset.shape != (2,) or not np.isfinite([scale, offset]).all():
                    raise ValueError('Preview UV transform must be finite')
                angle = math.radians(_finite(uv_transform['rotation'], 'UV rotation'))
                rotation = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
                uv = (uv*scale) @ rotation.T + offset
            pid = str(part.get('id', index))
            semantic_id = digest({'entity': entity['id'], 'part': pid})
            mesh = {'semantic_id': semantic_id, 'positions': checked['vertices'].tolist(),
                    'faces': checked['faces'].tolist(), 'material': slot, 'transform': transforms[entity['id']].tolist(),
                    'cull': 'none' if snapshot['materials'][mid].get('native', {}).get('two_sided', True) else 'back'}
            if checked['normals'] is not None:
                mesh['normals'] = checked['normals'].tolist()
            if uv is not None:
                mesh['uv'] = uv.tolist()
            meshes.append(mesh); lineage.append({'semantic_id': semantic_id, 'entity_id': entity['id'], 'part_id': pid, 'material_id': mid})
    if not meshes:
        raise PreviewProfileError('Raster preview requires at least one visible triangle part')
    scene_hash = digest({'meshes': meshes, 'camera': camera, 'lighting': lighting, 'background': background.tolist()})
    material_hash = digest({'materials': materials, 'textures': textures})
    request = {'width': width, 'height': height, 'camera': camera, 'lighting': lighting,
               'background': [*background.tolist(), 1], 'meshes': meshes, 'materials': materials, 'textures': textures,
               'scene_generation': int(scene_hash[:8], 16), 'expected_scene_generation': int(scene_hash[:8], 16),
               'materials_generation': int(material_hash[:8], 16), 'expected_materials_generation': int(material_hash[:8], 16),
               'backend': settings.get('backend', 'd3d12')}
    for key in ('fragment_capacity', 'max_layers_per_pixel', 'timeout_seconds'):
        if key in settings:
            request[key] = settings[key]
    if request['backend'] not in {'d3d12', 'd3d12_warp'}:
        raise ValueError('Preview backend must be d3d12 or d3d12_warp')
    from .gpu_raster import prepare
    packed = prepare(request)
    audit = {'schema': 'imaginery.snapshot-raster-adapter.v1', 'source_id': snapshot.get('id'),
             'revision': snapshot.get('revision'), 'scene_content_sha256': scene_hash,
             'materials_content_sha256': material_hash, 'packed_input_sha256': packed['input_sha256'],
             'camera': model, 'mesh_lineage': lineage, 'semantic_tokens': packed['semantic_tokens'],
             'profile': {'geometry': 'compiled static triangles at the requested snapshot time',
                         'lighting': 'directional GGX approximation plus explicitly supplied scalar ambient',
                         'environment': 'constant background only; no environment illumination',
                         'transport': 'no shadows, indirect light, refraction, DOF or shutter integration',
                         'outputs': 'associated linear RGBA; world normal/D3D depth; per-part semantic token',
                         'temporal_guides': False, 'path_traced_frame': False}}
    return request, audit


def dispatch_preview(service, args):
    allowed = {'width', 'height', 'backend', 'time', 'ambient', 'prepare_only', 'fragment_capacity',
               'max_layers_per_pixel', 'timeout_seconds', 'expected_revision'}
    if set(args)-allowed:
        raise ValueError('Unknown snapshot raster preview option')
    if type(args.get('prepare_only', False)) is not bool:
        raise ValueError('prepare_only must be boolean')
    from .snapshot import prepare_snapshot
    from .provenance import freeze_source, verify_retained, source_basis
    source = service.store.snapshot()
    if args.get('expected_revision', source['revision']) != source['revision']:
        from .store import RevisionConflict
        raise RevisionConflict('Preview source revision changed')
    time = args.get('time')
    if time is not None:
        time = _finite(time, 'preview time', 0)
    folder = service.store.project_dir/'history'/'gpu-preview'/uuid.uuid4().hex
    retained = freeze_source(source, service.store.project_dir, folder/'source')
    compiled = prepare_snapshot(retained['source'], service.store.project_dir, time=time)
    retained_compiled = freeze_source(compiled, service.store.project_dir, folder/'compiled')
    request, audit = raster_request(retained_compiled['source'], service.store.project_dir, args)
    atomic_json(folder/'request.json', request); atomic_json(folder/'adapter.json', audit)
    result = {'schema': 'imaginery.gpu-raster-preview.v1', 'status': 'prepared',
              'source_id': source['id'], 'revision': source['revision'], 'width': request['width'], 'height': request['height'],
              'input_basis': retained['basis'], 'adapter': audit,
              'paths': {'request': str(folder/'request.json'), 'adapter': str(folder/'adapter.json'),
                        'metadata': str(folder/'preview.json')}, 'execution': 'not_run'}
    if not args.get('prepare_only', False):
        from .gpu_raster import execute
        root = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[2]))
        native = execute(request, root, output_dir=folder/'native')
        if native['receipt']['input_sha256'] != audit['packed_input_sha256']:
            raise ValueError('Preview execution input changed after compilation')
        result.update(status=native['status'], receipt=native['receipt'], execution='native_readback')
        result['paths']['native_result'] = str(folder/'native'/'result.json')
        if native['status'] == 'completed':
            from .renderer import display_rgba
            from PIL import Image
            color = np.asarray(native['color'], dtype=np.float32)
            pixels = display_rgba(color[:, :, :3], color[:, :, 3], compiled['camera'], seed=int(source.get('seed', 0)))
            Image.fromarray(pixels).save(folder/'preview.png')
            result['paths']['preview'] = str(folder/'preview.png')
        else:
            # The low-level provider deliberately does not publish partial color.
            atomic_json(folder/'native'/'result.json', native)
            result['reason'] = native.get('reason')
    verify_retained(retained['manifest_path']); verify_retained(retained_compiled['manifest_path'])
    service.store.refresh()
    result['is_current'] = source_basis(service.store.snapshot(), service.store.project_dir)['fingerprint'] == retained['basis']['fingerprint']
    atomic_json(folder/'preview.json', result)
    return result

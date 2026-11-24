"""Independently consume every static PLY part in an asset delivery.

The geometry verifier decodes PLY through Trimesh, binary glTF accessors through
pygltflib/NumPy, and the complete GLB scene independently through Trimesh. Bound
material coordinates are read from the validated retained SurfaceDomain, never
from a compiled consumer receipt. Unbound parts keep their authored PLY UVs.

The portable consumer restores the exact archive into a new directory and
launches an ordinary StudioService in a fresh interpreter to render it. This
proves portable scene consumption, not active authoring-session relocation or
visual acceptance. The original project and all supplied exports are read only.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import traceback
import zipfile
import zlib

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
CONVERSION = np.array([[1., 0., 0., 0.], [0., 0., 1., 0.],
                       [0., -1., 0., 0.], [0., 0., 0., 1.]])
DEFAULT_TOLERANCES = {'world_position_m': .000002, 'uv_unitless': .0000001,
                      'transform_abs': .000000001, 'normal_component': .000001}
DEFAULT_SETTINGS = {'width': 384, 'height': 384, 'spp': 64,
                    'batch_spp': 16, 'denoise': True}


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def sha(path):
    signature = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            signature.update(chunk)
    return signature.hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def file_record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha(path)}


def array_record(value, dtype=None):
    if value is None:
        return None
    array = np.ascontiguousarray(value, dtype=dtype)
    return {'shape': list(array.shape), 'dtype': array.dtype.str,
            'sha256': hashlib.sha256(array.tobytes()).hexdigest()}


def compare_values(actual, expected, tolerance, *, vectors=False):
    actual, expected = np.asarray(actual), np.asarray(expected)
    if actual.shape != expected.shape:
        return {'passed': False, 'actual_shape': list(actual.shape), 'expected_shape': list(expected.shape),
                'maximum_error': None, 'tolerance': tolerance}
    finite = bool(np.isfinite(actual).all() and np.isfinite(expected).all())
    difference = actual.astype(float) - expected.astype(float)
    error = float(np.max(np.linalg.norm(difference, axis=-1) if vectors else abs(difference))) if finite and actual.size else None
    return {'passed': finite and error is not None and error <= tolerance,
            'maximum_error': error, 'tolerance': tolerance}


def source_geometry(source, root, *, retain=None, resolve_domains=True):
    """Read all visible authored PLY parts and evaluate source ancestry directly."""
    from trimesh.exchange.ply import load_ply
    from trimesh.transformations import euler_matrix
    root = Path(root).resolve()
    entities = {row['id']: row for row in source['entities']}
    if len(entities) != len(source['entities']):
        raise ValueError('Source contains duplicate entity IDs')
    if source.get('units') != 'm' or source.get('up_axis') != 'Z':
        raise ValueError('Consumer requires the declared metre, Z-up source coordinates')
    if source.get('actors') or source.get('timeline', {}).get('tracks') or source.get('timeline', {}).get('clips'):
        raise ValueError('Static asset consumer does not evaluate actor deformation or animated source time')
    matrices, visibility = {}, {}

    def transform(identity, stack=()):
        if identity in stack or identity not in entities:
            raise ValueError('Source has a missing parent or a hierarchy cycle')
        if identity not in matrices:
            entity = entities[identity]
            local = euler_matrix(*np.radians(entity.get('rotation', [0, 0, 0])), axes='sxyz')
            local[:3, :3] *= np.asarray(entity.get('scale', [1, 1, 1]))[None, :]
            local[:3, 3] = entity.get('position', [0, 0, 0])
            parent = entity.get('parent')
            world = transform(parent, (*stack, identity))[1] @ local if parent else local.copy()
            if not np.isfinite(world).all() or abs(np.linalg.det(world[:3, :3])) < .000000000000001:
                raise ValueError('Source contains a nonfinite or singular transform')
            visibility[identity] = bool(entity.get('visible', True)) and (visibility[parent] if parent else True)
            matrices[identity] = (local, world)
        return matrices[identity]

    rows = {}
    for identity, entity in entities.items():
        local, world = transform(identity)
        if not visibility[identity]:
            continue
        geometry = entity.get('geometry') or {}
        uses_parts = bool(geometry.get('parts')) and geometry.get('render_parts') is not False
        parts = geometry['parts'] if uses_parts else [geometry]
        for part in parts:
            path = (root / str(part.get('path', ''))).resolve()
            if entity.get('kind') != 'mesh' or path.suffix.lower() != '.ply' or not path.is_file():
                raise ValueError('Every visible source part must be an explicit native PLY: ' + identity)
            if not path.is_relative_to(root):
                raise ValueError('Source PLY is outside its declared project root: ' + str(path))
            payload = path.read_bytes()
            file_sha = hashlib.sha256(payload).hexdigest()
            declared = part.get('artifact_sha256') or part.get('sha256')
            if declared is not None and declared != file_sha:
                raise ValueError('Source PLY differs from its declared hash: ' + identity)
            decoded = load_ply(io.BytesIO(payload), fix_texture=False, skip_materials=True)
            vertex = decoded['metadata']['_ply_raw']['vertex']
            names = set(vertex['properties'])
            uv = None
            for u, v in (('u', 'v'), ('s', 't'), ('texture_u', 'texture_v')):
                if u in names or v in names:
                    if not {u, v} <= names:
                        raise ValueError('Incomplete source UV coordinates: ' + identity)
                    uv = np.column_stack((vertex['data'][u], vertex['data'][v]))
                    break
            vertices, faces = np.asarray(decoded['vertices']), np.asarray(decoded['faces'])
            if (vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all()
                    or faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
                    or faces.min() < 0 or faces.max() >= len(vertices)
                    or len(faces) != decoded['metadata']['_ply_raw']['face']['length']):
                raise ValueError('Invalid or nontriangle source geometry: ' + identity)
            if uv is not None and (uv.shape != (len(vertices), 2) or not np.isfinite(uv).all()):
                raise ValueError('Invalid source UV coordinates: ' + identity)
            normals = (np.column_stack([vertex['data'][name] for name in ('nx', 'ny', 'nz')])
                       if {'nx', 'ny', 'nz'} <= names else None)
            if normals is not None and (normals.shape != vertices.shape or not np.isfinite(normals).all()):
                raise ValueError('Invalid source normals: ' + identity)
            presentation_uv = uv
            domain = None
            if part.get('surface_domain') is not None:
                from imaginery.surface_domain import read_surface_domain
                document = read_surface_domain(root, part['surface_domain'], entity_id=identity,
                    part_id=part.get('id'), mesh_ref={'path': str(path), 'sha256': file_sha, 'immutable': True})
                material_uv = np.asarray(document['uv_m'], dtype=np.float32)
                if material_uv.shape != (len(vertices), 2) or not np.isfinite(material_uv).all():
                    raise ValueError('Invalid retained material coordinates: ' + identity)
                domain = {'domain_id': document['domain_id'], 'owner': document['owner'],
                          'generation': document['generation'], 'chart_ids': document['chart_ids'],
                          'face_chart_ids': document['face_chart_ids'],
                          'metric_uv': array_record(material_uv, '<f4')}
                if resolve_domains:
                    uv = material_uv
            binding = (identity, part.get('id'))
            if binding in rows:
                raise ValueError('Source part IDs are not unique: ' + str(binding))
            retained_path = None
            if retain is not None:
                retained_path = Path(retain) / (file_sha + '.ply')
                retained_path.parent.mkdir(parents=True, exist_ok=True)
                retained_path.write_bytes(payload)
            rows[binding] = {'entity_id': identity, 'part_id': part.get('id'), 'parent_id': entity.get('parent'),
                             'name': entity.get('name'), 'local': local, 'world': world,
                             'face_normals': bool(part.get('face_normals', False)),
                             'material_id': (part.get('material') if uses_parts else None) or entity.get('material'),
                             'vertices': vertices, 'faces': faces, 'normals': normals,
                             'uv': uv, 'presentation_uv': presentation_uv, 'surface_domain': domain,
                             'file': file_record(path),
                             'retained_path': str(retained_path) if retained_path else None}
    if not rows:
        raise ValueError('Static asset consumer requires at least one visible PLY part')
    return rows


def source_record(row):
    return {key: row[key] for key in ('entity_id', 'part_id', 'parent_id', 'material_id', 'file', 'retained_path')} | {
        'local_transform': row['local'].tolist(), 'world_transform': row['world'].tolist(),
        'vertices': array_record(row['vertices'], '<f4'), 'faces': array_record(row['faces'], '<u4'),
        'normals': array_record(row['normals'], '<f4'),
        'normal_policy': 'geometric_face_corners' if row['face_normals'] else 'stored_vertex_normals',
        'uv': array_record(row['uv'], '<f4'),
        'presentation_uv': array_record(row['presentation_uv'], '<f4'),
        'surface_domain': row['surface_domain']}


def accessor(gltf, index):
    """Decode actual retained binary buffer bytes, including accessor stride."""
    if index is None:
        raise ValueError('Required GLB accessor is absent')
    value = gltf.accessors[index]
    if value.sparse is not None or value.normalized or value.bufferView is None:
        raise ValueError('Sparse/normalized/accessor-only data needs another consumer profile')
    view = gltf.bufferViews[value.bufferView]
    if view.buffer != 0 or gltf.buffers[0].uri is not None:
        raise ValueError('Consumer requires one retained binary GLB buffer')
    components = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[value.type]
    dtype = np.dtype({5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[value.componentType])
    item_bytes = components * dtype.itemsize
    stride = view.byteStride or item_bytes
    offset = (view.byteOffset or 0) + (value.byteOffset or 0)
    end = offset + (value.count - 1) * stride + item_bytes
    payload = gltf.binary_blob()
    if (value.count <= 0 or stride < item_bytes or stride % dtype.itemsize
            or offset < (view.byteOffset or 0) or end > (view.byteOffset or 0) + view.byteLength
            or end > len(payload) or end > gltf.buffers[0].byteLength):
        raise ValueError('GLB accessor exceeds its declared binary buffer view')
    return np.ndarray((value.count, components), dtype=dtype, buffer=payload,
                      offset=offset, strides=(stride, dtype.itemsize)).copy()


def gltf_nodes(gltf):
    from trimesh.transformations import quaternion_matrix
    if len(gltf.scenes) != 1:
        raise ValueError('Static asset delivery must contain exactly one declared scene')
    visited, rows = set(), {}

    def visit(index, parent_index=None, parent_matrix=None):
        if index in visited:
            raise ValueError('GLB node is repeated or its hierarchy contains a cycle')
        visited.add(index)
        node = gltf.nodes[index]
        if node.matrix:
            if node.translation or node.rotation or node.scale:
                raise ValueError('GLB node declares both matrix and TRS transforms')
            local = np.asarray(node.matrix, dtype=float).reshape(4, 4, order='F')
        else:
            q = node.rotation or [0, 0, 0, 1]
            if abs(np.linalg.norm(q) - 1) > .000001:
                raise ValueError('GLB node quaternion is not normalized')
            local = quaternion_matrix([q[3], *q[:3]])
            local[:3, :3] *= np.asarray(node.scale or [1, 1, 1])[None, :]
            local[:3, 3] = node.translation or [0, 0, 0]
        world = (parent_matrix if parent_matrix is not None else np.eye(4)) @ local
        if not np.isfinite(world).all() or not np.allclose(local[3], [0, 0, 0, 1], atol=0, rtol=0):
            raise ValueError('GLB transform is nonfinite or nonaffine')
        rows[index] = {'node': node, 'local': local, 'world': world, 'parent_index': parent_index}
        for child in node.children or []:
            visit(child, index, world)

    for index in gltf.scenes[gltf.scene or 0].nodes:
        visit(index)
    if visited != set(range(len(gltf.nodes))):
        raise ValueError('GLB contains inactive nodes outside its delivered scene')
    return rows


def trimesh_instances(path):
    import trimesh
    scene = trimesh.load_scene(path, process=False, maintain_order=True, merge_primitives=False)
    edges = {child: (parent, data) for parent, child, data in scene.graph.to_edgelist()}
    result = []
    for node in scene.graph.nodes_geometry:
        current, seen, identity = node, set(), None
        while current in edges:
            if current in seen:
                raise ValueError('Trimesh scene graph contains a parent cycle')
            seen.add(current)
            parent, data = edges[current]
            identity = (data.get('metadata') or {}).get('imaginery_entity_id') or identity
            if identity is not None:
                break
            current = parent
        matrix, geometry_name = scene.graph[node]
        mesh = scene.geometry[geometry_name]
        uv = getattr(mesh.visual, 'uv', None)
        if uv is not None:
            uv = np.asarray(uv).copy()
            uv[:, 1] = 1 - uv[:, 1]
        result.append({'node_name': node, 'geometry_name': geometry_name, 'entity_id': identity,
                       'world': matrix, 'vertices': np.asarray(mesh.vertices),
                       'faces': np.asarray(mesh.faces), 'normals': np.asarray(mesh.vertex_normals), 'uv': uv})
    return scene, result


def compare_glb(source, root, path, tolerances=None, *, retain=None):
    from pygltflib import GLTF2
    tolerances = dict(tolerances or DEFAULT_TOLERANCES)
    report = {'schema': 'imaginery.independent-static-asset-consumer.v051', 'passed': False,
              'artifact': file_record(path), 'tolerances': tolerances, 'parts': [], 'failures': [],
              'consumer': ['Trimesh PLY decoder', 'pygltflib metadata with independent NumPy binary accessors',
                           'Trimesh complete GLB scene decoder'],
              'visual_acceptance_claimed': False, 'full_material_fidelity_claimed': False}
    try:
        source_rows = source_geometry(source, root, retain=retain)
        gltf = GLTF2().load(str(path))
        if gltf.animations or gltf.skins or any(p.targets for m in gltf.meshes for p in m.primitives):
            raise ValueError('Static consumer does not evaluate animation, skinning or morph targets')
        if len(gltf.buffers) != 1:
            raise ValueError('Static GLB profile requires a single binary buffer')
        nodes = gltf_nodes(gltf)
        mode = (gltf.extras or {}).get('export_mode')
        if mode not in {'source', 'static_snapshot', 'animated'}:
            raise ValueError('GLB has no recognized declared source transform representation')
        preserve = mode == 'animated'
        report['transform_representation'] = ('Parent hierarchy and converted local node transforms' if preserve
            else 'Source parent hierarchy baked into world-space mesh vertices; exported mesh nodes are roots with identity transforms')
        report['axis_conversion'] = 'Source Z-up metres to glTF Y-up metres: [x, z, -y]'
        report['uv_conversion'] = ('Raw TEXCOORD_0 equals retained metric SurfaceDomain UV when bound, '
            'otherwise authored PLY UV; inverse Trimesh presentation conversion is [u, 1-v]')
        scene, decoded = trimesh_instances(path)
        raw_mesh_nodes = [index for index, row in nodes.items() if row['node'].mesh is not None]
        if {nodes[index]['node'].mesh for index in raw_mesh_nodes} != set(range(len(gltf.meshes))):
            report['failures'].append({'code': 'inactive_or_missing_glb_mesh'})
        if len(raw_mesh_nodes) != len({row['entity_id'] for row in source_rows.values()}):
            report['failures'].append({'code': 'mesh_node_count_changed'})
        consumed, primitive_rows = Counter(), []
        for node_index in raw_mesh_nodes:
            node_row = nodes[node_index]
            node = node_row['node']
            node_id = (node.extras or {}).get('imaginery_entity_id')
            parent = nodes.get(node_row['parent_index'])
            parent_id = (parent['node'].extras or {}).get('imaginery_entity_id') if parent else None
            for primitive_index, primitive in enumerate(gltf.meshes[node.mesh].primitives):
                binding = ((primitive.extras or {}).get('source_entity_id'), (primitive.extras or {}).get('source_part_id'))
                consumed[binding] += 1
                row_report = {'binding': list(binding), 'node_index': node_index, 'node_name': node.name,
                              'mesh_index': node.mesh, 'primitive_index': primitive_index, 'checks': {}}
                report['parts'].append(row_report)
                try:
                    if binding not in source_rows:
                        raise ValueError('Exported primitive has no active source PLY part')
                    row = source_rows[binding]
                    row_report['source'] = source_record(row)
                    if primitive.mode not in (None, 4):
                        raise ValueError('Exported primitive is not a triangle list')
                    positions = accessor(gltf, primitive.attributes.POSITION)
                    raw_faces = accessor(gltf, primitive.indices)
                    if raw_faces.dtype.kind != 'u' or raw_faces.size % 3:
                        raise ValueError('GLB triangle indices must be unsigned complete triples')
                    faces = raw_faces.reshape(-1, 3)
                    uv = accessor(gltf, primitive.attributes.TEXCOORD_0) if primitive.attributes.TEXCOORD_0 is not None else None
                    normals = accessor(gltf, primitive.attributes.NORMAL)
                    expected_vertices, expected_faces = row['vertices'], row['faces']
                    expected_uv, expected_normals = row['uv'], row['normals']
                    if row['face_normals']:
                        # Independently reconstruct the renderer's source flag.
                        # The exporter is not used to derive expected arrays.
                        triangles = expected_vertices[expected_faces].astype(np.float64)
                        cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
                        lengths = np.linalg.norm(cross, axis=1)
                        if np.any(lengths == 0):
                            raise ValueError('A geometric face normal is undefined on a zero-area source triangle')
                        corners = expected_faces.ravel()
                        expected_vertices = expected_vertices[corners]
                        expected_uv = None if expected_uv is None else expected_uv[corners]
                        expected_normals = np.repeat(cross / lengths[:, None], 3, axis=0)
                        expected_faces = np.arange(len(corners)).reshape(-1, 3)
                    expected_world = expected_vertices @ (CONVERSION @ row['world'])[:3, :3].T + (CONVERSION @ row['world'])[:3, 3]
                    actual_world = positions @ node_row['world'][:3, :3].T + node_row['world'][:3, 3]
                    expected_local = (expected_vertices @ CONVERSION[:3, :3].T) if preserve else expected_world
                    if not preserve and np.linalg.det(row['world'][:3, :3]) < 0:
                        expected_faces = expected_faces[:, [0, 2, 1]]
                    expected_node_local = CONVERSION @ row['local'] @ CONVERSION.T if preserve else np.eye(4)
                    expected_node_world = CONVERSION @ row['world'] @ CONVERSION.T if preserve else np.eye(4)
                    checks = row_report['checks']
                    checks['node_source_identity'] = node_id == row['entity_id']
                    checks['parent_representation'] = parent_id == (row['parent_id'] if preserve else None) and (preserve or node_row['parent_index'] is None)
                    measurements = {
                        'raw_world_positions': compare_values(actual_world, expected_world, tolerances['world_position_m'], vectors=True),
                        'raw_local_positions': compare_values(positions, expected_local, tolerances['world_position_m'], vectors=True),
                        'node_local_transform': compare_values(node_row['local'], expected_node_local, tolerances['transform_abs']),
                        'node_world_transform': compare_values(node_row['world'], expected_node_world, tolerances['transform_abs'])}
                    checks.update({name: value['passed'] for name, value in measurements.items()})
                    checks['faces_exact'] = bool(np.array_equal(faces, expected_faces))
                    checks['indices_in_range'] = bool(faces.size and faces.max() < len(positions))
                    checks['normal_values_valid'] = bool(normals.shape == positions.shape and np.isfinite(normals).all()
                        and np.all(abs(np.linalg.norm(normals, axis=1) - 1) <= .00001))
                    expected_world_normals = None
                    if expected_normals is not None:
                        expected_world_normals = expected_normals @ np.linalg.inv((CONVERSION @ row['world'])[:3, :3])
                        expected_world_normals /= np.linalg.norm(expected_world_normals, axis=1)[:, None]
                        actual_world_normals = normals @ np.linalg.inv(node_row['world'][:3, :3])
                        actual_world_normals /= np.linalg.norm(actual_world_normals, axis=1)[:, None]
                        measurements['raw_world_normals'] = compare_values(actual_world_normals, expected_world_normals,
                            tolerances['normal_component'])
                        checks['raw_world_normals'] = measurements['raw_world_normals']['passed']
                    checks['uv_presence'] = (uv is None) == (expected_uv is None)
                    if uv is not None and expected_uv is not None:
                        measurements['raw_uv'] = compare_values(uv, expected_uv, tolerances['uv_unitless'])
                        checks['raw_uv'] = measurements['raw_uv']['passed']
                    material_id = None if primitive.material is None else (gltf.materials[primitive.material].extras or {}).get('imaginery_material_id')
                    checks['material_assignment'] = material_id == row['material_id']
                    row_report.update(measurements=measurements, exported_parent_id=parent_id,
                        exported_local_transform=node_row['local'].tolist(), exported_world_transform=node_row['world'].tolist(),
                        decoded={'vertices': array_record(positions), 'faces': array_record(faces, '<u4'),
                                 'normals': array_record(normals), 'uv': array_record(uv)})
                    primitive_rows.append({'report': row_report, 'source': row, 'expected_world': expected_world,
                                           'expected_faces': expected_faces, 'expected_uv': expected_uv,
                                           'expected_world_normals': expected_world_normals, 'node_world': node_row['world']})
                except Exception as exc:
                    row_report['error'] = type(exc).__name__ + ': ' + str(exc)
                    row_report['checks']['decoded_without_error'] = False
        if set(consumed) != set(source_rows) or any(count != 1 for count in consumed.values()):
            report['failures'].append({'code': 'source_part_coverage_changed',
                'missing': [list(key) for key in source_rows if key not in consumed],
                'unexpected_or_repeated': [{'binding': list(key), 'count': count} for key, count in consumed.items()
                                           if key not in source_rows or count != 1]})
        adjacency, comparisons = {}, {}
        for index, primitive in enumerate(primitive_rows):
            source_row = primitive['source']
            adjacency[index] = []
            for candidate, consumer in enumerate(decoded):
                if consumer['entity_id'] != source_row['entity_id']:
                    continue
                positions = consumer['vertices'] @ consumer['world'][:3, :3].T + consumer['world'][:3, 3]
                measurement = {
                    'world_positions': compare_values(positions, primitive['expected_world'], tolerances['world_position_m'], vectors=True),
                    'world_transform': compare_values(consumer['world'], primitive['node_world'], tolerances['transform_abs']),
                    'faces_exact': bool(np.array_equal(consumer['faces'], primitive['expected_faces'])),
                    'uv_presence': (consumer['uv'] is None) == (primitive['expected_uv'] is None)}
                if consumer['uv'] is not None and primitive['expected_uv'] is not None:
                    measurement['uv'] = compare_values(consumer['uv'], primitive['expected_uv'], tolerances['uv_unitless'])
                if primitive['expected_world_normals'] is not None:
                    actual_normals = consumer['normals'] @ np.linalg.inv(consumer['world'][:3, :3])
                    actual_normals /= np.linalg.norm(actual_normals, axis=1)[:, None]
                    measurement['world_normals'] = compare_values(actual_normals, primitive['expected_world_normals'],
                                                                  tolerances['normal_component'])
                comparisons[index, candidate] = measurement
                if all(value['passed'] if isinstance(value, dict) else value for value in measurement.values()):
                    adjacency[index].append(candidate)
        # One-to-one assignment preserves multiplicity even for identical parts.
        matched = {}
        def assign(index, seen):
            for candidate in adjacency[index]:
                if candidate not in seen:
                    seen.add(candidate)
                    if candidate not in matched or assign(matched[candidate], seen):
                        matched[candidate] = index
                        return True
            return False
        for index in adjacency:
            assign(index, set())
        by_primitive = {index: candidate for candidate, index in matched.items()}
        for index, primitive in enumerate(primitive_rows):
            row_report = primitive['report']
            row_report['checks']['independent_trimesh_instance'] = index in by_primitive
            if index in by_primitive:
                candidate = by_primitive[index]
                consumer = decoded[candidate]
                row_report['trimesh'] = {key: consumer[key] for key in ('node_name', 'geometry_name', 'entity_id')} | {
                    'measurements': comparisons[index, candidate], 'world_transform': consumer['world'].tolist(),
                    'vertices': array_record(consumer['vertices'], '<f4'), 'faces': array_record(consumer['faces'], '<u4'),
                    'normals': array_record(consumer['normals'], '<f4'),
                    'uv_after_inverse_v_conversion': array_record(consumer['uv'], '<f4')}
            else:
                row_report['trimesh_candidate_failures'] = [
                    {'node_name': decoded[candidate]['node_name'], 'measurements': value}
                    for (part, candidate), value in comparisons.items() if part == index]
        if len(matched) != len(decoded) or len(matched) != len(source_rows):
            report['failures'].append({'code': 'independent_trimesh_coverage_changed',
                                      'matched_parts': len(matched), 'decoded_instances': len(decoded),
                                      'source_parts': len(source_rows)})
        report['counts'] = {'source_parts': len(source_rows), 'glb_mesh_nodes': len(raw_mesh_nodes),
                            'raw_primitives': sum(consumed.values()), 'trimesh_instances': len(decoded),
                            'source_vertices': sum(len(row['vertices']) for row in source_rows.values()),
                            'source_triangles': sum(len(row['faces']) for row in source_rows.values()),
                            'compared_trimesh_instances': len(matched)}
        report['trimesh_bounds_m'] = scene.bounds.tolist()
        for row in report['parts']:
            row['passed'] = bool(row['checks']) and all(row['checks'].values())
            if not row['passed']:
                report['failures'].append({'code': 'part_comparison_failed', 'binding': row['binding'],
                                          'checks': [name for name, passed in row['checks'].items() if not passed]})
        if sha(path) != report['artifact']['sha256']:
            report['failures'].append({'code': 'glb_changed_during_read'})
    except Exception as exc:
        report['failures'].append({'code': 'independent_consumer_error', 'type': type(exc).__name__, 'detail': str(exc)})
    report['passed'] = not report['failures']
    return report


def restore_archive(path, destination):
    """Verify exact archive members and restore them without Studio ZIP helpers."""
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('Restore destination already exists; retain the previous attempt')
    report = {'artifact': file_record(path), 'destination': str(destination), 'members': [], 'passed': False}
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        names = [item.filename for item in entries]
        if len(names) != len(set(names)):
            raise ValueError('Archive contains duplicate names')
        manifest = json.loads(archive.read('bundle-manifest.json'))
        expected = {row['path']: row for row in manifest['files']}
        if len(expected) != len(manifest['files']) or set(names) != set(expected) | {'bundle-manifest.json'}:
            raise ValueError('Archive manifest does not declare its exact member set')
        payloads = {}
        for entry in entries:
            member = Path(entry.filename)
            mode = entry.external_attr >> 16
            if (member.is_absolute() or '..' in member.parts or '\\' in entry.filename or entry.is_dir()
                    or stat.S_ISLNK(mode) or member.as_posix() != entry.filename):
                raise ValueError('Archive member is not a portable regular relative file')
            payload = archive.read(entry)
            actual = {'path': entry.filename, 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest(),
                      'crc32': zlib.crc32(payload) & 0xffffffff}
            if entry.CRC != actual['crc32'] or (entry.filename in expected and expected[entry.filename] != actual):
                raise ValueError('Archive member differs from its declared content: ' + entry.filename)
            payloads[entry.filename] = payload
            report['members'].append(actual)
        destination.mkdir(parents=True)
        for name, payload in payloads.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
    report.update(passed=sha(path) == report['artifact']['sha256'], manifest=manifest)
    return report


def content_projection(value, root):
    """Compare scene values while mapping actual file references to content IDs."""
    if isinstance(value, dict):
        return {key: content_projection(item, root) for key, item in value.items()}
    if isinstance(value, list):
        return [content_projection(item, root) for item in value]
    if isinstance(value, str) and '\n' not in value and len(value) < 1024:
        try:
            path = (Path(root) / value).resolve()
            if path.is_file():
                return {'file_sha256': sha(path)}
        except (OSError, ValueError):
            pass
    return value


def compare_relocated_source(original, original_root, relocated, relocated_root, *, include_camera=True,
                             consumer_snapshot=False):
    report = {'passed': False, 'parts': [], 'checks': {}, 'failures': [],
              'scope': 'actual compiled material-UV meshes' if consumer_snapshot else 'exact authored source relocation'}
    try:
        before = source_geometry(original, original_root)
        after = source_geometry(relocated, relocated_root, resolve_domains=not consumer_snapshot)
        report['checks']['part_binding_set'] = set(before) == set(after)
        report['checks']['project_identity'] = original['id'] == relocated['id']
        keys = ('units', 'up_axis', 'materials', 'lights', 'environment', 'timeline') + (('camera',) if include_camera else ())
        for key in keys:
            report['checks'][key] = content_projection(original.get(key), original_root) == content_projection(relocated.get(key), relocated_root)
        for binding, expected in before.items():
            row = {'binding': list(binding), 'checks': {}}
            report['parts'].append(row)
            if binding not in after:
                row['checks']['present'] = False
                continue
            actual = after[binding]
            checks = row['checks']
            for key in ('vertices', 'faces', 'normals', 'uv'):
                checks[key + '_exact'] = ((actual[key] is None and expected[key] is None) or
                                        actual[key] is not None and expected[key] is not None and bool(np.array_equal(actual[key], expected[key])))
            checks.update(surface_domain_exact=actual['surface_domain'] == expected['surface_domain'],
                          normal_policy_exact=actual['face_normals'] == expected['face_normals'],
                          parent_id=actual['parent_id'] == expected['parent_id'],
                          material_id=actual['material_id'] == expected['material_id'],
                          local_transform_exact=bool(np.array_equal(actual['local'], expected['local'])),
                          world_transform_exact=bool(np.array_equal(actual['world'], expected['world'])))
            if not consumer_snapshot or expected['surface_domain'] is None:
                checks['ply_bytes_exact'] = actual['file']['sha256'] == expected['file']['sha256']
                checks['presentation_uv_exact'] = (
                    actual['presentation_uv'] is None and expected['presentation_uv'] is None or
                    actual['presentation_uv'] is not None and expected['presentation_uv'] is not None and
                    bool(np.array_equal(actual['presentation_uv'], expected['presentation_uv'])))
            row.update(source=source_record(expected), relocated=source_record(actual))
        for row in report['parts']:
            row['passed'] = bool(row['checks']) and all(row['checks'].values())
            if not row['passed']:
                report['failures'].append({'binding': row['binding'], 'checks': [key for key, passed in row['checks'].items() if not passed]})
        report['passed'] = all(report['checks'].values()) and not report['failures']
    except Exception as exc:
        report['failures'].append({'type': type(exc).__name__, 'detail': str(exc)})
    return report


def portable_worker(request_path):
    """The only rendering path is the ordinary service in this new interpreter."""
    from imaginery.provenance import DependencyClosure, implementation_hash
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore
    from PIL import Image
    request = load(request_path)
    project, output = Path(request['project']), Path(request['output'])
    report = {'schema': 'imaginery.portable-native-consumer.v051', 'passed': False,
              'worker_pid': os.getpid(), 'parent_pid': os.getppid(), 'python': sys.executable,
              'cwd': str(Path.cwd()), 'implementation_hash': implementation_hash(),
              'project_root': str(project), 'checks': {}, 'failures': [],
              'active_authoring_session_relocation_tested': False,
              'original_acceptance_transferred': False, 'visual_acceptance_claimed': False}
    service, render_directory = None, None
    try:
        store = ProjectStore.open(project)
        before = store.snapshot()
        write(output / 'restored-source-before-service.json', before)
        closure = DependencyClosure({'source': before, 'history': {'undo': store.history, 'redo': store.redo_stack}}, project)
        report['project_dependencies'] = closure.manifest()
        outside = [path for path in closure.records if not Path(path).resolve().is_relative_to(project)]
        report['checks']['all_project_dependencies_relocated'] = not outside
        report['outside_project_dependencies'] = outside
        if outside:
            raise ValueError('Restored source still consumes project files outside its restored directory')
        service = StudioService(store)
        report['portable_import_assessment'] = copy.deepcopy(service.portable_import)
        report['session_state'] = {'authoring_directory_exists_before_service': (project / 'history' / 'authoring').exists(),
                                  'scope': 'Portable source, dependency closure and fresh native render only; no original live session was moved or resumed'}
        write(output / 'restored-source-after-service.json', service.store.snapshot())
        if request.get('camera') is not None:
            report['camera_override_result'] = service.call('camera.set', request['camera'])
        rendered_source = service.store.snapshot()
        write(output / 'restored-render-source.json', rendered_source)
        report['requested_settings'] = request['settings']
        job = service.call('render.start', {'settings': request['settings'], 'wait': True, 'timeout': request['timeout_seconds']})
        report['job'] = job
        render_directory = Path(job['output_dir'])
        report['checks']['native_job_completed'] = job.get('status') == 'completed'
        if not report['checks']['native_job_completed']:
            raise ValueError('Fresh interpreter native render did not complete: ' + str(job.get('status')))
        frame = service.call('frame.observe', {'job_id': job['id']})
        report['frame'] = frame
        report['checks']['native_frame_current'] = frame.get('is_current') is True
        with Image.open(frame['image_path']) as image:
            image.load()
            pixels = np.asarray(image)
            report['presented_pixels'] = array_record(pixels)
            report['presented_dimensions'] = list(image.size)
            report['checks']['native_dimensions_match'] = list(image.size) == [request['settings']['width'], request['settings']['height']]
            report['pixel_minimum'] = int(pixels.min())
            report['pixel_maximum'] = int(pixels.max())
        shutil.copy2(frame['image_path'], output / 'portable-native.png')
        report['presented_image'] = file_record(output / 'portable-native.png')
        snapshot = load(render_directory / 'snapshot.json')
        comparison = compare_relocated_source(rendered_source, project, snapshot, project, consumer_snapshot=True)
        write(output / 'portable-render-snapshot-comparison.json', comparison)
        report['checks']['render_consumed_every_relocated_mesh'] = comparison['passed']
        closure.verify_originals()
        report['checks']['original_restored_dependency_bytes_unchanged'] = True
        report['checks']['implementation_unchanged_during_worker'] = implementation_hash() == report['implementation_hash']
    except Exception as exc:
        report['failures'].append({'type': type(exc).__name__, 'detail': str(exc), 'traceback': traceback.format_exc()})
    finally:
        if service is not None:
            try:
                service.manager.close()
            except Exception as exc:
                report['failures'].append({'type': type(exc).__name__, 'detail': 'Renderer close: ' + str(exc)})
        if render_directory is not None and render_directory.is_dir():
            report['retained_render_files'] = [file_record(path) for path in sorted(render_directory.rglob('*')) if path.is_file()]
        report['passed'] = bool(report['checks']) and all(report['checks'].values()) and not report['failures']
        write(output / 'portable-worker-result.json', report)
    return 0 if report['passed'] else 1


def consume(args):
    from imaginery.store import ProjectStore
    output = args.output.resolve()
    project = args.project.resolve()
    destination = (args.relocated or output / 'relocated-project').resolve()
    if output.exists():
        raise ValueError('Consumer output already exists; retain it and use a fresh output directory')
    if destination == project or destination.is_relative_to(project) or project.is_relative_to(destination):
        raise ValueError('Portable restore must be separate from the original project tree')
    output.mkdir(parents=True)
    started = time.time()
    report = {'schema': 'imaginery.asset-export-consumption.v051', 'passed': False,
              'goal_id': 'IS-MASTER-2026-11-22-R1', 'started_unix': started,
              'consumer_script': file_record(__file__), 'process_id': os.getpid(), 'failures': [],
              'versions': {name: importlib.metadata.version(name) for name in ('numpy', 'trimesh', 'pygltflib', 'Pillow')},
              'scope': 'Every static PLY part, two independent GLB decoders, exact portable closure and fresh-interpreter native render',
              'active_authoring_session_relocation_tested': False, 'visual_acceptance_claimed': False,
              'production_acceptance_created': False}
    try:
        source = ProjectStore.open(project).snapshot()
        write(output / 'native-source.json', source)
        source_hash = digest(source)
        report['source'] = {'project': str(project), 'id': source['id'], 'revision': source['revision'], 'sha256': source_hash}
        tolerances = {'world_position_m': args.position_tolerance_m, 'uv_unitless': args.uv_tolerance,
                      'transform_abs': args.transform_tolerance}
        glb = compare_glb(source, project, args.glb.resolve(), tolerances, retain=output / 'source-meshes')
        write(output / 'glb-comparison.json', glb)
        report['glb'] = {'passed': glb['passed'], 'path': str(output / 'glb-comparison.json'),
                         'artifact': glb['artifact'], 'counts': glb.get('counts')}
        archive = restore_archive(args.portable.resolve(), destination)
        write(output / 'portable-archive.json', archive)
        report['portable_archive'] = {'passed': archive['passed'], 'artifact': archive['artifact'],
                                      'destination': str(destination), 'member_count': len(archive['members'])}
        restored = load(destination / 'project.json')
        portable_comparison = compare_relocated_source(source, project, restored, destination)
        portable_comparison['checks']['source_revision'] = source['revision'] == restored['revision']
        portable_comparison['passed'] &= portable_comparison['checks']['source_revision']
        write(output / 'portable-source-comparison.json', portable_comparison)
        report['portable_source'] = {'passed': portable_comparison['passed'],
                                     'path': str(output / 'portable-source-comparison.json')}
        request = {'project': str(destination), 'output': str(output),
                   'settings': load(args.settings) if args.settings else dict(DEFAULT_SETTINGS),
                   'camera': load(args.camera) if args.camera else None,
                   'timeout_seconds': args.timeout}
        write(output / 'portable-worker-request.json', request)
        command = [sys.executable, str(Path(__file__).resolve()), '_portable-worker', str(output / 'portable-worker-request.json')]
        environment = os.environ.copy()
        environment['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime' / 'python'),
                                                    *[str(Path(path).resolve()) for path in sys.path if path]])
        report['portable_process'] = {'argv': command, 'cwd': str(destination), 'timeout_seconds': args.timeout + 120}
        with (output / 'portable-worker.stdout.log').open('w') as stdout, (output / 'portable-worker.stderr.log').open('w') as stderr:
            process = subprocess.run(command, cwd=destination, env=environment, stdout=stdout, stderr=stderr,
                                     timeout=args.timeout + 120, check=False)
        report['portable_process']['returncode'] = process.returncode
        worker = load(output / 'portable-worker-result.json')
        report['portable_render'] = {'passed': worker['passed'] and process.returncode == 0 and worker['worker_pid'] != os.getpid(),
                                     'path': str(output / 'portable-worker-result.json'), 'image': worker.get('presented_image'),
                                     'separate_interpreter_pid': worker['worker_pid']}
        after_open = load(output / 'restored-source-after-service.json')
        service_comparison = compare_relocated_source(restored, destination, after_open, destination)
        write(output / 'portable-service-scene-comparison.json', service_comparison)
        report['ordinary_service_preserved_scene'] = service_comparison['passed']
        report['original_source_unchanged'] = digest(ProjectStore.open(project).snapshot()) == source_hash
        report['export_bytes_unchanged'] = (sha(args.glb) == glb['artifact']['sha256'] and
                                             sha(args.portable) == archive['artifact']['sha256'])
        report['consumer_script_unchanged'] = sha(__file__) == report['consumer_script']['sha256']
        report['passed'] = all(report[key]['passed'] for key in ('glb', 'portable_archive', 'portable_source', 'portable_render')) and all(
            report[key] for key in ('ordinary_service_preserved_scene', 'original_source_unchanged', 'export_bytes_unchanged', 'consumer_script_unchanged'))
    except Exception as exc:
        report['failures'].append({'type': type(exc).__name__, 'detail': str(exc), 'traceback': traceback.format_exc()})
    report['elapsed_seconds'] = time.time() - started
    report['passed'] = report['passed'] and not report['failures']
    write(output / 'consumer-summary.json', report)
    return report


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '_portable-worker':
        return portable_worker(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--glb', type=Path, required=True)
    parser.add_argument('--portable', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--relocated', type=Path)
    parser.add_argument('--camera', type=Path, help='Optional camera.set arguments applied only to the restored scene')
    parser.add_argument('--settings', type=Path, help='Native render settings; defaults to 384 x 384, 64 samples')
    parser.add_argument('--timeout', type=float, default=300)
    parser.add_argument('--position-tolerance-m', type=float, default=DEFAULT_TOLERANCES['world_position_m'])
    parser.add_argument('--uv-tolerance', type=float, default=DEFAULT_TOLERANCES['uv_unitless'])
    parser.add_argument('--transform-tolerance', type=float, default=DEFAULT_TOLERANCES['transform_abs'])
    args = parser.parse_args()
    for value in (args.timeout, args.position_tolerance_m, args.uv_tolerance, args.transform_tolerance):
        if not np.isfinite(value) or value <= 0:
            parser.error('Timeout and comparison tolerances must be positive finite numbers')
    report = consume(args)
    print(json.dumps({'passed': report['passed'], 'summary': str(args.output.resolve() / 'consumer-summary.json'),
                      'glb': report.get('glb'), 'portable_render': report.get('portable_render'),
                      'failures': report['failures']}, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

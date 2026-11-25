"""Read-only production measurements over delivered files and actual consumers.

These checks do not certify likeness, aesthetics, or semantic completeness.
They reopen mesh/texture/binding bytes, exercise independent GLB consumers, and
reopen portable archives.  A producer's successful status is never evidence.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import zipfile

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from .meshes import active_geometry_parts, effective_material_id
from .provenance import DependencyClosure, file_sha256, source_basis
from .store import ProjectStore, digest


SCHEMA = 'imaginery.production-check.v1'


def _new(kind):
    return {'schema': SCHEMA, 'check': kind, 'status': 'PASS', 'passed': True,
            'blocker_count': 0, 'blockers': [], 'counts': {}, 'measurements': {}, 'artifacts': [],
            'scope': 'Actual file bytes, measured geometry/material data and consumer execution only',
            'visual_quality': 'NOT_ASSESSED', 'semantic_completeness': 'NOT_ASSESSED'}


def _block(report, code, detail, **context):
    report['blockers'].append({'code': code, 'detail': str(detail), **context})


def _finish(report):
    report['blocker_count'] = len(report['blockers'])
    report['passed'] = not report['blockers']
    report['status'] = 'PASS' if report['passed'] else 'FAIL'
    # Keep stable counters directly addressable by the verification controller.
    for key, value in report['counts'].items():
        report.setdefault(key, value)
    json.dumps(report, allow_nan=False)
    return report


def _resolve(store, value):
    path = Path(value)
    return (path if path.is_absolute() else store.project_dir / path).resolve()


def _asset(store, spec, report, *, role='dependency'):
    spec = {'path': spec} if isinstance(spec, str) else spec
    if not isinstance(spec, dict) or not isinstance(spec.get('path'), str):
        raise ValueError('Missing ' + role + ' file specification')
    path = _resolve(store, spec['path'])
    if not path.is_file():
        raise FileNotFoundError(role + ': ' + str(path))
    actual = file_sha256(path)
    if spec.get('sha256') is not None and spec['sha256'] != actual:
        raise ValueError(role + ' SHA-256 differs from its retained source binding: ' + str(path))
    record = {'path': str(path), 'sha256': actual, 'bytes': path.stat().st_size, 'role': role}
    if not any(item['path'] == str(path) for item in report['artifacts']):
        report['artifacts'].append(record)
    return path, record


def _array_identity(value):
    array = np.ascontiguousarray(value)
    return hashlib.sha256(array.dtype.str.encode() + str(array.shape).encode() + array.tobytes()).hexdigest()


def _support_identity(vertices, faces):
    return _array_identity(np.asarray(vertices, np.float64)) + ':' + _array_identity(np.asarray(faces, np.int64))


def _mesh_from_part(store, entity, part):
    if part.get('path'):
        from .assets import _read_ply
        path = _resolve(store, part['path'])
        if path.suffix.lower() == '.ply':
            return _read_ply(path)
        import trimesh
        mesh = trimesh.load_mesh(path, process=False)
        return np.asarray(mesh.vertices), np.asarray(mesh.faces), np.asarray(mesh.vertex_normals), getattr(mesh.visual, 'uv', None)
    from .meshes import primitive_mesh_arrays
    return primitive_mesh_arrays(entity['kind'], entity.get('params', {}))


def _mesh_rows(store, source, entity_id=None):
    from .physics import scene_transforms
    transforms, visible = scene_transforms(source)
    rows = []
    for entity in source.get('entities', []):
        if not visible[entity['id']] or entity_id is not None and entity['id'] != entity_id:
            continue
        for index, part in enumerate(active_geometry_parts(entity)):
            vertices, faces, normals, uv = _mesh_from_part(store, entity, part)
            rows.append({'entity': entity, 'part': part, 'id': part.get('id', str(index)),
                         'vertices': np.asarray(vertices), 'faces': np.asarray(faces, int),
                         'normals': None if normals is None else np.asarray(normals),
                         'uv': None if uv is None else np.asarray(uv), 'matrix': transforms[entity['id']],
                         'material_id': effective_material_id(entity, part)})
    return rows


def _mesh_measurements(row):
    v, f, n, uv = (row[key] for key in ('vertices', 'faces', 'normals', 'uv'))
    if (v.ndim != 2 or v.shape[1] != 3 or not len(v) or f.ndim != 2 or f.shape[1] != 3
            or not len(f) or not np.isfinite(v).all() or f.min() < 0 or f.max() >= len(v)):
        raise ValueError('Mesh has nonfinite or invalid indexed triangle geometry')
    triangles = v[f].astype(float)
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    area = np.linalg.norm(cross, axis=1) / 2
    span = float(np.ptp(v, axis=0).max())
    degenerate = area <= max(span * span * 1e-14, 1e-25)
    result = {'vertices': len(v), 'triangles': len(f), 'finite_vertices': len(v),
              'degenerate_triangles': int(degenerate.sum()), 'surface_area_m2': float(area.sum()),
              'bounds': [v.min(0).tolist(), v.max(0).tolist()],
              'geometry_identity': _support_identity(v, f), 'has_normals': n is not None,
              'has_uv': uv is not None}
    result['data_identity'] = digest({'geometry': result['geometry_identity'],
                                      'normals': None if n is None else _array_identity(n),
                                      'uv': None if uv is None else _array_identity(uv),
                                      'world_matrix': np.asarray(row['matrix']).tolist()})
    if n is not None:
        if n.shape != v.shape or not np.isfinite(n).all():
            raise ValueError('Mesh normals are nonfinite or do not match vertices')
        length = np.linalg.norm(n, axis=1)
        result['zero_normals'] = int(np.count_nonzero(length < .5))
        result['normal_length_range'] = [float(length.min()), float(length.max())]
    if uv is not None:
        if uv.shape != (len(v), 2) or not np.isfinite(uv).all():
            raise ValueError('Texture UV coordinates are nonfinite or do not match vertices')
        t = uv[f].astype(float)
        a, b = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        uv_area = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
        mapped = uv_area > 1e-16
        result['degenerate_uv_triangles'] = int((~mapped).sum())
        result['uv_mapped_surface_fraction'] = float(area[mapped].sum() / max(area.sum(), 1e-30))
    return result


def _welded(row):
    import trimesh
    mesh = trimesh.Trimesh(row['vertices'], row['faces'], process=False)
    # PLY chart splits duplicate positions.  Weld within one export-precision
    # spatial tolerance; do not fill holes, discard triangles, or repair shape.
    vertices = np.asarray(mesh.vertices, np.float32)
    tolerance = max(float(np.ptp(vertices, axis=0).max()) * 1e-7, 1e-10)
    keys = np.rint(vertices.astype(float) / tolerance).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    return trimesh.Trimesh(vertices[first], inverse[np.asarray(mesh.faces)].astype(int), process=False)


def _texture_measurements(store, material, report):
    result = {}
    for channel, spec in material.get('textures', {}).items():
        path, asset = _asset(store, spec, report, role='texture:' + channel)
        with Image.open(path) as image:
            image.load()
            data = np.asarray(image)
            if data.ndim < 2 or min(data.shape[:2]) < 1 or not np.isfinite(data).all():
                raise ValueError('Material texture has invalid/nonfinite pixels: ' + channel)
            entry = {'width': image.width, 'height': image.height, 'mode': image.mode,
                     'pixel_sha256': _array_identity(data), 'file_sha256': asset['sha256']}
            if channel == 'normal':
                normal = np.asarray(image.convert('RGB'), float) / 255 * 2 - 1
                lengths = np.linalg.norm(normal, axis=2)
                entry.update(length_min=float(lengths.min()), length_max=float(lengths.max()),
                             nonunit_pixels=int(np.count_nonzero(abs(lengths - 1) > .035)),
                             nonpositive_z_pixels=int(np.count_nonzero(normal[:, :, 2] <= 0)))
                if entry['nonunit_pixels'] or entry['nonpositive_z_pixels']:
                    raise ValueError('Normal texture contains nonunit or inward tangent-space normals')
            if channel in {'roughness', 'metallic', 'opacity'}:
                scalar = data.astype(float)
                if scalar.ndim == 3:
                    scalar = scalar[:, :, :3].mean(2)
                denominator = 1 if image.mode == 'F' else 65535 if image.mode.startswith('I;16') or image.mode == 'I' and scalar.max() > 255 else 255
                scalar /= denominator
                entry.update(minimum=float(scalar.min()), maximum=float(scalar.max()))
                if scalar.min() < 0 or scalar.max() > 1:
                    raise ValueError('Scalar material map is outside the [0,1] domain: ' + channel)
            result[channel] = entry
    return result


def _eye_measurements(eye_rows, report, entity_id, source_authoring, anatomy_row):
    import trimesh
    for index in (0, 1):
        prefix = 'eye_' + str(index) + '_'
        group = {row['id'][len(prefix):]: row for row in eye_rows if row['id'].startswith(prefix)}
        if not group:
            continue
        if set(group) != {'sclera', 'iris', 'pupil'}:
            _block(report, 'eye_components_missing', 'Expected actual sclera, iris and pupil surfaces', entity_id=entity_id, eye=index)
            continue
        meshes = [_welded(group[name]) for name in ('sclera', 'iris', 'pupil')]
        v = np.vstack([np.asarray(mesh.vertices) for mesh in meshes]).astype(float)
        origin = v.mean(0)
        shifted = v - origin
        centre = np.linalg.lstsq(np.column_stack([2 * shifted, np.ones(len(v))]), np.sum(shifted ** 2, axis=1), rcond=None)[0][:3] + origin
        distance = np.linalg.norm(v - centre, axis=1)
        radius = float(np.median(distance))
        error = float(np.max(abs(distance - radius)))
        assembled = trimesh.util.concatenate(meshes)
        merged = _welded({'vertices': assembled.vertices, 'faces': assembled.faces})
        components = len(trimesh.graph.connected_components(merged.face_adjacency, nodes=np.arange(len(merged.faces)), min_len=1))
        normals = np.asarray(merged.face_normals)
        outward = np.einsum('ij,ij->i', normals, np.asarray(merged.triangles_center) - centre)
        measurement = {'radius_m': radius, 'centre_m': centre.tolist(), 'sphere_max_error_m': error,
                       'closed': bool(merged.is_watertight), 'consistent_winding': bool(merged.is_winding_consistent),
                       'connected_components': components, 'inward_triangles': int(np.count_nonzero(outward <= 0))}
        tolerance = max(radius * 2e-5, 5e-8)
        if not merged.is_watertight or not merged.is_winding_consistent or components != 1 or np.any(outward <= 0) or error > tolerance:
            _block(report, 'eye_surface_discontinuous', 'Eye pieces do not form one outward continuous sphere', entity_id=entity_id, eye=index, measurements=measurement)
        landmarks = source_authoring.get('semantic_landmarks', {})
        rim_ids = (33, 133, 159, 145) if index == 0 else (263, 362, 386, 374)
        if source_authoring.get('type') == 'semantic_portrait':
            if anatomy_row is None or any('face_' + str(key) not in landmarks for key in rim_ids):
                _block(report, 'eye_rim_binding_missing', 'Current source lacks actual eyelid landmark bindings', entity_id=entity_id, eye=index)
            else:
                try:
                    vertex_ids = [int(landmarks['face_' + str(key)]['vertex']) for key in rim_ids]
                    rim = anatomy_row['vertices'][vertex_ids]
                    signed = np.linalg.norm(rim - centre, axis=1) - radius
                    measurement['eyelid_signed_gap_m'] = signed.tolist()
                    measurement['eyelid_penetrating_landmarks'] = int(np.count_nonzero(signed < -tolerance))
                    measurement['nearest_eyelid_gap_m'] = float(np.min(abs(signed)))
                    if measurement['eyelid_penetrating_landmarks'] or measurement['nearest_eyelid_gap_m'] > radius * .12:
                        _block(report, 'eyelid_contact_mismatch', 'Actual eyelid rim penetrates or is detached from its eyeball', entity_id=entity_id, eye=index, measurements=measurement)
                except (KeyError, IndexError, ValueError) as exc:
                    _block(report, 'eye_rim_binding_invalid', exc, entity_id=entity_id, eye=index)
        report['measurements'].setdefault('eyes', {})[entity_id + '/' + str(index)] = measurement


def _anatomical_surface_measurements(store,row,support,report):
    """Compare actual complete anatomy with its independently reopened prior.

    The canonical packet is checked against the bundled template and current
    declared subdivision, then exterior face identity is checked against the
    immutable support already compared triangle-by-triangle to the PLY.
    Dihedral counters remain explicit observations, not a visual PASS.
    """
    import trimesh
    from .reconstruction_portrait import load_anatomy,subdivide_fitted_anatomy
    from .reconstruction_surface import surface_self_intersections
    key=row['entity']['id']+'/'+row['id']
    spec=row['part'].get('authoring',{}).get('appearance',{}).get('anatomical_reference')
    path,_=_asset(store,spec,report,role='canonical_anatomical_topology')
    with np.load(path,allow_pickle=False) as data:
        canonical=np.asarray(data['vertices'],np.float64);expected_faces=np.asarray(data['exterior_faces'],np.int64)
        anchors=np.asarray(data['landmark_vertices'],np.int64);source_ids=np.asarray(data['source_vertex_ids'],np.int64)
        height=float(data['face_height_m']);extent=float(data['neck_extent_face_heights']);levels=int(data['subdivision_levels'])
        template=str(data['template_sha256'].item())
    original=load_anatomy(face_height_m=height,neck_extent_face_heights=extent)
    if template!=original['template_sha256'] or spec.get('source_template_sha256')!=template:
        raise ValueError('Anatomical reference names a different immutable template')
    expected,_,_=subdivide_fitted_anatomy(original,original['vertices'],levels=levels)
    if levels:
        full_faces=expected['faces'][expected['socket_face_labels']==0]
    else:
        interior={tuple(sorted(map(int,face))) for region in expected['eye_regions'] for face in region['faces']}
        full_faces=np.asarray([face for face in expected['faces'] if tuple(sorted(map(int,face))) not in interior],int)
    if (not np.array_equal(canonical,expected['vertices']) or not np.array_equal(expected_faces,full_faces)
            or not np.array_equal(anchors,expected['landmark_vertices']) or not np.array_equal(source_ids,expected['template_vertex_indices'])):
        raise ValueError('Canonical anatomy packet omits or changes the actual template-derived exterior')
    vertices=np.asarray(support['vertices']);faces=np.asarray(support['faces'],int)
    if len(vertices)<len(canonical):raise ValueError('Delivered anatomical support omits original canonical vertex indices')
    available={tuple(sorted(map(int,face))) for face in faces}
    present=np.asarray([tuple(sorted(map(int,face))) in available for face in expected_faces],bool)
    missing=int(np.count_nonzero(~present))
    measurement={'canonical_template_sha256':template,'subdivision_levels':levels,
                 'canonical_exterior_triangles':len(expected_faces),'missing_canonical_exterior_triangles':missing,
                 'required_exterior_scope':'complete head, both ears, neck and retained upper chest, excluding the opened socket bags',
                 'source_packet_recomputed_from_template':True,'high_mesh_semantic_anchors':len(anchors),
                 'surface_quality_requires_native_review':True}
    if missing:
        _block(report,'anatomical_exterior_topology_missing','Actual delivered anatomy dropped exterior template topology',part_id=key,missing_triangles=missing)
    bindings=row['entity'].get('geometry',{}).get('authoring',{}).get('semantic_landmarks',{})
    delivered=np.asarray(row['vertices'],float);used=np.unique(np.asarray(row['faces'],int))
    missing_bindings=[];unreferenced=[];errors=[]
    for index,source_vertex in enumerate(anchors):
        binding=bindings.get('face_'+str(index),{})
        vertex=binding.get('vertex')
        if (binding.get('part_id')!=row['id'] or not isinstance(vertex,(int,np.integer))
                or vertex<0 or vertex>=len(delivered)):
            missing_bindings.append(index);continue
        if vertex not in used:unreferenced.append(index)
        # Active PLY stores float32 positions. Compare in that actual consumer
        # precision, not with the author's self-reported mapping receipt.
        errors.append(float(np.linalg.norm(delivered[vertex].astype(np.float32)-vertices[source_vertex].astype(np.float32))))
    measurement['delivered_semantic_binding']={'landmarks':len(anchors),'unique_source_vertices':len(np.unique(anchors)),
        'missing_or_invalid_bindings':len(missing_bindings),'bound_to_unused_vertices':len(unreferenced),
        'actual_float32_position_max_error_m':max(errors,default=None),
        'basis':'independently reopened active PLY indices versus immutable high-mesh anatomical support'}
    if missing_bindings or unreferenced or any(error>0 for error in errors):
        _block(report,'anatomical_semantic_binding_invalid','Delivered semantic anchors do not name the retained high-mesh surface positions',
            part_id=key,missing_landmarks=missing_bindings,unused_landmarks=unreferenced,max_position_error_m=max(errors,default=None))
    observed_faces=expected_faces[present]
    measurement['actual_retained_exterior_triangles']=len(observed_faces)
    reference=trimesh.Trimesh(canonical,observed_faces,process=False)
    actual=trimesh.Trimesh(vertices[:len(canonical)],observed_faces,process=False)
    rn=np.asarray(reference.face_normals);an=np.asarray(actual.face_normals)
    inverted=np.einsum('ij,ij->i',rn,an)<=0
    measurement['exterior_faces_rotated_over_90_degrees']=int(inverted.sum())
    if inverted.any():
        _block(report,'anatomical_surface_orientation_changed','Actual anatomical exterior turned across its canonical orientation',part_id=key,triangles=int(inverted.sum()))
    adjacency=np.asarray(reference.face_adjacency)
    before=np.degrees(np.arccos(np.clip(np.einsum('ij,ij->i',rn[adjacency[:,0]],rn[adjacency[:,1]]),-1,1)))
    after=np.degrees(np.arccos(np.clip(np.einsum('ij,ij->i',an[adjacency[:,0]],an[adjacency[:,1]]),-1,1)))
    regions={}
    for name,landmarks,radius in [('mouth',[61,291,13,14,78,308],.16),
                                 ('left_eye',[33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246],.18),
                                 ('right_eye',[263,249,390,373,374,380,381,382,362,398,384,385,386,387,388,466],.18)]:
        centre=canonical[anchors[landmarks]].mean(0)
        distance=np.linalg.norm(np.asarray(reference.triangles_center)-centre,axis=1)
        selected=distance<height*radius;edges=selected[adjacency].all(1)
        values=after[edges]
        regions[name]={'exterior_triangles':int(selected.sum()),'adjacent_pairs':int(edges.sum()),
                       'canonical_dihedral_over_90':int(np.count_nonzero(before[edges]>90)),
                       'actual_dihedral_over_90':int(np.count_nonzero(values>90)),
                       'actual_dihedral_over_150':int(np.count_nonzero(values>150)),
                       'actual_dihedral_max_degrees':float(values.max()) if len(values) else None,
                       'actual_dihedral_p95_degrees':float(np.quantile(values,.95)) if len(values) else None}
    measurement['smooth_facial_regions']=regions
    collision_count=len(surface_self_intersections(vertices.astype(np.float32),faces))
    measurement['actual_float32_self_intersection_pairs']=collision_count
    if collision_count:
        _block(report,'anatomical_surface_self_intersection','Actual anatomy intersects itself in delivery precision',part_id=key,pairs=collision_count)
    measurement['dihedral_scope']='Numeric fold observations on canonical semantic neighborhoods; subjective continuity remains an explicit native-view obligation'
    return measurement


def _anatomical_layer_measurements(store,row,supports,report):
    """Check actual exterior contacts separately from intentional root returns."""
    from .portrait_detail import SurfaceContact
    from .reconstruction_surface import surface_cross_intersections,surface_self_intersections
    appearance=row['part'].get('authoring',{}).get('appearance',{});spec=appearance.get('anatomical_layer_contact')
    if spec is None:return None
    path,_=_asset(store,spec,report,role='anatomical_layer_contact')
    with np.load(path,allow_pickle=False) as data:
        identity=str(data['support_sha256'].item());count=int(data['outer_face_count']);embedding=np.asarray(data['embedding_m'],float)
        roots=np.asarray(data['root_vertices'],int);ids=np.asarray(data['root_faces'],int)
        bary=np.asarray(data['root_barycentric'],float);points=np.asarray(data['root_points'],float);normals=np.asarray(data['root_normals'],float)
    key=row['entity']['id']+'/'+row['id'];anatomy=supports.get((row['entity']['id'],identity))
    own=supports.get((row['entity']['id'],appearance.get('detail_support',{}).get('identity')))
    if anatomy is None or own is None:raise ValueError('Layer contact lacks independently reopened anatomical or outer support')
    if (not 0<count<=len(own['faces']) or embedding.shape!=roots.shape or np.any(embedding<0) or not np.isfinite(embedding).all() or not len(roots)
            or roots.shape!=ids.shape or bary.shape!=(len(ids),3) or points.shape!=bary.shape or normals.shape!=bary.shape
            or ids.min()<0 or ids.max()>=len(anatomy['faces']) or roots.min()<0 or roots.max()>=len(own['vertices'])
            or not np.isfinite(np.r_[bary.ravel(),points.ravel(),normals.ravel()]).all()
            or bary.min()<-1e-10 or np.max(abs(bary.sum(1)-1))>1e-9):
        raise ValueError('Layer anatomical return has invalid actual indices, barycentrics or finite data')
    reconstructed=np.einsum('ij,ijk->ik',bary,anatomy['vertices'][anatomy['faces'][ids]])
    contact=SurfaceContact(anatomy);actual_normal=np.einsum('ij,ijk->ik',bary,contact.normals[contact.faces[ids]])
    actual_normal/=np.maximum(np.linalg.norm(actual_normal,axis=1,keepdims=True),1e-30)
    expected=reconstructed-actual_normal*embedding[:,None]
    root_error=np.linalg.norm(own['vertices'][roots]-expected,axis=1)
    witness_error=float(np.max(np.linalg.norm(reconstructed-points,axis=1)))
    tolerance=max(float(np.ptp(anatomy['vertices'],axis=0).max())*1e-7,1e-9)
    pairs=surface_cross_intersections(anatomy['vertices'].astype(np.float32),anatomy['faces'],own['vertices'].astype(np.float32),own['faces'])
    exterior=int(np.count_nonzero(pairs[:,1]<count));returns=int(np.count_nonzero(pairs[:,1]>=count))
    self_pairs=len(surface_self_intersections(own['vertices'].astype(np.float32),own['faces']))
    measurement={'anatomical_support_part':anatomy['part_id'],'outer_triangles':count,'intentional_contact_roots':len(roots),
        'root_embedding_min_m':float(embedding.min()),'root_embedding_max_m':float(embedding.max()),
        'actual_root_position_max_error_m':float(root_error.max()),'binding_barycentric_max_error_m':witness_error,
        'exterior_triangle_contact_pairs':exterior,'intentional_return_triangle_contact_pairs':returns,
        'actual_float32_self_intersection_pairs':self_pairs,'visual_layer_continuity_requires_native_review':True}
    if root_error.max()>tolerance or witness_error>tolerance or np.max(abs(normals-actual_normal))>1e-7:
        _block(report,'anatomical_layer_contact_detached','Actual layer roots do not return to their current anatomical support',part_id=key,measurements=measurement)
    if exterior:
        _block(report,'anatomical_layer_exterior_intersection','Outer hair/clothing sheet intersects anatomy outside its intentional return',part_id=key,pairs=exterior)
    if self_pairs:
        _block(report,'anatomical_layer_self_intersection','Actual hair/clothing and its anatomical return intersect themselves',part_id=key,pairs=self_pairs)
    return measurement


def inspect_project(store, args=None):
    """Reopen active PLYs, immutable supports, root bindings and material maps."""
    args = dict(args or {})
    report = _new('project')
    source = store.snapshot()
    report['source_id'], report['source_revision'] = source['id'], source['revision']
    try:
        report['input_basis'] = source_basis(source, store.project_dir)
        rows = _mesh_rows(store, source, args.get('entity_id'))
    except Exception as exc:
        _block(report, 'source_dependencies_or_mesh_unreadable', type(exc).__name__ + ': ' + str(exc))
        return _finish(report)
    if not rows:
        _block(report, 'no_active_geometry', 'The requested source has no readable active geometry')
        return _finish(report)
    by_entity, supports, materials, measured = {}, {}, {}, {}
    for row in rows:
        entity, part = row['entity'], row['part']
        key = entity['id'] + '/' + row['id']
        by_entity.setdefault(entity['id'], []).append(row)
        try:
            if part.get('path'):
                _asset(store, {'path': part['path'], **({'sha256': part['artifact_sha256']} if part.get('artifact_sha256') else {})}, report, role='active_mesh')
            measurement = _mesh_measurements(row)
            measured[key] = measurement
            if measurement['degenerate_triangles'] or measurement.get('zero_normals', 0):
                _block(report, 'invalid_mesh_elements', 'Actual mesh has degenerate triangles or zero normals', part_id=key, measurements=measurement)
            mid = row['material_id']
            if mid not in source.get('materials', {}):
                raise ValueError('Active part refers to a missing material: ' + str(mid))
            material = source['materials'][mid]
            if mid not in materials:
                materials[mid] = _texture_measurements(store, material, report)
            if material.get('textures') and row['uv'] is None:
                _block(report, 'texture_uv_missing', 'Textured active geometry has no actual UV array', part_id=key)
            if material.get('textures') and measurement.get('uv_mapped_surface_fraction', 0) < .90:
                _block(report, 'texture_uv_coverage_insufficient', 'Less than 90 percent of actual surface area has nondegenerate texture coordinates', part_id=key,
                       observed=measurement.get('uv_mapped_surface_fraction', 0))
            appearance = part.get('authoring', {}).get('appearance', {})
            spec = appearance.get('detail_support')
            if spec is not None:
                path, _ = _asset(store, spec, report, role='immutable_detail_support')
                with np.load(path, allow_pickle=False) as archive:
                    vertices = np.asarray(archive['vertices'], np.float64)
                    faces = np.asarray(archive['faces'], np.int64)
                identity = _support_identity(vertices, faces)
                if spec.get('identity') != identity:
                    raise ValueError('Immutable support identity differs from its actual array bytes')
                if len(faces) != len(row['faces']):
                    raise ValueError('Immutable support triangle count differs from active PLY')
                maximum = 0.
                for begin in range(0, len(faces), 8192):
                    expected = vertices[faces[begin:begin + 8192]].astype(np.float32)
                    actual = row['vertices'][row['faces'][begin:begin + 8192]].astype(np.float32)
                    maximum = max(maximum, float(np.max(abs(actual - expected))))
                if maximum != 0:
                    raise ValueError('Immutable support positions differ from the active textured PLY')
                supports[(entity['id'], identity)] = {'vertices': vertices, 'faces': faces, 'part_id': key}
                measurement['support_matches_actual_mesh'] = True
            if row['id'].startswith(('hair_strands', 'facial_', 'clothing_edge_')):
                mesh = _welded(row)
                measurement.update(closed=bool(mesh.is_watertight), consistent_winding=bool(mesh.is_winding_consistent))
                if not mesh.is_watertight or not mesh.is_winding_consistent:
                    _block(report, 'detail_surface_open', 'A generated fibre/facing/seam is not a closed consistently wound mesh', part_id=key)
                if row['id'].startswith('clothing_edge_'):
                    from .reconstruction_surface import nonadjacent_intersections
                    intersections = len(nonadjacent_intersections(np.asarray(mesh.vertices), np.asarray(mesh.faces)))
                    measurement['nonadjacent_intersections'] = intersections
                    if intersections:
                        _block(report, 'garment_detail_self_intersection', 'Generated garment detail intersects itself', part_id=key, pairs=intersections)
        except Exception as exc:
            _block(report, 'part_inspection_failed', type(exc).__name__ + ': ' + str(exc), part_id=key)
    attachment_count = 0
    for row in rows:
        part, key = row['part'], row['entity']['id'] + '/' + row['id']
        try:
            layer=_anatomical_layer_measurements(store,row,supports,report)
            if layer is not None:report['measurements'].setdefault('anatomical_layers',{})[key]=layer
        except Exception as exc:
            _block(report,'anatomical_layer_contact_invalid',type(exc).__name__+': '+str(exc),part_id=key)
        spec = part.get('authoring', {}).get('appearance', {}).get('surface_attachment')
        needs_attachment = row['id'].startswith(('hair_strands', 'facial_')) or row['id'] == 'clothing_edge_facing'
        if needs_attachment and spec is None:
            _block(report, 'surface_attachment_missing', 'Generated fibres/facing have no retained root binding file', part_id=key)
            continue
        if spec is None:
            continue
        try:
            path, _ = _asset(store, spec, report, role='surface_attachment')
            with np.load(path, allow_pickle=False) as archive:
                ids = np.asarray(archive['triangle_indices'], int)
                bary = np.asarray(archive['barycentric'], float)
                points = np.asarray(archive['points'], float)
                identity = str(archive['support_sha256'].item())
            support = supports.get((row['entity']['id'], identity))
            if support is None:
                raise ValueError('No immutable support with this actual identity matches the current textured mesh')
            if (ids.ndim != 1 or not len(ids) or bary.shape != (len(ids), 3) or points.shape != bary.shape
                    or not np.isfinite(bary).all() or not np.isfinite(points).all() or ids.min() < 0 or ids.max() >= len(support['faces'])
                    or bary.min() < -1e-10 or np.max(abs(bary.sum(1) - 1)) > 1e-9):
                raise ValueError('Root binding has invalid triangle indices or barycentric weights')
            reconstructed = np.einsum('nj,nji->ni', bary, support['vertices'][support['faces'][ids]])
            root_error = np.linalg.norm(reconstructed - points, axis=1)
            extent = float(np.ptp(support['vertices'], axis=0).max())
            tolerance = max(extent * 1e-6, 1e-8)
            nearest = cKDTree(np.asarray(row['vertices'], float)).query(points)[0]
            # A binding file must also belong to the delivered geometry, not to
            # a detached mesh that happens to share the correct support name.
            max_root_gap = extent * (.015 if row['id'] == 'clothing_edge_facing' else .003)
            value = {'roots': len(ids), 'support_part': support['part_id'],
                     'barycentric_max_error_m': float(root_error.max()),
                     'nearest_delivered_vertex_max_gap_m': float(nearest.max()),
                     'root_error_limit_m': tolerance, 'delivered_root_gap_limit_m': max_root_gap}
            report['measurements'].setdefault('attachments', {})[key] = value
            attachment_count += len(ids)
            if root_error.max() > tolerance or nearest.max() > max_root_gap:
                _block(report, 'surface_attachment_detached', 'Actual binding or delivered fibre roots differ from their current surface', part_id=key, measurements=value)
        except Exception as exc:
            _block(report, 'surface_attachment_invalid', type(exc).__name__ + ': ' + str(exc), part_id=key)
    for eid, group in by_entity.items():
        authoring = group[0]['entity'].get('geometry', {}).get('authoring', {})
        detail = authoring.get('production_detail')
        portrait = authoring.get('type') == 'semantic_portrait' or args.get('profile') == 'portrait'
        names = {row['id'] for row in group}
        if portrait and not isinstance(detail, dict):
            _block(report, 'portrait_applicability_missing', 'Source has no retained production-detail applicability contract', entity_id=eid)
        if portrait:
            required = {'anatomy'} | {'eye_' + str(i) + '_' + piece for i in (0, 1) for piece in ('sclera', 'iris', 'pupil')}
            missing = sorted(required - names)
            if missing:
                _block(report, 'portrait_required_geometry_missing', 'Current source lacks required anatomical eye/skin components', entity_id=eid, missing=missing)
            for row in group:
                channels = set(materials.get(row['material_id'], {}))
                if not {'base_color', 'normal', 'roughness'} <= channels:
                    _block(report, 'portrait_material_channels_missing', 'Current portrait part lacks actual colour/normal/roughness files', part_id=eid + '/' + row['id'],
                           missing=sorted({'base_color', 'normal', 'roughness'} - channels))
            anatomy_row=next((row for row in group if row['id']=='anatomy'),None)
            if anatomy_row is not None:
                appearance=anatomy_row['part'].get('authoring',{}).get('appearance',{})
                spec=appearance.get('detail_support',{})
                support=supports.get((eid,spec.get('identity')))
                try:
                    if support is None:raise ValueError('Current anatomy has no support already verified against its actual PLY')
                    report['measurements'].setdefault('anatomical_surfaces',{})[eid]=_anatomical_surface_measurements(store,anatomy_row,support,report)
                except Exception as exc:
                    _block(report,'anatomical_reference_or_surface_invalid',type(exc).__name__+': '+str(exc),entity_id=eid)
        if isinstance(detail, dict):
            checks = detail.get('checks', {})
            for feature, expected in (('hair', 'hair_strands'), ('brow', 'facial_brow'), ('beard', 'facial_beard'), ('garment', 'clothing_edge_facing')):
                applicability = checks.get(feature)
                if not isinstance(applicability, dict):
                    continue
                state = applicability.get('status')
                if state == 'generated_with_geometric_checks' and expected not in names:
                    _block(report, 'applicable_detail_missing', 'Applicable production detail is absent from actual geometry', entity_id=eid, feature=feature)
                if state in {'disabled', 'garment_detail_collision_not_resolved', 'all_guides_reached_support_boundary', 'insufficient_cloth_support_for_facing'}:
                    _block(report, 'applicable_detail_unresolved', 'An applicable production feature has not completed its geometry gate', entity_id=eid, feature=feature, observed_state=state)
            if portrait and 'hair' in names and 'hair_strands' not in names:
                _block(report, 'hair_volume_without_strands', 'Observed hair volume has no delivered source-bound strands', entity_id=eid)
        try:
            _eye_measurements(group, report, eid, authoring, next((row for row in group if row['id'] == 'anatomy'), None))
        except Exception as exc:
            _block(report, 'eye_geometry_inspection_failed', type(exc).__name__ + ': ' + str(exc), entity_id=eid)
    report['measurements']['parts'] = measured
    report['measurements']['materials'] = materials
    report['counts'] = {'entity_count': len(by_entity), 'part_count': len(rows),
                        'vertex_count': sum(len(row['vertices']) for row in rows),
                        'triangle_count': sum(len(row['faces']) for row in rows),
                        'material_count': len(materials), 'attachment_root_count': attachment_count,
                        'immutable_support_count': len(supports)}
    material_contract = {}
    for mid, maps in materials.items():
        material = copy.deepcopy(source['materials'][mid])
        for channel, spec in list(material.get('textures', {}).items()):
            spec = {'path': spec} if isinstance(spec, str) else spec
            material['textures'][channel] = {key: value for key, value in spec.items() if key not in {'path', 'sha256'}}
            material['textures'][channel]['pixel_sha256'] = maps[channel]['pixel_sha256']
        material_contract[mid] = material
    report['data_fingerprint'] = digest({'parts': {key: value['data_identity'] for key, value in measured.items()},
                                       'materials': material_contract})
    for artifact in report['artifacts']:
        if not Path(artifact['path']).is_file() or file_sha256(artifact['path']) != artifact['sha256']:
            _block(report, 'dependency_changed_during_inspection', artifact['path'])
    return _finish(report)


def _receipt(store, args, artifact, report):
    if not args.get('receipt_path'):
        return
    from .workflow import ProjectWorkflow
    path, _ = _asset(store, args['receipt_path'], report, role='native_producer_receipt')
    receipt = ProjectWorkflow(store)._read_sealed(path)
    if receipt.get('sha256') != artifact['sha256']:
        raise ValueError('Native producer receipt does not bind these candidate bytes')
    current = source_basis(store.snapshot(), store.project_dir)
    if receipt.get('basis', {}).get('fingerprint') != current['fingerprint']:
        raise ValueError('Native producer receipt belongs to a different current source/dependency basis')
    report['producer_receipt_verified'] = True


def _gltf_array(gltf, index):
    """Read a pygltflib accessor independently of Studio's GLB implementation."""
    accessor = gltf.accessors[index]
    if accessor.sparse is not None:
        raise ValueError('Sparse accessor comparison needs an explicit independent sparse decoder')
    view = gltf.bufferViews[accessor.bufferView]
    if view.buffer != 0:
        raise ValueError('A portable GLB must have an embedded primary buffer')
    types = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
    widths = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT2': 4, 'MAT3': 9, 'MAT4': 16}
    dtype, width = np.dtype(types[accessor.componentType]), widths[accessor.type]
    offset = (view.byteOffset or 0) + (accessor.byteOffset or 0)
    stride = view.byteStride or dtype.itemsize * width
    blob = gltf.binary_blob()
    if stride < dtype.itemsize * width or offset + max(0, accessor.count - 1) * stride + dtype.itemsize * width > len(blob):
        raise ValueError('GLB accessor exceeds its actual binary buffer')
    return np.ndarray((accessor.count, width), dtype=dtype, buffer=blob, offset=offset,
                      strides=(stride, dtype.itemsize)).copy()


def _gltf_image(gltf, texture_index):
    texture = gltf.textures[texture_index]
    image = gltf.images[texture.source]
    if image.bufferView is None:
        raise ValueError('Production GLB texture must be embedded in the inspected bytes')
    view = gltf.bufferViews[image.bufferView]
    begin = view.byteOffset or 0
    payload = gltf.binary_blob()[begin:begin + view.byteLength]
    with Image.open(io.BytesIO(payload)) as decoded:
        decoded.load()
        return np.asarray(decoded.convert('RGBA'))


def _gltf_instances(gltf):
    """Evaluate active GLTF node transforms using the independent schema reader."""
    from scipy.spatial.transform import Rotation
    scene = gltf.scenes[gltf.scene or 0]
    result = {}
    def visit(index, parent, chain):
        if index in chain:
            raise ValueError('GLB scene node graph contains a cycle')
        node = gltf.nodes[index]
        if node.matrix:
            local = np.asarray(node.matrix, float).reshape(4, 4, order='F')
        else:
            local = np.eye(4)
            local[:3, :3] = Rotation.from_quat(node.rotation or [0, 0, 0, 1]).as_matrix() @ np.diag(node.scale or [1, 1, 1])
            local[:3, 3] = node.translation or [0, 0, 0]
        matrix = parent @ local
        if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix[:3, :3])) < 1e-15:
            raise ValueError('GLB node transform is invalid or singular')
        if node.mesh is not None:
            result.setdefault(node.mesh, []).append((index, matrix))
        for child in node.children or []:
            visit(child, matrix, chain + (index,))
    for node in scene.nodes:
        visit(node, np.eye(4), ())
    return result


def _linear_to_srgb8(value):
    value = np.clip(value, 0, 1)
    value = np.where(value <= .0031308, value * 12.92, 1.055 * np.power(value, 1 / 2.4) - .055)
    return np.rint(value * 255).clip(0, 255).astype(np.uint8)


def _material_pixels(store, material, channel):
    spec = material.get('textures', {}).get(channel)
    spec = {'path': spec} if isinstance(spec, str) else spec
    if not spec:
        return None
    with Image.open(_resolve(store, spec['path'])) as image:
        if channel in {'base_color', 'normal'}:
            values = np.asarray(image.convert('RGB'))
            if channel == 'normal':
                return values
            value = values.astype(float) / 255
            if spec.get('color_space', 'srgb').lower() == 'srgb':
                value = np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4)
            return _linear_to_srgb8(value * np.asarray(material.get('texture_factors', {}).get(channel, 1)))
        values = np.asarray(image).astype(float)
        if values.ndim == 3:
            values = values[:, :, :3].mean(2)
        divisor = 1 if image.mode == 'F' else 65535 if image.mode.startswith('I;16') or image.mode == 'I' and values.max() > 255 else 255
        values /= divisor
        values = np.clip(values * float(material.get('texture_factors', {}).get(channel, 1)), .001 if channel == 'roughness' else 0, 1)
        return np.rint(values * 255).astype(np.uint8)


def _inspect_material_emission(store, gltf, delivered, material, report, material_id):
    """Compare the two independent glTF emission fields and the source bake."""
    spec = material.get('textures', {}).get('emission')
    pixels = None
    if spec:
        from .assets import _linear_color_pixels
        spec = {'path': spec} if isinstance(spec, str) else spec
        # The authored texture already contains radiance, including intensity.
        radiance = _linear_color_pixels(_resolve(store, spec['path']), spec)
        expected_strength = max(1., float(radiance.max()))
        expected_color = [1., 1., 1.]
        pixels = _linear_to_srgb8(radiance / expected_strength)
    else:
        color = material.get('emission_color')
        if color is None:
            color = material.get('base_color', [1, 1, 1]) if material.get('type') == 'emissive' else [0, 0, 0]
        color = np.asarray(color, dtype=float)
        if color.shape != (3,) or not np.isfinite(color).all() or np.any(color < 0):
            raise ValueError(f'Native emission color is invalid on material {material_id}')
        # glTF limits the multiplier color to [0, 1], retaining HDR in strength.
        scale = max(1., float(color.max()))
        native_strength = float(material.get('native', {}).get('emission_strength', material.get('emission_strength', 1)))
        if not np.isfinite(native_strength) or native_strength < 0:
            raise ValueError(f'Native emission strength is invalid on material {material_id}')
        expected_color = (color / scale).tolist()
        expected_strength = native_strength * scale if color.any() else 1.

    color = np.asarray(delivered.emissiveFactor if delivered.emissiveFactor is not None else [0, 0, 0], dtype=float)
    extension_name = 'KHR_materials_emissive_strength'
    extensions = delivered.extensions or {}
    strength = float(extensions.get(extension_name, {}).get('emissiveStrength', 1))
    color_matches = color.shape == (3,) and np.allclose(color, expected_color, atol=1e-8, rtol=1e-8)
    strength_matches = bool(np.isclose(strength, expected_strength, atol=1e-8, rtol=1e-8))
    if not color_matches:
        _block(report, 'export_emission_color_changed', 'Consumer emissiveFactor differs from the current native material', material_id=material_id)
    if not strength_matches:
        _block(report, 'export_emission_strength_changed', 'Consumer emissiveStrength differs from the current native material', material_id=material_id)
    if extension_name in extensions and extension_name not in (gltf.extensionsUsed or []):
        _block(report, 'export_emission_extension_undeclared', 'Consumer strength extension is absent from extensionsUsed', material_id=material_id)
    if not spec and delivered.emissiveTexture is not None:
        _block(report, 'export_emission_texture_unexpected', 'Consumer material adds an emission texture absent from the native material', material_id=material_id)
    return {'color_matches': bool(color_matches), 'strength_matches': strength_matches,
            'expected_factor': expected_color, 'observed_factor': color.tolist() if np.isfinite(color).all() else None,
            'expected_strength': expected_strength, 'observed_strength': strength if np.isfinite(strength) else None}, pixels


def inspect_export(store, args):
    """Read actual GLB bytes using pygltflib and trimesh; compare current source."""
    report = _new('export')
    try:
        path, artifact = _asset(store, args.get('path'), report, role='glb_candidate')
        report['artifact'] = artifact
        _receipt(store, args, artifact, report)
        from pygltflib import GLTF2
        import trimesh
        gltf = GLTF2().load(str(path))
        consumer = trimesh.load_scene(path, process=False, maintain_order=True)
        if not consumer.geometry:
            raise ValueError('Independent trimesh consumer decoded no geometry')
        report['consumer'] = {'parsers': ['pygltflib', 'trimesh'],
                              'geometry_count': len(consumer.geometry), 'instance_count': len(consumer.graph.nodes_geometry)}
        for mesh in consumer.geometry.values():
            if not np.isfinite(mesh.vertices).all() or not len(mesh.faces):
                raise ValueError('Independent trimesh consumer decoded invalid geometry')
        from .snapshot import prepare_snapshot
        source = store.snapshot()
        snapshot = prepare_snapshot(source, store.project_dir, time=args.get('time'))
        expected = _mesh_rows(store, snapshot)
        bindings = {(row['entity']['id'], row['part'].get('id')): row for row in expected}
        consumed, material_ids, triangles, compared, max_error = set(), set(), 0, 0, 0.
        instances = _gltf_instances(gltf)
        active_primitives = 0
        z_to_y = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
        for mesh_index, mesh in enumerate(gltf.meshes):
            nodes = instances.get(mesh_index, [])
            if not nodes:
                continue
            if len(nodes) != 1:
                _block(report, 'export_extra_geometry_instances', 'A current native part is instanced more than once by the consumer', mesh=mesh_index, instances=len(nodes))
            node_matrix = nodes[0][1]
            for primitive in mesh.primitives:
                active_primitives += len(nodes)
                if primitive.mode not in (None, 4):
                    raise ValueError('Consumer primitive is not a triangle mesh')
                vertices = _gltf_array(gltf, primitive.attributes.POSITION)
                faces = (_gltf_array(gltf, primitive.indices).reshape(-1, 3) if primitive.indices is not None
                         else np.arange(len(vertices)).reshape(-1, 3))
                if not np.isfinite(vertices).all() or faces.max() >= len(vertices):
                    raise ValueError('Consumer primitive has invalid positions or indices')
                triangles += len(faces) * len(nodes)
                material_ids.add(primitive.material)
                extras = primitive.extras or {}
                binding = (extras.get('source_entity_id'), extras.get('source_part_id'))
                row = bindings.get(binding)
                if row is None:
                    _block(report, 'export_primitive_unbound', 'Independent primitive has no matching current active source part', binding=list(binding))
                    continue
                consumed.add(binding)
                if primitive.material is None or (gltf.materials[primitive.material].extras or {}).get('imaginery_material_id') != row['material_id']:
                    _block(report, 'export_material_assignment_changed', 'Consumer primitive uses a different native material', binding=list(binding))
                if len(faces) != len(row['faces']):
                    _block(report, 'export_triangle_count_changed', 'Consumer triangle count differs from current native part', binding=list(binding), expected=len(row['faces']), observed=len(faces))
                    continue
                if gltf.animations or gltf.skins:
                    # Static geometry equality is not an animation evaluation.
                    # State this outstanding consumer obligation explicitly.
                    _block(report, 'animated_consumer_pose_not_evaluated', 'Animated/skinned export needs a declared consumer pose-time comparison', binding=list(binding))
                    continue
                matrix = row['matrix']
                expected_faces = row['faces']
                if ((gltf.extras or {}).get('export_mode') in {'source', 'static_snapshot'}
                        and np.linalg.det(matrix[:3, :3]) < 0):
                    expected_faces = expected_faces[:, [0, 2, 1]]
                target = (row['vertices'] @ matrix[:3, :3].T + matrix[:3, 3]) @ z_to_y.T
                consumed_vertices = vertices @ node_matrix[:3, :3].T + node_matrix[:3, 3]
                tolerance = max(float(np.ptp(target, axis=0).max()) * 3e-6, 2e-7)
                error = 0.
                for start in range(0, len(faces), 8192):
                    difference = consumed_vertices[faces[start:start + 8192]] - target[expected_faces[start:start + 8192]]
                    error = max(error, float(np.max(abs(difference))))
                max_error = max(max_error, error)
                compared += 1
                if error > tolerance:
                    _block(report, 'export_geometry_changed', 'Independent decoded triangles differ from current native geometry', binding=list(binding), maximum_error_m=error, tolerance_m=tolerance)
                if primitive.attributes.NORMAL is None:
                    _block(report, 'export_normals_missing', 'Consumer primitive has no normal attribute', binding=list(binding))
                else:
                    normals = _gltf_array(gltf, primitive.attributes.NORMAL)
                    if normals.shape != vertices.shape or not np.isfinite(normals).all() or np.min(np.linalg.norm(normals, axis=1)) < .9:
                        _block(report, 'export_normals_invalid', 'Independent decoded normals are invalid', binding=list(binding))
                    elif row['normals'] is not None or row['part'].get('face_normals', False):
                        actual_normals = normals @ np.linalg.inv(node_matrix[:3, :3])
                        actual_normals /= np.linalg.norm(actual_normals, axis=1)[:, None]
                        if row['part'].get('face_normals', False):
                            source_triangles = row['vertices'][row['faces']].astype(np.float64)
                            geometric = np.cross(source_triangles[:, 1] - source_triangles[:, 0],
                                                 source_triangles[:, 2] - source_triangles[:, 0])
                            geometric = geometric @ np.linalg.inv(matrix[:3, :3]) @ z_to_y.T
                            lengths = np.linalg.norm(geometric, axis=1)
                            if np.any(lengths == 0):
                                raise ValueError('Native face-normal policy has a zero-area source triangle')
                            expected_corner_normals = np.repeat((geometric / lengths[:, None])[:, None, :], 3, axis=1)
                        else:
                            expected_normals = row['normals'] @ np.linalg.inv(matrix[:3, :3]) @ z_to_y.T
                            expected_normals /= np.linalg.norm(expected_normals, axis=1)[:, None]
                            expected_corner_normals = expected_normals[expected_faces]
                        normal_error = 0.
                        for start in range(0, len(faces), 8192):
                            normal_error = max(normal_error, float(np.max(abs(actual_normals[faces[start:start + 8192]] - expected_corner_normals[start:start + 8192]))))
                        if normal_error > 2e-5:
                            _block(report, 'export_normal_values_changed', 'Consumer normal directions differ from the current native mesh', binding=list(binding), maximum_error=normal_error)
                if source['materials'][row['material_id']].get('textures') and primitive.attributes.TEXCOORD_0 is None:
                    _block(report, 'export_uv_missing', 'Consumer textured primitive has no texture coordinates', binding=list(binding))
                elif row['uv'] is not None and primitive.attributes.TEXCOORD_0 is not None:
                    actual_uv = _gltf_array(gltf, primitive.attributes.TEXCOORD_0)
                    uv_error = 0.
                    for start in range(0, len(faces), 8192):
                        uv_error = max(uv_error, float(np.max(abs(actual_uv[faces[start:start + 8192]] - row['uv'][expected_faces[start:start + 8192]]))))
                    if not np.isfinite(actual_uv).all() or uv_error > 2e-6:
                        _block(report, 'export_uv_values_changed', 'Consumer texture coordinates differ from the native mesh', binding=list(binding), maximum_error=uv_error)
        if set(bindings) - consumed:
            _block(report, 'export_source_parts_missing', 'Active native parts are absent from independently decoded GLB', missing=[list(key) for key in sorted(set(bindings) - consumed, key=str)])
        if triangles != sum(len(row['faces']) for row in expected) or active_primitives != len(expected):
            _block(report, 'export_scene_geometry_count_changed', 'Active consumer scene instances differ from the current native part/triangle counts')
        material_checks, emission_checks = {}, {}
        for index in sorted(mid for mid in material_ids if mid is not None):
            delivered = gltf.materials[index]
            mid = (delivered.extras or {}).get('imaginery_material_id')
            if mid not in source['materials']:
                _block(report, 'export_material_unbound', 'Consumer material does not map to a current native material', material=index)
                continue
            material = source['materials'][mid]
            pbr = delivered.pbrMetallicRoughness
            values = {}
            native_textures = material.get('textures', {})
            mapped_base = bool(native_textures.get('base_color') or native_textures.get('opacity'))
            mapped_orm = bool(native_textures.get('roughness') or native_textures.get('metallic'))
            expected_base = ([1, 1, 1] if mapped_base else material.get('base_color', [.5, .5, .5])) + [1 if native_textures.get('opacity') else material.get('opacity', 1)]
            expected_roughness = 1 if mapped_orm else max(.001, material.get('roughness', .4))
            expected_metallic = 1 if mapped_orm else material.get('metallic', 1 if material.get('type') == 'metal' else 0)
            if (not np.allclose(pbr.baseColorFactor or [1, 1, 1, 1], expected_base, atol=1e-8)
                    or abs((pbr.roughnessFactor if pbr.roughnessFactor is not None else 1) - expected_roughness) > 1e-8
                    or abs((pbr.metallicFactor if pbr.metallicFactor is not None else 1) - expected_metallic) > 1e-8):
                _block(report, 'export_material_factors_changed', 'Consumer base/roughness/metallic factors differ from native mapped-channel semantics', material_id=mid)
            expected_two_sided = bool(material.get('native', {}).get('two_sided', material.get('two_sided', material.get('type') == 'diffuse')))
            if bool(delivered.doubleSided) != expected_two_sided:
                _block(report, 'export_material_sidedness_changed', 'Consumer face culling differs from the native material', material_id=mid)
            emission_checks[mid], emission_pixels = _inspect_material_emission(store, gltf, delivered, material, report, mid)
            color_channels = {'base_color', 'normal', 'emission'}
            texture_slots = {'base_color': pbr.baseColorTexture, 'normal': delivered.normalTexture,
                             'roughness': pbr.metallicRoughnessTexture, 'metallic': pbr.metallicRoughnessTexture,
                             'emission': delivered.emissiveTexture}
            for channel, info in texture_slots.items():
                expected_pixels = emission_pixels if channel == 'emission' else _material_pixels(store, material, channel)
                if expected_pixels is None:
                    continue
                if info is None:
                    _block(report, 'export_material_channel_missing', 'Consumer material lost a current texture channel', material_id=mid, channel=channel)
                    continue
                spec = native_textures[channel]
                spec = {'path': spec} if isinstance(spec, str) else spec
                transform = (info.extensions or {}).get('KHR_texture_transform', {})
                scale = spec.get('uv_scale', material.get('texture_scale', [1, 1]))
                offset = spec.get('uv_offset', material.get('texture_offset', [0, 0]))
                rotation = float(spec.get('uv_rotation', 0)) * np.pi / 180
                if ((info.texCoord or 0) != 0 or not np.allclose(transform.get('scale', [1, 1]), scale)
                        or not np.allclose(transform.get('offset', [0, 0]), offset)
                        or abs(transform.get('rotation', 0) - rotation) > 1e-9):
                    _block(report, 'export_texture_mapping_changed', 'Consumer UV sampling transform differs from native material', material_id=mid, channel=channel)
                sampler_index = gltf.textures[info.index].sampler
                if sampler_index is not None:
                    sampler = gltf.samplers[sampler_index]
                    wrap = {'repeat': 10497, 'clamp': 33071, 'mirror': 33648}.get(spec.get('wrap', 'repeat'))
                    nearest = spec.get('filter') == 'nearest'
                    if ((sampler.wrapS or 10497) != wrap or (sampler.wrapT or 10497) != wrap
                            or (sampler.magFilter or 9729) != (9728 if nearest else 9729)):
                        _block(report, 'export_texture_sampler_changed', 'Consumer wrap/filter differs from native material', material_id=mid, channel=channel)
                actual = _gltf_image(gltf, info.index)
                actual = actual[:, :, :3] if channel in color_channels else actual[:, :, 1 if channel == 'roughness' else 2]
                if actual.shape != expected_pixels.shape:
                    _block(report, 'export_texture_dimensions_changed', 'Consumer texture dimensions differ from source', material_id=mid, channel=channel)
                    continue
                error = int(np.max(abs(actual.astype(int) - expected_pixels.astype(int))))
                values[channel] = {'maximum_channel_error_8bit': error, 'pixel_sha256': _array_identity(actual),
                                   'width': actual.shape[1], 'height': actual.shape[0]}
                if error > (1 if channel != 'normal' else 0):
                    _block(report, 'export_texture_values_changed', 'Consumer texture pixels differ from current source mapping', material_id=mid, channel=channel, maximum_error_8bit=error)
            material_checks[mid] = values
        report['measurements'].update(materials=material_checks, emission=emission_checks, maximum_geometry_error_m=max_error)
        report['counts'] = {'primitive_count': active_primitives,
                            'triangle_count': triangles, 'source_triangle_count': sum(len(row['faces']) for row in expected),
                            'compared_primitive_count': compared, 'material_count': len(material_ids),
                            'verified_texture_channel_count': sum(len(value) for value in material_checks.values())}
        report['input_basis'] = source_basis(source, store.project_dir)
        if file_sha256(path) != artifact['sha256']:
            _block(report, 'export_changed_during_inspection', 'Candidate bytes changed while consumers were reading them')
    except Exception as exc:
        _block(report, 'export_consumer_failed', type(exc).__name__ + ': ' + str(exc))
    return _finish(report)


def inspect_portable(store, args):
    """Extract to a new path, reopen/compile, inspect actual dependencies and data."""
    report = _new('portable')
    try:
        path, artifact = _asset(store, args.get('path'), report, role='portable_candidate')
        report['artifact'] = artifact
        _receipt(store, args, artifact, report)
        from .portability import verify_bundle
        from .snapshot import prepare_snapshot
        manifest = verify_bundle(path)
        with tempfile.TemporaryDirectory(prefix='imaginery-production-consumer-') as directory:
            root = Path(directory).resolve() / 'relocated-project'
            with zipfile.ZipFile(path) as archive:
                for entry in archive.infolist():
                    member = Path(entry.filename)
                    if member.is_absolute() or '..' in member.parts or '\\' in entry.filename or (entry.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError('Archive member is not a portable regular relative path')
                archive.extractall(root)
            reopened = ProjectStore.open(root)
            imported = reopened.source.get('workflow', {}).get('goal', {}).get('portable_import')
            report['original_acceptance'] = 'NOT_TRANSFERRED' if imported else 'NOT_ASSESSED'
            report['publication_ready'] = False
            report['runtime_scope'] = 'Archive source/assets reopened and compiled; ordinary publication requires a fresh local assessment'
            report['fresh_local_assessment_required'] = bool(imported)
            consumed = DependencyClosure({'source': reopened.snapshot(), 'history': {'undo': reopened.history, 'redo': reopened.redo_stack}}, root)
            outside = [name for name in consumed.records if not Path(name).is_relative_to(root)]
            if outside:
                raise ValueError('Relocated project still consumes files outside its archive: ' + str(outside))
            compiled = prepare_snapshot(reopened.snapshot(), root)
            candidate = inspect_project(reopened, {'profile': args.get('profile', 'reference')})
            original = inspect_project(store, {'profile': args.get('profile', 'reference')})
            if not candidate['passed']:
                _block(report, 'portable_project_inspection_failed', 'Reopened project failed actual geometry/material inspection', findings=candidate['blockers'])
            if not original['passed']:
                _block(report, 'current_project_inspection_failed', 'Current native project is not qualified for comparison', findings=original['blockers'])
            if candidate.get('data_fingerprint') != original.get('data_fingerprint'):
                _block(report, 'portable_data_changed', 'Relocated mesh arrays or material pixels differ from current native source')
            if reopened.source['id'] != store.source['id']:
                _block(report, 'portable_source_identity_changed', 'Archive opens as a different project identity')
            consumed.verify_originals()
            report['counts'] = {'archive_member_count': len(manifest['files']) + 1,
                                'reopened_dependency_count': len(consumed.records), 'outside_dependency_count': len(outside),
                                'compiled_entity_count': len(compiled.get('entities', [])),
                                'triangle_count': candidate.get('triangle_count', 0), 'part_count': candidate.get('part_count', 0)}
            report['measurements'].update(crc_verified=True, independent_relocation_open=True,
                                           actual_snapshot_compiled=True, data_fingerprint=candidate.get('data_fingerprint'),
                                           source_data_fingerprint=original.get('data_fingerprint'))
            # Temporary paths cease to exist after this consumer.  The retained
            # proof is the exact ZIP and these decoded measurements, not stale
            # links to files inside a deleted temporary directory.
        if file_sha256(path) != artifact['sha256']:
            _block(report, 'archive_changed_during_inspection', 'Archive bytes changed while the consumer was reading them')
    except Exception as exc:
        _block(report, 'portable_consumer_failed', type(exc).__name__ + ': ' + str(exc))
    return _finish(report)


def inspect_views(store, args=None):
    """Reopen current native PNG observations; never infer visual acceptance."""
    args = dict(args or {})
    report = _new('views')
    try:
        from .workflow import ProjectWorkflow
        workflow = ProjectWorkflow(store)
        source = store.snapshot()
        views = workflow.views(source)
        records, missing = workflow._frame_evidence(views, source)
        if not views:
            _block(report, 'native_view_contract_missing', 'Source has no required native observation cameras')
        if missing:
            _block(report, 'native_views_missing_or_stale', 'Native observations do not match current source/camera/dependency bytes', views=missing)
        observed = []
        for record in records:
            path, asset = _asset(store, {'path': record['image'], 'sha256': record['sha256']}, report, role='native_view')
            with Image.open(path) as image:
                image.load()
                rgb = np.asarray(image.convert('RGB'), float) / 255
                variance = float(np.var(rgb))
                value = {'view_id': record['view_id'], 'artifact': asset, 'width': image.width, 'height': image.height,
                         'variance': variance, 'finite_pixel_count': int(np.isfinite(rgb).all(2).sum()),
                         'camera': record['camera'], 'job_id': record['job_id']}
                if min(image.size) < int(args.get('minimum_dimension', 64)) or not np.isfinite(rgb).all() or variance <= 1e-8:
                    _block(report, 'native_view_invalid_or_constant', 'Actual native frame is too small, nonfinite or constant', view_id=record['view_id'])
                observed.append(value)
        report['measurements']['views'] = observed
        report['counts'] = {'required_view_count': len(views), 'decoded_view_count': len(observed), 'missing_view_count': len(missing)}
        report['requires_visual_review'] = True
        report['input_basis'] = source_basis(source, store.project_dir)
    except Exception as exc:
        _block(report, 'native_view_inspection_failed', type(exc).__name__ + ': ' + str(exc))
    return _finish(report)

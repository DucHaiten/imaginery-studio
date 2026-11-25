"""Reopen real production files, including corrupted-but-plausible candidates."""
import copy
import hashlib
import json
from pathlib import Path
import zipfile
import zlib

import numpy as np
from PIL import Image
import pytest
import trimesh

from imaginery.assets import export_glb
from imaginery.meshes import write_ply
from imaginery.portrait_detail import _array_identity, add_material_detail_maps, build_eye_components, grow_surface_fibres
from imaginery.production_check import inspect_export, inspect_portable, inspect_project, inspect_views
from imaginery.store import ProjectStore, digest, empty_project
from test_portrait_detail_v051 import observations_for, shape_case


def asset(path, root):
    return {'path': str(path.relative_to(root)), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


@pytest.fixture
def production_project(tmp_path):
    root = tmp_path / 'native'
    root.mkdir()
    surface, frame, height, _, _ = shape_case(0)
    observations, *_ = observations_for(surface, frame, height)
    groom = grow_surface_fibres(surface, observations, frame=frame, face_height=height, count=36, seed=13)
    base = {'vertices': surface['vertices'][surface['faces']].reshape(-1, 3),
            'faces': np.arange(len(surface['faces']) * 3).reshape(-1, 3),
            'normals': surface['normals'][surface['faces']].reshape(-1, 3),
            'uv': np.tile([[.1, .1], [.9, .1], [.1, .9]], (len(surface['faces']), 1)),
            'texture_rgb': np.array([[[120, 80, 50], [140, 95, 60]], [[150, 105, 70], [130, 90, 55]]], np.uint8),
            'material_kind': 'skin'}
    parts = {'anatomy': base, 'hair_strands': groom['part']}
    for index, x in enumerate((-.03, .03)):
        globe = trimesh.creation.icosphere(subdivisions=2, radius=.013)
        globe.vertices += [x, -.04, .02]
        eyes = build_eye_components({'vertices': globe.vertices}, frame=frame, sectors=32)
        parts.update({'eye_' + str(index) + '_' + key: value for key, value in eyes['parts'].items()})
    support = root / 'support.npz'
    np.savez_compressed(support, vertices=np.asarray(surface['vertices'], np.float64), faces=np.asarray(surface['faces'], np.int64))
    identity = _array_identity(np.asarray(surface['vertices'], np.float64)) + ':' + _array_identity(np.asarray(surface['faces'], np.int64))
    source = empty_project('Actual production-file witness')
    records = []
    for name, part in parts.items():
        mesh = root / (name + '.ply')
        write_ply(mesh, part['vertices'], part['faces'], normals=part['normals'], uv=part['uv'])
        texture = root / (name + '.png')
        Image.fromarray(part['texture_rgb']).save(texture)
        maps = add_material_detail_maps(asset(texture, root), root=root, kind=part['material_kind'], prefix=name)
        source['materials'][name] = {'id': name, 'name': name, 'type': 'principled', 'base_color': [1, 1, 1],
            'roughness': .5, 'metallic': 0, 'native': {'two_sided': False},
            'textures': {'base_color': {**asset(texture, root), 'color_space': 'srgb'}, **maps['textures']}}
        appearance = {}
        if name == 'anatomy':
            appearance['detail_support'] = {**asset(support, root), 'identity': identity}
        if part.get('attachment'):
            binding = root / (name + '-attachment.npz')
            np.savez_compressed(binding, **part['attachment'])
            appearance['surface_attachment'] = asset(binding, root)
        records.append({'id': name, 'path': mesh.name, 'material': name,
                        'authoring': {'appearance': appearance}})
    source['entities'] = [{'id': 'portrait', 'kind': 'mesh', 'name': 'Detail witness',
        'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1], 'parent': None,
        'visible': True, 'material': 'anatomy', 'params': {},
        'geometry': {'parts': records, 'render_parts': True,
            'authoring': {'type': 'measured_detail_fixture', 'production_detail': {'checks': {'hair': groom['report']}}}}}]
    store = ProjectStore.create(root, source=source)
    return store, parts, surface


def _part(store, name):
    return next(part for part in store.source['entities'][0]['geometry']['parts'] if part['id'] == name)


def test_project_inspection_reopens_actual_support_roots_textures_and_eye_topology(production_project):
    store, parts, _ = production_project
    before = digest(store.snapshot())
    report = inspect_project(store, {'profile': 'reference'})
    assert report['passed'], report['blockers']
    assert report['blocker_count'] == 0 and report['part_count'] == len(parts)
    assert report['triangle_count'] == sum(len(part['faces']) for part in parts.values())
    assert report['attachment_root_count'] > 0 and report['immutable_support_count'] == 1
    assert report['measurements']['attachments']['portrait/hair_strands']['barycentric_max_error_m'] < 1e-12
    assert all(value['closed'] and value['connected_components'] == 1 for value in report['measurements']['eyes'].values())
    assert report['visual_quality'] == 'NOT_ASSESSED' and report['semantic_completeness'] == 'NOT_ASSESSED'
    assert digest(store.snapshot()) == before


def test_root_receipt_cannot_certify_detached_delivered_fibres(production_project):
    store, parts, _ = production_project
    hair = parts['hair_strands']
    write_ply(store.project_dir / 'hair_strands.ply', hair['vertices'] + [.02, 0, 0], hair['faces'], normals=hair['normals'], uv=hair['uv'])
    report = inspect_project(store)
    assert not report['passed']
    assert any(item['code'] == 'surface_attachment_detached' for item in report['blockers'])


def test_forged_support_and_binding_hashes_cannot_replace_the_active_ply(production_project):
    store, _, _ = production_project
    support = store.project_dir / 'support.npz'
    with np.load(support) as archive:
        vertices, faces = archive['vertices'].copy(), archive['faces'].copy()
    vertices[0] += [.01, 0, 0]
    np.savez_compressed(support, vertices=vertices, faces=faces)
    identity = _array_identity(vertices) + ':' + _array_identity(faces)
    _part(store, 'anatomy')['authoring']['appearance']['detail_support'] = {**asset(support, store.project_dir), 'identity': identity}
    binding = store.project_dir / 'hair_strands-attachment.npz'
    with np.load(binding) as archive:
        values = {name: archive[name].copy() for name in archive.files}
    values['support_sha256'] = identity
    np.savez_compressed(binding, **values)
    _part(store, 'hair_strands')['authoring']['appearance']['surface_attachment'] = asset(binding, store.project_dir)
    report = inspect_project(store)
    assert not report['passed']
    assert any('positions differ from the active textured PLY' in item['detail'] for item in report['blockers'])


def test_eye_translation_and_wrong_material_map_fail_actual_file_checks(production_project):
    store, parts, _ = production_project
    iris = parts['eye_0_iris']
    write_ply(store.project_dir / 'eye_0_iris.ply', iris['vertices'] + [0, -.002, 0], iris['faces'], normals=iris['normals'], uv=iris['uv'])
    material = store.source['materials']['anatomy']
    path = store.project_dir / material['textures']['normal']['path']
    Image.new('RGB', (2, 2), (0, 0, 0)).save(path)
    material['textures']['normal']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    report = inspect_project(store)
    assert not report['passed']
    assert any(item['code'] == 'eye_surface_discontinuous' for item in report['blockers'])
    assert any('Normal texture' in item['detail'] for item in report['blockers'])


def test_applicable_missing_detail_is_not_accepted_from_a_successful_producer_report(production_project):
    store, _, _ = production_project
    source = store.source['entities'][0]['geometry']
    source['parts'] = [part for part in source['parts'] if part['id'] != 'hair_strands']
    report = inspect_project(store)
    assert not report['passed']
    assert any(item['code'] == 'applicable_detail_missing' for item in report['blockers'])


def test_independent_glb_consumers_compare_geometry_and_material_channel_bytes(production_project):
    store, _, _ = production_project
    path = store.project_dir / 'candidate.glb'
    export_glb(store.snapshot(), store.project_dir, path, export_mode='static_snapshot', require_material_fidelity=True)
    report = inspect_export(store, {'path': str(path), 'require_material_fidelity': True})
    assert report['passed'], report['blockers']
    assert report['artifact']['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report['triangle_count'] == report['source_triangle_count']
    assert report['compared_primitive_count'] == report['primitive_count']
    assert report['verified_texture_channel_count'] == report['material_count'] * 3
    assert set(report['consumer']['parsers']) == {'trimesh', 'pygltflib'}


def test_valid_glb_with_changed_actual_geometry_or_missing_channel_fails(production_project):
    from pygltflib import GLTF2
    store, _, _ = production_project
    path = store.project_dir / 'candidate.glb'
    export_glb(store.snapshot(), store.project_dir, path, export_mode='static_snapshot', require_material_fidelity=True)
    document = GLTF2().load(str(path))
    primitive = document.meshes[0].primitives[0]
    accessor = document.accessors[primitive.attributes.POSITION]
    view = document.bufferViews[accessor.bufferView]
    payload = bytearray(document.binary_blob())
    offset = (view.byteOffset or 0) + (accessor.byteOffset or 0)
    position = np.ndarray((3,), dtype='<f4', buffer=payload, offset=offset)
    position[0] += .02
    document.set_binary_blob(bytes(payload))
    document.materials[primitive.material].normalTexture = None
    changed = store.project_dir / 'changed.glb'
    document.save_binary(str(changed))
    report = inspect_export(store, {'path': str(changed)})
    assert not report['passed']
    codes = {item['code'] for item in report['blockers']}
    assert 'export_geometry_changed' in codes and 'export_material_channel_missing' in codes


def test_consumer_node_transform_and_material_factors_are_actual_output_data(production_project):
    from pygltflib import GLTF2
    store, _, _ = production_project
    path = store.project_dir / 'candidate.glb'
    export_glb(store.snapshot(), store.project_dir, path, export_mode='static_snapshot', require_material_fidelity=True)
    document = GLTF2().load(str(path))
    document.nodes[document.scenes[0].nodes[0]].translation = [.15, 0, 0]
    primitive = document.meshes[0].primitives[0]
    document.materials[primitive.material].pbrMetallicRoughness.baseColorFactor = [.25, 1, 1, 1]
    changed = store.project_dir / 'changed-transform.glb'
    document.save_binary(str(changed))
    report = inspect_export(store, {'path': str(changed)})
    codes = {item['code'] for item in report['blockers']}
    assert not report['passed']
    assert 'export_geometry_changed' in codes and 'export_material_factors_changed' in codes


@pytest.mark.parametrize(('authored', 'color', 'strength'), [
    ({}, [0, 0, 0], 1),
    ({'type': 'emissive'}, [1, 1, 1], 1),
    ({'type': 'emissive', 'base_color': [.8, .6, .4], 'emission_color': None}, [.8, .6, .4], 1),
    ({'emission_color': [1, .78, .51], 'emission_strength': 2}, [1, .78, .51], 2),
    ({'emission_color': [2, 1, .5], 'emission_strength': 2, 'native': {'emission_strength': 3}}, [1, .5, .25], 6),
    ({'emission_color': [1, .78, .51], 'emission_strength': 0}, [1, .78, .51], 0),
])
def test_glb_consumer_checks_emission_color_and_strength_defaults(production_project, authored, color, strength):
    store, _, _ = production_project
    material = store.source['materials']['anatomy']
    if authored.get('type') == 'emissive':
        material.pop('base_color')
    material.update(authored)
    path = store.project_dir / 'emission.glb'
    export_glb(store.snapshot(), store.project_dir, path, export_mode='static_snapshot', require_material_fidelity=True)
    report = inspect_export(store, {'path': str(path), 'require_material_fidelity': True})
    assert report['passed'], report['blockers']
    measured = report['measurements']['emission']['anatomy']
    assert measured['color_matches'] and measured['strength_matches']
    assert measured['expected_factor'] == measured['observed_factor'] == color
    assert measured['expected_strength'] == measured['observed_strength'] == strength


def test_glb_consumer_rejects_missing_or_changed_emission_independently(production_project):
    from pygltflib import GLTF2
    store, _, _ = production_project
    store.source['materials']['anatomy'].update(emission_color=[1, .78, .51], emission_strength=2)
    original = store.project_dir / 'emission.glb'
    export_glb(store.snapshot(), store.project_dir, original, export_mode='static_snapshot', require_material_fidelity=True)
    extension = 'KHR_materials_emissive_strength'
    edits = [
        (lambda gltf, mat: setattr(mat, 'emissiveFactor', None), 'export_emission_color_changed'),
        (lambda gltf, mat: setattr(mat, 'emissiveFactor', [1, .1, .51]), 'export_emission_color_changed'),
        (lambda gltf, mat: mat.extensions.pop(extension), 'export_emission_strength_changed'),
        (lambda gltf, mat: mat.extensions[extension].update(emissiveStrength=3), 'export_emission_strength_changed'),
        (lambda gltf, mat: gltf.extensionsUsed.remove(extension), 'export_emission_extension_undeclared'),
    ]
    for index, (edit, code) in enumerate(edits):
        document = GLTF2().load(str(original))
        material = next(item for item in document.materials if item.extras.get('imaginery_material_id') == 'anatomy')
        edit(document, material)
        changed = store.project_dir / f'emission-changed-{index}.glb'
        document.save_binary(str(changed))
        report = inspect_export(store, {'path': str(changed), 'require_material_fidelity': True})
        assert not report['passed']
        assert {(item['code'], item.get('material_id')) for item in report['blockers']} == {(code, 'anatomy')}


def test_glb_consumer_checks_baked_emission_texture_without_a_second_multiplier(production_project):
    from pygltflib import GLTF2
    store, _, _ = production_project
    emission = store.project_dir / 'emission.png'
    Image.new('RGB', (2, 2), (255, 192, 128)).save(emission)
    material = store.source['materials']['anatomy']
    material['textures']['emission'] = {**asset(emission, store.project_dir), 'color_space': 'linear'}
    material.update(emission_color=[1, .78, .51], emission_strength=2)
    original = store.project_dir / 'textured-emission.glb'
    export_glb(store.snapshot(), store.project_dir, original, export_mode='static_snapshot', require_material_fidelity=True)
    report = inspect_export(store, {'path': str(original), 'require_material_fidelity': True})
    assert report['passed'], report['blockers']
    assert report['measurements']['emission']['anatomy']['observed_strength'] == 1
    assert report['measurements']['materials']['anatomy']['emission']['maximum_channel_error_8bit'] <= 1

    document = GLTF2().load(str(original))
    delivered = next(item for item in document.materials if item.extras.get('imaginery_material_id') == 'anatomy')
    delivered.emissiveTexture = None
    changed = store.project_dir / 'textured-emission-missing.glb'
    document.save_binary(str(changed))
    report = inspect_export(store, {'path': str(changed), 'require_material_fidelity': True})
    assert not report['passed']
    assert [(item['code'], item.get('channel')) for item in report['blockers']] == [
        ('export_material_channel_missing', 'emission')]


def test_portable_archive_is_relocated_compiled_and_compared_to_current_source(production_project):
    from imaginery.portability import bundle_project
    store, _, _ = production_project
    path = store.project_dir / 'candidate.zip'
    bundle_project(store, path)
    report = inspect_portable(store, {'path': str(path)})
    assert report['passed'], report['blockers']
    assert report['outside_dependency_count'] == 0
    assert report['compiled_entity_count'] == 1 and report['triangle_count'] > 0
    assert report['measurements']['independent_relocation_open']
    assert report['measurements']['actual_snapshot_compiled']
    assert report['measurements']['data_fingerprint'] == report['measurements']['source_data_fingerprint']
    assert all(Path(item['path']).is_file() for item in report['artifacts'])


def test_crc_and_manifest_valid_archive_that_reaches_outside_still_fails(production_project):
    from imaginery.portability import bundle_project, verify_bundle
    store, _, _ = production_project
    original = store.project_dir / 'original.zip'
    bundle_project(store, original)
    with zipfile.ZipFile(original) as archive:
        payloads = {name: archive.read(name) for name in archive.namelist()}
    source = json.loads(payloads['project.json'])
    source['entities'][0]['geometry']['parts'][0]['path'] = str(store.project_dir / 'anatomy.ply')
    payloads['project.json'] = json.dumps(source).encode()
    manifest = json.loads(payloads['bundle-manifest.json'])
    for entry in manifest['files']:
        data = payloads[entry['path']]
        entry.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), crc32=zlib.crc32(data) & 0xffffffff)
    payloads['bundle-manifest.json'] = json.dumps(manifest).encode()
    path = store.project_dir / 'external.zip'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in payloads.items():
            archive.writestr(name, data)
    verify_bundle(path)
    report = inspect_portable(store, {'path': str(path)})
    assert not report['passed']
    assert any('outside its archive' in item['detail'] for item in report['blockers'])


def test_views_do_not_accept_a_png_or_completed_label_without_native_current_evidence(production_project):
    from imaginery.workflow import configure
    store, _, _ = production_project
    store.source['workflow'] = configure(store.snapshot(), {'goal': {'intent': 'Observe actual geometry', 'profile': 'reference_asset'}})
    empty = inspect_views(store)
    assert not empty['passed'] and empty['decoded_view_count'] == 0
    folder = store.project_dir / 'renders' / 'pretended'
    folder.mkdir(parents=True)
    Image.new('RGB', (256, 256), (150, 100, 80)).save(folder / 'frame.png')
    (folder / 'job.json').write_text(json.dumps({'status': 'completed', 'id': 'pretended'}))
    report = inspect_views(store)
    assert not report['passed'] and report['decoded_view_count'] == 0
    assert report['requires_visual_review'] is True
    assert report['visual_quality'] == 'NOT_ASSESSED'


@pytest.mark.parametrize('height,proportions',[(.123,[1.06,.95,1.01]),(.19,[.96,1.04,1.02])])
def test_anatomical_check_preserves_complete_template_and_measures_actual_folds(tmp_path,height,proportions):
    from imaginery.reconstruction_portrait import load_anatomy
    from imaginery.production_check import _anatomical_surface_measurements,_new
    anatomy=load_anatomy(face_height_m=height)
    interior={tuple(sorted(map(int,face))) for region in anatomy['eye_regions'] for face in region['faces']}
    exterior=np.asarray([face for face in anatomy['faces'] if tuple(sorted(map(int,face))) not in interior],np.int64)
    canonical=anatomy['vertices'];vertices=canonical*np.asarray(proportions)
    arrays={'vertices':np.asarray(canonical,np.float64),'exterior_faces':exterior,
            'landmark_vertices':anatomy['landmark_vertices'],'source_vertex_ids':anatomy['template_vertex_indices'],
            'face_height_m':np.asarray(height),'neck_extent_face_heights':np.asarray(.8),
            'subdivision_levels':np.asarray(0),'template_sha256':np.asarray(anatomy['template_sha256'])}
    root=tmp_path/'anatomical';root.mkdir();reference=root/'canonical.npz';np.savez_compressed(reference,**arrays)
    mesh=root/'anatomy.ply';write_ply(mesh,vertices,anatomy['faces'])
    from imaginery.assets import _read_ply
    delivered_v,delivered_f,_,_=_read_ply(mesh)
    store=ProjectStore.create(root,source=empty_project('Anatomical topology witness'))
    spec={**asset(reference,root),'source_template_sha256':anatomy['template_sha256']}
    bindings={'face_'+str(i):{'part_id':'anatomy','vertex':int(vertex)} for i,vertex in enumerate(anatomy['landmark_vertices'])}
    row={'entity':{'id':'head','geometry':{'authoring':{'semantic_landmarks':bindings}}},'id':'anatomy',
        'vertices':delivered_v,'faces':delivered_f,
        'part':{'path':mesh.name,'authoring':{'appearance':{'anatomical_reference':spec}}}}
    support={'vertices':vertices.copy(),'faces':anatomy['faces'].copy()}
    report=_new('project');measured=_anatomical_surface_measurements(store,row,support,report)
    assert not report['blockers'] and measured['missing_canonical_exterior_triangles']==0
    assert measured['exterior_faces_rotated_over_90_degrees']==0
    assert measured['actual_float32_self_intersection_pairs']==0
    assert measured['surface_quality_requires_native_review'] is True
    assert all(value['actual_dihedral_over_90']==0 for value in measured['smooth_facial_regions'].values())
    assert measured['delivered_semantic_binding']['actual_float32_position_max_error_m']==0
    old=bindings['face_33']['vertex'];bindings['face_33']['vertex']=bindings['face_263']['vertex']
    report=_new('project');measured=_anatomical_surface_measurements(store,row,support,report)
    assert measured['delivered_semantic_binding']['actual_float32_position_max_error_m']>height*.2
    assert any(item['code']=='anatomical_semantic_binding_invalid' for item in report['blockers'])
    bindings['face_33']['vertex']=old
    # A support with one real exterior face deleted must not inherit the
    # producer's complete-anatomy label or its previous successful report.
    target=tuple(sorted(map(int,exterior[len(exterior)//2])))
    missing=np.array([tuple(sorted(map(int,face)))!=target for face in support['faces']])
    changed={'vertices':vertices.copy(),'faces':support['faces'][missing]}
    report=_new('project');measured=_anatomical_surface_measurements(store,row,changed,report)
    assert measured['missing_canonical_exterior_triangles']==1
    assert any(item['code']=='anatomical_exterior_topology_missing' for item in report['blockers'])
    # Reflect a real exterior triangle corner across its opposite edge.  The
    # source still has every face, so a part count or closure check is not a
    # witness that its anatomical orientation survived the edit.
    mouth=canonical[anatomy['landmark_vertices'][[13,14,61,291]]].mean(0)
    chosen=exterior[np.argmin(np.linalg.norm(canonical[exterior].mean(1)-mouth,axis=1))]
    a,b,c=map(int,chosen);folded=vertices.copy();edge=vertices[b]-vertices[a];edge/=np.linalg.norm(edge)
    foot=vertices[a]+edge*np.dot(vertices[c]-vertices[a],edge);folded[c]=2*foot-vertices[c]
    report=_new('project');measured=_anatomical_surface_measurements(store,row,{'vertices':folded,'faces':support['faces']},report)
    assert measured['exterior_faces_rotated_over_90_degrees']>0
    assert any(item['code']=='anatomical_surface_orientation_changed' for item in report['blockers'])
    # Updating the packet's own hash cannot conceal a reduced canonical prior.
    arrays['exterior_faces']=exterior[:-1];np.savez_compressed(reference,**arrays)
    row['part']['authoring']['appearance']['anatomical_reference']={**asset(reference,root),'source_template_sha256':anatomy['template_sha256']}
    with pytest.raises(ValueError,match='omits or changes'):
        _anatomical_surface_measurements(store,row,changed,_new('project'))

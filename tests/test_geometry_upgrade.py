"""Production-route regression witnesses for geometry and linked-field fixes."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.geometry import GeometryError, compile_entity, compiler_identity, read_mesh_arrays
from imaginery.meshes import MeshValidationError, active_geometry_parts, primitive_mesh_arrays, topology_report, validate_mesh_arrays, write_ply
from imaginery.fields import sample_fields, validate_baked_field_material
from imaginery.physics import CollisionWorld
from imaginery.snapshot import prepare_snapshot
from imaginery.store import empty_project


def entity(eid,kind='box',params=None,position=None):
    return {'id':eid,'kind':kind,'params':params or {},'material':'default','visible':True,
            'position':position or [0,0,0],'rotation':[0,0,0],'scale':[1,1,1]}


def scene(*entities):
    source=empty_project('Geometry acceptance');source['entities']=list(entities);return source


@pytest.mark.parametrize('faces,normals,uv',[
    ([[0,1,-1]],None,None),([[0,1,3]],None,None),([[0,1,1.5]],None,None),
    ([[0,0,2]],None,None),([[0,1,2]],[[0,0,0]]*3,None),
    ([[0,1,2]],[[0,0,1]],None),([[0,1,2]],None,[[0,0],[1,0]]),
])
def test_mesh_rejects_invalid_arrays_before_replacing_an_artifact(tmp_path,faces,normals,uv):
    path=tmp_path/'retained.ply';path.write_bytes(b'existing valid artifact')
    with pytest.raises(ValueError):write_ply(path,[[0,0,0],[1,0,0],[0,1,0]],faces,normals,uv)
    assert path.read_bytes()==b'existing valid artifact'


def test_mesh_rejects_nonfinite_vertices_and_retains_optional_attributes():
    with pytest.raises(MeshValidationError):validate_mesh_arrays([[0,0,0],[1,0,0],[0,1,float('nan')]],[[0,1,2]])
    result=validate_mesh_arrays([[0,0,0],[1,0,0],[0,1,0]],[[0,1,2]])
    assert result['normals'] is None and result['uv'] is None
    assert not result['report']['authored_uv']


def test_closed_sphere_seams_and_intentionally_open_sheet():
    sphere=primitive_mesh_arrays('sphere',{},segments=32,rings=16)
    checked=validate_mesh_arrays(*sphere,require_closed=True)
    assert checked['report']['topology']['boundary_edges']==0
    sheet=primitive_mesh_arrays('rectangle',{})
    assert not topology_report(sheet[0],sheet[1])['closed']
    with pytest.raises(MeshValidationError):validate_mesh_arrays(*sheet,require_closed=True)


def test_vertex_touching_closed_shells_are_not_a_manifold():
    v,f,n,uv=primitive_mesh_arrays('box',{})
    report=topology_report(np.concatenate([v,v+[1,1,1]]),np.concatenate([f,f+len(v)]))
    assert report['boundary_edges']==0 and report['nonmanifold_edges']==0
    assert report['nonmanifold_vertices']==1 and not report['closed']


def test_declared_topology_parts_budget_and_unknown_methods(tmp_path):
    source=scene(entity('sheet','rectangle'))
    source['geometry_requirements']={'entities':{'sheet':{'closed':False,'max_components':1,'max_triangles':2}},'required_parts':['sheet']}
    assert prepare_snapshot(source,tmp_path)['geometry_requirements_status']=='pass'
    source['geometry_requirements']['entities']['sheet']['closed']=True
    source['geometry_requirements']['required_parts'].append('neck')
    failed=prepare_snapshot(source,tmp_path)
    assert failed['geometry_requirements_status']=='fail'
    assert any(c.get('part_id')=='neck' and c['status']=='fail' for c in failed['geometry_diagnostics'])
    source['geometry_requirements']={'entities':{'sheet':{'self_intersection':False}}}
    assert prepare_snapshot(source,tmp_path)['geometry_requirements_status']=='pass'
    source=scene(entity('box'));source['geometry_requirements']={'entities':{'box':{'max_triangles':1}}}
    budget=prepare_snapshot(source,tmp_path)['geometry_requirements_report']['checks'][0]
    assert budget['status']=='fail' and budget['observed']==12 and 'not_invoked' in budget['solver']


def test_actual_fcl_contact_threshold_changes_acceptance(tmp_path):
    source=scene(entity('head'),entity('neck',position=[1.002,0,0]))
    source['geometry_requirements']={'contacts':[{'id':'join','a':'head','b':'neck','max_gap_m':0.0005}]}
    fail=prepare_snapshot(source,tmp_path)
    assert fail['geometry_requirements_status']=='fail'
    assert fail['geometry_requirements_report']['checks'][0]['observed_gap_m']==pytest.approx(0.002,abs=0.000001)
    source['entities'][1]['position'][0]=1.0002
    assert prepare_snapshot(source,tmp_path)['geometry_requirements_status']=='pass'


def test_terrain_sampling_diagnostic_is_consumed_by_declared_requirement(tmp_path):
    terrain=entity('ground','terrain',{'size':[1,1],'resolution':[4,4],'microdetail':{'amplitude':0.01,'wavelength':0.1}})
    source=scene(terrain)
    low=prepare_snapshot(source,tmp_path)
    assert low['geometry_requirements_status']=='not_requested'
    assert any(item.get('type')=='undersampled_microdetail' for item in low['geometry_diagnostics'])
    source['geometry_requirements']={'entities':{'ground':{'sampling_sufficient':True}}}
    repaired=prepare_snapshot(source,tmp_path)
    assert repaired['geometry_requirements_status']=='pass'
    assert repaired['geometry_sampling_resolutions'][0]['status']=='resolved'


def test_bound_wall_field_uses_one_mask_chart_and_does_not_double_normal(tmp_path):
    peel={'amount':0.4,'scale_m':0.2,'thickness_m':0.002,'curl_height_m':0.001,'spacing_m':0.05}
    wall=entity('wall','wall',{'width':1,'height':1,'thickness':0.2,'field_binding':{'material_id':'default','field':'peel'}})
    source=scene(wall);source['seed']=17;source['materials']['default'].update(fields={'peel':peel},field_resolution=64)
    original=copy.deepcopy(source);compiled=prepare_snapshot(source,tmp_path)
    assert source==original
    output=compiled['entities'][0];arrays=read_mesh_arrays(output['geometry'],tmp_path)
    groups=[g for g in output['geometry']['groups'] if g['surface']=='front']
    vertices=np.concatenate([arrays['positions'][g['start']:g['start']+g['count']] for g in groups])
    expected=sample_fields({'peel':peel},vertices[:,0].astype(float),vertices[:,2].astype(float),seed=17)['height_m']
    assert np.allclose(vertices[:,1],-0.1-expected,atol=0.0000001)
    material=compiled['materials'][output['params']['materials']['front']]
    manifest=validate_baked_field_material(material,tmp_path)
    assert manifest['geometry_displaced'] and manifest['geometry_binding']['surface']=='front'
    assert manifest['normal']['excluded_geometry_fields']==['peel']
    normal=material['textures']['normal'];pixels=np.asarray(Image.open(tmp_path/(normal['path'] if isinstance(normal,dict) else normal)))
    assert np.all(pixels==[128,128,255])
    assert material['texture_scale']==[1,1] and material['texture_offset']==[0.5,0]


def test_outer_field_cache_tracks_source_bytes_and_rebuilds_missing_or_corrupt_outputs(tmp_path):
    source=scene();material=source['materials']['default'];material.update(fields={'peel':{'amount':0}},field_resolution=16,textures={'base_color':'input.png'})
    Image.new('RGB',(16,16),(255,0,0)).save(tmp_path/'input.png')
    first=prepare_snapshot(source,tmp_path)['materials']['default']
    Image.new('RGB',(16,16),(0,0,255)).save(tmp_path/'input.png')
    second=prepare_snapshot(source,tmp_path)['materials']['default']
    assert first['field_manifest']!=second['field_manifest']
    path=tmp_path/second['textures']['base_color'];expected=path.read_bytes();path.write_bytes(b'corrupt output')
    repaired=prepare_snapshot(source,tmp_path)['materials']['default']
    assert path.read_bytes()==expected and repaired==second
    manifest=json.loads((tmp_path/repaired['field_manifest']).read_text())
    height=tmp_path/manifest['height_map']['path'];height.unlink()
    prepare_snapshot(source,tmp_path)
    assert height.is_file()


def test_geometry_cache_repairs_changed_part_payload_and_sdf_is_measured_closed(tmp_path):
    rock=entity('rock','rock',{'radii':[0.3,0.25,0.2],'resolution':0.05})
    result=compile_entity(rock,tmp_path,seed=7)
    assert result['mesh_validation']['topology']['closed']
    path=tmp_path/result['parts'][0]['path'];original=path.read_bytes();path.write_bytes(b'broken part')
    repeated=compile_entity(rock,tmp_path,seed=7)
    assert repeated['cache_key']==result['cache_key'] and path.read_bytes()==original
    rock['params']['simplify']={'targetTriangles':40}
    simplified=compile_entity(rock,tmp_path)
    report=simplified['features']['geometry_operations'][0]
    assert report['requested_triangles']==40
    assert report['achieved_triangles']==simplified['triangle_count']
    assert report['status'] in {'ok','constrained','budget'}


def test_original_surface_nets_two_sphere_nonmanifold_fixture_is_rejected(tmp_path):
    fixture=entity('two-spheres','boolean',{'operation':'union','resolution':0.09,'operands':[
        {'kind':'sphere','position':[0.105,0.105,0],'params':{'radius':0.15}},
        {'kind':'sphere','position':[-0.105,-0.105,0],'params':{'radius':0.15}}]})
    with pytest.raises(GeometryError,match="nonmanifold_edges.*4"):
        compile_entity(fixture,tmp_path)
    assert not list((tmp_path/'geometry').glob('*/manifest.json'))


def test_worker_override_and_dependency_content_change_cache_identity(tmp_path,monkeypatch):
    vendor=Path(__file__).resolve().parents[1]/'vendor'/'ink'
    custom=tmp_path/'custom-worker'
    shutil.copytree(vendor,custom,ignore=shutil.ignore_patterns('.git','node_modules'))
    subprocess.run(['node','-e',"require(process.argv[1]).load()",str(custom/'index.js')],check=True,capture_output=True)
    monkeypatch.setenv('IMAGINERY_INK_WORKER',str(custom/'worker.cjs'))
    target=tmp_path/'project';wall=entity('wall','wall',{'width':1,'height':1})
    first=prepare_snapshot(scene(wall),target)
    worker=custom/'worker.cjs';worker.write_text(worker.read_text()+'\n// worker identity regression\n')
    second=prepare_snapshot(scene(wall),target)
    assert first['compiler_hash']!=second['compiler_hash']
    assert first['entities'][0]['geometry']['cache_key']!=second['entities'][0]['geometry']['cache_key']
    # Older mtimes must not hide dependency changes from content identity.
    dependency=custom/'src'/'kit'/'geometry.js'
    if not dependency.is_file():dependency=next((custom/'src'/'kit').glob('*.js'))
    dependency.write_text(dependency.read_text()+'\n// dependency identity regression\n')
    import os
    os.utime(dependency,(100,100))
    third=prepare_snapshot(scene(wall),target)
    assert second['compiler_hash']!=third['compiler_hash']
    assert second['entities'][0]['geometry']['cache_key']!=third['entities'][0]['geometry']['cache_key']


def test_active_parts_collision_coverage_includes_planar_primitives(tmp_path):
    triangle=[[0,0,0],[1,0,0],[0,1,0]]
    write_ply(tmp_path/'main.ply',triangle,[[0,1,2]])
    write_ply(tmp_path/'part.ply',[[20+x,y,z] for x,y,z in triangle],[[0,1,2]])
    mesh=entity('mesh','mesh');mesh['geometry']={'path':'main.ply','render_parts':False,'parts':[{'id':'far','path':'part.ply'}]}
    assert active_geometry_parts(mesh)==[mesh['geometry']]
    world=CollisionWorld(scene(mesh,entity('sheet','rectangle',position=[0,0,0.5]),entity('round','disk',position=[4,0,0.5]),entity('hair','curves')),tmp_path)
    assert {eid for obj,eid,pid in world.objects}=={'mesh','sheet','round'}
    assert not world.coverage['complete'] and world.coverage['unsupported_entity_ids']==['hair']
    assert all(pid!='far' for obj,eid,pid in world.objects)
    assert world.overlap_capsule([0,0,0])['blocked']
    assert world.overlap_capsule([4,0,0])['blocked']
    assert 'collider_coverage' in world.sweep_capsule([10,0,0],[10.1,0,0])


def test_native_opaque_format_is_retained_without_claiming_triangle_validation(tmp_path):
    # Compilation does not parse this opaque provider-owned payload. The real
    # renderer remains responsible for accepting/rejecting its native bytes.
    path=tmp_path/'native.serialized';path.write_bytes(b'opaque native payload')
    mesh=entity('native','mesh');mesh['geometry']={'path':path.name}
    source=scene(mesh)
    compiled=prepare_snapshot(source,tmp_path)
    assert compiled['entities'][0]['geometry']['path']==path.name
    assert any(d['status']=='unknown' for d in compiled['geometry_diagnostics'])
    source['geometry_requirements']={'entities':{'native':{'closed':True}}}
    assert prepare_snapshot(source,tmp_path)['geometry_requirements_status']=='unknown'

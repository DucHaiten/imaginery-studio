"""Independent reproductions for cross-module regressions found in review."""
import hashlib
import io
import json
from pathlib import Path

from imaginery.store import ProjectStore,empty_project,validate_source


def test_primary_geometry_material_metadata_does_not_override_entity_binding(tmp_path):
    from imaginery.renderer import render_snapshot,release_native_resources
    source=empty_project('Primary geometry material binding')
    source['materials']['unused']={'id':'unused','type':'diffuse','base_color':[1,0,0]}
    source['entities']=[{'id':'ball','name':'Ball','kind':'sphere','material':'default','params':{'radius':.5},
                        'position':[0,0,.5],'rotation':[0,0,0],'scale':[1,1,1],'geometry':{'material':'unused'}}]
    validate_source(source)
    try:
        result=render_snapshot(source,tmp_path,tmp_path/'frame',settings={
            'width':32,'height':24,'spp':1,'denoise':False,'backend':'mitsuba','device':'cpu','max_depth':4})
        assert result['status']=='completed'
        assert Path(result['paths']['png']).is_file()
    finally:release_native_resources()


def test_service_published_glb_report_paths_and_sidecar_match_actual_artifact(tmp_path):
    from imaginery.service import StudioService
    store=ProjectStore.create(tmp_path,'Published export report')
    store.execute('entity.add',{'entity':{'id':'box','kind':'box','params':{'size':[1,1,1]}}})
    service=StudioService(store);output=tmp_path/'scene.glb'
    try:
        result=service.call('export.glb',{'path':str(output)})
        assert result['status']=='completed' and result['path']==str(output)
        assert result['result']['path']==str(output)
        sidecar=output.with_suffix('.export.json')
        report=json.loads(sidecar.read_text())
        assert report['path']==str(output)
        assert report['sha256']==hashlib.sha256(output.read_bytes()).hexdigest()
        assert not list((tmp_path/'candidates').glob('*.export.json'))
    finally:service.manager.close()


def test_glb_export_reads_captured_texture_bytes_during_transient_live_edit(tmp_path,monkeypatch):
    from PIL import Image
    import imaginery.assets as assets
    from imaginery.service import StudioService
    texture=tmp_path/'texture.png';Image.new('RGB',(2,2),(255,0,0)).save(texture)
    store=ProjectStore.create(tmp_path,'Retained GLB inputs')
    store.execute('entity.add',{'entity':{'id':'box','kind':'box','params':{'size':[1,1,1]}}})
    store.execute('material.update',{'id':'default','patch':{'base_color':[1,1,1],'textures':{'base_color':'texture.png'}}})
    original=texture.read_bytes();export=assets.export_glb
    def concurrent_edit(*args,**kwargs):
        Image.new('RGB',(2,2),(0,0,255)).save(texture)
        try:return export(*args,**kwargs)
        finally:texture.write_bytes(original)
    monkeypatch.setattr(assets,'export_glb',concurrent_edit)
    service=StudioService(store)
    try:
        result=service.call('export.glb',{'path':str(tmp_path/'scene.glb')})
        assert result['status']=='completed',result
        document,buffers,images=assets._read_gltf(result['path'])
        texture_id=document['materials'][0]['pbrMetallicRoughness']['baseColorTexture']['index']
        image_id=document['textures'][texture_id]['source']
        with Image.open(io.BytesIO(images[image_id])) as image:
            assert image.convert('RGB').getpixel((0,0))==(255,0,0)
        assert texture.read_bytes()==original
    finally:service.manager.close()


def test_shared_box_uv_matches_actual_native_cube_on_all_faces():
    import numpy as np
    import mitsuba as mi
    from imaginery.meshes import primitive_mesh_arrays
    mi.set_variant('llvm_ad_rgb')
    native=mi.load_dict({'type':'scene','shape':{'type':'cube','to_world':mi.ScalarTransform4f.scale(.5)}})
    vertices,faces,normals,uv=primitive_mesh_arrays('box',{})
    mesh=mi.Mesh('shared cube',len(vertices),len(faces),has_vertex_normals=True,has_vertex_texcoords=True)
    parameters=mi.traverse(mesh)
    parameters['vertex_positions']=mi.Float(vertices.ravel());parameters['faces']=mi.UInt(faces.ravel())
    parameters['vertex_normals']=mi.Float(normals.ravel());parameters['vertex_texcoords']=mi.Float(uv.ravel());parameters.update()
    shared=mi.load_dict({'type':'scene','shape':mesh})
    for axis in range(3):
        for sign in (-1,1):
            for sample in ([.17,-.11,.07],[-.19,.13,-.09]):
                position=np.array(sample);position[axis]=sign*.5
                direction=np.zeros(3);direction[axis]=-sign
                ray=mi.Ray3f(position-direction,direction)
                original=native.ray_intersect(ray);exported=shared.ray_intersect(ray)
                assert np.allclose(np.array(original.p),np.array(exported.p),atol=.000002,rtol=0)
                assert np.allclose(np.array(original.uv),np.array(exported.uv),atol=.000002,rtol=0),(axis,sign,np.array(original.uv),np.array(exported.uv))


def test_luxcore_dispatch_uses_active_representation_only(tmp_path,monkeypatch):
    """Exercise actual adapter dispatch with a recording native boundary, not GPU rendering."""
    from types import SimpleNamespace
    import imaginery.luxcore_backend as backend
    source=empty_project('Inactive imported parts');source['lights']=[]
    source['materials']['inactive_hair']={'id':'inactive_hair','type':'hair'}
    source['entities']=[{'id':'mesh','kind':'mesh','material':'default','position':[0,0,0],
        'rotation':[0,0,0],'scale':[1,1,1],'geometry':{'path':'active.ply','render_parts':False,
        'parts':[{'id':'off','path':'inactive.ply','material':'inactive_hair'}]}}]
    class RecordingAdapter(backend.SceneAdapter):
        def __init__(self):
            self.source=source;self.output=tmp_path;self.Error=self.Unsupported=RuntimeError
            self.values={};self.converted_images={};self.texture_count=0;self.loaded=[];self.mesh_paths=[]
            self.scene=SimpleNamespace(Parse=lambda value:None)
            self.audit={'shapes':{},'lights':{},'shape_index_mapping':[]}
        def camera(self):pass
        def material(self,mid,material):self.loaded.append(mid);return mid
        def mesh(self,entity,geometry,transform,name):self.mesh_paths.append(geometry.get('path'));return 'recorded_boundary',3,1
    monkeypatch.setattr(backend,'_properties',lambda value:SimpleNamespace(ToString=lambda:''))
    adapter=RecordingAdapter();adapter.build()
    assert 'inactive_hair' not in adapter.loaded
    assert adapter.mesh_paths==['active.ply']

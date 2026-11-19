import io,json
import pytest
from imaginery.store import ProjectStore,RevisionConflict
from imaginery.service import StudioService,serve_mcp,bundle_project

def test_mcp_lifecycle_edit_and_conflict(tmp_path):
    store=ProjectStore.create(tmp_path/'project');service=StudioService(store)
    requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'entity_add','arguments':{'entity':{'id':'chair','kind':'box','params':{'size':[1,1,1]}}}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'camera_set','arguments':{'expected_revision':0,'fov':42}}}]
    output=io.StringIO();serve_mcp(service,io.StringIO('\n'.join(json.dumps(x) for x in requests)),output)
    responses=[json.loads(x) for x in output.getvalue().splitlines()]
    assert responses[0]['result']['protocolVersion']=='2025-06-18'
    assert len(responses[1]['result']['tools'])>25
    assert not responses[2]['result']['isError']
    assert responses[3]['result']['isError']
    assert store.source['entities'][0]['id']=='chair'
    assert store.source['camera']['fov']==52

def test_two_process_views_refresh_before_edit(tmp_path):
    a=ProjectStore.create(tmp_path/'project');b=ProjectStore.open(tmp_path/'project')
    a.execute('camera.set',{'fov':40})
    with pytest.raises(RevisionConflict):b.execute('camera.set',{'fov':60},expected_revision=0)
    assert b.source['camera']['fov']==40
    b.execute('environment.set',{'strength':.2},expected_revision=1)
    a.refresh();assert a.source['revision']==2 and a.source['environment']['strength']==.2

def test_mesh_source_and_bundle_roundtrip(tmp_path):
    import zipfile
    store=ProjectStore.create(tmp_path/'scene');service=StudioService(store)
    service.call('mesh.create',{'id':'triangle','vertices':[[0,0,0],[1,0,0],[0,1,0]],'faces':[[0,1,2]],'uv':[[0,0],[1,0],[0,1]]})
    package=tmp_path/'portable.zip';bundle_project(store,package)
    with zipfile.ZipFile(package) as z:z.extractall(tmp_path/'other')
    reopened=ProjectStore.open(tmp_path/'other');e=reopened.source['entities'][0]
    assert reopened.resolve(e['geometry']['path']).is_file()
    assert e['params']['source_mesh']['faces']==[[0,1,2]]

def test_import_record_bundle_keeps_canonical_source_and_reopens_independently(tmp_path):
    import hashlib,shutil,zipfile
    import numpy as np
    from imaginery.assets import _read_gltf,_read_ply,evaluate_imported_clip,import_model
    from test_assets import fixture
    origin=tmp_path/'upstream';origin.mkdir()
    fixture(origin/'animated.glb',animated=True)
    document,buffers,images=_read_gltf(origin/'animated.glb')
    for index,payload in enumerate(buffers):
        name=f'upstream-{index}.bin';(origin/name).write_bytes(payload);document['buffers'][index]['uri']=name
    for index,payload in enumerate(images):
        name=f'color-{index}.png';(origin/name).write_bytes(payload);document['images'][index]={'uri':name}
    (origin/'scene.gltf').write_text(json.dumps(document));(origin/'LICENSE.txt').write_text('CC0 fixture source license\n')
    store=ProjectStore.create(tmp_path/'scene')
    imported=import_model(origin/'scene.gltf',store.project_dir,asset_id='animated')
    # Builder presets register catalog assets, not every derived import file.
    # The geometry import_record must be sufficient to preserve the bundle.
    store.source['entities']=imported['entities'];store.source['materials'].update(imported['materials']);store.save()
    assert not store.source['assets']
    expected_pose=evaluate_imported_clip(imported,store.project_dir,1,clip=0,loop=False)
    expected_vertices=_read_ply(store.project_dir/expected_pose['entities'][0]['geometry']['path'])[0]
    package=tmp_path/'portable.zip';bundle_project(store,package)
    extracted=tmp_path/'independent'
    with zipfile.ZipFile(package) as archive:archive.extractall(extracted)
    shutil.rmtree(origin);shutil.rmtree(store.project_dir)
    reopened=ProjectStore.open(extracted)
    record_path=reopened.source['entities'][0]['geometry']['import_record']
    record=json.loads((extracted/record_path).read_text());metadata=record['metadata']
    for asset in record['assets']:
        path=extracted/asset['path']
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest()==asset['sha256']
    canonical=extracted/metadata['source_path']
    assert (canonical.parent/'LICENSE.txt').read_text()=='CC0 fixture source license\n'
    reopened_document,reopened_buffers,reopened_images=_read_gltf(canonical)
    assert reopened_document['animations'] and reopened_buffers==buffers and reopened_images==images
    assert hashlib.sha256((extracted/metadata['original_path']).read_bytes()).hexdigest()==metadata['source_sha256']
    posed=evaluate_imported_clip(record_path,extracted,1,clip=0,loop=False)
    actual_vertices=_read_ply(extracted/posed['entities'][0]['geometry']['path'])[0]
    assert np.allclose(actual_vertices,expected_vertices)

def test_mesh_vertex_edits_recompile_and_import_metadata_does_not_delete_geometry(tmp_path):
    from imaginery.snapshot import prepare_snapshot
    store=ProjectStore.create(tmp_path/'scene');service=StudioService(store)
    service.call('mesh.create',{'id':'triangle','vertices':[[0,0,0],[1,0,0],[0,1,0]],'faces':[[0,1,2]]})
    first=prepare_snapshot(store.snapshot(),store.project_dir)['entities'][0]['geometry']
    store.execute('entity.update',{'id':'triangle','patch':{'params':{'source_mesh':{'vertices':[[0,0,0],[2,0,0],[0,1,0]]}}}})
    second=prepare_snapshot(store.snapshot(),store.project_dir)['entities'][0]['geometry']
    assert first['path']!=second['path'] and second['bounds'][1][0]==2
    store.execute('entity.add',{'entity':{'id':'imported','kind':'mesh','geometry':{'path':'test.ply'}}})
    store.execute('entity.update',{'id':'imported','patch':{'params':{'label':'metadata'}}})
    assert store.entity('imported')['geometry']['path']=='test.ply'

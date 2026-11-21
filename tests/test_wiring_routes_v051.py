"""Exercise the new connections through the public service and retained assets."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.service import StudioService, serve_mcp, tool_definitions
from imaginery.store import ProjectStore, RevisionConflict
from imaginery.provenance import file_sha256


@pytest.fixture
def service(tmp_path):
    current=StudioService(ProjectStore.create(tmp_path/'project'))
    yield current
    current.manager.close()


def _frames(root):
    frames=[]
    for index in range(2):
        pixels=np.zeros((8,10,4),np.uint8)
        pixels[2:6,2+index:5+index]=[20+index*80,160,50,140+index*80]
        path=root/f'input-{index}.png';Image.fromarray(pixels).save(path)
        frames.append({'id':f'f{index}','path':str(path),'anchor':[5+index,6]})
    return frames


def _clip():
    return {'width':24,'height':16,'layers':[{'id':'moving_shape','shapes':[
        {'id':'box','type':'rect','x':1,'y':2,'width':5,'height':6,'fill':'#e04020'}],
        'tracks':[{'property':'position','keyframes':[{'time':0,'value':[0,0]},
            {'time':'1/2','value':[8,0]}]}]}]}


def test_public_media_routes_are_discoverable_with_the_real_clock_contract(service):
    definitions={r['name']:r for r in tool_definitions()}
    assert {'media_project_3d','media_normalize_frames','media_vector_clip'}<=definitions.keys()
    for name in ('media_project_3d','media_normalize_frames','media_vector_clip'):
        fields=definitions[name]['inputSchema']['properties']
        assert {'pts','time_base','duration_ticks','expected_revision','expected_basis'}<=fields.keys()
    assert 'frames' in definitions['media_normalize_frames']['inputSchema']['required']
    operations=service.call('capability.list')['providers']
    assert all(any(p.get('command')==name for p in operations) for name in
        ('media.project_3d','media.normalize_frames','media.vector_clip'))


def test_all_new_wiring_routes_identify_the_executed_module_and_input_schema(service):
    expected={'media.project_3d':'media_projection','media.normalize_frames':'media_projection',
        'media.vector_clip':'media_projection','depth.reconstruct':'producer_wiring',
        'media.speech_to_face':'producer_wiring','face.compose_body':'producer_wiring',
        'space.create_world':'producer_wiring','gpu.preview':'gpu_preview','gpu.queue':'gpu_queue',
        'actor.deformation':'actors','verification.bind_scope':'scope_wiring',
        'verification.repair_from_diagnosis':'control_wiring',
        'production.review_context':'control_wiring','production.review_image':'control_wiring'}
    providers={p['command']:p for p in service.call('capability.list')['providers']}
    definitions={r['name']:r for r in tool_definitions()}
    for operation,module in expected.items():
        assert providers[operation]['module']==module
        path=Path(providers[operation]['implementation_path'])
        assert path.name==module+'.py' and path.is_file()
        assert providers[operation]['implementation_hash']==file_sha256(path)
        assert definitions[operation.replace('.','_')]['inputSchema']['properties']
    from imaginery.operation_status import result_exit_code
    assert result_exit_code({'status':'space_unresolved','world_created':False})==3


@pytest.mark.parametrize('operation,units,frame',[
    ('gpu.queue','1','none'),('gpu.preview','mixed','Z_UP'),
    ('production.review_context','mixed','none'),('production.review_image','mixed','none'),
    ('verification.bind_scope','mixed','none'),('verification.repair_from_diagnosis','mixed','Z_UP'),
])
def test_typed_lookup_finds_wiring_profiles_and_rejects_a_wrong_unit(service,operation,units,frame):
    request={'operation':operation,'units':units,'frame':frame}
    result=service.call('capability.resolve',request)
    assert result['status']=='resolved' and result['provider']['command']==operation
    assert not result['provider']['mismatch']
    rejected=service.call('capability.resolve',{**request,'units':'m'})
    assert rejected['status']=='requires_implementation' and rejected['provider'] is None
    assert 'units' in rejected['rejected'][0]['mismatch']


def test_normalized_public_asset_keeps_pixels_clock_and_source_closure(service,tmp_path):
    frames=_frames(tmp_path);before=service.store.source['revision']
    result=service.call('media.normalize_frames',{'frames':frames,'pts':[90,93],
        'time_base':'1/30','duration_ticks':[3,7],'trim':True,'atlas':True,'film':True,
        'expected_revision':before})
    assert result['revision']==before+1 and result['registered_files']>=6
    assert result['clock']['origin_fraction']=='3'
    assert result['clock']['duration_fraction']=='1/3'
    assert result['atlas']['reopen']['verified_frames']==2
    assert result['film']['verified_after_mux_close'] and result['film']['alpha_preserved']
    assert len({tuple(f['anchor']) for f in result['frames']})==1
    entry=service.store.source['media_assets'][result['id']]
    assert entry['clock']==result['clock']
    for row in entry['files']:
        path=Path(row['path']);path=path if path.is_absolute() else service.store.project_dir/path
        assert path.is_file() and file_sha256(path)==row['sha256']
    reopened=ProjectStore.open(service.store.project_dir)
    assert reopened.source['media_assets'][result['id']]==entry
    # The authored source points to actual products, not a route-only receipt.
    paths={r['path'] for r in reopened.source['assets']}
    assert entry['manifest'] in paths


def test_mcp_vector_clip_runs_producer_then_registers_editable_source(service):
    request=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
        {'jsonrpc':'2.0','method':'notifications/initialized'},
        {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'media_vector_clip',
            'arguments':{'clip':_clip(),'pts':[0,1],'time_base':'1/2',
                'duration_ticks':[1,1],'atlas':{'width':64},'id':'clip_1'}}}]
    output=io.StringIO();serve_mcp(service,io.StringIO('\n'.join(json.dumps(x) for x in request)+'\n'),output)
    messages=[json.loads(x) for x in output.getvalue().splitlines()]
    response=next(x for x in messages if x.get('id')==2)
    assert 'error' not in response and not response['result'].get('isError'),response
    entry=service.store.source['media_assets']['clip_1']
    source=json.loads((service.store.project_dir/entry['source_path']).read_text())
    assert source['layers'][0]['id']=='moving_shape'
    manifest=json.loads((service.store.project_dir/entry['manifest']).read_text())
    assert manifest['editable'] and manifest['atlas']['reopen']['verified_frames']==2
    assert manifest['frames'][0]['pixel_sha256']!=manifest['frames'][1]['pixel_sha256']
    changed=service.call('media.vector_clip',{'asset_id':'clip_1','id':'clip_2',
        'edits':[{'layer_id':'moving_shape','patch':{'transform':{'opacity':.5}}}],
        'frame_count':1,'atlas':False})
    assert changed['layer_ids']==['moving_shape']
    assert file_sha256(changed['source_path'])!=file_sha256(service.store.project_dir/entry['source_path'])


def test_stale_public_media_edit_fails_before_production(service,tmp_path):
    revision=service.store.source['revision']
    service.call('entity.add',{'entity':{'id':'one','kind':'sphere'}})
    media=service.store.project_dir/'media'
    with pytest.raises(RevisionConflict):
        service.call('media.normalize_frames',{'frames':_frames(tmp_path),'expected_revision':revision})
    assert not media.exists()


def test_native_scene_projection_reaches_rgba_sprite_atlas_and_retained_asset(service):
    service.call('entity.add',{'entity':{'id':'sphere','kind':'sphere',
        'params':{'radius':1},'position':[0,0,0]}})
    service.call('camera.set',{'patch':{'position':[0,-4,1],'target':[0,0,0]}})
    revision=service.store.source['revision']
    result=service.call('media.project_3d',{'id':'native_sprite','width':24,'height':24,
        'frame_count':1,'spp':8,'settings':{'backend':'mitsuba','device':'cpu','max_depth':3},
        'atlas':True,'trim':True,'expected_revision':revision,'timeout_seconds':60})
    assert result['revision']==revision+1
    view=result['views'][0];frame=view['frames'][0]
    assert frame['source_revision']==revision and frame['alpha']['enabled']
    assert frame['alpha']['background_inferred_from_rgb'] is False
    pixels=np.asarray(Image.open(frame['path']))
    assert pixels.shape[2]==4 and pixels[:,:,3].max()>0
    assert view['atlas']['reopen']['verified_frames']==1
    assert Path(frame['native_alpha_path']).is_file()
    assert frame['render_snapshot_sha256']
    entry=service.store.source['media_assets']['native_sprite']
    reopened=ProjectStore.open(service.store.project_dir)
    assert reopened.source['media_assets']['native_sprite']==entry


def test_native_identity_includes_all_wired_gpu_source_profiles(tmp_path):
    from imaginery.provenance import _native_implementation_files
    module=Path(__file__).parents[1]/'app'/'imaginery'
    names={name for name,_ in _native_implementation_files(module)}
    assert {'native/deformation/worker.cpp','native/raster/worker.cpp','native/queue/worker.cpp',
        'native/raster/raster.hlsl','native/queue/transport_queue.hlsl'}<=names

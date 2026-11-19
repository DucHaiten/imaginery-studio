import json
import numpy as np
from test_assets import fixture
from imaginery.store import ProjectStore
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.assets import _read_ply

def test_imported_skin_clip_flows_through_source_timeline_and_undo(tmp_path):
    glb=tmp_path/'animated.glb';fixture(glb,animated=True)
    store=ProjectStore.create(tmp_path/'project');service=StudioService(store)
    service.call('model.import',{'path':str(glb),'asset_id':'animated'})
    assert len(store.source['timeline']['clips'])==1
    binding=store.source['timeline']['clips'][0]
    store.execute('timeline.clip',{'id':binding['id'],'patch':{'loop':False}})
    source=store.snapshot();a=prepare_snapshot(source,store.project_dir,time=0);b=prepare_snapshot(source,store.project_dir,time=1)
    va=_read_ply(store.project_dir/a['entities'][0]['geometry']['path'])[0];vb=_read_ply(store.project_dir/b['entities'][0]['geometry']['path'])[0]
    assert np.max(np.abs(vb-va))>.5
    assert b['entities'][0]['id']==source['entities'][0]['id']
    assert b['entities'][0]['geometry']['evaluated_clip']['time']==1
    assert store.source==source
    store.execute('undo');assert store.source['timeline']['clips'][0]['loop'] is True
    reopened=ProjectStore.open(store.project_dir);assert reopened.source['timeline']['clips'][0]['id']==binding['id']

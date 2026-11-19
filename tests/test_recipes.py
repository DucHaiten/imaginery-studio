import threading,time
from imaginery.store import ProjectStore
from imaginery.service import StudioService

def test_recipe_source_atomic_undo_and_repeat_stable_ids(tmp_path):
    s=ProjectStore.create(tmp_path/'scene');service=StudioService(s);folder=s.project_dir/'recipes';folder.mkdir();path=folder/'test.py'
    path.write_text("def build(scene):\n    scene.box('cabinet',[1,.5,2],'default',position=[0,0,1])\n")
    one=service.call('recipe.run',{'path':str(path)});assert one['ok']
    assert len(s.source['entities'])==1 and s.source['entities'][0]['id']=='cabinet'
    s.execute('entity.update',{'id':'cabinet','patch':{'position':[1,0,1]}})
    path.write_text("def build(scene):\n    scene.box('cabinet',[1.3,.5,2],'default',position=[0,0,1])\n")
    two=service.call('recipe.run',{'path':str(path)});assert two['ok'] and len(s.source['entities'])==1
    assert s.entity('cabinet')['geometry']['authoring']['size'][0]==1.3
    assert s.entity('cabinet')['position']==[1,0,1]
    before=s.snapshot();path.write_text("def build(scene):\n    scene.box('broken',[1,1,1],'default')\n    raise RuntimeError('intentional failed recipe')\n")
    failure=service.call('recipe.run',{'path':str(path)});assert not failure['ok'];assert s.snapshot()==before
    s.execute('undo');assert s.entity('cabinet')['geometry']['authoring']['size'][0]==1
    assert s.source['recipes'][0]['path'].endswith('.py')
    assert (s.project_dir/s.source['recipes'][0]['path']).is_file()

def test_cancel_recipe_terminates_process_without_source_commit(tmp_path):
    s=ProjectStore.create(tmp_path/'scene');service=StudioService(s);folder=s.project_dir/'recipes';folder.mkdir();path=folder/'slow.py';cancel=folder/'cancel.request'
    path.write_text("import time\ndef build(scene):\n    time.sleep(30)\n    scene.box('late',[1,1,1],'default')\n")
    threading.Timer(.3,lambda:cancel.touch()).start();start=time.monotonic()
    result=service.call('recipe.run',{'path':str(path),'cancel_path':str(cancel)})
    assert result['status']=='cancelled' and time.monotonic()-start<5
    assert s.source['revision']==0 and not s.source['entities']

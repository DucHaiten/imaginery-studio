import json
from imaginery.store import ProjectStore, RevisionConflict, evaluate_timeline

def test_persistent_transactions_and_revision_conflict(tmp_path):
    store=ProjectStore.create(tmp_path,'Persistent source')
    out=store.execute('entity.add',{'kind':'box','name':'Door','params':{'size':[1,.1,2]}})
    eid=out['result']['entity_id'];rev=store.source['revision']
    store.execute('entity.update',{'id':eid,'patch':{'params':{'size':[1.2,.1,2]}}},expected_revision=rev)
    try:store.execute('entity.remove',{'id':eid},expected_revision=rev)
    except RevisionConflict:pass
    else:raise AssertionError('A stale mutation was accepted')
    restored=ProjectStore.open(tmp_path)
    assert restored.entity(eid)['params']['size'][0]==1.2
    restored.undo();assert restored.entity(eid)['params']['size'][0]==1
    restored=ProjectStore.open(tmp_path);restored.redo();assert restored.entity(eid)['params']['size'][0]==1.2
    assert restored.source['revision']>rev

def test_partial_journal_is_not_a_commit(tmp_path):
    store=ProjectStore.create(tmp_path)
    store.execute('light.add',{'name':'Test light'})
    with (tmp_path/'history/journal.ndjson').open('a') as f:f.write('{"state":')
    loaded=ProjectStore.open(tmp_path)
    assert len(loaded.source['lights'])==1

def test_selection_preserves_scene_revision_and_undo(tmp_path):
    store=ProjectStore.create(tmp_path);eid=store.execute('entity.add',{'kind':'sphere'})['result']['entity_id'];revision=store.source['revision']
    store.execute('selection.set',{'ids':[eid]})
    assert store.source['revision']==revision
    store.undo();assert store.source['entities']==[]

def test_timeline_roundtrip_and_evaluation(tmp_path):
    store=ProjectStore.create(tmp_path)
    for at,value in [(0,[0,-5,2]),(10,[10,-5,2])]:store.execute('timeline.key',{'target':'camera','property':'position','time':at,'value':value})
    loaded=ProjectStore.open(tmp_path);evaluated=evaluate_timeline(loaded.snapshot(),5)
    assert evaluated['camera']['position']==[5,-5,2]
    assert loaded.source['camera']['position']!=evaluated['camera']['position']
    loaded.undo();assert len(loaded.source['timeline']['tracks'][0]['keyframes'])==1

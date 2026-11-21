import copy
from pathlib import Path
import numpy as np
import pytest
from imaginery.service import StudioService
from imaginery.store import ProjectStore,digest

@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'coupled'));worlds=[]
    yield s,worlds
    for wid in worlds:
        try:s.call('world.close',{'world_id':wid})
        except Exception:pass
    s.manager.close()

def test_cloth_is_deformed_pins_hold_and_checkpoint_replays(studio,tmp_path):
    s,worlds=studio;vertices=[[i*.1,j*.1,1] for i in range(5) for j in range(5)];faces=[]
    for i in range(4):
        for j in range(4):
            a=i*5+j;faces.extend([[a,a+5,a+1],[a+1,a+5,a+6]])
    state=s.call('world.create',{'bodies':[{'id':'ground','kind':'box','size':[4,4,.2],'position':[0,0,-.1]}],'deformables':[{'id':'cloth','vertices':vertices,'faces':faces,'anchors':[{'vertex':0},{'vertex':4}],'elastic_stiffness':50,'mass_kg':.1,'self_collision':False}]})
    wid=state['world_id'];worlds.append(wid);rest=np.array(state['deformables']['cloth']['vertices'])
    moved=s.call('world.step',{'world_id':wid,'seconds':.2,'event_id':'cloth-fall'})['state']
    actual=np.array(moved['deformables']['cloth']['vertices'])
    assert np.linalg.norm(actual[[0,4]]-rest[[0,4]],axis=1).max()<1e-5
    assert moved['deformables']['cloth']['max_displacement_m']>.01
    save=s.call('world.save',{'world_id':wid,'path':str(tmp_path/'cloth.json')});s.call('world.step',{'world_id':wid,'seconds':.1})
    restored=s.call('world.load',{'world_id':wid,'path':save['path']});assert restored['state_hash']==moved['state_hash']

def test_fluid_pair_forces_conserve_momentum_in_native_owner(studio):
    s,worlds=studio;state=s.call('world.create',{'gravity':[0,0,0],'bodies':[],'fluids':[{'id':'water','positions':[[0,0,1],[.01,0,1]],'spacing_m':.05,'smoothing_radius_m':.06,'density_kg_m3':1000,'sound_speed_m_s':1,'viscosity_pa_s':.01}]})
    wid=state['world_id'];worlds.append(wid);initial=np.array(state['fluids']['water']['positions'])
    result=s.call('world.step',{'world_id':wid,'seconds':.01})['state']['fluids']['water'];position=np.array(result['positions'])
    assert np.linalg.norm(position[1]-position[0])>np.linalg.norm(initial[1]-initial[0])
    assert np.linalg.norm(result['momentum_kg_m_s'])<1e-10 and result['pair_force_residual_n']<1e-10
    assert result['mass_kg']==pytest.approx(.25) and result['neighbor_pairs']==1

def test_fluid_rigid_collision_uses_one_world_and_transfers_impulse(studio):
    s,worlds=studio;state=s.call('world.create',{'gravity':[0,0,0],'bodies':[{'id':'receiver','kind':'box','size':[.1,.3,.3],'position':[.25,0,1],'mass_kg':.2}],
       'fluids':[{'id':'water','positions':[[0,0,1]],'spacing_m':.05,'velocity':[2,0,0],'sound_speed_m_s':2}]})
    wid=state['world_id'];worlds.append(wid);out=s.call('world.step',{'world_id':wid,'seconds':.15})
    assert out['details']['contacts'] and out['state']['bodies']['receiver']['linear_velocity'][0]>.1
    assert out['state']['fluids']['water']['mass_kg']==pytest.approx(.125)

def test_semantic_lookup_records_empty_and_copied_instances_are_independent(studio):
    s,_=studio;none=s.call('library.query',{'need':{'domain':'furniture','roles':['seat']}});assert none['eligible']==[] and none['unresolved_need']
    s.call('entity.add',{'entity':{'id':'seat','kind':'box','params':{'size':[.4,.4,.1]}}})
    asset=s.call('library.capture',{'id':'seat-v1','entity_ids':['seat'],'semantics':{'domain':'furniture','roles':['seat'],'affordances':['sit']},'constraints':{'occupants':1}})
    yes=s.call('library.query',{'need':{'domain':'furniture','roles':['seat'],'units':'m','constraints':{'occupants':1}}})
    assert yes['eligible']==['seat-v1'] and yes['query_basis']!=none['query_basis']
    no=s.call('library.query',{'need':{'domain':'vehicle','roles':['seat']}});assert no['results'][0]['applicability']=='FALSE'
    unknown=s.call('library.query',{'need':{'domain':'furniture','constraints':{'load_kg':100}}});assert unknown['results'][0]['applicability']=='UNKNOWN'
    first=s.call('library.instantiate',{'id':'seat-v1','prefix':'one','offset':[1,0,0]})
    second=s.call('library.instantiate',{'id':'seat-v1','prefix':'two','offset':[2,0,0]})
    s.call('entity.update',{'id':first['entity_map']['seat'],'patch':{'params':{'size':[.8,.4,.1]}}})
    entities={e['id']:e for e in s.store.source['entities']}
    assert entities[second['entity_map']['seat']]['params']['size']==[.4,.4,.1]
    assert s.call('library.verify',{'id':'seat-v1'})['passed']
    assert len(s.call('library.list')['uses'])==2

def test_semantic_asset_relocates_and_reuses_in_two_independent_projects(studio,tmp_path):
    from PIL import Image
    import shutil
    s,_=studio;texture=s.store.project_dir/'texture.png';Image.new('RGB',(4,4),'red').save(texture)
    s.call('entity.add',{'entity':{'id':'seat','kind':'box','params':{'size':[.4,.4,.1]}}})
    s.call('material.update',{'id':'default','patch':{'textures':{'base_color':'texture.png'}}})
    s.call('timeline.key',{'target':'seat','property':'position','time':1,'value':[0,1,0]})
    s.call('library.capture',{'id':'seat-v1','entity_ids':['seat'],'semantics':{'domain':'furniture','roles':['seat']}})
    relocated=tmp_path/'relocated';shutil.copytree(s.store.project_dir,relocated)
    shutil.rmtree(s.store.project_dir/'asset_library');texture.unlink()
    destinations=[StudioService(ProjectStore.create(tmp_path/name)) for name in ('second','third')]
    try:
        for i,destination in enumerate(destinations):
            instance=destination.call('library.instantiate',{'source_project':str(relocated),'id':'seat-v1','prefix':'copy','offset':[10*i,0,0]})
            image=Path(destination.store.source['materials']['copy-default']['textures']['base_color'])
            assert image.is_relative_to(destination.store.project_dir) and image.is_file()
            assert destination.store.source['timeline']['tracks'][0]['keyframes'][0]['value']==[10*i,1,0]
        first_path=Path(destinations[0].store.source['materials']['copy-default']['textures']['base_color']);first_path.write_bytes(b'edited')
        assert Path(destinations[1].store.source['materials']['copy-default']['textures']['base_color']).read_bytes()!=b'edited'
        from imaginery.semantic_assets import SemanticLibrary
        library=SemanticLibrary(ProjectStore.open(relocated));library._verify(library.index()['entries']['seat-v1'])
        assert len({use['project_id'] for use in library.index()['uses']})==2
    finally:
        for destination in destinations:destination.manager.close()

def test_space_asset_preserves_native_connectivity_after_copy_and_offset(studio,tmp_path):
    s,_=studio
    original=s.call('space.generate',{'layout_id':'home','programme':[{'id':'hall','size':[3,4]},{'id':'room','size':[3,4]}],'bounds':[0,0,6,4]})
    s.call('library.capture',{'id':'home-v1','entity_ids':[original['layout']['rooms'][0]['floor_entity_id']],'semantics':{'domain':'space','roles':['dwelling']}})
    destination=StudioService(ProjectStore.create(tmp_path/'housing'))
    try:
        destination.call('library.instantiate',{'source_project':str(s.store.project_dir),'id':'home-v1','prefix':'copy','offset':[20,30,2]})
        result=destination.call('space.validate',{'layout_id':'copy-home'})
        assert result['status']=='pass' and result['reachable_room_count']==2
        layout=destination.store.source['spaces']['copy-home']
        assert all(p['wall_entity_id'].startswith('copy-') for p in layout['portals'])
        assert all(r['floor_z']==2 for r in layout['rooms'])
    finally:destination.manager.close()

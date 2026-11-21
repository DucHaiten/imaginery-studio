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


@pytest.mark.parametrize('target_seed',[27183,31415])
def test_semantic_instance_rebinds_live_field_operations_and_surface_materials(studio,tmp_path,target_seed):
    import trimesh
    from imaginery.snapshot import prepare_snapshot
    from imaginery.geometry import read_mesh_arrays
    s,_=studio
    s.call('material.update',{'id':'default','patch':{'field_resolution':32,
        'fields':{'peel':{'amount':.6,'scale_m':.35,'thickness_m':.01}}}})
    mesh=trimesh.creation.icosphere(subdivisions=1)
    s.call('entity.add',{'id':'surface','kind':'mesh','params':{
        'source_mesh':{'vertices':mesh.vertices.tolist(),'faces':mesh.faces.tolist()},
        'geometry_operations':[{'op':'uv_atlas'},{'op':'field_displace','material_id':'default'}]}})
    s.call('entity.add',{'id':'wall','kind':'wall','params':{'width':1,'height':1,'thickness':.1,
        'materials':{'back':'default'},'field_binding':{'material_id':'default','field':'peel'}}})
    expected=prepare_snapshot(s.store.snapshot(),s.store.project_dir)
    original=read_mesh_arrays(next(e for e in expected['entities'] if e['id']=='surface')['geometry'],s.store.project_dir)['positions']
    s.call('library.capture',{'id':'bound-surfaces','entity_ids':['surface','wall'],
        'semantics':{'domain':'material_geometry','roles':['surface']}})
    destination=StudioService(ProjectStore.create(tmp_path/'copied-fields'))
    try:
        source=destination.store.snapshot();source['seed']=target_seed
        destination.call('source.replace',{'source':source})
        destination.call('library.instantiate',{'source_project':str(s.store.project_dir),'id':'bound-surfaces','prefix':'copy'})
        snapshot=prepare_snapshot(destination.store.snapshot(),destination.store.project_dir)
        entities={e['id']:e for e in destination.store.source['entities']}
        assert entities['copy-surface']['params']['geometry_operations'][1]['material_id']=='copy-default'
        assert entities['copy-wall']['params']['field_binding']['material_id']=='copy-default'
        assert entities['copy-wall']['params']['materials']['back']=='copy-default'
        actual=read_mesh_arrays(next(e for e in snapshot['entities'] if e['id']=='copy-surface')['geometry'],destination.store.project_dir)['positions']
        assert np.allclose(actual,original,atol=.0000001)
        original_wall=read_mesh_arrays(next(e for e in expected['entities'] if e['id']=='wall')['geometry'],s.store.project_dir)['positions']
        copied_wall=read_mesh_arrays(next(e for e in snapshot['entities'] if e['id']=='copy-wall')['geometry'],destination.store.project_dir)['positions']
        assert np.array_equal(copied_wall,original_wall)
        from PIL import Image
        for channel in ('base_color','roughness','normal'):
            old_texture=expected['materials']['default']['textures'][channel]
            new_texture=snapshot['materials']['copy-default']['textures'][channel]
            old_path=s.store.resolve(old_texture['path'] if isinstance(old_texture,dict) else old_texture)
            new_path=destination.store.resolve(new_texture['path'] if isinstance(new_texture,dict) else new_texture)
            assert np.array_equal(np.asarray(Image.open(old_path)),np.asarray(Image.open(new_path)))
        assert snapshot['field_bindings'][0]['material_id']=='copy-default'
        assert all(part['material'] in snapshot['materials'] for e in snapshot['entities'] for part in e['geometry'].get('parts',[]))
    finally:destination.manager.close()


def test_semantic_procedural_instance_retains_its_seed_across_project_contexts(studio,tmp_path):
    from imaginery.snapshot import prepare_snapshot
    from imaginery.geometry import read_mesh_arrays
    s,_=studio
    s.call('entity.add',{'id':'terrain','kind':'terrain','params':{'size':[1,1],'resolution':8,'amplitude':.2,'wavelength':.3}})
    expected=prepare_snapshot(s.store.snapshot(),s.store.project_dir)
    points=read_mesh_arrays(expected['entities'][0]['geometry'],s.store.project_dir)['positions']
    s.call('library.capture',{'id':'terrain-v1','entity_ids':['terrain'],'semantics':{'domain':'terrain','roles':['ground']}})
    destination=StudioService(ProjectStore.create(tmp_path/'new-terrain'))
    try:
        source=destination.store.snapshot();source['seed']=31415
        destination.call('source.replace',{'source':source})
        destination.call('library.instantiate',{'source_project':str(s.store.project_dir),'id':'terrain-v1','prefix':'copy'})
        for seed in [31415,98765]:
            source=destination.store.snapshot();source['seed']=seed
            destination.call('source.replace',{'source':source})
            compiled=prepare_snapshot(destination.store.snapshot(),destination.store.project_dir)
            actual=read_mesh_arrays(compiled['entities'][0]['geometry'],destination.store.project_dir)['positions']
            assert np.array_equal(actual,points)
            assert destination.store.source['seed']==seed
    finally:destination.manager.close()


def test_semantic_opening_binding_tracks_its_private_wall_after_relocation(studio,tmp_path):
    s,_=studio
    s.call('entity.add',{'id':'wall','kind':'wall','params':{'width':4,'height':3,'thickness':.2,
        'openings':[{'id':'entry','kind':'door','width':1,'height':2.1,'x':0,'z':0}]}})
    s.call('entity.add',{'id':'frame','kind':'frame','params':{
        'opening_binding':{'wall_id':'wall','opening_id':'entry','role':'frame','border':.07,'depth':.12}}})
    s.call('library.capture',{'id':'doorway','entity_ids':['wall'],'semantics':{'domain':'space','roles':['doorway']}})
    destination=StudioService(ProjectStore.create(tmp_path/'doorway-copy'))
    try:
        destination.call('library.instantiate',{'source_project':str(s.store.project_dir),'id':'doorway','prefix':'copy','offset':[5,0,0]})
        copied=destination.store.entity('copy-frame')
        assert copied['parent']=='copy-wall' and copied['params']['opening_binding']['wall_id']=='copy-wall'
        destination.call('entity.update',{'id':'copy-wall','patch':{'params':{'openings':[
            {'id':'entry','kind':'door','width':1.3,'height':2.1,'x':.2,'z':0}]}}})
        copied=destination.store.entity('copy-frame')
        assert copied['params']['width']==pytest.approx(1.44) and copied['position'][0]==pytest.approx(.2)
        assert s.store.entity('frame')['params']['width']==pytest.approx(1.14)
        from imaginery.snapshot import prepare_snapshot
        from imaginery.physics import CollisionWorld
        scene=prepare_snapshot(destination.store.snapshot(),destination.store.project_dir)
        assert not CollisionWorld(scene,destination.store.project_dir).sweep_capsule([5.2,-.6,.02],[5.2,.6,.02])['blocked']
    finally:destination.manager.close()


def test_task_resume_rechecks_an_empty_library_lookup_after_capture(studio):
    s,_=studio
    s.call('entity.add',{'id':'seat','kind':'box','params':{'size':[.4,.4,.1]}})
    task=s.call('task.create',{'intent':'Read current seat candidates','steps':[
        {'id':'lookup','operation':'library.query','args':{'need':{'domain':'furniture','roles':['seat']}}}]})
    empty=s.call('task.run',{'task_id':task['id']})
    assert empty['status']=='completed' and empty['results']['lookup']['eligible']==[]
    cached=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert len(cached['items']['lookup']['attempts'])==1
    revision=s.store.source['revision']
    record=s.call('library.capture',{'id':'seat-v1','entity_ids':['seat'],
        'semantics':{'domain':'furniture','roles':['seat']}})
    assert s.store.source['revision']==revision
    refreshed=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert refreshed['status']=='completed' and refreshed['results']['lookup']['eligible']==['seat-v1']
    assert refreshed['invalidated_steps']==['lookup'] and len(refreshed['items']['lookup']['attempts'])==2
    retained=s.store.resolve(record['source_path']);retained.write_bytes(retained.read_bytes()+b' ')
    rejected=s.call('task.run',{'task_id':task['id'],'resume':True})
    assert rejected['status']=='needs_repair' and rejected['items']['lookup']['status']=='failed'


def test_semantic_need_does_not_ignore_state_rights_or_unknown_contract_fields(studio):
    s,_=studio
    s.call('entity.add',{'id':'seat','kind':'box'})
    s.call('library.capture',{'id':'restricted-seat','entity_ids':['seat'],'semantics':{
        'domain':'furniture','roles':['seat'],'state':'authored','clock':'static',
        'rights':{'adapt':True,'commercial':False}}})
    need={'domain':'furniture','roles':['seat'],'rights':{'commercial':True}}
    rejected=s.call('library.query',{'need':need})
    assert rejected['eligible']==[] and rejected['results'][0]['applicability']=='FALSE'
    assert 'rights' in rejected['results'][0]['incompatible']
    revision=s.store.source['revision']
    with pytest.raises(ValueError,match='not applicable'):
        s.call('library.instantiate',{'id':'restricted-seat','prefix':'copy','need':need})
    assert s.store.source['revision']==revision
    unknown=s.call('library.query',{'need':{'domain':'furniture','collision_class':'capsule'}})
    assert unknown['eligible']==[] and unknown['results'][0]['unknown']==['collision_class']
    wrong_state=s.call('library.query',{'need':{'domain':'furniture','state':'rigged'}})
    assert wrong_state['results'][0]['incompatible']==['state']
    accepted=s.call('library.query',{'need':{'domain':'furniture','rights':{'adapt':True},'clock':'static'}})
    assert accepted['eligible']==['restricted-seat']

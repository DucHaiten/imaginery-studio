"""QTest end-to-end desktop regression with real native renders and exports."""
from __future__ import annotations
import copy
import json
import os
from pathlib import Path
import shutil
import time
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from imaginery.store import ProjectStore, empty_project, evaluate_timeline, digest
from imaginery.ui import StudioWindow, ROOT, TERMINAL


def fixture():
    s=empty_project('Native editor regression')
    def entity(eid,kind,pos,params,material='default'):
        return {'id':eid,'name':eid.title(),'kind':kind,'position':pos,'rotation':[0,0,0],'scale':[1,1,1],'material':material,'visible':True,'params':params,'geometry':{},'tags':[],'parent':None}
    s['materials']['subject']={'id':'subject','name':'Teal enamel','type':'principled','base_color':[.045,.3,.25],'roughness':.2,'metallic':.25,'clearcoat':.6,'ior':1.5,'textures':{},'fields':{}}
    s['materials']['floor']={'id':'floor','name':'Warm limestone','type':'diffuse','base_color':[.5,.47,.39],'roughness':.8,'textures':{},'fields':{}}
    s['entities']=[entity('ground','rectangle',[0,0,0],{'size':[12,12]},'floor'),entity('subject','sphere',[0,0,.5],{'radius':.5},'subject'),entity('backdrop','box',[0,1.5,1.3],{'size':[5,.15,2.6]},'floor')]
    s['lights']=[{'id':'key','name':'Softbox','type':'area','position':[-1,-1,3],'rotation':[180,0,0],'size':[2,2],'color':[1,.93,.83],'intensity':8,'enabled':True}]
    s['environment']={'type':'constant','color':[.08,.1,.13],'strength':1}
    s['camera'].update(position=[0,-3,1.2],target=[0,0,.5],fov=42)
    s['render'].update(width=320,height=180,spp=16,batch_spp=4,tile_size=180,max_depth=8)
    return s


class NativeStudioUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);cls.app.setStyle('Fusion')

    def wait_for(self,predicate,timeout=120,message='Condition did not complete'):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            self.app.processEvents()
            if predicate():return
            QTest.qWait(25)
        self.fail(message)

    def fill_spin(self,spin,value):
        spin.setFocus();spin.selectAll();QTest.keyClicks(spin,str(value));QTest.keyClick(spin,Qt.Key_Return);self.app.processEvents()

    def click(self,widget):
        QTest.mouseClick(widget,Qt.LeftButton);self.app.processEvents()

    def command(self,w,name,args):
        w.bottom_tabs.setCurrentIndex(2);w.command_input.setPlainText(json.dumps({'name':name,'args':args}));self.click(w.findChild(type(w.save_button),'runCommand'))

    def select(self,w,eid):
        for i in range(w.tree.topLevelItemCount()):
            parent=w.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                item=parent.child(j);data=item.data(0,Qt.UserRole)
                if data and data['id']==eid:
                    w.tree.scrollToItem(item);self.app.processEvents();QTest.mouseClick(w.tree.viewport(),Qt.LeftButton,pos=w.tree.visualItemRect(item).center());self.app.processEvents();return
        self.fail('No hierarchy item '+eid)

    def test_large_parameter_preview_and_camera_profile_defaults(self):
        from PySide6.QtWidgets import QPushButton,QPlainTextEdit,QLabel
        from imaginery.renderer import PROFILE_DEFAULTS,_profile
        with tempfile.TemporaryDirectory(prefix='imaginery-ui-inspector-') as tmp:
            source=fixture();source['entities'][1]['params']['heights']=[[round((x+y)*.0001,4) for x in range(513)] for y in range(513)]
            source['entities'][1]['geometry']={'path':'retained/source-mesh.ply'}
            source['camera'].update(profile='bodycam',distortion=.012,chromatic_aberration=.0012,grain=.006,vignette=.17,contrast=1.08)
            store=ProjectStore.create(Path(tmp)/'project',source=source);w=StudioWindow(store,auto_render=False);w.live.setChecked(False);w.show();QTest.qWait(40)
            try:
                self.select(w,'subject');before=digest(store.entity('subject')['params']);geometry=copy.deepcopy(store.entity('subject')['geometry'])
                self.assertTrue(w.parameters.isReadOnly());self.assertTrue(w.parameters_compact);self.assertIn('513 × 513',w.parameters.toPlainText());self.assertLess(len(w.parameters.toPlainText()),2000)
                self.fill_spin(w.entity_vectors['position'][0],.35);w.entity_material.setCurrentIndex(w.entity_material.findData('floor'));self.click(w.apply_object_button)
                self.assertEqual(digest(store.entity('subject')['params']),before);self.assertEqual(store.entity('subject')['geometry'],geometry);self.assertEqual(store.entity('subject')['material'],'floor')
                self.click(w.edit_parameters_button);dialog=w.parameter_editor_window;editor=dialog.findChild(QPlainTextEdit,'fullParameterEditor');self.assertEqual(digest(json.loads(editor.toPlainText())),before)
                revision=store.source['revision'];editor.setPlainText('{ invalid JSON');self.click(dialog.findChild(QPushButton,'applyParameters'));self.assertEqual(store.source['revision'],revision);self.assertTrue(dialog.findChild(QLabel,'parameterError').text())
                edited=copy.deepcopy(store.entity('subject')['params']);edited['heights'][256][256]=.75;editor.setPlainText(json.dumps(edited));self.click(dialog.findChild(QPushButton,'applyParameters'))
                self.assertEqual(store.entity('subject')['params']['heights'][256][256],.75);self.assertEqual(store.source['revision'],revision+1);self.click(w.undo_button);self.assertEqual(digest(store.entity('subject')['params']),before)
                self.click(w.edit_parameters_button);dialog=w.parameter_editor_window;dialog.findChild(QPlainTextEdit,'fullParameterEditor').setPlainText('{}');revision=store.source['revision'];self.click(dialog.findChild(QPushButton,'cancelParameters'));self.assertEqual(store.source['revision'],revision);self.assertEqual(digest(store.entity('subject')['params']),before)
                self.select(w,'ground');self.assertFalse(w.parameters_compact);self.assertFalse(w.parameters.isReadOnly());w.parameters.setPlainText('{"size":[10,11]}');self.click(w.apply_object_button);self.assertEqual(store.entity('ground')['params']['size'],[10,11])
                w.inspector_tabs.setCurrentIndex(2);self.assertAlmostEqual(w.camera_scalars['distortion'].value(),.012);self.assertAlmostEqual(w.camera_scalars['contrast'].value(),1.08)
                w.camera_profile.setCurrentText('cinematic');w.camera_profile.setCurrentText('bodycam')
                for key,value in PROFILE_DEFAULTS['bodycam'].items():self.assertAlmostEqual(w.camera_scalars[key].value(),value)
                self.fill_spin(w.camera_scalars['grain'],.025);self.click(w.findChild(QPushButton,'applyCamera'));self.assertAlmostEqual(store.source['camera']['grain'],.025);w._sync();self.assertAlmostEqual(w.camera_scalars['grain'].value(),.025)
                w.camera_profile.setCurrentText('neutral');self.click(w.findChild(QPushButton,'applyCamera'));neutral=_profile(store.source['camera'])
                for key,value in PROFILE_DEFAULTS['neutral'].items():self.assertEqual(neutral[key],value)
                w.frame_record={'id':'badge_probe','revision':store.source['revision'],'project_dir':str(store.project_dir)};w.frame_snapshot={'revision':store.source['revision'],'timeline':{'time':1,'evaluate':False}};w.playhead=0;w._timeline_preview=False;w._sync_badges();self.assertNotIn('source changed',w.frame_badge.text())
                w.frame_snapshot['timeline']['evaluate']=True;w._sync_badges();self.assertIn('source changed',w.frame_badge.text());w._timeline_preview=True;w.playhead=1;w._sync_badges();self.assertNotIn('source changed',w.frame_badge.text());w.playhead=2;w._sync_badges();self.assertIn('source changed',w.frame_badge.text())
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True)
                (evidence/'inspector-ui-report.json').write_text(json.dumps({'status':'passed','array_shape':[513,513],'array_values':263169,'compact_preview_read_only':True,'transform_and_material_apply_preserve_all_parameters_and_geometry':True,'full_editor_matches_original_source':True,'invalid_json_does_not_commit':True,'explicit_full_json_edit_commits_one_revision':True,'undo_restores_exact_parameters':True,'cancel_does_not_commit':True,'small_parameters_remain_editable':True,'profile_sync_preserves_custom_values':True,'user_profile_change_loads_all_five_defaults':True,'manual_profile_adjustment_preserved':True,'neutral_lens_effects_off':True,'retained_frame_badge_distinguishes_source_and_timeline_pose':True,'native_render_requested':False},indent=2))
            finally:w.close();self.app.processEvents()

    def test_project_switch_isolates_jobs_and_retained_pick(self):
        from imaginery.store import atomic_json
        with tempfile.TemporaryDirectory(prefix='imaginery-ui-projects-') as tmp:
            root=Path(tmp);first=ProjectStore.create(root/'first',source=fixture());second=ProjectStore.create(root/'second',source=fixture())
            def job(store,jid,kind=None):
                out=store.project_dir/('exports' if kind else 'renders')/jid;out.mkdir(parents=True)
                record={'id':jid,'status':'completed','source_id':store.source['id'],'revision':store.source['revision'],'project_dir':str(store.project_dir),'output_dir':str(out),'created_at':time.time(),'started_at':None,'finished_at':None,'settings':{},'result':None,'error':None}
                if kind:record['kind']=kind
                atomic_json(out/'job.json',record);return record
            old_render=job(first,'render_first');old_export=job(first,'export_first','project.bundle');new_render=job(second,'render_second')
            w=StudioWindow(first,auto_render=False);w.live.setChecked(False);w.manager.jobs[old_render['id']]=old_render;w.export_jobs[old_export['id']]=old_export;w.show();QTest.qWait(40);w._refresh_jobs()
            try:
                self.assertEqual(w.job_tree.topLevelItemCount(),2)
                with patch.object(QFileDialog,'getOpenFileName',return_value=(str(second.project_dir/'project.json'),'Imaginery project')),patch.object(w,'render_scene',return_value=None) as renderer:self.click(w.open_button)
                self.assertEqual(w.store.source['id'],second.source['id']);self.assertEqual(w.manager.current_source_id,second.source['id']);self.assertEqual(w.job_tree.topLevelItemCount(),1);self.assertEqual(w.job_tree.topLevelItem(0).data(0,Qt.UserRole),new_render['id']);renderer.assert_called_once_with('preview')
                with patch.object(w,'_present') as present,patch.object(w,'log') as log:
                    w.show_job(old_render['id']);w.show_job(old_export['id']);present.assert_not_called();log.assert_not_called()
                w.progress.setValue(123);w._job_changed({**old_render,'progress':{'fraction':.9}});self.assertEqual(w.progress.value(),123)
                w.frame_record=old_render;w.frame_snapshot=first.snapshot();selection=copy.deepcopy(w.store.source['selection']);w._pick_finished({'ok':True,'result':{'job_id':old_render['id'],'project_dir':str(first.project_dir),'project_id':first.source['id'],'hit':True,'entity_id':'subject','revision':0}})
                self.assertEqual(w.store.source['selection'],selection);self.assertIsNone(w.last_pick);self.assertFalse(w._present(old_render,Path(tmp)/'nonexistent.png'))
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True)
                (evidence/'project-isolation-ui-report.json').write_text(json.dumps({'status':'passed','qtest_open_project':True,'render_and_export_jobs_filtered_to_current_project':True,'show_old_job_refused':True,'old_job_progress_ignored':True,'manager_current_source_id_updated':True,'same_entity_id_does_not_allow_old_project_pick':True,'old_frame_presentation_refused':True,'job_records_are_metadata_fixtures':True,'native_render_requested':False},indent=2))
            finally:w.close();self.app.processEvents()

    def test_imported_clip_controls_and_scene_camera_views(self):
        from test_assets import fixture as animation_fixture
        from pygltflib import GLTF2
        from PySide6.QtWidgets import QPushButton
        with tempfile.TemporaryDirectory(prefix='imaginery-ui-clips-') as tmp:
            root=Path(tmp);glb=root/'animated.glb';animation_fixture(glb,animated=True)
            asset=GLTF2().load(str(glb));second=copy.deepcopy(asset.animations[0]);second.name='Second source clip';asset.animations.append(second);asset.save_binary(str(glb))
            source=empty_project('Native clip controls')
            source['annotations']=[{'kind':'camera_presets','views':[{'name':'Flat view','position':[2,-3,1],'target':[0,0,.5],'fov':48},{'id':'nested-view','name':'Nested view','camera':{'position':[-2,-4,2],'target':[0,0,.7],'up':[0,0,1],'fov':55}}]}]
            store=ProjectStore.create(root/'project',source=source);w=StudioWindow(store,auto_render=False);w.live.setChecked(False);w.show();QTest.qWait(40)
            try:
                with patch.object(QFileDialog,'getOpenFileName',return_value=(str(glb),'GLB')):self.click(w.findChild(QPushButton,'importModel'))
                self.wait_for(lambda:bool(store.source['timeline'].get('clips')),90,'Native clips were not bound during UI import')
                self.assertTrue(w.clip_controls.isVisible());self.assertEqual(w.clip_picker.count(),2)
                w.clip_picker.setCurrentIndex(1);self.fill_spin(w.clip_speed,2);w.clip_loop.setChecked(False);self.click(w.findChild(QPushButton,'applyClip'))
                binding=store.source['timeline']['clips'][0];self.assertEqual(binding['clip'],1);self.assertEqual(binding['speed'],2);self.assertFalse(binding['loop'])
                before=digest(store.snapshot());self.fill_spin(w.time_spin,.5);self.assertTrue(w._timeline_preview);self.assertEqual(digest(store.snapshot()),before)
                w.inspector_tabs.setCurrentIndex(2);self.assertEqual(w.camera_views.count(),3)
                for index,position,fov in [(1,[2,-3,1],48),(2,[-2,-4,2],55)]:
                    w.camera_views.setCurrentIndex(index);self.click(w.findChild(QPushButton,'applyCameraView'));self.assertEqual(store.source['camera']['position'],position);self.assertEqual(store.source['camera']['fov'],fov);self.assertFalse(w._timeline_preview)
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True)
                (evidence/'clip-ui-report.json').write_text(json.dumps({'status':'passed','imported_source_clips':2,'metadata_bound_atomically':True,'clip_selection':1,'speed':2,'loop':False,'seek_does_not_mutate_source':True,'nested_and_flat_camera_presets':True},indent=2))
            finally:w.close();self.app.processEvents()

    def test_editable_python_recipe_runs_atomically_and_persists(self):
        from PySide6.QtWidgets import QPushButton
        code='def build(scene):\n    material = scene.material("recipe_metal", base_color=[0.12, 0.3, 0.2], metallic=0.6)\n    scene.box("recipe_box", [0.8, 0.5, 0.6], material, position=[0, 0, 0.3], bevel=0.02)\n    scene.camera([1.6, -2.4, 1.2], [0, 0, 0.3], fov=48)\n    return {"created": "recipe_box"}\n'
        with tempfile.TemporaryDirectory(prefix='imaginery-ui-recipe-') as tmp:
            root=Path(tmp);external=root/'authored.py';external.write_text(code);store=ProjectStore.create(root/'project','Recipe UI verification');w=StudioWindow(store,auto_render=False);w.live.setChecked(False);w.show();QTest.qWait(40)
            try:
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);before=digest(store.snapshot())
                with patch.object(QFileDialog,'getOpenFileName',return_value=(str(external),'Python')):self.click(w.findChild(QPushButton,'openRecipe'))
                self.assertEqual(digest(store.snapshot()),before);self.assertFalse(store.source['entities']);self.assertEqual(w.recipe_editor.toPlainText(),code)
                path=store.project_dir/w.recipe_path.text();self.assertTrue(path.is_relative_to(store.project_dir/'recipes'));self.assertEqual(path.read_text(),code)
                self.click(w.recipe_run_button);jid=list(w.export_jobs)[-1]
                self.wait_for(lambda:w.export_jobs[jid]['status'] in TERMINAL,90,'Python recipe did not finish');self.assertEqual(w.export_jobs[jid]['status'],'completed',w.export_jobs[jid].get('error'));w._poll()
                self.assertEqual(store.entity('recipe_box')['material'],'recipe_metal');self.assertTrue(store.resolve(store.entity('recipe_box')['geometry']['path']).is_file())
                self.assertEqual(len(store.history),1,'Recipe execution must be one source transaction')
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);w.recipe_editor.setPlainText(code.replace('[0.8, 0.5, 0.6]','[1.1, 0.5, 0.6]'));self.click(w.recipe_run_button);rerun_id=list(w.export_jobs)[-1]
                self.wait_for(lambda:w.export_jobs[rerun_id]['status'] in TERMINAL,90,'Edited recipe did not finish');self.assertEqual(w.export_jobs[rerun_id]['status'],'completed',w.export_jobs[rerun_id].get('error'));w._poll()
                self.assertEqual(len(store.source['entities']),1);self.assertEqual(store.entity('recipe_box')['geometry']['authoring']['size'],[1.1,.5,.6]);self.assertEqual(len(store.history),2)
                render_id=w.manager.submit(store.snapshot(),store.project_dir,{'width':320,'height':180,'spp':8,'batch_spp':4,'denoise':True});self.wait_for(lambda:w.manager.status(render_id)['status'] in TERMINAL,90,'Recipe native render did not finish');rendered=w.manager.wait(render_id,timeout=15);self.assertEqual(rendered['status'],'completed',rendered);self.wait_for(lambda:w.frame_record and w.frame_record['id']==render_id,10)
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True);output=Path(w.manager.status(render_id)['output_dir'])
                for name in ['frame.png','linear.exr','frame.json','snapshot.json']:shutil.copy2(output/name,evidence/('recipe-'+name))
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);self.app.processEvents();QTest.qWait(50);self.assertTrue(w.grab().save(str(evidence/'studio-recipes.png')))
                self.click(w.undo_button);self.assertEqual(store.entity('recipe_box')['geometry']['authoring']['size'],[.8,.5,.6]);self.click(w.undo_button);self.assertFalse(store.source['entities']);self.assertNotIn('recipe_metal',store.source['materials'])
                # Save and execute a failing script. The source must remain
                # byte-for-byte equivalent, including its revision and assets.
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);failed='def build(scene):\n    scene.box("should_not_commit", [1, 1, 1], "default")\n    raise RuntimeError("recipe rollback proof")\n';w.recipe_editor.setPlainText(failed);self.click(w.findChild(QPushButton,'saveRecipe'));unchanged=digest(store.snapshot());self.click(w.recipe_run_button);failed_id=list(w.export_jobs)[-1]
                self.wait_for(lambda:w.export_jobs[failed_id]['status'] in TERMINAL,90,'Failing recipe did not finish');self.assertEqual(w.export_jobs[failed_id]['status'],'failed');w._poll();self.assertEqual(digest(store.snapshot()),unchanged)
                # Cancel a real running recipe subprocess, after it has entered
                # build(scene), and verify that its pending source is not saved.
                blocking='def build(scene):\n    import os, time\n    (scene.project_dir / "recipe_started.txt").write_text(str(os.getpid()))\n    time.sleep(30)\n    scene.box("cancelled_box", [1, 1, 1], "default")\n'
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);w.recipe_editor.setPlainText(blocking);self.click(w.recipe_run_button);cancel_id=list(w.export_jobs)[-1]
                # Recipes now author into an isolated staging directory. Wait
                # for the real child to enter build(scene) before cancelling.
                markers=lambda:list((store.project_dir/'recipes'/'staging').glob('run-*/recipe_started.txt'))
                self.wait_for(lambda:bool(markers()),30,'Recipe process did not enter build(scene)');recipe_pid=int(markers()[0].read_text());w._refresh_jobs()
                for i in range(w.job_tree.topLevelItemCount()):
                    item=w.job_tree.topLevelItem(i)
                    if item.data(0,Qt.UserRole)==cancel_id:w.job_tree.setCurrentItem(item)
                self.click(w.cancel_button);self.wait_for(lambda:w.export_jobs[cancel_id]['status'] in TERMINAL,15,'Recipe process did not cancel');self.assertEqual(w.export_jobs[cancel_id]['status'],'cancelled');w._poll();self.assertEqual(digest(store.snapshot()),unchanged)
                if os.name=='nt':
                    # Windows os.kill(pid, 0) does not implement the POSIX
                    # existence probe. Observe the native exit state instead.
                    import ctypes
                    from ctypes import wintypes
                    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
                    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
                    kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
                    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
                    process=kernel.OpenProcess(0x1000,False,recipe_pid)
                    if process:
                        try:
                            code=wintypes.DWORD();self.assertTrue(kernel.GetExitCodeProcess(process,ctypes.byref(code)))
                            self.assertNotEqual(code.value,259,'Cancelled recipe is still running')
                        finally:kernel.CloseHandle(process)
                    else:self.assertEqual(ctypes.get_last_error(),87,'Process exit could not be established')
                else:
                    with self.assertRaises(ProcessLookupError):os.kill(recipe_pid,0)
                w.bottom_tabs.setCurrentWidget(w.recipe_panel);w.recipe_editor.setPlainText(code);self.click(w.findChild(QPushButton,'saveRecipe'));w.close();self.app.processEvents()
                reopened=StudioWindow(ProjectStore.open(store.project_dir),auto_render=False);reopened.live.setChecked(False)
                try:self.assertEqual(reopened.recipe_editor.toPlainText(),code);self.assertFalse(reopened.store.source['entities'])
                finally:reopened.close();self.app.processEvents()
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True)
                (evidence/'recipe-ui-report.json').write_text(json.dumps({'status':'passed','python_source_saved_in_project':True,'open_save_do_not_execute':True,'actual_recipe_adds_beveled_mesh':True,'one_source_transaction':True,'rerun_updates_stable_source_id':True,'recipe_geometry_native_rendered':True,'native_render_job':render_id,'undo_restores_prior_recipe_geometry':True,'undo_removes_recipe_result':True,'failed_script_preserves_entire_source':True,'running_recipe_cancelled_without_commit':True,'cancelled_child_process_exited':True,'source_text_survives_reopen':True,'jobs':[jid,rerun_id,failed_id,cancel_id]},indent=2))
            finally:w.close();self.app.processEvents()

    def test_imported_source_mesh_transform_and_offline_pbr_picker(self):
        from PySide6.QtWidgets import QPushButton
        source=ROOT/'assets/library/models/lee_perry_smith_original/head.OBJ'
        self.assertTrue(source.is_file(),'The real licensed scan is part of the offline asset library')
        with tempfile.TemporaryDirectory(prefix='imaginery-ui-import-') as tmp:
            store=ProjectStore.create(tmp,'Asset editor regression');w=StudioWindow(store,auto_render=False);w.live.setChecked(False);w.show();QTest.qWait(40)
            try:
                with patch.object(QFileDialog,'getOpenFileName',return_value=(str(source),'OBJ')):self.click(w.findChild(QPushButton,'importModel'))
                self.wait_for(lambda:bool(store.source['entities']) or '"ok": false' in w.console.toPlainText(),90,'Model import did not finish')
                self.assertTrue(store.source['entities'],w.console.toPlainText());eid=store.source['entities'][0]['id'];self.select(w,eid)
                geometry=copy.deepcopy(store.entity(eid)['geometry']);self.assertTrue(store.resolve(geometry['path']).is_file())
                self.fill_spin(w.entity_vectors['position'][0],.125);self.click(w.apply_object_button)
                self.assertEqual(store.entity(eid)['geometry'],geometry,'Transform edits must preserve imported geometry')
                self.assertAlmostEqual(store.entity(eid)['position'][0],.125)
                original_material=store.entity(eid)['material'];w.left_tabs.setCurrentIndex(1);self.app.processEvents();item=w.asset_list.item(0)
                QTest.mouseClick(w.asset_list.viewport(),Qt.LeftButton,pos=w.asset_list.visualItemRect(item).center());self.click(w.apply_asset_button)
                mid=store.entity(eid)['material'];self.assertNotEqual(mid,original_material);material=store.source['materials'][mid]
                self.assertTrue({'base_color','roughness','normal','bump'}<=set(material['textures']))
                for path in material['textures'].values():self.assertTrue(store.resolve(path).is_file());self.assertFalse(Path(path).is_absolute())
                self.assertTrue(all(a.get('sha256') and a.get('source_url') and a.get('license') for a in store.source['assets']))
                self.assertEqual(store.entity(eid)['geometry'],geometry)
                # Mapped channels have their own gains; scalar fallback values
                # must not masquerade as controls for an assigned texture.
                w.inspector_tabs.setCurrentIndex(1);texture_paths=copy.deepcopy(material['textures'])
                self.fill_spin(w.texture_factor_color[0],.75);self.fill_spin(w.texture_factor_scalars['roughness'],.6);self.fill_spin(w.texture_factor_scalars['metallic'],1.2);self.fill_spin(w.texture_factor_scalars['opacity'],.9)
                self.click(w.findChild(QPushButton,'applyMaterial'));mapped=store.source['materials'][mid]
                self.assertEqual(mapped['texture_factors'],{'base_color':[.75,1,1],'roughness':.6,'metallic':1.2,'opacity':.9});self.assertEqual(mapped['textures'],texture_paths)
                self.click(w.undo_button);self.assertNotIn('texture_factors',store.source['materials'][mid]);self.assertEqual(w.texture_factor_scalars['roughness'].value(),1)
                self.click(w.undo_button);self.assertEqual(store.entity(eid)['material'],original_material)
                imported_count=len(store.source['entities']);imported_material=copy.deepcopy(store.source['materials'][mid]);self.assertEqual(imported_material['library_uv_convention'],'source');self.assertIsInstance(imported_material['textures']['normal'],str)
                self.command(w,'entity.add',{'entity':{'id':'generated_box','kind':'box','params':{'size':[1,1,1]}}});w.left_tabs.setCurrentIndex(0);self.select(w,'generated_box');w.left_tabs.setCurrentIndex(1);self.click(w.apply_asset_button)
                generated=store.source['materials'][store.entity('generated_box')['material']];self.assertNotEqual(generated['id'],mid);self.assertEqual(generated['library_uv_convention'],'generated');normal=generated['textures']['normal'];self.assertEqual(normal['normal_convention'],'native_metric_uv');self.assertTrue(store.resolve(normal['path']).is_file());self.assertEqual(store.source['materials'][mid],imported_material)
                convention_manifest=json.loads((store.resolve(normal['path']).parent/'manifest.json').read_text());self.assertFalse(convention_manifest['resampled']);self.assertEqual([convention_manifest['width'],convention_manifest['height']],[4096,4096])
                result={'status':'passed','real_source':'Lee Perry-Smith 4K color / 6K height scan','imported_entities':imported_count,'transform_preserves_geometry':True,'pbr_picker_copies_local_maps':True,'source_provenance_recorded':True,'material_assignment_undo':True,'texture_map_gain_controls':True,'gain_edit_preserves_texture_paths':True,'gain_undo':True,'source_uv_normal_convention_preserved':True,'generated_uv_normal_convention_normalized':True,'normal_conversion_preserves_4k_resolution':True,'material_variants_do_not_overwrite_each_other':True}
                evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True);(evidence/'asset-ui-report.json').write_text(json.dumps(result,indent=2))
            finally:w.close();self.app.processEvents()

    def test_real_editor_source_render_pick_walk_and_exports(self):
        evidence=Path(os.environ.get('IMAGINERY_UI_EVIDENCE',ROOT/'evidence/ui'));evidence.mkdir(parents=True,exist_ok=True)
        source=fixture()
        for key in ['video_width','video_height','video_spp']:source['exports'].pop(key,None)
        project=evidence/('qtest-'+str(time.time_ns())[-12:]);store=ProjectStore.create(project,source=source);w=StudioWindow(store,auto_render=False);w.live.setChecked(False);w.resize(1560,980);w.show();QTest.qWait(70)
        checks={};jobs=[]
        try:
            # Existing projects acquire the same 4K video UI defaults without
            # modifying their source or borrowing the preview/render settings.
            for key,value in [('video_width',3840),('video_height',2160),('video_spp',256)]:
                self.assertEqual(empty_project()['exports'][key],value);self.assertNotIn(key,store.source['exports']);self.assertEqual(w.export_fields[key].value(),value)
            w.export_fields['video_width'].setValue(720);w._sync();self.assertEqual(w.export_fields['video_width'].value(),3840);self.assertEqual(store.source['revision'],0);checks['video_output_default_4k_256_for_new_and_legacy_projects']=True
            # Genuine hierarchy mouse input and inspector keyboard input.
            self.select(w,'subject');self.assertEqual(store.source['selection'],['subject'])
            self.fill_spin(w.entity_vectors['position'][0],.35);self.click(w.apply_object_button);self.assertAlmostEqual(store.entity('subject')['position'][0],.35)
            self.click(w.undo_button);self.assertEqual(store.entity('subject')['position'][0],0)
            self.click(w.redo_button);self.assertAlmostEqual(store.entity('subject')['position'][0],.35);checks['inspector_undo_redo']=True
            other=ProjectStore.open(project);other.execute('entity.update',{'id':'subject','patch':{'name':'Enamel subject'}});w._poll();self.assertEqual(w.object_name.text(),'Enamel subject');checks['external_source_refresh']=True

            # Timeline preview does not commit time or mutate editable source.
            w.bottom_tabs.setCurrentIndex(0);w.key_target.setCurrentIndex(w.key_target.findData('subject'));w.key_property.setCurrentText('position');self.click(w.key_button)
            self.fill_spin(w.entity_vectors['position'][0],.7);self.click(w.apply_object_button);self.fill_spin(w.time_spin,2.5);self.click(w.key_button)
            interpolated=evaluate_timeline(store.snapshot(),1.25);obj=next(e for e in interpolated['entities'] if e['id']=='subject');self.assertAlmostEqual(obj['position'][0],.525)
            before=digest(store.snapshot());self.click(w.play_button);QTest.qWait(130);self.click(w.play_button);self.assertEqual(digest(store.snapshot()),before);self.assertNotEqual(w.playhead,store.source['timeline']['time']);checks['timeline_interpolation_and_nonmutating_playback']=True

            w.inspector_tabs.setCurrentIndex(1);self.fill_spin(w.material_scalars['roughness'],.28);self.click(w.findChild(type(w.save_button),'applyMaterial'));self.assertAlmostEqual(store.source['materials']['subject']['roughness'],.28)
            w.inspector_tabs.setCurrentIndex(2);self.fill_spin(w.camera_vectors['target'][0],.35);self.click(w.findChild(type(w.save_button),'applyCamera'));w.seek(0)
            self.command(w,'entity.update',{'id':'subject','patch':{'name':'QTest retained subject'}});self.assertEqual(store.entity('subject')['name'],'QTest retained subject');checks['material_camera_and_json_commands']=True

            # The image, linear EXR and snapshot come from a native render worker.
            self.click(w.render_button);jid=w.manager.list_jobs()[-1]['id'];jobs.append(jid)
            self.wait_for(lambda:w.manager.status(jid)['status'] in TERMINAL,180,'Native render did not finish')
            job=w.manager.status(jid);self.assertEqual(job['status'],'completed',job.get('error'));self.wait_for(lambda:w.frame_record and w.frame_record['id']==jid,10)
            self.assertTrue(Path(job['output_dir'],'frame.png').is_file());self.assertTrue(Path(job['output_dir'],'linear.exr').is_file());self.assertEqual(w.viewport.pixmap.width(),320);checks['native_render_png_exr']=True
            other_frame=project/'other-frame.png';shutil.copy2(Path(job['output_dir'])/'frame.png',other_frame);relocated=copy.deepcopy(job);relocated['result']['paths']['png']=str(other_frame)
            self.assertEqual(w._resolve_frame_path(relocated,'png'),Path(job['output_dir'])/'frame.png');checks['relocated_job_image_preferred_over_existing_original_metadata_path']=True
            retained_revision=w.frame_snapshot['revision'];retained_camera=copy.deepcopy(w.frame_snapshot['camera'])

            # Change the editable camera, then click the old pixels. The old
            # frame's source/camera must remain authoritative for picking.
            self.command(w,'camera.set',{'patch':{'target':[10,10,10]}});self.app.processEvents();self.assertIn('source changed',w.frame_badge.text())
            w.last_pick=None;before_pick_worker=w.manager._worker_holder[0];QTest.mouseClick(w.viewport,Qt.LeftButton,pos=w.viewport.image_rect.center().toPoint())
            self.wait_for(lambda:w.last_pick is not None,60,'Retained-frame native ray pick did not return')
            self.assertTrue(w.last_pick['hit']);self.assertEqual(w.last_pick['entity_id'],'subject');self.assertEqual(w.last_pick['revision'],retained_revision);self.assertEqual(w.last_pick['camera'],retained_camera);checks['immutable_frame_pixel_pick_after_source_camera_change']=True
            self.assertIsNotNone(before_pick_worker.poll());self.assertTrue(list(project.glob('query-jobs/*/result.json')));self.assertFalse(w.last_pick['material_bitmaps_loaded']);checks['pixel_pick_runs_in_separate_process_after_releasing_idle_renderer']=True

            # Walk uses FCL and stops before a real source wall.
            self.command(w,'entity.add',{'entity':{'id':'walk_blocker','name':'Walk collision fixture','kind':'box','position':[0,-1.5,1.2],'params':{'size':[2,.1,2.4]}}})
            self.command(w,'camera.set',{'patch':{'position':[0,-1.85,1.65],'target':[0,0,1.65]}})
            w.navigation_mode.setCurrentText('Walk');w.viewport.setFocus();QTest.keyClick(w.viewport,Qt.Key_W)
            self.wait_for(lambda:not w._walk_pending and w.last_walk is not None,90,'Walk geometry query did not return');self.assertTrue(w.last_walk['blocked']);self.assertIn('walk_blocker',[h['entity_id'] for h in w.last_walk['hits']]);self.assertLess(store.source['camera']['position'][1],-1.63);checks['walk_capsule_blocks_actual_mesh']=True
            self.command(w,'entity.update',{'id':'walk_blocker','patch':{'visible':False}})
            self.command(w,'camera.set',{'patch':{'position':[0,-3,1.2],'target':[.35,0,.5]}});w.navigation_mode.setCurrentText('Fly')
            before=store.source['camera']['position'][:];w.viewport.setFocus();QTest.keyClick(w.viewport,Qt.Key_D);self.assertNotEqual(store.source['camera']['position'],before);QTest.keyClick(w.viewport,Qt.Key_F);self.assertEqual(store.source['camera']['target'],store.entity('subject')['position']);checks['fly_keyboard_and_focus']=True
            self.command(w,'camera.set',{'patch':{'position':[0,-3,1.2],'target':[.35,0,.5]}})

            w.inspector_tabs.setCurrentIndex(3);render_settings=copy.deepcopy(store.source['render'])
            for key,value in [('video_width',96),('video_height',64),('video_spp',2),('fps',2)]:
                w.inspector_tabs.currentWidget().ensureWidgetVisible(w.export_fields[key]);self.fill_spin(w.export_fields[key],value)
            w.inspector_tabs.currentWidget().ensureWidgetVisible(w.export_duration);self.fill_spin(w.export_duration,1);w.inspector_tabs.currentWidget().ensureWidgetVisible(w.export_save_button);self.click(w.export_save_button)
            saved_exports=ProjectStore.open(project).source['exports']
            for key,value in [('video_width',96),('video_height',64),('video_spp',2),('fps',2),('duration',1)]:self.assertEqual(saved_exports[key],value)
            self.assertEqual(store.source['render'],render_settings);self.assertEqual(saved_exports['image_width'],3840);checks['video_preset_persists_independently_of_image_and_render_settings']=True

            # A real export queues behind an active native render, then releases
            # the idle native scene before starting its separate process.
            warm_id=w.manager.submit(store.snapshot(),project,{'width':128,'height':80,'spp':2});jobs.append(warm_id);self.wait_for(lambda:w.manager.status(warm_id)['status'] in TERMINAL,90);self.assertEqual(w.manager.status(warm_id)['status'],'completed')
            guard_id=w.manager.submit(store.snapshot(),project,{'width':512,'height':288,'spp':256,'batch_spp':8,'tile_size':256});jobs.append(guard_id)
            self.wait_for(lambda:w.manager.status(guard_id)['status']=='rendering',90,'Queue fixture did not start rendering');guard_worker=w.manager._worker_holder[0]
            self.assertTrue(w.manager.status(guard_id)['worker_reused']);self.assertEqual(w.manager.status(guard_id)['worker_pid'],w.manager.status(warm_id)['worker_pid'])
            # UI command button launches real isolated export jobs.
            outputs={}
            for name,args in [
                ('export.glb',{'path':str(project/'exports/test.glb')}),
                ('project.bundle',{'path':str(project/'exports/test.zip')}),
                ('export.video',{'path':str(project/'exports/test.mp4')}),
            ]:
                if name=='export.video':
                    with patch.object(QFileDialog,'getSaveFileName',return_value=(args['path'],'MP4')):w.export_video()
                else:self.command(w,name,args)
                eid=list(w.export_jobs)[-1]
                if name=='export.video':
                    self.assertEqual([w.export_jobs[eid]['settings'][key] for key in ['width','height','spp']],[96,64,2]);checks['video_ui_action_uses_explicit_saved_video_preset']=True
                if name=='export.glb':
                    self.assertEqual(w.export_jobs[eid]['status'],'queued');self.assertIsNone(w.export_jobs[eid].get('_process'));self.assertFalse(w.manager.status(guard_id)['cancel_requested']);checks['export_queued_without_cancelling_active_render']=True
                self.wait_for(lambda:w.export_jobs[eid]['status'] in TERMINAL,180,name+' did not finish');export=w.export_jobs[eid];self.assertEqual(export['status'],'completed',export.get('error'));self.assertTrue(Path(args['path']).is_file());self.assertGreater(Path(args['path']).stat().st_size,100);outputs[name]={'path':args['path'],'bytes':Path(args['path']).stat().st_size,'job':eid}
                if name=='export.glb':self.assertEqual(w.manager.status(guard_id)['status'],'completed');self.assertIsNotNone(guard_worker.poll());checks['idle_native_worker_released_before_export']=True
            video=json.loads((project/'exports/test.json').read_text());self.assertEqual(video['completed_frames'],2);self.assertEqual(video['status'],'completed');self.assertEqual(video['dimensions'],[96,64]);self.assertEqual(video['settings']['spp'],2);checks['glb_project_zip_and_two_frame_native_mp4']=True

            # Cancellation is delivered to an actual running subprocess.
            cancel_id=w.manager.submit(store.snapshot(),project,{'width':512,'height':288,'spp':8192,'batch_spp':8,'tile_size':256})
            self.wait_for(lambda:w.manager.status(cancel_id)['status']=='rendering',90,'Cancellation fixture never started rendering');w._refresh_jobs();w.bottom_tabs.setCurrentIndex(1)
            for i in range(w.job_tree.topLevelItemCount()):
                item=w.job_tree.topLevelItem(i)
                if item.data(0,Qt.UserRole)==cancel_id:w.job_tree.setCurrentItem(item)
            self.click(w.cancel_button);self.wait_for(lambda:w.manager.status(cancel_id)['status'] in TERMINAL,30);self.assertEqual(w.manager.status(cancel_id)['status'],'cancelled');checks['running_render_cancelled_by_ui']=True
            self.assertFalse(w.manager.status(cancel_id)['worker_reused'])

            # A reference remains in its own panel, never in the viewport.
            old_frame=w.viewport.frame_path
            with patch.object(QFileDialog,'getOpenFileName',return_value=(str(Path(job['output_dir'])/'frame.png'),'PNG')):w.add_reference()
            self.assertEqual(w.viewport.frame_path,old_frame);self.assertEqual(len(store.source['references']),1);checks['reference_separation']=True
            w.seek(0);self.click(w.render_button);final_id=w.manager.list_jobs()[-1]['id'];jobs.append(final_id)
            self.wait_for(lambda:w.manager.status(final_id)['status'] in TERMINAL,180);self.assertEqual(w.manager.status(final_id)['status'],'completed');self.wait_for(lambda:w.frame_record and w.frame_record['id']==final_id,10)
            self.assertFalse(w.manager.status(final_id)['worker_reused']);self.assertNotEqual(w.manager.status(final_id)['worker_pid'],w.manager.status(cancel_id)['worker_pid']);checks['native_worker_reuse_and_respawn_after_cancel']=True
            self.select(w,'subject');w.inspector_tabs.setCurrentIndex(0);w.bottom_tabs.setCurrentIndex(0);w.viewport.fit_image();self.app.processEvents();QTest.qWait(100)
            screenshot=evidence/'studio-qtest.png';self.assertTrue(w.grab().save(str(screenshot)))
            self.assertFalse(store.listener_errors if hasattr(store,'listener_errors') else [])
            self.click(w.save_button);reopened=ProjectStore.open(project);self.assertEqual(reopened.source,store.source);checks['save_reopen_source_identity']=True
            second=StudioWindow(reopened,auto_render=False);second.live.setChecked(False);second.show();self.app.processEvents();second._refresh_jobs()
            try:
                self.assertEqual(second.viewport.pixmap.width(),320);self.assertGreaterEqual(second.job_tree.topLevelItemCount(),6);self.assertEqual(second.frame_snapshot['revision'],w.frame_snapshot['revision']);checks['reopened_retained_frame_and_job_history']=True
                self.assertEqual([second.export_fields[key].value() for key in ['video_width','video_height','video_spp']],[96,64,2])
            finally:second.close();self.app.processEvents()
            retained_worker=w.manager._worker_holder[0];self.assertIsNone(retained_worker.poll());w.close();self.app.processEvents();self.assertIsNotNone(retained_worker.poll());checks['window_close_stops_cached_native_process']=True
            report={'status':'passed','checks':checks,'project_dir':str(project),'screenshot':str(screenshot),'render_jobs':jobs,'cancelled_render_job':cancel_id,'exports':outputs,'retained_pick':w.last_pick,'walk':w.last_walk,'qt_platform':QApplication.platformName(),'note':'UI and integration evidence. The small regression fixture is not evidence of final photoreal scene quality.'}
            (evidence/'qtest-report.json').write_text(json.dumps(report,indent=2))
        finally:
            w.close();self.app.processEvents()


if __name__=='__main__':unittest.main()

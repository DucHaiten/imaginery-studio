#!/usr/bin/env python3
"""Record actual Qt/QTest interactions and native frames in a relocated studio."""
from pathlib import Path
import argparse,hashlib,json,os,runpy,shutil,subprocess,sys,tempfile,time

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--package',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    package=args.package.resolve();output=args.output.resolve();output.parent.mkdir(parents=True,exist_ok=True)
    runpy.run_path(str(package/'launch.py'),run_name='walkthrough_runtime_bootstrap')
    from PySide6.QtCore import Qt,QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication,QPushButton
    from imaginery.store import ProjectStore,empty_project,digest
    from imaginery.ui import StudioWindow,TERMINAL
    app=QApplication.instance() or QApplication([]);app.setQuitOnLastWindowClosed(False);app.setStyle('Fusion')
    for font in (package/'assets/fonts').glob('DejaVuSans*.ttf'):QFontDatabase.addApplicationFont(str(font))
    project=package/'projects'/('ui-walkthrough-'+time.strftime('%Y%m%d-%H%M%S'))
    source=empty_project('Functional walkthrough · Qt offscreen')
    source['materials']['enamel']={'id':'enamel','name':'Teal enamel','type':'principled','base_color':[.045,.3,.25],'roughness':.2,'metallic':.25,'clearcoat':.6,'textures':{},'fields':{}}
    source['materials']['floor']={'id':'floor','name':'Warm studio floor','type':'principled','base_color':[.5,.47,.39],'roughness':.5,'textures':{},'fields':{}}
    def entity(eid,kind,position,params,material):return {'id':eid,'name':eid.replace('_',' ').title(),'kind':kind,'position':position,'rotation':[0,0,0],'scale':[1,1,1],'material':material,'visible':True,'params':params,'geometry':{},'tags':[],'parent':None}
    source['entities']=[entity('ground','rectangle',[0,0,0],{'size':[12,12]},'floor'),entity('demo_subject','sphere',[0,0,.5],{'radius':.5},'enamel'),entity('backdrop','box',[0,1.5,1.3],{'size':[5,.15,2.6]},'floor')]
    source['lights']=[{'id':'key','name':'Softbox','type':'area','position':[-1,-1,3],'rotation':[180,0,0],'size':[2,2],'color':[1,.93,.83],'intensity':8,'enabled':True}]
    source['environment']={'type':'constant','color':[.08,.1,.13],'strength':1};source['camera'].update(position=[.8,-3.8,1.5],target=[0,0,.5],fov=43)
    source['render'].update(width=640,height=360,spp=16,batch_spp=4,tile_size=256,max_depth=8,denoise=True)
    store=ProjectStore.create(project,source=source);w=StudioWindow(store,auto_render=False);w.resize(1600,980);w.show();QTest.qWait(150)
    holder={'window':w};events=[];capture_times=[];started=time.monotonic();fps=8
    # Preserve actual captures so a decoder can compare every delivered frame
    # against its original RGB input after encoding or packaging.
    frames=Path(tempfile.mkdtemp(prefix=output.stem+'-frames-',dir=output.parent))
    def capture():
        window=holder.get('window')
        if window is None or not window.isVisible():return
        index=len(capture_times);pixmap=window.grab()
        if pixmap.save(str(frames/f'{index:06d}.png')):capture_times.append(time.monotonic()-started)
    timer=QTimer();timer.setInterval(round(1000/fps));timer.timeout.connect(capture);timer.start();capture()
    def wait(predicate,timeout=120):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            app.processEvents()
            if predicate():return
            QTest.qWait(25)
        raise TimeoutError('Walkthrough action did not complete')
    def hold(ms=800):QTest.qWait(ms)
    def mark(label):
        events.append({'action':label,'wall_seconds':time.monotonic()-started,'frame':len(capture_times),'revision':w.store.source['revision'],'retained_job':w.frame_record['id'] if w.frame_record else None})
    def click(widget):QTest.mouseClick(widget,Qt.LeftButton);app.processEvents()
    def tab(widget,index):QTest.mouseClick(widget.tabBar(),Qt.LeftButton,pos=widget.tabBar().tabRect(index).center());app.processEvents()
    def fill(spin,value):spin.setFocus();spin.selectAll();QTest.keyClicks(spin,str(value),delay=30);QTest.keyClick(spin,Qt.Key_Return);app.processEvents()
    def type_source(editor,text):
        editor.setFocus();QTest.keyClick(editor,Qt.Key_A,Qt.ControlModifier)
        for index,line in enumerate(text.splitlines()):
            if index:QTest.keyClick(editor,Qt.Key_Return)
            QTest.keyClicks(editor,line,delay=2)
        app.processEvents()
    def current_frame():
        if not w.frame_snapshot or w.frame_snapshot['revision']!=w.store.source['revision'] or not w.frame_record:return False
        job=w.manager.status(w.frame_record['id']) if w.frame_record['id'] in w.manager.jobs else w.frame_record
        return job.get('status') in {'completed','completed_stale'} and (Path(job['output_dir'])/'frame.png').is_file()
    try:
        mark('Open editable project in relocated package');hold(800)
        mark('Render native scene');click(w.render_button);wait(current_frame);hold(1000)
        target=None
        for i in range(w.tree.topLevelItemCount()):
            parent=w.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                item=parent.child(j)
                if (item.data(0,Qt.UserRole) or {}).get('id')=='demo_subject':target=item
        assert target is not None
        mark('Select object in hierarchy');QTest.mouseClick(w.tree.viewport(),Qt.LeftButton,pos=w.tree.visualItemRect(target).center());hold(700)
        mark('Edit object position through inspector');fill(w.entity_vectors['position'][0],.4);click(w.apply_object_button);wait(current_frame);assert w.store.entity('demo_subject')['position'][0]==.4;hold(900)
        mark('Undo object edit');click(w.undo_button);wait(current_frame);assert w.store.entity('demo_subject')['position'][0]==0;hold(800)
        mark('Write editable Python recipe');tab(w.bottom_tabs,w.bottom_tabs.indexOf(w.recipe_panel))
        recipe='def build(scene):\n    copper = scene.material("copper", base_color=[0.3, 0.11, 0.04], metallic=0.8, roughness=0.22)\n    scene.box("coded_object", [0.55, 0.55, 0.9], copper, position=[-0.9, 0.3, 0.45], bevel=0.04)\n'
        type_source(w.recipe_editor,recipe);click(w.findChild(QPushButton,'saveRecipe'));hold(900)
        mark('Run recipe and display native result');click(w.recipe_run_button);recipe_job=list(w.export_jobs)[-1];wait(lambda:w.export_jobs[recipe_job]['status'] in TERMINAL);assert w.export_jobs[recipe_job]['status']=='completed',w.export_jobs[recipe_job]
        wait(lambda:any(e['id']=='coded_object' for e in w.store.source['entities']) and current_frame());tab(w.bottom_tabs,w.bottom_tabs.indexOf(w.recipe_panel));hold(1100)
        mark('Create first camera key');tab(w.bottom_tabs,0);w.key_target.setCurrentIndex(w.key_target.findData('camera'));w.key_property.setCurrentText('position');fill(w.time_spin,0);click(w.key_button);hold(600)
        mark('Edit camera and create second key');tab(w.inspector_tabs,2);fill(w.camera_vectors['position'][0],1.4);click(w.findChild(QPushButton,'applyCamera'));fill(w.time_spin,2);click(w.key_button);hold(600)
        mark('Scrub evaluated timeline pose');fill(w.time_spin,1);wait(lambda:current_frame() and abs(w.frame_snapshot['timeline']['time']-1)<.001);hold(1100)
        mark('Export portable project');tab(w.bottom_tabs,2);destination=project/'exports/walkthrough.imaginery.zip';type_source(w.command_input,json.dumps({'name':'project.bundle','args':{'path':str(destination)}}));click(w.findChild(QPushButton,'runCommand'));export_job=list(w.export_jobs)[-1];wait(lambda:w.export_jobs[export_job]['status'] in TERMINAL);assert w.export_jobs[export_job]['status']=='completed' and destination.is_file();hold(800)
        mark('Save source pose and project');tab(w.inspector_tabs,2);click(w.findChild(QPushButton,'applyCamera'));wait(current_frame);click(w.save_button);saved=digest(w.store.snapshot());hold(700)
        mark('Close and reopen saved project');holder['window']=None;w.close();QTest.qWait(250);reopened=ProjectStore.open(project);assert digest(reopened.snapshot())==saved
        w=StudioWindow(reopened,auto_render=False);w.live.setChecked(False);w.resize(1600,980);w.inspector_tabs.setCurrentIndex(2);w.show();holder['window']=w;QTest.qWait(200);assert current_frame();tab(w.bottom_tabs,0);hold(1700);mark('Reopened source and completed native frame verified')
        timer.stop();capture();poster=output.with_suffix('.png');shutil.copy2(frames/f'{len(capture_times)-1:06d}.png',poster);w.close();app.processEvents()
        command=[str(package/'runtime/bin/ffmpeg'),'-hide_banner','-loglevel','error','-y','-framerate',str(fps),'-start_number','0','-i',str(frames/'%06d.png'),'-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p','-threads','2','-movflags','+faststart',str(output)]
        encoded=subprocess.run(command,capture_output=True,text=True);assert encoded.returncode==0,encoded.stderr;assert output.stat().st_size>1000
        probe=None
        if Path('/usr/bin/ffprobe').is_file():
            checked=subprocess.run(['/usr/bin/ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=codec_name,width,height,nb_frames,avg_frame_rate,duration','-of','json',str(output)],capture_output=True,text=True);assert checked.returncode==0,checked.stderr;probe=json.loads(checked.stdout)
        color_report=output.with_name(output.stem+'-decode-verification.json')
        verify=[sys.executable,'-I',str(Path(__file__).with_name('verify_media_evidence.py')),'video',str(output),'--png-frames',str(frames),'--frames',str(len(capture_times)),'--fps',str(fps),'--duration',str(len(capture_times)/fps),'--width','1600','--height','980','--report',str(color_report)]
        checked=subprocess.run(verify,capture_output=True,text=True);assert checked.returncode==0,checked.stderr+'\n'+checked.stdout
        color=json.loads(color_report.read_text());assert color['status']=='passed',color
        exported=output.with_name(output.stem+'-project.imaginery.zip');shutil.copy2(destination,exported);native_jobs=[]
        for record_path in sorted(project.glob('renders/*/job.json')):
            record=json.loads(record_path.read_text());native_jobs.append({k:record.get(k) for k in ['id','status','revision','settings','output_dir','worker_pid','worker_reused']})
        report={'status':'passed','kind':'Functional Qt offscreen walkthrough','scope':'Actual mouse/keyboard events, editable source, native renderer outputs, project export and reopen; every MP4 frame decoded and compared with its captured PNG','quality_scope':'Small functional fixture; scene-quality assessment is recorded separately','package_root':str(package),'python':sys.executable,'qt_platform':app.platformName(),'ui_module':sys.modules['imaginery.ui'].__file__,'ui_source_sha256':hashlib.sha256(Path(sys.modules['imaginery.ui'].__file__).read_bytes()).hexdigest(),'project_dir':str(project),'source_revision':w.store.source['revision'],'captured_frames':len(capture_times),'capture_fps':fps,'wall_seconds':capture_times[-1],'encoded_seconds':len(capture_times)/fps,'capture_times_seconds':capture_times,'actions':events,'native_jobs':native_jobs,'recipe_job':recipe_job,'project_export_job':export_job,'project_export_path':str(exported),'source_persisted_and_reopened':True,'viewport_content':'Only PNG frames produced by native render jobs in this project','encoder':str(package/'runtime/bin/ffmpeg'),'encoder_sha256':hashlib.sha256((package/'runtime/bin/ffmpeg').read_bytes()).hexdigest(),'video':str(output),'poster':str(poster),'video_bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'independent_ffprobe':probe,'source_png_directory':str(frames),'source_png_sha256':[{'frame':i,'sha256':hashlib.sha256((frames/f'{i:06d}.png').read_bytes()).hexdigest()} for i in range(len(capture_times))],'decode_verification':str(color_report),'maximum_frame_encoding_mae_255':color['encoded_png_comparison']['maximum_frame_mae_8bit']}
        output.with_suffix('.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({k:report[k] for k in ['status','video','captured_frames','encoded_seconds','video_bytes']},indent=2))
    finally:
        timer.stop()
        if holder.get('window') is not None:holder['window'].close()

if __name__=='__main__':main()

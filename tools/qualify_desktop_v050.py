#!/usr/bin/env python3
"""Observe real desktop input without synthesizing UI events.

This harness only creates a deterministic test scene and records state. Window
selection, camera input, command entry, minimizing and restoring are performed
through the actual operating-system input surface.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    sys.path.insert(0,str(args.root/'app'));os.environ.setdefault('IMAGINERY_ROOT',str(args.root))
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from imaginery.store import ProjectStore,empty_project,digest,atomic_json
    from imaginery.ui import StudioWindow
    args.output.mkdir(parents=True,exist_ok=True)
    source=empty_project('v0.5 Actual desktop input qualification')
    source['entities']=[{'id':'floor','kind':'box','position':[0,0,-.1],'params':{'size':[8,8,.2]}},
        {'id':'subject','kind':'box','position':[0,0,.5],'params':{'size':[1,1,1]}},
        {'id':'wall','kind':'box','position':[0,2,1],'params':{'size':[6,.15,2]}}]
    source['camera'].update(position=[3,-5,2.5],target=[0,0,.5],fov=45)
    source['render'].update(width=320,height=180,spp=16,batch_spp=4,max_depth=4)
    source['environment']={'type':'constant','color':[.4,.5,.6],'strength':1}
    store=ProjectStore.create(args.output/'project',source=source)
    app=QApplication([]);window=StudioWindow(store,auto_render=False);window.show();start=time.time();last=None
    def observe():
        nonlocal last
        scene=store.snapshot();scene.pop('selection',None)
        state={'time':time.time(),'elapsed':time.time()-start,'minimized':window.isMinimized(),'mode':window.service.session.mode,
            'authored_hash':digest(scene),'preview_pending':window.preview_timer.isActive(),'playback_active':window.play_timer.isActive(),
            'preview_job':window.preview_job,'frame_id':(window.frame_record or {}).get('id'),'camera':window.service.session.camera,
            'jobs':[{key:job.get(key) for key in ('id','kind','status','started_at','finished_at')} for job in window.manager.jobs.values()]}
        signature=digest({key:value for key,value in state.items() if key not in {'time','elapsed'}})
        if signature!=last:
            with (args.output/'desktop_events.jsonl').open('a') as stream:stream.write(json.dumps(state,ensure_ascii=False)+'\n')
            atomic_json(args.output/'latest.json',state);last=signature
    timer=QTimer();timer.setInterval(100);timer.timeout.connect(observe);timer.start()
    result=app.exec();observe();return result

if __name__=='__main__':raise SystemExit(main())

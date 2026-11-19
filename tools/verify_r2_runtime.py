#!/usr/bin/env python3
"""Exercise the installed R2 video path, cancellation and exact continuation."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time


def fixture():
    from imaginery.store import empty_project
    source=empty_project('R2 native moving fixture')
    source.update(id='r2-runtime-fixture',revision=1,seed=60218)
    source['camera'].update(position=[0,-4,2],target=[0,0,.45],fov=46,
                            aperture_radius=0,exposure=0,profile='neutral',shutter=0)
    source['materials']['blue']={'id':'blue','type':'principled','base_color':[.08,.32,.62],
                                  'roughness':.35,'metallic':.2}
    source['entities']=[
        {'id':'ground','kind':'rectangle','position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],
         'material':'default','params':{'size':[20,20]},'geometry':{},'visible':True},
        {'id':'moving','kind':'sphere','position':[-.25,0,.5],'rotation':[0,0,0],'scale':[1,1,1],
         'material':'blue','params':{'radius':.5},'geometry':{},'visible':True}]
    source['environment'].update(type='constant',color=[.7,.8,1],strength=.5)
    source['lights']=[{'id':'softbox','type':'area','position':[0,-1,4],
                      'rotation':[180,0,0],'color':[1,.9,.8],'intensity':8,'size':[2,2],'enabled':True}]
    source['timeline'].update(evaluate=True,duration=1,fps=6,tracks=[
        {'target':'moving','property':'position','interpolation':'linear',
         'keyframes':[{'time':0,'value':[-.25,0,.5]},{'time':1,'value':[.25,0,.5]}]}])
    return source


def verify(work_dir, backend='mitsuba', device='cpu'):
    import numpy as np
    from PIL import Image
    from imaginery import __version__
    from imaginery.store import atomic_json,digest
    from imaginery.video import export_video
    from imaginery.temporal import VERSION,IMPLEMENTATION_SHA256
    work=Path(work_dir).resolve();work.mkdir(parents=True,exist_ok=True)
    source=fixture();before=digest(source)
    options={'width':128,'height':80,'spp':12,'fps':6,'duration':1,
             'backend':backend,'device':device,'batch_spp':12,'tile_size':128,
             'reconstruction':'r2','warmup_frames':2,'keep_linear':True,
             'encoder_crf':14}
    cancel=work/'cancel.request'
    cancel.unlink(missing_ok=True)
    def interrupt(event):
        if event['phase']=='video' and event['completed']==3:cancel.touch()
    first=export_video(source,work,work/'resumed.mp4',options,cancel_path=cancel,progress=interrupt)
    assert first['status']=='cancelled' and first['completed_frames']==3,first
    cancel.unlink()
    resumed=export_video(source,work,work/'resumed.mp4',{**options,'resume':True})
    assert resumed['status']=='completed' and resumed['completed_frames']==6,resumed
    clean=export_video(source,work,work/'uninterrupted.mp4',options)
    assert [f['sha256'] for f in resumed['frames']]==[f['sha256'] for f in clean['frames']], 'Resume changed reconstructed pixels'
    statistics=[f['reconstruction']['result']['temporal'] for f in resumed['frames']]
    assert all(f['reconstruction']['spatial_resolver']['history_feedback'] is False for f in resumed['frames'])
    assert all(f['reconstruction']['result']['spatial']['passes']==0 for f in resumed['frames'])
    assert max(f['accepted_pixels'] for f in statistics)>0,'No actual previous-frame contribution'
    assert max(f['maximum_history_weight'] for f in statistics)<=.900001
    assert digest(source)==before,'Export modified authored source'
    ffmpeg=os.environ.get('IMAGINERY_FFMPEG')
    if not ffmpeg:
        import imageio_ffmpeg
        ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
    decoded=subprocess.run([ffmpeg,'-v','error','-i',str(work/'resumed.mp4'),
                            '-f','rawvideo','-pix_fmt','rgb24','pipe:1'],capture_output=True,timeout=60,check=True).stdout
    assert len(decoded)==6*128*80*3,'Decoded frame count or dimensions mismatch'
    pixels=np.frombuffer(decoded,dtype=np.uint8).reshape(6,80,128,3).astype(np.float32)
    pngs=np.stack([np.asarray(Image.open(work/'resumed-frames'/f'frame_{i:06d}.png').convert('RGB'),dtype=np.float32)
                   for i in range(6)])
    errors=np.mean(np.abs(pixels-pngs),axis=(1,2,3))
    assert float(errors.max())<8,errors
    report={'status':'passed','app_version':__version__,'platform':platform.platform(),
            'scope':'Actual native source motion, geometric guides, R2 reuse, cancel/checkpoint/resume, decoded MP4 RGB',
            'r2_version':VERSION,'r2_implementation_sha256':IMPLEMENTATION_SHA256,
            'spatial_resolver':'OIDN after R2 geometric temporal accumulation; never fed into history',
            'backend':resumed['frames'][0]['renderer'],'dimensions':[128,80],'fps':6,'frames':6,
            'source_unchanged':True,'cancelled_after':3,'resume_pixel_identical':True,
            'accepted_history_pixels':[f['accepted_pixels'] for f in statistics],
            'maximum_history_weight':max(f['maximum_history_weight'] for f in statistics),
            'decoded_frame_mae_255':errors.tolist(),
            'video':str(work/'resumed.mp4'),'sha256':hashlib.sha256((work/'resumed.mp4').read_bytes()).hexdigest()}
    atomic_json(work/'verification.json',report)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--runtime-root',type=Path)
    parser.add_argument('--backend',default='mitsuba',choices=['mitsuba','luxcore'])
    parser.add_argument('--device',default='cpu')
    args=parser.parse_args()
    app=Path(__file__).resolve().parents[1];runtime=(args.runtime_root or app).resolve()
    native=runtime/'runtime/lib'
    if sys.platform.startswith('linux') and str(native) not in os.environ.get('LD_LIBRARY_PATH','').split(os.pathsep):
        env=dict(os.environ);env['LD_LIBRARY_PATH']=str(native)
        os.execve(sys.executable,[sys.executable,'-I',str(Path(__file__).resolve()),*sys.argv[1:]],env)
    sys.path[:0]=[str(app/'app'),str(runtime/'runtime/python')]
    os.environ['IMAGINERY_ROOT']=str(runtime)
    os.environ.setdefault('IMAGINERY_RENDER_THREADS','2')
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(runtime)
    from imaginery.renderer import release_native_resources
    try:
        started=time.monotonic()
        result=verify(args.work_dir,args.backend,args.device)
        result['elapsed_seconds']=time.monotonic()-started
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
    finally:
        release_native_resources()


if __name__=='__main__':main()

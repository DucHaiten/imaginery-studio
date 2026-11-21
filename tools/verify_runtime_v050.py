#!/usr/bin/env python3
"""Exercise packaged native code and learned weights from a relocated root."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time


def verify_offline_assets(root):
    """Verify the declared source library and load the fonts without a network path."""
    root=Path(root).resolve();library=root/'assets/library';manifest_path=library/'manifest.json'
    if not manifest_path.is_file():raise RuntimeError('Offline asset manifest is missing')
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    assets=manifest.get('assets')
    if not isinstance(assets,dict) or not assets:raise RuntimeError('Offline asset manifest has no assets')
    if manifest.get('errors'):raise RuntimeError('Offline asset manifest contains unresolved errors')
    files=[];seen=set()
    for asset in assets.values():
        records=asset.get('files')
        if not isinstance(records,list) or not records:raise RuntimeError('Offline asset has no declared files')
        for entry in records:
            relative=entry.get('path','');path=PurePosixPath(relative)
            if (not isinstance(relative,str) or not relative or '\\' in relative or ':' in relative
                    or path.is_absolute() or any(part in {'','..','.'} for part in relative.split('/'))):
                raise RuntimeError('Unsafe offline asset path: '+str(relative))
            target=library/relative
            if (not target.resolve().is_relative_to(library.resolve())
                    or any(part.is_symlink() for part in (target,*target.parents) if part.is_relative_to(library))):
                raise RuntimeError('Unsafe offline asset path: '+relative)
            if relative.casefold() in seen:raise RuntimeError('Duplicate offline asset path: '+relative)
            seen.add(relative.casefold())
            if not target.is_file():raise RuntimeError('Offline asset file is missing: '+relative)
            with target.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            if target.stat().st_size!=entry['bytes'] or digest!=entry['sha256']:
                raise RuntimeError('Offline asset byte identity differs: '+relative)
            files.append({'path':relative,'bytes':entry['bytes'],'sha256':digest})
    total=sum(entry['bytes'] for entry in files);summary=manifest.get('summary',{})
    if summary.get('asset_count',len(assets))!=len(assets) or summary.get('runtime_file_bytes',total)!=total:
        raise RuntimeError('Offline asset manifest totals differ')
    from PIL import ImageFont
    fonts=[]
    for name in ('DejaVuSans.ttf','DejaVuSans-Bold.ttf','DejaVuSansMono.ttf'):
        path=root/'assets/fonts'/name
        if not path.is_file() or path.is_symlink():raise RuntimeError('Bundled font is missing: '+name)
        try:
            # A filename lets Pillow search system directories after a decode failure.
            # A byte stream makes this operation prove the packaged font itself.
            font=ImageFont.truetype(io.BytesIO(path.read_bytes()),size=24)
            if font.getmask('Imaginery Studio 0123').getbbox() is None:raise ValueError('empty font glyphs')
        except (OSError,ValueError) as error:
            raise RuntimeError('Bundled font cannot be decoded: '+name) from error
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        fonts.append({'path':'assets/fonts/'+name,'bytes':path.stat().st_size,'sha256':digest,
                      'family':font.getname()[0],'style':font.getname()[1],'decoded':True})
    license_path=root/'assets/fonts/DejaVu-LICENSE.txt'
    if not license_path.is_file() or not license_path.stat().st_size:raise RuntimeError('Bundled font license is missing')
    return {'assets':len(assets),'files':len(files),'bytes':total,
            'manifest_sha256':hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            'all_declared_hashes_verified':True,'fonts':fonts,'network_used':False}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True,type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();root=args.root.resolve();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    if os.environ.get('PYTHONPATH'):
        raise RuntimeError('Relocation verification must run with PYTHONPATH unset')
    if not Path(sys.executable).resolve().is_relative_to(root/'runtime/cpython'):
        raise RuntimeError('Verification did not start the packaged CPython executable')
    sys.path[:0]=[str(root/'app'),str(root/'runtime/python'),str(root/'tools')]
    os.environ['IMAGINERY_ROOT']=str(root);os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['IMAGINERY_RENDER_THREADS']='2'
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    started=time.monotonic();checks=[]
    def record(name,**details):
        checks.append({'name':name,'status':'passed',**details});print(name+' passed',flush=True)
    from package_v050 import verify_runtime
    verified=verify_runtime(root)
    record('byte_identity',files=verified['files'],bytes=verified['bytes'],symlinks=0,
           manifest_sha256=verified['manifest_sha256'])
    record('offline-assets',**verify_offline_assets(root))
    import numpy as np
    modules={}
    for name in ('numpy','PIL','PySide6.QtWidgets','fcl','trimesh','scipy','pygltflib','pyoidn','pyluxcore',
                 'mediapipe','pybullet','pyworld','piper','onnxruntime','cv2','skimage','cairosvg','soundfile','networkx','mitsuba','drjit',
                 'faster_whisper','ctranslate2','av'):
        module=importlib.import_module(name);path=Path(module.__file__).resolve()
        if not path.is_relative_to(root):raise RuntimeError('Imported outside relocated runtime: '+str(path))
        modules[name]=str(path.relative_to(root))
    record('isolated_imports',modules=modules,prefix=sys.prefix,base_prefix=sys.base_prefix,sys_path=sys.path)
    from PySide6.QtWidgets import QApplication,QLabel
    app=QApplication.instance() or QApplication([]);widget=QLabel('Imaginery Studio v0.5.0');widget.resize(400,180);widget.show();app.processEvents()
    shot=output/'qt_widget.png';assert widget.grab().save(str(shot));widget.close();app.processEvents()
    record('qt_native_widget',capture=str(shot))
    import fcl
    a=fcl.CollisionObject(fcl.Box(1,1,1));b=fcl.CollisionObject(fcl.Box(1,1,1),fcl.Transform(np.array([.4,0,0])))
    assert fcl.collide(a,b,fcl.CollisionRequest(),fcl.CollisionResult())>0
    record('fcl_native_collision')
    import pybullet as bullet
    client=bullet.connect(bullet.DIRECT);bullet.setGravity(0,0,-9.81,physicsClientId=client)
    shape=bullet.createCollisionShape(bullet.GEOM_SPHERE,radius=.1,physicsClientId=client)
    body=bullet.createMultiBody(baseMass=1,baseCollisionShapeIndex=shape,basePosition=[0,0,1],physicsClientId=client)
    for _ in range(60):bullet.stepSimulation(physicsClientId=client)
    z=bullet.getBasePositionAndOrientation(body,physicsClientId=client)[0][2];assert 0<z<.9;bullet.disconnect(client)
    record('bullet_native_dynamics',height_after_steps=z,steps=60)
    from imaginery.store import ProjectStore
    from imaginery.jobs import RenderManager
    store=ProjectStore.create(output/'native_project','Relocated native closure')
    store.execute('render.set',{'patch':{'width':32,'height':24,'spp':4,'denoise':False,'backend':'mitsuba','device':'cpu','aov':False,'max_depth':4}})
    store.execute('camera.set',{'patch':{'position':[0,-4,1.3],'target':[0,0,1]}})
    store.execute('entity.add',{'entity':{'id':'sphere','kind':'sphere','params':{'radius':.7},'position':[0,0,1]}})
    manager=RenderManager(store.project_dir)
    job=manager.wait(manager.submit(store.snapshot(),store.project_dir),timeout=60)
    assert job['status']=='completed',job
    record('mitsuba_native_render',job_id=job['id'],frame=job['result']['paths']['png'])
    denoised=manager.wait(manager.submit(store.snapshot(),store.project_dir,{'denoise':True,'aov':True}),timeout=60)
    assert denoised['status']=='completed' and denoised['result']['denoise']['raw_linear_unchanged'],denoised
    record('oidn_native_denoise',job_id=denoised['id'],method=denoised['result']['denoise'],
           raw_exr=denoised['result']['paths']['linear_exr'],denoised_exr=denoised['result']['paths']['denoised_exr'])
    curve=store.project_dir/'hair.curves';curve.write_text('-.2 0 1 .02\n0 0 1.2 .02\n.1 0 1.4 .02\n.2 0 1.5 .02\n')
    store.execute('material.add',{'material':{'id':'hair','type':'hair','roughness':.3}})
    store.execute('entity.add',{'entity':{'id':'hair','kind':'curves','material':'hair','geometry':{'path':'hair.curves'}}})
    native=manager.wait(manager.submit(store.snapshot(),store.project_dir),timeout=60)
    assert native['status']=='completed',native
    assert any(shape['native_type']=='imaginery_bsplinecurve' for shape in native['result']['scene_audit']['shapes'].values())
    record('patched_native_hair',job_id=native['id'],frame=native['result']['paths']['png'])
    store.execute('entity.remove',{'id':'hair'})
    lux=manager.wait(manager.submit(store.snapshot(),store.project_dir,{'backend':'luxcore','device':'cpu','spp':4}),timeout=60)
    assert lux['status']=='completed',lux
    record('luxcore_native_render',job_id=lux['id'],frame=lux['result']['paths']['png'])
    manager.close()
    from PIL import Image
    yy,xx=np.indices((96,96));rgb=np.stack([(xx*255/95).astype(np.uint8),(yy*255/95).astype(np.uint8),((xx+yy)*255/190).astype(np.uint8)],axis=2)
    from imaginery.reconstruction_depth import monocular_inverse_depth
    depth=monocular_inverse_depth(rgb,threads=2,input_size=98)
    assert depth['inverse_depth'].shape==(96,96) and np.isfinite(depth['inverse_depth']).all() and np.ptp(depth['inverse_depth'])>0
    record('depth_onnx_inference',model_identity=depth['model_identity'],network_size=depth['network_size'],seconds=depth['elapsed_seconds'])
    from imaginery.reconstruction_portrait import detect_portrait
    semantic=detect_portrait(rgb)
    assert semantic['categories'].shape==(96,96)
    record('mediapipe_native_inference',detected_faces=semantic['detected_faces'],categories=np.unique(semantic['categories']).tolist(),
           model_sha256=semantic['model_sha256'],segmentation_sha256=semantic['segmentation_sha256'])
    import mediapipe as mp
    model=root/'runtime/models/pose-landmarker/pose_landmarker_lite.task'
    options=mp.tasks.vision.PoseLandmarkerOptions(base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
                                                 running_mode=mp.tasks.vision.RunningMode.IMAGE)
    with mp.tasks.vision.PoseLandmarker.create_from_options(options) as detector:
        pose=detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=np.ascontiguousarray(rgb)))
    record('body_pose_native_inference',detected_bodies=len(pose.pose_landmarks))
    from imaginery.media_tools import speech
    spoken=speech(store,{'text':'Xin chào. Đây là Imaginery Studio.'})
    assert spoken['sample_count']>1000 and spoken['phonemes']
    record('piper_onnx_speech',path=spoken['path'],samples=spoken['sample_count'],sample_rate=spoken['sample_rate'],alignment=spoken['alignment_method'])
    from faster_whisper import WhisperModel
    recognizer=WhisperModel(str(root/'runtime/models/whisper-tiny'),device='cpu',compute_type='int8',cpu_threads=2,local_files_only=True)
    segments,info=recognizer.transcribe(spoken['path'],language='vi',beam_size=1,word_timestamps=True)
    recognized=[{'start':segment.start,'end':segment.end,'text':segment.text,'words':len(segment.words or [])} for segment in segments]
    assert recognized and any(segment['words'] for segment in recognized)
    record('whisper_native_asr',segments=recognized,language=info.language)
    import pyworld
    sample_rate=24000;t=np.arange(sample_rate//2)/sample_rate;wave=np.ascontiguousarray(.3*np.sin(2*np.pi*220*t))
    f0,times=pyworld.dio(wave,sample_rate);f0=pyworld.stonemask(wave,f0,times,sample_rate)
    spectral=pyworld.cheaptrick(wave,f0,times,sample_rate);aperiodicity=pyworld.d4c(wave,f0,times,sample_rate)
    transformed=pyworld.synthesize(f0*1.2,spectral,aperiodicity,sample_rate)
    assert np.isfinite(transformed).all() and np.sqrt(np.mean(transformed*transformed))>0
    record('world_native_vocoder',output_samples=len(transformed),voiced_frames=int((f0>0).sum()))
    import cairosvg
    svg=output/'vector.png';cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="25" fill="#d03020"/></svg>',write_to=str(svg))
    assert Image.open(svg).size==(64,64);record('cairo_native_svg',path=str(svg))
    suffix='.exe' if sys.platform=='win32' else ''
    ffmpeg=root/('runtime/bin/ffmpeg'+suffix);video=output/'encoded.mp4'
    command=[str(ffmpeg),'-hide_banner','-loglevel','error','-y','-loop','1','-i',str(svg),'-i',spoken['path'],
             '-t','1','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-threads','2',str(video)]
    subprocess.run(command,check=True,capture_output=True)
    decoded=subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-i',str(video),'-f','null','-'],check=True,capture_output=True)
    probe=json.loads(subprocess.check_output([str(root/('runtime/bin/ffprobe'+suffix)),'-v','error','-show_streams','-of','json',str(video)],text=True))
    assert {stream['codec_type'] for stream in probe['streams']}=={'video','audio'}
    record('ffmpeg_native_video_audio',path=str(video),streams=[stream['codec_name'] for stream in probe['streams']])
    version=subprocess.check_output([str(root/('runtime/bin/node'+suffix)),'-p','process.version'],text=True).strip();record('node_native_process',version=version)
    forbidden=[]
    maps=Path('/proc/self/maps')
    if maps.is_file():
        for line in maps.read_text().splitlines():
            fields=line.split();path=fields[-1] if fields else ''
            if path.startswith(('/workspace/','/opt/codex/')) and not Path(path).is_relative_to(root):forbidden.append(path)
    if forbidden:raise RuntimeError('Relocation loaded development binaries: '+str(sorted(set(forbidden))))
    record('runtime_mapping_isolation',development_binary_paths=[])
    result={'status':'passed','version':'0.5.0','root':str(root),'checks':checks,'elapsed_seconds':time.monotonic()-started,
            'pythonpath_unset':True,'isolated_python':bool(sys.flags.isolated),'site_disabled':bool(sys.flags.no_site)}
    (output/'verification.json').write_text(json.dumps(result,indent=2));print(json.dumps({'status':'passed','checks':len(checks),'seconds':result['elapsed_seconds']}),flush=True)


if __name__=='__main__':
    try:
        main()
    finally:
        if 'imaginery.renderer' in sys.modules:
            from imaginery.renderer import release_native_resources
            release_native_resources()

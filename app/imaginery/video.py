"""Render evaluated source frames with linear temporal integration and FFmpeg."""
from __future__ import annotations
import copy, hashlib, json, math, os, shutil, subprocess, time
from pathlib import Path
from .store import atomic_json, digest, EXPORT_DEFAULTS


def _temporal_frame(source, project_dir, out, t, shutter, samples, opts, cancel_path):
    """Uniform shutter strata, native rays at every time, one linear average.

    The requested pixel sample budget is shared between temporal strata. The
    result is not a blend of display PNGs and does not interpolate old frames.
    """
    import numpy as np
    import mitsuba as mi
    from PIL import Image
    from .snapshot import prepare_snapshot
    from .renderer import render_snapshot, denoise_linear, display_transform, AOV_CHANNELS
    from .store import evaluate_timeline
    spp = int(opts.get('spp', 16))
    if samples < 2 or spp < samples:
        raise ValueError('Motion blur requires at least 2 temporal samples and spp >= temporal_samples')
    out.mkdir(parents=True, exist_ok=True)
    total = None
    records = []
    started = time.monotonic()
    for j in range(samples):
        if cancel_path and Path(cancel_path).exists():return {'status':'cancelled'}
        sample_time = t + shutter * ((j + .5) / samples - .5)
        compiled = prepare_snapshot(source, project_dir, time=sample_time)
        settings = dict(opts, denoise=False, aov=True,
                        spp=spp // samples + (1 if j < spp % samples else 0),
                        seed=int(source.get('seed', 0)) + round(t * 100000) + j * 65537)
        frame = render_snapshot(compiled, project_dir, out / ('temporal_' + str(j).zfill(3)),
                                settings=settings, cancel_path=cancel_path)
        if frame.get('status')=='cancelled':return frame
        bitmap = mi.Bitmap(frame['paths']['aov_exr'])
        raw = np.asarray(bitmap, dtype=np.float32)
        names = [bitmap.struct_()[i].name for i in range(len(bitmap.struct_()))]
        ordered = np.stack([raw[:, :, names.index(name)] for name in AOV_CHANNELS], axis=2)
        if total is None:total = np.zeros_like(ordered)
        total += ordered / samples
        records.append({'time':sample_time,'weight':1 / samples,'spp':settings['spp'],
                        'snapshot_sha256':frame['snapshot_sha256'],'metadata':str(Path(frame['paths']['metadata']).relative_to(out)),
                        'render_seconds':frame['timing']['render_seconds_synchronized'],
                        'renderer':frame.get('renderer')})
        # Per-stratum metadata and snapshots remain; large intermediate radiance
        # is represented by the integrated final EXR and no longer needed.
        for key in ['linear_exr','aov_exr','png','preview']:
            if frame['paths'].get(key):Path(frame['paths'][key]).unlink(missing_ok=True)
    camera = evaluate_timeline(source, t)['camera']
    raw = np.ascontiguousarray(total[:, :, :3]);displayed = raw
    paths = {'linear_exr':str(out / 'linear.exr'),'aov_exr':str(out / 'aovs.exr'),
             'png':str(out / 'frame.png'),'metadata':str(out / 'frame.json')}
    mi.Bitmap(raw).write(paths['linear_exr'])
    mi.Bitmap(total, mi.Bitmap.PixelFormat.MultiChannel, channel_names=AOV_CHANNELS).write(paths['aov_exr'])
    meta = {'status':'completed','revision':source['revision'],'source_id':source['id'],
            'source_hash':digest(source),'camera':camera,'width':opts['width'],'height':opts['height'],
            'dimensions':[opts['width'],opts['height']],'paths':paths,'settings':opts,
            'renderer':frame.get('renderer'),
            'motion_blur':{'applied':True,'shutter_seconds':shutter,'temporal_samples':samples,
                           'method':'uniform shutter strata; evaluated native 3D at every time; linear radiance integration',
                           'frame_time':t,'samples':records},
            'aov':{'channels':AOV_CHANNELS,'space':'temporally averaged unwarped native camera'},
            'sampling':{'requested_spp':spp,'total_spatial_temporal_spp':sum(r['spp'] for r in records)},
            'timing':{'render_seconds_synchronized':sum(r['render_seconds'] for r in records),
                      'total_seconds':time.monotonic()-started}}
    if opts.get('denoise'):
        displayed, meta['denoise'] = denoise_linear(raw, total[:, :, 9:12], total[:, :, 4:7])
        paths['denoised_exr']=str(out / 'denoised.exr');mi.Bitmap(displayed).write(paths['denoised_exr'])
    Image.fromarray(display_transform(displayed, camera, int(source.get('seed',0)))).save(paths['png'])
    atomic_json(out / 'frame.json',meta)
    return meta


def export_video(source, project_dir, output_path=None, settings=None, cancel_path=None, progress=None):
    from .snapshot import prepare_snapshot
    from .renderer import render_snapshot
    project_dir=Path(project_dir).resolve()
    output=source.get('exports',{})
    opts={**{key:output.get('video_'+key,EXPORT_DEFAULTS['video_'+key]) for key in ['width','height','spp']},'denoise':True,
          'fps':output.get('fps',source.get('timeline',{}).get('fps',EXPORT_DEFAULTS['fps'])),
          'duration':output.get('duration',source.get('timeline',{}).get('duration',EXPORT_DEFAULTS['duration'])),'start':0,
          'keep_linear':False,'temporal_samples':4}
    opts.update({key:source.get('render',{})[key] for key in ('backend','device','integrator','max_depth','batch_spp','tile_size') if key in source.get('render',{})})
    opts.update(settings or {})
    fps=float(opts.pop('fps'));duration=float(opts.pop('duration'));start=float(opts.pop('start'))
    keep_linear=opts.pop('keep_linear');temporal_samples=int(opts.pop('temporal_samples'));count=round(duration*fps)
    shutter=float(opts.pop('shutter',source.get('camera',{}).get('shutter',0)))
    if fps<=0 or duration<=0 or count<1:raise ValueError('Video needs positive duration and FPS')
    if not math.isfinite(shutter) or shutter<0:raise ValueError('Shutter duration must be finite and nonnegative')
    if shutter and (temporal_samples<2 or int(opts['spp'])<temporal_samples):
        raise ValueError('Motion blur requires temporal_samples >= 2 and spp >= temporal_samples')
    if int(opts['width'])%2 or int(opts['height'])%2:raise ValueError('H.264 yuv420p dimensions must be even')
    root=Path(os.environ.get('IMAGINERY_ROOT',Path(__file__).resolve().parents[2]))
    bundled=root/'runtime/bin'/('ffmpeg.exe' if os.name=='nt' else 'ffmpeg')
    ffmpeg=os.environ.get('IMAGINERY_FFMPEG') or (str(bundled) if bundled.is_file() else shutil.which('ffmpeg'))
    if not ffmpeg:
        try:
            import imageio_ffmpeg
            ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:pass
    if not ffmpeg:raise RuntimeError('FFmpeg executable is missing')
    output_path=Path(output_path or project_dir/'exports'/'timeline.mp4').resolve();output_path.parent.mkdir(parents=True,exist_ok=True)
    frames=output_path.parent/(output_path.stem+'-frames');frames.mkdir(exist_ok=True);began=time.monotonic();records=[]
    report={'status':'rendering','source_revision':source['revision'],'source_hash':digest(source),'fps':fps,
            'duration_seconds':duration,'frame_count':count,'completed_frames':0,
            'dimensions':[opts['width'],opts['height']],'settings':opts,'output_path':str(output_path),'frames':records,
            'motion_blur':{'applied':bool(shutter),'shutter_seconds':shutter,
                           'temporal_samples':temporal_samples if shutter else 1,
                           'sampling':'native temporal strata, linear integration' if shutter else 'instantaneous evaluated source'}}
    atomic_json(frames/'sequence.json',report)
    for i in range(count):
        if cancel_path and Path(cancel_path).exists():report['status']='cancelled';break
        t=start+i/fps;out=frames/('render_'+str(i).zfill(6))
        try:
            if shutter:
                frame=_temporal_frame(source,project_dir,out,t,shutter,temporal_samples,opts,cancel_path)
                camera=frame.get('camera')
            else:
                compiled=prepare_snapshot(source,project_dir,time=t)
                frame=render_snapshot(compiled,project_dir,out,settings=dict(opts,seed=int(source.get('seed',0))+i),cancel_path=cancel_path)
                camera=compiled['camera']
        except Exception as exc:
            report['status']='cancelled' if cancel_path and Path(cancel_path).exists() else 'failed'
            report['error']=str(exc);atomic_json(frames/'sequence.json',report)
            if report['status']=='cancelled':break
            raise
        if frame.get('status')=='cancelled' or cancel_path and Path(cancel_path).exists():report['status']='cancelled';break
        target=frames/('frame_'+str(i).zfill(6)+'.png');shutil.copy2(frame['paths']['png'],target)
        records.append({'index':i,'time':t,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),
                        'metadata':str(out/'frame.json'),'camera':camera,'renderer':frame.get('renderer')})
        if not keep_linear:
            for key in ['linear_exr','aov_exr','denoised_exr']:
                p=frame.get('paths',{}).get(key)
                if p:Path(p).unlink(missing_ok=True)
        report['completed_frames']=i+1;report['elapsed_seconds']=time.monotonic()-began
        atomic_json(frames/'sequence.json',report)
        if progress:progress({'phase':'video','completed':i+1,'total':count,'time':t})
    if report['status']=='cancelled':atomic_json(frames/'sequence.json',report);return report
    command=[ffmpeg,'-hide_banner','-loglevel','error','-y','-framerate',str(fps),'-i',str(frames/'frame_%06d.png'),
             '-frames:v',str(count),'-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(output_path)]
    with (frames/'encoding.log').open('w') as log:
        process=subprocess.Popen(command,stdout=log,stderr=log);encoding_start=time.monotonic()
        while process.poll() is None:
            if cancel_path and Path(cancel_path).exists() or time.monotonic()-encoding_start>600:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait()
                report['status']='cancelled' if cancel_path and Path(cancel_path).exists() else 'failed'
                atomic_json(frames/'sequence.json',report);return report
            time.sleep(.05)
    if process.returncode:
        report['status']='failed';atomic_json(frames/'sequence.json',report)
        raise RuntimeError('FFmpeg failed: '+(frames/'encoding.log').read_text(encoding='utf-8')[-2000:])
    report.update(status='completed',elapsed_seconds=time.monotonic()-began,bytes=output_path.stat().st_size,
                  sha256=hashlib.sha256(output_path.read_bytes()).hexdigest())
    atomic_json(frames/'sequence.json',report);atomic_json(output_path.with_suffix('.json'),report)
    return report

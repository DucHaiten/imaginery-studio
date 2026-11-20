"""Native timeline export, exposure integration and R2 temporal reconstruction."""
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
                        seed=(int(opts.get('seed', source.get('seed', 0))) + j * 65537) & 0xffffffff)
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


def _implementation_basis():
    folder = Path(__file__).resolve().parent
    result = {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(folder.rglob('*'))
              if path.is_file() and path.suffix.lower() in ('.py', '.cpp', '.so', '.dll')}
    root = Path(os.environ.get('IMAGINERY_ROOT', folder.parents[1]))
    for name in ('runtime/PACKAGE_MANIFEST.json', 'runtime/native_dependencies.json',
                 'runtime/native/CURVE_PLUGIN.json', 'runtime/WINDOWS_BUILD.json'):
        path = root / name
        if path.is_file(): result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _asset_basis(source, project_dir):
    """Include mutable on-disk inputs in history and resume identities."""
    paths = set()
    def visit(value):
        if isinstance(value, dict):
            for child in value.values(): visit(child)
        elif isinstance(value, (tuple, list)):
            for child in value: visit(child)
        elif isinstance(value, str) and '://' not in value:
            if Path(value).suffix.lower() in {'.ply', '.obj', '.png', '.jpg', '.jpeg', '.exr', '.hdr',
                                            '.glb', '.gltf', '.bin', '.curves', '.hair', '.serialized',
                                            '.tif', '.tiff', '.bmp', '.tga', '.webp', '.vdb'}:
                paths.add(value)
    # Timeline keys may select different mesh/curve files within one film.
    for key in ('entities', 'materials', 'environment', 'assets', 'timeline'): visit(source.get(key))
    result = []
    for value in sorted(paths):
        path = Path(value)
        if not path.is_absolute(): path = Path(project_dir) / path
        if path.is_file():
            stat = path.stat()
            with path.open('rb') as stream:
                sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
            result.append([str(path.resolve()), stat.st_size, sha256])
        else:
            result.append([str(path.resolve()), None, None])
    return result


def _history_key(snapshot, asset_basis, reconstruction_settings):
    camera = snapshot.get('camera', {})
    return digest({'source_id': snapshot.get('id'), 'revision': snapshot.get('revision'),
                   'materials': snapshot.get('materials'), 'lights': snapshot.get('lights'),
                   'environment': snapshot.get('environment'), 'assets': asset_basis,
                   'optics': {key: camera.get(key) for key in ('fov', 'aperture_radius', 'focus_distance', 'near_clip', 'far_clip')},
                   'settings': reconstruction_settings})


def _resolve_history_key(snapshot, asset_basis, reconstruction_settings):
    """Display history resets for exposure changes as well as scene edits."""
    return digest({'scene': _history_key(snapshot, asset_basis, reconstruction_settings),
                   'exposure_ev': float(snapshot.get('camera', {}).get('exposure', 0))})


def _linear_frame(frame):
    import numpy as np
    import mitsuba as mi
    from .renderer import AOV_CHANNELS
    raw = np.array(mi.Bitmap(frame['paths']['linear_exr']), dtype=np.float32, copy=True)
    bitmap = mi.Bitmap(frame['paths']['aov_exr'])
    values = np.asarray(bitmap, dtype=np.float32)
    names = [bitmap.struct_()[i].name for i in range(len(bitmap.struct_()))]
    ordered = np.stack([values[:, :, names.index(name)] for name in AOV_CHANNELS], axis=2)
    return raw, ordered


def _camera_cut(previous, current):
    """Reset abrupt view changes; ordinary continuous camera motion keeps history."""
    if previous is None: return False
    import numpy as np
    a, b = previous.get('camera', {}), current.get('camera', {})
    pa, pb = np.asarray(a['position']), np.asarray(b['position'])
    da, db = np.asarray(a['target']) - pa, np.asarray(b['target']) - pb
    lengths = float(np.linalg.norm(da)), float(np.linalg.norm(db))
    agreement = float(np.dot(da, db) / max(lengths[0] * lengths[1], 1e-12))
    return agreement < .85 or np.linalg.norm(pb - pa) > max(.25, min(lengths) * .25)


def export_video(source, project_dir, output_path=None, settings=None, cancel_path=None, progress=None):
    from .snapshot import prepare_snapshot
    from .renderer import render_snapshot
    project_dir=Path(project_dir).resolve()
    output=source.get('exports',{})
    opts={**{key:output.get('video_'+key,EXPORT_DEFAULTS['video_'+key]) for key in ['width','height','spp']},'denoise':True,
          'fps':output.get('fps',source.get('timeline',{}).get('fps',EXPORT_DEFAULTS['fps'])),
          'duration':output.get('duration',source.get('timeline',{}).get('duration',EXPORT_DEFAULTS['duration'])),'start':0,
          'keep_linear':False,'temporal_samples':output.get('video_temporal_samples',4),
          'reconstruction':output.get('video_reconstruction','r2'),
          'warmup_frames':output.get('video_warmup_frames',4)}
    opts.update({key:source.get('render',{})[key] for key in ('backend','device','integrator','max_depth','batch_spp','tile_size') if key in source.get('render',{})})
    supplied = settings or {}
    opts.update(supplied)
    # Existing callers requesting an explicitly raw export retain that meaning.
    if supplied.get('denoise') is False and 'reconstruction' not in supplied:
        opts['reconstruction'] = 'off'
    reconstruction = str(opts.pop('reconstruction')).lower()
    if reconstruction not in ('r2','oidn','off'):
        raise ValueError('Video reconstruction must be r2, oidn or off')
    r2_settings = copy.deepcopy(opts.pop('r2', {}))
    resolve_settings = copy.deepcopy(opts.pop('r2_resolve', {}))
    # Real film comparisons found that a partially blended a-trous result left
    # glossy/defocused fireflies behind. Accumulate native radiance using R2,
    # then resolve it once with the existing trained spatial denoiser. The
    # optional a-trous passes remain available, but are not stacked by default.
    if reconstruction == 'r2': r2_settings.setdefault('spatial_iterations', 0)
    warmup_frames = int(opts.pop('warmup_frames')) if reconstruction == 'r2' else 0
    if not 0 <= warmup_frames <= 32: raise ValueError('warmup_frames must be between 0 and 32')
    resume = bool(opts.pop('resume', False))
    keep_comparison = bool(opts.pop('keep_comparison', False))
    comparison_frames = set(int(i) for i in opts.pop('comparison_frames', []))
    retain_frames = set(int(i) for i in opts.pop('retain_frames', []))
    checkpoint = bool(opts.pop('checkpoint', True))
    encoder_crf = int(opts.pop('encoder_crf', 16))
    if not 0 <= encoder_crf <= 51: raise ValueError('encoder_crf must be between 0 and 51')
    fps=float(opts.pop('fps'));duration=float(opts.pop('duration'));start=float(opts.pop('start'))
    keep_linear=opts.pop('keep_linear');temporal_samples=int(opts.pop('temporal_samples'));count=round(duration*fps)
    shutter=float(opts.pop('shutter',source.get('camera',{}).get('shutter',0)))
    if not all(math.isfinite(v) for v in (fps,duration,start)) or fps<=0 or duration<=0 or count<1:raise ValueError('Video needs finite positive duration and FPS')
    if not math.isfinite(shutter) or shutter<0:raise ValueError('Shutter duration must be finite and nonnegative')
    if shutter and (temporal_samples<2 or int(opts['spp'])<temporal_samples):
        raise ValueError('Motion blur requires temporal_samples >= 2 and spp >= temporal_samples')
    if int(opts['width'])%2 or int(opts['height'])%2:raise ValueError('H.264 yuv420p dimensions must be even')
    opts['denoise'] = reconstruction == 'oidn'
    if reconstruction == 'r2': opts['aov'] = True
    r2_settings['shutter_fraction'] = shutter * fps
    resolve_settings['shutter_fraction'] = shutter * fps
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
    assets = _asset_basis(source, project_dir)
    implementation = _implementation_basis()
    identity = digest({'source':digest(source),'assets':assets,'settings':opts,'reconstruction':reconstruction,
                       'r2':r2_settings,'r2_resolve':resolve_settings,'fps':fps,'duration':duration,'start':start,'shutter':shutter,
                       'temporal_samples':temporal_samples,'warmup_frames':warmup_frames,'implementation':implementation})
    report={'status':'rendering','source_revision':source['revision'],'source_hash':digest(source),'fps':fps,
            'duration_seconds':duration,'frame_count':count,'completed_frames':0,
            'dimensions':[opts['width'],opts['height']],'settings':opts,'output_path':str(output_path),'frames':records,
            'render_identity':identity,'implementation':implementation,'source_start_seconds':start,
            'reconstruction':{'mode':reconstruction,'settings':r2_settings if reconstruction=='r2' else {},
                              'final_resolve':resolve_settings if reconstruction=='r2' else None,
                              'warmup_frames':warmup_frames,'warmup_completed':0,
                              'native_resolution':True,'upscale':False},
            'motion_blur':{'applied':bool(shutter),'shutter_seconds':shutter,
                           'temporal_samples':temporal_samples if shutter else 1,
                           'sampling':'native temporal strata, linear integration' if shutter else 'instantaneous evaluated source'}}
    first = 0
    temporal = None
    resolve = None
    previous_snapshot = None
    if reconstruction == 'r2':
        from .temporal import TemporalReconstructor, TemporalResolve
        temporal = TemporalReconstructor(r2_settings)
        resolve = TemporalResolve(resolve_settings)
    if resume and (frames/'sequence.json').is_file():
        previous_report = json.loads((frames/'sequence.json').read_text(encoding='utf-8'))
        if previous_report.get('render_identity') != identity:
            raise ValueError('Cannot resume: source, assets, settings or implementation changed')
        records = previous_report.get('frames', [])
        first = len(records)
        if first != previous_report.get('completed_frames') or first > count:
            raise ValueError('Cannot resume an inconsistent frame record')
        for i, record in enumerate(records):
            path = frames/('frame_'+str(i).zfill(6)+'.png')
            if record['index'] != i or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
                raise ValueError('Cannot resume: completed source frame is missing or changed')
        if first and temporal is not None:
            saved = previous_report.get('temporal_checkpoint', {})
            path = frames/saved.get('path', 'missing-state.npz')
            if saved.get('frame_index') != first-1 or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != saved.get('sha256'):
                raise ValueError('Cannot resume without the matching temporal checkpoint')
            temporal.load_state(path)
            saved_resolve = previous_report.get('resolve_checkpoint', {})
            resolve_path = frames/saved_resolve.get('path', 'missing-resolve-state.npz')
            if (saved_resolve.get('frame_index') != first-1 or not resolve_path.is_file()
                    or hashlib.sha256(resolve_path.read_bytes()).hexdigest() != saved_resolve.get('sha256')):
                raise ValueError('Cannot resume without the matching final resolve checkpoint')
            resolve.load_state(resolve_path)
            previous_snapshot = prepare_snapshot(source,project_dir,time=start+(first-1)/fps)
        report = previous_report
        report['status'] = 'rendering'
        report.pop('error', None)
        report['resume_count'] = report.get('resume_count',0)+1
    report['frames'] = records
    report['completed_frames'] = first
    atomic_json(frames/'sequence.json',report)

    def stopped():
        return cancel_path and Path(cancel_path).exists()

    def render_frame(index, t, out):
        nonlocal previous_snapshot
        seed = (int(source.get('seed',0)) + index*104729) & 0xffffffff
        native = dict(opts, seed=seed)
        compiled = prepare_snapshot(source,project_dir,time=t)
        if shutter:
            frame=_temporal_frame(source,project_dir,out,t,shutter,temporal_samples,native,cancel_path)
        else:
            frame=render_snapshot(compiled,project_dir,out,settings=native,cancel_path=cancel_path)
        if frame.get('status')=='cancelled' or stopped(): return frame
        if temporal is not None:
            import numpy as np
            import mitsuba as mi
            from PIL import Image
            from .renderer import display_transform, display_transform_float, display_finish_float, denoise_linear
            from .motion_guides import capture_guides
            raw, aov = _linear_frame(frame)
            guide_start=time.monotonic()
            guides=capture_guides(compiled,previous_snapshot,project_dir,int(opts['width']),int(opts['height']),settings=native)
            guides['spatial_albedo']=aov[:,:,9:12]
            guide_meta=guides.pop('_meta',{})
            beauty_backend=frame.get('renderer',{}).get('backend')
            if beauty_backend=='mitsuba': guides['spatial_normal']=aov[:,:,4:7]
            guide_meta['beauty_normal_mismatch_guard']={
                'applied':beauty_backend=='mitsuba','beauty_backend':beauty_backend,
                'primary_normal_source':'Mitsuba native BSDF sh_normal AOV',
                'reason':('matching native AOV contract' if beauty_backend=='mitsuba' else
                          'No established conversion from backend shading-normal AOV to Mitsuba BSDF frame; geometric normal and other guards remain active')}
            if _camera_cut(previous_snapshot,compiled):
                temporal.reset('camera_cut')
                resolve.reset('camera_cut')
            filtered, temporal_meta=temporal.process(raw,guides,history_key=_history_key(compiled,assets,r2_settings),frame_index=index+warmup_frames)
            filtered, resolver_meta=denoise_linear(filtered,aov[:,:,9:12],aov[:,:,4:7],prefilter_aux=True)
            resolver_meta.update(input='R2 accumulated native linear radiance',
                                 history_feedback=False,
                                 rationale='Spatial denoise with prefiltered native auxiliary images; independent final R2TAA resolves frame-local residual variation')
            if filtered.shape != raw.shape or not np.isfinite(filtered).all():
                raise RuntimeError('R2 produced invalid output; raw radiance is retained')
            paths=frame['paths']
            paths['reconstructed_exr']=str(out/'reconstructed.exr')
            mi.Bitmap(np.ascontiguousarray(filtered,dtype=np.float32)).write(paths['reconstructed_exr'])
            displayed = display_transform_float(filtered,compiled['camera'],int(source.get('seed',0)),unwarped=True)
            resolved, resolve_meta = resolve.process(displayed, guides,
                history_key=_resolve_history_key(compiled,assets,{'raw':r2_settings,'resolve':resolve_settings}),
                frame_index=index+warmup_frames)
            finished = display_finish_float(resolved,compiled['camera'],int(source.get('seed',0)))
            Image.fromarray(np.uint8(np.rint(finished*255))).save(paths['png'])
            if keep_comparison or index in retain_frames or index in comparison_frames:
                paths['pre_resolve_png']=str(out/'pre_resolve.png')
                before_resolve = display_finish_float(displayed,compiled['camera'],int(source.get('seed',0)))
                Image.fromarray(np.uint8(np.rint(before_resolve*255))).save(paths['pre_resolve_png'])
                paths['raw_png']=str(out/'raw.png')
                paths['oidn_png']=str(out/'oidn.png')
                Image.fromarray(display_transform(raw,compiled['camera'],int(source.get('seed',0)))).save(paths['raw_png'])
                control, control_meta=denoise_linear(raw,aov[:,:,9:12],aov[:,:,4:7])
                Image.fromarray(display_transform(control,compiled['camera'],int(source.get('seed',0)))).save(paths['oidn_png'])
                frame['comparison_denoise']=control_meta
            if index in retain_frames:
                paths['motion_guides']=str(out/'motion-guides.npz')
                np.savez_compressed(paths['motion_guides'],**{k:v for k,v in guides.items() if isinstance(v,np.ndarray)})
            frame['reconstruction']={'mode':'r2','result':temporal_meta,'guides':guide_meta,
                                     'spatial_resolver':resolver_meta,
                                     'final_resolve':resolve_meta,
                                     'seconds':time.monotonic()-guide_start,
                                     'implementation':implementation,'input':'native linear radiance before display transform',
                                     'native_resolution':True,'frame_index':index,'history_step':index+warmup_frames}
            frame['camera']=compiled['camera']
            frame['frame_time']=t
            atomic_json(out/'frame.json',frame)
            previous_snapshot=compiled
        return frame

    def discard_intermediates(frame, index):
        if keep_linear or index in retain_frames:return
        for key in ('linear_exr','aov_exr','denoised_exr','reconstructed_exr'):
            value=frame.get('paths',{}).get(key)
            if value:Path(value).unlink(missing_ok=True)

    try:
        if first == 0 and temporal is not None:
            # Warm-up is repeated real sampling of the first source state, not
            # fabricated earlier animation. It contributes no encoded frames.
            for j in range(warmup_frames):
                if stopped():report['status']='cancelled';break
                index=j-warmup_frames
                frame=render_frame(index,start,frames/('warmup_'+str(j).zfill(3)))
                if frame.get('status')=='cancelled' or stopped():report['status']='cancelled';break
                discard_intermediates(frame,index)
                report['reconstruction']['warmup_completed']=j+1
                atomic_json(frames/'sequence.json',report)
                if progress:progress({'phase':'video_warmup','completed':j+1,'total':warmup_frames,'time':start})
        for i in range(first,count):
            if report['status']=='cancelled' or stopped():report['status']='cancelled';break
            t=start+i/fps;out=frames/('render_'+str(i).zfill(6))
            frame=render_frame(i,t,out)
            if frame.get('status')=='cancelled' or stopped():report['status']='cancelled';break
            target=frames/('frame_'+str(i).zfill(6)+'.png');shutil.copy2(frame['paths']['png'],target)
            records.append({'index':i,'time':t,'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),
                            'metadata':str(out/'frame.json'),'camera':frame.get('camera'),
                            'renderer':frame.get('renderer'),'reconstruction':frame.get('reconstruction')})
            if temporal is not None and checkpoint:
                # Alternating slots preserve the last committed checkpoint if
                # interrupted after a new state is written but before its report.
                state=frames/('temporal-state-'+str(i%2)+'.npz')
                temporal.save_state(state)
                resolve_state=frames/('resolve-state-'+str(i%2)+'.npz')
                resolve.save_state(resolve_state)
                # Publish both receipts together only after both states exist.
                report.update(temporal_checkpoint={'path':state.name,'frame_index':i,
                    'sha256':hashlib.sha256(state.read_bytes()).hexdigest()},
                    resolve_checkpoint={'path':resolve_state.name,'frame_index':i,
                    'sha256':hashlib.sha256(resolve_state.read_bytes()).hexdigest()})
            discard_intermediates(frame,i)
            report['completed_frames']=i+1;report['elapsed_seconds']=time.monotonic()-began
            atomic_json(frames/'sequence.json',report)
            if progress:progress({'phase':'video','completed':i+1,'total':count,'time':t})
    except Exception as exc:
        report['status']='cancelled' if stopped() else 'failed'
        report['error']=str(exc)
        # Commit only records whose matching numerical checkpoint was saved.
        if temporal is not None and checkpoint:
            committed=report.get('temporal_checkpoint',{}).get('frame_index',-1)+1
            del records[committed:]
            report['completed_frames']=len(records)
        atomic_json(frames/'sequence.json',report)
        if report['status']!='cancelled':raise
    if report['status']=='cancelled':atomic_json(frames/'sequence.json',report);return report
    command=[ffmpeg,'-hide_banner','-loglevel','error','-y','-framerate',str(fps),'-i',str(frames/'frame_%06d.png'),
             '-frames:v',str(count),'-c:v','libx264','-preset','slow','-crf',str(encoder_crf),'-pix_fmt','yuv420p','-movflags','+faststart',str(output_path)]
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

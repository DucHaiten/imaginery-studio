import hashlib,json,subprocess,sys
from pathlib import Path
import numpy as np
from PIL import Image
from imaginery.store import empty_project,digest
from imaginery.video import export_video


def assert_decoded_video_matches_pngs(video,frames):
    sources=[np.asarray(Image.open(path).convert('RGB'),dtype=np.int16) for path in sorted(frames.glob('frame_*.png'))]
    assert sources
    height,width=sources[0].shape[:2]
    decoders=[Path(__file__).resolve().parents[1]/('runtime/bin/ffmpeg.exe' if sys.platform=='win32' else 'runtime/bin/ffmpeg')]
    if Path('/usr/bin/ffmpeg').is_file():decoders.append(Path('/usr/bin/ffmpeg'))
    checks=[]
    for decoder in decoders:
        command=[str(decoder),'-hide_banner','-loglevel','error','-i',str(video),'-pix_fmt','rgb24','-f','rawvideo','pipe:1']
        result=subprocess.run(command,capture_output=True,timeout=30)
        assert result.returncode==0,result.stderr.decode(errors='replace')
        assert len(result.stdout)==len(sources)*height*width*3
        decoded=np.frombuffer(result.stdout,dtype=np.uint8).reshape(len(sources),height,width,3).astype(np.int16)
        errors=[float(np.mean(np.abs(actual-source))) for actual,source in zip(decoded,sources)]
        assert max(errors)<=16,{'decoder':str(decoder),'frame_mae_255':errors}
        checks.append({'decoder':str(decoder),'decoder_sha256':hashlib.sha256(decoder.read_bytes()).hexdigest(),'frame_mae_255':errors})
    video.with_name(video.stem+'-decode-verification.json').write_text(json.dumps({'status':'passed','scope':'Every decoded RGB frame compared with original PNG; gross color mismatch regression','dimensions':[width,height],'frames':len(sources),'decoders':checks},indent=2))


def test_video_export_defaults_persisted_preset_and_explicit_override(tmp_path):
    source=empty_project('Video output settings')
    assert [source['exports'][key] for key in ['video_width','video_height','video_spp']]==[3840,2160,256]
    for key in ['video_width','video_height','video_spp']:source['exports'].pop(key)
    source['render'].update(width=80,height=48,spp=2)
    cancel=tmp_path/'cancel.request';cancel.touch();before=digest(source)
    # Cancel before the first frame evaluates the real export configuration
    # without issuing an expensive 4K render during this regression check.
    defaults=export_video(source,tmp_path,tmp_path/'legacy-defaults.mp4',cancel_path=cancel)
    assert defaults['status']=='cancelled' and defaults['dimensions']==[3840,2160]
    assert defaults['settings']['spp']==256 and digest(source)==before
    assert not list((tmp_path/'legacy-defaults-frames').glob('render_*'))
    source['exports'].update(video_width=320,video_height=180,video_spp=32,fps=24,duration=2)
    saved=export_video(source,tmp_path,tmp_path/'saved-preset.mp4',cancel_path=cancel)
    assert saved['dimensions']==[320,180] and saved['settings']['spp']==32 and saved['frame_count']==48
    explicit=export_video(source,tmp_path,tmp_path/'explicit-preset.mp4',{'width':96,'height':64,'spp':2,'fps':2,'duration':1},cancel_path=cancel)
    assert explicit['dimensions']==[96,64] and explicit['settings']['spp']==2 and explicit['frame_count']==2


def test_actual_motion_integrates_native_linear_radiance(tmp_path):
    source=empty_project('Temporal integration')
    source['camera'].update(position=[0,-4,1],target=[0,0,.5],profile='neutral',aperture_radius=0,shutter=.5)
    source['entities']=[{'id':'moving','name':'Moving ball','kind':'sphere','position':[0,0,.5],
      'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{'radius':.25},'geometry':{},'visible':True}]
    source['timeline']['tracks']=[{'target':'moving','property':'position','keyframes':[
        {'time':0,'value':[-1,0,.5]},{'time':1,'value':[1,0,.5]}]}]
    result=export_video(source,tmp_path,tmp_path/'motion.mp4',{'width':96,'height':64,'spp':8,'fps':1,'duration':1,'start':.5,'temporal_samples':2,'denoise':False,'keep_linear':True})
    assert result['status']=='completed' and result['completed_frames']==1 and result['motion_blur']['applied']
    frame=json.loads((tmp_path/'motion-frames/render_000000/frame.json').read_text())
    strata=frame['motion_blur']['samples']
    assert [r['time'] for r in strata]==[.375,.625]
    assert strata[0]['snapshot_sha256']!=strata[1]['snapshot_sha256']
    assert frame['sampling']['total_spatial_temporal_spp']==8
    import mitsuba as mi
    image=np.asarray(mi.Bitmap(frame['paths']['linear_exr']))
    assert image.shape==(64,96,3) and np.isfinite(image).all()
    assert Path(result['output_path']).stat().st_size>1000
    # Compare against the same mid-frame, instantaneous native rendering.
    source['camera']['shutter']=0
    instant=export_video(source,tmp_path,tmp_path/'instant.mp4',{'width':96,'height':64,'spp':8,'fps':1,'duration':1,'start':.5,'denoise':False,'keep_linear':True})
    other=np.asarray(mi.Bitmap(str(tmp_path/'instant-frames/render_000000/linear.exr')))
    assert np.mean(np.abs(image-other))>.001
    assert_decoded_video_matches_pngs(tmp_path/'motion.mp4',tmp_path/'motion-frames')
    assert_decoded_video_matches_pngs(tmp_path/'instant.mp4',tmp_path/'instant-frames')

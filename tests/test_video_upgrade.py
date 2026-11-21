"""Native sequence, actual FFmpeg and controlled encoder-failure regressions."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from imaginery.store import empty_project
from imaginery.video import export_video
from imaginery.provenance import verify_retained


def scene():
    source=empty_project('Video upgrade native smoke')
    source['render'].update(backend='mitsuba',device='cpu',max_depth=4)
    source['camera'].update(aperture_radius=0,shutter=0,position=[2,-3,1.5],target=[0,0,.5])
    source['entities']=[{'id':'ball','name':'Ball','kind':'sphere','material':'default','position':[0,0,.5],
                         'rotation':[0,0,0],'scale':[1,1,1],'visible':True,'params':{'radius':.5},'geometry':{}}]
    return source


def settings(**extra):
    return {'width':32,'height':24,'spp':2,'fps':2,'duration':1,'reconstruction':'off','warmup_frames':0,**extra}


def test_native_video_has_actual_full_decode_receipt(tmp_path):
    result=export_video(scene(),tmp_path,tmp_path/'film.mp4',settings())
    assert result['status']=='completed',result
    receipt=result['media_validation']
    assert receipt['status']=='passed' and receipt['decoded_frames']==2
    assert receipt['dimensions']==[32,24] and receipt['duration_seconds']==1
    assert len(receipt['frames'])==2 and all(r['mean_absolute_error_8bit']<=16 for r in receipt['frames'])
    assert hashlib.sha256(Path(result['output_path']).read_bytes()).hexdigest()==result['sha256']


def test_native_shutter_strata_retain_every_compiled_input(tmp_path):
    source=scene();source['camera']['shutter']=.5
    source['timeline']['tracks']=[{'target':'ball','property':'position','keyframes':[
        {'time':0,'value':[-.5,0,.5]},{'time':1,'value':[.5,0,.5]}]}]
    result=export_video(source,tmp_path,tmp_path/'shutter.mp4',settings(fps=1,start=.5,spp=4,temporal_samples=2))
    assert result['status']=='completed' and result['media_validation']['decoded_frames']==1,result
    metadata=json.loads(Path(result['frames'][0]['metadata']).read_text())
    strata=metadata['motion_blur']['samples']
    assert [sample['time'] for sample in strata]==[.375,.625]
    assert strata[0]['snapshot_sha256']!=strata[1]['snapshot_sha256']
    for sample in strata:verify_retained(sample['retained_compiled_manifest'])


def test_first_video_frame_supports_native_shutter_preroll(tmp_path):
    source=scene();source['camera']['shutter']=.1
    result=export_video(source,tmp_path,tmp_path/'first-frame.mp4',settings(fps=1,spp=4,temporal_samples=2))
    assert result['status']=='completed' and result['media_validation']['decoded_frames']==1,result
    metadata=json.loads(Path(result['frames'][0]['metadata']).read_text())
    assert [sample['time'] for sample in metadata['motion_blur']['samples']]==[-.025,.025]


def test_default_retry_preserves_completed_native_frame_and_resumes(tmp_path):
    cancel=tmp_path/'cancel';source=scene();output=tmp_path/'resume.mp4'
    def stop(event):
        if event.get('phase')=='video' and event['completed']==1:cancel.touch()
    first=export_video(source,tmp_path,output,settings(),cancel,stop)
    assert first['status']=='cancelled' and first['completed_frames']==1
    kept=copy.deepcopy(first['frames'][0])
    retry_cancelled=export_video(source,tmp_path,output,settings(),cancel)
    assert retry_cancelled['completed_frames']==1 and retry_cancelled['frames'][0]==kept
    cancel.unlink()
    final=export_video(source,tmp_path,output,settings())
    assert final['status']=='completed' and final['completed_frames']==2
    assert final['frames'][0]==kept and final['resume_count']>=1


def test_r2_checkpoint_survives_cancelled_retry_and_resumes_native_state(tmp_path):
    source=scene();cancel=tmp_path/'r2-cancel';output=tmp_path/'r2.mp4'
    source['timeline']['tracks']=[{'target':'ball','property':'position','keyframes':[
        {'time':0,'value':[0,0,.5]},{'time':1,'value':[.3,0,.5]}]}]
    options=settings(reconstruction='r2',warmup_frames=0)
    def stop(event):
        if event.get('phase')=='video' and event['completed']==1:cancel.touch()
    first=export_video(source,tmp_path,output,options,cancel,stop)
    assert first['status']=='cancelled' and first['completed_frames']==1
    checkpoint=copy.deepcopy(first['temporal_checkpoint'])
    checkpoint_path=tmp_path/'r2-frames'/checkpoint['path'];saved=checkpoint_path.read_bytes()
    retry=export_video(source,tmp_path,output,options,cancel)
    assert retry['completed_frames']==1 and retry['temporal_checkpoint']==checkpoint
    assert checkpoint_path.read_bytes()==saved
    cancel.unlink()
    final=export_video(source,tmp_path,output,options)
    assert final['status']=='completed' and final['completed_frames']==2
    assert final['temporal_checkpoint']['frame_index']==1
    assert final['media_validation']['decoded_frames']==2


def test_existing_sequence_identity_conflict_does_not_overwrite_progress(tmp_path):
    cancel=tmp_path/'cancel';cancel.touch();source=scene();output=tmp_path/'identity.mp4'
    export_video(source,tmp_path,output,settings(),cancel)
    path=tmp_path/'identity-frames'/'sequence.json';before=path.read_bytes()
    changed=copy.deepcopy(source);changed['revision']+=1
    import pytest
    with pytest.raises(ValueError,match='Cannot resume'):
        export_video(changed,tmp_path,output,settings(),cancel)
    assert path.read_bytes()==before
    result=export_video(changed,tmp_path,output,settings(restart=True),cancel)
    assert result['status']=='cancelled'
    assert len(list(tmp_path.glob('identity-frames-previous-*')))==1


def test_zero_exit_bad_encoder_cannot_publish_over_existing_video(tmp_path,monkeypatch):
    output=tmp_path/'protected.mp4';source=scene()
    good=export_video(source,tmp_path,output,settings());assert good['status']=='completed',good
    old=output.read_bytes();actual_popen=subprocess.Popen
    def fake_encoder(command,*args,**kwargs):
        if isinstance(command,list) and '-c:v' in command and 'libx264' in command:
            command=[sys.executable,'-c',"from pathlib import Path;import sys;Path(sys.argv[1]).write_bytes(b'not an mp4 despite zero exit')",command[-1]]
        return actual_popen(command,*args,**kwargs)
    monkeypatch.setattr(subprocess,'Popen',fake_encoder)
    result=export_video(source,tmp_path,output,settings())
    assert result['status']=='validation_failed' and 'decode' in result['error'].lower()
    assert output.read_bytes()==old
    assert Path(result['candidate_path']).is_file()


def test_cancel_stops_a_blocked_decoder_and_keeps_existing_publication(tmp_path,monkeypatch):
    output=tmp_path/'cancel-decode.mp4';source=scene();cancel=tmp_path/'cancel'
    good=export_video(source,tmp_path,output,settings());assert good['status']=='completed',good
    old=output.read_bytes();actual_popen=subprocess.Popen;decoders=[]
    def blocked_decoder(command,*args,**kwargs):
        if isinstance(command,list) and 'framemd5' in command:
            command=[sys.executable,'-c','import time;time.sleep(30)']
            process=actual_popen(command,*args,**kwargs);decoders.append(process)
            timer=threading.Timer(.15,cancel.touch);timer.daemon=True;timer.start()
            return process
        return actual_popen(command,*args,**kwargs)
    monkeypatch.setattr(subprocess,'Popen',blocked_decoder)
    started=time.monotonic();result=export_video(source,tmp_path,output,settings(),cancel)
    assert result['status']=='cancelled' and time.monotonic()-started<5
    assert decoders and all(p.poll() is not None for p in decoders)
    assert output.read_bytes()==old

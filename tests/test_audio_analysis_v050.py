import json
from pathlib import Path
import numpy as np
import pytest
from imaginery.store import ProjectStore
from imaginery.service import StudioService

@pytest.fixture
def studio(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'audio'))
    yield service
    service.manager.close()

def test_features_measure_known_pcm_clock_without_inference(studio,tmp_path):
    import soundfile as sf
    rate=16000;pcm=np.zeros(rate*8,np.float32)
    for start in range(rate//2,len(pcm)-rate//2,rate//2):pcm[start:start+160]=np.hanning(160)
    path=tmp_path/'clicks.wav';sf.write(path,pcm,rate,subtype='FLOAT')
    measured=studio.call('media.features',{'path':str(path),'minimum_bpm':100,'maximum_bpm':140})
    assert abs(measured['tempo_bpm']-120)<1 and not measured['model_loaded']
    assert measured['sample_count']==len(pcm) and len(measured['onset_samples'])>=13

def test_real_asr_and_transcript_alignment_keep_distinct_acoustic_evidence(studio):
    text='Xin chào. Đây là bản thử âm thanh của studio.'
    speech=studio.call('media.speech',{'text':text})
    recognized=studio.call('media.transcribe',{'path':speech['path'],'language':'vi'})
    aligned=studio.call('media.forced_align',{'path':speech['path'],'text':text,'language':'vi'})
    assert recognized['task']=='automatic_speech_recognition' and recognized['text'] and recognized['segments']
    assert aligned['task']=='transcript_conditioned_alignment' and aligned['text']==text
    assert aligned['words'] and aligned['monotonic'] and aligned['mean_token_probability']>.1
    assert aligned['audio_sha256']==recognized['audio_sha256']==speech['sha256']
    assert all(0<=w['start_sample']<=w['end_sample']<=round(aligned['duration_seconds']*16000) for w in aligned['words'])
    with pytest.raises(ValueError,match='differs'):
        studio.call('media.forced_align',{'path':speech['path'],'text':text,'segments':[{'start_seconds':0,'end_seconds':1,'text':'different transcript'}]})

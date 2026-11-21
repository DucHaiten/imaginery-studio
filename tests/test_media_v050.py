import json
from pathlib import Path
import numpy as np
import pytest
from PIL import Image
from imaginery.service import StudioService
from imaginery.store import ProjectStore

@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'media-project'))
    yield s
    s.manager.close()

def test_editable_vector_atlas_pixels_alpha_anchor_clock(studio):
    first=studio.call('media.vector',{'width':40,'height':30,'shapes':[{'type':'rect','x':5,'y':5,'width':20,'height':10,'fill':'#e12454'}]})
    second=studio.call('media.vector',{'width':20,'height':20,'shapes':[{'type':'circle','cx':10,'cy':10,'r':8,'fill':'#20bb40'}]})
    atlas=studio.call('media.atlas',{'width':80,'frames':[{'path':first['preview'],'anchor':[10,15],'duration':.2},{'path':second['preview'],'anchor':[9,11],'duration':.3}]})
    packed=Image.open(atlas['path'])
    for source,row in zip([first,second],atlas['frames']):
        x,y,w,h=row['rect'];assert np.array_equal(np.array(packed.crop((x,y,x+w,y+h))),np.array(Image.open(source['preview']).convert('RGBA')))
    assert atlas['duration_seconds']==.5 and atlas['frames'][1]['start_seconds']==.2
    assert atlas['frames'][0]['anchor']==[10,15]

def test_particles_checkpoint_and_seek_are_identical(studio):
    args={'count':79,'seed':52,'fps':120,'seconds':1,'velocity':[1,0,2]}
    one=studio.call('media.particles',args)
    short=studio.call('media.particles',{**args,'seconds':.4})
    continued=studio.call('media.particles',{**args,'checkpoint':short['path']})
    assert one['state_hash']==continued['state_hash']
    assert one['collisions']>0 and one['collisions']==continued['collisions']

@pytest.mark.parametrize('changed',[{'gravity':[0,0,9.81]},{'drag':.4},{'restitution':.1},{'ground_z':.3}])
def test_particle_checkpoint_rejects_changed_dynamics(studio,changed):
    args={'count':31,'seed':9,'fps':60,'seconds':.2}
    partial=studio.call('media.particles',args)
    with pytest.raises(ValueError,match='dynamics'):
        studio.call('media.particles',{**args,**changed,'seconds':.5,'checkpoint':partial['path']})

def test_particle_checkpoint_binds_bytes_and_supports_explicit_relocated_input(studio,tmp_path):
    args={'count':31,'seed':9,'fps':60,'seconds':.2}
    partial=studio.call('media.particles',args)
    path=Path(partial['path']);original=path.read_bytes();path.write_bytes(original+b'changed')
    with pytest.raises(ValueError,match='checkpoint bytes'):
        studio.call('media.particles',{**args,'seconds':.5,'checkpoint':str(path)})
    path.write_bytes(original)
    moved=tmp_path/'copied-checkpoint.npz';moved.write_bytes(original)
    continued=studio.call('media.particles',{**args,'seconds':.5,'checkpoint':str(moved),'checkpoint_sha256':partial['sha256']})
    direct=studio.call('media.particles',{**args,'seconds':.5})
    assert continued['state_hash']==direct['state_hash'] and continued['collisions']==direct['collisions']

def test_pcm_mixing_uses_sample_clock_and_retains_dynamic_range(studio,tmp_path):
    import soundfile as sf
    rate=16000;pcm=np.sin(2*np.pi*440*np.arange(rate)/rate)*.25;input=tmp_path/'input.wav';sf.write(input,pcm,rate,subtype='FLOAT')
    result=studio.call('media.audio',{'sample_rate':rate,'channels':1,'tracks':[{'path':str(input)},{'path':str(input),'start_seconds':.5}]})
    actual,sr=sf.read(result['path']);assert sr==rate and len(actual)==24000
    assert result['max_decode_error']<1e-7 and result['peak']>.49
    expected=np.zeros(24000);expected[:16000]+=pcm;expected[8000:]+=pcm;assert np.max(abs(actual-expected))<1e-7
    aligned=studio.call('media.align',{'path':result['path']});assert aligned['speech_intervals'] and aligned['sample_count']==24000

def test_actual_neural_speech_alignment_and_tamper_binding(studio,tmp_path):
    result=studio.call('media.speech',{'text':'Xin chào. Đây là bản thử âm thanh của studio.'})
    assert result['sample_count']>result['sample_rate'] and result['phonemes']
    aligned=studio.call('media.align',{'path':result['path'],'alignment':result['alignment_path']})
    assert aligned['visemes'] and aligned['method']=='model_monotonic_alignment'
    assert max(x['end_seconds'] for x in aligned['visemes'])<=result['duration_seconds']
    wrong=tmp_path/'wrong.wav';wrong.write_bytes(Path(result['path']).read_bytes()+b'changed')
    with pytest.raises(ValueError,match='different audio'):studio.call('media.align',{'path':str(wrong),'alignment':result['alignment_path']})

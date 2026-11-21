"""Real speech/video inference and native target-bound facial clip regressions."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from imaginery.face_performance import dispatch_face_performance,evaluate_face_performance
from imaginery.meshes import write_ply
from imaginery.reconstruction_portrait import load_anatomy,detect_portrait
from imaginery.store import empty_project


def facial_source(root):
    anatomy=load_anatomy();root.mkdir(parents=True,exist_ok=True);write_ply(root/'head.ply',anatomy['vertices'],anatomy['faces'])
    source=empty_project('Facial native regression')
    source['entities']=[{'id':'face','name':'Target face','kind':'mesh','visible':True,'position':[.3,-.1,1.2],
        'rotation':[0,0,25],'scale':[1.1,1.1,1.1],'parent':None,'material':'default','params':{},'tags':[],
        'geometry':{'parts':[{'id':'anatomy','path':'head.ply','material':'default'}],'render_parts':True,
            'authoring':{'semantic_landmarks':{'face_'+str(i):{'part_id':'anatomy','vertex':int(v)} for i,v in enumerate(anatomy['landmark_vertices']) if v>=0}}}}]
    return source


def test_aligned_actual_speech_morph_roundtrip_and_audio_binding(tmp_path):
    from imaginery.media_tools import speech,align
    root=tmp_path/'speech';source=facial_source(root);store=SimpleNamespace(project_dir=root)
    audio=speech(store,{'text':'Xin chào bạn.'});alignment=align(store,{'path':audio['path'],'alignment':audio['alignment_path']})
    assert alignment['method']=='model_monotonic_alignment' and alignment['visemes']
    rig=dispatch_face_performance('face.build_rig',{'entity_id':'face'},source,root)['result']
    assert rig['protected_vertices']>0 and rig['semantic_anchor_count']>400
    response=dispatch_face_performance('face.from_audio',{'entity_id':'face','audio':audio['path'],'alignment':alignment},source,root)
    record=response['result'];evaluation=record['evaluation']
    assert record['morph_targets']==5 and record['keyframes']>10
    assert record['producer']['motion_status']=='generated_from_audio_alignment'
    assert evaluation['status']=='PASS' and evaluation['max_roundtrip_error_m']<.00002
    assert evaluation['max_expression_displacement_m']>.0005
    assert evaluation['max_protected_displacement_m']<.0000001
    replacement=dispatch_face_performance('face.from_audio',{'entity_id':'face','audio':audio['path'],'alignment':alignment,'clip_name':'Replacement'},response['source'],root)
    assert replacement['result']['evaluation']['status']=='PASS'
    assert len(replacement['source']['entities'])==len(response['source']['entities'])
    wrong=copy.deepcopy(alignment);wrong['audio_sha256']='0'*64
    with pytest.raises(ValueError,match='different audio'):
        dispatch_face_performance('face.from_audio',{'entity_id':'face','audio':audio['path'],'alignment':wrong},source,root)
    path=root/record['glb']['path'];path.write_bytes(path.read_bytes()+b'changed')
    assert evaluate_face_performance(response['source'],root)['status']=='FAIL'


def test_raw_video_landmarks_exact_pts_and_target_morph(tmp_path):
    import cv2
    root=tmp_path/'video';source=facial_source(root);path=Path(__file__).parent/'fixtures/reference_v050/astronaut.png'
    image=cv2.cvtColor(cv2.imread(str(path)),cv2.COLOR_BGR2RGB);detected=detect_portrait(image,segment=False)['landmarks']
    mouth=(detected[13,:2]+detected[14,:2])/2;h,w=image.shape[:2];yy,xx=np.mgrid[:h,:w].astype(np.float32)
    video=root/'synthetic_observation.mp4';writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'mp4v'),10,(w,h))
    assert writer.isOpened()
    for index in range(8):
        amount=np.sin(index/7*np.pi)*9;weight=np.exp(-((xx-mouth[0])/34)**2-((yy-mouth[1]-5)/20)**2)
        warped=cv2.remap(image,xx,(yy-amount*weight).astype(np.float32),cv2.INTER_CUBIC,borderMode=cv2.BORDER_REFLECT)
        writer.write(cv2.cvtColor(warped,cv2.COLOR_RGB2BGR))
    writer.release()
    result=dispatch_face_performance('face.from_video',{'entity_id':'face','video':str(video),'frame_count':8},source,root)
    record=result['result'];producer=record['producer'];evaluation=record['evaluation']
    assert producer['timestamp_basis']=='decoded_source_pts' and len(producer['frames'])==8
    assert all('pts' in frame and 'timestamp_fraction' in frame and 'pixel_sha256' in frame for frame in producer['frames'])
    assert producer['motion_status']=='inferred_from_observed_video' and producer['head_pose_applied'] is False
    assert producer['compression']['max_vertex_error_m']<=.001
    assert evaluation['status']=='PASS' and evaluation['max_expression_displacement_m']>.001
    assert evaluation['max_roundtrip_error_m']<.00002 and evaluation['max_protected_displacement_m']<.0000001
    # This fixture validates pixel decoding/inference/transfer, not natural-video
    # perceptual quality. Source RGB was deliberately warped in image space.

"""Exact source ticks and reopened alpha-film pixels must survive media projection."""
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from imaginery.media_projection import sample_clock,encode_alpha_film


@pytest.mark.parametrize('ticks,base', [([1.5,2],'1/24'),([True,2],'1/24'),([-1,-2],'-1/24'),([1,0],'1/24')])
def test_sample_clock_rejects_lossy_or_nonpositive_duration_ticks(ticks,base):
    with pytest.raises(ValueError,match='positive integer ticks'):
        sample_clock({'duration_ticks':ticks,'time_base':base})


def test_reopened_alpha_movie_preserves_variable_holds_and_nonzero_origin(tmp_path):
    frames=[]
    for index in range(3):
        pixels=np.zeros((12,16,4),np.uint8)
        pixels[3:9,2+index:8+index]=[24+index*60,170,40,120+index*60]
        path=tmp_path/f'input_{index}.png';Image.fromarray(pixels).save(path);frames.append({'path':str(path)})
    clock=sample_clock({'pts':[90,93,100],'time_base':'1/30','duration_ticks':[3,7,2]},3)
    assert clock['origin_fraction']=='3' and clock['duration_fraction']=='2/5'
    result=encode_alpha_film(frames,clock,tmp_path/'encoded')
    assert result['alpha_preserved'] and result['verified_after_mux_close'] and result['frame_count']==3
    native=Fraction(result['time_base'])
    assert [p*native for p in result['pts']]==[Fraction(0),Fraction(1,10),Fraction(1,3)]
    assert [p*native for p in result['duration_ticks']]==[Fraction(1,10),Fraction(7,30),Fraction(1,15)]
    assert result['source_origin_seconds']==3 and len(set(result['rgba_decode_sha256']))==3
    assert Path(result['path']).stat().st_size>0


def test_video_reconstruction_routes_selected_decoded_ordinals_and_exact_pts(tmp_path,monkeypatch):
    import cv2
    from imaginery import reconstruction_images
    from imaginery.store import empty_project
    from imaginery.video_observations import decode_video_frames
    path=tmp_path/'selection.mp4';writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),10,(32,24))
    assert writer.isOpened()
    for index in range(5):writer.write(np.full((24,32,3),index*40,np.uint8))
    writer.release()
    route=reconstruction_images.dispatch_images;received=[]
    def consume(name,args,source,root):
        assert name=='reconstruction.from_images';received.append(args['images'])
        return {'result':{'received_images':len(args['images'])}}
    # Isolate the expensive shape producer; the actual decoder and public video
    # routing execute and must retain the requested source observations.
    monkeypatch.setattr(reconstruction_images,'dispatch_images',consume)
    expected=decode_video_frames(path,frame_indices=[1,3])
    for fields in ({'frame_indices':[1,3]},{'frames':[1,3]},{'frame_indices':[1,3],'frames':[1,3]}):
        response=route('reconstruction.from_video',{'video':str(path),**fields},empty_project(),tmp_path)['result']
        rows=response['video']['frames']
        assert [row['index'] for row in rows]==[1,3]
        assert [row['pts'] for row in rows]==[row['pts'] for row in expected['frames']]
        assert [row['pixel_sha256'] for row in rows]==[row['pixel_sha256'] for row in expected['frames']]
        assert [row['timestamp_fraction'] for row in received[-1]]==[row['timestamp_fraction'] for row in expected['frames']]
    with pytest.raises(ValueError,match='Conflicting'):
        route('reconstruction.from_video',{'video':str(path),'frame_indices':[1,3],'frames':[0,4]},empty_project(),tmp_path)
    with pytest.raises(ValueError,match='not both'):
        route('reconstruction.from_video',{'video':str(path),'frame_indices':[1,3],'frame_count':2},empty_project(),tmp_path)

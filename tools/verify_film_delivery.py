#!/usr/bin/env python3
"""Verify every native frame and decoded MP4 frame in a completed film export.

This checks integrity, source timing, native sample budgets and encoding. It is
not a replacement for reviewing moving detail, disocclusion and reflections.
"""
from __future__ import annotations
import argparse
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def atom_order(path):
    records=[]
    size=Path(path).stat().st_size
    with Path(path).open('rb') as stream:
        offset=0
        while offset<size:
            stream.seek(offset)
            header=stream.read(8)
            if len(header)!=8:raise ValueError('Truncated MP4 atom header')
            length,kind=struct.unpack('>I4s',header)
            minimum=8
            if length==1:
                length=struct.unpack('>Q',stream.read(8))[0];minimum=16
            elif length==0:length=size-offset
            if length<minimum or offset+length>size:raise ValueError('Invalid MP4 atom length')
            records.append({'type':kind.decode('ascii'),'offset':offset,'bytes':length})
            offset+=length
    names=[r['type'] for r in records]
    if 'moov' not in names or 'mdat' not in names or names.index('moov')>names.index('mdat'):
        raise ValueError('MP4 does not have front-loaded playback metadata')
    return records


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video',type=Path)
    parser.add_argument('--runtime-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    runtime=args.runtime_root.resolve()
    sys.path.insert(0,str(runtime/'runtime/python'))
    import numpy as np
    from PIL import Image
    video=args.video.resolve()
    metadata=json.loads(video.with_suffix('.json').read_text(encoding='utf-8'))
    production=json.loads(video.with_suffix('.production.json').read_text(encoding='utf-8'))
    frame_dir=video.parent/(video.stem+'-frames')
    assert metadata['status']=='completed' and production['status']=='completed'
    count=metadata['frame_count'];width,height=metadata['dimensions'];fps=metadata['fps']
    assert count==metadata['completed_frames']==len(metadata['frames'])
    assert count==round(fps*metadata['duration_seconds'])
    assert production['source_unchanged'] is True
    assert sha256(video)==metadata['sha256']==production['sha256']
    source=json.loads(video.with_suffix('.source.json').read_text(encoding='utf-8'))
    canonical=json.dumps(source,sort_keys=True,separators=(',',':'),allow_nan=False)
    assert hashlib.sha256(canonical.encode('utf-8')).hexdigest()==metadata['source_hash']
    ffmpeg=runtime/'runtime/bin'/('ffmpeg.exe' if os.name=='nt' else 'ffmpeg')
    if not ffmpeg.is_file():raise FileNotFoundError(ffmpeg)
    probe=runtime/'runtime/bin'/('ffprobe.exe' if os.name=='nt' else 'ffprobe')
    if not probe.is_file():probe=Path(shutil.which('ffprobe') or '')
    stream_info=None
    if probe.is_file():
        values=json.loads(subprocess.run([str(probe),'-v','error','-select_streams','v:0',
            '-show_entries','stream=codec_name,width,height,pix_fmt,avg_frame_rate,nb_frames,duration',
            '-of','json',str(video)],check=True,capture_output=True,text=True,timeout=60).stdout)
        stream_info=values['streams'][0]
        assert stream_info['codec_name']=='h264' and stream_info['pix_fmt']=='yuv420p'
        assert [stream_info['width'],stream_info['height']]==[width,height]
        assert abs(float(Fraction(stream_info['avg_frame_rate']))-fps)<.000001
        assert abs(float(stream_info['duration'])-metadata['duration_seconds'])<.5/fps
        if stream_info.get('nb_frames','N/A')!='N/A':assert int(stream_info['nb_frames'])==count
    atoms=atom_order(video)
    started=time.monotonic()
    command=[str(ffmpeg),'-hide_banner','-loglevel','error','-threads','2','-i',str(video),
             '-an','-f','rawvideo','-pix_fmt','rgb24','pipe:1']
    errors=[];bias=[];native_times=[];weights=[];accepted=[];hashes=[]
    log=args.output.with_suffix('.decode.log');log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('wb') as stderr:
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=stderr)
        try:
            for i,record in enumerate(metadata['frames']):
                assert record['index']==i
                expected_time=metadata.get('source_start_seconds',0)+i/fps
                assert abs(record['time']-expected_time)<.000001
                png=frame_dir/f'frame_{i:06d}.png'
                actual_hash=sha256(png);assert actual_hash==record['sha256'];hashes.append(actual_hash)
                frame=json.loads((frame_dir/f'render_{i:06d}/frame.json').read_text(encoding='utf-8'))
                assert frame['status']=='completed' and frame['dimensions']==[width,height]
                assert frame['settings']['spp']==metadata['settings']['spp']
                assert frame['renderer']['backend']=='mitsuba' and frame['renderer']['device_type']=='cpu'
                r2=frame['reconstruction'];temporal=r2['result']['temporal']
                assert r2['mode']=='r2' and r2['native_resolution'] is True
                assert r2['spatial_resolver']['history_feedback'] is False
                assert temporal['maximum_history_weight']<=.900001
                accepted.append(temporal['accepted_pixels']);weights.append(temporal['mean_history_weight'])
                shutter=frame.get('motion_blur',{})
                if shutter.get('applied'):
                    samples=shutter['samples']
                    assert len(samples)==metadata['motion_blur']['temporal_samples']
                    assert sum(s['spp'] for s in samples)==metadata['settings']['spp']
                    native_times.extend(s['render_seconds'] for s in samples)
                else:native_times.append(frame['timing']['render_seconds_synchronized'])
                data=process.stdout.read(width*height*3)
                if len(data)!=width*height*3:raise ValueError('Missing decoded frame '+str(i))
                decoded=np.frombuffer(data,dtype=np.uint8).reshape(height,width,3)
                expected=np.asarray(Image.open(png).convert('RGB'))
                assert expected.shape==decoded.shape
                difference=decoded.astype(np.float32)-expected.astype(np.float32)
                errors.append(float(np.mean(np.abs(difference))))
                bias.append(np.mean(difference,axis=(0,1),dtype=np.float64).tolist())
            assert not process.stdout.read(1),'MP4 contains extra frames'
            assert process.wait(timeout=60)==0,'Decoder failed'
        finally:
            if process.poll() is None:process.terminate();process.wait(timeout=10)
    assert max(errors)<8,'Encoding error exceeds the native-image round-trip gate'
    assert len(set(hashes))==count,'Unexpected duplicate source image'
    assert min(accepted)>0,'A production frame did not use any valid history'
    result={'status':'passed','scope':'All source PNGs, native sample records and decoded MP4 frames; moving visual review is recorded separately',
        'application_version':production['application_version'],'video':str(video),'sha256':sha256(video),
        'bytes':video.stat().st_size,'dimensions':[width,height],'fps':fps,'duration_seconds':metadata['duration_seconds'],
        'frame_count':count,'source_revision':metadata['source_revision'],'source_hash':metadata['source_hash'],
        'source_unchanged':production['source_unchanged'],'native_spp':metadata['settings']['spp'],
        'motion_blur':metadata['motion_blur'],'native_render_seconds':sum(native_times),
        'no_upscale':metadata['reconstruction']['upscale'] is False,'unique_pngs':len(set(hashes)),
        'accepted_history_pixels':{'minimum':min(accepted),'maximum':max(accepted)},
        'mean_history_weight':{'minimum':min(weights),'maximum':max(weights)},
        'decoded_rgb_mae_255':{'mean':float(np.mean(errors)),'maximum':max(errors),'per_frame':errors},
        'decoded_rgb_channel_mean_bias_255':np.mean(bias,axis=0).tolist(),
        'container':stream_info,'front_loaded_metadata':True,'atoms':atoms,
        'verification_seconds':time.monotonic()-started}
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('decoded_rgb_mae_255','atoms')},indent=2,ensure_ascii=False))


if __name__=='__main__':main()

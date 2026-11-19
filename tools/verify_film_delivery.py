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
import math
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


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def require(condition, message):
    if not condition:raise ValueError(message)


def same_time(actual, expected):
    return isinstance(actual,(int,float)) and math.isfinite(actual) and abs(actual-expected)<.000001


def production_contract(plan_path, manifest_path, runtime, video):
    """Read the committed production plan and the frozen source without importing native code."""
    plan_path=Path(plan_path).resolve();manifest_path=Path(manifest_path).resolve()
    plan=read_json(plan_path);manifest=read_json(manifest_path)
    frozen=Path(plan['cwd']).resolve()
    require(manifest_path==frozen/'PRODUCTION_SOURCE.json','Manifest is not the planned frozen production source')
    require(Path(plan['output']).resolve()==video,'Video does not match production plan output')
    options={};command=plan['command'];index=0
    while index<len(command):
        key=command[index]
        if key.startswith('--'):
            require(key not in options,'Duplicate production option: '+key)
            value=True
            if index+1<len(command) and not command[index+1].startswith('--'):
                index+=1;value=command[index]
            options[key]=value
        index+=1
    for key in ('--source','--output','--runtime-root','--width','--height','--fps','--duration','--spp','--warmup-frames'):
        require(key in options and options[key] is not True,'Missing explicit production option: '+key)
    require(options.get('--render') is True,'Production plan is not a native render plan')
    require(Path(options['--output']).resolve()==video,'Command output differs from production plan')
    require(Path(options['--runtime-root']).resolve()==runtime,'Runtime differs from production plan')
    require(options.get('--backend','mitsuba')=='mitsuba' and options.get('--device','cpu')=='cpu',
            'This final-film gate is scoped to the two planned Mitsuba CPU exports')
    require(options.get('--reconstruction','r2')=='r2','Production plan must use R2')
    require('--r2-settings' not in options,'This frozen production plan uses the default R2 settings')
    source_path=Path(options['--source']).resolve();source=read_json(source_path)
    settings={'width':int(options['--width']),'height':int(options['--height']),
              'spp':int(options['--spp']),'denoise':False,'backend':'mitsuba','device':'cpu','aov':True}
    for key in ('integrator','max_depth','batch_spp','tile_size'):
        if key in source.get('render',{}):settings[key]=source['render'][key]
    for key in ('batch_spp','tile_size'):
        if '--'+key.replace('_','-') in options:settings[key]=int(options['--'+key.replace('_','-')])
    fps=float(Fraction(options['--fps']));duration=float(Fraction(options['--duration']))
    start=float(Fraction(options.get('--start','0')))
    shutter=float(Fraction(str(options.get('--shutter',source['camera'].get('shutter',0)))))
    strata=int(options.get('--temporal-samples',4));warmup=int(options['--warmup-frames'])
    count=round(fps*duration)
    require(count==plan['frame_count'] and count>0,'Planned frame count is inconsistent')
    require(warmup==4,'The final production plans require four actual native warmups')
    require(strata==4 and shutter>=0,'The production plans request four strata when shutter is active')
    require(all(math.isfinite(x) for x in (fps,duration,start,shutter)) and fps>0 and duration>0,
            'Invalid planned time configuration')
    entries=manifest['files']
    require(len(entries)==manifest['file_count'],'Frozen source manifest count mismatch')
    implementation={};seen=set()
    for entry in entries:
        relative=Path(entry['path']);path=(frozen/relative).resolve()
        require(path.is_relative_to(frozen) and entry['path'] not in seen,'Invalid or duplicate manifest path')
        seen.add(entry['path'])
        require(path.is_file() and path.stat().st_size==entry['bytes'] and sha256(path)==entry['sha256'],
                'Frozen production file changed: '+entry['path'])
        if entry['path'].startswith('app/imaginery/') and relative.suffix.lower() in ('.py','.cpp','.so','.dll'):
            implementation[entry['path'][len('app/imaginery/'):]]=entry['sha256']
    for name in ('runtime/PACKAGE_MANIFEST.json','runtime/native_dependencies.json',
                 'runtime/native/CURVE_PLUGIN.json','runtime/WINDOWS_BUILD.json'):
        path=runtime/name
        if path.is_file():implementation[name]=sha256(path)
    module=frozen/'app/imaginery'
    compiler_hash=hashlib.sha256(b''.join((module/name).read_bytes() for name in
        ('snapshot.py','meshes.py','geometry.py'))+(frozen/'vendor/ink/worker.cjs').read_bytes()).hexdigest()
    return {'plan_path':plan_path,'plan_sha256':sha256(plan_path),'manifest_path':manifest_path,
            'manifest_sha256':sha256(manifest_path),'frozen':frozen,'runtime':runtime,'source_path':source_path,
            'source':source,'source_hash':digest(source),'source_file_sha256':sha256(source_path),
            'settings':settings,'fps':fps,'duration':duration,'start':start,'count':count,
            'shutter':shutter,'requested_strata':strata,'strata':strata if shutter else 1,'warmup':warmup,
            'threads':int(options.get('--threads',min(8,os.cpu_count() or 1))),
            'implementation':implementation,'compiler_hash':compiler_hash,'frozen_files_checked':len(entries)}


def check_sequence_contract(metadata, production, archived_source, contract):
    """Bind metadata to external expectations, not to values it supplied itself."""
    c=contract;s=c['source'];settings=c['settings']
    require(metadata['source_hash']==production['source_hash']==digest(archived_source)==c['source_hash'],
            'Film source differs from planned source')
    require(metadata['source_revision']==production['source_revision']==s['revision'],'Source revision changed')
    require(production['source_file_sha256']==c['source_file_sha256'] and production['source_unchanged'] is True,
            'Original authored source changed')
    require(Path(production['source']).resolve()==c['source_path'],'Production source path differs from plan')
    require(Path(production['app']).resolve()==c['frozen'] and Path(production['runtime']).resolve()==c['runtime'],
            'Production source or runtime differs from plan')
    require(metadata['settings']==settings,'Native render settings differ from plan')
    require(metadata['dimensions']==[settings['width'],settings['height']],'Native dimensions differ from plan')
    require(metadata['frame_count']==production['frame_count']==c['count'],'Frame count differs from plan')
    require(metadata['fps']==c['fps'] and metadata['duration_seconds']==c['duration'] and
            metadata['source_start_seconds']==c['start'],'Film timing differs from plan')
    for key,expected in {'width':settings['width'],'height':settings['height'],'spp':settings['spp'],
        'fps':c['fps'],'duration':c['duration'],'start':c['start'],'warmup_frames':c['warmup'],
        'temporal_samples':c['requested_strata'],'backend':'mitsuba','device':'cpu','reconstruction':'r2',
        'encoder_crf':16,**{k:settings[k] for k in ('batch_spp','tile_size') if k in settings}}.items():
        require(production['settings'].get(key)==expected,'Production setting differs from plan: '+key)
    require(production['threads']==c['threads'],'Native thread setting differs from plan')
    require(metadata['implementation']==production['implementation']==c['implementation'],
            'Implementation or runtime fingerprint differs from frozen production')
    reconstruction=metadata['reconstruction']
    require(reconstruction['mode']=='r2' and reconstruction['native_resolution'] is True and
            reconstruction['upscale'] is False,'Final film must use R2 at native resolution without upscale')
    require(reconstruction['warmup_frames']==reconstruction['warmup_completed']==c['warmup'],'Warmups are incomplete')
    require(reconstruction['settings']=={'spatial_iterations':0,'shutter_fraction':c['shutter']*c['fps']},
            'R2 production settings changed')
    blur=metadata['motion_blur']
    require(blur['applied'] is bool(c['shutter']) and blur['shutter_seconds']==c['shutter'] and
            blur['temporal_samples']==c['strata'],'Shutter configuration differs from plan')


def check_native_frame(folder, metadata, contract, time_value, spp, seed):
    """Validate each retained native render receipt and its exact compiled snapshot."""
    c=contract;settings=c['settings'];width,height=settings['width'],settings['height']
    require(metadata['status']=='completed' and metadata['dimensions']==[width,height] and
            metadata['width']==width and metadata['height']==height,'Native frame dimensions/status mismatch')
    require(metadata['source_id']==c['source']['id'] and metadata['revision']==c['source']['revision'],
            'Native frame source identity changed')
    for key,expected in {**settings,'spp':spp,'seed':seed}.items():
        require(metadata['settings'].get(key)==expected,'Native frame setting mismatch: '+key)
    renderer=metadata['renderer']
    require(renderer['backend']=='mitsuba' and renderer['device_type']=='cpu' and
            renderer['implementation_sha256']==c['implementation']['renderer.py'] and
            renderer['thread_count']==c['threads'],'Native renderer differs from frozen production')
    sampling=metadata['sampling']
    require(sampling['requested_spp']==spp and sampling['complete_pixel_samples']==width*height*spp,
            'Native completed pixel sample budget differs from plan')
    require(metadata.get('finite') is True,'Native finite-radiance evidence is absent or failed')
    snapshot=read_json(folder/'snapshot.json');snapshot_hash=digest(snapshot)
    require(snapshot_hash==metadata['snapshot_sha256'],'Compiled snapshot hash mismatch')
    require(snapshot['id']==c['source']['id'] and snapshot['revision']==c['source']['revision'] and
            snapshot['source_hash']==c['source_hash'] and snapshot['compiled_revision']==c['source']['revision'],
            'Compiled snapshot source provenance mismatch')
    require(snapshot['compiler']=='Imaginery source compiler v1' and snapshot['compiler_hash']==c['compiler_hash'],
            'Compiled snapshot does not use the frozen compiler')
    require(same_time(snapshot['timeline']['time'],time_value),'Compiled snapshot time differs from native shutter sample')
    require(metadata['camera']==snapshot['camera'],'Native camera differs from compiled snapshot')
    seconds=metadata['timing']['render_seconds_synchronized']
    require(math.isfinite(seconds) and seconds>=0,'Invalid native render timing')
    return {'metadata_sha256':sha256(folder/'frame.json'),'snapshot_sha256':snapshot_hash,
            'time':time_value,'spp':spp,'seed':seed,'complete_pixel_samples':sampling['complete_pixel_samples'],
            'finite':True,'render_seconds':seconds}


def check_film_frame(frame_dir, index, contract, warmup=False):
    c=contract;settings=c['settings'];count=c['strata']
    folder=frame_dir/(f'warmup_{index:03d}' if warmup else f'render_{index:06d}')
    frame=read_json(folder/'frame.json')
    source_index=index-c['warmup'] if warmup else index
    time_value=c['start'] if warmup else c['start']+index/c['fps']
    seed=(int(c['source'].get('seed',0))+source_index*104729)&0xffffffff
    require(frame['status']=='completed' and frame['dimensions']==[settings['width'],settings['height']],
            'Production frame dimensions/status mismatch')
    require(same_time(frame['frame_time'],time_value),'Reconstructed frame time differs from plan')
    for key,expected in {**settings,'seed':seed}.items():
        require(frame['settings'].get(key)==expected,'Production frame setting mismatch: '+key)
    require(frame['source_id']==c['source']['id'] and frame['revision']==c['source']['revision'],
            'Production frame source identity changed')
    r2=frame['reconstruction'];result=r2['result'];temporal=result['temporal']
    require(r2['mode']=='r2' and r2['native_resolution'] is True and
            r2['implementation']==c['implementation'],'Reconstruction implementation changed')
    require(result['implementation_sha256']==c['implementation']['temporal.py'] and
            result['raw_linear_unchanged'] is True and result['spatial']['passes']==0,
            'Raw temporal reconstruction contract changed')
    require(r2['spatial_resolver']['history_feedback'] is False,'Spatial output fed back into temporal history')
    require(r2['frame_index']==source_index and r2['history_step']==result['frame_index']==source_index+c['warmup'],
            'Temporal history sequence differs from source frame sequence')
    require(0<=temporal['maximum_history_weight']<=.900001,'History weight exceeds the existing R2 bound')
    if not warmup:require(temporal['accepted_pixels']>0,'Production frame did not use valid history')
    blur=frame['motion_blur'];native=[]
    require(blur['applied'] is bool(c['shutter']),'Frame shutter application differs from production plan')
    if c['shutter']:
        require(frame['source_hash']==c['source_hash'] and blur['shutter_seconds']==c['shutter'] and
                blur['temporal_samples']==count and same_time(blur['frame_time'],time_value),
                'Temporal integration source/shutter differs from plan')
        samples=blur['samples'];require(len(samples)==count,'Missing actual native shutter stratum')
        for j,sample in enumerate(samples):
            sample_time=time_value+c['shutter']*((j+.5)/count-.5)
            sample_spp=settings['spp']//count+(1 if j<settings['spp']%count else 0)
            sample_seed=(seed+j*65537)&0xffffffff
            relative=Path(f'temporal_{j:03d}/frame.json');subfolder=folder/relative.parent
            require(Path(sample['metadata'])==relative,'Native stratum receipt path mismatch')
            require(same_time(sample['time'],sample_time) and sample['weight']==1/count and
                    sample['spp']==sample_spp,'Native shutter time/weight/sample budget mismatch')
            child=read_json(subfolder/'frame.json')
            checked=check_native_frame(subfolder,child,c,sample_time,sample_spp,sample_seed)
            require(sample['snapshot_sha256']==checked['snapshot_sha256'] and
                    sample['renderer']==child['renderer'] and sample['render_seconds']==checked['render_seconds'],
                    'Native stratum summary differs from its retained receipt')
            native.append(checked)
        require(sum(item['spp'] for item in native)==frame['sampling']['requested_spp']==
                frame['sampling']['total_spatial_temporal_spp']==settings['spp'],
                'Integrated native sample budget differs from plan')
        require(frame['renderer']==child['renderer'],'Integrated renderer summary differs from native receipt')
    else:
        require(blur.get('shutter_seconds_requested',0)==0,'Unexpected shutter in instantaneous native frame')
        native.append(check_native_frame(folder,frame,c,time_value,settings['spp'],seed))
    return frame,{'index':index,'warmup':warmup,'metadata_sha256':sha256(folder/'frame.json'),
                  'native_frames':native,'accepted_history_pixels':temporal['accepted_pixels'],
                  'mean_history_weight':temporal['mean_history_weight']}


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
    parser.add_argument('--production-plan',type=Path,required=True)
    parser.add_argument('--production-source-manifest',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    runtime=args.runtime_root.resolve()
    sys.path.insert(0,str(runtime/'runtime/python'))
    import numpy as np
    from PIL import Image
    video=args.video.resolve()
    contract=production_contract(args.production_plan,args.production_source_manifest,runtime,video)
    metadata=read_json(video.with_suffix('.json'))
    production=read_json(video.with_suffix('.production.json'))
    frame_dir=video.parent/(video.stem+'-frames')
    require(metadata['status']=='completed' and production['status']=='completed','Film export is not complete')
    check_sequence_contract(metadata,production,read_json(video.with_suffix('.source.json')),contract)
    count=metadata['frame_count'];width,height=metadata['dimensions'];fps=metadata['fps']
    require(count==metadata['completed_frames']==production['completed_frames']==len(metadata['frames']),
            'Film frame records are incomplete')
    require(read_json(frame_dir/'sequence.json')==metadata,'Final sequence and media sidecar differ')
    require(sha256(video)==metadata['sha256']==production['sha256'],'Video SHA256 differs from completed export')
    ffmpeg=runtime/'runtime/bin'/('ffmpeg.exe' if os.name=='nt' else 'ffmpeg')
    if not ffmpeg.is_file():raise FileNotFoundError(ffmpeg)
    probe=runtime/'runtime/bin'/('ffprobe.exe' if os.name=='nt' else 'ffprobe')
    if not probe.is_file():probe=Path(shutil.which('ffprobe') or '')
    if not probe.is_file():raise FileNotFoundError('FFprobe is required for final codec and timing verification')
    values=json.loads(subprocess.run([str(probe),'-v','error','-select_streams','v:0',
        '-show_entries','stream=codec_name,width,height,pix_fmt,avg_frame_rate,nb_frames,duration',
        '-of','json',str(video)],check=True,capture_output=True,text=True,timeout=60).stdout)
    stream_info=values['streams'][0]
    require(stream_info['codec_name']=='h264' and stream_info['pix_fmt']=='yuv420p','Final stream codec/pixel format mismatch')
    require([stream_info['width'],stream_info['height']]==[width,height],'Encoded dimensions differ from plan')
    require(abs(float(Fraction(stream_info['avg_frame_rate']))-fps)<.000001,'Encoded FPS differs from plan')
    require(abs(float(stream_info['duration'])-metadata['duration_seconds'])<.5/fps,'Encoded duration differs from plan')
    if stream_info.get('nb_frames','N/A')!='N/A':require(int(stream_info['nb_frames'])==count,'Encoded frame count differs from plan')
    atoms=atom_order(video)
    started=time.monotonic()
    command=[str(ffmpeg),'-hide_banner','-loglevel','error','-threads','2','-i',str(video),
             '-an','-f','rawvideo','-pix_fmt','rgb24','pipe:1']
    errors=[];bias=[];native_times=[];weights=[];accepted=[];hashes=[];frame_evidence=[]
    warmup_evidence=[check_film_frame(frame_dir,i,contract,warmup=True)[1] for i in range(contract['warmup'])]
    log=args.output.with_suffix('.decode.log');log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('wb') as stderr:
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=stderr)
        try:
            for i,record in enumerate(metadata['frames']):
                require(record['index']==i,'Frame index differs from sequence order')
                expected_time=metadata.get('source_start_seconds',0)+i/fps
                require(same_time(record['time'],expected_time),'Sequence time differs from plan')
                png=frame_dir/f'frame_{i:06d}.png'
                actual_hash=sha256(png);require(actual_hash==record['sha256'],'Source PNG hash mismatch');hashes.append(actual_hash)
                frame,evidence=check_film_frame(frame_dir,i,contract)
                require(record['reconstruction']==frame['reconstruction'] and record['renderer']==frame['renderer'] and
                        record['camera']==frame['camera'],'Sequence frame summary differs from native reconstruction receipt')
                evidence['png_sha256']=actual_hash;frame_evidence.append(evidence)
                temporal=frame['reconstruction']['result']['temporal']
                accepted.append(temporal['accepted_pixels']);weights.append(temporal['mean_history_weight'])
                native_times.extend(item['render_seconds'] for item in evidence['native_frames'])
                data=process.stdout.read(width*height*3)
                if len(data)!=width*height*3:raise ValueError('Missing decoded frame '+str(i))
                decoded=np.frombuffer(data,dtype=np.uint8).reshape(height,width,3)
                expected=np.asarray(Image.open(png).convert('RGB'))
                require(expected.shape==decoded.shape,'Decoded frame shape differs from source PNG')
                difference=decoded.astype(np.float32)-expected.astype(np.float32)
                errors.append(float(np.mean(np.abs(difference))))
                bias.append(np.mean(difference,axis=(0,1),dtype=np.float64).tolist())
            require(not process.stdout.read(1),'MP4 contains extra frames')
            require(process.wait(timeout=60)==0,'Decoder failed')
        finally:
            if process.poll() is None:process.terminate();process.wait(timeout=10)
    require(max(errors)<8,'Encoding error exceeds the existing native-image round-trip gate')
    require(len(set(hashes))==count,'Unexpected duplicate source image')
    result={'status':'passed','scope':'All source PNGs, native sample records and decoded MP4 frames; moving visual review is recorded separately',
        'application_version':production['application_version'],'video':str(video),'sha256':sha256(video),
        'bytes':video.stat().st_size,'dimensions':[width,height],'fps':fps,'duration_seconds':metadata['duration_seconds'],
        'frame_count':count,'source_revision':metadata['source_revision'],'source_hash':metadata['source_hash'],
        'source_unchanged':production['source_unchanged'],'native_spp':metadata['settings']['spp'],
        'motion_blur':metadata['motion_blur'],'native_render_seconds':sum(native_times),
        'warmup_native_render_seconds':sum(item['render_seconds'] for frame in warmup_evidence for item in frame['native_frames']),
        'no_upscale':metadata['reconstruction']['upscale'] is False,'unique_pngs':len(set(hashes)),
        'verification_tool_sha256':sha256(__file__),
        'production_plan':str(contract['plan_path']),'production_plan_sha256':contract['plan_sha256'],
        'production_source_manifest':str(contract['manifest_path']),'production_source_manifest_sha256':contract['manifest_sha256'],
        'frozen_source_files_checked':contract['frozen_files_checked'],'runtime_fingerprint_verified':True,
        'native_sample_evidence':{'encoded_native_frames':len(native_times),
            'encoded_complete_pixel_samples':sum(item['complete_pixel_samples'] for frame in frame_evidence for item in frame['native_frames']),
            'warmup_native_frames':sum(len(frame['native_frames']) for frame in warmup_evidence),
            'all_native_radiance_finite':True,'frames':frame_evidence,'warmups':warmup_evidence},
        'accepted_history_pixels':{'minimum':min(accepted),'maximum':max(accepted)},
        'mean_history_weight':{'minimum':min(weights),'maximum':max(weights)},
        'decoded_rgb_mae_255':{'mean':float(np.mean(errors)),'maximum':max(errors),'per_frame':errors},
        'decoded_rgb_channel_mean_bias_255':np.mean(bias,axis=0).tolist(),
        'encoding_gate':{'maximum_frame_rgb_mae_255_exclusive':8,
            'scope':'Existing codec round-trip fidelity bound only; not a perceptual, flicker, denoising or moving-detail quality threshold'},
        'container':stream_info,'front_loaded_metadata':True,'atoms':atoms,
        'ffprobe':str(probe),'ffprobe_sha256':sha256(probe),
        'verification_seconds':time.monotonic()-started}
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('decoded_rgb_mae_255','atoms','native_sample_evidence')},indent=2,ensure_ascii=False))


if __name__=='__main__':main()

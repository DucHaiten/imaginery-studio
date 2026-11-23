"""Editable vector/sprite producers and sample-clock media operations.

Every output is derived from supplied pixels, authored geometry, PCM or an
identified neural voice. Receipts retain input hashes, clocks and parameters.
"""
from __future__ import annotations
import copy
import hashlib
import io
import json
import math
import os
from pathlib import Path
import time
import tempfile
import threading
import xml.etree.ElementTree as ET
import numpy as np
from .store import atomic_json,digest
from .provenance import file_sha256

def _root(store,kind):
    folder=store.project_dir/'media'/kind;folder.mkdir(parents=True,exist_ok=True);return folder

def _input(store,value):
    p=Path(value);return p if p.is_absolute() else store.resolve(str(p))

def register_media_source(source, project_dir, result, kind):
    """Stage a media receipt in a caller-owned source transaction."""
    source=copy.deepcopy(source);project_dir=Path(project_dir);entries=source.setdefault('media_assets',{})
    identity=result.get('id',kind+'-'+digest(result)[:16]);result['id']=identity
    saved=copy.deepcopy(result)
    for key in ('path','manifest','preview','alignment_path','recipe_path'):
        if saved.get(key):
            p=Path(saved[key])
            if p.is_relative_to(project_dir):saved[key]=str(p.relative_to(project_dir))
    entries[identity]={'kind':kind,**saved}
    for key in ('path','manifest','preview','alignment_path','recipe_path'):
        p=saved.get(key)
        if p and not any(a.get('path')==p for a in source['assets']):
            path=Path(p);path=path if path.is_absolute() else project_dir/path
            source['assets'].append({'id':identity+'-'+key,'path':p,'kind':'media','sha256':file_sha256(path)})
    return source

def _register(service,result,kind):
    source=register_media_source(service.store.snapshot(),service.store.project_dir,result,kind)
    commit=service.store.execute('source.replace',{'source':source,'script':'native:media.'+kind},source['revision'])
    return {**result,'revision':commit['revision']}

def vector(store,args):
    import cairosvg
    width=int(args.get('width',512));height=int(args.get('height',512))
    if min(width,height)<=0 or max(width,height)>16384:raise ValueError('Invalid vector dimensions')
    ns='http://www.w3.org/2000/svg'
    if args.get('path'):
        raw=_input(store,args['path']).read_text();root=ET.fromstring(raw)
        # Imported SVG is retained as editable shapes. External resources are
        # deliberately unresolved so packaging cannot depend on remote state.
        for element in root.iter():
            for k,v in element.attrib.items():
                if k.endswith('href') and not v.startswith(('#','data:')):raise ValueError('SVG external resource must be embedded')
    else:
        root=ET.Element('svg',{'xmlns':ns,'width':str(width),'height':str(height),'viewBox':f'0 0 {width} {height}'})
        allowed={'path','rect','circle','ellipse','polygon','polyline','line','g','text'}
        for i,shape in enumerate(args.get('shapes',[])):
            tag=shape.get('type')
            if tag not in allowed:raise ValueError('Unsupported vector shape: '+str(tag))
            attributes={k:str(v) for k,v in shape.items() if k not in {'type','text'}};attributes.setdefault('id','shape-'+str(i))
            element=ET.SubElement(root,tag,attributes)
            if shape.get('text') is not None:element.text=str(shape['text'])
        if not len(root):raise ValueError('An editable vector needs authored shapes')
    raw=ET.tostring(root,encoding='unicode');key=digest(raw)[:20];folder=_root(store,'vector');path=folder/(key+'.svg');preview=folder/(key+'.png')
    path.write_text(raw,encoding='utf-8');cairosvg.svg2png(bytestring=raw.encode(),write_to=str(preview),output_width=width,output_height=height)
    return {'path':str(path),'preview':str(preview),'sha256':file_sha256(path),'width':width,'height':height,'shape_count':len(list(root.iter()))-1,'editable':True}

def atlas(store,args):
    from PIL import Image
    frames=args.get('frames',[])
    if not frames:raise ValueError('Sprite atlas needs actual frame images')
    padding=int(args.get('padding',2));maximum=int(args.get('max_size',4096));width=int(args.get('width',1024))
    if padding<0 or not 1<=width<=maximum:raise ValueError('Invalid atlas extent/padding')
    rows=[];x=padding;y=padding;row_height=0;images=[]
    for i,frame in enumerate(frames):
        path=_input(store,frame['path']);im=Image.open(path).convert('RGBA');w,h=im.size
        if w+2*padding>width:raise ValueError('Frame exceeds atlas width')
        if x+w+padding>width:x=padding;y+=row_height+padding;row_height=0
        if y+h+padding>maximum:raise ValueError('Frames exceed atlas size')
        duration=float(frame.get('duration',args.get('duration',1/30)))
        if not math.isfinite(duration) or duration<=0:raise ValueError('Sprite duration must be positive')
        anchor=frame.get('anchor',[w/2,h/2])
        if len(anchor)!=2 or not np.isfinite(anchor).all():raise ValueError('Invalid sprite anchor')
        rows.append({'id':frame.get('id','frame-'+str(i)),'rect':[x,y,w,h],'anchor':anchor,'duration_seconds':duration,'input_sha256':file_sha256(path),'original_size':[w,h]})
        images.append(im);x+=w+padding;row_height=max(row_height,h)
    height=y+row_height+padding;canvas=Image.new('RGBA',(width,height),(0,0,0,0))
    for im,row in zip(images,rows):canvas.paste(im,tuple(row['rect'][:2]))
    key=digest(rows)[:20];folder=_root(store,'atlas');path=folder/(key+'.png');manifest=folder/(key+'.json');canvas.save(path)
    clock=0.
    for row in rows:row['start_seconds']=clock;clock+=row['duration_seconds']
    record={'schema':'imaginery.sprite-atlas/1','path':str(path),'width':width,'height':height,'padding':padding,'frames':rows,'duration_seconds':clock,'sha256':file_sha256(path)}
    atomic_json(manifest,record);return {**record,'manifest':str(manifest)}

def particles(store,args):
    """Vectorized fixed-tick ballistic integration with collision and replay."""
    seed=int(args.get('seed',0));count=int(args.get('count',1000));fps=int(args.get('fps',60));end=float(args.get('seconds',1))
    if not 0<count<=1000000 or not 1<=fps<=1000 or not 0<=end<=3600:raise ValueError('Invalid particle simulation budget')
    steps=int(round(end*fps));rng=np.random.default_rng(seed);origin=np.asarray(args.get('origin',[0,0,1]),float)
    initial_velocity=np.asarray(args.get('velocity',[0,0,1]),float);gravity=np.asarray(args.get('gravity',[0,0,-9.81]),float)
    spread=float(args.get('spread',1));lifetime=np.asarray(args.get('lifetime',[2,4]),float)
    dt=1/fps;drag=float(args.get('drag',0));bounce=float(args.get('restitution',.5));ground=float(args.get('ground_z',0))
    if any(v.shape!=(3,) or not np.isfinite(v).all() for v in (origin,initial_velocity,gravity)) or lifetime.shape!=(2,) or not np.isfinite(lifetime).all() or not 0<lifetime[0]<=lifetime[1] or not all(math.isfinite(v) for v in (spread,drag,bounce,ground)) or spread<0 or not 0<=bounce<=1 or drag<0:raise ValueError('Invalid particle dynamics')
    position=np.broadcast_to(origin,(count,3)).copy();velocity=rng.normal(0,spread,(count,3))+initial_velocity
    life=rng.uniform(*lifetime,count)
    initial=digest({'position':position.tolist(),'velocity':velocity.tolist(),'lifetime':life.tolist()});collisions=0
    dynamics={'algorithm':'fixed_tick_ballistic_v2','fps':fps,'gravity':gravity.tolist(),'drag':drag,'restitution':bounce,'ground_z':ground,
              'implementation_sha256':file_sha256(__file__)}
    dynamics_hash=digest(dynamics);producer_hash=digest({'initial_hash':initial,'dynamics_hash':dynamics_hash})
    def state_hash(position,velocity,step,collisions):
        return digest({'positions':position.tolist(),'velocities':velocity.tolist(),'lifetime':life.tolist(),
                       'step':step,'collisions':collisions,'producer_hash':producer_hash})
    start_step=0
    checkpoint_receipt=None
    if args.get('checkpoint'):
        checkpoint=_input(store,args['checkpoint']).resolve();expected=args.get('checkpoint_sha256')
        known=[item['sha256'] for item in store.source.get('media_assets',{}).values()
               if item.get('kind')=='particles' and item.get('path') and _input(store,item['path']).resolve()==checkpoint and item.get('sha256')]
        if known and expected is not None and expected not in known:raise ValueError('Particle checkpoint bytes disagree with the registered input identity')
        expected=expected or (known[-1] if known else None)
        if expected is None:raise ValueError('Particle checkpoint needs its registered identity or explicit checkpoint_sha256')
        actual=file_sha256(checkpoint)
        if actual!=expected:raise ValueError('Particle checkpoint bytes changed since capture')
        with np.load(checkpoint,allow_pickle=False) as data:
            if 'dynamics_hash' not in data or str(data['dynamics_hash'])!=dynamics_hash:raise ValueError('Particle checkpoint dynamics or implementation changed')
            if str(data['initial_hash'])!=initial or int(data['fps'])!=fps:raise ValueError('Particle checkpoint belongs to another producer')
            position=data['position'].copy();velocity=data['velocity'].copy();start_step=int(data['step']);collisions=int(data['collisions'])
            if position.shape!=(count,3) or velocity.shape!=(count,3) or not np.isfinite(position).all() or not np.isfinite(velocity).all() or start_step<0 or collisions<0 or not np.array_equal(data['lifetime'],life) or not np.array_equal(data['alive'],start_step*dt<life):raise ValueError('Particle checkpoint has inconsistent simulation state')
            if str(data['state_hash'])!=state_hash(position,velocity,start_step,collisions):raise ValueError('Particle checkpoint state identity changed')
        if steps<start_step:raise ValueError('Seeking before a checkpoint requires the retained original seed')
        checkpoint_receipt={'path':str(checkpoint),'sha256':actual,'step':start_step,'state_hash':state_hash(position,velocity,start_step,collisions)}
    for i in range(start_step,steps):
        active=(i*dt<life);velocity[active]=(velocity[active]+gravity*dt)*math.exp(-drag*dt);position[active]+=velocity[active]*dt
        hits=active&(position[:,2]<ground)&(velocity[:,2]<0);position[hits,2]=ground;velocity[hits,2]*=-bounce;collisions+=int(hits.sum())
    folder=_root(store,'particles');key=digest({'producer_hash':producer_hash,'step':steps})[:20];path=folder/(key+'.npz');final_hash=state_hash(position,velocity,steps,collisions)
    np.savez_compressed(path,position=position,velocity=velocity,lifetime=life,alive=steps*dt<life,step=steps,fps=fps,
                        initial_hash=initial,dynamics_hash=dynamics_hash,producer_hash=producer_hash,state_hash=final_hash,collisions=collisions)
    recipe=folder/(key+'.json');atomic_json(recipe,{'seed':seed,'count':count,'fps':fps,'seconds':steps*dt,
        'origin':origin.tolist(),'velocity':initial_velocity.tolist(),'spread':spread,'lifetime':lifetime.tolist(),
        'gravity':gravity.tolist(),'drag':drag,'restitution':bounce,'ground_z':ground})
    return {'path':str(path),'recipe_path':str(recipe),'sha256':file_sha256(path),'state_hash':final_hash,
            'dynamics':dynamics,'dynamics_hash':dynamics_hash,'producer_hash':producer_hash,'input_checkpoint':checkpoint_receipt,
            'particle_count':count,'alive_count':int((steps*dt<life).sum()),'step':steps,'time_seconds':steps*dt,
            'sample_clock_hz':fps,'collisions':collisions,'seed':seed}

def audio(store,args):
    import soundfile as sf
    from scipy.signal import resample_poly,sosfilt,butter,fftconvolve
    rate=int(args.get('sample_rate',48000));channels=int(args.get('channels',2));tracks=args.get('tracks') or [{'path':args['path']}]
    if not 8000<=rate<=192000 or channels not in {1,2}:raise ValueError('Unsupported PCM clock/channels')
    prepared=[];length=0;inputs=[]
    for track in tracks:
        path=_input(store,track['path']);data,source_rate=sf.read(path,always_2d=True,dtype='float64')
        trim=track.get('trim_seconds',[0,len(data)/source_rate]);a=int(round(trim[0]*source_rate));b=int(round(trim[1]*source_rate))
        if not 0<=a<b<=len(data):raise ValueError('Audio trim outside actual sample range')
        data=data[a:b]
        if source_rate!=rate:
            g=math.gcd(rate,source_rate);data=resample_poly(data,rate//g,source_rate//g,axis=0)
        if channels==1:data=data.mean(axis=1,keepdims=True)
        elif data.shape[1]==1:data=np.repeat(data,2,axis=1)
        elif data.shape[1]!=channels:raise ValueError('Track channel map must be explicit')
        data*=10**(float(track.get('gain_db',0))/20)
        if channels==2:
            pan=float(track.get('pan',0))
            if not -1<=pan<=1:raise ValueError('Pan must be in [-1,1]')
            data[:,0]*=min(1,1-pan);data[:,1]*=min(1,1+pan)
        start=int(round(float(track.get('start_seconds',0))*rate))
        if start<0:raise ValueError('Track starts before sample zero')
        prepared.append((start,data));length=max(length,start+len(data));inputs.append({'sha256':file_sha256(path),'source_rate':source_rate,'start_sample':start,'samples':len(data)})
    mixed=np.zeros((length,channels),np.float64)
    for start,data in prepared:mixed[start:start+len(data)]+=data
    for effect in args.get('effects',[]):
        kind=effect['type']
        if kind in {'lowpass','highpass'}:mixed=sosfilt(butter(int(effect.get('order',4)),float(effect['cutoff_hz']),btype=kind,fs=rate,output='sos'),mixed,axis=0)
        elif kind=='delay':
            delay=int(round(float(effect['seconds'])*rate));wet=float(effect.get('wet',.3));out=np.pad(mixed,((0,delay),(0,0)));out[delay:]+=mixed*wet;mixed=out
        elif kind=='convolution':
            ir,ir_rate=sf.read(_input(store,effect['path']),always_2d=True)
            if ir_rate!=rate:
                g=math.gcd(rate,ir_rate);ir=resample_poly(ir,rate//g,ir_rate//g,axis=0)
            mixed=np.column_stack([fftconvolve(mixed[:,i],ir[:,min(i,ir.shape[1]-1)]) for i in range(channels)])
        elif kind=='pitch':
            import pyworld
            ratio=float(effect['ratio']);out=[]
            if ratio<=0:raise ValueError('Pitch ratio must be positive')
            for ch in mixed.T:
                f0,t=pyworld.dio(np.ascontiguousarray(ch),rate);f0=pyworld.stonemask(np.ascontiguousarray(ch),f0,t,rate)
                spectrum=pyworld.cheaptrick(np.ascontiguousarray(ch),f0,t,rate);aperiodicity=pyworld.d4c(np.ascontiguousarray(ch),f0,t,rate)
                out.append(pyworld.synthesize(f0*ratio,spectrum,aperiodicity,rate)[:len(ch)])
            mixed=np.column_stack(out)
        elif kind=='compressor':
            threshold=10**(float(effect.get('threshold_db',-12))/20);ratio=float(effect.get('ratio',4))
            if ratio<1:raise ValueError('Compressor ratio must be at least one')
            magnitude=np.abs(mixed);gain=np.ones_like(mixed);over=magnitude>threshold;gain[over]=(threshold+(magnitude[over]-threshold)/ratio)/magnitude[over];mixed*=gain
        else:raise ValueError('Unknown DSP operation '+str(kind))
    peak=float(np.max(np.abs(mixed))) if mixed.size else 0
    if args.get('normalize_peak') is not None and peak>0:mixed*=float(args['normalize_peak'])/peak
    if not np.isfinite(mixed).all():raise ValueError('DSP produced nonfinite samples')
    key=digest({'inputs':inputs,'args':args})[:20];folder=_root(store,'audio');path=folder/(key+'.wav');sf.write(path,mixed,rate,subtype='FLOAT')
    decoded,check_rate=sf.read(path,always_2d=True)
    if check_rate!=rate or decoded.shape!=mixed.shape:raise RuntimeError('PCM write/decode changed clock or channels')
    receipt=folder/(key+'.json');result={'path':str(path),'sha256':file_sha256(path),'sample_rate':rate,'sample_count':len(mixed),'channels':channels,'duration_seconds':len(mixed)/rate,'peak':float(np.max(np.abs(mixed))),'rms':float(np.sqrt(np.mean(mixed*mixed))),'input_peak':peak,'inputs':inputs,'max_decode_error':float(np.max(np.abs(decoded-mixed)))}
    atomic_json(receipt,result);return {**result,'manifest':str(receipt)}

_VOICES={}
_VOICE_CACHE_LOCK=threading.RLock()


def _immutable_speech_bytes(folder, payload, suffix):
    """Publish complete content once; concurrent equal outputs share its bytes."""
    identity=hashlib.sha256(payload).hexdigest();path=folder/(identity+suffix)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(dir=folder,prefix='.speech-',suffix='.tmp',delete=False) as stream:
            temporary=Path(stream.name);stream.write(payload);stream.flush();os.fsync(stream.fileno())
        try:
            os.link(temporary,path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.stat().st_size!=len(payload) or file_sha256(path)!=identity:
                raise RuntimeError('Immutable speech output already has different bytes: '+str(path))
        return path,identity
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)

def speech(store,args):
    from .runtime_paths import private_onnxruntime
    private_onnxruntime()
    from piper import PiperVoice
    from piper.config import SynthesisConfig
    import soundfile as sf
    text=args.get('text')
    if not isinstance(text,str) or not text.strip():raise ValueError('Speech needs actual text')
    default=Path(__file__).resolve().parents[2]/'runtime/models/piper-vi-vais1000/vi_VN-vais1000-medium.onnx'
    model=(_input(store,args['model']) if args.get('model') else default).resolve()
    if not model.is_file():raise FileNotFoundError('Voice model is not installed: '+str(model))
    model_config=Path(str(model)+'.json')
    if not model_config.is_file():raise FileNotFoundError('Voice model config is not installed: '+str(model_config))
    key=(str(model),file_sha256(model),file_sha256(model_config));started=time.perf_counter()
    with _VOICE_CACHE_LOCK:
        if key not in _VOICES:
            loaded=PiperVoice.load(model,use_cuda=False,include_alignments=True)
            if (file_sha256(model),file_sha256(model_config))!=key[1:]:
                raise RuntimeError('Voice model or config changed while loading')
            _VOICES[key]=loaded
        voice=_VOICES[key]
    parameters={'length_scale':float(args.get('length_scale',1)),'noise_scale':float(args.get('noise_scale',.667)),
                'noise_w_scale':float(args.get('noise_w_scale',.8)),'speaker_id':args.get('speaker_id')}
    config=SynthesisConfig(**parameters)
    chunks=[];alignment=[];cursor=0;clock=None
    for chunk in voice.synthesize(text,config,include_alignments=True):
        if clock is not None and clock!=chunk.sample_rate:raise RuntimeError('Voice changed sample clock')
        clock=chunk.sample_rate;wave=np.asarray(chunk.audio_float_array).reshape(-1);chunks.append(wave)
        if chunk.phoneme_alignments:
            offset=cursor
            for phoneme in chunk.phoneme_alignments:
                samples=int(phoneme.num_samples);alignment.append({'phoneme':phoneme.phoneme,'start_sample':offset,'end_sample':offset+samples});offset+=samples
            if offset>cursor+len(wave)+1024:raise RuntimeError('Model alignment exceeds generated sample clock')
        cursor+=len(wave)
    if not chunks:raise RuntimeError('Voice returned no actual speech')
    if (file_sha256(model),file_sha256(model_config))!=key[1:]:
        raise RuntimeError('Voice model or config changed during synthesis')
    pcm=np.concatenate(chunks);folder=_root(store,'speech');encoded=io.BytesIO()
    sf.write(encoded,pcm,clock,format='WAV',subtype='PCM_16')
    path,audio_hash=_immutable_speech_bytes(folder,encoded.getvalue(),'.wav')
    result={'path':str(path),'sha256':audio_hash,'model_sha256':key[1],'model_config_sha256':key[2],
            'provider':'piper_onnx','sample_rate':clock,'sample_count':len(pcm),'duration_seconds':len(pcm)/clock,
            'phonemes':alignment,'alignment_method':'model_monotonic_alignment' if alignment else 'unavailable_in_model',
            'elapsed_seconds':time.perf_counter()-started,'text':text,'synthesis_parameters':parameters,
            'request_identity':digest({'text':text,'model_sha256':key[1],'model_config_sha256':key[2],'parameters':parameters})}
    manifest,manifest_hash=_immutable_speech_bytes(folder,(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode(),'.json')
    return {**result,'alignment_path':str(manifest),'alignment_sha256':manifest_hash}

def align(store,args):
    import soundfile as sf
    path=_input(store,args['path']);pcm,rate=sf.read(path,always_2d=True);mono=pcm.mean(axis=1)
    hop=int(args.get('hop_samples',max(1,round(rate*.01))));window=max(hop,int(round(rate*.025)))
    energies=np.array([np.sqrt(np.mean(mono[i:min(i+window,len(mono))]**2)) for i in range(0,len(mono),hop)])
    threshold=float(args.get('threshold_db',-40));active=energies>=10**(threshold/20);segments=[];start=None
    for i,on in enumerate(np.r_[active,False]):
        if on and start is None:start=i*hop
        elif not on and start is not None:segments.append({'start_sample':start,'end_sample':min(len(pcm),i*hop+window-hop)});start=None
    phonemes=[];method='measured_energy_intervals'
    if args.get('alignment'):
        declared=json.loads(_input(store,args['alignment']).read_text())
        if declared['sha256']!=file_sha256(path) or declared['sample_rate']!=rate:raise ValueError('Alignment is bound to different audio bytes or clock')
        phonemes=declared.get('phonemes',[]);method=declared.get('alignment_method',method)
    visemes=[];classification=None
    if phonemes:
        from .speech_articulation import classify_intervals
        if declared.get('sample_count',len(pcm))!=len(pcm):
            raise ValueError('Alignment sample extent differs from actual decoded audio')
        visemes,classification=classify_intervals(phonemes,rate,len(pcm))
    result={'audio_sha256':file_sha256(path),'sample_rate':rate,'sample_count':len(pcm),'duration_seconds':len(pcm)/rate,'energy_hop_samples':hop,'energy_window_samples':window,'speech_intervals':segments,'phonemes':phonemes,'visemes':visemes,'method':method,'viseme_semantics':'phoneme-class animation targets; not inferred facial identity'}
    if classification is not None:result['viseme_classification']=classification
    folder=_root(store,'alignment')
    output,output_hash=_immutable_speech_bytes(folder,(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode(),'.json')
    return {**result,'path':str(output),'sha256':output_hash}

def dispatch_media(service,name,args):
    operation=name.split('.',1)[1];producer={'vector':vector,'atlas':atlas,'particles':particles,'audio':audio,'speech':speech,'align':align}[operation]
    result=producer(service.store,args)
    return _register(service,result,operation)

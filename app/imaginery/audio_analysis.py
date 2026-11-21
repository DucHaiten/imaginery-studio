"""Actual PCM features, ASR and transcript-conditioned cross-attention alignment."""
from __future__ import annotations
import json
import math
from pathlib import Path
import time
import numpy as np
from .store import atomic_json,digest
from .provenance import file_sha256
from .media_tools import _input,_root,_register

_MODELS={}

def _pcm16k(path):
    import soundfile as sf
    from scipy.signal import resample_poly
    try:
        data,rate=sf.read(path,always_2d=True,dtype='float32');data=data.mean(axis=1)
        if rate!=16000:
            g=math.gcd(rate,16000);data=resample_poly(data,16000//g,rate//g)
        return np.asarray(data,np.float32)
    except sf.LibsndfileError:
        import subprocess
        import os
        result=subprocess.run([os.environ.get('IMAGINERY_FFMPEG','ffmpeg'),'-v','error','-i',str(path),'-f','f32le','-ac','1','-ar','16000','pipe:1'],capture_output=True,check=True)
        return np.frombuffer(result.stdout,dtype='<f4').copy()

def _model(store,args):
    from faster_whisper import WhisperModel
    folder=_input(store,args['model']) if args.get('model') else Path(__file__).resolve().parents[2]/'runtime/models/whisper-tiny'
    files=['model.bin','config.json','tokenizer.json'];identity=digest([(f,file_sha256(folder/f)) for f in files])
    if identity not in _MODELS:_MODELS[identity]=WhisperModel(str(folder),device='cpu',compute_type='int8',cpu_threads=int(args.get('threads',4)),local_files_only=True)
    return _MODELS[identity],identity

def features(store,args):
    import soundfile as sf
    from scipy.signal import find_peaks,stft
    path=_input(store,args['path']);pcm,rate=sf.read(path,always_2d=True);mono=pcm.mean(axis=1)
    hop=int(args.get('hop_samples',max(1,rate//100)));window=int(args.get('window_samples',max(hop,rate//25)))
    if not 1<=hop<=window or len(mono)<window:raise ValueError('Feature window exceeds actual PCM input')
    f,t,s=stft(mono,rate,nperseg=window,noverlap=window-hop,padded=False,boundary=None);magnitude=np.abs(s)
    flux=np.maximum(np.diff(magnitude,axis=1,prepend=magnitude[:,:1]),0).sum(axis=0)
    threshold=float(args.get('onset_threshold',np.median(flux)+np.std(flux)));indices,_=find_peaks(flux,height=threshold,distance=max(1,int(rate*.08/hop)))
    rms=np.sqrt(np.mean(np.lib.stride_tricks.sliding_window_view(mono,window)[::hop]**2,axis=1))
    centered=flux-flux.mean();correlation=np.correlate(centered,centered,'full')[len(centered)-1:]
    low=max(1,int(60/float(args.get('maximum_bpm',240))*rate/hop));high=min(len(correlation),int(60/float(args.get('minimum_bpm',40))*rate/hop)+1)
    lag=low+int(np.argmax(correlation[low:high])) if high>low and correlation[0]>0 else None
    result={'audio_sha256':file_sha256(path),'sample_rate':rate,'sample_count':len(pcm),'hop_samples':hop,'window_samples':window,'onset_samples':[int(round(t[i]*rate)) for i in indices],
       'tempo_bpm':60*rate/(hop*lag) if lag else None,'periodicity':float(correlation[lag]/correlation[0]) if lag else 0.,'tempo_status':'estimated' if lag else 'unresolved','rms':rms.tolist(),'spectral_flux':flux.tolist(),'model_loaded':False}
    folder=_root(store,'features');out=folder/(digest(result)[:20]+'.json');atomic_json(out,result);return {**result,'path':str(out),'sha256':file_sha256(out)}

def transcribe(store,args):
    path=_input(store,args['path']);model,identity=_model(store,args);started=time.perf_counter()
    segments,info=model.transcribe(_pcm16k(path),language=args.get('language'),beam_size=int(args.get('beam_size',5)),word_timestamps=True,vad_filter=bool(args.get('vad',False)),condition_on_previous_text=bool(args.get('condition_on_previous_text',True)))
    result={'task':'automatic_speech_recognition','model_hash':identity,'audio_sha256':file_sha256(path),'language':info.language,'language_probability':info.language_probability,'duration_seconds':info.duration,'segments':[]}
    for s in segments:result['segments'].append({'id':s.id,'start_seconds':s.start,'end_seconds':s.end,'text':s.text,'no_speech_probability':s.no_speech_prob,'average_log_probability':s.avg_logprob,'words':[{'word':w.word,'start_seconds':w.start,'end_seconds':w.end,'probability':w.probability} for w in s.words or []]})
    result['text']=''.join(s['text'] for s in result['segments']).strip();result['elapsed_seconds']=time.perf_counter()-started
    folder=_root(store,'transcripts');out=folder/(digest({'input':result['audio_sha256'],'model':identity,'args':args})[:20]+'.json');atomic_json(out,result);return {**result,'path':str(out),'sha256':file_sha256(out)}

def forced_align(store,args):
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    path=_input(store,args['path']);text=args.get('text')
    if not isinstance(text,str) or not text.strip():raise ValueError('Forced alignment requires supplied transcript text')
    model,identity=_model(store,args);pcm=_pcm16k(path);language=args.get('language','vi')
    tokenizer=Tokenizer(model.hf_tokenizer,model.model.is_multilingual,task='transcribe',language=language)
    tokens=tokenizer.encode(text);duration=len(pcm)/16000;chunk_seconds=28.;result_words=[];started=time.perf_counter()
    # A supplied segmentation binds text to actual long-form PTS. Without it,
    # one initial alignment pass allocates token spans using ASR timestamps,
    # but the subsequent forced path consumes the owner's transcript tokens.
    segments=args.get('segments')
    if segments is None and duration<=30:segments=[{'start_seconds':0.,'end_seconds':duration,'text':text}]
    elif segments is None:
        recognized=transcribe(store,{**args,'language':language});recognized_words=[w for s in recognized['segments'] for w in s['words']]
        supplied=text.split();observed=[w['word'].strip() for w in recognized_words]
        import difflib
        alignment=difflib.SequenceMatcher(a=[x.casefold().strip('.,!?') for x in supplied],b=[x.casefold().strip('.,!?') for x in observed],autojunk=False)
        anchors={}
        for a,b,size in alignment.get_matching_blocks():
            for k in range(size):anchors[a+k]=recognized_words[b+k]['start_seconds']
        if len(anchors)<2:raise ValueError('Long-form transcript has too few acoustic anchors; supply timestamped transcript segments')
        sample_indices=np.array(sorted(anchors));sample_times=np.array([anchors[i] for i in sample_indices]);estimated=np.interp(np.arange(len(supplied)),sample_indices,sample_times,left=0,right=duration)
        segments=[];start_word=0
        while start_word<len(supplied):
            start=max(0,float(estimated[start_word])-.5);stop_word=start_word+1
            while stop_word<len(supplied) and estimated[stop_word]-start<chunk_seconds-1:stop_word+=1
            end=min(duration,max(start+.1,float(estimated[min(stop_word,len(supplied)-1)])+.7))
            segments.append({'start_seconds':start,'end_seconds':end,'text':' '.join(supplied[start_word:stop_word])});start_word=stop_word
    if ' '.join(s['text'] for s in segments).split()!=text.split():raise ValueError('Segmented transcript differs from the supplied transcript')
    for segment in segments:
        start=float(segment['start_seconds']);end=float(segment['end_seconds'])
        if not 0<=start<end<=duration+.001 or end-start>30:raise ValueError('Forced-alignment segments require valid <=30-second acoustic windows')
        clip=pcm[int(round(start*16000)):int(round(end*16000))];features=model.feature_extractor(clip);frames=min(features.shape[-1],model.feature_extractor.nb_max_frames)
        encoded=model.encode(pad_or_trim(features));words=model.find_alignment(tokenizer,[tokenizer.encode(segment['text'])],encoded,[frames])[0]
        for word in words:
            a=max(start,start+float(word['start']));b=min(end,start+float(word['end']));result_words.append({'word':word['word'],'start_seconds':a,'end_seconds':max(a,b),'start_sample':int(round(a*16000)),'end_sample':int(round(max(a,b)*16000)),'token_probability':float(word['probability'])})
    monotonic=all(b['start_seconds']>=a['end_seconds']-.02 for a,b in zip(result_words,result_words[1:]));confidence=float(np.mean([w['token_probability'] for w in result_words])) if result_words else 0
    result={'task':'transcript_conditioned_alignment','method':'Whisper_cross_attention_dynamic_time_warping','text':text,'audio_sha256':file_sha256(path),'model_hash':identity,'alignment_clock_hz':16000,'duration_seconds':duration,'words':result_words,'segments':segments,'monotonic':monotonic,'mean_token_probability':confidence,'elapsed_seconds':time.perf_counter()-started,'status':'aligned' if monotonic and confidence>=float(args.get('minimum_probability',.1)) else 'mismatch'}
    folder=_root(store,'alignment');out=folder/(digest({'audio':result['audio_sha256'],'text':text,'model':identity,'args':args})[:20]+'.json');atomic_json(out,result);return {**result,'path':str(out),'sha256':file_sha256(out)}

def dispatch_audio_analysis(service,name,args):
    op=name.split('.',1)[1];producer={'features':features,'transcribe':transcribe,'forced_align':forced_align}[op]
    return _register(service,producer(service.store,args),op)

from pathlib import Path
import copy,datetime,hashlib,json,os,shutil,sys,time
from fractions import Fraction
import numpy as np
from imaginery.provenance import freeze_source,implementation_hash,file_sha256
from imaginery.store import atomic_json,ProjectStore
from imaginery.service import StudioService
from qualify_ocular_region_v051 import retained_audio,CAMERAS
from consume_oral_media_v051 import mux_audio,record
OUT=Path(__file__).resolve().parent
PARENT=OUT.parent
SOURCE=PARENT/'project'
PROJECT=OUT/'observation-project'
FPS=24
COUNT=45
DURATION=COUNT/FPS
EXPECTED=json.loads((PARENT/'implementation.json').read_text())['sha256']
def save(name,value):
 path=OUT/name
 if path.exists(): raise ValueError('Retain previous output: '+str(path))
 atomic_json(path,value)
def frozen():
 actual=implementation_hash()
 if actual != EXPECTED: raise ValueError('Application differs from authored correction implementation: '+actual)
 return actual
def main():
 frozen()
 parent_files={str(SOURCE/name):file_sha256(SOURCE/name) for name in ['project.json','history/undo.json'] if (SOURCE/name).is_file()}
 source=json.loads((SOURCE/'project.json').read_text())
 if PROJECT.exists(): raise ValueError('Use a fresh observation destination')
 PROJECT.mkdir()
 captured=freeze_source(source,SOURCE,PROJECT/'input')
 atomic_json(PROJECT/'project.json',captured['source'])
 save('capture.json',{k:v for k,v in captured.items() if k!='source'})
 settings={'width':384,'height':384,'spp':16,'batch_spp':8,'backend':'mitsuba','device':'cpu','threads':2,'seed':183,'max_depth':5,'denoise':False,'aov':False,'duration':DURATION,'fps':FPS,'start':0.,'keep_linear':True,'reconstruction':'off','temporal_samples':1}
 save('invocation.json',{'schema':'imaginery.corrected-normal-video-invocation.v1','recorded_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'implementation_sha256':EXPECTED,'runner':record(__file__),'source_project':str(SOURCE),'source_files':parent_files,'observation_project':str(PROJECT),'camera':CAMERAS['oblique'],'settings':settings,'frame_count':COUNT,'nominal_duration_rational':str(Fraction(COUNT,FPS)),'last_actual_sample_rational':str(Fraction(COUNT-1,FPS)),'body_end_seconds':1.8,'source_seed_before':source['seed'],'observation_seed':183,'effective_seed_schedule':'(183 + frame_index * 104729) modulo 4294967296','purpose':'raw native oblique motion demonstration of the explicit posed normal correction; not final character or rendering acceptance','python_executable':sys.executable,'environment':{k:os.environ.get(k) for k in ['PYTHONPATH','IMAGINERY_RENDER_THREADS','OMP_NUM_THREADS']}})
 service=StudioService(ProjectStore.open(PROJECT))
 try:
  observation=service.store.snapshot();observation['seed']=183
  service.call('source.replace',{'source':observation,'expected_revision':observation['revision']})
  service.call('camera.set',CAMERAS['oblique']);service.call('timeline.set',{'time':0.})
  observation=service.store.snapshot()
  save('observation-preservation.json',{'source_fields_exact_after_capture':{key:observation[key]==captured['source'][key] for key in ['actors','entities','materials','face_performances']},'allowed_changes':['camera','timeline.time','seed','revision'],'original_author_project_unchanged':parent_files=={str(SOURCE/name):file_sha256(SOURCE/name) for name in ['project.json','history/undo.json'] if (SOURCE/name).is_file()}})
  service.call('project.save')
  save('render-source.json',observation)
  started=time.monotonic()
  video=service.call('export.video',{'path':str(OUT/'native-oblique.mp4'),'settings':settings,'wait':True,'timeout':2700})
  save('video-export.json',video)
  print(json.dumps({'stage':'video-export','status':video['status'],'elapsed_seconds':time.monotonic()-started}),flush=True)
  if video['status'] not in {'completed','candidate'}: raise RuntimeError('Native video failed: '+str(video.get('error') or video['status']))
  native=Path(video.get('output_path') or video['result']['output_path'])
  audio=retained_audio(service.store.snapshot(),PROJECT)
  shutil.copyfile(audio,OUT/'original-speech.wav')
  mux=mux_audio(native,OUT/'original-speech.wav',OUT/'native-oblique-speech-review.mp4',DURATION)
  save('media-consumer.json',mux)
  if not mux['passed']: raise AssertionError('Actual stream/audio consumer failed')
  decoded=mux['decoded_native_video']
  expected=[float(Fraction(i,FPS)) for i in range(COUNT)]
  times=[row['time_seconds'] for row in decoded['frames']]
  checks={'frame_count':decoded['frame_count']==COUNT,'rational_presentation_times':times==expected,'last_sample_covers_body_end':times[-1]>=1.8,'source_audio_unchanged':file_sha256(audio)==file_sha256(OUT/'original-speech.wav'),'original_author_source_unchanged':parent_files=={str(SOURCE/name):file_sha256(SOURCE/name) for name in ['project.json','history/undo.json'] if (SOURCE/name).is_file()},'implementation_unchanged':frozen()==EXPECTED}
  save('source-clock.json',{'schema':'imaginery.corrected-normal-video-clock.v1','passed':all(checks.values()),'checks':checks,'frame_count':COUNT,'frames':[{'index':i,'source_time_rational':str(Fraction(i,FPS)),'source_time_seconds':expected[i],'presentation_pts':row['pts'],'presentation_time_base':row['time_base'],'decoded_rgb_sha256':row['rgb_sha256'],'native_seed':(183+i*104729)&0xffffffff} for i,row in enumerate(decoded['frames'])]})
  if not all(checks.values()): raise AssertionError('Video clock/preservation check failed')
  print(json.dumps({'stage':'media-consumer','passed':True,'frames':decoded['frame_count'],'audio_sample_offset':mux['decoded_pcm_correspondence']['peak_delay_samples'],'review_mp4':str(OUT/'native-oblique-speech-review.mp4')}),flush=True)
 except BaseException as error:
  save('failure.json',{'type':type(error).__name__,'message':str(error),'implementation_sha256':implementation_hash()})
  raise
 finally:service.manager.close()
if __name__=='__main__':main()

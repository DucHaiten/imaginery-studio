import argparse,json,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/'app'),str(root/'runtime/python')]
from imaginery.store import ProjectStore,atomic_json
from imaginery.jobs import RenderManager
p=argparse.ArgumentParser();p.add_argument('scenes',nargs='+');p.add_argument('--width',type=int,default=960);p.add_argument('--height',type=int,default=540);p.add_argument('--spp',type=int,default=48);p.add_argument('--label',default='refined-preview');p.add_argument('--tile-size',type=int,default=256);p.add_argument('--batch-spp',type=int,default=8);p.add_argument('--seed',type=int);args=p.parse_args()
m=RenderManager()
try:
 for name in args.scenes:
  s=ProjectStore.open(root/'projects'/name);settings={'width':args.width,'height':args.height,'spp':args.spp,'denoise':True,'batch_spp':args.batch_spp,'tile_size':args.tile_size}
  if args.seed is not None:settings['seed']=args.seed
  jid=m.submit(s.snapshot(),s.project_dir,settings);print(name,jid,flush=True);last=-1
  while True:
   j=m.status(jid);fraction=j.get('progress',{}).get('fraction',0);percentage=int(fraction*100)//10*10
   if percentage!=last:print(name,j['status'],percentage,'%',flush=True);last=percentage
   if j['status'] in ['completed','completed_stale','failed','cancelled']:break
   time.sleep(.25)
  j=m.wait(jid,timeout=30)
  folder=root/'evidence/scenes'/name;folder.mkdir(parents=True,exist_ok=True);atomic_json(folder/(args.label+'.json'),j)
  if j['status'] not in ['completed','completed_stale']:raise RuntimeError(json.dumps(j))
  import shutil
  shutil.copy2(j['result']['paths']['png'],folder/(args.label+'.png'))
  print(name,'DONE',j['result']['timing'],flush=True)
finally:m.close()

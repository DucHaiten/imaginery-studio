import argparse,json,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/'app'),str(root/'runtime/python')]
from imaginery.store import ProjectStore,atomic_json
from imaginery.video import export_video
p=argparse.ArgumentParser();p.add_argument('scene');p.add_argument('--width',type=int,default=960);p.add_argument('--height',type=int,default=540);p.add_argument('--spp',type=int,default=16);p.add_argument('--fps',type=int,default=30);p.add_argument('--duration',type=float,default=15);p.add_argument('--label',default='timeline');p.add_argument('--tile-size',type=int,default=1024);p.add_argument('--batch-spp',type=int,default=16);args=p.parse_args()
s=ProjectStore.open(root/'projects'/args.scene);out=root/'evidence/video'/args.scene/(args.label+'.mp4');out.parent.mkdir(parents=True,exist_ok=True)
last=[0]
def report(event):
 if time.monotonic()-last[0]>10 or event['completed']==event['total']:
  print(json.dumps(event),flush=True);last[0]=time.monotonic()
source=s.snapshot();atomic_json(out.with_suffix('.source.json'),source)
result=export_video(source,s.project_dir,out,{'width':args.width,'height':args.height,'spp':args.spp,'fps':args.fps,'duration':args.duration,'denoise':True,'aov':False,'batch_spp':args.batch_spp,'tile_size':args.tile_size},progress=report)
atomic_json(out.with_suffix('.json'),result);print(json.dumps({k:v for k,v in result.items() if k!='frames'}),flush=True)

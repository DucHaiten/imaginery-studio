from pathlib import Path
import json, numpy as np
from PIL import Image
from imaginery.renderer import _build, release_native_resources
import mitsuba as mi, drjit as dr
out=Path('/workspace/scratch/b20a889985af/jaw_diagnosis')
base=Path('/workspace/scratch/abbc1039cb88/ocular_run/attempt_e')
job=json.loads((base/'oblique-closed-native.json').read_text())['job']
snap=json.loads(Path(job['result']['paths']['snapshot']).read_text())
scene,audit,settings=_build(snap,job['project_dir'],{'width':480,'height':480,'spp':1,'denoise':False,'aov':False,'backend':'mitsuba','device':'cpu','threads':2})
dr.set_thread_count(2)
im=np.array(Image.open(base/'oblique-closed.png'))
# Locate local dark-line samples at five rows, plus sides as controls.
pixels=[]
for y,x0,x1 in [(340,380,420),(365,350,390),(390,325,365),(415,295,335),(440,265,305),(450,255,285)]:
 xs=np.arange(x0,x1); x=int(xs[np.argmin(im[y,xs,:3].mean(axis=1))]);pixels.extend([(x-4,y),(x,y),(x+4,y)])
rows=[]
for x,y in pixels:
 ray,_=scene.sensors()[0].sample_ray(0.,.5,mi.Point2f((x+.5)/480,(y+.5)/480),mi.Point2f(.5,.5))
 si=scene.ray_intersect(ray)
 row={'pixel':[x,y],'rgb8':im[y,x,:3].tolist(),'valid':bool(si.is_valid()[0])}
 if row['valid']:
  ng=np.array(si.n).reshape(3); ns=np.array(si.sh_frame.n).reshape(3); direction=-np.array(ray.d).reshape(3)
  row.update(part=si.shape[0].id(),primitive=int(si.prim_index[0]),position=np.array(si.p).reshape(3).tolist(),ng=ng.tolist(),ns=ns.tolist(),ng_to_eye=float(ng@direction),ns_to_eye=float(ns@direction),uv=np.array(si.uv).reshape(2).tolist(),wi=np.array(si.wi).reshape(3).tolist())
 rows.append(row)
(out/'native-picks.json').write_text(json.dumps({'snapshot':job['result']['paths']['snapshot'],'samples':rows},indent=2)+'\n')
for r in rows: print(json.dumps(r))
del scene
release_native_resources()

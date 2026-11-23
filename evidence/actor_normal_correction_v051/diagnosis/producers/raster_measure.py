from pathlib import Path
import json,numpy as np
from PIL import Image
from imaginery.renderer import _build,release_native_resources
import mitsuba as mi,drjit as dr
out=Path('/workspace/scratch/b20a889985af/jaw_diagnosis');base=Path('/workspace/scratch/abbc1039cb88/ocular_run/attempt_e');job=json.loads((base/'oblique-closed-native.json').read_text())['job']
y,x=np.mgrid[:480,:480];roi=(y>=325)&(y<460)&(x>=260)&(x<420)
rows=[]
for label,snapshot,png in [('original',Path(job['result']['paths']['snapshot']),base/'oblique-closed.png'),('posed_area_normals',out/'posed_area_normals/snapshot.json',out/'posed_area_normals/frame.png')]:
 s=json.loads(snapshot.read_text());scene,audit,settings=_build(s,job['project_dir'],{'width':480,'height':480,'spp':1,'denoise':False,'aov':False,'backend':'mitsuba','device':'cpu','threads':2});dr.set_thread_count(2)
 ray,_=scene.sensors()[0].sample_ray(0.,.5,mi.Point2f(((x.ravel()+.5)/480).astype(np.float32),((y.ravel()+.5)/480).astype(np.float32)),mi.Point2f(.5,.5));si=scene.ray_intersect(ray)
 shape=next(sh for sh in scene.shapes() if sh.id()=='["anatomical-specimen","anatomy"]');mask=np.array(si.shape==shape).reshape(480,480);valid=np.array(si.is_valid()).reshape(480,480);ng=np.sum(np.array(si.n)*-np.array(ray.d),axis=0).reshape(480,480);ns=np.sum(np.array(si.sh_frame.n)*-np.array(ray.d),axis=0).reshape(480,480)
 horizon=mask&valid&(ng>0)&(ns<=0);im=np.array(Image.open(png))[...,:3];black=np.max(im,axis=2)<=3
 rows.append({'case':label,'anatomy_pixels':int(mask.sum()),'front_geometry_back_shading_pixels':int(horizon.sum()),'jaw_roi_pixels':int((mask&roi).sum()),'jaw_roi_front_geometry_back_shading_pixels':int((horizon&roi).sum()),'jaw_roi_black_pixels_rgb_max_lte3':int((mask&roi&black).sum())})
 np.savez_compressed(out/(label+'-rays.npz'),anatomy=mask,geometric_to_eye=ng,shading_to_eye=ns,horizon=horizon,roi=roi)
 del scene
 release_native_resources()
(out/'raster-measurements.json').write_text(json.dumps({'roi':{'x_min':260,'x_max_exclusive':420,'y_min':325,'y_max_exclusive':460,'basis':'box surrounding the observed jaw/neck finding in the retained image; diagnosis only, no final quality threshold'},'cases':rows},indent=2)+'\n');print(json.dumps(rows,indent=2))

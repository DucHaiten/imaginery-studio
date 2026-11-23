from pathlib import Path
import json,copy,numpy as np,importlib.util
from imaginery.renderer import render_snapshot,release_native_resources,_runtime
from imaginery.authoring_geometry import _read
from imaginery.meshes import write_ply
import drjit as dr
out=Path('/workspace/scratch/b20a889985af/jaw_diagnosis');base=Path('/workspace/scratch/abbc1039cb88/ocular_run/attempt_e')
job=json.loads((base/'oblique-closed-native.json').read_text())['job'];snapshot=json.loads(Path(job['result']['paths']['snapshot']).read_text())
settings=json.loads((base/'oblique-closed-native.json').read_text())['settings'];settings['release_native_before_postprocess']=False
_runtime();dr.set_thread_count(2)
case='no_normal_map';s=copy.deepcopy(snapshot)
for m in s['materials'].values(): m.get('textures',{}).pop('normal',None)
r=render_snapshot(s,job['project_dir'],out/case,settings);print(case,r['status'],flush=True)
case='posed_area_normals';s=copy.deepcopy(snapshot);part=next(p for p in s['entities'][0]['geometry']['parts'] if p['id']=='anatomy');ar=_read({'path':part['path']},Path('/workspace'))
indices=np.asarray(part['actor_surface']['rest_vertex_indices'])
with np.load(out/'trace-arrays.npz') as a:
 normals=a['geometry_normals'][indices]
assert normals.shape==ar['normals'].shape
path=out/'posed-area-normals.ply';write_ply(path,ar['vertices'],ar['faces'],normals,ar['uv']);part['path']=str(path)
r=render_snapshot(s,job['project_dir'],out/case,settings);print(case,r['status'],flush=True)
release_native_resources()

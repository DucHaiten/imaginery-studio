from pathlib import Path
import copy,json,numpy as np
from imaginery.face_body_composition import compose_actor_rest
from imaginery.actors import deform_mesh,forward_kinematics
from imaginery.geometry_v050 import _normals
out=Path('/workspace/scratch/b20a889985af/jaw_diagnosis');base=Path('/workspace/scratch/abbc1039cb88/ocular_run/attempt_e');project=base/'project'
before=json.loads((base/'before-bind-source.json').read_text());after=json.loads((base/'authored-source.json').read_text());t=.5161795918367347
job=json.loads((base/'oblique-closed-native.json').read_text())['job'];snap=json.loads(Path(job['result']['paths']['snapshot']).read_text())
part=next(p for p in snap['entities'][0]['geometry']['parts'] if p['id']=='anatomy');corner=np.asarray(part['actor_surface']['rest_vertex_indices']);rows=json.loads((out/'native-picks.json').read_text())['samples'];dark=[r for r in rows if r['ns_to_eye']<0]
ids=np.unique(np.concatenate([corner[r['primitive']*3:r['primitive']*3+3] for r in dark]))
def posed(source,seconds):
 a=source['actors']['face-actor'];s=copy.deepcopy(source);s['timeline']['time']=seconds
 rest,receipt=compose_actor_rest(a,s,project);body=receipt['body_sample']
 d=deform_mesh(a['rest_mesh']['vertices'],a['rest_mesh']['faces'],a['rig'],a['skin'],body['pose'],normals=rest['normals'],morph_offsets=np.asarray(rest['vertices'])-np.asarray(a['rest_mesh']['vertices']),root_translation=body['root_translation'])
 return a,rest,receipt,d
ob,rb,cb,db=posed(before,t);oa,ra,ca,da=posed(after,t);o0,r0,c0,d0=posed(after,0)
p=np.asarray(da['vertices']);n=np.asarray(da['normals']);geom=_normals(p,np.asarray(da['faces']));restp=np.asarray(oa['rest_mesh']['vertices']);restn=np.asarray(oa['rest_mesh']['normals']);restgeom=_normals(restp,np.asarray(oa['rest_mesh']['faces']));vold=np.asarray(db['vertices']);nold=np.asarray(db['normals']);
def ang(a,b):return np.degrees(np.arccos(np.clip(np.sum(a*b,axis=-1),-1,1)))
body=ca['body_sample'];oldskin=json.loads((project/oa['oral_region']['rebind']['ocular_extension']['previous_preoral_skin']['path']).read_text())
# Evaluate old body skin at original stored vertices using the SAME FK palette, without changing source.
fk=forward_kinematics(oa['rig'],body['pose'],root_translation=body['root_translation']);palette=np.asarray([np.asarray(fk['world_matrices'][j['id']])@np.asarray(j['inverse_bind_matrix']) for j in oa['rig']['joints']]);oldcount=len(oldskin['weights']);oldindices=np.asarray(oldskin['joint_indices']);oldweights=np.asarray(oldskin['weights']);h=np.c_[restp[:oldcount],np.ones(oldcount)];preoralp=np.einsum('nk,nkij,nj->ni',oldweights,palette[oldindices],h)[:,:3]
summary={'time':t,'jaw_angle':ca['oral_control']['angle_deg'],'dark_sample_count':len(dark),'implicated_vertices':len(ids),'ocular_effect_max_position_m':float(np.abs(vold[ids]-p[ids]).max()),'ocular_effect_max_normal_component':float(np.abs(nold[ids]-n[ids]).max()),'rest_normal_vs_area_max_angle_deg':float(ang(restn[ids],restgeom[ids]).max()),'posed_skin_normal_vs_area_max_angle_deg':float(ang(n[ids],geom[ids]).max()),'preoral_skin_to_oral_max_position_m':float(np.abs(preoralp[ids]-p[ids]).max()),'vertices':[]}
with np.load(project/oa['oral_region']['support']['path']) as ar:
 print('support keys',ar.files)
 support={k:ar[k] for k in ar.files}
for vi in ids:
 i=int(vi); js=np.asarray(oa['skin']['joint_indices'])[i];ws=np.asarray(oa['skin']['weights'])[i]
 summary['vertices'].append({'id':i,'position_rest':restp[i].tolist(),'skin':{oa['skin']['joint_order'][int(j)]:float(w) for j,w in zip(js,ws) if w},'normal_rest':restn[i].tolist(),'normal_posed':n[i].tolist(),'normal_area_posed':geom[i].tolist(),'posed_skin_vs_area_deg':float(ang(n[i],geom[i])),'rest_vs_area_deg':float(ang(restn[i],restgeom[i]))})
np.savez_compressed(out/'trace-arrays.npz',vertices=p,normals=n,geometry_normals=geom,ids=ids,rest_vertices=restp,rest_normals=restn,faces=np.asarray(da['faces']))
(out/'geometry-trace.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps({k:v for k,v in summary.items() if k!='vertices'},indent=2));print(json.dumps(summary['vertices'][:5],indent=2))

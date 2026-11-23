"""Reproduce the C carrier diagnosis and bounded correction simulation.

Requires the complete retained attempt C folder identified by source-identities.json.
Reads its archived native source and independently decoded GLB; writes only stdout.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(HERE / 'analysis_support'))
parser = argparse.ArgumentParser()
parser.add_argument('--attempt', required=True)
args = parser.parse_args()
expected_inputs = json.loads((HERE / 'source-identities.json').read_text())
for name, record in expected_inputs['attempt_files'].items():
    path = Path(args.attempt) / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('The retained C input identity differs: ' + name)
for name, record in expected_inputs['application_files'].items():
    if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('The analysis application dependency differs: ' + name)

from pathlib import Path
import copy,json,numpy as np
from scipy.spatial.transform import Rotation
from pygltflib import GLTF2
import consume_ocular_region_v051 as c
from imaginery.actors import forward_kinematics,sample_motion,_hash
folder=Path(args.attempt).resolve();project=folder/'project'
s=json.loads((folder/'authored-source.json').read_text());actor=s['actors']['face-actor'];binding=actor['ocular_region'];previous=json.loads(c.oral._dependency(binding['rebind']['previous_actor'],project).read_text())
g=GLTF2().load(str(folder/'consumer-collar-diagnostic.glb'));node=next(i for i,n in enumerate(g.nodes) if (n.extras or {}).get('imaginery_entity_id')==actor['entity_id']);sk=g.skins[g.nodes[node].skin]
inverse=c.face._float_array(g,sk.inverseBindMatrices,'MAT4').reshape(-1,4,4).transpose(0,2,1);data=c.oral._arrays(actor['facial_composition']['deformation'],project);channels=c.face._channels(g,node,len(data['basis']));primitives=c._decoded_parts(g,actor,node)
oldparts={p['id']:p for p in previous['rest_mesh']['parts']};oldv=np.asarray(previous['rest_mesh']['vertices']);oldi=np.asarray(previous['skin']['joint_indices']);oldw=np.asarray(previous['skin']['weights']);oldrig=previous['rig'];head='joint_1';rig=copy.deepcopy(oldrig)
oldclip=previous['motions']['two-joint-return'];clip=copy.deepcopy(oldclip);records={};sourceeyes={}
for eye in binding['eyes']:
 side=eye['id'];part=oldparts[eye['sphere_part_id']];ids=np.arange(part['vertex_start'],part['vertex_start']+part['vertex_count']);sourceeyes[side]=(ids,oldv[ids]);rest=np.eye(4);rest[:3,3]=eye['centre_m'];parent=next(j for j in oldrig['joints'] if j['id']==head);local=np.linalg.inv(parent['rest_world_matrix'])@rest;jid='carrier-'+side
 joint={'id':jid,'parent':head,'role':'ocular_source_carrier','rest_position':eye['centre_m'],'rest_local_translation':local[:3,3].tolist(),'rest_local_rotation':Rotation.from_matrix(local[:3,:3]).as_quat().tolist(),'rest_world_matrix':rest.tolist(),'inverse_bind_matrix':np.linalg.inv(rest).tolist(),'limits_deg':{'min':[-180.]*3,'max':[180.]*3}}
 rig['joints'].append(joint);records[side]=joint
rig['identity']=_hash({k:v for k,v in rig.items() if k!='identity'});clip['target_rig_identity']=rig['identity']
fit_residual_max_m={}
def exactfit(side,pose,root):
 fk=forward_kinematics(oldrig,pose,root_translation=root);palette=np.asarray([np.asarray(fk['world_matrices'][j['id']])@j['inverse_bind_matrix'] for j in oldrig['joints']]);ids,x=sourceeyes[side];y=np.einsum('nk,nkij,nj->ni',oldw[ids],palette[oldi[ids]],np.c_[x,np.ones(len(x))])[:,:3];xm=x.mean(0);ym=y.mean(0);u,sv,vh=np.linalg.svd((x-xm).T@(y-ym));r=u@vh
 if np.linalg.det(r)<0:u[:,-1]*=-1;r=u@vh
 matrix=np.eye(4);matrix[:3,:3]=r.T;matrix[:3,3]=ym-xm@r
 fit_residual_max_m[side]=max(fit_residual_max_m.get(side,0.),float(np.linalg.norm(x@r+matrix[:3,3]-y,axis=1).max()))
 return matrix,np.asarray(fk['world_matrices'][head])
for frame,original in zip(clip['frames'],oldclip['frames']):
 for side,joint in records.items():
  fit,parent=exactfit(side,original['pose'],original.get('root_translation',[0,0,0]));world=fit@joint['rest_world_matrix'];local=np.linalg.inv(parent)@world
  frame['pose'][joint['id']]={'rotation':Rotation.from_matrix(Rotation.from_quat(joint['rest_local_rotation']).as_matrix().T@local[:3,:3]).as_quat().tolist(),'translation':(local[:3,3]-joint['rest_local_translation']).tolist()}
def clearance(tri,centre,radius):
 tri=np.asarray(tri,dtype=np.longdouble);p=np.asarray(centre,dtype=np.longdouble);a=tri[:,0];ab=tri[:,1]-a;ac=tri[:,2]-a;n=np.cross(ab,ac);nn=(n*n).sum(1);q=p-n*(((p-a)*n).sum(1)/nn)[:,None];v=(np.cross(q-a,ac)*n).sum(1)/nn;w=(np.cross(ab,q-a)*n).sum(1)/nn
 face=((q-p)**2).sum(1);face[(v<0)|(w<0)|(v+w>1)]=np.inf
 edge=np.roll(tri,-1,axis=1)-tri;t=np.clip(((p-tri)*edge).sum(2)/(edge*edge).sum(2),0,1);qp=tri+edge*t[:,:,None];squared=np.minimum(((qp-p)**2).sum(2).min(1),face);d=np.sqrt(squared)-radius
 return float(d.min()),int(d.argmin())
ancestry={lid['part_id']:c.oral._arrays(lid['ancestry'],project)['radial_fraction'] for e in binding['eyes'] for lid in e['lids']}
clock=json.loads((folder/'clock.json').read_text());times=sorted(set(clock['sample_times']+[.6,1.2]));summary={mode:{'minimum_clearance_m':1,'worst':None,'maximum_fit_centre_error_m':0,'maximum_fit_rotation_component_error':0} for mode in ['exact','four_original_keys']};negative=[]
for time in times:
 nodes=c.face._sample_nodes(g,channels,time);worlds=c.face._worlds(g,nodes);palette=np.asarray([np.linalg.inv(worlds[node])@worlds[j]@inverse[i] for i,j in enumerate(sk.joints)]);actual=c._posed_parts(g,channels,primitives,node,inverse,time);mweights=np.asarray(nodes[node].weights);oldsample=sample_motion(oldclip,oldrig,time);sample=sample_motion(clip,rig,time);fk=forward_kinematics(rig,sample['pose'],root_translation=sample['root_translation'])
 for eye in binding['eyes']:
  side=eye['id'];exact,_=exactfit(side,oldsample['pose'],oldsample['root_translation']);joint=records[side];baked=np.asarray(fk['world_matrices'][joint['id']])@joint['inverse_bind_matrix'];sphere=c._sphere(actual[eye['sphere_part_id']][np.unique(primitives[eye['sphere_part_id']]['faces'])]);restcentre=np.r_[eye['centre_m'],1.]
  for mode,matrix in [('exact',exact),('four_original_keys',baked)]:
   centre=(matrix@restcentre)[:3];summary[mode]['maximum_fit_centre_error_m']=max(summary[mode]['maximum_fit_centre_error_m'],float(np.linalg.norm(centre-(exact@restcentre)[:3])));summary[mode]['maximum_fit_rotation_component_error']=max(summary[mode]['maximum_fit_rotation_component_error'],float(np.max(abs(matrix[:3,:3]-exact[:3,:3]))))
   for lid in eye['lids']:
    name=lid['part_id'];part=primitives[name];morph=part['positions']+np.einsum('k,knj->nj',mweights,part['deltas']);native=morph@c.face.CONVERSION;headposed=(np.c_[morph,np.ones(len(morph))]@palette[1].T)[:,:3]@c.face.CONVERSION;carrierposed=(np.c_[native,np.ones(len(native))]@matrix.T)[:,:3];new=actual[name]+ancestry[name][:,None]*(carrierposed-headposed);distance,index=clearance(new[part['faces']],centre,sphere['enclosing_radius_m']);row={'time':time,'eye':side,'lid':name,'triangle':index,'clearance_m':distance}
    if distance<summary[mode]['minimum_clearance_m']:summary[mode].update(minimum_clearance_m=distance,worst=row)
    if distance<=0:negative.append({'mode':mode,**row})
simulation={'sample_times':times,'summary':summary,'negative':negative,'original_frame_times_and_pose_entries_preserved':all({k:v for k,v in new.items() if k!='pose'}=={k:v for k,v in old.items() if k!='pose'} and {k:v for k,v in new['pose'].items() if not k.startswith('carrier-')}==old['pose'] for old,new in zip(oldclip['frames'],clip['frames']))}
simulation['old_eye_skin_rigid_fit_max_m']=fit_residual_max_m


from trimesh.triangles import closest_point
from imaginery.ocular_carrier import append_source_carrier, migrate_source_carriers, validate_source_carriers

def constrained_closest(triangle, point):
    triangle = np.asarray(triangle, dtype=np.longdouble)
    point = np.asarray(point, dtype=np.longdouble)
    a, b, d = triangle
    ab, ac = b - a, d - a
    normal = np.cross(ab, ac)
    nn = normal @ normal
    projected = point - normal * ((point - a) @ normal) / nn
    v = np.cross(projected - a, ac) @ normal / nn
    w = np.cross(ab, projected - a) @ normal / nn
    barycentric = np.asarray([1 - v - w, v, w])
    candidates = []
    if np.all(barycentric >= 0):
        candidates.append((projected, barycentric))
    for first, last in ((0, 1), (1, 2), (2, 0)):
        edge = triangle[last] - triangle[first]
        fraction = np.clip((point - triangle[first]) @ edge / (edge @ edge), 0, 1)
        barycentric = np.zeros(3, dtype=np.longdouble)
        barycentric[first], barycentric[last] = 1 - fraction, fraction
        candidates.append((barycentric @ triangle, barycentric))
    selected = min(candidates, key=lambda row: np.linalg.norm(row[0] - point))
    return np.asarray(selected[0], dtype=float), np.asarray(selected[1], dtype=float)

bad_triangles = []
for seconds, side, part_id, triangle_id in (
        (.5161795918367347, 'right', 'ocular-right-upper-lid', 106),
        (1.3583673469387756, 'left', 'ocular-left-upper-lid', 70),
        (1.3583673469387756, 'left', 'ocular-left-lower-lid', 61)):
    actual = c._posed_parts(g, channels, primitives, node, inverse, seconds)
    eye = next(row for row in binding['eyes'] if row['id'] == side)
    sphere = c._sphere(actual[eye['sphere_part_id']][np.unique(primitives[eye['sphere_part_id']]['faces'])])
    ids = primitives[part_id]['faces'][triangle_id]
    triangle = actual[part_id][ids]
    centre, radius = sphere['centre'], sphere['enclosing_radius_m']
    constrained, barycentric = constrained_closest(triangle, centre)
    ordinary = closest_point(triangle[None], centre[None])[0]
    scales = []
    for scale in (1, 1000, 1000000):
        point = closest_point((triangle - centre)[None] * scale, np.zeros((1, 3)))[0] / scale
        scales.append({'coordinate_scale': scale, 'clearance_m': float(np.linalg.norm(point) - radius)})
    part = next(row for row in actor['rest_mesh']['parts'] if row['id'] == part_id)
    global_rows = ids + part['vertex_start']
    lid = next(row for row in eye['lids'] if row['part_id'] == part_id)
    rest_points = np.asarray(actor['rest_mesh']['vertices'])[global_rows]
    rest_closest, _ = constrained_closest(rest_points, eye['centre_m'])
    bad_triangles.append({'time_seconds': seconds, 'eye': side, 'part_id': part_id,
        'triangle': triangle_id, 'source_part_vertex_indices': ids.tolist(),
        'within_fixed_collar_prefix': triangle_id < lid['fixed_collar_triangle_count'],
        'posed_vertices_m': triangle.tolist(), 'sphere': {key: value.tolist() if isinstance(value, np.ndarray) else value for key, value in sphere.items()},
        'constrained_closest_m': constrained.tolist(), 'constrained_barycentric': barycentric.tolist(),
        'constrained_clearance_m': float(np.linalg.norm(constrained - centre) - radius),
        'trimesh_clearance_m': float(np.linalg.norm(ordinary - centre) - radius),
        'scaled_trimesh_clearances': scales,
        'vertex_clearances_m': (np.linalg.norm(triangle - centre, axis=1) - radius).tolist(),
        'source_rest_clearance_m': float(np.linalg.norm(rest_closest - eye['centre_m']) - eye['radius_m']),
        'skin_indices': np.asarray(actor['skin']['joint_indices'])[global_rows].tolist(),
        'skin_weights': np.asarray(actor['skin']['weights'])[global_rows].tolist()})

def ring_distance(points, centre, radius, source_indices):
    end = np.roll(points, -1, axis=0)
    edge = end - points
    fraction = np.clip(np.einsum('ij,ij->i', centre - points, edge) / np.einsum('ij,ij->i', edge, edge), 0, 1)
    points_on_edge = points + fraction[:, None] * edge
    edges = np.linalg.norm(points_on_edge - centre, axis=1) - radius
    vertices = np.linalg.norm(points - centre, axis=1) - radius
    worst_edge, worst_vertex = int(edges.argmin()), int(vertices.argmin())
    return {'minimum_edge_clearance_m': float(edges.min()),
        'minimum_vertex_clearance_m': float(vertices.min()),
        'worst_edge_source_vertices': [int(source_indices[worst_edge]), int(source_indices[(worst_edge + 1) % len(points)])],
        'worst_edge_fraction': float(fraction[worst_edge]),
        'worst_edge_closest_m': points_on_edge[worst_edge].tolist(),
        'worst_vertex_source_index': int(source_indices[worst_vertex]),
        'worst_vertex_position_m': points[worst_vertex].tolist()}

trace = c.oral._arrays(binding['source_provenance']['derived_source_arrays'], project)
boundary = []
for seconds in times:
    actual = c._posed_parts(g, channels, primitives, node, inverse, seconds)
    old_sample = sample_motion(oldclip, oldrig, seconds)
    for eye in binding['eyes']:
        side = eye['id']
        source_indices = trace[side + '_rim_representatives']
        points = actual['anatomy'][source_indices]
        sphere = c._sphere(actual[eye['sphere_part_id']][np.unique(primitives[eye['sphere_part_id']]['faces'])])
        fit, _ = exactfit(side, old_sample['pose'], old_sample['root_translation'])
        source_carrier_centre = (fit @ np.r_[eye['centre_m'], 1.])[:3]
        boundary.append({'time_seconds': seconds, 'eye': side,
            'source_rim_vertices_in_order': source_indices.tolist(),
            'original_rim_against_current_globe': ring_distance(points, sphere['centre'], sphere['enclosing_radius_m'], source_indices),
            'original_rim_against_instantaneous_source_carrier': ring_distance(points, source_carrier_centre, eye['radius_m'], source_indices),
            'current_globe_centre_m': sphere['centre'].tolist(),
            'instantaneous_source_carrier_centre_m': source_carrier_centre.tolist(),
            'centre_difference_m': float(np.linalg.norm(source_carrier_centre - sphere['centre']))})

source_skin = []
for eye in binding['eyes']:
    part = oldparts[eye['sphere_part_id']]
    rows = np.arange(part['vertex_start'], part['vertex_start'] + part['vertex_count'])
    def dense_summary(indices):
        dense = np.zeros((len(indices), len(previous['skin']['joint_order'])))
        for column in range(4):
            np.add.at(dense, (np.arange(len(indices)), oldi[indices, column]), oldw[indices, column])
        return {'minimum': dense.min(0).tolist(), 'maximum': dense.max(0).tolist(), 'mean': dense.mean(0).tolist()}
    source_skin.append({'eye': eye['id'], 'joint_order': previous['skin']['joint_order'],
        'original_eye': dense_summary(rows), 'original_rim': dense_summary(trace[eye['id'] + '_rim_representatives'])})

helper_rig = copy.deepcopy(previous['rig'])
helper_records = []
for eye in binding['eyes']:
    helper_rig, record = append_source_carrier(helper_rig, previous,
        {'source_eye_part_id': eye['sphere_part_id'], 'centre_m': eye['centre_m']},
        'joint_1', 'diagnostic-carrier-' + eye['id'])
    helper_records.append(record)
migration = migrate_source_carriers(previous, helper_rig, helper_records)
migrated_actor = {**copy.deepcopy(previous), 'rig': helper_rig,
    'pose': migration['pose'], 'motions': migration['motions']}
validation = validate_source_carriers(migrated_actor, previous, helper_records)
max_rotation = max_centre = 0.
for old_frame, new_frame in zip(oldclip['frames'], migrated_actor['motions']['two-joint-return']['frames']):
    before = forward_kinematics(oldrig, old_frame['pose'], root_translation=old_frame['root_translation'])
    after = forward_kinematics(helper_rig, new_frame['pose'], root_translation=new_frame['root_translation'])
    palette = np.asarray([np.asarray(before['world_matrices'][joint['id']]) @ joint['inverse_bind_matrix'] for joint in oldrig['joints']])
    for record in helper_records:
        rows = np.arange(record['source_vertex_start'], record['source_vertex_start'] + record['source_vertex_count'])
        original = oldv[rows]
        posed = np.einsum('nk,nkij,nj->ni', oldw[rows], palette[oldi[rows]], np.c_[original, np.ones(len(original))])[:, :3]
        fitted, _ = Rotation.align_vectors(posed - posed.mean(0), original - original.mean(0))
        wanted_centre = fitted.apply(np.asarray(record['centre_m']) - original.mean(0)) + posed.mean(0)
        observed = np.asarray(after['world_matrices'][record['joint_id']])
        max_rotation = max(max_rotation, float(np.max(abs(observed[:3, :3] - fitted.as_matrix()))))
        max_centre = max(max_centre, float(np.linalg.norm(observed[:3, 3] - wanted_centre)))
tampered = copy.deepcopy(migrated_actor)
tampered['motions']['two-joint-return']['frames'][1]['pose'][helper_records[0]['joint_id']]['translation'][0] += .0001
try:
    validate_source_carriers(tampered, previous, helper_records)
except ValueError as error:
    rejection = str(error)
else:
    raise AssertionError('Altered source carrier translation was admitted')
oracle = {'method': 'scipy Rotation.align_vectors on centered original skinned eye rows at every original body key',
    'validation': validation, 'maximum_rotation_component_error': max_rotation,
    'maximum_fitted_centre_error_m': max_centre, 'altered_carrier_translation_m': .0001,
    'altered_carrier_translation_rejected': True, 'rejection': rejection,
    'original_body_key_count': len(oldclip['frames']),
    'migrated_body_key_count': len(migrated_actor['motions']['two-joint-return']['frames'])}
output = {'schema': 'imaginery.ocular-carrier-diagnosis.v1',
    'scope': 'retained C geometry diagnosis and bounded carrier correction simulation; no rendered or complete-animation acceptance',
    'distance_method': 'long-double constrained plane projection plus all three clamped segments; compare original trimesh and coordinate-scaled trimesh',
    'bad_triangles': bad_triangles, 'source_skin': source_skin, 'original_boundary': boundary,
    'carrier_simulation': simulation, 'helper_oracle': oracle,
    'original_body_keys': [frame['time'] for frame in oldclip['frames']],
    'original_consumer_sample_times': clock['sample_times'],
    'missing_body_key_1_2_in_original_consumer': 1.2 not in clock['sample_times'],
    'carrier_geometry_simulation_uses_original_source_skin': True,
    'source_files_modified': False}
print(json.dumps(output, indent=2))


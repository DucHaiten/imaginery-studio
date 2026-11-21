#!/usr/bin/env python3
"""Precommit and render unseen views of a separate licensed truth scan.

The candidate reconstruction is neither loaded nor queried. These observations
may be opened only after the candidate implementation and geometry are sealed.
They validate new views of this scan, not the identity of an unrelated portrait.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import sys
import time


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();root=args.root.resolve();output=args.output.resolve()
    if output.exists():raise FileExistsError('A precommitted validation set is never overwritten')
    output.mkdir(parents=True)
    sys.path[:0]=[str(root/'app'),str(root/'runtime/python')]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    import numpy as np
    from imaginery.assets import import_model
    from imaginery.reconstruction import camera_model
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore,atomic_json,empty_project
    asset=root/'assets/library/models/lee_perry_smith'
    mesh=asset/'LeePerrySmith.glb';texture=asset/'Map-COL.jpg';license_path=asset/'LeePerrySmith_License.txt'
    rng=random.SystemRandom()
    strata=[(-78,-53,8,25),(18,33,-8,8),(101,127,5,23),(-159,-131,15,30),(-27,-12,28,40)]
    poses=[{'id':'fresh-'+str(index+1),'yaw_degrees':round(rng.uniform(a,b),6),
            'pitch_degrees':round(rng.uniform(c,d),6)} for index,(a,b,c,d) in enumerate(strata)]
    commitment={'schema':'imaginery.portrait-fresh-view-commitment/1','created_ns':time.time_ns(),
        'truth':{'mesh':str(mesh),'mesh_sha256':sha(mesh),'texture':str(texture),'texture_sha256':sha(texture),
                 'license':str(license_path),'license_sha256':sha(license_path)},
        'poses':poses,'selection':'Five fixed disjoint camera strata, one SystemRandom sample per stratum before observing any candidate score.',
        'criteria':{'min_silhouette_iou_each_view':.85,'max_landmark_rms_px':5},
        'scope':'Unseen rendered camera views of the independent Lee Perry-Smith scan; no ground truth is asserted for the unrelated original portrait.',
        'candidate_loaded':False,'candidate_geometry_supplied_to_truth_renderer':False,
        'validation_observations_may_influence_fitting':False,
        'source_files':{str(path.relative_to(root)):sha(path) for path in sorted((root/'app/imaginery').rglob('*.py'))}}
    atomic_json(output/'commitment.json',commitment)
    commitment_hash=sha(output/'commitment.json')
    print(json.dumps({'event':'precommitted','sha256':commitment_hash,'views':len(poses)}),flush=True)
    truth=output/'truth';record=import_model(mesh,truth,asset_id='independent-truth-scan')
    source=empty_project();source.update(entities=record['entities'],materials=record['materials'],assets=record['assets'])
    bounds=record['metadata']['bounds'];centre=(np.asarray(bounds['min'])+np.asarray(bounds['max']))*.5
    factor=.30/(bounds['max'][2]-bounds['min'][2])
    for entity in source['entities']:
        entity['scale']=[factor]*3;entity['position']=(-centre*factor).tolist()
    for material in source['materials'].values():
        material['base_color']=[1,1,1]
        material['textures']={'base_color':{'path':str(texture),'uv_scale':[1,-1],'uv_offset':[0,1]}}
        material['roughness']=.65
    source['environment']={'type':'constant','color':[1,1,1],'strength':.35}
    source['lights']=[{'id':'key','type':'point','position':[-.5,-.6,.7],'intensity':.4,'color':[1,1,1]}]
    service=StudioService(ProjectStore.create(truth,source=source));observations=[]
    try:
        for pose in poses:
            yaw=math.radians(pose['yaw_degrees']);pitch=math.radians(pose['pitch_degrees'])
            direction=np.array([math.sin(yaw)*math.cos(pitch),-math.cos(yaw)*math.cos(pitch),math.sin(pitch)])
            camera=camera_model({'projection':'orthographic','width':640,'height':480,
                'position':(direction*.8).tolist(),'target':[0,0,0],'fx':1350,'fy':1350,'cx':320,'cy':240})
            service.call('camera.set',{'patch':{**camera,'profile':'neutral','exposure':0}})
            job=service.call('render.start',{'wait':True,'timeout':180,'settings':{
                'width':640,'height':480,'spp':48,'batch_spp':8,'tile_size':512,'max_depth':10,
                'denoise':True,'aov':True,'backend':'mitsuba','device':'cpu'}})
            if job['status']!='completed':raise RuntimeError('Independent truth render did not complete: '+str(job))
            path=output/(pose['id']+'.png');shutil.copy2(Path(job['output_dir'])/'frame.png',path)
            observations.append({'id':pose['id'],'path':str(path),'sha256':sha(path),'role':'heldout',
                'camera':camera,'truth_job':job['id'],'truth_output':job['output_dir']})
            atomic_json(output/'rendered-observations.json',{'commitment_sha256':commitment_hash,
                'observations':observations,'complete':len(observations)==len(poses),'candidate_evaluated':False})
            print(json.dumps({'event':'truth-rendered','count':len(observations),'image_sha256':sha(path)}),flush=True)
    finally:service.manager.close()
    assert sha(output/'commitment.json')==commitment_hash


if __name__=='__main__':main()

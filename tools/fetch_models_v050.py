#!/usr/bin/env python3
"""Fetch exact reference/depth/speech models, or verify the retained package."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[1]


def digest(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def fetch(root,verify_only=False):
    root=Path(root).resolve()
    entries=[]
    for manifest in sorted(root.rglob('manifest.json')):
        files=json.loads(manifest.read_text()).get('files',[])
        files=[{'path':name,**value} for name,value in files.items()] if isinstance(files,dict) else files
        entries.extend((manifest.parent,item) for item in files)
    for manifest in sorted(root.rglob('provenance.json')):
        entries.extend((manifest.parent,{'path':item.get('file',item.get('path')),**item}) for item in json.loads(manifest.read_text()).get('files',[]))
    # Upstream payloads must exist before their deterministic derived mapping.
    entries.sort(key=lambda pair:not bool(pair[1].get('url') or pair[1].get('source')))
    results=[]
    for folder,item in entries:
        path=(folder/item['path']).resolve()
        if not path.is_relative_to(root.resolve()):raise ValueError('Model path escapes runtime/models')
        valid=path.is_file() and path.stat().st_size==item['bytes'] and digest(path)==item['sha256']
        if not valid and verify_only:raise ValueError('Model bytes are missing or changed: '+str(path))
        if not valid:
            url=item.get('url') or item.get('source')
            if url:
                with urlopen(Request(url,headers={'User-Agent':'Imaginery-Studio/0.5.0'}),timeout=60) as response:data=response.read()
            elif path.name=='face_map.json':
                source=(folder/'humanforge_faceMap.ts').read_text();mapping={}
                for name in ('vertex','weight','contour','reference'):
                    match=re.search(r'\b'+name+r':\s*\w+\.from\(\[([^]]+)\]\)',source)
                    if not match:raise ValueError('Pinned face correspondence source has no '+name)
                    convert=int if name in {'vertex','contour'} else float
                    mapping[name]=[convert(number.strip()) for number in match[1].split(',') if number.strip()]
                data=json.dumps(mapping).encode()
            else:raise ValueError('No pinned producer for model file '+str(path))
            if len(data)!=item['bytes'] or hashlib.sha256(data).hexdigest()!=item['sha256']:
                raise ValueError('Downloaded/derived model does not match the pinned identity: '+str(path))
            path.parent.mkdir(parents=True,exist_ok=True);temporary=path.with_name(path.name+'.download');temporary.write_bytes(data);temporary.replace(path)
        results.append({'path':str(path.relative_to(root)),'sha256':item['sha256'],'bytes':item['bytes']})
    return {'status':'verified','files':results,'bytes':sum(item['bytes'] for item in results)}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=ROOT/'runtime/models');parser.add_argument('--verify',action='store_true')
    args=parser.parse_args();result=fetch(args.root,args.verify);print(json.dumps({'status':result['status'],'files':len(result['files']),'bytes':result['bytes']}))

from pathlib import Path
import json,copy
from imaginery.provenance import freeze_source
from imaginery.store import atomic_json
from imaginery.snapshot import prepare_snapshot
from imaginery.renderer import render_snapshot,release_native_resources,_runtime
import drjit as dr
out=Path('/workspace/scratch/b20a889985af/jaw_diagnosis');base=Path('/workspace/scratch/abbc1039cb88/ocular_run/attempt_e');source=json.loads((base/'before-bind-source.json').read_text());record=json.loads((base/'oblique-closed-native.json').read_text());project=out/'oral-predecessor-project';project.mkdir(exist_ok=False)
cap=freeze_source(source,base/'project',project/'input');atomic_json(project/'capture.json',{k:v for k,v in cap.items() if k!='source'});s=cap['source'];s['camera'].update(record['camera']);atomic_json(project/'project.json',s)
_runtime();dr.set_thread_count(2)
for label,t in [('closed',record['time_seconds']),('neutral',0.)]:
 snap=prepare_snapshot(s,project,time=t);r=render_snapshot(snap,project,out/('oral-predecessor-'+label),record['settings']);print(label,r['status'],flush=True)
release_native_resources()

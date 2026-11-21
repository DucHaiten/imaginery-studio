"""Project-owned accepted deltas with deterministic lineage replay.

This adapter stores explicitly accepted authored canon and actor-subjective state.
It performs zero model calls and does not infer or decide physical world outcomes.
"""
from __future__ import annotations
import copy
from .store import digest

REDUCER_VERSION='accepted-delta/1'


def _initial(project_id):
    return {'schema_version':1,'project_id':project_id,'reducer_version':REDUCER_VERSION,
            'active_branch':'main','branches':{'main':{'parent':None,'parent_version':0,
              'parent_digest':digest([]),'version':0,'events':[]}}}


def _events(data,branch,limit=None,seen=None):
    seen=set() if seen is None else set(seen)
    if branch in seen:raise ValueError('Narrative branch ancestry cycle')
    seen.add(branch)
    try:b=data['branches'][branch]
    except KeyError:raise ValueError('Unknown narrative branch: '+str(branch))
    own=b['events'];limit=len(own) if limit is None else limit
    if type(limit) is not int or limit<0 or limit>len(own):raise ValueError('Invalid frozen parent version')
    inherited=_events(data,b['parent'],b['parent_version'],seen) if b.get('parent') else []
    if digest([e['event_hash'] for e in inherited])!=b['parent_digest']:raise ValueError('Frozen narrative ancestry changed')
    return inherited+own[:limit]


def _merge(target,patch):
    for key,value in patch.items():
        if value is None:target.pop(key,None)
        elif isinstance(value,dict):
            if not isinstance(target.get(key),dict):target[key]={}
            _merge(target[key],value)
        else:target[key]=copy.deepcopy(value)


def _payload(payload,project_id=None):
    if not isinstance(payload,dict) or payload.get('reducer_version')!=REDUCER_VERSION:raise ValueError('Event uses an unavailable narrative reducer')
    if not isinstance(payload.get('event_id'),str) or not payload['event_id']:raise ValueError('Narrative event needs a stable nonempty event_id')
    if not isinstance(payload.get('project_id'),str) or not payload['project_id'] or project_id is not None and payload['project_id']!=project_id:raise ValueError('Narrative event project binding mismatch')
    if payload.get('kind') not in {'authored_canon','subjective'}:raise ValueError('Event kind has no accepted reducer')
    if not isinstance(payload.get('delta'),dict):raise ValueError('Narrative delta must be an object')
    if payload['kind']=='subjective':
        if not isinstance(payload.get('actor_id'),str) or not payload['actor_id']:raise ValueError('Subjective event needs a stable actor_id')
        refs=payload.get('stimulus_refs',[])
        if not isinstance(refs,list) or not all(isinstance(x,str) and x for x in refs):raise ValueError('Stimulus references require stable string IDs')
    digest(payload)  # Reject nonfinite or unserializable accepted state.


def validate_narrative(data,project_id=None):
    if not data:return {'branches':0,'accepted_events':0,'model_calls':0,'scope':'no accepted narrative state'}
    if not isinstance(data,dict) or data.get('schema_version')!=1 or data.get('reducer_version')!=REDUCER_VERSION:raise ValueError('Unsupported narrative schema/reducer')
    if not isinstance(data.get('project_id'),str) or not data['project_id'] or project_id is not None and data['project_id']!=project_id:raise ValueError('Narrative project binding mismatch')
    branches=data.get('branches')
    if not isinstance(branches,dict) or not branches or data.get('active_branch') not in branches:raise ValueError('Active narrative branch missing')
    count=0
    for name,b in branches.items():
        if not isinstance(name,str) or not name or not isinstance(b,dict):raise ValueError('Invalid narrative branch')
        if not isinstance(b.get('events'),list) or type(b.get('version')) is not int or b['version']!=len(b['events']):raise ValueError('Narrative version disagrees with accepted deltas')
        if type(b.get('parent_version')) is not int or b['parent_version']<0:raise ValueError('Invalid frozen parent version')
        if b.get('parent') is None:
            if name!='main' or b['parent_version']!=0 or b.get('parent_digest')!=digest([]):raise ValueError('Invalid root narrative branch')
        elif not isinstance(b['parent'],str) or b['parent'] not in branches:raise ValueError('Narrative parent does not exist')
        previous=b['parent_digest']
        for event in b['events']:
            if not isinstance(event,dict):raise ValueError('Invalid narrative event envelope')
            payload=event.get('payload');_payload(payload,data['project_id'])
            if event.get('previous_hash')!=previous or event.get('event_hash')!=digest({'previous':previous,'payload':payload}):raise ValueError('Narrative event chain integrity failed')
            previous=event['event_hash'];count+=1
    for name in branches:
        events=_events(data,name);ids=[event['payload']['event_id'] for event in events]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate event identity in a narrative lineage')
    return {'branches':len(branches),'accepted_events':count,'model_calls':0,
            'reducer_version':REDUCER_VERSION,'project_id':data['project_id'],
            'physical_outcome_authority':'not implemented by this narrative adapter'}


def replay(data,branch=None,project_id=None):
    validate_narrative(data,project_id=project_id)
    if not data:return {'canon':{},'subjective':{},'version':0,'model_calls':0,'reducer_version':REDUCER_VERSION}
    branch=branch or data['active_branch'];state={'canon':{},'subjective':{}}
    events=_events(data,branch)
    for event in events:
        payload=event['payload']
        if payload['kind']=='authored_canon':_merge(state['canon'],payload['delta'])
        else:_merge(state['subjective'].setdefault(payload['actor_id'],{}),payload['delta'])
    state.update(branch=branch,version=data['branches'][branch]['version'],accepted_lineage_events=len(events),
                 lineage_digest=digest([e['event_hash'] for e in events]),reducer_version=REDUCER_VERSION,project_id=data['project_id'],model_calls=0)
    return state


def apply_event(data,request,project_id):
    if request.get('project_id',project_id)!=project_id:raise ValueError('Narrative request project binding mismatch')
    if request.get('reducer_version',REDUCER_VERSION)!=REDUCER_VERSION:raise ValueError('Narrative request reducer version is unavailable')
    data=copy.deepcopy(data or _initial(project_id));validate_narrative(data,project_id)
    branch=request.get('branch',data['active_branch'])
    if branch not in data['branches']:raise ValueError('Unknown narrative branch')
    kind=request.get('kind','authored_canon')
    if kind not in {'authored_canon','subjective'}:raise ValueError('Physical world outcomes require an EngineHost outcome adapter; narrative cannot assert them')
    payload={'event_id':request.get('event_id'),'kind':kind,'delta':copy.deepcopy(request.get('delta')),'reducer_version':REDUCER_VERSION,'project_id':project_id}
    if kind=='subjective':payload.update(actor_id=request.get('actor_id'),stimulus_refs=copy.deepcopy(request.get('stimulus_refs',[])))
    _payload(payload,project_id)
    b=data['branches'][branch]
    for event in _events(data,branch):
        if event['payload']['event_id']==payload['event_id']:
            if event['payload']!=payload:raise ValueError('Narrative event ID reused for different content')
            return data
    if type(request.get('expected_version')) is not int or request['expected_version']!=b['version']:raise ValueError('Narrative version conflict')
    previous=b['events'][-1]['event_hash'] if b['events'] else b['parent_digest']
    b['events'].append({'payload':payload,'previous_hash':previous,'event_hash':digest({'previous':previous,'payload':payload})})
    b['version']+=1;validate_narrative(data,project_id)
    return data


def create_branch(data,request,project_id):
    if request.get('project_id',project_id)!=project_id:raise ValueError('Narrative request project binding mismatch')
    data=copy.deepcopy(data or _initial(project_id));validate_narrative(data,project_id)
    name=request.get('name');parent=request.get('parent',data['active_branch'])
    if not isinstance(name,str) or not name or name in data['branches']:raise ValueError('Narrative branch needs a new nonempty name')
    if parent not in data['branches']:raise ValueError('Narrative parent does not exist')
    b=data['branches'][parent]
    if type(request.get('expected_version')) is not int or request['expected_version']!=b['version']:raise ValueError('Narrative version conflict')
    inherited=_events(data,parent)
    data['branches'][name]={'parent':parent,'parent_version':b['version'],'parent_digest':digest([e['event_hash'] for e in inherited]),'version':0,'events':[]}
    if type(request.get('activate',True)) is not bool:raise ValueError('Narrative branch activate must be boolean')
    if request.get('activate',True):data['active_branch']=name
    validate_narrative(data,project_id)
    return data

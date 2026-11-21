"""Observer and ManualPlay input ownership separate from authored source."""
from __future__ import annotations
import copy
import math
import re
from .store import digest
from .enginehost import EngineHost

class SessionController:
    def __init__(self,service):
        self.service=service;self.mode='authoring';self.world_id=None;self.actor_id='studio-player';self.camera=copy.deepcopy(service.store.source['camera']);self.eye_offset=.775;self.last_input=None;self.closed=False;self.input_events={}

    def state(self):return {'mode':self.mode,'world_id':self.world_id,'actor_id':self.actor_id if self.world_id else None,'camera':copy.deepcopy(self.camera),'authored_revision':self.service.store.source['revision'],'last_input':self.last_input}

    def set_mode(self,args):
        mode=args['mode']
        if mode not in {'authoring','observer','play'}:raise ValueError('Unknown input ownership mode')
        if mode==self.mode:return self.state()
        if self.world_id:
            EngineHost(self.service.store).dispatch('world.close',{'world_id':self.world_id});self.world_id=None
        self.camera=copy.deepcopy(self.service.store.source['camera'])
        if mode=='play':
            source=self.service.store.snapshot();self.actor_id=args.get('actor_id','studio-player');bodies=copy.deepcopy(source['entities'])
            if not any(e['id']==self.actor_id for e in bodies):
                position=list(self.camera['position']);position[2]-=self.eye_offset
                bodies.append({'id':self.actor_id,'kind':'capsule','position':position,'params':{'radius':.22,'height':1.31},'mass_kg':0})
            settings={**copy.deepcopy(args.get('world',{})),'bodies':bodies};settings.setdefault('game',copy.deepcopy(source.get('game',{})))
            state=EngineHost(self.service.store).create(settings);self.world_id=state['world_id']
        self.mode=mode;self.closed=False;self.input_events={};self.last_input=None;return self.state()

    def input(self,args):
        if self.mode=='authoring':raise ValueError('Authoring input uses ordinary source commands')
        kind=args.get('kind','move')
        if kind not in {'move','orbit','dolly','pan','rise','interact'}:raise ValueError('Unknown session input kind')
        dx=float(args.get('x',0));dy=float(args.get('y',0));speed=float(args.get('distance_m',.22))
        if not all(math.isfinite(v) for v in (dx,dy,speed)) or speed<=0:raise ValueError('Session input requires finite coordinates and a positive distance')
        event_id=args.get('event_id');request_hash=digest(args)
        if event_id is not None:
            if not isinstance(event_id,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',event_id):raise ValueError('Invalid session event identity')
            accepted=self.input_events.get(event_id)
            if accepted is not None:
                if accepted['request_hash']!=request_hash:raise ValueError('Session event ID reused with different input')
                return copy.deepcopy(accepted['result'])
        before=digest(self.service.store.snapshot());camera=self.camera
        position=list(camera['position']);target=list(camera['target']);direction=[target[i]-position[i] for i in range(3)];distance=max(.001,math.sqrt(sum(x*x for x in direction)))
        norm=math.hypot(direction[0],direction[1]) or 1.;forward=[direction[0]/norm,direction[1]/norm,0];right=[forward[1],-forward[0],0]
        if kind=='orbit':
            yaw=math.atan2(direction[1],direction[0])-dx*.006;pitch=max(-1.45,min(1.45,math.asin(max(-1,min(1,direction[2]/distance)))-dy*.006))
            camera['target']=[position[0]+distance*math.cos(pitch)*math.cos(yaw),position[1]+distance*math.cos(pitch)*math.sin(yaw),position[2]+distance*math.sin(pitch)];result={'look_changed':True}
        elif kind=='interact':
            if self.mode!='play':raise ValueError('Observer does not own game interactions')
            result=EngineHost(self.service.store).dispatch('world.interact',{'world_id':self.world_id,'entity_id':self.actor_id,'target_id':args['target_id'],'action':args['action'],'event_id':event_id})
        else:
            if kind=='dolly':shift=[v*dx*speed for v in forward]
            elif kind=='rise':shift=[0,0,dy*speed]
            elif kind=='pan':shift=[(-right[i]*dx-forward[i]*dy)*.008 for i in range(3)]
            else:shift=[(right[i]*dx+forward[i]*dy)*speed for i in range(3)]
            new=[position[i]+shift[i] for i in range(3)]
            if self.mode=='play':
                host=EngineHost(self.service.store);state=host.dispatch('world.state',{'world_id':self.world_id});body=state['bodies'][self.actor_id]['position'];end=[body[i]+shift[i] for i in range(3)]
                result=host.dispatch('world.navigate',{'world_id':self.world_id,'entity_id':self.actor_id,'target':end,'cell_m':.05,'margin_m':0.,'event_id':args.get('event_id')})
                actual=result['state']['bodies'][self.actor_id]['position'];delta=[actual[i]-body[i] for i in range(3)];new=[position[i]+delta[i] for i in range(3)]
            else:result={'observer_displacement':shift}
            delta=[new[i]-position[i] for i in range(3)];camera['position']=new;camera['target']=[target[i]+delta[i] for i in range(3)]
        if digest(self.service.store.snapshot())!=before:raise RuntimeError('View/Play input changed authored source')
        self.last_input={'kind':kind,'source_unchanged':True,'result':result};state=self.state()
        if event_id is not None:self.input_events[event_id]={'request_hash':request_hash,'result':copy.deepcopy(state)}
        return state

    def snapshot(self,args=None):
        if self.mode=='play':result=EngineHost(self.service.store).dispatch('world.snapshot',{'world_id':self.world_id,**(args or {})});source=result['source'];basis=result['world_state']['state_hash']
        else:source=self.service.store.snapshot();basis=digest(source)
        if self.mode!='authoring':source['camera']=copy.deepcopy(self.camera)
        return {'source':source,'owner':self.mode,'owner_basis':basis,'authored_revision':self.service.store.source['revision']}

    def close(self):
        if self.world_id:EngineHost(self.service.store).dispatch('world.close',{'world_id':self.world_id});self.world_id=None
        self.closed=True

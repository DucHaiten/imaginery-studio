"""Bounded semantic composition and explicit finite goal expansion.

Planning returns an executable candidate, never an execution or adequacy proof.
Every selected method comes from an actual provider body and an admitted typed
signature. Unknown meanings remain prerequisites. The space planner translates
a structured room programme into the existing geometry and native access solver;
it does not claim to interpret unrestricted prose or replace domain algorithms.
"""
from __future__ import annotations

import copy
import heapq
import itertools
import json
import math
from pathlib import Path
import time
import uuid

from .store import atomic_json, digest
from .provenance import file_sha256

SCHEMA='imaginery.semantic-composition/1'
GOAL_SCHEMA='imaginery.required-goal/1'
CONTRACT_FIELDS=('denotation','type','units','frame','clock','information','state','subject','port')
ADMITTED_STATES={'BODY_IMPLEMENTED','SCOPED_ROUTABLE_PENDING_REUSE','QUALIFIED_NORMAL_REUSE'}


def _finite(value,name,minimum=0):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<minimum:
        raise ValueError(name+' must be a finite nonnegative number')
    return float(value)


def _bounded(value,name,default,maximum):
    value=default if value is None else value
    if type(value) is not int or not 1<=value<=maximum:raise ValueError(name+' is outside the finite admitted range')
    return value


def _owned(value):
    # Reject NaN/Inf and objects whose mutable implementation has hidden reads.
    return json.loads(json.dumps(value,allow_nan=False))


def _variable(value):
    return isinstance(value,str) and value.startswith('?') and len(value)>1


def _substitute(value,bindings):
    if _variable(value):return copy.deepcopy(bindings.get(value,value))
    if isinstance(value,dict):return {k:_substitute(v,bindings) for k,v in value.items()}
    if isinstance(value,list):return [_substitute(v,bindings) for v in value]
    return value


def _unbound(value):
    if _variable(value):return True
    if isinstance(value,dict):return any(_unbound(v) for v in value.values())
    if isinstance(value,list):return any(_unbound(v) for v in value)
    return False


def _unify(pattern,actual,bindings):
    if _variable(pattern):
        if pattern in bindings:return bindings[pattern]==actual
        bindings[pattern]=copy.deepcopy(actual);return True
    if isinstance(pattern,dict):
        return isinstance(actual,dict) and all(k in actual and _unify(v,actual[k],bindings) for k,v in pattern.items())
    if isinstance(pattern,list):
        return isinstance(actual,list) and len(pattern)==len(actual) and all(_unify(a,b,bindings) for a,b in zip(pattern,actual))
    return pattern==actual


def applicability(actual,required,*,bindings=None):
    """Three-valued entailment of one owned fact against one typed requirement."""
    bindings=copy.deepcopy(bindings or {});false=[];unknown=[]
    if not isinstance(actual,dict) or not isinstance(required,dict):raise ValueError('Typed contracts must be objects')
    for key,needed in required.items():
        if key=='domain':
            domain=actual.get('domain')
            if not isinstance(domain,dict):unknown.append('domain');continue
            for side in ('min','max'):
                if side not in needed:continue
                if side not in domain:unknown.append('domain.'+side);continue
                observed=domain[side];bound=needed[side]
                if _variable(bound):
                    if not _unify(bound,observed,bindings):false.append('domain.'+side)
                else:
                    _finite(abs(observed),'domain bound');_finite(abs(bound),'domain bound')
                    # The whole supplied domain must lie inside the admitted one.
                    if side=='min' and observed<bound or side=='max' and observed>bound:false.append('domain.'+side)
            continue
        if key=='automation_level':
            observed=actual.get(key)
            if observed is None:unknown.append(key)
            elif type(observed) is not int or type(needed) is not int or observed<needed:false.append(key)
            continue
        if key=='information' and isinstance(needed,list):
            observed=actual.get(key)
            if not isinstance(observed,list):unknown.append(key)
            elif not set(needed)<=set(observed):false.append(key)
            continue
        if key not in actual or actual[key]=='UNKNOWN':unknown.append(key);continue
        if not _unify(needed,actual[key],bindings):false.append(key)
    return {'truth':'FALSE' if false else 'UNKNOWN' if unknown else 'TRUE',
            'false':false,'unknown':unknown,'bindings':bindings}


def _validate_value(value,contract):
    typ=contract.get('type');numeric=None
    if typ=='scalar':
        numeric=[value]
    elif typ=='vector':
        if not isinstance(value,list) or len(value)!=contract.get('size'):raise ValueError('Owned fact vector shape differs from its contract')
        numeric=value
    elif typ=='boolean' and type(value) is not bool:raise ValueError('Owned fact is not boolean')
    elif typ=='string' and not isinstance(value,str):raise ValueError('Owned fact is not text')
    elif typ=='object' and not isinstance(value,dict):raise ValueError('Owned fact is not an object')
    elif typ not in {'scalar','vector','boolean','string','object'}:raise ValueError('Unsupported finite fact type')
    if numeric is not None:
        domain=contract.get('domain',{})
        for number in numeric:
            if isinstance(number,bool) or not isinstance(number,(int,float)) or not math.isfinite(number):raise ValueError('Owned numeric facts must be finite')
            if 'min' in domain and number<domain['min'] or 'max' in domain and number>domain['max']:raise ValueError('Owned value violates its declared domain')


def _fact_key(contract):return digest(contract)


def _output_checks(path,contract):
    checks=[];typ=contract.get('type')
    if typ in {'scalar','vector'}:
        checks.append({'path':path,'finite':True})
        if typ=='vector':checks.append({'path':path,'shape':[contract['size']]})
        elif contract.get('domain'):checks.append({'path':path,**contract['domain']})
    return checks


class CapabilityPlanner:
    def __init__(self,store):self.store=store

    def _providers(self):
        from .capabilities import CapabilityRegistry
        available=CapabilityRegistry(self.store).list()['providers'];result=[]
        for provider in available:
            provider=_owned(provider)
            path=provider.get('implementation_path') or provider.get('path')
            actual=self.store.resolve(path) if path else None
            provider['actual_body_sha256']=file_sha256(actual) if actual and actual.is_file() else None
            provider['actual_body_valid']=bool(provider.get('implementation_hash') and provider['actual_body_sha256']==provider['implementation_hash'])
            result.append(provider)
        return result

    @staticmethod
    def _signature(provider):
        signature=provider.get('semantic_signature')
        return signature if isinstance(signature,dict) else None

    @staticmethod
    def _member(provider):
        member={k:copy.deepcopy(provider.get(k)) for k in ('id','implementation_hash','actual_body_sha256','state','semantic_signature','cost')}
        # Reuse observations can strengthen the same admitted provider during a
        # task. The query asks eligibility, not the cosmetic state label. A
        # revoked/unqualified state remains distinct and invalidates membership.
        if member['state'] in ADMITTED_STATES:member['state']='ADMITTED_FOR_DECLARED_PROFILE'
        return member

    def _query(self,need,providers):
        members=[]
        for provider in providers:
            signature=self._signature(provider)
            if not signature:continue
            for output in signature.get('outputs',{}).values():
                contract=output.get('contract',{})
                # Query all potentially applicable alternatives, including an
                # unknown/invalid body; their presence must not become invisible.
                relevant=all(k not in contract or _variable(contract[k]) or _variable(need[k]) or contract[k]==need[k]
                             for k in ('denotation','type','subject','port') if k in need)
                if relevant:members.append(self._member(provider));break
        members.sort(key=lambda x:(x['id'],x.get('implementation_hash') or ''))
        return {'definition':copy.deepcopy(need),'membership':members,'complete':True,
                'empty':not members,'membership_sha256':digest(members)}

    def plan(self,request):
        request=_owned(request);providers=self._providers();facts=request.get('facts',[]);goals=request.get('goals',[])
        if not isinstance(goals,list) or not goals or not all(isinstance(g,dict) for g in goals):raise ValueError('Semantic planning requires explicit typed goal contracts')
        if not isinstance(facts,list):raise ValueError('Owned facts must be a finite list')
        limits=request.get('limits',{});max_expansions=_bounded(limits.get('max_expansions'),'expansion budget',10000,200000)
        max_joins=_bounded(limits.get('max_joins'),'join budget',100000,2000000)
        max_bytes=_bounded(limits.get('max_bytes'),'memory budget',8000000,128000000)
        seconds=_finite(limits.get('max_seconds',10),'search duration',.001)
        max_cost=_finite(limits.get('max_cost',1000000),'aggregate cost cap')
        allowed=set(request.get('allowed_effects',[]));owned={};fact_ids=set()
        for fact in facts:
            if not isinstance(fact,dict) or not isinstance(fact.get('id'),str) or fact['id'] in fact_ids or 'value' not in fact:
                raise ValueError('Each owned input needs a unique ID and actual value')
            contract=fact.get('contract',{})
            if any(k not in contract for k in CONTRACT_FIELDS) or _unbound(contract):raise ValueError('Owned facts need complete meaning, information and occurrence/port binding')
            _validate_value(fact['value'],contract);fact_ids.add(fact['id'])
            key=_fact_key(contract)
            if key in owned and owned[key]['value']!=fact['value']:raise ValueError('One semantic fact cannot contain conflicting owned values')
            owned[key]={'contract':contract,'value':fact['value'],'fact_id':fact['id'],'producer':None}
        methods=[];unknown=[];rejected=[]
        for provider in providers:
            signature=self._signature(provider)
            if not signature:continue
            issue=[];undetermined=[]
            if not provider['actual_body_valid']:issue.append('actual implementation bytes unavailable or changed')
            if provider.get('state') not in ADMITTED_STATES:issue.append('provider is not admitted for normal routing')
            if not isinstance(signature.get('inputs'),dict) or not isinstance(signature.get('outputs'),dict) or not signature.get('outputs'):
                undetermined.append('missing typed input/output signature')
            effects=signature.get('effects')
            if not isinstance(effects,list):undetermined.append('unknown effect footprint')
            elif not set(effects)<=allowed:issue.append('effects outside the owner grant')
            if 'effects' in provider and effects!=provider['effects']:issue.append('signature and provider effect declarations differ')
            cost=signature.get('cost',provider.get('cost'))
            if cost is None:undetermined.append('unknown cost under the hard cap')
            else:
                try:cost=_finite(cost,'method cost')
                except ValueError as exc:issue.append(str(exc))
            for output in signature.get('outputs',{}).values():
                if any(key not in output.get('contract',{}) for key in CONTRACT_FIELDS):undetermined.append('incomplete output semantics')
            for descriptor in signature.get('inputs',{}).values():
                if any(key not in descriptor for key in CONTRACT_FIELDS):undetermined.append('incomplete input semantics')
            if issue:rejected.append({'provider':provider['id'],'truth':'FALSE','reasons':issue});continue
            if undetermined:unknown.append({'provider':provider['id'],'truth':'UNKNOWN','prerequisites':undetermined});continue
            methods.append((provider,signature,cost))
        # Backward closure discovers required inputs even when no real method is
        # available. It is independent of the set of already produced facts.
        queries={};requirements=[];seen_needs=set();need_queue=list(goals)
        while need_queue and len(seen_needs)<max_joins:
            need=need_queue.pop(0);key=digest(need)
            if key in seen_needs:continue
            seen_needs.add(key);queries[key]=self._query(need,providers)
            if any(applicability(f['contract'],need)['truth']=='TRUE' for f in owned.values()):continue
            requirements.append(need)
            for provider,signature,cost in methods:
                for output in signature['outputs'].values():
                    bindings={}
                    # Unify output variables with the desired occurrence first.
                    compatible=True
                    for field,want in need.items():
                        actual=output['contract'].get(field)
                        if field=='domain':continue
                        if actual is None:continue
                        if not _unify(actual,want,bindings):compatible=False;break
                    if compatible:
                        need_queue.extend(_substitute(x,bindings) for x in signature['inputs'].values())
        started=time.monotonic();counter=itertools.count();queue=[(0.,next(counter),owned,[],frozenset())]
        visited={};expansions=0;joins=0;memory=len(json.dumps(owned));best=owned;best_steps=[];best_missing=goals
        reason='finite_search_exhausted';winning=None
        def matching(available,goal):
            return next((key for key,value in sorted(available.items()) if applicability(value['contract'],goal)['truth']=='TRUE'),None)
        while queue:
            if expansions>=max_expansions or joins>=max_joins or memory>max_bytes or time.monotonic()-started>seconds:
                reason='search_budget_exhausted';break
            cost,_,available,steps,chosen=heapq.heappop(queue)
            key=digest({'facts':{k:v['producer'] for k,v in available.items()},'chosen':sorted(chosen)})
            if key in visited and visited[key]<=cost:continue
            visited[key]=cost;expansions+=1
            missing=[g for g in goals if matching(available,g) is None]
            if len(missing)<len(best_missing):best,best_steps,best_missing=available,steps,missing
            if not missing:winning=(cost,available,steps);break
            for provider,signature,method_cost in methods:
                total=cost+method_cost
                if not math.isfinite(total) or total>max_cost:continue
                assignments=[({}, {})]
                for port,required in signature['inputs'].items():
                    next_assignments=[]
                    for bindings,inputs in assignments:
                        for fact_key,fact in available.items():
                            joins+=1
                            if joins>max_joins:break
                            match=applicability(fact['contract'],required,bindings=bindings)
                            if match['truth']=='TRUE':next_assignments.append((match['bindings'],{**inputs,port:fact_key}))
                        if joins>max_joins:break
                    assignments=next_assignments
                    if not assignments or joins>max_joins:break
                for bindings,inputs in assignments:
                    outputs={port:_substitute(value,bindings) for port,value in signature['outputs'].items()}
                    if _unbound(outputs):continue
                    occurrence=digest({'provider':provider['id'],'body':provider['implementation_hash'],'bindings':bindings,'inputs':inputs})[:24]
                    if occurrence in chosen:continue
                    addition={_fact_key(value['contract']):(port,value) for port,value in outputs.items()}
                    if not set(addition)-set(available):continue
                    sid='compose_'+occurrence;arguments={};dependencies=set()
                    for port,fact_key in inputs.items():
                        fact=available[fact_key]
                        arguments[port]=copy.deepcopy(fact.get('reference',fact.get('value')))
                        if fact['producer']:dependencies.add(fact['producer'])
                    augmented=copy.deepcopy(available);checks=[]
                    for fact_key,(port,output) in addition.items():
                        if fact_key in augmented:continue
                        result_path=output.get('path','output.'+port)
                        augmented[fact_key]={'contract':output['contract'],'reference':{'$result':sid+'.'+result_path},
                                             'producer':sid,'provider':provider['id'],'body':provider['implementation_hash']}
                        checks.extend(_output_checks(result_path,output['contract']))
                    step={'id':sid,'operation':provider['id'],'args':arguments,'depends_on':sorted(dependencies),
                          'checks':checks,'semantic_binding':{'inputs':inputs,'outputs':outputs,
                                                           'implementation_hash':provider['implementation_hash']},'required':True}
                    next_steps=steps+[step];memory+=len(json.dumps(augmented))+len(json.dumps(step))
                    heapq.heappush(queue,(total,next(counter),augmented,next_steps,chosen|{occurrence}))
        if winning:
            cost,final,steps=winning;status='planned';missing=[]
        else:cost=None;final,steps=best,best_steps;status='unsolved';missing=best_missing
        closure=[]
        selected={step['operation'] for step in steps}
        for provider in providers:
            if provider['id'] in selected:closure.append(self._member(provider))
        result={'schema':SCHEMA,'status':status,'request':request,'request_sha256':digest(request),
                'steps':steps,'goal_bindings':[{'goal':g,'fact':matching(final,g)} for g in goals],
                'required_inputs_and_goals':requirements,'remaining':missing,'unknown':unknown,'rejected':rejected,
                'cost':cost,'cost_claim':'minimum declared finite cost among admitted complete plans' if winning else None,
                'query_witnesses':list(queries.values()),'selected_providers':closure,
                'facts_sha256':digest(facts),'statistics':{'expansions':expansions,'joins':joins,'retained_bytes_upper_bound':memory,
                    'elapsed_seconds':time.monotonic()-started},'reason':'complete_plan' if winning else reason,
                'scope':'Finite typed composition candidate. Every output and affected goal still requires actual normal-route qualification.',
                'not_a_general_unsat_proof':not bool(winning)}
        folder=self.store.project_dir/'history'/'semantic-plans';folder.mkdir(parents=True,exist_ok=True)
        result['plan_path']=str(folder/(uuid.uuid4().hex+'.json'));atomic_json(result['plan_path'],result)
        return result

    def revalidate(self,plan,facts=None):
        if plan.get('schema')!=SCHEMA or digest(plan['request'])!=plan['request_sha256']:raise ValueError('Semantic plan input basis changed')
        path=Path(plan.get('plan_path','')).resolve();folder=(self.store.project_dir/'history'/'semantic-plans').resolve()
        if not path.is_relative_to(folder) or not path.is_file() or json.loads(path.read_text())!=plan:
            raise ValueError('Semantic plan differs from the owned retained planning record')
        providers=self._providers();current={p['id']:p for p in providers};body_changes=[];query_changes=[]
        for selected in plan.get('selected_providers',[]):
            provider=current.get(selected['id'])
            if not provider or not provider['actual_body_valid'] or any(provider.get(k)!=selected.get(k) for k in ('implementation_hash','semantic_signature')):
                body_changes.append(selected['id'])
        for witness in plan['query_witnesses']:
            now=self._query(witness['definition'],providers)
            if now['membership_sha256']!=witness['membership_sha256']:query_changes.append({'before':witness,'current':now})
        fact_changed=digest(plan['request']['facts'] if facts is None else facts)!=plan['facts_sha256']
        functional=not body_changes and not fact_changed
        return {'status':'valid' if functional and not query_changes else 'stale',
                'valid_for_dispatch':functional and not query_changes,'functional_valid':functional,
                'selection_current':not query_changes,'body_changes':body_changes,'query_changes':query_changes,'facts_changed':fact_changed}


def expand_requirements(facts,rules,*,inventory_complete=True,max_facts=4096,max_joins=50000):
    """Finite Horn worklist with exact joins and extensional negative queries."""
    facts=_owned(facts);rules=_owned(rules);output={digest(f):f for f in facts};derivations=[];queries=[];unknown=[];joins=0
    produced={head['predicate'] for rule in rules for head in rule.get('then',[])}
    for rule in rules:
        if not rule.get('id') or not rule.get('version'):raise ValueError('Every requirement rule needs an immutable identity and version')
        if any(pattern.get('predicate') in produced for pattern in rule.get('unless',[])):
            raise ValueError('Negative requirement queries must target the complete extensional inventory, not recursive conclusions')
    changed=True
    while changed:
        changed=False;snapshot=list(output.items())
        for rule in rules:
            assignments=[({},[])]
            for pattern in rule.get('when',[]):
                fresh=[]
                for binding,premises in assignments:
                    for identity,fact in snapshot:
                        joins+=1
                        if joins>max_joins:return {'status':'budget','facts':list(output.values()),'derivations':derivations,'queries':queries,'unknown':unknown,'joins':joins}
                        trial=copy.deepcopy(binding)
                        if _unify(pattern,fact,trial):fresh.append((trial,premises+[identity]))
                assignments=fresh
            for binding,premises in assignments:
                denied=False;basis=[]
                for pattern in rule.get('unless',[]):
                    query=_substitute(pattern,binding)
                    if _unbound(query):raise ValueError('A negative inventory query must be fully occurrence-bound')
                    members=sorted(identity for identity,fact in snapshot if _unify(query,fact,{}))
                    witness={'definition':query,'members':members,'complete':bool(inventory_complete),'empty':not members}
                    if witness not in queries:queries.append(witness)
                    basis.append(witness)
                    if not inventory_complete:unknown.append({'rule':rule['id'],'query':query,'reason':'inventory completeness unknown'});denied=True
                    elif members:denied=True
                if denied:continue
                for pattern in rule.get('then',[]):
                    conclusion=_substitute(pattern,binding)
                    if _unbound(conclusion):raise ValueError('Requirement rules may not invent unbound facts')
                    identity=digest(conclusion)
                    if identity in output:continue
                    if len(output)>=max_facts:return {'status':'budget','facts':list(output.values()),'derivations':derivations,'queries':queries,'unknown':unknown,'joins':joins}
                    output[identity]=conclusion;changed=True
                    derivations.append({'conclusion':identity,'rule_id':rule['id'],'rule_version':rule['version'],
                                        'premises':premises,'binding':binding,'negative_queries':basis})
    return {'status':'unknown' if unknown else 'expanded','facts':list(output.values()),'derivations':derivations,
            'queries':queries,'unknown':unknown,'joins':joins}


class GoalPlanner:
    """Structured room-count discovery, actual domain dispatch and current review."""
    def __init__(self,store):self.store=store

    def discover(self,request,*,persist=True):
        request=_owned(request);text=request.get('owner_text');goal=request.get('goal',{})
        if not isinstance(text,str) or not text.strip():raise ValueError('Preserve the original owner text before goal discovery')
        span=goal.get('source_span',[0,len(text)])
        if not isinstance(span,list) or len(span)!=2 or not all(type(x) is int for x in span) or not 0<=span[0]<span[1]<=len(text):raise ValueError('Goal source span does not bind the retained owner text')
        mode=goal.get('mode','GenerativeCreation')
        if mode not in {'GenerativeCreation','ObservationalReconstruction','Hybrid'}:raise ValueError('Goal field needs an explicit evidence/creation mode')
        unresolved=[];steps=[];requirements=[];priors=[];programme=[]
        if goal.get('domain')!='space':unresolved.append({'kind':'unsupported_semantic_class','goal':goal,'source_span':span})
        else:
            count=_bounded(goal.get('room_count'),'required room count',None,64)
            layout=goal.get('layout_id','planned_layout')
            if not isinstance(layout,str) or not layout:raise ValueError('Layout identity must be explicit text')
            supplied=copy.deepcopy(goal.get('programme',[]))
            if not isinstance(supplied,list) or len(supplied)>count:raise ValueError('Room programme exceeds the owner-required count')
            identities=set()
            for item in supplied:
                if not isinstance(item.get('id'),str) or item['id'] in identities:raise ValueError('Programme room identities must be distinct')
                identities.add(item['id']);programme.append(item)
            if mode=='GenerativeCreation':
                serial=1
                while len(programme)<count:
                    rid='room_'+str(serial);serial+=1
                    if rid in identities:continue
                    identities.add(rid);programme.append({'id':rid,'size':[3.,4.]})
                    priors.append({'field':rid+'.size','value':[3.,4.],'mode':'GenerativeCreation',
                                   'version':'rectangular-room-prior/1','seed':0,
                                   'rationale':'Generic metric room reserve for a creative field without supplied dimensions; not a measurement.'})
                args={k:copy.deepcopy(goal[k]) for k in ('bounds','adjacency','wall_height_m','wall_thickness_m','door_width_m','door_height_m','actor_radius_m','actor_height_m','entrances') if k in goal}
                args.update(layout_id=layout,programme=programme)
                producer='space.generate'
            else:
                image=goal.get('image')
                if not image or not ('calibration' in goal or 'meters_per_pixel' in goal):
                    unresolved.append({'kind':'missing_observed_evidence','required':['raw_floorplan','metric_calibration'],'source_span':span})
                    args=None
                else:
                    source=self.store.resolve(image)
                    if not source.is_file():raise ValueError('Observed floorplan input is absent')
                    args={k:copy.deepcopy(goal[k]) for k in ('image','calibration','meters_per_pixel','wall_threshold','max_door_gap_px','min_room_area_px') if k in goal}
                    args['layout_id']=layout;producer='space.from_floorplan'
                if mode=='Hybrid':unresolved.append({'kind':'hybrid_creative_fields_require_explicit_contract','source_span':span})
            required_ids=[item['id'] for item in programme] if mode=='GenerativeCreation' else []
            facts=[{'predicate':'required_room','room':rid,'layout':layout} for rid in required_ids]
            rules=[{'id':'room-physical-access','version':'1','when':[{'predicate':'required_room','room':'?room','layout':'?layout'}],
                    'then':[{'predicate':'required_floor','room':'?room','layout':'?layout'},
                            {'predicate':'required_walls','room':'?room','layout':'?layout'},
                            {'predicate':'required_access','room':'?room','layout':'?layout'}]}]
            expanded=expand_requirements(facts,rules)
            requirements=[{'id':digest(f)[:24],**f} for f in expanded['facts']]
            requirements.append({'id':'room_count','predicate':'required_room_count','count':count,'layout':layout})
            if args is not None:
                steps=[{'id':'space_produce','operation':producer,'args':args,'required':True,
                        'checks':[{'path':'committed','equals':True},{'path':'layout.rooms','shape':[count]}]},
                       {'id':'space_validate','operation':'space.validate','args':{'layout_id':layout},
                        'depends_on':['space_produce'],'required':True,
                        'checks':[{'path':'status','equals':'pass'},{'path':'room_count','equals':count},
                                  {'path':'reachable_room_count','equals':count}]}]
        result={'schema':GOAL_SCHEMA,'owner_text':text,'request':request,'owner_text_sha256':digest(text),
                'request_sha256':digest(request),'source_span':span,'mode':mode,'requirements':requirements,
                'steps':steps,'unresolved':unresolved,'priors':priors,'status':'discovered' if not unresolved else 'requires_inquiry',
                'coverage':{'complete_for_supported_contract':not unresolved,'required_count':len(requirements),
                            'provider_availability_used_to_define_requirements':False},
                'scope':'Structured finite spatial programme only; unrestricted interpretation and other domain planners remain open.'}
        if persist:
            folder=self.store.project_dir/'history'/'goal-discovery';folder.mkdir(parents=True,exist_ok=True)
            result['discovery_path']=str(folder/(uuid.uuid4().hex+'.json'));atomic_json(result['discovery_path'],result)
        return result

    def assess(self,discovery):
        if discovery.get('schema')!=GOAL_SCHEMA or digest(discovery['request'])!=discovery['request_sha256'] or digest(discovery['owner_text'])!=discovery['owner_text_sha256']:
            raise ValueError('Retained owner goal or discovery contract changed')
        canonical=self.discover(discovery['request'],persist=False)
        if any(discovery.get(k)!=canonical.get(k) for k in ('owner_text','mode','requirements','unresolved','steps','coverage')):
            raise ValueError('Required goal coverage differs from the independently expanded owner contract')
        source=self.store.snapshot();entities={e['id']:e for e in source['entities']};checks=[];connectivity={}
        from .snapshot import prepare_snapshot
        from .space_tools import measure_connectivity
        for requirement in discovery['requirements']:
            layout=source.get('spaces',{}).get(requirement['layout']);rooms={r['id']:r for r in layout.get('rooms',[])} if layout else {}
            predicate=requirement['predicate'];room=rooms.get(requirement.get('room'));passed=False
            if predicate=='required_room_count':passed=len(rooms)==requirement['count']
            elif predicate=='required_room':passed=room is not None
            elif predicate=='required_floor':passed=bool(room and room.get('floor_entity_id') in entities)
            elif predicate=='required_walls':passed=bool(room and room.get('wall_entity_ids') and all(eid in entities for eid in room['wall_entity_ids']))
            elif predicate=='required_access' and layout:
                if layout['id'] not in connectivity:
                    dangling=sorted({rid for portal in layout.get('portals',[]) for rid in (portal.get('room_a'),portal.get('room_b')) if rid is not None and rid not in rooms})
                    if dangling:
                        connectivity[layout['id']]={'status':'invalid_source','unreachable_rooms':sorted(rooms),
                            'dangling_room_ids':dangling,'native_executed':False,
                            'reason':'Current portal topology references removed room occurrences.'}
                    else:
                        connectivity[layout['id']]=measure_connectivity(prepare_snapshot(source,self.store.project_dir),layout,self.store.project_dir)
                measured=connectivity[layout['id']]
                passed=bool(room and measured['status']=='pass' and room['id'] not in measured['unreachable_rooms'])
            checks.append({'requirement_id':requirement['id'],'predicate':predicate,'passed':passed,
                           'current_membership':sorted(rooms),'source_revision':source['revision']})
        passed=bool(checks) and all(c['passed'] for c in checks) and not discovery['unresolved']
        return {'status':'passed' if passed else 'incomplete','passed':passed,'checks':checks,'connectivity':connectivity,
                'remaining':[c for c in checks if not c['passed']]+copy.deepcopy(discovery['unresolved']),
                'required_count':len(discovery['requirements']),'source_sha256':digest(source),
                'scope':'Current actual structured space geometry and native room access; no broader whole-product claim.'}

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
import re
import time
import uuid

from .store import atomic_json, digest
from .provenance import file_sha256
from .file_lock import exclusive_file_lock

SCHEMA='imaginery.semantic-composition/1'
GOAL_SCHEMA='imaginery.required-goal/1'
CONTRACT_FIELDS=('denotation','type','units','frame','clock','information','state','subject','port')
ADMITTED_STATES={'BODY_IMPLEMENTED','SCOPED_ROUTABLE_PENDING_REUSE','QUALIFIED_NORMAL_REUSE'}
SI_DIMENSIONS={
    '1':{},'unitless':{},'m':{'length':1},'s':{'time':1},'kg':{'mass':1},
    'A':{'current':1},'K':{'temperature':1},'mol':{'amount':1},'cd':{'luminosity':1},
    'N':{'mass':1,'length':1,'time':-2},'Pa':{'mass':1,'length':-1,'time':-2},
    'J':{'mass':1,'length':2,'time':-2},'W':{'mass':1,'length':2,'time':-3},'Hz':{'time':-1}}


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
    elif typ=='array':
        shape=contract.get('shape');dtype=contract.get('dtype','number')
        if not isinstance(shape,list) or not 1<=len(shape)<=4 or any(type(n) is not int or n==0 or n < -1 for n in shape):
            raise ValueError('Owned array needs a bounded-rank shape with -1 only for variable extent')
        if dtype not in {'number','integer'}:raise ValueError('Owned array dtype must be number or integer')
        numeric=[]
        def walk(item,axis):
            if axis==len(shape):
                if dtype=='integer' and type(item) is not int:raise ValueError('Owned array needs integer elements')
                numeric.append(item)
                if len(numeric)>1000000:raise ValueError('Owned array exceeds the finite element budget')
                return ()
            if not isinstance(item,list) or (shape[axis]!=-1 and len(item)!=shape[axis]):
                raise ValueError('Owned array shape differs from its contract')
            child_shapes=[walk(child,axis+1) for child in item]
            if child_shapes and any(part!=child_shapes[0] for part in child_shapes):raise ValueError('Owned array must be rectangular')
            return (len(item),)+(child_shapes[0] if child_shapes else ())
        walk(value,0)
    elif typ=='boolean' and type(value) is not bool:raise ValueError('Owned fact is not boolean')
    elif typ=='string' and not isinstance(value,str):raise ValueError('Owned fact is not text')
    elif typ=='object' and not isinstance(value,dict):raise ValueError('Owned fact is not an object')
    elif typ not in {'scalar','vector','array','boolean','string','object'}:raise ValueError('Unsupported finite fact type')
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


def _si_dimensions(units):
    """Parse only admitted SI symbols; no silent conversion of non-SI values."""
    if not isinstance(units,str) or not units.strip():raise ValueError('Structured synthesis needs declared SI units')
    units=units.strip()
    if units in SI_DIMENSIONS:return copy.deepcopy(SI_DIMENSIONS[units])
    parts=re.split(r'([*/])',units);result={};sign=1
    for part in parts:
        if part in {'*','/'}:sign=1 if part=='*' else -1;continue
        match=re.fullmatch(r'(kg|mol|unitless|Hz|Pa|cd|m|s|A|K|N|J|W|1)(?:\^(-?[0-9]+))?',part.strip())
        if not match:raise ValueError('Unit scale/conversion is not admitted by the finite SI compiler: '+units)
        power=int(match.group(2) or 1)
        if abs(power)>8:raise ValueError('Unit exponent exceeds the finite SI compiler profile')
        for name,amount in SI_DIMENSIONS[match.group(1)].items():result[name]=result.get(name,0)+sign*power*amount
    return {name:amount for name,amount in result.items() if amount}


def compile_synthesis_need(goals,facts,need):
    """Construct a ToolSpec from an owned typed need, without inventing an oracle.

    The caller supplies public observations and a separate withheld split, not
    source code or a solved expression. Input shape/units/frame/domain come from
    the owned facts, and the output meaning comes from the original required
    goal. No bound is inferred from a handful of example values.
    """
    allowed={'operation','goal_index','input_facts','public_examples','validation_cases','grammar','limits','assumptions','meaning'}
    if not isinstance(need,dict) or set(need)-allowed:raise ValueError('Unknown structured synthesis need field')
    index=need.get('goal_index',0)
    if type(index) is not int or not 0<=index<len(goals):raise ValueError('Structured synthesis must bind an exact required goal')
    goal=copy.deepcopy(goals[index]);operation=need.get('operation')
    if not isinstance(operation,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]+',operation):raise ValueError('Structured need requires a stable operation identity')
    by_id={fact['id']:fact for fact in facts};bindings=need.get('input_facts')
    if not isinstance(bindings,dict) or not bindings:raise ValueError('Structured synthesis needs exact owned input fact bindings')
    def descriptor(contract,*,input_value=False):
        if any(key not in contract for key in CONTRACT_FIELDS) or _unbound(contract):raise ValueError('Structured synthesis semantics are incomplete')
        if contract['state'] not in {'immutable','stateless','static'}:raise ValueError('Stateful synthesis requires a separately admitted state/effect profile')
        if not isinstance(contract['information'],list) or 'public' not in contract['information']:
            raise ValueError('Synthesis terminals require actual public information provenance')
        if contract['type'] not in {'scalar','vector'}:raise ValueError('Structured arithmetic synthesis requires scalar or finite vector facts')
        result={'kind':contract['type'],'dimensions':_si_dimensions(contract['units']),
                'frame':None if contract['frame'] in {'none','scalar'} else contract['frame'],
                'clock':None if contract['clock'] in {'none','static'} else contract['clock'],'information':'public'}
        if contract['type']=='vector':result['size']=contract.get('size',3)
        if input_value:
            if not isinstance(contract.get('domain'),dict) or not {'min','max'}<=set(contract['domain']):
                raise ValueError('Owned input is missing its bounded public domain; example extrema are not a domain proof')
            result['domain']=copy.deepcopy(contract['domain'])
        elif 'domain' in contract:result['domain']=copy.deepcopy(contract['domain'])
        return result
    inputs={};signature_inputs={};actual_bindings={}
    for port,identity in bindings.items():
        if not isinstance(port,str) or not port.isidentifier() or identity not in by_id:raise ValueError('Structured need references an unavailable input fact')
        fact=by_id[identity];_validate_value(fact['value'],fact['contract'])
        inputs[port]=descriptor(fact['contract'],input_value=True);signature_inputs[port]=copy.deepcopy(fact['contract'])
        actual_bindings[port]=copy.deepcopy(fact['value'])
    meaning=need.get('meaning','constant_mass_average_force' if goal['denotation'] in {'average_force','constant_mass_average_force'} else
                     'instantaneous_force' if goal['denotation'] in {'instantaneous_force','instantaneous_net_force'} else 'typed_arithmetic')
    spec={'id':operation,'meaning':meaning,'inputs':inputs,'output':descriptor(goal),'required_inputs':list(inputs),
          'grammar':copy.deepcopy(need.get('grammar',{'operations':['add','sub','mul','div','neg','dot','norm','select_lt'],'constants':['zero','one']})),
          'limits':copy.deepcopy(need.get('limits',{'max_nodes':9,'max_candidates':500000,'max_seconds':30})),
          'assumptions':copy.deepcopy(need.get('assumptions',{})),
          'semantic_signature':{'inputs':signature_inputs,'outputs':{'value':{'contract':goal,'path':'output.value'}},
                                'effects':[],'cost':1,'cost_profile':'one declared tool invocation; not a measured latency optimum'}}
    if not isinstance(need.get('public_examples'),list) or not isinstance(need.get('validation_cases'),list):
        raise ValueError('Missing public constraints or independent validation observations remain required inquiry')
    from .synthesis import normalize_spec
    spec=normalize_spec(spec)
    return {'request':{'spec':spec,'training_cases':copy.deepcopy(need['public_examples']),
                       'validation_cases':copy.deepcopy(need['validation_cases'])},
            'normal_input':actual_bindings,'goal_index':index,
            'scope':'Automatically compiled finite typed need; physical assumptions and heldout adequacy remain explicit.'}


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
            expected_dependencies=provider.get('semantic_dependency_hashes',{})
            provider['actual_semantic_dependency_hashes']={path:file_sha256(self.store.resolve(path)) if self.store.resolve(path).is_file() else None for path in expected_dependencies}
            provider['actual_body_valid']=bool(provider.get('implementation_hash') and provider['actual_body_sha256']==provider['implementation_hash'] and provider['actual_semantic_dependency_hashes']==expected_dependencies)
            result.append(provider)
        return result

    @staticmethod
    def _signature(provider):
        signature=provider.get('semantic_signature')
        return signature if isinstance(signature,dict) else None

    @staticmethod
    def _member(provider):
        member={k:copy.deepcopy(provider.get(k)) for k in ('id','implementation_hash','actual_body_sha256','state','semantic_signature','semantic_dependency_hashes','cost')}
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

    def plan(self,request,*,_allow_synthesis=True):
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
        if not winning and _allow_synthesis and request.get('synthesis_needs'):
            attempts=[];qualified=False
            if not isinstance(request['synthesis_needs'],list):raise ValueError('Structured synthesis needs must be a finite list')
            from .synthesis import SynthesisFactory
            from .capabilities import CapabilityRegistry
            for need in request['synthesis_needs']:
                if not isinstance(need,dict):raise ValueError('A structured synthesis need must be an object')
                index=need.get('goal_index',0)
                if type(index) is int and 0<=index<len(goals) and goals[index] not in missing:continue
                bindings=need.get('input_facts',{})
                used_ids=set(bindings.values()) if isinstance(bindings,dict) else set()
                input_contracts=sorted([{'id':fact['id'],'contract':fact['contract']} for fact in facts if fact['id'] in used_ids],key=lambda value:value['id'])
                attempt_key=digest({'need':need,'goals':goals,'input_contracts':input_contracts})
                folder=self.store.project_dir/'history'/'semantic-synthesis';folder.mkdir(parents=True,exist_ok=True)
                path=folder/(attempt_key+'.json')
                with exclusive_file_lock(folder/(attempt_key+'.lock')):
                    if path.is_file():attempt=json.loads(path.read_text())
                    else:
                        try:
                            compiled=compile_synthesis_need(goals,facts,need)
                            if need['operation'] in CapabilityRegistry(self.store).records()['providers']:
                                raise ValueError('An accepted operation already exists; replacement needs its explicit predecessor decision')
                            observed=SynthesisFactory(self.store).resolve_missing(compiled['request'])
                            attempt={'status':observed['status'],'compiler':compiled,'observed':observed,
                                     'request_sha256':attempt_key,'search_used_withheld_values':False}
                        except (ValueError,KeyError) as exc:
                            attempt={'status':'requires_inquiry','reason':str(exc),'request_sha256':attempt_key}
                        atomic_json(path,attempt)
                attempts.append({'path':str(path),'sha256':file_sha256(path),**attempt})
                qualified=qualified or attempt['status']=='qualified'
            if qualified:
                result=self.plan(request,_allow_synthesis=False);result['synthesis_attempts']=attempts
                atomic_json(result['plan_path'],result);return result
            result['synthesis_attempts']=attempts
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
            if not provider or not provider['actual_body_valid'] or any(provider.get(k)!=selected.get(k) for k in ('implementation_hash','semantic_signature','semantic_dependency_hashes')):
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

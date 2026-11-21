"""Immutable support for actual owned numerical Factory invocations.

Work ordering is recorded separately from argument support. The collector seals
the canonical bindings before dispatch, then admits only an actual subsequent
Factory use with matching input, body, output and live-worker admission bytes.
This is invocation-boundary dataflow. It does not infer opaque internal reads,
arbitrary-code purity, native/GPU authority, model quality or owner judgments.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
import sys
import time
import uuid

from .capability_transactions import CapabilityCoordinator,_connection
from .provenance import file_sha256
from .store import digest

SCHEMA='imaginery.factory-proof-closure/1'
SCOPE='Actual owned numerical Factory invocation, declared predicates and immutable argument support; no whole-kernel or owner-quality qualification.'
CORE_FILES=('proof_closure.py','capabilities.py','factory_worker.py','capability_transactions.py','resource_pool.py')
MAX_CLOSURE=4096
MAX_DEPTH=128


def _json(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def _id(value,length=64):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{'+str(length)+'}',value):raise ValueError('Invalid owned proof identity')
    return value


def _numeric(value):
    if isinstance(value,bool):return False
    if isinstance(value,(int,float)):return math.isfinite(value)
    if isinstance(value,list):return all(_numeric(child) for child in value)
    if isinstance(value,dict):return all(isinstance(key,str) and _numeric(child) for key,child in value.items())
    return False


def _get(value,path):
    for part in path:
        if isinstance(value,list):value=value[int(part)]
        elif isinstance(value,dict):value=value[part]
        else:raise ValueError('Proof binding traverses an unavailable value')
    return value


def _references(value,path=()):
    if isinstance(value,dict) and set(value)=={'$result'}:
        if not isinstance(value['$result'],str):raise ValueError('A result binding must name an actual result path')
        parts=value['$result'].split('.')
        yield {'argument_path':list(path),'source_step':parts[0],'output_path':parts[1:]}
    elif isinstance(value,dict):
        for key,child in value.items():yield from _references(child,path+(key,))
    elif isinstance(value,list):
        for index,child in enumerate(value):yield from _references(child,path+(index,))


def _resolve(value,results):
    if isinstance(value,dict) and set(value)=={'$result'}:return copy.deepcopy(_get(results,value['$result'].split('.')))
    if isinstance(value,dict):return {key:_resolve(child,results) for key,child in value.items()}
    if isinstance(value,list):return [_resolve(child,results) for child in value]
    return copy.deepcopy(value)


class ProofClosure:
    def __init__(self,store):
        self.store=store;self.coordinator=CapabilityCoordinator(store);self.path=self.coordinator.path
        with _connection(self.path) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS proof_preparations (id TEXT PRIMARY KEY,record_hash TEXT NOT NULL,record_json TEXT NOT NULL,created_ns INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS proof_occurrences (id TEXT PRIMARY KEY,preparation_id TEXT NOT NULL UNIQUE REFERENCES proof_preparations(id),run_path TEXT NOT NULL UNIQUE,execution_lease_id TEXT NOT NULL UNIQUE,record_json TEXT NOT NULL,created_ns INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS proof_support (parent_id TEXT NOT NULL,child_id TEXT NOT NULL REFERENCES proof_occurrences(id),edge_json TEXT NOT NULL,PRIMARY KEY(parent_id,child_id,edge_json));
                CREATE TABLE IF NOT EXISTS proof_revocations (occurrence_id TEXT PRIMARY KEY REFERENCES proof_occurrences(id),reason TEXT NOT NULL,created_ns INTEGER NOT NULL);
            ''')

    def _task(self,identity):
        path=self.store.project_dir/'history'/'tasks'/(_id(identity,32)+'.json')
        task=json.loads(path.read_text())
        if task.get('project_id')!=self.store.source['id']:raise ValueError('Proof task belongs to another project')
        return task

    @staticmethod
    def _step_contract(step):
        return {key:copy.deepcopy(step[key]) for key in ('id','operation','args','checks','need','reads','input_files',
                'required','semantic_binding','proof_prior_state','unknown_read_footprint') if key in step}

    @staticmethod
    def _select(source,selector):
        if selector=='$source':return {key:copy.deepcopy(value) for key,value in source.items() if key not in {'workflow','revision','selection','annotations','exports'}}
        value=source
        for part in selector.strip('/').replace('/','.').split('.'):
            if isinstance(value,list):value=value[int(part)] if part.isdecimal() else next((x for x in value if isinstance(x,dict) and x.get('id')==part),None)
            elif isinstance(value,dict):value=value.get(part)
            else:return None
        return copy.deepcopy(value)

    def _basis(self,task,step,provider):
        self.store.refresh();source=self.store.snapshot();workflow=source.get('workflow',{})
        reads=list(step.get('reads',[]))
        if step.get('unknown_read_footprint') or provider.get('unknown_read_footprint'):reads=['$source']
        observed={selector:self._select(source,selector) for selector in reads}
        files={}
        for name in step.get('input_files',[]):
            path=self.store.resolve(name).resolve();files[str(path)]=file_sha256(path) if path.is_file() else None
        runtime={str(Path(__file__).with_name(name)):file_sha256(Path(__file__).with_name(name)) for name in CORE_FILES}
        runtime[str(Path(sys.executable).resolve())]=file_sha256(Path(sys.executable).resolve())
        return {'goal_id':workflow.get('goal_id'),'goal_sha256':digest(workflow.get('goal',{})),
                'criteria_sha256':digest(workflow.get('criteria',[])),'step_contract_sha256':digest(self._step_contract(step)),
                'original_requirements_sha256':digest(task.get('original_requirements',[])),
                'reads':{key:digest(value) for key,value in observed.items()},'read_files':files,
                'collector_runtime':runtime,'unknown_read_footprint':bool(step.get('unknown_read_footprint') or provider.get('unknown_read_footprint'))}

    def occurrence(self,identity):
        identity=_id(identity)
        with _connection(self.path) as db:row=db.execute('SELECT record_json FROM proof_occurrences WHERE id=?',(identity,)).fetchone()
        if row is None:raise ValueError('Actual proof occurrence is unavailable')
        record=json.loads(row[0])
        if digest(record)!=identity:raise ValueError('Immutable proof occurrence bytes changed')
        return record

    def _preparation(self,handle):
        identity=_id(handle['preparation_id'],32)
        with _connection(self.path) as db:row=db.execute('SELECT * FROM proof_preparations WHERE id=?',(identity,)).fetchone()
        if not row:raise ValueError('Owned before-dispatch preparation is unavailable')
        record=json.loads(row['record_json'])
        if digest(record)!=row['record_hash'] or handle.get('preparation_hash')!=row['record_hash']:
            raise ValueError('Before-dispatch preparation identity changed')
        return record

    def _bind_support(self,edge,value,provider,*,prior=False):
        identity=edge.get('occurrence_id')
        if not identity:return {**edge,'binding_status':'unknown','reason':'Actual consumed occurrence is unavailable'}
        try:
            previous=self.occurrence(identity)
            observed=_get(previous['result'],edge['output_path'])
            if digest(value)!=digest(observed):raise ValueError('Actual argument differs from its claimed consumed occurrence')
            if prior:
                from .capability_planner import applicability
                name=edge['argument_path'][0]
                required=provider.get('semantic_signature',{}).get('inputs',{}).get(name)
                outputs=previous['provider'].get('semantic_signature',{}).get('outputs',{})
                produced=[entry['contract'] for entry in outputs.values() if entry.get('path','').split('.')==[str(x) for x in edge['output_path']]]
                if len(produced)!=1 or not required or applicability(produced[0],required)['truth']!='TRUE':
                    raise ValueError('Prior-state edge lacks an admitted exact typed port contract')
                edge={**edge,'prior_state_contract':copy.deepcopy(produced[0]),'required_input_contract':copy.deepcopy(required)}
            checked=self.assess({'occurrence_id':identity})
            return {**edge,'binding_status':checked['status'],'value_sha256':digest(value),
                    'reason':None if checked['status']=='current' else 'Consumed support is '+checked['status']}
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
            return {**edge,'binding_status':'stale','reason':str(exc)}

    def prepare(self,task,step,arguments,provider):
        if provider.get('kind')!='factory' or provider.get('pure') is not True or provider.get('effects') or not _numeric(arguments):
            return {'status':'outside_profile','scope':SCOPE,'reason':'Only pure-declared Factory numerical arguments are admitted by this collector'}
        task=copy.deepcopy(task);step=copy.deepcopy(step);arguments=copy.deepcopy(arguments);provider=copy.deepcopy(provider)
        canonical=next((item for item in task['steps'] if item['id']==step['id']),None)
        disk=self._task(task['id']);disk_step=next((item for item in disk['steps'] if item['id']==step['id']),None)
        if canonical!=step or disk_step!=step:raise ValueError('Preparation differs from the actual current task contract')
        if _resolve(step.get('args',{}),task['results'])!=arguments:raise ValueError('Preparation omits or changes a canonical actual argument binding')
        active=self.coordinator.records()['providers'].get(provider['id'])
        if not active or active['implementation_hash']!=provider['implementation_hash'] or active.get('activation_status')!='active':
            raise ValueError('Preparation requires the actually activated selected provider body')
        provider=active;self.coordinator._verify_provider(provider);edges=[]
        for reference in _references(step.get('args',{})):
            source=task['results'].get(reference['source_step'],{})
            handle=source.get('proof_occurrence',{}) if isinstance(source,dict) else {}
            edge={**reference,'kind':'current_result','occurrence_id':handle.get('occurrence_id') if isinstance(handle,dict) else None}
            if task['items'].get(reference['source_step'],{}).get('status')!='completed':
                edge.update(binding_status='unknown',reason='The consumed source step has no completed actual result')
            else:edge=self._bind_support(edge,_get(arguments,reference['argument_path']),provider)
            edges.append(edge)
        for binding in step.get('proof_prior_state',[]):
            if not isinstance(binding,dict) or set(binding)!={'argument_path','occurrence_id','output_path'} or not binding['argument_path'] or not binding['output_path']:
                raise ValueError('Prior state requires exact argument/output paths and an immutable occurrence')
            edge={**copy.deepcopy(binding),'kind':'prior_state'}
            edges.append(self._bind_support(edge,_get(arguments,binding['argument_path']),provider,prior=True))
        status='stale' if any(edge['binding_status']=='stale' for edge in edges) else 'unknown' if any(edge['binding_status']!='current' for edge in edges) else 'current'
        allowed=status!='stale' and not any(edge['kind']=='prior_state' and edge['binding_status']!='current' for edge in edges)
        record={'schema':SCHEMA,'id':uuid.uuid4().hex,'project_id':task['project_id'],'task_id':task['id'],'step_id':step['id'],
                'operation':step['operation'],'task_generation':task.get('generation',0),'step':step,'arguments':arguments,
                'provider':{key:value for key,value in provider.items() if key!='uses'},'basis':self._basis(task,step,provider),
                'work_predecessors':list(step.get('depends_on',[])),'required_support':edges,'support_status':status,
                'dispatch_allowed':allowed,'created_ns':time.time_ns(),'scope':SCOPE}
        identity=digest(record)
        with _connection(self.path) as db:db.execute('INSERT INTO proof_preparations VALUES (?,?,?,?)',(record['id'],identity,_json(record),record['created_ns']))
        return {'status':'prepared','preparation_id':record['id'],'preparation_hash':identity,'dispatch_allowed':allowed,'support_status':status,'scope':SCOPE}

    def record(self,preparation,result):
        if preparation.get('status')=='outside_profile':return preparation
        prepared=self._preparation(preparation)
        if not prepared['dispatch_allowed']:raise ValueError('A stale or unadmitted prior-state support was not allowed to dispatch')
        result=copy.deepcopy(result);result.pop('proof_occurrence',None);receipt=result.get('receipt',{})
        version=result.get('coordinator_version_id');lease_id=result.get('execution_lease_id')
        if version!=prepared['provider']['coordinator_version_id']:raise ValueError('Observed Factory use belongs to another selected body version')
        use_id=digest({'version_id':version,'run_path':receipt.get('run_path')})
        with _connection(self.path) as db:
            use=db.execute('SELECT * FROM uses WHERE use_id=? AND version_id=?',(use_id,version)).fetchone()
            lease=db.execute('SELECT * FROM leases WHERE lease_id=? AND version_id=?',(lease_id,version)).fetchone()
        if not use or json.loads(use['receipt_json'])!=receipt or not lease or lease['finished_ns'] is None or lease['outcome']!='completed':
            raise ValueError('A supplied result is not a completed actual collected Factory invocation')
        if use['created_ns']<prepared['created_ns'] or lease['started_ns']<prepared['created_ns']:
            raise ValueError('The actual invocation predates its sealed before-dispatch preparation')
        inputs,output=self.coordinator._verify_run(receipt,prepared['provider'])
        if inputs!=prepared['arguments'] or output!=result.get('output'):raise ValueError('Actual invocation differs from the bound input/output occurrence')
        gate=receipt.get('worker_admission',{});folder=Path(receipt['run_path'])
        if not gate.get('bound_before_body_import') or json.loads((folder/'admission.json').read_text())!=gate or gate.get('loaded_body_sha256')!=receipt['body_hash']:
            raise ValueError('Actual collector has no matching before-import worker admission')
        from .capabilities import _check_result
        checks=prepared['step'].get('checks',[])
        if not all(_check_result(result,check) for check in checks):raise ValueError('Actual output fails its unchanged declared task predicates')
        files={str(folder/name):file_sha256(folder/name) for name in ('input.json','output.json','receipt.json','admission.json','stdout.txt','stderr.txt')}
        body=self.store.resolve(prepared['provider']['path']);files[str(body.resolve())]=file_sha256(body)
        record={'schema':SCHEMA,'preparation_id':prepared['id'],'preparation_hash':preparation['preparation_hash'],
                'project_id':prepared['project_id'],'task_id':prepared['task_id'],'step_id':prepared['step_id'],
                'operation':prepared['operation'],'provider':prepared['provider'],'basis':prepared['basis'],
                'step':prepared['step'],'arguments_sha256':digest(inputs),'result':result,'actual_files':files,
                'execution_lease_id':lease_id,'coordinator_use_id':use_id,'work_predecessors':prepared['work_predecessors'],
                'canonical_required_support':prepared['required_support'],'consumed_support':copy.deepcopy(prepared['required_support']),
                'declared_predicates':copy.deepcopy(checks),'quality_scope':'declared task predicates checked' if checks else 'execution only; no declared per-output quality predicate',
                'created_ns':time.time_ns(),'scope':SCOPE}
        identity=digest(record)
        with _connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                prior=db.execute('SELECT id,record_json FROM proof_occurrences WHERE preparation_id=?',(prepared['id'],)).fetchone()
                if prior:
                    old=json.loads(prior['record_json'])
                    if old['result']!=result:raise ValueError('A prepared occurrence cannot be replaced by another execution')
                    identity=prior['id']
                else:
                    db.execute('INSERT INTO proof_occurrences VALUES (?,?,?,?,?,?)',(identity,prepared['id'],str(folder),lease_id,_json(record),record['created_ns']))
                    for edge in record['consumed_support']:
                        if edge.get('occurrence_id'):db.execute('INSERT INTO proof_support VALUES (?,?,?)',(edge['occurrence_id'],identity,_json(edge)))
                db.commit()
            except BaseException:db.rollback();raise
        assessment=self.assess({'occurrence_id':identity})
        return {'occurrence_id':identity,'status':assessment['status'],'scope':SCOPE,'quality_scope':record['quality_scope']}

    def _local(self,identity,record):
        reasons=[];unknown=[]
        with _connection(self.path) as db:
            revoked=db.execute('SELECT reason FROM proof_revocations WHERE occurrence_id=?',(identity,)).fetchone()
        if revoked:reasons.append('Consumed occurrence revoked: '+revoked[0])
        try:
            prepared=self._preparation({'preparation_id':record['preparation_id'],'preparation_hash':record['preparation_hash']})
            if record['canonical_required_support']!=prepared['required_support'] or record['consumed_support']!=prepared['required_support']:
                reasons.append('Canonical required argument support was omitted or changed')
            task=self._task(record['task_id']);step=next((step for step in task['steps'] if step['id']==record['step_id']),None)
            if step is None:reasons.append('Current task omits the exact required source step')
            elif self._basis(task,step,record['provider'])!=record['basis']:reasons.append('Current goal, criterion, read, collector or step contract changed')
            for path,sha in record['actual_files'].items():
                if not Path(path).is_file() or file_sha256(path)!=sha:reasons.append('Actual consumed execution bytes changed: '+path)
            for path,sha in record['basis']['read_files'].items():
                if sha is None:unknown.append('Required read file was unavailable: '+path)
            for edge in record['canonical_required_support']:
                if not edge.get('occurrence_id'):unknown.append('Canonical argument has no actual collected support: '+str(edge.get('source_step')))
            self.coordinator._verify_run(record['result']['receipt'],record['provider'])
            self.coordinator._verify_provider(record['provider'])
        except (OSError,ValueError,KeyError,TypeError,IndexError,RuntimeError) as exc:reasons.append(str(exc))
        return {'status':'stale' if reasons else 'unknown' if unknown else 'current','reasons':reasons,'unknown':unknown}

    def assess(self,request):
        if 'task_id' in request:return self._assess_task(request['task_id'])
        root=_id(request['occurrence_id']);visited={};active=set()
        def visit(identity):
            if identity in visited:return visited[identity]
            if identity in active or len(active)>=MAX_DEPTH or len(visited)+len(active)>=MAX_CLOSURE:
                return {'occurrence_id':identity,'status':'unknown','reasons':['Support cycle or finite closure budget exceeded']}
            active.add(identity)
            try:
                record=self.occurrence(identity);local=self._local(identity,record)
                parents=[]
                # Both independently sealed canonical bindings and immutable
                # consumed links are required; a supplied shortened edge list
                # cannot remove an actual prerequisite.
                ids={edge['occurrence_id'] for edge in record['canonical_required_support']+record['consumed_support'] if edge.get('occurrence_id')}
                for parent in sorted(ids):parents.append(visit(parent))
                status='stale' if local['status']=='stale' or any(parent['status']=='stale' for parent in parents) else 'unknown' if local['status']=='unknown' or any(parent['status']!='current' for parent in parents) else 'current'
                result={'occurrence_id':identity,'status':status,'local':local,'support':parents,
                        'work_predecessors':record['work_predecessors'],'quality_scope':record['quality_scope']}
            except (OSError,ValueError,KeyError,TypeError,IndexError,RuntimeError) as exc:
                result={'occurrence_id':identity,'status':'unknown','reasons':[str(exc)]}
            finally:active.remove(identity)
            visited[identity]=result;return result
        result=visit(root)
        return {**result,'scope':SCOPE,'visited_occurrence_count':len(visited),'whole_original_criterion_qualified':False}

    def _assess_task(self,task_id):
        task=self._task(task_id);self.store.refresh();goal=self.store.source.get('workflow',{}).get('goal',{})
        original=set(task.get('original_requirements',[]));required_operations=original|set(goal.get('required_operations',[]))
        required=[step for step in task['steps'] if step.get('required',True) or step['operation'] in required_operations]
        uncovered=sorted(required_operations-{step['operation'] for step in required});observations=[]
        for step in required:
            result=task['results'].get(step['id'],{});handle=result.get('proof_occurrence',{}) if isinstance(result,dict) else {}
            if not isinstance(handle,dict) or not handle.get('occurrence_id'):
                observation={'step_id':step['id'],'operation':step['operation'],'status':'unknown','reason':'Required step has no actual collected occurrence in this finite profile'}
            else:
                observation={'step_id':step['id'],'operation':step['operation'],**self.assess({'occurrence_id':handle['occurrence_id']})}
                try:
                    record=self.occurrence(handle['occurrence_id'])
                    if record['task_id']!=task_id or record['step_id']!=step['id']:
                        observation.update(status='stale',reason='Current required step points to another execution occurrence')
                except ValueError as exc:observation.update(status='unknown',reason=str(exc))
            observations.append(observation)
        status='stale' if any(row['status']=='stale' for row in observations) else 'unknown' if not required or uncovered or any(row['status']!='current' for row in observations) else 'current'
        return {'task_id':task_id,'status':status,'scope':SCOPE,'required_step_count':len(required),
                'observations':observations,'required_unplanned_operations':uncovered,
                'required_literal_and':status=='current','whole_original_criterion_qualified':False}

    def revoke(self,request):
        identity=_id(request['occurrence_id']);self.occurrence(identity)
        reason=request.get('reason')
        if not isinstance(reason,str) or not reason.strip():raise ValueError('Revocation needs its explicit evidence/control reason')
        with _connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                # The immutable records are authoritative. A missing derived
                # reverse-index edge must not hide a consumed prerequisite.
                rows=list(db.execute('SELECT id,record_json FROM proof_occurrences LIMIT ?',(MAX_CLOSURE+1,)))
                if len(rows)>MAX_CLOSURE:raise ValueError('Reverse support closure exceeds the finite admitted budget')
                reverse={};uncertain=set()
                for row in rows:
                    record=json.loads(row['record_json'])
                    if digest(record)!=row['id']:raise ValueError('Immutable support record changed before revocation')
                    for edge in record['canonical_required_support']+record['consumed_support']:
                        if edge.get('occurrence_id'):reverse.setdefault(edge['occurrence_id'],set()).add(row['id'])
                        else:uncertain.add(row['id'])
                db.execute('INSERT INTO proof_revocations VALUES (?,?,?) ON CONFLICT(occurrence_id) DO NOTHING',(identity,reason,time.time_ns()))
                affected={identity}|uncertain;front=list(affected)
                while front:
                    if len(affected)>MAX_CLOSURE:raise ValueError('Reverse support closure exceeds the finite admitted budget')
                    parent=front.pop()
                    for child in reverse.get(parent,()):
                        if child not in affected:affected.add(child);front.append(child)
                db.commit()
            except BaseException:db.rollback();raise
        return {'status':'revoked','occurrence_id':identity,'affected_occurrence_ids':sorted(affected),
                'unknown_support_conservatively_included':sorted(uncertain),
                'scope':'Exact transitive consumed-support closure, separate from work-order predecessors; unknown support is conservatively included'}

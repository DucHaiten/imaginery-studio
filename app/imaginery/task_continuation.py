"""Owned finite continuation, immutable progressive views and exact event resync.

An adapter is an explicitly configured local process which proposes bounded
continuation of an existing task. Its stdout never proves task completion. The
ordinary TaskDriver and current required universe remain authoritative. No
model, paid service, autonomous daemon or OS sandbox is implied by this module.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import uuid

from .file_lock import exclusive_file_lock
from .provenance import file_sha256
from .store import atomic_json,digest
from .authoring_requests import validate_edit_request, validate_step_request
from .diagnosis_requests import validate_probe_request
from .request_errors import RequestEnvelopeRejected

PROTOCOL='imaginery.continuation/1'
VIEW_SCHEMA='imaginery.task-view/1'
MAX_CAPTURE_BYTES=16000000
VERIFICATION_QUERIES={'verification.status','verification.history','verification.result','verification.read',
                      'production.review_request','production.inspect_review',
                      'production.review_context','production.review_image'}
VERIFICATION_ACTIONS=VERIFICATION_QUERIES|{'verification.repair','verification.repair_from_diagnosis','production.record_review'}
AUTHORING_QUERIES={'authoring.read','authoring.read_image','authoring.inspect'}
AUTHORING_ACTIONS=AUTHORING_QUERIES|{'authoring.edit','authoring.step','authoring.observe','authoring.review','authoring.advance','authoring.pause','authoring.continue'}
DIAGNOSIS_ACTIONS={'diagnosis.create','diagnosis.plan','diagnosis.execute','diagnosis.probe','diagnosis.repair'}


def _integer(value,name,minimum=0,maximum=1000000):
    if type(value) is not int or not minimum<=value<=maximum:raise ValueError(name+' is outside the admitted integer range')
    return value


def _identity(value,length=32):
    if not isinstance(value,str) or len(value)!=length or any(c not in '0123456789abcdef' for c in value):raise ValueError('Invalid owned continuation identity')
    return value


def _encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()


def reduce_events(cursor,events):
    """Consume actual ordered or reordered batches; any unfilled gap resyncs."""
    state=copy.deepcopy(cursor or {'sequence':0,'event_hash':None,'history':{}})
    sequence=_integer(state.get('sequence',0),'event sequence');history=state.setdefault('history',{});applied=[]
    ordered=sorted(events,key=lambda event:event['sequence'])
    for event in ordered:
        number=_integer(event.get('sequence'),'event sequence',1)
        payload={k:v for k,v in event.items() if k!='event_hash'}
        if digest(payload)!=event.get('event_hash'):
            return {'status':'resync_required','reason':'event_bytes_changed','cursor':state,'applied':applied}
        if number<=sequence:
            if history.get(str(number))!=event['event_hash']:
                return {'status':'resync_required','reason':'unverified_or_conflicting_duplicate','cursor':state,'applied':applied}
            continue
        if number!=sequence+1 or event.get('previous_hash')!=state.get('event_hash'):
            return {'status':'resync_required','reason':'event_gap','expected_sequence':sequence+1,
                    'observed_sequence':number,'cursor':state,'applied':applied}
        if state.get('task_id') not in {None,event['task_id']}:
            return {'status':'resync_required','reason':'cross_task_event','cursor':state,'applied':applied}
        sequence=number;state.update(sequence=number,event_hash=event['event_hash'],task_id=event['task_id'])
        history[str(number)]=event['event_hash'];applied.append(event)
        for key in list(history):
            if int(key)<sequence-63:history.pop(key)
    return {'status':'current','cursor':state,'applied':applied}


class TaskContinuation:
    def __init__(self,service):
        self.service=service;self.store=service.store;self.folder=self.store.project_dir/'history'/'continuation'
        self.folder.mkdir(parents=True,exist_ok=True);self.views=self.folder/'views';self.views.mkdir(exist_ok=True)
        self.runs=self.folder/'runs';self.runs.mkdir(exist_ok=True);self.database=self.folder/'events.sqlite3'
        with self._db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS events (task_id TEXT NOT NULL,sequence INTEGER NOT NULL,event_json TEXT NOT NULL,PRIMARY KEY(task_id,sequence))')
            db.execute('CREATE TABLE IF NOT EXISTS observed (task_id TEXT PRIMARY KEY,state_hash TEXT NOT NULL)')

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.database,timeout=30)
        try:
            mode=db.execute('PRAGMA journal_mode=WAL').fetchone()[0];db.execute('PRAGMA synchronous=FULL')
            if str(mode).lower()!='wal' or db.execute('PRAGMA synchronous').fetchone()[0]!=2:
                raise RuntimeError('Continuation event storage did not admit WAL/FULL')
            with db:yield db
        finally:db.close()

    def _task_path(self,task_id):return self.store.project_dir/'history'/'tasks'/(_identity(task_id)+'.json')

    def _diagnosis_ids(self,task_id):
        """Retained evidence ownership, not a second task or verification state."""
        path=self.folder/('diagnoses-'+_identity(task_id)+'.json')
        if not path.is_file():return []
        record=json.loads(path.read_text())
        if record.get('task_id')!=task_id or record.get('project_id')!=self.store.source['id']:
            raise ValueError('Diagnosis evidence belongs to another continuation task or project')
        identities=record.get('diagnosis_ids')
        if (not isinstance(identities,list) or not all(isinstance(value,str) for value in identities)
                or len(identities)!=len(set(identities))):
            raise ValueError('Invalid task diagnosis evidence index')
        return [_identity(value) for value in identities]

    def _retain_diagnosis(self,task_id,identity):
        identity=_identity(identity)
        path=self.folder/('diagnoses-'+_identity(task_id)+'.json')
        with exclusive_file_lock(path.with_suffix('.lock')):
            identities=self._diagnosis_ids(task_id)
            if identity not in identities:identities.append(identity)
            atomic_json(path,{'schema':'imaginery.task-diagnoses.v051','task_id':task_id,
                'project_id':self.store.source['id'],'diagnosis_ids':identities})

    def _append_event(self,task_id,kind,payload,*,state_hash=None):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            last=db.execute('SELECT sequence,event_json FROM events WHERE task_id=? ORDER BY sequence DESC LIMIT 1',(task_id,)).fetchone()
            observed=db.execute('SELECT state_hash FROM observed WHERE task_id=?',(task_id,)).fetchone()
            if state_hash and observed and observed[0]==state_hash and last:return json.loads(last[1])
            prior=json.loads(last[1]) if last else None
            event={'task_id':task_id,'sequence':last[0]+1 if last else 1,'kind':kind,'payload':copy.deepcopy(payload),
                   'previous_hash':prior['event_hash'] if prior else None,'created_ns':time.time_ns()}
            event['event_hash']=digest(event)
            db.execute('INSERT INTO events VALUES (?,?,?)',(task_id,event['sequence'],json.dumps(event,allow_nan=False)))
            if state_hash:db.execute('INSERT INTO observed VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET state_hash=excluded.state_hash',(task_id,state_hash))
            return event

    def _capture(self,task_id):
        task_path=self._task_path(task_id);source_path=self.store.project_dir/'project.json';cancel=task_path.with_suffix('.cancel')
        for _ in range(3):
            first=task_path.read_bytes();source_bytes=source_path.read_bytes();stopped=cancel.exists()
            if len(first)+len(source_bytes)>MAX_CAPTURE_BYTES:raise ValueError('Task/source capture exceeds the finite retained-context budget')
            task=json.loads(first);source=json.loads(source_bytes)
            if task.get('project_id')!=source.get('id'):raise ValueError('Continuation task belongs to another project')
            if task_path.read_bytes()==first and source_path.read_bytes()==source_bytes and cancel.exists()==stopped:break
        else:raise RuntimeError('Current task/source/control is changing; bounded coherent resync is required')
        goal=copy.deepcopy(source.get('workflow',{}).get('goal',{}));steps=task.get('steps',[])
        operations=list(dict.fromkeys(task.get('original_requirements',[])+goal.get('required_operations',[])))
        requirements=[{'id':'operation:'+operation,'kind':'required_operation','operation':operation} for operation in operations]
        discovery=task.get('discovery')
        if discovery:
            requirements.extend({'id':'discovery:'+row['id'],'kind':'required_discovery_predicate','predicate':copy.deepcopy(row)} for row in discovery.get('requirements',[]))
        semantic=task.get('semantic_plan')
        if semantic:
            requirements.extend({'id':'semantic:'+str(index),'kind':'required_semantic_goal','contract':copy.deepcopy(goal)} for index,goal in enumerate(semantic['request']['goals']))
        planned={step['operation'] for step in steps if step.get('required',True)}
        verification=None
        authoring=None
        authoring_ownership=None
        production_owner_pending=False
        binding=task.get('verification_loop')
        if binding:
            from .verification_loop import summarize_for_host
            contract=task.get('production_contract')
            if not isinstance(contract,dict) or digest(contract)!=binding.get('contract_hash'):
                raise ValueError('Task verification scope differs from its original bound contract')
            if goal.get('verification_loop')!=binding:
                raise ValueError('Continuation cannot transfer a verification task to another active goal')
            current_loop=self.service.call('verification.status',{'loop_id':binding['loop_id']})
            verification=summarize_for_host(current_loop)
            from .production_ownership import authoring_owner
            authoring,authoring_ownership=authoring_owner(self.service,current_loop)
            production_owner_pending=any(current_loop.get('gates',{}).get(gate['id'],{}).get('status')!='accepted'
                for gate in contract['gates'] if any(spec['operation']=='authoring.produce' for spec in gate['work']))
            planned.update(spec['operation'] for gate in contract['gates'] for spec in gate['work']+gate['checks'])
            planned.update(spec['operation'] for spec in contract['final_checks'])
            requirements.extend({'id':'verification:'+row['id'],'kind':'required_verification_predicate',
                                 'predicate':copy.deepcopy(row)} for row in contract['requirements'])
        unplanned=sorted(set(operations)-planned)
        rows=[{**copy.deepcopy(step),'execution':copy.deepcopy(task['items'].get(step['id'],{}))} for step in steps]
        capture={'schema':VIEW_SCHEMA,'task_id':task_id,'task':task,'goal':goal,'source_id':source['id'],
                 'source_revision':source.get('revision'),'source_sha256':hashlib.sha256(source_bytes).hexdigest(),
                 'cancel_requested':stopped,'requirements':requirements,
                 'steps':rows,'required_unplanned_operations':unplanned,
                 'required_remaining_steps':[step['id'] for step in steps if step.get('required',True) and task['items'][step['id']]['status']!='completed']}
        if verification is not None:capture['verification']=verification
        if authoring is not None:capture['authoring']=authoring
        if authoring_ownership is not None:capture['authoring_ownership']=authoring_ownership
        if binding:capture['production_owner_pending']=production_owner_pending
        diagnosis_ids=self._diagnosis_ids(task_id)
        if diagnosis_ids:capture['owned_diagnosis_ids']=diagnosis_ids
        identity=digest(capture);path=self.views/(identity+'.json')
        if path.is_file():
            if json.loads(path.read_text())!=capture:raise ValueError('Owned immutable continuation capture bytes changed')
        else:atomic_json(path,capture)
        event=self._append_event(task_id,'captured_authoritative_state',{'snapshot':identity,'task_status':task['status'],
                'task_generation':task.get('generation',0),'required_count':len(requirements),
                'remaining_count':len(capture['required_remaining_steps'])+len(unplanned)},state_hash=identity)
        return identity,capture,event

    def _read_capture(self,identity):
        path=self.views/(_identity(identity,64)+'.json');capture=json.loads(path.read_text())
        if digest(capture)!=identity:raise ValueError('Retained continuation snapshot failed its content identity')
        return capture

    def view(self,request):
        limit=_integer(request.get('limit',32),'page limit',1,128)
        max_bytes=_integer(request.get('max_bytes',65536),'page byte budget',1024,1000000)
        cursor=request.get('cursor');section=request.get('section','steps')
        if section not in {'steps','requirements'}:raise ValueError('Unknown progressive task-view section')
        if cursor:
            identity=cursor['snapshot'];capture=self._read_capture(identity);offset=_integer(cursor['offset'],'page offset')
            if cursor.get('section')!=section:raise ValueError('Continuation cursor references another section')
            if request.get('task_id') not in {None,capture['task_id']}:raise ValueError('Continuation cursor references another task')
            current,_,event=self._capture(capture['task_id']);current_matches=current==identity
        else:
            identity,capture,event=self._capture(request['task_id']);offset=0;current_matches=True;current=identity
        rows=capture[section];total=len(rows)
        if offset>total:raise ValueError('Progressive task-view offset exceeds the retained universe')
        page=[];used=0;partial=False;index=offset
        while index<total and len(page)<limit:
            row=rows[index];size=len(_encoded(row))
            if size>max_bytes:
                represented={'id':row.get('id'),'record_handle':{'snapshot':identity,'section':section,'index':index},
                             'serialized_bytes':size,'sha256':hashlib.sha256(_encoded(row)).hexdigest(),
                             'representation':'handle_only','content_omitted_bytes':size}
                item_size=len(_encoded(represented))
            else:represented=copy.deepcopy(row);item_size=size
            if page and used+item_size>max_bytes:break
            if represented.get('representation')=='handle_only':partial=True
            page.append(represented);used+=item_size;index+=1
        complete=offset==0 and index==total and not partial
        return {'schema':VIEW_SCHEMA,'snapshot':identity,'parent_handle':{'task_id':capture['task_id'],'snapshot':identity},
                'source_revision':capture['source_revision'],'task_generation':capture['task'].get('generation',0),
                'task_status':capture['task']['status'],'section':section,'items':page,
                'coverage':{'total_count':total,'start':offset,'end_exclusive':index,'returned_count':len(page),
                            'omitted_prefix_count':offset,'omitted_suffix_count':total-index,'complete':complete,
                            'member_ids_sha256':digest([row.get('id') for row in rows]),'content_complete':not partial,
                            'item_bytes':used,'item_byte_budget':max_bytes},
                'next_cursor':{'snapshot':identity,'section':section,'offset':index} if index<total else None,
                'required_count':len(capture['requirements']),'remaining_count':len(capture['required_remaining_steps'])+len(capture['required_unplanned_operations']),
                'required_unplanned_operations':capture['required_unplanned_operations'],'cancel_requested':capture['cancel_requested'],
                'current_basis_matches':current_matches,'current_snapshot':current,
                'event_cursor':{'task_id':capture['task_id'],'sequence':event['sequence'],'event_hash':event['event_hash'],
                                'history':{str(event['sequence']):event['event_hash']}} if current_matches else None,
                'current_event_cursor':{'task_id':capture['task_id'],'sequence':event['sequence'],'event_hash':event['event_hash'],
                                        'history':{str(event['sequence']):event['event_hash']}}}

    def view_record(self,request):
        handle=request['record_handle'];capture=self._read_capture(handle['snapshot']);section=handle['section']
        if section not in {'steps','requirements'}:raise ValueError('Unknown progressive record section')
        index=_integer(handle['index'],'record index');rows=capture[section]
        if index>=len(rows):raise ValueError('Progressive record is outside the retained universe')
        encoded=_encoded(rows[index]);offset=_integer(request.get('offset',0),'record byte offset')
        limit=_integer(request.get('max_bytes',16384),'record byte budget',256,65536)
        if offset>len(encoded):raise ValueError('Record offset exceeds its exact byte length')
        end=min(len(encoded),offset+limit)
        return {'record_handle':handle,'encoding':'ascii-json','text':encoded[offset:end].decode('ascii'),
                'sha256':hashlib.sha256(encoded).hexdigest(),'total_bytes':len(encoded),'start_byte':offset,
                'end_byte':end,'omitted_prefix_bytes':offset,'omitted_suffix_bytes':len(encoded)-end,
                'complete':offset==0 and end==len(encoded),'next_offset':end if end<len(encoded) else None}

    def events(self,request):
        task_id=request['task_id'];identity,capture,_=self._capture(task_id)
        after=_integer(request.get('after_sequence',0),'event cursor');limit=_integer(request.get('limit',64),'event page limit',1,128)
        with self._db() as db:
            total=db.execute('SELECT COUNT(*),MIN(sequence),MAX(sequence) FROM events WHERE task_id=?',(task_id,)).fetchone()
            rows=[json.loads(row[0]) for row in db.execute('SELECT event_json FROM events WHERE task_id=? AND sequence>? ORDER BY sequence LIMIT ?',(task_id,after,limit))]
        gap=after>(total[2] or 0) or bool(rows and rows[0]['sequence']!=after+1)
        for left,right in zip(rows,rows[1:]):gap=gap or right['sequence']!=left['sequence']+1 or right['previous_hash']!=left['event_hash']
        return {'status':'resync_required' if gap else 'events','task_id':task_id,'events':rows,
                'earliest_sequence':total[1],'latest_sequence':total[2],'returned_count':len(rows),
                'next_sequence':rows[-1]['sequence'] if rows else after,
                'omitted_event_count':max(0,(total[2] or 0)-(rows[-1]['sequence'] if rows else after)),
                'resync_snapshot':identity if gap else None,
                'scope':'Actual retained host observations and actions; this is not a claim to contain unobserved intermediate TaskDriver transitions.'}

    def _configuration(self):
        path=self.folder/'adapter.json'
        return json.loads(path.read_text()) if path.is_file() else None

    @staticmethod
    def _body_basis(configuration):
        return [{'path':path,'sha256':file_sha256(path) if Path(path).is_file() else None} for path in configuration['dependency_paths']]

    def configure(self,request):
        if request.get('profile')!='owner_configured_local_process':raise ValueError('Continuation requires an explicit owner-configured local-process profile')
        argv=request.get('argv')
        if not isinstance(argv,list) or not argv or not all(isinstance(item,str) for item in argv):raise ValueError('Adapter command must be a structured argv list')
        executable=shutil.which(argv[0])
        if not executable:return {'status':'provider_not_available','reason':'Configured adapter executable is unavailable'}
        argv=[str(Path(executable).resolve()),*argv[1:]]
        declared=request.get('dependency_paths',[])
        if not isinstance(declared,list) or not all(isinstance(path,str) for path in declared):raise ValueError('Adapter dependencies must be explicit paths')
        dependencies=set(declared)|{argv[0]}
        dependencies.update(str(Path(value).resolve()) for value in argv[1:] if Path(value).is_file())
        if not all(isinstance(path,str) and Path(path).is_file() for path in dependencies):return {'status':'provider_not_available','reason':'Configured adapter dependency bytes are unavailable'}
        resources={'cpu':1,'ram_bytes':128000000,**copy.deepcopy(request.get('resources',{}))}
        if set(resources)-{'cpu','ram_bytes'}:raise ValueError('This adapter profile admits explicit CPU/RAM reservations only')
        _integer(resources['cpu'],'adapter CPU reservation',1,128)
        _integer(resources['ram_bytes'],'adapter RAM reservation',1000000,128000000000)
        config={'protocol':PROTOCOL,'profile':request['profile'],'adapter_id':request.get('adapter_id','owned-process'),
                'argv':argv,'dependency_paths':sorted(str(Path(path).resolve()) for path in dependencies),
                'timeout_seconds':_integer(request.get('timeout_seconds',15),'adapter timeout',1,60),
                'max_context_bytes':_integer(request.get('max_context_bytes',128000),'adapter context budget',4096,1000000),
                'max_output_bytes':_integer(request.get('max_output_bytes',64000),'adapter output budget',1024,1000000),
                'resources':resources,
                'scope':'Explicit trusted local process and declared dependency bytes; no arbitrary-code isolation or model-quality proof.'}
        auto=request.get('auto_continue',True)
        if type(auto) is not bool:raise ValueError('auto_continue must be boolean')
        budget=request.get('continuation_budget',{})
        if not isinstance(budget,dict) or set(budget)-{'max_turns','max_elapsed_seconds'}:
            raise ValueError('Continuation budget accepts max_turns and max_elapsed_seconds')
        config['auto_continue']=auto
        config['continuation_budget']={
            'max_turns':_integer(budget.get('max_turns',16),'continuation turn budget',1,128),
            'max_elapsed_seconds':_integer(budget.get('max_elapsed_seconds',300),'continuation time budget',1,3600)}
        config['body_basis']=self._body_basis(config)
        identity=uuid.uuid4().hex;folder=self.runs/('probe-'+identity);folder.mkdir()
        response,receipt=self._call_adapter(config,{'protocol':PROTOCOL,'request_id':identity,'kind':'describe'},folder)
        if not isinstance(response,dict) or response.get('protocol')!=PROTOCOL or response.get('request_id')!=identity or 'task.propose' not in response.get('capabilities',[]):
            raise ValueError('Actual adapter handshake does not support the requested continuation protocol')
        config['probe_receipt']=receipt;config['configured_ns']=time.time_ns();atomic_json(self.folder/'adapter.json',config)
        return {'status':'configured','adapter_id':config['adapter_id'],'actual_probe':receipt,'scope':config['scope']}

    def _call_adapter(self,config,message,folder,*,task_id=None,on_spawn=None,remaining_seconds=None):
        from .process_utils import process_group_options,terminate_process_tree
        from .resource_pool import admitted,resident_bytes
        from .jobs import _process_identity
        if self._body_basis(config)!=config['body_basis']:raise ValueError('Configured adapter implementation bytes changed')
        data=_encoded(message)
        if len(data)>config['max_context_bytes']:raise ValueError('Actual adapter context exceeds its granted byte budget')
        folder.mkdir(parents=True,exist_ok=True);input_path=folder/'input.json';input_path.write_bytes(data)
        output=folder/'stdout.json';error=folder/'stderr.txt';started=time.monotonic();peak=0;worker=None;process=None;failure=None;receipt=None
        timeout=min(config['timeout_seconds'],remaining_seconds) if remaining_seconds is not None else config['timeout_seconds']
        if timeout<=0:raise TimeoutError('The original continuation deadline has already expired')
        cancel=self._task_path(task_id).with_suffix('.cancel') if task_id else None
        with admitted(config['resources'],label='continuation:'+config['adapter_id'],timeout=timeout,
                      cancel=(lambda:cancel.exists()) if cancel else None) as lease:
            try:
                with output.open('wb') as stdout,error.open('wb') as stderr:
                    process=subprocess.Popen(config['argv'],stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,cwd=folder,**process_group_options())
                    lease.bind_process(process.pid,owns_process_group=True)
                    worker={'pid':process.pid,'identity':_process_identity(process.pid),'started_at':time.time()}
                    if on_spawn:on_spawn(worker)
                    pending_input=data
                    while True:
                        if cancel and cancel.exists():raise InterruptedError('Owner stopped the task during the actual adapter turn')
                        if time.monotonic()-started>timeout:raise TimeoutError('Actual adapter turn exceeded its original deadline')
                        if max(output.stat().st_size,error.stat().st_size)>config['max_output_bytes']:raise ValueError('Actual adapter output exceeded its finite byte budget')
                        rss=resident_bytes(process.pid);peak=max(peak,rss or 0)
                        if rss is not None and rss>config['resources']['ram_bytes']:raise MemoryError('Actual adapter exceeded admitted resident memory')
                        try:process.communicate(input=pending_input,timeout=.025);break
                        except subprocess.TimeoutExpired:pending_input=None
                if process.returncode!=0:raise RuntimeError('Actual continuation adapter exited unsuccessfully: '+str(process.returncode))
                if max(output.stat().st_size,error.stat().st_size)>config['max_output_bytes']:raise ValueError('Actual adapter output exceeded its finite byte budget')
                if self._body_basis(config)!=config['body_basis']:raise ValueError('Adapter implementation changed while its turn was running')
                response=json.loads(output.read_text())
            except BaseException as exc:
                failure=exc
                if process is not None:
                    terminate_process_tree(process);process.communicate()
            finally:
                if process is not None:lease.measured(pid=process.pid,peak_rss_bytes=peak)
                receipt={'input_sha256':file_sha256(input_path),'output_sha256':file_sha256(output) if output.is_file() else None,
                         'stderr_sha256':file_sha256(error) if error.is_file() else None,
                         'input_path':str(input_path),'output_path':str(output),'stderr_path':str(error),'body_basis':config['body_basis'],
                         'worker':worker,'process_exit_code':process.returncode if process is not None else None,
                         'elapsed_seconds':time.monotonic()-started,'original_timeout_seconds':timeout,
                         'peak_worker_rss_bytes':peak,'resource_admission':lease.record(),
                         'status':'failed' if failure else 'executed','error':str(failure) if failure else None}
                atomic_json(folder/'receipt.json',receipt)
        if failure:raise failure
        return response,receipt

    def _run_path(self,run_id):return self.runs/(_identity(run_id)+'.json')

    def status(self,request):
        record=json.loads(self._run_path(request['run_id']).read_text());identity,capture,_=self._capture(record['task_id'])
        result={**record,'current_task_status':capture['task']['status'],'current_cancel_requested':capture['cancel_requested'],
                'current_remaining_count':len(capture['required_remaining_steps'])+len(capture['required_unplanned_operations']),
                'current_basis_matches':record.get('verified_task_snapshot')==identity}
        if record['status']=='completed' and not result['current_basis_matches']:
            result.update(status='requires_reassessment',retained_status='completed')
        return result

    def reconcile(self,request):
        from .continuation_reconcile import reconcile_rejected_action
        return reconcile_rejected_action(self,request)

    def _owned_action(self,action,task_id,capture):
        if not isinstance(action,dict) or set(action)-{'operation','arguments'}:
            raise ValueError('Continuation action must contain one operation and its arguments')
        operation=action.get('operation');arguments=copy.deepcopy(action.get('arguments',{}))
        if not isinstance(arguments,dict):raise ValueError('Continuation arguments must be an object')
        if operation=='task.run':
            if set(arguments)-{'task_id','max_steps','workers'} or arguments.get('task_id',task_id)!=task_id:
                raise ValueError('Continuation action cannot change task identity, scope, budget or owner stop state')
            return operation,{'task_id':task_id,
                'max_steps':_integer(arguments.get('max_steps',1),'task step budget',1,32),
                'workers':_integer(arguments.get('workers',1),'task worker count',1,8)}
        if not capture.get('verification') or operation not in VERIFICATION_ACTIONS|AUTHORING_ACTIONS|DIAGNOSIS_ACTIONS:
            raise ValueError('Configured continuation adapter cannot invoke an ungranted operation')
        binding=capture['task']['verification_loop']
        if operation in AUTHORING_ACTIONS:
            owned=capture.get('authoring') or {}
            session_id=owned.get('session_id')
            if not session_id or arguments.get('session_id',session_id)!=session_id:
                raise ValueError('Continuation cannot edit or review a foreign authoring session')
            arguments['session_id']=session_id
            if operation=='authoring.edit':
                validate_edit_request(arguments)
            elif operation=='authoring.step':
                validate_step_request(arguments)
        if operation in DIAGNOSIS_ACTIONS or operation=='verification.repair_from_diagnosis':
            if operation=='diagnosis.probe':
                validate_probe_request(arguments)
            if operation!='diagnosis.create' and arguments.get('diagnosis_id') not in self._diagnosis_ids(task_id):
                raise ValueError('Continuation cannot act on a foreign diagnosis')
            owned=capture.get('authoring') or {}
            supplied=arguments.get('authoring')
            applies=operation=='diagnosis.repair' and arguments.get('apply',False)
            if supplied is not None and operation not in {'diagnosis.create','diagnosis.repair'}:
                raise ValueError('Only diagnosis creation or repair accepts an authoring binding')
            if supplied is not None and not isinstance(supplied,dict):
                raise ValueError('Diagnosis authoring binding must be an object')
            if applies and not owned.get('session_id'):
                raise ValueError('Continuation diagnosis application requires its owned authoring session; use verification.repair_from_diagnosis for causal work')
            if supplied is not None and not owned.get('session_id'):
                raise ValueError('Continuation cannot bind a foreign authoring session')
            if (operation=='diagnosis.create' and owned.get('session_id')) or applies or supplied is not None:
                expected={'session_id':owned['session_id'],'base_revision':owned['base_revision'],
                          'expected_checkpoint':owned['checkpoint_id']}
                supplied=copy.deepcopy(supplied or {})
                if any(key in supplied and supplied[key]!=value for key,value in expected.items()):
                    raise ValueError('Diagnosis authoring binding differs from the current owned checkpoint')
                supplied.update(expected)
                if applies:
                    supplied.setdefault('action_id','diagnosis-'+digest({'diagnosis_id':arguments['diagnosis_id'],
                        'trial_id':arguments.get('trial_id'),'checkpoint':owned['checkpoint_id']}))
                arguments['authoring']=supplied
        if operation.startswith('verification.'):
            if arguments.get('loop_id',binding['loop_id'])!=binding['loop_id']:
                raise ValueError('Continuation cannot act on a foreign verification loop')
            arguments['loop_id']=binding['loop_id']
            if operation=='verification.history':
                arguments['limit']=_integer(arguments.get('limit',1),'verification history page',1,4)
            if operation in {'verification.result','verification.read'}:
                # The JSON page is itself embedded in the next adapter input.
                # Bound that encoded envelope as well as the selected bytes.
                arguments['max_bytes']=_integer(arguments.get('max_bytes',8000),'verification result page',256,12000)
        return operation,arguments

    def _dispatch_owned_action(self,operation,arguments,task_id,capture):
        from .control_wiring import owned_continuation_dispatch
        with owned_continuation_dispatch():
            result=self.service.call(operation,arguments)
        if operation=='diagnosis.create':
            self._retain_diagnosis(task_id,result['id'])
        if operation=='diagnosis.repair' and result.get('applied'):
            from .production_ownership import resume_measured_repair
            resumed=resume_measured_repair(self.service,capture['task'],capture.get('authoring_ownership'),arguments,result)
            if resumed is not None:result={**result,'verification_resume':resumed}
        if operation in {'verification.repair','verification.repair_from_diagnosis'} and result.get('status')=='ready':
            # The loop owns causal repair. The outer task merely resumes the
            # same driver after that actual repair has been admitted.
            owned=[step for step in capture['task']['steps'] if step['operation']=='verification.run'
                   and step.get('args',{}).get('loop_id')==arguments['loop_id']]
            if len(owned)!=1:raise ValueError('Task has no unique driver for its bound verification loop')
            self.service.call('task.retry',{'task_id':task_id,'step_id':owned[0]['id']})
        return result

    def _action_result(self,operation,result,folder,index):
        if operation=='task.run':
            return {'operation':operation,'task_status':result['status'],'task_sha256':digest(result),
                    'generation':result.get('generation'),'verification':result.get('verification_summary')}
        if operation in {'verification.status','verification.repair'} or (operation=='verification.repair_from_diagnosis' and 'contract' in result):
            from .verification_loop import summarize_for_host
            value=summarize_for_host(result)
        elif operation in {'verification.read','verification.result'}:
            value={key:item for key,item in result.items() if key!='value'}
        else:value=result
        encoded=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8')
        if len(encoded)<=32000:return {'operation':operation,'result':value,'complete':True}
        path=folder/('action-'+str(index)+'.json');atomic_json(path,value)
        return {'operation':operation,'result_handle':{'path':str(path),'sha256':file_sha256(path)},
                'total_bytes':path.stat().st_size,'returned_bytes':0,'omitted_bytes':path.stat().st_size,
                'complete':False,'scope':'Exact action output is retained; this handle does not summarize omitted findings'}

    def run(self,request):
        task_id=request['task_id'];self._task_path(task_id)
        config=self._configuration()
        if config is None:return {'status':'provider_not_available','task_id':task_id,'reason':'No actual continuation adapter is configured'}
        index=self.folder/('task-'+task_id+'.json')
        with exclusive_file_lock(self.folder/('task-'+task_id+'.lock')):
            run_id=request.get('run_id')
            if type(request.get('new_budget',False)) is not bool:raise ValueError('A replacement budget must be explicitly requested')
            if run_id is None and index.is_file():
                previous_id=json.loads(index.read_text())['run_id'];previous=json.loads(self._run_path(previous_id).read_text())
                if not request.get('new_budget',False) or previous.get('active_action') or previous.get('active_worker') or previous['status']=='requires_reconciliation':
                    run_id=previous_id
            if run_id:
                path=self._run_path(run_id);record=json.loads(path.read_text())
                if record['task_id']!=task_id:raise ValueError('Continuation run belongs to another task')
                current=self.status({'run_id':run_id})
                if current['status'] in {'completed','owner_stopped','budget_exhausted','requires_reconciliation'}:return current
                if record.get('active_action',{}).get('read_only') is True and not record.get('active_worker'):
                    record.pop('active_action');atomic_json(path,record)
                if record.get('active_action') or record.get('active_worker'):
                    # A durable task result can be inspected without replay, but
                    # a live or unknown adapter/action still needs reconciliation.
                    # Completion of a different turn is not its missing ACK.
                    record.update(status='requires_reconciliation',reason='Prior submitted action/adapter ownership has no final receipt; it will not be resubmitted from a summary.')
                    atomic_json(path,record);return record
            else:
                run_id=uuid.uuid4().hex;path=self._run_path(run_id)
                record={'id':run_id,'task_id':task_id,'status':'ready','adapter_id':config['adapter_id'],'created_at':time.time(),
                        'budget':{'id':uuid.uuid4().hex,'max_turns':_integer(request.get('max_turns',16),'continuation turn budget',1,128),
                                  'max_elapsed_seconds':_integer(request.get('max_elapsed_seconds',300),'continuation time budget',1,3600),
                                  'turns_started':0,'elapsed_seconds':0,
                                  'time_scope':'Adapter turns and dispatch ceiling; already dispatched TaskDriver work keeps its own admitted cancellation/timeout lifecycle.'},'turns':[]}
                record['budget']['deadline_at']=record['created_at']+record['budget']['max_elapsed_seconds']
                atomic_json(path,record);atomic_json(index,{'run_id':run_id})
            start=time.monotonic();base_elapsed=record['budget']['elapsed_seconds']
            record['budget'].setdefault('deadline_at',record['created_at']+record['budget']['max_elapsed_seconds'])
            def remaining_seconds():
                return min(record['budget']['deadline_at']-time.time(),
                           record['budget']['max_elapsed_seconds']-base_elapsed-(time.monotonic()-start))
            while True:
                capture_identity,capture,event=self._capture(task_id)
                if capture['cancel_requested'] or capture['task']['status']=='cancelled':record['status']='owner_stopped';break
                if capture['task']['status']=='completed' and not capture['required_remaining_steps'] and not capture['required_unplanned_operations'] and record.get('verified_task_snapshot')==capture_identity:
                    record['status']='completed';break
                if record['budget']['turns_started']>=record['budget']['max_turns'] or remaining_seconds()<=0:
                    record['status']='budget_exhausted';break
                identity=uuid.uuid4().hex;number=record['budget']['turns_started']+1
                rows=[{'id':row['id'],'operation':row['operation'],'required':row.get('required',True),
                       'depends_on':row.get('depends_on',[]),'status':row['execution'].get('status'),
                       'attempt_count':len(row['execution'].get('attempts',[]))} for row in capture['steps']]
                context={'task_id':task_id,'original_intent':capture['task']['intent'],'source_revision':capture['source_revision'],
                         'source_sha256':capture['source_sha256'],'snapshot_handle':capture_identity,
                         'task_status':capture['task']['status'],'work':rows[:32],
                         'work_coverage':{'total_count':len(rows),'returned_count':min(len(rows),32),'omitted_count':max(0,len(rows)-32),'complete':len(rows)<=32},
                         'required_count':len(capture['requirements']),'remaining_step_ids':capture['required_remaining_steps'][:32],
                         'remaining_count':len(capture['required_remaining_steps'])+len(capture['required_unplanned_operations']),
                         'required_unplanned_operations':capture['required_unplanned_operations'],
                         'withheld_values_in_context':False,'budget':copy.deepcopy(record['budget'])}
                if capture.get('verification'):
                    context['verification']=copy.deepcopy(capture['verification'])
                    context['owned_diagnosis_ids']=copy.deepcopy(capture.get('owned_diagnosis_ids',[]))
                    if capture.get('authoring'):
                        context['authoring']=copy.deepcopy(capture['authoring'])
                        context['authoring_ownership']=copy.deepcopy(capture.get('authoring_ownership'))
                    context['previous_action_results']=copy.deepcopy(record['turns'][-1].get('execution_results',[])) if record['turns'] else []
                    contract=capture['task'].get('production_contract',{})
                    specs=[spec for gate in contract.get('gates',[]) for spec in gate.get('work',[])+gate.get('checks',[])]+contract.get('final_checks',[])
                    if ((not capture.get('authoring') and not capture.get('production_owner_pending')) or
                            (capture.get('authoring') or {}).get('producer_complete')) and any(spec.get('operation') in {'production.review_request','production.inspect_review'} for spec in specs):
                        from .control_wiring import review_context
                        context['visual_review']=review_context(self.service,{'limit':8})
                allowed=['task.run']+(sorted(VERIFICATION_ACTIONS|DIAGNOSIS_ACTIONS) if capture.get('verification') else [])
                if capture.get('authoring'):allowed+=sorted(AUTHORING_ACTIONS)
                message={'protocol':PROTOCOL,'request_id':identity,'kind':'propose','context':context,'allowed_actions':allowed}
                turn={'request_id':identity,'number':number,'status':'adapter_running','context_sha256':digest(context),'basis_event':event['event_hash']}
                record['budget']['turns_started']=number;record['turns'].append(turn);record['status']='running';atomic_json(path,record)
                def spawned(worker):record['active_worker']=worker;atomic_json(path,record)
                try:
                    response,receipt=self._call_adapter(config,message,self.runs/run_id/identity,task_id=task_id,on_spawn=spawned,
                        remaining_seconds=remaining_seconds())
                    record.pop('active_worker',None);turn.update(adapter_receipt=receipt,status='proposal_received')
                    if not isinstance(response,dict) or set(response)-{'protocol','request_id','actions','notes'} or response.get('protocol')!=PROTOCOL or response.get('request_id')!=identity:
                        raise ValueError('Adapter proposal has an invalid correlation or self-authored outcome')
                    actions=response.get('actions',[])
                    if not isinstance(actions,list) or len(actions)>4:raise ValueError('Adapter action list exceeds the finite admitted turn')
                    current_identity,current,_=self._capture(task_id)
                    if current['cancel_requested'] or current['task']['status']=='cancelled':record['status']='owner_stopped';break
                    if current_identity!=capture_identity:
                        turn['status']='stale_context';continue
                    if digest(self._configuration())!=digest(config):
                        record['status']='requires_reconfiguration';turn['status']='adapter_configuration_changed';break
                    if not actions:record['status']='requires_implementation';turn['status']='no_progress_proposal';break
                    turn['actions']=copy.deepcopy(actions);before=digest(current['task']);before_capture=current_identity;results=[];inquiry_progress=False
                    for action in actions:
                        operation,arguments=self._owned_action(action,task_id,current)
                        now_identity,now,_=self._capture(task_id)
                        if now['cancel_requested'] or now['task']['status']=='cancelled':record['status']='owner_stopped';break
                        if now_identity!=current_identity:
                            turn['status']='stale_context';break
                        if remaining_seconds()<=0:
                            record['status']='budget_exhausted';break
                        if self._body_basis(config)!=config['body_basis']:raise ValueError('Configured adapter bytes changed before action dispatch')
                        record['active_action']={'request_id':identity,'operation':operation,'task_id':task_id,
                                                 'arguments_sha256':digest(arguments),'read_only':operation in VERIFICATION_QUERIES|AUTHORING_QUERIES,
                                                 'before_task_sha256':before,'started_at':time.time()};atomic_json(path,record)
                        result=self._dispatch_owned_action(operation,arguments,task_id,current)
                        answer=self._action_result(operation,result,self.runs/run_id/identity,len(results))
                        results.append(answer)
                        if operation in VERIFICATION_QUERIES|AUTHORING_ACTIONS|DIAGNOSIS_ACTIONS or operation=='production.record_review':
                            fingerprint=digest({'operation':operation,'arguments':arguments,'result':answer})
                            seen=record.setdefault('inquiry_results',[])
                            if fingerprint not in seen:inquiry_progress=True;seen.append(fingerprint)
                        current_identity,current,_=self._capture(task_id)
                        record.pop('active_action',None);turn['execution_results']=results;record['verified_task_snapshot']=current_identity;atomic_json(path,record)
                        if operation=='task.run' and result['status'] not in {'completed','ready','running'}:break
                        if operation in {'verification.repair','verification.repair_from_diagnosis'} and result.get('status')!='ready':break
                    if record['status'] in {'owner_stopped','budget_exhausted'}:break
                    if turn['status']=='stale_context':continue
                    latest_identity,latest,_=self._capture(task_id);turn['status']='executed'
                    self._append_event(task_id,'actual_continuation_turn',{'run_id':run_id,'request_id':identity,'receipt_sha256':digest(receipt),'execution_results':results})
                    if latest.get('verification'):
                        progress=latest_identity!=before_capture or inquiry_progress
                        if not progress or latest['verification'].get('status') in {'integrity_error','escalated','cancelled'}:
                            record['status']='requires_inquiry';break
                    elif latest['task']['status'] not in {'completed','ready','running'} or digest(latest['task'])==before:
                        record['status']='requires_implementation';break
                except InterruptedError as exc:
                    record.pop('active_worker',None);turn.update(status='owner_stopped',error=str(exc));record['status']='owner_stopped';break
                except RequestEnvelopeRejected as exc:
                    record.pop('active_worker',None)
                    if record.get('active_action'):
                        # Do not infer absence of effects from an exception
                        # after dispatch. Keep its marker; a narrow recovery
                        # route must independently establish the outcome.
                        turn.update(status='failed',error=str(exc));record['status']='requires_reconciliation'
                    else:
                        rejected=exc.result()
                        rejected_path=self.runs/run_id/identity/('rejection-'+str(len(results))+'.json')
                        atomic_json(rejected_path,rejected)
                        results.append({'operation':action['operation'],'result':rejected,'complete':True,
                                        'rejection_receipt':{'path':str(rejected_path),'sha256':file_sha256(rejected_path)}})
                        turn.update(status='rejected',error=str(exc),execution_results=results)
                        record['status']='requires_inquiry'
                        self._append_event(task_id,'rejected_continuation_request',{
                            'run_id':run_id,'request_id':identity,'operation':action['operation'],
                            'receipt_path':str(rejected_path),'receipt_sha256':file_sha256(rejected_path)})
                    break
                except Exception as exc:
                    record.pop('active_worker',None);turn.update(status='failed',error=str(exc))
                    record['status']='budget_exhausted' if remaining_seconds()<=0 else 'failed';break
                finally:
                    failed_receipt=self.runs/run_id/identity/'receipt.json'
                    if 'adapter_receipt' not in turn and failed_receipt.is_file():turn['adapter_receipt']=json.loads(failed_receipt.read_text())
                    record['budget']['elapsed_seconds']=base_elapsed+time.monotonic()-start;atomic_json(path,record)
            record['finished_at']=time.time();record['budget']['elapsed_seconds']=base_elapsed+time.monotonic()-start;atomic_json(path,record)
            return self.status({'run_id':run_id})

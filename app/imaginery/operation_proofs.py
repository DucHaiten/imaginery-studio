"""Actual dispatcher execution witnesses for active goal obligations.

Producer execution and current quality are distinct obligations. Authoring
receipts retain the real before/after source, inputs and produced bytes. Read
evaluations additionally bind their current observation domain. Plan entries
are never consulted as execution evidence.
"""
from __future__ import annotations

import copy
from contextvars import ContextVar
from pathlib import Path
import secrets
import time

from .store import digest
from .provenance import file_sha256, source_basis
from .operation_status import PENDING, is_query, result_exit_code


INVOCATIONS=ContextVar('imaginery_dispatch_invocations',default=())
PREFLIGHT={'workflow.check','workflow.publish','task.run','verification.run'}
ASYNC={
    'authoring.produce':('authoring.read','session_id'),
    'render.start':('render.status','job_id'),'render.resume':('render.status','job_id'),
    'export.video':('render.status','job_id'),
    'convergence.run':('convergence.status','run_id'),'convergence.resume':('convergence.status','run_id'),
    'material.fit':('material.fit_status','run_id'),'material.fit_resume':('material.fit_status','run_id'),
}
CURRENT_CONTENT={'reference.evaluate','geometry.contact','space.validate','face.evaluate',
                 'workflow.observe','recording.verify','convergence.run','convergence.resume',
                 'material.fit','material.fit_resume'}
CURRENT_SOURCE={'render.start','render.resume','scene.validate','ink.observe'}
EXPORTS={'glb':'export.glb','project':'project.bundle','video':'export.video'}
PATH_KEYS={'path','output_path','image_path','alignment_path','manifest_path','input_manifest',
           'compiled_manifest','source_manifest','receipt_path','preview','png','exr','frame_record_path','snapshot_path'}


def goal_identity(source):
    workflow=source.get('workflow',{})
    return workflow.get('goal_id') or digest(workflow.get('goal',{}))


def invocation(project,operation):
    return INVOCATIONS.set(INVOCATIONS.get()+((str(Path(project).resolve()),operation),))


def invocation_end(token):
    INVOCATIONS.reset(token)


def _source_observation(source,basis):
    source=copy.deepcopy(source)
    for key in ('revision','workflow','selection','annotations','exports'):source.pop(key,None)
    return digest({'source':source,'assets':basis['assets'],'implementation':basis['implementation_hash'],
                   'geometry_compiler':basis.get('geometry_compiler_sha256')})


class OperationProofs:
    def __init__(self,workflow):
        self.workflow=workflow;self.store=workflow.store
        self.folder=workflow.folder/'operations';self.folder.mkdir(exist_ok=True)

    def _files(self,value,*,inputs=False,operation=None):
        files={}
        def visit(item,key=None,depth=0):
            if isinstance(item,dict):
                for name,child in item.items():
                    if name not in {'acceptance','basis','input_basis','current_basis','source','history','attempts'}:
                        visit(child,name,depth+1)
            elif isinstance(item,list):
                for child in item:visit(child,key,depth+1)
            elif isinstance(item,str):
                keys={'path','image','images','video','depth','mask','model','source_path','input_files','dependencies'} if inputs else PATH_KEYS
                if key not in keys:return
                if inputs and key=='path' and depth==1 and (operation or '').startswith(('export.','media.','project.bundle')):return
                path=self.store.resolve(item).resolve()
                if path.is_file():files[str(path)]=file_sha256(path)
        visit(value)
        return files

    def begin(self,operation,args,before):
        required=before.get('workflow',{}).get('goal',{}).get('required_operations',[])
        if operation not in required:return None
        return {'source':before,'files':self._files(args,inputs=True,operation=operation)}

    def _external(self,operation,args):
        if operation not in {'library.query','library.list','library.verify','library.instantiate'}:return None
        from .semantic_assets import SemanticLibrary
        from .store import ProjectStore
        store=ProjectStore.open(args['source_project']) if args.get('source_project') else self.store
        entry=args.get('id') if operation in {'library.verify','library.instantiate'} and not args.get('query_basis') else None
        return SemanticLibrary(store).dependency_basis(entry_id=entry,include_uses=operation=='library.list')

    def _presence(self,before,after):
        output=[]
        for collection in ('entities','lights','materials','actors','spaces','media_assets'):
            def identities(source):
                value=source.get(collection,{})
                return set(value) if isinstance(value,dict) else {x['id'] for x in value if isinstance(x,dict) and 'id' in x}
            old,new=identities(before),identities(after)
            output.extend({'collection':collection,'id':key,'present':True} for key in sorted(new-old))
            output.extend({'collection':collection,'id':key,'present':False} for key in sorted(old-new))
        return output

    def record(self,operation,args,result,*,before=None,started=None,native=None,record_id=None):
        self.store.refresh();after=self.store.snapshot()
        if operation not in after.get('workflow',{}).get('goal',{}).get('required_operations',[]):return None
        before=before or after
        pending=operation in ASYNC and isinstance(result,dict) and str(result.get('status','')).lower() in PENDING
        if not native and not pending and (result_exit_code(result,allow_pending=False) and not is_query(operation)
                                          or isinstance(result,dict) and result.get('ok') is False):return None
        basis=source_basis(after,self.store.project_dir);old_basis=source_basis(before,self.store.project_dir)
        mode='source' if operation in CURRENT_SOURCE else 'content' if operation in CURRENT_CONTENT else 'execution'
        if operation=='geometry.intersections' and 'vertices' not in args:mode='content'
        if native:mode='source'
        inputs=(started or {}).get('files',self._files(args,inputs=True,operation=operation))
        artifacts={} if operation=='recording.start' else self._files(result)
        if native:artifacts={native['path']:native['sha256']}
        record={'schema':'imaginery.operation-proof/1','id':record_id or secrets.token_hex(16),
            'project_id':after['id'],'goal_id':goal_identity(after),'operation':operation,'arguments_hash':digest(args),
            'arguments':copy.deepcopy(args),'status':'pending' if pending else 'produced' if native else 'completed',
            'source_before':old_basis,'source_after':basis,'implementation_hash':basis['implementation_hash'],
            'binding_mode':mode,'binding':_source_observation(after,basis) if mode=='source' else basis['content_fingerprint'] if mode=='content' else None,
            'input_files':inputs,'artifacts':[{'path':path,'sha256':sha} for path,sha in sorted(artifacts.items())],
            'presence':self._presence(before,after),'created_at':time.time(),
            'result_hash':digest(result),'external_dependency':self._external(operation,args),
            'scope':'actual successful execution; current quality remains subject to the other goal criteria'}
        if pending:
            status_op,key=ASYNC[operation];identifier=result.get('id',result.get(key))
            if identifier is None:return None
            record['pending_query']={'operation':status_op,'args':{key:identifier}}
        if native:record['native_validation']=copy.deepcopy(native)
        self.workflow._seal(self.folder/(record['id']+'.json'),record)
        return record

    def records(self,source):
        output=[]
        for path in self.folder.glob('*.json'):
            try:
                record=self.workflow._read_sealed(path)
                if record.get('project_id')==source['id'] and record.get('goal_id')==goal_identity(source):output.append(record)
            except (OSError,ValueError,KeyError,TypeError):continue
        return output

    def resolve_pending(self,reader):
        source=self.store.snapshot()
        for record in self.records(source):
            if record['status']!='pending':continue
            query=record['pending_query']
            try:result=reader(query['operation'],query['args'])
            except (OSError,ValueError,KeyError,RuntimeError):continue
            authoring_completion=None
            if record['operation']=='authoring.produce':
                # Assess the owned checkpoint without advancing a producer as
                # a side effect of workflow.check or another read evaluation.
                if (result.get('session_id')!=query['args']['session_id']
                        or not result.get('producer_complete')
                        or not result.get('current',{}).get('matches_checkpoint')):continue
                authoring_completion={key:result[key] for key in ('session_id','checkpoint_id')}
                authoring_completion['source_hash']=result['checkpoint']['source_hash']
                result={'status':'completed','authoring':result,
                        'scope':'Completed producer checkpoint; original product checks remain required.'}
            if str(result.get('status','')).lower() in PENDING:continue
            if result_exit_code(result,allow_pending=False) or result.get('is_current') is False:continue
            saved=self.record(record['operation'],record['arguments'],result,record_id=record['id'])
            if saved:
                saved['source_before']=record['source_before'];saved['input_files']=record['input_files']
                saved['submitted_source_basis']=record['source_after']
                if authoring_completion:
                    saved['authoring_completion']=authoring_completion
                    saved['presence']=copy.deepcopy(record.get('presence',[]))+saved['presence']
                self.workflow._seal(self.folder/(saved['id']+'.json'),saved)

    def native(self,kind,path,sha,basis,validation):
        source=self.store.snapshot();operation=EXPORTS[kind]
        if operation not in source.get('workflow',{}).get('goal',{}).get('required_operations',[]):return None
        record_id='native-'+digest([goal_identity(source),operation,sha,basis['fingerprint']])[:32]
        return self.record(operation,{}, {'status':'validated','sha256':sha},native={
            'kind':kind,'path':str(path),'sha256':sha,'input_basis':basis,'validation':validation},record_id=record_id)

    def relocate_native(self,record,path):
        if not record:return
        record['artifacts'][0]['path']=str(path);record['native_validation']['path']=str(path)
        self.workflow._seal(self.folder/(record['id']+'.json'),record)

    def _valid(self,record,source,basis):
        if record['status'] not in {'completed','produced'} or record['implementation_hash']!=basis['implementation_hash']:return False
        if record['binding_mode']=='content' and record['binding']!=basis['content_fingerprint']:return False
        if record['binding_mode']=='source' and record['binding']!=_source_observation(source,basis):return False
        if record.get('native_validation',{}).get('input_basis',{}).get('fingerprint',basis['fingerprint'])!=basis['fingerprint']:return False
        for file,sha in record.get('input_files',{}).items():
            if not Path(file).is_file() or file_sha256(file)!=sha:return False
        self.workflow._verify_artifacts(record)
        for effect in record.get('presence',[]):
            value=source.get(effect['collection'],{})
            present=effect['id'] in value if isinstance(value,dict) else any(x.get('id')==effect['id'] for x in value if isinstance(x,dict))
            if present!=effect['present']:return False
        if record.get('external_dependency')!=self._external(record['operation'],record.get('arguments',{})):return False
        return True

    def evaluate(self,source,*,preflight=True):
        required=list(dict.fromkeys(source.get('workflow',{}).get('goal',{}).get('required_operations',[])))
        basis=source_basis(source,self.store.project_dir);found={};invalid=[]
        for record in sorted(self.records(source),key=lambda r:r['created_at']):
            if record['operation'] not in required:continue
            try:valid=self._valid(record,source,basis)
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):valid=False
            if valid:found[record['operation']]=record
            else:invalid.append({'operation':record['operation'],'id':record['id'],'status':record['status']})
        active={name for project,name in INVOCATIONS.get() if project==str(self.store.project_dir.resolve())}
        # This method is called by the real workflow evaluator. Its check is
        # allowed to assess its own completion while all other criteria run.
        if preflight:active.add('workflow.check')
        for operation in (PREFLIGHT&active&set(required)) if preflight else ():
            found[operation]={'operation':operation,'provider':'actual_dispatch_preflight','artifacts':[],
                'scope':'this real invocation is computing acceptance; completion is contingent on every other criterion'}
        missing=[name for name in required if name not in found]
        return ('PASS' if not missing else 'FAIL'),{'required_operations':required,'missing_operations':missing,
            'observations':list(found.values()),'invalid_receipts':invalid,
            'scope':'actual dispatcher/body execution, verified current inputs and producer outputs; no plan-presence proof'}

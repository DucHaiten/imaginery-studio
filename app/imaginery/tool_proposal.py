"""Actual owner-configured proposal transport and a private finite-IR build job.

The configured process is a concrete local endpoint, not a claim that a model
exists. Its response is untrusted data. Only the already admitted finite AST
grammar can become a candidate, and separate withheld qualification remains
mandatory before ordinary Factory use or publication.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid

from .file_lock import exclusive_file_lock
from .provenance import file_sha256
from .store import atomic_json,digest

PROTOCOL='imaginery.tool-proposal/1'
ORIGIN_SCHEMA='imaginery.external-proposal-origin/1'
SCOPE='Owner-configured local process, actual compiler job and finite pure AST candidate; model quality, arbitrary native code and OS sandbox authority are unqualified.'
SPEC_KEYS={'id','version','inputs','output','grammar','limits','required_inputs','tolerance','meaning','assumptions','semantic_signature','effects'}
TYPE_KEYS={'kind','size','dimensions','frame','clock','role','domain','information'}


def _integer(value,name,low,high):
    if type(value) is not int or not low<=value<=high:raise ValueError(name+' exceeds its admitted integer range')
    return value


def _identifier(value,length=32):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{'+str(length)+'}',value):raise ValueError('Invalid owned proposal identity')
    return value


def _bytes(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')


def _output_bytes(folder):
    """Observe live output sizes while atomic writers publish adjacent files.

    A temporary name can disappear between directory enumeration and stat when
    a worker renames it to its published name. The next poll and the mandatory
    post-exit scan observe that published file. Missing directories, permission
    errors and other I/O failures still propagate.
    """
    total=0
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name in {'input.json','job.json'}:continue
            try:info=entry.stat()
            except FileNotFoundError:continue
            if stat.S_ISREG(info.st_mode):total+=info.st_size
    return total


def _body_basis(config):
    return [{'path':name,'sha256':file_sha256(name) if Path(name).is_file() else None} for name in config['dependency_paths']]


def candidate_origin_basis(record,candidate_folder):
    """Read current retained origin bytes, preserving missing/changed witnesses."""
    origin=record.get('origin',{})
    if origin.get('kind')!='configured_external_proposal':return None
    identity=_identifier(origin.get('proposal_id'));project=Path(candidate_folder).parents[2].resolve()
    owned=(project/'history'/'tool-proposals'/identity).resolve();path=Path(origin.get('origin_path','')).resolve()
    if not path.is_relative_to(owned):raise ValueError('External proposal origin path is outside its owned attempt')
    output={'kind':origin['kind'],'proposal_id':identity,'origin_file':{'path':str(path),'sha256':file_sha256(path) if path.is_file() else None},
            'actual_files':{},'origin_verifier_sha256':file_sha256(__file__),'integrity':'missing' if not path.is_file() else 'unverified'}
    if not path.is_file():return output
    try:
        manifest=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(manifest.get('actual_files'),dict):raise ValueError('Origin does not declare its exact actual artifacts')
        for name in manifest['actual_files']:
            artifact=Path(name).resolve()
            if not artifact.is_relative_to(owned):raise ValueError('Origin artifact is outside its owned proposal attempt')
            output['actual_files'][str(artifact)]=file_sha256(artifact) if artifact.is_file() else None
        output['integrity']='observed'
    except (OSError,ValueError,TypeError) as exc:
        output.update(integrity='invalid_manifest',error=str(exc))
    return output


def verify_candidate_origin(record,candidate_folder):
    """Validate immutable actual build provenance, not a provider's success flag.

The producing adapter is historical provenance, so upgrading that adapter does
not silently replace or invalidate its retained old output. The finite runtime
is separately pinned by the ordinary SynthesisFactory candidate reader.
"""
    origin=record.get('origin',{})
    if origin.get('kind')!='configured_external_proposal':raise ValueError('Unknown external candidate origin')
    project=Path(candidate_folder).parents[2].resolve()
    path=Path(origin.get('origin_path','')).resolve()
    owned=(project/'history'/'tool-proposals'/_identifier(origin['proposal_id'])).resolve()
    if not path.is_relative_to(owned) or not path.is_file() or file_sha256(path)!=origin.get('origin_sha256'):
        raise ValueError('External proposal origin is absent, changed or outside its owned record')
    manifest=json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('schema')!=ORIGIN_SCHEMA or manifest.get('project_id')!=record.get('project_id') or manifest.get('proposal_id')!=origin['proposal_id']:
        raise ValueError('External proposal origin belongs to another actual project/attempt')
    if manifest.get('program_sha256')!=record['result']['ir']['program_sha256'] or manifest.get('spec_sha256')!=record['result']['spec_sha256']:
        raise ValueError('External proposal compiler output differs from its sealed candidate')
    for name,sha in manifest['actual_files'].items():
        artifact=Path(name).resolve()
        if not artifact.is_relative_to(owned) or not artifact.is_file() or file_sha256(artifact)!=sha:
            raise ValueError('Retained actual provider/compiler artifact changed')
    for kind in ('provider','compiler'):
        receipt=json.loads(Path(manifest[kind+'_receipt']).read_text(encoding='utf-8'))
        if receipt.get('process_exit_code')!=0 or receipt.get('status')!='executed' or not receipt.get('worker_admission',{}).get('bound_before_provider_or_compiler'):
            raise ValueError('External proposal lacks an actual admitted successful '+kind+' job')
    return manifest


class ToolProposal:
    def __init__(self,service):
        self.service=service;self.store=service.store
        self.folder=self.store.project_dir/'history'/'tool-proposals';self.folder.mkdir(parents=True,exist_ok=True)

    def _configuration(self):
        path=self.folder/'provider.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    def _run_job(self,role,payload,config,folder,*,cancel_path=None):
        from .resource_pool import admitted,process_tree_memory,ResourcePool,current_lineage
        from .process_utils import process_group_options,terminate_process_tree
        if role=='adapter' and _body_basis(config)!=config['body_basis']:raise ValueError('Configured proposal provider implementation changed')
        data=_bytes(payload)
        if len(data)>config['max_context_bytes']:raise ValueError('Actual proposal context exceeds its granted byte budget')
        folder.mkdir(parents=True,exist_ok=True);(folder/'input.json').write_bytes(data)
        job={'role':role,'input_sha256':file_sha256(folder/'input.json'),'timeout_seconds':config['timeout_seconds']}
        if role=='adapter':job['adapter']=config
        atomic_json(folder/'job.json',job)
        code_paths=[Path(__file__),Path(__file__).with_name('tool_proposal_worker.py'),Path(__file__).with_name('synthesis.py'),Path(sys.executable).resolve()]
        toolchain={str(path):file_sha256(path) for path in code_paths}
        env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(path) for path in sys.path if path)
        env['PYTHONUTF8']='1'
        for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
            env[name]=str(config['resources']['cpu'])
        started=time.monotonic();peak=0;process=None;failure=None;receipt=None
        lineage=current_lineage()
        if lineage is None:lineage=ResourcePool().new_lineage('proposal:'+self.store.source['id'],folder.name+'-'+uuid.uuid4().hex)
        cancelled=lambda:bool(cancel_path and Path(cancel_path).exists())
        with admitted(config['resources'],label='proposal:'+role,timeout=config['timeout_seconds'],cancel=cancelled,
                      lineage_id=lineage['lineage_id'],lineage_scope=lineage['owner_scope']) as lease:
            try:
                with (folder/'worker-stdout.txt').open('wb') as stdout,(folder/'worker-stderr.txt').open('wb') as stderr:
                    command=[sys.executable,'-X','utf8','-m','imaginery.tool_proposal_worker',str(folder/'job.json'),'--admission-lease',lease.id]
                    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=env,cwd=folder,**process_group_options())
                    lease.bind_process(process.pid,owns_process_group=True)
                    process.stdin.write((_bytes({'lease_id':lease.id,'owner_pid':os.getpid(),'worker_pid':process.pid})+b'\n'))
                    process.stdin.flush();process.stdin.close();process.stdin=None
                    while True:
                        if cancelled():raise InterruptedError('Owner stopped the actual proposal/compiler job')
                        if time.monotonic()-started>config['timeout_seconds']:raise TimeoutError('Actual proposal/compiler job exceeded its original deadline')
                        if _output_bytes(folder)>config['max_output_bytes']:raise ValueError('Actual proposal/compiler output exceeds its finite byte budget')
                        measured=process_tree_memory(process.pid);peak=max(peak,measured['rss_bytes'])
                        if measured['rss_bytes']>config['resources']['ram_bytes']:raise MemoryError('Actual proposal process tree exceeded its admitted RAM reservation')
                        try:process.wait(timeout=.025);break
                        except subprocess.TimeoutExpired:continue
                if process.returncode:raise RuntimeError('Actual '+role+' job failed: '+(folder/'worker-stderr.txt').read_text(encoding='utf-8',errors='replace')[-2000:])
                if _output_bytes(folder)>config['max_output_bytes']:
                    raise ValueError('Actual proposal/compiler output exceeds its finite byte budget')
                if role=='adapter' and _body_basis(config)!=config['body_basis']:raise ValueError('Configured proposal provider changed during its actual turn')
                if {name:file_sha256(name) for name in toolchain}!=toolchain:raise ValueError('Actual proposal toolchain changed while the job was running')
                output=json.loads((folder/'output.json').read_text(encoding='utf-8'))
            except BaseException as exc:
                failure=exc
                if process is not None:terminate_process_tree(process);process.wait()
            finally:
                if process is not None:lease.measured(pid=process.pid,peak_rss_bytes=peak)
                admission=folder/'admission.json'
                receipt={'role':role,'status':'failed' if failure else 'executed','error':str(failure) if failure else None,
                         'process_exit_code':process.returncode if process is not None else None,
                         'worker_pid':process.pid if process is not None else None,
                         'worker_admission':json.loads(admission.read_text(encoding='utf-8')) if admission.is_file() else None,
                         'input_path':str(folder/'input.json'),'input_sha256':file_sha256(folder/'input.json'),
                         'output_path':str(folder/'output.json'),'output_sha256':file_sha256(folder/'output.json') if (folder/'output.json').is_file() else None,
                         'toolchain':toolchain,'provider_body_basis':config.get('body_basis') if role=='adapter' else None,
                         'elapsed_seconds':time.monotonic()-started,'original_timeout_seconds':config['timeout_seconds'],
                         'peak_process_tree_rss_bytes':peak,'resource_admission':lease.record(),'scope':SCOPE}
                atomic_json(folder/'receipt.json',receipt)
        if failure:raise failure
        return output,receipt

    def configure(self,request):
        if request.get('profile')!='owner_configured_local_process':raise ValueError('An actual proposal provider needs an explicit owner-configured local-process profile')
        argv=request.get('argv');declared=request.get('dependency_paths',[])
        if not isinstance(argv,list) or not 1<=len(argv)<=64 or not all(isinstance(value,str) and '\0' not in value and len(value)<=32768 for value in argv):
            raise ValueError('Proposal command must be a bounded structured argv')
        if not isinstance(declared,list) or len(declared)>128 or not all(isinstance(name,str) for name in declared):raise ValueError('Proposal dependencies must be bounded actual paths')
        executable=shutil.which(argv[0])
        if not executable:return {'status':'provider_not_available','reason':'Configured proposal executable is unavailable','scope':SCOPE}
        argv=[str(Path(executable).resolve()),*argv[1:]]
        paths=set(declared)|{argv[0]};paths.update(str(Path(value).resolve()) for value in argv[1:] if Path(value).is_file())
        if '-m' in argv and len(paths)==1:
            return {'status':'provider_not_available','reason':'A module-based proposal provider needs its actual implementation file in dependency_paths','scope':SCOPE}
        if any(not Path(name).is_file() for name in paths):return {'status':'provider_not_available','reason':'Configured proposal dependency bytes are unavailable','scope':SCOPE}
        resources={'cpu':1,'ram_bytes':256000000,**copy.deepcopy(request.get('resources',{}))}
        if set(resources)-{'cpu','ram_bytes'}:raise ValueError('This proposal profile admits CPU/RAM process reservations only')
        _integer(resources['cpu'],'proposal CPU reservation',1,128);_integer(resources['ram_bytes'],'proposal RAM reservation',1000000,128000000000)
        config={'protocol':PROTOCOL,'profile':request['profile'],'provider_id':request.get('provider_id','configured-local-proposal'),
                'argv':argv,'dependency_paths':sorted(str(Path(name).resolve()) for name in paths),'resources':resources,
                'timeout_seconds':_integer(request.get('timeout_seconds',15),'proposal deadline',1,60),
                'max_context_bytes':_integer(request.get('max_context_bytes',128000),'proposal context budget',4096,1000000),
                'max_output_bytes':_integer(request.get('max_output_bytes',256000),'proposal output budget',4096,4000000),
                'scope':SCOPE}
        config['body_basis']=_body_basis(config);identity=uuid.uuid4().hex;folder=self.folder/('probe-'+identity)
        actual,receipt=self._run_job('adapter',{'protocol':PROTOCOL,'request_id':identity,'kind':'describe'},config,folder)
        response=actual['response']
        if not isinstance(response,dict) or response.get('protocol')!=PROTOCOL or response.get('request_id')!=identity or 'finite_ast.propose' not in response.get('capabilities',[]):
            raise ValueError('Actual configured process did not admit the finite-AST proposal protocol')
        config['probe_receipt']=receipt;config['configured_ns']=time.time_ns();atomic_json(self.folder/'provider.json',config)
        return {'status':'configured','provider_id':config['provider_id'],'actual_probe':receipt,'scope':SCOPE}

    def _public_request(self,request):
        from .synthesis import normalize_spec,_cases
        if set(request)-{'spec','training_cases','validation_commitment','context','proposal_id','cancel_path'}:
            raise ValueError('External proposal input may contain public context and an opaque validation commitment only')
        raw=request['spec']
        if not isinstance(raw,dict) or set(raw)-SPEC_KEYS:raise ValueError('ToolSpec has undeclared fields outside the public proposal contract')
        for descriptor in list(raw.get('inputs',{}).values())+[raw.get('output',{})]:
            if not isinstance(descriptor,dict) or set(descriptor)-TYPE_KEYS:raise ValueError('Typed proposal descriptor contains undeclared context')
        spec=normalize_spec(raw);training=copy.deepcopy(request['training_cases']);_cases(spec,training)
        commitment=_identifier(request['validation_commitment'],64);context=copy.deepcopy(request.get('context',{}))
        if not isinstance(context,dict) or set(context)-{'intent','constraints'}:raise ValueError('Only explicit public intent/constraints may enter proposal context')
        return {'spec':spec,'training_cases':training,'validation_commitment':commitment,'context':context}

    def propose(self,request):
        from .synthesis import SynthesisFactory,SCHEMA,compile_ir
        public=self._public_request(request);config=self._configuration()
        if config is None:return {'status':'provider_not_available','required_need':public['spec'],'eligible_route':'factory.synthesize','scope':SCOPE}
        if _body_basis(config)!=config['body_basis']:return {'status':'provider_not_available','required_need':public['spec'],'reason':'Configured proposal implementation changed','scope':SCOPE}
        identity=_identifier(request['proposal_id']) if request.get('proposal_id') else uuid.uuid4().hex
        folder=self.folder/identity;record_path=folder/'proposal.json';request_hash=digest(public)
        with exclusive_file_lock(self.folder/(identity+'.lock')):
            if record_path.is_file():
                prior=json.loads(record_path.read_text(encoding='utf-8'))
                if prior['request_sha256']!=request_hash:raise ValueError('An owned proposal attempt cannot change its original public input or withheld commitment')
                if prior['status']=='candidate':
                    SynthesisFactory(self.store)._read(prior['candidate']['candidate_id']);return prior['candidate']
                return {**prior,'status':'requires_reconciliation' if prior['status']=='proposing' else prior['status']}
            folder.mkdir(parents=True,exist_ok=True)
            record={'proposal_id':identity,'project_id':self.store.source['id'],'status':'proposing','request_sha256':request_hash,
                    'public_request':public,'configured_provider_sha256':digest(config),'created_ns':time.time_ns(),'scope':SCOPE}
            atomic_json(record_path,record)
            message={'protocol':PROTOCOL,'request_id':identity,'kind':'propose','spec':public['spec'],
                     'training_cases':public['training_cases'],'context':public['context'],'allowed_response':'finite_ast'}
            try:
                actual,provider_receipt=self._run_job('adapter',message,config,folder/'provider',cancel_path=request.get('cancel_path'))
                response=actual['response'];record['actual_provider_response']=copy.deepcopy(response)
                if not isinstance(response,dict) or set(response)-{'protocol','request_id','ast','notes'} or response.get('protocol')!=PROTOCOL or response.get('request_id')!=identity or not isinstance(response.get('ast'),dict):
                    raise ValueError('Actual proposal response has no admitted reusable AST body or contains a self-authored outcome')
                if digest(self._configuration())!=digest(config):raise ValueError('Current proposal-provider configuration changed before compiler dispatch')
                compiled,compiler_receipt=self._run_job('compile',{'spec':public['spec'],'ast':response['ast'],'training_cases':public['training_cases']},config,folder/'compiler',cancel_path=request.get('cancel_path'))
                if compiled.get('status')!='compiled' or compiled.get('ir')!=compile_ir(response['ast'],public['spec']):
                    raise ValueError('Actual compiler artifact is not the independently derived admitted finite program')
                actual_files={str(path):file_sha256(path) for name in ('provider','compiler') for path in (folder/name).iterdir() if path.is_file()}
                origin={'schema':ORIGIN_SCHEMA,'proposal_id':identity,'project_id':self.store.source['id'],
                        'request_sha256':request_hash,'program_sha256':compiled['ir']['program_sha256'],
                        'spec_sha256':compiled['spec_sha256'],'provider_receipt':str(folder/'provider'/'receipt.json'),
                        'compiler_receipt':str(folder/'compiler'/'receipt.json'),'actual_files':actual_files,
                        'validation_values_available_to_provider':False,'validation_values_available_to_compiler':False,
                        'scope':SCOPE}
                atomic_json(folder/'origin.json',origin)
                result={'status':'candidate','ast':response['ast'],'ir':compiled['ir'],'type':compiled['type'],
                        'dependencies':compiled['dependencies'],'statistics':compiled['statistics'],
                        'spec_sha256':compiled['spec_sha256'],'origin_kind':'configured_external_proposal',
                        'search_complete':False,'scope':'Actual external finite-AST proposal and owned compiler artifact; independent qualification is still required.'}
                factory=SynthesisFactory(self.store);candidate_id=uuid.uuid4().hex;target=factory._path(candidate_id);target.mkdir(parents=True)
                candidate={'schema':SCHEMA,'candidate_id':candidate_id,'project_id':self.store.source['id'],
                           'spec':public['spec'],'training_cases':public['training_cases'],'validation_commitment':public['validation_commitment'],
                           'result':result,'created_ns':time.time_ns(),'interpreter_sha256':file_sha256(Path(__file__).with_name('synthesis.py')),
                           'origin':{'kind':'configured_external_proposal','proposal_id':identity,'origin_path':str(folder/'origin.json'),
                                     'origin_sha256':file_sha256(folder/'origin.json')}}
                atomic_json(target/'candidate.json',candidate)
                seal={'candidate_sha256':file_sha256(target/'candidate.json'),'sealed_ns':time.time_ns(),
                      'validation_values_available_to_search':False,'validation_values_available_to_proposer':False}
                atomic_json(target/'seal.json',seal)
                verify_candidate_origin(candidate,target)
                returned={**result,'candidate_id':candidate_id,'proposal_id':identity,'sealed':seal,
                          'candidate_path':str(target/'candidate.json'),'qualification':'not_run',
                          'provider_receipt':provider_receipt,'compiler_receipt':compiler_receipt}
                record.update(status='candidate',candidate=returned,finished_ns=time.time_ns());atomic_json(record_path,record)
                return returned
            except Exception as exc:
                record.update(status='cancelled' if isinstance(exc,InterruptedError) else 'requires_implementation',
                              error=type(exc).__name__+': '+str(exc),finished_ns=time.time_ns())
                for kind in ('provider','compiler'):
                    path=folder/kind/'receipt.json'
                    if path.is_file():record[kind+'_receipt']=json.loads(path.read_text(encoding='utf-8'))
                atomic_json(record_path,record)
                return record

    def status(self,request):
        identity=_identifier(request['proposal_id']);path=self.folder/identity/'proposal.json'
        record=json.loads(path.read_text(encoding='utf-8'))
        if record['status']=='candidate':
            from .synthesis import SynthesisFactory
            try:
                folder,_,_=SynthesisFactory(self.store)._read(record['candidate']['candidate_id']);record['candidate_integrity']='current'
                qualification=folder/'qualification.json'
                record['qualification_status']=json.loads(qualification.read_text(encoding='utf-8')).get('status') if qualification.is_file() else 'not_run'
            except (OSError,ValueError,KeyError) as exc:record.update(candidate_integrity='stale',current_error=str(exc))
        return record

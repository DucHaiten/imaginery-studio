"""Owned proposal transport/compiler supervisor; generated source is never exec'd."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def _sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
    return digest.hexdigest()


def _ast_shape(ast,max_nodes):
    count=0;stack=[ast]
    while stack:
        node=stack.pop();count+=1
        if count>max_nodes:raise ValueError('Proposed AST exceeds the admitted finite node budget')
        if not isinstance(node,dict) or not isinstance(node.get('op'),str):raise ValueError('A proposal must contain an actual finite AST body')
        if node['op'] in {'input','constant'}:
            if set(node)!={'op','name'} or not isinstance(node['name'],str):raise ValueError('Malformed finite AST terminal')
        else:
            if set(node)!={'op','args'} or not isinstance(node['args'],list):raise ValueError('Malformed finite AST operation')
            stack.extend(node['args'])
    return count


def main():
    if len(sys.argv)!=4 or sys.argv[2]!='--admission-lease':raise ValueError('Proposal worker requires its real parent admission gate')
    folder=Path(sys.argv[1]).parent;job=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    token=sys.stdin.readline(4096)
    if not token or not token.endswith('\n'):raise RuntimeError('Proposal owner closed the gate before admission')
    gate=json.loads(token)
    if set(gate)!={'lease_id','owner_pid','worker_pid'} or gate['lease_id']!=sys.argv[3] or gate['worker_pid']!=os.getpid():
        raise ValueError('Proposal gate is not bound to this actual worker')
    from .jobs import _process_identity
    from .resource_pool import ResourcePool
    from .store import atomic_json,digest
    row=ResourcePool().status()['leases'].get(gate['lease_id'])
    if (not row or row.get('owner_pid')!=gate['owner_pid'] or row.get('measured_pid')!=os.getpid()
            or row.get('worker_identity')!=_process_identity(os.getpid())
            or row.get('owner_identity')!=_process_identity(gate['owner_pid'])):
        raise ValueError('Proposal worker has no live owner-bound resource reservation')
    atomic_json(folder/'admission.json',{**gate,'worker_identity':row['worker_identity'],'owner_identity':row['owner_identity'],
                'role':job['role'],'bound_before_provider_or_compiler':True,'worker_source_sha256':_sha(__file__)})
    data=(folder/'input.json').read_bytes()
    if _sha(folder/'input.json')!=job['input_sha256']:raise ValueError('Owned job input changed before admission')
    payload=json.loads(data)
    if job['role']=='adapter':
        config=job['adapter']
        for item in config['body_basis']:
            if not Path(item['path']).is_file() or _sha(item['path'])!=item['sha256']:
                raise ValueError('Actual configured proposal implementation changed')
        # This explicitly trusted local process inherits the owned supervisor's
        # group. It is a transport endpoint, not a claim of arbitrary-code OS
        # isolation. Generated response data never becomes an executable here.
        with (folder/'provider-stdout.json').open('wb') as out,(folder/'provider-stderr.txt').open('wb') as err:
            process=subprocess.Popen(config['argv'],stdin=subprocess.PIPE,stdout=out,stderr=err,cwd=folder)
            actual={'pid':process.pid,'identity':_process_identity(process.pid),'started_ns':time.time_ns()}
            atomic_json(folder/'provider-started.json',actual)
            try:process.communicate(data,timeout=job['timeout_seconds'])
            finally:
                if process.poll() is None:process.kill();process.communicate()
        if process.returncode:raise RuntimeError('Actual proposal provider exited with code '+str(process.returncode))
        response=json.loads((folder/'provider-stdout.json').read_text(encoding='utf-8'))
        output={'response':response,'provider_process':actual,'process_exit_code':process.returncode,
                'provider_stdout_sha256':_sha(folder/'provider-stdout.json'),'provider_stderr_sha256':_sha(folder/'provider-stderr.txt')}
    elif job['role']=='compile':
        if set(payload)!={'spec','ast','training_cases'}:raise ValueError('Compiler input contains undeclared context')
        from .synthesis import normalize_spec,compile_ir,infer_ast,execute_ir,_cases,_matches
        spec=normalize_spec(payload['spec']);count=_ast_shape(payload['ast'],spec['limits']['max_nodes'])
        _cases(spec,payload['training_cases']);program=compile_ir(payload['ast'],spec)
        typ,bounds,dependencies=infer_ast(payload['ast'],spec);tolerance=spec.get('tolerance',{})
        absolute=tolerance.get('absolute',1e-9);relative=tolerance.get('relative',1e-9);observations=[]
        for case in payload['training_cases']:
            actual=execute_ir(program,case['input'])
            observed={'input_sha256':digest(case['input']),'expected_sha256':digest(case['expected']),
                      'observed':actual,'passed':_matches(actual['value'],case['expected'],absolute,relative)}
            observations.append(observed)
        atomic_json(folder/'public-observations.json',observations)
        if not all(item['passed'] for item in observations):raise ValueError('Actual proposed body fails the unchanged public examples')
        output={'status':'compiled','ast':payload['ast'],'ir':program,'type':typ.record(),
                'dependencies':sorted(dependencies),'public_observations':observations,
                'statistics':{'actual_ast_nodes':count,'enumeration_performed_by_host':False},
                'spec_sha256':digest(spec),'compiler_module_sha256':_sha(Path(__file__).with_name('synthesis.py'))}
    else:raise ValueError('Unknown owned proposal worker role')
    atomic_json(folder/'output.json',output)


if __name__=='__main__':main()

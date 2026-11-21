#!/usr/bin/env python3
"""Execute v0.5.1 platform checks and retain unresolved full-scope obligations."""
from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tools'),str(ROOT/'app')]
from package_v051 import (
    VERSION, _digest, app_version, capture_scope, collect_physical_gpu, file_record,
    inventory, junit_summary, load_upgrade_contract, open_inventory, platform_name,
    qualification_identity, source_identity, validate_plan_coverage, verify_runtime, write,
)
from imaginery.upgrade_contract import assess_coverage


def scope_check(root, out, contract, source, plan_path=None, project=None, loop_id=None):
    plan = json.loads(Path(plan_path).read_text(encoding='utf-8')) if plan_path else open_inventory(contract)
    validation = validate_plan_coverage(plan,contract)
    write(out/'full-scope-plan.json',plan)
    if not validation['valid'] or not validation['ready']:
        result = assess_coverage(plan,{},contract)
        write(out/'full-scope-assessment.json',result)
        return result
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    from imaginery.store import ProjectStore
    from imaginery.service import StudioService
    from imaginery.verification_loop import VerificationLoop
    if loop_id and project is None: raise ValueError('An existing loop needs its actual project')
    store = ProjectStore(project) if project else ProjectStore.create(out/'scope-project')
    service = StudioService(store)
    try:
        controller = VerificationLoop(service)
        if loop_id:
            status = controller.status({'loop_id':loop_id})
            if status['contract']!=plan: raise ValueError('Supplied plan differs from retained original loop contract')
        else:
            status = controller.create(plan)
            # Continue completed operation budgets, but stop at a real pending
            # job, repair, cancellation or host deadline. Never repeat a failed
            # tail or weaken a predicate to manufacture a passing result.
            deadline = time.monotonic()+900
            for _ in range(20):
                status = controller.run({'loop_id':status['loop_id'],'max_steps':1000})
                if (status.get('status')!='incomplete' or status.get('pending') or status.get('current_blockers')
                        or time.monotonic()>=deadline): break
        result = assess_coverage(status['contract'],status,contract,basis_validator=controller.is_basis_current)
        write(out/'full-scope-assessment.json',result)
        if result['complete']:
            result = capture_scope(controller,status['loop_id'],out/'full-scope-capsule',contract,source=source)
        return result
    finally:
        service.manager.close()


def run(args):
    root, out = args.root.resolve(), args.output.resolve()
    if out.exists(): raise FileExistsError('Use a new v0.5.1 qualification directory')
    if out.is_relative_to(root): raise ValueError('Qualification outputs must be outside the frozen application stage')
    out.mkdir(parents=True)
    contract = load_upgrade_contract(root/'app/imaginery/specs/upgrade_v051_contract.json')
    report = {'schema':'imaginery.platform-qualification.v051','version':VERSION,'status':'blocked',
              'started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'platform':platform_name(root),'execution_root':str(root),'source':None,
              'contract_sha256':contract['contract_sha256'],'tests_status':'not_run',
              'checks':[],'blockers':[],'runtime_protocol_version':'0.5.0',
              'release_status':'requires_separate_full_scope_cross_platform_and_physical_gpu_qualification'}
    started = time.monotonic()
    python = root/('runtime/cpython/python.exe' if sys.platform=='win32' else 'runtime/cpython/bin/python3.12')
    env = dict(os.environ,IMAGINERY_ROOT=str(root),PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',
               QT_QPA_PLATFORM='offscreen',IMAGINERY_RENDER_THREADS='2',HF_HUB_OFFLINE='1',
               TRANSFORMERS_OFFLINE='1',HF_DATASETS_OFFLINE='1',PYTHONUNBUFFERED='1',ORT_DISABLE_TELEMETRY='1',
               IMAGINERY_UI_EVIDENCE=str(out/'ui'))
    for name in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV'): env.pop(name,None)
    if sys.platform.startswith('linux'):
        env['LD_LIBRARY_PATH']=str(root/'runtime/lib')+os.pathsep+str(root/'runtime/cpython/lib')

    def execute(command,label,extra=None,timeout=2400):
        print(json.dumps({'name':label,'status':'running'}),flush=True)
        stdout_path,stderr_path = out/(label+'.stdout.txt'),out/(label+'.stderr.txt')
        record = {'name':label,'command':list(map(str,command)),'status':'failed','exit_code':None}
        report['checks'].append(record)
        with stdout_path.open('w',encoding='utf-8') as stdout,stderr_path.open('w',encoding='utf-8') as stderr:
            try:
                process = subprocess.run(list(map(str,command)),cwd=root,env=dict(env,**(extra or {})),
                                         stdout=stdout,stderr=stderr,timeout=timeout)
                record['exit_code']=process.returncode
                record['status']='passed' if process.returncode==0 else 'failed'
            except subprocess.TimeoutExpired:
                record['status']='timed_out'; raise
            finally:
                stdout.flush();stderr.flush()
                record['files']=[file_record(p,out) for p in (stdout_path,stderr_path)]
        if (out/(label+'.xml')).is_file():
            record['files'].append(file_record(out/(label+'.xml'),out)); record['junit']=junit_summary(out/(label+'.xml'))
        if label=='native-model-media' and (out/'native-model-media').is_dir():
            record['files'].extend({**r,'path':'native-model-media/'+r['path']} for r in inventory(out/'native-model-media'))
        print(json.dumps({'name':label,'status':record['status'],'exit_code':record['exit_code']}),flush=True)
        if record['exit_code']!=0: raise RuntimeError(label+' did not pass; retained stdout/stderr contain the observed failure')

    bootstrap = ('import sys;from pathlib import Path;root=Path(sys.argv[1]);'
                 'sys.path[:0]=[str(root/"app"),str(root/"runtime/python")];'
                 'from imaginery.runtime_paths import configure_runtime;configure_runtime(root);'
                 'import pytest\n'
                 'try:\n    result=pytest.main(sys.argv[2:])\n'
                 'finally:\n    from imaginery.renderer import release_native_resources\n    release_native_resources()\n'
                 'raise SystemExit(result)')
    try:
        try:
            if app_version(root)!=VERSION: raise ValueError('Actual application version is not 0.5.1')
            report['source']=source_identity(root)
            if report['source']['source_commit']!=args.source_commit: raise ValueError('Declared source commit differs from committed stage')
        except (ValueError,OSError,KeyError) as exc:
            report['blockers'].append({'gate':'exact_source','reason':str(exc)})
            if not args.assess_only: raise
        if not args.assess_only:
            from verify_owned_native import verify_owned_native
            report['owned_native_before']=verify_owned_native(root)
            report['runtime_before']=verify_runtime(root)
            report['identity_before']=qualification_identity(root)
            execute([python,'-I','-B','-X','utf8',root/'tools/verify_runtime_v050.py','--root',root,
                     '--output',out/'native-model-media'],'native-model-media',timeout=600)
            targets = ['test_temporal.py','test_motion_guides.py','test_video_r2.py','test_opaque_directional.py']
            for number in range(1,6):
                label='native-lifecycle-'+str(number)
                cache=out/('kernel-cache-shared' if number<=3 else label+'-kernel-cache')
                execute([python,'-I','-B','-X','utf8','-c',bootstrap,root,
                         *[root/'tests'/name for name in targets],'-vv','--junitxml='+str(out/(label+'.xml'))],
                        label,{'DRJIT_CACHE_DIR':str(cache)})
            execute([python,'-I','-B','-X','utf8','-c',bootstrap,root,root/'tests','-q',
                     '--basetemp='+str(out/'all-tests-work'),'--junitxml='+str(out/'all-tests.xml')],
                    'all-tests',{'DRJIT_CACHE_DIR':str(out/'all-tests-kernel-cache')},timeout=3600)
            report['runtime_after']=verify_runtime(root)
            report['owned_native_after']=verify_owned_native(root)
            report['identity_after']=qualification_identity(root)
            if report['identity_before']!=report['identity_after']: raise RuntimeError('Actual application inputs changed during qualification')
            if report['runtime_before']!=report['runtime_after']: raise RuntimeError('Actual runtime bytes changed during qualification')
            report['tests_status']='passed'
        else:
            report['blockers'].append({'gate':'platform_tests','reason':'Assessment only: native/model/media and application executions were not run'})
        if args.assess_only:
            plan = json.loads(args.scope_plan.read_text(encoding='utf-8')) if args.scope_plan else open_inventory(contract)
            write(out/'full-scope-plan.json',plan)
            report['scope']=assess_coverage(plan,{},contract)
            write(out/'full-scope-assessment.json',report['scope'])
        else:
            report['scope']=scope_check(root,out,contract,report['source'],args.scope_plan,args.scope_project,args.scope_loop_id)
        if not report['scope']['complete']:
            report['blockers'].append({'gate':'full_scope','reason':'Actual complete source-criterion closure is not present'})
        report['physical_gpu']=collect_physical_gpu(out)
        if report['physical_gpu']['status']!='verified':
            report['blockers'].append({'gate':'physical_gpu','reason':'No complete set of actual physical GPU positive readbacks'})
        report['status']='platform_qualified' if not report['blockers'] else 'blocked'
    except Exception as exc:
        report['status']='blocked'; report['tests_status']='failed' if not args.assess_only else 'not_run'
        report['blockers'].append({'gate':'execution','reason':type(exc).__name__+': '+str(exc)})
        if 'scope' not in report:
            report['scope']=assess_coverage(open_inventory(contract),{},contract)
            write(out/'full-scope-assessment.json',report['scope'])
    finally:
        report['elapsed_seconds']=time.monotonic()-started
        report['receipt_sha256']=_digest(report)
        write(out/'VALIDATION.json',report)
    print(json.dumps({key:report[key] for key in ('status','version','tests_status','blockers')},ensure_ascii=False),flush=True)
    # A platform receipt can be retained for aggregation while full release is
    # blocked. A missing runtime or failed native execution is always nonzero.
    return 0 if report['tests_status']=='passed' else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-commit',required=True);parser.add_argument('--assess-only',action='store_true')
    parser.add_argument('--scope-plan',type=Path);parser.add_argument('--scope-project',type=Path);parser.add_argument('--scope-loop-id')
    return run(parser.parse_args())


if __name__=='__main__':raise SystemExit(main())

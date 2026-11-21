#!/usr/bin/env python3
"""Stage and package v0.5.1 only after complete retained-scope qualification."""
from __future__ import annotations

import argparse
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tools'), str(ROOT/'app')]
from package_v050 import inventory, sha, verify_runtime, qualification_identity, REQUIRED_CHECKS
from install_application_update import app_version
from imaginery.upgrade_contract import load_upgrade_contract, validate_plan_coverage, assess_coverage, _digest

VERSION = '0.5.1'
PLATFORMS = {'Linux_x86_64', 'Windows_x64'}
GPU_CASES = {
    'deformation': ('test_gpu_deform_v050', 'test_actual_hardware_gpu_positive_is_required_separately', 'native_receipt'),
    'transport': ('test_gpu_transport_v050', 'test_actual_physical_gpu_positive_when_present', 'physical_gpu_receipt'),
    'raster': ('test_gpu_raster_v050', 'test_actual_physical_gpu_triangle_readback_positive', 'physical_gpu_raster_execution'),
}


def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def relative_file(folder, name):
    folder = Path(folder).resolve()
    target = folder/str(name)
    if (Path(name).is_absolute() or not target.resolve().is_relative_to(folder)
            or any(p.is_symlink() for p in (target,*target.parents) if p.is_relative_to(folder))):
        raise ValueError('Evidence path must stay within its retained bundle: '+str(name))
    return target


def file_record(path, folder):
    path, folder = Path(path).resolve(), Path(folder).resolve()
    if not path.is_relative_to(folder):
        raise ValueError('Evidence must be materialized in its retained bundle')
    return {'path':path.relative_to(folder).as_posix(),'sha256':sha(path),'bytes':path.stat().st_size}


def verify_files(folder, records):
    names = []
    for row in records:
        target = relative_file(folder,row['path'])
        if not target.is_file() or target.stat().st_size != row['bytes'] or sha(target) != row['sha256']:
            raise ValueError('Retained evidence bytes changed: '+row['path'])
        names.append(row['path'])
    if len(names) != len(set(names)):
        raise ValueError('Duplicate retained evidence paths')


def platform_name(root):
    return 'Windows_x64' if (Path(root)/'runtime/cpython/python.exe').is_file() else 'Linux_x86_64'


def source_identity(root):
    root = Path(root).resolve()
    release = json.loads((root/'APPLICATION_RELEASE.json').read_text(encoding='utf-8'))
    if (release.get('application_version') != VERSION or release.get('source_overlays')
            or not re.fullmatch('[0-9a-f]{40}',release.get('source_commit',''))):
        raise ValueError('An exact committed v0.5.1 source stage is required')
    rows = release.get('source_snapshot',[])
    required = {'app/imaginery/__init__.py','app/imaginery/upgrade_contract.py',
                'app/imaginery/specs/upgrade_scope_v050.json.gz',
                'app/imaginery/specs/upgrade_v051_contract.json',
                'tools/package_v051.py','tools/run_v051_checks.py'}
    if not rows or not required <= {r['path'] for r in rows}:
        raise ValueError('Committed source snapshot omits v0.5.1 implementation or original scope')
    verify_files(root,rows)
    return {'source_commit':release['source_commit'],'source_sha256':_digest(rows)}


def stage(source, destination, runtime_base, source_commit):
    """Copy committed app sources and unchanged verified v0.5 runtime bytes."""
    source, destination, runtime_base = map(lambda p:Path(p).resolve(),(source,destination,runtime_base))
    if app_version(source) != VERSION:
        raise ValueError('Application source is not v0.5.1')
    if destination.exists() or destination.is_relative_to(source) or destination.is_relative_to(runtime_base):
        raise ValueError('Use a new isolated stage outside source and runtime base')
    if not re.fullmatch('[0-9a-f]{40}',source_commit):
        raise ValueError('A full committed source SHA is required')
    def git(*args):
        return subprocess.check_output(['git','-C',str(source),*args]).decode().strip()
    if git('rev-parse','HEAD') != source_commit:
        raise ValueError('Checkout does not match the requested source commit')
    subprocess.run(['git','-C',str(source),'diff','--quiet','HEAD','--'],check=True)
    runtime = verify_runtime(runtime_base)
    tracked = subprocess.check_output(['git','-C',str(source),'ls-files','-z']).decode().split('\0')
    folders = {'app','tools','tests','vendor','assets','docs'}
    def selected(name):
        path = Path(name)
        return bool(name) and (path.parts[0] in folders or len(path.parts)==1 and
                              (name=='launch.py' or name.startswith(('run-studio','requirements','README','LICENSE','NOTICE'))))
    chosen = sorted(name for name in tracked if selected(name))
    destination.mkdir(parents=True)
    ignore = shutil.ignore_patterns('__pycache__','.pytest_cache','*.pyc','*.pyo')
    shutil.copytree(runtime_base/'runtime',destination/'runtime',ignore=ignore)
    if (runtime_base/'assets').is_dir():
        shutil.copytree(runtime_base/'assets',destination/'assets',ignore=ignore)
    snapshot = []
    for name in chosen:
        origin = relative_file(source,name); target = destination/name
        target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(origin,target)
        snapshot.append(file_record(target,destination))
    # Application-owned native binaries are separate from the runtime manifest.
    # They retain their original build receipts and are loaded/verified again by
    # the v051 qualification runner before any tests or claims are made.
    native = runtime_base/'app/imaginery'
    for origin in [*native.glob('_r2_filter_*'), *(native/'_native').rglob('*')]:
        if not origin.is_file(): continue
        name = origin.relative_to(runtime_base); target = destination/name
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(origin,target)
    write(destination/'APPLICATION_RELEASE.json',{
        'schema_version':3,'application_version':VERSION,'kind':'unqualified-application-stage',
        'source_commit':source_commit,'source_snapshot':snapshot,
        'runtime_base_version':'0.5.0','runtime_manifest_sha256':runtime['manifest_sha256'],
        'runtime_bytes_inherited_without_modification':True})
    if verify_runtime(destination) != runtime:
        raise ValueError('Inherited runtime bytes changed during staging')
    source_identity(destination)
    return destination


def open_inventory(contract):
    from imaginery.scope_wiring import open_inventory as inventory_plan
    return inventory_plan(contract)


def _payload_handles(states):
    """Retain exact payloads even when an invocation stopped before its receipt."""
    handles = {}
    for state in states:
        reference = (state.get('inflight') or {}).get('args_ref')
        if reference: handles[('arguments',_digest(reference))] = reference
        for node in [*state.get('gates',{}).values(),state.get('final',{})]:
            for attempt in node.get('attempts',[]):
                reference = attempt.get('result_ref')
                if reference: handles[('result',_digest(reference))] = reference
    return [(kind,reference) for (kind,_),reference in handles.items()]


def _verify_payload_handles(handles, resolve, receipt_index):
    for kind,reference in handles:
        path = resolve(reference['path'])
        payload = json.loads(path.read_text(encoding='utf-8'))
        if kind=='arguments':
            if (path.stat().st_size!=reference['bytes'] or sha(path)!=reference['sha256']
                    or _digest(payload)!=reference['value_sha256']):
                raise ValueError('Retained historical invocation arguments changed')
        else:
            locator = receipt_index.get(reference['receipt_id'],{})
            if (locator.get('path')!=reference['path'] or locator.get('receipt_hash')!=reference['receipt_hash']
                    or payload.get('id')!=reference['receipt_id'] or payload.get('receipt_hash')!=reference['receipt_hash']
                    or sha(path)!=reference['receipt_sha256']
                    or _digest({k:v for k,v in payload.items() if k!='receipt_hash'})!=reference['receipt_hash']
                    or _digest(payload.get('result'))!=reference['result_sha256']
                    or len(json.dumps(payload.get('result'),sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii'))!=reference['total_bytes']):
                raise ValueError('Retained exact result handle differs from its sealed receipt')


def capture_scope(controller, loop_id, folder, contract=None, *, source=None):
    """Freeze a completed live loop and its actual source/receipt/file closure."""
    from imaginery.verification_loop import acceptance
    from imaginery.provenance import _native_implementation_files
    contract = contract or load_upgrade_contract()
    state = controller.status({'loop_id':loop_id})
    result = assess_coverage(state.get('contract',{}),state,contract,basis_validator=controller.is_basis_current)
    if not result['complete']:
        return result
    accepted = acceptance(controller.store,loop_id,state['contract_hash'])
    if accepted.get('passed') is not True:
        raise ValueError('Current live loop publication acceptance is incomplete')
    folder = Path(folder); folder.mkdir(parents=True,exist_ok=False)
    paths = {}
    def retain(path):
        key = str(path); origin = Path(path)
        if key in paths: return
        if not origin.is_file():
            paths[key] = None; return
        if origin.is_symlink(): raise ValueError('Scope evidence cannot depend on a symlink')
        digest = sha(origin); target = folder/'objects'/digest
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists(): shutil.copy2(origin,target)
        if sha(target) != digest: raise ValueError('Evidence changed during retention')
        paths[key] = target.relative_to(folder).as_posix()
    bases, providers = {}, {}
    producer_bases = {}
    for node in [*state['gates'].values(),state['final']]:
        proof = node.get('accepted') or {}
        rows = [controller._receipt(state,rid) for rid in proof.get('receipt_ids',[])]
        work = [r for r in rows if r['phase']=='work']
        producer_bases.update({r['id']:b for r,b in zip(work,proof.get('producer_bases',[]))})
    for rid, locator in state['receipt_index'].items():
        retain(locator['path']); row = controller._receipt(state,rid)
        if row.get('arguments_ref'): retain(row['arguments_ref']['path'])
        basis = producer_bases.get(rid,row['basis_after'])
        bases[rid] = basis
        providers[rid] = controller._provider(row['operation'],row['args'])
        for path in basis.get('files',{}): retain(path)
        if basis.get('provider',{}).get('path'): retain(basis['provider']['path'])
        for artifact in row.get('artifacts',[]): retain(artifact['path'])
    module = Path(sys.modules['imaginery.provenance'].__file__).resolve().parent
    implementations = [(p.name,p) for p in sorted(module.glob('*.py'))]
    worker = module.parents[1]/'vendor/ink/worker.cjs'
    if worker.is_file(): implementations.append(('worker.cjs',worker))
    implementations.extend(_native_implementation_files(module))
    implementation_records = []
    for name,path in implementations:
        retain(str(path)); implementation_records.append({'name':name,'original_path':str(path),'sha256':sha(path)})
    history = Path(state['history_dir'])
    event_paths = sorted((history/'events').glob('*.json'))
    for origin in [*event_paths,history/'contract.json',history/'cps_ncl_context.json']:
        retain(str(origin))
    historical_states = [json.loads((folder/paths[str(path)]).read_text(encoding='utf-8'))['state'] for path in event_paths]
    for _,reference in _payload_handles([*historical_states,state]): retain(reference['path'])
    write(folder/'source.json',controller.store.snapshot())
    write(folder/'state.json',state)
    metadata = {'schema':'imaginery.scope-evidence-capsule.v051','contract_sha256':contract['contract_sha256'],
                'source':source if source is not None else source_identity(ROOT),
                'path_index':paths,'basis_by_receipt':bases,'current_provider_by_receipt':providers,
                'implementation_files':implementation_records,
                'implementation_hash':_digest([(r['name'],r['sha256']) for r in implementation_records]),
                'event_paths':[str(p) for p in event_paths],
                'context_path':str(history/'cps_ncl_context.json')}
    write(folder/'capsule.json',metadata)
    # Re-derive closure from the retained objects, not from the live PASS flag.
    verified = verify_scope_capsule(folder,contract)
    if not verified['complete']: raise ValueError('Retained scope capsule lost current proof')
    return verified


def verify_scope_capsule(folder, contract=None, *, expected_source=None):
    from imaginery.verification_loop import _select, _goal_identity
    from imaginery.verification_context import validate as validate_context
    contract = contract or load_upgrade_contract(); folder = Path(folder)
    meta = json.loads((folder/'capsule.json').read_text(encoding='utf-8'))
    state = json.loads((folder/'state.json').read_text(encoding='utf-8'))
    source = json.loads((folder/'source.json').read_text(encoding='utf-8'))
    if meta.get('schema')!='imaginery.scope-evidence-capsule.v051' or meta.get('contract_sha256')!=contract['contract_sha256']:
        raise ValueError('Scope capsule belongs to a different complete source contract')
    if expected_source is not None and meta.get('source')!=expected_source:
        raise ValueError('Scope capsule belongs to different committed application bytes')
    def resolve(path):
        name = meta['path_index'].get(str(path))
        if name is None: raise ValueError('Retained scope file is absent: '+str(path))
        target = relative_file(folder,name)
        if target.parent.name!='objects' or sha(target)!=target.name:
            raise ValueError('Retained scope object hash changed')
        return target
    previous = None; events = []
    for number,path in enumerate(meta['event_paths'],1):
        event = json.loads(resolve(path).read_text(encoding='utf-8'))
        if (event['sequence']!=number or event['previous_hash']!=previous or event['loop_id']!=state['loop_id']
                or event['event_hash']!=_digest({k:v for k,v in event.items() if k!='event_hash'})
                or _digest(event['state']['contract'])!=state['contract_hash']):
            raise ValueError('Scope event chain or original execution contract changed')
        previous = event['event_hash']; events.append(event)
    if not events or state.get('event_hash')!=previous or state.get('sequence')!=len(events):
        raise ValueError('Scope history is incomplete')
    _verify_payload_handles(_payload_handles([*(event['state'] for event in events),state]),resolve,state['receipt_index'])
    for name in ('contract','contract_hash','gates','final','receipt_index','status','current_blockers'):
        if events[-1]['state'][name]!=state[name]: raise ValueError('Scope snapshot differs from actual retained history')
    context = json.loads(resolve(meta['context_path']).read_text(encoding='utf-8'))
    validate_context(context,project_id=state['project_id'],loop_id=state['loop_id'],contract_hash=state['contract_hash'])
    if context['observed_events'] != [e['event_hash'] for e in events]: raise ValueError('CPS/NCL history is incomplete')
    implementation = []
    for item in meta['implementation_files']:
        if sha(resolve(item['original_path']))!=item['sha256']: raise ValueError('Scope implementation body changed')
        implementation.append((item['name'],item['sha256']))
    if _digest(implementation)!=meta['implementation_hash']: raise ValueError('Scope implementation identity changed')
    bases = meta['basis_by_receipt']
    def fresh(basis):
        if not isinstance(basis,dict) or basis.get('implementation_hash')!=meta['implementation_hash'] or basis.get('closure_error'):
            return False
        matching = [rid for rid,b in bases.items() if b==basis]
        if not matching or basis.get('loop_id')!=state['loop_id']: return False
        if any(_digest(_select(source,key))!=value for key,value in basis.get('reads',{}).items()): return False
        if basis.get('source_goal')!=_goal_identity(source): return False
        for path,expected in basis.get('files',{}).items():
            if expected is None:
                if meta['path_index'].get(path) is not None: return False
            elif sha(resolve(path))!=expected: return False
        provider = basis['provider']
        if not any(meta['current_provider_by_receipt'].get(rid)==provider for rid in matching): return False
        if provider.get('path') and sha(resolve(provider['path']))!=provider.get('sha256'): return False
        for gid,expected in basis.get('consumed',{}).items():
            if (state['gates'].get(gid,{}).get('accepted') or {}).get('proof_hash')!=expected: return False
        return True
    return assess_coverage(state['contract'],state,contract,basis_validator=fresh,path_resolver=resolve)


def junit_summary(path):
    root = ET.parse(path).getroot(); cases = list(root.iter('testcase'))
    result = {'tests':len(cases),'failures':sum(c.find('failure') is not None for c in cases),
              'errors':sum(c.find('error') is not None for c in cases),'skipped':sum(c.find('skipped') is not None for c in cases)}
    result['passed'] = result['tests']-result['failures']-result['errors']-result['skipped']
    return result


def collect_physical_gpu(output):
    output = Path(output); xml = output/'all-tests.xml'; results = {}; blockers = []
    if not xml.is_file(): return {'status':'blocked','profiles':{},'blockers':['all-tests JUnit is missing']}
    cases = list(ET.parse(xml).getroot().iter('testcase'))
    candidate_files = list((output/'all-tests-work').rglob('result.json'))
    for profile,(module,case_name,prop) in GPU_CASES.items():
        try:
            cases_for_name = [c for c in cases if c.get('name')==case_name and module in c.get('classname','')]
            if len(cases_for_name)!=1: raise ValueError('Required physical-positive test did not run exactly once')
            case = cases_for_name[0]
            if any(case.find(tag) is not None for tag in ('skipped','failure','error')):
                raise ValueError('Physical-positive test skipped or failed')
            value = next(p.get('value') for p in case.iter('property') if p.get('name')==prop)
            if profile=='transport':
                path = Path(value); observed = json.loads(path.read_text(encoding='utf-8'))['receipt']
            else:
                observed = json.loads(value) if profile=='raster' else ast.literal_eval(value)
                matches = []
                for path in candidate_files:
                    try:
                        if json.loads(path.read_text(encoding='utf-8')).get('receipt')==observed: matches.append(path)
                    except (ValueError,OSError): pass
                if len(matches)!=1: raise ValueError('Physical readback has no unique retained result')
                path = matches[0]
            target = output/'physical-gpu'/profile; target.mkdir(parents=True,exist_ok=True)
            files = []
            for name in ('result.json','input.bin','output.bin'):
                origin = path.parent/name
                if origin.resolve()!=(target/name).resolve(): shutil.copy2(origin,target/name)
                files.append(file_record(target/name,output))
            results[profile] = {'case':module+'::'+case_name,'files':files,'result_path':(target/'result.json').relative_to(output).as_posix()}
            verify_gpu_profile(output,results[profile])
        except (ValueError,OSError,StopIteration,KeyError,TypeError) as exc:
            results.pop(profile,None); blockers.append(profile+': '+str(exc))
    return {'status':'verified' if set(results)==set(GPU_CASES) else 'blocked','profiles':results,'blockers':blockers,
            'scope':'Actual deformation, integer queue transport and raster positive profiles; broader original GPU clauses remain in full-scope assessment.'}


def verify_gpu_profile(folder, record):
    verify_files(folder,record['files'])
    path = relative_file(folder,record['result_path'])
    result = json.loads(path.read_text(encoding='utf-8')); proof = result['receipt']; native = proof['native']; adapter = native.get('adapter',{})
    if (result.get('status')!='completed' or native.get('hardware_gpu') is not True
            or adapter.get('software_flag') or (adapter.get('vendor_id'),adapter.get('device_id'))==(0x1414,0x8c)
            or native.get('readback_after_fence') is not True or 'gpu' not in proof.get('proof_domains',[])):
        raise ValueError('Actual physical GPU readback was not proved')
    if sha(path.parent/'input.bin')!=proof['input_sha256'] or sha(path.parent/'output.bin')!=proof['output_sha256']:
        raise ValueError('Physical GPU input/readback bytes changed')
    return True


def validate_platform_receipt(path, source, contract):
    path = Path(path); report = json.loads(path.read_text(encoding='utf-8'))
    if (report.get('schema')!='imaginery.platform-qualification.v051' or report.get('version')!=VERSION
            or report.get('tests_status')!='passed' or report.get('platform') not in PLATFORMS
            or report.get('source')!=source or report.get('contract_sha256')!=contract['contract_sha256']
            or report.get('receipt_sha256')!=_digest({k:v for k,v in report.items() if k!='receipt_sha256'})):
        raise ValueError('Platform qualification identity or executed outcome is incomplete')
    checks = report.get('checks',[])
    if len(checks)!=len(REQUIRED_CHECKS) or {c['name'] for c in checks}!=REQUIRED_CHECKS:
        raise ValueError('Complete native/model/media, lifecycle and application executions are required')
    if report.get('identity_before')!=report.get('identity_after') or not report.get('identity_before'):
        raise ValueError('Platform inputs changed during qualification')
    identity = report['identity_after']
    if (identity.get('schema')!='imaginery.qualification-identity.v1'
            or hashlib.sha256(json.dumps(identity.get('files',[]),separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
            !=identity.get('payload_sha256')):
        raise ValueError('Platform executable payload identity changed')
    for key in ('runtime_before','runtime_after','owned_native_before','owned_native_after'):
        if report.get(key,{}).get('status')!='verified': raise ValueError('Native/runtime evidence is missing: '+key)
    if report['runtime_before']!=report['runtime_after']: raise ValueError('Runtime bytes changed during platform tests')
    if report['runtime_after'].get('manifest_sha256')!=identity.get('runtime_manifest_sha256'):
        raise ValueError('Platform receipt identifies different runtime bytes')
    if report['owned_native_before']!=report['owned_native_after']:
        raise ValueError('Application-owned native bytes changed during qualification')
    for check in checks:
        if check.get('exit_code')!=0 or check.get('status')!='passed': raise ValueError('A platform execution did not pass')
        verify_files(path.parent,check['files'])
        if check['name']!='native-model-media':
            summary = junit_summary(path.parent/(check['name']+'.xml'))
            if not summary['passed'] or summary['failures'] or summary['errors'] or summary!=check.get('junit'):
                raise ValueError('Actual JUnit observations differ from platform qualification')
    native = json.loads((path.parent/'native-model-media/verification.json').read_text(encoding='utf-8'))
    verifier = ast.parse((ROOT/'tools/verify_runtime_v050.py').read_text(encoding='utf-8'))
    expected_native = {node.args[0].value for node in ast.walk(verifier) if isinstance(node,ast.Call)
                       and isinstance(node.func,ast.Name) and node.func.id=='record' and node.args
                       and isinstance(node.args[0],ast.Constant)}
    if (native.get('status')!='passed' or {c['name'] for c in native.get('checks',[])}!=expected_native
            or any(c.get('status')!='passed' for c in native.get('checks',[]))):
        raise ValueError('Native/model/media observations are incomplete')
    return report


def qualify_release(root, validations, scope_capsule=None):
    root = Path(root).resolve(); contract = load_upgrade_contract(root/'app/imaginery/specs/upgrade_v051_contract.json')
    blockers = []; reports = {}; source = None
    try:
        if app_version(root)!=VERSION: raise ValueError('Expected application version 0.5.1')
        source = source_identity(root)
    except (ValueError,OSError,KeyError) as exc: blockers.append({'gate':'source','reason':str(exc)})
    try:
        runtime = verify_runtime(root)
    except (ValueError,RuntimeError,OSError,KeyError) as exc:
        runtime = None; blockers.append({'gate':'runtime','reason':str(exc)})
    for path in validations:
        try:
            report = validate_platform_receipt(path,source,contract)
            if report['platform'] in reports: raise ValueError('Duplicate platform validation')
            reports[report['platform']] = (Path(path),report)
        except (ValueError,OSError,KeyError,ET.ParseError) as exc: blockers.append({'gate':'platform','reason':str(exc),'path':str(path)})
    for name in sorted(PLATFORMS-set(reports)):
        blockers.append({'gate':'platform','platform':name,'reason':'No exact-source packaged-runtime validation receipt'})
    local = reports.get(platform_name(root))
    if local:
        try:
            if local[1]['identity_after']!=qualification_identity(root) or local[1]['runtime_after']!=runtime:
                raise ValueError('Current application/runtime differs from the qualified platform bytes')
        except (ValueError,OSError,RuntimeError) as exc: blockers.append({'gate':'local_payload','reason':str(exc)})
    windows = reports.get('Windows_x64')
    if windows:
        gpu = windows[1].get('physical_gpu',{})
        try:
            if gpu.get('status')!='verified' or set(gpu.get('profiles',{}))!=set(GPU_CASES):
                raise ValueError('All physical GPU positive profiles must actually execute')
            for record in gpu['profiles'].values(): verify_gpu_profile(windows[0].parent,record)
        except (ValueError,OSError,KeyError) as exc: blockers.append({'gate':'physical_gpu','reason':str(exc)})
    else: blockers.append({'gate':'physical_gpu','reason':'No actual Windows physical GPU receipt'})
    scope = None
    try:
        if scope_capsule is None: raise ValueError('No complete actual full-scope evidence capsule')
        scope = verify_scope_capsule(scope_capsule,contract,expected_source=source)
        metadata = json.loads((Path(scope_capsule)/'capsule.json').read_text(encoding='utf-8'))
        for item in metadata['implementation_files']:
            current = (root/'app/imaginery'/item['name']) if '/' not in item['name'] and item['name'].endswith('.py') else None
            if item['name']=='worker.cjs': current=root/'vendor/ink/worker.cjs'
            if current is not None and (not current.is_file() or sha(current)!=item['sha256']):
                raise ValueError('Full-scope evidence used different application implementation bytes')
        if not scope['complete']: raise ValueError('Original full-scope requirements remain open')
    except (ValueError,OSError,KeyError,TypeError) as exc:
        if scope is None: scope = assess_coverage(open_inventory(contract),{},contract)
        blockers.append({'gate':'full_scope','reason':str(exc)})
    return {'schema':'imaginery.release-qualification.v051','version':VERSION,
            'status':'qualified' if not blockers else 'blocked','source':source,
            'contract_sha256':contract['contract_sha256'],'runtime':runtime,
            'platforms':sorted(reports),'scope':scope,'blockers':blockers}


def verify_archive(path, manifest):
    from verify_split_zip import SplitZipReader, _discover_parts
    parts,_ = _discover_parts(Path(path)); prefix = 'Imaginery-Studio/'
    expected = {prefix+r['path']:r for r in manifest['files']}; name = prefix+'FULL_PACKAGE_MANIFEST_v051.json'
    with SplitZipReader(parts) as stream, zipfile.ZipFile(stream) as archive:
        names = archive.namelist()
        if len(names)!=len(set(names)) or set(names)!=set(expected)|{name}: raise ValueError('Archive payload members changed')
        if json.loads(archive.read(name))!=manifest: raise ValueError('Archived manifest changed')
        for key,row in expected.items():
            with archive.open(key) as member:
                if archive.getinfo(key).file_size!=row['bytes'] or hashlib.file_digest(member,'sha256').hexdigest()!=row['sha256']:
                    raise ValueError('Archived payload bytes changed: '+key)
    return {'status':'verified','files':len(expected),'payload_hashes_verified':True}


def package(root, output, source_commit, validations, scope_capsule, part_bytes=1_500_000_000):
    root, output = Path(root).resolve(), Path(output).resolve()
    if (root/'.git').exists() or output.is_relative_to(root): raise ValueError('Package an isolated stage into an external output directory')
    if type(part_bytes) is not int or part_bytes<=0: raise ValueError('Archive part size must be positive')
    report = qualify_release(root,validations,scope_capsule)
    if not re.fullmatch('[0-9a-f]{40}',source_commit) or (report.get('source') or {}).get('source_commit')!=source_commit:
        report['status']='blocked'; report['blockers'].append({'gate':'source_commit','reason':'Requested source commit does not match the qualified stage'})
    output.mkdir(parents=True,exist_ok=True); write(output/'QUALIFICATION_v051.json',report)
    if report['status']!='qualified': return report
    target = root/'evidence/v051-release'; target.mkdir(parents=True,exist_ok=True)
    for path in validations:
        path = Path(path); receipt = json.loads(path.read_text(encoding='utf-8')); retained = target/receipt['platform']
        retained.mkdir(exist_ok=True); shutil.copy2(path,retained/'VALIDATION.json')
        names = {r['path'] for c in receipt['checks'] for r in c['files']}
        names.update(r['path'] for profile in receipt['physical_gpu'].get('profiles',{}).values() for r in profile['files'])
        for name in sorted(names):
            destination = relative_file(retained,name); destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(relative_file(path.parent,name),destination)
    shutil.copytree(scope_capsule,target/'full-scope',dirs_exist_ok=False)
    write(target/'QUALIFICATION.json',report)
    release=json.loads((root/'APPLICATION_RELEASE.json').read_text(encoding='utf-8'))
    release.update(kind='complete-application-and-runtime',contract_sha256=report['contract_sha256'],
                   qualification=file_record(target/'QUALIFICATION.json',root))
    write(root/'APPLICATION_RELEASE.json',release)
    entries = inventory(root,{'FULL_PACKAGE_MANIFEST_v051.json'})
    manifest = {'schema':'imaginery.full-package.v051','version':VERSION,'kind':'complete-application-and-runtime',
                'source_commit':source_commit,'platform':platform_name(root),'contract_sha256':report['contract_sha256'],
                'runtime_base_version':'0.5.0','runtime':report['runtime'],'files':entries,
                'file_count':len(entries),'bytes':sum(r['bytes'] for r in entries),
                'qualification':file_record(target/'QUALIFICATION.json',root)}
    write(root/'FULL_PACKAGE_MANIFEST_v051.json',manifest)
    from build_windows import make_archive
    archive = make_archive(root,output/('Imaginery_Studio_v0.5.1_'+platform_name(root)+'.zip'),part_bytes=part_bytes)
    if inventory(root,{'FULL_PACKAGE_MANIFEST_v051.json'})!=entries: raise ValueError('Package source changed while archiving')
    result = {'status':'packaged_and_integrity_verified','version':VERSION,'source_commit':source_commit,
              'platform':platform_name(root),'archive':str(archive),'archive_payload':verify_archive(archive,manifest),
              'file_count':len(entries),'bytes':manifest['bytes'],'qualification_sha256':sha(output/'QUALIFICATION_v051.json')}
    if platform_name(root)=='Linux_x86_64':
        original=(root/'tools/Restore-Linux.sh').read_text(encoding='utf-8')
        updated,count=re.subn(r'(?m)^archive_name=Imaginery_Studio_v[^\n]+_Linux_x86_64\.zip$',
                             'archive_name=Imaginery_Studio_v0.5.1_Linux_x86_64.zip',original)
        if count!=1: raise ValueError('Cannot bind the Linux restore script to the v0.5.1 archive')
        (output/'Restore-Linux.sh').write_text(updated,encoding='utf-8'); (output/'Restore-Linux.sh').chmod(0o755)
        for name in ('Restore-Windows.ps1','Restore-Windows.cmd'): (output/name).unlink(missing_ok=True)
    else:
        original=(root/'tools/Restore-Windows.ps1').read_text(encoding='utf-8')
        updated,count=re.subn(r"Imaginery_Studio_v[0-9.]+_Windows_x64\.zip",'Imaginery_Studio_v0.5.1_Windows_x64.zip',original)
        if count!=1: raise ValueError('Cannot bind the Windows restore script to the v0.5.1 archive')
        (output/'Restore-Windows.ps1').write_text(updated,encoding='utf-8')
        shutil.copy2(root/'tools/Restore-Windows.cmd',output/'Restore-Windows.cmd')
    write(output/'FULL_PACKAGE_v051.json',result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT); parser.add_argument('--stage',type=Path)
    parser.add_argument('--runtime-base',type=Path); parser.add_argument('--source-commit',required=True)
    parser.add_argument('--stage-only',action='store_true'); parser.add_argument('--qualify-only',action='store_true')
    parser.add_argument('--validation',type=Path,action='append',default=[])
    parser.add_argument('--scope-capsule',type=Path); parser.add_argument('--output',type=Path)
    parser.add_argument('--part-bytes',type=int,default=1_500_000_000)
    args = parser.parse_args(); root = args.root.resolve()
    if args.stage:
        if args.runtime_base is None: parser.error('--stage requires --runtime-base')
        root = stage(root,args.stage,args.runtime_base,args.source_commit)
    if args.stage_only:
        print(json.dumps({'status':'staged_unqualified','version':VERSION,'root':str(root),'source':source_identity(root)})); return 0
    if args.output is None: parser.error('--output is required for qualification or packaging')
    if args.qualify_only:
        result = qualify_release(root,args.validation,args.scope_capsule)
        if (result.get('source') or {}).get('source_commit')!=args.source_commit:
            result['status']='blocked';result['blockers'].append({'gate':'source_commit','reason':'Requested commit differs from the qualified stage'})
        write(args.output/'QUALIFICATION_v051.json',result)
    else: result = package(root,args.output,args.source_commit,args.validation,args.scope_capsule,args.part_bytes)
    print(json.dumps({key:result[key] for key in ('status','version','blockers') if key in result},ensure_ascii=False))
    return 0 if result['status'] in {'qualified','packaged_and_integrity_verified'} else 2


if __name__=='__main__': raise SystemExit(main())

#!/usr/bin/env python3
"""Bind the frozen v1.5 scope to v0.5 modules and actual, separately scoped reports.

This index never promotes a source step because a related module or test exists.
Pass the final frozen-candidate reports again after qualification to update the
observations while retaining all original dependency and acceptance contracts.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import datetime
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


def package(modules, tests, scope):
    return {'modules':modules.split(), 'tests':tests.split(), 'implemented_scope':scope}


PACKAGES = {
 'W00':package('specs/steps_v15.json specs/cases_v15.json specs/upgrade_plan.json specs/upgrade_scope_v050.json.gz', '',
     'Giữ nguyên 841 ID, hai graph phụ thuộc, 83 unit và 57 case gốc; status nguồn được giữ như lịch sử.'),
 'W01':package('workflow store service operation_status', 'workflow_upgrade service_upgrade store routes_v050 route_completion_v050',
     'Goal và criteria nằm trong source; required parts, views, operations không bị xóa trong cùng goal; draft/query tách khỏi final acceptance.'),
 'W02':package('provenance snapshot geometry fields capabilities assets semantic_assets', 'provenance_upgrade geometry_upgrade assets_upgrade cps_factory_v050 routes_v050 nonrigid_library_v050',
     'Byte identity, closure phụ thuộc, retained input và rebind; TaskDriver giữ read scopes và vô hiệu kết quả khi code phụ thuộc hoặc artifact đổi.'),
 'W03':package('capabilities factory_worker service extension_routes tool_schemas_v050', 'cps_factory_v050 routes_v050 route_completion_v050 service_upgrade',
     'Resolver typed, Factory chạy implementation thật trong subprocess, hai qualification input và hai normal reuse độc lập; các adapter dùng StudioService.'),
 'W04':package('workflow reference reconstruction calibrated_camera recording', 'workflow_upgrade reference_v050 review_upgrade render_execution_v050 recording_routes_v050 routes_v050',
     'Native observation theo source/camera/time hiện tại, seven-view asset coverage, heldout evaluator và measured surface evidence.'),
 'W05':package('store workflow recipe_worker cps', 'workflow_upgrade recipe_upgrade cps_factory_v050',
     'Revision và repair scope kiểm trước source transaction; undo/redo; native candidate publication không tạo vòng thay source.'),
 'W06':package('jobs convergence devices resource_pool process_utils', 'jobs job_upgrade job_shutdown_v050 render_execution_v050 devices',
     'Snapshot input riêng, process owner, cancel/resume, resource admission và device identity; xuất async chờ producer thực hoàn thành.'),
 'W07':package('assets portability workflow', 'assets_upgrade portability_upgrade animation_v050 workflow_upgrade',
     'GLB độc lập, skin/morph/animation và texture dependency; project bundle relocation; candidate bị tách khỏi bản đã giao.'),
 'W08':package('recording video video_observations capabilities service', 'render_execution_v050 video_upgrade media_v050 actor_observations recording_routes_v050 routes_v050 ui_v050',
     'Service/Qt capture thật, stop trước final acceptance của task, native views và same-byte candidate publication; decode, PCM/PTS và byte-bound video receipt.'),
 'W09':package('cps workflow', 'cps_factory_v050 workflow_upgrade routes_v050',
     'Kernel CPS versioned, 25 gate, authority và core lock; active CPS bắt buộc trên đường export/finalize với artifact bytes và current source basis. Semantic assurance giữ mức M0.'),
 'W10':package('narrative enginehost engine_worker', 'narrative_upgrade enginehost_v050 game_session_v050',
     'NCL accepted canon, branch/revision/replay; native physical outcome đi qua durable outbox với event identity riêng cho mỗi world.'),
 'W11':package('runtime_paths', 'runtime_provenance reference_v050 media_v050 audio_analysis_v050',
     'Local model/runtime identity và code/weight/dependency notices; model observations không tự thành measured scale hoặc likeness PASS.'),
 'W-C01':package('reference reconstruction reconstruction_images reconstruction_depth reconstruction_portrait reconstruction_appearance calibrated_camera', 'reference_v050 routes_v050 media_projection_v050',
     'Raw image/video, estimated hoặc supplied camera, depth, triangulation, visual hull, portrait anatomy và editable semantic parts; heldout metrics giữ độc lập.'),
 'W-C02':package('space_tools bindings physics', 'space_v050 bindings nonrigid_library_v050',
     'Room/layout/floorplan producers, openings, streets/ramps và actual native reachability sau edit hoặc relocation.'),
 'W-C03':package('geometry_v050 geometry meshes fields assets operation_status', 'geometry_v050 geometry_upgrade assets_upgrade route_completion_v050',
     'Solid/mesh repair, simplify, UV, intersections, field displacement, surface bounds, contact/clearance và exported geometry.'),
 'W-C04':package('actors assets snapshot', 'actor_v050 animation_v050',
     'Geometric chain/upright-humanoid autorig, skin diffusion, rest frames, independent FK và glTF skin consumer.'),
 'W-C05':package('actors world_motion actor_observations face_performance operation_status', 'actor_v050 world_motion_v050 actor_observations face_performance_v050 animation_v050 route_completion_v050',
     'IK/FK, retarget, gait trên native world, video pose observations và face morph từ actual video/audio clock.'),
 'W-C06':package('enginehost engine_worker nonrigid physics', 'enginehost_v050 nonrigid_library_v050 physics',
     'Một native owner chạy rigid, soft body và SPH pair forces; complete replay/checkpoint và world snapshots lấy từ accepted step.'),
 'W-C07':package('renderer luxcore_backend fields inverse_material r2_filter temporal opaque_directional', 'renderer luxcore_backend inverse_material_v050 render_execution_v050 opaque_directional temporal video_r2',
     'Mitsuba/LuxCore native transport, material fields, inverse fit, medium/hair channels và temporal reconstruction ở độ phân giải render gốc.'),
 'W-C08':package('resource_pool runtime_paths devices jobs renderer', 'render_execution_v050 devices job_upgrade runtime_provenance',
     'Native runtime loading, CPU/GPU lựa chọn đúng thiết bị, process leases, byte-key cache và budget-aware jobs.'),
 'W-C09':package('network_game session_modes engine_worker', 'game_session_v050 world_motion_v050',
     'Native navigation/game/inventory/door, save/replay, TCP sequence/auth checks; Play tách nguồn authoring và retry input idempotent.'),
 'W-C10':package('media_tools media_projection snapshot', 'media_v050 media_projection_v050',
     'Editable SVG/2D animation, atlas với alpha/anchor/duration, native 3D projection và particle dynamics có checkpoint identity hoàn chỉnh.'),
 'W-C11':package('audio_analysis media_tools face_performance video_observations', 'audio_analysis_v050 media_v050 face_performance_v050',
     'PCM mixing/DSP, local Piper speech, Whisper transcription, alignment/viseme và morph performance bound vào audio bytes và sample clock.'),
 'W-C12':package('semantic_assets portability geometry geometry_v050 fields bindings', 'nonrigid_library_v050 bindings',
     'Typed semantic lookup, retained content, private field/material/opening references và procedural context; dùng trong project độc lập với dependency closure.'),
 'W-C13':package('capabilities factory_worker', 'cps_factory_v050 routes_v050',
     'Connected host cung cấp actual code body; subprocess qualification, measured output predicates và hai independent normal uses tạo trạng thái reuse.'),
 'W-C14':package('capabilities workflow provenance operation_status', 'cps_factory_v050 routes_v050 route_completion_v050 workflow_upgrade',
     'Goal-owned executable graph, inferred result dependencies, parallel independent Factory work, bounded scheduling, cancel/retry/resume và current output verification.'),
 'W-C15':package('ui service cli session_modes query_worker', 'ui ui_v050 job_upgrade job_shutdown_v050 game_session_v050 routes_v050 route_completion_v050 recording_routes_v050',
     'Qt edits qua service, frame-bound picking, undo, background native producers, Observer/Play process ownership và CLI/MCP contracts.'),
 'W-C16':package('runtime_paths', 'package_v050 runtime_overlay runtime_provenance split_zip_verifier application_update_dependencies job_shutdown_v050',
     'Pinned CPython/native/model/media payloads, relocatable Linux/Windows builders, package manifest/license checks và independent bootstrap verifier.'),
 'W99':package('service workflow provenance', 'routes_v050 render_execution_v050 package_v050',
     'Integration qualification trên candidate đã freeze; exact identities trước/sau, native/model/media probe và toàn bộ test suite được lưu riêng khỏi baseline lịch sử.'),
}

TOOLS = {
 'W11':['tools/fetch_models_v050.py','tools/fetch_runtime_notices.py','runtime/PACKAGE_MANIFEST_v050.json','runtime/THIRD_PARTY_NOTICES_v050.txt'],
 'W-C16':['tools/build_runtime_v050.py','tools/package_v050.py','tools/verify_runtime_v050.py','tools/prepare_windows_v050.py','tools/prepare_windows_update_base.py'],
 'W99':['tools/run_v050_checks.py','tools/qualify_desktop_v050.py'],
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ref(path, root):
    path=Path(path).resolve()
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def junit(path, root):
    document=ET.parse(path).getroot();cases=[]
    for case in document.iter('testcase'):
        module=case.get('classname','').split('.')
        module=next((part for part in module if part.startswith('test_')),module[-1])
        status='failed' if case.find('failure') is not None else 'error' if case.find('error') is not None else 'skipped' if case.find('skipped') is not None else 'passed'
        cases.append({'test_file':'tests/'+module+'.py','name':case.get('name'),'status':status,'seconds':float(case.get('time',0))})
    return {'path':ref(path,root),'sha256':sha(path),'counts':dict(Counter(c['status'] for c in cases)),'testcases':cases,
            'scope':'Only the named tests and their actual assertions. A report without a frozen candidate identity is not final release qualification.'}


def owners(requirement):
    if requirement['kind']=='work_package':return [requirement['id']]
    dependencies=requirement.get('dependencies',{})
    if not isinstance(dependencies,dict):return ['W00']
    result=dependencies.get('owner_work_packages',dependencies.get('work_packages',[]))
    if dependencies.get('work_package'):result=result+[dependencies['work_package']]
    if requirement['kind']=='baseline_case':result=result+['W-'+requirement['original']['familyId']]
    return sorted(set(result)) or ['W00']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope',type=Path,default=Path(__file__).resolve().parents[1]/'app/imaginery/specs/upgrade_scope_v050.json.gz')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--junit',type=Path,action='append',default=[])
    parser.add_argument('--verification',type=Path,action='append',default=[])
    parser.add_argument('--source-commit',help='Exact frozen candidate commit required in each identity-bound qualification receipt')
    args=parser.parse_args();root=Path(__file__).resolve().parents[1]
    source_bytes=gzip.decompress(args.scope.read_bytes()) if args.scope.suffix=='.gz' else args.scope.read_bytes()
    source=json.loads(source_bytes);plan=json.loads((root/'app/imaginery/specs/upgrade_plan.json').read_text())
    steps=json.loads((root/'app/imaginery/specs/steps_v15.json').read_text());cases=json.loads((root/'app/imaginery/specs/cases_v15.json').read_text())
    required=source['requirements'];ids=[r['id'] for r in required]
    if len(ids)!=len(set(ids)):raise ValueError('Scope requirement IDs are duplicated')
    expected_steps={r['id']:r for r in required if r['kind']=='baseline_step'}
    expected_cases={r['id']:r for r in required if r['kind']=='baseline_case'}
    if {r['id'] for r in steps['steps']}!=set(expected_steps):raise ValueError('Baseline step identities changed')
    if {r['caseId'] for r in cases['cases']}!=set(expected_cases):raise ValueError('Baseline case identities changed')
    for step in steps['steps']:
        original=expected_steps[step['id']]
        for key in ('dependsOn','executionDependsOn','mainlinePredecessor'):
            if step.get(key)!=original['dependencies'].get(key):raise ValueError('Baseline dependency changed: '+step['id']+'/'+key)
        if step.get('status')!=original['historical_status']:raise ValueError('Historical baseline status was rewritten: '+step['id'])
    for case in cases['cases']:
        if case!=expected_cases[case['caseId']]['original']:raise ValueError('Original case contract changed: '+case['caseId'])
    if len(steps['steps'])!=841 or len(steps['unitKeys'])!=83 or len(cases['cases'])!=57 or len(plan['work_packages'])!=29:raise ValueError('Frozen baseline counts changed')
    reports=[junit(path,root) for path in args.junit]
    verifications=[]
    for path in args.verification:
        body=json.loads(path.read_text());verifications.append({'path':ref(path,root),'sha256':sha(path),'status':body.get('status'),
            'source_commit':body.get('source_commit'),'identity_before':body.get('identity_before'),'identity_after':body.get('identity_after'),
            'identity_stable':body.get('identity_before') is not None and body.get('identity_before')==body.get('identity_after'),
            'checks':body.get('checks',[])})
    rows=[]
    for declared in plan['work_packages']:
        wid=declared['id'];mapping=PACKAGES[wid]
        files=['app/imaginery/'+(name if '/' in name else name+'.py') for name in mapping['modules']]+TOOLS.get(wid,[])
        tests=['tests/test_'+name+'.py' for name in mapping['tests']]
        for name in files+tests:
            if not (root/name).is_file():raise FileNotFoundError(name)
        witnesses=[]
        for report in reports:
            matching=[case for case in report['testcases'] if case['test_file'] in tests]
            if matching:witnesses.append({'report':report['path'],'report_sha256':report['sha256'],'counts':dict(Counter(c['status'] for c in matching)),
                                         'testcases':matching})
        test_records=[]
        for name in tests:
            tree=ast.parse((root/name).read_text())
            test_records.append({'path':name,'sha256':sha(root/name),'declared_tests':[n.name for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('test_')]})
        rows.append({'id':wid,'title':declared['title'],'depends_on':declared.get('depends_on',[]),
            'source_closure_conditions':declared['closure_conditions'],'integration_hook_ids':declared.get('integration_hook_ids',[]),
            'implemented_scope':mapping['implemented_scope'],'implementation_files':[{'path':name,'sha256':sha(root/name)} for name in files],
            'tests':test_records,'observed_witnesses':witnesses,
            'owned_requirement_ids':[r['id'] for r in required if wid in owners(r)],
            'status':'IMPLEMENTATION_AND_TESTS_MAPPED_WITH_SCOPED_REPORTS' if witnesses else 'IMPLEMENTATION_AND_TESTS_MAPPED',
            'original_predicate_qualification':'NOT_INFERRED_FROM_MODULE_OR_TEST_PRESENCE'})
    index=[{'id':r['id'],'kind':r['kind'],'title':r['title'],'owner_work_packages':owners(r),
            'dependencies':r.get('dependencies'),'source':r['source'],'historical_status':r.get('historical_status'),
            'proof_domain':r.get('proof_domain'),'observable_acceptance':r.get('observable_acceptance'),
            'predicate_qualification':'REQUIRES_EXACT_DOMAIN_WITNESS_NOT_A_MODULE_NAME'} for r in required]
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
    changed=subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).splitlines()
    candidate_receipts=[record for record in verifications if record['identity_before'] is not None or record['identity_after'] is not None]
    frozen=bool(args.source_commit and candidate_receipts and all(record['status']=='passed' and record['identity_stable'] and record['source_commit']==args.source_commit for record in candidate_receipts))
    output={'schema':'imaginery.v050.scope-coverage/1','created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'source_index':{'path':ref(args.scope,root),'sha256':sha(args.scope),'uncompressed_sha256':hashlib.sha256(source_bytes).hexdigest(),'counts':source['counts']},
        'source_identity':{'git_head':head,'working_tree_changes':changed,'frozen_candidate':frozen,
            'candidate_source_commit':args.source_commit,'identity_receipts':[record['path'] for record in candidate_receipts],
            'candidate_identity_scope':'Only identity-bound passed reports with equal before/after identities and this exact source_commit can certify the frozen candidate. Local working-tree files are mapped independently.'},
        'baseline_integrity':{'status':'passed','step_ids':841,'unit_keys':83,'case_contracts':57,'work_packages':29,
            'both_dependency_graphs_preserved':True,'historical_status_preserved':True,'original_case_objects_unchanged':True},
        'interpretation':{'source_scope_is_not_reduced':True,'mapped_module_is_not_qualified_capability':True,
            'historical_status_is_not_current_execution':True,'passed_finite_test_is_not_all_source_predicates':True,
            'cpu_evidence_is_not_gpu_hardware_evidence':True,'semantic_assurance':'M0; no automated human/creative judgment claim'},
        'work_packages':rows,'requirements':index,'test_reports':reports,'verification_reports':verifications,
        'release_claim_boundary':{'all_841_steps_qualified':False,'all_57_original_cases_qualified':False,
            'reason':'This file maps and preserves every source requirement. Each original predicate needs its declared actual target/domain witness; no count or module-presence substitution is performed.'}}
    args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'path':str(args.out),'baseline_integrity':output['baseline_integrity'],'packages':len(rows),'requirements':len(index),'reports':len(reports)},ensure_ascii=False))


if __name__=='__main__':main()

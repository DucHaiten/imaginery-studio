#!/usr/bin/env python3
"""Read-only derivation of a conditional, bounded qualification interpretation.

This performs no application operation, test, render, export or publication.
The frozen preservation result and the strict full-delivery plan are inputs.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
ADMISSION = Path('/workspace/library-files/imaginery-task-5e2d/actor-mutation-admission-0aea')
FIX = Path('/home/agent/imaginery-0aea-fix')
PRESERVATION = Path('/home/agent/imaginery-0aea-preservation')
DELIVERY = Path('/home/agent/imaginery-0aea-delivery')
BASE = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
CANDIDATE = 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'
TASK = 'P2-ACTOR-REGION-MUTATION-01'
EXITS = [
    'unsupported_actor_mutations_reject_before_source_commit',
    'asset_producing_region_changes_reject_before_file_write',
    'unchanged_operations_and_normal_rebakes_remain_valid',
    'rejected_operations_preserve_project_revision_timeline_and_assets',
    'original_extension_still_prepares_and_exports_after_rejections',
]


def identity(path):
    path = Path(path)
    payload = path.read_bytes()
    return {'path': str(path), 'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload)}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def read(path):
    return json.loads(Path(path).read_text())


def clause(text, phrase):
    lines = text.splitlines()
    matches = [i for i, line in enumerate(lines) if phrase in line]
    assert len(matches) == 1, phrase
    index = matches[0]
    headings = [line for line in lines[:index + 1] if line.startswith('#')]
    return {'section': headings[-1].lstrip('# '), 'line': index + 1, 'exact_text': lines[index]}


def xml_summary(path):
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == 'testsuite' else list(root.iter('testsuite'))
    return {key: sum(int(suite.attrib.get(key, 0)) for suite in suites)
            for key in ['tests', 'failures', 'errors', 'skipped']}


def function_calls(node):
    values = []
    for item in ast.walk(node):
        if isinstance(item, ast.Call):
            if isinstance(item.func, ast.Name):
                values.append(item.func.id)
            elif isinstance(item.func, ast.Attribute):
                values.append(item.func.attr)
    return values


def main():
    original_paths = {
        'repository_agent_instructions': ADMISSION / 'AGENTS.md',
        'qualification_policy': ADMISSION / 'docs/development/qualification_policy_2026_11_23.md',
        'development_control_policy': ADMISSION / 'docs/development/development_control.md',
        'master_contract': ADMISSION / 'docs/development/master_plan_contract.json',
        'admitted_control': ADMISSION / 'docs/development/development_control.json',
        'admitted_work_index': ADMISSION / 'docs/development/actor_region_mutation_work_index.json',
        'selection_observation': ADMISSION / 'evidence/actor-region-mutation-v051/selection.json',
        'formal_admission': FIX / 'integration-admission.json',
        'admission_test_source': FIX / 'tests/test_actor_region_admission_v051.py',
        'actor_tests': FIX / 'actor-control-final-tests.xml',
        'renderer_tests': DELIVERY / 'renderer-final-tests.xml',
        'renderer_result': DELIVERY / 'renderer-test-result.json',
        'finite_preservation': PRESERVATION / 'comparison.json',
        'consumer_code_closure': PRESERVATION / 'consumer-closure.json',
        'retained_source_rejection': DELIVERY / 'portrait/source-transition-final.json',
        'blocked_full_delivery': DELIVERY / 'portrait/blocked-delivery-result.json',
        'strict_full_delivery_contract': DELIVERY / 'portrait/critical-contract.json',
        'strict_full_delivery_builder': Path('/home/agent/imaginery-0aea-publication/build_progress21.py'),
    }
    originals = {name: identity(path) for name, path in original_paths.items()}
    assert originals['finite_preservation']['sha256'] == '3ee2af6e2c89c7dc9e744f82aec5961737860d45cd6af663c428bf422413f985'
    assert originals['consumer_code_closure']['sha256'] == '32f2a2350020b1fe844d81ad610cdaee76d4e96f55b13d220479cbcb62872e6d'
    assert originals['strict_full_delivery_builder']['sha256'] == 'c8c7293d1325d923efc07c265e551febb59fc71eff2b3f301b77a2836a0498d9'
    inputs = {}
    for name, source in original_paths.items():
        destination = ROOT / 'inputs' / (name + source.suffix)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('xb') as stream:
            stream.write(source.read_bytes())
        retained = identity(destination)
        assert retained['sha256'] == originals[name]['sha256']
        inputs[name] = {**originals[name], 'retained_copy': retained}
        if source.is_relative_to(ADMISSION):
            inputs[name]['repository_path'] = str(source.relative_to(ADMISSION))

    control = read(original_paths['admitted_control'])
    index = next(i for i, item in enumerate(control['tasks']) if item['id'] == TASK)
    task = control['tasks'][index]
    requirement_index = next(i for i, item in enumerate(control['requirements']) if item['id'] == 'P2-EXIT')
    requirement = control['requirements'][requirement_index]
    admission = read(original_paths['formal_admission'])
    assert admission['valid'] and admission['admitted_task'] == task
    assert task['exit_checks'] == EXITS
    assert task['finite_scope'] == 'Atomic rejection of unsupported extended-actor mutations and retention of existing consumers. No new motion/facial rebind or character appearance work.'
    assert requirement['status'] == 'open'
    master = read(original_paths['master_contract'])
    policy_text = original_paths['qualification_policy'].read_text()
    control_text = original_paths['development_control_policy'].read_text()
    policy_clauses = [clause(policy_text, phrase) for phrase in [
        'Mốc nền tảng ghi thao tác',
        'Để cập nhật một mốc tiến độ',
        'Bản ghi của mỗi phiên bản gồm',
        'Quan sát phải gắn đúng implementation',
        'Việc lưu/mở, tiếp tục từ checkpoint',
    ]]
    control_clauses = [clause(control_text, phrase) for phrase in [
        'Bằng chứng về ứng dụng dùng basis_kind=application',
        'Chỉ đóng một yêu cầu khi',
        'P1 chỉ hoàn tất khi',
    ]]
    comparison = read(original_paths['finite_preservation'])
    closure = read(original_paths['consumer_code_closure'])
    for report in [comparison, closure]:
        assert report['passed']
        assert report['baseline_implementation_hash'] == BASE
        assert report['candidate_implementation_hash'] == CANDIDATE
    assert comparison['source_count'] == 5 and comparison['sample_count'] == 10
    assert not comparison['image_review_performed'] and not comparison['new_render_performed']
    source_samples = []
    for source in comparison['sources']:
        assert source['passed']
        samples = [sample for pair in source['pairs'] for sample in pair['samples']]
        assert all(sample['passed'] for sample in samples)
        source_samples.append({'source_id': source['source_id'],
                               'retained_project_entry': source['retained_project_entry'],
                               'times_seconds': [sample['time_seconds'] for sample in samples],
                               'part_counts': [sample['part_count'] for sample in samples],
                               'native_scene_constructed': [sample['native_scene_construction_performed'] for sample in samples]})
    transition = read(original_paths['retained_source_rejection'])
    blocked = read(original_paths['blocked_full_delivery'])
    assert transition['passed'] and all(transition['checks'].values())
    assert transition['implementation_hash'] == blocked['implementation_hash'] == CANDIDATE
    assert not blocked['passed'] and blocked['failure_count'] == 4
    assert not any(blocked[key] for key in ['current_glb_qualified', 'current_six_clock_glb_consumers_qualified',
                                          'current_portable_reopen_qualified', 'current_native_png_exr_pair_qualified'])
    tests = xml_summary(original_paths['actor_tests'])
    renderer_tests = xml_summary(original_paths['renderer_tests'])
    assert tests == {'tests': 113, 'failures': 0, 'errors': 0, 'skipped': 0}
    assert renderer_tests == {'tests': 46, 'failures': 0, 'errors': 0, 'skipped': 0}
    admission_cases = [case for case in ET.parse(original_paths['actor_tests']).getroot().iter('testcase')
                       if case.attrib.get('classname', '').endswith('test_actor_region_admission_v051')]
    assert len(admission_cases) == 35
    module = ast.parse(original_paths['admission_test_source'].read_text())
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    rejection = functions['check_rejection']
    positive = functions['test_normal_rebake_and_scene_edits_keep_original_extension_consumable']
    assert 'prepare_snapshot' in function_calls(rejection) and 'export_glb' not in function_calls(rejection)
    assert 'export_glb' in function_calls(positive) and 'check_rejection' not in function_calls(positive)

    obligations = [
        'Create the actual original extended_seed production fixture, with its authored controls and declared dependencies, on the frozen candidate implementation.',
        'Use the real StudioService animated export before rejected mutations and retain its actual GLB and response.',
        'Execute actual unsupported public mutations and verify rejection at the expected extension invariant; verify unchanged source, persisted source, revision, timeline, history, redo and all project files for each rejection.',
        'Prepare the same original extension after rejection and use the real StudioService animated export again.',
        'Independently decode both actual GLBs and check source/native/export geometry, skin, normals, morphs, motion and material/texture identities at declared endpoints and off-key times.',
        'Compare decoded before/after outputs. Any representation-only differences require an explicit narrow field-by-field content and ownership proof, with exact remaining semantic fields and all original failed comparisons retained. Do not claim byte equality if bytes differ.',
        'Verify source and declared dependencies remain unchanged, retain actual drivers and receipts, and bind all results to the candidate implementation.',
    ]
    exit_fit = []
    descriptions = [
        'Current actual actor mutations and source.replace bypass cases in the 35-case admission subset reject without source commit; the retained large-source pose rejection also passes.',
        'Current public producer rejection cases check all project files unchanged and reject at region admission before deliberately absent media is processed.',
        'Current unchanged-pose/default-deformation, normal-rebake, scene edits and undo/redo cases pass their actual preparation/export consumers.',
        'Current cases and the actual retained-source rejection verify source/revision/timeline/history/assets. The initial transaction-lock bootstrap observation is retained separately.',
        'Existing rejection cases prepare afterward, but animated export was exercised in a separate positive case. The actual sequential fixture proof below is mandatory before closing this exit.',
    ]
    for number, name in enumerate(EXITS):
        exit_fit.append({'name': name, 'admission_pointer': f'/tasks/{index}/exit_checks/{number}',
                         'finding': descriptions[number],
                         'status': 'current_evidence_available' if number < 4 else 'conditional_pending_sequential_fixture_proof'})

    report = {
        'schema': 'imaginery.bounded-mechanism-policy-scope-review.v1',
        'basis_kind': 'inputs',
        'reviewer': '/root/audit_progress20',
        'task_id': TASK,
        'baseline_implementation_hash': BASE,
        'candidate_implementation_hash': CANDIDATE,
        'assessment_complete': True,
        'bounded_mechanism_interpretation_permitted': True,
        'sequential_fixture_proof_required': True,
        'qualification_status': 'conditional interpretation; the separate builder must require completed actual sequential fixture proof',
        'task_completion_claimed_by_this_review': False,
        'policy_inputs': inputs,
        'policy_clauses': {'qualification_policy': policy_clauses, 'development_control_policy': control_clauses,
                           'master_completion_level': {'pointer': '/completion_levels/0', 'value': master['completion_levels'][0]},
                           'master_continuation_rules': {'pointer': '/continuation/rules', 'value': master['continuation']['rules']},
                           'phase_requirement': {'pointer': f'/requirements/{requirement_index}', 'value': requirement}},
        'admission': {'pointer': f'/tasks/{index}', 'formal_admission_pointer': '/admitted_task',
                      'original_task': task, 'requirements_waived_or_changed': False},
        'requirement_fit': {
            'conclusion': 'The admitted five-exit task is a foundation mechanism correction. Its finite scope requires real source admission and continued preparation/export on the original extension, not a new full retained portrait delivery or image review. Bounded qualification is permitted only with its actual declared consumer checks and explicit retained-scope preservation.',
            'reasoning': [
                'The current policy expressly allows foundation milestones with actual mechanism operations/outputs and separates progress publication from final product acceptance.',
                'The admitted finite_scope and five original exit names do not require six-clock export of the retained large portrait, portable reopen, a new PNG/EXR pair or a fresh visual review.',
                'The task reason still requires revalidation of six retained scopes. The finite five-source/ten-state measurements plus relevant consumer-code closure provide an explicit limited preservation inference; they do not turn historical output or reviews into newly executed results.',
                'The separate expanded full-delivery contract remains unchanged and unmet. It is not used as a successful qualification record for this bounded milestone.',
            ],
            'five_exit_assessment': exit_fit,
        },
        'sequencing_gap': {'test_file_input': 'admission_test_source',
            'rejection_helper': {'function': rejection.name, 'lines': [rejection.lineno, rejection.end_lineno], 'actual_prepare_after_rejection': True, 'actual_export_after_rejection': False},
            'separate_positive_export': {'function': positive.name, 'lines': [positive.lineno, positive.end_lineno], 'actual_export': True, 'rejection_in_same_case': False},
            'same_seed_different_fixture_instances': True,
            'required_actual_proof': obligations,
            'expected_separate_proof_root': '/home/agent/imaginery-0aea-atomic',
            'actual_fixture_result_admitted_by_this_review': False},
        'current_available_evidence': {'actor_and_regression_cases': tests, 'admission_subset_count': 35,
            'renderer_cases': renderer_tests, 'retained_source_rejection_checks': transition['checks'],
            'retained_source_rejection_is_not_export_proof': True},
        'six_scope_preservation': {
            'scope_to_measured_source': {'P1-ORDINARY-CURRENT': 'p1', 'INK-SHARED-CURRENT': 'ink',
                'CLOTH-SURFACE-CURRENT': 'cloth_surface', 'CLOTH-NORMAL-CURRENT': 'cloth_normal',
                'CPU-REPLAY-CURRENT': 'portrait', 'PORTRAIT-SURFACE-CURRENT': 'portrait'},
            'source_count': 5, 'sample_count': 10, 'measured_sources': source_samples,
            'complete_compared_inputs': comparison['complete_compared_inputs'],
            'additional_actual_native_scene_scope': comparison['additional_actual_native_scene_scope'],
            'consumer_closure_existing_files_identical': closure['byte_identical_existing_implementation_files'],
            'consumer_closure_declared_change_meaning': closure['declared_change_meaning'],
            'interpretation': 'The retained results remain evidence for these finite measured states through explicit preservation of complete consumer inputs and unchanged relevant consumer code, supported by current affected regressions. This is an inference about retained evidence validity, not a new execution of every original named check or an arbitrary-source equivalence claim.',
            'historical_review_implementation_remains': BASE,
            'new_image_review_performed': False, 'new_render_performed_by_preservation': False,
            'new_full_portrait_native_scene_constructed_by_preservation': False,
            'original_checks_rerun_claimed': False,
            'full_portrait_export_inferred_successful': False,
        },
        'retained_large_portrait_delivery': {
            'status': 'unqualified', 'actual_export_attempt_count': blocked['failure_count'],
            'actual_export_attempts': blocked['export_attempts'],
            'actual_successful_partial_checks': blocked['completed_checks'],
            'animated_glb': 'failed: four attempts host-killed before a successful artifact',
            'six_clock_glb_consumption': 'not performed on a current successful artifact',
            'fresh_portable_reopen': 'not qualified; dependent full-delivery stages did not run',
            'fresh_original_portable_native_png_exr_pair': 'not qualified; dependent full-delivery stages did not run',
            'exact_os_kill_reason_or_instruction_established': False,
            'equivalent_scalar_decoder_and_existing_scope_prewarm_do_not_qualify_export': True,
            'full_delivery_contract_and_strict_builder_unchanged': True,
            'strict_full_delivery_builder_used_for_this_mechanism_candidate': False,
        },
        'prohibited_overclaims': ['New full retained portrait GLB or portable delivery success',
            'New large-source native PNG/EXR pair or image review',
            'Reassignment of historical reviews to the candidate implementation',
            'Full P2 exit, completed character, product acceptance or platform/performance qualification',
            'A changed requirement, admission gate, consumer helper or strict full-delivery contract'],
        'full_P2_complete': False, 'product_accepted': False,
        'publication_inputs_excludes_self': True,
    }
    unchanged = {name: identity(path) == originals[name] for name, path in original_paths.items()}
    assert all(unchanged.values())
    receipt_path = ROOT / 'policy-derivation-receipt.json'
    write(receipt_path, {'schema': 'imaginery.policy-review-derivation-receipt.v1', 'passed': True,
        'executed_driver': identity(__file__), 'read_only_original_inputs': originals,
        'original_inputs_unchanged': unchanged,
        'application_or_consumer_executed': False, 'tests_render_or_export_executed': False,
        'repository_policy_contract_or_frozen_source_modified': False,
        'candidate_implementation_hash': CANDIDATE,
        'checks': {'exact_admitted_task': True, 'original_five_exit_checks_unchanged': True,
                   'policy_clauses_located_in_pinned_bytes': True, 'separate_test_sequence_gap_confirmed_by_ast': True,
                   '113_actor_cases_with_35_admission_cases': True, '46_renderer_cases': True,
                   'frozen_five_source_ten_state_comparison_verified': True,
                   'frozen_consumer_code_closure_verified': True,
                   'large_delivery_failure_preserved': True, 'strict_full_delivery_builder_identity_verified': True}})
    report['publication_inputs'] = [identity(__file__), identity(receipt_path)] + [row['retained_copy'] for row in inputs.values()]
    report['publication_input_count'] = len(report['publication_inputs'])
    report['publication_input_bytes'] = sum(row['bytes'] for row in report['publication_inputs'])
    report_path = ROOT / 'policy-scope-review.json'
    write(report_path, report)
    print(json.dumps({'report': identity(report_path), 'publication_input_count': report['publication_input_count'],
                      'publication_input_bytes': report['publication_input_bytes'],
                      'status': report['qualification_status']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

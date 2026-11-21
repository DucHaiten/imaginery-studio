"""Adversarial controller tests using real files and independent processes.

The tiny OBJ fixtures establish gate sequencing, provenance and causal repair.
They do not establish portrait, motion, native renderer or production quality.
"""
import copy
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from imaginery.store import ProjectStore, digest
from imaginery.verification_loop import VerificationLoop, acceptance, summarize_for_host, FINAL


MAKER = '''import json,sys
from pathlib import Path
args=json.load(sys.stdin)
source=json.loads(Path(args["source_path"]).read_text())
target=Path(args["output_path"]);target.parent.mkdir(parents=True,exist_ok=True)
order="1 2 3" if source["winding"]=="ccw" else "1 3 2"
target.write_text("v 0 0 0\\nv 1 0 0\\nv 0 1 0\\nf "+order+"\\n")
print(json.dumps({"path":str(target),"generated_from":args["source_path"]}))
'''

READER = '''import json,sys,os
from pathlib import Path
args=json.load(sys.stdin);path=Path(args["path"])
vertices=[];faces=[]
for line in path.read_text().splitlines():
    words=line.split()
    if words[0]=="v":vertices.append([float(x) for x in words[1:]])
    elif words[0]=="f":faces.append([int(x)-1 for x in words[1:]])
a,b,c=[vertices[x] for x in faces[0]]
normal=(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
print(json.dumps({"path":str(path),"vertices":len(vertices),"faces":len(faces),"normal_z":normal,"checker_pid":os.getpid()}))
'''


class FileService:
    """Controlled service adapter executes producers/checkers, never PASS input."""
    def __init__(self, store, maker, reader):
        self.store, self.maker, self.reader = store, maker, reader
        self.calls = []
        self.after_call = None
        self.crash_after_make = False

    def call(self, operation, args):
        self.calls.append((operation, copy.deepcopy(args)))
        if operation in {'artifact.make', 'artifact.inspect', 'artifact.review', 'artifact.shell_review', 'payload.produce', 'payload.consume', 'payload.inspect'}:
            if operation.startswith('payload.'):
                script = self.payload_reader
            elif operation == 'artifact.shell_review':
                script = self.shell_reader
            else:
                script = self.maker if operation == 'artifact.make' else self.review_reader if operation == 'artifact.review' else self.reader
            process = subprocess.run(['/bin/sh' if operation == 'artifact.shell_review' else sys.executable, str(script)], input=json.dumps(args),
                                     text=True, capture_output=True, check=True, timeout=10)
            result = json.loads(process.stdout)
        elif operation == 'artifact.copy':
            target = Path(args['output_path'])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args['source_path'], target)
            result = {'path': str(target)}
        else:
            result = self.store.execute(operation, args)
        if self.crash_after_make and operation == 'artifact.make':
            raise KeyboardInterrupt('Simulated host loss after a real producer effect')
        if self.after_call:
            self.after_call(operation, result)
        return result


@pytest.fixture
def setup(tmp_path):
    store = ProjectStore.create(tmp_path / 'project')
    maker, reader = tmp_path / 'make_obj.py', tmp_path / 'inspect_obj.py'
    maker.write_text(MAKER)
    reader.write_text(READER)
    source = tmp_path / 'input.json'
    source.write_text(json.dumps({'winding': 'ccw'}))
    service = FileService(store, maker, reader)
    controller = VerificationLoop(service)
    return controller, service, source


def make_plan(service, source, *, branches=False):
    root = service.store.project_dir
    mesh = root / 'geometry' / 'authored.obj'
    make = {'operation': 'artifact.make',
            'args': {'source_path': str(source), 'output_path': str(mesh)},
            'dependencies': [str(source), str(service.maker)]}

    def check(identity, path, requirements, *, final=False):
        assertions = [{'path': 'vertices', 'equals': 3}, {'path': 'faces', 'equals': 1},
                      {'path': 'path', 'file': {'min_bytes': 20}}]
        if final:
            assertions.append({'path': 'normal_z', 'min': 1, 'finite': True})
        return {'id': identity, 'operation': 'artifact.inspect', 'args': {'path': str(path)},
                'reads': [], 'dependencies': [str(service.reader)],
                'requirement_ids': requirements, 'assertions': assertions}

    requirements = [{'id': 'R_MESH', 'text': 'A readable triangular OBJ with counterclockwise front surface',
                     'source_ref': 'user:request#mesh'}]
    gates = [{'id': 'source', 'requirement_ids': ['R_MESH'], 'depends_on': [],
              'reads': [], 'effects': [], 'work': [make],
              'checks': [check('local.source', mesh, ['R_MESH'])]}]
    finals = [check('consumer.mesh', mesh, ['R_MESH'], final=True)]
    if branches:
        other_source = source.with_name('other.json')
        other_source.write_text(json.dumps({'winding': 'ccw'}))
        other = root / 'geometry' / 'other.obj'
        packaged = root / 'geometry' / 'packaged.obj'
        requirements.append({'id': 'R_OTHER', 'text': 'Retain an independently readable triangular asset',
                             'source_ref': 'user:request#independent'})
        gates.append({'id': 'independent', 'requirement_ids': ['R_OTHER'], 'depends_on': ['source'],
                      'reads': [], 'effects': [], 'work': [{'operation': 'artifact.make',
                          'args': {'source_path': str(other_source), 'output_path': str(other)},
                          'dependencies': [str(other_source), str(service.maker)]}],
                      'checks': [check('local.independent', other, ['R_OTHER'])]})
        gates.append({'id': 'package', 'requirement_ids': ['R_MESH'], 'depends_on': ['independent'],
                      'consumes': ['source'], 'reads': [], 'effects': [],
                      'work': [{'operation': 'artifact.copy', 'args': {
                          'source_path': {'$result': 'source.path'}, 'output_path': str(packaged)}}],
                      'checks': [check('local.package', packaged, ['R_MESH'])]})
        finals = [check('consumer.mesh', packaged, ['R_MESH'], final=True),
                  check('consumer.independent', other, ['R_OTHER'], final=True)]
    return {'intent': 'Produce the requested editable assets and verify their actual consuming format',
            'source_goal_ref': 'user:original-request', 'requirements': requirements,
            'gates': gates, 'final_checks': finals}


def run_to_boundary(controller, state, *, max_steps=64):
    return controller.run({'loop_id': state['loop_id'], 'max_steps': max_steps})


def test_actual_work_two_independent_process_checks_and_sealed_final_acceptance(setup):
    controller, service, source = setup
    created = controller.create(make_plan(service, source))
    done = run_to_boundary(controller, created)
    assert done['status'] == 'completed', done
    assert done['accepted'] and not done['current_blockers']
    assert [x[0] for x in service.calls] == ['artifact.make'] + ['artifact.inspect'] * 4
    accepted = done['gates']['source']['accepted']
    rounds = accepted['round_receipt_ids']
    first, second = [controller._receipt(done, rounds[key][0]) for key in ('1', '2')]
    assert first['result']['checker_pid'] != second['result']['checker_pid']
    assert first['id'] != second['id']
    assert all(row['passed'] for row in first['assertions'] + second['assertions'])
    assert first['artifacts'][0]['sha256'] == second['artifacts'][0]['sha256']
    measured = acceptance(service.store, done['loop_id'], done['contract_hash'])
    assert measured['passed'], measured
    assert measured['verified_artifacts'] == first['artifacts']
    events = controller.history({'loop_id': done['loop_id']})
    assert events['hash_chain_valid'] and events['complete']
    assert done['context']['observed_event_count'] == events['head_sequence']


def test_returning_an_artifact_path_without_a_final_file_predicate_cannot_authorize_publication(setup):
    controller, service, source = setup
    plan = make_plan(service, source)
    plan['final_checks'][0]['assertions'] = [row for row in plan['final_checks'][0]['assertions'] if 'file' not in row]
    done = run_to_boundary(controller, controller.create(plan))
    assert done['status'] == 'completed'
    assert done['final']['accepted']['artifacts']
    observed = acceptance(service.store, done['loop_id'], done['contract_hash'])
    assert observed['passed'] and not observed['verified_artifacts']


def test_hidden_early_input_fails_external_final_rewinds_whole_causal_history_and_repairs(setup):
    controller, service, source = setup
    source.write_text(json.dumps({'winding': 'cw'}))
    initial = controller.create(make_plan(service, source, branches=True))
    failed = run_to_boundary(controller, initial)
    assert failed['status'] == 'needs_repair', failed
    assert failed['current_gate'] == 'source'
    failure_id = failed['current_blockers'][0]
    failure = failed['failures'][failure_id]
    assert failure['gate_id'] == FINAL
    assert failure['cause_gate_ids'] == ['source', 'package']
    assert failure['affected_gate_ids'] == ['source', 'package']
    assert failed['gates']['independent']['status'] == 'accepted'
    assert failure['trace']['all_gate_ids_reviewed'] == ['source', 'independent', 'package']
    assert len(failure['trace']['reviewed_invocations']) == len(failed['receipt_index'])
    assert failure['trace']['history_event_count'] == len(failure['trace']['event_hashes'])
    assert failure['trace']['history_sequence_range'][0] == 1
    assert failed['hypotheses'] and all(h['status'] == 'unresolved' for h in failed['hypotheses'])
    retained = failed['gates']['independent']['accepted']['proof_hash']
    old_first_attempt = copy.deepcopy(failed['gates']['source']['attempts'][0])
    with pytest.raises(ValueError, match='earliest unresolved'):
        controller.repair({'loop_id': failed['loop_id'], 'failure_ids': [failure_id],
                           'cause_gate_ids': ['package'], 'work_updates': {}})
    source.write_text(json.dumps({'winding': 'ccw'}))
    repaired = controller.repair({'loop_id': failed['loop_id'], 'failure_ids': [failure_id],
                                  'cause_gate_ids': ['source'],
                                  'changed_dependencies': [{'path': str(source)}]})
    assert repaired['status'] == 'ready' and repaired['current_gate'] == 'source'
    done = run_to_boundary(controller, repaired)
    assert done['status'] == 'completed', done
    assert len(done['gates']['source']['attempts']) == 2
    assert len(done['gates']['package']['attempts']) == 2
    assert len(done['gates']['independent']['attempts']) == 1
    assert done['gates']['independent']['accepted']['proof_hash'] == retained
    assert done['gates']['source']['attempts'][0]['receipt_ids'] == old_first_attempt['receipt_ids']
    final_receipt = controller._receipt(done, done['final']['accepted']['round_receipt_ids']['2'][0])
    assert final_receipt['result']['normal_z'] == 1
    assert done['failures'][failure_id]['status'] == 'resolved_by_final_recheck'


def test_missing_local_review_input_repairs_only_review_without_rebuilding_current_ancestors(setup):
    controller, service, source = setup
    plan = make_plan(service, source, branches=True)
    review = source.with_name('review_index.json')
    review.write_text(json.dumps({'observations': []}))
    service.review_reader = source.with_name('read_review.py')
    service.review_reader.write_text('import json,sys\nfrom pathlib import Path\n'
        'args=json.load(sys.stdin)\nrecord=json.loads(Path(args["path"]).read_text())\n'
        'print(json.dumps({"observed_review_count":len(record["observations"]),"path":args["path"]}))\n')
    plan['requirements'].append({'id': 'R_REVIEW', 'text': 'Retain two explicitly required review observations',
                                 'source_ref': 'user:review-index'})
    check = {'id': 'review.actual_index', 'operation': 'artifact.review', 'args': {'path': str(review)},
             'dependencies': [str(service.review_reader)], 'reads': [], 'requirement_ids': ['R_REVIEW'],
             'assertions': [{'path': 'observed_review_count', 'equals': 2}, {'path': 'path', 'file': True}]}
    plan['gates'].append({'id': 'review', 'requirement_ids': ['R_REVIEW'], 'depends_on': ['package'],
                          'consumes': ['package'], 'reads': [], 'effects': [], 'work': [
                              {'operation': 'artifact.inspect', 'args': {'path': {'$result': 'package.path'}}}],
                          'checks': [check]})
    plan['final_checks'].append({**copy.deepcopy(check), 'id': 'consumer.review_index'})
    failed = run_to_boundary(controller, controller.create(plan))
    assert failed['status'] == 'needs_repair' and failed['current_gate'] == 'review', failed
    failure = failed['failures'][failed['current_blockers'][0]]
    assert failure['cause_gate_ids'] == ['review'] and failure['affected_gate_ids'] == ['review']
    assert failure['trace']['candidate_cause_gate_ids'] == ['source', 'package', 'review']
    original_proofs = {key: failed['gates'][key]['accepted']['proof_hash']
                       for key in ('source', 'independent', 'package')}
    # These are controlled metadata observations, not assertions of visual
    # quality. Their actual input bytes must change before repair is admitted.
    review.write_text(json.dumps({'observations': [{'view_id': 'front'}, {'view_id': 'profile'}]}))
    repaired = controller.repair({'loop_id': failed['loop_id'], 'failure_ids': failed['current_blockers'],
                                  'cause_gate_ids': ['review'], 'changed_dependencies': [{'path': str(review)}]})
    done = run_to_boundary(controller, repaired)
    assert done['status'] == 'completed', done
    for identity, proof in original_proofs.items():
        assert len(done['gates'][identity]['attempts']) == 1
        assert done['gates'][identity]['accepted']['proof_hash'] == proof
    assert len(done['gates']['review']['attempts']) == 2


@pytest.mark.parametrize('mutation,message', [
    ('missing_gate', 'Missing required gate mapping'),
    ('missing_final', 'Missing required final mapping'),
    ('empty_checks', 'actual checks'),
    ('empty_assertions', 'actual nonempty assertions'),
    ('caller_pass', 'Unsupported contract fields'),
])
def test_missing_obligations_and_caller_pass_never_admit_a_loop(setup, mutation, message):
    controller, service, source = setup
    plan = make_plan(service, source)
    if mutation in {'missing_gate', 'missing_final'}:
        plan['requirements'].append({'id': 'R_UNMAPPED', 'text': 'A separately required output', 'source_ref': 'user:2'})
        if mutation == 'missing_final':
            plan['gates'][0]['requirement_ids'].append('R_UNMAPPED')
            plan['gates'][0]['checks'][0]['requirement_ids'].append('R_UNMAPPED')
    elif mutation == 'empty_checks':
        plan['gates'][0]['checks'] = []
    elif mutation == 'empty_assertions':
        plan['gates'][0]['checks'][0]['assertions'] = []
    else:
        plan['passed'] = True
    with pytest.raises(ValueError, match=message):
        controller.create(plan)
    assert not service.calls


def test_contract_weakening_and_unchanged_tail_retry_escalate_without_execution(setup):
    controller, service, source = setup
    source.write_text(json.dumps({'winding': 'cw'}))
    state = run_to_boundary(controller, controller.create(make_plan(service, source)))
    before = len(service.calls)
    repair = {'loop_id': state['loop_id'], 'failure_ids': state['current_blockers'], 'cause_gate_ids': ['source']}
    with pytest.raises(ValueError, match='cannot weaken'):
        controller.repair({**repair, 'final_checks': []})
    first = controller.repair(repair)
    assert first['status'] == 'needs_repair'
    second = controller.repair(repair)
    assert second['status'] == 'escalated'
    third = run_to_boundary(controller, second)
    assert third['status'] == 'escalated'
    assert len(service.calls) == before
    assert third['contract_hash'] == state['contract_hash']
    assert third['contract']['final_checks'] == state['contract']['final_checks']


def test_stale_produced_bytes_block_readonly_publication_and_reopen_gates(setup):
    controller, service, source = setup
    done = run_to_boundary(controller, controller.create(make_plan(service, source, branches=True)))
    assert done['status'] == 'completed', done
    history_before = controller.history({'loop_id': done['loop_id']})['head_hash']
    artifact = service.store.project_dir / 'geometry' / 'authored.obj'
    artifact.write_text(artifact.read_text().replace('f 1 2 3', 'f 1 3 2'))
    measured = acceptance(service.store, done['loop_id'], done['contract_hash'])
    assert measured['status'] == 'invalid_evidence' and not measured['passed']
    assert controller.history({'loop_id': done['loop_id']})['head_hash'] == history_before
    stale = controller.status({'loop_id': done['loop_id']})
    assert stale['status'] == 'needs_repair' and stale['current_gate'] == 'source'
    assert stale['gates']['independent']['status'] == 'accepted'
    assert stale['gates']['package']['status'] == 'pending'


@pytest.mark.parametrize('changed', ['input', 'producer_body'])
def test_current_input_and_exact_producer_body_are_part_of_reusable_evidence(setup, changed):
    controller, service, source = setup
    done = run_to_boundary(controller, controller.create(make_plan(service, source)))
    assert done['status'] == 'completed', done
    path = source if changed == 'input' else service.maker
    if changed == 'input':
        path.write_text(json.dumps({'winding': 'ccw', 'new_source_revision': 2}))
    else:
        path.write_text(path.read_text() + '\n# Revised producer body bytes\n')
    reopened = controller.status({'loop_id': done['loop_id']})
    assert reopened['status'] == 'needs_repair'
    assert any(row.get('path') == str(path) for row in reopened['failures'][reopened['current_blockers'][0]]['findings'])
    repaired = controller.repair({'loop_id': done['loop_id'], 'failure_ids': reopened['current_blockers'],
                                  'cause_gate_ids': ['source'], 'changed_dependencies': [{'path': str(path)}]})
    assert run_to_boundary(controller, repaired)['status'] == 'completed'


def test_finite_budget_and_cancel_resume_never_repeat_completed_producer(setup):
    controller, service, source = setup
    initial = controller.create(make_plan(service, source))
    partial = controller.run({'loop_id': initial['loop_id'], 'max_steps': 1})
    assert partial['status'] == 'incomplete' and not partial['accepted']
    assert len(service.calls) == 1
    requested = controller.cancel({'loop_id': initial['loop_id']})
    assert requested['status'] == 'cancellation_requested'
    stopped = run_to_boundary(controller, partial)
    assert stopped['status'] == 'cancelled' and len(service.calls) == 1
    resumed = controller.run({'loop_id': initial['loop_id'], 'resume': True, 'max_steps': 16})
    assert resumed['status'] == 'completed', resumed
    assert sum(operation == 'artifact.make' for operation, _ in service.calls) == 1


def test_crash_after_real_mutation_retains_unknown_effect_and_requires_causal_repair(setup):
    controller, service, source = setup
    initial = controller.create(make_plan(service, source))
    service.crash_after_make = True
    with pytest.raises(KeyboardInterrupt):
        run_to_boundary(controller, initial)
    assert (service.store.project_dir / 'geometry' / 'authored.obj').is_file()
    service.crash_after_make = False
    restored = VerificationLoop(service).run({'loop_id': initial['loop_id']})
    assert restored['status'] == 'needs_repair'
    assert len(service.calls) == 1
    assert restored['failures'][restored['current_blockers'][0]]['kind'] == 'interrupted_invocation'


def test_crash_after_durable_receipt_advances_without_repeating_the_effect(setup):
    controller, service, source = setup
    initial = controller.create(make_plan(service, source))
    def crash(event):
        if event['kind'] == 'invocation_finished':
            raise KeyboardInterrupt('Host stopped after the receipt was durably journaled')
    controller._publish_event = crash
    with pytest.raises(KeyboardInterrupt):
        run_to_boundary(controller, initial)
    assert len(service.calls) == 1
    restored = VerificationLoop(service).run({'loop_id': initial['loop_id'], 'max_steps': 16})
    assert restored['status'] == 'completed', restored
    assert sum(operation == 'artifact.make' for operation, _ in service.calls) == 1


def test_one_gate_can_perform_multiple_real_scene_edits_before_its_checks(setup):
    controller, service, source = setup
    service.store.execute('entity.add', {'entity': {'id': 'left', 'kind': 'box'}})
    service.store.execute('entity.add', {'entity': {'id': 'right', 'kind': 'box'}})
    requirement = {'id': 'POSITION', 'text': 'Move the left entity to the requested position', 'source_ref': 'user:position'}
    checker = {'id': 'local.position', 'operation': 'scene.read', 'args': {},
               'reads': ['entities.left'], 'requirement_ids': ['POSITION'],
               'assertions': [{'path': 'result.entities.left.position', 'equals': [3, 2, 1]}]}
    plan = {'intent': requirement['text'], 'requirements': [requirement],
            'gates': [{'id': 'place', 'requirement_ids': ['POSITION'], 'reads': ['entities.left'],
                       'effects': ['entities.left'], 'work': [
                           {'operation': 'entity.update', 'args': {'id': 'left', 'patch': {'position': [1, 2, 1]}}},
                           {'operation': 'entity.update', 'args': {'id': 'left', 'patch': {'position': [3, 2, 1]}}}],
                       'checks': [checker]}],
            'final_checks': [{**copy.deepcopy(checker), 'id': 'consumer.position'}]}
    done = run_to_boundary(controller, controller.create(plan))
    assert done['status'] == 'completed', done
    service.store.execute('entity.update', {'id': 'right', 'patch': {'position': [8, 9, 10]}})
    unchanged = controller.status({'loop_id': done['loop_id']})
    assert unchanged['status'] == 'completed'
    service.store.execute('entity.update', {'id': 'left', 'patch': {'position': [9, 2, 1]}})
    stale = controller.status({'loop_id': done['loop_id']})
    assert stale['status'] == 'needs_repair' and stale['current_gate'] == 'place'


def test_repair_cannot_replace_a_previously_executed_checker_with_a_lying_body(setup):
    controller, service, source = setup
    source.write_text(json.dumps({'winding': 'cw'}))
    failed = run_to_boundary(controller, controller.create(make_plan(service, source)))
    assert failed['status'] == 'needs_repair'
    # The real input is repaired, but the checker is also replaced with a body
    # that would fabricate a success. The original checker identity remains.
    source.write_text(json.dumps({'winding': 'ccw'}))
    service.reader.write_text(READER.replace('"normal_z":normal', '"normal_z":1.0'))
    repaired = controller.repair({'loop_id': failed['loop_id'], 'failure_ids': failed['current_blockers'],
                                  'cause_gate_ids': ['source'], 'changed_dependencies': [{'path': str(source)}]})
    checked = run_to_boundary(controller, repaired)
    assert checked['status'] == 'needs_repair'
    current = checked['failures'][checked['current_blockers'][-1]]
    assert any(row['kind'] == 'checker_implementation_changed' for row in current['findings'])


def test_receipt_tampering_reopens_and_event_chain_tampering_never_replays_as_success(setup):
    controller, service, source = setup
    done = run_to_boundary(controller, controller.create(make_plan(service, source)))
    receipt_id = done['gates']['source']['accepted']['round_receipt_ids']['1'][0]
    path = Path(done['receipt_index'][receipt_id]['path'])
    receipt = json.loads(path.read_text())
    receipt['result']['vertices'] = 999
    path.write_text(json.dumps(receipt))
    reopened = controller.status({'loop_id': done['loop_id']})
    assert reopened['status'] == 'needs_repair'
    assert any(row['kind'] == 'evidence_tampered' for row in reopened['failures'][reopened['current_blockers'][0]]['findings'])
    event_path = sorted((Path(done['history_dir']) / 'events').glob('*.json'))[1]
    event = json.loads(event_path.read_text())
    event['kind'] = 'invented_success'
    event_path.write_text(json.dumps(event))
    assert controller.status({'loop_id': done['loop_id']})['status'] == 'integrity_error'
    assert not acceptance(service.store, done['loop_id'], done['contract_hash'])['passed']


def test_check_phase_cannot_mutate_authored_scene_and_report_clean_values(setup):
    controller, service, source = setup
    plan = make_plan(service, source)
    service.store.execute('entity.add', {'entity': {'id': 'mutable', 'kind': 'box'}})
    plan['gates'][0]['checks'][0] = {
        'id': 'bad.checker', 'operation': 'entity.update',
        'args': {'id': 'mutable', 'patch': {'position': [1, 0, 0]}},
        'requirement_ids': ['R_MESH'], 'assertions': [{'path': 'ok', 'equals': True}]}
    failed = run_to_boundary(controller, controller.create(plan))
    assert failed['status'] == 'needs_repair'
    failure = failed['failures'][failed['current_blockers'][0]]
    assert any(row['kind'] == 'checker_mutated_scene' for row in failure['findings'])


def test_replay_reconciles_missing_context_event_and_context_corruption_blocks_completion(setup):
    controller, service, source = setup
    initial = controller.create(make_plan(service, source))
    context_path = Path(initial['history_dir']) / 'cps_ncl_context.json'
    initial_context = context_path.read_bytes()
    partial = controller.run({'loop_id': initial['loop_id'], 'max_steps': 1})
    context_path.write_bytes(initial_context)
    resumed = controller.run({'loop_id': initial['loop_id'], 'max_steps': 16})
    assert resumed['status'] == 'completed', resumed
    context = json.loads(context_path.read_text())
    context['observed_events'].append('0' * 64)
    context_path.write_text(json.dumps(context))
    current = controller.status({'loop_id': initial['loop_id']})
    assert current['status'] == 'needs_repair' and current.get('context_error')
    assert not acceptance(service.store, initial['loop_id'], initial['contract_hash'])['passed']


def test_large_real_result_retains_exact_replay_without_copying_payload_into_every_event(setup):
    controller, service, source = setup
    payload = '0123456789abcdef' * 131_072
    payload_bytes = payload.encode('utf-8')
    source = source.with_name('large_input.txt')
    source.write_bytes(payload_bytes)
    expected_hash = hashlib.sha256(payload_bytes).hexdigest()
    service.payload_reader = source.with_name('payload_process.py')
    service.payload_reader.write_text('import json,sys,hashlib\nfrom pathlib import Path\n'
        'args=json.load(sys.stdin)\nmode=args["mode"]\n'
        'if mode=="produce":\n'
        '    data=Path(args["source_path"]).read_bytes(); path=Path(args["output_path"]); path.write_bytes(data)\n'
        'elif mode=="consume":\n'
        '    data=args["payload"].encode("utf-8"); path=Path(args["output_path"]); path.write_bytes(data)\n'
        'else:\n'
        '    path=Path(args["path"]); data=path.read_bytes()\n'
        'result={"path":str(path),"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}\n'
        'if mode=="produce":result.update(payload=data.decode("utf-8"),nested={"a.b/c":"exact unicode \\u0111"})\n'
        'print(json.dumps(result))\n')
    intermediate = service.store.project_dir / 'intermediate.txt'
    consumed = service.store.project_dir / 'consumed.txt'
    requirement = {'id': 'R_PAYLOAD', 'text': 'Retain and consume the exact 2 MB input bytes', 'source_ref': 'user:bytes'}

    def checker(identity, path):
        return {'id': identity, 'operation': 'payload.inspect', 'args': {'mode': 'inspect', 'path': str(path)},
                'reads': [], 'dependencies': [str(service.payload_reader)], 'requirement_ids': ['R_PAYLOAD'],
                'assertions': [{'path': 'bytes', 'equals': len(payload_bytes)},
                               {'path': 'sha256', 'equals': expected_hash}, {'path': 'path', 'file': True}]}

    plan = {'intent': requirement['text'], 'requirements': [requirement],
            'gates': [{'id': 'produce', 'requirement_ids': ['R_PAYLOAD'], 'depends_on': [], 'reads': [], 'effects': [],
                       'work': [{'operation': 'payload.produce', 'args': {'mode': 'produce', 'source_path': str(source),
                                  'output_path': str(intermediate)}, 'dependencies': [str(service.payload_reader)]}],
                       'checks': [checker('produce.check.' + str(index), intermediate) for index in range(4)]},
                      {'id': 'consume', 'requirement_ids': ['R_PAYLOAD'], 'depends_on': ['produce'], 'reads': [], 'effects': [],
                       'work': [{'operation': 'payload.consume', 'args': {'mode': 'consume',
                                  'payload': {'$result': 'produce.payload'}, 'output_path': str(consumed)},
                                 'dependencies': [str(service.payload_reader)]}],
                       'checks': [checker('consume.check.' + str(index), consumed) for index in range(4)]}],
            'final_checks': [checker('consumer.bytes', consumed)]}
    initial = controller.create(plan)
    partial = controller.run({'loop_id': initial['loop_id'], 'max_steps': 1})
    assert partial['status'] == 'incomplete', partial
    attempt = partial['gates']['produce']['attempts'][-1]
    assert 'result' not in attempt and 'result_ref' in attempt
    handle = attempt['result_ref']
    assert handle['total_bytes'] > len(payload_bytes)
    assert attempt['result_coverage']['complete'] is False
    assert 'payload' in attempt['result_coverage']['omitted_subtrees']
    # Reopen the controller after a finite run boundary. Exact argument reuse
    # must read the sealed receipt, never the bounded metadata projection.
    reopened = VerificationLoop(service)
    done = run_to_boundary(reopened, partial)
    assert done['status'] == 'completed', done
    assert consumed.read_bytes() == payload_bytes
    assert [operation for operation, _ in service.calls].count('payload.produce') == 1
    assert [operation for operation, _ in service.calls].count('payload.consume') == 1
    assert done['outputs']['produce']['path'] == str(intermediate)
    assert 'payload' not in done['outputs']['produce']
    assert done['output_handles']['produce']['receipt_id'] == handle['receipt_id']
    assert done['output_coverage']['produce']['complete'] is False
    assert acceptance(service.store, done['loop_id'], done['contract_hash'])['passed']
    consumer_receipt_id = done['gates']['consume']['attempts'][-1]['receipt_ids'][0]
    consumer_receipt = reopened._receipt(done, consumer_receipt_id)
    assert consumer_receipt['args']['payload'] == payload
    argument_ref = consumer_receipt['arguments_ref']
    assert json.loads(Path(argument_ref['path']).read_text())['payload'] == payload
    assert 'args' not in consumer_receipt['basis_before']
    events = list((Path(done['history_dir']) / 'events').glob('*.json'))
    assert len(events) > 50
    assert max(path.stat().st_size for path in events) < 120_000
    assert sum(path.stat().st_size for path in events) < len(payload_bytes) * 3
    assert not any(payload[:100_000].encode() in path.read_bytes() for path in events)
    assert Path(done['history_dir'], 'cps_ncl_context.json').stat().st_size < len(payload_bytes)
    # JSON Pointer can address literal dots/slashes. Byte pages expose exact
    # coverage and allow reconstruction without losing any large result data.
    exact = reopened.result({'loop_id': done['loop_id'], 'receipt_id': handle['receipt_id'],
                             'selector': '/nested/a.b~1c'})
    assert exact['complete'] and exact['value'] == 'exact unicode đ'
    offset, chunks, selected_hash = 0, [], None
    while True:
        page = reopened.result({'loop_id': done['loop_id'], 'receipt_id': handle['receipt_id'],
                                'selector': 'payload', 'offset': offset, 'max_bytes': 700_000})
        assert page['offset'] == offset and page['returned_bytes'] <= 700_000
        assert page['omitted_prefix_bytes'] + page['returned_bytes'] + page['omitted_suffix_bytes'] == page['total_bytes']
        assert not page['complete'] and 'value' not in page
        chunks.append(page['text'])
        selected_hash = page['selected_sha256']
        if page['next_offset'] is None:
            break
        offset = page['next_offset']
    reconstructed = ''.join(chunks)
    assert hashlib.sha256(reconstructed.encode('ascii')).hexdigest() == selected_hash
    assert json.loads(reconstructed) == payload
    with pytest.raises(ValueError, match='does not belong'):
        reopened.result({'loop_id': done['loop_id'], 'receipt_id': 'f' * 32})
    # The separately retained inflight payload is part of durable execution
    # evidence, not an unverified convenience cache.
    Path(argument_ref['path']).write_text('{}')
    assert not acceptance(service.store, done['loop_id'], done['contract_hash'])['passed']


def test_host_summary_reads_actual_failure_result_and_declares_omissions(setup):
    controller, service, source = setup
    plan = make_plan(service, source)
    review = source.with_name('review_index.json')
    review.write_text(json.dumps({'observations': []}))
    service.review_reader = source.with_name('actual_review_reader.py')
    service.review_reader.write_text('import json,sys\nfrom pathlib import Path\n'
        'args=json.load(sys.stdin); data=json.loads(Path(args["path"]).read_text())\n'
        'missing=2-len(data["observations"])\n'
        'blockers=[{"kind":"missing_visual_reviewers","required":2,"observed":len(data["observations"])}] if missing>0 else []\n'
        'print(json.dumps({"blocker_count":len(blockers),"blockers":blockers,"path":args["path"]}))\n')
    plan['gates'][0]['checks'].append({'id': 'actual.review', 'operation': 'artifact.review',
        'args': {'path': str(review)}, 'reads': [], 'dependencies': [str(service.review_reader)],
        'requirement_ids': ['R_MESH'], 'assertions': [{'path': 'blocker_count', 'equals': 0}]})
    failed = run_to_boundary(controller, controller.create(plan))
    assert failed['status'] == 'needs_repair'
    compact = summarize_for_host(failed, max_findings=1)
    assert compact['status'] == 'needs_repair' and compact['accepted'] is False
    assert compact['blockers'][0]['actual_checker_blockers'][0]['kind'] == 'missing_visual_reviewers'
    assert compact['blockers'][0]['actual_checker_blocker_count'] == 1
    assert compact['blockers'][0]['omitted_finding_count'] > 0
    handle = compact['blockers'][0]['actual_result_handle']
    exact = controller.result({key: handle[key] for key in ('loop_id', 'receipt_id', 'selector')})
    assert exact['value'] == [{'kind': 'missing_visual_reviewers', 'required': 2, 'observed': 0}]
    assert len(json.dumps(compact, separators=(',', ':'), sort_keys=True).encode('ascii')) == compact['summary_bytes']
    assert compact['summary_bytes'] <= 16_000 and 'contract' not in compact
    minimal = summarize_for_host(failed, max_bytes=2048)
    assert minimal['summary_bytes'] <= 2048
    assert minimal['blocker_count'] == 1 and minimal['full_history_retained']


def test_exact_state_pages_pin_owned_event_and_preserve_full_contract_across_later_work(setup):
    controller, service, source = setup
    plan = make_plan(service, source)
    plan['requirements'][0]['text'] += '; retain original production obligation' * 700
    initial = controller.create(plan)
    first = controller.read({'loop_id': initial['loop_id'], 'selector': 'contract', 'max_bytes': 4096})
    assert first['is_head'] and not first['complete'] and first['omitted_suffix_bytes'] > 16_000
    assert 'value' not in first and first['value_included'] is False
    # A real producer runs between pages. The remaining pages must continue
    # the originally selected immutable event, never silently read the new head.
    controller.run({'loop_id': initial['loop_id'], 'max_steps': 1})
    chunks, offset = [first['text']], first['next_offset']
    while offset is not None:
        page = controller.read({'loop_id': initial['loop_id'], 'sequence': first['sequence'],
                                'event_hash': first['event_hash'], 'selector': 'contract',
                                'offset': offset, 'max_bytes': 4096})
        assert not page['is_head'] and page['sequence'] == first['sequence']
        assert page['full_state_sha256'] == first['full_state_sha256']
        assert page['selected_sha256'] == first['selected_sha256']
        assert page['omitted_prefix_bytes'] + page['returned_bytes'] + page['omitted_suffix_bytes'] == page['total_bytes']
        chunks.append(page['text'])
        offset = page['next_offset']
    assert json.loads(''.join(chunks)) == initial['contract']
    assert hashlib.sha256(''.join(chunks).encode('ascii')).hexdigest() == first['selected_sha256']
    history_dir = Path(initial['history_dir'])
    observed_files = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in history_dir.rglob('*') if path.is_file()}
    exact_work = controller.read({'loop_id': initial['loop_id'], 'selector': '/effective_work/source'})
    assert exact_work['complete'] and exact_work['value'] == initial['contract']['gates'][0]['work']
    exact_checks = controller.read({'loop_id': initial['loop_id'], 'selector': 'contract.final_checks'})
    assert exact_checks['value'] == initial['contract']['final_checks']
    exact_contract = controller.read({'loop_id': initial['loop_id'], 'selector': 'contract', 'max_bytes': 64_000})
    assert exact_contract['complete'] and not exact_contract['value_included'] and 'value' not in exact_contract
    assert json.loads(exact_contract['text']) == initial['contract']
    assert observed_files == {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in history_dir.rglob('*') if path.is_file()}
    second = controller.create(make_plan(service, source))
    foreign = controller.read({'loop_id': second['loop_id']})
    with pytest.raises(ValueError, match='does not belong'):
        controller.read({'loop_id': initial['loop_id'], 'sequence': first['sequence'],
                         'event_hash': foreign['event_hash']})
    for args in ({'offset': -1}, {'offset': 100_000_000}, {'sequence': True},
                 {'sequence': 0}, {'selector': 'contract..intent'}, {'selector': '/contract/~2'},
                 {'selector': '/contract/gates/01'}, {'selector': None}, {'max_bytes': 0}):
        with pytest.raises(ValueError):
            controller.read({'loop_id': initial['loop_id'], **args})


def test_publication_acceptance_never_creates_history_for_a_missing_loop(tmp_path):
    store = ProjectStore.create(tmp_path / 'readonly_project')
    folder = store.project_dir / 'history' / 'verification_loops'
    assert not folder.exists()
    checked = acceptance(store, '0' * 32, '0' * 64)
    assert not checked['passed'] and checked['status'] == 'invalid_evidence'
    assert not folder.exists()


@pytest.mark.parametrize('filename,mode', [('review.sh', 0o644), ('review_command', 0o644), ('review.data', 0o755)])
def test_local_repair_cannot_replace_declared_shell_or_extensionless_checker_body(setup, filename, mode):
    controller, service, source = setup
    review = source.with_name('review_index.json')
    review.write_text(json.dumps({'observations': []}))
    service.review_reader = source.with_name('actual_review.py')
    service.review_reader.write_text('import json,sys\nfrom pathlib import Path\n'
        'args=json.load(sys.stdin); data=json.loads(Path(args["path"]).read_text())\n'
        'print(json.dumps({"observed_review_count":len(data["observations"])}))\n')
    service.shell_reader = source.with_name(filename)
    service.shell_reader.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' ' +
                                     shlex.quote(str(service.review_reader)) + '\n')
    service.shell_reader.chmod(mode)
    plan = make_plan(service, source)
    plan['gates'][0]['checks'].append({'id': 'local.shell_review', 'operation': 'artifact.shell_review',
        'args': {'path': str(review)}, 'reads': [],
        'dependencies': [str(service.shell_reader), str(service.review_reader)],
        'requirement_ids': ['R_MESH'], 'assertions': [{'path': 'observed_review_count', 'equals': 2}]})
    failed = run_to_boundary(controller, controller.create(plan))
    assert failed['status'] == 'needs_repair'
    assert [operation for operation, _ in service.calls].count('artifact.shell_review') == 1
    assert str(service.shell_reader) in failed['check_implementations']['local.shell_review']['body_dependencies']
    # A real local input repair is allowed. Replacing its checker with a shell
    # that invents a clear measurement still cannot change the frozen test.
    review.write_text(json.dumps({'observations': [{}, {}]}))
    service.shell_reader.write_text('#!/bin/sh\nprintf \'%s\\n\' \'{"observed_review_count":2}\'\n')
    repaired = controller.repair({'loop_id': failed['loop_id'], 'failure_ids': failed['current_blockers'],
                                  'cause_gate_ids': ['source'], 'changed_dependencies': [{'path': str(review)}]})
    resumed = run_to_boundary(controller, repaired)
    assert resumed['status'] == 'needs_repair'
    failure = resumed['failures'][resumed['current_blockers'][-1]]
    assert any(row['kind'] == 'checker_implementation_changed' for row in failure['findings'])
    assert [operation for operation, _ in service.calls].count('artifact.shell_review') == 1

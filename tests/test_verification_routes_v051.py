"""Actual Studio, CLI/MCP and publication boundaries for the sequential loop.

These small editable meshes exercise the public path and native GLB consumer;
they do not qualify portrait appearance or a production scene's visual quality.
"""
import copy
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from imaginery.provenance import file_sha256, source_basis
from imaginery.service import StudioService, serve_mcp, tool_definitions
from imaginery.store import ProjectStore
from imaginery.verification_loop import acceptance


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resource-pool'))
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    yield service
    if service.recording.status().get('status') in {'recording', 'finalizing'}:
        service.recording.stop()
    service.manager.close()


def cli(studio, operation, args):
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join(str(value) for value in sys.path if value)
    return subprocess.run([sys.executable, '-m', 'imaginery.cli', '--project', str(studio.store.project_dir),
                           'command', operation, '--args', json.dumps(args)],
                          text=True, capture_output=True, env=env, timeout=120)


def native_plan(*, with_workflow=True):
    requirements = [{'id': 'R_TRIANGLE', 'text': 'Create and position the requested editable triangle',
                     'source_ref': 'user:original-request#triangle'}]
    check = {'id': 'shape.actual_source', 'operation': 'scene.read', 'args': {'scope': 'entities'},
             'requirement_ids': ['R_TRIANGLE'], 'reads': ['entities.triangle'],
             'assertions': [{'path': 'entities.triangle.position', 'equals': [1, 2, 3]},
                            {'path': 'entities.triangle.params.source_mesh.faces', 'equals': [[0, 1, 2]]}]}
    checks = [check]
    if with_workflow:
        checks.append({'id': 'shape.native_workflow', 'operation': 'workflow.check',
                       'args': {'observe': False}, 'requirement_ids': ['R_TRIANGLE'],
                       'reads': ['entities.triangle'], 'assertions': [{'path': 'status', 'equals': 'accepted'}]})
    final = ({'id': 'consumer.native_workflow', 'operation': 'workflow.check',
              'args': {'observe': False}, 'requirement_ids': ['R_TRIANGLE'],
              'reads': ['entities.triangle'], 'assertions': [{'path': 'status', 'equals': 'accepted'}]}
             if with_workflow else {**copy.deepcopy(check), 'id': 'consumer.source'})
    return {'intent': requirements[0]['text'], 'source_goal_ref': 'user:original-request',
            'requirements': requirements, 'gates': [{'id': 'shape', 'requirement_ids': ['R_TRIANGLE'],
                'reads': ['entities.triangle'], 'effects': ['entities.triangle'], 'work': [
                    {'operation': 'mesh.create', 'args': {'id': 'triangle',
                        'vertices': [[0, 0, 0], [1, 0, 0], [0, 1, 0]], 'faces': [[0, 1, 2]]}},
                    {'operation': 'entity.update', 'args': {'id': 'triangle', 'patch': {'position': [1, 2, 3]}}}],
                'checks': checks}], 'final_checks': [final]}


def test_public_binding_is_immutable_and_source_replace_preserves_it(studio):
    plan = native_plan()
    created = studio.call('verification.create', plan)
    binding = studio.store.source['workflow']['goal']['verification_loop']
    assert binding == {'loop_id': created['loop_id'], 'contract_hash': created['contract_hash']}
    with pytest.raises(ValueError, match='already owns'):
        studio.call('verification.create', plan)
    for replacement in (None, {'loop_id': 'f' * 32, 'contract_hash': 'f' * 64}):
        with pytest.raises(ValueError, match='cannot be removed or rebound'):
            studio.call('workflow.configure', {'goal': {'verification_loop': replacement}})
    proposed = studio.store.snapshot()
    proposed.pop('workflow')
    studio.call('source.replace', {'source': proposed})
    assert studio.store.source['workflow']['goal']['verification_loop'] == binding
    invalid = studio.store.snapshot()
    invalid['workflow']['goal'].pop('verification_loop')
    with pytest.raises(ValueError, match='workflow commands'):
        studio.call('source.replace', {'source': invalid})


def test_loop_work_cannot_start_a_new_goal_to_remove_its_own_publication_guard(studio):
    plan = native_plan(with_workflow=False)
    plan['gates'][0]['work'].insert(0, {'operation': 'workflow.configure',
        'args': {'new_goal': True, 'goal': {'intent': 'Different goal with no retained verification obligations'}}})
    with pytest.raises(ValueError, match='configured before verification.create'):
        studio.call('verification.create', plan)
    assert not studio.store.source.get('workflow', {}).get('goal', {}).get('verification_loop')


@pytest.mark.parametrize('change', ['new_goal', 'new_criterion'])
def test_completed_evidence_is_bound_to_the_original_goal_and_criteria(studio, change):
    created = studio.call('verification.create', native_plan(with_workflow=False))
    assert created['source_goal_sealed']
    done = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 32})
    assert done['status'] == 'completed'
    if change == 'new_goal':
        studio.call('workflow.configure', {'new_goal': True, 'goal': {'intent': 'A separately requested new goal'}})
    else:
        studio.call('workflow.configure', {'criteria': [{'id': 'owner.additional', 'kind': 'custom', 'required': True}]})
    assert not acceptance(studio.store, done['loop_id'], done['contract_hash'])['passed']
    stale = studio.call('verification.status', {'loop_id': done['loop_id']})
    assert stale['status'] == 'needs_repair'
    assert any(row['kind'] == 'source_goal_changed' for row in stale['failures'].values())


def test_workflow_checks_are_provisional_inside_only_and_cannot_publish_mid_loop(studio, tmp_path):
    created = studio.call('verification.create', native_plan())
    current = studio.call('workflow.check', {'observe': False})
    assert current['status'] != 'accepted'
    partial = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 4})
    assert partial['status'] == 'incomplete', partial
    receipts = [json.loads(Path(row['path']).read_text()) for row in partial['receipt_index'].values()]
    internal = [row for row in receipts if row['operation'] == 'workflow.check']
    assert internal and internal[0]['result']['status'] == 'accepted'
    assert internal[0]['result']['provisional_for_loop'] == [created['loop_id']]
    assert studio.call('workflow.status')['status'] != 'accepted'
    target = tmp_path / 'published.glb'
    target.write_bytes(b'previous delivery')
    exported = studio.call('export.glb', {'path': str(target)})
    assert exported['status'] == 'candidate', exported
    assert target.read_bytes() == b'previous delivery'
    assert Path(exported['path']).read_bytes()[:4] == b'glTF'
    done = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 32})
    assert done['status'] == 'completed', done
    assert done['outputs']['shape']['result']['action'] == 'entity.update'
    report = studio.call('workflow.check', {'observe': False})
    assert report['status'] == 'accepted' and not report.get('provisional_for_loop')
    published = studio.call('workflow.publish', {'receipt_path': exported['receipt_path'], 'path': str(target)})
    assert published['status'] == 'completed', published
    assert target.read_bytes()[:4] == b'glTF'
    assert Path(exported['path']).is_file()
    assert studio.call('verification.status', {'loop_id': created['loop_id']})['status'] == 'completed'


def test_cli_and_mcp_use_the_same_owned_loop_and_budget_exit_code(studio):
    definitions = {row['name']: row['inputSchema'] for row in tool_definitions()}
    assert {'intent', 'requirements', 'gates', 'final_checks'} <= set(definitions['verification_create']['required'])
    assert {'loop_id', 'max_steps', 'resume'} <= set(definitions['verification_run']['properties'])
    assert {'failure_ids', 'cause_gate_ids', 'work_updates', 'changed_dependencies'} <= set(definitions['verification_repair']['properties'])
    assert {'loop_id', 'receipt_id', 'selector', 'offset', 'max_bytes'} <= set(definitions['verification_result']['properties'])
    assert {'loop_id', 'sequence', 'event_hash', 'selector', 'offset', 'max_bytes'} <= set(definitions['verification_read']['properties'])
    created = cli(studio, 'verification.create', native_plan(with_workflow=False))
    assert created.returncode == 0, created.stderr
    state = json.loads(created.stdout)
    partial = cli(studio, 'verification.run', {'loop_id': state['loop_id'], 'max_steps': 1})
    assert partial.returncode == 3, partial.stdout + partial.stderr
    assert json.loads(partial.stdout)['status'] == 'incomplete'
    messages = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {
                    'name': 'verification_run', 'arguments': {'loop_id': state['loop_id'], 'max_steps': 32}}}]
    output = io.StringIO()
    serve_mcp(studio, io.StringIO('\n'.join(json.dumps(item) for item in messages) + '\n'), output)
    response = json.loads(output.getvalue().splitlines()[-1])['result']
    assert not response['isError'], response
    done = json.loads(response['content'][0]['text'])
    assert done['status'] == 'completed', done
    observed = cli(studio, 'verification.status', {'loop_id': state['loop_id']})
    assert observed.returncode == 0 and json.loads(observed.stdout)['accepted']
    read = cli(studio, 'verification.read', {'loop_id': state['loop_id'], 'selector': 'contract.final_checks'})
    assert read.returncode == 0, read.stdout + read.stderr
    assert json.loads(read.stdout)['value'] == done['contract']['final_checks']
    receipt_id = done['gates']['shape']['accepted']['round_receipt_ids']['1'][0]
    exact_result = cli(studio, 'verification.result', {'loop_id': state['loop_id'], 'receipt_id': receipt_id,
                                                      'selector': '/entities/0/position'})
    assert exact_result.returncode == 0, exact_result.stdout + exact_result.stderr
    assert json.loads(exact_result.stdout)['value'] == [1, 2, 3]
    # An incomplete byte page is a successful query, not a failed production
    # result. The exact source can be read progressively through the public API.
    partial_read = cli(studio, 'verification.read', {'loop_id': state['loop_id'], 'selector': 'contract', 'max_bytes': 256})
    assert partial_read.returncode == 0, partial_read.stdout + partial_read.stderr
    assert json.loads(partial_read.stdout)['complete'] is False


def test_later_mesh_and_asset_mutations_invalidate_public_current_evidence(studio):
    created = studio.call('verification.create', native_plan(with_workflow=False))
    done = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 32})
    assert done['status'] == 'completed', done
    path = studio.store.resolve(studio.store.entity('triangle')['geometry']['path'])
    original = path.read_bytes()
    path.write_bytes(original + b'\nchanged external asset\n')
    assert not acceptance(studio.store, done['loop_id'], done['contract_hash'])['passed']
    stale = studio.call('verification.status', {'loop_id': done['loop_id']})
    assert stale['status'] == 'needs_repair'
    assert stale['current_gate'] == 'shape'
    path.write_bytes(original)
    studio.call('entity.update', {'id': 'triangle', 'patch': {'params': {
        'source_mesh': {'vertices': [[0, 0, 0], [2, 0, 0], [0, 1, 0]]}}}})
    assert studio.call('workflow.status')['status'] != 'accepted'
    assert not acceptance(studio.store, done['loop_id'], done['contract_hash'])['passed']


def test_recording_stop_inside_loop_does_not_wait_for_its_parent_run(studio):
    plan = native_plan(with_workflow=False)
    session = studio.call('recording.start', {'provider': 'service_timeline', 'fps': 2, 'width': 320, 'height': 240})
    plan['requirements'].append({'id': 'R_RECORDING', 'text': 'Retain the actual session capture',
                                 'source_ref': 'user:original-request#recording'})
    recording_check = {'id': 'capture.native_verify', 'operation': 'recording.verify',
                       'args': {'session_id': session['id'], 'required_provider': 'service_timeline'},
                       'reads': [], 'requirement_ids': ['R_RECORDING'],
                       'assertions': [{'path': 'passed', 'equals': True}]}
    plan['gates'].append({'id': 'capture', 'requirement_ids': ['R_RECORDING'], 'depends_on': ['shape'],
                          'reads': [], 'effects': [], 'work': [{'operation': 'recording.stop',
                            'args': {'session_id': session['id']}}], 'checks': [recording_check]})
    plan['final_checks'].append({**copy.deepcopy(recording_check), 'id': 'consumer.capture'})
    created = studio.call('verification.create', plan)
    done = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 32})
    assert done['status'] == 'completed', done
    recording = studio.call('recording.status', {'session_id': session['id']})
    assert recording['status'] == 'completed' and not recording['open_operations'], recording
    assert recording['media']['validation']['decoded_frames'] > 0
    events = [json.loads(line) for line in (Path(recording['manifest_path']).parent / 'events.jsonl').read_text().splitlines()]
    assert any(event['event'] == 'verification.run.begin' for event in events)
    assert not any(event['event'] == 'operation.begin' and event['payload']['name'] == 'verification.run' for event in events)


@pytest.mark.parametrize('missing_owner_part', [False, True], ids=['complete_owner_goal', 'missing_owner_part'])
def test_default_reference_final_goal_controls_publication_after_real_consumers(studio, missing_owner_part):
    """Controlled review input cannot erase a measured owner-part obligation.

    The actual tiny references, reconstruction, native frames and consumers
    exercise the default product route. Synthetic reviewer observations only
    open its review gate for this control test; they qualify no appearance.
    """
    import numpy as np
    from PIL import Image
    from imaginery.reconstruction import camera_model, rasterize_mesh

    vertices = np.array([[.45, 0, 0], [-.45, 0, 0], [0, .3, 0], [0, -.3, 0], [0, 0, .65], [0, 0, -.65]])
    faces = np.array([[0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4], [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5]])
    images = []
    for index, position in enumerate(([0, -3, 0], [3, 0, 0])):
        camera = camera_model({'width': 48, 'height': 48, 'position': position, 'target': [0, 0, 0],
                               'fx': 45, 'fy': 45, 'calibration': 'test', 'scale_status': 'metric_fixture'})
        mask = rasterize_mesh(vertices, faces, camera)['mask']
        rgba = np.zeros((48, 48, 4), np.uint8)
        rgba[mask] = [180, 80, 50, 255]
        path = studio.store.project_dir / ('owner-part-view-' + str(index) + '.png')
        Image.fromarray(rgba).save(path)
        images.append({'id': 'owner-part-view-' + str(index), 'path': str(path), 'camera': camera})
    missing_part = 'owner_required_part_that_does_not_exist'
    target = 'owner_part_fixture'
    requested_parts = [missing_part] if missing_owner_part else [target]
    task = studio.call('task.create', {'intent': 'Reconstruct this measured object and retain the requested owner part',
        'profile': 'reference', 'target_id': target,
        'goal': {'required_parts': requested_parts, 'observation_settings': {'width': 64, 'height': 64, 'spp': 2}},
        'images': images, 'args': {'provider': 'object', 'resolution': 32,
            'bounds': [[-.6, -.45, -.8], [.6, .45, .8]],
            'criteria': {'min_silhouette_iou': .8, 'max_boundary_p95_px': 4}}})
    initial_task = studio.call('task.run', {'task_id': task['id']})
    assert initial_task['status'] == 'needs_repair', initial_task
    loop_id = task['verification_loop']['loop_id']
    pending = studio.call('verification.status', {'loop_id': loop_id})
    assert pending['current_gate'] == 'visual_review', pending
    assert pending['gates']['reconstruct']['status'] == pending['gates']['observe']['status'] == 'accepted'
    original_contract_hash = pending['contract_hash']
    review = studio.call('production.review_request')
    assert len(review['views']) == 7 and not review['missing_view_ids']
    assert review['required_parts'] == requested_parts
    rows = [{'view_id': view['id'], 'check_id': check['id'], 'image_sha256': view['sha256'],
             'finding': 'observed_clear',
             'observation': 'Controlled synthetic reviewer input for the owner-goal gate test only; this text is not a visual-quality judgement.'}
            for view in review['views'] for check in review['checks']]
    for reviewer in ('controlled-gate-input-a', 'controlled-gate-input-b'):
        studio.call('production.record_review', {'request_id': review['request_id'],
            'reviewer': reviewer, 'observations': rows})
    assert studio.call('production.inspect_review')['blocker_count'] == 0
    repaired = studio.call('verification.repair', {'loop_id': loop_id,
        'failure_ids': pending['current_blockers'], 'cause_gate_ids': ['visual_review'],
        'changed_dependencies': [{'path': review['manifest_path']}],
        'rationale': 'Retain controlled test observations to exercise the independent final owner-goal check.'})
    assert repaired['status'] == 'ready'
    studio.call('task.retry', {'task_id': task['id'], 'step_id': 'verify'})
    resumed_task = studio.call('task.run', {'task_id': task['id']})
    state = studio.call('verification.status', {'loop_id': loop_id})
    assert state['contract_hash'] == original_contract_hash
    receipts = [json.loads(Path(row['path']).read_text()) for row in state['receipt_index'].values()]
    for check_id in ('model.consumer', 'portable.consumer'):
        actual = [row for row in receipts if row['check_id'] == check_id]
        assert len(actual) == 2 and all(row['status'] == 'passed' for row in actual)
        assert all(row['result']['blocker_count'] == 0 for row in actual)
    owner_checks = [row for row in receipts if row['check_id'] == 'final.owner_goal']
    if not missing_owner_part:
        assert resumed_task['status'] == 'completed', resumed_task
        assert state['status'] == 'completed' and state['accepted'], state
        assert len(owner_checks) == 2 and all(row['status'] == 'passed' for row in owner_checks)
        assert {row['round'] for row in owner_checks} == {1, 2}
        current = studio.call('workflow.status')
        assert current['status'] == 'accepted' and not current.get('provisional_for_loop'), current
        accepted = acceptance(studio.store, loop_id, state['contract_hash'])
        assert accepted['passed'], accepted
        witnessed = {row['sha256'] for row in accepted['verified_artifacts']}
        for identity, suffix in (('model', '.glb'), ('portable', '.imaginery.zip')):
            assert resumed_task['items']['publish_' + identity]['status'] == 'completed'
            published = studio.store.project_dir / 'exports' / (target + suffix)
            candidate = state['outputs'][identity]
            assert published.read_bytes() == Path(candidate['path']).read_bytes()
            assert file_sha256(published) == candidate['sha256'] and candidate['sha256'] in witnessed
        return
    assert resumed_task['status'] == 'needs_repair', resumed_task
    assert state['status'] == 'needs_repair' and state['current_gate'] == 'reconstruct', state
    assert not state['accepted']
    failure = state['failures'][state['current_blockers'][-1]]
    assert failure['gate_id'] == '__final__'
    assert failure['check_ids'] == ['final.owner_goal']
    assert failure['earliest_unresolved_gate'] == 'reconstruct'
    assert failure['trace']['all_gate_ids_reviewed'] == [row['id'] for row in state['contract']['gates']]
    final = owner_checks[-1]
    assert final['status'] == 'failed' and final['result']['status'] == 'needs_repair'
    part_criterion = next(row for row in final['result']['criteria'] if row['id'] == 'goal.parts')
    assert part_criterion['outcome'] == 'FAIL'
    assert missing_part in json.dumps(part_criterion['measurement'])
    assert all(resumed_task['items'][identity]['status'] == 'pending' for identity in ('publish_model', 'publish_portable'))
    assert not (studio.store.project_dir / 'exports' / (target + '.glb')).exists()
    assert not (studio.store.project_dir / 'exports' / (target + '.imaginery.zip')).exists()


def production_plan(*, final_file=True):
    plan = native_plan(with_workflow=False)
    plan['requirements'].append({'id': 'R_EXPORT',
                                 'text': 'Deliver the same GLB bytes decoded and compared by an independent consumer',
                                 'source_ref': 'user:original-request#consumer-delivery'})
    checker = {'id': 'candidate.independent_consumer', 'operation': 'production.inspect_export',
               'args': {'path': {'$result': 'export_candidate.path'},
                        'receipt_path': {'$result': 'export_candidate.receipt_path'}},
               'reads': ['entities', 'materials'], 'requirement_ids': ['R_EXPORT'],
               'assertions': [{'path': 'passed', 'equals': True}, {'path': 'blocker_count', 'equals': 0},
                              {'path': 'counts.triangle_count', 'equals': 1},
                              {'path': 'measurements.maximum_geometry_error_m', 'max': .000001, 'finite': True},
                              {'path': 'artifact.path', 'file': True}]}
    plan['gates'].append({'id': 'export_candidate', 'requirement_ids': ['R_EXPORT'],
                          'depends_on': ['shape'], 'consumes': ['shape'],
                          'reads': ['entities', 'materials'], 'effects': [],
                          'work': [{'operation': 'production.export_candidate', 'args': {'kind': 'glb'}}],
                          'checks': [checker]})
    final = {**copy.deepcopy(checker), 'id': 'consumer.final_glb'}
    if not final_file:
        final['assertions'] = [row for row in final['assertions'] if 'file' not in row]
    plan['final_checks'].append(final)
    return plan


def _different_valid_glb(source, target):
    """Preserve binary geometry, change actual JSON bytes, decode as real GLB."""
    data = source.read_bytes()
    length, tag = struct.unpack_from('<II', data, 12)
    assert tag == 0x4E4F534A
    document = json.loads(data[20:20 + length])
    document['asset']['generator'] = document['asset'].get('generator', '') + ' independently modified'
    payload = json.dumps(document, separators=(',', ':')).encode()
    payload += b' ' * ((-len(payload)) % 4)
    tail = data[20 + length:]
    target.write_bytes(struct.pack('<4sII', b'glTF', 2, 20 + len(payload) + len(tail)) +
                       struct.pack('<II', len(payload), tag) + payload + tail)
    from imaginery.assets import _read_gltf
    _read_gltf(target)


@pytest.mark.parametrize('final_file', [True, False])
def test_real_candidate_final_consumer_controls_same_bytes_publication(studio, tmp_path, final_file):
    plan = production_plan(final_file=final_file)
    studio.call('workflow.configure', {'goal': {'intent': plan['intent'], 'verify_exported_artifacts': True}})
    created = studio.call('verification.create', plan)
    done = studio.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 40})
    assert done['status'] == 'completed', done
    candidate = done['outputs']['export_candidate']
    path, receipt = Path(candidate['path']), Path(candidate['receipt_path'])
    assert candidate['delivery_state'] == 'candidate' and path.read_bytes()[:4] == b'glTF'
    original_bytes, receipt_hash = path.read_bytes(), file_sha256(receipt)
    current = acceptance(studio.store, done['loop_id'], done['contract_hash'])
    assert current['passed'], current
    assert bool(current['verified_artifacts']) is final_file
    target = tmp_path / 'delivered.glb'
    target.write_bytes(b'previous approved delivery')
    before_history = studio.call('verification.history', {'loop_id': done['loop_id']})['head_hash']
    published = studio.call('workflow.publish', {'receipt_path': str(receipt), 'path': str(target)})
    if not final_file:
        assert published['status'] == 'candidate'
        assert target.read_bytes() == b'previous approved delivery'
        assert any(row['measurement'].get('reason') == 'candidate_bytes_have_no_final_consumer_witness'
                   for row in published['acceptance']['criteria'])
        return
    assert published['status'] == 'completed', published
    assert target.read_bytes() == path.read_bytes() == original_bytes
    assert published['sha256'] == candidate['sha256'] == file_sha256(target)
    assert file_sha256(receipt) == receipt_hash
    assert studio.call('verification.history', {'loop_id': done['loop_id']})['head_hash'] == before_history
    assert studio.call('verification.status', {'loop_id': done['loop_id']})['status'] == 'completed'
    repeated = studio.call('workflow.publish', {'receipt_path': str(receipt), 'path': str(target)})
    assert repeated['status'] == 'completed' and repeated['sha256'] == candidate['sha256']
    # A different valid GLB cannot acquire this loop's final-consumer witness.
    different = tmp_path / 'different-valid.glb'
    _different_valid_glb(path, different)
    assert file_sha256(different) != candidate['sha256']
    rejected = studio.workflow.finalize(different, 'glb',
        observed_validation={'consumer': 'actual glTF decode', 'meshes': 1},
        input_basis=source_basis(studio.store.snapshot(), studio.store.project_dir), publish_to=target)
    assert rejected['status'] == 'candidate'
    assert target.read_bytes() == original_bytes
    assert any(row['measurement'].get('reason') == 'candidate_bytes_have_no_final_consumer_witness'
               for row in rejected['acceptance']['criteria'])

"""Runtime import ownership tests on actual small native geometry.

The frames and triangle qualify runtime integration, not appearance quality.
"""
import copy
import json
from pathlib import Path
import uuid
import zipfile

import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore, digest
from imaginery.verification_loop import VerificationLoop, acceptance, validate_contract
from imaginery.portable_import import adopt, derive_assessment
from test_verification_routes_v051 import production_plan


def plan_with_archive():
    plan = production_plan()
    plan['requirements'].append({'id': 'R_PORTABLE', 'text': 'Retain the editable source and local dependencies',
                                 'source_ref': 'user:original-request#editable'})
    check = {'id': 'portable.actual', 'operation': 'production.inspect_portable',
             'args': {'path': {'$result': 'portable.path'}, 'receipt_path': {'$result': 'portable.receipt_path'}},
             'reads': ['$source'], 'requirement_ids': ['R_PORTABLE'],
             'assertions': [{'path': 'blocker_count', 'equals': 0}, {'path': 'artifact.path', 'file': True}]}
    plan['gates'].append({'id': 'portable', 'requirement_ids': ['R_PORTABLE'], 'depends_on': ['export_candidate'],
                          'consumes': ['shape'], 'reads': ['$source'], 'effects': [],
                          'work': [{'operation': 'production.export_candidate', 'args': {'kind': 'project'}}],
                          'checks': [check]})
    plan['final_checks'].append({**copy.deepcopy(check), 'id': 'consumer.final_portable'})
    return plan


def make_original(root, ownership):
    service = StudioService(ProjectStore.create(root))
    plan = plan_with_archive()
    goal = {'intent': plan['intent'], 'verify_exported_artifacts': True,
            'observation_settings': {'width': 32, 'height': 32, 'spp': 1},
            'views': [{'id': 'front', 'camera': {'position': [1, -1, 4], 'target': [1, 2, 3], 'fov': 40}}]}
    if ownership == 'legacy':
        goal['required_operations'] = ['mesh.create', 'entity.update']
        service.call('workflow.configure', {'goal': goal})
    else:
        goal['required_operations'] = ['mesh.create'] if ownership == 'owner' else []
        steps = [{'id': 'author_' + str(index), **copy.deepcopy(spec)} for index, spec in enumerate(plan['gates'][0]['work'])]
        task = service.call('task.create', {'intent': plan['intent'], 'goal': goal, 'steps': steps})
        assert task['original_requirements'] == ['mesh.create', 'entity.update']
    created = service.call('verification.create', plan)
    done = service.call('verification.run', {'loop_id': created['loop_id'], 'max_steps': 64})
    assert done['status'] == 'completed', done
    assert acceptance(service.store, done['loop_id'], done['contract_hash'])['passed']
    return service, done


@pytest.mark.parametrize('ownership', ['inferred', 'owner', 'legacy'])
def test_editable_import_uses_fresh_runtime_without_overwriting_edits_and_keeps_owner_obligations(tmp_path, monkeypatch, ownership):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    original, completed = make_original(tmp_path / 'original', ownership)
    local = None
    try:
        zip_path = completed['outputs']['portable']['path']
        root = tmp_path / 'imported_elsewhere'
        with zipfile.ZipFile(zip_path) as archive:
            archived_source = json.loads(archive.read('project.json'))
            marker = archived_source['workflow']['goal']['portable_import']
            origin = json.loads(archive.read(marker['origin_path']))
            assert origin['workflow'] == original.store.source['workflow']
            assert origin['contract'] == completed['contract']
            assert origin['original_acceptance'] == 'NOT_TRANSFERRED'
            archive.extractall(root)
        local = StudioService(ProjectStore.open(root))
        binding = local.store.source['workflow']['goal']['verification_loop']
        assert binding != original.store.source['workflow']['goal']['verification_loop']
        assert local.store.source['workflow']['goal_id'] != original.store.source['workflow']['goal_id']
        assert local.portable_import['original_acceptance'] == 'NOT_TRANSFERRED'
        assert local.store.source['workflow']['criteria'] == original.store.source['workflow']['criteria']
        fresh = local.call('verification.status', {'loop_id': binding['loop_id']})
        assert fresh['status'] == 'ready' and not fresh['accepted']
        assert fresh['contract']['requirements'] == completed['contract']['requirements']
        assert fresh['contract']['final_checks'][:-1] == completed['contract']['final_checks']
        assert fresh['contract']['final_checks'][-1]['operation'] == 'workflow.check'
        assert fresh['contract']['final_checks'][-1]['requirement_ids'] == [row['id'] for row in completed['contract']['requirements']]
        for old, new in zip(completed['contract']['gates'], fresh['contract']['gates']):
            assert new['checks'] == old['checks']
        assert fresh['contract']['gates'][0]['work'][0]['operation'] == 'scene.read'
        local.call('entity.update', {'id': 'triangle', 'patch': {'scale': [1.25, 1, 1]}})
        local.call('material.update', {'id': 'default', 'patch': {'base_color': [.2, .5, .7], 'roughness': .35}})
        forbidden = tmp_path / 'before_assessment.glb'
        before = local.call('export.glb', {'path': str(forbidden)})
        assert before['status'] == 'candidate' and not forbidden.exists()
        observed = local.call('workflow.observe')
        frames, missing = local.workflow._frame_evidence(local.workflow.views())
        assert frames and not missing
        assert all(Path(item['image']).is_file() for item in frames)
        assessed = local.call('verification.run', {'loop_id': binding['loop_id'], 'max_steps': 64})
        assert assessed['status'] == ('completed' if ownership == 'inferred' else 'needs_repair'), assessed
        assert local.store.entity('triangle')['scale'] == [1.25, 1, 1]
        assert local.store.source['materials']['default']['base_color'] == [.2, .5, .7]
        assessment_work = [json.loads(Path(row['path']).read_text()) for row in assessed['receipt_index'].values() if row['phase'] == 'work']
        assert not any(row['operation'] in {'mesh.create', 'entity.update', 'reconstruction.from_images'} for row in assessment_work)
        checked = local.call('workflow.check', {'observe': False})
        published = tmp_path / 'derived.glb'
        candidate_attempt = assessed['gates']['export_candidate']['attempts'][-1]['result']
        result = local.call('workflow.publish', {'receipt_path': candidate_attempt['receipt_path'], 'path': str(published)})
        if ownership == 'inferred':
            assert checked['status'] == 'accepted', checked
            assert result['status'] == 'completed' and published.read_bytes()[:4] == b'glTF'
            assert local.store.source['workflow']['goal']['required_operations'] == ['scene.read']
            ordinary_path = tmp_path / 'ordinary-export.glb'
            ordinary = local.call('export.glb', {'path': str(ordinary_path)})
            assert ordinary['status'] == 'completed' and ordinary_path.read_bytes() == published.read_bytes()
        else:
            assert checked['status'] != 'accepted'
            assert result['status'] == 'candidate' and not published.exists()
            assert 'mesh.create' in local.store.source['workflow']['goal']['required_operations']
            assert local.portable_import['publication_blockers']
            failure = assessed['failures'][assessed['current_blockers'][-1]]
            assert failure['gate_id'] == '__final__' and failure['earliest_unresolved_gate'] == 'shape'
        # The source's delivery remains a separate current authority. Import
        # neither transfers its accepted verdict nor invalidates it by editing.
        assert acceptance(original.store, completed['loop_id'], completed['contract_hash'])['passed']
        (tmp_path / 'outcome.json').write_text(json.dumps({'ownership': ownership, 'import': local.portable_import,
            'derived_status': assessed['status'], 'workflow_status': checked['status'], 'publication_status': result['status'],
            'material_after_assessment': local.store.source['materials']['default'],
            'scale_after_assessment': local.store.entity('triangle')['scale'],
            'original_acceptance_current': True}, indent=2))
    finally:
        original.manager.close()
        if local is not None:local.manager.close()


@pytest.mark.parametrize('legacy', [False, True])
def test_operation_lineage_cannot_downgrade_owner_within_same_goal(tmp_path, legacy):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    goal = {'intent': 'Retain requested execution', 'required_operations': ['mesh.create']}
    if not legacy:
        goal.update(owner_required_operations=['mesh.create'], inferred_required_operations=[])
    try:
        service.call('workflow.configure', {'goal': goal})
        with pytest.raises(ValueError, match='cannot be reclassified'):
            service.call('workflow.configure', {'goal': {'owner_required_operations': [],
                                                        'inferred_required_operations': ['mesh.create']}})
    finally:service.manager.close()


@pytest.mark.parametrize('whole_goal', [False, True])
def test_directly_added_required_operation_retains_owner_authority_without_internal_fields(tmp_path, whole_goal):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        service.call('task.create', {'intent': 'Inspect then export current source',
            'steps': [{'id': 'inspect', 'operation': 'scene.read', 'args': {'scope': 'summary'}}]})
        update = copy.deepcopy(service.store.source['workflow']['goal']) if whole_goal else {}
        update['required_operations'] = ['scene.read', 'export.glb']
        service.call('workflow.configure', {'goal': update})
        goal = service.store.source['workflow']['goal']
        assert goal['owner_required_operations'] == ['export.glb']
        assert goal['inferred_required_operations'] == ['scene.read']
    finally:service.manager.close()


@pytest.mark.parametrize('whole_goal', [False, True])
def test_caller_cannot_add_required_operation_and_claim_it_was_inferred(tmp_path, whole_goal):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        service.call('task.create', {'intent': 'Retain the requested mesh operation',
            'steps': [{'id': 'inspect', 'operation': 'scene.read', 'args': {'scope': 'summary'}}]})
        before = service.store.snapshot()
        update = copy.deepcopy(before['workflow']['goal']) if whole_goal else {}
        update.update(required_operations=['scene.read', 'mesh.create'],
                      owner_required_operations=[], inferred_required_operations=['scene.read', 'mesh.create'])
        with pytest.raises(ValueError, match='owned internally'):
            service.call('workflow.configure', {'goal': update, 'trusted_operation_lineage': True})
        assert service.store.snapshot() == before
        service.call('workflow.configure', {'goal': {'required_operations': ['scene.read', 'mesh.create']}})
        goal = service.store.source['workflow']['goal']
        assert goal['owner_required_operations'] == ['mesh.create']
        assert goal['inferred_required_operations'] == ['scene.read']
    finally:service.manager.close()


@pytest.mark.parametrize('new_goal', [False, True])
def test_caller_cannot_seed_inferred_authority_in_a_new_goal(tmp_path, new_goal):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        before = service.store.snapshot()
        with pytest.raises(ValueError, match='owned internally'):
            service.call('workflow.configure', {'new_goal': new_goal, 'goal': {
                'intent': 'The owner explicitly requests a mesh operation',
                'required_operations': ['mesh.create'], 'owner_required_operations': [],
                'inferred_required_operations': ['mesh.create']}})
        assert service.store.snapshot() == before
    finally:service.manager.close()


def test_failed_task_configuration_does_not_leave_internal_lineage_authority(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        before = service.store.snapshot()
        with pytest.raises(ValueError):
            service.call('task.create', {'intent': 'Inspect current source',
                'steps': [{'id': 'inspect', 'operation': 'scene.read', 'args': {'scope': 'summary'}}],
                'criteria': [{'id': 'source.structure', 'kind': 'structure', 'required': False}]})
        assert service.store.snapshot() == before
        with pytest.raises(ValueError, match='owned internally'):
            service.call('workflow.configure', {'goal': {'intent': 'Inspect current source',
                'required_operations': ['scene.read'], 'owner_required_operations': [],
                'inferred_required_operations': ['scene.read']}})
        assert service.store.snapshot() == before
    finally:service.manager.close()


def test_path_mapping_only_moves_owned_inputs_and_never_assertions_or_operations(tmp_path):
    original = validate_contract(plan_with_archive())
    old = '/original/data/retained.bin'
    original['gates'][0]['checks'][0]['args']['path'] = old
    original['gates'][0]['checks'][0]['assertions'].append({'path': 'origin_label', 'equals': old})
    origin = {'contract': original, 'source_root': '/original', 'workflow': {'goal': {}},
              'relocation': {'path_map': {old: 'assets/retained.bin'}}}
    derived, _ = derive_assessment(origin, tmp_path)
    old_check, new_check = original['gates'][0]['checks'][0], derived['gates'][0]['checks'][0]
    assert old_check['assertions'] == new_check['assertions']
    assert old_check['operation'] == new_check['operation']
    assert new_check['args']['path'] == str(tmp_path / 'assets/retained.bin')
    assert derived['requirements'] == original['requirements']
    for mapping in ({old: '../outside.bin'}, {'scene.read': 'assets/retained.bin'}):
        bad = copy.deepcopy(origin)
        bad['relocation']['path_map'] = mapping
        with pytest.raises(ValueError, match='contained relative'):
            derive_assessment(bad, tmp_path)


@pytest.mark.parametrize('partial_folder', [False, True])
def test_import_recovers_its_reserved_goal_and_loop_after_interrupted_initialization(tmp_path, monkeypatch, partial_folder):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    original, completed = make_original(tmp_path / 'original', 'inferred')
    local = None
    interrupted_service = []
    root = tmp_path / 'relocated'
    with zipfile.ZipFile(completed['outputs']['portable']['path']) as archive:
        archive.extractall(root)
    real_create = VerificationLoop.create
    def interrupted_create(self, request, *, _owned_loop_id=None):
        interrupted_service.append(self.service)
        if partial_folder:
            folder = self._folder(_owned_loop_id)
            folder.mkdir()
            (folder / 'events').mkdir()
            (folder / 'receipts').mkdir()
            (folder / 'contract.json').write_text(json.dumps(request))
        raise KeyboardInterrupt('Host loss after the fresh goal reserved its guarded loop')
    try:
        monkeypatch.setattr(VerificationLoop, 'create', interrupted_create)
        with pytest.raises(KeyboardInterrupt):
            StudioService(ProjectStore.open(root))
        reserved = ProjectStore.open(root).source['workflow']
        binding = copy.deepcopy(reserved['goal']['verification_loop'])
        assert reserved['goal']['portable_import']['state'] == 'derived'
        assert not acceptance(ProjectStore.open(root), binding['loop_id'], binding['contract_hash'])['passed']
        monkeypatch.setattr(VerificationLoop, 'create', real_create)
        local = StudioService(ProjectStore.open(root))
        assert local.store.source['workflow']['goal_id'] == reserved['goal_id']
        assert local.store.source['workflow']['goal']['verification_loop'] == binding
        done = local.call('verification.run', {'loop_id': binding['loop_id'], 'max_steps': 64})
        assert done['status'] == 'completed'
        assert len(done['gates']['shape']['attempts']) == 1
    finally:
        monkeypatch.setattr(VerificationLoop, 'create', real_create)
        original.manager.close()
        if local is not None:local.manager.close()
        for service in interrupted_service:service.manager.close()


def test_reserved_creation_refuses_a_checkpoint_when_old_event_history_has_disappeared(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path / 'project'))
    try:
        contract = validate_contract(plan_with_archive())
        identity = uuid.uuid4().hex
        service.call('workflow.configure', {'new_goal': True, 'goal': {'intent': contract['intent'],
            'verification_loop': {'loop_id': identity, 'contract_hash': digest(contract)}}})
        controller = VerificationLoop(service)
        folder = controller._folder(identity)
        folder.mkdir()
        (folder / 'events').mkdir()
        (folder / 'receipts').mkdir()
        (folder / 'state.json').write_text(json.dumps({'sequence': 23, 'status': 'completed'}))
        with pytest.raises(ValueError, match='existing or conflicting execution evidence'):
            controller.create(contract, _owned_loop_id=identity)
        assert not list((folder / 'events').glob('*'))
    finally:service.manager.close()

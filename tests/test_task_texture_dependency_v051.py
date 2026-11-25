from PIL import Image
import pytest

from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project


@pytest.mark.parametrize('as_object', [False, True], ids=['path-string', 'path-object'])
@pytest.mark.parametrize('read_scope', [None, 'materials.default.textures', '/materials/default/textures/base_color'],
                         ids=['whole-source', 'texture-map', 'texture-channel'])
def test_task_resume_reruns_only_texture_dependent_step(tmp_path, monkeypatch, as_object, read_scope):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    project = tmp_path / 'project'
    project.mkdir()
    image_path = project / 'color.png'
    Image.new('RGB', (2, 2), (255, 0, 0)).save(image_path)
    before_sha = file_sha256(image_path)

    source = empty_project('Texture dependency replay')
    texture = {'path': image_path.name} if as_object else image_path.name
    source['materials']['default']['textures'] = {'base_color': texture}
    service = StudioService(ProjectStore.create(project, source=source))
    try:
        service.call('entity.add', {'id': 'box', 'kind': 'box', 'position': [0, 0, .5]})
        texture_step = {'id': 'validate', 'operation': 'scene.validate'}
        if read_scope is not None:
            texture_step['reads'] = [read_scope]
        task = service.call('task.create', {
            'intent': 'Validate current scene after texture changes',
            'steps': [texture_step, {'id': 'camera', 'operation': 'scene.read',
                                   'args': {'scope': 'camera'}, 'reads': ['camera']}],
        })
        request = {'task_id': task['id'], 'workers': 1}
        initially = service.call('task.run', request)
        assert initially['status'] == 'completed'
        first_attempts = initially['items']['validate']['attempts']
        assert len(first_attempts) == 1
        image_key = str(image_path.resolve())

        Image.new('RGB', (2, 2), (0, 0, 255)).save(image_path)
        after_sha = file_sha256(image_path)
        assert after_sha != before_sha
        resumed = service.call('task.run', {**request, 'resume': True})
        attempts = resumed['items']['validate']['attempts']
        assert resumed['status'] == 'completed'
        assert resumed['acceptance']['status'] == 'accepted'
        assert resumed['invalidated_steps'] == ['validate']
        assert len(attempts) == 2 and attempts[0] == first_attempts[0]
        assert first_attempts[0]['input_basis']['files'][image_key] == before_sha
        assert attempts[1]['input_basis']['files'][image_key] == after_sha
        assert resumed['items']['camera']['attempts'] == initially['items']['camera']['attempts']
        assert resumed['results']['camera'] == initially['results']['camera']

        replay = service.call('task.run', {**request, 'resume': True})
        assert replay['status'] == 'completed'
        assert replay['items']['validate']['attempts'] == attempts
    finally:
        service.manager.close()


@pytest.mark.parametrize('as_object', [False, True], ids=['path-string', 'path-object'])
def test_task_resume_recovers_after_missing_texture_is_restored(tmp_path, monkeypatch, as_object):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    project = tmp_path / 'project'
    project.mkdir()
    image_path = project / 'color.png'
    Image.new('RGB', (2, 2), (255, 0, 0)).save(image_path)
    source = empty_project('Missing texture recovery')
    texture = {'path': image_path.name} if as_object else image_path.name
    source['materials']['default']['textures'] = {'base_color': texture}
    service = StudioService(ProjectStore.create(project, source=source))
    try:
        service.call('entity.add', {'id': 'box', 'kind': 'box', 'position': [0, 0, .5]})
        task = service.call('task.create', {
            'intent': 'Validate and resume after a texture is restored',
            'steps': [{'id': 'validate', 'operation': 'scene.validate'},
                      {'id': 'camera', 'operation': 'scene.read', 'args': {'scope': 'camera'}, 'reads': ['camera']}],
        })
        request = {'task_id': task['id'], 'workers': 1, 'resume': True}
        original = service.call('task.run', request)
        assert original['status'] == 'completed'

        image_path.unlink()
        blocked = service.call('task.run', request)
        assert blocked['status'] == 'needs_repair'
        assert service.call('task.status', {'task_id': task['id']})['status'] == 'needs_repair'
        assert blocked['items']['validate']['status'] == 'failed'
        attempts = blocked['items']['validate']['attempts']
        assert len(attempts) == 2 and attempts[0] == original['items']['validate']['attempts'][0]
        assert attempts[1]['phase'] == 'input_basis'
        assert str(image_path.resolve()) in attempts[1]['error']
        assert 'validate' not in blocked['results']
        assert blocked['items']['camera']['attempts'] == original['items']['camera']['attempts']

        Image.new('RGB', (2, 2), (0, 0, 255)).save(image_path)
        recovered = service.call('task.run', request)
        assert recovered['status'] == 'completed'
        assert recovered['acceptance']['status'] == 'accepted'
        assert recovered['items']['camera']['attempts'] == original['items']['camera']['attempts']
        actual = recovered['items']['validate']['attempts']
        assert len(actual) == 3 and actual[:2] == attempts
        assert actual[2]['input_basis']['files'][str(image_path.resolve())] == file_sha256(image_path)
    finally:
        service.manager.close()

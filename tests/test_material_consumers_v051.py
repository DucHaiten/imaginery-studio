"""Public material edits report the entities whose active surfaces consume them."""
import copy

import pytest

from imaginery.actor_surface import validate_binding
from imaginery.meshes import write_ply
from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project
from test_actor_surface_v051 import paint, ribbon_scene


def _change(service, command, material_id, patch):
    arguments = {'id': material_id, 'expected_revision': service.store.source['revision']}
    if command == 'material.add':
        material = copy.deepcopy(service.store.source['materials'][material_id])
        material.update(patch)
        arguments['material'] = material
    else:
        arguments['patch'] = patch
    return service.call(command, arguments)


@pytest.mark.parametrize('command', ['material.update', 'material.add'])
def test_part_only_material_edit_reports_actor_without_rewriting_paint_or_rest(tmp_path, command):
    source = ribbon_scene(tmp_path, multipart=True)
    source['materials']['lid-skin'] = dict(copy.deepcopy(source['materials']['cloth']), id='lid-skin')
    source['entities'][0]['geometry']['parts'][1]['material'] = 'lid-skin'
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                                   'body_plan': 'chain', 'joint_count': 2})
        paint(service)
        before = service.store.snapshot()
        binding = validate_binding(before, tmp_path, 'ribbon')['binding']
        events = []
        service.store.subscribe(events.append)

        event = _change(service, command, 'lid-skin', {'base_color': [.43, .21, .12]})

        assert event['changed_ids'] == ['ribbon']
        assert events[-1]['changed_ids'] == ['ribbon']
        assert event['effects']['changed_domains'] == ['material']
        assert set(event['effects']['invalidated_domains']) == {'material', 'observation', 'render', 'export'}
        after = service.store.snapshot()
        assert after['revision'] == before['revision'] + 1
        assert after['entities'] == before['entities']
        assert after['entities'][0]['params']['surface_paint']['parts'][0]['strokes']
        assert after['actors'] == before['actors']
        assert after['materials']['cloth'] == before['materials']['cloth']
        assert after['materials']['lid-skin']['base_color'] == [.43, .21, .12]
        assert validate_binding(after, tmp_path, 'ribbon')['binding'] == binding
        assert ProjectStore.open(tmp_path).snapshot() == after
    finally:
        service.manager.close()


def _entity(identity, material, geometry):
    return {'id': identity, 'kind': 'mesh', 'material': material, 'params': {},
            'position': [0, 0, 0], 'rotation': [0, 0, 0], 'scale': [1, 1, 1],
            'geometry': geometry}


@pytest.mark.parametrize('command', ['material.update', 'material.add'])
def test_consumer_order_dedup_inheritance_and_active_representation(tmp_path, command):
    write_ply(tmp_path / 'triangle.ply', [[0, 0, 0], [1, 0, 0], [0, 0, 1]],
              [[0, 1, 2]], [[0, -1, 0]] * 3, [[0, 0], [1, 0], [0, 1]])
    part = lambda material: {'path': 'triangle.ply', 'material': material}
    source = empty_project()
    source['materials']['lid-skin'] = dict(copy.deepcopy(source['materials']['default']), id='lid-skin')
    source['entities'] = [
        _entity('indirect-first', 'default', {'parts': [part('lid-skin'), part('lid-skin')]}),
        _entity('direct-second', 'lid-skin', {'path': 'triangle.ply'}),
        _entity('inherited-third', 'lid-skin', {'parts': [{'path': 'triangle.ply'}]}),
        _entity('fully-overridden', 'lid-skin', {'parts': [part('default')]}),
        _entity('inactive-parts', 'default', {'path': 'triangle.ply', 'parts': [part('lid-skin')], 'render_parts': False}),
        _entity('primary-last', 'lid-skin', {'path': 'triangle.ply', 'parts': [part('default')], 'render_parts': False}),
    ]
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        event = _change(service, command, 'lid-skin', {'roughness': .31})
        assert event['changed_ids'] == ['indirect-first', 'direct-second', 'inherited-third', 'primary-last']
        assert service.store.snapshot()['entities'] == source['entities']
    finally:
        service.manager.close()


def test_material_update_rejects_identity_change_without_source_commit(tmp_path):
    service = StudioService(ProjectStore.create(tmp_path))
    try:
        before = service.store.snapshot()
        with pytest.raises(ValueError, match='Stable material ID cannot be changed'):
            service.call('material.update', {'id': 'default',
                'patch': {'id': 'renamed', 'roughness': .1}, 'expected_revision': before['revision']})
        assert service.store.snapshot() == before
        assert ProjectStore.open(tmp_path).snapshot() == before
        event = service.call('material.update', {'id': 'default',
            'patch': {'id': 'default', 'roughness': .1}, 'expected_revision': before['revision']})
        assert event['revision'] == before['revision'] + 1
        assert service.store.source['materials']['default']['id'] == 'default'
    finally:
        service.manager.close()


def test_implicit_default_material_is_an_active_consumer(tmp_path):
    source = empty_project()
    entity = _entity('default-box', 'default', {})
    entity['kind'] = 'box'
    entity.pop('material')
    source['entities'] = [entity]
    service = StudioService(ProjectStore.create(tmp_path, source=source))
    try:
        event = _change(service, 'material.update', 'default', {'roughness': .2})
        assert event['changed_ids'] == ['default-box']
        assert 'material' not in service.store.snapshot()['entities'][0]
    finally:
        service.manager.close()

"""Parent geometry admission keeps declared children and material proof explicit."""
import copy
import importlib.util
from pathlib import Path

import pytest
from pygltflib import GLTF2, Node

from test_actor_material_coordinate_export_v051 import seamed
from test_appearance_hair_v051 import attachment_consumer, bound


TOOL = Path(__file__).resolve().parents[1] / 'tools/consume_material_coordinates_v051.py'
SPEC = importlib.util.spec_from_file_location('attachment_parent_consumer', TOOL)
consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(consumer)


def samples(bound):
    return [{'time_seconds': time, 'snapshot': snapshot}
            for time, snapshot in zip(bound['times'], bound['samples'])]


def parent_report(bound, path=None, source=None):
    return consumer.compare_glb(source or bound['source'], samples(bound), bound['root'],
        path or bound['path'], scope='parent_geometry_with_attachments')


def test_default_single_actor_geometry_and_material_scope_is_preserved(seamed):
    observed = [{'time_seconds': time, 'snapshot': snapshot}
                for time, snapshot in zip(seamed['times'], seamed['snapshots'])]
    report = consumer.compare_glb(seamed['source'], observed, seamed['root'], seamed['files']['animated'])
    assert report['passed'], report
    assert report['consumer_scope'] == 'complete_single_actor'
    assert report['checks']['decoded_compiled_materials'] and report['materials']['passed']


def test_parent_scope_requires_explicit_admission_and_separate_consumers(bound):
    legacy = consumer.compare_glb(bound['source'], samples(bound), bound['root'], bound['path'])
    assert not legacy['passed']
    assert 'one native skin' in legacy['failures'][0]['reason']
    report = parent_report(bound)
    assert report['passed'], report
    assert report['checks']['declared_attachment_ownership']
    assert report['attachment_ownership'][0]['entity_id'] == 'source-cards'
    assert report['child_geometry_checked'] is False and report['material_pixels_checked'] is False
    assert report['materials']['status'] == 'requires_separate_consumer'
    assert len(report['required_companion_consumers']) == 2
    child = attachment_consumer.compare_attachments(bound['source'], samples(bound), bound['root'], bound['path'])
    material = attachment_consumer.compare_card_materials(bound['source'], bound['samples'][0], bound['root'], bound['path'])
    assert child['passed'], child
    assert material['passed'], material


def test_parent_skin_is_selected_by_actual_node_ownership(bound, tmp_path):
    gltf = GLTF2().load(str(bound['path']))
    assert len(gltf.skins) == 2
    gltf.skins.reverse()
    for node in gltf.nodes:
        if node.skin is not None:
            node.skin = 1 - node.skin
    path = tmp_path / 'reordered-skins.glb'; gltf.save_binary(str(path))
    report = parent_report(bound, path)
    assert report['passed'], report
    assert report['attachment_ownership'][0]['skin_index'] == 0


@pytest.mark.parametrize('change', ['unused_skin', 'extra_skinned_node', 'extra_empty_node'])
def test_parent_scope_rejects_undeclared_skin_or_node(bound, tmp_path, change):
    gltf = GLTF2().load(str(bound['path']))
    if change == 'unused_skin':
        gltf.skins.append(copy.deepcopy(gltf.skins[-1]))
    else:
        if change == 'extra_skinned_node':
            child = next(node for node in gltf.nodes if (node.extras or {}).get('imaginery_entity_id') == 'source-cards')
            node = copy.deepcopy(child); node.extras = {'imaginery_entity_id': 'undeclared-child'}
            node.children = []
        else:
            node = Node(name='undeclared-empty-node')
        gltf.scenes[0].nodes.append(len(gltf.nodes)); gltf.nodes.append(node)
    path = tmp_path / (change + '.glb'); gltf.save_binary(str(path))
    report = parent_report(bound, path)
    assert not report['passed'] and report['failures'], report
    assert any(word in report['failures'][0]['reason'] for word in ('undeclared', 'shares', 'unknown'))


def test_parent_scope_rejects_changed_pinned_attachment_identity(bound):
    source = copy.deepcopy(bound['source'])
    source['actor_attachments']['source-cards']['sha256'] = '0' * 64
    report = parent_report(bound, source=source)
    assert not report['passed'] and 'Pinned source bytes changed' in report['failures'][0]['reason']


@pytest.mark.parametrize('change', ['foreign_id', 'foreign_name', 'duplicate_part'])
def test_material_alias_adapter_rejects_unowned_or_duplicate_part(bound, change):
    snapshot = copy.deepcopy(bound['samples'][0])
    child = next(entity for entity in snapshot['entities'] if entity['id'] == 'source-cards')
    part = child['geometry']['parts'][0]
    if change == 'foreign_id':
        part['id'] = 'unrelated/cards'
    elif change == 'foreign_name':
        part['name'] = 'unrelated'
    else:
        child['geometry']['parts'].append(copy.deepcopy(part))
    before = copy.deepcopy(snapshot)
    with pytest.raises(ValueError, match='alias'):
        attachment_consumer.compare_card_materials(bound['source'], snapshot, bound['root'], bound['path'])
    assert snapshot == before

"""Exact attachment schema/profile admission preserves companion ownership."""
import copy
import json

import pytest
from pygltflib import GLTF2

from imaginery.appearance_hair import _binding_identity
from imaginery.oral_region import _json_reference
from test_attachment_parent_consumer_v051 import consumer
from test_surface_weight_attachment_v051 import bound


def report(bound, source=None, path=None):
    samples = [{'time_seconds': t, 'snapshot': s}
               for t, s in zip(bound['times'], bound['samples'])]
    return consumer.compare_glb(bound['source'] if source is None else source,
        samples, bound['root'], bound['path'] if path is None else path,
        scope='parent_geometry_with_attachments')


def test_exact_surface_pair_is_admitted_with_companions_still_required(bound):
    result = report(bound)
    assert result['passed'], result
    assert result['checks']['declared_attachment_ownership']
    assert result['child_geometry_checked'] is False
    assert result['material_pixels_checked'] is False
    assert len(result['required_companion_consumers']) == 2


@pytest.mark.parametrize('field,value', [
    ('schema', 'imaginery.actor-vertex-attachment.v1'), ('profile', 'vertex_lbs')])
def test_crossed_schema_profile_pairs_remain_rejected(bound, tmp_path, field, value):
    source = copy.deepcopy(bound['source']); document = copy.deepcopy(bound['document'])
    document[field] = value; document['identity'] = _binding_identity(document)
    folder = bound['root'] / 'companion-bad-pair' / tmp_path.name
    folder.mkdir(parents=True)
    path = folder / 'binding.json'; path.write_text(json.dumps(document) + '\n')
    source['actor_attachments'][document['attachment_id']] = _json_reference(path, bound['root'])
    result = report(bound, source=source)
    assert not result['passed']
    assert 'unique parent or child ownership' in result['failures'][0]['reason'], result


def test_surface_admission_keeps_primitive_entity_ownership(bound, tmp_path):
    gltf = GLTF2().load(str(bound['path']))
    child = next(n for n in gltf.nodes if (n.extras or {}).get('imaginery_entity_id') == 'source-cards')
    gltf.meshes[child.mesh].primitives[0].extras['source_entity_id'] = 'foreign-owner'
    path = tmp_path / 'foreign-primitive.glb'; gltf.save_binary(str(path))
    result = report(bound, path=path)
    assert not result['passed']
    assert 'primitive ownership' in result['failures'][0]['reason'], result

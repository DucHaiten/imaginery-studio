"""Portable regional history keeps semantic ownership and exact byte checks."""
import copy
import json

import pytest

from imaginery.oral_region import _checked_reference, _identity, _json_reference, _reference
from imaginery.provenance import file_sha256, freeze_source
from imaginery.store import digest


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True) + '\n', encoding='utf-8')


@pytest.fixture
def retained_actor(tmp_path):
    mesh = tmp_path / 'mesh.bin'
    mesh.write_bytes(b'exact original source geometry')
    domain = tmp_path / 'domain.json'
    write_json(domain, {'schema': 'test-source-domain', 'uv': [[0., 0.], [1., .5]],
                        'mesh': _reference(mesh, tmp_path)})
    previous = tmp_path / 'previous-actor.json'
    write_json(previous, {'pose': {'jaw': 7.}, 'surface_domain': _reference(domain, tmp_path)})
    reference = _json_reference(previous, tmp_path)
    reference['bytes'] = previous.stat().st_size
    binding = {'schema': 'test-regional-owner', 'rebind': {'previous_actor': reference}}
    binding['id'] = _identity(binding)
    frozen = freeze_source({'binding': binding}, tmp_path, tmp_path / 'retained')
    return tmp_path, binding, frozen['source']['binding']


def test_nested_json_relocation_keeps_binding_identity_and_changes_byte_hashes(retained_actor):
    root, original, relocated = retained_actor
    before = original['rebind']['previous_actor']; after = relocated['rebind']['previous_actor']
    assert before['sha256'] != after['sha256']
    assert before['bytes'] != after['bytes']
    assert before['content_identity'] == after['content_identity']
    assert _identity(original) == _identity(relocated) == original['id']
    prior = json.loads(_checked_reference(before, root).read_text())
    current = json.loads(_checked_reference(after, root).read_text())
    assert prior['surface_domain']['sha256'] != current['surface_domain']['sha256']
    assert prior['pose'] == current['pose']
    # Capturing a retained graph again is also path independent.
    repeated = freeze_source({'binding': relocated}, root, root / 'retained-again')['source']['binding']
    assert _identity(repeated) == original['id']
    _checked_reference(repeated['rebind']['previous_actor'], root)


def test_refreshed_outer_bytes_cannot_rewrite_original_actor_semantics(retained_actor):
    root, _, binding = retained_actor
    reference = binding['rebind']['previous_actor']; path = root / reference['path']
    actor = json.loads(path.read_text()); actor['pose']['jaw'] = 13.
    write_json(path, actor)
    with pytest.raises(ValueError, match='absent, altered'):
        _checked_reference(reference, root)
    reference['sha256'] = file_sha256(path)
    reference['bytes'] = path.stat().st_size
    assert _identity(binding) == binding['id']
    with pytest.raises(ValueError, match='semantic identity changed'):
        _checked_reference(reference, root)


def test_refreshed_nested_json_bytes_cannot_change_source_domain(retained_actor):
    root, _, binding = retained_actor
    reference = binding['rebind']['previous_actor']; path = root / reference['path']
    actor = json.loads(path.read_text()); domain_ref = actor['surface_domain']
    domain_path = root / domain_ref['path']; domain = json.loads(domain_path.read_text())
    domain['uv'][0][0] = .25; write_json(domain_path, domain)
    with pytest.raises(ValueError, match='absent, altered'):
        _checked_reference(reference, root)
    domain_ref['sha256'] = file_sha256(domain_path); write_json(path, actor)
    reference['sha256'] = file_sha256(path)
    with pytest.raises(ValueError, match='semantic identity changed'):
        _checked_reference(reference, root)


def test_binary_dependency_hash_and_project_boundary_still_apply(retained_actor, tmp_path):
    root, _, binding = retained_actor
    reference = binding['rebind']['previous_actor']; path = root / reference['path']
    actor = json.loads(path.read_text()); domain_ref = actor['surface_domain']
    domain_path = root / domain_ref['path']; domain = json.loads(domain_path.read_text())
    mesh_ref = domain['mesh']; mesh = root / mesh_ref['path']; mesh.write_bytes(b'changed mesh')
    with pytest.raises(ValueError, match='absent, altered'):
        _checked_reference(reference, root)
    mesh_ref['sha256'] = file_sha256(mesh); write_json(domain_path, domain)
    domain_ref['sha256'] = file_sha256(domain_path); write_json(path, actor)
    reference['sha256'] = file_sha256(path)
    with pytest.raises(ValueError, match='semantic identity changed'):
        _checked_reference(reference, root)
    outside = tmp_path.parent / (tmp_path.name + '-outside.json')
    write_json(outside, {'pose': 0})
    try:
        with pytest.raises(ValueError, match='outside the retained project'):
            _json_reference(outside, root)
    finally:
        outside.unlink()


def test_unmarked_legacy_reference_identity_stays_byte_based(tmp_path):
    path = tmp_path / 'previous-skin.json'; write_json(path, {'weights': [0., 1.]})
    reference = _reference(path, tmp_path)
    binding = {'schema': 'legacy-owner', 'rebind': {'previous_skin': reference}}
    expected = copy.deepcopy(binding); expected['rebind']['previous_skin'].pop('path')
    assert _identity(binding) == digest(expected)
    _checked_reference(reference, tmp_path)
    reference['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='absent, altered'):
        _checked_reference(reference, tmp_path)

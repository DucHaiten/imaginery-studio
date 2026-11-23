"""Exact dependency invalidation and lifetime of scoped JSON normalization."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from imaginery import oral_region as oral
from imaginery.operation_reads import current_validation_reads, validation_read_scope


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, sort_keys=True))
    return {'path': path.name, 'sha256': sha(path)}


def graph(root):
    root.mkdir(exist_ok=True)
    binary = root/'payload.bin'; binary.write_bytes(b'first')
    leaf = write(root/'leaf.json', {'bytes': {'path': binary.name, 'sha256': sha(binary)},
                                  'values': list(range(100)), 'tag': 'old'})
    middle = write(root/'middle.json', {'branch': leaf, 'value': 4})
    write(root/'root.json', {'left': middle, 'right': middle, 'label': 'old'})
    return root/'root.json'


def digest_counter(monkeypatch):
    original = oral.digest
    calls = []
    def count(value):
        calls.append(value)
        return original(value)
    monkeypatch.setattr(oral, 'digest', count)
    return calls


def test_same_graph_reuses_only_normalization_and_returns_independent_identity(tmp_path, monkeypatch):
    path = graph(tmp_path)
    expected = oral._json_content_identity(path, tmp_path)
    reference = {'path': path.name, 'sha256': sha(path), 'content_identity': expected}
    calls = digest_counter(monkeypatch)
    original = oral._checked_byte_reference
    checked = []
    def track(reference, root):
        checked.append(reference['path'])
        return original(reference, root)
    monkeypatch.setattr(oral, '_checked_byte_reference', track)
    with validation_read_scope():
        assert oral._checked_reference(reference, tmp_path) == path
        first_count = len(calls); first_reads = len(checked)
        assert first_count == 3
        for _ in range(3):
            assert oral._checked_reference(reference, tmp_path) == path
        assert len(calls) == first_count
        assert len(checked) >= first_reads + 3*4  # root plus complete graph
        result = oral._json_content_identity(path, tmp_path)
        result['sha256'] = 'altered returned dictionary'
        assert oral._json_content_identity(path, tmp_path) == expected
    assert current_validation_reads() is None
    oral._json_content_identity(path, tmp_path)
    assert len(calls) == first_count*2


@pytest.mark.parametrize('changed_name', ['payload.bin', 'leaf.json', 'middle.json'])
def test_transitive_changed_bytes_fail_even_at_same_size_and_mtime(tmp_path, changed_name):
    path = graph(tmp_path)
    reference = oral._json_reference(path, tmp_path)
    with validation_read_scope():
        oral._checked_reference(reference, tmp_path)
        changed = tmp_path/changed_name
        before = changed.stat()
        payload = changed.read_bytes()
        altered = (payload.replace(b'first', b'other') if changed.suffix == '.bin' else
                   payload.replace(b'old', b'new') if changed_name == 'leaf.json' else
                   payload.replace(b'"value": 4', b'"value": 5'))
        assert altered != payload and len(altered) == len(payload)
        changed.write_bytes(altered)
        os.utime(changed, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert changed.stat().st_size == before.st_size
        assert changed.stat().st_mtime_ns == before.st_mtime_ns
        with pytest.raises(ValueError, match='dependency is absent, altered'):
            oral._checked_reference(reference, tmp_path)


def test_changed_root_recomputes_its_new_graph_and_stale_pin_still_fails(tmp_path):
    path = graph(tmp_path)
    original = path.read_bytes()
    reference = oral._json_reference(path, tmp_path)
    with validation_read_scope():
        old = oral._json_content_identity(path, tmp_path)
        path.write_bytes(original.replace(b'"label": "old"', b'"label": "new"'))
        changed = oral._json_content_identity(path, tmp_path)
        assert changed != old
        assert changed == oral._json_content_identity(path, tmp_path, active=set(), cache={})
        with pytest.raises(ValueError, match='dependency is absent, altered'):
            oral._checked_reference(reference, tmp_path)


def test_changed_root_does_not_validate_dependencies_removed_from_its_graph(tmp_path):
    path = graph(tmp_path)
    with validation_read_scope():
        oral._json_content_identity(path, tmp_path)
        write(path, {'standalone': 'replacement'})
        (tmp_path/'payload.bin').unlink()
        result = oral._json_content_identity(path, tmp_path)
        assert result == oral._json_content_identity(path, tmp_path, active=set(), cache={})


def test_project_roots_do_not_share_an_admission(tmp_path, monkeypatch):
    a, b = tmp_path/'a', tmp_path/'b'
    pa, pb = graph(a), graph(b)
    calls = digest_counter(monkeypatch)
    with validation_read_scope():
        first = oral._json_content_identity(pa, a)
        assert len(calls) == 3
        assert oral._json_content_identity(pb, b) == first
        assert len(calls) == 6
        assert len(current_validation_reads()) == 2
        (b/'payload.bin').write_bytes(b'other')
        assert oral._json_content_identity(pa, a) == first
        with pytest.raises(ValueError, match='dependency is absent, altered'):
            oral._json_content_identity(pb, b)


def test_nested_scopes_and_exceptions_restore_the_exact_enclosing_store(tmp_path, monkeypatch):
    path = graph(tmp_path); calls = digest_counter(monkeypatch)
    assert current_validation_reads() is None
    with validation_read_scope():
        outer = current_validation_reads()
        expected = oral._json_content_identity(path, tmp_path)
        with pytest.raises(RuntimeError, match='inner failed'):
            with validation_read_scope():
                assert current_validation_reads() is not outer
                assert oral._json_content_identity(path, tmp_path) == expected
                assert len(calls) == 6
                raise RuntimeError('inner failed')
        assert current_validation_reads() is outer
        assert oral._json_content_identity(path, tmp_path) == expected
        assert len(calls) == 6
    assert current_validation_reads() is None


def test_failed_read_never_creates_a_successful_entry(tmp_path):
    path = graph(tmp_path); binary = tmp_path/'payload.bin'
    with validation_read_scope():
        binary.write_bytes(b'other')
        with pytest.raises(ValueError, match='dependency is absent, altered'):
            oral._json_content_identity(path, tmp_path)
        assert current_validation_reads() == {}
        binary.write_bytes(b'first')
        assert oral._json_content_identity(path, tmp_path)
        assert len(current_validation_reads()) == 1


def test_cached_graph_rejects_symlink_escape_even_with_identical_child_bytes(tmp_path):
    project = tmp_path/'project'; project.mkdir()
    child = project/'inside.json'; write(child, {'value': 12})
    alias = project/'alias.json'; alias.symlink_to(child.name)
    path = project/'root.json'; write(path, {'child': {'path': alias.name, 'sha256': sha(child)}})
    outside = tmp_path/'outside.json'; outside.write_bytes(child.read_bytes())
    with validation_read_scope():
        oral._json_content_identity(path, project)
        alias.unlink(); alias.symlink_to(outside)
        with pytest.raises(ValueError, match='outside the retained project'):
            oral._json_content_identity(path, project)


def test_changed_in_project_alias_retraverses_the_actual_graph(tmp_path, monkeypatch):
    child = tmp_path/'child.json'; write(child, {'value': 12})
    duplicate = tmp_path/'duplicate.json'; duplicate.write_bytes(child.read_bytes())
    alias = tmp_path/'alias.json'; alias.symlink_to(child.name)
    path = tmp_path/'root.json'; write(path, {'child': {'path': alias.name, 'sha256': sha(child)}})
    calls = digest_counter(monkeypatch)
    with validation_read_scope():
        expected = oral._json_content_identity(path, tmp_path)
        assert len(calls) == 2
        alias.unlink(); alias.symlink_to(duplicate.name)
        assert oral._json_content_identity(path, tmp_path) == expected
        assert len(calls) == 4


def test_explicit_active_cycle_check_cannot_be_bypassed_by_a_scoped_entry(tmp_path):
    path = graph(tmp_path)
    with validation_read_scope():
        oral._json_content_identity(path, tmp_path)
        with pytest.raises(ValueError, match='cannot contain a cycle'):
            oral._json_content_identity(path, tmp_path, active={path.resolve()}, cache={})


def test_public_compiler_call_always_owns_and_clears_a_distinct_scope(monkeypatch):
    from imaginery import snapshot
    scopes = []
    def compile(source, project_dir, time=None, progress=None):
        current = current_validation_reads()
        assert current is not None
        scopes.append(current)
        if source.get('fail'):
            raise RuntimeError('compiler failure')
        return source
    monkeypatch.setattr(snapshot, '_prepare_snapshot', compile)
    with validation_read_scope():
        outer = current_validation_reads()
        assert snapshot.prepare_snapshot({'ok': 1}, '.') == {'ok': 1}
        assert current_validation_reads() is outer
        with pytest.raises(RuntimeError, match='compiler failure'):
            snapshot.prepare_snapshot({'fail': True}, '.')
        assert current_validation_reads() is outer
        assert scopes[0] is not scopes[1] and all(scope is not outer for scope in scopes)
    assert current_validation_reads() is None

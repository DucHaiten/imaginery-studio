"""Operation-local rest reconstruction preserves live ownership and every read."""
import copy
import os
from pathlib import Path
import shutil

import numpy as np
import pytest

from imaginery import actor_surface as surface
from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts, write_ply
from imaginery.operation_reads import (capture_validation_reads, current_validation_reads,
    validation_read_scope, validation_reads_current)
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore
from imaginery.surface_domain import subset_surface_domain
from test_actor_surface_v051 import ribbon_scene


@pytest.fixture
def retained(tmp_path):
    root = tmp_path / 'project'
    source = ribbon_scene(root, multipart=True)
    part = active_geometry_parts(source['entities'][0])[0]
    prior_mesh = {'path': part['path'], 'sha256': part['artifact_sha256'], 'immutable': True}
    prior_domain = copy.deepcopy(part['surface_domain'])
    arrays = _read(part, root)
    output = root / 'subset.ply'
    write_ply(output, arrays['vertices'], arrays['faces'][:-1], arrays['normals'], arrays['uv'])
    current_mesh = {'path': output.name, 'sha256': file_sha256(output), 'immutable': True}
    domain = subset_surface_domain(root, prior_domain, prior_mesh, current_mesh,
        entity_id='ribbon', part_id='fabric', face_sources=list(range(len(arrays['faces']) - 1)),
        removed_faces=[len(arrays['faces']) - 1])
    part.update(path=output.name, artifact_sha256=current_mesh['sha256'], surface_domain=domain)
    service = StudioService(ProjectStore.create(root, source=source))
    try:
        service.call('actor.rig', {'entity_id': 'ribbon', 'actor_id': 'ribbon-actor',
                                  'body_plan': 'chain', 'joint_count': 4})
        yield service.store.snapshot(), root, {
            'mesh': output, 'domain': root / domain['path'],
            'ancestor_domain': root / prior_domain['path'], 'ancestor_mesh': root / prior_mesh['path']}
    finally:
        service.manager.close()


def spy(monkeypatch):
    original = surface._capture_full
    calls = []
    def measured(*args, **kwargs):
        calls.append((args[0], args[1], args[2]))
        return original(*args, **kwargs)
    monkeypatch.setattr(surface, '_capture_full', measured)
    return calls


def test_successful_capture_reuses_reconstruction_but_rereads_complete_ancestry(retained, monkeypatch):
    source, root, dependencies = retained
    calls = spy(monkeypatch)
    read_bytes = Path.read_bytes
    reads = []
    def observed(path):
        reads.append(path.resolve())
        return read_bytes(path)
    monkeypatch.setattr(Path, 'read_bytes', observed)
    with validation_read_scope():
        first = surface.validate_binding(source, root, 'ribbon')
        reads.clear()
        second = surface.validate_binding(source, root, 'ribbon')
        assert len(calls) == 1
        assert set(dependencies.values()) <= set(reads)
        assert first['binding'] == second['binding']
        for key in ('vertices', 'faces', 'normals', 'uv'):
            assert first['rest_arrays'][key].tobytes() == second['rest_arrays'][key].tobytes()
    surface.validate_binding(source, root, 'ribbon')
    assert len(calls) == 2


def test_returned_arrays_and_bindings_cannot_corrupt_a_later_consumer(retained):
    source, root, _ = retained
    with validation_read_scope():
        first = surface.validate_binding(source, root, 'ribbon')
        expected = copy.deepcopy(first)
        first['rest_arrays']['vertices'][0, 0] += .2
        first['material_uv'][0, 0] += .3
        first['binding']['parts'][0]['vertex_count'] = 1
        second = surface.validate_binding(source, root, 'ribbon')
        for key in ('vertices', 'faces', 'normals', 'uv'):
            assert np.array_equal(second['rest_arrays'][key], expected['rest_arrays'][key])
        assert np.array_equal(second['material_uv'], expected['material_uv'])
        assert second['binding'] == expected['binding']
        second['rest_arrays']['faces'][0, 0] = 2
        third = surface.validate_binding(source, root, 'ribbon')
        assert np.array_equal(third['rest_arrays']['faces'], expected['rest_arrays']['faces'])


def test_equal_copied_source_receives_its_own_actor_and_entity(retained, monkeypatch):
    source, root, _ = retained
    other = copy.deepcopy(source)
    calls = spy(monkeypatch)
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        result = surface.validate_binding(other, root, 'ribbon')
        assert len(calls) == 1
        assert result['actor'] is other['actors']['ribbon-actor']
        assert result['entity'] is other['entities'][0]


@pytest.mark.parametrize('mutation', [
    'schema', 'vertices', 'normals', 'uv', 'rig', 'skin', 'part_ranges',
    'material_assignment', 'material_removed', 'second_actor', 'second_entity',
    'imported_clip', 'mesh_generator', 'retained_binding',
])
def test_changed_in_memory_inputs_cannot_reuse_an_old_reconstruction(retained, mutation):
    source, root, _ = retained
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        actor = source['actors']['ribbon-actor']
        part = active_geometry_parts(source['entities'][0])[0]
        if mutation == 'schema':
            actor['schema'] = 'other'
        elif mutation in {'vertices', 'normals', 'uv'}:
            actor['rest_mesh'][mutation][0][0] += .1
        elif mutation == 'rig':
            actor['rig']['identity'] = 'changed'
        elif mutation == 'skin':
            actor['skin']['weights'][0][0] += .2
        elif mutation == 'part_ranges':
            actor['rest_mesh']['parts'][0]['face_start'] = 1
        elif mutation == 'material_assignment':
            part['material'] = 'default'
        elif mutation == 'material_removed':
            source['materials'].pop('cloth')
        elif mutation == 'second_actor':
            source['actors']['second-owner'] = copy.deepcopy(actor)
        elif mutation == 'second_entity':
            source['entities'].append(copy.deepcopy(source['entities'][0]))
        elif mutation == 'imported_clip':
            source['timeline']['clips'] = [{'enabled': True, 'entity_ids': ['ribbon']}]
        elif mutation == 'mesh_generator':
            source['entities'][0]['params']['source_mesh'] = {'changed': True}
        else:
            actor['surface_binding']['identity'] = 'changed'
        with pytest.raises(ValueError):
            surface.validate_binding(source, root, 'ribbon')


@pytest.mark.parametrize('dependency', ['mesh', 'domain', 'ancestor_domain', 'ancestor_mesh'])
def test_changed_bytes_fail_with_unchanged_file_size_and_timestamp(retained, dependency):
    source, root, dependencies = retained
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        path = dependencies[dependency]
        before = path.stat()
        payload = bytearray(path.read_bytes()); payload[-1] ^= 1
        path.write_bytes(payload)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with pytest.raises(ValueError):
            surface.validate_binding(source, root, 'ribbon')


def test_identical_projects_remain_separate_and_return_the_current_owner(retained, monkeypatch):
    source, root, dependencies = retained
    other = root.parent / 'other-project'
    shutil.copytree(root, other)
    copied = copy.deepcopy(source)
    calls = spy(monkeypatch)
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        result = surface.validate_binding(copied, other, 'ribbon')
        assert len(calls) == 2 and result['actor'] is copied['actors']['ribbon-actor']
        path = other / dependencies['ancestor_mesh'].relative_to(root)
        path.write_bytes(path.read_bytes() + b'changed')
        with pytest.raises(ValueError):
            surface.validate_binding(copied, other, 'ribbon')
        surface.validate_binding(source, root, 'ribbon')


def test_symlink_escape_rejects_identical_bytes_after_successful_capture(retained):
    source, root, dependencies = retained
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        path = dependencies['mesh']
        outside = root.parent / 'outside.ply'
        outside.write_bytes(path.read_bytes())
        path.unlink(); path.symlink_to(outside)
        with pytest.raises(ValueError):
            surface.validate_binding(source, root, 'ribbon')


def test_same_byte_in_project_alias_change_reconstructs_the_new_path(retained, monkeypatch):
    source, root, dependencies = retained
    target = dependencies['mesh']
    duplicate = root / 'duplicate.ply'; duplicate.write_bytes(target.read_bytes())
    alias = root / 'alias.ply'; alias.symlink_to(target)
    active_geometry_parts(source['entities'][0])[0]['path'] = alias.name
    calls = spy(monkeypatch)
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        alias.unlink(); alias.symlink_to(duplicate)
        result = surface.validate_binding(source, root, 'ribbon')
        assert len(calls) == 2
        assert result['binding']['parts'][0]['source_mesh']['path'] == duplicate.name


def test_failed_capture_stores_no_partial_success_and_nested_failure_restores_scope(retained):
    source, root, _ = retained
    original = copy.deepcopy(source)
    with validation_read_scope():
        outer = current_validation_reads()
        surface.validate_binding(source, root, 'ribbon')
        with pytest.raises(ValueError):
            with validation_read_scope():
                inner = current_validation_reads()
                source['actors']['ribbon-actor']['rest_mesh']['vertices'][0][0] += .1
                try:
                    surface.validate_binding(source, root, 'ribbon')
                finally:
                    assert inner == {}
        assert current_validation_reads() is outer
        surface.validate_binding(original, root, 'ribbon')
    assert current_validation_reads() is None


def test_enclosing_read_capture_inherits_dependencies_of_an_inner_cache_hit(retained):
    source, root, dependencies = retained
    with validation_read_scope():
        surface.validate_binding(source, root, 'ribbon')
        with capture_validation_reads() as reads:
            surface.validate_binding(source, root, 'ribbon')
        assert reads and validation_reads_current(reads)
        path = dependencies['ancestor_mesh']
        path.write_bytes(path.read_bytes() + b'changed')
        assert not validation_reads_current(reads)


@pytest.mark.parametrize('warm', [False, True])
@pytest.mark.parametrize('mutation', ['invalid_schema', 'equal_actor_replacement'])
def test_source_change_during_dependency_reads_is_observed(retained, monkeypatch, warm, mutation):
    source, root, _ = retained
    with validation_read_scope():
        if warm:
            surface.validate_binding(source, root, 'ribbon')
        original = Path.read_bytes
        changed = False
        def editing_read(path):
            nonlocal changed
            if not changed:
                changed = True
                if mutation == 'invalid_schema':
                    source['actors']['ribbon-actor']['schema'] = 'changed-during-read'
                else:
                    source['actors']['ribbon-actor'] = copy.deepcopy(source['actors']['ribbon-actor'])
            return original(path)
        monkeypatch.setattr(Path, 'read_bytes', editing_read)
        if mutation == 'invalid_schema':
            with pytest.raises(ValueError, match='schema|inputs changed'):
                surface.validate_binding(source, root, 'ribbon')
        else:
            result = surface.validate_binding(source, root, 'ribbon')
            assert result['actor'] is source['actors']['ribbon-actor']

"""Public source transaction, reopening and portable correction ownership."""
import copy

import numpy as np
import pytest

from imaginery.actor_normal_correction import read
from imaginery.provenance import freeze_source
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json
from test_face_normal_v051 import composed_scene


def test_public_normal_bake_persists_and_reopens_without_editing_actor_source(tmp_path):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        service.call('source.replace', {'source': source})
        before = service.store.snapshot()
        result = service.call('actor.bake_normal_correction', {
            'actor_id': 'ribbon-actor', 'part_ids': ['fabric'],
            'max_angle_error_degrees': .5, 'max_samples': 128,
            'expected_revision': before['revision']})
        assert result['status'] == 'baked'
        assert result['revision'] == before['revision'] + 1
        after = service.store.snapshot()
        original = copy.deepcopy(after['actors']['ribbon-actor'])
        correction = original.pop('normal_correction')
        assert original == before['actors']['ribbon-actor']
        for name in ('entities', 'materials', 'face_performances', 'timeline'):
            assert after[name] == before[name]
        service.call('project.save')
    finally:
        service.manager.close()
    reopened = ProjectStore.open(tmp_path).snapshot()
    binding, arrays = read(reopened['actors']['ribbon-actor'], tmp_path)
    assert binding == correction
    assert len(arrays['times']) == binding['sample_count']
    prepare_snapshot(reopened, tmp_path, time=.373)


def test_stale_public_bake_does_not_publish_source_or_create_correction(tmp_path):
    service, source, _, _ = composed_scene(tmp_path, policy='target_linear')
    try:
        service.call('source.replace', {'source': source})
        before = service.store.snapshot()
        with pytest.raises(Exception, match='stale|revision'):
            service.call('actor.bake_normal_correction', {
                'actor_id': 'ribbon-actor', 'part_ids': ['fabric'],
                'expected_revision': before['revision'] - 1})
        assert service.store.snapshot() == before
        assert 'normal_correction' not in service.store.snapshot()['actors']['ribbon-actor']
    finally:
        service.manager.close()


def test_public_normal_track_retains_identity_through_source_relocation(tmp_path):
    original_root, portable_root = tmp_path / 'original', tmp_path / 'portable'
    service, source, _, _ = composed_scene(original_root, policy='target_linear')
    try:
        service.call('source.replace', {'source': source})
        service.call('actor.bake_normal_correction', {
            'actor_id': 'ribbon-actor', 'part_ids': ['fabric'],
            'max_angle_error_degrees': .5, 'max_samples': 128})
        source = service.store.snapshot()
        old_binding, old_arrays = read(source['actors']['ribbon-actor'], original_root)
        portable = freeze_source(source, original_root, portable_root / 'input')
        atomic_json(portable_root / 'project.json', portable['source'])
        opened = ProjectStore.open(portable_root).snapshot()
        new_binding, new_arrays = read(opened['actors']['ribbon-actor'], portable_root)
        assert old_binding['identity'] == new_binding['identity']
        for name in ('times', 'deltas', 'owned'):
            assert np.array_equal(old_arrays[name], new_arrays[name])
        a = prepare_snapshot(source, original_root, time=.373)
        b = prepare_snapshot(opened, portable_root, time=.373)
        assert a['actors']['ribbon-actor']['normal_correction']['identity'] == b['actors']['ribbon-actor']['normal_correction']['identity']
    finally:
        service.manager.close()

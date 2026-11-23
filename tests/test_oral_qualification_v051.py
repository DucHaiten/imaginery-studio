"""Regress the actual future qualifier paths without rerendering frozen D."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from test_oral_ownership_consumer_v051 import observed, consumer
from test_oral_media_consumer_v051 import actual

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('future_oral_qualifier', ROOT / 'tools/qualify_oral_region_v051.py')
qualifier = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(qualifier)


def test_actual_qualifier_keeps_position_and_canonical_normal_masks_separate(observed, monkeypatch):
    source = observed['source']; monkeypatch.setattr(qualifier, 'ACTOR', next(iter(source['actors'])))
    expected = consumer.compare_ownership(source, observed['samples'], observed['root'])
    assert expected['passed']
    assert any(row['changed_old_position_mask_normal_vertices'] for row in expected['samples'])
    measured = [qualifier.measure_oral(source, observed['root'], sample['time_seconds']) for sample in observed['samples']]
    assert all(row['protected_position_max_m'] == row['protected_normal_component_max'] == 0 for row in measured)
    assert all(row['protected_position_vertices'] == expected['ownership']['position_protected_source_vertices'] for row in measured)
    assert all(row['protected_normal_vertices'] == expected['ownership']['normal_protected_source_vertices'] for row in measured)
    json.dumps(measured, allow_nan=False)
    correct = qualifier.OWNERSHIP.protected_masks
    def old_position_only_normal_mask(*args):
        masks = correct(*args)
        return {'position': masks['position'], 'normal': masks['position']}
    monkeypatch.setattr(qualifier.OWNERSHIP, 'protected_masks', old_position_only_normal_mask)
    old = [qualifier.measure_oral(source, observed['root'], sample['time_seconds']) for sample in observed['samples']]
    assert any(row['protected_normal_component_max'] > 0 for row in old)
    assert all(row['protected_position_max_m'] == 0 for row in old)


def test_actual_qualifier_mux_uses_existing_native_ffmpeg(actual):
    root, video, wav, _, _ = actual
    report = qualifier.mux_audio(video, wav, root / 'qualifier-review.mp4', .5)
    assert report['passed']
    assert all(report['checks'].values())
    assert report['decoded_pcm_correspondence']['peak_delay_samples'] == 0
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize('difference, accepted', [(0., True), (.004, False)])
def test_actual_exr_raw_frame_predicates_serialize_as_builtin_bool(tmp_path, difference, accepted):
    import mitsuba as mi
    first, second = tmp_path / 'first.exr', tmp_path / 'second.exr'
    pixels = np.full((4, 4, 3), .25, dtype=np.float32)
    mi.Bitmap(pixels).write(str(first)); mi.Bitmap(pixels + difference).write(str(second))
    metrics, passed = qualifier.raw_frame_comparison(first, second)
    assert type(passed) is bool
    assert passed is accepted
    payload = {'checks': {'raw_frame': passed}, 'raw_comparisons': metrics}
    assert json.loads(json.dumps(payload, allow_nan=False)) == payload

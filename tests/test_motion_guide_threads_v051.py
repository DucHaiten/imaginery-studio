"""The real native guide query must respect the same explicit CPU budget."""
import copy
import os

import drjit as dr
import pytest

from imaginery import renderer as R
from imaginery.motion_guides import capture_guides
from imaginery.store import empty_project


@pytest.mark.parametrize('requested,source_threads,ceiling,expected', [
    (1, 3, None, 1), (2, 3, None, 2), (None, 2, None, 2), (3, 2, '1', 1),
])
def test_actual_guide_pool_tracks_request_and_existing_ceiling(tmp_path, monkeypatch,
                                                             requested, source_threads, ceiling, expected):
    if ceiling is None:
        monkeypatch.delenv('IMAGINERY_RENDER_THREADS', raising=False)
    else:
        monkeypatch.setenv('IMAGINERY_RENDER_THREADS', ceiling)
    source = empty_project('Guide thread ownership')
    source['camera'].update(position=[0, 0, 4], target=[0, 0, 0], up=[0, 1, 0], fov=60)
    source['render'].update(backend='mitsuba', device='cpu', threads=source_threads)
    source['entities'] = [{'id': 'plane', 'kind': 'rectangle', 'material': 'default',
                           'params': {'size': [20, 20]}}]
    original = copy.deepcopy(source)
    settings = {} if requested is None else {'threads': requested}
    result = capture_guides(source, source, tmp_path, 32, 24, settings)
    meta = result['_meta']
    assert meta['native_threads'] == dr.thread_count() == expected
    actual_request = source_threads if requested is None else requested
    assert meta['thread_configuration']['requested'] == actual_request
    assert meta['thread_configuration']['request_source'] == ('source' if requested is None else 'settings')
    assert meta['thread_configuration']['request_honored'] == (actual_request == expected)
    assert result['geometry_valid'].all() and result['motion_valid'].all()
    assert source == original
    assert R._RENDER_THREAD_CONFIGURATION.get() is None
    assert os.environ.get('IMAGINERY_RENDER_THREADS') == ceiling

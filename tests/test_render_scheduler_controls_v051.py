"""Public native observations retain scheduler enforcement without transport echo."""
import json
from pathlib import Path

import pytest

from imaginery.renderer import _settings, UnsupportedFeature
from test_authoring_session_v051 import authoring_service, manual, observe


def test_native_observation_accepts_enforced_memory_reservation(authoring_service):
    service = authoring_service
    budget = 1500000000
    service.call('render.set', {'patch': {'memory_budget_bytes': budget, 'threads': 2}})
    state = manual(service)
    result = observe(service, state)
    assert result['status'] == 'needs_review'
    path = service.store.project_dir / 'renders' / result['job_id']
    job = json.loads((path / 'job.json').read_text())
    frame = json.loads((path / 'frame.json').read_text())
    assert job['status'] == 'completed'
    assert job['resource_admission']['resources']['ram_bytes'] == budget
    assert job['resource_admission']['resources']['cpu'] == 2
    assert 0 < job['peak_worker_rss_bytes'] <= budget
    assert 'memory_budget_bytes' not in frame['settings']
    assert 'threads' not in frame['settings']
    assert Path(result['image_path']).is_file()


@pytest.mark.parametrize('unsupported', ['resource_timeout_seconds', 'unimplemented_transport'])
def test_unimplemented_controls_still_fail_closed(unsupported):
    with pytest.raises(UnsupportedFeature, match='Unsupported render settings'):
        _settings({'render': {unsupported: 30}})

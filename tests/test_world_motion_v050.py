import json
from types import SimpleNamespace

import numpy as np
import pytest

from imaginery.store import ProjectStore, empty_project
from imaginery.enginehost import EngineHost
from imaginery.actors import dispatch_actor
from imaginery.world_motion import accepted_root_path


def test_native_collision_limits_gait_root_and_retry_does_not_repeat_steps(tmp_path):
    store = ProjectStore(tmp_path, empty_project('accepted body')); store.save(); service = SimpleNamespace(store=store)
    dispatch_actor(service, 'actor.rig', {'actor_id': 'walker', 'body_plan': 'humanoid'})
    host = EngineHost(store)
    state = host.create({'gravity': [0, 0, 0], 'bodies': [
        {'id': 'root', 'kind': 'sphere', 'params': {'radius': .2}, 'mass_kg': 1., 'position': [0, 0, 1]},
        {'id': 'wall', 'kind': 'box', 'params': {'size': [.1, 4, 3]}, 'position': [.6, 0, 1.5]},
        {'id': 'floor', 'kind': 'box', 'params': {'size': [10, 10, .2]}, 'position': [0, 0, -.1]}]})
    wid = state['world_id']
    args = {'actor_id': 'walker', 'world_id': wid, 'root_entity_id': 'root', 'support_entity_id': 'floor',
        'commands': [{'seconds': .6, 'linear_velocity': [1.5, 0, 0]}], 'sample_seconds': .05, 'run_id': 'blocked_walk', 'tolerance_m': .01}
    try:
        result = dispatch_actor(service, 'actor.gait_from_world', args)
        receipt = result['native_root_receipt']; achieved = receipt['path'][-1]['translation'][0]
        assert .25 < achieved < .41 and achieved < .6 * 1.5 / 2
        assert any(row['contacts'] for row in receipt['contacts'])
        assert result['root_path_kind'] == 'verified_native_dynamic_proxy_readback'
        assert result['status'] == 'generated'
        assert result['state']['distance_m'] < .45
        assert max(t['error_m'] for c in result['contact_checks'] for t in c['targets']) <= .01
        before = host.dispatch('world.state', {'world_id': wid})
        again = dispatch_actor(service, 'actor.gait_from_world', args)
        after = host.dispatch('world.state', {'world_id': wid})
        assert before['state_hash'] == after['state_hash'] and again['native_root_receipt']['reused']
        assert again['frames'] == result['frames']
        # Recovery may encounter already accepted events after a process died
        # before the completion receipt was flushed. It verifies and reuses them.
        path = receipt['receipt_path']; cached = json.loads(open(path).read()); cached['complete'] = False
        with open(path, 'w') as handle: json.dump(cached, handle)
        recovered = accepted_root_path(host, wid, 'root', commands=args['commands'], support_entity_id='floor',
            run_id='blocked_walk', sample_seconds=.05)
        assert recovered['path'] == receipt['path']
        assert host.dispatch('world.state', {'world_id': wid})['state_hash'] == before['state_hash']
    finally:
        host.dispatch('world.close', {'world_id': wid})


def test_read_only_motion_consumes_only_verified_strict_native_clock(tmp_path):
    store = ProjectStore(tmp_path, empty_project('journal')); store.save(); host = EngineHost(store)
    world = host.create({'gravity': [0, 0, 0], 'bodies': [{'id': 'body', 'kind': 'sphere', 'params': {'radius': .1}, 'mass_kg': 1}]})
    wid = world['world_id']
    try:
        host.dispatch('world.action', {'world_id': wid, 'entity_id': 'body', 'action': 'velocity', 'linear': [1, 0, 0], 'event_id': 'start'})
        host.dispatch('world.step', {'world_id': wid, 'seconds': .1, 'event_id': 'step_one'})
        host.dispatch('world.step', {'world_id': wid, 'seconds': .17, 'event_id': 'step_two'})
        before = host.dispatch('world.state', {'world_id': wid})
        observed = accepted_root_path(host, wid, 'body', event_ids=['start', 'step_one', 'step_two'])
        assert [p['time'] for p in observed['path']] == pytest.approx([0, .1, .27])
        assert host.dispatch('world.state', {'world_id': wid})['state_hash'] == before['state_hash']
        distance = np.array(observed['path'][2]['translation']) - observed['path'][1]['translation']
        assert np.allclose(observed['path'][2]['achieved_velocity_mps'], distance / .17)
        with pytest.raises(ValueError, match='increasing'):
            accepted_root_path(host, wid, 'body', event_ids=['step_two', 'step_one'])
    finally:
        host.dispatch('world.close', {'world_id': wid})

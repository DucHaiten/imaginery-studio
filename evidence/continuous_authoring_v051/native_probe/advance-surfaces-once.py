"""Reopen and advance the reviewed edited fit once; never enter contacts."""
import hashlib
import json
from pathlib import Path

from imaginery.service import StudioService
from imaginery.store import ProjectStore

work = Path(__file__).resolve().parent
edit = json.loads((work / 'mouth-edit-receipt.json').read_text())
service = StudioService(ProjectStore.open(work / 'project'))
try:
    state = service.call('authoring.read', {'session_id': edit['session_id']})
    assert state['checkpoint_id'] == 'b4e6006bb1dc4ed1bb2693b41a717942'
    assert state['stage'] == 'fit' and state['can_advance']
    assert state['review']['decision'] == 'advance' and state['review']['consumed_by'] is None
    assert state['review']['observation_ids'] == ['e06ee424d7d648699d61cb0a436fad06']
    current = service.call('authoring.read', {'session_id': state['session_id'], 'geometry': {
        'entity_id': 'demo_portrait', 'part_id': 'anatomy', 'offset': 0, 'limit': 1}})
    actual = current['geometry']
    assert actual['sha256'] == edit['after_sha256']
    assert hashlib.sha256((work / 'project' / actual['path']).read_bytes()).hexdigest() == edit['after_sha256']
    (work / 'surfaces-reopened-edited-checkpoint.json').write_text(json.dumps(current, indent=2) + '\n')
    print('Reopened public mesh matches edited PLY; advancing once to surfaces', flush=True)
    result = service.call('authoring.advance', {'session_id': state['session_id'],
        'base_revision': state['base_revision'], 'expected_checkpoint': state['checkpoint_id'],
        'action_id': 'fresh-r2-reviewed-surfaces-once'})
    for name in ('surfaces-advance.json', 'latest-state.json'):
        (work / name).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result.get(key) for key in ('session_id', 'checkpoint_id', 'base_revision',
        'stage', 'next_stage', 'status', 'stage_error', 'can_advance')}), flush=True)
    if result.get('stage_error') or result.get('stage') != 'surfaces':
        raise RuntimeError('Surfaces stopped; retained the last checkpoint and error, no retry')
finally:
    service.manager.close()

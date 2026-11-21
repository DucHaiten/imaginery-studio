"""Explicit host-authorized adoption of only a validated loader implementation change."""
import hashlib
import json
from pathlib import Path

from imaginery.service import StudioService
from imaginery.store import ProjectStore, digest

work = Path(__file__).resolve().parent
basis = json.loads((work / 'pre-loader-fix-adoption-basis.json').read_text())
service = StudioService(ProjectStore.open(work / 'project'))
try:
    current = service.call('authoring.read', {'session_id': basis['session_id']})
    source = service.call('scene.read', {'scope': 'full'})['result']
    assert current['checkpoint_id'] == basis['checkpoint_id']
    assert current['stage'] == 'surfaces' and current['status'] == 'requires_adoption'
    assert source == basis['source']
    assert hashlib.sha256((work / 'project/project.json').read_bytes()).hexdigest() == basis['project_file_sha256']
    checked = []
    for asset in basis['geometry_assets']:
        path = work / 'project' / asset['path']
        assert path.stat().st_size == asset['bytes']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == asset['sha256']
        checked.append(asset)
    assert current['current']['basis']['source_hash'] == current['checkpoint']['basis']['source_hash']
    assert current['current']['basis']['assets'] == current['checkpoint']['basis']['assets']
    assert current['current']['basis']['implementation_hash'] != basis['before_implementation_hash']
    outcome = service.call('authoring.edit', {'session_id': basis['session_id'],
        'base_revision': current['base_revision'], 'expected_checkpoint': current['checkpoint_id'],
        'action_id': 'fresh-r2-adopt-physics-ply-loader-v1', 'adopt_current': True})
    after = service.call('scene.read', {'scope': 'full'})['result']
    assert after == source
    assert hashlib.sha256((work / 'project/project.json').read_bytes()).hexdigest() == basis['project_file_sha256']
    for asset in checked:
        assert hashlib.sha256((work / 'project' / asset['path']).read_bytes()).hexdigest() == asset['sha256']
    assert outcome['stage'] == 'surfaces' and outcome['status'] == 'needs_observation'
    assert outcome['review'] is None and not outcome['can_advance'] and not outcome['observations']
    assert outcome['producer'] == current['producer']
    old_observation = 'e06ee424d7d648699d61cb0a436fad06'
    rejected = None
    try:
        service.call('authoring.read_image', {'session_id': basis['session_id'],
            'expected_checkpoint': outcome['checkpoint_id'], 'observation_id': old_observation})
    except ValueError as exc:
        rejected = {'type': type(exc).__name__, 'message': str(exc)}
    assert rejected is not None
    receipt = {'schema': 'imaginery.implementation-only-adoption.v1',
        'authorization': 'Root explicitly authorized adoption after the minimal PLY loader fix and fresh regressions, preserving source and every geometry asset.',
        'session_id': basis['session_id'], 'checkpoint_before': current['checkpoint_id'],
        'checkpoint_after': outcome['checkpoint_id'], 'stage': outcome['stage'],
        'implementation_before': basis['before_implementation_hash'],
        'implementation_after': outcome['current']['basis']['implementation_hash'],
        'scene_value_unchanged': source == after, 'scene_digest': digest(after),
        'project_file_bytes_unchanged': True, 'project_file_sha256': basis['project_file_sha256'],
        'geometry_assets_unchanged': checked, 'all_asset_basis_records_unchanged': True,
        'producer_checkpoint_unchanged': outcome['producer'] == current['producer'],
        'prior_review_grants_carried': False, 'can_advance': outcome['can_advance'],
        'old_observation_rejected': {'id': old_observation, **rejected},
        'additional_producer_stages_executed': 0, 'native_render_pending': True,
        'failed_native_job_retained': basis['failed_native_job'], 'final_quality': 'not_assessed'}
    for name, value in [('loader-fix-adoption-receipt.json', receipt),
                        ('loader-fix-adoption-state.json', outcome), ('latest-state.json', outcome)]:
        (work / name).write_text(json.dumps(value, indent=2) + '\n')
    print(json.dumps({key: receipt[key] for key in ('checkpoint_before', 'checkpoint_after', 'stage',
        'scene_value_unchanged', 'project_file_bytes_unchanged', 'prior_review_grants_carried',
        'can_advance', 'additional_producer_stages_executed')}))
finally:
    service.manager.close()

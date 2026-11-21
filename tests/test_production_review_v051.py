"""Visual observation lifecycle on real native frames.

Reviewer text here is controlled test input. This test establishes freshness,
coverage and retained negative findings, not an appearance judgement of a model.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from imaginery.service import StudioService
from imaginery.store import ProjectStore, empty_project


def observations(request, finding='observed_clear'):
    return [{'view_id': view['id'], 'check_id': check['id'], 'image_sha256': view['sha256'],
             'finding': finding,
             'observation': 'Controlled host observation of the retained native cube image, used to test review lifecycle only.'}
            for view in request['views'] for check in request['checks']
            if view['id'] in check.get('view_ids', request['required_view_ids'])]


def test_real_native_image_review_requires_complete_fresh_distinct_records_and_retains_negative_findings(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    source = empty_project('Native review fixture')
    source['render'].update(width=64, height=64, spp=2, batch_spp=2, max_depth=2, backend='mitsuba', device='cpu')
    service = StudioService(ProjectStore.create(tmp_path / 'project', source=source))
    try:
        service.call('entity.add', {'id': 'box', 'kind': 'box'})
        service.call('workflow.configure', {'goal': {'intent': 'Inspect the actual native cube observation',
            'observation_settings': {'width':64,'height':64,'spp':2},
            'views': [{'id': 'front', 'camera': {'position': [2, -3, 2], 'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45}}]}})
        missing = service.call('production.review_request')
        assert missing['missing_view_ids'] == ['front']
        assert service.call('production.inspect_review')['blocker_count'] > 0
        service.call('workflow.observe')
        request = service.call('production.review_request')
        assert not request['missing_view_ids'] and len(request['views']) == 1
        from PIL import Image
        with Image.open(request['views'][0]['path']) as native:
            assert native.size == (64,64)
        higher=service.store.snapshot()
        higher['workflow']['goal']['observation_settings'].update(width=128,height=128)
        observed,missing_views=service.workflow._frame_evidence(service.workflow.views(higher),higher)
        assert not observed and missing_views==['front']
        with pytest.raises(ValueError, match='observation settings'):
            service.call('workflow.configure', {'goal': {'observation_settings': {'width':32,'height':32,'spp':1}}})
        rows = observations(request)
        with pytest.raises(ValueError, match='omitted'):
            service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'first', 'observations': rows[:-1]})
        tampered = copy.deepcopy(rows)
        tampered[0]['image_sha256'] = '0' * 64
        with pytest.raises(ValueError, match='different image bytes'):
            service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'first', 'observations': tampered})
        for _ in range(2):
            service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'first', 'observations': rows})
        first = service.call('production.inspect_review')
        assert first['reviewer_count'] == 1 and first['blocker_count'] > 0
        service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'second', 'observations': rows})
        assert service.call('production.inspect_review')['blocker_count'] == 0
        negative = copy.deepcopy(rows)
        negative[0].update(finding='defect', observation='A controlled negative observation must remain unresolved for this exact image and source identity.')
        service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'third', 'observations': negative})
        service.call('production.record_review', {'request_id': request['request_id'], 'reviewer': 'fourth', 'observations': rows})
        failed = service.call('production.inspect_review')
        assert any(row['kind'] == 'visual_defect' for row in failed['blockers'])
        index = service.store.project_dir / 'history' / 'production_reviews' / 'index.json'
        assert len(json.loads(index.read_text())['records']) == 5
        from imaginery.production_review import record_review
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(record_review, service.store,
                {'request_id': request['request_id'], 'reviewer': 'parallel-' + str(i), 'observations': rows})
                for i in range(8)]
            assert all(future.result()['status'] == 'recorded' for future in futures)
        concurrent = service.call('production.inspect_review')
        assert len(concurrent['records']) == 13
        assert not any(row['kind'] == 'visual_review_index_mismatch' for row in concurrent['blockers'])
        assert any(row['kind'] == 'visual_defect' for row in concurrent['blockers'])
        service.call('entity.update', {'id': 'box', 'patch': {'position': [0, 0, .2]}})
        stale = service.call('production.inspect_review')
        assert stale['request_id'] != request['request_id']
        assert stale['reviewer_count'] == 0 and stale['blocker_count'] > 0
        assert len(list(index.parent.glob('*.review.json'))) == 13
    finally:
        service.manager.close()


def test_original_named_features_require_their_own_view_observations_and_whole_goal_check(tmp_path, monkeypatch):
    """Controlled cube observations exercise obligation coverage, not portrait quality."""
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    source = empty_project('Named visual obligation fixture')
    source['render'].update(width=64,height=64,spp=2,batch_spp=2,max_depth=2,backend='mitsuba',device='cpu')
    service = StudioService(ProjectStore.create(tmp_path / 'project', source=source))
    requirements = [
        {'id':'front_surface','text':'Inspect the actual front surface specified by the original owner.',
         'source_ref':'fixture:original-owner#front','view_ids':['front']},
        {'id':'back_surface','text':'Inspect the actual back surface specified by the original owner.',
         'source_ref':'fixture:original-owner#back','view_ids':['back']},
    ]
    try:
        service.call('entity.add', {'id':'box','kind':'box'})
        goal = {'intent':'Inspect both named surfaces without substituting a mesh name for an observation.',
                'required_parts':['box'], 'visual_requirements':requirements,
                'observation_settings':{'width':64,'height':64,'spp':2},
                'views':[{'id':'front','camera':{'position':[2,-3,2],'target':[0,0,0],'up':[0,0,1],'fov':45}},
                         {'id':'back','camera':{'position':[-2,3,2],'target':[0,0,0],'up':[0,0,1],'fov':45}}]}
        service.call('workflow.configure', {'goal':goal})
        for replacement in (requirements[:1], [{**requirements[0],'view_ids':['back']},requirements[1]]):
            with pytest.raises(ValueError,match='Visual requirements cannot'):
                service.call('workflow.configure', {'goal':{'visual_requirements':replacement}})
        with pytest.raises(ValueError,match='outside the required observation plan'):
            service.call('workflow.configure', {'goal':{'visual_requirements':requirements+[
                {'id':'unobserved','text':'This required feature has no planned image.',
                 'source_ref':'fixture:original-owner#missing','view_ids':['unplanned']}]}})
        service.call('workflow.observe')
        request=service.call('production.review_request')
        assert request['visual_requirements']==requirements
        rows=observations(request)
        assert len(rows)==10
        generic=[row for row in rows if not row['check_id'].startswith('requirement.')]
        with pytest.raises(ValueError,match='omitted'):
            service.call('production.record_review',{'request_id':request['request_id'],'reviewer':'first','observations':generic})
        report=service.call('workflow.check',{'observe':False})
        whole=next(row for row in report['criteria'] if row['id']=='goal.visual_requirements')
        assert whole['outcome']=='FAIL'
        assert next(row for row in report['criteria'] if row['id']=='goal.parts')['outcome']=='PASS'
        for reviewer in ('first','second'):
            service.call('production.record_review',{'request_id':request['request_id'],'reviewer':reviewer,'observations':rows})
        assert service.call('workflow.check',{'observe':False})['status']=='accepted'
        from imaginery.production_plan import reference_contract
        contract=reference_contract(service.store,goal['intent'],
            {'entity_id':'box','images':[{'path':request['views'][0]['path']}]},visual_requirements=requirements)
        required={'visual.front_surface','visual.back_surface'}
        assert required<={row['id'] for row in contract['requirements']}
        gate=next(row for row in contract['gates'] if row['id']=='visual_review')
        assert required<=set(gate['requirement_ids'])
        assert required<=set(gate['checks'][0]['requirement_ids'])
        assert required<=set(next(row for row in contract['final_checks'] if row['id']=='final.visual.actual')['requirement_ids'])
        assert required<=set(next(row for row in contract['final_checks'] if row['id']=='final.owner_goal')['requirement_ids'])
    finally:
        service.manager.close()

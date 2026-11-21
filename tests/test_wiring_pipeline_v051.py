"""One public task carries native geometry, image bytes and consumer evidence.

This small CPU fixture verifies dataflow and reopened artifacts. It is not a
visual-quality or complete-product qualification.
"""
from pathlib import Path

import numpy as np
from PIL import Image

from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore, digest


def test_one_public_task_projects_normalizes_reopens_and_exports_owned_artifacts(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    service = StudioService(ProjectStore.create(tmp_path / 'pipeline'))
    try:
        vertices = [[-.5, -.5, -.5], [.5, -.5, -.5], [.5, .5, -.5], [-.5, .5, -.5],
                    [-.5, -.5, .5], [.5, -.5, .5], [.5, .5, .5], [-.5, .5, .5]]
        faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                 [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
        steps = [
            {'id': 'mesh', 'operation': 'mesh.create',
             'args': {'id': 'pipeline_cube', 'vertices': vertices, 'faces': faces},
             'checks': [{'path': 'ok', 'equals': True}]},
            {'id': 'project', 'operation': 'media.project_3d', 'depends_on': ['mesh'],
             'reads': ['entities.pipeline_cube', 'materials', 'lights', 'environment'],
             'args': {'id': 'projected_cube', 'entity_ids': ['pipeline_cube'],
                      'width': 24, 'height': 24, 'spp': 4, 'pts': [3], 'time_base': '1/30',
                      'duration_ticks': [2], 'atlas': False, 'trim': False,
                      'views': [{'id': 'front', 'camera': {'position': [2, -4, 2],
                          'target': [0, 0, 0], 'up': [0, 0, 1], 'fov': 45}}],
                      'settings': {'backend': 'mitsuba', 'device': 'cpu', 'max_depth': 2},
                      'timeout_seconds': 60},
             'checks': [{'path': 'views.0.frames.0.path', 'file': True},
                        {'path': 'views.0.frames.0.alpha.enabled', 'equals': True}]},
            {'id': 'normalize', 'operation': 'media.normalize_frames',
             'args': {'id': 'normalized_cube', 'atlas': False, 'trim': True,
                      'frames': [{'id': 'cube', 'path': {'$result': 'project.views.0.frames.0.path'},
                                  'anchor': {'$result': 'project.views.0.frames.0.anchor'}}],
                      'pts': {'$result': 'project.clock.pts'},
                      'time_base': {'$result': 'project.clock.time_base'},
                      'duration_ticks': {'$result': 'project.clock.duration_ticks'}},
             'checks': [{'path': 'frames.0.path', 'file': True},
                        {'path': 'clock.origin_fraction', 'equals': '1/10'},
                        {'path': 'clock.duration_fraction', 'equals': '1/15'}]},
            {'id': 'consume_frames', 'operation': 'media.atlas',
             'args': {'width': 64, 'max_size': 64, 'padding': 2,
                      'frames': [{'id': 'normalized_cube',
                                  'path': {'$result': 'normalize.frames.0.path'},
                                  'anchor': {'$result': 'normalize.frames.0.anchor'},
                                  'duration': {'$result': 'normalize.clock.durations_seconds.0'}}]},
             'checks': [{'path': 'path', 'file': True}, {'path': 'manifest', 'file': True}]},
            # Capture after all authored media registrations, so the candidate
            # receipt and its consumer observe the same completed source basis.
            {'id': 'glb', 'operation': 'production.export_candidate',
             'depends_on': ['consume_frames'], 'args': {'kind': 'glb'},
             'checks': [{'path': 'path', 'file': True}, {'path': 'receipt_path', 'file': True}]},
            {'id': 'inspect_glb', 'operation': 'production.inspect_export',
             'args': {'path': {'$result': 'glb.path'}, 'receipt_path': {'$result': 'glb.receipt_path'}},
             'checks': [{'path': 'blocker_count', 'equals': 0},
                        {'path': 'consumer.geometry_count', 'min': 1}]},
        ]
        task = service.call('task.create', {
            'intent': 'Create a small cube, project actual RGBA pixels, normalize and reopen them, and inspect its GLB bytes',
            'steps': steps})
        bound = {step['id']: step for step in task['steps']}
        assert bound['normalize']['depends_on'] == ['project']
        assert bound['consume_frames']['depends_on'] == ['normalize']
        assert bound['inspect_glb']['depends_on'] == ['glb']

        result = service.call('task.run', {'task_id': task['id'], 'workers': 1})
        assert result['status'] == 'completed', {
            'status': result['status'], 'items': result['items']}
        assert all(item['status'] == 'completed' and len(item['attempts']) == 1
                   for item in result['items'].values())
        produced = result['results']
        projected = produced['project']['views'][0]['frames'][0]
        normalized = produced['normalize']['frames'][0]
        consumed = produced['consume_frames']

        assert projected['alpha']['background_inferred_from_rgb'] is False
        assert Path(projected['native_alpha_path']).is_file()
        assert normalized['source_path'] == projected['path']
        assert normalized['source_sha256'] == file_sha256(projected['path'])
        assert produced['normalize']['clock'] == produced['project']['clock']
        assert consumed['frames'][0]['input_sha256'] == file_sha256(normalized['path'])
        assert consumed['sha256'] == file_sha256(consumed['path'])
        # The consumer has actually reopened the upstream PNG. Reopen its own
        # packed output as well and compare the exact RGBA cells independently.
        x, y, width, height = consumed['frames'][0]['rect']
        with Image.open(normalized['path']) as upstream, Image.open(consumed['path']) as atlas:
            pixels = np.asarray(upstream.convert('RGBA'))
            reopened = np.asarray(atlas.convert('RGBA').crop((x, y, x + width, y + height)))
            assert np.array_equal(pixels, reopened)
            assert pixels[:, :, 3].max() > 0

        # Resolved arguments, rather than unresolved reference dictionaries,
        # were pinned as the actual consuming invocation basis.
        normalized_args = {**bound['normalize']['args'],
            'frames': [{'id': 'cube', 'path': projected['path'], 'anchor': projected['anchor']}],
            'pts': produced['project']['clock']['pts'],
            'time_base': produced['project']['clock']['time_base'],
            'duration_ticks': produced['project']['clock']['duration_ticks']}
        attempt = result['items']['normalize']['attempts'][0]
        assert attempt['args_hash'] == digest(normalized_args)
        assert attempt['input_basis']['files'][projected['path']] == normalized['source_sha256']

        inspection = produced['inspect_glb']
        assert inspection['artifact']['sha256'] == produced['glb']['sha256']
        assert inspection['consumer']['parsers'] == ['pygltflib', 'trimesh']
        assert inspection['blocker_count'] == 0
        reopened_store = ProjectStore.open(service.store.project_dir)
        for asset_id in ('projected_cube', 'normalized_cube', consumed['id']):
            assert reopened_store.source['media_assets'][asset_id] == service.store.source['media_assets'][asset_id]
        for asset in reopened_store.source['assets']:
            path = reopened_store.resolve(asset['path'])
            assert path.is_file() and file_sha256(path) == asset['sha256']

        # Reissuing the same task must consume its completed receipts instead
        # of producing another native frame or another media registration.
        replayed = service.call('task.run', {'task_id': task['id'], 'workers': 1})
        assert replayed['status'] == 'completed'
        assert all(len(item['attempts']) == 1 for item in replayed['items'].values())
        assert replayed['results'] == produced
    finally:
        service.manager.close()

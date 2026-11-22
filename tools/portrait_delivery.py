#!/usr/bin/env python3
"""Native, explicitly unapproved media delivery for a completed portrait attempt.

Prepare once after the producer and repairs are finished. Later commands reject
any change to the frozen source, dependencies, or implementation. Observations
do not assert visual acceptance. All operations use the public Studio service.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import shutil

from portrait_benchmark import basis, call, identity, sha
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json
from imaginery.provenance import source_basis
from imaginery.snapshot import prepare_snapshot
from imaginery.workflow import standard_asset_views


def cameras(source, root):
    views = standard_asset_views(prepare_snapshot(source, root))
    front = next(view['camera'] for view in views if view['id'] == 'front')
    center = front['target']
    standard_distance = math.dist(front['position'], center)
    # Retain the same bounding sphere clearance with a portrait lens.
    distance = standard_distance * math.sin(math.radians(20)) / math.sin(math.radians(10))
    result = {}
    for name, yaw, elevation in [('bust', 0, .035), ('three_quarter', 32, .08),
                                  ('opposite_profile', -90, .035)]:
        angle = math.radians(yaw)
        horizontal = distance / math.sqrt(1 + elevation * elevation)
        result[name] = {'position': [center[0] + horizontal * math.sin(angle),
                                     center[1] - horizontal * math.cos(angle),
                                     center[2] + horizontal * elevation],
                        'target': center, 'up': [0, 0, 1], 'fov': 20,
                        'near_clip': .001, 'far_clip': 1000, 'aperture_radius': 0,
                        'exposure': 0, 'profile': 'neutral', 'shutter': 0,
                        'distortion': 0, 'chromatic_aberration': 0, 'grain': 0,
                        'vignette': 0}
    return views, result


def prepare(service, work, attempt, args):
    frozen_path = work / 'frozen.json'
    if frozen_path.exists():
        raise ValueError('Delivery is already prepared; use its frozen source or a new delivery directory')
    previous = json.loads((attempt / 'latest-state.json').read_text())
    producer = call(service, work, 'authoring.read', {'session_id': previous['session_id']})
    if not producer.get('producer_complete'):
        raise ValueError('The portrait producer is not complete; do not present its intermediate model as finished')
    source = service.store.snapshot()
    if any(key in source['camera'] for key in ('world_to_camera', 'fx', 'fy', 'cx', 'cy')):
        raise ValueError('Persistent camera contains calibration fields; select a clean perspective camera before delivery')
    views, presentation = cameras(source, service.store.project_dir)
    old = json.loads(args.baseline_source.read_text())
    # Reuse the actual old R19 illumination, retaining a recorded comparison basis.
    for light in source.get('lights', []):
        call(service, work, 'light.remove', {'id': light['id']})
    for light in old.get('lights', []):
        call(service, work, 'light.add', {'light': copy.deepcopy(light)})
    call(service, work, 'environment.set', {'patch': copy.deepcopy(old['environment'])})
    preview = presentation['three_quarter']
    call(service, work, 'camera.set', {'patch': preview})
    center = preview['target']
    start = preview['position']
    radius = math.hypot(start[0] - center[0], start[1] - center[1])
    start_angle = math.atan2(start[0] - center[0], -(start[1] - center[1]))
    frames, fps = 144, 24
    keys = [{'time': i / fps,
             'value': [center[0] + radius * math.sin(start_angle + 2 * math.pi * i / frames),
                       center[1] - radius * math.cos(start_angle + 2 * math.pi * i / frames), start[2]]}
            for i in range(frames + 1)]
    call(service, work, 'timeline.set', {'patch': {'duration': 6, 'fps': fps, 'time': 0,
         'evaluate': True, 'tracks': [{'target': 'camera', 'property': 'position',
                                      'interpolation': 'linear', 'keyframes': keys}]}})
    render_patch = {'backend': 'mitsuba', 'device': 'cpu',
         'width': 1200, 'height': 1200, 'spp': 64, 'batch_spp': 8,
         'max_depth': 4, 'denoise': True}
    if args.memory_budget_bytes is not None:
        if args.memory_budget_bytes <= 0:
            raise ValueError('Memory budget must be a positive byte count')
        render_patch['memory_budget_bytes'] = args.memory_budget_bytes
    call(service, work, 'render.set', {'patch': render_patch})
    call(service, work, 'exports.set', {'patch': {'video_width': 720, 'video_height': 720,
         'video_spp': 64, 'fps': fps, 'duration': 6, 'video_temporal_samples': 1,
         'video_reconstruction': 'r2', 'video_warmup_frames': 4}})
    old_views = source.get('workflow', {}).get('goal', {}).get('views', [])
    retained = {view['id']: copy.deepcopy(view) for view in old_views}
    for view in views:
        retained.setdefault(view['id'], view)
    retained.setdefault('delivery_three_quarter', {'id': 'delivery_three_quarter', 'camera': preview})
    call(service, work, 'workflow.configure', {'goal': {'views': list(retained.values())}})
    service.store.refresh()
    current = service.store.snapshot()
    manual = call(service, work, 'authoring.create', {'producer': 'manual',
         'owned_entity_ids': [args.entity_id], 'base_revision': current['revision'],
         'action_id': identity('delivery-observation-session')})
    frozen = {'basis': source_basis(service.store.snapshot(), service.store.project_dir),
              'presentation_cameras': presentation, 'manual_session_id': manual['session_id'],
              'original_producer_session_id': producer['session_id'],
              'baseline_illumination_source': str(args.baseline_source.resolve()),
              'baseline_illumination_source_sha256': sha(args.baseline_source),
              'render_memory_budget_bytes': args.memory_budget_bytes,
              'visual_acceptance': 'PENDING_HUMAN_REVIEW',
              'scope': 'Actual native candidate; no goal acceptance asserted'}
    atomic_json(frozen_path, frozen)
    print(json.dumps({'prepared': True, 'basis': frozen['basis']['fingerprint'],
                      'manual_session_id': manual['session_id']}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attempt', type=Path, required=True)
    parser.add_argument('--entity-id', default='portrait_v051')
    parser.add_argument('--delivery-name', default='delivery',
                        help='Use a new name after a source repair, preserving prior final evidence')
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('prepare')
    setup.add_argument('--baseline-source', type=Path, required=True)
    setup.add_argument('--memory-budget-bytes', type=int,
                       help='Optional native scheduler reservation; measured RSS enforcement remains active')
    observe = commands.add_parser('observe')
    observe.add_argument('--views', nargs='+', default=['front', 'profile', 'back', 'elevated', 'bust', 'three_quarter'])
    observe.add_argument('--width', type=int, default=1200)
    observe.add_argument('--spp', type=int, default=64)
    for command in ('native-views', 'inspect', 'video', 'glb', 'bundle'):
        commands.add_parser(command)
    args = parser.parse_args()
    attempt = args.attempt.resolve()
    if Path(args.delivery_name).name != args.delivery_name or args.delivery_name in ('.', '..'):
        raise ValueError('Delivery name must be one directory name inside the attempt')
    work = attempt / args.delivery_name
    work.mkdir(exist_ok=True)
    (work / 'calls').mkdir(exist_ok=True)
    (work / 'media').mkdir(exist_ok=True)
    os.environ.setdefault('IMAGINERY_RESOURCE_STATE', str(attempt / 'resources'))
    service = StudioService(ProjectStore.open(attempt / 'project'))
    try:
        if args.command == 'prepare':
            prepare(service, work, attempt, args)
            return
        frozen = json.loads((work / 'frozen.json').read_text())
        current_basis = source_basis(service.store.snapshot(), service.store.project_dir)
        if current_basis['fingerprint'] != frozen['basis']['fingerprint']:
            raise ValueError('Frozen final source/assets/implementation changed; final evidence would be stale')
        if args.command == 'observe':
            from imaginery.reconstruction_portrait import _supplied_portrait_camera
            source = service.store.snapshot()
            references = {v['id']: v for v in source['reference_pipeline']['views']}
            state = call(service, work, 'authoring.read', {'session_id': frozen['manual_session_id']})
            for label in args.views:
                if label in references:
                    camera = references[label]['camera']
                    height = round(args.width * camera['height'] / camera['width'])
                    camera = _supplied_portrait_camera(camera, (camera['width'], camera['height']), (args.width, height))
                else:
                    camera = frozen['presentation_cameras'][label]
                    height = args.width
                settings = {'backend': 'mitsuba', 'device': 'cpu', 'width': args.width,
                            'height': height, 'spp': args.spp, 'batch_spp': 8,
                            'seed': 17, 'integrator': 'path', 'max_depth': 4,
                            'denoise': True, 'aov': False}
                state = call(service, work, 'authoring.observe', {**basis(state, 'delivery-' + label),
                    'camera': camera, 'settings': settings, 'timeout_seconds': 7200})
                target = work / 'media' / ('Portrait_' + label + '.png')
                shutil.copyfile(state['image_path'], target)
                if sha(target) != state['observation']['sha256']:
                    raise ValueError('Delivered PNG differs from native observation')
                receipt = {'path': str(target), 'sha256': sha(target), 'view': label,
                           'observation': state['observation'], 'basis': frozen['basis'],
                           'visual_review': 'PENDING', 'native_path': state['image_path']}
                atomic_json(target.with_suffix('.json'), receipt)
                print(json.dumps({'view': label, 'path': str(target), 'sha256': sha(target)}), flush=True)
            return
        if args.command == 'native-views':
            call(service, work, 'workflow.observe', {})
            result = call(service, work, 'production.inspect_views', {})
        elif args.command == 'inspect':
            result = call(service, work, 'production.inspect_project', {'entity_id': args.entity_id, 'profile': 'reference'})
        elif args.command == 'video':
            result = call(service, work, 'export.video', {'path': str(work / 'media' / 'Portrait_360.mp4'),
                'settings': {'width': 720, 'height': 720, 'spp': 64, 'fps': 24, 'duration': 6,
                    'backend': 'mitsuba', 'device': 'cpu', 'reconstruction': 'r2',
                    'temporal_samples': 1, 'warmup_frames': 4, 'max_depth': 4,
                    'batch_spp': 8, 'denoise': True, 'shutter': 0}, 'wait': True, 'timeout': 7200})
        elif args.command == 'glb':
            exported = call(service, work, 'export.glb', {'path': str(work / 'media' / 'Portrait_Rebuilt.glb'),
                'export_mode': 'static_snapshot', 'time': 0, 'require_material_fidelity': True, 'candidate_only': True})
            inspected = call(service, work, 'production.inspect_export', {'path': exported['path'],
                'receipt_path': exported['receipt_path'], 'time': 0})
            result = {'export': exported, 'inspection': inspected}
        elif args.command == 'bundle':
            exported = call(service, work, 'project.bundle', {'path': str(work / 'media' / 'Portrait_Project.imaginery.zip'),
                'candidate_only': True})
            inspected = call(service, work, 'production.inspect_portable', {'path': exported['path'],
                'receipt_path': exported['receipt_path'], 'profile': 'reference'})
            result = {'export': exported, 'inspection': inspected}
        atomic_json(work / (args.command + '-result.json'), result)
        print(json.dumps({'operation': args.command, 'status': result.get('status'),
                          'passed': result.get('passed', result.get('inspection', {}).get('passed')),
                          'path': result.get('output_path', result.get('export', {}).get('path')),
                          'report': str(work / (args.command + '-result.json'))}, ensure_ascii=False), flush=True)
    finally:
        service.manager.close()


if __name__ == '__main__':
    main()

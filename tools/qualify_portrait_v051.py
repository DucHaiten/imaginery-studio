#!/usr/bin/env python3
"""Rebuild actual observations, export the candidate and render its native views.

This runner retains measurements and images. It does not infer visual acceptance
from a successful process, a polygon count, or a reference silhouette score.
"""
from pathlib import Path
import argparse
import copy
import hashlib
import json
import math
import os
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'runtime/python')]
os.environ.setdefault('IMAGINERY_ROOT', str(ROOT))
os.environ.setdefault('IMAGINERY_RENDER_THREADS', '8')


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--invocation', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--views', default='front,profile,opposite_profile,back,elevated,three_quarter,bust')
    parser.add_argument('--size', type=int, default=960)
    parser.add_argument('--spp', type=int, default=16)
    args = parser.parse_args()
    import numpy as np
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(ROOT)
    from imaginery.store import ProjectStore
    from imaginery.service import StudioService
    from imaginery.snapshot import prepare_snapshot
    from imaginery.assets import _read_ply, _entity_matrix
    from imaginery.meshes import active_geometry_parts
    from imaginery.renderer import render_snapshot, release_native_resources

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    invocation = json.loads(args.invocation.read_text(encoding='utf-8'))
    write(output / 'invocation.json', invocation)
    project = output / 'project'
    store = ProjectStore(project) if (project / 'project.json').is_file() else ProjectStore.create(project, name='Portrait v0.5.1 development qualification')
    service = StudioService(store)
    started = time.perf_counter()
    try:
        print(json.dumps({'stage': 'reconstruct', 'project': str(project)}), flush=True)
        result = service.call('reconstruction.portrait', invocation)
        write(output / 'reconstruction.json', result)
        print(json.dumps({'stage': 'reconstructed', 'seconds': time.perf_counter() - started}), flush=True)
        exported = service.call('export.glb', {'path': str(output / 'Portrait_Candidate.glb'), 'require_material_fidelity': True})
        write(output / 'export.json', exported)
        print(json.dumps({'stage': 'exported', 'status': exported.get('status')}), flush=True)
        source = store.snapshot()
        source['environment'] = {'type': 'constant', 'color': [.6, .6, .6], 'strength': 1}
        source['lights'] = []
        settings = {'width': args.size, 'height': args.size, 'spp': args.spp,
                    'batch_spp': args.spp, 'tile_size': 512, 'integrator': 'path',
                    'max_depth': 6, 'denoise': True, 'aov': True, 'seed': 17,
                    'backend': 'mitsuba', 'device': 'cpu', 'transparent_background': False}
        source['render'].update(settings)
        snapshot = prepare_snapshot(source, project, time=0)
        positions = []
        for entity in snapshot['entities']:
            matrix = _entity_matrix(entity)
            for part in active_geometry_parts(entity):
                if part.get('path'):
                    vertices = _read_ply(project / part['path'])[0]
                    positions.append(vertices @ matrix[:3, :3].T + matrix[:3, 3])
        all_vertices = np.concatenate(positions)
        bounds = np.array([all_vertices.min(axis=0), all_vertices.max(axis=0)])
        center = bounds.mean(axis=0)
        radius = np.linalg.norm(bounds[1] - bounds[0]) * .5
        distance = radius / math.sin(math.radians(19)) * 1.02
        angles = {'front': (0, .02), 'profile': (math.pi / 2, .02),
                  'opposite_profile': (-math.pi / 2, .02), 'back': (math.pi, .02),
                  'elevated': (.15, .64), 'three_quarter': (.66, .10), 'bust': (-.35, .10)}
        frames = []
        for view in args.views.split(','):
            theta, elevation = angles[view]
            frame = copy.deepcopy(snapshot)
            position = center + distance * np.array([math.sin(theta) * math.cos(elevation),
                -math.cos(theta) * math.cos(elevation), math.sin(elevation)])
            frame['camera'] = {'position': position.tolist(), 'target': center.tolist(), 'up': [0, 0, 1],
                'fov': 38, 'near_clip': max(radius / 5000, .00001), 'far_clip': radius * 100,
                'exposure': 0, 'profile': 'neutral', 'distortion': 0, 'grain': 0,
                'vignette': 0, 'chromatic_aberration': 0}
            before = time.perf_counter()
            destination = output / 'renders' / view
            rendered = render_snapshot(frame, project, destination, settings=settings)
            image = destination / 'frame.png'
            frames.append({'view': view, 'image': str(image), 'camera': frame['camera'],
                'sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
                'seconds': time.perf_counter() - before, 'renderer': rendered['renderer']})
            write(output / 'native_views.json', {'schema': 'imaginery.portrait-qualification-views/1',
                'bounds': bounds.tolist(), 'views': frames, 'visual_acceptance': 'pending_actual_review'})
            print(json.dumps({'stage': 'rendered', 'view': view, 'seconds': frames[-1]['seconds']}), flush=True)
        write(output / 'run.json', {'status': 'candidate_observed', 'elapsed_seconds': time.perf_counter() - started,
              'visual_acceptance': 'pending_actual_review', 'source_invocation': str(args.invocation.resolve())})
    finally:
        service.manager.close()
        release_native_resources()


if __name__ == '__main__':
    main()

"""Continue the retained actor through ordinary material/coordinate authoring.

This records source ownership, real native observations, independently decoded
export and a fresh portable reopen. It does not assign final character quality.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import time

import numpy as np

from imaginery.authoring_geometry import _read
from imaginery.meshes import active_geometry_parts
from imaginery.provenance import file_sha256, freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json


ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'face-actor'
ENTITY = 'anatomical-specimen'
SETTINGS = {'width': 640, 'height': 800, 'spp': 64, 'batch_spp': 16,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False}
CAMERAS = {
    'front': {'position': [.00035, -.56, .02], 'target': [.00035, .065, -.025],
              'up': [0, 0, 1], 'fov': 31},
    'oblique': {'position': [.28, -.48, .055], 'target': [.00035, .065, -.025],
                'up': [0, 0, 1], 'fov': 31},
    'close': {'position': [.19, -.28, .055], 'target': [.00035, .018, -.005],
              'up': [0, 0, 1], 'fov': 30},
}


def save(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError('Keep the earlier attempt and select a new destination: ' + str(path))
    atomic_json(path, value)


def ref(path, root):
    path = Path(path)
    return {'path': path.relative_to(root).as_posix(), 'sha256': file_sha256(path), 'immutable': True}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def capture(source, source_root, destination):
    destination.mkdir(parents=True, exist_ok=False)
    result = freeze_source(source, source_root, destination / 'input')
    atomic_json(destination / 'project.json', result['source'])
    save(destination / 'capture.json', {k: v for k, v in result.items() if k != 'source'})
    return result['source']


def check_basis(output):
    expected = json.loads((output / 'implementation.json').read_text())
    if expected['sha256'] != implementation_hash() or expected['producer_sha256'] != file_sha256(__file__):
        raise ValueError('This appearance attempt has a different implementation; preserve it and start a new attempt')
    return expected


def author(predecessor, assets, output):
    from imaginery.appearance_makehuman import makehuman_coordinates
    from imaginery.appearance_texture import extend_periocular_texture
    from imaginery.material_atlas import pack_material_atlas
    from imaginery.surface_domain import read_surface_domain
    output.mkdir(parents=True, exist_ok=False)
    old = json.loads((predecessor / 'project.json').read_text())
    project = output / 'project'
    source = capture(old, predecessor, project)
    save(output / 'implementation.json', {'sha256': implementation_hash(),
        'producer_sha256': file_sha256(__file__), 'predecessor_source_sha256': file_sha256(predecessor / 'project.json'),
        'assets_manifest_sha256': file_sha256(assets / 'manifest.json')})
    save(output / 'before-source.json', source)
    coordinates, report = makehuman_coordinates(source['actors'][ACTOR], project)
    folder = project / 'references' / 'character_appearance'; folder.mkdir(parents=True)
    selected = {
        'skin_diffuse': 'assets/skins/young_caucasian_male2/young_lightskinned_male_diffuse2.png',
        'skin_metadata': 'assets/skins/young_caucasian_male2/young_caucasian_male2.mhmat',
        'license': 'LICENSE.ASSETS.md',
    }
    # The official metadata filename is supplied by the exact acquired tree,
    # rather than silently choosing a similarly named texture.
    if not (assets / selected['skin_metadata']).is_file():
        candidates = list((assets / 'assets/skins/young_caucasian_male2').glob('*.mhmat'))
        if len(candidates) != 1:
            raise ValueError('The selected skin needs one retained material metadata file')
        selected['skin_metadata'] = candidates[0].relative_to(assets).as_posix()
    retained = {}
    for label, relative in selected.items():
        origin = assets / relative
        target = folder / origin.name
        shutil.copyfile(origin, target)
        if file_sha256(target) != file_sha256(origin):
            raise ValueError('Appearance dependency changed during retention')
        retained[label] = ref(target, project)
    report_path = folder / 'coordinate-adapter.json'; save(report_path, report)
    retained['coordinate_adapter'] = ref(report_path, project)
    entity = next(e for e in source['entities'] if e['id'] == ENTITY)
    parts = {part.get('id'): part for part in active_geometry_parts(entity)}
    anatomy = _read(parts['anatomy'], project)
    domain = read_surface_domain(project, parts['anatomy']['surface_domain'],
        entity_id=ENTITY, part_id='anatomy',
        mesh_ref={'path': anatomy['path'], 'sha256': anatomy['sha256'], 'immutable': True})
    metric_corners = np.asarray(domain['uv_m'], dtype='<f4')[anatomy['faces']]
    atlas_path = folder / 'authored-anatomy-atlas.png'
    coordinates['anatomy'], atlas_report = pack_material_atlas(
        project / retained['skin_diffuse']['path'], retained['skin_diffuse']['sha256'],
        coordinates['anatomy'], metric_corners, atlas_path)
    retained['skin_atlas'] = ref(atlas_path, project)
    atlas_report_path = folder / 'anatomy-atlas-packing.json'; save(atlas_report_path, atlas_report)
    retained['atlas_packing'] = ref(atlas_report_path, project)
    lid_path = folder / 'authored-periocular-skin.png'
    lid_report = extend_periocular_texture(project / retained['skin_diffuse']['path'],
                                          retained['skin_diffuse']['sha256'], report, lid_path)
    retained['lid_diffuse'] = ref(lid_path, project)
    recipe_path = folder / 'authored-periocular-recipe.json'; save(recipe_path, lid_report)
    retained['lid_texture_recipe'] = ref(recipe_path, project)
    texture = {**retained['skin_atlas'], 'uv_scale': [1., 1.], 'uv_offset': [0., 0.],
               'wrap': 'clamp', 'filter': 'bilinear', 'color_space': 'sRGB'}
    texture.pop('immutable')
    material_patch = {'type': 'principled', 'base_color': [1., 1., 1.],
                      'roughness': .48, 'metallic': 0., 'ior': 1.4,
                      'textures': {'base_color': texture, 'roughness': None, 'normal': None}}
    lid_patch = copy.deepcopy(material_patch)
    lid_patch['textures']['base_color'].update({key: value for key, value in retained['lid_diffuse'].items()
                                              if key != 'immutable'})
    patches = [
        {'target': 'material:skin-grid', 'patch': {'name': 'Authored male skin', **copy.deepcopy(material_patch)}},
        {'target': 'material:face-actor-ocular-lid-skin', 'patch': {'name': 'Authored eyelid skin', **lid_patch}},
        {'target': 'entity:' + ENTITY, 'patch': {'params': {'appearance_source': {
            'schema': 'imaginery.character-appearance-inputs.v051', 'inputs': retained,
            'physical_parameters': {'roughness': .48, 'ior': 1.4,
                'status': 'authored scalar values; no measured roughness or anatomical scattering claim'},
            'skin_texture': 'Official CC0 diffuse retained unchanged; integer-cropped padded atlas for anatomy; separate authored periocular atlas for eyelids'}}}},
    ]
    operations = []
    for identifier, uv in coordinates.items():
        coordinate_path = folder / (identifier + '-coordinates.npz')
        np.savez_compressed(coordinate_path, uv_corners=np.asarray(uv, dtype='<f4'))
        operations.append({'entity_id': ENTITY, 'part_id': identifier,
            'expected_mesh_sha256': parts[identifier]['artifact_sha256'],
            'coordinate_file': ref(coordinate_path, project)})
    service = StudioService(ProjectStore.open(project))
    try:
        state = service.call('authoring.create', {'producer': 'manual', 'owned_entity_ids': [ENTITY],
            'editable_material_ids': ['skin-grid', 'face-actor-ocular-lid-skin'],
            'action_id': 'appearance-owner', 'base_revision': source['revision']})
        request = {'session_id': state['session_id'], 'expected_checkpoint': state['checkpoint_id'],
            'base_revision': state['base_revision'], 'action_id': 'skin-material-and-coordinate-binding',
            'patches': patches, 'material_coordinates': operations}
        save(output / 'authoring-request.json', request)
        started = time.monotonic()
        result = service.call('authoring.edit', request)
        save(output / 'authoring-result.json', {'elapsed_seconds': time.monotonic() - started, **result})
        after = service.store.snapshot()
        compare = copy.deepcopy(after)
        changed_entity = next(e for e in compare['entities'] if e['id'] == ENTITY)
        changed_entity['params'].pop('appearance_source')
        for part in active_geometry_parts(changed_entity):
            part.pop('material_coordinates', None)
        compare['materials']['skin-grid'] = copy.deepcopy(source['materials']['skin-grid'])
        compare['materials']['face-actor-ocular-lid-skin'] = copy.deepcopy(source['materials']['face-actor-ocular-lid-skin'])
        compare['revision'] = source['revision']
        checks = {'only_declared_source_fields_changed': compare == source,
                  'entire_actor_exact': after['actors'] == source['actors'],
                  'face_performances_exact': after['face_performances'] == source['face_performances'],
                  'body_face_timeline_exact': after['timeline'] == source['timeline'],
                  'paint_stack_exact': next(e for e in after['entities'] if e['id'] == ENTITY)['params']['surface_paint'] == entity['params']['surface_paint']}
        save(output / 'source-preservation.json', {'passed': all(checks.values()), 'checks': checks,
            'owned_writes': 'Five material coordinate bindings, two same-ID skin material values, and appearance provenance only'})
        if not all(checks.values()):
            raise AssertionError('Appearance authoring changed protected source: ' + str(checks))
        service.call('project.save')
        started = time.monotonic()
        prepared = prepare_snapshot(after, project, time=0.)
        save(output / 'authoring-native-preparation.json', {
            'elapsed_seconds': time.monotonic() - started, 'snapshot': prepared,
            'scope': 'Actual native preparation only; rendering and visual review are separate'})
        check_basis(output)
        return {'stage': 'authored', 'project': str(project), 'bound_parts': list(coordinates)}
    finally:
        service.manager.close()


def render(output, label, camera, seconds, *, before=False, portable=None, settings=None):
    check_basis(output)
    source_root = portable or output / 'project'
    source_path = output / 'before-source.json' if before else source_root / 'project.json'
    source = json.loads(source_path.read_text())
    target = output / 'observations' / label
    capture(source, source_root, target)
    service = StudioService(ProjectStore.open(target))
    settings = settings or SETTINGS
    try:
        service.call('timeline.set', {'time': seconds})
        service.call('camera.set', CAMERAS[camera])
        started = time.monotonic()
        job = service.call('render.start', {'settings': settings, 'wait': True, 'timeout': 900})
        save(output / (label + '-job.json'), {'elapsed_seconds': time.monotonic() - started, **job})
        if job['status'] != 'completed':
            raise RuntimeError('Native appearance observation failed; retain this job: ' + str(job))
        frame = service.call('frame.observe', {'job_id': job['id']})
        shutil.copyfile(frame['image_path'], output / (label + '.png'))
        shutil.copyfile(Path(job['output_dir']) / 'linear.exr', output / (label + '.exr'))
        save(output / (label + '-native.json'), {'source_path': str(source_path),
            'source_sha256': file_sha256(source_path), 'time_seconds': seconds, 'camera': CAMERAS[camera],
            'settings': settings, 'job': job, 'frame': frame,
            'png_sha256': file_sha256(output / (label + '.png')), 'exr_sha256': file_sha256(output / (label + '.exr'))})
        check_basis(output)
        return {'stage': 'render', 'label': label, 'image': str(output / (label + '.png'))}
    finally:
        service.manager.close()


def numeric(output, clock_path):
    check_basis(output)
    source_root = output / 'project'
    service = StudioService(ProjectStore.open(source_root))
    try:
        source = service.store.snapshot()
        before = json.loads((output / 'before-source.json').read_text())
        clock = json.loads(clock_path.read_text())
        save(output / 'clock.json', clock)
        samples = []
        for seconds in clock['sample_times']:
            started = time.monotonic()
            snapshot = prepare_snapshot(source, source_root, time=seconds)
            samples.append({'time_seconds': seconds, 'snapshot': snapshot})
            save(output / 'native-samples' / (format(seconds, '.12f') + '.json'), snapshot)
            print(json.dumps({'prepared_time_seconds': seconds, 'elapsed_seconds': time.monotonic() - started}), flush=True)
        outcome = service.call('export.glb', {'path': str(output / 'appearance-animated.glb'),
                                              'export_mode': 'animated', 'candidate_only': True})
        save(output / 'animated-export.json', outcome)
        consumer = module('coordinate_consumer', ROOT / 'tools/consume_material_coordinates_v051.py')
        result = consumer.compare_glb(source, samples, source_root, outcome['path'])
        save(output / 'independent-coordinate-consumer.json', result)
        if not result['passed']:
            raise AssertionError('Independent appearance GLB consumer failed: ' + str(result.get('failures')))
        # Removing just the new shader-coordinate layer yields an independent
        # geometric control through the ordinary compiler at two real poses.
        controls = []
        for index in (0, min(5, len(samples) - 1)):
            current = samples[index]
            prior = prepare_snapshot(before, source_root, time=current['time_seconds'])
            rows = []
            for a, b in zip(prior['entities'], current['snapshot']['entities']):
                for p, q in zip(active_geometry_parts(a), active_geometry_parts(b)):
                    ma, mb = _read(p, source_root), _read(q, source_root)
                    fa, fb = ma['faces'].reshape(-1), mb['faces'].reshape(-1)
                    exact = {key: np.array_equal(ma[key][fa], mb[key][fb]) for key in ('vertices', 'normals')}
                    rows.append({'entity_id': a['id'], 'part_id': p.get('id'), **exact})
                    if not all(exact.values()):
                        raise AssertionError('Shader appearance changed original posed geometry')
            controls.append({'time_seconds': current['time_seconds'], 'parts': rows})
        save(output / 'native-geometric-control.json', {'passed': True, 'samples': controls})
        bundle = service.call('project.bundle', {'path': str(output / 'character-appearance.imaginery.zip'), 'candidate_only': True})
        save(output / 'portable-export.json', bundle)
        archive = module('portable_archive', ROOT / 'tools/consume_asset_exports_v051.py')
        restored = output / 'portable-project'
        save(output / 'portable-restore.json', archive.restore_archive(Path(bundle['path']), restored))
        check_basis(output)
        return {'stage': 'numeric', 'passed': True, 'samples': len(samples), 'portable_project': str(restored)}
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--author', action='store_true')
    parser.add_argument('--predecessor', type=Path)
    parser.add_argument('--assets', type=Path)
    parser.add_argument('--render')
    parser.add_argument('--camera', choices=CAMERAS, default='front')
    parser.add_argument('--seconds', type=float, default=0.)
    parser.add_argument('--before', action='store_true')
    parser.add_argument('--portable', type=Path)
    parser.add_argument('--numeric', action='store_true')
    parser.add_argument('--clock', type=Path)
    parser.add_argument('--quick', action='store_true')
    args = parser.parse_args(); output = args.output.resolve()
    if args.author:
        result = author(args.predecessor.resolve(), args.assets.resolve(), output)
    elif args.render:
        result = render(output, args.render, args.camera, args.seconds, before=args.before,
            portable=args.portable.resolve() if args.portable else None,
            settings={**SETTINGS, 'width': 480, 'height': 600, 'spp': 24, 'batch_spp': 8} if args.quick else None)
    elif args.numeric:
        result = numeric(output, args.clock.resolve())
    else:
        parser.error('Select --author, --render or --numeric')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()

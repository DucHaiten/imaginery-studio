"""Consume the integrated editable character through native, GLB and ZIP paths.

Each invocation has a fresh evidence directory and a pinned application. The
independent decoders retain their own limits. Passing these checks is not a
claim of perceptual speech, photoreal character or complete Studio acceptance.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import time

import numpy as np

from imaginery.provenance import DependencyClosure, file_sha256, freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore, atomic_json
from imaginery.meshes import active_geometry_parts, effective_material_id


TOOLS = Path(__file__).resolve().parent
HELPERS = ('consume_material_coordinates_v051.py', 'consume_face_normal_v051.py',
           'qualify_character_hair_v051.py', 'consume_asset_exports_v051.py',
           'qualify_character_appearance_v051.py', 'compare_character_appearance_reopen_v051.py')
TIMES = [0., 512/22050, 1536/22050, .15, .25, .3395918367346939,
         .4618448979591837, .5705142857142858, .6, .7335183673469389,
         .8, .9236897959183674, 1.0731102040816327, 24832/22050,
         25344/22050, 1.25, 29952/22050, 1.371, 1.8]
SETTINGS = {'width': 640, 'height': 800, 'spp': 64, 'batch_spp': 1,
            'backend': 'mitsuba', 'device': 'cpu', 'threads': 2, 'seed': 183,
            'max_depth': 5, 'denoise': False, 'aov': False}


def save(path, value):
    path = Path(path)
    if path.exists(): raise FileExistsError('Keep earlier evidence and use a new output: '+str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def module(filename):
    spec = importlib.util.spec_from_file_location('refinement_'+Path(filename).stem, TOOLS/filename)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value)
    return value


def record(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size}


def begin(project, output, implementation):
    project, output, implementation = [Path(p).resolve() for p in (project, output, implementation)]
    expected = json.loads(implementation.read_text())['sha256']
    if implementation_hash() != expected: raise ValueError('Use the declared frozen application')
    if output.is_relative_to(project) or project.is_relative_to(output):
        raise ValueError('Evidence must be outside the authored project')
    output.mkdir(parents=True, exist_ok=False)
    source = json.loads((project/'project.json').read_text())
    inputs = [record(project/name) for name in ('project.json', 'history/undo.json') if (project/name).is_file()]
    assets = DependencyClosure(source, project).manifest()
    basis = {'application_sha256': expected, 'implementation_record': record(implementation),
             'producer': record(__file__), 'helpers': [record(TOOLS/name) for name in HELPERS],
             'source_files': inputs, 'source_assets': assets}
    save(output/'invocation.json', basis)
    return project, output, source, basis


def unchanged(basis):
    inputs = basis['source_files']+basis['source_assets']+[basis['producer'],basis['implementation_record']]+basis['helpers']
    return (implementation_hash() == basis['application_sha256'] and
            all(Path(r['path']).is_file() and file_sha256(r['path']) == r['sha256'] for r in inputs))


def native_fingerprints(snapshot, root):
    decoder = module('consume_face_normal_v051.py')
    shaders = module('compare_character_appearance_reopen_v051.py')
    result = {}
    for entity in snapshot['entities']:
        for part in active_geometry_parts(entity):
            key = json.dumps([entity['id'], part.get('id')], separators=(',', ':'))
            if key in result: raise ValueError('Duplicate compiled entity/part identity')
            vertices, faces, normals, uv = decoder._native_arrays(part, root)
            rows = {'positions': vertices[faces.reshape(-1)], 'normals': normals[faces.reshape(-1)],
                    'uv': uv[faces.reshape(-1)], 'world': decoder._native_world(snapshot, entity['id'])}
            material_id = effective_material_id(entity, part)
            # Raw prepared snapshots retain project-relative texture paths;
            # renderer captures normally replace them with absolute paths.
            # Resolve against the explicit project without changing either
            # snapshot's authored or compiled material record.
            material = copy.deepcopy(snapshot['materials'][material_id])
            for texture in material.get('textures', {}).values():
                if texture and isinstance(texture, dict):
                    texture['path'] = str((Path(root) / texture['path']).resolve())
            result[key] = {'triangle_corner_arrays': {name: {
                'shape': list(np.asarray(value).shape), 'dtype': str(np.asarray(value).dtype),
                'sha256': hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()}
                for name,value in rows.items()},
                'shader': shaders.shader(material)}
    return result


def numeric(project, output, implementation):
    project, output, source, basis = begin(project, output, implementation)
    service = None
    try:
        save(output/'clock.json', {'times_seconds': TIMES,
            'basis': 'Declared phoneme closures, ocular poses, vowel intervals and body end; no render-driven selection'})
        samples = []
        for index, seconds in enumerate(TIMES):
            snapshot = prepare_snapshot(source, project, time=seconds)
            save(output/'samples'/('snapshot-'+str(index).zfill(2)+'.json'), snapshot)
            samples.append({'time_seconds': seconds, 'snapshot': snapshot})
            print(json.dumps({'prepared': index+1, 'of': len(TIMES), 'time_seconds': seconds}), flush=True)
        service = StudioService(ProjectStore.open(project))
        exported = service.call('export.glb', {'path': str(output/'character-refinement.glb'),
            'export_mode': 'animated', 'candidate_only': True})
        save(output/'animated-export.json', exported)
        path = Path(exported['path'])
        coordinates = module('consume_material_coordinates_v051.py')
        attachments = module('qualify_character_hair_v051.py')
        parent = coordinates.compare_glb(source, samples, project, path,
                                         scope='parent_geometry_with_attachments')
        save(output/'independent-parent-consumer.json', parent)
        children = attachments.compare_attachments(source, samples, project, path)
        save(output/'independent-attachment-consumer.json', children)
        materials = attachments.compare_card_materials(source, samples[0]['snapshot'], project, path)
        save(output/'independent-material-consumer.json', materials)
        if not all(r['passed'] for r in (parent, children, materials)):
            raise AssertionError('Integrated source/GLB consumer failed; inspect retained reports')
        bundle = service.call('project.bundle', {'path': str(output/'character-refinement.imaginery.zip'),
                                                'candidate_only': True})
        save(output/'portable-export.json', bundle)
        restored = output/'portable-project'
        report = module('consume_asset_exports_v051.py').restore_archive(Path(bundle['path']), restored)
        save(output/'portable-restore.json', report)
        if not report['passed']: raise AssertionError('Portable archive verification failed')
        reopened = ProjectStore.open(restored).snapshot()
        alignment_checks = []
        for key, asset in reopened.get('media_assets', {}).items():
            if asset.get('alignment_path'):
                alignment_checks.append({'id': key, 'passed':
                    file_sha256(restored/asset['alignment_path']) == asset['alignment_sha256'] and
                    file_sha256(restored/asset['path']) == asset['sha256']})
        if not alignment_checks or not all(r['passed'] for r in alignment_checks):
            raise AssertionError('Portable speech reference identity failed')
        portable_rows = []
        for index in (6, 13, 17):
            current = samples[index]
            snapshot = prepare_snapshot(reopened, restored, time=current['time_seconds'])
            save(output/'portable-samples'/('snapshot-'+str(index).zfill(2)+'.json'), snapshot)
            original_parts = native_fingerprints(current['snapshot'], project)
            portable_parts = native_fingerprints(snapshot, restored)
            portable_rows.append({'time_seconds': current['time_seconds'],
                                  'passed': original_parts == portable_parts,
                                  'original': original_parts, 'portable': portable_parts})
        portable_local = all(Path(item['path']).resolve().is_relative_to(restored)
                             for item in DependencyClosure(reopened, restored).manifest())
        portable_geometry = {'passed': portable_local and all(r['passed'] for r in portable_rows),
                             'all_consumed_dependencies_local': portable_local, 'samples': portable_rows}
        save(output/'portable-native-consumer.json', portable_geometry)
        checks = {'independent_parent': parent['passed'], 'independent_children': children['passed'],
                  'independent_materials': materials['passed'], 'portable_speech_references': True,
                  'portable_archive': report['passed'], 'portable_native_equivalence': portable_geometry['passed'],
                  'original_source_and_producers_unchanged': unchanged(basis)}
        result = {'passed': all(checks.values()), 'checks': checks, 'sample_count': len(TIMES),
                  'portable_alignment_checks': alignment_checks, 'portable_project': str(restored),
                  'glb': record(path), 'archive': record(bundle['path']),
                  'visual_quality_accepted': False, 'product_accepted': False}
        save(output/'result.json', result)
        if not result['passed']: raise AssertionError('Source or producer changed during integrated consumption')
        return result
    except Exception as exc:
        save(output/'failure.json', {'type': type(exc).__name__, 'message': str(exc)})
        raise
    finally:
        if service is not None: service.manager.close()


def render(project, output, implementation, camera, seconds, quick=False):
    project, output, source, basis = begin(project, output, implementation)
    service = None
    try:
        capture = freeze_source(source, project, output/'observation-project/input')
        observation = output/'observation-project'
        save(observation/'project.json', capture['source'])
        save(output/'capture.json', {key: value for key,value in capture.items() if key != 'source'})
        service = StudioService(ProjectStore.open(observation))
        camera_value = module('qualify_character_appearance_v051.py').CAMERAS[camera]
        service.call('timeline.set', {'time': seconds})
        service.call('camera.set', camera_value)
        settings = {**SETTINGS, **({'width': 480, 'height': 600, 'spp': 32} if quick else {})}
        started = time.monotonic()
        job = service.call('render.start', {'settings': settings, 'wait': True, 'timeout': 900})
        save(output/'job.json', job)
        if job['status'] != 'completed': raise RuntimeError('Native refinement observation failed')
        frame = service.call('frame.observe', {'job_id': job['id']})
        shutil.copyfile(frame['image_path'], output/'frame.png')
        shutil.copyfile(Path(job['output_dir'])/'linear.exr', output/'linear.exr')
        native = job['result']
        checks = {'original_source_and_producers_unchanged': unchanged(basis),
                  'actual_threads': native['renderer']['thread_count'] == 2,
                  'request_honored': native['renderer']['thread_configuration']['request_honored'] is True}
        result = {'passed': all(checks.values()), 'checks': checks, 'source_path': str(project/'project.json'),
                  'source_sha256': basis['source_files'][0]['sha256'], 'time_seconds': seconds,
                  'camera': camera_value, 'settings': settings, 'job': job, 'frame': frame,
                  'elapsed_seconds': time.monotonic()-started,
                  'png_sha256': file_sha256(output/'frame.png'), 'exr_sha256': file_sha256(output/'linear.exr')}
        save(output/'native.json', result)
        if not result['passed']: raise AssertionError('Native settings or source preservation failed')
        return {'passed': True, 'image': str(output/'frame.png'), 'record': str(output/'native.json')}
    except Exception as exc:
        save(output/'failure.json', {'type': type(exc).__name__, 'message': str(exc)})
        raise
    finally:
        if service is not None: service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['numeric', 'render'])
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--implementation', type=Path, required=True)
    parser.add_argument('--camera', choices=['front','oblique','close'], default='front')
    parser.add_argument('--seconds', type=float, default=0.)
    parser.add_argument('--quick', action='store_true')
    args = parser.parse_args()
    result = (numeric(args.project,args.output,args.implementation) if args.operation == 'numeric' else
              render(args.project,args.output,args.implementation,args.camera,args.seconds,args.quick))
    print(json.dumps(result), flush=True)


if __name__ == '__main__': main()

"""Exercise surface smoothing through public source, render and video operations.

Each invocation keeps its producer/input identities and owns a fresh directory.
Original source and dependency bytes are checked again after the operation.
Numeric GLB/portable consumers are a separate, independently authored runner.
"""
from __future__ import annotations

import argparse
import copy
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import shutil
import time

from imaginery.provenance import DependencyClosure, file_sha256, freeze_source, implementation_hash, verify_retained
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def save(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain earlier output: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def record(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


def require(value, message):
    if not value:
        raise ValueError(message)


def begin(project, output, expected, package):
    project, output, package = (Path(p).resolve() for p in (project, output, package))
    require(implementation_hash() == expected, 'Application does not match the declared implementation')
    require(not output.is_relative_to(project) and not project.is_relative_to(output),
            'Use an observation directory separate from the authored source')
    output.mkdir(parents=True, exist_ok=False)
    source = ProjectStore.open(project).snapshot()
    basis = {'application_sha256': expected, 'producer': record(__file__),
             'source': record(project / 'project.json'),
             'dependencies': DependencyClosure(source, project).manifest(),
             'package': str(package)}
    save(output / 'invocation.json', basis)
    return project, output, package, source, basis


def preserved(basis):
    rows = [basis['producer'], basis['source'], *basis['dependencies']]
    checks = {'application_unchanged': implementation_hash() == basis['application_sha256'],
              'source_and_dependencies_unchanged': all(
                  Path(r['path']).is_file() and file_sha256(r['path']) == r['sha256'] for r in rows)}
    return {'passed': all(checks.values()), 'checks': checks}


def observation_copy(source, project, output):
    destination = output / 'observation-project'
    capture = freeze_source(source, project, destination / 'input')
    save(destination / 'project.json', capture['source'])
    save(output / 'capture.json', {k: v for k, v in capture.items() if k != 'source'})
    return destination, capture


def helper(package, name):
    path = package / 'tools' / name
    spec = importlib.util.spec_from_file_location('surface_smoothing_' + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, record(path)


def author(args):
    project, output, package, source, basis = begin(args.project, args.output, args.expected_app, args.package)
    service = None
    try:
        destination, capture = observation_copy(source, project, output)
        before = capture['source']
        save(output / 'before-source.json', before)
        reference = before['actor_attachments'][args.attachment]
        binding = json.loads((destination / reference['path']).read_text())
        request = {'attachment_id': args.attachment, 'levels': args.levels,
                   'profile': 'retained_makehuman_quads',
                   'expected_binding_identity': binding['identity'],
                   'expected_revision': before['revision']}
        service = StudioService(ProjectStore.open(destination))
        started = time.monotonic()
        result = service.call('actor.smooth_surface', request)
        service.call('project.save')
        after = service.store.snapshot()
        allowed = copy.deepcopy(before)
        old_entity = next(e for e in allowed['entities'] if e['id'] == binding['entity_id'])
        new_entity = next(e for e in after['entities'] if e['id'] == binding['entity_id'])
        old_entity['geometry'] = copy.deepcopy(new_entity['geometry'])
        allowed['actor_attachments'][args.attachment] = copy.deepcopy(after['actor_attachments'][args.attachment])
        allowed['revision'] = after['revision']
        checks = {'only_selected_geometry_binding_revision_changed': allowed == after,
                  'one_source_revision': after['revision'] == before['revision'] + 1,
                  'parent_actors_preserved': after['actors'] == before['actors'],
                  'materials_preserved': after['materials'] == before['materials'],
                  'timeline_preserved': after['timeline'] == before['timeline'],
                  'original_inputs_preserved': preserved(basis)['passed']}
        save(output / 'operation.json', {'operation': 'actor.smooth_surface', 'arguments': request,
                                         'result': result, 'elapsed_seconds': time.monotonic() - started})
        summary = {'schema': 'imaginery.surface-smoothing-public-author.v051',
                   'passed': all(checks.values()), 'checks': checks,
                   'project': str(destination), 'source': record(destination / 'project.json'),
                   'application_sha256': args.expected_app,
                   'source_revision': after['revision'], 'rendered': False,
                   'owned_writes': ['selected attachment geometry', 'selected binding', 'revision']}
        save(output / 'summary.json', summary)
        require(summary['passed'], 'Public smoothing changed protected source')
        return summary
    except Exception as error:
        save(output / 'failure.json', {'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        if service is not None:
            service.manager.close()


def render(args):
    project, output, package, source, basis = begin(args.project, args.output, args.expected_app, args.package)
    config = json.loads(args.config.read_text())
    require(isinstance(config.get('observations'), list) and config['observations'], 'Name at least one observation')
    save(output / 'configuration.json', {'source': record(args.config), 'configuration': config})
    camera_helper, camera_identity = helper(package, 'qualify_character_appearance_v051.py')
    save(output / 'camera-helper.json', camera_identity)
    service = None
    try:
        observation, capture = observation_copy(source, project, output)
        service = StudioService(ProjectStore.open(observation))
        rows = []
        for item in config['observations']:
            label, seconds = item['name'], float(item['time_seconds'])
            require(label and Path(label).name == label and label not in {r['name'] for r in rows}, 'Invalid repeated observation name')
            camera = camera_helper.CAMERAS[item['camera']]
            service.call('timeline.set', {'time': seconds})
            service.call('camera.set', camera)
            started = time.monotonic()
            job = service.call('render.start', {'settings': config['settings'], 'wait': True, 'timeout': 900})
            save(output / label / 'job.json', job)
            require(job['status'] == 'completed', 'Native render failed: ' + label)
            frame = service.call('frame.observe', {'job_id': job['id']})
            metadata = job['result']
            png, exr = output / label / 'frame.png', output / label / 'linear.exr'
            shutil.copyfile(frame['image_path'], png)
            shutil.copyfile(Path(job['output_dir']) / 'linear.exr', exr)
            settings = config['settings']
            checks = {'native_completed_finite': metadata['status'] == 'completed' and metadata['finite'] is True,
                      'threads_honored': metadata['renderer']['thread_count'] == settings['threads']
                          and metadata['renderer']['thread_configuration']['request_honored'] is True,
                      'dimensions': metadata['dimensions'] == [settings['width'], settings['height']],
                      'raw_native': metadata['settings']['denoise'] is False,
                      'original_inputs_preserved': preserved(basis)['passed'],
                      'camera_helper_preserved': record(camera_identity['path']) == camera_identity}
            row = {'name': label, 'time_seconds': seconds, 'camera': camera, 'checks': checks,
                   'passed': all(checks.values()), 'png': record(png), 'linear_exr': record(exr),
                   'native_metadata': record(Path(job['output_dir']) / 'frame.json'),
                   'snapshot': record(Path(job['output_dir']) / 'snapshot.json'),
                   'elapsed_seconds': time.monotonic() - started}
            save(output / label / 'receipt.json', row)
            rows.append(row)
            print(json.dumps({'observation': label, 'passed': row['passed'], 'seconds': row['elapsed_seconds']}), flush=True)
            require(row['passed'], 'Native settings or source preservation failed')
        summary = {'schema': 'imaginery.surface-smoothing-native-stills.v051',
                   'passed': all(r['passed'] for r in rows), 'application_sha256': args.expected_app,
                   'source': basis['source'], 'observations': rows,
                   'source_preservation': preserved(basis), 'visual_acceptance_claimed': False}
        save(output / 'summary.json', summary)
        return {'passed': summary['passed'], 'observations': len(rows), 'summary': str(output / 'summary.json')}
    except Exception as error:
        save(output / 'failure.json', {'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        if service is not None:
            service.manager.close()


def motion(args):
    project, output, package, source, basis = begin(args.project, args.output, args.expected_app, args.package)
    config = json.loads(args.config.read_text())
    settings = config['settings']
    count, fps = int(config['frame_count']), Fraction(str(settings['fps']))
    duration = Fraction(count, 1) / fps
    require(count > 1 and float(duration) == settings['duration'], 'Declared video clock is inconsistent')
    require(settings['reconstruction'] == 'r2' and settings['start'] == 0,
            'This motion consumer expects an original-clock R2 sequence')
    appearance, appearance_record = helper(package, 'qualify_character_appearance_v051.py')
    ocular, ocular_record = helper(package, 'qualify_ocular_region_v051.py')
    media, media_record = helper(package, 'consume_oral_media_v051.py')
    helper_records = [appearance_record, ocular_record, media_record]
    original_audio = Path(ocular.retained_audio(source, project)).resolve()
    audio_record = record(original_audio)
    save(output / 'configuration.json', {'source': record(args.config), 'configuration': config,
        'helpers': helper_records, 'original_audio': audio_record,
        'media_executables': {name: record(media.executable(name)) for name in ('ffmpeg', 'ffprobe')},
        'environment': {name: os.environ.get(name) for name in ('IMAGINERY_ROOT', 'PYTHONPATH',
            'OMP_NUM_THREADS', 'DRJIT_NUM_THREADS', 'IMAGINERY_FFMPEG', 'IMAGINERY_FFPROBE')}})
    service = None
    try:
        observation, capture = observation_copy(source, project, output)
        service = StudioService(ProjectStore.open(observation))
        service.call('camera.set', appearance.CAMERAS['front'])
        service.call('project.save')
        render_source = service.store.snapshot()
        protected = copy.deepcopy(capture['source'])
        protected['camera'] = copy.deepcopy(render_source['camera'])
        protected['revision'] = render_source['revision']
        require(render_source == protected, 'Motion setup changed fields outside camera and revision')
        save(output / 'render-source.json', render_source)
        started = time.monotonic()
        print(json.dumps({'stage': 'motion-start', 'frame_count': count, 'fps': str(fps),
                          'dimensions': [settings['width'], settings['height']]}), flush=True)
        result = service.call('export.video', {'path': str(output / 'r2-motion.mp4'),
            'settings': settings, 'wait': True, 'timeout': 7200})
        save(output / 'public-export.json', result)
        require(result['status'] in {'completed', 'candidate'}, 'R2 video export failed: ' + str(result.get('error')))
        sequence_path = output / 'r2-motion-frames' / 'sequence.json'
        sequence = json.loads(sequence_path.read_text())
        require(sequence['status'] == 'completed' and len(sequence['frames']) == count,
                'Actual native sequence does not match the requested count')
        video_path = Path(result.get('output_path') or result['result']['output_path']).resolve()
        audio = output / 'original-speech.wav'
        shutil.copyfile(original_audio, audio)
        require(file_sha256(audio) == audio_record['sha256'], 'Source speech changed during copying')
        mux = media.mux_audio(video_path, audio, output / 'r2-motion-speech.mp4', float(duration))
        save(output / 'media-consumer.json', mux)
        require(mux['passed'], 'Actual picture/audio consumer failed')
        decoded = mux['decoded_native_video']
        require(decoded['frame_count'] == count, 'Actual decoder frame count differs')
        import mitsuba as mi
        import numpy as np
        from PIL import Image
        frames = []
        for index, (row, presented) in enumerate(zip(sequence['frames'], decoded['frames'])):
            metadata_path = Path(row['metadata'])
            metadata = json.loads(metadata_path.read_text())
            snapshot_path = Path(metadata['paths']['snapshot'])
            snapshot = json.loads(snapshot_path.read_text())
            verify_retained(row['retained_compiled_manifest'])
            raw = np.array(mi.Bitmap(metadata['paths']['linear_exr']), dtype=np.float32)
            aov = np.array(mi.Bitmap(metadata['paths']['aov_exr']), dtype=np.float32)
            reconstruction = metadata['reconstruction']
            guides = reconstruction['guides']
            clock = Fraction(index, 1) / fps
            with Image.open(metadata['paths']['png']) as img:
                dimensions = list(img.size)
                img.verify()
            checks = {'source_clock': row['index'] == index and row['time'] == snapshot['timeline']['time'] == float(clock),
                'presentation_clock': Fraction(presented['pts']) * Fraction(presented['time_base']) == clock,
                'native_completed_finite': metadata['status'] == 'completed' and metadata['finite'] is True,
                'raw_values_finite': bool(np.isfinite(raw).all() and np.isfinite(aov).all()),
                'dimensions': dimensions == metadata['dimensions'] == [settings['width'], settings['height']],
                'raw_dimensions': list(raw.shape[:2]) == [settings['height'], settings['width']],
                'source_camera': metadata['camera'] == snapshot['camera'] == render_source['camera'],
                'render_threads': metadata['renderer']['thread_count'] == settings['threads']
                    and metadata['renderer']['thread_configuration']['request_honored'] is True,
                'beauty_footprint_guard': guides['beauty_normal_mismatch_guard']['applied'] is True,
                'source_deforming_parts': index == 0 or len(guides['deforming_correspondences']) == 18,
                'real_temporal_reuse': index == 0 or reconstruction['result']['temporal']['accepted_pixels'] > 0,
                'native_spatial_resolver': reconstruction['spatial_resolver']['algorithm'] == 'Intel Open Image Denoise RT',
                'spatial_output_excluded_from_history': reconstruction['spatial_resolver']['history_feedback'] is False,
                'sequence_png_matches': file_sha256(metadata['paths']['png']) == row['sha256']}
            frames.append({'index': index, 'time_seconds': float(clock), 'time_rational': str(clock),
                'passed': all(checks.values()), 'checks': checks, 'metadata': record(metadata_path),
                'snapshot': record(snapshot_path), 'raw_channels': int(raw.shape[2]), 'aov_channels': int(aov.shape[2]),
                'temporal': reconstruction['result']['temporal'],
                'deforming_parts': guides['deforming_correspondences'],
                'outputs': {key: record(metadata['paths'][key]) for key in
                    ('png', 'linear_exr', 'aov_exr', 'reconstructed_exr', 'motion_guides', 'raw_png', 'oidn_png')}})
        checks = {'all_frames_passed': all(r['passed'] for r in frames),
            'original_inputs_preserved': preserved(basis)['passed'],
            'observation_preserved': service.store.snapshot() == render_source,
            'helpers_preserved': all(record(r['path']) == r for r in helper_records),
            'native_r2': sequence['reconstruction']['mode'] == 'r2',
            'native_fps': Fraction(str(sequence['fps'])) == fps,
            'encoded_duration': decoded['duration_seconds'] == float(duration),
            'original_audio_preserved': record(original_audio) == audio_record,
            'actual_picture_audio_consumer': mux['passed']}
        verify_retained(capture['manifest_path'])
        summary = {'schema': 'imaginery.surface-smoothing-r2-motion.v051', 'passed': all(checks.values()),
            'checks': checks, 'source': basis['source'], 'application_sha256': args.expected_app,
            'settings': settings, 'frame_count': count, 'fps': str(fps), 'duration_rational': str(duration),
            'sequence': record(sequence_path), 'frames': frames, 'media_consumer': record(output / 'media-consumer.json'),
            'silent_video': record(video_path), 'speech_video': record(output / 'r2-motion-speech.mp4'),
            'elapsed_seconds': time.monotonic() - started, 'visual_acceptance_claimed': False,
            'scope': 'Actual CPU native source-clock motion, R2 correspondence and decoded picture/audio. Perceptual acting and final character quality remain separate.'}
        save(output / 'summary.json', summary)
        require(summary['passed'], 'Motion source, clock, reconstruction or native validation failed')
        return {'passed': True, 'frames': count, 'summary': str(output / 'summary.json')}
    except Exception as error:
        save(output / 'failure.json', {'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        if service is not None:
            service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['author', 'render', 'motion'])
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-app', required=True)
    parser.add_argument('--attachment', default='face-actor-scalp-hair')
    parser.add_argument('--levels', type=int, default=2)
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    result = {'author': author, 'render': render, 'motion': motion}[args.operation](args)
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()

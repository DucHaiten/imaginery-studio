"""Reconsume an immutable appearance observation under its actual conditions.

The original producer requested two threads and failed because every native
frame reported eight. This consumer keeps that failed obligation intact. It
independently verifies the retained source, images, clocks and audio at the
observed eight-thread condition. It makes no performance, thread forwarding,
visual acceptance or complete-product qualification claim.

Only a fresh output directory is written. The old producer, failure, frames,
reports and authored project are read without changes. Media decoding uses
the exact retained and hash-verified helper, never its current repository copy.
"""
from __future__ import annotations

import argparse
import ast
import copy
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np


SCHEMA = 'imaginery.character-appearance-motion-post-consumer.v051'
ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'face-actor'
COUNT, FPS, WIDTH, HEIGHT = 23, 12, 384, 480
REQUESTED_THREADS, OBSERVED_THREADS = 2, 8
HELPERS = {'render_character_appearance_motion_v051.py', 'qualify_character_appearance_v051.py',
           'qualify_ocular_region_v051.py', 'consume_oral_media_v051.py'}
PATH_KEYS = {'path', 'source_path', 'original_path', 'import_record', 'texture_path', 'mesh_path',
             'filename', 'hdr_path', 'manifest', 'alignment_path', 'recipe_path', 'preview', 'input_manifest'}
PATH_COLLECTIONS = {'textures', 'input_files', 'dependencies'}
PROVENANCE_ONLY = {'working_path', 'source_file', 'original_source_file', 'workflow'}


def digest(value, *, utf8=False):
    payload = json.dumps(value, sort_keys=True, ensure_ascii=not utf8,
                         separators=(',', ':'), allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def record(path):
    path = Path(path).resolve(strict=True)
    with path.open('rb') as stream:
        before = os.fstat(stream.fileno())
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
        after = os.fstat(stream.fileno())
    stamp = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if stamp(before) != stamp(after) or stamp(before) != stamp(path.stat()):
        raise ValueError('Observed input changed while being hashed: ' + str(path))
    return {'path': str(path), 'bytes': before.st_size, 'sha256': sha}


class Inputs:
    def __init__(self):
        self.records = {}

    def add(self, path, expected=None):
        path = Path(path).resolve(strict=True)
        key = str(path)
        actual = self.records.get(key)
        if actual is None:
            actual = record(path)
            self.records[key] = actual
        if expected is not None:
            if (actual['sha256'] != expected['sha256']
                    or 'bytes' in expected and actual['bytes'] != expected['bytes']
                    or 'path' in expected and Path(expected['path']).resolve() != path):
                raise ValueError('Retained input differs from its pinned record: ' + key)
        return actual

    def json(self, path, expected=None):
        self.add(path, expected)
        return json.loads(Path(path).read_text(encoding='utf-8'))

    def verify_unchanged(self):
        for before in self.records.values():
            if record(before['path']) != before:
                raise ValueError('Read-only post-consumer input changed: ' + before['path'])
        return True


def save(output, name, value):
    with (output / name).open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def within(path, root):
    path = Path(path).resolve()
    require(path.is_relative_to(root), 'Retained observation path escaped its root: ' + str(path))
    return path


def check_basis_identity(basis, implementation):
    require(basis['implementation_hash'] == implementation, 'A retained basis uses a different application')
    without_fingerprint = {key: value for key, value in basis.items() if key != 'fingerprint'}
    require(digest(without_fingerprint) == basis['fingerprint'], 'Retained basis fingerprint differs from its records')


def manifest(inputs, path, observation, implementation):
    path = within(path, observation)
    data = inputs.json(path)
    require(data.get('kind') == 'retained_dependency_manifest' and isinstance(data.get('files'), list),
            'Expected a complete retained dependency manifest')
    check_basis_identity(data['basis'], implementation)
    original = {row['path']: row for row in data['basis']['assets']}
    require(len(original) == len(data['basis']['assets']), 'Manifest basis repeats an original dependency')
    pairs = {}; targets = set()
    for row in data['files']:
        original_path = row['original_path']
        target = (path.parent / row['path'] if data.get('paths_relative_to') == 'manifest'
                  else Path(row['path'])).resolve()
        within(target, observation)
        require(original_path in original and original_path not in pairs and str(target) not in targets,
                'Retained manifest has missing, duplicate or foreign dependency ownership')
        inputs.add(target, {'sha256': row['sha256'], 'bytes': row['bytes']})
        pairs[original_path] = {'original': original[original_path],
                                'retained': {'path': str(target), 'sha256': row['sha256'], 'bytes': row['bytes']}}
        targets.add(str(target))
    require(set(pairs) == set(original), 'Retained manifest omits an original source dependency')
    return data, pairs


def relocation(value, root, pairs, *, inverse=False, parent_key=None):
    """Compare source structures after only their declared relocation changes.

    Expected paths and declared file hashes come from independently verified
    manifest pairs. No compiler, exporter or relocation producer is invoked.
    """
    lookup = {(row['retained'] if inverse else row['original'])['path']:
              (row['original'] if inverse else row['retained']) for row in pairs.values()}

    def reference(text):
        if not text or text.startswith('data:'):
            return None
        require('://' not in text, 'This retained consumer admits local source references only')
        path = Path(text)
        key = str((path if path.is_absolute() else root / path).resolve())
        require(key in lookup, 'Source reference is absent from its complete retained manifest: ' + key)
        return lookup[key]

    def visit(item, context=None):
        if isinstance(item, dict):
            if item.get('kind') == 'retained_dependency_manifest':
                result = copy.deepcopy(item)
                for row in result['files']:
                    wanted = reference(row['path'])
                    row.update(path=wanted['path'], sha256=wanted['sha256'], bytes=wanted['bytes'])
                return result
            result = {}
            for key, child in item.items():
                if key in PROVENANCE_ONLY:
                    result[key] = copy.deepcopy(child)
                elif isinstance(child, str) and (key in PATH_KEYS or context in PATH_COLLECTIONS):
                    wanted = reference(child)
                    result[key] = wanted['path'] if wanted else child
                else:
                    result[key] = visit(child, key)
            if isinstance(item.get('path'), str) and 'sha256' in item:
                wanted = reference(item['path'])
                if wanted:
                    result['sha256'] = wanted['sha256']
                    if 'bytes' in item:
                        result['bytes'] = wanted['bytes']
            return result
        if isinstance(item, list):
            return [visit(child, context) for child in item]
        if isinstance(item, str) and context in PATH_COLLECTIONS:
            wanted = reference(item)
            return wanted['path'] if wanted else item
        return copy.deepcopy(item)
    return visit(value, parent_key)


def source_hash(source):
    return digest({key: value for key, value in source.items() if key != 'selection'})


def snapshot_dependencies(snapshot, root, pairs):
    """Check actual captured references without inventing pre-capture labels.

    A closure records resolved original paths. It does not preserve whether
    every original occurrence used a relative or absolute spelling. The raw
    snapshot is instead bound by its prior file pin and the renderer's exact
    canonical JSON digest; all its declared dependencies must match this
    independently hash-verified complete retained closure.
    """
    retained = {row['retained']['path']: row['retained'] for row in pairs.values()}
    seen = set()

    def reference(text):
        if not text or text.startswith('data:'):
            return None
        require('://' not in text, 'Captured native snapshot contains a nonlocal dependency')
        path = Path(text)
        key = str((path if path.is_absolute() else root / path).resolve())
        require(key in retained, 'Captured snapshot dependency is absent from its complete closure: ' + key)
        seen.add(key)
        return retained[key]

    def visit(value, context=None):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in PROVENANCE_ONLY:
                    continue
                if isinstance(child, str) and (key in PATH_KEYS or context in PATH_COLLECTIONS):
                    expected = reference(child)
                    if key == 'path' and expected:
                        for hash_key in ('sha256', 'artifact_sha256'):
                            if value.get(hash_key) is not None:
                                require(value[hash_key] == expected['sha256'],
                                        'Captured snapshot file hash differs from its actual retained closure')
                        if 'bytes' in value:
                            require(value['bytes'] == expected['bytes'], 'Captured snapshot file extent changed')
                else:
                    visit(child, key)
        elif isinstance(value, list):
            for child in value:
                visit(child, context)
        elif isinstance(value, str) and context in PATH_COLLECTIONS:
            reference(value)
    visit(snapshot)
    require(bool(seen), 'Captured snapshot has no consumed dependency references')
    return len(seen)


def pinned_audio(source, root, inputs):
    actor = source['actors'][ACTOR]
    producer = source['face_performances'][actor['facial_composition']['performance_id']]['producer']
    seen = set()
    while 'audio' not in producer:
        require(id(producer) not in seen, 'Audio provenance contains a cycle')
        seen.add(id(producer)); producer = producer['prior_producer']
    reference = producer['audio']; path = Path(reference['path'])
    path = path if path.is_absolute() else root / path
    return inputs.add(path, {'sha256': reference['sha256']})


def retained_helpers(inputs, invocation, observation):
    expected = invocation['helpers']; found = {}
    require(set(expected) == HELPERS, 'Invocation helper set differs from the retained producer profile')
    for row in invocation['retained_helper_sources']:
        name = Path(row['source']['path']).name
        require(name in expected and name not in found and row['source'] == expected[name],
                'Retained helper has different source ownership')
        retained = row['retained']; path = within(retained['path'], observation / 'producer')
        inputs.add(path, retained)
        require(retained['sha256'] == row['source']['sha256'] and retained['bytes'] == row['source']['bytes'],
                'Retained helper differs from the exact source captured by the producer')
        found[name] = path
    require(set(found) == HELPERS, 'A pinned producer helper is absent')
    tree = ast.parse(found['render_character_appearance_motion_v051.py'].read_text())
    assignment = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == 'SETTINGS' for target in node.targets))
    require(isinstance(assignment, ast.Dict), 'Retained producer lacks literal renderer settings')
    value = next(value for key, value in zip(assignment.keys, assignment.values)
                 if isinstance(key, ast.Constant) and key.value == 'threads')
    require(ast.literal_eval(value) == REQUESTED_THREADS, 'The historical producer was relabeled with another thread request')
    return found


def load_media(path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('retained_appearance_motion_media', path)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def decode_rgb(executable, video):
    command = [str(executable), '-v', 'error', '-i', str(video), '-map', '0:v:0',
               '-vsync', '0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1']
    raw = subprocess.run(command, capture_output=True, check=True, timeout=120).stdout
    require(len(raw) == COUNT * WIDTH * HEIGHT * 3, 'Actual decoded RGB dimensions/count differ from the declared clip')
    return np.frombuffer(raw, dtype=np.uint8).reshape(COUNT, HEIGHT, WIDTH, 3), command


def consume(observation, output):
    from imaginery.provenance import implementation_hash
    from PIL import Image
    import mitsuba as mi

    observation = Path(observation).resolve(strict=True); output = Path(output).resolve()
    require(observation.is_dir(), 'Observation must be a retained directory')
    require(not output.exists(), 'Use a fresh post-consumer output directory')
    require(not output.is_relative_to(observation) and not observation.is_relative_to(output),
            'Post-consumer output must be separate from the preserved observation')
    inputs = Inputs(); invocation = inputs.json(observation / 'invocation.json')
    project = Path(invocation['source_project']).resolve(strict=True)
    require(not output.is_relative_to(project) and not project.is_relative_to(output),
            'Post-consumer output must be separate from the authored project')
    output.mkdir(parents=True)
    report = {'schema': SCHEMA, 'passed': False,
        'scope': 'Source, raw native images, rational clocks and audio under the observed eight-thread condition',
        'original_requested_configuration_passed': False, 'original_producer_status': 'failed_preserved',
        'performance_qualified': False, 'thread_routing_qualified': False,
        'visual_acceptance_claimed': False, 'product_accepted': False,
        'checks': {}, 'failures': [], 'observation': str(observation), 'output': str(output)}
    consumer_record = record(__file__)
    try:
        expected_app = invocation['implementation_sha256']
        require(implementation_hash() == expected_app, 'Current app differs from the retained observation implementation')
        retained_impl = inputs.json(invocation['retained_implementation']['path'], invocation['retained_implementation'])
        require(retained_impl.get('sha256', retained_impl.get('implementation_sha256')) == expected_app,
                'Pinned implementation document differs from the invoked app')
        helpers = retained_helpers(inputs, invocation, observation)
        require(retained_impl['producer_sha256'] == invocation['helpers']['qualify_character_appearance_v051.py']['sha256'],
                'Appearance authoring helper differs from the retained implementation document')
        save(output, 'invocation.json', {'consumer': consumer_record, 'observed_at_utc': datetime.now(timezone.utc).isoformat(),
            'observation_invocation': inputs.add(observation / 'invocation.json'),
            'implementation_sha256': expected_app, 'pinned_retained_helpers': {name: inputs.add(path) for name, path in helpers.items()},
            'requested_threads': REQUESTED_THREADS, 'observed_threads': OBSERVED_THREADS,
            'original_reports_will_be_preserved': True, 'rendering_performed': False})
        prior = inputs.json(observation / 'native-frame-verification.json')
        failure = inputs.json(observation / 'failure.json')
        require(prior['passed'] is False and len(prior['frames']) == COUNT,
                'Expected the preserved failed 23-frame producer report')
        require({key for key, okay in prior['checks'].items() if not okay} == {'all_native_frames'},
                'Original producer failed a separate image/clock condition')
        require(all({key for key, okay in row['checks'].items() if not okay} == {'threads'}
                    and row['passed'] is False for row in prior['frames']),
                'Original per-frame failure is not limited to the thread request')
        require(failure['type'] == 'AssertionError' and failure['implementation_sha256'] == expected_app
                and failure['original_files_unchanged'] is True, 'Historical failure record differs from this observation')
        capture = inputs.json(observation / 'capture.json')
        old_preservation = inputs.json(observation / 'observation-preservation.json')
        require(old_preservation['passed'] is True and all(old_preservation['checks'].values()),
                'Historical source preservation did not pass')
        for row in invocation['source_files'] + invocation['source_assets']:
            inputs.add(row['path'], row)
        require({Path(row['path']).name for row in invocation['source_files']} == {'project.json', 'undo.json'},
                'Invocation lacks the complete project and history source pins')
        source = inputs.json(project / 'project.json')
        observation_project = within(invocation['observation_project'], observation)
        rendered = inputs.json(observation / 'render-source.json')
        current_observation = inputs.json(observation_project / 'project.json')
        require(rendered == current_observation, 'Observation project changed after the recorded render source')
        captured, pairs = manifest(inputs, capture['manifest_path'], observation, expected_app)
        require(captured['basis'] == capture['basis'] and capture['basis']['assets'] == invocation['source_assets']
                and source_hash(source) == capture['basis']['source_hash'],
                'Capture is not based on the pinned current authored project and assets')
        expected_rendered = relocation(source, project, pairs)
        expected_rendered['seed'] = invocation['observation_seed']
        expected_rendered['camera'].update(invocation['camera'])
        expected_rendered['revision'] += 2
        require(expected_rendered == rendered, 'Observation source differs beyond exact relocation, camera, seed and two revisions')
        require(source['timeline'] == invocation['source_timeline'] == rendered['timeline'],
                'Authored timeline was changed or retimed')
        video = inputs.json(observation / 'video-export.json')
        job_dir = within(video['output_dir'], observation_project)
        job = inputs.json(job_dir / 'job.json')
        requested = inputs.json(job_dir / 'requested_source.json')
        job_source = inputs.json(job_dir / 'source.json')
        job_manifest, job_pairs = manifest(inputs, job['input_manifest'], observation, expected_app)
        require(requested == rendered and job_source == relocation(rendered, observation_project, job_pairs),
                'Actual native job source is not the exact retained observation')
        require(job['basis'] == job['input_basis'] == job_manifest['basis']
                and source_hash(rendered) == job['basis']['source_hash'],
                'Actual job input basis differs from its captured source')
        require(job['id'] == video['id'] and job['kind'] == video['kind'] == 'export.video'
                and job['status'] == video['status'] and job['status'] in ('completed', 'candidate')
                and job.get('error') is None and job.get('finished_at') is not None,
                'Actual native export job did not finish on the recorded input')
        settings = invocation['settings']
        require(job['settings'] == video['settings'] == settings and settings['threads'] == REQUESTED_THREADS,
                'Historical job and invocation no longer retain the two-thread request')
        wanted_settings = {'width': WIDTH, 'height': HEIGHT, 'spp': 24, 'batch_spp': 8,
            'backend': 'mitsuba', 'device': 'cpu', 'seed': 183, 'max_depth': 5, 'denoise': False,
            'aov': False, 'duration': float(Fraction(COUNT, FPS)), 'fps': FPS, 'start': 0.,
            'keep_linear': True, 'reconstruction': 'off', 'temporal_samples': 1, 'shutter': 0., 'warmup_frames': 0}
        require(all(settings.get(key) == value for key, value in wanted_settings.items()),
                'Native motion request differs from its declared image/clock profile')
        sequence_path = observation / 'native-front-frames' / 'sequence.json'
        sequence = inputs.json(sequence_path, prior['sequence'])
        require(sequence['status'] == 'completed' and sequence['completed_frames'] == sequence['frame_count'] == COUNT
                and len(sequence['frames']) == COUNT, 'Native sequence is incomplete')
        require(sequence['frames'] == video['frames'] == job['result']['frames'],
                'Sequence and actual job contain different frames')
        require(sequence['source_hash'] == job['basis']['source_hash'] == video['source_hash'],
                'Native sequence names a different retained source')
        require(sequence['settings']['threads'] == REQUESTED_THREADS,
                'The sequence was relabeled with the observed thread count')
        require(sequence['reconstruction']['mode'] == 'off' and sequence['motion_blur']['applied'] is False
                and sequence['fps'] == FPS and sequence['source_start_seconds'] == 0
                and sequence['duration_seconds'] == float(Fraction(COUNT, FPS))
                and sequence['dimensions'] == [WIDTH, HEIGHT], 'Native sequence changed its raw image/clock settings')
        require(sequence['implementation'] == video['implementation'] == job['result']['implementation'],
                'Actual sequence implementation records differ')
        for relative, sha in sequence['implementation'].items():
            path = ROOT / relative if relative.startswith('runtime/') else ROOT / 'app' / 'imaginery' / relative
            require(path.resolve().is_relative_to(ROOT), 'Application implementation path escaped the repository')
            inputs.add(path, {'sha256': sha})
        source_report = {'passed': True, 'checks': {'original_project_and_history_pins': True,
            'all_original_assets_pinned': True, 'capture_complete_and_verified': True,
            'observation_only_camera_seed_and_revision_changes': True, 'entire_timeline_exact': True,
            'actual_job_source_relocation_exact': True, 'actual_job_input_basis_exact': True,
            'retained_helpers_exact': True, 'historical_thread_request_preserved': True},
            'original_source_files': invocation['source_files'], 'original_asset_count': len(invocation['source_assets']),
            'capture_dependency_count': len(pairs), 'job_dependency_count': len(job_pairs),
            'original_timeline': source['timeline'], 'implementation_sha256': expected_app}
        save(output, 'source-preservation.json', source_report)
        old_media = inputs.json(observation / 'media-consumer.json')
        require(old_media['passed'] is True and all(old_media['checks'].values()), 'Historical media consumer did not pass')
        native = within(video['output_path'], observation)
        mux = observation / 'native-front-speech-review.mp4'; wav = observation / 'original-speech.wav'
        inputs.add(native, old_media['native_video']); inputs.add(mux, old_media['mux']); inputs.add(wav, old_media['source_wav'])
        require(inputs.add(native)['sha256'] == video['sha256'] == sequence['sha256'] == job['result']['sha256'],
                'Native MP4 differs from the actual job result')
        inputs.add(invocation['original_speech']['path'], invocation['original_speech'])
        audio_records = [pinned_audio(source, project, inputs), pinned_audio(rendered, observation_project, inputs),
                         pinned_audio(job_source, observation_project, inputs), inputs.add(wav)]
        require(all(row['sha256'] == invocation['original_speech']['sha256']
                    and row['bytes'] == invocation['original_speech']['bytes'] for row in audio_records),
                'An original or captured speech WAV changed')
        media = load_media(helpers['consume_oral_media_v051.py'])
        for name, expected in invocation['media_executables'].items():
            require(Path(media.executable(name)).resolve() == Path(expected['path']).resolve(),
                    'Actual media decoder differs from its pinned executable')
            inputs.add(expected['path'], expected)
        fresh_media = media.compare_mux(native, wav, mux)
        require(fresh_media['passed'] is True and all(fresh_media['checks'].values()), 'Fresh media decoder or audio correspondence failed')
        require(fresh_media['decoded_native_video'] == old_media['decoded_native_video']
                and fresh_media['decoded_review_video'] == old_media['decoded_review_video']
                and fresh_media['decoded_pcm_correspondence'] == old_media['decoded_pcm_correspondence'],
                'Actual decoded pixels, presentation times or audio changed since the preserved media report')
        save(output, 'media-consumer.json', fresh_media)
        decoded = fresh_media['decoded_native_video']
        require(decoded['frame_count'] == COUNT and [decoded['width'], decoded['height']] == [WIDTH, HEIGHT]
                and decoded['duration_seconds'] == float(Fraction(COUNT, FPS)), 'Decoded video dimensions or extent differ')
        rgb, decode_command = decode_rgb(invocation['media_executables']['ffmpeg']['path'], native)
        frame_rows = []; closure_count = 0
        validation = sequence['media_validation']
        require(validation['status'] == 'passed' and validation['encoded_sha256'] == inputs.add(native)['sha256']
                and validation['max_encoding_mae'] == 16 and len(validation['frames']) == COUNT,
                'Preserved encoding integrity record changed')
        for index, (row, presented, previous) in enumerate(zip(sequence['frames'], decoded['frames'], prior['frames'])):
            clock = Fraction(index, FPS); seed = (183 + index * 104729) & 0xffffffff
            for name in ('native_png', 'original_native_png', 'linear_exr', 'metadata', 'snapshot', 'compiled_closure'):
                pinned = previous[name]; inputs.add(within(pinned['path'], observation), pinned)
            metadata_path = within(row['metadata'], observation)
            require(str(metadata_path) == previous['metadata']['path'], 'Frame metadata ownership changed')
            metadata = inputs.json(metadata_path)
            snapshot_path = within(metadata['paths']['snapshot'], observation)
            snapshot = inputs.json(snapshot_path)
            closure_path = within(row['retained_compiled_manifest'], observation)
            compiled, compiled_pairs = manifest(inputs, closure_path, observation, expected_app)
            closure_count += 1
            reference_count = snapshot_dependencies(snapshot, observation_project, compiled_pairs)
            png = sequence_path.parent / ('frame_' + str(index).zfill(6) + '.png')
            source_png = within(metadata['paths']['png'], observation)
            exr = within(metadata['paths']['linear_exr'], observation)
            require(str(snapshot_path) == previous['snapshot']['path'] and str(exr) == previous['linear_exr']['path']
                    and str(source_png) == previous['original_native_png']['path']
                    and str(closure_path) == previous['compiled_closure']['path'], 'Actual native frame paths changed ownership')
            with Image.open(png) as image:
                pixels = np.asarray(image.convert('RGB')).copy(); dimensions = list(image.size)
            linear = np.asarray(mi.Bitmap(str(exr)))
            error = float(np.abs(rgb[index].astype(np.int16) - pixels.astype(np.int16)).mean())
            native_settings = metadata['settings']; renderer = metadata['renderer']
            frame_checks = {'index': row['index'] == previous['index'] == index,
                'source_time': row['time'] == snapshot['timeline']['time'] == float(clock),
                'presentation_time': Fraction(presented['pts']) * Fraction(presented['time_base']) == clock,
                'invocation_sample_clock': invocation['sample_clock'][index] == {'index': index,
                    'source_time_rational': str(clock), 'source_time_seconds': float(clock)},
                'png_identity': inputs.add(png)['sha256'] == row['sha256'] == inputs.add(source_png)['sha256'],
                'native_completed_finite': metadata['status'] == 'completed' and metadata['finite'] is True,
                'camera': row['camera'] == metadata['camera'] == snapshot['camera'] == rendered['camera'],
                'normal_correction_binding': snapshot['actors'][ACTOR]['normal_correction']['identity']
                    == rendered['actors'][ACTOR]['normal_correction']['identity'] == prior['normal_correction_identity'],
                'dimensions': metadata['dimensions'] == dimensions == [WIDTH, HEIGHT],
                'raw_settings': all(native_settings.get(key) == value for key, value in
                    {'width': WIDTH, 'height': HEIGHT, 'spp': 24, 'batch_spp': 8, 'max_depth': 5,
                     'denoise': False, 'backend': 'mitsuba', 'device': 'cpu', 'aov': False}.items()),
                'native_seed': native_settings['seed'] == previous['native_seed'] == seed,
                'observed_native_threads': renderer['thread_count'] == OBSERVED_THREADS,
                'requested_threads_missing_in_native_settings': 'threads' not in native_settings,
                'renderer_source_identity': renderer['implementation_sha256'] == sequence['implementation']['renderer.py'],
                'snapshot_content_identity': metadata['snapshot_sha256'] == digest(snapshot, utf8=True),
                'captured_snapshot_dependency_pins': True,
                'linear_exr_dimensions': linear.ndim == 3 and list(linear.shape[:2]) == [HEIGHT, WIDTH] and linear.shape[2] in (3, 4),
                'linear_exr_finite': bool(np.isfinite(linear).all()),
                'decoded_rgb_identity': hashlib.sha256(rgb[index].tobytes()).hexdigest() == presented['rgb_sha256']
                    == previous['decoded_rgb_sha256'] == validation['frames'][index]['decoded_rgb_sha256'],
                'encoded_png_correspondence': error <= 16
                    and validation['frames'][index]['source_png_sha256'] == inputs.add(png)['sha256']
                    and abs(error - validation['frames'][index]['mean_absolute_error_8bit']) <= .000000000001,
                'original_failed_thread_obligation_preserved': previous['checks']['threads'] is False,
            }
            frame_rows.append({'index': index, 'source_time_rational': str(clock), 'source_time_seconds': float(clock),
                'presentation_pts': presented['pts'], 'presentation_time_base': presented['time_base'],
                'requested_threads': REQUESTED_THREADS, 'actual_native_threads': renderer['thread_count'],
                'request_honored': False, 'native_seed': seed, 'checks': frame_checks,
                'passed_under_observed_conditions': all(frame_checks.values()),
                'native_png': inputs.add(png), 'linear_exr': inputs.add(exr), 'metadata': inputs.add(metadata_path),
                'snapshot': inputs.add(snapshot_path), 'compiled_closure': inputs.add(closure_path),
                'compiled_dependencies': len(compiled_pairs), 'direct_snapshot_dependencies': reference_count,
                'encoded_png_mean_absolute_error_8bit': error})
            require(all(frame_checks.values()), 'Frame ' + str(index) + ' failed: ' + ', '.join(k for k, v in frame_checks.items() if not v))
            if (index + 1) % 6 == 0 or index + 1 == COUNT:
                print(json.dumps({'stage': 'retained-frames-verified', 'completed': index + 1, 'total': COUNT,
                                  'observed_threads': OBSERVED_THREADS, 'request_honored': False}), flush=True)
        require(invocation['frame_count'] == COUNT and invocation['nominal_duration_rational'] == str(Fraction(COUNT, FPS))
                and invocation['last_actual_sample_rational'] == str(Fraction(COUNT - 1, FPS))
                and Fraction(COUNT - 1, FPS) >= Fraction(invocation['requested_motion_duration_rational']),
                'Declared source extent is not covered by the actual rational frame clock')
        native_report = {'passed_under_observed_conditions': True, 'frame_count': COUNT, 'fps': FPS,
            'nominal_duration_rational': str(Fraction(COUNT, FPS)), 'last_sample_rational': str(Fraction(COUNT - 1, FPS)),
            'requested_threads': REQUESTED_THREADS, 'observed_threads': OBSERVED_THREADS, 'request_honored': False,
            'compiled_closures_verified': closure_count, 'frames': frame_rows, 'rgb_decode_command': decode_command,
            'snapshot_identity': 'Exact renderer canonical JSON digest, preserved raw snapshot file SHA256, and every declared dependency pinned to its complete retained closure',
            'pre_capture_compiled_json_hash_reconstruction_claimed': False,
            'visual_acceptance_claimed': False, 'performance_qualified': False, 'thread_routing_qualified': False}
        save(output, 'native-frames.json', native_report)
        obligation = {'schema': 'imaginery.character-appearance-thread-request-obligation.v051',
            'status': 'failed', 'request_honored': False, 'requested_threads': REQUESTED_THREADS,
            'observed_native_thread_counts': sorted({row['actual_native_threads'] for row in frame_rows}),
            'affected_frames': COUNT, 'native_settings_threads_present': False,
            'original_producer_report': inputs.add(observation / 'native-frame-verification.json'),
            'original_failure': inputs.add(observation / 'failure.json'),
            'retained_original_producer': inputs.add(helpers['render_character_appearance_motion_v051.py']),
            'known_defect': 'The export request and sequence declare two threads, but native settings omit threads and the renderer reports eight.',
            'disposition': 'Retained as a failed request-honoring obligation. This post-consumer qualifies only source/media integrity under the observed condition.',
            'thread_routing_qualified': False, 'performance_qualified': False, 'original_report_changed': False}
        save(output, 'thread-request-obligation.json', obligation)
        require(implementation_hash() == expected_app, 'Application changed during the read-only post-consumption')
        inputs.verify_unchanged()
        require(record(__file__) == consumer_record, 'Post-consumer code changed while running')
        save(output, 'input-manifest.json', {'files': [inputs.records[key] for key in sorted(inputs.records)],
            'verified_before_and_after': True, 'retained_inputs_modified': False})
        report['checks'] = {'source_project_and_all_assets_exact': True, 'pinned_producer_helpers_exact': True,
            'historical_failure_and_reports_unchanged': True, 'all_raw_png_and_exr_verified': True,
            'all_compiled_closures_verified': True, 'rational_source_and_presentation_clocks_exact': True,
            'actual_native_mp4_and_raw_png_correspondence': True, 'original_wav_exact': True,
            'fresh_decoded_mux_pixels_pts_and_audio_passed': True, 'observed_eight_threads_reported': True,
            'two_thread_request_obligation_remains_failed': True, 'all_read_inputs_unchanged': True,
            'application_identity_unchanged': True}
        report.update(passed=True, observed_conditions_verified=True, consumer=consumer_record,
            implementation_sha256=expected_app, requested_threads=REQUESTED_THREADS, observed_native_threads=OBSERVED_THREADS,
            frame_count=COUNT, fps=FPS, source_asset_count=len(invocation['source_assets']),
            compiled_closures_verified=closure_count, verified_input_files=len(inputs.records),
            original_request_obligation=obligation,
            native_video=inputs.add(native), speech_review_video=inputs.add(mux), original_speech=inputs.add(wav),
            maximum_encoded_png_mean_absolute_error_8bit=max(row['encoded_png_mean_absolute_error_8bit'] for row in frame_rows),
            audio_sample_offset=fresh_media['decoded_pcm_correspondence']['peak_delay_samples'],
            reports={name: record(output / name) for name in ('source-preservation.json', 'native-frames.json',
                'media-consumer.json', 'thread-request-obligation.json', 'input-manifest.json')})
        save(output, 'postcheck.json', report)
        print(json.dumps({'passed_under_observed_conditions': True, 'frames': COUNT,
            'requested_threads': REQUESTED_THREADS, 'observed_threads': OBSERVED_THREADS, 'request_honored': False,
            'source_and_media_preserved': True, 'report': str(output / 'postcheck.json')}), flush=True)
        return report
    except BaseException as error:
        report['failures'].append({'type': type(error).__name__, 'reason': str(error)})
        if not (output / 'postcheck.json').exists():
            save(output, 'postcheck.json', report)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observation', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    consume(args.observation, args.output)


if __name__ == '__main__':
    main()

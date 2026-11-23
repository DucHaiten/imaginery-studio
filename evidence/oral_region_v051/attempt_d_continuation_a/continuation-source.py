"""Separate post-video follow-on over immutable failed D native evidence."""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
PARENT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_d')
OUTPUT = PARENT.with_name('attempt_d_continuation_a')
EXPECTED = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
PARENT_QUALIFIER = '2821bab7d2025d2f6f6de1ef5659bccd919fcf469df20657f6ba2a4644033a96'
MEDIA = Path('/workspace/scratch/fd1dccedd6db/oral_media_followon_work/tools/consume_oral_media_v051.py')
sys.path.insert(0, str(ROOT / 'app')); sys.path.insert(1, str(ROOT / 'runtime/python'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


q = load('frozen_oral_2821', ROOT / 'tools/qualify_oral_region_v051.py')
media = load('oral_ffmpeg_follow_on', MEDIA)


def record(path):
    return media.record(path)


def read(name):
    return json.loads((PARENT / name).read_text())


def write(name, data):
    q.retain(OUTPUT / name, data)


def run():
    assert q.implementation_hash() == EXPECTED
    assert q.file_sha256(q.__file__) == PARENT_QUALIFIER
    assert not (PARENT / 'summary.json').exists()
    assert read('runner-result.json')['exit_code'] == 1
    OUTPUT.mkdir(exist_ok=False)
    shutil.copy2(__file__, OUTPUT / 'continuation-source.py')
    shutil.copy2(MEDIA, OUTPUT / 'media-consumer-source.py')
    names = ['contract.json', 'authored-source.json', 'clock.json', 'sample-measurements.json',
             'video-export.json', 'consumers.json', 'runner-result.json', 'public-speech-to-face.json',
             'qualification-source.py', 'qualification-code/basis.json', 'native-continuous.mp4', 'public-speech.wav']
    parent_inputs = {name: record(PARENT / name) for name in names}
    original_files = {str(path.relative_to(PARENT)): record(path) for path in sorted(PARENT.rglob('*')) if path.is_file()}
    write('parent-inventory.json', {'parent_attempt': str(PARENT), 'files': original_files,
        'summary_absent': True, 'scope': 'Original settled D bytes before this separate follow-on'})
    write('contract.json', {'schema': 'imaginery.oral-post-video-follow-on-contract.v051',
        'scope': 'post_video_follow_on', 'implementation_hash': EXPECTED,
        'parent_attempt': str(PARENT), 'parent_inputs': parent_inputs,
        'script': record(OUTPUT / 'continuation-source.py'), 'media_consumer': record(MEDIA),
        'parent_qualifier_sha256': PARENT_QUALIFIER, 'native_video_rendered_in_this_run': False,
        'original_parent_summary_absent': True})
    timing, measurements, source = read('clock.json'), read('sample-measurements.json'), read('authored-source.json')
    write('clock.json', timing)
    mux = media.mux_audio(PARENT / 'native-continuous.mp4', PARENT / 'public-speech.wav',
        OUTPUT / 'native-speech-review.mp4', timing['video_duration_seconds'])
    write('speech-review-mux.json', mux)
    if not mux['passed']:
        raise AssertionError('Actual follow-on media checks failed: ' + str(mux['checks']))
    project = OUTPUT / 'project'; shutil.copytree(PARENT / 'project', project)
    copied = []
    for path in sorted((PARENT / 'project').rglob('*')):
        if path.is_file():
            relative = path.relative_to(PARENT / 'project'); expected = original_files['project/' + str(relative)]
            actual = record(project / relative)
            assert (actual['bytes'], actual['sha256']) == (expected['bytes'], expected['sha256'])
            copied.append({'path': str(relative), 'bytes': actual['bytes'], 'sha256': actual['sha256']})
    write('project-copy.json', {'source': str(PARENT / 'project'), 'destination': str(project),
        'exact_regular_files': copied, 'count': len(copied), 'all_files_match': True})
    service = q.StudioService(q.ProjectStore.open(project))
    try:
        current = service.store.snapshot(); write('copied-authoritative-source.json', current)
        assert current['actors'] == source['actors']
        service.call('timeline.set', {'time': timing['return_seconds']})
        service.call('camera.set', q.CAMERAS['context'])
        bundle = service.call('project.bundle', {'path': str(OUTPUT / 'oral-region.imaginery.zip'), 'candidate_only': True})
        write('bundle.json', bundle)
    finally:
        service.manager.close()
    archive = q.module('oral_follow_on_archive', 'consume_asset_exports_v051.py')
    restored = OUTPUT / 'portable-project'
    write('portable-archive.json', archive.restore_archive(Path(bundle['path']), restored))
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')]))
    command = [sys.executable, str(Path(q.__file__).resolve()), '--worker', str(restored),
        '--output', str(OUTPUT), '--expected-implementation', EXPECTED]
    write('portable-command.json', {'command': command, 'cwd': str(restored),
        'PYTHONPATH': environment['PYTHONPATH'], 'frozen_worker_script': record(Path(q.__file__))})
    with (OUTPUT / 'portable-worker.log').open('w') as log:
        result = subprocess.run(command, cwd=restored, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=600)
    if result.returncode:
        raise AssertionError('Fresh follow-on portable worker failed: ' + str(result.returncode))
    portable = json.loads((OUTPUT / 'portable-result.json').read_text())
    speech, bound, consumed = read('public-speech-to-face.json'), read('oral-bind.json'), read('consumers.json')
    peak = next(row for row in measurements if row['time_seconds'] == timing['open_seconds'])
    visible = {role: sum(peak[view]['hit_counts_by_part'][part] for view in ('front_visibility', 'oblique_visibility')) > 0
        for role, part in [('upper_teeth', 'oral-upper-teeth'), ('lower_teeth', 'oral-lower-teeth'), ('tongue', 'oral-tongue')]}
    checks = {'public_speech_consumes_stored_binding': speech['performance']['producer']['oral_binding_id'] == bound['oral_region']['id'],
        'actual_opening_exposes_upper_lower_and_tongue': all(visible.values()),
        'native_protected_positions': all(row['protected_position_max_m'] == 0 for row in measurements),
        'native_protected_normals': all(row['protected_normal_component_max'] == 0 for row in measurements),
        'all_34_lining_transition_triangles': next(row['transition_faces'] for row in measurements[0]['parts'] if row['role'] == 'lining') == 34,
        'genuine_interior_time': timing['interior_seconds'] != timing['open_seconds'],
        'uniform_video_records_open': timing['uniform_video_open_frames'] >= 2 and timing['uniform_video_max_open_weight'] >= .5,
        'independent_geometry': consumed['geometry']['passed'], 'independent_material': consumed['material']['passed'],
        'independent_oral': consumed['oral']['passed'], 'portable_geometry': portable['consumers']['geometry']['passed'],
        'portable_material': portable['consumers']['material']['passed'], 'portable_oral': portable['consumers']['oral']['passed'],
        'portable_clock_exact': portable['clock'] == timing, 'fresh_portable_interpreter': portable['worker_pid'] != os.getpid(),
        'implementation_unchanged': q.implementation_hash() == EXPECTED == portable['implementation_hash']}
    import mitsuba as mi
    comparisons = {}
    for label, a, b in [('return', PARENT / 'rest-front.exr', PARENT / 'return-front.exr'),
        ('portable_return', PARENT / 'return-front.exr', OUTPUT / 'portable-front.exr'),
        ('portable_interior', PARENT / 'interior-mouth.exr', OUTPUT / 'portable-interior-mouth.exr')]:
        error = q.np.abs(q.np.asarray(mi.Bitmap(str(a))) - q.np.asarray(mi.Bitmap(str(b))))
        comparisons[label] = {'mean': float(error.mean()), 'max': float(error.max())}
        checks[label + '_raw_frame'] = error.mean() <= .00002 and error.max() <= .003
    unchanged = all(record(PARENT / name) == value for name, value in original_files.items())
    original_code = read('qualification-code/basis.json')['inputs']
    additional = {'actual_media_consumer': mux['passed'], 'copied_authoritative_actor_identity': current['actors'] == source['actors'],
        'parent_files_unchanged': unchanged, 'original_parent_summary_remains_absent': not (PARENT / 'summary.json').exists(),
        'frozen_parent_code_inputs_unchanged': all(q.file_sha256(ROOT / name) == checksum for name, checksum in original_code.items())}
    checks.update(additional)
    summary = {'schema': 'imaginery.oral-post-video-follow-on.v051', 'scope': 'post_video_follow_on',
        'passed': all(checks.values()), 'checks': checks, 'inherited_native_checks': list(checks)[:10],
        'follow_on_checks': list(additional), 'parent_attempt': str(PARENT), 'parent_inputs': parent_inputs,
        'parent_qualifier_sha256': PARENT_QUALIFIER, 'original_parent_summary_absent': True,
        'script_sha256': record(OUTPUT / 'continuation-source.py')['sha256'], 'implementation_hash': EXPECTED,
        'media_consumer': record(MEDIA), 'clock': timing, 'raw_comparisons': comparisons,
        'original_normal_measurements_preserved': True, 'native_video_rendered_in_this_run': False,
        'visual_acceptance': 'pending_actual_observer', 'final_character_acceptance': False, 'natural_speech_acceptance': False}
    write('summary.json', summary)
    print(json.dumps({'completed': True, 'summary_passed': summary['passed'],
        'failed_checks': [key for key, value in checks.items() if not value], 'summary': record(OUTPUT / 'summary.json')}, indent=2))
    return summary


if __name__ == '__main__':
    run()

"""Continue an interrupted frozen ocular qualification without replacing its evidence.

The original qualifier and authored application stay unchanged. Each stage has
its own immutable receipt. Native video resumes through StudioService's public
export.video route under a new current resource lineage and the renderer verifies every retained frame identity.
Visual acceptance is deliberately left to an actual observer.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'runtime/python')]

from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_once(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Retain the previous receipt: ' + str(path))
    atomic_json(path, value)


def identity(path):
    path = Path(path).resolve()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}


def module(name):
    spec = importlib.util.spec_from_file_location('ocular_continuation_' + name, ROOT / 'tools' / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def prepare(attempt, output):
    expected = read(attempt / 'implementation.json')['implementation_sha256']
    if implementation_hash() != expected:
        raise ValueError('Application differs from the frozen ocular attempt')
    if (output / 'contract.json').exists():
        contract = read(output / 'contract.json')
        if contract['attempt'] != str(attempt) or contract['implementation_sha256'] != expected:
            raise ValueError('This continuation belongs to another attempt or implementation')
        for item in contract['retained_inputs']:
            if identity(item['path']) != item:
                raise ValueError('Retained continuation input changed: ' + item['path'])
        return contract
    if output.exists():
        raise FileExistsError('A new continuation requires a fresh output directory')
    source = read(attempt / 'video-source.json')
    if read(attempt / 'project/project.json') != source:
        raise ValueError('Interrupted video source is not the current authored project')
    qualifier = ROOT / 'tools/qualify_ocular_region_v051.py'
    if file_sha256(qualifier) != file_sha256(attempt / 'qualification-source.py'):
        raise ValueError('Use the retained qualifier implementation for this continuation')
    inputs = [attempt / name for name in ('implementation.json', 'qualification-source.py',
        'video-source.json', 'authored-source.json', 'before-bind-source.json', 'clock.json',
        'animated-export.json', 'independent-consumer.json', 'native-stills.json')]
    inputs += [qualifier, Path(__file__).resolve()]
    consumer = read(attempt / 'independent-consumer.json')
    if not consumer['passed']:
        raise ValueError('The original independent consumer did not pass')
    inputs += [Path(consumer['artifact']['path'])]
    sequence_path = attempt / 'native-continuous-frames/sequence.json'
    sequence = read(sequence_path)
    if sequence['completed_frames'] != len(sequence['frames']):
        raise ValueError('Interrupted sequence has inconsistent completed frame count')
    for row in sequence['frames']:
        path = sequence_path.parent / ('frame_' + str(row['index']).zfill(6) + '.png')
        if file_sha256(path) != row['sha256']:
            raise ValueError('A completed native frame changed: ' + str(path))
    jobs = []
    for path in (attempt / 'project/exports').glob('*/job.json'):
        job = read(path)
        if job.get('kind') == 'export.video' and job.get('request', {}).get('path') == sequence['output_path']:
            jobs.append((path, job))
    if len(jobs) != 1:
        raise ValueError('Expected exactly one original interrupted native video job')
    job_path, job = jobs[0]
    output.mkdir(parents=True)
    shutil.copyfile(sequence_path, output / 'original-sequence.json')
    shutil.copyfile(job_path, output / 'original-job.json')
    shutil.copyfile(attempt / 'clock.json', output / 'clock.json')
    shutil.copyfile(__file__, output / 'continuation-source.py')
    contract = {'schema': 'imaginery.ocular-continuation.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(), 'attempt': str(attempt),
        'implementation_sha256': expected, 'original_job_id': job['id'],
        'original_job': identity(output / 'original-job.json'),
        'original_sequence': identity(output / 'original-sequence.json'),
        'completed_native_frames_before_resume': sequence['completed_frames'],
        'expected_native_frames': sequence['frame_count'], 'render_identity': sequence['render_identity'],
        'retained_inputs': [identity(path) for path in inputs],
        'original_qualifier_completed': False,
        'continuation_scope': 'Resume native video, consume media, fresh portable reopen and compare retained native output',
        'visual_acceptance_claimed': False, 'product_accepted': False}
    write_once(output / 'contract.json', contract)
    return contract


def video(attempt, output, contract):
    receipt = output / 'video-export.json'
    if receipt.exists():
        result = read(receipt)
        if identity(result['output_path']) != read(output / 'video-artifact.json'):
            raise ValueError('Completed native video differs from its continuation receipt')
        return {'stage': 'video', 'status': 'completed', 'receipt': str(receipt)}
    service = StudioService(ProjectStore.open(attempt / 'project'))
    try:
        if read(attempt / 'project/project.json') != read(attempt / 'video-source.json'):
            raise ValueError('The current source changed before native video completion')
        requests = sorted(output.glob('video-resume-request-*.json'))
        if requests:
            jid = read(requests[-1])['resumed_job']['id']
            job = service.call('render.status', {'job_id': jid})
        else:
            jid = contract['original_job_id']
            job = service.call('render.status', {'job_id': jid})
            write_once(output / 'original-job-observed.json', job)
        if job['status'] in {'interrupted', 'cancelled'}:
            sequence = read(attempt / 'native-continuous-frames/sequence.json')
            request = {'path': job['request']['path'], 'settings': {**job['settings'], 'resume': True},
                'wait': True, 'timeout': 1800}
            result = service.call('export.video', request)
            write_once(output / ('video-resume-request-' + str(len(requests) + 1).zfill(3) + '.json'),
                {'request': request, 'resumed_job': result, 'prior_job': job,
                 'completed_frames': sequence['completed_frames'], 'render_identity': sequence['render_identity'],
                 'requester_pid': os.getpid(), 'public_operation': 'export.video',
                 'resource_lineage_scope': 'New ordinary owner lineage; stale retained lineage is not edited or reused'})
            return {'stage': 'video', 'status': result['status'], 'job_id': result['id'],
                    'completed_frames': sequence['completed_frames'], 'expected_frames': sequence['frame_count']}
        if job['status'] in {'failed', 'validation_failed'}:
            failure = output / ('video-failure-' + jid + '.json')
            if not failure.exists(): write_once(failure, job)
            raise RuntimeError('Retained resumed native video failed: ' + str(job.get('error')))
        if job['status'] not in {'completed', 'candidate'}:
            return {'stage': 'video', 'status': job['status'], 'job_id': jid, 'progress': job.get('progress')}
        result = {**job.get('result', {}), **job}
        sequence = read(attempt / 'native-continuous-frames/sequence.json')
        original = read(output / 'original-sequence.json')
        if sequence['completed_frames'] != contract['expected_native_frames']:
            raise ValueError('The resumed sequence has not completed its original frame contract')
        if sequence['frames'][:len(original['frames'])] != original['frames']:
            raise ValueError('Resume replaced an original completed frame record')
        if sequence['render_identity'] != contract['render_identity']:
            raise ValueError('Resume changed the original render identity')
        write_once(receipt, result)
        write_once(output / 'video-artifact.json', identity(result['output_path']))
        write_once(output / 'video-continuity.json', {
            'original_completed_frames': len(original['frames']),
            'retained_original_frame_records_exact': True,
            'completed_native_frames': sequence['completed_frames'],
            'render_identity_exact': True, 'resume_count': sequence.get('resume_count'),
            'new_worker_pid': job.get('owner_pid'), 'requester_pid': os.getpid(),
            'separate_native_worker_process': job.get('owner_pid') != os.getpid(),
            'implementation_sha256': implementation_hash(), 'sequence': identity(attempt / 'native-continuous-frames/sequence.json')})
        return {'stage': 'video', 'status': 'completed', 'receipt': str(receipt)}
    finally:
        service.manager.close()


def media(attempt, output, contract):
    receipt = output / 'speech-review-mux.json'
    if receipt.exists():
        result = read(receipt)
        for key in ('native_video', 'source_wav', 'mux'):
            if identity(result[key]['path']) != result[key]:
                raise ValueError('Media artifact differs from its recorded identity: ' + key)
        return {'stage': 'media', 'passed': result['passed']}
    result = read(output / 'video-export.json')
    qualifier = module('qualify_ocular_region_v051')
    audio = qualifier.retained_audio(read(attempt / 'video-source.json'), attempt / 'project')
    target = output / 'original-speech.wav'
    if not target.exists(): shutil.copyfile(audio, target)
    if file_sha256(audio) != file_sha256(target): raise ValueError('Retained speech WAV changed')
    consumer = module('consume_oral_media_v051')
    mux = output / 'native-speech-review.mp4'
    duration = read(attempt / 'clock.json')['video_duration_seconds']
    report = (consumer.compare_mux(Path(result['output_path']), target, mux) if mux.exists() else
              consumer.mux_audio(Path(result['output_path']), target, mux, duration))
    report['continuation_contract'] = identity(output / 'contract.json')
    write_once(receipt, report)
    if not report['passed']: raise AssertionError('Actual media consumption failed')
    return {'stage': 'media', 'passed': True, 'video': str(mux)}


def portable(attempt, output, contract):
    qualifier = module('qualify_ocular_region_v051')
    bundle_receipt = output / 'bundle.json'
    if not bundle_receipt.exists():
        service = StudioService(ProjectStore.open(attempt / 'project'))
        try:
            clock = read(attempt / 'clock.json')
            service.call('timeline.set', {'time': clock['end_seconds']})
            service.call('camera.set', qualifier.CAMERAS['front'])
            result = service.call('project.bundle', {'path': str(output / 'ocular-region.imaginery.zip'), 'candidate_only': True})
            write_once(bundle_receipt, result)
            write_once(output / 'bundled-source.json', service.store.snapshot())
        finally:
            service.manager.close()
    bundle = read(bundle_receipt)
    from imaginery.portability import verify_bundle
    verify_bundle(bundle['path'])
    restored = output / 'portable-project'
    if not (output / 'portable-archive.json').exists():
        report = module('consume_asset_exports_v051').restore_archive(Path(bundle['path']), restored)
        write_once(output / 'portable-archive.json', report)
    if not (output / 'portable-result.json').exists():
        if (output / 'portable-worker-invocation.json').exists():
            raise ValueError('A previous portable worker did not finish; preserve it and select a fresh portable continuation')
        environment = dict(os.environ)
        environment['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'app'), str(ROOT / 'runtime/python')])
        command = [sys.executable, str(ROOT / 'tools/qualify_ocular_region_v051.py'), '--worker', str(restored),
            '--output', str(output), '--expected-implementation', contract['implementation_sha256']]
        write_once(output / 'portable-worker-invocation.json', {'command': command,
            'cwd': str(restored), 'parent_pid': os.getpid(), 'qualifier': identity(ROOT / 'tools/qualify_ocular_region_v051.py'),
            'application_sha256': implementation_hash()})
        with (output / 'portable-worker.log').open('xb') as log:
            result = subprocess.run(command, cwd=restored, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
        write_once(output / 'portable-worker-exit.json', {'returncode': result.returncode})
        if result.returncode: raise RuntimeError('Fresh portable worker failed; inspect retained portable-worker.log')
    return {'stage': 'portable', **read(output / 'portable-result.json')}


def summary(attempt, output, contract):
    if (output / 'summary.json').exists(): return read(output / 'summary.json')
    import numpy as np
    import mitsuba as mi
    raw = {}
    png = {}
    for name in ('closed', 'return'):
        original = attempt / ('front-' + name + '.exr')
        restored = output / ('portable-front-' + name + '.exr')
        difference = np.abs(np.asarray(mi.Bitmap(str(original))) - np.asarray(mi.Bitmap(str(restored))))
        raw[name] = {'mean': float(difference.mean()), 'maximum': float(difference.max()),
            'original': identity(original), 'restored': identity(restored)}
        png[name] = file_sha256(attempt / ('front-' + name + '.png')) == file_sha256(output / ('portable-front-' + name + '.png'))
    media_report = read(output / 'speech-review-mux.json')
    portable_report = read(output / 'portable-result.json')
    worker = read(output / 'portable-worker-invocation.json')
    checks = {'original_independent_consumer': read(attempt / 'independent-consumer.json')['passed'],
        'original_completed_video_frames_retained': read(output / 'video-continuity.json')['retained_original_frame_records_exact'],
        'original_render_identity_retained': read(output / 'video-continuity.json')['render_identity_exact'],
        'decoded_video_and_audio': media_report['passed'], 'portable_consumer': portable_report['consumer_passed'],
        'fresh_portable_interpreter': portable_report['worker_pid'] != worker['parent_pid'],
        'portable_audio_exact': portable_report['audio_sha256'] == file_sha256(output / 'original-speech.wav'),
        'portable_raw_frames': all(row['mean'] <= .00002 and row['maximum'] <= .003 for row in raw.values()),
        'implementation_unchanged': implementation_hash() == contract['implementation_sha256'] == portable_report['implementation_sha256']}
    result = {'schema': 'imaginery.ocular-continuation-summary.v1', 'passed': all(checks.values()),
        'checks': checks, 'raw_reopen': raw, 'png_reopen_exact': png, 'clock': read(attempt / 'clock.json'),
        'implementation_sha256': implementation_hash(), 'continuation_contract': identity(output / 'contract.json'),
        'original_qualifier_completed': False, 'continuation_completed': True,
        'visual_review': 'pending actual observer', 'product_accepted': False,
        'scope': 'Native ocular video resumed on original frozen source, retained speech mux and independently reopened portable mechanism'}
    write_once(output / 'summary.json', result)
    if not result['passed']: raise AssertionError('Ocular continuation checks failed: ' + str(checks))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--attempt', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--stage', choices=('video', 'media', 'portable', 'summary'), required=True)
    args = parser.parse_args()
    attempt, output = args.attempt.resolve(), args.output.resolve()
    contract = prepare(attempt, output)
    try:
        result = globals()[args.stage](attempt, output, contract)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    except BaseException as error:
        write_once(output / ('failure-' + args.stage + '-' + uuid.uuid4().hex[:12] + '.json'),
            {'stage': args.stage, 'type': type(error).__name__, 'message': str(error),
             'implementation_sha256': implementation_hash()})
        raise


if __name__ == '__main__':
    main()

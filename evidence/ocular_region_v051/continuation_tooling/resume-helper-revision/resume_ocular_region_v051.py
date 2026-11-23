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


def preserve_or_write(path, value):
    """Create a missing immutable receipt, or require its exact existing value."""
    path = Path(path)
    if path.exists():
        if read(path) != value:
            raise ValueError('Retained stage receipt differs: ' + str(path))
    else:
        write_once(path, value)


def checked_sequence(attempt, output, contract, *, complete=False):
    sequence_path = attempt / 'native-continuous-frames/sequence.json'
    sequence = read(sequence_path)
    if identity(output / 'original-sequence.json') != contract['original_sequence']:
        raise ValueError('The original sequence capture changed')
    original = read(output / 'original-sequence.json')
    if (sequence.get('render_identity') != contract['render_identity'] or
            sequence.get('frame_count') != contract['expected_native_frames']):
        raise ValueError('Native sequence changed its original render contract')
    frames = sequence['frames']
    if (sequence.get('completed_frames') != len(frames) or
            len(frames) > contract['expected_native_frames'] or
            frames[:len(original['frames'])] != original['frames']):
        raise ValueError('Native sequence changed its retained completed frame records')
    for index, row in enumerate(frames):
        path = sequence_path.parent / ('frame_' + str(index).zfill(6) + '.png')
        if row.get('index') != index or not path.is_file() or file_sha256(path) != row.get('sha256'):
            raise ValueError('A retained native frame changed: ' + str(path))
    if complete and (sequence.get('status') != 'completed' or
                     len(frames) != contract['expected_native_frames']):
        raise ValueError('The native sequence is not complete')
    return sequence, original


def completed_video(attempt, output, contract, result):
    """Recover partial completion receipts only from validated original bytes."""
    if result.get('status') not in {'completed', 'candidate'}:
        raise ValueError('A video completion receipt must name a completed candidate')
    if implementation_hash() != contract['implementation_sha256']:
        raise ValueError('Application changed before video completion')
    sequence, original = checked_sequence(attempt, output, contract, complete=True)
    artifact = identity(result['output_path'])
    for record in (sequence, result):
        if (record.get('sha256') != artifact['sha256'] or record.get('bytes') != artifact['bytes'] or
                record.get('render_identity') != contract['render_identity'] or
                Path(record['output_path']).resolve() != Path(artifact['path'])):
            raise ValueError('Native video bytes differ from the validated result or sequence')
    marker = output / 'video-stage-complete.json'
    paths = {key: output / filename for key, filename in (
        ('export', 'video-export.json'), ('artifact', 'video-artifact.json'),
        ('continuity', 'video-continuity.json'))}
    if marker.exists():
        sealed = read(marker)
        if sealed['contract'] != identity(output / 'contract.json'):
            raise ValueError('Video completion marker belongs to a changed contract')
        for name, path in paths.items():
            if not path.is_file() or sealed['receipts'][name] != identity(path):
                raise ValueError('A sealed video receipt changed: ' + name)
    # Receipt groups are finalized by the marker, not by the first file written.
    # Existing partial files must agree; none is replaced to complete a group.
    preserve_or_write(paths['artifact'], artifact)
    stable = {
        'original_completed_frames': len(original['frames']),
        'retained_original_frame_records_exact': True,
        'completed_native_frames': sequence['completed_frames'],
        'render_identity_exact': True,
        'implementation_sha256': contract['implementation_sha256'],
        'sequence': identity(attempt / 'native-continuous-frames/sequence.json')}
    if paths['continuity'].exists():
        continuity = read(paths['continuity'])
        if any(continuity.get(key) != value for key, value in stable.items()):
            raise ValueError('Retained video continuity differs from actual native output')
    else:
        pid = result.get('owner_pid')
        continuity = {**stable, 'resume_count': sequence.get('resume_count'),
            'job_id': result.get('id'), 'new_worker_pid': pid,
            'new_worker_identity': result.get('owner_identity'), 'requester_pid': os.getpid(),
            'separate_native_worker_process': isinstance(pid, int) and pid > 0 and pid != os.getpid()}
        write_once(paths['continuity'], continuity)
    preserve_or_write(paths['export'], result)
    completion = {'schema': 'imaginery.ocular-video-stage-complete.v1',
        'contract': identity(output / 'contract.json'),
        'receipts': {name: identity(path) for name, path in paths.items()},
        'actual_mp4_sha256_verified': True, 'all_completed_png_hashes_verified': True,
        'retained_original_frame_records_exact': True, 'render_identity_exact': True,
        'visual_acceptance_claimed': False, 'product_accepted': False}
    preserve_or_write(marker, completion)
    return {'stage': 'video', 'status': 'completed', 'receipt': str(paths['export']),
            'completion_marker': str(marker)}


def matching_resume_job(job, intent, attempt):
    request = intent['request']
    return (job.get('kind') == 'export.video' and
        Path(job.get('project_dir', '')).resolve() == (attempt / 'project').resolve() and
        Path(job.get('request', {}).get('path', '')).resolve() == Path(request['path']).resolve() and
        job.get('settings') == request['settings'] and
        job.get('source_id') == intent['source_id'] and
        job.get('requested_revision') == intent['requested_revision'] and
        (job.get('basis') or {}).get('fingerprint') == intent['basis_fingerprint'])


def resolve_resume_intent(service, attempt, output, contract, intent):
    """Recover submission whose caller stopped before recording its returned id."""
    if identity(output / 'original-job.json') != contract['original_job']:
        raise ValueError('The original public job capture changed')
    original = read(output / 'original-job.json')
    expected_request = {'path': original['request']['path'],
        'settings': {**original['settings'], 'resume': True}, 'wait': False}
    if (intent['request'] != expected_request or intent['source_id'] != original['source_id'] or
            intent['requested_revision'] != original['requested_revision'] or
            intent['basis_fingerprint'] != original['basis']['fingerprint']):
        raise ValueError('Pending resume intent differs from its frozen original request')
    jobs = service.call('render.list', {})
    known = set(intent['known_job_ids'])
    new_target_jobs = [job for job in jobs if job['id'] not in known and
        job.get('kind') == 'export.video' and
        Path(job.get('request', {}).get('path', '')).resolve() == Path(intent['request']['path']).resolve()]
    matching = [job for job in new_target_jobs if matching_resume_job(job, intent, attempt)]
    if len(matching) > 1 or len(new_target_jobs) != len(matching):
        raise ValueError('Pending resume has ambiguous or conflicting new jobs; retain them for review')
    if matching:
        return service.call('render.status', {'job_id': matching[0]['id']}), 'recovered_exact_persisted_job'
    checked_sequence(attempt, output, contract)
    # wait=False makes the ordinary public owner detached. RenderManager.close()
    # leaves detached owners alive; no old resource lineage or quota is edited.
    result = service.call('export.video', intent['request'])
    if not matching_resume_job(result, intent, attempt):
        raise ValueError('The submitted public job differs from the persisted resume intent')
    return result, 'submitted_public_detached_job'


def video(attempt, output, contract):
    receipt = output / 'video-export.json'
    if receipt.exists():
        return completed_video(attempt, output, contract, read(receipt))
    service = StudioService(ProjectStore.open(attempt / 'project'))
    try:
        if read(attempt / 'project/project.json') != read(attempt / 'video-source.json'):
            raise ValueError('The current source changed before native video completion')
        checked_sequence(attempt, output, contract)
        requests = sorted(output.glob('video-resume-request-*.json'))
        intents = sorted(output.glob('video-resume-intent-*.json'))
        pending = [path for path in intents if not output.joinpath(
            path.name.replace('video-resume-intent-', 'video-resume-request-')).exists()]
        if len(pending) > 1:
            raise ValueError('More than one unresolved resume intent requires explicit reconciliation')
        if pending:
            intent_path = pending[0]
            intent = read(intent_path)
            if (intent['contract'] != identity(output / 'contract.json') or
                    intent['render_identity'] != contract['render_identity']):
                raise ValueError('Pending resume intent changed its frozen contract')
            job, origin = resolve_resume_intent(service, attempt, output, contract, intent)
        else:
            jid = read(requests[-1])['resumed_job']['id'] if requests else contract['original_job_id']
            job = service.call('render.status', {'job_id': jid})
            if not requests:
                observed = output / 'original-job-observed.json'
                if observed.exists():
                    if read(observed)['id'] != contract['original_job_id']:
                        raise ValueError('Retained original job observation belongs to another job')
                else:
                    write_once(observed, job)
            if job['status'] in {'interrupted', 'cancelled'}:
                number = len(intents) + 1
                intent_path = output / ('video-resume-intent-' + str(number).zfill(3) + '.json')
                request = {'path': job['request']['path'],
                           'settings': {**job['settings'], 'resume': True}, 'wait': False}
                jobs = service.call('render.list', {})
                intent = {'schema': 'imaginery.ocular-video-resume-intent.v1',
                    'contract': identity(output / 'contract.json'),
                    'render_identity': contract['render_identity'], 'request': request,
                    'prior_job': job, 'source_id': job['source_id'],
                    'requested_revision': job['requested_revision'],
                    'basis_fingerprint': job['basis']['fingerprint'],
                    'known_job_ids': sorted(item['id'] for item in jobs),
                    'requester_pid': os.getpid(), 'public_operation': 'export.video',
                    'resource_lineage_scope': 'New ordinary detached owner; retained lineage is not edited or reused'}
                write_once(intent_path, intent)
                job, origin = resolve_resume_intent(service, attempt, output, contract, intent)
            else:
                intent_path = None
        if intent_path is not None:
            request_path = output / intent_path.name.replace('video-resume-intent-', 'video-resume-request-')
            write_once(request_path, {'request': intent['request'], 'resumed_job': job,
                'prior_job': intent['prior_job'], 'intent': identity(intent_path),
                'resolution': origin, 'public_operation': 'export.video',
                'requester_pid': os.getpid()})
        if job['status'] in {'failed', 'validation_failed'}:
            failure = output / ('video-failure-' + job['id'] + '.json')
            if not failure.exists(): write_once(failure, job)
            raise RuntimeError('Retained resumed native video failed: ' + str(job.get('error')))
        if job['status'] not in {'completed', 'candidate'}:
            return {'stage': 'video', 'status': job['status'], 'job_id': job['id'],
                    'progress': job.get('progress'), 'poll_operation': 'render.status'}
        result = {**job.get('result', {}), **job}
        return completed_video(attempt, output, contract, result)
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

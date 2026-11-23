"""Fault-injection tests for qualification-tool job/receipt recovery only.

The public-service boundary is a durable disk-backed test double. Payload files
are protocol fixtures, not rendered or decoded production video. These tests
exercise interruption recovery and cannot qualify actual native appearance.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n')


def load_helper():
    path = Path(__file__).resolve().parents[1] / 'tools' / 'resume_ocular_region_v051.py'
    spec = importlib.util.spec_from_file_location('ocular_resume_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def case(tmp_path, monkeypatch):
    module = load_helper()
    monkeypatch.setattr(module, 'implementation_hash', lambda: 'frozen-application-fixture')
    attempt, output = tmp_path / 'attempt', tmp_path / 'continuation'
    output.mkdir()
    source = {'id': 'source-fixture', 'revision': 7, 'timeline': {'time': 0}}
    write(attempt / 'video-source.json', source)
    write(attempt / 'project/project.json', source)
    frames = attempt / 'native-continuous-frames'
    frames.mkdir()
    rows = []
    for index in range(2):
        path = frames / f'frame_{index:06d}.png'
        path.write_bytes(f'PNG protocol fixture {index}'.encode())
        rows.append({'index': index, 'sha256': module.file_sha256(path)})
    sequence = {'status': 'rendering', 'frame_count': 3, 'completed_frames': 2,
                'render_identity': 'render-fixture', 'frames': rows,
                'output_path': str(attempt / 'native-continuous.mp4')}
    write(frames / 'sequence.json', sequence)
    write(output / 'original-sequence.json', sequence)
    original = {'id': 'original', 'kind': 'export.video', 'status': 'interrupted',
        'project_dir': str(attempt / 'project'), 'source_id': source['id'],
        'requested_revision': source['revision'], 'settings': {'fps': 48, 'spp': 8},
        'basis': {'fingerprint': 'source-assets-implementation-fixture'},
        'request': {'path': sequence['output_path']}, 'owner_pid': 23,
        'owner_identity': 'fixture:23:original'}
    write(output / 'original-job.json', original)
    write(attempt / 'project/exports/original/job.json', original)
    contract = {'original_job_id': 'original', 'render_identity': sequence['render_identity'],
        'expected_native_frames': 3, 'implementation_sha256': 'frozen-application-fixture',
        'original_sequence': module.identity(output / 'original-sequence.json'),
        'original_job': module.identity(output / 'original-job.json')}
    write(output / 'contract.json', contract)

    class Backend:
        submits = 0
        closes = 0
        crash_after_submit = False

        def path(self, jid):
            return attempt / 'project/exports' / jid / 'job.json'

        def read(self, jid):
            return module.read(self.path(jid))

        def jobs(self):
            return [module.read(path) for path in sorted((attempt / 'project/exports').glob('*/job.json'))]

        def call(self, operation, args):
            if operation == 'render.list':
                return self.jobs()
            if operation == 'render.status':
                return self.read(args['job_id'])
            if operation == 'export.video':
                # This boundary would be a detached owner under real Service.
                assert args['wait'] is False
                self.submits += 1
                job = {**copy.deepcopy(original), 'id': f'resumed_{self.submits}',
                    'status': 'rendering', 'settings': copy.deepcopy(args['settings']),
                    'request': {'path': args['path']}, 'detached': True,
                    'owner_pid': 101 + self.submits, 'owner_identity': f'fixture:detached:{self.submits}'}
                write(self.path(job['id']), job)
                if self.crash_after_submit:
                    self.crash_after_submit = False
                    raise KeyboardInterrupt('Injected caller loss after durable detached submission')
                return job
            raise AssertionError(operation)

        def close(self):
            self.closes += 1
            # The real RenderManager.close cancels local jobs, not detached ones.
            assert all(job.get('detached') is True for job in self.jobs() if job['id'] != 'original')

        def complete(self, jid='resumed_1'):
            index = 2
            frame = frames / f'frame_{index:06d}.png'
            frame.write_bytes(b'PNG protocol fixture 2')
            seq = module.read(frames / 'sequence.json')
            if len(seq['frames']) == 2:
                seq['frames'].append({'index': index, 'sha256': module.file_sha256(frame)})
            media = attempt / 'native-continuous.mp4'
            media.write_bytes(b'encoded MP4 protocol fixture with exact retained identity')
            seq.update(status='completed', completed_frames=3, resume_count=1,
                       sha256=module.file_sha256(media), bytes=media.stat().st_size)
            write(frames / 'sequence.json', seq)
            job = self.read(jid)
            job.update(status='candidate', result=seq)
            write(self.path(jid), job)
            return {**seq, **job}

    backend = Backend()
    monkeypatch.setattr(module.ProjectStore, 'open', lambda path: path)
    monkeypatch.setattr(module, 'StudioService', lambda store: SimpleNamespace(
        call=backend.call, manager=SimpleNamespace(close=backend.close)))
    return SimpleNamespace(module=module, attempt=attempt, output=output,
                           contract=contract, backend=backend, frames=frames)


def call_video(case):
    return case.module.video(case.attempt, case.output, case.contract)


def test_public_submission_is_nonblocking_and_receipted_before_poll(case):
    first = call_video(case)
    assert first['status'] == 'rendering'
    assert case.backend.submits == 1
    intent = case.module.read(case.output / 'video-resume-intent-001.json')
    request = case.module.read(case.output / 'video-resume-request-001.json')
    assert intent['request']['wait'] is False
    assert request['resumed_job']['detached'] is True
    assert request['intent'] == case.module.identity(case.output / 'video-resume-intent-001.json')
    second = call_video(case)
    assert second['job_id'] == first['job_id']
    assert case.backend.submits == 1


def test_caller_loss_after_submission_recovers_one_exact_persisted_job(case):
    case.backend.crash_after_submit = True
    with pytest.raises(KeyboardInterrupt):
        call_video(case)
    before = (case.output / 'original-job-observed.json').read_bytes()
    assert (case.output / 'video-resume-intent-001.json').is_file()
    assert not (case.output / 'video-resume-request-001.json').exists()
    recovered = call_video(case)
    assert recovered['job_id'] == 'resumed_1'
    assert case.backend.submits == 1
    assert (case.output / 'original-job-observed.json').read_bytes() == before
    assert case.module.read(case.output / 'video-resume-request-001.json')['resolution'] == 'recovered_exact_persisted_job'


@pytest.mark.parametrize('boundary', ['video-artifact.json', 'video-continuity.json', 'video-export.json'])
def test_partial_completion_receipts_recover_without_replacing_existing_bytes(case, monkeypatch, boundary):
    call_video(case)
    case.backend.complete()
    write_once = case.module.write_once
    fired = False

    def interrupted(path, value):
        nonlocal fired
        write_once(path, value)
        if Path(path).name == boundary and not fired:
            fired = True
            raise KeyboardInterrupt('Injected caller loss after ' + boundary)

    monkeypatch.setattr(case.module, 'write_once', interrupted)
    with pytest.raises(KeyboardInterrupt):
        call_video(case)
    protected = {p.name: p.read_bytes() for p in case.output.glob('video-*.json')}
    monkeypatch.setattr(case.module, 'write_once', write_once)
    result = call_video(case)
    assert result['status'] == 'completed'
    assert case.backend.submits == 1
    assert all((case.output / name).read_bytes() == payload for name, payload in protected.items())
    assert case.module.read(case.output / 'video-stage-complete.json')['all_completed_png_hashes_verified']


def test_legacy_export_receipt_without_companions_recovers_actual_bytes(case):
    call_video(case)
    result = case.backend.complete()
    case.module.write_once(case.output / 'video-export.json', result)
    before = (case.output / 'video-export.json').read_bytes()
    assert call_video(case)['status'] == 'completed'
    assert (case.output / 'video-export.json').read_bytes() == before
    assert (case.output / 'video-artifact.json').is_file()
    assert (case.output / 'video-continuity.json').is_file()


def test_changed_mp4_refuses_to_fill_missing_receipts(case):
    call_video(case)
    result = case.backend.complete()
    case.module.write_once(case.output / 'video-export.json', result)
    (case.attempt / 'native-continuous.mp4').write_bytes(b'changed video')
    with pytest.raises(ValueError, match='Native video bytes differ'):
        call_video(case)
    assert not (case.output / 'video-artifact.json').exists()
    assert not (case.output / 'video-stage-complete.json').exists()


def test_changed_original_png_refuses_completion_repair(case):
    call_video(case)
    result = case.backend.complete()
    case.module.write_once(case.output / 'video-export.json', result)
    (case.frames / 'frame_000000.png').write_bytes(b'changed original frame')
    with pytest.raises(ValueError, match='retained native frame changed'):
        call_video(case)
    assert not (case.output / 'video-stage-complete.json').exists()


def test_ambiguous_matching_jobs_are_not_adopted_or_duplicated(case):
    case.backend.crash_after_submit = True
    with pytest.raises(KeyboardInterrupt):
        call_video(case)
    duplicate = case.backend.read('resumed_1')
    duplicate['id'] = 'other_matching'
    write(case.backend.path(duplicate['id']), duplicate)
    with pytest.raises(ValueError, match='ambiguous or conflicting'):
        call_video(case)
    assert case.backend.submits == 1
    assert not (case.output / 'video-resume-request-001.json').exists()


def test_same_output_with_different_source_is_refused(case):
    case.backend.crash_after_submit = True
    with pytest.raises(KeyboardInterrupt):
        call_video(case)
    changed = case.backend.read('resumed_1')
    changed['basis']['fingerprint'] = 'different source'
    write(case.backend.path(changed['id']), changed)
    with pytest.raises(ValueError, match='ambiguous or conflicting'):
        call_video(case)
    assert case.backend.submits == 1


def test_changed_pending_intent_cannot_redirect_output(case):
    case.backend.crash_after_submit = True
    with pytest.raises(KeyboardInterrupt):
        call_video(case)
    path = case.output / 'video-resume-intent-001.json'
    intent = case.module.read(path)
    intent['request']['path'] = str(case.output / 'different.mp4')
    write(path, intent)
    with pytest.raises(ValueError, match='differs from its frozen original request'):
        call_video(case)
    assert case.backend.submits == 1


def test_changed_partial_continuity_is_retained_and_rejected(case):
    call_video(case)
    result = case.backend.complete()
    case.module.write_once(case.output / 'video-export.json', result)
    case.module.write_once(case.output / 'video-continuity.json', {'render_identity_exact': False})
    before = (case.output / 'video-continuity.json').read_bytes()
    with pytest.raises(ValueError, match='continuity differs'):
        call_video(case)
    assert (case.output / 'video-continuity.json').read_bytes() == before
    assert not (case.output / 'video-stage-complete.json').exists()

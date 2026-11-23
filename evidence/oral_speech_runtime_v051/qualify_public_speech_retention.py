"""Observe repeated public speech production on the installed real Piper voice."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import traceback

import numpy as np
import soundfile as sf

from imaginery.provenance import implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--expected-application', required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        raise FileExistsError('A speech retention attempt must use a new evidence directory')
    out.mkdir(parents=True)
    before = implementation_hash()
    contract = {'schema': 'imaginery.actual-public-speech-retention.v1',
                'expected_application': args.expected_application,
                'application_before': before,
                'qualification_tool_sha256': sha(__file__),
                'request': {'text': 'Miệng mở rồi khép lại.'},
                'synthesis': 'Ordinary default nonzero Piper noise; two equal public requests',
                'acceptance': 'Prior WAV, alignment and registered source assets survive a later synthesis'}
    write(out / 'contract.json', contract)
    if before != args.expected_application:
        raise RuntimeError('Application does not match the declared attempt basis')
    service = StudioService(ProjectStore.create(out / 'project', name='Public speech retention'))
    try:
        first = service.call('media.speech', contract['request'])
        write(out / 'first-speech.json', first)
        first_source = service.store.snapshot()
        write(out / 'source-after-first.json', first_source)
        first_paths = {key: {'path': first[key], 'sha256': sha(first[key])}
                       for key in ('path', 'alignment_path')}
        second = service.call('media.speech', contract['request'])
        write(out / 'second-speech.json', second)
        second_source = service.store.snapshot()
        write(out / 'source-after-second.json', second_source)
        decoded = []
        for speech in (first, second):
            pcm, rate = sf.read(speech['path'], always_2d=True)
            decoded.append({'rate': rate, 'sample_count': len(pcm),
                            'finite': bool(np.isfinite(pcm).all()),
                            'nonzero': bool(np.any(pcm != 0)),
                            'sha256': sha(speech['path'])})
        aligned = service.call('media.align', {'path': first['path'],
                                             'alignment': first['alignment_path']})
        write(out / 'first-aligned-after-second.json', aligned)
        service.store.save()
        reopened = ProjectStore.open(out / 'project').snapshot()
        different_audio = first['sha256'] != second['sha256']
        old_media = first_source.get('media_assets', {})
        checks = {
            'both_actual_wav_clocks_match_receipts': all(
                d['rate'] == s['sample_rate'] and d['sample_count'] == s['sample_count']
                and d['sha256'] == s['sha256']
                for d, s in zip(decoded, (first, second))),
            'both_actual_waveforms_finite_nonzero': all(d['finite'] and d['nonzero'] for d in decoded),
            'first_wav_and_manifest_unchanged': all(sha(v['path']) == v['sha256'] for v in first_paths.values()),
            'distinct_waveforms_have_distinct_paths': not different_audio or first['path'] != second['path'],
            'first_media_records_preserved': all(second_source['media_assets'].get(k) == v for k, v in old_media.items()),
            'first_asset_records_preserved': all(v in second_source['assets'] for v in first_source['assets']),
            'first_alignment_reused_after_repeat': aligned['audio_sha256'] == first['sha256'] and bool(aligned['visemes']),
            'first_media_records_preserved_after_reopen': all(reopened['media_assets'].get(k) == v for k, v in old_media.items()),
            'both_voice_config_hashes_recorded': all(bool(s.get('model_config_sha256') or s.get('config_sha256')) for s in (first, second)),
            'application_unchanged': implementation_hash() == before == args.expected_application,
        }
        summary = {'schema': contract['schema'], 'passed': all(checks.values()), 'checks': checks,
                   'application_hash': before, 'different_actual_waveforms_observed': different_audio,
                   'request': contract['request'], 'first_input_hashes': first_paths,
                   'decoded': decoded,
                   'runtime_versions': {name: importlib.metadata.version(name) for name in
                       ('piper-tts', 'onnxruntime', 'onnx', 'soundfile')},
                   'scope': 'Actual public repeated speech production, asset retention and reuse after reopen',
                   'audio_perceptual_quality_claimed': False, 'natural_lip_sync_acceptance': False}
        write(out / 'summary.json', summary)
        print(json.dumps({'passed': summary['passed'], 'checks': checks,
                          'different_actual_waveforms_observed': different_audio}, ensure_ascii=False), flush=True)
        if not summary['passed']:
            raise RuntimeError('Actual speech retention checks failed')
    except BaseException:
        write(out / 'failure.json', {'application_now': implementation_hash(), 'traceback': traceback.format_exc()})
        raise
    finally:
        service.manager.close()


if __name__ == '__main__':
    main()

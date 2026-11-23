"""Capture byte identities and compute the bounded speech-clock audit.

Read application/runtime/qualification inputs; write only this audit directory.
No speech synthesis, project mutation, rendering or publication occurs here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import soundfile as sf

from imaginery.provenance import implementation_hash


HERE = Path(__file__).resolve().parent
WORK = HERE.parent / 'oral_region_work'
SETUP = HERE.parent / 'oral_speech_runtime_setup'
SMOKE = SETUP / 'public-speech-smoke'
FINAL_APP = 'e0c8a1452fed4a6794f352c32ee6fe5db5bfc8d85f8c9689df8cac19f37f8589'


def identity(path):
    path = Path(path)
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha}


def write(name, value):
    path = HERE / name
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    before = implementation_hash()
    assert before == FINAL_APP, before
    sources = []
    captured = HERE / 'source_final_e0c8a145'
    captured.mkdir(exist_ok=True)
    names = ['media_tools.py', 'producer_wiring.py', 'face_performance.py',
             'face_body_composition.py', 'oral_region.py', 'actors.py', 'video.py', 'provenance.py']
    for name in names:
        source = WORK / 'app/imaginery' / name
        data = source.read_bytes()
        target = captured / name
        if target.exists():
            assert target.read_bytes() == data
        else:
            target.write_bytes(data)
        sources.append({**identity(source), 'captured_path': str(target)})
    prior = json.loads((HERE / 'source_before/manifest.json').read_text())
    for entry in prior:
        assert identity(HERE / 'source_before' / Path(entry['path']).name)['sha256'] == entry['sha256']

    speech = json.loads((SMOKE / 'speech-result.json').read_text())
    alignment = json.loads((SMOKE / 'alignment-result.json').read_text())
    wav = Path(speech['path'])
    pcm, rate = sf.read(wav, dtype='int16', always_2d=True)
    info = sf.info(wav)
    samples = len(pcm)
    assert identity(wav)['sha256'] == speech['sha256'] == alignment['audio_sha256']
    assert rate == speech['sample_rate'] == alignment['sample_rate']
    assert samples == speech['sample_count'] == alignment['sample_count']
    assert identity(alignment['path'])['sha256'] == alignment['sha256']
    assert np.isfinite(pcm).all() and np.any(pcm != 0)
    raw_manifest = json.loads(Path(speech['alignment_path']).read_text())
    assert raw_manifest['sha256'] == speech['sha256']
    phonemes = speech['phonemes']
    assert phonemes == raw_manifest['phonemes'] == alignment['phonemes']
    assert phonemes[0]['start_sample'] == 0 and phonemes[-1]['end_sample'] == samples
    assert all(left['end_sample'] == right['start_sample'] for left, right in zip(phonemes, phonemes[1:]))
    assert all(0 <= p['start_sample'] < p['end_sample'] <= samples for p in phonemes)
    assert all(v['start_seconds'] == v['start_sample'] / rate and v['end_seconds'] == v['end_sample'] / rate
               for v in alignment['visemes'])
    openings = [v for v in alignment['visemes'] if v['viseme'] == 'open']
    assert len(openings) == 1
    opening = openings[0]
    start, end = opening['start_sample'] / rate, opening['end_sample'] / rate
    peak = (start + end) / 2
    duration = samples / rate
    uniform = []
    for fps in (12, 24, 30, 60):
        count = round(duration * fps)
        times = np.arange(count, dtype=np.float64) / fps
        weights = np.maximum(0., np.minimum((times - start) / (peak - start), (end - times) / (end - peak)))
        inside = np.flatnonzero(weights > 0)
        uniform.append({'fps': fps, 'frame_count_for_exact_wav_duration': count,
                        'encoded_duration_seconds': count / fps,
                        'encoded_minus_audio_milliseconds': (count / fps - duration) * 1000,
                        'max_open_weight': float(weights.max()),
                        'positive_open_samples': [{'index': int(i), 'time_seconds': float(times[i]),
                                                   'open_weight': float(weights[i])} for i in inside]})
    clocks = {'schema': 'imaginery.speech-clock-readonly-audit.v1',
              'basis': 'Independently decoded retained original runtime smoke WAV; sampling calculated from the read face.from_audio triangle envelope and video frame-count rule. Not the later native oral specimen.',
              'audio': identity(wav), 'raw_alignment': identity(speech['alignment_path']),
              'derived_alignment': identity(alignment['path']), 'sample_rate': rate, 'sample_count': samples,
              'channels': pcm.shape[1], 'subtype': info.subtype, 'duration_seconds': duration,
              'finite_nonzero_pcm': True, 'gapless_phoneme_partition': True, 'phoneme_count': len(phonemes),
              'open': {'start_sample': opening['start_sample'], 'end_sample': opening['end_sample'],
                       'start_seconds': start, 'end_seconds': end, 'peak_seconds': peak,
                       'duration_milliseconds': (end - start) * 1000, 'true_peak_weight': 1.},
              'uniform_video_sampling': uniform}
    write('clock-measurements.json', clocks)

    requested_start = .6
    f32_start = float(np.float32(requested_start))
    f32_before = float(np.nextafter(np.float32(requested_start), np.float32(-np.inf)))
    fraction = (requested_start - f32_before) / (f32_start - f32_before)
    exported_position = float(np.float32(.01)) * fraction
    timing = {'schema': 'imaginery.delayed-body-clock-readonly-audit.v1',
              'status': 'Historical accepted-input gap; now rejected for delayed oral control by oral_region.validate_control in the captured final app.',
              'proof_scope': 'Direct Float32 interpolation calculation plus read source control flow; not an executed GLB consumer test.',
              'requested_start_seconds': requested_start,
              'exported_start_seconds': f32_start, 'exported_previous_seconds': f32_before,
              'bracket_nanoseconds': (f32_start - f32_before) * 1000000000,
              'held_translation_mm': 0., 'native_translation_at_requested_start_mm': 10.,
              'glb_linear_fraction_at_requested_start': fraction,
              'glb_translation_at_requested_start_mm': exported_position * 1000,
              'native_minus_glb_mm': (.01 - exported_position) * 1000,
              'historical_source_basis': prior,
              'exact_functions': ['face_body_composition._read', 'face_body_composition.compose_actor_rest',
                                  'actors.prepare_actor_geometry', 'actors.export_binding',
                                  'face_body_composition.export_actor_face_binding'],
              'resolved_by': 'oral_region.validate_control: delayed oral weights[0] must be exactly zero; selected body first evaluated world matrices must exactly equal held actor matrices including root translation.',
              'final_source': next(s for s in sources if Path(s['path']).name == 'oral_region.py')}
    write('delayed-body-clock-audit.json', timing)

    published_tree = json.loads((HERE.parent / 'progress5-publication/frozen_0d4db13_attempt_a/published-tree.json').read_text())
    entries = {e['path']: e for e in published_tree['tree']}
    old_files = {
        'published_fetch_models_v050.py': 'tools/fetch_models_v050.py',
        'published_piper_provenance_progress5.json': 'runtime/models/piper-vi-vais1000/provenance.json',
        'published_piper_config_progress5.json': 'runtime/models/piper-vi-vais1000/vi_VN-vais1000-medium.onnx.json',
        'published_piper_MODEL_CARD_progress5': 'runtime/models/piper-vi-vais1000/MODEL_CARD'}
    history = []
    for local, remote in old_files.items():
        path = HERE / local
        data = path.read_bytes()
        git_blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        assert git_blob == entries[remote]['sha']
        history.append({**identity(path), 'repository_path': remote, 'git_blob': git_blob,
                        'published_commit': '45a3715f611e18f5e3f38258d567943bb9ac81a3'})
    voice = json.loads((SETUP / 'voice-stage/VOICE_PROVENANCE.json').read_text())
    current_files = []
    for entry in voice['files']:
        actual = identity(WORK / 'runtime/models/piper-vi-vais1000' / entry['path'])
        assert actual['sha256'] == entry['sha256'] and actual['bytes'] == entry['bytes']
        current_files.append(actual)
    provision = json.loads((SETUP / 'runtime-additions.json').read_text())
    model_audit = {'schema': 'imaginery.speech-model-registration-audit.v1',
                   'published_history': history, 'actual_current_voice_provenance': identity(SETUP / 'voice-stage/VOICE_PROVENANCE.json'),
                   'actual_current_voice_revision': voice['revision'], 'actual_current_voice_tag': voice['tag'],
                   'actual_current_voice_files_verified': current_files,
                   'published_old_voice': json.loads((HERE / 'published_piper_provenance_progress5.json').read_text()),
                   'finding': 'Published old provenance specifies different ONNX/config bytes. The original installer already supports exact file size/hash/pinned URL manifests. Register the installed v1.0.0 bytes in a canonical provenance.json and preserve old metadata as history.',
                   'provisioning_receipt': identity(SETUP / 'runtime-additions.json'),
                   'provisioning_summary': {k: provision[k] for k in ['package_versions', 'file_count', 'bytes', 'preexisting_files_overwritten', 'all_added_files_verified']},
                   'scope': 'No runtime/model bytes changed by this audit. Parent owns the current registration and historical staging.'}
    write('model-registration-audit.json', model_audit)

    real = HERE.parent / 'oral_speech_retention_native/attempt_b'
    real_summary = json.loads((real / 'summary.json').read_text())
    assert real_summary['passed'] and real_summary['application_hash'] == FINAL_APP
    rechecked = []
    for name, expected in zip(('first-speech.json', 'second-speech.json'), real_summary['decoded']):
        result = json.loads((real / name).read_text())
        actual_pcm, actual_rate = sf.read(result['path'], dtype='int16', always_2d=True)
        actual = identity(result['path'])
        assert actual['sha256'] == expected['sha256'] == result['sha256']
        assert actual_rate == expected['rate'] == result['sample_rate']
        assert len(actual_pcm) == expected['sample_count'] == result['sample_count']
        assert np.isfinite(actual_pcm).all() and np.any(actual_pcm != 0)
        manifest_identity = identity(result['alignment_path'])
        assert manifest_identity['sha256'] == result['alignment_sha256']
        rechecked.append({'speech_receipt': identity(real / name), 'audio': actual,
                          'raw_alignment': manifest_identity, 'sample_rate': actual_rate,
                          'sample_count': len(actual_pcm), 'model_config_sha256': result['model_config_sha256']})
    final = {'schema': 'imaginery.speech-route-audit-source-capture.v1',
             'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'application_hash': before,
             'current_sources': sources, 'original_source_manifest': identity(HERE / 'source_before/manifest.json'),
             'focused_fix_summary': identity(HERE / 'fix-summary.json'),
             'parent_actual_retention_summary': identity(real / 'summary.json'),
             'parent_actual_retention_result': real_summary,
             'independent_audio_and_raw_manifest_recheck': rechecked,
             'all_original_historical_source_hashes_preserved': True,
             'application_unchanged_during_audit': implementation_hash() == before}
    assert final['application_unchanged_during_audit']
    write('source-provenance.json', final)
    print(json.dumps({'application_hash': before, 'source_files_captured': len(sources),
                      'smoke_duration_seconds': duration, 'open_peak_seconds': peak,
                      'sampling': uniform, 'historical_body_difference_mm': timing['native_minus_glb_mm'],
                      'parent_actual_wavs_rechecked': len(rechecked), 'readonly_application_unchanged': True}, indent=2))


if __name__ == '__main__':
    main()

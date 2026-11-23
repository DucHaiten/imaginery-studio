"""Re-author aligned speech through public Studio operations on retained source.

This preserves unrelated source, records changed oral controls and verifies
retained channels independently of the producer. Native visual/GLB/reopen
qualification is a separate integrated consumer, not implied by this script.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import time

import numpy as np

from imaginery.face_body_composition import _read
from imaginery.provenance import file_sha256, freeze_source, implementation_hash, verify_retained
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def save(path, value):
    path = Path(path)
    if path.exists(): raise ValueError('Retain previous evidence and use a new output: ' + str(path))
    atomic_json(path, value)


def author(predecessor, output, actor_id, audio_id, *, transition_seconds=.06):
    predecessor = Path(predecessor).resolve(); output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    implementation = implementation_hash()
    original = json.loads((predecessor/'project.json').read_text())
    prior_audio = original['media_assets'][audio_id]
    prior_manifest = predecessor/prior_audio['alignment_path']
    actual_prior_hash = file_sha256(prior_manifest)
    admission = {'declared_alignment_sha256': prior_audio['alignment_sha256'],
                 'actual_alignment_sha256': actual_prior_hash,
                 'legacy_reference_hash_matches': actual_prior_hash == prior_audio['alignment_sha256']}
    if not admission['legacy_reference_hash_matches']:
        # Old capture code rewrote the JSON's paths but left this alias stale.
        # Admit only the exact separately retained predecessor bytes, not an
        # arbitrary changed file or a new unchecked hash.
        closure_path = predecessor/'input/closure.json'
        verify_retained(closure_path)
        closure = json.loads(closure_path.read_text())
        closure_root = closure_path.parent if closure.get('paths_relative_to') == 'manifest' else Path.cwd()
        matches = [item for item in closure['files'] if (closure_root/item['path']).resolve() == prior_manifest.resolve()]
        if len(matches) != 1 or matches[0]['sha256'] != actual_prior_hash:
            raise ValueError('Legacy alignment mismatch has no verified predecessor capture')
        admission.update(verified_predecessor_closure_sha256=file_sha256(closure_path),
                         retained_file_record=matches[0],
                         finding='Existing relocation changed JSON paths but did not update alignment_sha256')
    save(output/'predecessor-alignment-admission.json', admission)
    project = output/'project'; project.mkdir()
    captured = freeze_source(original, predecessor, project/'input')
    atomic_json(project/'project.json', captured['source'])
    save(output/'capture.json', {k: v for k, v in captured.items() if k != 'source'})
    save(output/'implementation.json', {'application_hash': implementation,
        'producer_sha256': file_sha256(__file__),
        'predecessor_source_sha256': file_sha256(predecessor/'project.json')})
    service = StudioService(ProjectStore(project))
    try:
        before = service.store.snapshot(); save(output/'before-source.json', before)
        actor = before['actors'][actor_id]
        audio = before['media_assets'][audio_id]
        if audio.get('kind') != 'speech' or not audio.get('alignment_path'):
            raise ValueError('Select retained speech with a pinned phoneme manifest')
        wave = service.store.resolve(audio['path'])
        manifest = service.store.resolve(audio['alignment_path'])
        if file_sha256(wave) != audio['sha256'] or file_sha256(manifest) != audio['alignment_sha256']:
            raise ValueError('Retained speech or its phoneme manifest changed')
        alignment = service.call('media.align', {'path': str(wave), 'alignment': str(manifest)})
        save(output/'alignment-call.json', alignment)
        started = time.perf_counter()
        response = service.call('face.from_audio', {
            'actor_id': actor_id, 'entity_id': actor['entity_id'], 'audio_id': audio_id,
            'alignment': alignment, 'transition_seconds': transition_seconds,
            'articulation_mode': 'continuous_v1', 'preserve_other_channels': True,
            'normal_correction_max_samples': 512})
        save(output/'speech-call.json', {'elapsed_seconds': time.perf_counter()-started, **response})
        after = service.store.snapshot(); new_actor = after['actors'][actor_id]
        checks = {key+'_exact': before.get(key) == after.get(key)
                  for key in ('entities', 'materials', 'lights', 'environment', 'camera', 'render', 'timeline', 'selection')}
        for key in ('rig', 'skin', 'rest_mesh', 'pose', 'root_translation', 'motions', 'surface_binding', 'oral_region', 'ocular_region'):
            checks['actor_'+key+'_exact'] = actor.get(key) == new_actor.get(key)
        checks['other_actors_exact'] = ({k: v for k, v in before['actors'].items() if k != actor_id} ==
                                       {k: v for k, v in after['actors'].items() if k != actor_id})
        checks['prior_performance_records_exact'] = all(after['face_performances'].get(k) == v for k, v in before['face_performances'].items())
        checks['prior_media_records_exact'] = all(after['media_assets'].get(k) == v for k, v in before['media_assets'].items())
        checks['speech_bytes_exact'] = file_sha256(wave) == audio['sha256']
        checks['phoneme_intervals_exact'] = alignment['phonemes'] == audio['phonemes']
        if actor.get('normal_correction'):
            checks['normal_ownership_and_bound_retained'] = all(actor['normal_correction'][key] == new_actor['normal_correction'][key]
                for key in ('part_ids', 'owned_vertex_count', 'vertex_count', 'max_angle_error_degrees'))
            checks['normal_correction_rebound_to_new_controls'] = actor['normal_correction']['identity'] != new_actor['normal_correction']['identity']
        save(output/'source-preservation.json', {'passed': all(checks.values()), 'checks': checks,
            'intended_writes': ['New alignment asset and record', 'Oral coefficient clock with retained other channels',
                                'New facial performance and current composition', 'Rebuilt existing owned normal correction']})
        if not all(checks.values()): raise AssertionError('Speech continuation changed protected source: ' + str(checks))

        old_binding, old_arrays = _read(actor, project)
        new_binding, new_arrays = _read(new_actor, project)
        old_names = before['face_performances'][old_binding['performance_id']]['names']
        new_names = after['face_performances'][new_binding['performance_id']]['names']
        oral_names = ['open', 'round', 'wide', 'teeth', 'closed']
        retained_names = [name for name in old_names if name not in oral_names]
        # All old keys plus interval interiors, not just the newly authored keys.
        probe = np.unique(np.r_[old_arrays['times'],
            old_arrays['times'][:-1]*.63+old_arrays['times'][1:]*.37,
            np.linspace(0, float(old_arrays['times'][-1]), 240)])
        retained_error = 0.; exact_keys = True
        for name in retained_names:
            old_column = old_arrays['weights'][:, old_names.index(name)]
            new_column = new_arrays['weights'][:, new_names.index(name)]
            exact_keys &= np.array_equal(np.interp(old_arrays['times'], new_arrays['times'], new_column), old_column)
            retained_error = max(retained_error, float(np.abs(np.interp(probe, old_arrays['times'], old_column)-
                                    np.interp(probe, new_arrays['times'], new_column)).max()))
        exact_basis = all(np.array_equal(old_arrays['basis'][old_names.index(name)], new_arrays['basis'][new_names.index(name)])
                          for name in old_names)
        old_oral = np.stack([np.interp(probe, old_arrays['times'], old_arrays['weights'][:, old_names.index(name)]) for name in oral_names], axis=1)
        new_oral = np.stack([np.interp(probe, new_arrays['times'], new_arrays['weights'][:, new_names.index(name)]) for name in oral_names], axis=1)
        clock = {'schema': 'imaginery.speech-retained-clock-consumer.v1',
            'passed': bool(exact_keys and exact_basis and retained_error <= .000000000001),
            'audio_sample_rate': audio['sample_rate'], 'audio_sample_count': audio['sample_count'],
            'audio_duration_seconds': audio['duration_seconds'], 'old_keyframes': len(old_arrays['times']),
            'new_keyframes': len(new_arrays['times']), 'independent_probe_count': len(probe),
            'retained_channel_names': retained_names, 'retained_old_key_values_exact': bool(exact_keys),
            'maximum_retained_channel_interpolation_error': retained_error,
            'all_original_target_fields_exact': exact_basis,
            'maximum_intended_oral_coefficient_change': float(np.abs(old_oral-new_oral).max()),
            'old_and_new_oral_samples': [{'time_seconds': float(t), 'old': a.tolist(), 'new': b.tolist()}
                                        for t, a, b in zip(probe, old_oral, new_oral)],
            'visual_or_perceptual_speech_acceptance': False}
        save(output/'clock-consumer.json', clock)
        if not clock['passed']: raise AssertionError('Speech edit changed retained fields or control interpolation')
        if implementation_hash() != implementation: raise RuntimeError('Implementation changed during authoring')
        result = {'passed': True, 'application_hash': implementation, 'project': str(project),
                  'actor_id': actor_id, 'performance_id': new_binding['performance_id'],
                  'source_sha256': file_sha256(project/'project.json'),
                  'new_keyframes': len(new_arrays['times']), 'retained_channels': len(retained_names)}
        save(output/'result.json', result)
        return result
    except Exception as exc:
        save(output/'failure.json', {'type': type(exc).__name__, 'message': str(exc),
                                    'application_hash_at_failure': implementation_hash()})
        raise
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predecessor', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--actor-id', required=True)
    parser.add_argument('--audio-id', required=True)
    parser.add_argument('--transition-seconds', type=float, default=.06)
    args = parser.parse_args()
    print(json.dumps(author(args.predecessor, args.output, args.actor_id, args.audio_id,
                            transition_seconds=args.transition_seconds)))


if __name__ == '__main__': main()

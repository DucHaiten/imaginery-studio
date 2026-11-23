"""Audio-clock, articulation and retained native-control regression checks."""
import copy
import json
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from imaginery.speech_articulation import VISEMES, articulate, classify_intervals
from imaginery.provenance import file_sha256


def row(start, end, name, **extra):
    return {'start_sample': start, 'end_sample': end, 'viseme': name, **extra}


def sample(times, weights, clock):
    return np.stack([np.interp(np.atleast_1d(clock), times, weights[:, i])
                     for i in range(weights.shape[1])], axis=-1)


def test_vietnamese_context_tokens_keep_their_exact_audio_intervals():
    symbols = ['^', 'm', 'ˈ', 'ə', 'ː', '4', ' ', 'z', 'ˈ', 'o', '2', 'j', '.', '$']
    original = [{'phoneme': s, 'start_sample': i * 100, 'end_sample': (i + 1) * 100}
                for i, s in enumerate(symbols)]
    before = copy.deepcopy(original)
    rows, report = classify_intervals(original, 1000, 1400)
    assert original == before
    assert [(r['start_sample'], r['end_sample']) for r in rows] == [(r['start_sample'], r['end_sample']) for r in original]
    assert [rows[i]['viseme'] for i in [1, 2, 3, 4, 5, 7, 8, 9, 10, 11]] == [
        'closed', 'open', 'open', 'open', 'open', 'teeth', 'round', 'round', 'round', 'round']
    assert rows[2]['context_interval_index'] == 3
    assert rows[4]['context_interval_index'] == rows[5]['context_interval_index'] == 3
    assert rows[3]['viseme_strength'] == .5
    assert rows[0]['viseme'] == rows[12]['viseme'] == rows[13]['viseme'] == 'neutral'
    assert report['unknown_symbols'] == []
    assert report['input_intervals_preserved']


def test_context_does_not_cross_real_pause_or_unaligned_gap():
    source = [{'phoneme': 'a', 'start_sample': 0, 'end_sample': 100},
              {'phoneme': '.', 'start_sample': 100, 'end_sample': 200},
              {'phoneme': '6', 'start_sample': 200, 'end_sample': 300},
              {'phoneme': 'ˈ', 'start_sample': 350, 'end_sample': 400},
              {'phoneme': 'o', 'start_sample': 450, 'end_sample': 500}]
    rows, report = classify_intervals(source, 1000, 600)
    assert rows[2]['viseme'] == rows[3]['viseme'] == 'neutral'
    assert report['unresolved_context_intervals'] == [2, 3]


def test_unknown_symbol_is_retained_and_reported_without_invented_motion():
    rows, report = classify_intervals([{'phoneme': '☃', 'start_sample': 0, 'end_sample': 100}], 1000, 100)
    assert rows[0]['viseme'] == 'neutral' and rows[0]['articulation_role'] == 'unknown'
    assert report['unknown_symbols'] == ['☃']


def test_adjacent_vowels_crossfade_without_intermediate_rest_or_overweight():
    source = [row(0, 100, 'neutral'), row(100, 500, 'open'), row(500, 900, 'round'), row(900, 1000, 'neutral')]
    times, weights, report = articulate(source, 1000, 1000)
    observed = sample(times, weights, [.25, .49, .5, .51, .75])
    assert np.array_equal(observed[[0, 4], :2], [[1., 0.], [0., 1.]])
    assert np.allclose(observed.sum(axis=1), 1., rtol=0, atol=1e-14)
    assert np.array_equal(observed[2, :2], [.5, .5])
    assert observed[1, 0] > observed[2, 0] > observed[3, 0]
    assert np.array_equal(sample(times, weights, [0, 1]), np.zeros((2, 5)))
    assert report['audio_intervals_shifted'] is False


def test_repeated_same_viseme_holds_across_phoneme_boundaries():
    times, weights, _ = articulate([row(0, 100, 'neutral'), row(100, 200, 'wide'),
        row(200, 300, 'wide'), row(300, 400, 'wide'), row(400, 500, 'neutral')], 1000, 500)
    observed = sample(times, weights, np.linspace(.15, .35, 31))
    assert np.array_equal(observed[:, VISEMES.index('wide')], np.ones(31))


def test_true_bilabial_closure_blocks_vowel_bleed_for_its_original_interval():
    source = [row(0, 100, 'neutral'), row(100, 300, 'open'), row(300, 400, 'closed'),
              row(400, 800, 'round'), row(800, 1000, 'neutral')]
    times, weights, _ = articulate(source, 1000, 1000)
    observed = sample(times, weights, np.linspace(.3, .4, 33))
    assert np.array_equal(observed[:, -1], np.ones(33))
    assert np.array_equal(observed[:, :-1], np.zeros((33, 4)))
    assert sample(times, weights, .299)[0, 0] > 0
    assert sample(times, weights, .401)[0, 1] > 0


def test_unaligned_silence_has_a_neutral_interior_and_clock_does_not_depend_on_fps():
    source = [row(50, 200, 'open'), row(700, 900, 'wide')]
    times, weights, _ = articulate(source, 1000, 1000)
    assert np.array_equal(sample(times, weights, [.4, .5, .6]), np.zeros((3, 5)))
    assert times[0] == 0 and times[-1] == 1
    # Both consumers evaluate the same time, regardless of neighboring frames.
    assert np.array_equal(sample(times, weights, np.arange(25)/24)[[6, 12, 18]],
                          sample(times, weights, np.arange(49)/48)[[12, 24, 36]])


def test_explicit_legacy_mode_keeps_original_isolated_triangles():
    source = [row(0, 200, 'neutral'), row(200, 600, 'open'), row(600, 1000, 'round')]
    times, weights, report = articulate(source, 1000, 1000, mode='isolated_v1')
    observed = sample(times, weights, [.2, .3, .4, .5, .6, .8, 1.])
    assert np.allclose(observed[:, 0], [0, .5, 1, .5, 0, 0, 0], rtol=0, atol=1e-15)
    assert np.array_equal(observed[:, 1], [0, 0, 0, 0, 0, 1, 0])
    assert report['mode'] == 'isolated_v1'


@pytest.mark.parametrize('change', ['overlap', 'reversed', 'outside', 'negative', 'fractional', 'bool',
                                    'unknown_viseme', 'negative_strength', 'large_strength', 'nan_strength'])
def test_invalid_interval_or_target_contract_is_rejected(change):
    rows = [row(0, 100, 'open'), row(100, 200, 'round')]
    if change == 'overlap': rows[1]['start_sample'] = 50
    elif change == 'reversed': rows.reverse()
    elif change == 'outside': rows[1]['end_sample'] = 201
    elif change == 'negative': rows[0]['start_sample'] = -1
    elif change == 'fractional': rows[0]['end_sample'] = 99.5
    elif change == 'bool': rows[0]['start_sample'] = False
    elif change == 'unknown_viseme': rows[0]['viseme'] = 'invented'
    else: rows[0]['viseme_strength'] = {'negative_strength': -.1, 'large_strength': 1.1, 'nan_strength': float('nan')}[change]
    with pytest.raises(ValueError): articulate(rows, 1000, 200)


@pytest.mark.parametrize('width', [0., -.1, float('nan'), float('inf'), True])
def test_invalid_transition_request_is_rejected(width):
    with pytest.raises(ValueError, match='transition_seconds'):
        articulate([row(0, 100, 'open')], 1000, 100, transition_seconds=width)


def test_media_alignment_uses_actual_decoded_clock_and_keeps_audio_bytes(tmp_path):
    from imaginery.media_tools import align
    pcm = np.sin(np.arange(1400)*.13).astype(np.float32)*.1
    path = tmp_path/'speech.wav'; sf.write(path, pcm, 1000, subtype='PCM_16')
    original = path.read_bytes()
    symbols = ['^', 'm', 'ˈ', 'ə', 'ː', '4', ' ', 'z', 'ˈ', 'o', '2', 'j', '.', '$']
    manifest = {'sha256': file_sha256(path), 'sample_rate': 1000, 'sample_count': 1400,
        'alignment_method': 'explicit_fixture_sample_clock',
        'phonemes': [{'phoneme': s, 'start_sample': i*100, 'end_sample': (i+1)*100} for i, s in enumerate(symbols)]}
    supplied = tmp_path/'phonemes.json'; supplied.write_text(json.dumps(manifest))
    store = SimpleNamespace(project_dir=tmp_path)
    result = align(store, {'path': str(path), 'alignment': str(supplied)})
    assert path.read_bytes() == original
    assert result['phonemes'] == manifest['phonemes']
    assert result['visemes'][3]['viseme'] == 'open'
    assert result['visemes'][4]['viseme'] == result['visemes'][5]['viseme'] == 'open'
    assert result['viseme_classification']['policy'] == 'ipa_context_v1'
    assert result['sample_count'] == 1400 and result['sample_rate'] == 1000
    manifest['sample_count'] = 1399; supplied.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='sample extent'):
        align(store, {'path': str(path), 'alignment': str(supplied)})


@pytest.mark.parametrize('timeline_evaluate', [False, True])
def test_other_native_channels_keep_exact_keys_and_interpolation(tmp_path, timeline_evaluate):
    from test_face_normal_v051 import composed_scene
    from imaginery.face_body_composition import _read, _sample
    from imaginery.face_performance import _retain_other_face_channels, _author_clip
    service, source, rig, original_basis = composed_scene(tmp_path, policy='target_linear')
    try:
        source['timeline']['evaluate'] = timeline_evaluate
        before = copy.deepcopy(source)
        old_binding, old_arrays = _read(source['actors']['ribbon-actor'], tmp_path)
        times = np.array([0., .3, .8, 2.]); weights = np.array([[0.], [.7], [.3], [0.]])
        args = {'actor_id': 'ribbon-actor'}
        merged = _retain_other_face_channels(source, rig, times, original_basis[:1]*.1,
                                              weights, ['open'], tmp_path, {}, args)
        new_rig, clock, basis, coefficients, names, receipt = merged
        assert names == ['open', 'local-flex', 'zero-morph']
        assert np.array_equal(basis[1:], original_basis)
        for t in [0, .17, .3, .49, .8, 1, 1.37, 2]:
            actual = sample(clock, coefficients, t)[0, 1:]
            expected, _ = _sample(old_binding, old_arrays, t)
            assert np.allclose(actual, expected, rtol=0, atol=1e-15)
        result = _author_clip(source, new_rig, clock, basis, coefficients, names, tmp_path, receipt, args)
        actor = result['source']['actors']['ribbon-actor']
        assert actor['facial_composition']['body_motion_id'] == old_binding['body_motion_id']
        assert actor['facial_composition']['normal_policy'] == 'target_linear'
        assert actor['motions'] == before['actors']['ribbon-actor']['motions']
        assert result['source']['timeline'] == before['timeline']
        assert source == before
    finally: service.manager.close()


def test_changed_face_rebuilds_same_owned_normal_bound_without_touching_prior_source(tmp_path):
    from test_face_normal_v051 import composed_scene
    from imaginery.actor_normal_correction import bake, read
    from imaginery.face_body_composition import _read
    from imaginery.face_performance import _author_clip
    from imaginery.snapshot import prepare_snapshot
    service, source, rig, basis = composed_scene(tmp_path, policy='target_linear')
    try:
        actor = source['actors']['ribbon-actor']
        binding, _ = bake(actor, source, tmp_path, {'part_ids': ['fabric'], 'max_angle_error_degrees': .5})
        actor['normal_correction'] = binding
        before = copy.deepcopy(source)
        prior, arrays = _read(actor, tmp_path)
        result = _author_clip(source, rig, arrays['times'], basis, arrays['weights']*.5,
            source['face_performances'][prior['performance_id']]['names'], tmp_path,
            {'kind': 'authored_control_change_fixture'}, {'actor_id': 'ribbon-actor'})
        current = result['source']['actors']['ribbon-actor']
        updated = current['normal_correction']
        assert updated['identity'] != binding['identity']
        assert updated['part_ids'] == ['fabric'] and updated['max_angle_error_degrees'] == .5
        assert updated['source_input_identity'] != binding['source_input_identity']
        read(current, tmp_path)
        prepare_snapshot(result['source'], tmp_path, time=.43)
        assert source == before
        assert current['rest_mesh'] == actor['rest_mesh'] and current['skin'] == actor['skin']
        assert result['result']['normal_correction_rebuild']['prior_identity'] == binding['identity']
    finally: service.manager.close()

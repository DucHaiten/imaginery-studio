"""Editable five-target articulation on an unchanged audio sample clock.

The IPA classification and transition widths are authored animation rules,
not a reconstruction of the speaker's measured facial motion. Phoneme rows
remain individually traceable, including stress, length and tone tokens.
"""
from __future__ import annotations

import copy
import math
import numbers
import unicodedata

import numpy as np


VISEMES = ('open', 'round', 'wide', 'teeth', 'closed')
CLASSIFICATION = 'ipa_context_v1'
ARTICULATION = 'continuous_v1'
DEFAULT_TRANSITION_SECONDS = .06

_CLASSES = {
    **{c: ('closed', 1.) for c in 'pbmɓ'},
    **{c: ('round', 1.) for c in 'ouʊɔwʋyʏøœɶɒ'},
    **{c: ('wide', 1.) for c in 'ieɪɛæ'},
    **{c: ('open', 1.) for c in 'aɑ'},
    **{c: ('teeth', 1.) for c in 'fvθð'},
    **{c: ('teeth', .5) for c in 'szʃʒɕʑ'},
    'ʌ': ('open', .8), 'ɐ': ('open', .75), 'ə': ('open', .5),
    'ɜ': ('open', .65), 'ɤ': ('open', .65), 'ɯ': ('open', .3),
    'ɨ': ('open', .3), 'ʉ': ('round', .65), 'ɞ': ('round', .65),
}
_CONTEXT_CONSONANTS = frozenset('tdkgqʔɟcɢɡɲŋɳɴnrɾɹɻlɭɬɮʎʟhjxɣχʁħʕɦʈɖʙʀɱɰɽ')
_PREFIX = frozenset('ˈˌ')
_SUFFIX = frozenset('ːˑ˥˦˧˨˩ꜛꜜ0123456789')
_PAUSES = frozenset(('^', '$', '.', ',', ';', ':', '!', '?', 'sil', 'sp', 'pau', '<sil>', '<pad>'))


def _integer(value, label, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise ValueError(label + ' must be an integer sample-clock value')
    value = int(value)
    if value < (1 if positive else 0):
        raise ValueError(label + ' is outside the audio sample clock')
    return value


def validate_intervals(rows, sample_rate, sample_count):
    rate = _integer(sample_rate, 'sample_rate', positive=True)
    count = _integer(sample_count, 'sample_count', positive=True)
    if not isinstance(rows, list) or not rows:
        raise ValueError('Articulation needs nonempty aligned intervals')
    previous = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Aligned interval must be an object')
        start = _integer(row.get('start_sample'), 'start_sample')
        end = _integer(row.get('end_sample'), 'end_sample')
        if not previous <= start < end <= count:
            raise ValueError('Aligned intervals must be ordered, nonoverlapping and inside the audio extent')
        previous = end
    return rate, count


def _classify(symbol):
    if not isinstance(symbol, str):
        raise ValueError('Aligned phoneme must be text')
    if symbol in _PAUSES:
        return 'neutral', 0., 'pause'
    if not symbol.strip():
        return 'neutral', 0., 'word_boundary'
    raw = unicodedata.normalize('NFD', symbol)
    bare = ''.join(c for c in raw if not unicodedata.combining(c))
    if bare and all(c in _PREFIX for c in bare):
        return 'neutral', 0., 'prefix'
    if (bare and all(c in _SUFFIX for c in bare)) or not bare:
        return 'neutral', 0., 'suffix'
    # A compound IPA token keeps its first visible target. The original token
    # is retained; this rule does not claim intratoken diphthong reconstruction.
    for c in bare:
        if c in _CLASSES:
            name, strength = _CLASSES[c]
            return name, strength, 'phoneme'
    if all(c in _CONTEXT_CONSONANTS or c in _PREFIX or c in _SUFFIX or c in '͜͡ʲʷʰ' for c in bare):
        return 'neutral', 0., 'context'
    return 'neutral', 0., 'unknown'


def classify_intervals(phonemes, sample_rate, sample_count):
    """Retain every input interval while resolving nonarticulatory tokens."""
    rate, count = validate_intervals(phonemes, sample_rate, sample_count)
    rows = []
    for index, row in enumerate(phonemes):
        name, strength, role = _classify(row.get('phoneme'))
        rows.append({**copy.deepcopy(row), 'viseme': name, 'viseme_strength': strength,
                     'articulation_role': role, 'source_interval_index': index,
                     'start_seconds': row['start_sample'] / rate,
                     'end_seconds': row['end_sample'] / rate})

    def neighbor(index, direction, *, stop_at_word):
        prior = rows[index]
        for j in range(index + direction, len(rows) if direction > 0 else -1, direction):
            candidate = rows[j]
            adjacent = (prior['end_sample'] == candidate['start_sample'] if direction > 0 else
                        candidate['end_sample'] == prior['start_sample'])
            if not adjacent or candidate['articulation_role'] in {'pause', 'unknown'}:
                return None
            if stop_at_word and candidate['articulation_role'] == 'word_boundary':
                return None
            if candidate['articulation_role'] == 'phoneme':
                return j
            prior = candidate
        return None

    for index, row in enumerate(rows):
        role = row['articulation_role']
        if role in {'phoneme', 'pause', 'unknown'}:
            continue
        left = neighbor(index, -1, stop_at_word=role != 'word_boundary')
        right = neighbor(index, 1, stop_at_word=role != 'word_boundary')
        if role == 'prefix':
            chosen = right
        elif role == 'suffix':
            chosen = left
        else:
            candidates = [j for j in (left, right) if j is not None]
            centre = (row['start_sample'] + row['end_sample']) / 2
            chosen = min(candidates, key=lambda j: abs(centre -
                         (rows[j]['start_sample'] + rows[j]['end_sample']) / 2)) if candidates else None
        if chosen is not None:
            row['viseme'] = rows[chosen]['viseme']
            row['viseme_strength'] = rows[chosen]['viseme_strength']
            row['context_interval_index'] = chosen
    return rows, {'schema': 'imaginery.speech-viseme-classification.v1',
                  'policy': CLASSIFICATION, 'sample_rate': rate, 'sample_count': count,
                  'input_intervals_preserved': True,
                  'unknown_symbols': sorted({row['phoneme'] for row in rows if row['articulation_role'] == 'unknown'}),
                  'unresolved_context_intervals': [i for i, row in enumerate(rows)
                      if row['articulation_role'] in {'prefix', 'suffix', 'context', 'word_boundary'}
                      and 'context_interval_index' not in row],
                  'semantics': 'Authored five-target IPA classification with contextual nonarticulatory tokens; not measured facial motion.'}


def articulate(visemes, sample_rate, sample_count, names=VISEMES, *,
               mode=ARTICULATION, transition_seconds=DEFAULT_TRANSITION_SECONDS):
    """Produce a piecewise-linear clip, including hard bilabial plateaus.

    Continuous targets crossfade without an intermediate zero. Each true
    bilabial interval reaches its declared closure at the original start and
    keeps it through the original end. Audio intervals and duration never move.
    """
    rate, count = validate_intervals(visemes, sample_rate, sample_count)
    if mode not in {ARTICULATION, 'isolated_v1'}:
        raise ValueError('Unknown articulation mode: ' + str(mode))
    if (isinstance(transition_seconds, bool) or not isinstance(transition_seconds, (int, float))
            or not math.isfinite(transition_seconds) or transition_seconds <= 0):
        raise ValueError('transition_seconds must be finite and positive')
    names = list(names)
    if len(names) != len(set(names)) or not names or any(name not in VISEMES for name in names):
        raise ValueError('Articulation names must be unique supported oral targets')
    zero = np.zeros(len(names), dtype=np.float64)
    intervals = []
    previous = 0
    for row in visemes:
        label = row.get('viseme')
        if label != 'neutral' and label not in names:
            raise ValueError('Unsupported aligned viseme: ' + str(label))
        strength = row.get('viseme_strength', 1. if label != 'neutral' else 0.)
        if (isinstance(strength, bool) or not isinstance(strength, (int, float)) or
                not math.isfinite(strength) or not 0 <= strength <= 1):
            raise ValueError('Viseme strength must be finite in 0..1')
        value = zero.copy()
        if label != 'neutral':
            value[names.index(label)] = strength
        start, end = int(row['start_sample']), int(row['end_sample'])
        if start > previous:
            intervals.append([previous, start, zero.copy(), False])
        hard = label == 'closed' and row.get('articulation_role', 'phoneme') == 'phoneme'
        intervals.append([start, end, value, hard])
        previous = end
    if previous < count:
        intervals.append([previous, count, zero.copy(), False])

    if mode == 'isolated_v1':
        # Exact original triangular rule for a caller retaining a legacy clip.
        clock = {0., count / rate}
        for row in visemes:
            start, end = row['start_sample'] / rate, row['end_sample'] / rate
            clock.update([start, (start + end) / 2, end])
        times = np.array(sorted(clock)); weights = np.zeros((len(times), len(names)))
        for row in visemes:
            if row['viseme'] == 'neutral':
                continue
            start, end = row['start_sample'] / rate, row['end_sample'] / rate
            centre = (start + end) / 2
            envelope = np.maximum(0, np.minimum((times - start) / max(centre - start, 1e-12),
                                               (end - times) / max(end - centre, 1e-12)))
            column = names.index(row['viseme'])
            weights[:, column] = np.maximum(weights[:, column], envelope * row.get('viseme_strength', 1.))
    else:
        spans = []
        for start, end, value, hard in intervals:
            if spans and spans[-1][1] == start and np.array_equal(spans[-1][2], value) and spans[-1][3] == hard:
                spans[-1][1] = end
            else:
                spans.append([start, end, value, hard])
        keys = {}

        def put(time, value):
            key = float(time)
            if key in keys and not np.array_equal(keys[key], value):
                raise ValueError('Articulation transition collapsed distinct controls onto one timestamp')
            keys[key] = value.copy()

        put(0., spans[0][2]); put(float(count), spans[-1][2])
        width = transition_seconds * rate
        for a, b in zip(spans[:-1], spans[1:]):
            boundary = a[1]
            if a[3] and not b[3]:
                left, right = boundary, boundary + min(width, (b[1] - b[0]) / 2)
            elif b[3] and not a[3]:
                left, right = boundary - min(width, (a[1] - a[0]) / 2), boundary
            else:
                left = boundary - min(width / 2, (a[1] - a[0]) / 2)
                right = boundary + min(width / 2, (b[1] - b[0]) / 2)
            put(left, a[2]); put(right, b[2])
        clock = np.array(sorted(keys), dtype=np.float64)
        times = clock / rate
        weights = np.stack([keys[float(t)] for t in clock])
    if len(times) < 2 or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Articulation needs a representable strictly increasing clock')
    if not np.isfinite(weights).all() or np.any(weights < 0) or np.any(weights.sum(axis=1) > 1. + 1e-12):
        raise ValueError('Articulation weights exceeded the authored convex target budget')
    report = {'schema': 'imaginery.speech-articulation.v1', 'mode': mode,
              'transition_seconds': float(transition_seconds), 'sample_rate': rate,
              'sample_count': count, 'duration_seconds': count / rate,
              'keyframes': len(times), 'interval_count': len(visemes),
              'maximum_total_weight': float(weights.sum(axis=1).max()),
              'audio_intervals_shifted': False, 'audio_bytes_modified': False,
              'interpolation': 'piecewise linear coefficients, same source clock for native and GLB',
              'semantics': 'Authored coarticulation; perceptual speech fidelity requires actual playback and review.'}
    return times, weights, report

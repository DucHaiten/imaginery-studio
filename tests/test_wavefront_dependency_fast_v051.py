"""Exact tokenizer and retained relocation equivalence for ordinary OBJ/MTL."""
from __future__ import annotations

import hashlib
from pathlib import Path
import random
import shlex

import pytest

from imaginery import provenance


# Frozen reference from provenance.py SHA256
# de5220d525e1123612fe5e7147ccaf52b5314f413965b90465749a0049a88275.
def _legacy_dependency_tokens(line):
    """Return token indices containing filenames, keeping map options intact."""
    try:
        words = shlex.split(line, comments=True)
    except ValueError as exc:
        raise ValueError('Invalid OBJ/MTL dependency line: ' + line) from exc
    if not words:
        return words, []
    tag = words[0].lower()
    if tag == 'mtllib':
        return words, list(range(1, len(words)))
    if not (tag.startswith('map_') or tag in {'bump', 'norm', 'disp', 'decal', 'refl'}):
        return words, []
    index = 1
    vector_options = {'-o', '-s', '-t'}
    numeric_options = {'-mm': 2, '-bm': 1, '-boost': 1, '-texres': 1}
    string_options = {'-clamp', '-blendu', '-blendv', '-imfchan', '-type', '-cc', '-colorspace'}
    while index < len(words) and words[index].startswith('-'):
        option = words[index]
        index += 1
        if option in vector_options:
            count = 0
            while count < 3 and index < len(words):
                try:
                    float(words[index])
                except ValueError:
                    break
                index += 1
                count += 1
            if not count:
                raise ValueError('Missing OBJ/MTL numeric option: ' + option)
        elif option in numeric_options or option in string_options:
            count = numeric_options.get(option, 1)
            if index + count >= len(words):
                raise ValueError('Missing OBJ/MTL option or texture filename: ' + option)
            index += count
        else:
            raise ValueError('Unsupported OBJ/MTL dependency option: ' + option)
    if index >= len(words):
        raise ValueError('Missing OBJ/MTL texture filename: ' + line)
    # Unquoted spaces in texture filenames are common. Their suffix is one path.
    words[index:] = [' '.join(words[index:])]
    return words, [index]


def _outcome(reader, line):
    try:
        return {'tokens': reader(line)}
    except ValueError as error:
        return {'error_type': type(error).__name__, 'message': str(error)}


def test_every_ascii_character_matches_frozen_tokenizer():
    for code in range(128):
        character = chr(code)
        for line in (f'v 1{character}2 3', f'v 1{character} 2',
                     f'{character}v 1 2 3', f'map_Kd texture{character}name.png',
                     f'mtllib one{character}two.mtl'):
            assert _outcome(provenance._wavefront_dependency_tokens, line) == _outcome(
                _legacy_dependency_tokens, line), repr(line)


def test_deterministic_geometry_lines_match_frozen_tokenizer():
    generator = random.Random(870321)
    lines = ['', ' ', '\t\r\n', 'o mesh-name', 'g named.group', 'usemtl skin', 's off', 's 1']
    for index in range(1000):
        values = [format(generator.uniform(-1000, 1000), '.9g') for _ in range(3)]
        separator = generator.choice([' ', '  ', '\t', ' \t '])
        lines.append(generator.choice(['', ' ', '\t']) + separator.join(['v', *values])
                     + generator.choice(['', '\n', '\r\n']))
        lines.append(separator.join(['vn', *values]))
        lines.append(separator.join(['vt', *values[:2]]))
        corners = [f'{index+1}/{index+2}/{index+3}', f'-{index+2}//{index+3}', str(index+3)]
        lines.append(separator.join(['f', *corners]))
    for line in lines:
        assert provenance._wavefront_dependency_tokens(line) == _legacy_dependency_tokens(line)


@pytest.mark.parametrize('line', [
    'mtllib one.mtl two.mtl',
    'MTLLIB single.mtl',
    'mtllib "material with space.mtl"',
    "mtllib 'material with space.mtl' # comment",
    'mtllib material\\ with\\ space.mtl',
    'map_Kd albedo.png',
    'MAP_KD unquoted texture path.png',
    'map_Kd -o .1 .2 .3 -s 2 2 2 -clamp on texture.png',
    'map_Kd -o -1 -2 -3 texture.png',
    'map_Kd -o .1 -s 2 texture.png',
    'map_Kd -mm .2 .8 -boost 2 -texres 1024 texture.png',
    'bump -bm .5 "normal texture.png"',
    'norm -type sphere texture.png',
    'refl -type sphere -colorspace linear texture.png',
    'map_d -imfchan a -blendu on -blendv off -cc on texture.png',
    'disp texture.png # trailing comment',
    'decal escaped\\#name.png',
    '# only a comment',
    'v 1 2 3 # a geometric comment',
    'mtllib màu-da.mtl',
    'map_Kd texture\u00a0name.png',
    'map_Kd texture\u2003name.png',
    'mtllib "hash#name.mtl"',
    'v 1\v2 3',
    'v 1\f2 3',
    'v 1\x1c2 3',
    'v 1\x1d2 3',
    'v 1\x1e2 3',
    'v 1\x1f2 3',
])
def test_dependency_and_ambiguous_lines_match_original(line):
    assert _outcome(provenance._wavefront_dependency_tokens, line) == _outcome(
        _legacy_dependency_tokens, line)


@pytest.mark.parametrize('line', [
    'mtllib "unterminated', "v 'unterminated", 'v trailing\\',
    'map_Kd', 'bump', 'map_Kd -o', 'map_Kd -o texture.png',
    'map_Kd -mm 1 texture.png', 'map_Kd -clamp on',
    'map_Kd -unsupported value texture.png',
])
def test_malformed_lines_preserve_exact_rejection(line):
    expected = _outcome(_legacy_dependency_tokens, line)
    assert 'error_type' in expected
    assert _outcome(provenance._wavefront_dependency_tokens, line) == expected


def test_plain_geometry_skips_shlex_but_ambiguous_input_uses_it(monkeypatch):
    actual = shlex.split
    calls = []

    def tracked(line, *args, **kwargs):
        calls.append(line)
        return actual(line, *args, **kwargs)

    monkeypatch.setattr(provenance.shlex, 'split', tracked)
    assert provenance._wavefront_dependency_tokens('v  1.2\t-3.4  0\r\n') == (
        ['v', '1.2', '-3.4', '0'], [])
    assert not calls
    for line in ('v 1 2 3 # comment', 'v 1\x1c2 3', 'mtllib "space name.mtl"',
                 'mtllib màu.mtl'):
        provenance._wavefront_dependency_tokens(line)
    assert len(calls) == 4


def _dependency_source(root):
    (root / 'materials').mkdir(parents=True)
    (root / 'textures').mkdir()
    (root / 'textures' / 'skin texture.png').write_bytes(b'exact-diffuse-payload')
    (root / 'textures' / 'normal.png').write_bytes(b'exact-normal-payload')
    (root / 'materials' / 'skin material.mtl').write_bytes(
        b'newmtl skin\r\nKd 0.2 0.3 0.4\n'
        b'map_Kd -s 1 1 1 "../textures/skin texture.png"\n'
        b'bump -bm .4 ../textures/normal.png # preserve dependency comment\n')
    (root / 'mesh.obj').write_bytes(
        b'mtllib "materials/skin material.mtl"\r\n'
        b'v  0.0\t0.0  0.0\r\n'
        b'v 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\n'
        b'vn 0 0 1\nusemtl skin\nf 1/1/1 2/2/1 3/3/1\n')
    return {'assets': [{'kind': 'reference', 'path': str(root / 'mesh.obj')}]}


@pytest.mark.parametrize('relayout', [False, True])
def test_real_closure_and_relocation_preserve_outputs(tmp_path, monkeypatch, relayout):
    source_root = tmp_path / 'source'
    source = _dependency_source(source_root)
    original_bytes = {str(path): path.read_bytes() for path in source_root.rglob('*') if path.is_file()}
    fast_reader = provenance._wavefront_dependency_tokens
    outcomes = []
    for label, reader in [('original', _legacy_dependency_tokens), ('fast', fast_reader)]:
        monkeypatch.setattr(provenance, '_wavefront_dependency_tokens', reader)
        closure = provenance.DependencyClosure(source, source_root)
        target = tmp_path / label
        mapping = {key: target / ('separate/' + hashlib.sha256(key.encode()).hexdigest()[:8] + '/' + Path(key).name
                                 if relayout else str(Path(key).relative_to(source_root)))
                   for key in closure.records}
        plan = provenance.RelocationPlan(closure, mapping, relative_to=target)
        manifest = plan.materialize()
        outcomes.append({'closure': closure.manifest(), 'source': plan.rewrite(source),
                         'payloads': dict(plan.payloads),
                         'manifest': [{**row, 'path': str(Path(row['path']).relative_to(target))}
                                      for row in manifest]})
        for key, payload in plan.payloads.items():
            if Path(key).suffix == '.obj':
                # Only dependency declarations are allowed to change during relocation.
                assert payload.splitlines(keepends=True)[1:] == original_bytes[key].splitlines(keepends=True)[1:]
            if not relayout:
                assert payload == original_bytes[key]
    assert outcomes[0] == outcomes[1]
    assert {str(path): path.read_bytes() for path in source_root.rglob('*') if path.is_file()} == original_bytes


def test_changed_dependency_still_fails_capture(tmp_path):
    source_root = tmp_path / 'source'
    source = _dependency_source(source_root)
    closure = provenance.DependencyClosure(source, source_root)
    mapping = {key: tmp_path / 'captured' / str(Path(key).relative_to(source_root))
               for key in closure.records}
    plan = provenance.RelocationPlan(closure, mapping)
    (source_root / 'textures' / 'normal.png').write_bytes(b'changed-after-discovery')
    with pytest.raises(RuntimeError, match='Dependency changed during capture'):
        plan.materialize()

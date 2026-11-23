"""Exercise real portable paths and fail-closed continuation input checks."""
import copy
import importlib.util
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.meshes import write_ply
from imaginery.provenance import file_sha256
from imaginery.snapshot import COMPILER_HASH
from imaginery.store import digest


TOOLS = Path(__file__).resolve().parents[1] / 'tools'


def load(name):
    spec = importlib.util.spec_from_file_location('test_' + Path(name).stem, TOOLS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qualify = load('qualify_character_refinement_v051.py')
continuation = load('continue_character_refinement_consumer_v051.py')


def triangle_snapshot(project):
    project.mkdir()
    texture = project / 'albedo.png'
    Image.new('RGB', (2, 2), (80, 140, 220)).save(texture)
    mesh = project / 'triangle.ply'
    write_ply(mesh, np.array([[0., 0, 0], [1., 0, 0], [0., 1., 0]]),
              np.array([[0, 1, 2]]), np.array([[0., 0, 1.]] * 3),
              np.array([[0., 0], [1., 0], [0., 1.]]))
    return {'entities': [{'id': 'surface', 'material': 'paint', 'geometry': {
                'path': 'triangle.ply', 'artifact_sha256': file_sha256(mesh)}}],
            'materials': {'paint': {'id': 'paint', 'type': 'principled', 'textures': {
                'base_color': {'path': 'albedo.png', 'sha256': file_sha256(texture),
                               'color_space': 'sRGB', 'filter': 'bilinear'}}}}}


def test_relative_and_absolute_texture_paths_have_same_fingerprint(tmp_path):
    source = triangle_snapshot(tmp_path / 'source')
    portable = triangle_snapshot(tmp_path / 'portable')
    absolute = copy.deepcopy(source)
    absolute['materials']['paint']['textures']['base_color']['path'] = str(tmp_path / 'source/albedo.png')
    before = copy.deepcopy([source, portable, absolute])
    fingerprints = [qualify.native_fingerprints(source, tmp_path / 'source'),
                    qualify.native_fingerprints(portable, tmp_path / 'portable'),
                    qualify.native_fingerprints(absolute, tmp_path / 'source')]
    assert fingerprints[0] == fingerprints[1] == fingerprints[2]
    assert [source, portable, absolute] == before


def test_changed_texture_bytes_are_still_rejected(tmp_path):
    source = triangle_snapshot(tmp_path / 'source')
    Image.new('RGB', (2, 2), (255, 0, 0)).save(tmp_path / 'source/albedo.png')
    with pytest.raises(ValueError, match='compiled texture changed'):
        qualify.native_fingerprints(source, tmp_path / 'source')


def test_stale_retained_input_is_rejected_at_admission(tmp_path):
    path = tmp_path / 'snapshot.json'
    path.write_bytes(b'first')
    prior = continuation.record(path)
    path.write_bytes(b'other')
    with pytest.raises(ValueError, match='pinned identity'):
        continuation.Inputs().add(path, prior)


def test_changed_admitted_input_is_rejected_before_completion(tmp_path):
    path = tmp_path / 'snapshot.json'
    path.write_bytes(b'first')
    inputs = continuation.Inputs()
    inputs.add(path)
    path.write_bytes(b'other')
    with pytest.raises(ValueError, match='changed during continuation'):
        inputs.verify_unchanged()


@pytest.mark.parametrize('change', ['source', 'compiler', 'clock', 'revision'])
def test_retained_snapshot_is_bound_to_source_compiler_and_clock(change):
    source = {'id': 'one-source', 'revision': 9}
    compiler = digest({'python': COMPILER_HASH, 'ink': None})
    snapshot = {'source_hash': digest(source), 'compiled_revision': 9,
                'compiler_hash': compiler,
                'compiler_identity': {'scope': 'python-native-only', 'sha256': compiler},
                'timeline': {'time': .6}}
    continuation.check_snapshot(snapshot, source, .6)
    if change == 'source':
        source['id'] = 'another-source'
    elif change == 'compiler':
        snapshot['compiler_hash'] = 'f' * 64
    elif change == 'clock':
        snapshot['timeline']['time'] = .61
    else:
        snapshot['compiled_revision'] = 10
    with pytest.raises(ValueError, match='Retained snapshot'):
        continuation.check_snapshot(snapshot, source, .6)

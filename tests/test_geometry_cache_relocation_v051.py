"""Regression for the payload-only Ink cache retained in a portable project."""
import copy
from pathlib import Path
import zipfile

import numpy as np

from imaginery import geometry
from imaginery.portability import verify_bundle
from imaginery.service import StudioService
from imaginery.snapshot import prepare_snapshot
from imaginery.store import ProjectStore


def test_portable_compiled_geometry_repairs_missing_manifest_and_reuses_result(tmp_path, monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE', str(tmp_path / 'resources'))
    store = ProjectStore.create(tmp_path / 'original')
    service = StudioService(store)
    wall = {'id': 'wall-with-door', 'kind': 'wall', 'material': 'default',
            'procedural_seed': 173, 'position': [0, 0, 0], 'rotation': [0, 0, 0],
            'scale': [1, 1, 1], 'visible': True,
            'params': {'width': 4.8, 'height': 2.9, 'thickness': .18,
                       'openings': [{'id': 'entry', 'kind': 'door', 'x': -1.1,
                                     'width': .95, 'height': 2.15}]}}
    try:
        identity = geometry.compiler_identity()
        original = geometry.compile_entity(wall, store.project_dir, compiler=identity)
        expected_arrays = geometry.read_mesh_arrays(original, store.project_dir)
        render_paths = {original['path']} | {part['path'] for part in original['parts']}
        expected_bytes = {path: (store.project_dir / path).read_bytes() for path in render_paths}
        wall['geometry'] = original
        service.call('entity.add', wall)
        source = store.snapshot()
        bundle = service.call('project.bundle', {'path': str(tmp_path / 'portable.zip'), 'candidate_only': True})
        verify_bundle(bundle['path'])
        relocated = tmp_path / 'relocated'
        with zipfile.ZipFile(bundle['path']) as archive:
            archive.extractall(relocated)
        reopened = ProjectStore.open(relocated)
        reopened_source = reopened.snapshot()
        # Render dependencies survive, while compiler intermediates are rebuilt
        # from editable source. This is the real portable archive, not a cache
        # directory manually cleaned to make the consumer succeed.
        partial = relocated / Path(original['path']).parent
        assert partial.is_dir() and not (partial / 'manifest.json').exists()
        assert all((relocated / path).read_bytes() == payload for path, payload in expected_bytes.items())

        compiled = prepare_snapshot(reopened_source, relocated)
        repaired = compiled['entities'][0]['geometry']
        assert repaired['cache_key'] == original['cache_key']
        assert reopened.snapshot() == reopened_source
        assert store.snapshot() == source
        assert all((relocated / path).read_bytes() == payload for path, payload in expected_bytes.items())
        for key in ('path', 'binary_path', 'glb_path', 'manifest_path'):
            assert (relocated / repaired[key]).is_file()
        actual_arrays = geometry.read_mesh_arrays(repaired, relocated)
        for key in ('positions', 'normals', 'uv', 'indices'):
            assert np.array_equal(actual_arrays[key], expected_arrays[key])

        report = service.call('production.inspect_portable', {'path': bundle['path']})
        assert report['passed'], report['blockers']
        assert report['counts']['outside_dependency_count'] == 0
        assert report['measurements']['data_fingerprint'] == report['measurements']['source_data_fingerprint']

        def unexpected_generation(*args, **kwargs):
            raise AssertionError('A validated rebuilt cache must not launch the geometry worker again')

        monkeypatch.setattr(geometry.subprocess, 'run', unexpected_generation)
        reused = geometry.compile_entity(copy.deepcopy(wall), relocated, compiler=identity)
        assert reused == repaired
    finally:
        service.manager.close()


def test_compiled_cache_repairs_missing_binary_with_manifest_retained(tmp_path):
    wall = {'id': 'wall', 'kind': 'wall', 'material': 'default',
            'params': {'width': 1.8, 'height': 2.5, 'thickness': .16}}
    identity = geometry.compiler_identity()
    original = geometry.compile_entity(wall, tmp_path, seed=73, compiler=identity)
    binary = tmp_path / original['binary_path']
    expected_binary = binary.read_bytes()
    expected_arrays = geometry.read_mesh_arrays(original, tmp_path)
    binary.unlink()
    assert (tmp_path / original['manifest_path']).is_file()
    assert (tmp_path / original['path']).is_file()

    repaired = geometry.compile_entity(wall, tmp_path, seed=73, compiler=identity)
    assert repaired['cache_key'] == original['cache_key']
    assert binary.read_bytes() == expected_binary
    actual_arrays = geometry.read_mesh_arrays(repaired, tmp_path)
    for key in ('positions', 'normals', 'uv', 'indices'):
        assert np.array_equal(actual_arrays[key], expected_arrays[key])

"""Input references retain their bytes across project and Windows drive roots."""
import hashlib
import ntpath
from pathlib import Path, PureWindowsPath

import pytest

from imaginery import file_io
from imaginery.provenance import freeze_source, verify_retained
from imaginery.reference import _asset, _resolve
from imaginery.store import empty_project


@pytest.mark.parametrize('asset,root,expected', [
    (r'D:\photos\front.png', r'C:\projects\portrait', r'D:\photos\front.png'),
    (r'C:\photos\front.png', r'C:\projects\portrait', r'..\..\photos\front.png'),
    (r'c:\projects\portrait\front.png', r'C:\projects\portrait', 'front.png'),
    (r'\\nas\photos\front.png', r'\\nas\projects\portrait', r'\\nas\photos\front.png'),
    (r'\\nas\photos\front.png', r'\\nas\photos\portrait', r'..\front.png'),
])
def test_windows_drive_and_unc_references_keep_actual_input_location(monkeypatch, asset, root, expected):
    # ntpath is the actual Windows path algorithm, exercised on every CI OS.
    monkeypatch.setattr(file_io, '_path', ntpath)
    assert file_io.relative_or_absolute_path(PureWindowsPath(asset), PureWindowsPath(root)) == expected


def test_external_reference_image_retains_exact_bytes_after_freezing_project(tmp_path):
    # Windows CI checks out on D: while pytest puts the project on C:.
    # The same real fixture is intentionally outside the project on every OS.
    image = Path(__file__).parent / 'fixtures/reference_v050/astronaut.png'
    project = tmp_path / 'project'
    project.mkdir()
    record = _asset(image, project)
    assert _resolve(record['path'], project).resolve() == image.resolve()
    expected = hashlib.sha256(image.read_bytes()).hexdigest()
    assert record['sha256'] == expected
    source = empty_project('External reference retention')
    source['references'] = [{'id': 'front', **record}]
    retained = freeze_source(source, project, tmp_path / 'retained')
    frozen_image = Path(retained['source']['references'][0]['path'])
    assert frozen_image.resolve() != image.resolve()
    assert frozen_image.read_bytes() == image.read_bytes()
    assert retained['source']['references'][0]['sha256'] == expected
    assert verify_retained(retained['manifest_path']) == retained['basis']
    frozen_image.write_bytes(b'changed reference')
    with pytest.raises(RuntimeError, match='Retained dependency was changed'):
        verify_retained(retained['manifest_path'])

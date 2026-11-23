"""Native payload changes must invalidate identities and installed providers."""
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from imaginery import native_exr, provenance


@pytest.mark.parametrize('name', ['BUILD.json', 'imaginery_exr_threadpool.cpp',
                                 'imaginery_exr_threadpool.so'])
def test_native_exr_payload_participates_in_implementation_identity(tmp_path, monkeypatch, name):
    original = Path(provenance.__file__).parent
    module = tmp_path / 'app' / 'imaginery'
    module.mkdir(parents=True)
    shutil.copyfile(provenance.__file__, module / 'provenance.py')
    shutil.copytree(original / 'native/exr_threadpool', module / 'native/exr_threadpool')
    monkeypatch.setattr(provenance, '__file__', str(module / 'provenance.py'))
    first = provenance.implementation_hash()
    path = module / 'native/exr_threadpool' / name
    path.write_bytes(path.read_bytes() + b'\n')
    assert provenance.implementation_hash() != first


@pytest.mark.parametrize('name', ['BUILD.json', 'imaginery_exr_threadpool.cpp',
                                 'imaginery_exr_threadpool.so'])
def test_installed_provider_rejects_changed_retained_build(tmp_path, monkeypatch, name):
    import mitsuba as mi
    import drjit as dr
    original = Path(native_exr.__file__).parent
    module = tmp_path / 'app' / 'imaginery'
    module.mkdir(parents=True)
    shutil.copytree(original / 'native/exr_threadpool', module / 'native/exr_threadpool')
    monkeypatch.setattr(native_exr, '__file__', str(module / 'native_exr.py'))
    root = module / 'native/exr_threadpool'
    receipt = json.loads((root / 'BUILD.json').read_text())
    installed = {'installed': True, 'build_sha256': hashlib.sha256((root / 'BUILD.json').read_bytes()).hexdigest(),
                 'binary_sha256': receipt['binary']['sha256']}
    monkeypatch.setattr(native_exr, '_INSTALLED', installed)
    assert native_exr.ensure_exr_threadpool(mi, dr)['installed']
    path = root / name
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(RuntimeError, match='Native EXR (dispatch build input differs|build changed)'):
        native_exr.ensure_exr_threadpool(mi, dr)

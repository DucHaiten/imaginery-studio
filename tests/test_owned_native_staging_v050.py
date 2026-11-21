"""A native build receipt cannot substitute for its retained executable bytes."""
import importlib.util
import json
import os
from pathlib import Path
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('verify_owned_native_under_test', ROOT / 'tools/verify_owned_native.py')
NATIVE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NATIVE)


@pytest.fixture
def retained_native(tmp_path):
    directory = tmp_path / 'app/imaginery'
    directory.mkdir(parents=True)
    name = '_r2_filter_windows.dll' if os.name == 'nt' else '_r2_filter_linux.so'
    for filename in ('r2_filter_native.cpp', name, Path(name).with_suffix('.json').name):
        source = ROOT / 'app/imaginery' / filename
        assert source.is_file(), 'Build the actual owned native filter before package qualification'
        shutil.copy2(source, directory / filename)
    return tmp_path, directory / name


def test_loaded_native_stage_identifies_actual_compiled_source(retained_native):
    root, _ = retained_native
    result = NATIVE.verify_owned_native(root)
    assert result['status'] == 'verified'
    assert result['components'][0]['loaded_abi'] == 1
    assert result['components'][0]['embedded_source_verified'] is True


@pytest.mark.parametrize('damage', ['missing_binary', 'missing_receipt', 'changed_source', 'changed_binary', 'wrong_abi'])
def test_native_stage_rejects_missing_or_inconsistent_owned_build(retained_native, damage):
    root, binary = retained_native
    receipt = binary.with_suffix('.json')
    if damage == 'missing_binary':
        binary.unlink()
    elif damage == 'missing_receipt':
        receipt.unlink()
    elif damage == 'changed_source':
        (binary.parent / 'r2_filter_native.cpp').write_text('// source changed after compilation\n')
    elif damage == 'changed_binary':
        binary.write_bytes(binary.read_bytes() + b'changed native bytes')
    else:
        data = json.loads(receipt.read_text())
        data['abi'] = 99
        receipt.write_text(json.dumps(data))
    with pytest.raises(RuntimeError, match='Owned R2 native'):
        NATIVE.verify_owned_native(root)

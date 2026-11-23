"""The model fetcher's relative root must share its resolved payload basis."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'tools/fetch_models_v050.py'
SPEC = importlib.util.spec_from_file_location('fetch_models_root_regression', SCRIPT)
FETCHER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FETCHER)


def file_entry(name, data):
    return {'file': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def test_relative_voice_root_matches_absolute_results_and_cli_without_writes(tmp_path, monkeypatch):
    root = tmp_path / 'runtime/models/voice'
    root.mkdir(parents=True)
    payloads = {'voice.onnx': b'\x00retained-model\xff', 'voice.onnx.json': b'{"sample_rate":22050}\n',
                'MODEL_CARD': b'Retained voice attribution\n', 'README.md': b'Pinned voice metadata\n'}
    entries = []
    for name, data in payloads.items():
        (root / name).write_bytes(data)
        entries.append(file_entry(name, data))
    (root / 'provenance.json').write_text(json.dumps({'files': entries}))
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    monkeypatch.chdir(tmp_path)
    relative = Path('runtime/models/voice')
    result = FETCHER.fetch(relative, verify_only=True)
    assert result == FETCHER.fetch(root, verify_only=True)
    assert result == {'status': 'verified', 'files': [
        {'path': row['file'], 'sha256': row['sha256'], 'bytes': row['bytes']} for row in entries],
        'bytes': sum(len(data) for data in payloads.values())}
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    cli = subprocess.run([sys.executable, str(SCRIPT), '--root', str(relative), '--verify'],
                         cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    assert json.loads(cli.stdout) == {'status': 'verified', 'files': 4, 'bytes': result['bytes']}
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before


@pytest.mark.parametrize('escape', ['parent', 'symlink'])
def test_normalized_relative_root_still_rejects_payload_escape(tmp_path, monkeypatch, escape):
    root = tmp_path / 'runtime/models/voice'
    root.mkdir(parents=True)
    outside = root.parent / 'outside.bin'
    payload = b'existing data outside the selected voice'
    outside.write_bytes(payload)
    if escape == 'parent':
        name = '../outside.bin'
    else:
        name = 'linked.bin'
        (root / name).symlink_to(outside)
    manifest = root / 'provenance.json'
    manifest.write_text(json.dumps({'files': [file_entry(name, payload)]}))
    before = manifest.read_bytes()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match='Model path escapes runtime/models'):
        FETCHER.fetch(Path('runtime/models/voice'), verify_only=True)
    assert outside.read_bytes() == payload
    assert manifest.read_bytes() == before
    assert not list(root.glob('*.download'))

"""Consume relocated speech hashes and samples after the old root is gone."""
import copy
import json
from pathlib import Path
import shutil
import zipfile

import numpy as np
import pytest
import soundfile as sf

from imaginery.media_tools import align
from imaginery.portability import bundle_project, verify_bundle
from imaginery.provenance import file_sha256, freeze_source, verify_retained
from imaginery.store import ProjectStore, atomic_json


def speech_project(root):
    store = ProjectStore.create(root)
    wave = root/'speech.wav'
    sf.write(wave, np.sin(np.arange(1200)*.02)*.1, 24000, subtype='PCM_16')
    record = {'kind': 'speech', 'path': str(wave), 'sha256': file_sha256(wave),
              'sample_rate': 24000, 'sample_count': 1200, 'duration_seconds': .05,
              'phonemes': [{'phoneme': 'a', 'start_sample': 0, 'end_sample': 1200}]}
    manifest = root/'speech.json'
    atomic_json(manifest, record)
    record.update(alignment_path=str(manifest), alignment_sha256=file_sha256(manifest), immutable=True)
    store.source['media_assets'] = {'speech-one': record}
    store.save()
    return store


def consume(source, root):
    record = source['media_assets']['speech-one']
    wave = root/record['path']; manifest = root/record['alignment_path']
    assert file_sha256(wave) == record['sha256']
    assert file_sha256(manifest) == record['alignment_sha256']
    document = json.loads(manifest.read_text())
    assert file_sha256(root/document['path']) == document['sha256'] == record['sha256']
    assert document['phonemes'] == record['phonemes']
    store = ProjectStore.open(root)
    output = align(store, {'path': str(wave), 'alignment': str(manifest)})
    assert output['sample_rate'] == 24000
    assert output['sample_count'] == 1200
    assert output['phonemes'] == record['phonemes']
    return record


def test_repeated_capture_keeps_alias_and_nested_wave_identity(tmp_path):
    store = speech_project(tmp_path/'original')
    original = store.snapshot()
    original_bytes = Path(original['media_assets']['speech-one']['alignment_path']).read_bytes()
    prior_hash = original['media_assets']['speech-one']['alignment_sha256']
    source, root = original, store.project_dir
    for index in range(2):
        destination = tmp_path/('capture-'+str(index)); destination.mkdir()
        result = freeze_source(source, root, destination/'input')
        atomic_json(destination/'project.json', result['source'])
        verify_retained(result['manifest_path'])
        record = consume(result['source'], destination)
        assert record['alignment_sha256'] != prior_hash
        prior_hash = record['alignment_sha256']; source, root = result['source'], destination
    assert store.snapshot() == original
    assert Path(original['media_assets']['speech-one']['alignment_path']).read_bytes() == original_bytes


def test_portable_archive_consumes_after_original_directory_is_removed(tmp_path):
    store = speech_project(tmp_path/'original')
    archive = tmp_path/'project.zip'
    bundle_project(store, archive)
    verify_bundle(archive)
    destination = tmp_path/'reopened'; destination.mkdir()
    with zipfile.ZipFile(archive) as files:
        files.extractall(destination)
    shutil.rmtree(store.project_dir)
    source = json.loads((destination/'project.json').read_text())
    record = consume(source, destination)
    assert not Path(record['path']).is_absolute()
    assert not Path(record['alignment_path']).is_absolute()


def test_immutable_alignment_alias_rejects_modified_manifest(tmp_path):
    store = speech_project(tmp_path/'original')
    record = store.source['media_assets']['speech-one']
    path = Path(record['alignment_path'])
    changed = json.loads(path.read_text()); changed['phonemes'][0]['phoneme'] = 'm'
    atomic_json(path, changed)
    with pytest.raises(ValueError, match='hash|bytes|identity'):
        freeze_source(store.snapshot(), store.project_dir, tmp_path/'capture')


def test_mutable_alias_uses_same_declared_hash_policy_as_primary_path(tmp_path):
    store = speech_project(tmp_path/'original')
    source = copy.deepcopy(store.snapshot())
    source['media_assets']['speech-one'].pop('immutable')
    source['media_assets']['speech-one']['alignment_sha256'] = '0'*64
    result = freeze_source(source, store.project_dir, tmp_path/'capture')
    record = result['source']['media_assets']['speech-one']
    assert file_sha256(record['alignment_path']) == record['alignment_sha256']
    assert source['media_assets']['speech-one']['alignment_sha256'] == '0'*64

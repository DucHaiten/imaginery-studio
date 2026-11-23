"""Actual encoded speech outputs retain prior audio and alignment ownership."""
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys
import threading
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from imaginery import media_tools as media
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore


class MockPiper:
    def __init__(self):
        self.loads = []
        self.calls = 0
        self.lock = threading.Lock()
        self.vary_audio = True
        self.vary_alignment = False
        self.on_load = None
        self.on_synthesis = None

    def load(self, model, **options):
        self.loads.append((str(model), Path(str(model) + '.json').read_bytes(), options))
        if self.on_load:
            self.on_load()
        return SimpleNamespace(synthesize=self.synthesize)

    def synthesize(self, text, config, **options):
        with self.lock:
            index = self.calls
            self.calls += 1
        amplitude = .1 + index * .04 if self.vary_audio else .1
        pcm = np.sin(np.arange(1024) * .07) * amplitude
        labels = ['m', 'a', '$'] if not self.vary_alignment or index % 2 == 0 else ['a', 'm', '$']
        if self.on_synthesis:
            self.on_synthesis()
        yield SimpleNamespace(sample_rate=22050, audio_float_array=pcm,
            phoneme_alignments=[SimpleNamespace(phoneme=label, num_samples=count)
                                for label, count in zip(labels, [256, 512, 256])])


@pytest.fixture
def voice(tmp_path, monkeypatch):
    provider = MockPiper()
    piper = ModuleType('piper')
    piper.PiperVoice = SimpleNamespace(load=provider.load)
    config = ModuleType('piper.config')
    config.SynthesisConfig = lambda **values: SimpleNamespace(**values)
    monkeypatch.setitem(sys.modules, 'piper', piper)
    monkeypatch.setitem(sys.modules, 'piper.config', config)
    monkeypatch.setattr('imaginery.runtime_paths.private_onnxruntime', lambda: None)
    media._VOICES.clear()
    model = tmp_path / 'voice.onnx'
    model.write_bytes(b'identified-test-model')
    Path(str(model) + '.json').write_text('{"voice":"one"}')
    project = tmp_path / 'project'
    project.mkdir()
    store = SimpleNamespace(project_dir=project, resolve=lambda value: project / value)
    request = {'text': 'Retain this speech.', 'model': str(model)}
    yield provider, store, request, model
    media._VOICES.clear()


def verify_result(result):
    path = Path(result['path'])
    assert file_sha256(path) == result['sha256'] == path.stem
    data, rate = sf.read(path)
    assert rate == result['sample_rate'] == 22050
    assert len(data) == result['sample_count'] == 1024
    assert np.isfinite(data).all() and np.max(np.abs(data)) > 0
    manifest = Path(result['alignment_path'])
    assert file_sha256(manifest) == result['alignment_sha256'] == manifest.stem
    declared = json.loads(manifest.read_text())
    assert declared['sha256'] == result['sha256']
    assert declared['model_config_sha256'] == result['model_config_sha256']


def test_repeated_equal_requests_retain_original_audio_and_alignment(voice):
    _, store, request, _ = voice
    first = media.speech(store, request)
    aligned_first = media.align(store, {'path': first['path'], 'alignment': first['alignment_path']})
    paths = [first['path'], first['alignment_path'], aligned_first['path']]
    original = {path: Path(path).read_bytes() for path in paths}
    second = media.speech(store, request)
    aligned_second = media.align(store, {'path': second['path'], 'alignment': second['alignment_path']})
    assert first['request_identity'] == second['request_identity']
    assert first['path'] != second['path']
    assert first['alignment_path'] != second['alignment_path']
    assert aligned_first['path'] != aligned_second['path']
    assert all(Path(path).read_bytes() == data for path, data in original.items())
    verify_result(first)
    verify_result(second)


def test_byte_identical_repeat_reuses_exact_immutable_outputs(voice, monkeypatch):
    provider, store, request, _ = voice
    provider.vary_audio = False
    monkeypatch.setattr(media.time, 'perf_counter', lambda: 17.)
    first, second = [media.speech(store, request) for _ in range(2)]
    assert first == second
    assert len(list((store.project_dir / 'media/speech').glob('*.wav'))) == 1
    assert len(list((store.project_dir / 'media/speech').glob('*.json'))) == 1
    aligned = [media.align(store, {'path': value['path'], 'alignment': value['alignment_path']})
               for value in (first, second)]
    assert aligned[0] == aligned[1]
    verify_result(first)


def test_same_pcm_with_different_phonemes_retains_both_manifests(voice, monkeypatch):
    provider, store, request, _ = voice
    provider.vary_audio = False
    provider.vary_alignment = True
    monkeypatch.setattr(media.time, 'perf_counter', lambda: 17.)
    first = media.speech(store, request)
    original = Path(first['alignment_path']).read_bytes()
    second = media.speech(store, request)
    assert first['path'] == second['path']
    assert first['alignment_path'] != second['alignment_path']
    assert first['phonemes'] != second['phonemes']
    assert Path(first['alignment_path']).read_bytes() == original
    assert media.align(store, {'path': first['path'], 'alignment': first['alignment_path']})['visemes'] != media.align(
        store, {'path': second['path'], 'alignment': second['alignment_path']})['visemes']


def test_config_bytes_bind_voice_cache_and_receipt(voice):
    provider, store, request, model = voice
    provider.vary_audio = False
    config = Path(str(model) + '.json')
    original_config = config.read_bytes()
    first = media.speech(store, request)
    original_manifest = Path(first['alignment_path']).read_bytes()
    config.write_text('{"voice":"two"}')
    second = media.speech(store, request)
    assert len(provider.loads) == 2
    assert first['model_sha256'] == second['model_sha256']
    assert first['model_config_sha256'] != second['model_config_sha256'] == file_sha256(config)
    assert first['request_identity'] != second['request_identity']
    assert Path(first['alignment_path']).read_bytes() == original_manifest
    config.write_bytes(original_config)
    third = media.speech(store, request)
    assert len(provider.loads) == 2
    assert third['model_config_sha256'] == first['model_config_sha256']
    assert len(media._VOICES) == 2


@pytest.mark.parametrize('stage', ['load', 'synthesis'])
def test_changing_config_during_generation_does_not_publish_output(voice, stage):
    provider, store, request, model = voice
    change = lambda: Path(str(model) + '.json').write_text('{"changed":true}')
    setattr(provider, 'on_' + stage, change)
    with pytest.raises(RuntimeError, match='model or config changed'):
        media.speech(store, request)
    assert not list(store.project_dir.rglob('*.wav'))
    assert not list(store.project_dir.rglob('*.json'))


@pytest.mark.parametrize('different', [False, True])
def test_concurrent_staging_publishes_complete_immutable_outputs(voice, monkeypatch, different):
    provider, store, request, _ = voice
    provider.vary_audio = different
    monkeypatch.setattr(media.time, 'perf_counter', lambda: 17.)
    barrier = threading.Barrier(4)
    link = media.os.link

    def concurrent_link(source, destination):
        barrier.wait(timeout=10)
        return link(source, destination)

    monkeypatch.setattr(media.os, 'link', concurrent_link)

    def run(_):
        result = media.speech(store, request)
        aligned = media.align(store, {'path': result['path'], 'alignment': result['alignment_path']})
        return result, aligned

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(4)))
    assert len({result['path'] for result, _ in results}) == (4 if different else 1)
    for result, aligned in results:
        verify_result(result)
        assert aligned['audio_sha256'] == result['sha256']
        assert file_sha256(aligned['path']) == aligned['sha256']
    assert not list(store.project_dir.rglob('*.tmp'))


def test_existing_immutable_bytes_are_never_replaced_on_mismatch(voice):
    provider, store, request, _ = voice
    provider.vary_audio = False
    first = media.speech(store, request)
    path = Path(first['path'])
    path.write_bytes(b'externally altered bytes')
    with pytest.raises(RuntimeError, match='Immutable speech output'):
        media.speech(store, request)
    assert path.read_bytes() == b'externally altered bytes'
    assert not list(store.project_dir.rglob('*.tmp'))


def test_public_source_keeps_old_asset_hashes_after_new_synthesis(voice):
    _, store, request, _ = voice
    service = StudioService(ProjectStore.create(store.project_dir))
    try:
        first = service.call('media.speech', request)
        service.call('media.align', {'path': first['path'], 'alignment': first['alignment_path']})
        before = service.store.snapshot()
        retained_media = copy.deepcopy(before['media_assets'])
        retained_assets = copy.deepcopy(before['assets'])
        second = service.call('media.speech', request)
        service.call('media.align', {'path': second['path'], 'alignment': second['alignment_path']})
        after = service.store.snapshot()
        assert first['path'] != second['path']
        for key, record in retained_media.items():
            assert after['media_assets'][key] == record
        for asset in retained_assets:
            assert asset in after['assets']
            path = Path(asset['path'])
            if not path.is_absolute():
                path = store.project_dir / path
            assert file_sha256(path) == asset['sha256']
    finally:
        service.manager.close()

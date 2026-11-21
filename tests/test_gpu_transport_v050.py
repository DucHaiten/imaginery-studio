"""Independent byte/filter/sequential-prefix controls for the owned queue worker."""
import copy
import json
import os
from pathlib import Path
import platform
import struct
import subprocess

import numpy as np
import pytest

from imaginery import gpu_transport as queue

ROOT = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[1]))
NATIVE = platform.system() == 'Windows' and (ROOT / 'runtime/bin/imaginery-gpu-transport.exe').is_file()
native = pytest.mark.skipif(not NATIVE, reason='Actual Windows D3D12 queue worker is unavailable')


def request(count, *, capacity=None, operation='xor_u32', word=47, operand=0x81f0a337):
    rng = np.random.default_rng(8731 + count)
    records = rng.integers(0, 0x100000000, (count, 48), dtype=np.uint32)
    records[:, 0] = np.arange(count, dtype=np.uint32) ^ np.uint32(0xfedcba98)
    records[:, 1] = np.uint32(0xf0123456)
    flags = rng.integers(0, 2, count, dtype=np.uint32)
    if count: flags[-1] = 1
    return {'live_flags': flags, 'records_u32': records, 'capacity': count if capacity is None else capacity,
            'queue_generation': 71, 'expected_queue_generation': 71, 'backend': 'd3d12_warp',
            'next_stage': {'operation': operation, 'word': word, 'operand': operand}}


def independent(requested):
    offsets = []; chosen = []; total = 0
    for index, flag in enumerate(requested['live_flags']):
        offsets.append(total)
        if flag:
            chosen.append(index); total += 1
    values = np.asarray(requested['records_u32'], dtype=np.uint32)[chosen].copy()
    step = requested['next_stage']
    for index in range(len(values)):
        original = int(values[index, step['word']])
        if step['operation'] == 'add_u32': values[index, step['word']] = (original + step['operand']) & 0xffffffff
        elif step['operation'] == 'xor_u32': values[index, step['word']] = original ^ step['operand']
    return offsets, chosen, values


def assert_actual(requested, result):
    offsets, chosen, expected = independent(requested)
    assert result['status'] == 'completed'
    assert result['prefix_offsets'] == offsets
    assert result['source_indices'] == chosen
    assert result['live_count'] == len(chosen) == result['processed_count']
    actual = np.asarray(result['next_records_u32'], dtype=np.uint32).reshape(-1, 48)
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(np.asarray(result['dense_records_u32'], dtype=np.uint32).reshape(-1, 48), requested['records_u32'][chosen])
    receipt = result['receipt']; native = receipt['native']
    assert native['actual_work_counter'] == len(chosen)
    assert native['execute_indirect_calls'] == 1
    assert native['stages'][-1]['indirect'] is True
    assert native['stages'][-1]['groups'] == (len(chosen) + 255) // 256
    assert result['dispatch_arguments'] == [(len(chosen) + 255) // 256, 1, 1]
    assert native['fence_completed'] >= native['fence_submitted'] > 0
    assert native['fence_completed'] != 0xffffffffffffffff
    assert native['readback_after_fence'] is True
    assert native['timestamp_frequency'] > 0
    assert len(result['stage_seconds']) == len(native['stages'])
    assert all(value >= 0 for value in result['stage_seconds'])
    assert native['owned_buffer_count'] == receipt['resource_contract']['owned_buffer_count']
    assert native['default_bytes'] == receipt['resource_contract']['owned_default_buffer_bytes']
    assert receipt['lease_before_spawn']['state'] == 'active'
    assert receipt['lease_after_binding']['owns_process_group'] is True
    assert receipt['lease_after_binding']['worker_identity']
    assert receipt['lease_before_release']['resources']['ram_bytes'] == queue.WORKER_RAM
    assert result['guard_words_verified'] >= 16 * 6
    assert len(native['reflection']) == 5
    assert all(row['frame_bytes'] == 32 for row in native['reflection'])


def test_independent_record_abi_and_full_u64_pair():
    req = request(7); prepared = queue.prepare(req); raw = prepared['payload']
    assert raw[:8] == b'IMQGPU01'
    assert struct.unpack_from('<10I', raw, 8) == (1, 7, 7, 48, 2, 47, 0x81f0a337, 71, 71, 0)
    assert len(raw) == 48 + 7 * (4 + 192)
    for index, flag in enumerate(req['live_flags']):
        assert struct.unpack_from('<I', raw, 48 + 4 * index)[0] == int(flag)
        for word in range(48):
            assert struct.unpack_from('<I', raw, 48 + 7 * 4 + index * 192 + 4 * word)[0] == int(req['records_u32'][index, word])
    assert struct.unpack_from('<Q', raw, 48 + 7 * 4)[0] == 0xf0123456fedcba98


@pytest.mark.parametrize('change,match', [
    ('late_flag', 'flag'), ('late_record', 'word'), ('duplicate_id', 'unique'),
    ('stale', 'stale'), ('id_mutation', 'Stable ID'), ('unknown_body', 'body'), ('short_record', '192 bytes')])
def test_complete_input_rejection(change, match):
    req = request(257)
    if change == 'late_flag': req['live_flags'][-1] = 2
    elif change == 'late_record':
        req['records_u32'] = req['records_u32'].astype(np.uint64); req['records_u32'][-1, -1] = 0x100000000
    elif change == 'duplicate_id': req['records_u32'][-1, :2] = req['records_u32'][0, :2]
    elif change == 'stale': req['expected_queue_generation'] += 1
    elif change == 'id_mutation': req['next_stage']['word'] = 1
    elif change == 'unknown_body': req['next_stage']['operation'] = 'fake_transport'
    elif change == 'short_record': req['records_u32'] = req['records_u32'][:, :47]
    with pytest.raises(ValueError, match=match): queue.prepare(req)


def test_oversized_broadcast_rejected_before_materialization(monkeypatch):
    req = request(1); req['live_flags'] = np.broadcast_to(np.uint32(1), (queue.MAX_COUNT + 1,))
    req['records_u32'] = np.broadcast_to(np.uint32(1), (queue.MAX_COUNT + 1, 48))
    monkeypatch.setattr(queue.np, 'asarray', lambda *a, **k: (_ for _ in ()).throw(AssertionError('Copied before count admission')))
    with pytest.raises(ValueError, match='counts'): queue.prepare(req)


def test_capacity_budget_and_empty_layout():
    req = request(0, operation='copy', operand=0); checked = queue.prepare(req)
    assert checked['levels'] == [0] and len(checked['payload']) == 48
    assert checked['resource_contract']['owned_buffer_count'] > 0
    req['capacity'] = queue.MAX_COUNT + 1
    with pytest.raises(ValueError, match='capacity'): queue.prepare(req)


@native
@pytest.mark.parametrize('count', [0, 1, 7, 256, 257, 1024, 65537])
def test_actual_hierarchical_scan_scatter_and_indirect_wave(count, tmp_path, record_property):
    req = request(count); result = queue.execute(req, ROOT, output_dir=tmp_path / 'native')
    assert_actual(req, result)
    assert result['receipt']['proof_domains'] == ['actualCPU', 'native']
    assert result['receipt']['native']['hardware_gpu'] is False
    record_property('native_receipt', str(tmp_path / 'native/result.json'))
    if count == 65537:
        assert [row['count'] for row in result['hierarchy']] == [65537, 257, 2]
        assert [stage['name'] for stage in result['receipt']['native']['stages']][:3] == ['scan_0', 'scan_1', 'scan_2']


@native
@pytest.mark.parametrize('all_live', [False, True])
def test_actual_partial_group_full_and_empty_work(all_live, tmp_path):
    req = request(513, operation='add_u32', word=2, operand=1)
    req['live_flags'][:] = int(all_live); req['records_u32'][:, 2] = 0xffffffff
    result = queue.execute(req, ROOT, output_dir=tmp_path / 'native'); assert_actual(req, result)
    assert result['processed_count'] == (513 if all_live else 0)
    if all_live: assert all(row[2] == 0 for row in result['next_records_u32'])


@native
def test_actual_overflow_is_incomplete_without_partial_queue(tmp_path):
    req = request(257); total = sum(map(int, req['live_flags'])); req['capacity'] = total - 1
    result = queue.execute(req, ROOT, output_dir=tmp_path / 'overflow')
    assert result['status'] == 'incomplete' and result['live_count'] == total
    assert result['processed_count'] == 0 and result['source_indices'] == []
    assert result['next_records_u32'] is None and result['dense_records_u32'] is None
    assert result['dispatch_arguments'] == [0, 1, 1]
    req['capacity'] = total
    resumed = queue.execute(req, ROOT, output_dir=tmp_path / 'capacity_ready'); assert_actual(req, resumed)
    assert result['prefix_offsets'] == resumed['prefix_offsets']


@native
def test_two_actual_queue_generations_and_new_input(tmp_path):
    first = request(1027, operation='add_u32', word=17, operand=13)
    one = queue.execute(first, ROOT, output_dir=tmp_path / 'first'); assert_actual(first, one)
    second = request(one['live_count'], operation='xor_u32', word=31, operand=0xa1b2c3d4)
    second['records_u32'] = np.asarray(one['next_records_u32'], dtype=np.uint32)
    second['live_flags'] = (second['records_u32'][:, 0] % 3 == 0).astype(np.uint32)
    second['queue_generation'] = second['expected_queue_generation'] = 72
    two = queue.execute(second, ROOT, output_dir=tmp_path / 'second'); assert_actual(second, two)
    assert one['receipt']['input_sha256'] != two['receipt']['input_sha256']


@native
@pytest.mark.parametrize('field', ['late_flag', 'generation', 'id_mutation', 'truncation'])
def test_raw_native_abi_rejects_unsafe_input(field, tmp_path):
    raw = bytearray(queue.prepare(request(257))['payload'])
    if field == 'late_flag': struct.pack_into('<I', raw, 48 + 256 * 4, 2)
    elif field == 'generation': struct.pack_into('<I', raw, 8 + 8 * 4, 999)
    elif field == 'id_mutation': struct.pack_into('<I', raw, 8 + 5 * 4, 0)
    else: raw.pop()
    input_path = tmp_path / 'input.bin'; output = tmp_path / 'output.bin'; input_path.write_bytes(raw)
    result = subprocess.run([str(ROOT / 'runtime/bin/imaginery-gpu-transport.exe'), str(input_path), str(output),
                             str(ROOT / 'app/imaginery/shaders/transport_queue.hlsl'), 'd3d12_warp'], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0 and result.stderr.strip() and not output.exists()


@native
def test_actual_readback_counter_and_guard_corruption_detected(tmp_path):
    req = request(7); queue.execute(req, ROOT, output_dir=tmp_path); checked = queue.prepare(req)
    raw = (tmp_path / 'output.bin').read_bytes(); native = json.loads((tmp_path / 'native.stdout.json').read_text())
    changed = bytearray(raw); struct.pack_into('<I', changed, 32 + 7 * 4, 0)
    with pytest.raises(ValueError, match='logical buffer'): queue._decode(changed, checked, native)
    offset = 32
    for row in checked['layout']:
        if row['name'] == 'control': break
        offset += row['words'] * 4
    changed = bytearray(raw); struct.pack_into('<I', changed, offset + 2 * 4, 0)
    with pytest.raises(ValueError, match='indirect consumption'): queue._decode(changed, checked, native)


@native
def test_physical_adapter_request_never_uses_warp():
    inventory = queue.probe(ROOT)
    if any(row['hardware_gpu'] for row in inventory['adapters']): pytest.skip('No missing-adapter condition on this machine')
    req = request(7); req['backend'] = 'd3d12'
    with pytest.raises(RuntimeError, match='No physical'): queue.execute(req, ROOT)


@native
def test_actual_physical_gpu_positive_when_present(tmp_path, record_property):
    inventory = queue.probe(ROOT)
    if not any(row['hardware_gpu'] for row in inventory['adapters']):
        pytest.skip('Physical GPU domain remains unverified: no physical Direct3D12 adapter')
    req = request(1024); req['backend'] = 'd3d12'
    result = queue.execute(req, ROOT, output_dir=tmp_path / 'physical'); assert_actual(req, result)
    assert result['receipt']['native']['hardware_gpu'] is True
    assert 'gpu' in result['receipt']['proof_domains']
    record_property('physical_gpu_receipt', str(tmp_path / 'physical/result.json'))

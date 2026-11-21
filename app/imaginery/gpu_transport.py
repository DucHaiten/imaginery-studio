"""Owned hierarchical scan, stable compaction and an actual indirect queue wave.

This finite profile operates on opaque 192-byte records. Words 0/1 carry an
unchanged stable ID. It does not implement optical transport, and WARP is
reported as a software native substrate rather than a physical GPU.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import struct
import subprocess
import tempfile
import time

import numpy as np

from .store import atomic_json
from .provenance import file_sha256

SCHEMA = 'imaginery.gpu-queue.v1'
INPUT_MAGIC = b'IMQGPU01'
OUTPUT_MAGIC = b'IMQOUT01'
MAX_COUNT = 262144
RECORD_WORDS = 48
GUARD_WORDS = 16
GUARD_RECORDS = 2
SENTINEL = 0xD15EA5ED
WORKER_RAM = 1024000000
DRIVER_ALLOWANCE = 128000000
OPERATION = {'copy': 0, 'add_u32': 1, 'xor_u32': 2}


def _uint(value, name, maximum=0xffffffff):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(name + ' requires an unsigned bounded integer')
    return value


def levels(count):
    result = [count]
    while result[-1] > 256:
        result.append((result[-1] + 255) // 256)
    return result


def layout(count, capacity):
    rows = []
    for index, size in enumerate(levels(count)):
        rows += [{'name': 'prefix_' + str(index), 'logical_words': size, 'words': size + GUARD_WORDS},
                 {'name': 'sums_' + str(index), 'logical_words': max(1, (size + 255) // 256),
                  'words': max(1, (size + 255) // 256) + GUARD_WORDS}]
    rows += [{'name': 'dense', 'logical_words': capacity * RECORD_WORDS,
              'words': (capacity + GUARD_RECORDS) * RECORD_WORDS},
             {'name': 'source_map', 'logical_words': capacity, 'words': capacity + GUARD_WORDS},
             {'name': 'next_state', 'logical_words': capacity * RECORD_WORDS,
              'words': (capacity + GUARD_RECORDS) * RECORD_WORDS},
             {'name': 'visits', 'logical_words': capacity, 'words': capacity + GUARD_WORDS},
             {'name': 'control', 'logical_words': 8, 'words': 8 + GUARD_WORDS},
             {'name': 'arguments', 'logical_words': 3, 'words': 3 + GUARD_WORDS}]
    return rows


def allocation_contract(count, capacity):
    rows = layout(count, capacity)
    align = lambda value: ((max(4, value) + 65535) // 65536) * 65536
    inputs = [max(4, count * 4), max(4, count * RECORD_WORDS * 4)]
    outputs = [row['words'] * 4 for row in rows]
    query_count = 2 * (2 * len(levels(count)) + 2)
    padding = (-sum(outputs)) % 8
    readback = sum(outputs) + padding + 8 * query_count
    default = sum(map(align, inputs + outputs))
    upload = default
    readback_allocation = align(readback)
    known = 48 + count * (RECORD_WORDS + 1) * 4 + default + upload + readback_allocation + 2 * readback
    if known + DRIVER_ALLOWANCE > WORKER_RAM:
        raise ValueError('Queue tables exceed the admitted complete native allocation budget')
    return {'worker_reserved_ram_bytes': WORKER_RAM, 'known_native_allocation_bytes': known,
            'owned_default_buffer_bytes': default, 'owned_upload_buffer_bytes': upload,
            'owned_readback_buffer_bytes': readback_allocation, 'readback_payload_bytes': readback,
            'query_count': query_count, 'timestamp_alignment_padding_bytes': padding,
            'owned_buffer_count': 2 * (len(inputs) + len(outputs)) + 1,
            'driver_and_compiler_allowance_bytes': DRIVER_ALLOWANCE,
            'allocation_policy': 'unique committed buffers; actual adapter allocation info checked before materialization',
            'resident_monitor': 'sampled process RSS; not an OS allocation guarantee'}


def prepare(request):
    flags = request['live_flags']; records = request['records_u32']
    count = len(flags)
    if count > MAX_COUNT or len(records) != count:
        raise ValueError('Complete flag/record counts exceed the finite profile or disagree')
    capacity = _uint(request.get('capacity', count), 'capacity', MAX_COUNT)
    contract = allocation_contract(count, capacity)
    if any(len(row) != RECORD_WORDS for row in records):
        raise ValueError('Each queue record requires exactly 192 bytes')
    generation = _uint(request.get('queue_generation'), 'queue_generation')
    expected = _uint(request.get('expected_queue_generation'), 'expected_queue_generation')
    if generation != expected: raise ValueError('Queue generation is stale')
    step = request.get('next_stage', {'operation': 'copy'})
    operation = step.get('operation')
    if operation not in OPERATION: raise ValueError('No admitted integer continuation body for this operation')
    word = _uint(step.get('word', 2), 'state word', RECORD_WORDS - 1)
    if word < 2: raise ValueError('Stable ID words cannot be mutated by a continuation')
    operand = _uint(step.get('operand', 0), 'state operand')
    if operation == 'copy' and operand: raise ValueError('Copy continuation does not consume an operand')
    backend = request.get('backend', 'd3d12')
    if backend not in {'d3d12', 'd3d12_warp'}:
        raise ValueError('Choose a physical D3D12 or explicit software WARP substrate')
    timeout = request.get('timeout_seconds', 120)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 600:
        raise ValueError('Execution deadline must be finite and no greater than 600 seconds')
    if count:
        f = np.asarray(flags); r = np.asarray(records)
        if f.shape != (count,) or f.dtype.kind not in 'iu' or np.any(f < 0) or np.any(f > 1):
            raise ValueError('Every live flag must be exactly integer zero or one')
        if r.shape != (count, RECORD_WORDS) or r.dtype.kind not in 'iu' or np.any(r < 0) or np.any(r > 0xffffffff):
            raise ValueError('Every packed record word requires its exact unsigned 32-bit value')
        f = f.astype('<u4'); r = r.astype('<u4')
        ids = r[:, 0].astype(np.uint64) | (r[:, 1].astype(np.uint64) << 32)
        if len(np.unique(ids)) != count: raise ValueError('Queue records require unique stable ID pairs')
    else:
        f = np.empty(0, dtype='<u4'); r = np.empty((0, RECORD_WORDS), dtype='<u4')
    header = INPUT_MAGIC + struct.pack('<10I', 1, count, capacity, RECORD_WORDS, OPERATION[operation],
                                       word, operand, generation, expected, 0)
    payload = header + f.tobytes() + r.tobytes()
    return {'payload': payload, 'count': count, 'capacity': capacity, 'flags': f, 'records': r,
            'generation': generation, 'next_stage': {'operation': operation, 'word': word, 'operand': operand},
            'backend': backend, 'timeout_seconds': float(timeout), 'levels': levels(count),
            'layout': layout(count, capacity), 'resource_contract': contract,
            'input_sha256': hashlib.sha256(payload).hexdigest()}


def _worker(root):
    root = Path(root); path = root / 'runtime/bin/imaginery-gpu-transport.exe'
    if platform.system() != 'Windows' or not path.is_file():
        raise RuntimeError('The owned Windows Direct3D12 queue worker is unavailable')
    manifest = path.with_suffix('.json')
    if not manifest.is_file(): raise RuntimeError('The queue worker has no retained build identity')
    identity = json.loads(manifest.read_text())
    expected = {'app/imaginery/gpu_transport_native.cpp', 'app/imaginery/gpu_transport.py',
                'app/imaginery/shaders/transport_queue.hlsl'}
    if set(identity.get('source_files', {})) != expected:
        raise ValueError('The queue worker build identity omits a consumed source')
    if identity.get('executable_sha256') != file_sha256(path):
        raise ValueError('The queue executable differs from its retained build')
    for relative, sha in identity['source_files'].items():
        if file_sha256(root / relative) != sha:
            raise ValueError('The queue worker no longer matches its consumed source bytes')
    return path, identity


def probe(root):
    path, identity = _worker(root)
    from .resource_pool import admitted
    with admitted({'cpu': 1, 'ram_bytes': 256000000}, label='native:gpu.queue.probe'):
        result = subprocess.run([str(path), '--probe'], capture_output=True, text=True, timeout=30, check=True)
    return {**json.loads(result.stdout), 'build_identity': identity}


def _resources(checked, root):
    resources = {'cpu': 1, 'ram_bytes': WORKER_RAM}
    if checked['backend'] == 'd3d12':
        inventory = probe(root)
        choices = [row for row in inventory['adapters'] if row.get('hardware_gpu') is True]
        if not choices: raise RuntimeError('No physical Direct3D12 adapter is available; software substitution is not permitted')
        chosen = choices[0]
        from .resource_pool import ResourcePool
        from .devices import enumerate_devices
        devices = list(enumerate_devices())
        for row in choices:
            vendor = {0x10de: 'NVIDIA', 0x1002: 'AMD', 0x8086: 'Intel'}.get(row['vendor_id'], 'DXGI-' + str(row['vendor_id']))
            amount = row['dedicated_video_bytes'] or row['shared_system_bytes']
            devices.append({'device_type': 'gpu', 'vendor': vendor, 'memory_bytes': amount})
        pool = ResourcePool(); pool.register_gpus(devices)
        vendor = {0x10de: 'NVIDIA', 0x1002: 'AMD', 0x8086: 'Intel'}.get(chosen['vendor_id'], 'DXGI-' + str(chosen['vendor_id']))
        resources.update(vram_bytes=checked['resource_contract']['owned_default_buffer_bytes'], gpu_group='gpu:' + vendor.lower())
        return resources, chosen
    return resources, None


def _decode(raw, checked, native):
    count, capacity = checked['count'], checked['capacity']
    query_count = checked['resource_contract']['query_count']
    if len(raw) < 32 or raw[:8] != OUTPUT_MAGIC or struct.unpack_from('<6I', raw, 8) != (1, count, capacity, len(checked['levels']), query_count, 0):
        raise ValueError('Native queue output ABI differs from the complete request')
    if len(raw) != 32 + checked['resource_contract']['readback_payload_bytes']:
        raise ValueError('Native queue output is truncated or oversized')
    offset = 32; arrays = {}
    for row in checked['layout']:
        values = np.frombuffer(raw, dtype='<u4', count=row['words'], offset=offset)
        offset += row['words'] * 4
        if np.any(values[row['logical_words']:] != SENTINEL):
            raise ValueError('Native queue wrote beyond its logical buffer: ' + row['name'])
        arrays[row['name']] = values[:row['logical_words']]
    control = arrays['control']; total, overflow, processed, errors = map(int, control[:4])
    if total > count or overflow != int(total > capacity) or errors or tuple(map(int, control[4:])) != (checked['generation'], 0 if overflow else (total + 255) // 256, count, capacity):
        raise ValueError('Native queue control counters are inconsistent')
    if processed != (0 if overflow else total) or tuple(map(int, arrays['arguments'])) != (int(control[5]), 1, 1):
        raise ValueError('Actual indirect consumption differs from the GPU-generated dispatch arguments')
    published = 0 if overflow else total
    for name in ('dense', 'next_state'):
        if np.any(arrays[name][published * RECORD_WORDS:] != SENTINEL):
            raise ValueError('Native queue wrote an inactive or overflow tail')
    for name in ('source_map', 'visits'):
        if np.any(arrays[name][published:] != SENTINEL):
            raise ValueError('Native queue touched a skipped work item')
    indices = arrays['source_map'][:published]
    if published and (np.any(indices >= count) or np.any(indices[1:] <= indices[:-1]) or np.any(arrays['visits'][:published] != 1)):
        raise ValueError('Native queue lost its stable source order or executed work marks')
    dense = arrays['dense'][:published * RECORD_WORDS].reshape(published, RECORD_WORDS)
    next_state = arrays['next_state'][:published * RECORD_WORDS].reshape(published, RECORD_WORDS)
    if not np.array_equal(dense, checked['records'][indices]) or not np.array_equal(next_state[:, :2], dense[:, :2]):
        raise ValueError('Native queue altered the immutable input record or stable ID association')
    padding = checked['resource_contract']['timestamp_alignment_padding_bytes']
    if padding:
        if padding != 4 or struct.unpack_from('<I', raw, offset)[0] != SENTINEL:
            raise ValueError('Native timestamp alignment sentinel is invalid')
        offset += padding
    timestamps = struct.unpack_from('<' + str(query_count) + 'Q', raw, offset)
    frequency = native.get('timestamp_frequency')
    if not isinstance(frequency, int) or frequency <= 0 or len(native.get('stages', [])) * 2 != query_count:
        raise ValueError('Native queue timestamp profile is incomplete')
    if any(timestamps[i + 1] < timestamps[i] for i in range(query_count - 1)):
        raise ValueError('Native queue timestamps are out of submission order')
    durations = [(timestamps[i + 1] - timestamps[i]) / frequency for i in range(0, query_count, 2)]
    return {'status': 'incomplete' if overflow else 'completed', 'live_count': total, 'capacity': capacity,
            'prefix_offsets': arrays['prefix_0'].tolist(), 'source_indices': indices.tolist(),
            'next_records_u32': None if overflow else next_state.tolist(), 'dense_records_u32': None if overflow else dense.tolist(),
            'processed_count': processed, 'hierarchy': [{'count': n, 'offsets': arrays['prefix_' + str(i)].tolist(),
                         'block_sums': arrays['sums_' + str(i)].tolist()} for i, n in enumerate(checked['levels'])],
            'dispatch_arguments': arrays['arguments'].tolist(), 'stage_seconds': durations,
            'guard_words_verified': sum(row['words'] - row['logical_words'] for row in checked['layout'])}


def execute(request, root, *, output_dir=None):
    checked = prepare(request); path, build = _worker(root)
    resources, selected = _resources(checked, root)
    shader = Path(root) / 'app/imaginery/shaders/transport_queue.hlsl'; started = time.perf_counter(); peak = 0
    from .process_utils import process_group_options, terminate_process_tree
    from .resource_pool import admitted, resident_bytes
    with tempfile.TemporaryDirectory(prefix='imaginery-queue-') as directory:
        directory = Path(directory); input_path = directory / 'input.bin'; output_path = directory / 'output.bin'
        input_path.write_bytes(checked['payload'])
        with admitted(resources, label='native:gpu.queue', timeout=checked['timeout_seconds']) as lease:
            lease_before_spawn = lease.record()
            process = subprocess.Popen([str(path), str(input_path), str(output_path), str(shader), checked['backend']],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **process_group_options())
            try:
                lease.bind_process(process.pid, owns_process_group=True)
                lease_after_binding = lease.record()
                deadline = time.monotonic() + checked['timeout_seconds']
                while True:
                    resident = resident_bytes(process.pid); peak = max(peak, resident or 0)
                    if resident is not None and resident > WORKER_RAM:
                        raise MemoryError('Native queue worker exceeded its admitted RAM')
                    if time.monotonic() > deadline: raise TimeoutError('Native queue worker exceeded its execution deadline')
                    try: stdout, stderr = process.communicate(timeout=.025); break
                    except subprocess.TimeoutExpired: continue
            except BaseException:
                terminate_process_tree(process); process.communicate(); raise
            finally:
                lease.measured(pid=process.pid, peak_rss_bytes=peak)
                lease_after_worker = lease.record()
        raw = output_path.read_bytes() if output_path.is_file() else b''
        if output_dir is not None:
            output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / 'input.bin').write_bytes(checked['payload'])
            (output_dir / 'output.bin').write_bytes(raw)
            (output_dir / 'native.stdout.json').write_text(stdout, encoding='utf-8')
            (output_dir / 'native.stderr.txt').write_text(stderr, encoding='utf-8')
        if process.returncode or not raw: raise RuntimeError('Native queue failed: ' + stderr[-3000:])
        native = json.loads(stdout)
    hardware = native.get('hardware_gpu') is True; adapter = native.get('adapter', {})
    if hardware and (adapter.get('software_flag') or (adapter.get('vendor_id') == 0x1414 and adapter.get('device_id') == 0x8c)):
        raise ValueError('The adapter identity contradicts a physical GPU claim')
    if checked['backend'] == 'd3d12' and not hardware:
        raise ValueError('A physical GPU request was substituted with software')
    if selected and any(selected[key] != adapter.get(key) for key in ('luid_low', 'luid_high')):
        raise ValueError('The adapter changed after resource admission')
    if native.get('fence_completed') == 0xffffffffffffffff or native.get('fence_completed', 0) < native.get('fence_submitted', 1):
        raise ValueError('Queue output was read before a valid native fence')
    if native.get('owned_buffer_bytes') != sum(checked['resource_contract'][key] for key in ('owned_default_buffer_bytes', 'owned_upload_buffer_bytes', 'owned_readback_buffer_bytes')):
        raise ValueError('Actual native resource allocations differ from the admitted queue plan')
    result = _decode(raw, checked, native)
    result.update(schema=SCHEMA, receipt={'input_sha256': checked['input_sha256'], 'output_sha256': hashlib.sha256(raw).hexdigest(),
        'build_identity': build, 'shader_sha256': file_sha256(shader), 'native': native,
        'proof_domains': ['actualCPU', 'native'] + (['gpu'] if hardware else []),
        'generation': checked['generation'], 'next_stage': checked['next_stage'],
        'resource_contract': checked['resource_contract'], 'shared_admission': resources,
        'lease_before_spawn': lease_before_spawn, 'lease_after_binding': lease_after_binding,
        'lease_before_release': lease_after_worker,
        'worker_binding': 'after Popen; this is ownership tracking, not a before-body execution gate',
        'peak_worker_rss_bytes': peak, 'wall_seconds': time.perf_counter() - started,
        'input_bytes': len(checked['payload']), 'readback_bytes': len(raw),
        'scope': '192-byte queue scan/scatter and one integer continuation wave; no optical transport qualification'})
    if output_dir is not None:
        atomic_json(output_dir / 'result.json', result); result['receipt_path'] = str(output_dir / 'result.json')
    return result

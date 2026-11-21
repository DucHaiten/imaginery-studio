"""Typed integer work-item codec for the owned scan/compaction queue.

The 192-byte native record is deliberately not interpreted as a ray. This
profile owns stable IDs and one uint32 value; all remaining words are zero.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import uuid

from .store import atomic_json

PROFILE = 'u32_work_items_v1'
LAYOUT = {'record_words': 48, 'record_bytes': 192,
          'words_0_1': 'first 64 bits of SHA-256 UTF-8 item id, little-endian words',
          'word_2': 'value_u32', 'words_3_47': 'reserved zero',
          'continuation': 'copy, modular uint32 addition, or bitwise xor on word 2',
          'optical_transport': False}


def _u32(value, name):
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError(name+' must be uint32')
    return value


def encode_work_items(args):
    from .gpu_transport import MAX_COUNT, prepare
    if args.get('profile') != PROFILE:
        raise ValueError('Queue requires the concrete u32_work_items_v1 profile')
    items = args.get('items')
    if not isinstance(items, list) or len(items) > MAX_COUNT:
        raise ValueError('Queue items exceed the finite profile')
    records, flags, identifiers, native_ids = [], [], set(), set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'id', 'value_u32', 'active'}:
            raise ValueError('Every queue item requires exactly id, value_u32 and active')
        identifier = item['id']
        if not isinstance(identifier, str) or not identifier or len(identifier.encode('utf-8')) > 512:
            raise ValueError('Queue item id must be nonempty UTF-8 text of at most 512 bytes')
        if identifier in identifiers or type(item['active']) is not bool:
            raise ValueError('Queue item IDs must be unique and active must be boolean')
        words = struct.unpack('<2I', hashlib.sha256(identifier.encode('utf-8')).digest()[:8])
        if words in native_ids:
            raise ValueError('Distinct queue IDs collide in the finite stable-ID codec')
        identifiers.add(identifier); native_ids.add(words)
        records.append([*words, _u32(item['value_u32'], 'value_u32'), *([0]*45)])
        flags.append(int(item['active']))
    operation = args.get('operation', 'copy')
    if operation not in {'copy', 'add_u32', 'xor_u32'}:
        raise ValueError('Queue operation must be copy, add_u32 or xor_u32')
    operand = _u32(args.get('operand', 0), 'operand')
    request = {'live_flags': flags, 'records_u32': records, 'capacity': args.get('capacity', len(items)),
               'queue_generation': _u32(args.get('queue_generation'), 'queue_generation'),
               'expected_queue_generation': _u32(args.get('expected_queue_generation'), 'expected_queue_generation'),
               'next_stage': {'operation': operation, 'word': 2, 'operand': operand},
               'backend': args.get('backend', 'd3d12'), 'timeout_seconds': args.get('timeout_seconds', 120)}
    checked = prepare(request)
    return request, {'profile': PROFILE, 'layout': LAYOUT, 'count': len(items), 'capacity': checked['capacity'],
                     'input_sha256': checked['input_sha256'], 'resource_contract': checked['resource_contract']}


def decode_work_items(args, request, result):
    """Validate the full continuation against independent host integer semantics."""
    if result.get('status') == 'incomplete':
        if result.get('next_records_u32') is not None or result.get('dense_records_u32') is not None:
            raise ValueError('Incomplete queue must not publish a partial work-item result')
        return None
    if result.get('status') != 'completed':
        raise ValueError('Queue native result has no completed status')
    indices = [index for index, item in enumerate(args['items']) if item['active']]
    if result.get('source_indices') != indices or result.get('processed_count') != len(indices):
        raise ValueError('Queue continuation changed stable order or work-item coverage')
    dense, following = result.get('dense_records_u32'), result.get('next_records_u32')
    if not isinstance(dense, list) or not isinstance(following, list) or len(dense) != len(indices) or len(following) != len(indices):
        raise ValueError('Queue readback does not contain every typed work item')
    decoded = []
    operation = request['next_stage']['operation']; operand = request['next_stage']['operand']
    for row, source_index in enumerate(indices):
        original = request['records_u32'][source_index]
        if dense[row] != original:
            raise ValueError('Queue dense record differs from its source')
        value = original[2]
        if operation == 'add_u32':
            value = (value+operand) & 0xffffffff
        elif operation == 'xor_u32':
            value ^= operand
        expected = list(original); expected[2] = value
        if following[row] != expected:
            raise ValueError('Queue output violates the integer codec or continuation')
        decoded.append({'id': args['items'][source_index]['id'], 'source_index': source_index, 'value_u32': value})
    return decoded


def dispatch_queue(service, args):
    allowed = {'profile', 'items', 'queue_generation', 'expected_queue_generation', 'operation', 'operand',
               'capacity', 'backend', 'timeout_seconds', 'prepare_only'}
    if set(args)-allowed or type(args.get('prepare_only', False)) is not bool:
        raise ValueError('Unknown queue option or invalid prepare_only flag')
    request, contract = encode_work_items(args)
    folder = service.store.project_dir/'history'/'gpu-queue'/uuid.uuid4().hex
    atomic_json(folder/'request.json', request)
    atomic_json(folder/'items.json', args['items'])
    result = {'schema': 'imaginery.typed-gpu-queue.v1', 'status': 'prepared',
              'contract': contract, 'items': None, 'execution': 'not_run',
              'paths': {'request': str(folder/'request.json'), 'metadata': str(folder/'queue.json')}}
    if not args.get('prepare_only', False):
        from .gpu_transport import execute
        root = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[2]))
        native = execute(request, root, output_dir=folder/'native')
        if native['receipt']['input_sha256'] != contract['input_sha256']:
            raise ValueError('Typed queue readback belongs to a different request')
        decoded = decode_work_items(args, request, native)
        result.update(status=native['status'], items=decoded, receipt=native['receipt'],
                      live_count=native['live_count'], processed_count=native['processed_count'], execution='native_readback')
        result['paths']['native_result'] = str(folder/'native'/'result.json')
    atomic_json(folder/'queue.json', result)
    return result

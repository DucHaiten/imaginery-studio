#!/usr/bin/env python3
"""Check application-owned native builds before qualifying a frozen package."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_owned_native(root):
    root = Path(root).resolve()
    system, machine = platform.system(), platform.machine().lower()
    if system not in {'Linux', 'Windows'} or machine not in {'x86_64', 'amd64'}:
        raise RuntimeError('Owned native qualification requires a supported Linux/Windows x86_64 package')
    relative = 'app/imaginery/' + ('_r2_filter_windows.dll' if os.name == 'nt' else '_r2_filter_linux.so')
    binary = root / relative
    metadata = binary.with_suffix('.json')
    source = root / 'app/imaginery/r2_filter_native.cpp'
    for path in (source, metadata, binary):
        if not path.is_file() or path.is_symlink():
            raise RuntimeError('Owned R2 native input is missing or not a regular retained file: ' + str(path) +
                               '. Build tools/build_r2_filter.py before freezing validation inputs.')
    receipt = json.loads(metadata.read_text(encoding='utf-8'))
    source_hash, binary_hash = sha(source), sha(binary)
    if (receipt.get('abi') != 1 or receipt.get('source') != 'app/imaginery/r2_filter_native.cpp'
            or receipt.get('library') != relative or receipt.get('source_sha256') != source_hash
            or receipt.get('library_sha256') != binary_hash or receipt.get('bytes') != binary.stat().st_size):
        raise RuntimeError('Owned R2 native build receipt does not match its actual source and binary bytes')
    library = ctypes.CDLL(str(binary))
    library.imaginery_r2_filter_abi.restype = ctypes.c_int
    library.imaginery_r2_filter_source_sha256.restype = ctypes.c_char_p
    if library.imaginery_r2_filter_abi() != 1 or library.imaginery_r2_filter_source_sha256().decode('ascii') != source_hash:
        raise RuntimeError('Owned R2 native loaded ABI/source fingerprint differs from the retained build')
    return {'status': 'verified', 'platform': system, 'machine': machine,
            'components': [{'name': 'R2 CPU filter', 'library': relative,
                'library_sha256': binary_hash, 'source_sha256': source_hash,
                'receipt_sha256': sha(metadata), 'bytes': binary.stat().st_size,
                'loaded_abi': 1, 'embedded_source_verified': True}]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    print(json.dumps(verify_owned_native(parser.parse_args().root), indent=2))

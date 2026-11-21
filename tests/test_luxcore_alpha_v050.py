"""Pinned LuxCore normalization oracle, preserving native float32 coverage.

LuxCore wheels-v2.11.2 is commit b872186d2fe995a762f73708c606847eed55843e.
include/slg/film/framebuffer.h GetWeightedPixel first rounds 1/weight to
float32, then rounds numerator*reciprocal to float32. For an opaque pixel
numerator == weight. With a finite normal reciprocal, the exact product after
the first rounding is in [1-u, 1+u], where u is half the float32 spacing above
one. Final round-to-nearest-even yields exactly {previous_float32(1), 1}:
1+u is the tie midpoint above one, and rounds to one's even significand.

src/slg/film/filmoutput.cpp uses that operation for both GetOutput(ALPHA) and
SaveOutput(ALPHA). A real-number equality test against one is therefore not an
oracle for the API's actual endpoint. The adapter must preserve all native
bits, including the lower endpoint. This test never changes product pixels.
"""
import hashlib
from pathlib import Path
import struct

import numpy as np
import pytest


def exr_channel_types(path):
    """Read the actual EXR chlist; decoder float32 arrays can hide HALF storage.

    OpenEXR's file-layout contract encodes each channel's pixel type as a
    little-endian int: UINT=0, HALF=1, FLOAT=2. Attribute sizes exclude their
    header, and each channel entry ends in the 16-byte sampling/type record.
    """
    def string(stream):
        result = bytearray()
        while True:
            char = stream.read(1)
            if char == b'\0':
                return bytes(result)
            if not char or len(result) >= 4096:
                raise AssertionError('Invalid or truncated EXR header name')
            result.extend(char)

    with Path(path).open('rb') as stream:
        assert stream.read(4) == struct.pack('<I', 20000630), 'Not an OpenEXR file'
        version = struct.unpack('<I', stream.read(4))[0]
        assert version & 255 == 2
        while True:
            name = string(stream)
            assert name, 'EXR has no channel description'
            attribute_type = string(stream)
            size = struct.unpack('<I', stream.read(4))[0]
            assert size <= 1048576, 'Unbounded EXR header attribute'
            value = stream.read(size)
            assert len(value) == size
            if name == b'channels':
                assert attribute_type == b'chlist'
                channels = {}
                offset = 0
                while value[offset]:
                    end = value.index(b'\0', offset)
                    name = value[offset:end].decode('utf-8')
                    offset = end + 1
                    assert len(value) - offset >= 16
                    channels[name] = struct.unpack_from('<i', value, offset)[0]
                    offset += 16
                assert offset + 1 == len(value)
                return channels


def assert_native_alpha_preserved(alpha, native, rgba):
    alpha = np.asarray(alpha)
    native = np.asarray(native)
    assert alpha.dtype == np.float32 and native.dtype == np.float32
    assert native.shape == alpha.shape + (3,)
    # LuxCore intentionally repeats one-channel outputs over three channels.
    # Compare integer views to distinguish every bit, including signed zero.
    for channel in range(3):
        assert np.array_equal(alpha.view(np.uint32), native[:, :, channel].view(np.uint32)), \
            'Adapter alpha bits differ from the independent native output'
    assert np.isfinite(alpha).all()
    full_endpoints = (np.nextafter(np.float32(1), np.float32(0)), np.float32(1))
    assert alpha.min() == 0 and alpha.max() in full_endpoints
    assert np.any(rgba[:, :, 3] == 0) and np.any(rgba[:, :, 3] == 255)
    # A one-ULP normalization endpoint must not be mistaken for an antialiased
    # edge. A real edge survives the declared 8-bit alpha encoding.
    assert np.any((rgba[:, :, 3] > 0) & (rgba[:, :, 3] < 255))


def verify_native_alpha_files(alpha, rgba, native_path, adapter_path):
    import mitsuba as mi

    native_types = exr_channel_types(native_path)
    adapter_types = exr_channel_types(adapter_path)
    assert native_types and set(native_types.values()) == {2}, 'Native witness is not FLOAT32 EXR'
    assert adapter_types and set(adapter_types.values()) == {2}, 'Adapter coverage is not FLOAT32 EXR'
    native = np.asarray(mi.Bitmap(str(native_path)))
    assert_native_alpha_preserved(alpha, native, rgba)
    return {
        'native_api': 'Film.SaveOutput(ALPHA)',
        'native_exr_channel_types': native_types,
        'adapter_exr_channel_types': adapter_types,
        'native_file_sha256': hashlib.sha256(Path(native_path).read_bytes()).hexdigest(),
        'adapter_file_sha256': hashlib.sha256(Path(adapter_path).read_bytes()).hexdigest(),
        'coverage_bits_equal': True,
        'observed_max_float32_bits': hex(int(np.asarray([alpha.max()], dtype=np.float32).view(np.uint32)[0])),
        'accepted_full_coverage_float32_bits': ['0x3f7fffff', '0x3f800000'],
    }


def _control():
    alpha = np.array([[0, .375], [np.nextafter(np.float32(1), np.float32(0)), 1]], dtype=np.float32)
    native = np.repeat(alpha[:, :, None], 3, axis=2)
    rgba = np.zeros(alpha.shape + (4,), dtype=np.uint8)
    rgba[:, :, 3] = np.uint8(np.rint(alpha * 255))
    return alpha, native, rgba


def test_pinned_reciprocal_then_multiply_has_two_full_coverage_encodings():
    # The first integer counterexample is 41, independent of a render or CI.
    weights = np.arange(1, 513, dtype=np.float32)
    normalized = weights * np.divide(np.float32(1), weights)
    expected_bits = {0x3f7fffff, 0x3f800000}
    assert set(map(int, normalized.view(np.uint32))) == expected_bits
    assert normalized[40].view(np.uint32) == 0x3f7fffff
    assert np.float64(41) / np.float64(41) == 1


def test_coverage_oracle_accepts_native_bits_with_actual_encoded_edges():
    assert_native_alpha_preserved(*_control())


@pytest.mark.parametrize('damage', ['snap_endpoint', 'change_edge', 'remove_encoded_edges'])
def test_coverage_oracle_rejects_snapping_and_loss_of_real_partial_coverage(damage):
    alpha, native, rgba = _control()
    if damage == 'snap_endpoint':
        alpha[1, 0] = 1
    elif damage == 'change_edge':
        alpha[0, 1] = np.nextafter(alpha[0, 1], np.float32(1))
    else:
        rgba[0, 1, 3] = 255
    with pytest.raises(AssertionError):
        assert_native_alpha_preserved(alpha, native, rgba)


def test_exr_header_distinguishes_native_float_storage_from_half(tmp_path):
    import mitsuba as mi

    for dtype, code in [(np.float16, 1), (np.float32, 2)]:
        path = tmp_path / (str(code) + '.exr')
        mi.Bitmap(np.zeros((2, 3, 3), dtype=dtype)).write(str(path))
        assert set(exr_channel_types(path).values()) == {code}

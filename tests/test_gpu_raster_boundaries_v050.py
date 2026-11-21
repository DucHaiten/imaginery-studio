"""Real logical input views exercise admission before large materialization."""
import copy
import tracemalloc

import numpy as np
import pytest

from imaginery.gpu_raster import decode_texture, mip_chain, prepare
from test_gpu_raster_v050 import scene, triangle


def rejects_without_large_copy(call, message):
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match=message):
            call()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 1000000, 'Rejected logical inputs expanded before admission'


def test_total_mesh_counts_are_admitted_before_copying_any_large_view():
    request = scene()
    positions = np.broadcast_to(np.zeros((1, 3), dtype=np.float32), (2000000, 3))
    request['meshes'] = [triangle('first'), triangle('second')]
    for mesh in request['meshes']:
        mesh['positions'] = positions
        mesh.pop('uv')
    rejects_without_large_copy(lambda: prepare(request), 'Complete mesh inventory')


@pytest.mark.parametrize('operation', ['mip', 'decode', 'prepare'])
def test_texture_dimension_rejection_precedes_float_conversion(operation):
    pixels = np.broadcast_to(np.zeros((1, 1, 4), dtype=np.float32), (1024, 1025, 4))
    request = scene(); request['textures'] = [{'pixels': pixels}]
    call = {'mip': lambda: mip_chain(pixels),
            'decode': lambda: decode_texture({'pixels': pixels}),
            'prepare': lambda: prepare(request)}[operation]
    rejects_without_large_copy(call, 'bounded nonempty HxWx4')


def test_aggregate_native_ram_is_admitted_before_decoding_valid_size_images():
    request = scene(); request.update(width=1024, height=1024, fragment_capacity=8000000)
    pixels = np.broadcast_to(np.ones((1, 1, 4), dtype=np.float32), (1024, 1024, 4))
    request['textures'] = [{'pixels': pixels} for _ in range(8)]
    rejects_without_large_copy(lambda: prepare(request), 'worker RAM allocation budget')


def test_admitted_payload_owns_numeric_bytes_without_mutating_caller():
    request = scene()
    request['meshes'][0]['positions'] = np.asarray(request['meshes'][0]['positions'])
    request['textures'] = [{'pixels': np.ones((3, 5, 4))}]
    original = copy.deepcopy(request)
    checked = prepare(request)
    np.testing.assert_array_equal(request['meshes'][0]['positions'], original['meshes'][0]['positions'])
    np.testing.assert_array_equal(request['textures'][0]['pixels'], original['textures'][0]['pixels'])
    payload = checked['payload']; vertices = checked['vertices'].copy()
    mip = checked['textures'][0]['levels'][0].copy()
    request['meshes'][0]['positions'][:] = 100
    request['textures'][0]['pixels'][:] = 0
    request['materials'][0]['closure']['rgba'][:] = [0, 0, 0, 0]
    assert checked['payload'] == payload
    np.testing.assert_array_equal(checked['vertices'], vertices)
    np.testing.assert_array_equal(checked['textures'][0]['levels'][0], mip)
    assert checked['resource_contract']['known_native_allocation_bytes'] > len(payload)

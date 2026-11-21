"""Admission boundaries and native ABI probes, never a substitute for GPU proof."""
import copy
import os
from pathlib import Path
import platform
import struct
import subprocess

import numpy as np
import pytest

from imaginery.gpu_deform import INPUT_MAGIC, cpu_oracle, execute, prepare


ROOT = Path(os.environ.get('IMAGINERY_ROOT', Path(__file__).resolve().parents[1]))
WINDOWS = platform.system() == 'Windows'


def triangle_request():
    return {
        'rest_positions': [[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]],
        'faces': [[0, 1, 2]], 'uv': [[0., 0.], [1., 0.], [0., 1.]],
        'bone_rest_world': [np.eye(4).tolist()],
        'bone_pose_world': [np.eye(4).tolist()],
        'influences': {'offsets': [0, 1, 2, 3], 'joints': [0, 0, 0],
                       'weights': [1., 1., 1.]},
        'mesh_generation': 1, 'expected_mesh_generation': 1,
        'palette_generation': 1, 'expected_palette_generation': 1,
        'require_tangents': True, 'backend': 'd3d12_warp',
    }


def test_oversized_logical_numpy_views_reject_before_array_materialization():
    import tracemalloc
    request=triangle_request();count=4000000
    # These are real NumPy views with large logical tables. Their compact
    # backing storage makes it possible to measure whether prepare allocates
    # expanded copies before noticing the established native memory budget.
    request['rest_positions']=np.broadcast_to(np.zeros((1,3),dtype=np.float32),(count,3))
    request['influences']={'offsets':range(count+1),
        'joints':np.broadcast_to(np.zeros(1,dtype=np.uint32),(count,)),
        'weights':np.broadcast_to(np.ones(1,dtype=np.float32),(count,))}
    tracemalloc.start()
    try:
        with pytest.raises(ValueError,match='worker memory budget'):prepare(request)
        _,peak=tracemalloc.get_traced_memory()
    finally:tracemalloc.stop()
    assert peak<1000000,'Oversized tables were expanded before count admission'


@pytest.mark.parametrize('timeout', [float('nan'), float('inf'), 0, -1, 301])
def test_unbounded_or_invalid_deadlines_reject_before_worker_lookup(timeout):
    request=triangle_request();request['timeout_seconds']=timeout
    with pytest.raises(ValueError,match='timeout must be positive, finite'):
        execute(request,ROOT)


@pytest.mark.parametrize('damage', ['collapsed_uv', 'singular_palette'])
def test_float32_domain_is_validated_after_input_quantization(damage, monkeypatch):
    request = triangle_request()
    if damage == 'collapsed_uv':
        # Distinct and nondegenerate in the caller's double precision, but all
        # three vertices have identical coordinates in the actual GPU input.
        request['uv'] = [[100000000., 100000000.],
                         [100000001., 100000000.],
                         [100000000., 100000001.]]
        quantized = np.asarray(request['uv'], dtype=np.float32)
        assert np.array_equal(quantized, np.broadcast_to(quantized[0], (3, 2)))
    else:
        matrix = np.eye(4)
        matrix[:2, :2] = [[1., 1.], [1., 1.00000001]]
        assert np.linalg.det(matrix[:3, :3]) > 0
        assert np.linalg.det(matrix.astype(np.float32)[:3, :3]) == 0
        request['bone_pose_world'] = [matrix.tolist()]

    def forbidden(_):
        raise AssertionError('Invalid packed float32 input reached worker lookup')

    monkeypatch.setattr('imaginery.gpu_deform._worker', forbidden)
    with pytest.raises(ValueError):
        execute(request, ROOT)


def _abi_payload(prepared, arrays, *, adjacency_count=None):
    counts = list(struct.unpack_from('<10I', prepared['payload'], 8))
    if adjacency_count is not None:
        counts[6] = adjacency_count
    return INPUT_MAGIC + struct.pack('<10I', *counts) + b''.join(x.tobytes() for x in arrays)


@pytest.mark.skipif(not WINDOWS, reason='Requires the real Direct3D12 Windows worker')
@pytest.mark.parametrize('damage', ['missing_incident_face', 'non_affine_palette', 'zero_tangent_uv'])
def test_native_binary_admission_rejects_incomplete_geometry_contract(damage, tmp_path):
    request = triangle_request()
    request['rest_positions'].append([0., -1., 1.])
    request['uv'].append([0., -1.])
    request['faces'].append([0, 2, 3])
    request['influences'] = {'offsets': [0, 1, 2, 3, 4], 'joints': [0] * 4, 'weights': [1.] * 4}
    # Use independent valid coordinates for the folded triangle's tangent map.
    request['uv'][3] = [-1., 0.]
    prepared = prepare(request)
    arrays = [x.copy() for x in prepared['arrays']]
    adjacency_count = None
    if damage == 'missing_incident_face':
        # Vertex 0 omits one genuine incident face. Every remaining row is
        # nonempty, ordered, in range and references its own vertex, so mere
        # CSR/belonging checks cannot establish complete normal coverage.
        arrays[8] = np.asarray([0, 1, 2, 4, 5], dtype='<u4')
        arrays[9] = np.asarray([0, 0, 0, 1, 1], dtype='<u4')
        adjacency_count = 5
    elif damage == 'non_affine_palette':
        arrays[3][0, 3, 0] = 1.
    else:
        arrays[7][:] = 0.
    source = tmp_path / 'invalid.bin'
    target = tmp_path / 'must-not-exist.bin'
    source.write_bytes(_abi_payload(prepared, arrays, adjacency_count=adjacency_count))
    result = subprocess.run(
        [str(ROOT / 'runtime/bin/imaginery-gpu-deform.exe'), str(source), str(target),
         str(ROOT / 'app/imaginery/shaders/deform.hlsl'), 'd3d12_warp'],
        capture_output=True, text=True, timeout=30)
    assert result.returncode != 0, result.stdout
    assert not target.exists(), 'Invalid binary input must not publish a native result'


@pytest.mark.skipif(not WINDOWS, reason='Requires real WARP execution; host arithmetic is not native proof')
def test_native_large_complete_influence_set_preserves_oracle_accuracy(tmp_path, record_property):
    request = triangle_request()
    count = 10000
    matrices = [np.eye(4).tolist() for _ in range(count)]
    request['bone_rest_world'] = matrices
    request['bone_pose_world'] = copy.deepcopy(matrices)
    request['influences'] = {
        'offsets': [0, count, 2 * count, 3 * count],
        'joints': list(range(count)) * 3,
        'weights': [1. / count] * (3 * count),
    }
    prepared = prepare(request)
    expected = cpu_oracle(prepared)
    result = execute(request, ROOT, output_dir=tmp_path / 'all-influences')
    assert result['receipt']['all_influences_consumed'] == 3 * count
    assert result['receipt']['native']['hardware_gpu'] is False
    assert result['receipt']['proof_domains'] == ['actualCPU', 'native']
    admission = result['receipt']['resource_admission']
    assert admission['owner_pid'] == os.getpid() and admission['worker_identity']
    assert admission['measured_pid'] != os.getpid() and admission['owns_process_group'] is True
    assert admission['resources']['ram_bytes'] == result['receipt']['resource_contract']['worker_reserved_ram_bytes']
    assert np.allclose(result['positions'], expected, atol=2e-6, rtol=0)
    record_property('physical_gpu_verified', False)
    record_property('native_receipt', result['receipt'])

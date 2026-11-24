"""CPU film batches preserve pixel ownership across native task boundaries."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from imaginery import native_exr
from imaginery.renderer import _native_batch_spp


def batches(total, cap, width):
    result = []
    while sum(result) < total:
        result.append(_native_batch_spp(total - sum(result), cap, width))
    return result


@pytest.mark.parametrize('total,cap,width,expected', [
    (8, 7, 16, [4, 4]),
    (13, 7, 16, [4, 4, 4, 1]),
    (13, 16, 16, [8, 4, 1]),
    (48, 7, 16, [4] * 12),
    (70, 1000000, 16, [16, 16, 16, 16, 4, 2]),
    (7, 16, 1, [1] * 7),
    (48, 16, 16, [16, 16, 16]),
    (13, 7, None, [7, 6]),
])
def test_sample_conservation_and_declared_cpu_or_other_backend_partitions(total, cap, width, expected):
    result = batches(total, cap, width)
    assert result == expected and sum(result) == total
    assert all(1 <= n <= cap for n in result)


@pytest.mark.parametrize('width', [1, 2, 4, 8, 16, 32])
def test_each_cpu_pixel_stays_within_any_packet_aligned_native_task(width):
    for total in (1, 3, 13, 48, 65):
        for cap in (1, 3, 7, 16, 31, 1048576):
            for count in batches(total, cap, width):
                assert width % count == 0
                # A task boundary after any whole packet separates pixels.
                # This covers smaller native work items as well as 16384.
                for boundary in (width, 3 * width, 1024 * width):
                    assert (boundary - 1) // count != boundary // count
    # The old seven-sample group demonstrably crossed this retained boundary.
    if width == 16:
        assert 65535 // 7 == 65536 // 7
        assert 65535 // 4 != 65536 // 4


def test_retained_640_by_800_schedule_accounts_for_all_native_samples():
    sizes = [(512, 512), (128, 512), (512, 288), (128, 288)]
    schedule = [batches(48, min(16, 1048576 // (w * h)), 16) for w, h in sizes]
    assert sum(len(x) for x in schedule) == 30
    assert sum(w * h * sum(rows) for (w, h), rows in zip(sizes, schedule)) == 640 * 800 * 48
    seeds = [(173 + index * 104729) & 0xFFFFFFFF for index in range(30)]
    assert len(set(seeds)) == 30
    assert schedule[2] == [4] * 12


def test_native_packet_query_keeps_two_threads_and_does_not_install_exr_provider():
    script = '''
import json
import mitsuba as mi, drjit as dr
from imaginery import native_exr
mi.set_variant('llvm_ad_rgb')
dr.set_thread_count(2)
result = native_exr.llvm_packet_width(mi, dr)
assert result['measured'] and result['width'] >= 1
assert result['width'] & (result['width'] - 1) == 0
assert dr.thread_count() == 2 and native_exr._INSTALLED is None
assert native_exr.ensure_exr_threadpool(mi, dr)['installed'] is False
print(json.dumps(result))
'''
    process = subprocess.run([sys.executable, '-B', '-c', script], env=dict(os.environ),
                             capture_output=True, text=True, timeout=20)
    assert process.returncode == 0, process.stdout + process.stderr
    result = json.loads(process.stdout.strip().splitlines()[-1])
    assert result['thread_count_unchanged'] and result['core_sha256']


def test_missing_query_uses_explicit_one_sample_fallback(tmp_path, monkeypatch):
    import mitsuba as mi
    import drjit as dr
    monkeypatch.setattr(native_exr, '__file__', str(tmp_path / 'native_exr.py'))
    result = native_exr.llvm_packet_width(mi, dr)
    assert result['width'] == 1 and result['fallback'] and not result['measured']
    assert result['reason'] == 'verified_native_query_unavailable'


def test_unknown_runtime_uses_explicit_one_sample_fallback(monkeypatch):
    import mitsuba as mi
    import drjit as dr
    monkeypatch.setattr(dr, '__version__', 'unqualified')
    result = native_exr.llvm_packet_width(mi, dr)
    assert result['width'] == 1 and result['fallback'] and not result['measured']
    assert result['reason'] == 'native_query_runtime_or_platform_unqualified'


def test_matching_query_rejects_changed_core_dependency(tmp_path, monkeypatch):
    import mitsuba as mi
    import drjit as dr
    root = Path(native_exr.__file__).parent
    shutil.copytree(root / 'native/exr_threadpool', tmp_path / 'native/exr_threadpool')
    monkeypatch.setattr(native_exr, '__file__', str(tmp_path / 'native_exr.py'))
    path = tmp_path / 'native/exr_threadpool/BUILD.json'
    receipt = json.loads(path.read_text())
    core = next(row for row in receipt['dependencies'] if row['name'] == 'libdrjit-core.so')
    core['sha256'] = '0' * 64
    path.write_text(json.dumps(receipt))
    with pytest.raises(RuntimeError, match='dependency differs: libdrjit-core.so'):
        native_exr.llvm_packet_width(mi, dr)


def test_matching_query_rejects_changed_native_binary(tmp_path, monkeypatch):
    import mitsuba as mi
    import drjit as dr
    root = Path(native_exr.__file__).parent
    shutil.copytree(root / 'native/exr_threadpool', tmp_path / 'native/exr_threadpool')
    monkeypatch.setattr(native_exr, '__file__', str(tmp_path / 'native_exr.py'))
    binary = tmp_path / 'native/exr_threadpool/imaginery_exr_threadpool.so'
    binary.write_bytes(binary.read_bytes() + b'changed')
    with pytest.raises(RuntimeError, match='build input differs: imaginery_exr_threadpool.so'):
        native_exr.llvm_packet_width(mi, dr)

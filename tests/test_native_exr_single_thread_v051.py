"""Native codec roundtrips and unchanged thread ownership in fresh processes."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = '''
import json, sys
from pathlib import Path
import numpy as np
import mitsuba as mi, drjit as dr
from imaginery.native_exr import ensure_exr_threadpool
mi.set_variant('llvm_ad_rgb')
threads, channels = int(sys.argv[1]), int(sys.argv[2])
dr.set_thread_count(threads)
report = ensure_exr_threadpool(mi, dr)
shape = (47, 65, channels)
values = np.random.default_rng(319).uniform(-.25, 4.5, shape).astype(np.float32)
names = ['channel' + str(i).zfill(2) for i in range(channels)]
if channels in (3, 4):
    image = mi.Bitmap(values)
else:
    image = mi.Bitmap(values, mi.Bitmap.PixelFormat.MultiChannel, channel_names=names)
image.write(sys.argv[3])
decoded = np.asarray(mi.Bitmap(sys.argv[3])).copy()
assert decoded.dtype == values.dtype and decoded.shape == values.shape
assert np.array_equal(values, decoded)
assert dr.thread_count() == threads
print(json.dumps({'passed': True, 'threads': dr.thread_count(), 'channels': channels, 'backend': report}))
'''


@pytest.mark.parametrize('channels', [3, 4, 17])
def test_one_thread_native_piz_roundtrip_matches_two_thread_bytes(tmp_path, channels):
    outputs = []
    for threads in (1, 2):
        output = tmp_path / ('threads-' + str(threads) + '.exr')
        process = subprocess.run([sys.executable, '-B', '-c', SCRIPT,
                                  str(threads), str(channels), str(output)],
                                 env=dict(os.environ), capture_output=True, text=True, timeout=20)
        assert process.returncode == 0, process.stdout + process.stderr
        report = json.loads(process.stdout.strip().splitlines()[-1])
        assert report['passed'] and report['threads'] == threads
        if threads == 1:
            assert report['backend']['installed'] is True
            assert report['backend']['additional_threads_created'] == 0
        else:
            assert report['backend']['installed'] is False
        outputs.append(output.read_bytes())
    assert outputs[0] == outputs[1]

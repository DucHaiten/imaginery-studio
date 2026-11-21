#!/usr/bin/env python3
"""Trace a fresh native depth and speech process with the supported ORT opt-out."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def worker(root, output):
    sys.path[:0] = [str(root / 'app'), str(root / 'runtime/python')]
    if 'onnxruntime' in sys.modules:
        raise RuntimeError('Native ONNX provider was initialized before the privacy gate')
    from imaginery.runtime_paths import configure_runtime, private_onnxruntime
    configure_runtime(root)
    assert os.environ['ORT_DISABLE_TELEMETRY'] == '1'
    ort = private_onnxruntime()
    import numpy as np
    from imaginery.reconstruction_depth import monocular_inverse_depth
    from imaginery.store import ProjectStore
    from imaginery.media_tools import speech
    yy, xx = np.indices((96, 96))
    rgb = np.stack([xx * 255 / 95, yy * 255 / 95, (xx + yy) * 255 / 190], axis=2).astype(np.uint8)
    depth = monocular_inverse_depth(rgb, threads=2, input_size=98)
    assert depth['inverse_depth'].shape == (96, 96)
    assert np.isfinite(depth['inverse_depth']).all() and np.ptp(depth['inverse_depth']) > 0
    voice = speech(ProjectStore.create(output / 'project'), {'text': 'Xin chào. Đây là Imaginery Studio.'})
    assert voice['sample_count'] > 1000 and voice['phonemes']
    report = {'version': ort.__version__, 'build_info': ort.get_build_info(),
              'preinit_opt_out': os.environ['ORT_DISABLE_TELEMETRY'],
              'api_disable_telemetry_events': True,
              'depth_model_identity': depth['model_identity'],
              'depth_output_sha256': hashlib.sha256(depth['inverse_depth'].tobytes()).hexdigest(),
              'speech_model_sha256': voice['model_sha256'], 'speech_samples': voice['sample_count'],
              'speech_sha256': voice['sha256'],
              'privacy_document_sha256': hashlib.sha256((root / 'runtime/python/onnxruntime/Privacy.md').read_bytes()).hexdigest()}
    (output / 'native-inference.json').write_text(json.dumps(report, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    args = parser.parse_args(); root = args.root.resolve(); output = args.output.resolve()
    if args.worker:
        worker(root, output)
        return
    if sys.platform != 'linux' or not shutil.which('strace'):
        raise RuntimeError('This network syscall verification requires Linux strace')
    output.mkdir(parents=True, exist_ok=False)
    trace = output / 'network.strace'
    python = root / 'runtime/cpython/bin/python3.12'
    env = dict(os.environ, IMAGINERY_ROOT=str(root), ORT_DISABLE_TELEMETRY='1',
               HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               LD_LIBRARY_PATH=str(root / 'runtime/lib') + os.pathsep + str(root / 'runtime/cpython/lib'))
    command = [shutil.which('strace'), '-f', '-qq', '-e', 'trace=network', '-o', str(trace),
               str(python), '-I', '-B', str(Path(__file__).resolve()),
               '--root', str(root), '--output', str(output), '--worker']
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
    (output / 'stdout.txt').write_text(result.stdout)
    (output / 'stderr.txt').write_text(result.stderr)
    calls = trace.read_text()
    # Includes native C/C++ network syscalls and all child threads/processes;
    # Python socket monkeypatches would not observe the bundled 1DS uploader.
    internet = [line for line in calls.splitlines() if re.search(r'AF_INET6?\b', line)]
    report = {'status': 'passed' if result.returncode == 0 and not internet else 'failed',
              'exit_code': result.returncode, 'internet_family_syscalls': internet,
              'trace_sha256': hashlib.sha256(trace.read_bytes()).hexdigest(),
              'source': 'bundled ONNX Runtime Privacy.md; supported preinit ORT_DISABLE_TELEMETRY=1',
              'native_inference': json.loads((output / 'native-inference.json').read_text())
                                  if (output / 'native-inference.json').is_file() else None}
    (output / 'VERIFY.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))
    if report['status'] != 'passed':
        raise RuntimeError('Fresh native inference or absence of internet syscalls was not established')


if __name__ == '__main__':
    main()

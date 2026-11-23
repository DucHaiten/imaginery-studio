"""Retain and independently reopen the corrected project through normal routes."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from imaginery.actor_normal_correction import read
from imaginery.portability import verify_bundle
from imaginery.provenance import file_sha256, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    args = parser.parse_args(); output = args.output.resolve()
    expected = json.loads((output / 'implementation.json').read_text())['sha256']
    if implementation_hash() != expected:
        raise ValueError('Keep the frozen implementation for this attempt')
    if args.worker:
        project = output / 'portable-project'
        store = ProjectStore.open(project); source = store.snapshot()
        binding, arrays = read(source['actors']['face-actor'], project)
        service = StudioService(store)
        try:
            result = service.call('export.glb', {'path': str(output / 'portable-corrected.glb'),
                'export_mode': 'animated', 'candidate_only': True})
            atomic_json(output / 'portable-export.json', result)
            from qualify_actor_normal_correction_v051 import load_consumer
            from imaginery.snapshot import prepare_snapshot
            clock = json.loads((output / 'clock.json').read_text())
            times = [0., clock['duration_seconds'] * .38, clock['duration_seconds'] * .735,
                     clock['end_seconds']]
            samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, project, time=t)} for t in times]
            consumer = load_consumer().compare_glb(source, samples, project, result['path'])
            atomic_json(output / 'portable-normal-consumer.json', consumer)
            if not consumer['passed']:
                raise AssertionError('Portable independent GLB consumer failed: ' + str(consumer['failures']))
            result = {'passed': True, 'process_id': __import__('os').getpid(),
                      'implementation_sha256': expected, 'binding_identity': binding['identity'],
                      'correction_payload_sha256': binding['deformation']['sha256'],
                      'sample_count': len(arrays['times']), 'independent_times': times}
            atomic_json(output / 'portable-reopen.json', result)
            print(json.dumps(result), flush=True)
        finally:
            service.manager.close()
        return
    service = StudioService(ProjectStore.open(output / 'project'))
    try:
        result = service.call('project.bundle', {'path': str(output / 'normal-corrected.imaginery.zip'),
                                               'candidate_only': True})
        atomic_json(output / 'project-bundle.json', result)
    finally:
        service.manager.close()
    archive = Path(result['path']); manifest = verify_bundle(archive)
    destination = output / 'portable-project'
    destination.mkdir(exist_ok=False)
    with zipfile.ZipFile(archive) as stream:
        stream.extractall(destination)
    atomic_json(output / 'portable-archive-verification.json', {
        'passed': True, 'archive_sha256': file_sha256(archive), 'bytes': archive.stat().st_size,
        'files': len(manifest['files']), 'manifest_sha256': hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode()).hexdigest()})
    with (output / 'portable-worker.log').open('w') as stream:
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--output', str(output), '--worker'],
            stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
    if process.returncode:
        raise RuntimeError('Portable worker failed; retain portable-worker.log')
    print(json.dumps({'stage': 'portable', 'passed': True, 'files': len(manifest['files'])}), flush=True)


if __name__ == '__main__':
    main()

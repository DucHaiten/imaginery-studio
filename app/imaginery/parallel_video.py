"""Bounded independent raw CPU frames using the ordinary native pipeline.

Each child owns one frame and one resource lease. Slot-local project caches
are never compiled concurrently. Only the coordinator publishes contiguous
frame indices; children cannot write sequence.json or final encoded media.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid


def validate_frame_workers(value, settings, reconstruction, temporal_samples, shutter):
    if type(value) is not int or not 1 <= value <= 4:
        raise ValueError('frame_workers must be an integer between 1 and 4')
    if value == 1:
        return
    if reconstruction != 'off' or temporal_samples != 1 or shutter != 0:
        raise ValueError('Parallel frames require reconstruction=off, temporal_samples=1 and shutter=0')
    if settings.get('backend') != 'mitsuba' or settings.get('device') != 'cpu':
        raise ValueError('Parallel frames currently require explicit backend=mitsuba and device=cpu')
    threads = settings.get('threads', 1)
    if type(threads) is not int or threads < 1:
        raise ValueError('Parallel per-frame threads must be a positive integer')
    ceiling = os.environ.get('IMAGINERY_RENDER_THREADS')
    if ceiling is not None and threads > int(ceiling):
        raise ValueError('Parallel per-frame threads exceed the existing render-thread ceiling')


def _save(path, value):
    from .store import atomic_json
    atomic_json(Path(path), value)


def _child_main(request_path):
    """Acquire before importing or constructing native rendering state."""
    from .jobs import _process_identity
    from .resource_pool import ResourcePool, resource_lineage, resident_bytes
    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    out = Path(request['output_dir'])
    result_path = out / 'worker-result.json'
    parent_pid, parent_identity = request['owner_pid'], request['owner_identity']
    monitor_done = threading.Event()

    def watch_owner():
        while not monitor_done.wait(.1):
            if _process_identity(parent_pid) != parent_identity:
                _save(out / 'orphaned-worker.json', {'status': 'interrupted', 'reason': 'Coordinator owner died'})
                os._exit(87)

    monitor = threading.Thread(target=watch_owner, daemon=True)
    monitor.start()
    lease = None
    try:
        if _process_identity(parent_pid) != parent_identity:
            raise InterruptedError('Coordinator owner changed before frame admission')
        cancel_path = Path(request['cancel_path']) if request.get('cancel_path') else None
        cancelled = lambda: bool(cancel_path and cancel_path.exists())
        with resource_lineage(request['lineage']):
            lease = ResourcePool().acquire(request['resources'],
                label='video-frame-' + str(request['index']), cancel=cancelled,
                timeout=request['resource_timeout_seconds'])
        lease.bind_process(os.getpid(), owns_process_group=True)
        _save(out / 'resource-admission.json', {'lease': lease.record(), 'pid': os.getpid()})
        from .provenance import verify_retained
        from .snapshot import prepare_snapshot
        from .renderer import render_snapshot, release_native_resources
        from .video import _retain_compiled
        verify_retained(request['source_manifest'])
        source = json.loads(Path(request['source_path']).read_text(encoding='utf-8'))
        project = Path(request['project_dir'])
        compiled = prepare_snapshot(source, project, time=request['time'])
        receipt = out / 'compiled-closure.json'
        compiled, unused = _retain_compiled(compiled, project, out / 'retained-compiled', receipt)
        frame = render_snapshot(compiled, project, out, settings=request['settings'], cancel_path=cancel_path)
        verify_retained(receipt)
        verify_retained(request['source_manifest'])
        frame['retained_compiled_manifest'] = str(receipt)
        frame['video_execution'] = {'mode': 'parallel_cpu_raw', 'index': request['index'],
            'time': request['time'], 'worker_pid': os.getpid(), 'resource_admission': str(out / 'resource-admission.json'),
            'requested_threads': request['settings']['threads'], 'reserved_resources': request['resources'],
            'source_manifest': request['source_manifest'], 'auxiliary_thread_limit': 1}
        _save(out / 'frame.json', frame)
        measured = max(resident_bytes(os.getpid()) or 0, frame.get('memory', {}).get('peak_rss_bytes', 0))
        lease.measured(pid=os.getpid(), peak_rss_bytes=measured)
        release_native_resources()
        _save(result_path, {'status': frame['status'], 'metadata': str(out / 'frame.json'),
                            'sampled_or_native_peak_rss_bytes': measured})
    except Exception as exc:
        _save(result_path, {'status': 'failed', 'error': str(exc), 'type': type(exc).__name__})
        raise
    finally:
        monitor_done.set()
        monitor.join(timeout=1)
        if lease is not None:
            lease.release()


def raw_frames(source, project_dir, frames, first, count, start, fps, settings,
               worker_count, cancel_path, execution, *, resource_timeout_seconds=300):
    """Yield completed native frames in order, with bounded outstanding work."""
    from .jobs import _process_identity
    from .process_utils import process_group_options, terminate_process_tree
    from .provenance import freeze_source, verify_retained, file_sha256
    from .resource_pool import ResourcePool, current_lineage, native_request, resident_bytes, process_tree_memory
    from .store import atomic_json
    project_dir, frames = Path(project_dir).resolve(), Path(frames).resolve()
    stopped = lambda: bool(cancel_path and Path(cancel_path).exists())
    if stopped():
        yield first, start + first / fps, None, {'status': 'cancelled'}
        return
    if first >= count:
        return
    pool = ResourcePool()
    capacity = pool.status()['capacity']
    workers = min(worker_count, count - first)
    requested = copy.deepcopy(settings)
    requested.setdefault('threads', 1)
    details = native_request(source, requested, pool=pool, project_dir=project_dir, details=True)
    resources = details['resources']
    if details['selection']['device_type'] != 'cpu' or resources['cpu'] != requested['threads']:
        raise ValueError('Parallel frame request did not admit the exact declared CPU thread count')
    # The coordinator retains source JSON and at most four small child requests.
    # Pending children import no native renderer before their resource admission.
    source_bytes = len(json.dumps(source, ensure_ascii=False).encode('utf-8'))
    coordinator_ram = max(256000000, (resident_bytes(os.getpid()) or 0) + source_bytes * 6) + workers * 64000000
    if resources['cpu'] * workers + 1 > capacity['cpu']:
        raise ValueError('Parallel frame workers and coordinator exceed installed CPU capacity')
    if resources['ram_bytes'] * workers + coordinator_ram > capacity['ram_bytes']:
        raise ValueError('Parallel frame workers and coordinator exceed declared RAM capacity')
    parent = current_lineage()
    scope = parent['owner_scope'] if parent else 'parallel-video:' + str(frames)
    attempt_id = uuid.uuid4().hex[:12]
    if parent is None:
        parent = pool.new_lineage(scope, 'parallel-video-' + attempt_id)
    attempt = {'id': attempt_id, 'requested_workers': worker_count, 'configured_workers': workers,
        'per_worker_resources': resources, 'coordinator_resources': {'cpu': 1, 'ram_bytes': coordinator_ram},
        'maximum_live_children': 0, 'maximum_outstanding_frames': 0,
        'workers': [], 'native_request_estimate': details,
        'memory_scope': 'Reserved estimates; sampled child process-tree RSS with termination on observed overrun. No OS hard memory cap.',
        'status': 'waiting_resources'}
    execution.setdefault('attempts', []).append(attempt)
    coordinator = None
    active, ready = {}, {}
    slot_sources = []
    free_slots = list(range(workers))
    next_launch, next_commit = first, first
    attempt_root = frames / 'parallel-attempts' / attempt_id
    attempt_root.mkdir(parents=True, exist_ok=False)
    try:
        coordinator = pool.acquire({'cpu': 1, 'ram_bytes': coordinator_ram},
            label='parallel-video-coordinator', cancel=stopped, timeout=resource_timeout_seconds,
            lineage_id=parent['lineage_id'], lineage_scope=scope)
        attempt['coordinator_lease'] = coordinator.record()
        attempt['status'] = 'rendering'
        for slot in range(workers):
            root = attempt_root / ('slot_' + str(slot))
            root.mkdir()
            captured = freeze_source(source, project_dir, root / 'input')
            verify_retained(captured['manifest_path'])
            atomic_json(root / 'project.json', captured['source'])
            slot_sources.append({'root': root, 'path': root / 'project.json',
                                 'manifest': captured['manifest_path']})
        while next_commit < count:
            if stopped():
                attempt['status'] = 'cancelled'
                yield next_commit, start + next_commit / fps, None, {'status': 'cancelled'}
                return
            while next_launch < count and len(active) + len(ready) < workers:
                slot = free_slots.pop(0)
                info = slot_sources[slot]
                index = next_launch
                next_launch += 1
                out = attempt_root / ('render_' + str(index).zfill(6))
                out.mkdir()
                native = dict(requested, seed=(int(source.get('seed', 0)) + index * 104729) & 0xffffffff)
                lineage = pool.new_lineage(scope, attempt_id + '-frame-' + str(index), parent_lineage=parent['lineage_id'])
                request = {'index': index, 'time': start + index / fps, 'settings': native,
                    'project_dir': str(info['root']), 'source_path': str(info['path']),
                    'source_manifest': str(info['manifest']), 'output_dir': str(out),
                    'cancel_path': str(Path(cancel_path).resolve()) if cancel_path else None,
                    'resources': resources, 'resource_timeout_seconds': resource_timeout_seconds,
                    'lineage': lineage, 'owner_pid': os.getpid(), 'owner_identity': _process_identity(os.getpid())}
                request_path = out / 'worker-request.json'
                atomic_json(request_path, request)
                env = dict(os.environ)
                env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys([str(Path(__file__).resolve().parents[1])] + [p for p in sys.path if p]))
                env.update(IMAGINERY_RENDER_THREADS=str(resources['cpu']), OMP_NUM_THREADS=str(resources['cpu']),
                           OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
                log = (out / 'worker.log').open('w')
                process = subprocess.Popen([sys.executable, '-X', 'utf8', '-m', 'imaginery.parallel_video',
                    '--request', str(request_path)], stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT, env=env, **process_group_options())
                worker = {'index': index, 'slot': slot, 'pid': process.pid, 'started_at': time.time(),
                    'request_sha256': file_sha256(request_path), 'sampled_peak_rss_bytes': 0,
                    'status': 'running', 'output_dir': str(out)}
                attempt['workers'].append(worker)
                active[index] = {'process': process, 'log': log, 'out': out, 'worker': worker, 'slot': slot}
                attempt['maximum_live_children'] = max(attempt['maximum_live_children'], len(active))
                attempt['maximum_outstanding_frames'] = max(attempt['maximum_outstanding_frames'], len(active) + len(ready))
            for index, item in list(active.items()):
                process, out, worker = item['process'], item['out'], item['worker']
                memory = process_tree_memory(process.pid)['rss_bytes']
                worker['sampled_peak_rss_bytes'] = max(worker['sampled_peak_rss_bytes'], memory)
                if memory > resources['ram_bytes']:
                    worker['status'] = 'memory_budget_exceeded'
                    raise MemoryError('Parallel frame ' + str(index) + ' exceeded its sampled RSS budget')
                code = process.poll()
                if code is None:
                    continue
                process.wait()
                item['log'].close()
                worker.update(finished_at=time.time(), exit_code=code)
                result_path = out / 'worker-result.json'
                result = json.loads(result_path.read_text()) if result_path.is_file() else {}
                if code != 0 or result.get('status') != 'completed':
                    worker['status'] = 'failed'
                    raise RuntimeError('Parallel frame ' + str(index) + ' failed: ' + str(result.get('error', 'child exit ' + str(code))))
                frame = json.loads(Path(result['metadata']).read_text())
                if frame.get('status') != 'completed' or frame.get('video_execution', {}).get('index') != index:
                    raise ValueError('Parallel worker did not return its completed owned frame')
                verify_retained(frame['retained_compiled_manifest'])
                worker['status'] = 'completed'
                ready[index] = (out, frame, item['slot'])
                del active[index]
            while next_commit in ready:
                out, frame, slot = ready.pop(next_commit)
                yield next_commit, start + next_commit / fps, out, frame
                next_commit += 1
                free_slots.append(slot)
                if stopped():
                    break
            if next_commit < count:
                time.sleep(.025)
        attempt['status'] = 'completed'
    except Exception as exc:
        attempt.update(status='cancelled' if stopped() else 'failed', error=str(exc))
        raise
    finally:
        for item in active.values():
            if item['process'].poll() is None:
                terminate_process_tree(item['process'])
            item['process'].wait()
            item['log'].close()
            item['worker'].update(status='retired', finished_at=time.time(), exit_code=item['process'].returncode)
        if coordinator is not None:
            coordinator.release()
        pool.status()  # Reap leases owned by killed frame children.
        atomic_json(attempt_root / 'execution.json', attempt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    _child_main(parser.parse_args().request)

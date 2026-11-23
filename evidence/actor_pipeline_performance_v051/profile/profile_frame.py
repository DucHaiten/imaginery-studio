from __future__ import annotations

import cProfile
import hashlib
import json
from pathlib import Path
import pstats
import time

from imaginery.provenance import freeze_source, implementation_hash, verify_retained
from imaginery.snapshot import prepare_snapshot
from imaginery.store import atomic_json
from imaginery.video import _retain_compiled

OUTPUT = Path('/workspace/scratch/b20a889985af/normal_performance')
SOURCE_ROOT = Path('/workspace/scratch/b20a889985af/normal_correction/attempt_a/project')
SOURCE_PATH = SOURCE_ROOT / 'project.json'
FRAME_TIME = .6

OUTPUT.mkdir(parents=True, exist_ok=True)
source_bytes = SOURCE_PATH.read_bytes()
source = json.loads(source_bytes)
application_before = implementation_hash()
source_sha = hashlib.sha256(source_bytes).hexdigest()
original_read_bytes = Path.read_bytes
phase = None
read_counts = {}


def counted_read_bytes(path):
    started = time.perf_counter()
    result = original_read_bytes(path)
    key = (phase, str(path))
    item = read_counts.setdefault(key, {'calls': 0, 'returned_bytes': 0, 'seconds': 0.})
    item['calls'] += 1
    item['returned_bytes'] += len(result)
    item['seconds'] += time.perf_counter() - started
    return result


Path.read_bytes = counted_read_bytes
phases = []


def run_phase(name, action):
    global phase
    phase = name
    profiler = cProfile.Profile()
    started = time.perf_counter()
    result = profiler.runcall(action)
    elapsed = time.perf_counter() - started
    profiler.dump_stats(OUTPUT / (name + '.pstats'))
    stats = pstats.Stats(profiler)
    rows = []
    for (filename, lineno, function), (primitive, total, self_time, cumulative, callers) in stats.stats.items():
        rows.append({'file': filename, 'line': lineno, 'function': function,
                     'primitive_calls': primitive, 'total_calls': total,
                     'self_seconds': self_time, 'cumulative_seconds': cumulative,
                     'callers': [{'file': key[0], 'line': key[1], 'function': key[2],
                                  'values': list(value) if isinstance(value, tuple) else value}
                                 for key, value in callers.items()]})
    rows.sort(key=lambda row: row['cumulative_seconds'], reverse=True)
    atomic_json(OUTPUT / (name + '-functions.json'), rows)
    row = {'phase': name, 'wall_seconds_with_cprofile': elapsed,
           'total_calls': stats.total_calls, 'primitive_calls': stats.prim_calls,
           'top_cumulative': [{key: val for key, val in item.items() if key != 'callers'}
                              for item in rows[:45]]}
    phases.append(row)
    atomic_json(OUTPUT / 'phases-in-progress.json', phases)
    print(json.dumps({'phase': name, 'wall_seconds': elapsed, 'calls': stats.total_calls}), flush=True)
    return result


try:
    project = OUTPUT / 'fresh_project'
    project.mkdir(exist_ok=False)
    frozen = run_phase('source_capture', lambda: freeze_source(source, SOURCE_ROOT, project / 'input'))
    source = frozen['source']
    atomic_json(project / 'project.json', source)
    compiled = run_phase('prepare_snapshot', lambda: prepare_snapshot(source, project, time=FRAME_TIME))
    compiled, path_map = run_phase('compiled_capture', lambda: _retain_compiled(
        compiled, project, OUTPUT / 'retained-compiled', OUTPUT / 'compiled-closure.json'))
    run_phase('post_frame_verify', lambda: verify_retained(OUTPUT / 'compiled-closure.json'))
    atomic_json(OUTPUT / 'compiled-snapshot.json', compiled)
finally:
    Path.read_bytes = original_read_bytes

reads = [{'phase': key[0], 'path': key[1], **value} for key, value in read_counts.items()]
reads.sort(key=lambda row: row['returned_bytes'], reverse=True)
atomic_json(OUTPUT / 'path-read-bytes.json', reads)
after_source_sha = hashlib.sha256(SOURCE_PATH.read_bytes()).hexdigest()
application_after = implementation_hash()
report = {'schema': 'imaginery.normal-frame-read-only-profile.v1',
          'scope': 'One fresh source capture, actual compiled frame at 0.6 seconds, compiled dependency retention and final verification; no native render repeated.',
          'profiled_application_sha256': application_before,
          'source_project_json_sha256': source_sha,
          'source_project_json_bytes': len(source_bytes),
          'source_project_unchanged': source_sha == after_source_sha,
          'application_unchanged': application_before == application_after,
          'frame_time_seconds': FRAME_TIME,
          'phases': phases,
          'path_read_bytes_scope': 'Only pathlib.Path.read_bytes calls are counted here; streaming file_digest, numpy ZIP and other file reads are separately visible in cProfile.',
          'path_read_bytes_total_calls': sum(row['calls'] for row in reads),
          'path_read_bytes_total_bytes': sum(row['returned_bytes'] for row in reads),
          'native_render_run': False}
atomic_json(OUTPUT / 'profile-summary.json', report)
print(json.dumps({key: value for key, value in report.items() if key != 'phases'}), flush=True)
assert report['source_project_unchanged'] and report['application_unchanged']

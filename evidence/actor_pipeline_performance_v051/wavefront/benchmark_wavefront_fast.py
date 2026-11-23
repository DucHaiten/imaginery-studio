from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import shutil
import time

from imaginery import provenance

ROOT = Path('/workspace/scratch/b20a889985af')
OUTPUT = ROOT / 'normal_performance' / 'wavefront_fast_validation'
PROJECT = ROOT / 'normal_correction' / 'attempt_a' / 'project'
FAST = ROOT / 'imaginery-studio-fast' / 'app' / 'imaginery' / 'provenance.py'
ORIGINAL = ROOT / 'imaginery-studio' / 'app' / 'imaginery' / 'provenance.py'
OUTPUT.mkdir(exist_ok=False)
source_raw = (PROJECT / 'project.json').read_bytes()
source = json.loads(source_raw)
original_raw = ORIGINAL.read_bytes()
fast_raw = FAST.read_bytes()
fast_ast = ast.parse(fast_raw.decode())
node = next(item for item in fast_ast.body if isinstance(item, ast.FunctionDef)
            and item.name == '_wavefront_dependency_tokens')
namespace = dict(provenance.__dict__)
exec(compile(ast.Module(body=[node], type_ignores=[]), str(FAST), 'exec'), namespace)
fast_reader = namespace['_wavefront_dependency_tokens']
original_reader = provenance._wavefront_dependency_tokens
application_before = provenance.implementation_hash()
destination = OUTPUT / 'capture'
phases = []
captured = None


def file_identity(root):
    return {str(path.relative_to(root)): {'bytes': path.stat().st_size,
            'sha256': provenance.file_sha256(path)} for path in sorted(root.rglob('*')) if path.is_file()}


try:
    for name, reader in [('original', original_reader), ('fast', fast_reader)]:
        provenance._wavefront_dependency_tokens = reader
        started = time.perf_counter_ns()
        captured = provenance.freeze_source(source, PROJECT, destination)
        elapsed = (time.perf_counter_ns() - started) / 1_000_000_000
        files = file_identity(destination)
        record = {'mode': name, 'wall_seconds': elapsed,
                  'retained_file_count': len(files),
                  'retained_total_bytes': sum(item['bytes'] for item in files.values()),
                  'files': files, 'source': captured['source'], 'basis': captured['basis']}
        phases.append(record)
        (OUTPUT / (name + '-capture-identity.json')).write_text(json.dumps(record, indent=2) + '\n')
        print(json.dumps({key: value for key, value in record.items()
                          if key not in {'files', 'source', 'basis'}}), flush=True)
        if name == 'original':
            # Own scratch output only. Both timed captures start without existing files,
            # at one identical absolute destination so every rewritten byte can be compared.
            shutil.rmtree(destination)
finally:
    provenance._wavefront_dependency_tokens = original_reader

manifest = json.loads(Path(captured['manifest_path']).read_text())
wavefront = []
lines = 0
plain = 0
for row in manifest['files']:
    path = Path(row['original_path'])
    if path.suffix.lower() not in {'.obj', '.mtl'}:
        continue
    count = 0
    for line in path.read_text(encoding='utf-8').splitlines(keepends=True):
        assert original_reader(line) == fast_reader(line), (str(path), count)
        lines += 1
        count += 1
        plain += line.isascii() and not any(c in line for c in "'\"\\#\v\f\x1c\x1d\x1e\x1f")
    wavefront.append({'path': str(path), 'lines': count, 'sha256': provenance.file_sha256(path)})

checks = {'rewritten_source_exact': phases[0]['source'] == phases[1]['source'],
          'basis_exact': phases[0]['basis'] == phases[1]['basis'],
          'all_retained_bytes_and_file_names_exact': phases[0]['files'] == phases[1]['files'],
          'source_project_json_unchanged': source_raw == (PROJECT / 'project.json').read_bytes(),
          'original_provenance_unchanged': original_raw == ORIGINAL.read_bytes(),
          'fast_provenance_unchanged_during_benchmark': fast_raw == FAST.read_bytes(),
          'original_application_unchanged': application_before == provenance.implementation_hash(),
          'all_actual_wavefront_line_tokens_exact': True}
report = {'schema': 'imaginery.wavefront-tokenizer-fast-capture-measurement.v1',
          'scope': 'One unprofiled original capture followed by one unprofiled fast-tokenizer capture, both fresh at the same scratch path. Only the selected tokenizer is replaced in memory in the second run; original application files are read-only. Timing includes ordinary complete capture checks.',
          'passed': all(checks.values()), 'checks': checks,
          'original_application_sha256': application_before,
          'source_project_json_sha256': hashlib.sha256(source_raw).hexdigest(),
          'original_provenance_sha256': hashlib.sha256(original_raw).hexdigest(),
          'fast_provenance_sha256': hashlib.sha256(fast_raw).hexdigest(),
          'original_wall_seconds': phases[0]['wall_seconds'],
          'fast_wall_seconds': phases[1]['wall_seconds'],
          'observed_capture_time_ratio': phases[0]['wall_seconds'] / phases[1]['wall_seconds'],
          'saved_wall_seconds': phases[0]['wall_seconds'] - phases[1]['wall_seconds'],
          'actual_obj_mtl_files': len(wavefront), 'actual_obj_mtl_lines': lines,
          'plain_ascii_lines': plain, 'fallback_lines': lines - plain,
          'wavefront_files': wavefront,
          'retained_file_count': len(phases[0]['files']),
          'retained_bytes': phases[0]['retained_total_bytes'],
          'timing_limit': 'Single same-process comparison in original-then-fast order; operating-system caches may be warmer on the second run. This measures source capture only, not complete render throughput.'}
(OUTPUT / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({key: value for key, value in report.items() if key != 'wavefront_files'}, indent=2), flush=True)
assert report['passed'], checks

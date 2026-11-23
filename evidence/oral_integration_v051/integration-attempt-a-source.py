from pathlib import Path, PurePosixPath
import hashlib
import json
import os
import shutil
import subprocess
import sys

ROOT = Path('/workspace/scratch/fd1dccedd6db/progress6-publication')
MAIN = Path('/workspace/scratch/4e40bba42bb2/imaginery-studio')
WORK = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
HANDOFF = WORK / 'handoff_6793af9'
EVIDENCE = ROOT / 'root-evidence'
IMPL = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'

def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def safe(root, name):
    p = PurePosixPath(name)
    assert p.as_posix() == name and not p.is_absolute() and '..' not in p.parts
    assert '.git' not in p.parts and '__pycache__' not in p.parts
    assert p.suffix not in {'.key', '.pem', '.pyc', '.pyo'}
    dest = root / name
    assert not dest.is_symlink() and dest.resolve().is_relative_to(root.resolve()), name
    return dest

def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()

def copy_exact(source, dest):
    expected = sha(source)
    if dest.exists():
        assert dest.is_file() and not dest.is_symlink() and sha(dest) == expected, str(dest)
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    assert sha(dest) == expected, str(dest)
    return True

assert sha(HANDOFF / 'handoff.json') == '1233ff083cb597a7fc6233b93a40ea003504ff338be31799d13f08e0cf11300b'
assert sha(HANDOFF / 'selected-files.json') == '2b4e4ee27019ecdf836b456282e3b0f95d8a77d51a9f000211c40168d9466aff'
h = json.loads((HANDOFF / 'handoff.json').read_text())
selection = json.loads((HANDOFF / 'selected-files.json').read_text())
rows = selection['files']
assert h['frozen'] and h['qualification_passed_for_bounded_scope'] and h['application_hash'] == IMPL
assert len(rows) == h['file_count'] == 1887
assert sum(r['bytes'] for r in rows) == h['total_bytes'] == 1742634976
assert len({r['path'] for r in rows}) == len(rows)
assert [r['path'] for r in rows] == json.loads((HANDOFF / 'selected-paths.json').read_text())
assert not (WORK / 'evidence/oral_region_v051/attempt_d/summary.json').exists()
assert not (MAIN / 'evidence/oral_region_v051/attempt_d/summary.json').exists()
for row in rows:
    source = safe(WORK, row['path'])
    assert source.is_file() and source.stat().st_size == row['bytes'] <= 8000000
    assert sha(source) == row['sha256'], row['path']
    dest = safe(MAIN, row['path'])
    if dest.exists():
        assert dest.is_file() and sha(dest) == row['sha256'], ('existing MAIN differs', row['path'])

metadata = ['README.md', 'REPOSITORY_VERSION.json', 'docs/development/MASTER_GOAL.md',
            'docs/development/execution_index.json', 'docs/development/face_target_normal_work_index.json',
            'docs/development/ocular_region_continuation.md']
for name in metadata:
    dest = safe(MAIN, name)
    prior = subprocess.run(['git', 'show', 'HEAD:' + name], cwd=MAIN, capture_output=True)
    if prior.returncode == 0:
        assert dest.read_bytes() == prior.stdout, ('Unreviewed local metadata edit', name)
    elif dest.exists():
        assert dest.read_bytes() == (ROOT / 'metadata-draft' / name).read_bytes()

copied = sum(copy_exact(WORK / r['path'], MAIN / r['path']) for r in rows)
sys.dont_write_bytecode = True
sys.path[:0] = [str(MAIN / 'app'), str(MAIN / 'runtime/python')]
os.environ['IMAGINERY_ROOT'] = str(MAIN)
from imaginery.provenance import implementation_hash
assert implementation_hash() == IMPL

# Preserve the exact handoff plus its explicitly superseded selection records.
for source in sorted(HANDOFF.rglob('*')):
    if not source.is_file():
        continue
    name = source.relative_to(HANDOFF).as_posix()
    assert not source.is_symlink() and source.suffix != '.md', name
    copy_exact(source, safe(EVIDENCE, 'evidence/oral_integration_v051/handoff/' + name))

receipt = {
    'schema': 'imaginery.oral-final-handoff-main-integration.v051', 'passed': True,
    'application_implementation_hash': IMPL,
    'handoff_sha256': sha(HANDOFF / 'handoff.json'),
    'selected_source_manifest_sha256': sha(HANDOFF / 'selected-files.json'),
    'source_manifest': 'evidence/oral_integration_v051/handoff/selected-files.json',
    'selected_files': len(rows), 'selected_bytes': sum(r['bytes'] for r in rows),
    'newly_copied_files': copied, 'already_exact_files': len(rows) - copied,
    'all_source_and_destination_hashes_match': True, 'original_d_summary_absent': True,
    'original_application_and_failures_unchanged': True,
    'retention_roundtrip_sha256': '1d2a918d6894161b17149c0952c6188bfe728d6daef10200dc45281e813f0639',
    'bounded_decision_sha256': '2ec947388fb88def5b271b3d64f6ceed7e29ce7a298b68b39d5a931da4cbbdbb',
    'publication_performed': False,
}
receipt_path = EVIDENCE / 'evidence/oral_integration_v051/material-handoff-integration.json'
assert not receipt_path.exists()
receipt_path.write_bytes(encode(receipt))

root_paths = []
for source in sorted(EVIDENCE.rglob('*')):
    if not source.is_file():
        continue
    name = source.relative_to(EVIDENCE).as_posix()
    assert not source.is_symlink()
    copy_exact(source, safe(MAIN, name))
    root_paths.append(name)
for name in metadata:
    source = ROOT / 'metadata-draft' / name
    dest = safe(MAIN, name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    assert sha(dest) == sha(source)

runtime = ['runtime/models/piper-vi-vais1000/' + n for n in
           ['provenance.json', 'vi_VN-vais1000-medium.onnx.json', 'MODEL_CARD', 'README.md']]
fetcher = ['tools/fetch_models_v050.py', 'tests/test_fetch_models_root_v051.py']
assert sha(MAIN / fetcher[0]) == '95ef57fef5d38ce1c5468e572fb7d5b69c9144eed04136b0cde62cf6ea34bb14'
assert sha(MAIN / fetcher[1]) == '453ec39fd4eddf4a09311bd8a08e63b37e44da387410d9c5e387c8d3071f17e6'
selected = sorted(set(r['path'] for r in rows) | set(root_paths) | set(metadata) | set(runtime) | set(fetcher))
for name in selected:
    f = safe(MAIN, name)
    assert f.is_file() and f.stat().st_size <= 8000000, name
assert implementation_hash() == IMPL
assert not (MAIN / 'evidence/oral_region_v051/attempt_d/summary.json').exists()
assert not (ROOT / 'selected-paths.json').exists()
(ROOT / 'selected-paths.json').write_bytes(encode(selected))
result = {'passed': True, 'application_hash': IMPL, 'material_selected_files': len(rows),
          'root_selected_files': len(root_paths), 'union_selected_files_before_generated_manifest': len(selected),
          'union_selected_bytes_before_generated_manifest': sum((MAIN / n).stat().st_size for n in selected),
          'receipt_sha256': sha(receipt_path), 'original_d_summary_absent': True}
(ROOT / 'integration-result.json').write_bytes(encode(result))
print(json.dumps(result))

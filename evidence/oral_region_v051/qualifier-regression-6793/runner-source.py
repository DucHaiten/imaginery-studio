"""Pin the complete final source set for the bounded qualifier/media/checker gate."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
OUTPUT = ROOT / 'evidence/oral_region_v051/qualifier-regression-6793'
EXPECTED = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
sys.path.insert(0, str(ROOT / 'app')); sys.path.insert(1, str(ROOT / 'runtime/python'))
from imaginery.provenance import implementation_hash


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write(name, value):
    path = OUTPUT / name
    assert not path.exists()
    path.write_text(json.dumps(value, indent=2) + '\n')


assert implementation_hash() == EXPECTED
OUTPUT.mkdir(exist_ok=False)
shutil.copy2(__file__, OUTPUT / 'runner-source.py')
names = sorted(set(json.loads((ROOT / 'qualification-receipts/6793-focused.json').read_text())['inputs_before']) |
    {'tools/consume_oral_ownership_v051.py', 'tests/test_oral_ownership_consumer_v051.py',
     'tools/consume_oral_media_v051.py', 'tests/test_oral_media_consumer_v051.py', 'tests/test_oral_qualification_v051.py'})
before = {name: sha(ROOT / name) for name in names}; write('source-before.json', before)
archive = OUTPUT / 'source-before.zip'
with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
    for name in names:
        packed.write(ROOT / name, name)
with zipfile.ZipFile(archive) as packed:
    archive_verified = sorted(packed.namelist()) == names and all(hashlib.sha256(packed.read(name)).hexdigest() == before[name] for name in names)
assert archive_verified
command = [sys.executable, '-m', 'pytest', 'tests/test_oral_ownership_consumer_v051.py',
    'tests/test_oral_media_consumer_v051.py', 'tests/test_oral_qualification_v051.py', '-q',
    '--junitxml=' + str(OUTPUT / 'junit.xml'), '--basetemp=' + str(OUTPUT / 'pytest-tmp')]
environment = dict(os.environ, PYTHONPATH='app:runtime/python', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
    IMAGINERY_RESOURCE_STATE_DIR=str(OUTPUT / 'resource-state'))
write('command.json', {'command': command, 'cwd': str(ROOT),
    'environment': {key: environment[key] for key in ('PYTHONPATH', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD', 'IMAGINERY_RESOURCE_STATE_DIR')}})
started = time.monotonic()
with (OUTPUT / 'stdout.log').open('w') as stream:
    result = subprocess.run(command, cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT)
elapsed = time.monotonic() - started
after = {name: sha(ROOT / name) for name in names}; write('source-after.json', after)
suites = ET.parse(OUTPUT / 'junit.xml').getroot().findall('testsuite')
counts = {name: sum(int(suite.attrib.get(name, 0)) for suite in suites) for name in ('tests', 'failures', 'errors', 'skipped')}
summary = {'schema': 'imaginery.final-oral-qualifier-regression.v051',
    'passed': result.returncode == 0 and before == after and implementation_hash() == EXPECTED,
    'returncode': result.returncode, 'counts': counts, 'elapsed_seconds': elapsed,
    'implementation_hash': implementation_hash(), 'inputs_unchanged': before == after,
    'input_file_count': len(names), 'source_archive_sha256': sha(archive), 'source_archive_roundtrip_verified': archive_verified,
    'scope': 'Final independent ownership/capture/finalization consumer, actual existing-FFmpeg media positive/negative cases, actual qualifier normal masks and mux, and actual EXR bool serialization. No native specimen rerender.',
    'native_attempt_d_reexecuted': False, 'original_d_qualifier_sha256': '2821bab7d2025d2f6f6de1ef5659bccd919fcf469df20657f6ba2a4644033a96',
    'future_qualifier_sha256': after['tools/qualify_oral_region_v051.py'],
    'unique_test_total_combined_with_historical_receipts': False}
write('summary.json', summary)
print(json.dumps(summary, indent=2))
raise SystemExit(0 if summary['passed'] else 1)

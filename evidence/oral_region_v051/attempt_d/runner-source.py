"""Pause the unchanged native qualifier after observable oral stills for review."""
from pathlib import Path
import datetime
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path('/workspace/scratch/fd1dccedd6db/oral_region_work')
OUTPUT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_d')
EXPECTED = '6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de'
sys.path.insert(0, str(ROOT / 'app'))
from imaginery.provenance import implementation_hash, file_sha256


def retain(name, data):
    path = OUTPUT / name
    if path.exists():
        raise ValueError('Retain existing runner receipt: ' + str(path))
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


assert implementation_hash() == EXPECTED and not OUTPUT.exists()
command = [os.environ['CODEX_PRIMARY_RUNTIME_PYTHON'], 'tools/qualify_oral_region_v051.py',
    '--output', str(OUTPUT), '--expected-implementation', EXPECTED,
    '--predecessor-bundle', '/workspace/scratch/fd1dccedd6db/face_normal_native/attempt_b/candidates/face-normal.imaginery-6fc005895f18.zip',
    '--asset-root', '/workspace/scratch/fd1dccedd6db/oral_asset_sources']
environment = dict(os.environ, PYTHONPATH='app:runtime/python')
previous = json.loads((OUTPUT.parent / 'attempt_c/qualification-code/basis.json').read_text())
inputs = {relative: file_sha256(ROOT / relative) for relative in previous['inputs']}
paused = False
archived = False
reviewed = False
with (OUTPUT.parent / 'attempt_d-run.log').open('w') as log:
    process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log,
        stderr=subprocess.STDOUT, start_new_session=True)
    try:
        while process.poll() is None:
            if OUTPUT.exists() and not archived:
                target = OUTPUT / 'qualification-code'
                for relative, checksum in inputs.items():
                    destination = target / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(ROOT / relative, destination)
                    assert file_sha256(destination) == checksum
                (target / 'basis.json').write_text(json.dumps({'implementation_hash': EXPECTED,
                    'inputs': inputs}, indent=2, sort_keys=True) + '\n')
                shutil.copy2(__file__, OUTPUT / 'runner-source.py')
                retain('runner-command.json', {'command': command,
                    'environment': {'PYTHONPATH': environment['PYTHONPATH']},
                    'implementation_hash': EXPECTED, 'script_sha256': file_sha256(__file__)})
                archived = True
            if not reviewed and not paused and (OUTPUT / 'peak-oblique-oral-measurement.json').exists():
                process.send_signal(signal.SIGSTOP)
                paused = True
                retain('runner-review-pause.json', {'status': 'paused_after_peak_oblique',
                    'reason': 'Root actual review of source-total jaw ownership and readable oral placement before video',
                    'implementation_hash': implementation_hash(), 'pid': process.pid,
                    'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    'release_file': str(OUTPUT / 'runner-review-release.json')})
                print('Native oral stills ready; qualifier paused before video:', OUTPUT, flush=True)
            release = OUTPUT / 'runner-review-release.json'
            if paused and release.exists():
                decision = json.loads(release.read_text())
                if decision.get('action') not in {'continue', 'stop'}:
                    raise ValueError('Review runner requires an explicit continue or stop action')
                retain('runner-review-release-observed.json', {'decision': decision,
                    'release_sha256': file_sha256(release), 'implementation_hash': implementation_hash()})
                assert implementation_hash() == EXPECTED
                process.send_signal(signal.SIGCONT)
                paused = False
                reviewed = True
                if decision['action'] == 'stop':
                    process.send_signal(signal.SIGINT)
                print('Observed review action:', decision['action'], flush=True)
            time.sleep(.2)
        code = process.wait()
        retain('runner-result.json', {'exit_code': code, 'implementation_hash': implementation_hash(),
            'inputs_unchanged': all(file_sha256(ROOT / name) == checksum for name, checksum in inputs.items()),
            'native_video_started': (OUTPUT / 'video-source.json').exists(),
            'visual_acceptance': 'separate actual observer receipt only'})
        print('Native qualifier finished with exit code', code, flush=True)
        raise SystemExit(code)
    except BaseException:
        if process.poll() is None:
            process.send_signal(signal.SIGCONT)
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
        raise

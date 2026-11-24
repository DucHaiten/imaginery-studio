"""Render the original retained critical observation in two fresh processes."""
from pathlib import Path
import hashlib
import json
import os
import resource
import subprocess
import sys
import time

ROOT = Path('/home/agent/imaginery-5e2d/repo')
DISK = Path('/workspace/library-files/imaginery-task-5e2d')
DELIVERY = DISK / 'portrait-delivery-final'
OUT = DISK / 'portrait-critical-pair'
CONTRACT = Path('/home/agent/imaginery-5e2d/portrait/region-contract.json')
HARNESS = Path('/home/agent/imaginery-5e2d/portrait_native_processes_v4.py')
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    path = Path(path).resolve(strict=True)
    return dict(path=str(path), bytes=path.stat().st_size, sha256=sha(path))


def load(path):
    with Path(path).open() as stream:
        return json.load(stream)


def save(path, value):
    with Path(path).open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def main():
    assert sha(CONTRACT) == '21e15d92ca217372e8e872bdfd0d2099788881a5fb1c3f305874c1a25b0dfc57'
    assert sha(HARNESS) == 'a2fe85d8e2187bab1741c802df43e86dc38de202f9b583bc4042c6432ef2f833'
    numeric = load(DELIVERY / 'numeric-summary.json')
    assert numeric['passed'] is True and numeric['application_sha256'] == APP
    assert all(v is True for v in numeric['checks'].values())
    config = load(CONTRACT)
    observation = config['portable_observation']
    assert observation['time_seconds'] == 0.5208333333333334
    config['observations'] = [observation]
    OUT.mkdir(exist_ok=False)
    config_path = OUT / 'critical-contract.json'
    save(config_path, config)
    save(OUT / 'contract-derivation.json', {
        'original_contract': record(CONTRACT), 'derived_contract': record(config_path),
        'derivation': 'Use the original portable_observation as the sole observations member; all other contract values are unchanged.',
        'native_harness': record(HARNESS), 'driver': record(__file__),
        'application_sha256': APP, 'numeric_delivery': record(DELIVERY / 'numeric-summary.json'),
    })
    receipts = {}
    for label, project in [('original', DELIVERY / 'source'), ('portable', DELIVERY / 'reopened/project')]:
        output = OUT / label
        command = [sys.executable, str(HARNESS), 'run', '--project', str(project),
                   '--config', str(config_path), '--output', str(output)]
        started = time.monotonic()
        with (OUT / (label + '.log')).open('x') as log:
            process = subprocess.run(command, cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT)
        invocation = dict(label=label, command=command, returncode=process.returncode,
                          elapsed_seconds=time.monotonic() - started,
                          child_peak_rss_bytes=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024)
        save(OUT / (label + '-driver.json'), invocation)
        print(json.dumps(invocation), flush=True)
        if process.returncode:
            raise RuntimeError(label + ' critical native observation failed')
        receipt_path = output / observation['name'] / 'receipt.json'
        receipt = load(receipt_path)
        assert receipt['passed'] is True and all(v is True for v in receipt['checks'].values())
        assert receipt['application_sha256'] == APP and receipt['observation'] == observation
        receipts[label] = dict(receipt=record(receipt_path), result=receipt)
    original = receipts['original']['result']
    portable = receipts['portable']['result']
    checks = dict(
        both_original_native_receipts_passed=original['passed'] is True and portable['passed'] is True,
        exact_original_critical_observation=original['observation'] == portable['observation'] == observation,
        exact_png_bytes=original['png']['sha256'] == portable['png']['sha256'] and original['png']['bytes'] == portable['png']['bytes'],
        exact_linear_exr_bytes=original['linear_exr']['sha256'] == portable['linear_exr']['sha256'] and original['linear_exr']['bytes'] == portable['linear_exr']['bytes'],
        same_current_application=original['application_sha256'] == portable['application_sha256'] == APP,
        original_contract_unchanged=sha(CONTRACT) == '21e15d92ca217372e8e872bdfd0d2099788881a5fb1c3f305874c1a25b0dfc57',
        native_harness_unchanged=sha(HARNESS) == 'a2fe85d8e2187bab1741c802df43e86dc38de202f9b583bc4042c6432ef2f833',
    )
    result = dict(passed=all(checks.values()), checks=checks, application_sha256=APP,
                  original_contract=record(CONTRACT), derived_contract=record(config_path),
                  numeric_delivery=record(DELIVERY / 'numeric-summary.json'), observations=receipts,
                  actual_visual_review_required_separately=True, visual_acceptance_claimed=False,
                  full_P2_complete=False, product_accepted=False)
    save(OUT / 'comparison.json', result)
    print(json.dumps(dict(critical_pair_passed=result['passed'], checks=checks)), flush=True)
    if not result['passed']:
        raise RuntimeError('Critical original and portable native images differ')


if __name__ == '__main__':
    main()

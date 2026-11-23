"""Run the already reviewed retention steps after the normal producer settles."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys

WORK = Path('/workspace/scratch/b20a889985af')
PREP = WORK / 'progress8-publication-preparation'
ATTEMPT = WORK / 'normal_correction/attempt_a'


def main():
    for name in ('independent-geometric-normal-check.json', 'independent-normal-consumer.json',
                 'posed-source-preservation.json', 'material-consumer.json'):
        assert json.loads((ATTEMPT / name).read_text())['passed'], name
    workflow = json.loads((PREP / 'retention-workflow.json').read_text())
    receipts = []
    for step in workflow['steps']:
        stdout = PREP / ('retention-' + step['id'] + '.stdout.txt')
        stderr = PREP / ('retention-' + step['id'] + '.stderr.txt')
        assert not stdout.exists() and not stderr.exists()
        argv = [sys.executable, *step['argv'][1:]]
        print(json.dumps({'stage': step['id'], 'status': 'running'}), flush=True)
        with stdout.open('x') as out, stderr.open('x') as err:
            process = subprocess.run(argv, cwd=workflow['cwd'], stdout=out, stderr=err)
        receipt = {'id': step['id'], 'argv': argv, 'exit_code': process.returncode,
            'stdout': str(stdout), 'stdout_sha256': hashlib.sha256(stdout.read_bytes()).hexdigest(),
            'stderr': str(stderr), 'stderr_sha256': hashlib.sha256(stderr.read_bytes()).hexdigest()}
        receipts.append(receipt)
        (PREP / 'retention-execution.json').write_text(json.dumps({'steps': receipts,
            'passed': len(receipts) == len(workflow['steps']) and all(row['exit_code'] == 0 for row in receipts)}, indent=2) + '\n')
        if process.returncode:
            raise RuntimeError('Retain failed stage logs: ' + step['id'])
        print(json.dumps({'stage': step['id'], 'status': 'completed'}), flush=True)


if __name__ == '__main__':
    main()

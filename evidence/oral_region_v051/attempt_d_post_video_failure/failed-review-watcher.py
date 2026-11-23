"""Wait for the completed native video receipt, then decode every frame."""
from pathlib import Path
import json, os, subprocess, time
root = Path('/workspace/scratch/fd1dccedd6db/oral_region_native')
parent = root / 'attempt_d'
started = time.monotonic()
while not (parent / 'video-export.json').is_file():
    if time.monotonic() - started > 1200:
        raise TimeoutError('No completed native video receipt was produced')
    time.sleep(5)
receipt = json.loads((parent / 'video-export.json').read_text())
if receipt['status'] not in {'completed', 'candidate'}:
    raise RuntimeError('Video export did not complete: ' + receipt['status'])
clock = json.loads((parent / 'clock.json').read_text())
command = [os.environ['CODEX_PRIMARY_RUNTIME_PYTHON'], str(root / 'create_decoded_video_review.py'),
    '--video', receipt['output_path'], '--output', str(parent / 'decoded-video-review'),
    '--expected-count', str(clock['video_frame_count']), '--fps', str(clock['video_fps'])]
result = subprocess.run(command, text=True, capture_output=True)
print(result.stdout, end='')
print(result.stderr, end='')
raise SystemExit(result.returncode)

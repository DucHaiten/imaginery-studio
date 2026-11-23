"""Complete only the failed post-timing observer; never repeat measured phases."""
import copy
import json
import platform
import sys

from qualify import ATTEMPT, PORTABLE, ROOT, inventory, save, sha
from imaginery.actor_normal_correction import _input_identity
from imaginery.provenance import implementation_hash, verify_retained
from imaginery.store import digest

label = '01-original'
out = ROOT / label
source_path = PORTABLE / 'project.json'
source = json.loads(source_path.read_text())
captured = json.loads((out / 'project/project.json').read_text())
retained = json.loads((out / 'retained-snapshot.json').read_text())
frame = json.loads((out / 'render/frame.json').read_text())
phases = json.loads((out / 'phases.json').read_text())
expected = json.loads((ATTEMPT / 'oblique-closed-native.json').read_text())
before = verify_retained(out / 'project/input/closure.json')
compiled_basis = verify_retained(out / 'compiled-input/closure.json')
app = implementation_hash()
expected_app = json.loads((ATTEMPT / 'implementation.json').read_text())['sha256']
canonical = copy.deepcopy(source)
canonical.pop('selection', None)
observed = inventory(retained, out)
save(out / 'consumer-inventory.json', observed)
binding = captured['actors']['face-actor']['normal_correction']
correction_path = (out / 'project' / binding['deformation']['path']).resolve()
png, exr = out / 'render/frame.png', out / 'render/linear.exr'
checks = {'source_canonical_hash_matches_prephase_capture':digest(canonical) == before['source_hash'],
    'source_input_identity_preserved':_input_identity(source['actors']['face-actor']) == _input_identity(captured['actors']['face-actor']),
    'correction_binding_identity_preserved':binding['identity'] == source['actors']['face-actor']['normal_correction']['identity'],
    'correction_payload_exact':sha(correction_path) == binding['deformation']['sha256'],
    'application_unchanged':app == before['implementation_hash'] == compiled_basis['implementation_hash'] == expected_app,
    'matches_retained_oblique_png':sha(png) == expected['png_sha256'],
    'matches_retained_oblique_exr':sha(exr) == expected['exr_sha256'],
    'camera_exact':frame['camera'] == captured['camera'],
    'two_native_cpu_threads':frame['renderer']['thread_count'] == 2,
    'all_five_phases_completed':len(phases) == 5 and frame['status'] == 'completed'}
report = {'schema':'imaginery.actual-character-combined-speed-trial.v1', 'label':label,
    'implementation_sha256':app, 'retained_progress8_implementation_sha256':expected_app,
    'source_project_sha256':sha(source_path), 'source_input_identity':_input_identity(source['actors']['face-actor']),
    'normal_correction_binding_identity':binding['identity'],
    'normal_correction_payload_sha256':sha(correction_path),
    'time_seconds':expected['time_seconds'], 'camera':captured['camera'], 'settings':expected['settings'],
    'fresh_process_id':None, 'fresh_capture_and_geometry_cache':True,
    'python':sys.version, 'platform':platform.platform(), 'phases':phases,
    'phase_total_seconds':sum(row['wall_seconds'] for row in phases),
    'renderer':frame['renderer'], 'native_timing':frame['timing'],
    'png':{'path':str(png), 'sha256':sha(png), 'bytes':png.stat().st_size},
    'exr':{'path':str(exr), 'sha256':sha(exr), 'bytes':exr.stat().st_size},
    'geometry_count':len(observed['geometry']), 'material_count':len(observed['materials']),
    'material_texture_references':len(observed['textures']), 'checks':checks,
    'observer_recovery':'All measured phases completed in the original fresh process; post-timing inventory used the project-only root instead of the enclosing trial root, then failed to resolve the mesh reader relative path. Errors and the original helper are recorded in observer-failures.json and qualify-inventory-root-failed.py. This observer reads the existing outputs with the correct root, verifies their retained captures, and does not rerun capture, prepare or render.',
    'passed':all(checks.values())}
save(out / 'result.json', report)
print(json.dumps({'passed':report['passed'], 'checks':checks, 'geometry_count':report['geometry_count'],
    'png_sha256':report['png']['sha256'], 'exr_sha256':report['exr']['sha256']}))
assert report['passed']

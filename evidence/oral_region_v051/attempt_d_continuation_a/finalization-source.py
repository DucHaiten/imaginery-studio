"""Read completed follow-on artifacts and serialize the original scalar checks.

The original continuation source and its failed serialization remain retained.
Only NumPy comparison scalars become builtin bool. No render, export, service
operation, geometry update or native artifact rewrite is executed.
"""
import ast
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

OUTPUT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_d_continuation_a')
ORIGINAL = OUTPUT / 'continuation-source.py'


def record(path):
    path = Path(path).resolve()
    with path.open('rb') as stream:
        identity = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': identity}


assert not (OUTPUT / 'summary.json').exists()
assert not (OUTPUT.parent / 'attempt_d/summary.json').exists()
shutil.copy2(__file__, OUTPUT / 'finalization-source.py')
shutil.copy2(OUTPUT.parent / 'attempt_d_continuation_a-run.log', OUTPUT / 'serialization-failure.log')
failure = {'schema': 'imaginery.oral-continuation-serialization-failure.v1',
    'original_continuation_exit_code': 1, 'original_continuation_script': record(ORIGINAL),
    'traceback': record(OUTPUT / 'serialization-failure.log'), 'summary_absent': True,
    'temporary_json_survived': False,
    'failure': 'atomic_json rejected a NumPy bool raw-frame comparison after all portable artifacts completed',
    'native_or_portable_render_failed': False}
(OUTPUT / 'serialization-failure.json').write_text(json.dumps(failure, indent=2) + '\n')
finalization = {'schema': 'imaginery.oral-summary-scalar-finalization.v1',
    'script': record(OUTPUT / 'finalization-source.py'),
    'failed_run': record(OUTPUT / 'serialization-failure.json'),
    'original_continuation_script': record(ORIGINAL), 'original_continuation_exit_code': 1,
    'summary_absent_before': True, 'temporary_json_survived': False,
    'native_artifacts_regenerated': False,
    'transformation': 'Convert the three raw-frame comparison results to builtin bool without changing numeric metrics or thresholds'}
spec = importlib.util.spec_from_file_location('original_oral_follow_on', ORIGINAL)
original = importlib.util.module_from_spec(spec); spec.loader.exec_module(original)
tree = ast.parse(ORIGINAL.read_text()); run = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'run')
start = next(i for i, node in enumerate(run.body) if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == 'portable' for target in node.targets))
body = copy.deepcopy(run.body[start:]); changed = 0
for node in ast.walk(ast.Module(body=body, type_ignores=[])):
    if (isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Subscript)
            and isinstance(node.targets[0].value, ast.Name) and node.targets[0].value.id == 'checks'):
        node.value = ast.Call(func=ast.Name(id='bool', ctx=ast.Load()), args=[node.value], keywords=[])
        changed += 1
assert changed == 1  # The one loop assignment evaluates the three raw-frame pairs.
index = next(i for i, node in enumerate(body) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
             and isinstance(node.value.func, ast.Name) and node.value.func.id == 'write')
body[index:index] = ast.parse("summary['finalization'] = finalization").body
function = ast.FunctionDef(name='finalize_saved_artifacts', args=ast.arguments(posonlyargs=[], args=[],
    kwonlyargs=[], kw_defaults=[], defaults=[]), body=body, decorator_list=[])
module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
environment = original.__dict__
environment.update(finalization=finalization,
    timing=original.read('clock.json'), measurements=original.read('sample-measurements.json'),
    source=original.read('authored-source.json'),
    current=json.loads((OUTPUT / 'copied-authoritative-source.json').read_text()),
    mux=json.loads((OUTPUT / 'speech-review-mux.json').read_text()),
    original_files=json.loads((OUTPUT / 'parent-inventory.json').read_text())['files'],
    parent_inputs=json.loads((OUTPUT / 'contract.json').read_text())['parent_inputs'])
exec(compile(module, str(OUTPUT / 'finalization-source.py'), 'exec'), environment)
summary = environment['finalize_saved_artifacts']()
assert [name for name, passed in summary['checks'].items() if not passed] == ['native_protected_normals']
assert not (OUTPUT.parent / 'attempt_d/summary.json').exists()

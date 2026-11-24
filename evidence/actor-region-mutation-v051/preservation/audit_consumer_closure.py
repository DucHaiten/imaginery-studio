"""Prove exact implementation inventory and isolate admission-only AST deltas."""
import ast
import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASELINE = Path('/home/agent/imaginery-5e2d/repo')
CANDIDATE = Path('/home/agent/imaginery-0aea-fix')
EXPECTED_BASELINE = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
EXPECTED_CANDIDATE = 'ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a'
EXPECTED_CHANGED = {
    'app/imaginery/actors.py': ['dispatch_actor'],
    'app/imaginery/face_performance.py': ['_target'],
    'app/imaginery/service.py': ['StudioService._call', 'StudioService.call'],
    'app/imaginery/store.py': ['ProjectStore._commit'],
}
ADDED = 'app/imaginery/actor_region_admission.py'


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def record(path):
    path = Path(path)
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size}


def dump(value):
    if isinstance(value, list):
        value = ast.Module(body=value, type_ignores=[])
    return ast.dump(value, annotate_fields=True, include_attributes=False)


def definitions(tree, prefix=''):
    result = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result[prefix+node.name] = node
        elif isinstance(node, ast.ClassDef):
            result.update(definitions(node, prefix+node.name+'.'))
    return result


def declaration_shell(tree):
    tree = copy.deepcopy(tree)
    def remove_functions(node):
        node.body = [child for child in node.body if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                remove_functions(child)
    remove_functions(tree)
    return dump(tree)


basis_path = CANDIDATE/'frozen-fix-basis.json'
basis = json.loads(basis_path.read_text())
candidate_identity = []
baseline_identity = []
files = []
for row in basis['implementation_files']:
    path = row['path']
    target = CANDIDATE/path
    actual = sha(target)
    assert actual == row['sha256'] and target.stat().st_size == row['bytes'], path
    candidate_identity.append([row['label'], actual])
    origin = BASELINE/path
    previous = sha(origin) if origin.is_file() else None
    if previous is not None:
        baseline_identity.append([row['label'], previous])
    files.append({'path': path, 'label': row['label'], 'candidate_sha256': actual,
        'baseline_sha256': previous, 'candidate_bytes': row['bytes'],
        'baseline_bytes': origin.stat().st_size if origin.is_file() else None,
        'byte_identical': actual == previous})

checks = {
    'candidate_identity_exact': digest(candidate_identity) == EXPECTED_CANDIDATE,
    'baseline_identity_exact': digest(baseline_identity) == EXPECTED_BASELINE,
    'only_declared_modules_changed': sorted(r['path'] for r in files if r['baseline_sha256'] and not r['byte_identical']) == sorted(EXPECTED_CHANGED),
    'only_declared_module_added': [r['path'] for r in files if r['baseline_sha256'] is None] == [ADDED],
    'baseline_python_modules_not_removed': all((CANDIDATE/'app/imaginery'/p.name).is_file() for p in (BASELINE/'app/imaginery').glob('*.py')),
}
asts = []
for path, expected in EXPECTED_CHANGED.items():
    before = ast.parse((BASELINE/path).read_text())
    after = ast.parse((CANDIDATE/path).read_text())
    old, new = definitions(before), definitions(after)
    rows = [{'function': name, 'baseline_ast_sha256': hashlib.sha256(dump(node).encode()).hexdigest(),
             'candidate_ast_sha256': hashlib.sha256(dump(new[name]).encode()).hexdigest() if name in new else None,
             'ast_identical': name in new and dump(node) == dump(new[name])}
            for name, node in old.items()]
    changed = sorted(r['function'] for r in rows if not r['ast_identical'])
    added = sorted(set(new)-set(old))
    expected_added = ['target_entity_id'] if path.endswith('/face_performance.py') else []
    local_checks = {'only_declared_existing_functions_changed': changed == expected,
        'only_declared_functions_added': added == expected_added,
        'module_imports_constants_and_class_shells_identical': declaration_shell(before) == declaration_shell(after)}
    extra = {}
    if path.endswith('/face_performance.py'):
        previous, current, helper = old['_target'], new['_target'], new['target_entity_id']
        extra = {'target_resolution_extraction_ast_identical': dump(previous.body[1:4]) == dump(helper.body[1:-1]),
            'target_mesh_processing_ast_identical': dump(previous.body[4:]) == dump(current.body[3:]),
            'target_import_ast_identical': dump(previous.body[0]) == dump(current.body[0]),
            'target_resolution_helper_has_no_file_write_calls': not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in {'write_text','write_bytes','open','save','dump','dumpz','savetxt'} for n in ast.walk(helper))}
        local_checks.update(extra)
    asts.append({'path': path, 'existing_function_count': len(old), 'unchanged_function_count': sum(r['ast_identical'] for r in rows),
        'changed_functions': changed, 'added_functions': added, 'checks': local_checks,
        'functions': rows, 'passed': all(local_checks.values())})
checks['all_changed_module_ast_checks'] = all(r['passed'] for r in asts)

# The compiler deliberately binds the complete actors.py module. Its digest
# changes even though prepare_actor_geometry and its evaluation helpers do not.
# Prepared numeric equality is measured separately at every retained clock.
result = {'schema': 'imaginery.admission-only-consumer-code-closure.v1',
    'passed': all(checks.values()), 'checks': checks,
    'baseline_implementation_hash': EXPECTED_BASELINE,
    'candidate_implementation_hash': EXPECTED_CANDIDATE,
    'baseline_implementation_file_count': len(baseline_identity),
    'candidate_implementation_file_count': len(candidate_identity),
    'byte_identical_existing_implementation_files': sum(r['byte_identical'] for r in files),
    'implementation_files': files, 'changed_module_asts': asts,
    'unchanged_consumer_functions_in_changed_modules': {
        'app/imaginery/actors.py': ['prepare_actor_geometry','deform_mesh','forward_kinematics','sample_motion','export_binding','_rest_from_entity'],
        'app/imaginery/store.py': ['evaluate_timeline','digest','validate_source'],
        'app/imaginery/face_performance.py': ['evaluate_face_performance','_field','viseme_basis','_author_clip'],
    },
    'declared_change_meaning': {
        'actors.dispatch_actor': 'Keeps an unchanged extension deformation default represented exactly as retained when reasserted.',
        'face_performance._target': 'Extracts the exact existing target resolution statements to a read-only helper; all subsequent mesh processing AST is identical.',
        'service.StudioService.call_and__call': 'Performs revision and admission checks before operation recording and mutation dispatch.',
        'store.ProjectStore._commit': 'Validates the proposed extension transition before revision/history commit.',
        'actor_region_admission': 'New admission and transition validation module.'},
    'compiler_identity_note': 'The snapshot compiler key includes the whole actors.py byte hash, so generated cache locators may change. This AST proof does not substitute for the independent finite prepared-consumer comparisons.',
    'numeric_proof': str(ROOT/'comparison.json'),
    'scope': 'Complete selected implementation byte inventory plus function-level AST comparison for every changed existing module. Equality of arbitrary runtime behavior is not inferred solely from AST review.',
    'frozen_candidate_basis': record(basis_path), 'executed_harness': record(__file__)}
output = ROOT/'consumer-closure.json'
assert not output.exists()
output.write_text(json.dumps(result, indent=2)+'\n')
print(json.dumps({'passed':result['passed'],'checks':checks,'baseline_files':len(baseline_identity),
    'candidate_files':len(candidate_identity),'equal_files':result['byte_identical_existing_implementation_files'],
    'path':str(output)}))
assert result['passed']

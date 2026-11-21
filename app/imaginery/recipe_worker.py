"""Run explicitly requested Python recipes with staged, retained scene assets.

This is not a Python security sandbox. Observable Python file reads must be in
its declared closure. Native plug-in I/O, networking and environment-dependent
behavior remain unverified and are recorded as such, never as a rebuild proof.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import contextvars
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import site
import sys
import sysconfig
import tempfile
import time

from .store import ProjectStore, RevisionConflict, digest
from .scene_builder import Builder
from .provenance import DependencyClosure, RelocationPlan, file_sha256, freeze_source, write_immutable

_READ_EVENTS = contextvars.ContextVar('imaginery_recipe_reads', default=None)
_AUDIT_INSTALLED = False


def _observe_python_reads(event, args):
    events = _READ_EVENTS.get()
    if events is None or event != 'open' or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 else 0
    # Windows exposes the access flags without the POSIX O_ACCMODE constant.
    # O_RDONLY is zero; O_RDWR must still be observed as an input read.
    access_mask = os.O_WRONLY | os.O_RDWR
    reading = ('r' in mode or '+' in mode) if isinstance(mode, str) else (int(flags or 0) & access_mask) != os.O_WRONLY
    if reading:
        events.add(str(Path(os.fsdecode(args[0])).resolve()))


@contextlib.contextmanager
def _record_python_reads():
    global _AUDIT_INSTALLED
    if not _AUDIT_INSTALLED:
        sys.addaudithook(_observe_python_reads)
        _AUDIT_INSTALLED = True
    events = set()
    token = _READ_EVENTS.set(events)
    try:
        yield events
    finally:
        _READ_EVENTS.reset(token)


def declared_recipe_inputs(contents):
    """Read a literal INPUT_FILES mapping without executing author code."""
    result = {}
    for node in ast.parse(contents).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == 'INPUT_FILES' for target in targets):
            try:
                result = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError) as exc:
                raise ValueError('Recipe INPUT_FILES must be a literal name-to-path mapping') from exc
    if not isinstance(result, dict) or any(not isinstance(name, str) or not name or not isinstance(path, str) or not path for name, path in result.items()):
        raise ValueError('Recipe INPUT_FILES must map nonempty names to file paths')
    return result


def _runtime_paths():
    roots = {Path(__file__).resolve().parent}
    for value in list(sysconfig.get_paths().values()) + site.getsitepackages():
        if value:
            roots.add(Path(value).resolve())
    return roots


def _pin_proposal(proposal, stage, project, previous_capture, archive, recipe_id, script_sha):
    closure = DependencyClosure(proposal, stage)
    old_manifest = json.loads(Path(previous_capture['manifest_path']).read_text(encoding='utf-8'))
    old_records = {record['path']: record for record in previous_capture['basis']['assets']}
    mapping, overrides = {}, {}
    for item in old_manifest['files']:
        key = item['path']
        if key not in closure.records or closure.records[key]['sha256'] != item['sha256']:
            continue
        original = Path(item['original_path'])
        if not original.is_file() or file_sha256(original) != old_records[str(original)]['sha256']:
            raise RuntimeError('Committed dependency changed during recipe execution: ' + str(original))
        mapping[key] = original
        overrides[key] = original.read_bytes()
    archive_key = str(archive.resolve())
    if archive_key in closure.records:
        mapping[archive_key] = archive
        overrides[archive_key] = archive.read_bytes()
    new_keys = sorted(set(closure.records) - set(mapping))
    logical = {}
    for key in new_keys:
        path = Path(key)
        logical[key] = path.relative_to(stage).as_posix() if path.is_relative_to(stage) else 'external/' + digest(str(path.parent))[:16] + '/' + path.name
    identity = digest({'script_sha256': script_sha, 'files': [(logical[key], closure.records[key]['sha256']) for key in new_keys]})
    directory = project/'assets'/'recipe-generated'/identity[:32]
    for key in new_keys:
        name = re.sub(r'[^A-Za-z0-9._-]', '_', Path(key).name)[:64] or 'asset'
        mapping[key] = directory/(digest(logical[key])[:16] + '-' + name)
    plan = RelocationPlan(closure, mapping, relative_to=project, payload_overrides=overrides)
    retained = plan.materialize()
    candidate = plan.rewrite(proposal)
    generated = []
    for item in retained:
        key = item['original_path']
        if key not in logical:
            continue
        generated.append({'id': 'recipe/' + recipe_id + '/file/' + digest(logical[key])[:20],
                          'path': plan.label(mapping[key]), 'sha256': item['sha256'], 'bytes': item['bytes'],
                          'hash_policy': 'required', 'kind': 'recipe-generated', 'recipe_id': recipe_id})
    registry = {asset['id']: asset for asset in candidate.get('assets', []) if asset.get('id')}
    without_id = [asset for asset in candidate.get('assets', []) if not asset.get('id')]
    registry.update({asset['id']: asset for asset in generated})
    candidate['assets'] = without_id + list(registry.values())
    record = next(item for item in candidate['recipes'] if item['id'] == recipe_id)
    record['generated_asset_ids'] = [item['id'] for item in generated]
    record['output_closure_id'] = identity
    record['output_hashes'] = {item['path']: item['sha256'] for item in generated}
    # Verify both path relocation and new declared hashes before source commit.
    DependencyClosure(candidate, project)
    return candidate


def execute_recipe(project_dir, script, expected_revision=None, cancel_path=None, input_files=None):
    started = time.perf_counter()
    store = ProjectStore.open(project_dir)
    script = Path(script)
    if not script.is_absolute():
        script = store.project_dir/script
    script = script.resolve()
    if not script.is_file() or script.suffix.lower() != '.py':
        raise ValueError('Recipe must be an existing Python file')
    if cancel_path and Path(cancel_path).exists():
        return {'ok': False, 'status': 'cancelled', 'revision': store.source['revision']}
    before = store.snapshot()
    expected = before['revision'] if expected_revision is None else expected_revision
    if expected != before['revision']:
        raise RevisionConflict(f'Expected revision {expected}; current is {before["revision"]}')
    contents = script.read_bytes()
    sha = hashlib.sha256(contents).hexdigest()
    previous = next((record for record in before.get('recipes', []) if record['id'] == script.stem or
                     (store.project_dir/record['path']).resolve() == script), {})
    recipe_id = previous.get('id', script.stem)
    is_archive = bool(previous) and (store.project_dir/previous['path']).resolve() == script
    declared = declared_recipe_inputs(contents)
    if input_files is not None:
        if not isinstance(input_files, dict) or any(not isinstance(k, str) or not k or not isinstance(v, str) or not v for k, v in input_files.items()):
            raise ValueError('input_files must map nonempty names to paths')
        inputs = {name: str((Path(path) if Path(path).is_absolute() else store.project_dir/path).resolve()) for name, path in input_files.items()}
    elif is_archive or (not declared and previous.get('input_files')):
        inputs = {name: str((store.project_dir/spec['path']).resolve()) for name, spec in previous.get('input_files', {}).items()}
    else:
        inputs = {name: str((Path(path) if Path(path).is_absolute() else script.parent/path).resolve()) for name, path in declared.items()}
        # A relocated editable copy has the same code as its retained archive,
        # while the former external paths may no longer exist. Reuse exactly
        # that run's declared inputs; a changed script does not get this fallback.
        if previous.get('sha256') == sha:
            for name, path in list(inputs.items()):
                retained = previous.get('input_files', {}).get(name)
                if not Path(path).is_file() and retained:
                    inputs[name] = str((store.project_dir/retained['path']).resolve())
    archive = store.project_dir/'recipes'/'history'/(sha+'.py')
    write_immutable(archive, contents)
    owned = set(previous.get('output_entity_ids', []))
    owned_lights = set(previous.get('output_light_ids', []))
    owned_assets = set(previous.get('generated_asset_ids', []))
    manual = {}
    original_generated = previous.get('generated_entity_state', {})
    for entity in before['entities']:
        if entity['id'] in original_generated:
            generated = original_generated[entity['id']]
            patch = {key: copy.deepcopy(entity.get(key)) for key in ('position', 'rotation', 'scale', 'material', 'visible', 'parent') if entity.get(key) != generated.get(key)}
            if patch:
                manual[entity['id']] = patch
    staging = store.project_dir/'recipes'/'staging'
    staging.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='run-', dir=staging))
    try:
        captured_before = freeze_source(before, store.project_dir, stage/'previous')
        captured_inputs = freeze_source({'input_files': inputs}, store.project_dir, stage/'inputs')
        input_paths = {name: Path(path) for name, path in captured_inputs['source']['input_files'].items()}
        # Initialize the engine's own mesh dependency before observing author
        # code. Its CPU/runtime discovery is not an authored construction input.
        import trimesh
        context = Builder(before['name'], stage, before['seed'])
        context.source = copy.deepcopy(captured_before['source'])
        context.source['entities'] = [e for e in context.source['entities'] if e['id'] not in owned]
        context.source['lights'] = [light for light in context.source['lights'] if light['id'] not in owned_lights]
        context.source['assets'] = [asset for asset in context.source.get('assets', []) if asset.get('id') not in owned_assets]
        existing_entities = {e['id'] for e in context.source['entities']}
        existing_lights = {light['id'] for light in context.source['lights']}
        def finish_disabled():
            raise RuntimeError('A recipe returns after build(scene); the studio commits it atomically. Do not call finish().')
        def input_path(name):
            if name not in input_paths:
                raise KeyError('Undeclared recipe input: ' + str(name))
            return input_paths[name]
        context.finish = finish_disabled
        context.input_path = input_path
        with contextlib.redirect_stdout(sys.stderr), _record_python_reads() as reads:
            namespace = {'__file__': str(script), '__name__': 'imaginery_user_recipe'}
            exec(compile(contents, str(script), 'exec'), namespace)
            build = namespace.get('build')
            if not callable(build):
                raise ValueError('Recipe must define build(scene)')
            build(context)
        if cancel_path and Path(cancel_path).exists():
            return {'ok': False, 'status': 'cancelled', 'revision': before['revision'], 'elapsed_seconds': time.perf_counter()-started}
        outputs = [e['id'] for e in context.source['entities'] if e['id'] not in existing_entities]
        light_outputs = [light['id'] for light in context.source['lights'] if light['id'] not in existing_lights]
        generated = {e['id']: {key: copy.deepcopy(e.get(key)) for key in ('position', 'rotation', 'scale', 'material', 'visible', 'parent')} for e in context.source['entities'] if e['id'] in outputs}
        for entity in context.source['entities']:
            if entity['id'] in manual:
                entity.update(manual[entity['id']])
        input_records = {name: {'path': str(path), 'sha256': file_sha256(path), 'bytes': path.stat().st_size,
                                'hash_policy': 'required', 'source_file': inputs[name]} for name, path in input_paths.items()}
        record = {'id': recipe_id, 'name': previous.get('name', script.name) if is_archive else script.name,
                  'path': str(archive), 'working_path': str(script.relative_to(store.project_dir)) if script.is_relative_to(store.project_dir) and not is_archive else previous.get('working_path', script.name),
                  'sha256': sha, 'hash_policy': 'required', 'language': 'python', 'entrypoint': 'build(scene)',
                  'input_files': input_records, 'output_entity_ids': outputs, 'output_light_ids': light_outputs,
                  'generated_entity_state': generated, 'preserved_manual_overrides': manual,
                  'reproducibility': {'declared_inputs': 'retained', 'python_file_reads': 'checked against declared closure',
                                      'hidden_native_io': 'unverified', 'network_environment_determinism': 'unverified',
                                      'isolated_rebuild': 'not_executed'}}
        context.source['recipes'] = [item for item in context.source.get('recipes', []) if item['id'] != recipe_id] + [record]
        candidate_closure = DependencyClosure(context.source, stage)
        allowed = set(candidate_closure.records) | {str(script), str(archive)}
        runtime = _runtime_paths()
        undeclared = [path for path in reads if Path(path).is_file() and not Path(path).is_relative_to(stage) and path not in allowed and
                      not any(Path(path).is_relative_to(root) for root in runtime)]
        if undeclared:
            raise ValueError('Undeclared recipe input read; declare input_files/INPUT_FILES and use scene.input_path: ' + ', '.join(sorted(undeclared)))
        record['reproducibility']['observed_python_reads'] = len(reads)
        candidate = _pin_proposal(context.source, stage, store.project_dir, captured_before, archive, recipe_id, sha)
        result = store.execute('source.replace', {'source': candidate, 'script': str(archive.relative_to(store.project_dir))}, expected_revision=expected)
        final_record = next(item for item in candidate['recipes'] if item['id'] == recipe_id)
        result.update(path=final_record['path'], elapsed_seconds=time.perf_counter()-started, status='completed',
                      recipe_reproducibility=final_record['reproducibility'])
        return result
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--script', required=True)
    parser.add_argument('--expected-revision', type=int)
    parser.add_argument('--cancel-path')
    parser.add_argument('--inputs-json')
    args = parser.parse_args(argv)
    try:
        inputs = json.loads(Path(args.inputs_json).read_text(encoding='utf-8')) if args.inputs_json else None
        result = execute_recipe(args.project, args.script, args.expected_revision, args.cancel_path, input_files=inputs)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get('status') == 'cancelled' else 0
    except Exception as exc:
        print(json.dumps({'ok': False, 'status': 'failed', 'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False))
        return 1
    finally:
        from .renderer import release_native_resources
        release_native_resources()


if __name__ == '__main__':
    raise SystemExit(main())

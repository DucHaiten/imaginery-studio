"""Build a local publication plan over a verified complete Git parent tree.

The extra allowlist is a JSON array of exact repository-relative paths, or an
object containing only ``paths`` with that array. It may select README.md,
REPOSITORY_VERSION.json, the explicitly declared qualification decision, and
files below docs/, tests/ or tools/. App changes are discovered separately;
evidence is confined to the chosen evidence/ root. A decision may be one exact
JSON file in qualification-receipts/ or inside that chosen evidence root.

No repository content, Git object, branch or remote is modified. Only the
requested new output file is written. The expected parent commit is supplied
by the caller: a tree response alone cannot prove its association with a commit.
The publisher must still check the live parent before committing this plan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys


SCHEMA = 'imaginery.character-appearance-publication-plan.v051'
DEFAULT_DECISION_PATH = 'qualification-receipts/character-appearance-qualification-decision-v051.json'
IGNORED_DIRS = frozenset({'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.git'})
IGNORED_SUFFIXES = frozenset({'.pyc', '.pyo'})
MODES = {'040000': 'tree', '100644': 'blob', '100755': 'blob',
         '120000': 'blob', '160000': 'commit'}


def _sha1(value, label):
    if not isinstance(value, str) or re.fullmatch('[0-9a-f]{40}', value) is None:
        raise ValueError(label + ' must be a complete lowercase Git SHA1')
    return value


def _relative(value):
    if (not isinstance(value, str) or not value or '\\' in value or
            any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError('Expected a nonempty portable repository-relative path')
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {'', '.', '..'} for part in value.split('/')):
        raise ValueError('Path must be canonical and repository-relative: ' + value)
    return value


def _ignored(relative):
    path = PurePosixPath(relative)
    return bool(set(path.parts) & IGNORED_DIRS) or path.suffix in IGNORED_SUFFIXES


def _read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _parent_tree(document, expected_tree=None):
    """Reconstruct every tree hash, detecting omitted rows even if not flagged."""
    if not isinstance(document, dict) or document.get('truncated') is not False:
        raise ValueError('Parent must be an explicitly untruncated recursive Git tree response')
    root_sha = _sha1(document.get('sha'), 'Parent tree SHA')
    if expected_tree is not None and root_sha != _sha1(expected_tree, 'Expected parent tree SHA'):
        raise ValueError('Parent tree differs from the explicitly pinned tree SHA')
    rows = document.get('tree')
    if not isinstance(rows, list):
        raise ValueError('Parent tree requires its complete recursive entry list')
    entries, children = {}, {'': []}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Parent tree contains a malformed entry')
        name = _relative(row.get('path'))
        if name in entries:
            raise ValueError('Parent tree repeats a path: ' + name)
        if row.get('mode') not in MODES or MODES[row['mode']] != row.get('type'):
            raise ValueError('Parent entry has an invalid Git mode/type: ' + name)
        _sha1(row.get('sha'), 'Parent object SHA')
        entries[name] = row
        parent = name.rpartition('/')[0]
        children.setdefault(parent, []).append(row)
        if row['type'] == 'tree':
            children.setdefault(name, [])
    for name in entries:
        parent = name.rpartition('/')[0]
        if parent and (parent not in entries or entries[parent]['type'] != 'tree'):
            raise ValueError('Parent tree omits a directory or nests inside a leaf: ' + name)
    for directory, direct in children.items():
        direct = sorted(direct, key=lambda row: (row['path'].rsplit('/', 1)[-1] +
                        ('/' if row['type'] == 'tree' else '')).encode('utf-8'))
        payload = b''.join((('40000' if row['type'] == 'tree' else row['mode']) + ' ' +
                            row['path'].rsplit('/', 1)[-1]).encode('utf-8') + b'\0' +
                           bytes.fromhex(row['sha']) for row in direct)
        observed = hashlib.sha1(b'tree ' + str(len(payload)).encode() + b'\0' + payload).hexdigest()
        expected = entries[directory]['sha'] if directory else root_sha
        if observed != expected:
            raise ValueError('Parent recursive tree is incomplete or altered at: ' + (directory or '/'))
    return entries, root_sha


def _regular(repo, relative):
    """Reject symlinks in both the selected file and every enclosing directory."""
    relative = _relative(relative)
    path = repo
    for segment in PurePosixPath(relative).parts:
        path = path / segment
        if path.is_symlink():
            raise ValueError('Publication input cannot follow a symlink: ' + relative)
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Selected publication input is missing or is not a regular file: ' + relative)
    return path


def _files_under(repo, directory):
    found = []
    def fail(error):
        raise error
    for folder, directories, filenames in os.walk(directory, followlinks=False, onerror=fail):
        for name in sorted(directories):
            path = Path(folder) / name
            relative = path.relative_to(repo).as_posix()
            if name in IGNORED_DIRS:
                continue
            if path.is_symlink():
                raise ValueError('Publication directory cannot follow a symlink: ' + relative)
        directories[:] = sorted(name for name in directories if name not in IGNORED_DIRS)
        for name in sorted(filenames):
            relative = (Path(folder) / name).relative_to(repo).as_posix()
            if not _ignored(relative):
                _regular(repo, relative)
                found.append(relative)
    return found


def _stamp(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
            value.st_ctime_ns, value.st_mode)


def _fingerprint(path):
    with path.open('rb') as stream:
        initial = os.fstat(stream.fileno())
        sha256 = hashlib.sha256()
        git = hashlib.sha1(b'blob ' + str(initial.st_size).encode() + b'\0')
        size = 0
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            sha256.update(chunk); git.update(chunk); size += len(chunk)
        if size != initial.st_size or _stamp(os.fstat(stream.fileno())) != _stamp(initial):
            raise ValueError('Publication input changed while hashing: ' + str(path))
    if _stamp(path.stat()) != _stamp(initial):
        raise ValueError('Publication input was replaced while hashing: ' + str(path))
    return {'bytes': size, 'sha256': sha256.hexdigest(), 'git_blob_sha': git.hexdigest()}, initial


def _allowlist(document, *, decision_path=DEFAULT_DECISION_PATH, evidence_root=None):
    decision_path = _relative(decision_path)
    decision_parts = PurePosixPath(decision_path).parts
    receipt = len(decision_parts) == 2 and decision_parts[0] == 'qualification-receipts'
    evidence = evidence_root is not None and decision_path.startswith(evidence_root + '/')
    if not (decision_path.endswith('.json') and (receipt or evidence)) or _ignored(decision_path):
        raise ValueError('Decision must be one JSON file in qualification-receipts or the selected evidence root')
    if isinstance(document, dict) and set(document) == {'paths'}:
        document = document['paths']
    if not isinstance(document, list):
        raise ValueError('Extra allowlist must be a JSON array or an object containing only paths')
    paths = [_relative(value) for value in document]
    if len(set(paths)) != len(paths):
        raise ValueError('Extra allowlist repeats a path')
    for path in paths:
        if not (path in {'README.md', 'REPOSITORY_VERSION.json', decision_path} or
                path.startswith(('docs/', 'tests/', 'tools/'))) or _ignored(path):
            raise ValueError('Extra allowlist is limited to docs, version, tests, tools and the declared decision: ' + path)
    return paths


def build_plan(repo, parent_document, expected_parent_commit, extra_paths, evidence_root, *,
               expected_parent_tree=None, decision_path=DEFAULT_DECISION_PATH):
    repo = Path(repo).resolve(strict=True)
    if not repo.is_dir():
        raise ValueError('Repository root must be a directory')
    expected_parent_commit = _sha1(expected_parent_commit, 'Expected parent commit')
    entries, tree_sha = _parent_tree(parent_document, expected_parent_tree)
    leaves = {name: row for name, row in entries.items() if row['type'] != 'tree'}
    parent_blobs = {row['sha'] for row in leaves.values() if row['type'] == 'blob'}
    app = repo / 'app'
    if not app.is_dir() or app.is_symlink():
        raise ValueError('Repository must contain a regular app directory')
    known_app = {name for name in leaves if name.startswith('app/')}
    for name in sorted(known_app):
        if leaves[name]['type'] != 'blob' or leaves[name]['mode'] not in {'100644', '100755'}:
            raise ValueError('Parent app uses an unsupported nonregular leaf: ' + name)
        _regular(repo, name)
        if _ignored(name):
            raise ValueError('Parent app contains an excluded cache path: ' + name)
    current_app = set(_files_under(repo, app))
    if not known_app <= current_app:
        raise ValueError('Current app inventory omits known parent files: ' + ', '.join(sorted(known_app - current_app)))
    evidence = Path(evidence_root)
    evidence = evidence if evidence.is_absolute() else repo / evidence
    try:
        evidence_relative = evidence.relative_to(repo).as_posix()
    except ValueError as exc:
        raise ValueError('Evidence root must be inside this repository') from exc
    _relative(evidence_relative)
    if not (evidence_relative == 'evidence' or evidence_relative.startswith('evidence/')):
        raise ValueError('Evidence root must be below the repository evidence directory')
    current = repo
    for segment in PurePosixPath(evidence_relative).parts:
        current = current / segment
        if current.is_symlink():
            raise ValueError('Evidence root cannot follow a symlink')
    if not evidence.is_dir():
        raise ValueError('Evidence root must exist as a directory')
    extra_paths = _allowlist(extra_paths, decision_path=decision_path, evidence_root=evidence_relative)
    evidence_files = set(_files_under(repo, evidence))
    selected = current_app | set(extra_paths) | evidence_files
    changed, unchanged, stamps, app_inventory = [], [], {}, []
    for relative in sorted(selected):
        path = _regular(repo, relative)
        prior = entries.get(relative)
        if prior and (prior['type'] != 'blob' or prior['mode'] not in {'100644', '100755'}):
            raise ValueError('Selected file would replace a parent directory or nonregular object: ' + relative)
        for ancestor in PurePosixPath(relative).parents:
            if ancestor.as_posix() in leaves:
                raise ValueError('Selected path would replace a parent leaf with a directory: ' + relative)
        hashes, observed_stat = _fingerprint(path)
        stamps[relative] = _stamp(observed_stat)
        mode = prior['mode'] if prior else ('100755' if observed_stat.st_mode & 0o111 else '100644')
        change = ('unchanged' if prior and prior['sha'] == hashes['git_blob_sha']
                  else 'replace' if prior else 'add')
        row = {'path': relative, 'local_path': str(path), **hashes, 'mode': mode,
               'change': change, 'baseline_blob_sha': prior['sha'] if prior else None,
               'upload_status': 'parent_object_reused' if hashes['git_blob_sha'] in parent_blobs else 'upload_required',
               'selection': [name for name, includes in [('app', relative in current_app),
                   ('explicit_allowlist', relative in extra_paths), ('evidence', relative in evidence_files)] if includes]}
        (unchanged if change == 'unchanged' else changed).append(row)
        if relative in current_app:
            app_inventory.append({key: row[key] for key in ('path', 'bytes', 'sha256', 'git_blob_sha', 'mode')})
    for relative, stamp in stamps.items():
        if _stamp(_regular(repo, relative).stat()) != stamp:
            raise ValueError('Publication input changed before the plan was complete: ' + relative)
    return {'schema': SCHEMA, 'repository_root': str(repo),
        'expected_parent_commit': expected_parent_commit, 'base_tree_sha': tree_sha,
        'parent_commit_tree_association': 'caller_declared; publisher must verify against the expected commit',
        'complete_parent_blob_count': sum(row['type'] == 'blob' for row in leaves.values()),
        'complete_parent_leaf_count': len(leaves), 'recursive_parent_tree_hashes_verified': True,
        'infer_deletions_from_missing_local_files': False, 'deletions': [], 'publication_performed': False,
        'scope': {'app': 'app/', 'extra_allowlist': sorted(extra_paths), 'evidence_root': evidence_relative,
                  'decision_path': decision_path,
                  'known_parent_app_files': len(known_app), 'current_app_files': len(current_app)},
        'application_inventory_sha256': hashlib.sha256(json.dumps(app_inventory, sort_keys=True,
            separators=(',', ':')).encode()).hexdigest(),
        'summary': {'files': len(changed), 'replacements': sum(row['change'] == 'replace' for row in changed),
            'additions': sum(row['change'] == 'add' for row in changed),
            'bytes': sum(row['bytes'] for row in changed),
            'upload_required': sum(row['upload_status'] == 'upload_required' for row in changed),
            'parent_objects_reused': sum(row['upload_status'] == 'parent_object_reused' for row in changed),
            'unchanged_selected_files': len(unchanged), 'retained_parent_leaves': len(leaves) -
                sum(row['change'] == 'replace' for row in changed),
            'resulting_leaf_count': len(leaves) + sum(row['change'] == 'add' for row in changed)},
        'files': changed, 'unchanged_files': unchanged}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--parent-tree', required=True, type=Path)
    parser.add_argument('--expected-parent-commit', required=True)
    parser.add_argument('--expected-parent-tree', help='Optional independent pin for the full parent tree SHA')
    parser.add_argument('--extra-allowlist', required=True, type=Path)
    parser.add_argument('--evidence-root', required=True, type=Path)
    parser.add_argument('--decision-path', default=DEFAULT_DECISION_PATH,
                        help='Exact decision JSON in qualification-receipts/ or the selected evidence root')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise ValueError('Keep existing plans unchanged and choose a new output path')
        output = args.output.resolve()
        repo = args.repo.resolve(strict=True)
        evidence = (args.evidence_root if args.evidence_root.is_absolute() else repo / args.evidence_root).resolve()
        if output.is_relative_to(repo / 'app') or output.is_relative_to(evidence):
            raise ValueError('Output plan must be outside the automatically scanned app/evidence roots')
        plan = build_plan(repo, _read_json(args.parent_tree), args.expected_parent_commit,
            _read_json(args.extra_allowlist), args.evidence_root,
            expected_parent_tree=args.expected_parent_tree, decision_path=args.decision_path)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(json.dumps(plan, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({'passed': False, 'error': str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps({'passed': True, 'plan': str(output), 'expected_parent_commit': args.expected_parent_commit,
                      'base_tree_sha': plan['base_tree_sha'], 'summary': plan['summary']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

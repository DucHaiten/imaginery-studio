"""Publication plans retain full parent ownership despite partial local copies."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


TOOL = Path(__file__).resolve().parents[1]/'tools/build_character_appearance_publication_v051.py'
SPEC = importlib.util.spec_from_file_location('publication_scope_tool', TOOL)
planner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(planner)
PARENT_COMMIT = 'a'*40
EVIDENCE = 'evidence/character-refinement-v051'
DECISION = EVIDENCE+'/qualification-decision.json'


def blob(data):
    return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()


def parent_tree(files):
    """Encode a complete immutable Git fixture, including directories."""
    directories = {'': {}}
    rows = []
    for name, (payload, mode) in files.items():
        parts = name.split('/')
        for index in range(1, len(parts)):
            directories.setdefault('/'.join(parts[:index]), {})
        row = {'path': name, 'mode': mode, 'type': 'blob', 'sha': blob(payload)}
        rows.append(row)
        directories[name.rpartition('/')[0]][parts[-1]] = row
    hashes = {}
    for directory in sorted(directories, key=lambda name: (name.count('/'), len(name)), reverse=True):
        direct = directories[directory]
        payload = b''
        for name, row in sorted(direct.items(), key=lambda item:
                (item[0]+('/' if item[1]['type'] == 'tree' else '')).encode()):
            mode = '40000' if row['type'] == 'tree' else row['mode']
            payload += (mode+' '+name).encode()+b'\0'+bytes.fromhex(row['sha'])
        value = hashlib.sha1(b'tree '+str(len(payload)).encode()+b'\0'+payload).hexdigest()
        hashes[directory] = value
        if directory:
            row = {'path': directory, 'mode': '040000', 'type': 'tree', 'sha': value}
            rows.append(row)
            directories[directory.rpartition('/')[0]][directory.rsplit('/', 1)[-1]] = row
    return {'sha': hashes[''], 'truncated': False, 'tree': sorted(rows, key=lambda row: row['path'])}


def write(repo, name, data=b'current\n'):
    path = repo/name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path/'repo'; repo.mkdir()
    old = {'app/main.py': (b'old main\n', '100644'),
           'app/nested/retained.py': (b'retained code\n', '100644'),
           'docs/development/MASTER_GOAL.md': (b'authoritative goal\n', '100644'),
           'docs/history.md': (b'remote historical bytes\n', '100644'),
           'tools/executable.py': (b'old tool\n', '100755'),
           'README.md': (b'readme\n', '100644'),
           'evidence/older/raw.exr': (b'old raw bytes\n', '100644'),
           'vendor/ink/worker.cjs': (b'vendor worker\n', '100644')}
    for name in ['app/main.py', 'app/nested/retained.py', 'README.md']:
        write(repo, name, old[name][0])
    (repo/EVIDENCE).mkdir(parents=True)
    return repo, parent_tree(old), old


def plan(repo, parent, extras=(), **kwargs):
    return planner.build_plan(repo, parent, PARENT_COMMIT, list(extras), EVIDENCE,
                              expected_parent_tree=parent['sha'], decision_path=DECISION, **kwargs)


def test_missing_known_app_is_rejected_instead_of_becoming_a_deletion(checkout):
    repo, parent, _ = checkout
    (repo/'app/nested/retained.py').unlink()
    with pytest.raises(ValueError, match='missing.*app/nested/retained.py'):
        plan(repo, parent)
    assert not (repo/'publication-plan.json').exists()


def test_explicit_scope_preserves_absent_history_modes_and_parent_objects(checkout):
    repo, parent, old = checkout
    write(repo, 'app/main.py', b'new main\n')
    write(repo, 'app/reused.py', old['docs/history.md'][0])
    write(repo, 'tools/executable.py', b'new tool\n').chmod(0o644)
    write(repo, 'docs/current.md')
    write(repo, 'docs/unselected.md', b'not part of this change\n')
    write(repo, 'tests/selected.py')
    write(repo, EVIDENCE+'/native/raw.exr', b'new raw values\n')
    write(repo, DECISION, b'{"passed":true}\n')
    write(repo, 'app/__pycache__/ignored.pyc')
    write(repo, EVIDENCE+'/.pytest_cache/ignored')
    before = copy.deepcopy(parent)
    result = plan(repo, parent, ['README.md', 'docs/current.md', 'tests/selected.py',
                                 'tools/executable.py', DECISION])
    rows = {row['path']: row for row in result['files']}
    assert set(rows) == {'app/main.py', 'app/reused.py', 'tools/executable.py',
                         'docs/current.md', 'tests/selected.py', EVIDENCE+'/native/raw.exr', DECISION}
    assert rows['tools/executable.py']['mode'] == '100755'
    assert rows['app/reused.py']['upload_status'] == 'parent_object_reused'
    assert result['deletions'] == [] and result['infer_deletions_from_missing_local_files'] is False
    assert result['summary']['replacements'] == 2 and result['summary']['additions'] == 5
    assert result['summary']['resulting_leaf_count'] == len(old)+5
    assert result['summary']['retained_parent_leaves'] == len(old)-2
    assert result['scope']['known_parent_app_files'] == 2 and result['scope']['current_app_files'] == 3
    assert result['scope']['decision_path'] == DECISION
    assert parent == before
    assert not (repo/'docs/development/MASTER_GOAL.md').exists()
    assert not (repo/'evidence/older/raw.exr').exists()


@pytest.mark.parametrize('decision', ['outside/decision.json', 'app/decision.json',
    'evidence/character-refinement-v051-other/decision.json', EVIDENCE+'/../decision.json',
    EVIDENCE+'/decision.txt'])
def test_declared_decision_cannot_expand_the_evidence_root(checkout, decision):
    repo, parent, _ = checkout
    with pytest.raises(ValueError, match='Decision|canonical'):
        planner.build_plan(repo, parent, PARENT_COMMIT, [], EVIDENCE, decision_path=decision)


def test_extra_allowlist_cannot_select_other_evidence_or_another_decision(checkout):
    repo, parent, _ = checkout
    for extra in ['evidence/other/raw.exr', 'qualification-receipts/not-declared.json']:
        write(repo, extra)
        with pytest.raises(ValueError, match='declared decision'):
            plan(repo, parent, [extra])


def test_incomplete_parent_inventory_is_rejected_even_when_not_flagged(checkout):
    repo, parent, _ = checkout
    parent['tree'] = [row for row in parent['tree'] if row['path'] != 'docs/history.md']
    with pytest.raises(ValueError, match='incomplete or altered'):
        plan(repo, parent)


def test_legacy_decision_default_remains_compatible(checkout):
    repo, parent, _ = checkout
    write(repo, planner.DEFAULT_DECISION_PATH, b'{}\n')
    result = planner.build_plan(repo, parent, PARENT_COMMIT,
        [planner.DEFAULT_DECISION_PATH], EVIDENCE)
    assert [row['path'] for row in result['files']] == [planner.DEFAULT_DECISION_PATH]
    assert result['scope']['decision_path'] == planner.DEFAULT_DECISION_PATH


def test_selected_symlink_or_parent_leaf_conflict_is_rejected(checkout):
    repo, parent, _ = checkout
    target = write(repo, 'docs/not-selected.md')
    (repo/EVIDENCE/'linked.json').symlink_to(target)
    with pytest.raises(ValueError, match='symlink'):
        plan(repo, parent)
    (repo/EVIDENCE/'linked.json').unlink()
    write(repo, 'tools/executable.py/child.json')
    with pytest.raises(ValueError, match='replace a parent leaf'):
        plan(repo, parent, ['tools/executable.py/child.json'])


def test_cli_writes_only_a_new_plan_and_refuses_to_overwrite(checkout, tmp_path, capsys):
    repo, parent, _ = checkout
    parent_file = write(tmp_path, 'parent.json', json.dumps(parent).encode())
    allowlist = write(tmp_path, 'allowlist.json', b'[]')
    output = tmp_path/'plan.json'
    args = ['--repo', str(repo), '--parent-tree', str(parent_file),
        '--expected-parent-commit', PARENT_COMMIT, '--expected-parent-tree', parent['sha'],
        '--extra-allowlist', str(allowlist), '--evidence-root', EVIDENCE,
        '--decision-path', DECISION, '--output', str(output)]
    assert planner.main(args) == 0
    before = output.read_bytes()
    assert planner.main(args) == 2
    assert output.read_bytes() == before
    assert json.loads(before)['publication_performed'] is False
    assert json.loads(capsys.readouterr().err)['passed'] is False

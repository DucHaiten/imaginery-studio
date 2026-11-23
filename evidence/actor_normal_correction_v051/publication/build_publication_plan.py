"""Build an additive publication plan over the complete preserved progress7 tree."""
from pathlib import Path
import hashlib
import json

WORK = Path('/workspace/scratch/b20a889985af')
REPO = WORK / 'imaginery-studio'


def read(path):
    return json.loads(Path(path).read_text())


def main():
    version = read(REPO / 'REPOSITORY_VERSION.json')
    assert version['repository_version'] == 'v0.5.1-progress.8'
    assert version['publication_state'] == 'published_with_this_version'
    parent = read(WORK / 'progress8-parent-tree.json')
    assert not parent['truncated']
    leaves = {row['path']: row for row in parent['tree']}
    parent_shas = {row['sha'] for row in leaves.values()}
    receipts = {row['path']: row for row in [json.loads(line) for line in
        (WORK / 'progress8-preupload-receipts.jsonl').read_text().splitlines()]}
    proposed = read(WORK / 'progress8-source-publication-proposal.json')
    paths = {row['path'] for row in proposed['files']}
    paths.update(['README.md', 'REPOSITORY_VERSION.json', 'docs/development/execution_index.json',
                  'tools/reopen_actor_normal_correction_v051.py', version['qualification_decision']])
    evidence = REPO / 'evidence/actor_normal_correction_v051'
    paths.update(path.relative_to(REPO).as_posix() for path in evidence.rglob('*') if path.is_file())
    result = []
    for relative in sorted(paths):
        path = REPO / relative
        assert path.is_file() and not path.is_symlink()
        assert not any(p in {'__pycache__', '.pytest_cache', '.git'} for p in path.parts)
        data = path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        git = hashlib.sha1(('blob ' + str(len(data)) + '\0').encode() + data).hexdigest()
        prior = leaves.get(relative)
        if prior and prior['sha'] == git:
            continue
        receipt = receipts.get(relative)
        uploaded = receipt is not None and receipt['git_blob_sha'] == git and receipt['sha256'] == sha256 and receipt['bytes'] == len(data)
        available = git in parent_shas
        result.append({'path': relative, 'local_path': str(path), 'bytes': len(data),
            'sha256': sha256, 'git_blob_sha': git, 'mode': prior['mode'] if prior else '100644',
            'change': 'replace' if prior else 'add',
            'baseline_blob_sha': prior['sha'] if prior else None,
            'upload_status': 'receipt_verified' if uploaded else ('parent_object_reused' if available else 'upload_required')})
    plan = {'schema': 'imaginery.progress8-publication-plan.v1',
        'repository_full_name': 'DucHaiten/imaginery-studio', 'target_branch': 'main',
        'repository_version': version['repository_version'],
        'application_implementation_hash': version['application_implementation_hash'],
        'expected_parent_commit': version['previous_published_commit'], 'base_tree_sha': parent['sha'],
        'complete_parent_blob_count': len(leaves), 'infer_deletions_from_missing_local_files': False,
        'summary': {'files': len(result), 'replacements': sum(row['change'] == 'replace' for row in result),
            'additions': sum(row['change'] == 'add' for row in result),
            'bytes': sum(row['bytes'] for row in result),
            'upload_required': sum(row['upload_status'] == 'upload_required' for row in result)},
        'files': result}
    path = WORK / 'progress8-publication-plan.json'
    assert not path.exists()
    path.write_text(json.dumps(plan, indent=2) + '\n')
    print(json.dumps({'plan': str(path), 'summary': plan['summary']}))


if __name__ == '__main__':
    main()

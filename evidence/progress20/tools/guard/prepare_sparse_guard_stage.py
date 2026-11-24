#!/usr/bin/env python3
"""Prepare a real sparse Git index for the unchanged development guard.

No source file, remote, commit or ref is changed. The stage must be new.
The manifest is supplied only after the publication overlay is frozen.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys


CORE = (
    "AGENTS.md", "README.md", "REPOSITORY_VERSION.json",
    "docs/development/MASTER_GOAL.md",
    "docs/development/development_control.json",
    "docs/development/execution_index.json",
    "tools/development_guard.py", "tests/test_development_guard.py",
    ".github/workflows/development-control.yml",
)
ENV = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
           PYTHONDONTWRITEBYTECODE="1")


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(name):
    require(isinstance(name, str) and name, "empty path")
    path = PurePosixPath(name)
    require(not path.is_absolute() and str(path) == name and
            all(part not in (".", "..", ".git") for part in path.parts) and
            not any(c in name for c in "\\*?[]\x00\n\r"),
            "unsafe path: " + name)
    return name


def read_json(path):
    return json.loads(Path(path).read_text())


def git(root, *args, data=None, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=ENV)
    if check and result.returncode:
        raise RuntimeError("git " + " ".join(args[:4]) + ": " +
                           result.stderr.decode(errors="replace"))
    return result


def identities(path):
    path = Path(path)
    require(path.is_file(), "source is not a file: " + str(path))
    size = path.stat().st_size
    sha256 = hashlib.sha256()
    sha1 = hashlib.sha1(("blob " + str(size) + "\0").encode())
    read = 0
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            read += len(chunk)
            sha256.update(chunk)
            sha1.update(chunk)
    require(read == size, "source size changed during read: " + str(path))
    return {"bytes": size, "sha256": sha256.hexdigest(),
            "git_blob_sha": sha1.hexdigest()}


def indexed(root):
    entries = {}
    raw = git(root, "ls-files", "--stage", "-z").stdout
    for item in raw.split(b"\0"):
        if not item:
            continue
        header, path = item.split(b"\t", 1)
        mode, sha, stage = header.decode().split()
        require(stage == "0", "nonzero index stage")
        entries[path.decode()] = (mode, sha)
    return entries


def names(raw):
    return sorted(x.decode() for x in raw.split(b"\0") if x)


def paths_payload(paths):
    return b"".join(name.encode() + b"\0" for name in sorted(paths))


def unique_rows(rows, label):
    result = {}
    for item in rows:
        name = canonical(item["path"])
        require(name not in result, "duplicate " + label + " path: " + name)
        require(re.fullmatch("[0-9a-f]{40}", item["git_blob_sha"]),
                "invalid Git blob identity: " + name)
        require(item["mode"] in ("100644", "100755"),
                "stage only accepts regular-file modes: " + name)
        result[name] = item
    return result


def required_paths(control, base_rows):
    required = set(CORE)
    required.update(item["path"] for item in control["contracts"])
    for evidence in control["evidence"]:
        required.add(evidence["path"])
        required.update(item["path"] for item in evidence["inputs"])
    required.update(name for name in base_rows
                    if PurePosixPath(name).name in (".gitignore", ".gitattributes"))
    return sorted(canonical(name) for name in required)


def prepare(args):
    manifest = read_json(args.manifest)
    stage = Path(args.stage).absolute()
    report_path = Path(args.report).absolute()
    require(not stage.exists(), "stage must not exist: " + str(stage))
    require(stage.resolve() == stage and report_path.resolve() == report_path,
            "stage/report paths cannot cross symlinks")
    require(not report_path.is_relative_to(stage), "report must be outside stage")
    base_repo = Path(args.base_repo).resolve()
    base = manifest["base_commit"]
    require(re.fullmatch("[0-9a-f]{40}", base), "invalid base commit")
    actual = git(base_repo, "rev-parse", "--verify", base + "^{commit}").stdout.decode().strip()
    require(actual == base, "base commit did not resolve exactly")
    tree = git(base_repo, "rev-parse", base + "^{tree}").stdout.decode().strip()
    parent = read_json(args.parent_tree_json)
    require(parent.get("truncated") is False and parent["sha"] == tree,
            "parent metadata is incomplete or has a different tree")
    base_rows = {canonical(row["path"]): (row["mode"], row["sha"])
                 for row in parent["tree"] if row["type"] == "blob"}
    require(all(row["type"] in ("tree", "blob") for row in parent["tree"]),
            "unexpected parent object type")
    overlay = unique_rows(manifest["overlay"], "overlay")
    materialize = unique_rows(manifest["materialize"], "materialization")
    preserved = [canonical(name) for name in manifest.get("preserve_absent_paths", [])]
    require(len(preserved) == len(set(preserved)), "duplicate preserved path")
    for name in preserved:
        require(name in base_rows and name not in overlay,
                "preserved sparse path is changed or unknown: " + name)
    require(not manifest.get("deletions"),
            "this bounded publication has no admitted deletions")
    target_rows = dict(base_rows)
    target_rows.update({name: (item["mode"], item["git_blob_sha"])
                        for name, item in overlay.items()})
    for name, row in materialize.items():
        require(target_rows.get(name) == (row["mode"], row["git_blob_sha"]),
                "materialized bytes are not the declared target: " + name)
        require(identities(row["local_path"]) ==
                {key: row[key] for key in ("bytes", "sha256", "git_blob_sha")},
                "materialization source identity differs: " + name)
    if args.run_guard:
        control_name = "docs/development/development_control.json"
        require(control_name in materialize, "missing final control bytes")
        control = read_json(materialize[control_name]["local_path"])
        required = required_paths(control, base_rows)
        missing = sorted(set(required) - materialize.keys())
        require(not missing, "missing direct guard files: " + json.dumps(missing))
    else:
        required = []
    stage.mkdir(parents=True)
    git(stage, "init", "--quiet")
    git(stage, "config", "core.filemode", "true")
    git(stage, "config", "core.sparseCheckout", "true")
    git(stage, "config", "core.sparseCheckoutCone", "false")
    objects = git(base_repo, "rev-parse", "--git-path", "objects").stdout.decode().strip()
    objects = Path(objects)
    if not objects.is_absolute():
        objects = base_repo / objects
    require("\n" not in str(objects), "unsafe object-store path")
    (stage / ".git/objects/info/alternates").write_text(str(objects.resolve()) + "\n")
    (stage / ".git/info/sparse-checkout").write_text(
        "".join("/" + name + "\n" for name in sorted(materialize)))
    git(stage, "read-tree", base)
    require(indexed(stage) == base_rows, "base index differs from full upstream tree")
    base_index_tree = git(stage, "write-tree", "--missing-ok").stdout.decode().strip()
    require(base_index_tree == tree, "base index tree identity differs")
    git(stage, "update-index", "--skip-worktree", "-z", "--stdin",
        data=paths_payload(base_rows))
    if overlay:
        cache = b"".join((row["mode"] + " " + row["git_blob_sha"] + "\t" + name).encode() + b"\0"
                         for name, row in sorted(overlay.items()))
        git(stage, "update-index", "-z", "--index-info", data=cache)
        git(stage, "update-index", "--skip-worktree", "-z", "--stdin",
            data=paths_payload(overlay))
    copies = links = copied_bytes = linked_bytes = 0
    for name, row in sorted(materialize.items()):
        source = Path(row["local_path"]).resolve()
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o755 if row["mode"] == "100755" else 0o644
        can_link = (source.stat().st_dev == stage.stat().st_dev and
                    stat.S_IMODE(source.stat().st_mode) == mode)
        want_link = args.large_files != "copy" and row["bytes"] >= args.link_threshold_bytes
        if want_link and can_link:
            os.link(source, target)
            links += 1
            linked_bytes += row["bytes"]
        else:
            require(not (want_link and args.large_files == "hardlink"),
                    "required hardlink cannot preserve source mode/filesystem: " + name)
            require(copied_bytes + row["bytes"] <= args.copy_budget_bytes,
                    "copy budget would be exceeded by: " + name)
            shutil.copyfile(source, target)
            target.chmod(mode)
            copies += 1
            copied_bytes += row["bytes"]
        require(not target.is_symlink() and target.resolve() == target and
                identities(target) == {key: row[key] for key in ("bytes", "sha256", "git_blob_sha")},
                "staged regular-file identity differs: " + name)
        if PurePosixPath(name).name in (".gitignore", ".gitattributes"):
            written = git(stage, "hash-object", "-w", "--no-filters", "--", name).stdout.decode().strip()
            require(written == row["git_blob_sha"], "Git rule bytes differ")
    if materialize:
        git(stage, "update-index", "--no-skip-worktree", "-z", "--stdin",
            data=paths_payload(materialize))
        # Cacheinfo entries have no working-tree stat data. Refresh after exact
        # byte/mode validation so name-only diff need not open missing parent
        # blobs merely to resolve a racy same-content binary entry.
        git(stage, "update-index", "--refresh")
    actual_index = indexed(stage)
    require(actual_index == target_rows, "final index does not equal exact parent overlay")
    flags = {item[2:].decode(): item[:1].decode()
             for item in git(stage, "ls-files", "-v", "-z").stdout.split(b"\0") if item}
    for name in preserved:
        require(actual_index[name] == base_rows[name], "preserved parent entry changed: " + name)
        if name not in materialize:
            require(flags[name] == "S", "absent parent path lost skip-worktree: " + name)
    changed = names(git(stage, "diff", "--name-only", "-z", "--no-renames", base, "--").stdout)
    untracked = names(git(stage, "ls-files", "--others", "--exclude-standard", "-z").stdout)
    expected = sorted(name for name, item in overlay.items()
                      if base_rows.get(name) != (item["mode"], item["git_blob_sha"]))
    require(changed == expected and not untracked,
            "real Git diff differs from declared overlay: " + json.dumps(
                {"extra": sorted(set(changed) - set(expected)),
                 "missing": sorted(set(expected) - set(changed)), "untracked": untracked}))
    require(not any(path.is_symlink() for path in stage.rglob("*")),
            "stage contains a filesystem symlink")
    report = {"schema": "imaginery.exact-base-sparse-guard-stage.v1",
              "base_commit": base, "base_tree": tree,
              "base_index_tree_before_overlay": base_index_tree,
              "base_blob_entries": len(base_rows), "final_index_entries": len(actual_index),
              "preserved_absent_paths": preserved,
              "preserved_absent_count": len(preserved),
              "changed_paths_from_actual_git_diff": changed,
              "untracked_paths": untracked, "regular_files_copied": copies,
              "copy_bytes": copied_bytes, "regular_files_hardlinked": links,
              "hardlink_bytes": linked_bytes, "direct_guard_paths": required,
              "stage": str(stage), "filesystem_symlinks": 0,
              "source_modified": False, "commits_created": False, "refs_updated": False,
              "guard_executed": args.run_guard, "guard_valid": None}
    if args.run_guard:
        process = subprocess.run([sys.executable, "tools/development_guard.py", "check",
                                  "--base", base], cwd=stage, env=ENV,
                                 capture_output=True, text=True)
        report["guard_exit_code"] = process.returncode
        report["guard_stdout"] = process.stdout
        report["guard_stderr"] = process.stderr
        report["guard_valid"] = process.returncode == 0
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: report[key] for key in
                     ("base_commit", "base_blob_entries", "preserved_absent_count",
                      "copy_bytes", "hardlink_bytes", "guard_executed", "guard_valid")}))
    return 0 if not args.run_guard or report["guard_valid"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-repo", required=True)
    parser.add_argument("--parent-tree-json", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--large-files", choices=("auto", "copy", "hardlink"), default="auto")
    parser.add_argument("--link-threshold-bytes", type=int, default=4 * 1024 * 1024)
    parser.add_argument("--copy-budget-bytes", type=int, default=128 * 1024 * 1024)
    parser.add_argument("--run-guard", action="store_true")
    args = parser.parse_args()
    try:
        return prepare(args)
    except Exception as error:
        print(json.dumps({"valid": False, "error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

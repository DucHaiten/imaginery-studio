"""Check development choices and evidence identities, not artistic acceptance."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


CONTROL = "docs/development/development_control.json"
P1_SOURCES = {**{f"P1-A{i + 1:02d}": f"/first_slice/actions/{i}" for i in range(6)},
              "P1-EXIT": "/phases/1/exit"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate JSON key: " + key)
        result[key] = value
    return result


def read_json(path):
    def invalid_constant(value):
        raise ValueError("non-finite JSON value: " + value)
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=invalid_constant)


def canonical(value, directory=False):
    require(isinstance(value, str) and value, "path must be a nonempty string")
    name = value[:-1] if directory and value.endswith("/") else value
    require(name and not any(c in name for c in "\\*?[]\x00\n\r"), "unsafe path: " + value)
    path = PurePosixPath(name)
    require(not path.is_absolute() and str(path) == name and
            all(part not in (".", "..") for part in path.parts), "noncanonical path: " + value)
    if directory and value.endswith("/"):
        require(len(path.parts) >= 2, "scope directory is too broad: " + value)
    return name


def safe_path(root, name):
    canonical(name)
    path = root / name
    require(path.resolve() == path, "symlink or escaped path: " + name)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pointer(document, value):
    require(isinstance(value, str) and (not value or value.startswith("/")), "invalid JSON pointer")
    current = document
    if value:
        for token in value[1:].split("/"):
            require(re.search(r"~(?![01])", token) is None, "invalid JSON pointer escape")
            key = token.replace("~1", "/").replace("~0", "~")
            if isinstance(current, list):
                require(re.fullmatch(r"0|[1-9][0-9]*", key) is not None, "invalid array index")
                current = current[int(key)]
            else:
                require(isinstance(current, dict), "JSON pointer traverses a scalar")
                current = current[key]
    return current


def index(rows, label):
    require(isinstance(rows, list) and rows, label + " must be a nonempty list")
    result = {}
    for row in rows:
        require(isinstance(row, dict), label + " entry must be an object")
        key = row.get("id")
        require(isinstance(key, str) and key and key not in result, label + " duplicate or missing ID")
        result[key] = row
    return result


def strings(value, label, empty=False):
    require(isinstance(value, list) and (empty or value) and
            all(isinstance(item, str) and item.strip() for item in value) and
            len(value) == len(set(value)), label + " must contain distinct nonempty strings")
    return value


def same(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


class Guard:
    def __init__(self, root, control=CONTROL):
        self.root = Path(root).resolve()
        self.control_path = control
        self.data = read_json(safe_path(self.root, control))
        self.evidence_checks = {}
        self.documents = {}

    def validate(self):
        data = self.data
        require(data["schema"] == "imaginery.development-control.v1", "unknown control schema")
        phases = {"P" + str(i) for i in range(8)}
        require(data["active_phase"] in phases, "invalid active phase")
        require(re.fullmatch(r"[0-9a-f]{64}", data["implementation_hash"]) is not None,
                "invalid implementation identity")
        contracts = index(data["contracts"], "contracts")
        for cid, contract in contracts.items():
            path = safe_path(self.root, contract["path"])
            require(digest(path) == contract["sha256"], "contract bytes changed: " + cid)
            self.documents[cid] = read_json(path) if path.suffix == ".json" else path.read_text(encoding="utf-8")
        require(self.documents["master"]["id"] == data["goal_id"], "goal identity mismatch")
        require(len(self.documents["master"]["first_slice"]["actions"]) == 6 and
                self.documents["master"]["phases"][1]["id"] == "P1", "original P1 source structure changed")
        self.requirements = index(data["requirements"], "requirements")
        self.tasks = index(data["tasks"], "tasks")
        self.evidence = index(data["evidence"], "evidence") if data["evidence"] else {}
        require(not (self.requirements.keys() & self.tasks.keys()), "task and requirement IDs overlap")
        all_ids = self.requirements.keys() | self.tasks.keys()
        for rid, requirement in self.requirements.items():
            require(requirement["phase"] in phases, "invalid requirement phase: " + rid)
            source = requirement["source"]
            require(source["contract"] in contracts, "unknown source contract: " + rid)
            require(pointer(self.documents[source["contract"]], source["pointer"]), "empty source definition: " + rid)
            require(requirement["status"] in ("open", "verified"), "invalid requirement status: " + rid)
            strings(requirement["required_checks"], rid + " required_checks")
            strings(requirement["evidence"], rid + " evidence", empty=True)
        for rid, source_pointer in P1_SOURCES.items():
            require(rid in self.requirements, "missing P1 criterion: " + rid)
            row = self.requirements[rid]
            require(row["phase"] == "P1" and row["source"] == {"contract": "master", "pointer": source_pointer},
                    "changed P1 criterion mapping: " + rid)
        for eid, evidence in self.evidence.items():
            path = safe_path(self.root, evidence["path"])
            require(path.suffix == ".json" and digest(path) == evidence["sha256"], "evidence bytes changed: " + eid)
            receipt = read_json(path)
            covers = strings(evidence["covers"], eid + " covers")
            require(set(covers) <= all_ids, "unknown evidence coverage: " + eid)
            require(same(receipt["covers"], covers), "receipt coverage mismatch: " + eid)
            require(evidence["basis_kind"] in ("application", "inputs") and
                    receipt["basis_kind"] == evidence["basis_kind"], "invalid or mismatched evidence basis: " + eid)
            require(re.fullmatch(r"[0-9a-f]{64}", evidence["implementation_hash"]) is not None,
                    "invalid observed implementation identity: " + eid)
            require(receipt["implementation_hash"] == evidence["implementation_hash"], "receipt identity mismatch: " + eid)
            inputs = evidence["inputs"]
            require(isinstance(inputs, list) and inputs, "missing evidence input identities: " + eid)
            require(same(receipt["inputs"], inputs), "receipt inputs mismatch: " + eid)
            strings([item["path"] for item in inputs], eid + " input paths")
            for item in inputs:
                require(digest(safe_path(self.root, item["path"])) == item["sha256"],
                        "bound evidence input changed: " + item["path"])
            checks = evidence["checks"]
            require(isinstance(checks, list) and checks, "missing evidence checks: " + eid)
            names = strings([check["name"] for check in checks], eid + " check names")
            for check in checks:
                require(check["pointer"] not in ("", "/passed", "/valid", "/covers", "/implementation_hash"),
                        "evidence needs scoped result checks: " + eid)
                require(same(pointer(receipt, check["pointer"]), check["equals"]), "evidence check failed: " + check["name"])
            self.evidence_checks[eid] = set(names)
        for rid, requirement in self.requirements.items():
            self.check_evidence_references(rid, requirement)
            if requirement["status"] == "verified":
                self.prove(rid, requirement, requirement["required_checks"])
        for tid, task in self.tasks.items():
            require(task["status"] in ("pending", "blocked", "completed"), "invalid task status: " + tid)
            require(task["phase"] in phases, "invalid task phase: " + tid)
            require(isinstance(task["reason"], str) and task["reason"].strip(), "missing task reason: " + tid)
            links = strings(task["requirement_ids"], tid + " requirement_ids")
            require(set(links) <= self.requirements.keys(), "unknown task requirement: " + tid)
            dependencies = strings(task["depends_on"], tid + " depends_on", empty=True)
            require(set(dependencies) <= self.tasks.keys(), "unknown task dependency: " + tid)
            strings(task["exit_checks"], tid + " exit_checks")
            for scope in strings(task["allowed_paths"], tid + " allowed_paths"):
                canonical(scope, directory=True)
            self.check_evidence_references(tid, task)
        self.check_cycles()
        for tid, task in self.tasks.items():
            if task["status"] == "completed":
                require(not self.unready(task), "completed task has unproved dependency: " + tid)
                self.prove(tid, task, task["exit_checks"])
        claims = data["claims"]
        for field in ("full_P1_complete", "full_P2_complete", "product_accepted"):
            require(type(claims[field]) is bool, "completion claim must be boolean: " + field)
        if claims["full_P1_complete"]:
            require(all(self.requirements[key]["status"] == "verified" for key in P1_SOURCES), "P1 completion lacks criteria")
        if claims["full_P2_complete"]:
            self.phase_exit_verified("P2", "P2-EXIT")
        if claims["product_accepted"]:
            require(claims["full_P1_complete"] and claims["full_P2_complete"] and
                    "PRODUCT-ACCEPTANCE" in self.requirements and
                    all(row["status"] == "verified" for row in self.requirements.values()),
                    "product acceptance lacks mandatory evidence")
            self.phase_exit_verified("P7", "PRODUCT-ACCEPTANCE")
        execution = read_json(safe_path(self.root, "docs/development/execution_index.json"))
        version = read_json(safe_path(self.root, "REPOSITORY_VERSION.json"))
        require(version["application_implementation_hash"] == data["implementation_hash"], "stale implementation basis")
        for field in ("goal_id", "active_phase", "active_slice", "active_work_index"):
            require(execution[field] == data[field], "execution index drift: " + field)
        require(data["active_work_index"] == self.control_path, "active work index must point to control")
        for field, value in claims.items():
            require(field in ("full_P1_complete", "full_P2_complete", "product_accepted") and
                    execution[field] is value, "execution completion drift: " + field)
        selected = data["selected_next"]
        require(selected in self.tasks and execution["next_task_ids"] == [selected], "selected next task drift")
        require(execution["next_dependency_ready_work"] == [selected + ": " + self.tasks[selected]["reason"]],
                "human continuation text drift")
        self.admit(selected)
        completed = strings(data["publication"]["completed_tasks"], "publication.completed_tasks")
        require(set(completed) <= self.tasks.keys() and
                all(self.tasks[tid]["status"] == "completed" for tid in completed), "publication includes incomplete task")
        return self

    def check_evidence_references(self, key, row):
        ids = strings(row["evidence"], key + " evidence", empty=True)
        require(set(ids) <= self.evidence.keys(), "unknown evidence reference: " + key)
        require(all(key in self.evidence[eid]["covers"] for eid in ids), "evidence does not cover: " + key)

    def prove(self, key, row, checks):
        ids = row["evidence"]
        require(ids, "missing completion evidence: " + key)
        targets = [key] if key in self.requirements else row["requirement_ids"]
        # Only development-continuation requirements may use tooling-only proof.
        # A new feature ID must not bypass application identity by avoiding *-EXIT.
        application_required = any(
            self.requirements[target]["source"]["contract"] != "master" or
            not self.requirements[target]["source"]["pointer"].startswith("/continuation/")
            for target in targets)
        applicable = []
        for eid in ids:
            evidence = self.evidence[eid]
            if evidence["basis_kind"] == "application":
                require(evidence["implementation_hash"] == self.data["implementation_hash"],
                        "stale completion evidence: " + key)
                applicable.append(eid)
            elif not application_required:
                applicable.append(eid)
        require(applicable, "application basis required for completion: " + key)
        names = set().union(*(self.evidence_checks[eid] for eid in applicable))
        require(set(checks) <= names, "completion lacks named checks: " + key)

    def phase_exit_verified(self, phase, key):
        require(key in self.requirements and self.requirements[key]["status"] == "verified", phase + " exit unverified")
        row = self.requirements[key]
        phases = self.documents["master"]["phases"]
        offset = next(i for i, item in enumerate(phases) if item["id"] == phase)
        require(row["phase"] == phase and row["source"] == {"contract": "master", "pointer": f"/phases/{offset}/exit"},
                phase + " exit mapping changed")

    def check_cycles(self):
        done, active = set(), set()
        def visit(key):
            require(key not in active, "task dependency cycle: " + key)
            if key in done:
                return
            active.add(key)
            for dependency in self.tasks[key]["depends_on"]:
                visit(dependency)
            active.remove(key)
            done.add(key)
        for key in self.tasks:
            visit(key)

    def unready(self, task):
        return [tid for tid in task["depends_on"] if self.tasks[tid]["status"] != "completed"]

    def admit(self, key):
        require(key in self.tasks, "unknown task: " + key)
        task = self.tasks[key]
        require(task["status"] == "pending", "task is not pending: " + key)
        require(not self.unready(task), "task prerequisites not complete: " + key)
        if task["phase"] != self.data["active_phase"]:
            reason = task.get("independent_ready_reason")
            require(isinstance(reason, str) and reason.strip(), "cross-phase task needs independent-ready reason: " + key)
        return task

    def scope(self, paths):
        allowed = [path for key in self.data["publication"]["completed_tasks"] for path in self.tasks[key]["allowed_paths"]]
        for name in strings(paths, "changed paths", empty=True):
            canonical(name)
            require(any(name.startswith(scope) if scope.endswith("/") else name == scope for scope in allowed),
                    "change outside completed task scope: " + name)

    def report(self):
        selected = self.tasks[self.data["selected_next"]]
        return {"valid": True, "goal_id": self.data["goal_id"], "active_phase": self.data["active_phase"],
                "selected_next": selected, "claims": self.data["claims"],
                "open_requirements": [key for key, row in self.requirements.items() if row["status"] != "verified"],
                "waiting_tasks": [{"id": key, "status": row["status"], "reason": row["reason"],
                                   "incomplete_dependencies": self.unready(row)}
                                  for key, row in self.tasks.items() if row["status"] != "completed" and key != selected["id"]],
                "scope": "Structural choices and bound evidence identities; not semantic, visual or product acceptance."}


def git_paths(root, base):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)
    commit = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "invalid Git base")
    # --no-renames exposes both old and new names, so deletions cannot evade scope.
    names = git("diff", "--name-only", "-z", "--no-renames", commit, "--").split(b"\0")
    names += git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    return sorted({name.decode("utf-8") for name in names if name}), commit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "next", "admit", "check"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--control", default=CONTROL)
    parser.add_argument("--task")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base")
    scope.add_argument("--changed-paths", type=Path)
    args = parser.parse_args(argv)
    try:
        guard = Guard(args.root, args.control).validate()
        report = guard.report()
        if args.command == "admit":
            require(args.task, "admit requires --task")
            report["admitted_task"] = guard.admit(args.task)
        if args.command == "check":
            require(args.base or args.changed_paths, "check requires --base or --changed-paths")
            if args.base:
                paths, commit = git_paths(guard.root, args.base)
                report["scope_basis"] = "actual_git_diff_including_untracked"
            else:
                changed = read_json(args.changed_paths)
                paths, commit = changed["paths"], changed["base_commit"]
                require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None and
                        isinstance(changed["source"], str) and changed["source"].strip(), "invalid provided change inventory")
                report["scope_basis"] = "provided_changed_paths_not_independently_recomputed"
                report["change_inventory_source"] = changed["source"]
            guard.scope(paths)
            report.update(base_commit=commit, changed_paths=paths)
        else:
            require(not args.base and not args.changed_paths, "scope options require check")
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, KeyError, TypeError, IndexError, StopIteration, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"valid": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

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
PHASES = tuple(f"P{i}" for i in range(8))
PHASE_EXITS = {phase: phase + "-EXIT" for phase in PHASES}
PHASE_EXITS["P7"] = "PRODUCT-ACCEPTANCE"
P1_SOURCES = {**{f"P1-A{i + 1:02d}": f"/first_slice/actions/{i}" for i in range(6)},
              "P1-EXIT": "/phases/1/exit"}
EXIT_CHECKS = {
    "P0-EXIT": ("original_requirements_and_evidence_indexed", "native_edit_render_and_reopen"),
    "P1-A01": ("source_recipe_part_camera_identity",),
    "P1-A02": ("blockout_checkpoint_local_edit",),
    "P1-A03": ("manual_edit_survives_detail",),
    "P1-A04": ("door_relation_collider_paths_two_views",),
    "P1-A05": ("material_light_invalidation_diagnosis",),
    "P1-A06": ("fresh_process_continue_independent_exports",),
    "P1-EXIT": ("same_source_continuation", "ordinary_task_final_checks", "two_actual_host_reviews"),
    "P2-EXIT": ("asset_source_consumer_agreement", "multiview_surface_review", "causal_repairs_verified",
                "rigid_asset_roundtrip", "cloth_asset_roundtrip", "portrait_asset_roundtrip"),
    "P3-EXIT": ("character_structure_expression_review", "isolated_and_combined_joint_expression_contact_checks"),
    "P4-EXIT": ("scene_collision_navigation_motion_physics_agree", "snapshot_continuation_preserves_world_state"),
    "P5-EXIT": ("decoded_media_clocks_agree", "playable_game_loop", "independent_output_reopen", "clean_player_launch"),
    "P6-EXIT": ("declared_renderer_quality_and_cost", "required_platforms_executed", "sampling_temporal_and_performance"),
    "PRODUCT-ACCEPTANCE": ("current_finite_benchmark_acceptance", "mandatory_qualification_contracts_pass"),
}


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
    return parse_json(path.read_text(encoding="utf-8"))


def parse_json(text):
    def invalid_constant(value):
        raise ValueError("non-finite JSON value: " + value)
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid_constant)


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
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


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
        self.executed_checks = {}
        self.file_digests = {}
        self.documents = {}

    def file_digest(self, path):
        if path not in self.file_digests:
            self.file_digests[path] = digest(safe_path(self.root, path))
        return self.file_digests[path]

    def validate_application_basis(self):
        basis = self.data["application_basis"]
        require(self.file_digest(basis["path"]) == basis["sha256"], "application basis bytes changed")
        document = read_json(safe_path(self.root, basis["path"]))
        files = document["implementation_files"]
        names = strings([row["path"] for row in files], "application basis file paths")
        labels = strings([row["label"] for row in files], "application basis implementation labels")
        paths = set(names)
        module = safe_path(self.root, "app/imaginery")
        actual_modules = {path.relative_to(self.root).as_posix()
                          for pattern in ("*.py", "*.cjs") for path in module.glob(pattern)}
        declared_modules = {name for name in paths if PurePosixPath(name).parent.as_posix() == "app/imaginery"
                            and PurePosixPath(name).suffix in (".py", ".cjs")}
        require(actual_modules == declared_modules, "application module inventory changed")
        dependencies = [self.file_digest(name) for name in names]
        require(dependencies == [row["sha256"] for row in files], "bound application source changed")
        observed = hashlib.sha256(json.dumps(list(zip(labels, dependencies)), separators=(",", ":"),
                                            ensure_ascii=True).encode()).hexdigest()
        require(observed == document["implementation_hash"] == self.data["implementation_hash"],
                "actual application identity differs from the declared implementation")

    def validate_executions(self, key, evidence, receipt, checks, inputs):
        observed = evidence.get("executions", [])
        require(isinstance(observed, list), "invalid execution records: " + key)
        if observed:
            require(evidence["basis_kind"] == "application" and
                    receipt.get("new_original_qualification_rerun_performed") is not False and
                    not evidence.get("archived_inputs"), "execution cannot use preserved evidence: " + key)
        names = set()
        for execution in observed:
            path = execution["path"]
            require(path != evidence["path"] and path in inputs, "execution record must be a bound input: " + key)
            record = read_json(safe_path(self.root, path))
            require(pointer(record, execution["implementation_pointer"]) == evidence["implementation_hash"],
                    "execution implementation mismatch: " + key)
            assertions = execution["checks"]
            require(isinstance(assertions, dict) and assertions and assertions.keys() <= checks,
                    "execution checks must match named evidence checks: " + key)
            for name, pointers in assertions.items():
                for found in strings(pointers, "execution assertions: " + name):
                    require(found.startswith(("/checks/", "/results/")) and pointer(record, found) is True,
                            "executed consumer check failed: " + name)
                names.add(name)
        return names

    def validate_debt(self):
        self.blockers = {tid: [] for tid in self.tasks}
        self.debt_by_phase = {phase: [] for phase in PHASES}
        rows = self.data["technical_debt"]
        require(isinstance(rows, list), "technical debt must be a list")
        debt = index(rows, "technical debt") if rows else {}
        for key, row in debt.items():
            phase = row["phase"]
            task = self.tasks[row["closure_task"]]
            require(phase in PHASES and task["phase"] == phase, "debt closure task phase mismatch: " + key)
            require(row["status"] in ("open", "resolved") and isinstance(row["reason"], str) and row["reason"].strip(),
                    "missing debt state or reason: " + key)
            finding = row["finding"]
            require(self.file_digest(finding["path"]) == finding["sha256"], "debt finding bytes changed: " + key)
            pointer(read_json(safe_path(self.root, finding["path"])), finding["pointer"])
            checks = strings(row["resolution_checks"], key + " debt resolution checks")
            require(set(checks) <= set(task["exit_checks"]), "debt resolution is missing from its task: " + key)
            blocked = strings(row["blocks_tasks"], key + " blocked tasks", empty=True)
            require(set(blocked) <= self.tasks.keys() - {row["closure_task"]}, "invalid debt consumers: " + key)
            require((row["status"] == "resolved") == (task["status"] == "completed"),
                    "debt state disagrees with its closure task: " + key)
            if row["status"] == "resolved":
                self.prove(task["id"], task, checks, executed=True)
            else:
                self.debt_by_phase[phase].append(key)
                for task_id in blocked:
                    self.blockers[task_id].append(key)

    def validate_phase_closure(self):
        self.phase_verified = {}
        for phase, exit_id in PHASE_EXITS.items():
            ids = list(P1_SOURCES) if phase == "P1" else [exit_id]
            verified = not self.debt_by_phase[phase] and all(self.requirements[key]["status"] == "verified" for key in ids)
            if phase == "P2":
                verified = verified and self.phase_verified["P1"]
            if verified:
                for key in ids:
                    row = self.requirements[key]
                    self.prove(key, row, row["required_checks"], executed=True)
            self.phase_verified[phase] = verified
        claims = self.data["claims"]
        for name, phase in (("full_P1_complete", "P1"), ("full_P2_complete", "P2"), ("product_accepted", "P7")):
            require(type(claims[name]) is bool, "completion claim must be boolean: " + name)
            require(claims[name] == self.phase_verified[phase],
                    phase + " completion claim disagrees with executed criteria and open debt")
        if claims["product_accepted"]:
            require(all(self.phase_verified.values()) and all(row["status"] == "verified" for row in self.requirements.values()),
                    "product acceptance lacks mandatory evidence")

    def validate(self):
        data = self.data
        require(data["schema"] == "imaginery.development-control.v2", "unknown control schema")
        require(data["active_phase"] in PHASES, "invalid active phase")
        require(re.fullmatch(r"[0-9a-f]{64}", data["implementation_hash"]) is not None,
                "invalid implementation identity")
        self.validate_application_basis()
        contracts = index(data["contracts"], "contracts")
        for cid, contract in contracts.items():
            path = safe_path(self.root, contract["path"])
            require(self.file_digest(contract["path"]) == contract["sha256"], "contract bytes changed: " + cid)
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
            require(requirement["phase"] in PHASES, "invalid requirement phase: " + rid)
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
        for offset, phase in enumerate(PHASES):
            key = PHASE_EXITS[phase]
            require(key in self.requirements, "missing phase exit: " + key)
            row = self.requirements[key]
            require(self.documents["master"]["phases"][offset]["id"] == phase and row["phase"] == phase and
                    row["source"] == {"contract": "master", "pointer": f"/phases/{offset}/exit"},
                    "changed phase exit mapping: " + key)
        for key, checks in EXIT_CHECKS.items():
            require(set(checks) <= set(self.requirements[key]["required_checks"]), "missing original exit checks: " + key)
        for eid, evidence in self.evidence.items():
            path = safe_path(self.root, evidence["path"])
            require(path.suffix == ".json" and self.file_digest(evidence["path"]) == evidence["sha256"],
                    "evidence bytes changed: " + eid)
            receipt = read_json(path)
            covers = strings(evidence["covers"], eid + " covers")
            require(set(covers) <= all_ids, "unknown evidence coverage: " + eid)
            require(same(receipt["covers"], covers), "receipt coverage mismatch: " + eid)
            require(evidence["basis_kind"] in ("application", "inputs") and
                    receipt["basis_kind"] == evidence["basis_kind"], "invalid or mismatched evidence basis: " + eid)
            require(re.fullmatch(r"[0-9a-f]{64}", evidence["implementation_hash"]) is not None,
                    "invalid observed implementation identity: " + eid)
            require(receipt["implementation_hash"] == evidence["implementation_hash"], "receipt identity mismatch: " + eid)
            inputs = receipt["inputs"]
            require(isinstance(inputs, list) and inputs, "missing evidence input identities: " + eid)
            if "inputs" in evidence:
                require(same(evidence["inputs"], inputs), "receipt inputs mismatch: " + eid)
            input_names = set(strings([item["path"] for item in inputs], eid + " input paths"))
            archives = evidence.get("archived_inputs", {})
            require(isinstance(archives, dict) and archives.keys() <= input_names, "unknown archived input: " + eid)
            if archives:
                require(evidence["basis_kind"] == "inputs" or
                        receipt.get("new_original_qualification_rerun_performed") is False,
                        "only retained evidence can refer to archived input bytes: " + eid)
            for name, retained in archives.items():
                require(name.startswith(("tools/", "tests/", "docs/", ".github/workflows/")) and retained.startswith("evidence/"),
                        "archived input must be a verification file: " + name)
            for item in inputs:
                require(self.file_digest(archives.get(item["path"], item["path"])) == item["sha256"],
                        "bound evidence input changed: " + item["path"])
            checks = evidence["checks"]
            require(isinstance(checks, list) and checks, "missing evidence checks: " + eid)
            names = strings([check["name"] for check in checks], eid + " check names")
            for check in checks:
                require(check["pointer"] not in ("", "/passed", "/valid", "/covers", "/implementation_hash"),
                        "evidence needs scoped result checks: " + eid)
                require(same(pointer(receipt, check["pointer"]), check["equals"]), "evidence check failed: " + check["name"])
            self.evidence_checks[eid] = set(names)
            self.executed_checks[eid] = self.validate_executions(eid, evidence, receipt, self.evidence_checks[eid], input_names)
        for rid, requirement in self.requirements.items():
            self.check_evidence_references(rid, requirement)
            if requirement["status"] == "verified":
                self.prove(rid, requirement, requirement["required_checks"])
        for tid, task in self.tasks.items():
            require(task["status"] in ("pending", "blocked", "completed"), "invalid task status: " + tid)
            require(task["phase"] in PHASES, "invalid task phase: " + tid)
            require(isinstance(task["reason"], str) and task["reason"].strip(), "missing task reason: " + tid)
            links = strings(task["requirement_ids"], tid + " requirement_ids")
            require(set(links) <= self.requirements.keys(), "unknown task requirement: " + tid)
            dependencies = strings(task["depends_on"], tid + " depends_on", empty=True)
            require(set(dependencies) <= self.tasks.keys(), "unknown task dependency: " + tid)
            exit_dependencies = strings(task.get("requires_phase_exits", []), tid + " required phase exits", empty=True)
            require(set(exit_dependencies) <= set(PHASES) - {task["phase"]}, "invalid task phase prerequisites: " + tid)
            strings(task["exit_checks"], tid + " exit_checks")
            for scope in strings(task["allowed_paths"], tid + " allowed_paths"):
                canonical(scope, directory=True)
            self.check_evidence_references(tid, task)
        self.check_cycles()
        self.validate_debt()
        self.validate_phase_closure()
        for tid, task in self.tasks.items():
            if task["status"] == "completed":
                require(not self.unready(task), "completed task has unproved dependency: " + tid)
                self.prove(tid, task, task["exit_checks"])
        claims = data["claims"]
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

    def prove(self, key, row, checks, *, executed=False):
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
        results = self.executed_checks if executed else self.evidence_checks
        names = set().union(*(results[eid] for eid in applicable))
        require(set(checks) <= names, ("completion lacks executed consumer checks: " if executed else
                                      "completion lacks named checks: ") + key)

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
        return ([tid for tid in task["depends_on"] if self.tasks[tid]["status"] != "completed"] +
                [PHASE_EXITS[phase] for phase in task.get("requires_phase_exits", []) if not self.phase_verified[phase]] +
                self.blockers[task["id"]])

    def admit(self, key):
        require(key in self.tasks, "unknown task: " + key)
        task = self.tasks[key]
        require(task["status"] == "pending", "task is not pending: " + key)
        missing = self.unready(task)
        require(not missing, "task prerequisites not complete: " + key + " (" + ", ".join(missing) + ")")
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

    def preserve_debt(self, base):
        command = ["git", "-C", str(self.root)]
        if not subprocess.check_output(command + ["ls-tree", base, "--", self.control_path]):
            return
        previous = parse_json(subprocess.check_output(command + ["show", f"{base}:{self.control_path}"], encoding="utf-8"))
        current = {row["id"]: row for row in self.data["technical_debt"]}
        for row in previous.get("technical_debt", []):
            key = row["id"]
            require(key in current, "removed debt record: " + key)
            newer = current[key]
            require(newer["phase"] == row["phase"] and same(newer["finding"], row["finding"]) and
                    set(row["resolution_checks"]) <= set(newer["resolution_checks"]),
                    "changed original debt finding or checks: " + key)
            require(set(row["blocks_tasks"]) <= set(newer["blocks_tasks"]), "removed debt dependencies: " + key)

    def report(self):
        selected = self.tasks[self.data["selected_next"]]
        return {"valid": True, "goal_id": self.data["goal_id"], "active_phase": self.data["active_phase"],
                "selected_next": selected, "claims": self.data["claims"],
                "phase_exits": {phase: {"verified": value, "open_debt": self.debt_by_phase[phase]}
                                for phase, value in self.phase_verified.items()},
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
                guard.preserve_debt(commit)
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

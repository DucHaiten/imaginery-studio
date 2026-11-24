"""Exercise work admission, evidence binding and real Git scope boundaries."""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location("development_guard", Path(__file__).resolve().parents[1] / "tools/development_guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


class DevelopmentGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.hash = "a" * 64
        master = {"id": "original-goal", "first_slice": {"actions": ["action-" + str(i) for i in range(6)]},
                  "phases": [{"id": "P" + str(i), "exit": "exit-" + str(i)} for i in range(8)],
                  "continuation": {"rules": ["Record and verify each bounded update"]}}
        self.write("docs/master.json", master)
        self.write("tools/probe.py", "probe implementation")
        self.inputs = [{"path": path, "sha256": self.sha(path)} for path in ("docs/master.json", "tools/probe.py")]
        requirements = [{"id": key, "phase": "P1", "source": {"contract": "master", "pointer": ptr},
                         "status": "open", "required_checks": [key + "-check"], "evidence": []}
                        for key, ptr in guard.P1_SOURCES.items()]
        requirements.append({"id": "maintenance", "phase": "P0", "source": {"contract": "master", "pointer": "/continuation/rules/0"},
                             "status": "open", "required_checks": ["audit-result"], "evidence": []})
        receipt = {"basis_kind": "application", "implementation_hash": self.hash, "covers": ["audit"], "inputs": self.inputs, "results": {"criteria_count": 7}}
        self.write("evidence/audit/result.json", receipt)
        audit = {"id": "audit", "phase": "P0", "requirement_ids": ["maintenance"], "depends_on": [],
                 "status": "completed", "reason": "Restore exact continuation", "exit_checks": ["audit-result"],
                 "allowed_paths": ["docs/next.json", "evidence/audit/"], "evidence": ["audit-proof"]}
        work = {"id": "room", "phase": "P1", "requirement_ids": ["P1-A01"], "depends_on": ["audit"],
                "status": "pending", "reason": "Close the remaining room criterion", "exit_checks": ["room-result"],
                "allowed_paths": ["app/room.py"], "evidence": []}
        self.data = {"schema": "imaginery.development-control.v1", "goal_id": "original-goal", "implementation_hash": self.hash,
                     "contracts": [{"id": "master", "path": "docs/master.json", "sha256": self.sha("docs/master.json")}],
                     "requirements": requirements, "evidence": [{"id": "audit-proof", "path": "evidence/audit/result.json",
                         "sha256": self.sha("evidence/audit/result.json"), "basis_kind": "application", "implementation_hash": self.hash, "covers": ["audit"], "inputs": self.inputs,
                         "checks": [{"name": "audit-result", "pointer": "/results/criteria_count", "equals": 7}]}],
                     "tasks": [audit, work], "selected_next": "room", "active_phase": "P1", "active_slice": "room-qualification",
                     "active_work_index": guard.CONTROL, "publication": {"completed_tasks": ["audit"]},
                     "claims": {"full_P1_complete": False, "full_P2_complete": False, "product_accepted": False}}
        self.execution = {key: self.data[key] for key in ["goal_id", "active_phase", "active_slice", "active_work_index"]}
        self.execution.update(self.data["claims"], next_task_ids=["room"])
        self.execution["next_dependency_ready_work"] = ["room: " + work["reason"]]
        self.write("REPOSITORY_VERSION.json", {"application_implementation_hash": self.hash})
        self.save()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def sha(self, name):
        return hashlib.sha256((self.root / name).read_bytes()).hexdigest()

    def save(self):
        self.write(guard.CONTROL, self.data)
        self.write("docs/development/execution_index.json", self.execution)

    def validate(self):
        self.save()
        return guard.Guard(self.root).validate()

    def reject(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self.validate()

    def set_basis(self, basis):
        evidence = self.data["evidence"][0]
        evidence["basis_kind"] = basis
        receipt = guard.read_json(self.root / evidence["path"])
        receipt["basis_kind"] = basis
        self.write(evidence["path"], receipt)
        evidence["sha256"] = self.sha(evidence["path"])

    def test_current_state_and_startup_choose_pending_work(self):
        self.assertEqual(self.validate().report()["selected_next"]["id"], "room")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(guard.main(["next", "--root", str(self.root)]), 0)
        self.assertEqual(json.loads(output.getvalue())["selected_next"]["id"], "room")

    def test_new_feature_name_cannot_use_tooling_only_completion(self):
        requirement = self.data["requirements"][-1]
        requirement["source"]["pointer"] = "/phases/2/exit"
        requirement["phase"] = "P2"
        evidence = self.data["evidence"][0]
        evidence["basis_kind"] = "inputs"
        receipt = guard.read_json(self.root / evidence["path"])
        receipt["basis_kind"] = "inputs"
        self.write(evidence["path"], receipt)
        evidence["sha256"] = self.sha(evidence["path"])
        self.reject("application basis required")

    def test_unmapped_work_is_rejected(self):
        self.data["tasks"][1]["requirement_ids"] = ["character-polish"]
        self.reject("unknown task requirement")

    def test_independent_later_phase_is_allowed_without_closing_p1(self):
        self.data["tasks"][1].update(phase="P6", independent_ready_reason="Ready isolated renderer dependency, room data unchanged")
        self.assertFalse(self.validate().data["claims"]["full_P1_complete"])
        del self.data["tasks"][1]["independent_ready_reason"]
        self.reject("independent-ready reason")

    def test_missing_and_repointed_p1_criteria_are_rejected(self):
        old = copy.deepcopy(self.data)
        self.data["requirements"].pop(2)
        self.reject("missing P1 criterion")
        self.data = old
        self.data["requirements"][0]["source"]["pointer"] = "/first_slice/actions/1"
        self.reject("changed P1 criterion")

    def test_changed_contract_is_rejected(self):
        (self.root / "docs/master.json").write_text("{}")
        self.reject("contract bytes changed")

    def test_unknown_and_cyclic_dependencies_are_rejected(self):
        self.data["tasks"][1]["depends_on"] = ["missing"]
        self.reject("unknown task dependency")
        self.data["tasks"][1]["depends_on"] = ["audit"]
        self.data["tasks"][0]["depends_on"] = ["room"]
        self.reject("dependency cycle")

    def test_unfinished_dependency_blocks_admission_but_remains_in_catalog(self):
        waiting = copy.deepcopy(self.data["tasks"][1])
        waiting.update(id="later", phase="P2", depends_on=["room"], reason="Waiting for room evidence")
        self.data["tasks"].append(waiting)
        control = self.validate()
        with self.assertRaisesRegex(ValueError, "prerequisites not complete"):
            control.admit("later")

    def test_completion_requires_named_current_evidence(self):
        self.data["tasks"][0]["exit_checks"].append("unmeasured-result")
        self.reject("lacks named checks")
        self.data["tasks"][0]["exit_checks"].pop()
        self.data["evidence"][0]["implementation_hash"] = "b" * 64
        receipt = {"basis_kind": "application", "implementation_hash": "b" * 64, "covers": ["audit"], "inputs": self.inputs, "results": {"criteria_count": 7}}
        self.write("evidence/audit/result.json", receipt)
        self.data["evidence"][0]["sha256"] = self.sha("evidence/audit/result.json")
        self.reject("stale completion evidence")

    def test_verified_criterion_requires_its_own_coverage_and_check(self):
        requirement = self.data["requirements"][0]
        requirement["status"] = "verified"
        self.reject("missing completion evidence")
        requirement["evidence"] = ["audit-proof"]
        self.reject("does not cover")
        evidence = self.data["evidence"][0]
        evidence["covers"].append(requirement["id"])
        receipt = {"basis_kind": "application", "implementation_hash": self.hash, "covers": evidence["covers"], "inputs": self.inputs, "results": {"criteria_count": 7}}
        self.write("evidence/audit/result.json", receipt)
        evidence["sha256"] = self.sha("evidence/audit/result.json")
        self.reject("lacks named checks")
        evidence["checks"].append({"name": requirement["required_checks"][0], "pointer": "/results/criteria_count", "equals": 7})
        self.assertEqual(self.validate().requirements[requirement["id"]]["status"], "verified")
        self.set_basis("inputs")
        self.reject("application basis required")

    def test_tampered_and_scope_free_receipts_are_rejected(self):
        self.write("evidence/audit/result.json", {"passed": True})
        self.reject("evidence bytes changed")
        self.data["evidence"][0]["sha256"] = self.sha("evidence/audit/result.json")
        self.save()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(guard.main(["status", "--root", str(self.root)]), 1)

    def test_wrong_check_value_and_bool_as_integer_fail(self):
        for expected in [8, True]:
            with self.subTest(expected=expected):
                self.data["evidence"][0]["checks"][0]["equals"] = expected
                self.reject("evidence check failed")

    def test_closure_flags_do_not_override_unproved_criteria(self):
        for claim, error in [("full_P1_complete", "P1 completion"), ("full_P2_complete", "P2 exit"),
                             ("product_accepted", "product acceptance")]:
            with self.subTest(claim=claim):
                self.data["claims"][claim] = True
                self.execution[claim] = True
                self.reject(error)
                self.data["claims"][claim] = False
                self.execution[claim] = False

    def test_execution_handoff_drift_is_rejected(self):
        self.execution["next_task_ids"] = ["old-polish-task"]
        self.reject("selected next task drift")

    def test_old_human_frontier_fails_even_with_correct_task_ids(self):
        self.execution["next_dependency_ready_work"] = ["Continue R2, cropped neck and acting"]
        self.reject("human continuation text drift")

    def test_bound_input_change_invalidates_evidence_but_unrelated_file_does_not(self):
        self.write("docs/unrelated.json", {"unrelated": True})
        for basis in ("application", "inputs"):
            with self.subTest(basis=basis):
                self.set_basis(basis)
                self.validate()
                self.write("tools/probe.py", "changed implementation")
                self.reject("bound evidence input changed")
                self.write("tools/probe.py", "probe implementation")

    def test_app_change_preserves_tools_receipt_but_invalidates_application_proof(self):
        self.data["implementation_hash"] = "b" * 64
        self.write("REPOSITORY_VERSION.json", {"application_implementation_hash": "b" * 64})
        self.set_basis("inputs")
        control = self.validate()
        self.assertEqual(control.evidence["audit-proof"]["implementation_hash"], self.hash)
        self.set_basis("application")
        self.reject("stale completion evidence")

    def test_evidence_basis_must_be_explicit_and_match_receipt(self):
        self.data["evidence"][0]["basis_kind"] = "inputs"
        self.reject("mismatched evidence basis")
        self.set_basis("anything")
        self.reject("mismatched evidence basis")

    def test_active_and_requirement_phase_must_be_known(self):
        self.data["active_phase"] = "finished"
        self.reject("invalid active phase")
        self.data["active_phase"] = "P1"
        self.data["requirements"][0]["phase"] = "not-a-phase"
        self.reject("invalid requirement phase")

    def test_safe_scopes_and_paths(self):
        control = self.validate()
        control.scope(["docs/next.json", "evidence/audit/new.json"])
        for path in ["app/unrelated.py", "evidence/audit-other/x.json"]:
            with self.assertRaisesRegex(ValueError, "outside completed task scope"):
                control.scope([path])
        for path in ["*", "docs/../app/room.py", "./docs/next.json", "docs/", "/tmp/a"]:
            with self.subTest(path=path):
                self.data["tasks"][0]["allowed_paths"] = [path]
                self.reject("path|scope")

    def test_real_git_diff_covers_deletion_rename_and_untracked(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.PIPE).decode().strip()
        self.write("app/old.json", {"old": True})
        self.write("docs/next.json", {"old": True})
        git("init", "-q"); git("add", ".")
        git("-c", "user.name=Guard Test", "-c", "user.email=guard@example.invalid", "commit", "-qm", "fixture")
        base = git("rev-parse", "HEAD")
        (self.root / "app/old.json").unlink()
        (self.root / "docs/next.json").rename(self.root / "docs/moved.json")
        self.write("app/new.json", {"new": True})
        paths, actual_base = guard.git_paths(self.root, base)
        self.assertEqual(actual_base, base)
        self.assertEqual(set(paths), {"app/old.json", "app/new.json", "docs/next.json", "docs/moved.json"})
        with self.assertRaisesRegex(ValueError, "outside completed task scope"):
            self.validate().scope(paths)

    def test_supplied_inventory_discloses_partial_checkout_basis(self):
        inventory = self.root / "inventory.json"
        self.write("inventory.json", {"base_commit": "c" * 40, "source": "Pinned remote tree comparison", "paths": ["docs/next.json"]})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(guard.main(["check", "--root", str(self.root), "--changed-paths", str(inventory)]), 0)
        self.assertEqual(json.loads(output.getvalue())["scope_basis"], "provided_changed_paths_not_independently_recomputed")

    def test_malformed_json_fails_closed(self):
        (self.root / guard.CONTROL).write_text('{"schema":1,"schema":2}')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(guard.main(["status", "--root", str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()

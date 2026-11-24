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
        self.hash, app_basis = self.write_application_basis("fixture implementation")
        master = {"id": "original-goal", "first_slice": {"actions": ["action-" + str(i) for i in range(6)]},
                  "phases": [{"id": "P" + str(i), "exit": "exit-" + str(i)} for i in range(8)],
                  "continuation": {"rules": ["Record and verify each bounded update"]}}
        self.write("docs/master.json", master)
        self.write("tools/probe.py", "probe implementation")
        self.inputs = [{"path": path, "sha256": self.sha(path)} for path in ("docs/master.json", "tools/probe.py")]
        sources = {**{key: ("P1", ptr) for key, ptr in guard.P1_SOURCES.items()},
                   **{guard.PHASE_EXITS[phase]: (phase, f"/phases/{i}/exit") for i, phase in enumerate(guard.PHASES)}}
        requirements = [{"id": key, "phase": phase, "source": {"contract": "master", "pointer": ptr},
                         "status": "open", "required_checks": list(guard.EXIT_CHECKS[key]), "evidence": []}
                        for key, (phase, ptr) in sources.items()]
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
        self.data = {"schema": "imaginery.development-control.v2", "goal_id": "original-goal", "implementation_hash": self.hash,
                     "technical_debt": [], "application_basis": app_basis,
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

    def write_application_basis(self, code):
        name = "app/imaginery/room.py"
        self.write(name, code)
        files = [{"path": name, "label": "room.py", "sha256": self.sha(name)}]
        identity = hashlib.sha256(json.dumps([["room.py", files[0]["sha256"]]], separators=(",", ":")).encode()).hexdigest()
        path = "evidence/application-basis.json"
        self.write(path, {"implementation_hash": identity, "implementation_files": files})
        return identity, {"path": path, "sha256": self.sha(path)}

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

    def bind_execution(self, row, checks):
        key = row["id"] + "-consumer"
        path = f"evidence/consumer/{key}-result.json"
        wrapper_path = f"evidence/consumer/{key}-qualification.json"
        assertions = {name: True for name in checks}
        self.write(path, {"implementation_hash": self.hash, "checks": assertions})
        inputs = [{"path": path, "sha256": self.sha(path)}]
        receipt = {"basis_kind": "application", "implementation_hash": self.hash, "covers": [row["id"]],
                   "inputs": inputs, "results": assertions}
        self.write(wrapper_path, receipt)
        evidence = {**receipt, "id": key, "path": wrapper_path, "sha256": self.sha(wrapper_path),
                    "checks": [{"name": name, "pointer": "/results/" + name, "equals": True} for name in checks],
                    "executions": [{"path": path, "implementation_pointer": "/implementation_hash",
                                    "checks": {name: ["/checks/" + name] for name in checks}}]}
        self.data["evidence"].append(evidence)
        row["evidence"] = [evidence["id"]]
        return evidence, receipt

    def verify_p1(self):
        for row in self.data["requirements"]:
            if row["id"] in guard.P1_SOURCES:
                row["status"] = "verified"
                self.bind_execution(row, row["required_checks"])
        self.data["claims"]["full_P1_complete"] = self.execution["full_P1_complete"] = True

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
        for claim, error in [("full_P1_complete", "P1 completion"), ("full_P2_complete", "P2 completion"),
                             ("product_accepted", "P7 completion")]:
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
        current, basis = self.write_application_basis("updated application")
        self.data.update(implementation_hash=current, application_basis=basis)
        self.write("REPOSITORY_VERSION.json", {"application_implementation_hash": current})
        self.set_basis("inputs")
        control = self.validate()
        self.assertEqual(control.evidence["audit-proof"]["implementation_hash"], self.hash)
        self.set_basis("application")
        self.reject("stale completion evidence")

    def test_app_change_is_detected_even_with_matching_declarations(self):
        self.write("app/imaginery/room.py", "changed without updating its receipt")
        self.reject("bound application source changed")

    def test_added_app_module_is_detected(self):
        self.write("app/imaginery/new.py", "unlisted implementation")
        self.reject("application module inventory changed")

    def test_phase_cannot_close_on_a_preservation_receipt(self):
        self.verify_p1()
        row = next(row for row in self.data["requirements"] if row["id"] == "P2-EXIT")
        row["status"] = "verified"
        evidence, receipt = self.bind_execution(row, row["required_checks"])
        self.data["claims"]["full_P2_complete"] = self.execution["full_P2_complete"] = True
        self.assertTrue(self.validate().report()["phase_exits"]["P2"]["verified"])
        execution = evidence.pop("executions")
        self.reject("completion lacks executed consumer checks")
        evidence["executions"] = execution
        receipt["new_original_qualification_rerun_performed"] = False
        self.write(evidence["path"], receipt)
        evidence["sha256"] = self.sha(evidence["path"])
        self.reject("execution cannot use preserved evidence")

    def test_phase_does_not_close_with_a_shortened_contract(self):
        row = next(row for row in self.data["requirements"] if row["id"] == "P2-EXIT")
        row["required_checks"].remove("portrait_asset_roundtrip")
        self.reject("missing original exit checks: P2-EXIT")

    def test_p2_exit_requires_the_ordinary_p1_foundation(self):
        row = next(row for row in self.data["requirements"] if row["id"] == "P2-EXIT")
        row["status"] = "verified"
        self.bind_execution(row, row["required_checks"])
        self.data["claims"]["full_P2_complete"] = self.execution["full_P2_complete"] = True
        self.reject("P2 completion claim disagrees")

    def test_debt_blocks_phase_and_only_named_consumers(self):
        self.verify_p1()
        row = next(row for row in self.data["requirements"] if row["id"] == "P2-EXIT")
        row["status"] = "verified"
        self.bind_execution(row, row["required_checks"])
        self.write("evidence/finding.json", {"checks": {"delivery_failed": True}})
        closure = {**self.data["tasks"][1], "id": "repair", "phase": "P2", "requirement_ids": ["P2-EXIT"],
                   "exit_checks": ["delivery_succeeds"], "independent_ready_reason": "Runnable without room work"}
        self.data["tasks"].append(closure)
        self.data["technical_debt"].append({"id": "open-delivery", "phase": "P2", "status": "open", "reason": "Delivery failed",
            "closure_task": "repair", "blocks_tasks": ["room"], "resolution_checks": closure["exit_checks"],
            "finding": {"path": "evidence/finding.json", "sha256": self.sha("evidence/finding.json"),
                        "pointer": "/checks/delivery_failed"}})
        self.reject("task prerequisites not complete: room \\(open-delivery\\)")
        self.data["selected_next"] = "repair"
        self.execution["next_task_ids"] = ["repair"]
        self.execution["next_dependency_ready_work"] = ["repair: " + closure["reason"]]
        control = self.validate()
        self.assertEqual(control.report()["phase_exits"]["P2"], {"verified": False, "open_debt": ["open-delivery"]})
        self.data["claims"]["full_P2_complete"] = self.execution["full_P2_complete"] = True
        self.reject("P2 completion claim disagrees")

    def test_debt_cannot_disappear_or_lose_checks_in_a_publication(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.PIPE).decode().strip()
        row = {"id": "recorded-debt", "phase": "P2", "finding": {"path": "evidence/report.json"},
               "resolution_checks": ["actual_roundtrip"], "blocks_tasks": ["room"]}
        self.data["technical_debt"] = [row]
        self.save()
        git("init", "-q")
        git("add", guard.CONTROL)
        git("-c", "user.name=Guard Test", "-c", "user.email=guard@example.invalid", "commit", "-qm", "record debt")
        base = git("rev-parse", "HEAD")
        self.data["technical_debt"] = []
        self.save()
        with self.assertRaisesRegex(ValueError, "removed debt record"):
            guard.Guard(self.root).preserve_debt(base)
        self.data["technical_debt"] = [{**row, "resolution_checks": []}]
        self.save()
        with self.assertRaisesRegex(ValueError, "changed original debt"):
            guard.Guard(self.root).preserve_debt(base)
        self.data["technical_debt"] = [{**row, "blocks_tasks": []}]
        self.save()
        with self.assertRaisesRegex(ValueError, "removed debt dependencies"):
            guard.Guard(self.root).preserve_debt(base)

    def test_resolved_debt_requires_an_executed_fix(self):
        self.write("evidence/finding.json", {"checks": {"delivery_failed": True}})
        closure = {**self.data["tasks"][1], "id": "repair", "phase": "P2", "requirement_ids": ["P2-EXIT"],
                   "status": "completed", "exit_checks": ["delivery_succeeds"]}
        self.data["tasks"].append(closure)
        evidence, _ = self.bind_execution(closure, closure["exit_checks"])
        self.data["technical_debt"] = [{"id": "fixed-delivery", "phase": "P2", "status": "resolved",
            "reason": "Delivery failed", "closure_task": "repair", "blocks_tasks": ["room"],
            "resolution_checks": closure["exit_checks"], "finding": {"path": "evidence/finding.json",
                "sha256": self.sha("evidence/finding.json"), "pointer": "/checks/delivery_failed"}}]
        self.assertEqual(self.validate().report()["phase_exits"]["P2"]["open_debt"], [])
        del evidence["executions"]
        self.reject("completion lacks executed consumer checks: repair")

    def test_execution_is_bound_to_actual_consumer_and_basis(self):
        row = next(row for row in self.data["requirements"] if row["id"] == "P2-EXIT")
        evidence, _ = self.bind_execution(row, row["required_checks"])
        check = evidence["executions"][0]
        check["path"] = "evidence/not-part-of-attempt.json"
        self.reject("execution record must be a bound input")
        check["path"] = evidence["inputs"][0]["path"]
        check["implementation_pointer"] = "/checks/portrait_asset_roundtrip"
        self.reject("execution implementation mismatch")
        check["implementation_pointer"] = "/implementation_hash"
        check["checks"]["portrait_asset_roundtrip"] = ["/implementation_hash"]
        self.reject("executed consumer check failed")

    def test_archived_verifier_requires_original_file_bytes(self):
        self.set_basis("inputs")
        evidence = self.data["evidence"][0]
        source, archive = "tools/probe.py", "evidence/audit/original-probe.py"
        (self.root / archive).write_bytes((self.root / source).read_bytes())
        self.write(source, "changed verification tooling")
        evidence["archived_inputs"] = {source: archive}
        self.validate()
        self.write(archive, "changed historical file")
        self.reject("bound evidence input changed: tools/probe.py")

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

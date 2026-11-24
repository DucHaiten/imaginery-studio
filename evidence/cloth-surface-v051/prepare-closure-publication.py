#!/usr/bin/env python3
"""Prepare current cloth/room-closure publication metadata from measured evidence.

This script does not upload, commit, update a remote ref, or claim hosted CI.
The caller supplies the canonical metadata of the observed upstream commit.
All validation runs before any canonical metadata is written. Historical raw
metadata and old active proof declarations are retained byte for byte.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys


IMPL = "e502311fa9d81f98ed3a0068b83e620ea0337852cd39269575e9da056f2cff55"
E = "evidence/cloth-surface-v051"
C = E + "/closure-current"
CONTROL = "docs/development/development_control.json"
EXECUTION = "docs/development/execution_index.json"
MASTER = "docs/development/MASTER_GOAL.md"
WORK = "docs/development/cloth_surface_work_index.json"
VERSION_FILE = "REPOSITORY_VERSION.json"
NEXT = "P2-PORTRAIT-SURFACE-01"
MIRRORS = ("attempt_d", "p1-current", "ink-current", "tests")
MUTABLE = {"README.md", VERSION_FILE, CONTROL, EXECUTION, MASTER, WORK}
P1_CHECKS = (
    "source_recipe_part_camera_identity", "blockout_checkpoint_local_edit",
    "manual_edit_survives_detail", "door_relation_collider_paths_two_views",
    "material_light_invalidation_diagnosis", "fresh_process_continue_independent_exports",
    "same_source_continuation", "ordinary_task_final_checks", "two_actual_host_reviews",
)
INK_CHECKS = ("editable_source_splat_mesh_join", "surface_edit_retention")
CLOTH_CHECKS = (
    "closed_cloth_metric_charts", "cloth_paint_and_geometry_refinement_retention",
    "cloth_native_glb_portable_agreement", "cloth_multiview_causal_repair",
)
REVIEW_IMAGES = {
    "fine-front-light-A.png", "fine-grazing-light-A.png", "fine-edge-light-A.png",
    "fine-back-light-B.png", "fine-front-light-B.png", "fine-reference.png",
    "fine-repaired.png", "final-room.png", "portable-room.png",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, required=True)
    parser.add_argument("--base-commit", required=True)
    parser.add_argument("--base-tree", required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root, base = args.root.resolve(), args.base_dir.resolve()
    require(base != root, "Use a separate canonical base metadata directory")
    for name, value in (("base commit", args.base_commit), ("base tree", args.base_tree)):
        require(re.fullmatch(r"[0-9a-f]{40}", value) is not None, "Invalid " + name)
    sys.path.insert(0, str(root / "app"))
    from imaginery.provenance import implementation_hash
    require(implementation_hash() == IMPL, "Application differs from the qualified closure basis")

    def read(name):
        return load(root / name)

    def canonical(name):
        require(isinstance(name, str) and name, "Missing repository path")
        path = PurePosixPath(name)
        require(not path.is_absolute() and path.as_posix() == name
                and all(p not in (".", "..") for p in path.parts), "Unsafe repository path: " + name)
        target = root / name
        require(target.resolve() == target and target.is_file(), "Missing or linked input: " + name)
        return target

    def record(name):
        path = canonical(name)
        return {"path": name, "sha256": digest(path), "bytes": path.stat().st_size}

    def mirrored_name(name):
        """Map historical receipt locations to the exact-byte direct mirrors."""
        if Path(name).is_absolute():
            marker = "/imaginery-studio/"
            require(marker in name, "External receipt input needs explicit retention: " + name)
            name = name.split(marker, 1)[1]
        for folder in MIRRORS:
            old = E + "/" + folder + "/"
            if name.startswith(old):
                return C + "/" + folder + "/" + name[len(old):]
        return name

    verified_refs = set()

    def verify_ref(value):
        require(isinstance(value, dict) and "path" in value and "sha256" in value,
                "Expected a retained path/hash record")
        name = mirrored_name(value["path"])
        actual = record(name)
        require(actual["sha256"] == value["sha256"], "Retained receipt byte mismatch: " + name)
        for key in ("bytes", "size"):
            if key in value:
                require(actual["bytes"] == value[key], "Retained receipt size mismatch: " + name)
        verified_refs.add(name)
        return actual

    def all_true(value, names, label):
        require(isinstance(value, dict), label + " is not a result object")
        for name in names:
            require(value.get(name) is True, label + " did not pass: " + name)
        return {name: value[name] for name in names}

    base_bytes = {name: (base / name).read_bytes() for name in sorted(MUTABLE - {WORK})}
    if (base / WORK).is_file():
        base_bytes[WORK] = (base / WORK).read_bytes()
    old_control = json.loads(base_bytes[CONTROL])
    control = copy.deepcopy(old_control)
    execution = json.loads(base_bytes[EXECUTION])
    old_execution = copy.deepcopy(execution)
    version = json.loads(base_bytes[VERSION_FILE])
    old_version = copy.deepcopy(version)
    old_seq = version["progress_sequence"]
    require(type(old_seq) is int and old_seq >= 19, "Unexpected upstream progress sequence")
    require(version["repository_version"] == f"v0.5.1-progress.{old_seq}", "Upstream version/sequence mismatch")
    require(old_control["selected_next"] in {"P2-CLOTH-SURFACE-01", NEXT},
            "Upstream selected frontier changed; reconcile before publishing")
    seq = old_seq + 1
    new_version = f"v0.5.1-progress.{seq}"
    old_tag = old_version["repository_version"]
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    stamp = now.date().isoformat()
    date_vi = now.strftime("%d/%m/%Y")

    p1_path = C + "/p1-current/revalidation-receipt.json"
    ink_path = C + "/ink-current/execution-receipt.json"
    cloth_path = C + "/attempt_d/qualification-summary.json"
    review_path = C + "/attempt_d/host-final-review.json"
    tests_path = C + "/tests/current-regression-summary.json"
    guard_path = C + "/tests/closure-development-guard.json"
    frontier_path = E + "/p2-next-frontier-closure.json"
    archive_path = E + "/evidence-archive-manifest-closure.json"
    roundtrip_path = E + "/archive-roundtrip-closure.json"
    p1, ink, cloth, review = map(read, (p1_path, ink_path, cloth_path, review_path))
    regression, guard = map(read, (tests_path, guard_path))
    frontier, archive, roundtrip = map(read, (frontier_path, archive_path, roundtrip_path))
    for label, document in (("P1", p1), ("Ink", ink), ("cloth", cloth),
                            ("actual cloth review", review), ("regressions", regression)):
        require(document.get("implementation_hash") == IMPL, label + " is on a different application")
    p1_results = all_true(p1["checks"], P1_CHECKS, "Original P1")
    all_true(p1["results"], (
        "original_nine_exit_checks_passed", "original_contract_unchanged",
        "all_18_process_invocations_passed", "fresh_process_portable_checks_passed",
        "independent_glb_checks_passed", "original_probe_bytes_unchanged",
        "current_application_identity_matches_seal"), "P1 consumer and contract checks")
    require(p1["results"]["actual_reviewers"] == 2 and p1["results"]["final_native_views"] == 7,
            "P1 requires two actual seven-view reviewers")
    for key in ("inputs", "reviews", "final_images", "exports", "passing_check_receipts"):
        require(isinstance(p1.get(key), list) and p1[key], "Missing P1 retained " + key)
        for row in p1[key]:
            verify_ref(row)
    require(len({row["reviewer"] for row in p1["reviews"]}) == 2, "P1 reviewer identities are not distinct")
    require(all(row.get("actual_full_size_inspection") is True for row in p1["reviews"]),
            "P1 reviews lack actual inspection assertions")
    require(all(row.get("passed") is True for row in p1["passing_check_receipts"]),
            "P1 includes a nonpassing final check receipt")

    ink_results = all_true(ink["results"], INK_CHECKS, "Ink")
    require(ink["exit_code"] == 0 and ink.get("native_executed") is True, "Ink was not executed with native consumers")
    for key in ("executed_helper", "qualification", "visual_review", "log",
                "execution_plan", "execution_completion", "prior_image_comparison", "independent_glb", "portable_reopen"):
        verify_ref(ink[key])
    ink_review = read(mirrored_name(ink["visual_review"]["path"]))
    require(ink_review["implementation_hash"] == IMPL and len(ink_review["images"]) == 13,
            "Missing current thirteen-image Ink review")
    for row in ink_review["images"]:
        require(bool(row.get("observation")), "Ink image has no actual observation")
        verify_ref(row)
    ink_plan = read(mirrored_name(ink["execution_plan"]["path"]))
    require(ink_plan["helper_sha256"] == digest(root / "tools/qualify_ink_surface_v051.py"),
            "Ink helper changed after its execution plan was sealed")

    cloth_results = all_true(cloth["results"], CLOTH_CHECKS, "Cloth")
    cloth_contract = read(C + "/attempt_d/contract.json")
    require(cloth_contract["implementation_hash"] == IMPL, "Cloth contract is on a different application")
    # The first finish phase retained a rejected generic reader result. Its
    # unchanged render/source evidence belongs to the original executed helper.
    # A separately sealed read-only continuation qualifies the full room using
    # the current helper. Never compare the old contract's path to today's
    # helper bytes or relabel the original failed comparison as successful.
    continuation_path = C + "/attempt_d/consumer-continuation.json"
    corrected_glb_path = C + "/attempt_d/independent-glb-corrected.json"
    failed_glb_path = C + "/attempt_d/independent-glb.json"
    portable_path = C + "/attempt_d/portable-reopen-summary.json"
    portable_source_path = C + "/attempt_d/portable-source-comparison.json"
    adapter_checks_path = E + "/consumer-adapter-checks.json"
    continuation = read(continuation_path)
    require(continuation["schema"] == "imaginery.cloth-consumer-continuation.v1"
            and continuation["implementation_hash"] == IMPL, "Invalid cloth consumer continuation basis")
    require(continuation.get("allowed_phases") == ["resume-consumers", "reopen"],
            "Unexpected cloth consumer continuation scope")
    require(continuation.get("source_written") is False
            and continuation.get("earlier_phase_requalification_claimed") is False,
            "Consumer continuation must preserve its earlier source and evidence identities")
    require(bool(continuation.get("reason")), "Consumer continuation needs its recorded cause")
    original_harness = verify_ref(continuation["original_harness"])
    current_harness = verify_ref(continuation["current_harness"])
    original_contract = verify_ref(continuation["original_contract"])
    require(original_contract["path"] == C + "/attempt_d/contract.json",
            "Consumer continuation does not bind this original contract")
    require(original_harness["sha256"] == cloth_contract["harness"]["sha256"]
            and original_harness["bytes"] == cloth_contract["harness"]["bytes"],
            "Retained original executed helper differs from the sealed cloth contract")
    require(original_harness["path"] == C + "/attempt_d/qualify_cloth_surface_v051.executed.py",
            "Original helper is not retained under its distinct executed identity")
    require(current_harness["path"] == "tools/qualify_cloth_surface_v051.py",
            "Consumer continuation does not bind the current canonical helper")
    for value in continuation["retained_inputs"].values():
        verify_ref(value)
    failed_glb = read(failed_glb_path)
    require(failed_glb.get("passed") is False and bool(failed_glb.get("failures")),
            "The earlier rejected GLB reader result must remain rejected")
    require(verify_ref(continuation["retained_inputs"]["retained_consumer_failure"])["path"] == failed_glb_path,
            "Continuation does not retain the original consumer failure")
    corrected_glb = read(corrected_glb_path)
    require(corrected_glb.get("passed") is True and not corrected_glb.get("failures"),
            "The corrected full-room GLB consumer did not pass")
    require(len(corrected_glb["parts"]) == 37
            and all(row.get("passed") is True and row.get("checks")
                    and all(value is True for value in row["checks"].values())
                    for row in corrected_glb["parts"]), "Corrected GLB must qualify all 37 source parts")
    require(all(corrected_glb["counts"][key] == 37 for key in
                ("source_parts", "raw_primitives", "trimesh_instances", "compared_trimesh_instances")),
            "Corrected GLB does not have complete 37-part source and decoder coverage")
    require(corrected_glb["artifact"]["sha256"] == continuation["retained_inputs"]["existing_glb"]["sha256"],
            "Corrected reader used a different GLB from the retained finish phase")
    verify_ref(corrected_glb["artifact"])
    portable = read(portable_path)
    require(portable.get("passed") is True and portable["implementation_hash"] == IMPL,
            "Separate portable consumer did not pass on the current application")
    all_true(portable["checks"], (
        "independent_source_comparison", "paint_stack_exact", "maps_rebuilt_exact",
        "all_dependencies_relocated", "png_bytes_exact", "raw_film_exact",
        "different_interpreter_instance", "same_application", "source_unchanged"), "Portable cloth consumer")
    portable_source = read(portable_source_path)
    require(portable_source.get("passed") is True and len(portable_source["parts"]) == 37
            and all(row.get("passed") is True for row in portable_source["parts"]),
            "Portable source consumer must preserve all 37 source parts")
    require(mirrored_name(cloth["consumer_continuation"]["path"]) == continuation_path,
            "Final cloth summary does not reference the explicit continuation")
    verify_ref(cloth["consumer_continuation"])
    adapter_checks = read(adapter_checks_path)
    require(adapter_checks["implementation_hash"] == IMPL, "Consumer adapter checks have a different application basis")
    all_true(adapter_checks["results"], (
        "actual_full_room_glb_passes", "all_37_parts_pass", "six_semantic_kinds_retained",
        "six_invalid_inputs_rejected_without_source_mutation", "earlier_phase_rebind_rejected",
        "missing_continuation_rejected", "source_and_existing_evidence_unchanged"), "Read-only consumer adapter")
    for key in ("harness", "checker", "source", "glb", "material_proof"):
        verify_ref(adapter_checks[key])
    require(adapter_checks["harness"]["sha256"] == current_harness["sha256"],
            "Adapter tests and continued consumer executed different helper bodies")
    require(bool(review.get("reviewer")), "Missing actual cloth reviewer")
    all_true(review["results"], ("cloth_multiview_review_complete",), "Actual cloth image review")
    require(isinstance(review.get("images"), list), "Missing cloth image bindings")
    bound_images = {PurePosixPath(row["path"]).name for row in review["images"]}
    require(REVIEW_IMAGES <= bound_images, "Missing dedicated cloth/native/portable views: " +
            ", ".join(sorted(REVIEW_IMAGES - bound_images)))
    for row in review["images"]:
        verify_ref(row)
    require(bool(review.get("observations")) or any(row.get("observation") for row in review["images"]),
            "Cloth review has no recorded observations")
    # The numeric causal result and the bound actual multiview review are both
    # necessary. Neither is inferred from successful export alone.
    require(cloth_results["cloth_multiview_causal_repair"] is True
            and review["results"]["cloth_multiview_review_complete"] is True,
            "Cloth causal repair lacks its actual reviewed views")

    require(regression.get("passed") is True and regression["distinct_test_count"] == 100,
            "Current implementation regressions are incomplete")
    require(len(regression["test_and_imported_helper_inputs"]) == 8,
            "Expected the eight-file executed test/helper closure")
    require("tests/test_asset_topology_v051.py" in
            {row["path"] for row in regression["test_and_imported_helper_inputs"]},
            "Imported asset topology helper is missing")
    for row in regression["test_and_imported_helper_inputs"]:
        verify_ref(row)
    for row in regression["results"]:
        require(row["passed"] is True and all(row["counts"][key] == 0 for key in ("failures", "errors", "skipped")),
                "A current regression run is not fully passing")
        receipt = read(verify_ref(row)["path"])
        require(receipt["implementation_hash"] == IMPL and receipt["exit_code"] == 0,
                "Regression receipt does not match its current passing summary")
        for key in ("test_files", "imported_helper_inputs", "actual_imported_input_closure"):
            for item in receipt.get(key, []):
                verify_ref(item)
    require(guard.get("passed") is True and guard["exit_code"] == 0 and guard["tests"] == 23,
            "Focused continuation guard tests did not pass")
    for row in guard["inputs"]:
        verify_ref(row)
    guard_logs = list((root / C / "tests").glob("closure-development-guard*.log")) + list((root / C / "tests").glob("closure-development-guard*.txt"))
    require(any(digest(path) == guard["log_sha256"] for path in guard_logs), "Guard test log does not match receipt")

    require(frontier["selected_next_task"]["proposed_id"] == NEXT, "Unexpected next task selection")
    require(frontier.get("full_P2_complete") is False, "Frontier incorrectly closes full P2")
    require(roundtrip.get("passed", True) is True
            and roundtrip.get("every_original_and_restored_file_matches_archive") is True,
            "Raw evidence archive roundtrip did not pass")
    require(roundtrip.get("source_unchanged_after_pack_and_roundtrip") is True,
            "Raw evidence changed during packaging or roundtrip")
    require(roundtrip["archive_sha256"] == archive["archive"]["sha256"], "Archive identities disagree")
    require(roundtrip["content_manifest_sha256"] == archive["content_manifest_sha256"],
            "Raw content manifest identities disagree")
    if "verification" in archive:
        require(archive["verification"]["sha256"] == digest(root / roundtrip_path)
                and archive["verification"].get("passed") is True, "Archive verification binding changed")
    if "restore_helper" in archive:
        require(archive["restore_helper"]["sha256"] == digest(root / E / "package-evidence-closure.py"),
                "Archive restore helper changed")
    restored = roundtrip.get("file_count", roundtrip.get("files_restored_and_rechecked"))
    require(restored == archive["content_file_count"] and restored > 0, "Incomplete raw evidence restore")
    require(archive["part_count"] == len(archive["parts"]), "Archive part inventory mismatch")
    combined, total = hashlib.sha256(), 0
    archive_inputs = set()
    for row in archive["parts"]:
        name = row["path"] if row["path"].startswith(E + "/") else E + "/" + row["path"]
        require(name.startswith(E + "/archive-closure/"), "Unexpected archive part location")
        actual = record(name)
        require(actual["sha256"] == row["sha256"] and actual["bytes"] == row["size"], "Archive part changed: " + name)
        with (root / name).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                combined.update(block)
                total += len(block)
        archive_inputs.add(name)
    require(combined.hexdigest() == archive["archive"]["sha256"] and total == archive["archive"]["size"],
            "Combined archive bytes do not match the verified archive")

    # Prepare all output bytes in memory. The new wrappers never include their
    # own paths, decision, mutable metadata, or each other in the input closure.
    outputs = {}
    prior_prefix = C + "/prior-base/" + old_tag
    for name, payload in base_bytes.items():
        outputs[prior_prefix + "/" + name] = payload
    outputs[prior_prefix + "/active-proof-declarations.json"] = encoded(old_control["evidence"])
    outputs[prior_prefix + "/upstream-identity.json"] = encoded({
        "commit": args.base_commit, "tree": args.base_tree, "repository_version": old_tag,
        "metadata": [{"path": name, "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}
                     for name, payload in sorted(base_bytes.items())],
    })

    app_proofs = [row for row in old_control["evidence"] if row["basis_kind"] == "application"]
    shared = {row["path"] for proof in app_proofs for row in proof["inputs"]
              if not row["path"].startswith("evidence/") and row["path"] not in MUTABLE}
    shared.update(verified_refs)
    shared.update(archive_inputs)
    shared.update((frontier_path, archive_path, roundtrip_path, adapter_checks_path,
        E + "/package-evidence-closure.py", E + "/prepare-closure-publication.py",
        E + "/consumer_adapter_checks.py",
        "tools/qualify_cloth_surface_v051.py", "tools/qualify_ink_surface_v051.py",
        "tools/qualify_p1_ordinary_room_v051.py", "tools/consume_asset_exports_v051.py",
        "tools/development_guard.py", "tests/test_development_guard.py"))
    for folder in MIRRORS:
        directory = root / C / folder
        require(directory.is_dir(), "Missing direct evidence mirror: " + str(directory))
        shared.update(path.relative_to(root).as_posix() for path in directory.rglob("*") if path.is_file())
    require(not (shared & MUTABLE), "Mutable metadata entered application evidence inputs")
    inputs = [{"path": name, "sha256": record(name)["sha256"]} for name in sorted(shared)]

    tasks = {task["id"]: task for task in control["tasks"]}
    require(all(tid in tasks for tid in ("P1-QUALIFY-01", "INK-SOURCE-01", "P2-CLOTH-SURFACE-01")),
            "Base does not contain the expected continuation tasks")
    cloth_was_complete = tasks["P2-CLOTH-SURFACE-01"]["status"] == "completed"
    p1_covers = ["P1-QUALIFY-01", *[f"P1-A{i:02d}" for i in range(1, 7)], "P1-EXIT"]
    ink_covers = ["INK-SOURCE-01", "INK-SHARED-SOURCE"]
    cloth_covers = ["P2-CLOTH-SURFACE-01"]
    definitions = [
        ("P1-ORDINARY-CURRENT", "p1-qualification.json", p1_covers, p1_results, p1_path,
         "Fresh complete original P1 room qualification, nine original checks, two actual seven-view reviews, independent GLB and portable consumers."),
        ("INK-SHARED-CURRENT", "ink-qualification.json", ink_covers, ink_results, ink_path,
         "Fresh native/Ink shared rigid-source observation, retained paint and local editing through actual GLB and portable consumers."),
        ("CLOTH-SURFACE-CURRENT", "cloth-qualification.json", cloth_covers, cloth_results, cloth_path,
         "One closed curtain with six metric charts, exact coarse edit and paint retention through refinement, actual dedicated views, owned causal repair and independent export/reopening."),
    ]
    new_declarations = []
    proof_records = []
    proof_for_task = {}
    for proof_id, filename, covers, results, receipt_path, scope in definitions:
        name = C + "/" + filename
        proof = {"schema": "imaginery.current-closure-publication-proof.v1", "basis_kind": "application",
            "implementation_hash": IMPL, "covers": covers, "inputs": inputs, "results": results,
            "scope": scope, "source_receipt": record(receipt_path),
            "archive_manifest": record(archive_path), "archive_roundtrip": record(roundtrip_path),
            "upstream_basis_commit": args.base_commit, "upstream_basis_tree": args.base_tree,
            "historical_evidence_relabelled": False, "full_P2_complete": False, "product_accepted": False}
        if proof_id == "P1-ORDINARY-CURRENT":
            proof.update(full_P1_complete=True, metrics=p1["phase_metrics"],
                         actual_visual_reviews=[verify_ref(row) for row in p1["reviews"]])
        elif proof_id == "INK-SHARED-CURRENT":
            proof.update(actual_visual_reviews=[verify_ref(ink["visual_review"])],
                         continuous_ink_coverage_accepted=False, native_pbr_equivalence_accepted=False)
        else:
            proof.update(actual_visual_reviews=[record(review_path)],
                         numeric_and_actual_visual_checks_required=True,
                         review_results=copy.deepcopy(review["results"]),
                         original_executed_harness=original_harness,
                         current_consumer_harness=current_harness,
                         consumer_continuation=record(continuation_path),
                         retained_rejected_consumer=record(failed_glb_path),
                         corrected_full_room_glb_consumer=record(corrected_glb_path),
                         corrected_glb_parts=len(corrected_glb["parts"]),
                         separate_portable_consumer=record(portable_path),
                         portable_source_comparison=record(portable_source_path),
                         consumer_adapter_checks=record(adapter_checks_path),
                         current_regressions=record(tests_path), continuation_guard_tests=record(guard_path))
        payload = encoded(proof)
        outputs[name] = payload
        declaration = {"id": proof_id, "path": name, "sha256": hashlib.sha256(payload).hexdigest(),
            "basis_kind": "application", "implementation_hash": IMPL, "covers": covers, "inputs": inputs,
            "checks": [{"name": key, "pointer": "/results/" + key, "equals": True} for key in results]}
        new_declarations.append(declaration)
        proof_records.append({"path": name, "sha256": declaration["sha256"]})
        proof_for_task[covers[0]] = proof_id
    replaced_tasks = set(proof_for_task)
    for row in app_proofs:
        require(bool(replaced_tasks & set(row["covers"])),
                "Unrelated active application proof needs its own revalidation: " + row["id"])
    control["evidence"] = [row for row in control["evidence"] if row["basis_kind"] != "application"] + new_declarations
    for requirement in control["requirements"]:
        if requirement["id"] in p1_covers:
            requirement.update(status="verified", evidence=["P1-ORDINARY-CURRENT"])
        elif requirement["id"] == "INK-SHARED-SOURCE":
            requirement.update(status="verified", evidence=["INK-SHARED-CURRENT"])
        elif requirement["id"] == "P2-EXIT":
            require(requirement["status"] == "open", "Base has closed P2; new evidence must be reconciled explicitly")
            # Individual task proofs do not cover the full original phase exit.
            requirement["evidence"] = []
    for tid, proof_id in proof_for_task.items():
        tasks[tid].update(status="completed", evidence=[proof_id])
    common_paths = ["AGENTS.md", "README.md", VERSION_FILE, MASTER, EXECUTION, CONTROL]
    reason = ("Original P2 also requires a retained portrait on the common observation and repair path. "
              "Restore the indexed source and dependencies, inspect current dedicated views, then qualify one owned "
              "surface or geometric correction through native, independently decoded GLB and fresh portable reopening.")
    proposal = frontier["selected_next_task"]
    next_task = {"id": NEXT, "phase": "P2", "requirement_ids": ["P2-EXIT"],
        "depends_on": ["P1-QUALIFY-01", "INK-SOURCE-01", "P2-CLOTH-SURFACE-01"],
        "status": "pending", "reason": reason, "exit_checks": proposal["acceptance_checks"],
        "allowed_paths": common_paths + ["docs/development/portrait_surface_work_index.json",
            "app/imaginery/portrait_progress.py", "app/imaginery/portrait_repair.py",
            "app/imaginery/reconstruction_portrait.py", "app/imaginery/actor_surface.py",
            "app/imaginery/actor_normal_correction.py", "app/imaginery/authoring_session.py",
            "tests/test_portrait_surface_v051.py", "tests/test_portrait_progress_v051.py",
            "tests/test_actor_surface_v051.py", "tools/qualify_retained_portrait_surface_v051.py",
            "evidence/portrait-surface-v051/"], "evidence": [], "selection_evidence": frontier_path}
    if NEXT in tasks:
        control["tasks"] = [next_task if row["id"] == NEXT else row for row in control["tasks"]]
    else:
        control["tasks"].append(next_task)
    control.update(basis_commit=args.base_commit, implementation_hash=IMPL, selected_next=NEXT,
                   active_phase="P2", active_slice="retained_portrait_surface_qualification",
                   active_work_index=CONTROL)
    control["publication"] = {"completed_tasks": ["P2-CLOTH-SURFACE-01"]}
    control["claims"] = {"full_P1_complete": True, "full_P2_complete": False, "product_accepted": False}
    outputs[CONTROL] = encoded(control)

    scope = ("room_producer_dependency_identity_and_current_cloth_revalidation" if cloth_was_complete
             else "closed_cloth_metric_surface_retention_and_room_producer_dependency_identity")
    decision_path = C + "/qualification-decision.json"
    decision = {"schema": "imaginery.progress-qualification.v1", "repository_version": new_version,
        "decision": "Qualify the current closed-cloth source and room producer helper identity; retain original P1 and shared Ink obligations through fresh actual consumers.",
        "implementation_hash": IMPL, "proofs": proof_records,
        "tests": {"current_implementation_cases": regression["distinct_test_count"],
                  "continuation_guard_cases": guard["tests"],
                  "total_distinct_cases": regression["distinct_test_count"] + guard["tests"]},
        "test_receipts": [record(tests_path), record(guard_path)], "actual_cloth_review": record(review_path),
        "prior_cloth_task_already_completed": cloth_was_complete,
        "scope": scope, "next_task": NEXT, "next_selection": record(frontier_path),
        "previous_published_commit": args.base_commit, "previous_published_tree": args.base_tree,
        "application_changed": old_version["application_implementation_hash"] != IMPL,
        "application_version_changed": False, "project_schema_changed": False,
        "historical_evidence_rewritten": False,
        "scope_guard_status": "Must be run against the exact proposed upstream overlay before ref update.",
        "hosted_ci_status": "Pending checks on the resulting publication commit.",
        "full_P1_complete": True, "full_P2_complete": False, "product_accepted": False}
    outputs[decision_path] = encoded(decision)
    decision_sha = hashlib.sha256(outputs[decision_path]).hexdigest()

    history_update = copy.deepcopy(old_execution["current_update"])
    history_update.update(published_commit_sha=args.base_commit, published_tree_sha=args.base_tree)
    execution.setdefault("published_update_history", {})[old_tag] = history_update
    execution.setdefault("verification_history", {})[old_tag] = copy.deepcopy(old_execution.get("verification"))
    execution.setdefault("continuation_history", []).append({
        "repository_version": old_tag, "commit": args.base_commit,
        **{key: copy.deepcopy(old_execution.get(key)) for key in
           ("active_phase", "active_slice", "active_work_index", "next_task_ids", "next_dependency_ready_work", "current_development_findings")},
        "exact_prior_index": prior_prefix + "/" + EXECUTION})
    for key in ("native_checkpoint", "current_diagnosis_checkpoint"):
        if key in old_execution:
            execution.setdefault(key + "_history", {})[old_tag] = copy.deepcopy(old_execution[key])
    execution.update(date=stamp, active_phase=control["active_phase"], active_slice=control["active_slice"],
        active_work_index=CONTROL, full_P1_complete=True, full_P2_complete=False, product_accepted=False,
        repository_progress_version=new_version, next_task_ids=[NEXT],
        next_dependency_ready_work=[NEXT + ": " + reason])
    execution["previous_published_update"] = {"version": old_tag, "commit": args.base_commit,
        "tree": args.base_tree, "application_implementation_hash": old_version["application_implementation_hash"]}
    execution["current_update"] = {"version": new_version, "publication_state": "published_with_this_version",
        "previous_published_commit": args.base_commit, "application_changed": decision["application_changed"],
        "application_version": old_version["application_version"], "implementation_hash": IMPL,
        "scope": scope, "decision": decision_path, "decision_sha256": decision_sha,
        "historical_evidence_rewritten": False, "product_accepted": False,
        "published_commit_sha": None,
        "publication_record": "The publisher verifies the exact overlay, updates the ref with expected_sha, then checks the resulting hosted CI."}
    execution["verification"] = {"implementation_hash": IMPL, "proofs": proof_records,
        "current_regressions": record(tests_path), "continuation_guard_tests": record(guard_path),
        "p1_original_checks": len(p1_results), "ink_checks": len(ink_results), "cloth_checks": len(cloth_results),
        "actual_cloth_review": record(review_path), "archive_roundtrip": record(roundtrip_path)}
    # The current milestone must not replace the user's bounded final product
    # targets (six character outcomes, one small-town game and two film modes).
    execution["bounded_qualification"] = copy.deepcopy(old_execution.get("bounded_qualification", {}))
    execution["bounded_qualification"].update(current_milestone_scope=scope, current_milestone_decision=decision_path,
        full_P1_complete=True, full_P2_complete=False, product_accepted=False)
    findings = [
        "The room producer declares the helper bodies it consumes. Changing domain, binding or stroke validation code rejects an old checkpoint before source writes; restoring the admitted implementation permits continuation.",
        "One closed curtain retains six metric charts, coarse geometry edits, material identity and painted maps through its bounded detail producer, native observations and independent export/reopening.",
        "A sealed illumination fault is measured, compared with a material control and repaired through the owned source session; actual multiview observations are bound separately.",
        "The original nine P1 checks and two shared rigid-source Ink checks are reexecuted on the current application. Historical evidence keeps its original basis.",
        "The first generic GLB reader rejected semantic room kinds despite explicit retained PLY geometry. Its rejected report and original executed helper remain unchanged; a separately sealed read-only consumer adapter verifies all 37 parts and the portable source without relabelling the earlier result.",
        "Dedicated retained portrait/current-basis coverage remains open, so original full P2 and product acceptance remain open.",
    ]
    execution["current_development_findings"] = findings
    execution["findings_in_current_attempt"] = findings[:]
    execution.setdefault("completed_in_slice", []).extend(findings[:5])
    execution["native_checkpoint"] = {"implementation_hash": IMPL, "cloth": cloth_path,
        "p1": p1_path, "ink": ink_path, "actual_cloth_review": review_path,
        "raw_evidence": archive_path, "product_accepted": False}
    execution["current_diagnosis_checkpoint"] = {"implementation_hash": IMPL,
        "evidence": C + "/attempt_d/diagnosis/repair-summary.json", "scope": "One declared cloth/light fault and measured owned repair"}
    execution["upstream_checked"] = args.base_commit
    execution["development_control"] = CONTROL
    if execution.get("open_obligations"):
        execution["open_obligations"][0] = "Original P1 remains qualified on the current application. The bounded cloth task is complete; full P2 and final character/game/film acceptance remain open."
    if isinstance(execution.get("infrastructure_followup"), dict):
        execution["infrastructure_followup"].update(next_application_task=NEXT,
            status="Prior hosted evidence retained; current publication hosted checks are pending the resulting commit.")
    outputs[EXECUTION] = encoded(execution)

    version.update(repository_version=new_version, progress_sequence=seq, date=stamp, timezone="Asia/Ho_Chi_Minh",
        change_scope=scope, application_implementation_hash=IMPL, previous_published_commit=args.base_commit,
        application_changed=decision["application_changed"], project_schema_changed=False,
        project_schema_version_changed=False, historical_evidence_rewritten=False, product_accepted=False,
        qualification_decision=decision_path, qualification_decision_sha256=decision_sha,
        publication_state="published_with_this_version",
        summary=[findings[0], findings[1], findings[2], findings[3], findings[4]])
    outputs[VERSION_FILE] = encoded(version)

    work = json.loads(base_bytes[WORK]) if WORK in base_bytes else read(WORK)
    if WORK not in base_bytes:
        outputs[prior_prefix + "/local-unpublished-work-index.json"] = (root / WORK).read_bytes()
    prior_work = copy.deepcopy(work)
    work.setdefault("version_history", {})[old_tag] = prior_work
    work.update(repository_version=new_version, application_implementation_hash=IMPL,
        basis_commit=args.base_commit, state="current_qualification_complete",
        acceptance=cloth_results, full_P2_complete=False, product_accepted=False,
        current_proof=C + "/cloth-qualification.json", actual_visual_review=review_path,
        current_P1_proof=C + "/p1-qualification.json", current_Ink_proof=C + "/ink-qualification.json",
        qualification_decision=decision_path, next_task=NEXT, next_selection=frontier_path,
        historical_evidence_rewritten=False, hosted_ci_status="pending_resulting_commit")
    for step in work.get("steps", []):
        step["state"] = "qualification_complete_hosted_ci_pending" if step.get("id") == "CF07" else "verified_on_current_basis"
    outputs[WORK] = encoded(work)

    previous_readme = base_bytes["README.md"].decode("utf-8")
    require(previous_readme.startswith("# Imaginery Studio\n"), "Unexpected README heading")
    historical = previous_readme.split("\n", 1)[1].lstrip("\n")
    historical = historical.replace(f"[{old_tag}](REPOSITORY_VERSION.json)",
        f"[{old_tag}](https://github.com/DucHaiten/imaginery-studio/blob/{args.base_commit}/REPOSITORY_VERSION.json)", 1)
    title = "Checkpoint phòng theo dõi đủ mã xử lý bề mặt" if cloth_was_complete else "Rèm giữ miền bề mặt, nét sơn và chỉnh sửa khi tăng chi tiết"
    lead = ("Đã bổ sung các mô-đun mà producer phòng thực sự sử dụng vào định danh checkpoint. "
            "Nếu mã chuyển miền bề mặt, gắn miền hoặc kiểm nét sơn thay đổi, phiên cũ nhận ra thay đổi trước khi ghi nguồn; "
            "khôi phục đúng implementation cho phép tiếp tục checkpoint đó.")
    readme = f"""# Imaginery Studio

Phiên bản repo: [{new_version}](REPOSITORY_VERSION.json), ngày {date_vi}. Phiên bản ứng dụng: {version['application_version']}.

## {title}

{lead}

Tấm rèm kín được kiểm lại qua sáu miền tọa độ cho mặt trước, mặt sau và bốn cạnh. Nét sơn, bản đồ vật liệu và các điểm hình học đã chỉnh ở lưới thô được giữ khi producer tăng chi tiết. Ảnh native ở mặt trước, mặt sau, góc xiên và cạnh được xem dưới hai hướng đèn. Một lỗi cường độ đèn được đo, đối chiếu với giả thuyết vật liệu rồi sửa qua chính phiên sở hữu nguồn.

![Rèm trên nguồn hiện hành]({C}/attempt_d/fine-front-light-A.png)

GLB được đọc độc lập; dự án portable được mở trong tiến trình mới và đối chiếu lại nguồn cùng ảnh. {regression['distinct_test_count']} ca kiểm triển khai và {guard['tests']} ca kiểm điều phối đạt. P1 được chạy lại đủ chín điều kiện với hai lượt xem độc lập đủ bảy góc. Ink được chạy lại trên cùng mã, giữ các giới hạn lấy mẫu đã ghi.

Bộ đọc tài sản ban đầu từ chối các loại đối tượng phòng dù chúng đã có lưới PLY nguồn. Kết quả bị từ chối được giữ nguyên; bộ chuyển chỉ đọc được ghim riêng đã kiểm đủ 37 bộ phận và bản portable, không sửa nguồn hoặc gán lại kết quả cũ.

Mốc này đóng phạm vi rèm và định danh mã của producer phòng. P2 tổng thể và nghiệm thu sản phẩm còn mở. Điểm tiếp tục là khôi phục nguồn chân dung đã giữ, kiểm các góc riêng và nối một chỉnh sửa có bằng chứng với native, GLB và dự án mở lại.

[Bằng chứng hiện hành]({decision_path}) · [Rèm]({C}/cloth-qualification.json) · [P1]({C}/p1-qualification.json) · [Ink]({C}/ink-qualification.json) · [Công việc hiện hành]({CONTROL})

{historical}"""
    outputs["README.md"] = readme.encode("utf-8")
    master = base_bytes[MASTER].decode("utf-8")
    marker = "## Trạng thái phải đọc trước khi tiếp tục\n\n"
    require(marker in master, "Missing current continuation section in master goal")
    before, remainder = master.split(marker, 1)
    old_paragraph, tail = remainder.split("\n\n", 1)
    current = (f"Điểm tiếp tục hiện hành là {NEXT}, được chọn trong [development_control.json](development_control.json). "
        f"{new_version} đã kiểm tấm rèm kín, giữ miền bề mặt và nét sơn qua refinement, đồng thời bổ sung đủ định danh helper cho checkpoint phòng. "
        "P1 và Ink được chạy lại trên implementation hiện hành; P2 toàn bộ và nghiệm thu sản phẩm còn mở. "
        "Nguồn chân dung đã giữ phải được khôi phục và đối chiếu byte trước khi chọn chỉnh sửa tiếp theo.")
    master = before + marker + current + "\n\n" + tail
    master += f"\n\n## Điểm tiếp tục sau {new_version}\n\n{lead}\n\n"
    master += (f"[Bằng chứng hiện hành](../../{decision_path}) giữ riêng lượt kiểm rèm, P1, Ink, các review ảnh thật và bản khôi phục archive. "
               "Các mốc trước giữ nguyên nguồn và danh tính bằng chứng; bản metadata gốc cũng được lưu riêng theo phiên bản. "
               f"Công việc hiện hành là {NEXT}, bám phần chân dung trong exit P2 gốc.\n")
    outputs[MASTER] = master.encode("utf-8")

    # An existing identical prepared output is harmless. A different prepared
    # immutable proof or backup is never replaced; canonical metadata is the
    # explicitly requested update target.
    summary_name = C + "/publication-build-summary.json"
    require(not (root / summary_name).exists(), "Retain prior build summary before preparing another base")
    for name, payload in outputs.items():
        path = root / name
        if name not in MUTABLE and path.exists():
            require(path.read_bytes() == payload, "Retained publication output already differs: " + name)
    for name, payload in outputs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    summary = {"schema": "imaginery.publication-metadata-build.v1", "repository_version": new_version,
        "base_commit": args.base_commit, "base_tree": args.base_tree, "implementation_hash": IMPL,
        "application_inputs_per_proof": len(inputs), "prior_cloth_task_already_complete": cloth_was_complete,
        "outputs": [record(name) for name in sorted(outputs)],
        "archive_files_replayed": restored, "next_task": NEXT,
        "remote_mutations_performed": False, "scope_guard_run_by_this_script": False,
        "hosted_ci_checked_by_this_script": False}
    path = root / summary_name
    path.write_bytes(encoded(summary))
    print(json.dumps({"repository_version": new_version, "base_commit": args.base_commit,
        "application_inputs_per_proof": len(inputs), "prepared_outputs": len(outputs),
        "summary": summary_name, "next_task": NEXT}, indent=2))


if __name__ == "__main__":
    main()

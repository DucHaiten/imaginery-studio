#!/usr/bin/env python3
"""Build a bounded actor-admission foundation milestone from measured evidence.

No network, Git object writes, commit, ref update or source mutation is performed.
Every output directory must be new. Old progress20 evidence is referenced intact.
The separate strict full-delivery builder and failed expanded plan stay unchanged.
This builder requires the original admitted five exits, an actual sequential
before/reject/after export mechanism proof and explicit retained-scope preservation.
It never qualifies the failed full retained-portrait export/reopen/native attempts.
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import shlex
import subprocess
import types
import xml.etree.ElementTree as ET

BASE_COMMIT = "7cdbd7bff1fe488fa5dc2a4eadc608b6ea11c573"
BASE_TREE = "95d085172866228d054af144e16c01687d940933"
BASE_APP = "26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c"
APP = "ef4a3b086583045b709b9bdea4d31e4fd8745c655905dd8fc81968c80e0beb7a"
TASK = "P2-ACTOR-REGION-MUTATION-01"
EVIDENCE_ID = "ACTOR-REGION-MUTATION-CURRENT"
NS = "evidence/actor-region-mutation-v051"
CONTROL = "docs/development/development_control.json"
EXECUTION = "docs/development/execution_index.json"
WORK = "docs/development/actor_region_mutation_work_index.json"
BASE_DEFAULT = "/workspace/library-files/imaginery-task-5e2d/final-exact-base-guard-stage-0aea"
ADMISSION_DEFAULT = "/workspace/library-files/imaginery-task-5e2d/actor-mutation-admission-0aea"
SCOPES = {
    "P1-ORDINARY-CURRENT": "p1",
    "INK-SHARED-CURRENT": "ink",
    "CLOTH-SURFACE-CURRENT": "cloth_surface",
    "CLOTH-NORMAL-CURRENT": "cloth_normal",
    "CPU-REPLAY-CURRENT": "portrait",
    "PORTRAIT-SURFACE-CURRENT": "portrait",
}
EXPECTED_CHANGED_FUNCTIONS = {
    "app/imaginery/actors.py": ["dispatch_actor"],
    "app/imaginery/face_performance.py": ["_target"],
    "app/imaginery/service.py": ["StudioService._call", "StudioService.call"],
    "app/imaginery/store.py": ["ProjectStore._commit"],
}
CORE = {
    "AGENTS.md", "README.md", "REPOSITORY_VERSION.json",
    "docs/development/MASTER_GOAL.md", CONTROL, EXECUTION,
    "tools/development_guard.py", "tests/test_development_guard.py",
    ".github/workflows/development-control.yml",
}
HASH_CACHE = {}
PART_BYTES = 4 * 1024 * 1024
STRICT_BUILDER_SHA256 = "c8c7293d1325d923efc07c265e551febb59fc71eff2b3f301b77a2836a0498d9"


def require(value, message):
    if not value:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text())


def canonical(path):
    name = str(path)
    p = PurePosixPath(name)
    require(not p.is_absolute() and str(p) == name and name and
            all(x not in (".", "..", ".git") for x in p.parts) and
            not any(x in name for x in ("\\", "\0", "\n", "\r")),
            "Unsafe repository path: " + name)
    return name


def identity(path):
    p = Path(path)
    require(p.is_file() and not p.is_symlink(), "Missing regular input: " + str(p))
    st = p.stat()
    key = (str(p.absolute()), st.st_ino, st.st_size, st.st_mtime_ns)
    if key not in HASH_CACHE:
        sha = hashlib.sha256()
        blob = hashlib.sha1(("blob " + str(st.st_size) + "\0").encode())
        size = 0
        with p.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                sha.update(block)
                blob.update(block)
                size += len(block)
        require(size == st.st_size and p.stat().st_mtime_ns == st.st_mtime_ns,
                "Input changed while read: " + str(p))
        HASH_CACHE[key] = {"bytes": size, "sha256": sha.hexdigest(), "git_blob_sha": blob.hexdigest()}
    return dict(HASH_CACHE[key])


def verify(path, row):
    actual = identity(path)
    for key in ("bytes", "sha256", "git_blob_sha"):
        if key in row:
            require(actual[key] == row[key], "Input identity differs: " + str(path) + " / " + key)
    return actual


def record(path, repository_path=None):
    data = identity(path)
    return {"path": repository_path or str(path), "sha256": data["sha256"], "bytes": data["bytes"]}


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def write_json(path, value):
    p = Path(path)
    require(not p.exists(), "Output already exists: " + str(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(encode(value))


def git(base, *args):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    p = subprocess.run(["git", "-C", str(base), *args], env=env, capture_output=True)
    require(p.returncode == 0, "Read-only Git command failed: " + p.stderr.decode(errors="replace"))
    return p.stdout


def git_rows(base):
    require(git(base, "rev-parse", BASE_COMMIT + "^{tree}").decode().strip() == BASE_TREE,
            "Wrong progress20 base tree")
    rows = {}
    for item in git(base, "ls-tree", "-rz", "--full-tree", BASE_COMMIT).split(b"\0"):
        if not item:
            continue
        header, name = item.split(b"\t", 1)
        mode, kind, sha = header.decode().split()
        require(kind == "blob", "Unsupported parent object type")
        rows[canonical(name.decode())] = {"path": name.decode(), "mode": mode, "type": kind, "sha": sha}
    return rows


def tree_hash(rows):
    root = {}
    for name, row in rows.items():
        node = root
        parts = PurePosixPath(name).parts
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        require(parts[-1] not in node, "Path collision: " + name)
        node[parts[-1]] = (row["mode"], row.get("sha", row.get("git_blob_sha")))

    def visit(node):
        body = bytearray()
        for name, value in sorted(node.items(), key=lambda pair: (pair[0] + ("/" if isinstance(pair[1], dict) else "")).encode()):
            mode, sha = ("40000", visit(value)) if isinstance(value, dict) else value
            body.extend(mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(sha))
        return hashlib.sha1(b"tree " + str(len(body)).encode() + b"\0" + body).hexdigest()
    return visit(root)


def functions(path):
    result = {}

    def visit(nodes, prefix=""):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                result[prefix + node.name] = ast.dump(node, include_attributes=False)
            elif isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + ".")
    visit(ast.parse(Path(path).read_text()).body)
    return result


def implementation_verification(base, candidate, basis):
    old = read(base / "evidence/progress20/final-code-basis.json")
    require(old["implementation_hash"] == BASE_APP and basis["implementation_hash"] == APP,
            "Application basis mismatch")
    oldrows = {row["path"]: row for row in old["implementation_files"]}
    newrows = {row["path"]: row for row in basis["implementation_files"]}
    require(len(oldrows) == 169 and len(newrows) == 170, "Unexpected implementation file count")
    for name, row in oldrows.items():
        verify(base / name, row)
    for name, row in newrows.items():
        verify(candidate / name, row)
    measured = hashlib.sha256(json.dumps(
        [(row["label"], row["sha256"]) for row in basis["implementation_files"]],
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    require(measured == APP, "Whole application identity differs")
    added = sorted(set(newrows) - set(oldrows))
    removed = sorted(set(oldrows) - set(newrows))
    changed = sorted(name for name in oldrows.keys() & newrows.keys() if oldrows[name]["sha256"] != newrows[name]["sha256"])
    require(changed == sorted(EXPECTED_CHANGED_FUNCTIONS) and
            added == ["app/imaginery/actor_region_admission.py"] and not removed,
            "Unexpected application delta")
    ast_rows = []
    for name, expected in EXPECTED_CHANGED_FUNCTIONS.items():
        a, b = functions(base / name), functions(candidate / name)
        modifications = sorted(k for k in a.keys() & b.keys() if a[k] != b[k])
        new = sorted(b.keys() - a.keys())
        deleted = sorted(a.keys() - b.keys())
        require(modifications == expected and not deleted and
                new == (["target_entity_id"] if name.endswith("face_performance.py") else []),
                "Unexpected function delta: " + name)
        ast_rows.append({"path": name, "old_sha256": oldrows[name]["sha256"],
                         "new_sha256": newrows[name]["sha256"], "changed_functions": modifications,
                         "added_functions": new, "removed_functions": deleted,
                         "identical_function_count": sum(a[k] == b[k] for k in a.keys() & b.keys())})
    return {"schema": "imaginery.actor-admission-source-delta.v1", "passed": True,
            "baseline_implementation_hash": BASE_APP, "candidate_implementation_hash": APP,
            "baseline_file_count": len(oldrows), "candidate_file_count": len(newrows),
            "changed_baseline_paths": changed, "added_paths": added, "removed_paths": removed,
            "unchanged_implementation_file_count": len(oldrows) - len(changed),
            "function_comparisons": ast_rows,
            "scope": "Measured source and AST inventory. Behavioral preservation is established separately by executed input comparisons, retained transactions and actual delivery; AST equality alone is not a behavior claim."}


def junit(path, expected):
    root = ET.parse(path).getroot()
    cases = root.findall(".//testcase")
    require(len(cases) == expected, "Unexpected test count: " + str(path))
    require(not root.findall(".//failure") and not root.findall(".//error") and not root.findall(".//skipped"),
            "Test receipt contains failure, error or skip: " + str(path))
    return [{"class": c.get("classname"), "name": c.get("name")} for c in cases]


def passed_report(path, label):
    d = read(path)
    require(d.get("passed") is True, label + " is not passed")
    require(d.get("candidate_implementation_hash", d.get("implementation_hash")) == APP,
            label + " has wrong current application basis")
    if "baseline_implementation_hash" in d:
        require(d["baseline_implementation_hash"] == BASE_APP, label + " has wrong baseline")
    return d


def package_inputs(root, report, include_report, extra_roots=()):
    rows = report.get("publication_inputs")
    require(isinstance(rows, list) and rows, "Missing explicit publication_inputs in " + str(include_report))
    roots = [root.resolve()] + [Path(p).resolve() for p in extra_roots]
    report_path = Path(include_report).resolve()
    report_relative = str(report_path.relative_to(roots[0]))
    found = {report_relative: {"source": report_path, "relative_path": report_relative}}
    for row in rows:
        require(isinstance(row.get("sha256"), str) and len(row["sha256"]) == 64 and
                isinstance(row.get("bytes"), int) and row["bytes"] >= 0,
                "Publication input lacks exact SHA256 and byte count")
        p = Path(row["path"])
        if not p.is_absolute():
            p = root / p
        p = p.resolve(strict=True)
        require(any(p.is_relative_to(allowed) for allowed in roots),
                "Publication input outside explicitly allowed roots: " + str(p))
        verify(p, row)
        if p.is_relative_to(roots[0]):
            relative = canonical(row.get("relative_path", str(p.relative_to(roots[0]))))
        else:
            require("relative_path" in row, "External asset lacks declared relative_path: " + str(p))
            relative = canonical(row["relative_path"])
        require(relative not in found or found[relative]["source"] == p,
                "Publication destination collision: " + relative)
        found[relative] = {"source": p, "relative_path": relative}
    return [found[name] for name in sorted(found)]


def test_support(cases):
    names = [row["name"] for row in cases if row["class"].endswith("test_actor_region_admission_v051")]
    require(len(names) == 35, "Missing the 35 admission regression cases")
    groups = {
        "unsupported_actor_mutations_reject_before_source_commit": ["test_actual_public_actor_mutations_reject_without_source_or_asset_change", "test_source_replace_cannot_bypass_region_control_ownership"],
        "asset_producing_region_changes_reject_before_file_write": ["test_unsupported_asset_producers_stop_before_input_processing_or_file_writes", "test_inferred_face_target_and_nested_speech_use_the_existing_target_resolver"],
        "unchanged_operations_and_normal_rebakes_remain_valid": ["test_unchanged_pose_and_default_deformation_keep_exact_actor_and_normals", "test_normal_rebake_and_scene_edits_keep_original_extension_consumable", "test_extension_undo_redo_retains_the_declared_reversible_path"],
        "rejected_operations_preserve_project_revision_timeline_and_assets": ["test_actual_public_actor_mutations_reject_without_source_or_asset_change", "test_source_replace_cannot_bypass_region_control_ownership", "test_unsupported_asset_producers_stop_before_input_processing_or_file_writes", "test_existing_facial_performance_cannot_change_the_extended_clock", "test_stale_revision_still_rejects_before_region_producer_admission"],
        "original_extension_still_prepares_and_exports_after_rejections": ["test_actual_public_actor_mutations_reject_without_source_or_asset_change", "test_normal_rebake_and_scene_edits_keep_original_extension_consumable"],
    }
    result = {}
    for key, prefixes in groups.items():
        for prefix in prefixes:
            require(any(n == prefix or n.startswith(prefix + "[") for n in names), "Missing scoped test: " + prefix)
        result[key] = [n for n in names if any(n == p or n.startswith(p + "[") for p in prefixes)]
    return result


def build(args):
    base, candidate, admission = map(Path, (args.base, args.candidate, args.admission))
    preservation, delivery, transitions = map(Path, (args.preservation, args.delivery, args.transitions))
    mechanism_root, policy_root = map(Path, (args.mechanism_root, args.policy_root))
    out = Path(args.output).absolute()
    require(not out.exists(), "Output directory must be new")
    require(not any(out.is_relative_to(p.absolute()) for p in (base, candidate, admission, preservation, delivery, transitions, mechanism_root, policy_root)),
            "Output cannot be within an immutable input directory")
    parent_rows = git_rows(base)
    require(tree_hash(parent_rows) == BASE_TREE, "Full parent-tree reconstruction differs")
    old_control, old_execution = read(base / CONTROL), read(base / EXECUTION)
    control = read(admission / CONTROL)
    task = next(t for t in control["tasks"] if t["id"] == TASK)
    integration = read(candidate / "integration-admission.json")
    require(integration.get("valid") is True and integration["admitted_task"] == task,
            "Formal integration admission differs")
    require(control["selected_next"] == TASK and task["status"] == "pending", "Task was not admitted")
    basis = read(candidate / "frozen-fix-basis.json")
    delta = implementation_verification(base, candidate, basis)
    fix = read(candidate / "fix-result.json")
    require(fix["implementation_hash"] == APP and fix["basis_implementation_hash"] == BASE_APP,
            "Fix result basis differs")
    verify(candidate / "frozen-fix-basis.json", {"sha256": fix["basis_sha256"]})
    require(fix["total_passed"] == 113 and fix["consumer_changes"] is False, "Unexpected fix result")
    for row in fix["files"]:
        verify(candidate / row["path"], row)
        if row["base_sha256"]:
            original = base / row["path"]
            if not original.is_file():
                original = Path(args.baseline_source) / row["path"]
            old_identity = verify(original, {"sha256": row["base_sha256"]})
            require(old_identity["git_blob_sha"] == parent_rows[row["path"]]["sha"],
                    "Fallback baseline bytes differ from exact parent tree: " + row["path"])
        else:
            require(row["path"] not in parent_rows, "New file already exists in parent")
    for row in fix["tests"] + fix["preparation_tests"]:
        verify(candidate / row["path"], row)
    tests = junit(candidate / "actor-control-final-tests.xml", 113)
    support = test_support(tests)
    require(set(task["exit_checks"]) == set(support), "Admitted checks differ")
    renderer = passed_report(delivery / "renderer-test-result.json", "Renderer regression")
    verify(delivery / "renderer-final-tests.xml", renderer["xml"])
    junit(delivery / "renderer-final-tests.xml", 46)
    actor_test_paths = [name for name in shlex.split(fix["verification_command"])
                        if name.startswith("tests/") and name.endswith(".py")]
    renderer_test_paths = renderer["scope"]
    require(len(actor_test_paths) == 7 and len(renderer_test_paths) == 4,
            "Executed test source scope differs")
    test_sources = []
    for name in sorted(set(actor_test_paths + renderer_test_paths)):
        canonical(name)
        ids = identity(candidate / name)
        if name in parent_rows:
            require(ids["git_blob_sha"] == parent_rows[name]["sha"],
                    "Executed existing test source differs from published baseline: " + name)
        else:
            require(any(row["path"] == name and row["sha256"] == ids["sha256"] for row in fix["files"]),
                    "Executed new test source is not in the frozen fix: " + name)
        test_sources.append({"path": name, "sha256": ids["sha256"], "bytes": ids["bytes"]})
    comparison = passed_report(preservation / "comparison.json", "Consumer preservation")
    closure = passed_report(preservation / "consumer-closure.json", "Consumer closure")
    blocked_path = delivery / "portrait/blocked-delivery-result.json"
    blocked = read(blocked_path)
    require(blocked.get("schema") == "imaginery.actor-control-current-delivery-blocked.v2" and
            blocked.get("passed") is False and blocked.get("implementation_hash") == APP and
            blocked["failure_count"] == 4 and len(blocked["export_attempts"]) == 4,
            "The actual failed full-portrait delivery record is missing or differs")
    unqualified_fields = ["studio_service_export_succeeded", "production_exporter_succeeded",
        "current_glb_qualified", "current_six_clock_glb_consumers_qualified",
        "current_portable_reopen_qualified", "current_native_png_exr_pair_qualified",
        "visual_acceptance_claimed", "historical_reviews_relabelled", "successful_final_result_created"]
    require(all(blocked.get(key) is False for key in unqualified_fields),
            "Full retained portrait delivery must remain explicitly unqualified")
    require(len(blocked["sample_times"]) == 6 and blocked.get("completed_checks") and
            all(value is True for value in blocked["completed_checks"].values()),
            "Measured retained rejection and six prepared states are incomplete")
    require(blocked["renderer_test_count"] == 46 and blocked["separate_actor_test_count"] == 113,
            "Blocked-delivery test basis differs")
    for attempt in blocked["export_attempts"]:
        verify(attempt["receipt"]["path"], attempt["receipt"])
    verify(blocked["source_transition"]["path"], blocked["source_transition"])
    retained_rejection = read(blocked["source_transition"]["path"])
    require(retained_rejection.get("passed") is True and retained_rejection.get("checks") and
            all(value is True for value in retained_rejection["checks"].values()),
            "Actual retained portrait rejection did not preserve its declared invariants")
    mechanism_path = mechanism_root / args.mechanism_report
    mechanism = passed_report(mechanism_path, "Sequential actor-region export mechanism")
    mechanism_checks = {
        "candidate_implementation_unchanged", "same_production_extended_fixture_created",
        "public_animated_export_before_rejections_succeeded", "actual_public_unsupported_mutations_rejected",
        "source_revision_history_redo_timeline_and_all_files_unchanged_by_rejections",
        "original_extension_and_normal_correction_valid_after_rejections",
        "native_preparation_after_rejections_succeeded_at_all_declared_times",
        "public_animated_export_after_rejections_succeeded",
        "before_independent_geometry_skin_normals_morph_animation_and_materials_passed",
        "after_independent_geometry_skin_normals_morph_animation_and_materials_passed",
        "decoded_before_after_geometry_materials_and_animation_exact",
        "source_and_history_unchanged_after_consumers", "original_declared_dependency_closure_unchanged",
        "first_strict_document_assertion_failure_preserved",
    }
    require(mechanism.get("schema") == "imaginery.actor-region-atomic-export.v1" and
            set(mechanism.get("checks", {})) == mechanism_checks and
            all(value is True for value in mechanism["checks"].values()) and
            mechanism["task_id"] == TASK and mechanism["rejection_count"] == 10 and
            len(mechanism["sample_times_seconds"]) == 5 and
            mechanism["visual_acceptance_claimed"] is False and
            mechanism["historical_reviews_relabelled"] is False and
            mechanism["large_portrait_delivery_passed"] is False,
            "Actual sequential mechanism scenario is incomplete")
    exports = mechanism["exports"]
    require(exports["studio_service_export_succeeded"] is True and exports["byte_equal"] is False and
            exports["binary_chunk_equal"] is True and exports["decoded_geometry_materials_animation_equal"] is True,
            "Mechanism export scope or byte-equality disclosure differs")
    for key in ("before", "after", "metadata_equivalence"):
        verify(exports[key]["path"], exports[key])
    metadata_equivalence = read(exports["metadata_equivalence"]["path"])
    require(metadata_equivalence["passed"] is True and metadata_equivalence["byte_equal"] is False and
            metadata_equivalence["full_raw_json_equal"] is False and
            all(value is True for value in metadata_equivalence["checks"].values()) and
            metadata_equivalence["checks"]["exactly_six_original_document_differences_disclosed"] is True,
            "Six actual GLB metadata differences lack their specific equivalence proof")
    prepared_comparison = read(mechanism_root / "receipts/prepared-snapshot-comparison.json")
    require(prepared_comparison["passed"] is True and len(prepared_comparison["samples"]) == 5 and
            all(row["every_remaining_prepared_field_exact"] is True and
                row["exact_differences"] == [{"path": "$.actor_geometry_results[0].cache_hit", "before": False, "after": True}]
                for row in prepared_comparison["samples"]),
            "Prepared fixture comparison differs beyond the verified cache-hit telemetry")
    policy_path = policy_root / "policy-scope-review.json"
    policy = read(policy_path)
    require(policy.get("bounded_mechanism_interpretation_permitted") is True and
            policy.get("sequential_fixture_proof_required") is True and
            policy.get("candidate_implementation_hash", policy.get("implementation_hash")) == APP,
            "Policy review does not authorize this bounded interpretation on the current basis")
    verify(args.strict_builder, {"sha256": STRICT_BUILDER_SHA256})
    transaction = passed_report(transitions / args.transition_report, "Retained source transactions")
    require(closure.get("checks") and all(v is True for v in closure["checks"].values()),
            "Consumer source closure contains an unpassed check")
    require(set(transaction["scopes"]) == {"p1", "ink", "cloth_surface", "cloth_normals"} and
            transaction["ordinary_successful_operations"] == 12 and
            transaction["source_and_assets_preserved_after_undo"] is True and
            all(row.get("passed") is True for row in transaction["results"]),
            "Retained source transaction scope is incomplete")
    prior_publication = read(args.previous_publication)
    require(prior_publication["commit"] == BASE_COMMIT and prior_publication["tree"] == BASE_TREE and
            prior_publication["application_hash"] == BASE_APP and prior_publication["ref_verified"] is True and
            len(prior_publication["workflow_runs"]) == 3 and
            all(run["conclusion"] == "success" for run in prior_publication["workflow_runs"]),
            "Progress20 publication/CI receipt is incomplete")
    require(comparison["source_count"] == 5 and comparison["sample_count"] == 10,
            "Finite consumer scope is incomplete")
    sources = {r["source_id"]: r for r in comparison["sources"]}
    require(set(sources) == {"p1", "ink", "cloth_surface", "cloth_normal", "portrait"} and
            all(r.get("passed") is True for r in sources.values()), "Missing exact consumer scope")
    packages = [
        (preservation, "preservation", package_inputs(preservation, comparison, preservation / "comparison.json")),
        (delivery, "delivery", package_inputs(delivery, blocked, blocked_path, [args.delivery_data])),
        (transitions, "source-transitions", package_inputs(transitions, transaction, transitions / args.transition_report)),
        (mechanism_root, "mechanism", package_inputs(mechanism_root, mechanism, mechanism_path)),
        (policy_root, "policy", package_inputs(policy_root, policy, policy_path)),
    ]
    # The closure is an independent actual report and must be bound explicitly.
    packages[0][2].append({"source": preservation / "consumer-closure.json", "relative_path": "consumer-closure.json"})
    for ev in old_control["evidence"]:
        verify(base / ev["path"], ev)
        for row in ev["inputs"]:
            verify(base / row["path"], row)
    if args.check_only:
        print(json.dumps({"ready": True, "implementation_hash": APP, "source_count": 5,
                          "sample_count": 10, "actor_tests": 113, "renderer_tests": 46}))
        return
    out.mkdir(parents=True)
    files = out / "files"
    files.mkdir()
    outputs = {}
    output_paths = {}
    large_artifacts = {}

    def put(source, name, reference_only=False):
        name = canonical(name)
        dest = files / name
        source_identity = identity(source)
        if source_identity["bytes"] > PART_BYTES and name.startswith(NS + "/"):
            if name in large_artifacts:
                require(large_artifacts[name]["sha256"] == source_identity["sha256"],
                        "Conflicting transported artifact: " + name)
            else:
                large_artifacts[name] = {"path": name, "local_path": str(Path(source).resolve()),
                                         **source_identity}
            return {"path": name, "sha256": source_identity["sha256"], "bytes": source_identity["bytes"]}
        if name in outputs:
            require(identity(source)["sha256"] == outputs[name]["sha256"], "Conflicting copy: " + name)
            return outputs[name]
        if reference_only:
            require(Path(source).resolve().is_relative_to(Path(args.delivery_data).resolve()),
                    "Reference-only evidence is outside the explicit delivery asset root")
            output_paths[name] = Path(source).resolve()
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            mode = parent_rows.get(name, {}).get("mode", "100644")
            dest.chmod(0o755 if mode == "100755" else 0o644)
            output_paths[name] = dest
        outputs[name] = record(output_paths[name], name)
        return outputs[name]

    def emit(name, value):
        name = canonical(name)
        write_json(files / name, value)
        output_paths[name] = files / name
        outputs[name] = record(files / name, name)
        return outputs[name]

    def textfile(name, text):
        name = canonical(name)
        p = files / name
        require(not p.exists(), "Duplicate text output")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        output_paths[name] = p
        outputs[name] = record(p, name)
        return outputs[name]

    for row in fix["files"]:
        put(candidate / row["path"], row["path"])
    for name in ["fix-result.json", "frozen-fix-basis.json", "actor-region-mutation-fix.patch",
                 "actor-control-final-tests.xml", "actor-control-tests.xml", "actor-control-regression.xml",
                 "ink-runtime-restoration.json", "integration-admission.json", "work-plan.json"]:
        put(candidate / name, NS + "/fix/" + name)
    for name in ["renderer-test-result.json", "renderer-final-tests.xml", "renderer-tests.xml",
                 "curve-runtime-restoration.json", "logs/renderer-final-tests.log", "logs/renderer-tests.log"]:
        put(delivery / name, NS + "/delivery/" + name)
    for root, prefix, paths in packages:
        for row in paths:
            path = row["source"]
            external_asset = path.resolve().is_relative_to(Path(args.delivery_data).resolve())
            put(path, NS + "/" + prefix + "/" + row["relative_path"], reference_only=external_asset)
    for name in [CONTROL, EXECUTION, WORK]:
        put(admission / name, NS + "/admission/" + name)
    put(admission / task["selection_evidence"], task["selection_evidence"])
    put(__file__, NS + "/tools/build_progress21_mechanism.py")
    strict_builder_ref = put(args.strict_builder, NS + "/preparation/build_progress21_full_delivery.py")
    prior_publication_ref = put(args.previous_publication, NS + "/publication-history/progress20-published.json")
    blocked_ref = outputs[NS + "/delivery/portrait/blocked-delivery-result.json"]
    mechanism_ref = outputs[NS + "/mechanism/" + args.mechanism_report]
    policy_ref = outputs[NS + "/policy/policy-scope-review.json"]
    mechanism_details = {
        "scope": "Small original-production extended fixture only", "evidence": mechanism_ref,
        "checks": copy.deepcopy(mechanism["checks"]), "rejected_public_operations": 10,
        "successful_public_animated_exports": 2, "sample_times_seconds": mechanism["sample_times_seconds"],
        "export_route": exports["route"], "full_glb_files_byte_equal": False,
        "entire_binary_chunks_and_decoded_geometry_materials_animation_equal": True,
        "individually_verified_metadata_difference_count": 6,
        "metadata_equivalence": outputs[NS + "/mechanism/receipts/metadata-alias-equivalence.json"],
        "prepared_snapshot_difference": "Only actor_geometry_results[0].cache_hit changes from false to true at each of the five clocks; every remaining prepared field is exact.",
        "prepared_snapshot_comparison": outputs[NS + "/mechanism/receipts/prepared-snapshot-comparison.json"],
        "first_strict_assertions_retained": True,
        "large_retained_portrait_delivery_passed": False,
        "limitations": copy.deepcopy(mechanism["limitations"]),
    }
    full_delivery_status = {
        "scope": "New full retained portrait delivery on the current application in this environment",
        "status": "blocked", "passed": False, "failure_count": 4, "evidence": blocked_ref,
        "studio_service_export_succeeded": False, "direct_production_export_succeeded": False,
        "current_full_portrait_glb_qualified": False,
        "current_full_portrait_portable_reopen_qualified": False,
        "current_full_portrait_native_png_exr_pair_qualified": False,
        "missing_qualification": copy.deepcopy(blocked["missing_qualification"]),
        "historical_deliveries_remain_at_their_original_bases": True,
    }
    plan_decision_ref = emit(NS + "/validation-scope-decision.json", {
        "schema": "imaginery.actor-region-mechanism-validation-plan.v1",
        "implementation_hash": APP, "task_id": TASK,
        "formal_admission": outputs[NS + "/fix/integration-admission.json"],
        "original_admitted_exit_checks": list(task["exit_checks"]),
        "admitted_exit_checks_changed": False, "policy_scope_review": policy_ref,
        "strict_full_delivery_builder_preserved": strict_builder_ref,
        "strict_full_delivery_plan_completed": False,
        "strict_full_delivery_attempts": full_delivery_status,
        "actual_sequential_mechanism_evidence": mechanism_ref,
        "actual_mechanism_scope_and_differences": mechanism_details,
        "basis_for_bounded_completion": "The admitted task qualifies atomic extended-actor source admission. Its original five exits are supported by the current scoped tests, actual retained-portrait rejection and preparation, and a sequential extended-fixture before/reject/after animated export through the public service with independent consumers. The policy review cites the exact relevant clauses. The unsuccessful additional full-portrait export/reopen/native plan stays unsuccessful.",
        "six_retained_scope_basis": "Explicit finite preservation inference from measured equal complete retained inputs and unchanged relevant consumer code, with original raw measurements and reviews unmodified. No original qualification rerun or current image review is claimed.",
        "new_full_portrait_delivery_claim": False, "new_appearance_claim": False,
        "full_P2_complete": False, "product_accepted": False,
    })
    transport_ref = None
    if large_artifacts:
        helper_path = Path(args.transport_tool)
        helper_identity = identity(helper_path)
        historical_helper = "evidence/progress20/tools/publication/stream_evidence.py"
        require(helper_identity["git_blob_sha"] == parent_rows[historical_helper]["sha"],
                "Multipart helper differs from the unchanged progress20 implementation")
        helper_ref = put(helper_path, NS + "/tools/stream_evidence.py")
        helper = types.ModuleType("progress20_lossless_transport")
        helper.__file__ = str(helper_path)
        exec(compile(helper_path.read_bytes(), str(helper_path), "exec"), helper.__dict__)
        transport_directory = Path(args.transport_root).absolute() / out.name
        require(not transport_directory.exists(), "Transport destination must be new")
        transport_directory.mkdir(parents=True)
        selection = {"roots": [], "files": [
            {"path": row["path"], "source": {"type": "file", "path": row["local_path"]},
             "sha256": row["sha256"], "size": row["bytes"]}
            for row in sorted(large_artifacts.values(), key=lambda r: r["path"])]}
        plan = helper.inventory(selection)
        archive_index = helper.pack(plan, transport_directory / "archive", PART_BYTES, 6)
        decoded_manifest = helper.verify(transport_directory / "archive/index.json")
        require(decoded_manifest == helper.manifest_from_plan(plan),
                "Authenticated decoded transport differs from selected original artifacts")
        manifest_name = NS + "/transport/original-artifact-manifest.json"
        helper.write_json(files / manifest_name, decoded_manifest)
        outputs[manifest_name] = record(files / manifest_name, manifest_name)
        output_paths[manifest_name] = files / manifest_name
        manifest_ref = outputs[manifest_name]
        require(manifest_ref["sha256"] == archive_index["manifest_sha256"],
                "External restore manifest bytes differ from the authenticated ZIP manifest")
        plan_ref = emit(NS + "/transport/source-inventory.json", plan)
        for path in sorted((transport_directory / "archive").iterdir()):
            path.chmod(0o644)
            require(path.stat().st_size <= PART_BYTES, "Transport part exceeds the upload bound")
            name = NS + "/transport/archive/" + path.name
            outputs[name] = record(path, name)
            output_paths[name] = path
        transport_ref = emit(NS + "/transport/verification.json", {
            "schema": "imaginery.current-delivery-multipart-verification.v1", "verified": True,
            "all_part_bytes_verified": True, "all_payload_bytes_verified": True,
            "index": outputs[NS + "/transport/archive/index.json"],
            "original_artifact_manifest": manifest_ref, "source_inventory": plan_ref,
            "manifest_sha256": archive_index["manifest_sha256"],
            "archive_sha256": archive_index["sha256"], "archive_bytes": archive_index["size"],
            "part_count": len(archive_index["parts"]), "part_limit_bytes": PART_BYTES,
            "logical_original_bytes": plan["summary"]["source_bytes"],
            "unique_original_bytes": plan["summary"]["unique_payload_bytes"],
            "verified_original_files": plan["summary"]["files"],
            "original_files_unchanged": True, "exact_zip_membership_and_every_decompressed_payload_verified": True,
            "full_filesystem_restore_performed": False, "unchanged_pack_verify_restore_tool": helper_ref,
            "scope": "Only new delivery artifacts larger than 4 MiB. The existing progress20 archive is not repacked. The unchanged verifier authenticates every part, full archive, member set and complete decoded original file SHA256 and size."})
        textfile(NS + "/transport/README.md",
            "# Exact current delivery artifacts\n\n"
            "New artifacts larger than 4 MiB are stored using the unchanged progress20 content-addressed multipart ZIP format. "
            "The original GLB, portable ZIP and any large image files remain unchanged at their recorded local source paths. "
            "The archive manifest maps each exact original file path, SHA256, byte size and mode; parts are at most 4 MiB. "
            "verification.json records actual authentication of every part and complete decoded payload.\n\n"
            "To verify the retained transport from a repository checkout, run:\n\n"
            "python " + NS + "/tools/stream_evidence.py verify " + NS + "/transport/archive/index.json\n\n"
            "To restore byte-identical files into a new destination directory, run:\n\n"
            "python " + NS + "/tools/stream_evidence.py restore " + NS + "/transport/archive/index.json /absolute/new/destination\n\n"
            "The restore command refuses an existing destination and verifies restored file hashes and modes. "
            "The original filenames appear beneath that destination using their manifest paths.\n")
    delta_ref = emit(NS + "/source-delta.json", delta)
    test_ref = emit(NS + "/test-support.json", {
        "schema": "imaginery.actor-region-admission-test-support.v1", "implementation_hash": APP,
        "passed": True, "tests": 113, "admission_tests": 35, "renderer_tests": 46,
        "actor_xml": outputs[NS + "/fix/actor-control-final-tests.xml"],
        "renderer_xml": outputs[NS + "/delivery/renderer-final-tests.xml"],
        "executed_test_sources": test_sources,
        "named_exit_support": support, "actual_testcases": tests})
    all_new_inputs = sorted((copy.deepcopy(row) for name, row in outputs.items() if name.startswith(NS + "/")), key=lambda r: r["path"])
    new_file_map = {row["path"]: row for row in fix["files"]}
    app_inputs = [{"path": r["path"], "sha256": r["sha256"]} for r in basis["implementation_files"]]

    def merge_inputs(*groups):
        merged = {}
        for group in groups:
            for row in group:
                name = canonical(row["path"])
                digest = row["sha256"]
                require(name not in merged or merged[name]["sha256"] == digest, "Conflicting bound input: " + name)
                merged[name] = {"path": name, "sha256": digest}
        return [merged[name] for name in sorted(merged)]

    proofs, task_results, registries = {}, {}, []
    scope_support = {
        "p1": "The exact retained authored room and all declared dependencies yield equal complete observation and native scene inputs. Original construction, edit, diagnosis, continuation and two actual review records remain unchanged. Actual current retained-source transactions additionally preserve unrelated edits.",
        "ink": "The retained editable object, surface data, paint and complete consumer inputs are equal; Ink and shared geometry consumers are unchanged. Original Ink delivery and actual review records remain bound. Current retained-source transactions pass.",
        "cloth_surface": "The retained cloth source, metric charts, paint, geometry, complete observation inputs and actual native scene arrays are equal. Original causal repair, GLB, portable and actual multi-view review records remain bound. Current retained-source transactions pass.",
        "cloth_normal": "The retained final cloth source and normal policy yield equal geometry, materials, complete observation inputs and native scene arrays. Original repair, GLB, portable and actual review records remain bound. Current retained-source transactions pass.",
        "portrait": "The exact retained portrait and dependencies yield equal consumer fingerprints at all six retained clocks. Consumer closure is checked independently, and actual current retained-portrait rejection preserves source and dependencies before all six preparations. Original repair, GLB, portable, native and image-review records remain at their original basis. Their finite validity on the admission-only change is an explicit input-and-code preservation inference. Four new full-portrait export attempts were stopped by the host; no fresh full-portrait GLB, portable reopen, native PNG/EXR pair or image review is qualified. The separately measured small extended-fixture export proves the admitted rejection mechanism only.",
    }
    for old_ev in old_control["evidence"]:
        if old_ev["id"] not in SCOPES:
            registries.append(copy.deepcopy(old_ev))
            continue
        old_proof = read(base / old_ev["path"])
        require(all(v is True for v in old_proof["results"].values()), "Prior scoped proof was not complete")
        scope = SCOPES[old_ev["id"]]
        old_inputs = copy.deepcopy(old_ev["inputs"])
        for row in old_inputs:
            if row["path"] in new_file_map:
                row["sha256"] = new_file_map[row["path"]]["sha256"]
        inputs = merge_inputs(old_inputs, app_inputs, test_sources, all_new_inputs,
                              [record(base / old_ev["path"], old_ev["path"])])
        name = NS + "/proofs/" + PurePosixPath(old_ev["path"]).name
        results = dict(old_proof["results"])
        review_preservation = {
            "historical_review_records": old_proof.get("actual_reviews", []),
            "historical_implementation_hash": BASE_APP,
            "historical_review_bytes_unchanged": True,
            "new_image_review_performed": False,
            "validity_basis": "The original finite authored states and review outcomes remain evidence for this bounded operational change because their complete measured consumer inputs are equal and relevant consumer code is unchanged. This is an explicit preservation inference, not a new review or a full qualification rerun.",
        }
        proof = {"schema": "imaginery.current-application-preservation-qualification.v1",
                 "id": old_ev["id"], "task_id": old_proof["task_id"], "basis_kind": "application",
                 "implementation_hash": APP, "covers": old_ev["covers"], "inputs": inputs,
                 "results": results,
                 "qualification_mode": "retained finite qualification with measured current input and consumer preservation",
                 "new_original_qualification_rerun_performed": False,
                 "prior_qualification": record(base / old_ev["path"], old_ev["path"]),
                 "prior_implementation_hash": BASE_APP,
                 "finite_source_id": scope,
                 "current_input_comparison": outputs[NS + "/preservation/comparison.json"],
                 "current_consumer_closure": outputs[NS + "/preservation/consumer-closure.json"],
                 "current_source_delta": delta_ref, "current_admission_tests": test_ref,
                 "current_source_transactions": outputs[NS + "/source-transitions/" + args.transition_report],
                 "current_full_portrait_delivery": copy.deepcopy(full_delivery_status),
                 "current_sequential_admission_mechanism": mechanism_ref,
                 "mechanism_scope_and_differences": mechanism_details,
                 "validation_scope_decision": plan_decision_ref,
                 "policy_scope_review": policy_ref,
                 "current_delivery_artifact_transport": transport_ref,
                 "current_renderer_regressions": outputs[NS + "/delivery/renderer-test-result.json"],
                 "current_code_basis": outputs[NS + "/fix/frozen-fix-basis.json"],
                 "original_numeric_source": old_proof.get("numeric_source"),
                 "original_complete_raw_archive": old_proof.get("complete_raw_archive"),
                 "review_preservation": review_preservation,
                 "named_check_support": {key: {"prior_result": value, "prior_result_pointer": "/results/" + key,
                    "current_preservation_passed": True,
                    "evidence_mode": "original measured result with current finite input-and-code preservation inference",
                    "original_check_rerun_claimed": False, "explanation": scope_support[scope]}
                    for key, value in results.items()},
                 "scope": scope_support[scope], "new_appearance_claim": False,
                 "historical_evidence_rewritten": False, "full_P2_complete": False, "product_accepted": False}
        if old_ev["id"] == "CPU-REPLAY-CURRENT":
            proof["scope"] += " CPU packet width, batch scheduling and seed/sample logic are unchanged, and all 46 current native EXR and renderer regression cases pass. Original same-basis replay evidence is preserved through the stated finite input-and-code inference; no new full-portrait original/portable PNG/EXR comparison succeeded. This does not close the P6 phase exit."
        ref = emit(name, proof)
        new_ev = copy.deepcopy(old_ev)
        new_ev.update(path=name, sha256=ref["sha256"], implementation_hash=APP, inputs=inputs)
        registries.append(new_ev)
        proofs[old_proof["task_id"]] = ref
        task_results[old_proof["task_id"]] = results

    fix_inputs = merge_inputs(app_inputs, test_sources, all_new_inputs,
                             [{"path": r["path"], "sha256": r["sha256"]} for r in fix["files"]])
    fix_results = {key: True for key in task["exit_checks"]}
    fix_proof = {"schema": "imaginery.actor-region-mutation-qualification.v1", "id": EVIDENCE_ID,
                 "task_id": TASK, "basis_kind": "application", "implementation_hash": APP,
                 "covers": [TASK], "inputs": fix_inputs, "results": fix_results,
                 "named_check_support": {key: {"tests": support[key], "test_receipt": test_ref,
                    "actual_retained_source_rejection_and_preparation": blocked_ref,
                    "actual_sequential_extended_fixture_export": mechanism_ref}
                    for key in task["exit_checks"]},
                 "source_admission": outputs[NS + "/fix/fix-result.json"],
                 "formal_integration_admission": outputs[NS + "/fix/integration-admission.json"],
                 "retained_scopes_preserved": outputs[NS + "/preservation/comparison.json"],
                 "consumer_closure": outputs[NS + "/preservation/consumer-closure.json"],
                 "sequential_public_service_export_mechanism": mechanism_ref,
                 "mechanism_scope_and_differences": mechanism_details,
                 "current_full_portrait_delivery": copy.deepcopy(full_delivery_status),
                 "validation_scope_decision": plan_decision_ref,
                 "policy_scope_review": policy_ref,
                 "current_delivery_artifact_transport": transport_ref,
                 "source_transactions": outputs[NS + "/source-transitions/" + args.transition_report],
                 "scope": task["finite_scope"], "residual_limits": fix["residual_limits"][:2],
                 "new_appearance_claim": False, "historical_evidence_rewritten": False,
                 "full_P2_complete": False, "product_accepted": False}
    fix_ref = emit(NS + "/proofs/actor-region-mutation-qualification.json", fix_proof)
    proofs[TASK], task_results[TASK] = fix_ref, fix_results
    registries.append({"id": EVIDENCE_ID, "path": fix_ref["path"], "sha256": fix_ref["sha256"],
                       "basis_kind": "application", "implementation_hash": APP, "covers": [TASK],
                       "inputs": fix_inputs, "checks": [{"name": name, "pointer": "/results/" + name,
                                                          "equals": True} for name in task["exit_checks"]]})
    hair = next(t for t in control["tasks"] if t["id"] == "P2-PORTRAIT-HAIR-01")
    decision = {"schema": "imaginery.actor-region-mutation-publication-decision.v1",
                "repository_version": "v0.5.1-progress.21", "previous_published_commit": BASE_COMMIT,
                "previous_published_tree": BASE_TREE, "implementation_hash": APP,
                "previous_publication_receipt": prior_publication_ref,
                "completed_task": TASK, "original_six_check_count": 30,
                "original_six_scope_preservation_proofs": {k: v for k, v in proofs.items() if k != TASK},
                "new_task_proof": fix_ref, "actor_tests": 113, "renderer_tests": 46,
                "retained_source_count": 5, "retained_clock_sample_count": 10,
                "publication_mode": "bounded source-admission foundation milestone under the original five-exit mechanism contract",
                "old_review_validity": "Retained finite authored states have measured equal complete consumer inputs and unchanged relevant consumers. The six new wrappers state the preservation inference explicitly and bind original proofs and reviews without changing them.",
                "current_sequential_admission_mechanism": mechanism_ref,
                "mechanism_scope_and_differences": mechanism_details,
                "current_full_portrait_delivery": copy.deepcopy(full_delivery_status),
                "validation_scope_decision": plan_decision_ref,
                "policy_scope_review": policy_ref,
                "current_delivery_artifact_transport": transport_ref,
                "historical_evidence_rewritten": False, "new_image_review_claim": False,
                "new_appearance_claim": False, "full_P1_complete": True,
                "full_P2_complete": False, "product_accepted": False,
                "selected_next": hair["id"], "next_reason": hair["reason"],
                "hair_implementation_started": False, "publication_state": "prepared_for_publication"}
    decision_ref = emit(NS + "/qualification-decision.json", decision)
    for t in control["tasks"]:
        if t["id"] in proofs:
            if "completion" in t:
                t.setdefault("completion_history", []).append(copy.deepcopy(t["completion"]))
            t["completion"] = {"implementation_hash": APP, "proof": proofs[t["id"]],
                               "results": task_results[t["id"]],
                               "qualification_mode": "bounded sequential mechanism qualification" if t["id"] == TASK else "finite current preservation inference for original qualification"}
        if t["id"] == TASK:
            t["status"] = "completed"
            t["evidence"] = [EVIDENCE_ID]
    control.update(basis_commit=BASE_COMMIT, implementation_hash=APP, evidence=registries,
                   selected_next=hair["id"], active_phase=old_control["active_phase"],
                   active_slice=old_control["active_slice"], active_work_index=CONTROL)
    control["publication"] = {"completed_tasks": [TASK], "shared_evidence_path": NS + "/",
        "scope_explanation": "The original five-exit actor-region source-integrity task is completed by current tests, retained-source rejection and an actual sequential small-fixture export mechanism. Six previous scopes have explicit current finite preservation inferences. Four failed full-portrait export attempts and the uncompleted expanded plan remain retained. No progress20 raw evidence, source archive or original review is modified."}
    control.setdefault("reconciliation_history", []).append({"prior_published_commit": BASE_COMMIT,
        "prior_implementation_hash": BASE_APP, "current_implementation_hash": APP,
        "decision": decision_ref, "historical_wrapper_files_unchanged": True,
        "replaced_current_application_entries": [{k: ev[k] for k in ("id", "path", "sha256", "implementation_hash", "covers")}
                                                   for ev in old_control["evidence"] if ev["id"] in SCOPES]})
    emit(CONTROL, control)
    work = read(admission / WORK)
    work.update(state="completed", implementation_hash=APP, completion=fix_ref, results=fix_results,
                source_delta=delta_ref, scoped_test_support=test_ref, preservation_proofs=proofs,
                qualification_decision=decision_ref, selected_next=hair["id"], new_appearance_claim=False)
    emit(WORK, work)
    execution = copy.deepcopy(old_execution)
    execution.setdefault("published_update_history", {})["v0.5.1-progress.20"] = copy.deepcopy(old_execution["current_update"])
    execution.setdefault("verification_history", []).append(copy.deepcopy(old_execution["verification"]))
    execution.setdefault("native_checkpoint_history", []).append(copy.deepcopy(old_execution["native_checkpoint"]))
    execution.setdefault("current_diagnosis_checkpoint_history", []).append(copy.deepcopy(old_execution["current_diagnosis_checkpoint"]))
    execution.update(date="2026-11-24", repository_progress_version="v0.5.1-progress.21",
        active_phase=control["active_phase"], active_slice=control["active_slice"], active_work_index=CONTROL,
        full_P1_complete=True, full_P2_complete=False, product_accepted=False, upstream_checked=BASE_COMMIT,
        next_task_ids=[hair["id"]], next_dependency_ready_work=[hair["id"] + ": " + hair["reason"]],
        previous_published_update={"version": "v0.5.1-progress.20", "commit": BASE_COMMIT,
            "tree": BASE_TREE, "application_implementation_hash": BASE_APP},
        current_update={"version": "v0.5.1-progress.21", "publication_state": "prepared_for_publication",
            "previous_published_commit": BASE_COMMIT, "application_changed": True, "application_version": "0.5.1",
            "implementation_hash": APP, "scope": "extended_actor_admission_mechanism_and_finite_retained_scope_preservation",
            "decision": decision_ref["path"], "decision_sha256": decision_ref["sha256"],
            "historical_evidence_rewritten": False, "new_appearance_claim": False, "product_accepted": False,
            "published_commit_sha": None,
            "publication_record": "Prepared local overlay. Exact parent, unchanged guard, target tree and hosted CI are checked separately at publication."},
        verification={"implementation_hash": APP, "proofs": proofs, "task_results": task_results,
            "qualification_mode": "113 current actor/regression cases including 35 admission cases, 46 renderer cases, exact finite input preservation, actual retained transactions and sequential small extended-fixture before/reject/after export",
            "current_sequential_mechanism": mechanism_ref,
            "current_full_portrait_delivery": copy.deepcopy(full_delivery_status),
            "validation_scope_decision": plan_decision_ref,
            "historical_actual_reviews": old_execution["verification"].get("actual_reviews"),
            "current_actual_image_review_performed": False, "new_appearance_claim": False},
        native_checkpoint={"implementation_hash": APP,
            "current_retained_rejection_and_six_preparations": blocked_ref,
            "current_sequential_mechanism_export": mechanism_ref,
            "current_full_portrait_delivery": copy.deepcopy(full_delivery_status),
            "complete_input_preservation": outputs[NS + "/preservation/comparison.json"],
            "retained_original_reviews": old_execution["verification"].get("actual_reviews"), "product_accepted": False},
        current_diagnosis_checkpoint={"state": "actor_region_source_admission_complete_pending_retained_hair_diagnosis",
            "implementation_hash": APP, "fix_task": TASK, "qualification": fix_ref,
            "next_selection": hair["id"], "selection_evidence": old_execution["current_diagnosis_checkpoint"]["selection_evidence"],
            "hair_implementation_started": False},
        completed_publication_tasks=[TASK], completed_in_current_publication=[TASK],
        completed_in_slice=["Atomic admission of unsupported extended-actor mutations before source or producer file writes, with a sequential small-fixture export before and after public rejections.",
                            "Current finite input-and-code preservation inference for all six previous qualification scopes; fresh full-portrait delivery remains blocked."])
    findings = ["A retained region extension could accept a changed actor control and leave a source rejected by its own consumer; shared commit admission now rejects that transaction.",
                "Unsupported actor and facial asset producers are rejected before file creation; unchanged controls, scene edits, normal rebakes and extension undo/redo remain supported.",
                "The exact 170-file application passes 113 scoped tests and 46 renderer regressions.",
                "Five retained sources and ten clock samples preserve complete measured consumer inputs. Original reviews keep their original implementation identities.",
                "An actual small extended fixture is exported through StudioService before and after public unsupported mutations are rejected; independent decoded consumers compare its unchanged animated geometry and materials.",
                "The real retained portrait rejection and all six preparations pass. Four full-portrait GLB attempts were host-killed; no current full-portrait GLB, fresh portable reopen or native PNG/EXR pair is qualified.",
                "The original central forehead fringe finding continues to select P2-PORTRAIT-HAIR-01. Full P2 and product acceptance remain open."]
    execution["findings_in_current_attempt"] = findings
    execution["current_development_findings"] = findings
    execution["bounded_qualification"]["current_milestone_scope"] = execution["current_update"]["scope"]
    execution["bounded_qualification"]["current_milestone_decision"] = decision_ref["path"]
    execution.setdefault("infrastructure_followup_history", []).append(copy.deepcopy(old_execution["infrastructure_followup"]))
    execution["infrastructure_followup"] = {
        "previous_published_commit": BASE_COMMIT, "previous_publication_receipt": prior_publication_ref,
        "previous_hosted_workflow_count": 3, "previous_hosted_workflows_all_succeeded": True,
        "next_application_task": hair["id"],
        "status": "Progress20 hosted checks passed. Progress21 hosted checks await its resulting commit."}
    execution["open_obligations"] = [
        "The bounded actor-region source-admission mechanism is qualified under its original five exits. The actual large retained-portrait export remains blocked in this environment after four host-killed attempts; fresh full-portrait GLB, portable reopen and native PNG/EXR comparison remain unqualified.",
        "The retained hair task remains selected, and the original P2, P3, P6 and product exits stay open. Historical qualified deliveries and reviews retain their original implementation identities.",
    ] + old_execution["open_obligations"][1:]
    emit(EXECUTION, execution)
    version = read(base / "REPOSITORY_VERSION.json")
    version.update(repository_version="v0.5.1-progress.21", progress_sequence=21, date="2026-11-24",
                   change_scope="extended_actor_admission_mechanism_and_finite_retained_scope_preservation",
                   application_implementation_hash=APP, previous_published_commit=BASE_COMMIT,
                   summary=findings, application_changed=True, qualification_decision=decision_ref["path"],
                   qualification_decision_sha256=decision_ref["sha256"], publication_state="prepared_for_publication",
                   historical_evidence_rewritten=False, new_appearance_claim=False)
    emit("REPOSITORY_VERSION.json", version)
    readme = (base / "README.md").read_text()
    require(readme.startswith("# Imaginery Studio\n"), "Unexpected README title")
    export_route_note = ("Bốn lượt xuất GLB của toàn bộ chân dung đã lưu, gồm một lượt qua StudioService và ba lượt gọi trực tiếp bộ xuất hiện có, đều bị hệ thống dừng trong môi trường kiểm này. "
                         "Chưa có GLB chân dung đầy đủ, lượt mở portable hay cặp PNG/EXR native mới được xác nhận trên bản mã hiện hành. "
                         "Các lượt lỗi được giữ riêng; kết quả xuất của dự án kiểm cơ chế không thay cho các bước này.")
    intro = """# Imaginery Studio

Phiên bản repo: [v0.5.1-progress.21](REPOSITORY_VERSION.json), ngày 24/11/2026. Phiên bản ứng dụng: 0.5.1.

## Giữ nguồn actor hợp lệ sau khi nối vùng

Đã sửa lỗi thao tác đổi điều khiển actor được ghi vào dự án sau khi nối vùng, rồi chính bộ đọc từ chối nguồn vừa ghi. Thao tác thay đổi chưa được hỗ trợ giờ bị từ chối trước khi tăng revision hoặc ghi tệp từ producer. Các thao tác giữ nguyên điều khiển, chỉnh cảnh, bake lại normal và undo/redo của phép nối vùng tiếp tục hoạt động.

113 ca kiểm nguồn và điều phối cùng 46 ca renderer đã đạt trên bản mã này. Một dự án nhỏ có vùng actor được nối đã xuất GLB có hoạt ảnh qua StudioService trước và sau các thao tác bị từ chối. Bộ đọc độc lập đối chiếu hình học, vật liệu và hoạt ảnh của hai bản xuất; nguồn, revision, timeline và tệp thuộc dự án giữ nguyên qua các lần từ chối.

Năm dự án đã lưu, gồm phòng P1, đồ vật Ink, hai trạng thái rèm và chân dung, được đối chiếu tại mười mẫu thời gian. Dữ liệu đầu vào của bộ dựng cảnh và bộ xuất trùng khớp; mã các bộ đọc liên quan giữ nguyên. Trên chân dung đã lưu, thao tác đổi pose bị từ chối mà giữ nguyên nguồn, rồi đủ sáu trạng thái thời gian được chuẩn bị lại.

Sáu phạm vi của progress.20 giữ các phép đo và nhận xét ảnh đúng bản mã gốc. Hồ sơ mới suy luận việc bảo toàn trong phạm vi đã đo từ dữ liệu đầu vào trùng khớp và mã bộ đọc không đổi; đây không phải kết quả chạy lại toàn bộ sáu bài. Mốc này hoàn thành năm điều kiện gốc của việc sửa nhận nguồn, không ghi nhận cải thiện diện mạo mới. P1 đã hoàn thành, P2 tổng thể và nghiệm thu sản phẩm còn mở. Công việc được chọn vẫn là khe tóc mái giữa trán trong nhận xét chân dung đã giữ.

[Bằng chứng progress.21](evidence/actor-region-mutation-v051/qualification-decision.json) · [Kiểm nguồn actor](evidence/actor-region-mutation-v051/proofs/actor-region-mutation-qualification.json) · [Đối chiếu nguồn đã giữ](evidence/actor-region-mutation-v051/preservation/comparison.json) · [Công việc hiện hành](docs/development/development_control.json)

"""
    if export_route_note:
        intro = intro.replace("\nSáu phạm vi của progress.20", "\n" + export_route_note + "\n\nSáu phạm vi của progress.20", 1)
    historical = readme[len("# Imaginery Studio\n"):].lstrip("\n")
    historical = historical.replace("[v0.5.1-progress.20](REPOSITORY_VERSION.json)",
        "[v0.5.1-progress.20](https://github.com/DucHaiten/imaginery-studio/blob/" + BASE_COMMIT + "/REPOSITORY_VERSION.json)", 1)
    textfile("README.md", intro + historical)
    master = (base / "docs/development/MASTER_GOAL.md").read_text()
    textfile("docs/development/MASTER_GOAL.md", master.rstrip() + "\n\n## Điểm tiếp tục sau v0.5.1-progress.21\n\n"
        "Đã hoàn thành P2-ACTOR-REGION-MUTATION-01: thao tác làm sai điều kiện nguồn sau khi nối vùng bị từ chối trước khi ghi nguồn hoặc tạo tệp từ producer. Các chỉnh sửa hợp lệ, bake lại normal và undo/redo giữ đường vận hành hiện có. 113 ca nguồn và điều phối cùng 46 ca renderer đã đạt.\n\n"
        + (export_route_note + "\n\n" if export_route_note else "") +
        "Một dự án kiểm cơ chế có vùng actor được nối đã xuất GLB có hoạt ảnh qua StudioService trước và sau các lần từ chối thao tác, rồi được đọc và đối chiếu độc lập. Trên chân dung đã lưu, phép đổi pose bị từ chối và sáu trạng thái thời gian vẫn chuẩn bị được. Năm dự án đã lưu được đối chiếu tại mười mẫu thời gian, kèm đối chiếu mã của bộ dựng cảnh và bộ xuất. Sáu phạm vi trước giữ các review ảnh đúng implementation cũ; hồ sơ mới ghi rõ suy luận bảo toàn từ dữ liệu đầu vào trùng khớp và mã không đổi, không coi đó là chạy lại các bài gốc. Không có tuyên bố cải thiện diện mạo mới. [Hồ sơ progress.21](../../evidence/actor-region-mutation-v051/qualification-decision.json) ghi đủ các căn cứ này.\n\n"
        "Chỉ mục tiếp tục chọn P2-PORTRAIT-HAIR-01 từ khe tóc mái giữa trán đã quan sát. Chưa triển khai sửa tóc ở mốc này. P1 hoàn thành; P2 tổng thể, P3, P6 và nghiệm thu sản phẩm còn mở theo hợp đồng gốc.\n")
    allowed = task["allowed_paths"]
    overlay = []
    for name in sorted(outputs):
        require(any(name.startswith(p) if p.endswith("/") else name == p for p in allowed),
                "Overlay exceeds admitted scope: " + name)
        path = output_paths[name]
        ids = identity(path)
        require(ids["bytes"] <= PART_BYTES, "New overlay blob exceeds 4 MiB transport bound: " + name)
        mode = parent_rows.get(name, {}).get("mode", "100644")
        require(name not in parent_rows or ids["git_blob_sha"] != parent_rows[name]["sha"],
                "Overlay includes unchanged parent file: " + name)
        overlay.append({"path": name, "local_path": str(path), "mode": mode, **ids})
    target_rows = dict(parent_rows)
    target_rows.update({row["path"]: row for row in overlay})
    target_tree = tree_hash(target_rows)
    parent_blob_shas = {row["sha"] for row in parent_rows.values()}
    unique_new_blobs = {}
    for row in overlay:
        if row["git_blob_sha"] not in parent_blob_shas:
            unique_new_blobs.setdefault(row["git_blob_sha"], row)
    new_blob_rows = [unique_new_blobs[key] for key in sorted(unique_new_blobs)]
    upload_bytes = sum(row["bytes"] for row in new_blob_rows)
    largest_artifacts = [{"path": row["path"], "bytes": row["bytes"],
                          "git_blob_sha": row["git_blob_sha"],
                          "blob_already_in_parent": row["git_blob_sha"] in parent_blob_shas}
                         for row in sorted(overlay, key=lambda r: (-r["bytes"], r["path"]))[:10]]
    required = set(CORE) | {r["path"] for r in control["contracts"]} | set(outputs)
    for ev in control["evidence"]:
        required.add(ev["path"])
        required.update(r["path"] for r in ev["inputs"])
    required.update(n for n in parent_rows if PurePosixPath(n).name in (".gitignore", ".gitattributes"))
    materialize = []
    for name in sorted(required):
        path = output_paths[name] if name in outputs else base / name
        if not path.is_file() and name not in outputs:
            path = Path(args.baseline_source) / name
        ids = identity(path)
        row = target_rows[name]
        require(ids["git_blob_sha"] == row.get("sha", row.get("git_blob_sha")),
                "Materialization differs from target tree: " + name)
        materialize.append({"path": name, "local_path": str(path), "mode": row["mode"], **ids})
    parent_json = {"sha": BASE_TREE, "truncated": False, "tree": [parent_rows[n] for n in sorted(parent_rows)]}
    write_json(out / "parent-tree.json", parent_json)
    manifest = {"schema": "imaginery.exact-publication-overlay.v1", "base_commit": BASE_COMMIT,
                "base_tree": BASE_TREE, "target_tree": target_tree, "implementation_hash": APP,
                "overlay": overlay, "materialize": materialize, "deletions": [],
                "preserve_absent_paths": sorted(set(parent_rows) - required)}
    write_json(out / "guard-manifest.json", manifest)
    write_json(out / "publication-manifest.json", {"schema": "imaginery.progress21-publication-candidate.v1",
        "base_commit": BASE_COMMIT, "base_tree": BASE_TREE, "target_tree": target_tree,
        "application_implementation_hash": APP, "overlay": overlay, "deletions": [],
        "overlay_file_count": len(overlay), "overlay_bytes": sum(r["bytes"] for r in overlay),
        "unique_new_blob_count": len(new_blob_rows), "unique_new_blob_upload_bytes": upload_bytes,
        "new_blobs": new_blob_rows, "largest_new_artifacts": largest_artifacts,
        "artifact_transport": transport_ref,
        "transported_original_artifacts": [large_artifacts[n] for n in sorted(large_artifacts)],
        "full_target_file_count": len(target_rows), "decision": decision_ref,
        "remote_mutations_performed": False, "development_guard_required_before_publication": True})
    print(json.dumps({"prepared": True, "output": str(out), "target_tree": target_tree,
                      "files": len(overlay), "bytes": sum(r["bytes"] for r in overlay),
                      "unique_new_blob_count": len(new_blob_rows), "unique_new_blob_upload_bytes": upload_bytes,
                      "materialized_guard_files": len(materialize), "remote_mutations_performed": False}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", default=BASE_DEFAULT)
    p.add_argument("--baseline-source", default="/home/agent/imaginery-5e2d/repo")
    p.add_argument("--candidate", default="/home/agent/imaginery-0aea-fix")
    p.add_argument("--admission", default=ADMISSION_DEFAULT)
    p.add_argument("--preservation", default="/home/agent/imaginery-0aea-preservation")
    p.add_argument("--delivery", default="/home/agent/imaginery-0aea-delivery")
    p.add_argument("--delivery-data", default="/workspace/library-files/imaginery-task-0aea-delivery")
    p.add_argument("--transport-root", default="/workspace/library-files/imaginery-task-0aea-publication-transport")
    p.add_argument("--transport-tool", default="/home/agent/imaginery-5e2d/publication-prep/stream_evidence.py")
    p.add_argument("--transitions", default="/home/agent/imaginery-0aea-source-transitions")
    p.add_argument("--transition-report", default="summary.json")
    p.add_argument("--previous-publication", default="/workspace/scratch/0aea3f969be4/publication/progress20-published.json")
    p.add_argument("--mechanism-root", default="/home/agent/imaginery-0aea-atomic")
    p.add_argument("--mechanism-report", default="atomic-source-export-result.json")
    p.add_argument("--policy-root", default="/home/agent/imaginery-0aea-policy-review")
    p.add_argument("--strict-builder", default="/home/agent/imaginery-0aea-publication/build_progress21.py")
    p.add_argument("--output", default="/home/agent/imaginery-0aea-publication/candidate-mechanism")
    p.add_argument("--check-only", action="store_true")
    build(p.parse_args())


if __name__ == "__main__":
    main()

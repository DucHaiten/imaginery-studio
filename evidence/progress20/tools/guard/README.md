# Final exact-base guard preparation

This preparation changes no source, control, remote ref or commit. The full
guard has not run against final metadata, because those wrappers are still being
completed. The executable helper uses the original unchanged guard.

## Verified parent and sparse-index behavior

The actual parent is a3360a525353b00891a6d2c6f08073fb36c01880, with tree
de5665ebc16cbc42d8743e332090d5cff3b0536a. Its full index contains 7,352 blob
entries. Both small probes loaded that exact parent with git read-tree and
verified the resulting index tree identity before applying an overlay.

The successful probes retained all 132 absent scoped paths with their original
mode and SHA. Their absent files remained skip-worktree entries. The actual
git diff --name-only --no-renames against the parent showed exactly the three
declared probe paths, including an uploaded archive part held only in the
index. No archive payload had to be copied for that name-only scope check.

The first probe copied 92,526 bytes. The final hardlink/mode probe hardlinked
those bytes and copied only the 286,864-byte R2 library. The source R2 file
stayed mode 100644 while its staged copy retained upstream mode 100755; the
actual diff did not claim a spurious R2 change.

The intermediate hardlink probe exposed a missing-parent-blob read caused by
unrefreshed cacheinfo stat fields. The helper now validates staged bytes and
modes, then refreshes the Git index before diff. The corrected probe passed.

## Final bindings that must be supplied by the owner

The current development_control and REPOSITORY_VERSION still use the historical
e502311f application identity. The final current identity is
26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c.

- Keep P1-AUDIT and GUARD-VERIFICATION as input-based evidence. Their original
  receipt hashes and all 18 declared input hashes were checked and still match.
- Point P1-ORDINARY-CURRENT to a new current receipt with the original nine
  named checks. It covers P1-QUALIFY-01, the six action requirements and P1-EXIT.
- Point INK-SHARED-CURRENT to a new receipt with editable_source_splat_mesh_join
  and surface_edit_retention, covering INK-SOURCE-01 and INK-SHARED-SOURCE.
- Point CLOTH-SURFACE-CURRENT to a new receipt with its original four checks.
- Add new current evidence for the five P2-CLOTH-NORMAL-01 checks, the five
  P2-PORTRAIT-SURFACE-01 checks and the five RENDER-CPU-REPLAY-01 checks.
  guard-preparation-audit.json records every exact required check name.
- Each current application wrapper and its control entry must have the same
  implementation_hash, basis_kind=application, covers array and inputs array.
  Every input is a direct repository path with an exact SHA256. The wrapper
  SHA256 in control must identify the actual final wrapper bytes.
- Checks must point to actual scoped values, such as /results/check_name.
  The original guard rejects /passed and other unscoped completion pointers.
- Preserve old wrappers and raw historical receipts unchanged. Remove stale
  application wrappers from the current control registry when replacing them:
  every registered evidence input is validated even if no task references it.
- New wrappers may bind compact actual source/consumer summaries, the exact
  final application/harness manifests, real review records and the new sealed
  archive parts/index. They need not reuse the old 1,186-input wrapper arrays.
  Preserve complete evidence separately and do not relabel old measurements.

Mark a task completed only after its original named checks are proven on the
final application. The four admitted tasks P2-CLOTH-SURFACE-01,
P2-CLOTH-NORMAL-01, P2-PORTRAIT-SURFACE-01 and RENDER-CPU-REPLAY-01 cover all
31 code deltas, all 11 current metadata deltas and all 719 retained historical
closure paths checked here. Additional final paths must be checked against the
same actual completed-task scope; this finding does not preapprove new paths.

After completing the selected portrait task, selected_next must point to a
pending task whose dependencies are proved. Keep the original requirements and
phase exits. Completing a CPU replay task does not close P6, and the individual
P2 task completions do not by themselves assert full P2 or product acceptance.

Keep execution_index goal_id, active_phase, active_slice and active_work_index
equal to control. Its next_task_ids must be exactly [selected_next], and its
next_dependency_ready_work entry must be the selected task ID, colon, space and
that task's exact reason. All three completion booleans must match control.

Update version, visible README version, MASTER_GOAL continuation and final work
indexes to the actual published scope. If live upstream is still progress.19,
this next publication is progress.20 with previous_published_commit=a3360a5...
Recheck the live upstream before the final mutation.

## Helper inputs

prepare_sparse_guard_stage.py accepts an owner-supplied JSON manifest with:

- base_commit: the exact actual parent SHA.
- overlay: only the final approved new or modified repository entries.
  Each row needs path, git_blob_sha and regular-file mode 100644 or 100755.
  Derive these identities from authenticated source and verified GitHub blob
  receipts. Large uploaded entries can remain index-only if the guard does not
  read them directly.
- materialize: files the guard must actually open, plus the original guard,
  its tests, source contracts and current metadata. Each row needs path,
  local_path, bytes, sha256, git_blob_sha and mode. Source symlinks are read to
  authenticated bytes; the stage receives regular files only.
- preserve_absent_paths: the 132 paths from overlay-inventory.json's
  not_present_in_sparse_copy list. They must not occur in the overlay.
- deletions: empty for this bounded publication.

The helper's required_paths function computes the exact minimum direct set
from the final control: fixed governance files, contracts, every registered
evidence receipt, every declared input and all upstream ignore/attribute rules.
With --run-guard it rejects a manifest missing any of these paths.

The fourth tracked ignore/attribute rule was absent from the local source copy:
preflight/sources/RTXPT-Assets/.gitattributes. Its exact a3360a5 bytes were read
from GitHub and are available as guard-preparation/upstream-gitattributes,
Git blob e4a210a4125ecf807b7977777dafcbb705cd09ab. It is 1,013 bytes.

Use an unused stage directory under /home when the new archive parts are on
that filesystem. Large immutable files can be hardlinked without extra payload
allocation. --large-files accepts auto, copy or hardlink. Auto hardlinks only
when source and destination share a filesystem and exact permissions; otherwise
it copies within --copy-budget-bytes. It never chmods a hardlinked source.
The default threshold is 4 MiB and the default copy budget is 128 MiB. Select a
smaller threshold if the last archive part should also be hardlinked. A forced
cross-filesystem hardlink fails explicitly. Old historical overlay blobs that
are not direct guard inputs remain sparse index entries, so their 518 MB need
not be copied into the stage.

Required CLI arguments are --base-repo, --parent-tree-json, --manifest, --stage
and --report. --report must be outside the stage to avoid a false untracked
publication path. Add --run-guard only after the final bindings are complete.
The helper then executes tools/development_guard.py check --base with the exact
actual parent and preserves stdout, stderr and exit code in the report.

Run the original focused unittest suite from the same stage with bytecode
writing disabled. No weakened guard, provided_changed_paths substitution,
synthetic parent commit or filesystem symlink is used. The helper has no remote
configuration, creates no commit and updates no ref. Its ordinary alternates
file reads the already authenticated source object store without writing it.

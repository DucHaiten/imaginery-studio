# Owned continuation request rejection and recovery

This change repairs a concrete interruption in an ordinary production task. It does not add a new task runner, replace the authoring action ledger, or supply product acceptance. The existing TaskContinuation, AuthoringSession and verification loop remain authoritative.

## Observed failure

The retained vise attempt is evidence/asset_production_v051/vise_attempt_b. Its continuation run e132ce1f26b64361866ba5c9446a385c proposed an authoring.edit material patch with separate target and id fields. The accepted patch envelope contains exactly target and patch; the stable material identity belongs in the target value, such as material:vise-material-paint.

AuthoringSession rejected the malformed envelope synchronously with the message "Authoring patch needs one target and object patch" before publishing source changes. Source revision 6 and the same authoring checkpoint remained current. The old controller had already persisted active_action, however, and subsequently required reconciliation on every new budget. The failure therefore blocked a corrected request despite the known structural rejection.

The original run, configured host input, output, receipt, stderr, source, task, session and immutable capture are retained under evidence/asset_production_v051/vise_attempt_b/continuation-rejection-evidence. observed-failure.json indexes their exact bytes and hashes. The invalid material change was not applied. This historical attempt has not been recovered, reinterpreted as a success or rebound to a newer implementation.

## Preflight before dispatch

authoring_requests.validate_edit_request checks a deterministic request envelope without opening a project, reading a mesh, rendering or changing a source. AuthoringSession.edit calls the same validator before acquiring its session lock. TaskContinuation calls it after resolving the existing owned session and before persisting active_action.

The edit preflight checks the session, checkpoint and action identity shapes; nonnegative integer base revision; retained spatial-contract immutability; adopt_current type; explicit edit-list types; incompatible geometry, brush, UV, atlas and topology groups; adopt-versus-mutation conflicts; exact patch items and target prefixes; operation entity IDs; and protected-field list shape. Optional edit lists and protect_fields default to empty lists, and adopt_current defaults to false. Existing callers are not required to add those omitted options.

The topology_refinements group participates in the same mutual exclusion as geometry_edits, geometry_brushes, uv_edits and uv_atlas. The envelope check does not read its target mesh or decide face correspondence. The ordinary topology helper and authoring transaction validate those data later.

Compound authoring.step has a distinct envelope. validate_step_request reuses the authoritative pure authoring_step._request function, then applies the edit-envelope checks. A step requires at least one nonempty edit list, accepts observation options, and cannot adopt a source or add protected fields. Unknown top-level or observation keys and nonobject settings or camera controls are rejected before dispatch. This reuse preserves the compound operation's existing child edit ledger, native observation, rejected-edit result and retry behavior. Source-dependent camera, renderer, mesh, ownership and spatial checks still execute through their existing authoritative paths.

On a preflight rejection, continuation writes an immutable rejection JSON file beside the exact adapter input and output. The result records the request argument hash, error code and message, dispatched false and source_changed false. The turn records its rejected status and the rejection receipt hash; the run becomes requires_inquiry without active_action. A corrected proposal can use a new finite budget on the same task. An earlier successfully acknowledged action in the same proposal remains in execution_results and is not undone.

This path is a shape validator, not a general promise that every later error occurs before effects. A failure after dispatch keeps its unresolved action marker unless an existing operation-specific ledger proves the outcome.

## Public exact-evidence reconciliation

The public service and MCP operation is task.reconcile_continuation. Its request contains exactly task_id, run_id, request_id and arguments_sha256. These identify the already persisted active action. The request has no success flag, desired outcome, replacement arguments or force-clear option.

The current route supports one narrowly defined legacy case: the final turn contains one synchronously rejected owned authoring.edit, with no earlier execution results, no live worker and no acknowledged effect. It does not handle authoring.step, task.run or an arbitrary external operation. Normal fresh malformed requests are handled by preflight and do not need this route.

Before acknowledging the rejection, reconciliation verifies all of the following against durable evidence:

- The exact task, run, final request and active argument hash match. The original turn has a synchronous failure, and its adapter process exited successfully with the recorded receipt.
- Adapter input, output and stderr paths and file hashes match that receipt. Protocol, request correlation, proposal actions and stored context hash agree. The captured task view still hashes to its immutable snapshot identity.
- The capture contains the original authoring session and production ownership. Reconstructing only the controller-injected session ID reproduces the exact rejected arguments.
- The current pure validator reproduces a narrow precommit rejection code and the exact original error text. Mesh, UV, topology, source-dependent and arbitrary execution errors are excluded from this legacy evidence rule.
- The task bytes, original production contract, verification-loop identity and authoring.produce invocation receipt remain consistent. The invocation's immutable receipt hash and result establish which session the task actually owns.
- The configured adapter identity and executable dependency bytes still match the original invocation. A changed adapter is not silently substituted.
- Under the authoring-session lock and the ordinary source transaction lock, no pending transaction exists. The checkpoint and basis are unchanged; there is no successful action-ledger entry, unindexed action response or matching authoring commit in the store journal.
- The current persisted source revision, exact project JSON bytes, source dependency bytes, implementation identity and immutable checkpoint source agree. The retained source manifest is verified.

Reconciliation copies the original evidence and writes a hashed immutable proof receipt before closing active_action. The old failed turn is preserved. The run receives a reconciliation index and a closed-action record, while the task, source, original checks and goal remain untouched. Acknowledging a known rejection does not replay the edit.

If the process stops after writing the proof but before closing the marker, the same exact request can reuse that proof after rechecking the unchanged state. A completed reconciliation is idempotent and returns the same retained receipt. Incomplete evidence copies are reusable only when their existing bytes exactly match; different bytes are never overwritten to make the proof pass.

## Unchanged implementation is required

The source checkpoint basis includes the application implementation. The legacy recovery route requires that basis to remain identical. It is not a migration route and cannot authorize reuse of old observations, goals or sessions under new code.

The real vise_attempt_b rejection predates this implementation change. It remains historical evidence and is deliberately not reconciled after the patch. A fresh qualification uses a new task on the new basis. The same-implementation recovery tests reproduce the old dispatch ordering with an actual configured host process and actual AuthoringSession rejection, while disabling only the controller's earlier preflight for that fixture. They establish the narrow recovery behavior without claiming that the historical vise attempt was resumed.

The generic authoring production identity now pins authoring_requests.py, authoring_step.py and authoring_topology.py alongside its existing authoritative session and geometry modules. Registered producer implementation dependencies remain included through the shared procedural registry. Changes to request, compound-operation or topology semantics cannot silently retain the previous production implementation identity.

## Unknown effects and original goal

A crashed or interrupted task.run, an external operation with an unknown outcome, a running worker, a prepared authoring transaction, changed source evidence or an actual committed edit with a missing acknowledgement remains unresolved. The controller preserves the active marker and does not submit the operation again. The rejection route cannot classify these cases as no-effect failures.

Reconciliation does not change the task contract, work arguments, check arguments, gate order, visual review records, export requirements or final acceptance. The ordinary task and verification loop decide when work can continue and what evidence remains required. Neither a rejected request nor its acknowledged rejection counts as progress toward a visual or product quality gate. The accepted master goal IS-MASTER-2026-11-22-R1 remains unchanged.

## Verification scope

tests/test_continuation_reconcile_v051.py exercises the actual configured host subprocess, preflight rejection and corrected proposal, malformed compound envelopes, exact legacy evidence recovery, idempotence, interruption after durable proof, corrupted adapter and origin receipts, checkpoint drift, pending transactions, unindexed responses and committed source effects with a lost acknowledgement. The topology-envelope check uses a nonexistent mesh intentionally to verify that structural admission performs no mesh read.

The existing continuation, authoring session, compound step and owned production repair regressions remain necessary to cover their existing crash and replay contracts. Their results establish these measured behaviors; they do not supply a host image review or close the full engine/studio goal.

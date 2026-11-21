# v0.5.1: retained scope and evidence-bound completion

The upgrade keeps the complete original scope. A running verification loop may finish a concrete task while the Studio upgrade inventory still contains unresolved requirements. These are separate completion decisions.

## Original scope

`load_upgrade_contract()` reads the existing `upgrade_scope_v050.json.gz`, checks its byte digest and canonical JSON digest, and retains every original record unchanged in `requirements[].definition`. The independent original `scope_requirements.json` was compared at import and has its own pinned digest. Supplying `independent_index_path` repeats that comparison against an available original copy. Portable installations do not require the historical workspace paths to exist.

The loaded inventory contains 1,269 original IDs and 85 additional obligations: 12 clauses for the requested verification loop, 48 migrations of the R19 task contract, and 25 historical script migration records. The complete R19 contract, user request and upgrade design section 11 are retained with source provenance. An old acceptance state remains historical evidence, never a current acceptance result.

The R19 migration retains all 14 required parts, seven views including the opposite profile, checks, deliverables, priority fixes, coordinate and scale assumptions, and the distinction between input-view likeness and inferred hidden geometry. The historical script inventory retains every script hash, category, hardcoded assumption and proposed integration hook. A case-specific ear or hair repair is a regression fixture until a general implementation has its own proof. The historical visual acceptance writer cannot approve another artifact.

Eight original C13/C14 case summaries have null titles and acceptance fields. Their complete original routes still specify synthesis, independent qualification, reuse, repair, goal discovery, continuation and global acceptance. The loader derives display text from their unchanged positive clause and explicitly indexes their original route clauses. It also preserves kernel bindings omitted from summary fields, including the runtime physics, material, GPU, game and host routes. No absent summary is treated as an absent obligation.

The current derived inventory has 6,962 acceptance clauses and 217 external kernel references. These are accounting counts, not results. External references preserve their original names, source pointers and applicability conditions. No alias to a similarly named implemented function is inferred.

## Plan admission

`validate_plan_coverage(plan, contract=None)` returns `valid`, `coverage_complete`, `ready`, exact errors and unresolved IDs. It performs no operation and creates no proof.

The plan uses the normal VerificationLoop fields: `requirements`, `gates` and `final_checks`. Every source ID must appear exactly once in the requirements and have one owning gate. Every ID must also be covered by a final consumer check. Requirement text, provenance and full definition digests must match the imported contract. Extra supplied source definitions, dependencies or assertions must match as well.

The supplemental `contract_sha256` binds the complete imported inventory. `requirement_bindings` contains one entry for every ID, with `id`, `definition_sha256`, `gate_id` and `state`. Allowed planned states are `open`, `implemented` and `ready`. The validator never accepts a caller's planned `verified` status.

A runnable binding additionally names its producer operation, local `check_ids`, `final_check_ids`, and `assertion_checks`. Each assertion mapping specifies `assertion_id`, `check_id`, `domain` and nonempty `observation_paths`. Those paths must be actual assertions in the named local checker. Every original assertion and all its required proof domains need mappings. This mapping must be reviewed against the original statement and actual checker body; matching names cannot establish the meaning of a prose requirement.

Each external prerequisite has an explicit entry with `id` equal to its retained key, original `source_id`, the digest of its retained definition, planned state, and named local check IDs when an implementation is available. An omitted external prerequisite is an error. An open one prevents readiness and completion. Conditional applicability itself needs current measured proof under the recorded source rule; absent providers do not make a requirement inapplicable.

An exhaustive inventory may use open bindings, empty gate work/check lists, and final coverage entries without invented operations. It can be structurally valid and have `coverage_complete=true`, while `ready=false`. It is retained planning data. VerificationLoop's executable admission rejects such an inventory because it lacks actual work and checks. A task-specific executable loop can proceed independently, but its success does not close the complete upgrade inventory.

Logical dependencies are retained for completion closure. Execution dependencies additionally require the predecessor's owning gate to be the same gate or an ancestor. Ownership and work-package links do not become artificial execution edges. Undefined source IDs, duplicate assignments, cycles, omitted assertions, changed definitions and missing execution predecessors are rejected.

## Operational sequence

1. Import the complete source inventory and pin its digest. Map every requirement and unresolved external prerequisite. Keep unavailable implementations explicitly open.
2. Prepare one concrete gate with its real producer, exact input/dependency closure, named measurable predicates, and downstream consumer. State what observed result passes each source clause before running the gate.
3. Execute the producer through the normal service. Run all local checks twice as separate invocations. Retain actual arguments, observations, dependencies and artifact bytes. A failed, pending, stale or unstable observation leaves the gate unaccepted.
4. On failure, preserve the failed observations and compare the complete recorded history and consumed support. Identify a supported cause, repair its earliest affected producer or input, and invalidate dependent acceptance. An ordering predecessor alone is not necessarily a consumed dependency.
5. Repeat the affected work and both local check rounds. Proceed only after the gate currently passes. Keep independent unaffected evidence only while its declared inputs, provider, implementation and consumed support remain current.
6. After all concrete gates pass, run the final consumer against the actual produced files, again with two independent invocations. Compare the original requirement set, current source/dependencies, artifact hashes and consumer observations.
7. If the final consumer fails, trace back through the original intent, earlier assumptions, actual receipts and consumed support. Repair the responsible earlier work, repeat affected local gates, then rerun the final consumer. Completion is computed from the resulting current evidence, never from a manually set counter.

The loop core owns execution, persistent CPS/NCL context, causal history and selective freshness. This inventory layer consumes that evidence; it does not provide a parallel execution engine.

## Evidence assessment

`assess_coverage(plan, evidence, contract=None, root=None, current_basis=None, basis_validator=None, path_resolver=None)` computes one result for every required ID. Pass the immutable plan returned in `loop.status()['contract']`, the full current status as `evidence`, and `basis_validator=loop.is_basis_current` or `loop.validate_evidence_basis`. Optional `root` resolves relative retained paths. A verified portable evidence capsule can supply `path_resolver` to resolve original provenance paths to its retained content-addressed files without changing sealed receipts. Standalone assessment can instead supply an exact current basis per receipt ID; no supplied freshness evidence leaves the obligation open.

Assessment verifies retained receipt bytes, canonical seals, execution contract identity, invoked argument digests, actual checker operations and exact predicate definitions. Gate acceptance must name two complete distinct invocation sets with stable measured observations. The accepted producer bases retain external inputs and omit only actual work effects and produced files; resulting artifact hashes remain pinned by checker and consumer receipts.

Every requirement needs a current named producer, current local checks for its mapped source clauses, closed logical and execution prerequisites, and a current final consumer witnessing the same produced or checked bytes. A domain such as `gpu` must be returned and measured by an equality assertion on `proof_domain` or `proof_domains`; an unchecked metadata label cannot establish it. The checker implementation and source predicates must establish the actual domain, including hardware or human observations where required. An asserted domain label alone cannot change a CPU implementation into GPU evidence.

The derived states are `open`, `implemented` and `verified`. `implemented` means a current named producer ran, while one or more closure conditions remain unresolved. `verified` is limited to the actual named predicates, domains and artifact consumer encoded for that source requirement. All required rows must be verified before full completion is true. Counts are calculated from these rows. The API does not infer unencoded visual likeness, unknown-error absence, production readiness or human approval.

## Verification scope

`tests/test_upgrade_contract_v051.py` checks unchanged source import, hidden original route clauses, deterministic identity, exact coverage, source weakening, missing dependencies, cycles, source domains, external units, and open inventory admission. Its execution tests consume the real VerificationLoop's retained receipts for a three-vertex OBJ produced and read by independent processes. They exercise artifact changes, missing freshness, missing final consumer, duplicate rounds, altered checker identity/predicates, receipt corruption and unchecked domain claims. These tests qualify the accounting and evidence linkage, not the entire production scope.

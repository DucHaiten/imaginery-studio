# v0.5.1 qualification and packaging

The v0.5.1 release gate is separate from implementation tests. Passing the verification-loop or contract module tests does not qualify the complete Studio release. Missing full-scope, platform or physical GPU evidence produces a retained `blocked` report and no release ZIP.

## Frozen source and runtime

`tools/package_v051.py --stage` accepts the actual v0.5.1 source checkout, a new isolated destination, an existing complete v0.5 runtime installation, and the full source commit SHA. It checks the source checkout against that commit and copies tracked application, tool, test, vendor, asset and documentation files. `APPLICATION_RELEASE.json` retains the exact copied source file hashes. A changed copied file invalidates that source identity.

The initial stage keeps `runtime/PACKAGE_MANIFEST_v050.json` and its original protocol version 0.5.0. Every runtime file and byte total must match before and after the copy. The application version is 0.5.1. Application-owned native binaries are loaded and verified against their current source before qualification. A missing binary or source/build mismatch is a blocker.

On Windows, `tools/build_gpu_stage_v051.py` then rebuilds deformation, raster and queue workers from that exact staged source. The retained runtime installation stays unchanged. Only the six worker executable/build-receipt files in the isolated stage may change. The tool records both the original runtime identity and the new candidate manifest, checks every consumed native source hash, and labels its result `built_unqualified`. This build receipt is not GPU execution evidence.

The platform job retains those exact six files with their manifests and build evidence. After qualification, the package job restores the retained bytes into a fresh copy of the identical baseline runtime using `--restore-from`. It checks the source identity, original runtime, allowed file changes and restored candidate hash before packaging checks. It does not rebuild another binary and substitute it for the measured candidate.

The stage remains `unqualified-application-stage` until the complete release gate succeeds. Staging does not package, publish or set an acceptance result.

## Actual platform executions

`tools/run_v051_checks.py` executes the packaged CPython and pinned runtime in an isolated environment. Its required protocol includes the existing native/model/media operations, five cold/warm native lifecycle executions, and the complete application test suite including the new v0.5.1 tests. Every subprocess retains its command, exit result, stdout and stderr. Pytest executions retain JUnit with actual passed, failed and skipped cases. Native/model/media verification retains its produced evidence and named operations.

The native/model/media verifier is the existing v0.5.0 runtime protocol, executed again against the v0.5.1 application stage. Its raw receipt is retained without changing its version field. The enclosing v0.5.1 receipt names the actual application version and the exact current source/runtime identity. A historical v0.5.0 test receipt cannot be passed off as this new execution.

The runner checks runtime bytes and application inputs before and after its executions. `tests_status=passed` refers to those measured platform executions. It does not imply full upgrade closure, and a skipped domain remains unproved. Linux and Windows require separate receipts for the same complete contract, committed source identity and application version. Each platform can have its own native payload and runtime manifest.

## Complete original scope

The optional `--scope-plan` must bind the complete source contract described in `contract.md`. `verification.bind_scope` exposes the same retained inventory through the ordinary service: each explicit binding supplies the original definition hash, producer work, local checks, final consumer and all original assertion/domain mappings. Subsequent calls reopen the saved plan by its SHA-256 identity. Unknown operations, forward result references and weakened source assertions fail admission. A structurally valid inventory with unavailable producers remains open. With no plan, the runner constructs that complete open inventory directly from the source index and derives its status through `assess_coverage`; it does not initialize a success counter or infer implemented features from module names.

A ready full plan executes through the ordinary Studio service and VerificationLoop. Operation budgets may continue while work progresses, but real pending jobs, causal repair, cancellation and the finite host boundary remain incomplete. Existing loops can be assessed with `--scope-project`, `--scope-loop-id` and the exact retained original plan. A successful task-specific loop cannot replace the complete required-ID set.

Only a currently complete full-scope loop can produce `full-scope-capsule`. Capture first checks the live loop's actual acceptance and source/dependency freshness. The capsule contains the immutable event chain, CPS/NCL context, original plan, current scene snapshot, actual receipt bytes, implementation bodies and the exact consumed/produced file closure. Files are stored by their SHA-256 identity. Original absolute paths remain provenance keys, while active resolution uses the capsule's relative object map.

Large result handles resolve to the full sealed receipt, with the receipt bytes, result hash and exact encoded byte count checked. Large invocation arguments are retained from both receipts and historical in-flight handles. This includes an interrupted invocation that produced no receipt; its original arguments remain available after repair and relocation. State projections never replace the retained exact payload.

The packager replays integrity checks against the retained event chain and CPS/NCL history, verifies source, implementation, provider, read, file and consumed-support bases, and calls `assess_coverage` again using the retained files. It checks that the capsule belongs to the same committed application bytes. Copying the capsule to another directory does not change its proof; changing a retained object invalidates its consuming receipts. The assessment remains limited to the exact encoded source predicates and domains, including required human observations. No generic status flag certifies visual quality or unknown-error absence.

## Physical GPU gate

The new runner extracts actual physical-positive cases from the full JUnit run for deformation, integer queue transport and raster output. Each case must have run and passed. It retains the actual native result, input bytes and readback bytes and checks their hashes. The native adapter must identify hardware GPU execution, report completed readback, and avoid the software/WARP identity.

A test that correctly refuses absent hardware is useful negative evidence, but it does not close this positive gate. A skipped positive, a WARP result, a build receipt, or a user-supplied `gpu=true` flag is insufficient. These three profiles are an additional release gate. The broader original GPU clauses still need complete source-level coverage in the full-scope capsule.

## Packaging decision and output

`tools/package_v051.py` accepts both platform `VALIDATION.json` receipts and `--scope-capsule`. It checks the local staged payload against its own platform's exact execution identity, rechecks both platforms' retained logs/JUnit/native results, verifies the actual physical GPU readbacks, and re-assesses the complete scope capsule.

Every evaluation writes `QUALIFICATION_v051.json`. A blocked result lists the actual missing or invalid gates and retains the derived requirement-level scope result. No release archive is created. A qualified result records the source commit, exact full contract, original runtime identity and retained evidence in the package manifest, creates the versioned archive, and reads every compressed member back against its declared size and hash. Restore scripts generated beside the archive name the actual v0.5.1 archive. The v0.5.1 packager does not rewrite the v0.5.0 tool sources or inherited runtime.

The tools do not upload, publish, tag or commit a release. Their successful archive result is `packaged_and_integrity_verified`.

## CI configuration

`.github/workflows/complete-v051.yml` runs by explicit workflow dispatch. Its first job reports the actual committed application version and exact imported contract. It then uses dedicated Linux and Windows runners with retained v0.5 runtimes. Repository variables `V051_LINUX_RUNTIME_ROOT` and `V051_WINDOWS_RUNTIME_ROOT` identify those installations. The Windows runner has a GPU label for scheduling, but only actual device executions can satisfy GPU qualification.

The workflow contains no workspace scratch paths or assumed unpublished release URLs. Missing runtime configuration produces blocked evidence. Platform jobs retain both successes and failures. Packaging jobs retrieve both platforms' actual evidence, recreate an isolated source stage from the same commit and baseline runtime, restore the exact measured Windows GPU candidate when applicable, and call the complete release gate. Reports are uploaded even when qualification blocks. Only a complete passing gate creates archive assets.

## Focused validation

The new contract tests additionally exercise actual live-loop capsule capture and relocation, changed-object rejection, unchanged runtime inheritance, altered source/runtime rejection, module-test substitution rejection, WARP/skipped GPU rejection, and assessment-only output. The staging tests use explicitly synthetic byte fixtures. They verify the gate behavior and never claim real runtime or full product qualification.

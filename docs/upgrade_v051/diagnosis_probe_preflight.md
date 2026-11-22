# Diagnostic probe request preflight

An actual owned production attempt supplied a list as `diagnosis.probe.patch`.
The intervention normalizer rejected it before recording a trial or changing
the source, but continuation had already persisted its active action. The
resulting unknown-action marker prevented a corrected request from continuing
that task. The original `vise_attempt_d/probe-request-failure` evidence remains
historical and unchanged.

The shared `parse_patch_envelope` now checks only source-independent structure:
one object containing exactly a target, field and value (or the existing legacy
entity transform form), a stable target shape, and a string field. It opens no
source, asset or worker. `normalize_patch` still owns entity/material/light
lookup, field/value admission, retained mesh identity, no-effect detection and
all subsequent source-dependent checks.

`validate_probe_request` additionally verifies the exact probe request fields
and diagnosis identity. Both `Diagnosis.probe` and the owned continuation action
path call it. The continuation call occurs before an active action is written.
A pure structural rejection receives its argument hash and immutable rejection
receipt, leaves the source/checkpoint/diagnosis unchanged and permits a corrected
proposal on the same task and diagnosis.

`RequestEnvelopeRejected` is a common base for the existing
`AuthoringRequestRejected` and the new `DiagnosisRequestRejected`.
Authoring rejection codes, hashes, messages and receipt fields remain unchanged.
The controller catches this typed family only. It does not catch arbitrary
execution `ValueError`s as proof of no effects.

An exception after dispatch retains the active marker, including a typed
rejection raised after an actual trial was persisted. A new continuation budget
cannot replay that action. The existing reconciliation operation still supports
only its narrowly evidenced legacy authoring edit case; this change adds no
diagnosis recovery or migration route and does not clear historical markers.

`tests/test_diagnosis_request_preflight_v051.py` uses an actual configured host
subprocess and ordinary retained diagnostic workers. It covers malformed list,
missing, extra and mistyped fields; correction on the same task/diagnosis;
preservation of an earlier acknowledged probe in a multi-action proposal; and
lost acknowledgement after an actual trial for both ordinary and typed errors.
It also checks direct probe preflight occurs before retained source access.
The existing authoring, continuation and diagnostic regressions remain required
to establish compatibility. These checks qualify request/control behavior,
not image appearance or acceptance of the complete Studio.

## Current native and regression evidence

The current application identity is 419b2063a7bbe8f1946ba084ef658decff8b4b67aef781434ed099287a5994ef. The isolated focused run passed 83 cases. The coordinated 39-module regression passed 502 cases, with zero failures, errors or skipped cases; all 141 application-source files, 53 test-source files and pytest configuration remained unchanged before and after the run. The exact command, source archives, XML and process log are retained in [final_validation_attempt_f](../../evidence/asset_production_v051/final_validation_attempt_f/summary.json).

The current [vise_attempt_f](../../evidence/asset_production_v051/vise_attempt_f/qualification-summary.json) also exercises the failure through the ordinary configured host and a real native diagnosis. A patch list receives DiagnosisRequestRejected with code patch_object. Its retained rejection receipt records dispatched=false and source_changed=false. The continuation has no active action, the diagnosis has no new trial, and source, diagnosis record, observation contract and authoring checkpoint remain unchanged. Unwrapping that same list produces a real native trial on the original task and diagnosis. The material trial fails the three original required image bands while the nine held-out and protected checks pass. A later light-position trial and independent repair remeasurement pass all twelve original observations.

The actual sequence is retained in [malformed-probe-recovery.json](../../evidence/asset_production_v051/vise_attempt_f/malformed-probe-recovery.json), with a separate identified review in [independent-malformed-recovery-audit.json](../../evidence/asset_production_v051/vise_attempt_f/independent-malformed-recovery-audit.json). The initial evidence-reader assertion used the public checkpoint_id key on the disk session schema, which stores checkpoint.id. That failed draft remains retained alongside the corrected reader result. It did not mutate application, source or session state.

The complete asset task subsequently finishes its unchanged original final checks and independent GLB/portable consumers. This current sequence qualifies pre-dispatch correction and ordinary owned continuation. It does not erase the historical vise_attempt_d marker or infer safety for an action whose effects are unknown.

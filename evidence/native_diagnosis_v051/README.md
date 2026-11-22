# Native diagnosis and measured repair qualification

Goal: IS-MASTER-2026-11-22-R1. This is the bounded P1 native diagnosis and ordinary repair continuation. It retains the existing editable source, the original observation universe and explicit owner checkpoints.

## Evidence entry points

- room_attempt_b/room-summary.json records the retained revision 9 room, three private alternatives, independently remeasured light correction, revision 10 reopen and exported geometry consumer. All 25 recorded checks passed. The original 40 mm tabletop edit survives; both existing spatial measurements are reused.
- independent_desk_attempt_a/independent-summary.json records reuse on a separately created input. All 20 checks passed. A sealed desired reference precedes the controlled defect and every diagnostic trial. The wrong material intervention fails; the light correction restores the reference raw film with zero RMSE and maximum absolute difference. A separate interpreter and independent GLB decoder check the repaired source again.
- final_validation/summary.json identifies the exact regression command, all application/test hashes, runtime versions and final result. The JUnit XML and console log are retained beside it. All 376 tests passed across 28 modules, with zero failures, errors or skips; application and test bytes remained unchanged during the 486.50-second run.
- room_attempt_b/host-probe-review.json and host-consumer-review.json contain actual inspection of the native room PNGs and their hashes. The independent attempt also retains actual reference and before/after inspection records.

## Observed room result

The declared image bands are mean linear luminance, measured before display processing: wood 0.12 to 0.42, wall 0.30 to 0.95 and cloth 0.12 to 0.60. The starting values were 0.497184, 1.103302 and 0.759744 respectively. Changing wood material passes only the wood band. Widening the lampshade passes none of the image bands. Reducing qualification-key intensity from 55 to 24 passes the three image bands and the three protected world anchors.

The independently reopened ordinary render measures wood 0.231637, wall 0.529733 and cloth 0.360085. These satisfy the original bands. Its noisy sampled pixels are not asserted to be bitwise identical to the private worker image. Table vertices, faces and UVs remain bitwise equal in the editable source. Independent GLB decoding measures approximately 40 nanometres maximum world-coordinate error, under the declared 2 micrometre threshold, with exact faces and UVs.

## Retained failed and superseded work

The material and geometry alternatives remain complete failed trials with raw film and worker receipts. room_attempt_a contains a setup-only basis superseded before diagnostic trials after animation-context corrections; it is not presented as a passing attempt. retained_failures/cpu1_timeout/observed-result.json records the actual one-CPU timeout and the observed native release event. The original temporary payloads for that timeout were removed by pytest retention, so no complete receipt is claimed for that earlier failure.

## Restoration and scope

tools/retain_native_diagnosis_evidence.py packs every stable evidence file, including raw EXRs, source, dependency payloads, process receipts, snapshots, images, logs and XML. retained-data-manifest.json names the exact content-addressed parts. Its verify command checks the full archive and its restore command checks every restored byte. The manifest explicitly lists any transient exclusions. Historical absolute paths are preserved for provenance; this archive is evidence retention, with no live-session relocation claim.

The scenes qualify finite transform, primitive-dimension, material and light interventions plus ordinary authoring/verification dispatch. The independent fixture is a controlled route-reuse witness. Unique hidden-cause discovery, general topology/UV/time repair, a second complete TaskDriver production qualification, full P1 and final product visual acceptance are not established by these measurements. Those obligations remain in docs/development/execution_index.json.

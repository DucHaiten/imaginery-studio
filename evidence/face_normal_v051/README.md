# Native facial normal policy qualification

Accepted goal: IS-MASTER-2026-11-22-R1, WP04 and WP06. This is one authored
head-neck lip-control and normal-policy mechanism, continuing the retained
native actor surface adapter. Final character, natural speech, photoreal/anime
and full master-goal acceptance remain false.

The measured application is
0d4db13ea59bfa678ad17800c25b55cf26b3d908b06c5cfcd6e31ef57f8e9896,
an exact application successor of
415e587662d3b47933a3e145e78b24e188c70799377dc8d2490d6ba0ef2132a7.
The new opt-in is `target_linear`; omitted and explicit `geometry` behavior
remain unchanged. The API and basis semantics are documented in
[face_target_normal_policy.md](../../docs/api/face_target_normal_policy.md).

## Actual observed result

[Attempt B summary](attempt_b/summary.json) passes all 70 numerical checks.
[The separate root review](attempt_b/actual-native-review.json) directly
inspected seven native PNGs and both chronological contact sheets containing
all 24 actual H.264-decoded video frames. It accepts the bounded normal-policy,
surface-paint and portable continuation scope. The numerical summary is
unchanged and still carries its original pending-observer field.

- Maximum facial displacement: 9.640 mm. Maximum body displacement: 21.942 mm.
- Eight retained endpoint and off-key samples preserve protected positions
  and normal contributions exactly against the body-only control at the same
  pose. Original rest topology, part ownership, skin and UV identities remain.
- Independently decoded animated GLB corners differ from native by at most
  23.962 nm; normal components differ by at most 0.000000075895. The consumer
  independently evaluates actual Float32 targets, LINEAR weights/translations,
  quaternion SLERP, hierarchy and inverse bind matrices.
- Every component of the compiled native 512 by 512 base RGB and roughness
  maps matches the decoded GLB channels exactly. Original normal texels,
  dimensions, factors, sampler, transforms and unpainted assignments pass.
- The native video contains 24 rendered frames at 12 fps over two seconds.
  Rest, return and portable PNG bytes match. The fresh portable worker's raw
  EXR equals the initial rest EXR exactly; it also exports and consumes its
  own animated GLB.

The actual images are [rest](attempt_b/rest-front.png),
[interior sample](attempt_b/interior-front.png),
[open control](attempt_b/open-front.png),
[oblique view](attempt_b/open-oblique.png),
[round control](attempt_b/round-front.png),
[return](attempt_b/return-front.png) and
[portable reopen](attempt_b/portable-front.png).
The [native video](attempt_b/native-continuous.mp4),
[decoded frames 00 through 11](attempt_b/actual-video-review/frames-00-11.png)
and [decoded frames 12 through 23](attempt_b/actual-video-review/frames-12-23.png)
are retained with their actual identities and review record.

## Direct consumer artifacts

The [animated GLB](attempt_b/candidates/animated-c6eeca94d6b0.glb),
[posed GLB](attempt_b/candidates/posed-9ca1c8e126a6.glb) and
[portable worker's animated GLB](attempt_b/candidates/portable-animated-d7165b439242.glb)
are the actual artifacts produced during B. Their candidate receipts and
export sidecars are included without rewriting. Independent results are in
[glb-consumer.json](attempt_b/glb-consumer.json),
[material-consumer.json](attempt_b/material-consumer.json),
[the direct native/GLB channel observation](attempt_b/direct-native-glb-channel-observation.json)
and [portable-result.json](attempt_b/portable-result.json).

The actual portable ZIP has 20,859,819 bytes and SHA256
b376ad59f2a3139c05c806e36ea4012c217d0bbca4420b30a21888c116d38d5b.
Its direct publication uses the
[ordered three-part manifest](attempt_b/candidates/face-normal.imaginery-6fc005895f18.zip.parts.json).
Keep the manifest and its three listed part files in the same directory, then
run `python tools/reconstruct_binary_parts.py` followed by the manifest path.
The helper verifies every part and the complete reconstructed ZIP. The
[actual reconstruction receipt](portable-binary-parts-roundtrip.json) confirms
a fresh output with the same bytes and SHA256. The original ZIP remains
unchanged in the full retained evidence archive; only its direct raw-file
publication is replaced by parts. The original
[bundle receipt](attempt_b/bundle.json) and
[candidate receipt](attempt_b/candidates/face-normal.imaginery-6fc005895f18.zip.receipt.json)
are retained as produced.

## Source, regressions and preserved failure

[Source provenance](attempt_b/source-provenance.json) records the actual
checksum-verified MakeHuman CC0 mesh, HumanForge/Mediapipe semantic mapping
identities and retained licenses. The source keeps all 8,896 anatomical
triangle corner positions after Float32 packing. A conventional back UV seam
adds 26 duplicate vertices before actor ownership is established. The
authored controls use the existing `viseme_basis` open/round fields, with no
observed-speech claim. Source parts separately retain the neck collar, eyes
and uncontrolled support; the cheek stroke uses the ordinary owned surface
authoring route.

[The 101-pass regression](regression-101-0d4db13.json) records one existing skip
for the absent curated source head. [The 46-pass regression](regression-46-0d4db13.json)
covers the independent consumer, normal policy and actor surface together.
These scopes overlap and are not summed into a unique count. Every receipt
pins its exact test files and application basis.

[Attempt A](attempt_a/failure.json) remains failed. It produced eight numeric
samples and a native rest image, then the post-render harness mixed source
actor bindings with relocated snapshot dependency paths. The source-owned
clock comparison was corrected without changing application bytes. A separate
[actual-frame recheck](harness-relocation-recheck.json) verifies that correction;
B ran from a new project. A's original source, tool, output and failure remain
inside the exact retention archive.

The [application freeze](application-freeze-0d4db13.json),
[complete application file identities](application-files.json),
[source handoff](source-handoff.json) and
[harness freeze](qualification-tools-freeze-b.json) identify the measured code.
Exact changed implementation, tests, tools and consumed helper sources are
also retained under `qualification-code` in the full archive. The existing
main paint checker is not replaced by an older copy;
[the compatibility observation](inherited-paint-helper-compatibility.json)
records equal syntax trees for the generic functions and limits actually
called by this consumer, while preserving the distinct complete-file hashes.

## Complete exact retention

[The retention manifest](retained-data-manifest.json) names 242 ordered parts
for archive SHA256
61c0a16c253cc28b888f4302818d868bffe47a6a8b8b8fc23eaf149cd43d47cb,
241,188,026 bytes. It contains 1,954 files, 784 distinct file objects and all
40 raw EXR files from both attempts. Original projects, source captures,
native frame packets, portable archive, actual exports, candidate receipts,
source licenses, failed evidence and video review are retained.

[The actual roundtrip](retention-roundtrip.json) restored every retained file
to a fresh directory and verified its size and SHA256, the exact file set and
all raw EXRs. [Staging verification](staged-archive-verification.json) confirms
the published archive parts and manifest are byte-identical to that verified
generation. Restore through the existing
`tools/retain_native_diagnosis_evidence.py` verifier using this manifest.

The established public-retention policy enumerates omitted process locks and
workflow signing keys. It preserves receipt JSON bytes and does not claim
live authoring-session relocation or public re-verification of private HMAC
signatures. Actual portable scene reopening is proved separately by B's fresh
worker and its consumed original portable ZIP.

## Main integration recheck

After exact integration into the current repository, the same 46 normal-policy, independent-consumer and actor-surface cases passed with zero failures, errors or skips. The [integration receipt](../face_normal_integration_v051/summary.json) records application0d4db13e, the unchanged137 application/test/helper/configuration inputs and the current inherited paint helper. This later receipt supplements the original isolated101-case and46-case runs; their original bytes and scopes are retained and no unique combined total is claimed.

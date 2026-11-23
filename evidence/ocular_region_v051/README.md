# Ocular-region progress evidence

This package belongs to v0.5.1-progress.7 and accepted goal
IS-MASTER-2026-11-22-R1. It adds source-owned eyelids, rigid eye carriers, blink
and gaze to the retained anatomical specimen, using its existing oral geometry,
speech and body timeline. The application basis is
`0e7939b25432d6c9118a3d4f9a709bdd04d39ca2ca9816b4d0621d02ac85b204`.

The public operations are described in [the API document](../../docs/api/ocular_region_v051.md).
The [work index](../../docs/development/ocular_region_work_index.json) retains
the bounded implementation scope and the remaining product obligations.

## Actual E result

The root observer directly inspected thirteen actual native stills: front and
oblique open, half-closed, closed, reopened and both gaze directions, plus the
front return pose. The [original visual record](attempt_e/actual-native-stills-review.json)
is separate from the numeric consumer. Closed lids now show a lit surface at
both angles; the separate D diagnostic retains the earlier black backfaces.
The red cheek paint and calibration grid remain visible through the sequence.

The [independent GLB consumer](attempt_e/independent-consumer.json) passes all
ten top-level checks and all recorded nested predicates. It reads actual
native PLY geometry and independently decodes the exported GLB at seventeen
times, including every original body key and interval midpoint.

- Maximum native/GLB corner difference: 23.961898 nm.
- Minimum native lid-triangle clearance from the enclosing eye sphere:
  224.920827 micrometres. The GLB minimum is 224.921138 micrometres.
- Minimum retained source triangle clearance beside the original eye rim:
  3.302860 mm native and 3.302857 mm GLB.
- Largest closed upper/lower inner-edge gap: 1.041251 nm.
- Every compared metric UV coordinate is exact.

The actual GLB is distributed as [animated-glb.zip](attempt_e/animated-glb.zip).
Extract its single animated.glb member. The
[transport receipt](attempt_e/animated-glb-transport.json) records the exact
20,728,904-byte original GLB and verifies the extracted bytes. The uncompressed
artifact is also retained in the raw evidence archive.

The separate [B continuation](attempt_e_continuation_b/summary.json) finishes
the actual native video: 88 frames at 48 fps, 384 by 384 pixels, lasting
1.833333 seconds. Its source and render identity stay fixed. All 62 previously
completed frame records remain exact; 26 additional native frames complete the
sequence. Actual runtime settings are recorded separately: the original group
used 2 CPU threads and the resumed group used 8.

The [review MP4](attempt_e_continuation_b/native-speech-review.mp4?raw=true)
copies the original video stream without re-encoding its frames. The
[media consumer](attempt_e_continuation_b/speech-review-mux.json) verifies every
decoded RGB frame and presentation timestamp, the retained 29,952-sample WAV
at 22,050 Hz and zero measured source-audio sample offset. The audible AAC
track is a review derivative; the exact PCM WAV remains retained.

The [independent actual visual review](continuation_review/independent-final-visual-review.json)
observes all 88 decoded frames through six unscaled contact sheets, eleven
individual decoded frames and both portable native PNGs. It records closure,
reopening, gaze and continued mouth/head motion. It does not claim normal-speed
playback assessment, audio listening or natural acting quality.

A fresh portable interpreter renders the closed and neutral-return states,
exports another animated GLB and passes the
[same independent consumer](attempt_e_continuation_b/portable-consumer.json).
Both PNGs and both original raw EXRs are byte-identical; their measured raw
mean and maximum pixel differences are zero. These are the actual B results,
not a rewritten successful result for the interrupted E qualifier.

The oblique closed still contains a dark line or gap at the jaw/neck boundary.
The [separate still review](continuation_review/independent-native-stills-review.json)
retains that finding without assigning its cause. Grey calibration materials,
simplified eyes and visible image grain also remain open character-quality
findings. The next implementation frontier is the jaw/neck causal diagnosis
and continued complete-character appearance on the retained source.

## Source ownership and composition

The starting archive is the exact progress.6 oral project, 49,365,787 bytes,
SHA256 `cd5009e5dea00436fad5c87f08a16a70f15420ea47a40fb02afd86463c7c6e1b`.
Its pinned MakeHuman correspondence and source identities are recorded under
[geometry](geometry). The new adapter follows the original ordered rim,
including the folded lacrimal region. It keeps a fixed collar reconstructed
from declared source triangles before extending the moving lid surface.

All 10,256 original positions and UV rows remain exact. Only the declared
socket faces are replaced; a complete kept/removed partition preserves the
remaining material-domain ancestry and paint. Original skin rows outside the
two eye spheres are unchanged. Normal changes are confined to the declared
incident boundary and the existing facial normal owners. The old oral parts,
joint frames, body pose entries, root translation and body key times remain
unchanged.

Each added eye carrier fits a proper rigid frame to the original skinned eye
at the original four body keys. Corrective local carrier poses then use the
ordinary motion interpolation. Gaze is parented beneath that carrier. The
consumer independently reconstructs this rule at thirty-nine times per eye;
the largest decoded globe residual is 4.481123 nm. Between keys, the specified
carrier interpolation differs from fitting the source eye again at that
instant by up to 0.672513 mm on the left and 0.474297 mm on the right. Those
diagnostics are retained separately from equation accuracy.

Both original speech ancestors retain their basis, original key coefficients
and jaw signal. Added blink crossings share the same clock. Typed semantic
JSON references permit path relocation while still checking current raw file
hashes and the complete referenced content. Unknown controls, stale bindings,
changed protected source and competing gaze ownership are rejected.

The four lid parts share a separate clone of the original skin material with
native two-sided shading enabled. The source skin material is unchanged, and
all four actual GLB primitives have doubleSided=true. The material represents
a thin two-sided lid surface; the consumer checks the exact clone inputs and
the exported flags.

## Geometry bounds and measured scope

The [geometry reports](geometry/README.md) give continuous triangle/globe
clearance bounds for the sixteen adjacent blink-target intervals in the rest
construction: 180.85 micrometres on the left and 182.45 micrometres on the
right. They also check oriented triangle area and Float32 degeneracy. Separate
self-intersection checks sample thirty-three endpoint/midpoint states.

The seventeen native/GLB geometry observations include the real body
deformation. Their positive clearances are measured samples. Neither these
samples nor the local rest-frame bounds are labelled as a continuous collision
proof for arbitrary body animation. The specimen retains its grey calibration
appearance and simplified eyes; final photorealistic or anime character
quality and natural acting remain outside this mechanism acceptance.

## Preserved failures and independent diagnosis

- A retains the surface-coverage failure caused by comparing removed,
  unreferenced socket vertices as visible geometry. The correction measures
  referenced corners and independent face centres while retaining separate
  exact source-ownership checks.
- B retains the folded construction, its original consumer result and the
  public-render dependency-identity failure. The retrospective geometry check
  records forty-two nonadjacent crossings per eye in that rejected variant.
- C retains actual composed-pose intrusion, including the original rim
  penetration at the previously unobserved 1.2-second body key. Its minimal
  isolated replay package reproduces the independent diagnosis with original
  C data and frozen decoder sources while denying access to original scratch
  inputs and the working repository.
- D retains both complete native open/closed diagnostic jobs. Four sampled
  black pixels hit single-sided lid backfaces. The original images, raw EXRs,
  picks, requested source and compiled dependencies remain unchanged.

[Carrier diagnosis](carrier_diagnosis/README.md),
[original diagnostics](diagnostics/README.md) and
[D backface evidence](diagnostics/d-native/README.md) retain their own manifests
and scopes. The raw archive additionally contains the complete selected A/B/D
input package, the isolated C replay package and B's exact original diagnostic
GLB. Inherited failed-attempt undo/journal payloads are identified by hash in
the selection records; the final E project retains its full history.

The original E qualifier remains not finalized. Continuation A retains its
[owner-lineage refusal](attempt_e_continuation_a/failure-video-7b2338d29c49.json).
The successful B continuation preserves its original contract and producer.
The later canonical recovery helper was adopted only after B completed;
[its integration receipt](continuation_tooling/canonical-resume-integration/receipt.json)
records twelve passing recovery tests, unchanged B evidence and unchanged
application bytes. This later helper test is separate from the native
production already measured by B.

## Regression evidence

[Carrier integration](carrier_regressions/README.md) retains the original
oracle-basis failure and the corrected thirty-case pass on unchanged 0e7939
application bytes. The correction evaluates the independent carrier oracle
from original Float64 source skinning and separately records Float32 output
spacing; it does not replace the failed receipt or weaken the algebraic bound.

[Consumer regressions](consumer_regressions/test-receipt.json) retain eleven
passing cases and the exact tested source bytes. They include actual off-key
gaze and carrier equations, original mixed skin weights, sphere intrusion,
single-sided material mutation, preserved speech and a fresh portable
consumer with its original source unavailable.

[Earlier regressions](regressions/README.md) keep their own implementation
bases: the regional relocation failure and focused correction, the separate
167-case surface suite on bd27bc, and the source helper evidence. These scopes
are not added together into a purported current unique-test total.

## Retention and publication

The [exact retention roundtrip](retention-roundtrip.json) verifies restoration
of the selected raw source, failed attempts, native images, EXRs, video frames,
portable projects, consumer outputs and review records. The
[retained-data manifest](retained-data-manifest.json) identifies the original
archive parts and retained inputs. Restoration uses those content identities;
historic review and failure bytes are not relabelled or rewritten.

For GitHub distribution, the original archive parts are carried inside lossless
ZIP containers under [retained-transport](retained-transport/transport-manifest.json).
First use the [transport helper](../../tools/transport_retained_evidence.py)
with that transport manifest to reconstruct the original parts and verify their
identities. Then use the [existing retention core](../../tools/retain_native_diagnosis_evidence.py)
with the unchanged retained-data manifest. Raw parts are reconstructed by this step and
are not duplicated directly in the published repository. The separate
[transport proof](transport-proof.json) verifies that this packaging layer
recreates the same original parts and archive bytes; it does not rerun or
replace the native qualification. [Assembly instructions](transport-readme.md)
give the exact helper mode, original archive identity and existing core route.

The [bounded qualification decision](../../qualification-receipts/ocular-region-qualification-decision-v051.json)
is a prepublication gate for this payload. It records that the ocular mechanism
and declared consumers pass, while final character, game, film and Studio
acceptance stay open. Actual GitHub branch publication and remote blob
verification are recorded separately by the publisher.

The qualifier source used by E is retained verbatim as
[qualification-source.py](attempt_e/qualification-source.py), SHA256
`e6486e6eacafa4f5afee1968ee30933fdf20bcf6d79fb257c6d3cd86ce686b9c`.
It authors through ordinary public commands, freezes the application basis,
observes independent exact-source capture branches, exports real media and
opens the portable project in a fresh interpreter. Numeric reports leave
visual acceptance pending for the actual observer records; those original
reports are not rewritten after observation.

The scope decision for this progress increment is kept separate from final
product acceptance. The six representative character outcomes, one detailed
small-town game and the two film modes continue under the current
[qualification policy](../../docs/development/qualification_policy_2026_11_23.md).

# Native facial endpoint normal policy

This WP06 mechanism continues the retained native actor surface adapter under
goal IS-MASTER-2026-11-22-R1. The predecessor application is
415e587662d3b47933a3e145e78b24e188c70799377dc8d2490d6ba0ef2132a7.
The initial successor implementation is
0d4db13ea59bfa678ad17800c25b55cf26b3d908b06c5cfcd6e31ef57f8e9896.

## Choosing the representation

The optional facial composition argument `normal_policy` accepts `geometry`
and `target_linear`. An omitted argument keeps the existing `geometry`
behavior. Native rendering under that default recalculates vertex normals from
the currently morphed geometry before the configured actor deformation.
No equivalence between those recalculated normals and interpolated glTF target
normals is claimed by the default policy.

`target_linear` explicitly chooses interpolated endpoint shading directions.
Both the native CPU actor path and animated glTF consume the same canonical
Float32 base and target normal deltas. The facial normal vector is formed
before skinning and is normalized after the existing weighted skin transform.
This representation describes shading normals. It does not promise geometric
normals of the intermediate morphed surface.

The public routes are `face.compose_body`, `face.from_audio` and
`face.from_video`. Each exposes `normal_policy` through normal Studio tool
discovery. The existing actor and body motion arguments choose the retained
native owner. `face.compose_body` can attach `target_linear` to an existing
native facial performance; the operation creates a new binding record and
retains the prior performance record. The same argument reaches
`author_actor_face_clip` through the existing face producer path.

## Shared basis and ownership

The rest mesh, its original part partition, skin and source metric domain
remain authoritative. No actor is relabelled as a rigid owner. Imported glTF
skin and morph owners remain outside this adapter.

The shared basis is computed from the retained rest mesh and the already
checksum-bound facial deformation arrays:

- Normalize each original authored rest normal, then pack the result as
  little-endian Float32. If the rest mesh has no authored normals, obtain the
  base directions through the existing geometric normal evaluator first.
- For each target, identify vertices whose position delta is nonzero. Find
  triangles incident to those vertices. A vertex belongs to that target's
  normal support only if it is incident to one of those triangles and is
  already inside the active facial ownership mask.
- Evaluate geometric endpoint normals at rest plus that target's positional
  delta. Pack endpoint directions as Float32, subtract the canonical Float32
  base, and pack the resulting owned delta as Float32.
- Write exact zero normal deltas outside that support. A zero position target
  has zero normal support. Protected neck, collar, eye and other original
  parts keep their base directions under facial composition.

Support follows the actual active owner and triangle incidence. It is not a
mask selected for the qualification specimen. A protected vertex can be
adjacent to a moving triangle while retaining its authored shading direction;
this is the explicit ownership contract of `target_linear`.

`normal_basis` in both the actor's `facial_composition` and its referenced
`face_performances` record contains the schema, policy, Float32 component
type, vertex/target counts and SHA256 identities of the base directions,
target deltas, active mask and derived support. The existing deformation
artifact identity binds the positions, topology, targets, weights and clock.
Native evaluation and export recompute and verify these identities. Missing,
altered or inconsistent records fail before consumption.

The NPZ data format is unchanged. Canonical normal arrays are derived from
the pinned input arrays and are shared by `compose_actor_rest` and
`export_actor_face_binding`. Evaluation receipts retain the policy, basis
identity and minimum normal-vector length across the authored clock.

## Continuous clock admission

The vector length must remain greater than 0.000001 throughout every linear
weight interval. Validation computes each vertex's analytic minimum length
along each interval, including an interior extremum. Checking keyframes alone
would miss a vector that crosses zero between valid endpoint directions.
Negative weights and weights above one remain admissible when the complete
interval satisfies the same bound.

For a delayed onset, animated export inserts adjacent representable Float32
clock keys between the held base pose and the first facial weight. The normal
check also includes that base-to-first segment. The direction threshold is
fixed by the representation and is not tuned for a specimen.

The opt-in policy currently requires native CPU deformation with the actor's
`skin` normal policy. A GPU backend or a conflicting geometry-normal override
is rejected explicitly. Existing behavior for other facial and actor policies
is unchanged. The retained-surface animated/source export route admits the
opt-in only after the exact policy and normal-basis validation succeeds;
static snapshots continue to support the prior geometry policy.

## glTF consumer contract

The exporter writes the canonical base directions to `NORMAL` and the shared
target deltas to each morph target's `NORMAL`, with the same axis conversion
used by positions. Morph targets are applied before skinning. Linear joint
rotation animation is evaluated with quaternion SLERP by the independent
consumer. The normative ordering and animation semantics are described in
the [Khronos glTF 2.0 specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html),
sections 3.7.2.2 and 5.8.2.

The independent qualification consumer decodes actual GLB Float32 accessors,
weights, joint channels, hierarchy and inverse bind matrices. It compares
world-space triangle corners and normalized directions to saved native
snapshot PLY buffers at retained keys and off-key times. It does not call the
native actor interpolation or deformation helpers to produce its GLB result.

Primitive matching uses stable source entity and part IDs. Derived private
paint material IDs may differ when dependencies are frozen into another
location; their names are not evidence of channel equivalence. The separate
material consumer verifies assignment isolation, original map dimensions,
independently evaluated ordered strokes, decoded color/roughness/normal
channels, factors, texture transforms and samplers.

## Qualification scope

`tools/qualify_face_normal_v051.py` builds a retained MakeHuman anatomical
source using the existing checksum-verified template and semantic map. It
keeps source mesh/license IDs and a vertex correspondence trace. A standard
back seam is authored before actor ownership, retaining every anatomical
triangle's Float32 corner positions. The existing viseme basis supplies
authored open/round controls, combined with nonzero two-joint motion and an
ordinary owned cheek stroke. No observed speech is asserted.

The run retains native sources, cameras, snapshots, PNGs, raw EXRs, continuous
video frames, actual static and animated GLBs, independent consumer reports
and a fresh portable-project worker. Protected-region comparisons use the
body-only control at the identical pose, so ordinary body movement is not
mistaken for facial leakage. Returning to rest and opening the portable source
are checked against the original numerical buffers and raw native frame.

The implementation regression and source freeze are in
`evidence/face_normal_v051`. Attempt A remains a recorded harness failure:
post-render measurement mixed a source actor binding with relocated snapshot
dependency paths. The application produced the native frame successfully; the
harness was corrected to evaluate the authoritative source at the captured
time and compare the actual retained buffers. Attempt B used a fresh project
on the same frozen application.

Attempt B passed all 70 summary checks. Across eight endpoint and off-key
samples, independently decoded animated GLB corners differed from native by
at most 23.962 nanometres; normalized normal components differed by at most
0.000000075895. Facial displacement reached 9.640 millimetres and body motion
21.942 millimetres. Protected facial position and normal contributions were
exactly zero at each observed time. All 512 by 512 base-color RGB and packed
roughness G components matched the compiled native maps exactly. Source map
dimensions, normal texels, UVs, original part assignments and sampling settings
were retained.

The native sequence contains 24 frames at 12 fps over two seconds. The fresh
portable worker re-rendered the return state, then independently consumed its
own animated export. Its raw EXR pixels matched the original rest frame
exactly. Rest, return and portable PNG bytes also match. The root reviewer
directly inspected seven native PNGs and chronological contact sheets of all
24 actual H.264-decoded frames. The separate
`attempt_b/actual-native-review.json` accepts the bounded normal-policy,
surface-paint and portable continuation scope. The original numerical summary
is retained unchanged and does not supply visual acceptance itself.

The nine-file application regression records 101 passing tests and one
existing skip for a curated source head absent from the checkout. The combined
consumer, normal-policy and actor-surface scope records 46 passing tests.
These overlapping scopes are not added into a unique total.

This is one authored head-neck lip-control and deformation mechanism specimen
within WP06. It does not add another final character benchmark or claim
natural speech, final character quality, photoreal/anime acceptance or full
master-goal completion.

The same46-case normal-policy, independent-consumer and actor-surface suite also passed after exact main integration with the current inherited paint helper. The separate [integration receipt](../../evidence/face_normal_integration_v051/summary.json) retains the unchanged application and137 source/test/helper/configuration identities. It supplements the original isolated receipts without changing their source basis.

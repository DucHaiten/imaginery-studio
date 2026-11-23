# Retained oral binding and public facial consumption

This operation continues the existing native actor, retained mesh parts,
material surface domains, facial composition and GLB export. Its measured scope
is one source-owned oral articulation mechanism within WP04/WP06 of
IS-MASTER-2026-11-22-R1. It does not add a character benchmark population or
declare a finished character or natural speech result.

## Public operation

`face.bind_oral_region` requires `actor_id` and either an explicit `definition`
or `profile: makehuman_hm08` with a `source` object. The existing actor must own
one retained native mesh entity, have valid rest/skin correspondence, and use
the CPU deformation backend. Imported glTF skin or morph owners and active
imported clips are rejected by the retained-source ownership check.

`expected_revision` uses the normal StudioService and ProjectStore transaction
boundary. `expected_rest_mesh_identity` can also pin the caller's observed rest
coordinates and triangles. The operation builds a complete source proposal,
validates it, and commits one `source.replace` event at that captured revision.
A rejected or stale request leaves the authoritative source unchanged. Staged
immutable files can remain unreferenced after a rejected proposal.

The operation appends components without rewriting old PLY files, original
vertex/triangle indices, source UVs, material assignments, surface domains or
stroke records. It appends a jaw joint with a proper rest frame and inverse
bind. Existing joint records are copied exactly; attaching a child never
recalculates an existing parent frame. Existing body key values and clocks are
preserved while their target rig identity is explicitly rebound.

If a facial composition exists, `rebind_existing_performance: true` is required.
The old performance record remains historical. A new record keeps its exact
offsets, weights and clock, pads added oral vertices with zero offsets, and
rebuilds the rest and normal identities. The operation does not infer a new jaw
animation for that old performance. A subsequent ordinary audio producer
consumes the stored oral binding. Existing actor-surface ownership is rebuilt
against the extended rest mesh while retaining the original painted domain.

An actor that already has an oral binding is rejected by this initial operation;
it does not silently replace or merge an existing oral owner.

## Explicit definition

The reusable definition contains:

- `skin_part_id`, identifying one existing retained part.
- `jaw_weights`, one source ownership fraction per vertex of that part.
- Optional `skin_transfer`: `parent_fraction` (default) or
  `source_total_fraction`.
- `soft_weights`, finite nonnegative soft-tissue amplitudes per vertex.
- `lip_rims.upper` and `lip_rims.lower`, separate retained vertex sequences.
- `jaw`, containing a new `joint_id`, existing `parent_joint_id`, `pivot_m`,
  transverse `axis`, longitudinal `direction`, `angle_limits_deg` and all five
  `viseme_angles_deg` entries.
- `components`, with stable new `part_id`, `role`, `material_id`, optional
  material definition, explicit retained geometry and per-vertex jaw fractions.
- Optional retained source references and source provenance.

Roles are `upper_teeth`, `lower_teeth`, `lining` and `tongue`. Upper and lower
dental components must have exactly zero and one jaw ownership respectively.
They bind to the upper parent and jaw as rigid geometry. A lining may carry both
influences and retains every triangle spanning that ownership boundary. It is
declared deformable rather than included in the rigid dental measurement.

`parent_fraction` preserves the original explicit-definition behavior. It
splits the declared parent's existing influence inside nonzero jaw support;
every other prior influence stays unchanged. `source_total_fraction` explicitly
reserves the declared fraction of the complete prior row weight for the jaw and
scales every original influence by the complement. Their relative proportions
remain unchanged in that remaining share. Both policies require an existing
influence from the declared parent and preserve every zero-support index/weight
row exactly. If adding the jaw would exceed four nonzero influences, the
operation rejects the request without dropping an influence. Retained facial
protected vertices cannot acquire jaw or soft-field support.

Source-total transfer changes supported vertices under articulated body motion
even when the jaw angle and facial weights are zero: that supported part of
the prior neck/head mixture is now owned by the jaw's head-parent transform.
The binding explicitly records this neutral body-motion rebind. The rest
positions, UVs, old joint frames, body keys and every zero-support row remain
unchanged. The MakeHuman profile declares `source_total_fraction` using its
pinned official jaw-descendant fractions; it does not multiply that source
fraction by the former generic head-joint share.

The persisted `actor.oral_region` record pins the rest, rig, skin, original part
files, added component files, source mapping, support arrays and jaw controls.
It also records `skin_transfer` and a byte-hashed JSON copy of the complete
pre-bind skin at `rebind.previous_skin`. Consumers reconstruct every original
row under the declared policy and compare it exactly with the retained skin;
changing a policy label without its corresponding rebind is rejected.
Its identity ignores relocatable dependency path strings while retaining their
content identities. Native preparation, facial evaluation and GLB export
validate these dependencies again.

## Pinned MakeHuman adapter

`profile: makehuman_hm08` additionally takes `jaw_parent_joint_id`, optional
`jaw_joint_id`, optional `skin_part_id` (default `anatomy`) and retained source
references for base OBJ, the existing anatomy correspondence NPZ, official rig,
official weights, teeth and tongue OBJ/MHCLO/material/diffuse inputs. References
must resolve inside the project and match the profile's pinned byte identities.

The actual teeth_base and tongue01 assets were independently byte-matched to
the official makehuman_system_assets ZIP and the pinned mirror
simgine/simgine at commit 86fcd2ee908326a280e93f6e4142ccc3c41a948c. The default
rig and weight source is makehumancommunity/makehuman at commit
a8bc2d54ff0ac92e78ff71431b1023eda42bf482. These asset and rig data declare CC0.
The [retained source manifest](../../evidence/oral_region_v051/source-package/manifest.json)
records exact files, copyright/source identifiers, upstream material scope and
verification receipts. The [source-package readme](../../evidence/oral_region_v051/source-package/README.md)
records the inspected mapping conventions and independent topology checks.

The adapter recovers a canonical affine from the current Float32 anatomy and
its original vertex correspondence. The maximum admitted component residual
is 0.1 micrometre. This profile does not perform a new visual alignment or claim
support for an arbitrary non-affine head crop.

MHCLO coordinates use the source's signed three-vertex coefficients and scaled
offsets. Scale on each source axis is the declared reference-vertex separation
divided by its declared denominator. Negative coefficients and decimal row sums
are kept; they are not clamped or normalized as skin weights. Tongue01's direct
source references use their original base vertices.

The source teeth have 32 separate tooth shells and one connected lining. The
adapter preserves all 7,120 original triangles, splits the 16 upper and 16 lower
shells by their actual helper references, and retains the complete 3,536-triangle
lining including its 34 cross-boundary triangles. The tongue retains all 448
triangles. Source OBJ position/UV corner pairs are explicitly packed into native
per-vertex UVs, with correspondence arrays retaining every original corner and
its original double-precision UV value. OBJ bottom-origin V is converted once
to native bitmap/PLY and glTF top-origin V with `v = 1 - source_v`, matching the
ordinary OBJ importer. Each component records this conversion in
`source.uv_conversion`; the independent consumer derives it again from the raw
OBJ instead of trusting that record. Source texture bytes remain unchanged.
Normals are generated from original mapped vertices before UV duplication.

The new stable part IDs are `oral-upper-teeth`, `oral-lower-teeth`, `oral-lining`
and `oral-tongue`. The original anatomy, collar and eye IDs remain unchanged.
Diffuse textures retain their source dimensions and bytes. PBR roughness and a
neutral diffuse factor are an explicit material adaptation; the legacy tongue
lit-sphere shader is not presented as a native PBR source. Byte counts and
license fields remain in provenance and are not renderer texture properties.

The official jaw uses the posterior `joint-mouth` helper as its head and source
body vertex 991 as its tail. The named `joint-jaw` helper is not used as a hinge.
The official rotation plane supplies the transverse hinge direction. The actual
lip fold is a closed 38-vertex quad edge loop through upper vertex 474 and lower
vertex 493, with lateral corners 432 and 7192. Its upper and lower interior arcs
are separately owned; mixed corner weights are retained.

Official weights are accumulated and normalized in Float32 in the source's
bone/row order, duplicate rows are merged, and normalized entries at or below
0.0001 are discarded as in the inspected upstream loader. There is no
post-threshold renormalization. Jaw-descendant weights and oris weights are
aggregated separately and intersected with the existing facial active ownership.
The complete raw and derived weights remain inspectable. This prevents small
upstream jaw weights in the already protected cropped neck from changing that
retained ownership.

## Face and joint consumers

`face.from_audio` resolves the stored oral binding when it targets that actor.
The existing `media.speech_to_face` orchestration generates a real WAV, obtains
the model's aligned phoneme intervals, and passes the exact audio and sample
clock to `face.from_audio`. It uses the same five public controls: open, round,
wide, teeth and closed. The MakeHuman profile declares jaw endpoint angles of
18, 9, 4, 3 and 0 degrees within its 0 to 30 degree hinge interval.

Soft fields shape the actual source lip rims. Dental shells receive zero facial
position offsets and zero facial target-normal offsets. At a sampled time the
linear facial weights determine a fixed-axis hinge angle. Native composition
adds that rotation to the existing effective actor pose before ordinary FK and
skinning. The selected body motion and facial weights share their existing
composition clock. A separate nonzero manual or body animation of that owned
jaw joint is rejected.

An existing or arbitrarily named observed morph basis does not gain an inferred
jaw rotation simply because oral parts were added. This slice's demonstrated
public producer is aligned audio through `media.speech_to_face`.

For an oral composition with a delayed `start_seconds`, the first facial weight
vector must be exactly zero. The selected body's first actual FK transforms,
including root translation, must also equal the actor's held transforms. These
checks reject an unrepresentable onset jump before source commit. They do not
shift timestamps or relax the native/GLB comparison. Existing non-oral
composition behavior remains unchanged.

## Retained speech and review audio

Every generated WAV, raw phoneme manifest and derived alignment is stored under
its actual full-byte SHA identity. Repeating an equal stochastic speech request
preserves the earlier audio and source records. The voice cache and source
receipt bind both the model and configuration bytes. Reopening an existing
project consumes its retained WAV/alignment without depending on the source
asset staging directory.

The demonstrated default voice is `rhasspy/piper-voices` tag `v1.0.0`, revision
`375a0fe641dea077c2a47b4e9a056d6da521eed3`, `vi_VN-vais1000-medium`. Its ONNX
SHA is `ec7c89e2c85f4d1edc24b6120c18aaf1bda614f06b511567eb9c7c0de15e2dab`
and configuration SHA is
`fafb9da1354ed4b77c31af228ed41fb41cd825c14cffa105454b25e6ae751ee0`.
The original repository declares MIT; the retained model card attributes the
VAIS-1000 corpus under CC-BY-4.0. Original source URLs, model card, attribution,
wheel identities, installer verification and separate actual repeated-request
receipts are retained in `evidence/oral_speech_runtime_v051`. The normal model
installer fetches the pinned ONNX; this portable specimen retains the produced
audio and alignment.

The native video encoder remains silent. The qualification records a separate
ffmpeg review mux with the exact retained public WAV at the same zero start
offset. It preserves the original native video and WAV, full command, output
identities and decoded video pixel/PTS comparison. AAC is a lossy review
derivative: decoded PCM correlation, error and measured cross-correlation lag
are reported separately from source byte identity, with actual audio PTS and
sample rate. Audio is not shortened to the nearest video frame. True public
viseme peaks are rendered explicitly as well as sampled in the uniform native
sequence.

## Normal policy and GLB

The existing missing/default `geometry` facial normal behavior remains as before.
The explicit `target_linear` policy retains the shared canonical Float32 base
and target-normal basis introduced in the prior slice, including its analytic
non-singularity checks. Native skinning and GLB consume that basis before the
same joint transforms. It is an interpolation of endpoint shading directions,
not a claim that recomputed geometric normals are identical at intermediate
times.

Protected positions and protected shading normals have different support.
Position support follows the nonzero soft-field offsets and jaw skin fractions.
For each target, normal support also includes active vertices on triangles
incident to an offset vertex, even when a particular incident vertex has zero
position offset. This is the existing `target_linear` contract. Both checks
compare against the same-time body-only source, using the retained skin policy.
They do not compare a moving body against an unrelated rest pose.

The retained MakeHuman specimen has 4,119 protected source positions and 4,025
protected source normal rows. A position-only normal mask would incorrectly
include 94 vertices owned by the canonical target-normal basis. Four source eye
vertices have no triangle corners, so observed PLY coverage is 4,021 protected
normal rows; the remaining four receive an explicit source-equation check.
The independent checker compares every actual corner, preserving duplicate
corner visibility instead of replacing observed normals with expected values.

Animated export adds the jaw rotation channel to the existing selected composed
clip. Constant-axis linear angles are represented by glTF quaternion SLERP,
keeping upper and lower dental geometry rigid between authored keys. Morph
POSITION/NORMAL deltas precede skinning as specified by the primary
[glTF 2.0 specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html),
sections 3.7.2.2 and 5.8.2. Static export consumes the actual posed native source.
The actor-surface adapter preserves metric UVs, stable source part IDs and the
painted material domain through native deindexing and both export modes.

The independent oral consumer decodes the actual GLB bytes and samples its
weights, SLERP joints, morphs and skin at keys and genuine interior times. It
checks rigid dental distances, exact ownership, source-corner correspondence,
source jaw equations, lining/tongue fractions, materials and retained paint.
Negative cases include an incorrect interior jaw rotation whose original keys
remain unchanged. Reopening uses the actual portable project in a fresh process
without reading the original scratch asset package.

## Qualification records

The current work index records the exact application and tool bases, failed
attempts, actual source/audio/camera/time inputs, rendered PNG/EXR, native video,
review audio mux, GLBs, portable source, independent checks and separate actual
observer receipt. Passing numeric checks does not supply visual acceptance.
The six-character, game and film obligations of the accepted master goal remain
separate from this mechanism specimen.

# Source-owned smoothing for attached quad surfaces

`actor.smooth_surface` authors a smoothed child surface through the existing
ProjectStore and StudioService path. It uses the existing Catmull-Clark operator
on a declared welded control cage, retains the original source and exact
correspondence, and replaces the selected geometry and attachment binding in
one undoable revision. The parent remains the owner of skin, morphs and clocks.

## Request

The required fields are `attachment_id` and `expected_binding_identity`.
`expected_revision` provides the ordinary source revision guard.

`levels` is an integer from 1 through 3, default 1. Booleans and fractional
values are rejected. A level changes source geometry; it is not a renderer
setting or a claim that a source asset requested subdivision.

`profile` selects one of two explicit source routes:

- `explicit_quads` requires `cage.quads` and `cage.welded_vertex_indices`.
  Every quad has four current render-vertex indices. Its triangles must appear
  in the current source as corners 0-1-2 then 0-2-3, in the same complete order.
  The weld array has one integer per current render vertex and contiguous
  indices starting at zero. It states which UV-seam duplicates share one
  geometric control vertex.
- `retained_makehuman_quads` reads the original polygon and corner mapping
  from the exact retained `makehuman_hm08_cards` ancestry. It checks every
  binding identity, source owner and topology, then reconstructs the original
  importer corner order from the retained OBJ. It consumes current authored
  positions and UV values. It does not refit from old MHCLO positions.

Both routes require one source part with ordinary geometry and material
metadata. The selected part may contain current manual geometry and UV edits.
Welded duplicates must have exactly equal current effective positions before
Float32 rounding; otherwise smoothing rejects the request rather than losing
their distinct edits. Every cage vertex must be used. Shared edges must be
consistently oriented, and each vertex must have one connected face fan.

## Geometry, UV and live control

The current parent-rest displacement is carried into the child's effective
rest cage before smoothing. Catmull-Clark uses the existing cubic boundary
rule. Geometric normals are recomputed on the smoothed welded mesh and then
duplicated across UV seams.

UVs retain the piecewise-linear map of each original triangle. Subdivision
does not replace the two original triangles with a bilinear quad map. This
preserves existing chart orientation, including an already reversed triangle.
Each output triangle remains in one original chart; its signed coverage is
checked with a Float32 quantization bound. Distinct authored UV stencils stay
separate even when their numeric coordinates happen to match.

The operation rebinds the smoothed part using the original deformation profile
and excluded-joint policy. `vertex_lbs` retains its nearest-vertex rule;
`surface_weight_lbs` transfers current parent fields from eligible triangle
coordinates. The existing four-influence limit still applies. Rig, skin,
facial/oral/ocular control, timeline, parent geometry, materials, lights,
camera and other entities remain unchanged.

## Retention and result

The result returns the ordinary attachment binding, a `smoothing` reference,
the measured report, exact owned write paths and the new revision. The source
part retains `authoring.quad_smoothing`, an immutable JSON witness containing
the original mesh, original binding, consumed source references, current
effective cage and sparse position/UV correspondence. These references are
part of ordinary project dependency capture and relocation.

Failed preflight leaves the authored project revision and consumed inputs
unchanged. A conflict after content-addressed outputs have been produced may
leave unreferenced immutable outputs, as with the existing attachment route;
the current source still commits atomically or remains unchanged.

This version rejects additional owned part metadata, including an existing
smoothing witness, paint or independent material-coordinate ownership. It
does not silently discard or migrate those records. Consequently this is one
declared smoothing operation on an eligible current cage. Repeated smoothing
of its output needs explicit ancestry and changed-triangulation migration,
which is outside this operation's current accepted scope.

The producer does not accept visual quality. Actual native images, animation,
GLB consumption and reopened output supply separate evidence. The existing
character, game and film acceptance criteria remain unchanged.

## Verification scope

The implementation tests use an analytical square and an articulated fin,
independent from the actual character. They exercise cubic boundary positions,
UV chart coverage and retained seam owners, source edit preservation, invalid
cages and ancestry, both deformation profiles, public undo, stale requests,
animated GLB/native agreement and dependency relocation. The character uses
the same public operation and is verified separately on its recorded source.

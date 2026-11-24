# Curved cloth source and delivered normal policy

This bounded P2 operation continues an existing edited, painted six-chart room
curtain. The selected task is P2-CLOTH-NORMAL-01. Its requirements and actual
acceptance are recorded in the work index and qualification evidence.

## Owned operation

`authoring.edit` and `authoring.step` accept the `cloth_refinements` list. Each
item names `entity_id`, optional `part_id`, `expected_mesh_sha256`,
`expected_domain_sha256` and `to_grid`.

The admitted destination grids are 192 by 64 and 384 by 64. The source must be
the retained 48 by 64 detail grid, or the retained 192 by 64 normal refinement
when advancing to 384 by 64. Grid sizes are segment counts; explicit aliases
keep the two broad surfaces and four thickness strips in separate charts.

Use the existing session identity, expected checkpoint, base revision and
action identity. The session owns the cloth entity, checks source concurrency,
and records the operation in its ordinary edit ledger. Replaying the same
action returns the same checkpoint with `replayed: true`. A same-grid request
validates the retained source and reports no geometry change.

Wrong mesh or domain identities, unsupported grids, mismatched chart ownership,
modified baselines, changed topology and forged correspondence fail before
publishing a source change. A multi-part request is fully prepared before new
geometry is retained. A producer replay validates the refined grid and stored
normal policy while preserving subsequent compatible authored edits.

## Geometry and material correspondence

The operation evaluates the original parametric folds at the destination grid.
It bilinearly transports the actual current displacement from the retained
baseline on the two broad surfaces and linearly transports the edge strips.
Every existing sample, including every seam alias, overwrites its matching
destination sample exactly. Subdivision therefore samples actual curvature
between authored points while keeping their positions.

Presentation UVs and the independent metric SurfaceDomain follow exact integer
weights with Float32 ties-to-even rounding. The operation interpolates the
actual retained coordinates rather than regenerating them from nominal cloth
dimensions. Domain identity, six chart identities and the source paint stack
remain unchanged. The derived domain stores its input mesh, immutable baseline,
five fold parameters, source and destination grids, normal policy and complete
retained-index correspondence. Its reader reconstructs positions, faces, UVs
and stored normals before accepting the witness.

Normals use `angle_weighted_actual_mesh_v1`: the corner-angle weighted normal
field of the actual serialized Float32 triangles, with separate indexed aliases
at material/thickness boundaries. The resulting PLY stores the field explicitly.
The policy has no camera, light, exposure or renderer-dependent correction.

The selected 384 by 64 grid contains 51,850 vertices and 100,096 triangles.
Increasing the horizontal density follows the curvature of the five folds;
the existing 64 vertical intervals remain. The operation retains all 6,826
samples of the preceding detailed cloth, its three-millimetre paired thickness,
top support samples and material data. Native images and actual delivery
consumers establish the measured visual scope separately.

## Native and GLB normal fidelity

The smooth source PLY supplies the native renderer and the GLB NORMAL accessor.
The independent GLB consumer now compares actual normal directions through both
its binary accessor decoder and its separate Trimesh scene decoder, within one
part per million per component. It also checks positions, winding, UVs,
ownership and relocated source policy.

For an explicitly authored rigid PLY or OBJ with `face_normals: true`, native
rendering discards the stored smooth field. GLB now emits equivalent geometric
normals with separate face-corner vertices and matching UVs. The active part
policy takes precedence over an inactive aggregate geometry flag. Existing
smooth exports keep their original indexed representation.

An active actor or imported skin/morph export requiring geometric face normals
needs an explicit `static_snapshot`. The deforming export fails before writing
an artifact when it cannot represent those time-dependent face normals.
Unsupported analytic or curve representations also reject the flag explicitly.
Reflected static GLB winding is checked independently; the native renderer's
existing positive-scale contract remains in effect.

## Evidence and measured scope

The frozen source failure has a geometric normal facing the grazing camera and
an interpolated shading normal facing away. The comparison set retains all 33
original rays, including the 17 originally black samples, plus 198 additional
pixels at columns 390 through 455 on rows 100, 400 and 700. The original set
contains background misses; hit-set equality is checked explicitly.

The finite candidate selection retains the original smooth field, a flat-normal
diagnostic, an analytic field at 48 by 64, and actual-surface candidates at
192 by 64 and 384 by 64. The independent screening showed a residual at
192 by 64 and selected 384 by 64 for full native inspection. Raw radiance and
actual host image observations are required in addition to these ray measures.

The qualification harness uses the original front, back, grazing and edge
cameras under lights A and B. It restores the retained input, performs an owned
edit and replay, compares source/material correspondence, exports the full
37-part room, independently decodes the GLB, renders neutral normal-isolation
controls from decoded geometry, and opens the portable project in a fresh
interpreter. Full P2 and final product acceptance remain separate obligations.

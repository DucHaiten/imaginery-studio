# Spatially aware authoring continuation

This change closes the in-progress spatial authoring milestone on top of commit 992882c9beedc78189b42b65f5a98aa0f8d594b3. The ordinary Studio service can now apply a bounded local brush, evaluate the retained relationships with other parts, publish the accepted source and return a native image in one resumable authoring.step operation. CLI, MCP and the task host use that same operation.

The subsequent [procedural room continuation](procedural_room_authoring.md) adds continuous rigid-rotation clearance and a real staged room recipe under IS-MASTER-2026-11-22-R1. That later mechanism has its own 302-case regression and native consumer qualification. The chair measurements and 242-case result below remain the historical evidence for this spatial authoring milestone.

## Implemented behavior

authoring.create accepts an immutable spatial_relations list. A clearance relation requires closed, orientable surfaces and a positive minimum separation; containment is measured as well as triangle intersection. A surface_gap relation bounds the distance between the selected surfaces and does not by itself establish that two solids are disjoint. Each endpoint identifies a source entity and optionally one active mesh part.

The measurement uses the authoritative source_mesh or source_rounded_box when one owns the geometry, otherwise the selected retained geometry. Parent transforms, opening bindings and native Float32 transform behavior are accounted for. Bounds include the known discrepancy between faceted analytic primitives and their native surfaces. An unresolved or numerically ambiguous relation is reported as unknown and cannot authorize a candidate publication. The report is scoped to the declared pairs.

The same relation measurement can be reused when its endpoints, geometry bytes, transforms, relation contract and measuring implementation remain unchanged. Camera, material or unrelated-object edits do not by themselves force that geometric measurement to run again. Changes to a consumed mesh, ancestor or bound opening invalidate the relevant result. This cache concerns relation measurements; it is not a claim that every producer now has fine-grained incremental execution.

geometry_brushes uses a sphere and a displacement in either world space or entity-local space, with linear or smoothstep falloff. A world-space sphere stays spherical under parent rotation and nonuniform scale. Selected positions are validated after Float32 conversion; protected and unselected positions, triangle indices and UV correspondence remain unchanged. The implementation checks the affected triangle neighborhood, preserves generator ownership and records the actual changed indices. It does not silently bake an active procedural generator.

authoring.step stores the edit and observation as two durable child actions. A failed render can be retried against the same committed edit. A replay cannot apply the displacement again. An edit that never committed cannot be reported as successful merely because its interrupted action has a retained response. A later scene revision cannot be substituted for the checkpoint that the step was asked to observe. Native image bytes are checked against the retained observation hash before MCP returns them.

The source ownership guard includes the evaluated world transforms and inherited visibility of unowned descendants. Moving an owned parent cannot silently move an unowned child. Session creation now holds the same session lock used by reads and edits before publishing its first state and while a producer begins, preventing live creation from being mistaken for an abandoned stage.

Opening bindings resolve after source patches and before a brush selects vertices. A single request that moves a door mount and edits its child therefore uses the new world transform. A request that attaches a geometry generator and simultaneously brushes the generated mesh is rejected before writing candidate geometry.

Native observation regions use the original pixel rectangle before clipping to image bounds. A partially overlapping negative origin is clipped, not shifted. A rectangle entirely outside the image is rejected before authoring.step commits an edit.

## Later extension: rigid rotation clearance

The later `swept_clearance` relation rotates the selected current geometry around an explicit world-space axis and a pivot expressed in its entity-local frame. Angles are offsets from the authored pose; the other endpoint stays fixed. Each passing angular interval has a native triangle-distance measurement at its midpoint and a conservative movement bound covering every pose in that interval. An unresolved threshold or exhausted query budget returns `unknown`. An initial partition that cannot fit within the query budget is rejected as unresolved before allocating that partition.

This relation measures the selected geometry and its actual inherited transform. It does not automatically include child objects or simulate an articulated mechanism, cloth or actor deformation. The room recipe retains a declared door-to-table sweep and a curtain-to-windowsill clearance relation by default, both with actual endpoints present in blockout. The second relation was added after the first native attempt exposed and measured cloth intersection with the sill; that failed evidence is retained separately from attempt B. Missing future owned endpoints can be deferred only at the appropriate unchanged planned boundary; a missing part on an already present endpoint remains a selection failure. The retained relation cannot be weakened by an edit.

The added recipe also uses declared chunk reads and dependency receipts for incremental production. That is separate from the unchanged-endpoint measurement cache described above. The precise public path, source preservation and qualification state are recorded in the procedural room continuation; this extension does not change the original product gates or turn stage completion into visual acceptance.

## Measured native example

The final probe uses an authored chair with a separate cushion, support and frame. No generated reference image or external model supplies the geometry. The host inspected the retained before and after native images and recorded its intermediate review through the public service.

- Cushion geometry: 2,402 vertices and 4,800 triangles.
- The local depression changed 194 vertices by at most 23.634210 mm. The other 2,208 vertices remained bitwise identical, including all 1,241 explicitly protected lower-half vertices.
- Triangle indices, UV values, unrelated entities, materials and the original workflow contract remained unchanged.
- Four declared relationships passed before and after the accepted edit. The cushion-support gap was about 4 mm, within its retained 3 mm minimum clearance and 6 mm maximum surface-gap conditions.
- A deliberately intersecting whole-cushion translation was rejected; the source, checkpoint and review state stayed unchanged and no image was rendered for that rejected edit.
- A new process reopened the session. Replaying the edit returned its retained image and checkpoint without a second displacement or render.
- Independent GLB decoding recovered the edited cushion with bitwise identical indices and raw UV values. Its maximum world-position discrepancy was 29.392 nm, within the declared 100 nm comparison tolerance.
- Trimesh's imported UV uses V = 1 - V. The independent check explicitly accounts for that convention. The earlier uncorrected comparison is retained as a superseded audit result, not hidden or counted as an exporter failure.
- Temporary GLB copies with individually corrupted positions, UV or indices were all rejected by the comparison. The retained export was unchanged.

The paired images use the same camera, seed, 512 by 512 resolution and 96 samples per pixel. The native hero pair differs at 7,802 pixels; the detail pair differs at 49,902 pixels. Image differences can include indirect light and sampling effects, so these counts are evidence of changed native output rather than a shape-quality score. All four retained render snapshots were checked against their corresponding before or after cushion arrays.

The source application and all selected test files stayed unchanged during the final run: 242 distinct cases passed, with zero failures, errors or skips, in 108.68 seconds of pytest execution. The suite covers geometry correspondence, radial brushes, spatial relations, session concurrency/recovery, native observation, CLI/MCP, task continuation and the existing verification loop. It ran on Linux with the retained CPU renderer. Current Windows and physical-GPU qualification were not performed by this milestone.

## Evidence and reproduction

- [Final regression record](../../evidence/spatial_authoring_v051/tests_after_resume/summary.json)
- [Native edit measurements](../../evidence/spatial_authoring_v051/native_chair_final/edit-summary.json)
- [Reopen and replay record](../../evidence/spatial_authoring_v051/native_chair_final/resume-summary.json)
- [Independent GLB comparison](../../evidence/spatial_authoring_v051/native_chair_final/independent-export-check.json)
- [Native snapshot and image comparison](../../evidence/spatial_authoring_v051/native_chair_final/native-consumer-comparison.json)
- [Corruption detection checks](../../evidence/spatial_authoring_v051/native_chair_final/consumer-adversarial-checks.json)
- [Before detail](../../evidence/spatial_authoring_v051/native_chair_final/before-detail.png) and [after detail](../../evidence/spatial_authoring_v051/native_chair_final/after-detail.png)
- [Reproducible probe](../../tools/probe_spatial_authoring_v051.py)

Run the probe's create phase against a new output directory, inspect its images, then run edit, inspect the changed images and run resume. The audit phase rechecks existing retained inputs without editing the scene. audit_checks operates on temporary corrupted copies. Host reviews are intentionally separate from the probe and are never fabricated by it.

## Remaining development scope

This milestone implements the current edit, spatial measurement and native observation path. It does not complete feedback within every producer's solver, general visual-cause diagnosis for geometry/material/light, automatic acquisition of repair strategies from prior cases, or fine-grained invalidation for every producer. Active actor deformation, timelines and procedural geometry require evaluated checkpoints before these static triangle-relation checks can certify their geometry. Final portrait fidelity, the previously observed 79 degenerate garment triangles, live authoring-session relocation and the full v0.5.1 release contract remain separate open work.

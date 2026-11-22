# Continuous authoring in v0.5.1

This update connects intermediate production to the ordinary Studio service. A host can inspect a fitted cage, modify its actual vertices, render the change and continue construction from the edited geometry. The editable project source is the same state used by the native renderer and subsequent producer stages.

The subsequent [spatial authoring continuation](spatial_authoring.md) adds reusable local brushes, optional cross-part relation contracts and authoring.step for one durable edit followed by its native observation. Its final 242-case validation and separate native chair example are recorded there. The initial portrait validation below remains its own historical evidence.

The later [procedural room continuation](procedural_room_authoring.md) adds a real room/desk recipe with declared chunk dependencies, retained manual edits, checkpoint pause/continue and producer inspection. It is one mechanism within P1 of IS-MASTER-2026-11-22-R1. Its separate 302-case regression and native consumer qualification are recorded in that continuation; the 165-case and 242-case records retain their historical scope and are not results of this later change.

## Public operations

- `authoring.create` establishes a session for manual editing, the staged portrait producer or a registered procedural recipe.
- `authoring.read` returns the current checkpoint, owned objects, stage, retained observations and bounded geometry pages.
- `authoring.edit` applies source patches or local mesh edits against the expected source revision and checkpoint.
- `authoring.step` applies an owned edit, evaluates retained spatial relations and returns a native observation, with resumable observation failure and idempotent replay.
- `authoring.observe` renders the current intermediate state and retains its exact native image. MCP returns the image content as well as the structured result.
- `authoring.read_image` returns bounded pages of the exact retained image bytes.
- `authoring.review` records the connected host's observation and decision for the current checkpoint.
- `authoring.advance` executes one actual producer stage after the required observation and host decision.
- `authoring.produce` starts or resumes the production session owned by an ordinary image task.
- `authoring.resume` continues that same session when its next stage is authorized.
- `authoring.pause` pauses advancement at a retained checkpoint without discarding the editable source.
- `authoring.continue` clears that pause; it neither supplies a review nor advances a chunk by itself.
- `authoring.inspect` checks producer completion, current checkpoint identity and the retained spatial contract. Its result does not assess the final product goal.

Mutating session operations use `session_id`, `base_revision`, `expected_checkpoint` and `action_id`. The session's action ledger supports replay and reconciliation across interrupted checkpoint publication. A scene revision or relevant asset change invalidates the prior basis rather than silently adopting a different scene.

## Actual data flow

The portrait stages are observations, fit, surfaces, contacts, detail and appearance. Stage checkpoints retain arrays in JSON and NPZ, with frozen input and model identities. Subsequent stages load the actual current source mesh and its vertex correspondence. Current geometry is therefore an input to further construction, including when a new process opens the project.

The procedural coordinator applies the same ownership and publication path to bounded recipe chunks. The room adapter creates blockout, structure and detail over the current source. Declared source reads, referenced file bytes and dependency receipts determine which chunks need work after an edit. The recipe writes retained PLY and NPZ assets; it does not publish a second scene. Recipe coverage and correspondence limits are recorded in the procedural room continuation.

Local mesh editing preserves the unselected positions, face indices and UV correspondence. It validates the edited Float32 geometry and triangle orientation, and checks affected triangles against the remaining triangles of the edited mesh part. This does not assert collision freedom between every separate part of the scene. Camera state, material edits and owned entity metadata are carried forward by the staged producer.

The project source remains authoritative. A session owns its production checkpoint and permitted changes; it does not introduce a parallel scene that the editor cannot read. Protected fields include the retained goal and criteria, unrelated scene objects and material or asset dependencies outside the declared editing scope.

## Task continuation

The default reference-production contract selects `authoring.produce`. Its pending verification work retains that original operation while polling `authoring.resume`. `TaskDriver` reports `waiting_host` while observation or revision is required. It does not mark the producer completed or run dependent work during that wait.

The procedural production path also selects `authoring.produce`, with `producer=procedural` and registered `producer_args`. A task created with `profile=procedural` supplies those recipe arguments in `args` and retains the final geometry, session, spatial, native-view, visual-review and consumer checks. The existing image-reference path and its product obligations remain in force.

The configured host receives the owned session, bounded scene information, exact image handles and the authoring actions that belong to that task. Foreign session identities are rejected. Intermediate observations are available before a final visual-review manifest exists. Reading proof or workflow status can inspect completion through `authoring.read`; it cannot advance the producer as a side effect.

Original product checks are unchanged. Stage completion does not satisfy geometry fidelity, required-view coverage, final visual acceptance, independent GLB consumption or portable-project acceptance on its own. An unchanged failed geometry predicate continues to stop the final path.

## Validation and scope

The five new test modules cover local geometry editing, ownership and checkpoint publication, native image delivery through CLI/MCP, task continuation and actual portrait stage persistence. Some task tests deliberately use a finite staged fixture to isolate scheduling and ownership; they do not claim portrait fidelity. Native image tests use the actual renderer.

The initial implementation and a native mouth-edit demonstration were run before an execution-workspace loss. The historical observations, recovery status and subsequent fresh validation are recorded separately in `evidence/continuous_authoring_v051`. Lost native PNGs and JUnit files are not represented as retained artifacts.

Fresh validation on the final application code covers 165 distinct passing tests, including all 42 new authoring cases and seven new PLY reader regression cases. The record identifies each run and retains the superseded dependency-restoration failure and its successful rerun; it does not count repeated cases twice. The exact JUnit files, runtime versions and application source hashes are retained in [the validation record](../../evidence/continuous_authoring_v051/validation_summary.json). The prior full single-photo portrait benchmark's 79 zero-area triangles after Float32 conversion remain an unresolved issue; these focused runs do not replace that benchmark.

A fresh native demonstration reached an editable fit containing 4,646 vertices and 9,228 triangles. After inspecting the native frame and supplied reference, the host requested a local mouth-corner adjustment. The public edit changed 239 selected vertices by at most 1.014 mm; all 4,407 unselected vertex positions, face indices and UV values remained bitwise identical. The source outside the target geometry and revision remained unchanged.

The paired native renders used the same calibrated camera, seed, 384 by 384 resolution and 64 samples per pixel. There were 81 changed pixels inside the geometry-derived mouth region and no changed pixels among the 146,093 pixels outside it. The host viewed the resulting image and authorized one surfaces stage. A new Python process reopened the session, verified the actual edited PLY and completed that next stage from the edited checkpoint. The retained [native probe](../../evidence/continuous_authoring_v051/native_probe/) contains the exact images, input meshes, public operation receipts and numerical comparisons. The later contacts stage and its outer-layer binding were not advanced in this demonstration.

The surface anatomy contains 74,917 vertices and 138,998 triangles. The two edited mouth corners retain about 0.952 mm of displacement relative to subdivision of the unedited cage. Their residual from subdivision of the edited cage is below 2 nm; the maximum residual across the 5,858 vertices influenced by the edit is 3.816 nm. This is a measured refinement comparison, not a rerun of the entire unedited surfaces stage. Other lower-body movement is accounted for separately by the stage's garment-support conform receipt.

The first attempt to render those intermediate surfaces exposed a PLY reader error: Trimesh's default texture repair reduced the loaded vertex rows to 70,066 while the reader still passed all 74,917 raw normal rows to validation. The fix preserves PLY row correspondence and reads authored UV values, including unused rows. The existing geometry validator remains unchanged. After explicit adoption of the updated implementation basis, the same scene and all six mesh assets rendered successfully; project and mesh bytes did not change during adoption. The host inspected the resulting frame and left the scene in `needs_revision`, with final portrait appearance still unaccepted. [Native measurements and current state](../../evidence/continuous_authoring_v051/native_summary.json).

During final geometry regression, a missing baseline Ink module was restored and the bundle rebuilt through the normal loader. The checked-in generated bundle is refreshed from the unchanged complete sources, including their existing UV-preservation logic. The prior failure, exact restored blob identity and generated-bundle diff are retained with the final validation evidence.

This update supports continuous host work between stages and after local edits. Feedback within an individual solver iteration, the same staged interface for all producers, and relocation of an entire live authoring session have not been established by this update. Final portrait acceptance and the complete v0.5.1 release contract remain separate from these implementation checks.

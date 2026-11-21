# Continuous authoring in v0.5.1

This update connects intermediate production to the ordinary Studio service. A host can inspect a fitted cage, modify its actual vertices, render the change and continue construction from the edited geometry. The editable project source is the same state used by the native renderer and subsequent producer stages.

## Public operations

- `authoring.create` establishes a session for manual editing or the staged portrait producer.
- `authoring.read` returns the current checkpoint, owned objects, stage, retained observations and bounded geometry pages.
- `authoring.edit` applies source patches or local mesh edits against the expected source revision and checkpoint.
- `authoring.observe` renders the current intermediate state and retains its exact native image. MCP returns the image content as well as the structured result.
- `authoring.read_image` returns bounded pages of the exact retained image bytes.
- `authoring.review` records the connected host's observation and decision for the current checkpoint.
- `authoring.advance` executes one actual producer stage after the required observation and host decision.
- `authoring.produce` starts or resumes the production session owned by an ordinary image task.
- `authoring.resume` continues that same session when its next stage is authorized.

Mutating session operations use `session_id`, `base_revision`, `expected_checkpoint` and `action_id`. The session's action ledger supports replay and reconciliation across interrupted checkpoint publication. A scene revision or relevant asset change invalidates the prior basis rather than silently adopting a different scene.

## Actual data flow

The portrait stages are observations, fit, surfaces, contacts, detail and appearance. Stage checkpoints retain arrays in JSON and NPZ, with frozen input and model identities. Subsequent stages load the actual current source mesh and its vertex correspondence. Current geometry is therefore an input to further construction, including when a new process opens the project.

Local mesh editing preserves the unselected positions, face indices and UV correspondence. It validates the edited Float32 geometry and triangle orientation, and checks affected triangles against the remaining triangles of the edited mesh part. This does not assert collision freedom between every separate part of the scene. Camera state, material edits and owned entity metadata are carried forward by the staged producer.

The project source remains authoritative. A session owns its production checkpoint and permitted changes; it does not introduce a parallel scene that the editor cannot read. Protected fields include the retained goal and criteria, unrelated scene objects and material or asset dependencies outside the declared editing scope.

## Task continuation

The default reference-production contract selects `authoring.produce`. Its pending verification work retains that original operation while polling `authoring.resume`. `TaskDriver` reports `waiting_host` while observation or revision is required. It does not mark the producer completed or run dependent work during that wait.

The configured host receives the owned session, bounded scene information, exact image handles and the authoring actions that belong to that task. Foreign session identities are rejected. Intermediate observations are available before a final visual-review manifest exists. Reading proof or workflow status can inspect completion through `authoring.read`; it cannot advance the producer as a side effect.

Original product checks are unchanged. Stage completion does not satisfy geometry fidelity, required-view coverage, final visual acceptance, independent GLB consumption or portable-project acceptance on its own. An unchanged failed geometry predicate continues to stop the final path.

## Validation and scope

The five new test modules cover local geometry editing, ownership and checkpoint publication, native image delivery through CLI/MCP, task continuation and actual portrait stage persistence. Some task tests deliberately use a finite staged fixture to isolate scheduling and ownership; they do not claim portrait fidelity. Native image tests use the actual renderer.

The initial implementation and a native mouth-edit demonstration were run before an execution-workspace loss. The historical observations, recovery status and subsequent fresh validation are recorded separately in `evidence/continuous_authoring_v051`. Lost native PNGs and JUnit files are not represented as retained artifacts.

This update supports continuous host work between stages and after local edits. Feedback within an individual solver iteration, the same staged interface for all producers, and relocation of an entire live authoring session have not been established by this update. Final portrait acceptance and the complete v0.5.1 release contract remain separate from these implementation checks.

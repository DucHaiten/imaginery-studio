# Native diagnosis and measured repair in v0.5.1

This continuation implements the next P1 work item from IS-MASTER-2026-11-22-R1. The existing diagnosis controller can now compare private geometry, material and light interventions using the Studio's real renderer, then dispatch a passing repair through its existing authoring or verification path. The authoritative source, original goal and original checks remain in ProjectStore.

The native receipt is evidence for the exact observations it measures. It does not establish unique visual causality or final product quality. The master plan, portrait-quality obligations, solver checkpoints, full production profiles and platform acceptance remain in the [execution index](../development/execution_index.json).

## Ordinary operations

diagnosis.create retains the source and dependency bytes, presented frame context when supplied, the complete observation list and optional authoring checkpoint. Native capture also runs and retains a baseline measurement. An observation can be an original world point or an image ROI with a declared scalar metric and closed acceptance bounds.

diagnosis.probe runs one explicit exploratory intervention in an independent native process. It returns the actual before/after values, raw EXR, display PNG and original observation checks. It does not remove hypotheses: no prediction model was supplied. Equivalent patches cannot be relabeled or moved between the probe and planner paths to count the same experiment again.

diagnosis.plan and diagnosis.execute retain their uncertainty-enclosed selection behavior. A prediction model with declared byte identity is required for a discriminating choice. Missing predictions remain compatible with every observation. Native scalar ROI observations use axis zero. unknown-H remains available for unexplained causes.

diagnosis.repair independently re-executes the demonstrated intervention and checks the entire original observation universe. A passing region cannot hide a failing protected region. Applying a repair requires the unchanged original source, assets and implementation. A diagnosis bound to an authoring checkpoint must apply through that same session and its ownership, spatial and protected-field guards.

verification.repair_from_diagnosis maps the measured source field to one already declared work item with matching operation, object identity and field path. It changes that field and preserves siblings, requirements, existing dependencies and original checks. Native images, source, dependency payloads and worker receipts become actual dependencies of the verification work. A changed supporting artifact reopens the affected verification result.

Configured host continuation can create, plan, probe, execute and remeasure diagnoses belonging to its task. Direct application is restricted to the task's owned authoring session. Tasks without that session use the existing causal verification mapping. A successful probe or candidate is inquiry progress; it does not complete the task.

## Admitted source fields

The original entity_id, field and value transform patch remains supported. New interventions name a stable target such as entity:desk, material:wood or light:key, followed by one field and value.

The current profile includes entity position, rotation and scale; positive dimensions of ordinary box, sphere, cylinder, rectangle and disk primitives; material base color and admitted numeric BSDF properties; and light position, rotation, color, intensity and area size. A retained mesh blocks replacement through primitive dimensions, so a probe cannot replace manual mesh edits by changing an unused primitive parameter.

This profile does not yet generate mesh topology repairs, new UV layouts, general skin/time interventions or arbitrary code. Those remain separate obligations. A source property may have no visible effect because another mechanism dominates; the actual measurement, not its field name, determines the observed result.

## Measurement identity

Native measurements use the existing prepare_snapshot and render_snapshot implementations. Each worker receives only the retained source, admitted patch, point coordinates, ROI coordinates, metric names and fixed render conditions. It receives no prediction table, acceptance bounds or hidden cause label.

The worker copies declared inputs into a private directory before compiling. Generated geometry caches and texture files stay there. Source and dependency identities are checked before and after the worker. PNG, EXR, snapshots, source files, every dependency payload and the actual process receipt retain content hashes.

A presented-image contract binds its actual camera, time, animation evaluation mode, raster, seed, sample count, batch size, tile size and integrator. A different explicit value is rejected. Animated tracks that were disabled in the displayed frame remain disabled in the diagnostic render. The fixed camera is restored after timeline evaluation so camera tracks cannot change the observation coordinates.

Image metrics are mean linear luminance or one mean linear RGB channel over an entirely in-bounds rectangle. Luminance uses the renderer's linear RGB sample output with the declared coefficients. Denoising and display tone mapping do not enter those numbers. The same seed and conditions describe a reproducible sampled image; these finite measurements alone are not a convergence or statistical confidence claim.

The current native profile admits Mitsuba CPU, up to 512 pixels per dimension, up to 128 samples per pixel and a maximum path depth of 12. A native worker reserves two CPUs and 1.5 GB of RAM through the ordinary resource pool. A one-CPU release attempt reached its timeout; the worker now rejects that allocation before importing native components. No general cause within the renderer's release implementation is claimed by that observation.

## Durable application

Before source mutation, Diagnosis saves a prepared repair containing the independently rechecked result and exact writer request. If execution stops after the writer commits, an exact retry reconciles the AuthoringSession action or the matching durable ProjectStore transaction. It does not perform a second edit. Changed source, a different retry request or missing evidence prevents a success result.

An idempotent success also rechecks its saved repair JSON, actual worker receipt and artifacts. Historical success cannot survive a changed raw film merely because the current source still has the repaired value.

## Connected evidence

The [work index](../development/p1_diagnosis_work_index.json) links the admitted source contract, native worker, ordinary dispatch, independent reuse and source publication steps. The new evidence is in evidence/native_diagnosis_v051; the earlier 165, 242 and 302-case receipts retain their own historical scopes.

The room qualification starts from the previously retained revision 9 scene and its edited tabletop. It creates an explicit new authoring session over that scene, preserving both room relations and all original goal checks. It does not assert relocation of the older live session. Three alternative interventions are compared against illumination bands declared before those trials. Only a candidate satisfying all image and protected-point observations can be applied. Its current native consumer and independent GLB consumer are checked again after reopening.

The independent desk qualification records a desired reference, fixes its ROI and bounds rule before injecting a controlled light defect, and compares a wrong material intervention with the light correction through the same ordinary operations. This establishes reuse on another input and an actual downstream consumer. It is a controlled qualification, not a claim of autonomous discovery of arbitrary hidden faults.

The final-validation directory retains the exact regression command, runtime and implementation identities, JUnit and output log. The room and independent attempt directories retain failed alternatives, native artifacts, actual host observations and consumer checks. The retention utility saves the original evidence bytes and can verify or restore them; it does not migrate active diagnosis or authoring sessions to another machine.

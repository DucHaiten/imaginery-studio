# Development direction

Imaginery Studio is being built as a shared working environment in which an AI host can inspect, reason about, edit and evaluate the same evolving scene. The intended result is a complete editable product, including the geometry, materials, movement, interactions and outputs required by its original goal. The host must be able to work on intermediate states and use actual observations to decide what to change while construction is still in progress.

The user has delegated implementation decisions and technical leadership to the coding agent. That responsibility includes choosing the work that advances this goal, challenging suggestions on concrete technical grounds and preserving the project's accumulated requirements and evidence. The user's direction and corrections remain authoritative. This delegation is a working responsibility within the project.

## Working model

The source scene is the common state for the editor, command service, CLI, MCP, native renderer and production tools. An intermediate production stage exposes editable source geometry. The host reads that geometry and actual rendered images, makes a bounded edit, observes the result, and decides whether the next stage should consume the edited state.

Each change has a source revision, an owned checkpoint and explicit affected objects. Protected scene fields and unrelated objects remain measurable dependencies. Geometry operations preserve vertex correspondence where the next stage requires it. A rejected edit or failed producer leaves the last committed checkpoint available with the actual failure recorded.

Observation and judgement have separate responsibilities. Studio produces and retains the native image bytes, source identity and measurements. The connected host inspects those bytes and records its reasoning and decision. A successful render establishes that an image was produced; it does not establish that the shape or finished product meets the goal.

The original product contract remains in force through intermediate work. Completing a stage permits further construction. Final acceptance still requires the current geometry, material dependencies, required native views, visual reviews, independent export consumer and portable project checks specified by the task.

## Current implementation scope

v0.5.1 introduces a generic authoring session with revision-bound editing, native observation, retained host review and controlled advancement. The portrait producer exposes observations, fit, surfaces, contacts, detail and appearance as resumable stages. Ordinary image tasks select this path when the image provider is portrait; object reconstruction continues to use its existing producer.

P1 of IS-MASTER-2026-11-22-R1 now adds a procedural coordinator and a shared room/desk recipe to that same session. Three real geometry chunks consume the current edited source, declare their reads and writes, and retain dependency receipts for later recomputation. Public pause/continue and producer inspection, a procedural task profile and conservative door-sweep relations are connected to the existing service. This is an implemented mechanism within P1, with its own completed regression and native consumer checks; it is not completion of all P1 work or product-quality acceptance. Current scope and evidence destinations are recorded in [procedural room authoring](upgrade_v051/procedural_room_authoring.md).

This implementation gives the host feedback between production stages and after its own local edits. It does not yet expose feedback inside every iteration of a stage's internal solver. Other producers still need real intermediate-state contracts before they can participate in the same way.

P1 now also connects finite geometry, material and light diagnosis to actual native image measurements. A private probe retains raw radiance and displayed image identities; a demonstrated repair rechecks every prebound observation and returns through the same authoring or causal verification path. Task continuation owns its diagnoses and cannot turn a passing probe into task completion. Presented camera, time, evaluation mode and sampling conditions remain fixed. The [native diagnosis continuation](upgrade_v051/native_diagnosis.md) records the admitted scope and its separate evidence.

The spatial authoring continuation adds a reusable radial brush and declared cross-part clearance or surface-gap measurements to these sessions. One authoring.step can edit the source, check those relationships and return its native image, with durable replay after an interrupted observation. Unrelated relation measurements can be reused from their unchanged dependency footprints. A separate chair example exercises this path outside portrait construction. The exact behavior, regression results and remaining scope are recorded in [spatial authoring](upgrade_v051/spatial_authoring.md).

## Evidence of progress

A connection is implemented when the ordinary service can invoke it, read its actual result, preserve a change, and supply that change to its next consumer. A capability entry alone is insufficient. Tests must distinguish protocol and ownership checks from native geometry and image checks, and both from final product acceptance.

Each meaningful update retains its source in Git together with the available verification result. Evidence from a lost workspace can be described as a historical observation; it must not be represented as an available image, current test run or retained artifact. Recovered code is checked again before promotion to the main branch.

# Imaginery Studio maintenance context

Read `docs/development/MASTER_GOAL.md`, `docs/development/execution_index.json`
and the relevant original design and acceptance documents before choosing work.
The accepted goal is IS-MASTER-2026-11-22-R1. A portrait is one benchmark in a
general Studio for editable assets, scenes, creatures, motion, film and games.

## Executable continuation check

Read `docs/development/development_control.md` and run
`python tools/development_guard.py next` at the start of a development session.
The selected task in `docs/development/development_control.json` is the current
frontier; older work indexes remain historical evidence, not competing queues.
Run `python tools/development_guard.py admit --task TASK_ID` before starting a
task. Preserve its original requirement links, dependency checks, finite exit
checks and declared file scope. If observed output changes the next decision,
update this control record and explain the evidence before selecting new work.

Independent ready work is allowed by the existing qualification policy. Record
why a different-phase task is selected and what its prerequisites prove; do not
turn phase labels into a blanket sequential barrier. First reconcile retained
evidence with the exact phase exit before declaring an implementation missing.

Before publication run `python tools/development_guard.py check --base BASE_SHA`
and the focused guard tests. Record completed publication tasks separately from
the next task. Actual changed paths, including deletions, must belong to the
declared completed work. The CI workflow performs the same structural check.
It does not replace actual output reviews or prove semantic relevance by itself.
User instructions remain authoritative and require no repeated authorization.

Record each discovered prerequisite defect or missing consumer qualification in
`technical_debt` with its retained finding, closure task, executed checks and
dependent tasks. The guard derives the eight phase exits from the original plan.
Check the original consumer on the bound application before closing a phase or
resolving debt. Declare `requires_phase_exits` for tasks that consume a qualified
phase output. Preservation evidence continues to support its measured scope.

## Current user qualification policy

Read `docs/development/qualification_policy_2026_11_23.md` for the user's
2026-11-23 direction. It governs the current benchmark scope:

- Six representative character outcomes: male, female and creature, each in
  photorealism progressing toward live-action indistinguishability and in 3D
  with a 2D anime appearance. These are six outcomes, not a large population
  or a cross-product with every other benchmark.
- One detailed playable small-town game with a clear gameplay loop, visual
  detail, story and interconnected cinematics. A huge AAA world is outside
  this benchmark.
- Two film modes: reproduce an approximately one-minute scene selected by
  the user through code; and turn the user's prompt into a video through code,
  assessed for prompt fidelity and artistic quality. The prompt-driven mode
  has no invented fixed duration.

Work from easy to hard. Publish useful intermediate progress before final
quality is reached, showing actual visible or perceptual progress appropriate
to the change. A documentation update explains its policy or roadmap change;
it does not claim a new rendered result. Progress publication and final product
acceptance are separate decisions. The complete Studio goal continues under
the latest user policy.

Continue the existing ProjectStore, StudioService, AuthoringSession,
verification, renderer, physics, actor, timeline and export paths. Keep one
authoritative scene. New producers declare their actual input reads, owned
writes, checkpoint boundaries and consumer obligations.

Preserve manual changes, unrelated source and the required checks of each
retained task. Apply the current user policy to future benchmark planning;
preserve earlier contracts and evidence with their original scope. A
completed producer, passing automated tests or a created export is evidence for
that measured scope, not automatic visual or product acceptance. Record actual
observations and reviewers; never fabricate a visual review for qualification.

Recheck upstream HEAD before modifying or publishing. A changed implementation
or input may invalidate retained observations. Preserve failed attempts, use an
explicit new basis or fresh attempt, and verify the current result with its real
consumer. Keep dependency restoration tied to recorded content identities.

Update the execution index with the exact work completed, evidence paths,
current limits and dependency-ready frontier. Keep the original master-plan
obligations visible when implementing a bounded slice. The current user request
and corrections remain authoritative over this continuation context.

## Repository progress versions

`REPOSITORY_VERSION.json` is the authoritative repository progress identity.
Increment its progress sequence and version for every future repository
publication, including documentation-only updates. The current series starts
at `v0.5.1-progress.1`; subsequent publications use `.2`, `.3` and onward.
Update the visible README version in the same publication and include the
version in the commit title. Record the change scope, application version,
measured implementation basis and previous published commit accurately.

Repository progress versions are independent of application, project-schema,
runtime and historical distribution versions. A documentation publication
keeps the measured application basis when its bytes are unchanged. Retain
sealed contracts, source captures, image bytes, raw measurements, reviews and
receipts unchanged; record any new policy or qualification in its own current
record rather than rewriting historical evidence.

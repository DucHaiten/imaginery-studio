# Retained material surfaces on native actors

This adapter connects retained surface domains and ordinary owned material strokes to the existing native actor rest mesh. The source remains in ProjectStore. Actor rig, skin and motion operations continue through StudioService; paint remains an AuthoringSession edit. There is no second scene or replacement animation runtime.

The qualified application is 415e587662d3b47933a3e145e78b24e188c70799377dc8d2490d6ba0ef2132a7, the integrated successor of the static paint application 808bbf4452bffcde61e23ec260d429c610647cdfaba2552945b67a1851da0744. The work index is native_actor_surface_work_index.json. Publication identity and the master execution index are maintained separately.

## Existing operations

Start with explicit indexed PLY source parts whose original vertex order, triangles, normals, UVs and material assignments are retained. Multipart entities need unique stable part IDs. Bind the selected part's metric surface domain through the existing authoring.edit surface_domains operation before creating the native rig.

Call actor.rig with the existing entity_id and chosen actor_id. The ordinary chain or humanoid rig inference and skin calculation still own those operations. If the entity has retained domains, actor.rig captures its original PLY rest arrays and creates actor.surface_binding with schema imaginery.native-actor-surface.v051. It does not capture an already deindexed or painted render packet as the rest source.

The binding pins the actor and entity IDs, rig identity, skin digest, complete rest mesh digest, original part ranges, source PLY byte identities, material assignments, retained domain IDs and coordinate digests. Every part is included, including parts without paint. Relocation may change dependency paths while retained bytes and coordinate identities continue to validate.

An AuthoringSession that owns the entity can then use the ordinary surface_strokes add, replace and remove operations. Each request continues to supply its stable part/domain identity, expected domain SHA and the usual session/checkpoint/revision/action identity. The edit resolves its material coordinates against the validated native rest owner. It changes the source stroke stack, without changing the rest positions, original presentation UVs, shared source material or skin weights.

actor.pose samples an explicit pose or retained motion through the existing route. The qualification specimen sets the timeline time, then samples its bend-return motion through actor.pose at 0, 1 and 2 seconds. This does not introduce an automatic body-motion scheduler. Existing facial composition continues to use its established shared timeline and morph-before-skin order.

actor.skin remains the explicit rebind boundary for compatible retained source or material assignment changes. It recaptures original source arrays and refreshes the surface binding after skinning. The adapter does not migrate a surface domain across an arbitrary topology change. Domain creation, mesh editing, atlas editing and refinement on an already owned actor continue to use their existing ownership checks.

## Rest and posed correspondence

Native actor deformation preserves indexed rest vertex correspondence. The existing compiled geometry writer emits triangle corners and previously generated part IDs. The adapter reconstructs each compiled corner from the original part's exact rest face range, verifies its posed position, normal, index order and metric material UV, and restores the original stable part ID.

Each compiled part carries an actor_surface transport receipt containing its native owner, rest binding identity, original part, rest vertex/face indices, posed PLY SHA, domain ID and original material assignment. The receipt is checked against actual arrays. It cannot validate changed geometry merely by repeating its own claimed digest.

Source/animated GLB keeps indexed original rest positions and the matching JOINTS_0 and WEIGHTS_0 arrays. Its material UVs come from the same retained domain used by the native posed packet. Static GLB consumes the actual posed arrays. Both modes use the private painted part material produced by ordinary surface-paint compilation.

Material preflight reconstructs the original material from authoritative source, including existing material fields, then reconstructs its stroke layer. It compares actual channel bytes and sampling/material properties with the compiled packet. Unpainted part materials are checked against authoritative source too. A relocated derivative is validated by its reconstructed content rather than treated as a live cache entry from another directory.

## Export admission and stale input rejection

Direct export_glb calls involving this binding require source_snapshot. Ordinary export.glb already provides it through its retained authored and compiled captures.

Export checks posed corners against the authoritative actor's current pose, root translation and facial performance at the compiled sample time. An old compiled actor cannot validate itself against its old copied pose when a newer source was supplied. Static export also checks the actor's entity and ancestor placement against the source at the declared sample time, including legitimate timeline evaluation.

The original measured source/animated profile uses CPU deformation and the skin normal policy, without facial composition. The0d4db13e successor also admits explicitly bound target_linear facial composition after canonical normal-basis validation, as documented in [the facial normal API](../api/face_target_normal_policy.md). Native and posed static export also support geometry normals and the existing morph-before-skin composition path. Source/animated export continues to reject geometry-normal recomputation for retained actor surfaces: ordinary GLB skinning does not reproduce normals recalculated from posed triangles, and linear normal morph deltas do not exactly reproduce normals recalculated between facial morph keys.

Imported glTF skin/morph owners require their own explicit adapter. Active source mesh generators, GPU actor surface evaluation, missing or duplicate native owners, stale rest/rig/skin/domain bindings and changed vertex correspondence are not admitted by this adapter. Existing actors without retained surface bindings keep their previous route.

## Actual bounded qualification

tools/qualify_actor_surface_v051.py builds a 0.80 m tall, 0.18 m wide, 0.026 m thick swatch with six retained source parts, 258 indexed rest vertices, 292 triangles and two inferred native joints. All 258 vertices have multiple positive skin influences. The front uses a 128 by 512 pixel source grid with an asymmetric blue marker and an ordinary owned red base-color/roughness stroke. The unrelated support keeps its original source and material.

The tool renders rest, bend and return from two saved cameras at 384 by 480 pixels, CPU Mitsuba, 32 samples, and then renders the reopened portable source in a fresh interpreter. It saves each native source, camera, timeline time, job, snapshot, PNG and raw EXR. It never supplies visual acceptance.

Final attempt C used the exact successor hash above. Its 21 mechanism checks passed. The maximum native corner displacement during the bend was 213.949 mm; return positions were identical to rest. Rest, return and portable overview PNG bytes matched. The maximum raw channel difference for both the return and portable comparison was 0.0000000298023224.

Independent GLB consumption decoded actual buffer bytes and embedded PNGs. Static posed corners matched exactly. Exported skin matrices at the three retained animation keys matched native front corners within 50.17 nm. The original indexed rest positions, joint indices, weights, part ownership, metric UVs, texture transforms and sampler contracts were retained. Base-color, roughness and normal map dimensions remained 128 by 512 pixels, with zero decoded channel error in this specimen. This is a buffer/material correspondence measurement, not cross-renderer appearance equivalence.

ChatGPT/root independently inspected all seven final native PNGs and accepted the bounded surface correspondence observation in attempt_c/actual-native-review.json. The sampling grain, simple swatch shape and absence of character anatomy remain visible in the recorded result. Final character acceptance is false.

## Evidence and regression scope

evidence/actor_surface_v051 contains current previews, source/test hash records, both measured regression logs, original observer reviews and the exact-byte archive manifest. The archive retains failed attempt A, prior successful B and final successor C, including source projects, raw films, GLB candidates, portable source bundles and fresh-process outputs. Its public retention policy omits local workflow signing keys and transient coordination files while recording their omission identities. Receipt JSON and original evidence bytes are unchanged.

The current affected regression is 181 passed with one pre-existing missing curated-head fixture skip, on application 415e587662d3b47933a3e145e78b24e188c70799377dc8d2490d6ba0ef2132a7. The earlier 112 passed with the same one skip belongs to application 89560d9031e19f1d959586db221deaa122de59d8e5884d99082e1f343186ed0d. These are overlapping runs with separate source scopes, not additive unique test totals. The actor-specific file contains 24 test cases.

This closes a bounded surface transport mechanism under WP04/WP06. Character anatomy, character-specific skin behavior, imported deformation ownership and target GPU qualification remain outside the original swatch result. Composed facial normal export has its separate successor source and evidence in [the facial normal API](../api/face_target_normal_policy.md).

The final current paint-consumer checker was also run after exact main integration: 25 cases passed with unchanged application and checker hashes. Its receipt is evidence/actor_surface_checker_v051/summary.json. It supplements the original actor regression and is not added as a unique total.

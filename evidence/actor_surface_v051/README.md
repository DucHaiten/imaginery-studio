# Native actor surface evidence

The measured application is 415e587662d3b47933a3e145e78b24e188c70799377dc8d2490d6ba0ef2132a7, the integrated successor of static paint application 808bbf4452bffcde61e23ec260d429c610647cdfaba2552945b67a1851da0744. This evidence covers retained rest-surface ownership, ordinary editable paint, native skin deformation, static and animated GLB consumption, and a fresh-process portable reopening.

## Current native and visual result

[Attempt C](attempt_c/summary.json) passed all 21 mechanism checks on that exact application. Its two-joint specimen has six source parts, 258 indexed rest vertices and 292 triangles. The rest mesh, skin, material coordinates, corner indices, textures and unrelated source remained stable through the bend, return and portable reopening. The largest bend displacement was 213.949 mm. Return positions matched rest exactly.

The [independent GLB consumer](attempt_c/glb-consumer.json) decoded actual geometry, skin matrices, embedded image channels, transforms and samplers. Static posed corners matched native corners exactly. Animated front corners matched the three retained native keys within 50.17 nm. Base-color, roughness and normal images remained 128 by 512 pixels, with zero decoded channel error for this specimen.

ChatGPT/root inspected all seven native PNGs after the run and recorded [the actual visual review](attempt_c/actual-native-review.json). The diagonal red stroke, blue marker and grid follow the bent front surface; the return and portable views retain their placement. Rest, return and portable overview PNGs are byte-identical. Raw EXR comparisons are recorded separately in the mechanism summary and have a maximum channel difference of 0.0000000298023224.

The seven inspected views are [rest overview](attempt_c/rest-overview.png), [rest oblique](attempt_c/rest-oblique.png), [bend overview](attempt_c/bend-overview.png), [bend oblique](attempt_c/bend-oblique.png), [return overview](attempt_c/return-overview.png), [return oblique](attempt_c/return-oblique.png), and [portable overview](attempt_c/portable-overview.png). The actual review accepts the bounded surface-correspondence observation. This gridded swatch does not provide character anatomy or final character acceptance; final_character_acceptance remains false. The earlier pending observer fields in the unchanged machine-generated receipts are resolved by the separate actual review.

## Download the measured candidates

- [Animated GLB](attempt_c/candidates/animated-3e34b2a35e4c.glb?raw=true), with [export result](attempt_c/animated-export.json) and [original receipt](attempt_c/candidates/animated-3e34b2a35e4c.glb.receipt.json).
- [Static GLB at the bent pose](attempt_c/candidates/static_snapshot-890bd6c6e8d7.glb?raw=true), with [export result](attempt_c/static_snapshot-export.json) and [original receipt](attempt_c/candidates/static_snapshot-890bd6c6e8d7.glb.receipt.json).
- [Portable Studio project](attempt_c/candidates/actor-surface.imaginery-b23eb9b562d2.zip?raw=true), with [bundle result](attempt_c/bundle.json) and [original receipt](attempt_c/candidates/actor-surface.imaginery-b23eb9b562d2.zip.receipt.json).

These are the actual attempt C candidate bytes retained in the archive. The [download copy record](download-copy.json) pins the size and SHA256 of all nine candidate, receipt and result files. The portable result was produced by reopening this source bundle in a fresh interpreter.

## Regression scopes

The [successor regression](successor-regression.log) records 181 passed and one original fixture skip on application 415e5876. The skipped test is tests/test_assets.py:140 because the curated source head is absent from this checkout. The [original source handoff](source-handoff.json) retains the exact command, application identity and scope, including the 24 actor-specific cases. Its historical pending integration and observer fields describe the time it was recorded.

After exact integration, the [current paint-consumer checker](../actor_surface_checker_v051/summary.json) passed 25 cases on the same application with unchanged application and checker hashes. Its [JUnit result](../actor_surface_checker_v051/results.xml), [test log](../actor_surface_checker_v051/pytest.log), [checker source](../actor_surface_checker_v051/qualify_surface_paint_v051.py) and [test source](../actor_surface_checker_v051/test_surface_paint_qualification_v051.py) are retained separately. This recheck overlaps the earlier regression and does not relabel its original checker source.

The [prior regression](targeted-regression.log) records 112 passed and the same original skip on application 89560d90. These three regression scopes are not added as unique test totals. The 21 native mechanism checks are a separate observed workflow result.

## Retained history and archive

Attempt A preserves the qualification harness failure while reading a MAT4 inverse-bind array on application 89560d90. Attempt B preserves the separately reviewed successful prior basis. Attempt C is the current successor result. Original source, tool and receipt bytes remain attached to their own attempts.

The sealed [retained-data manifest](retained-data-manifest.json) describes 1,817 retained files, 576 unique objects and 40 raw EXR files. Its 28 archive parts contain 27,211,125 bytes. The [roundtrip receipt](retention-roundtrip.json) confirms that every retained file was restored with its exact size and SHA256; the [staged archive check](staged-archive-verification.json) verifies the publication copy. The full native projects, source snapshots, camera and timeline records, raw EXRs, GLB candidates, portable bundles and fresh-process outputs are inside that archive.

Use tools/retain_native_diagnosis_evidence.py restore with --manifest pointing to evidence/actor_surface_v051/retained-data-manifest.json and --destination pointing to a new directory. The public omission policy records local workflow signing keys and transient coordination paths. Historical absolute path strings remain provenance; restoring this archive does not migrate an active authoring session or recreate the omitted signing keys.

This README, the individual download copies and their copy record, and the later current-checker recheck are publication supplements. The sealed archive and its original roundtrip receipt retain their original scope and bytes.

The current [actor surface API](../../docs/development/native_actor_surface_api_v051.md) and [work index](../../docs/development/native_actor_surface_work_index.json) describe the supported operations, implementation frontier and remaining product outcomes.

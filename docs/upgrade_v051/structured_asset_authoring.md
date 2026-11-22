# Structured editable asset production

The registered asset recipe extends the same procedural coordinator and AuthoringSession used by the room recipe. An ordinary authoring or production request selects producer procedural and producer_args.recipe asset. It supplies a declarative parts specification; no Python module, arbitrary executable body or separate scene store is accepted.

The example in examples/structured_assets/bench_vise.json creates a workshop vise from 20 parts in three stages: four major cast parts, six structural metal parts and ten finishing parts. Its hollow collar is a turned closed profile with an actual central opening. Every part is an individually editable, UV-bearing native PLY consumed by rendering, physics and GLB export. The example is input data for the general adapter, rather than a separate vise generator.

The independent examples/structured_assets/turned_desk_lamp.json uses that same adapter for a different ten-part product: a capped turned base, stem and two-post harp, a hollow tapered lathe shade, socket, emissive bulb and finial. Its requirements file declares dimensions, six spatial relations and a manual-edit/regeneration exercise before the trial. There is no lamp-specific producer code.

## Request and source contract

The producer arguments contain recipe, prefix, optional name, materials, stages, parts, optional lights and optional spatial_relations. The prefix and each local part or light ID form a stable global source ID. A new instance cannot take over existing entities, lights or material IDs. Materials can be local principled definitions or explicitly named existing source materials; use of an existing material does not grant permission to rewrite it.

A part declares its ID, stage, shape, material, local position and rotation, optional name/tags and optional attachment. The admitted shapes are box, rounded_box, cylinder, sphere and lathe. Box dimensions, radii, lengths and profile points use metres. Angles use degrees. Segments and sphere rings are explicit bounded tessellation counts. Rounded boxes reuse the existing geometry body. Capped lathes require strictly increasing profile heights; hollow lathes revolve a simple closed radius/height section. Every generated mesh is checked for finite arrays, valid UVs, nondegenerate triangles and closed edge topology before persistence.

An attachment names a part from an earlier stage. Its anchor selects a point in that parent's actual local mesh bounds, with each coordinate from negative one to positive one. self_anchor selects the corresponding point in the generated child's bounds. The child's declared rotation is applied to that point before placement. An optional metre offset then moves the attachment. The resulting source parent relation carries later parent transforms through the ordinary scene graph.

The plan records reads of the parent kind and active geometry, including retained file bytes. It also records the shape parameters of each owned output. Camera, light and material edits are absent from geometry-generation read sets and reuse unchanged geometry stages. Stage barriers preserve the requested construction order; a stage whose inputs or predecessor generation changed becomes dirty, while unchanged source parts retain their bytes.

## Parameter edits and retained manual data

Each generated entity keeps its editable shape under params.asset_authoring.shape. The original plan initializes that field. Later shape edits through ordinary authoring.edit mark the appropriate stage dirty. The new mesh is materialized when the owned producer advances, with the usual observation/review and spatial checks. A dirty parameter intent is not reported as already regenerated geometry.

Each part retains the exact previous generated PLY as its baseline. When that baseline is unchanged, a later stage preserves the current hand-edited geometry object and bytes exactly. When a parameter change produces matching topology, the adapter applies the previous manual vertex and UV deltas to the new generated baseline. Material, visibility, naming, tags and local transform overrides also survive. A topology change is accepted directly only if the previous retained mesh is still unedited. A topology change carrying manual mesh data requires explicit correspondence and otherwise fails before source publication.

## Spatial constraints and implementation identity

spatial_relations are normalized by the existing relation module against current and declared future entity IDs. AuthoringSession evaluates them through the same ordinary relation path. Missing future parts are deferred only while their declared producer stages have not built them. Attachments do not automatically imply contact: offsets can intentionally leave space.

The vise example declares three actual constraints: at least 0.12 m between the opposing jaw plates, at most 0.001 m surface gap between the fixed plate and fixed jaw, and at most 0.001 m between the moving plate and moving jaw. These constraints enter the original production contract and remain required through edits and repair.

procedural_progress.recipe_implementation_paths supplies the coordinator, registered adapter and its actual local geometry/relationship helper bodies. Procedural receipts, authoring production identity and production contracts consume this shared registry so adding a producer cannot silently keep the room-only implementation identity.

## Verification scope

tests/test_asset_authoring_v051.py checks finite admission, real closed mesh/UV output, retained parent edits and child offsets, live shape-parameter regeneration, manual vertex/UV correspondence, rejected unsupported topology replacement, unaffected geometry reuse and immutable checkpoint reopening. Its bench-vise test runs the real GLB exporter, decodes all 20 meshes with pygltflib and Trimesh, compares every triangle and UV, checks world positions within 2 micrometres and measures the three original spatial constraints.

Native production image review, repair in an owned task and final production consumers are performed by the separate complete-production qualification. Unit results and a complete producer receipt do not supply a visual approval or close the broader master-plan obligations.

## Independent lamp production evidence

The real ordinary task is retained under evidence/asset_production_v051/independent_lamp_attempt_a. It uses tools/qualify_asset_production_v051.py with the lamp specification, the original TaskDriver contract, the same owned AuthoringSession and native seven-view production observations.

At the blockout checkpoint, an actual authoring geometry edit lifts all 131 seam/cap vertices at the base top by 4 mm. A separate public UV edit offsets all 652 retained base vertices by 0.125 and negative 0.0625. The ordinary shape parameter edit then scales the five profile radii by 1.08 and reruns the blockout after an actual native image review. The retained comparisons check exact face correspondence, manual vertex and UV deltas, and direct radius/height expectations. Later attachments consume the resulting 64 mm base top and preserve the edited base mesh bytes.

The completed source has a 360 mm shade diameter and 572 mm total height. Its lower and upper shade openings are 344 mm and 156 mm in diameter, with a 188 mm shade height. All six original spatial checks are retained; measured bulb-to-shade clearance is approximately 81.899 mm against the predeclared 25 mm minimum. These are source geometry measurements, separate from the actual subjective image reviews.

The first seven-view review also retained a real negative observation: the key area emitter intruded into the upper-right background of the bottom view. The second reviewer distinguished the visible asset surfaces from that scene-light rectangle. Both original judgments remain recorded. An owned light-position/intensity edit then preserves every entity, mesh, material and camera value, binds its exact checkpoint and action evidence into the original causal repair, and reruns the original production gates. Refreshed views receive new image identities and new actual observations; the old negative record is not overwritten.

The lamp case completed on implementation c0ac064896909b08443e67dbf650264a5de800d6c315800a456f4fca08f8d506 with the original contract unchanged, all five gates and final acceptance accepted, and zero current blockers. The independent consumer compared all ten GLB parts, 6,026 vertices, 8,760 triangles and every UV using two decoders, then restored the portable source and rendered it in a separate interpreter. The retained qualification-summary.json and README.md distinguish those measurements, actual agent visual reviews, historical failed results and the narrower consumer scope. These historical results remain tied to their recorded implementation basis when later application code changes.

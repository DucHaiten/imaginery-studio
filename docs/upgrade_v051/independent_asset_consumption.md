# Independent static asset export consumption

tools/consume_asset_exports_v051.py consumes an existing GLB and portable project from an ordinary production task. It does not create either export, approve images, record reviews or accept the task. Its output is retained evidence for the geometry and relocation scope below.

## Inputs and execution

Run the helper with the repository's runtime Python and the same app and runtime/python module paths used by the ordinary service. Four CLI arguments are required: --project names the authoritative source project, --glb names its actual exported GLB, --portable names its exported portable ZIP, and --output names a new evidence directory. The output directory must not already exist.

The optional --relocated directory must also be new and different from the original project; it defaults to output/relocated-project. --camera and --settings accept JSON files. A camera override is applied through camera.set only to the restored project. Default render settings are 384 by 384 pixels, 64 samples, 16-sample batches and denoising enabled. --timeout defaults to 300 seconds for the native render; the separate interpreter receives another 120 seconds for opening, verification and teardown. All actual arguments and process outcomes are retained.

Default world-position and local-position comparison tolerance is 2 micrometres. UV comparison tolerance is 0.0000001, and matrix comparison tolerance is 0.000000001. The optional --position-tolerance-m, --uv-tolerance and --transform-tolerance arguments make any different admission explicit in the report. Triangle indices and array shapes require exact equality; a tolerance does not permit missing or substituted geometry.

## Every mesh part is consumed

The helper enumerates every visible static source entity and every native PLY part, retaining the actual PLY bytes. It decodes positions, triangles and UVs with Trimesh's PLY reader and independently evaluates each source local transform, source parent and complete world transform. It does not use the application's exporter or mesh-conversion helpers to construct the expected GLB arrays.

pygltflib supplies the GLB container metadata. The helper decodes each accessor itself from the actual binary buffer, including its offset, stride, type and declared bounds. It walks the active scene graph, validates stable entity and part bindings, and checks every primitive's positions, triangle indices, UVs, material assignment, local matrix and world matrix against the source. Missing, duplicate, inactive, excess or unbound parts fail coverage. Successful node counts alone cannot pass the comparison.

The ordinary source and static_snapshot exporter modes bake the complete world transform into vertices and emit identity mesh-node transforms. The consumer verifies that specific representation. A hierarchy-preserving animated-mode file is also supported when the asset itself is static and has no animation clips, skins or morph targets; its parent IDs and transforms must match the source representation instead.

The complete GLB is then loaded independently through Trimesh. The consumer matches all instances one to one using stable source binding metadata and actual geometry. Repeated display names and multipart entities do not collapse coverage. Every matched instance's positions, triangles, UVs and world transform are compared again. Both independent decoding routes must cover all original source parts.

The report does not claim full material appearance fidelity, normal-field equality, animation support or visual quality. Material assignment is checked; the production task's own retained image reviews remain the evidence for appearance.

## Portable source and a different interpreter

The ZIP is inspected independently before restoration. Its declared member set, file hashes, byte sizes and CRCs must match. Members must be safe relative regular files. The helper restores those actual bytes into the new destination and compares every relocated PLY byte, vertex, triangle and UV to the source, together with source parent relations, transforms, material bindings, camera, lights, environment and timeline.

A separate Python interpreter then opens the restored directory through ordinary StudioService and ProjectStore. It captures the ordinary portable-source assessment, confirms that scene dependencies are local, starts a real native render and obtains the current frame through frame.observe. The native job's retained source snapshot must contain the same meshes as the restored source. The frame dimensions, image bytes, process exit, implementation identity, dependency closure and unchanged restored mesh bytes are recorded. Opening through the ordinary service must preserve the scene values.

This proves portable scene relocation and native consumption in another interpreter. It does not move or resume the original live AuthoringSession, its locks, production invocation ledger or task continuation. The report explicitly records active_authoring_session_relocation_tested as false. No active session relocation is inferred from a successful portable render.

## Evidence and measured cases

The output contains consumer-summary.json, the original source snapshot, retained source meshes, glb-comparison.json, portable-archive.json, portable-source-comparison.json, the exact worker request and process logs, portable-worker-result.json, native render artifacts and portable-native.png. Failures are retained with their exact affected bindings and measurements. Existing output is not overwritten for a retry.

tests/test_asset_consumer_v051.py checks both static exporter representations with independently decoded multipart source data, nonuniform scale, rotated parent transforms and repeated names. Negative cases change positions, triangles, UVs, UV presence, hierarchy, primitive coverage and restored mesh bytes. The native smoke under evidence/asset_production_v051/consumer_tool_validation retains its fixture bytes and separately exercises restoration and a fresh native render.

The real lamp task's consumer evidence is evidence/asset_production_v051/independent_lamp_attempt_a/consumer. It passed comparisons for all ten source parts, ten GLB primitives, ten Trimesh instances, 6,026 vertices, 8,760 triangles and all UVs, followed by actual portable restoration and native rendering in a separate interpreter. The GLB hash is b12492c9dba5636df9de79eb70bf5f4d0094d760b5e59258c1f34ee459ea1b4d. The native image hash is 5748834f84b9fa6b8e63b04e1019a6981c78515f7d04166b80db44256dedda81. Those results remain tied to the lamp's recorded implementation and export bytes; later application changes do not silently refresh them.

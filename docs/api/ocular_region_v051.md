# Source-owned ocular region

The public commands face.bind_ocular_region and face.animate_ocular operate on the same editable native actor used by the oral region and body motion. This bounded profile owns two anatomical eyes, left and right. It does not assign final character or acting acceptance.

## Binding

face.bind_ocular_region takes actor_id, profile, eye_parent_joint_id, blink_steps and expected_revision. The default profile is makehuman_hm08, and the default blink_steps is 16. The supported integer range is 4 through 32.

For makehuman_hm08, source declares exact path and SHA-256 references for base, rig, weights and mapping. skin_part_id selects the existing anatomical source part. The adapter traces the original MakeHuman socket triangles, seam-equivalent rim vertices, eye frames and upper/lower orbicularis supports. The explicit profile instead accepts a definition with the same declared source correspondence.

An existing facial performance requires rebind_existing_performance=true. expected_rest_mesh_identity can pin the rest mesh independently of the project revision. The command rejects stale rest geometry, ambiguous ownership, overlapping socket removal, unknown head parents and an actor that already has an ocular region.

The operation retains every original vertex and its UV coordinates. Its declared face subset removes the original socket bags without renumbering the remaining vertices. SurfaceDomain keeps the original chart coordinates and an exact kept/removed face partition. Only normals incident to that changed boundary may be recomputed. Existing material strokes remain in the same retained surface domain.

New lid geometry follows the source anatomy and records its source interpolation. Original folded collar triangles remain fixed during blinking. New vertices retain edge or three-vertex barycentric ancestry, source UV and source upper/lower support. Skin weights follow those source rows and blend toward a source-derived rigid eye carrier at the contact edge. Each iris and pupil follows its eye's pitch joint. The original spherical eye rows explicitly transfer to those gaze joints; all other original skin rows are unchanged.

The carrier fits a proper rigid transform to the original eye after its original skin deformation. Its corrective local quaternion and translation are added only to the existing body keyframes, under eye_parent_joint_id. The existing native and GLB samplers interpolate those local values identically. Original joint pose entries, frame times, root translations and unrelated clip metadata remain exact. Validation recomputes the carrier from the retained previous actor, including after dependency relocation. Between body keys, this keyed carrier is an approximation to an instantaneous rigid fit; actual posed clearance is checked separately.

Each new thin lid surface uses a separate copy of the skin material with two-sided reflection enabled. Original material entries stay unchanged. Native rendering and GLB doubleSided consume the same setting. The fixed source collar retains its barycentric UV; the moving sleeve uses its declared arc/radial UV while retaining original source UV as ancestry.

The binding preserves the previous actor as a checked dependency. Portable JSON references keep both their current byte SHA and a recursively verified content identity, so rewritten dependency paths do not change the region's ownership. The oral rebind pads only its soft support arrays for new vertices and records the explicit zero-jaw-support eye skin migration. Original oral component geometry, original positive jaw support, old joint frames and original body motion entries remain unchanged.

## Editable control frames

face.animate_ocular takes actor_id, frames and expected_revision. Each frame declares time and any of blink_left, blink_right, look_yaw and look_pitch; an omitted control is zero. Times begin at zero, increase strictly and end at the exact duration of the retained facial clip. A loop requires equal control values at its first and last frame.

- blink_left and blink_right range from 0 for open to 1 for closed.
- look_yaw ranges from -1 to 1. It drives the existing source frame through -20° to 20°.
- look_pitch ranges from -1 to 1. Positive lookup uses -12° about the declared local pitch axis; negative lookdown uses 12°.

The geometric axis comes from each eye's declared right/up/forward frame. The names do not infer screen coordinates from a camera. The yaw and pitch joints have admissible intervals of ±25° and ±18°. Manual or body motion cannot also rotate or translate these owned gaze joints.

The command adds crossings for every adjacent blink target interval and each signed gaze zero crossing. Original speech sample times and coefficients are retained exactly. Equal Float32 timestamps caused by arithmetic roundoff are merged with original speech keys taking priority. Distinct retained speech keys or authored ocular frame times that collapse in Float32 are rejected. The GLB exporter independently checks a strictly increasing Float32 sampler clock.

Blinking is a convex blend of adjacent geometric endpoints. Skipping an endpoint interval is rejected. Gaze uses two serial single-axis joints, preserving the native interpolation in glTF's shortest-path quaternion interpolation. Oral and ocular channels declare their owners explicitly, and unknown names are rejected.

This version composes ocular controls onto a retained facial clip without an existing ocular controller. Replacing a completed ocular composition first requires returning to its retained pre-ocular performance. The previous performance remains part of the project history.

## Verification and delivery

[qualify_ocular_region_v051.py](../../tools/qualify_ocular_region_v051.py) creates a fresh attempt through the public commands, preserves source inputs, and compares the inherited jaw signal. Its observation phase renders open, half-closed, closed, reopened and both gaze directions from front and oblique cameras. Its finish phase exports a real GLB, renders a continuous native sequence, checks a separate speech mux and reopens the portable bundle in a fresh interpreter.

[consume_ocular_region_v051.py](../../tools/consume_ocular_region_v051.py) independently decodes GLB geometry, morphs, skinning, normals, UV, material ownership and gaze/jaw channels. It measures actual lid triangles, original rims and adjacent retained faces against fitted eyeball spheres, adding all original body keys and their interval midpoints to the requested observations. It independently reconstructs carrier poses from original skin inputs and checks original speech ancestry. Mutation tests add incorrect intermediate animation keys to verify that endpoints alone cannot produce a pass.

Application geometry admission, sampled independent measurements and actual image observations have separate records. An engineering pass on this anatomical specimen does not close the six representative characters, town game or film obligations in the [master goal](../development/MASTER_GOAL.md).

## Continuing an interrupted qualification

[resume_ocular_region_v051.py](../../tools/resume_ocular_region_v051.py) continues an existing frozen attempt in a separately named evidence directory. Its arguments are --attempt, --output and --stage; the stages are video, media, portable and summary. The original qualifier source, scene snapshots, consumer result, exported GLB, implementation identity and completed frame hashes remain bound to the continuation contract.

The video stage submits the ordinary public export.video operation with resume=true and the original source, output and render settings. This gives the resumed execution a current resource admission while the native video consumer verifies the original sequence identity and every reused PNG. It does not reuse an expired resource-pool lineage or edit the resource ledger. A changed source, setting, implementation or retained frame is rejected. The actual runtime allocation is recorded separately from the requested settings.

The helper persists a submission intent before starting the detached public job. If the caller stops before recording the returned job identifier, it recovers exactly one matching persisted job through render.list and render.status. Ambiguous or conflicting jobs are preserved and rejected. A final video-stage-complete.json marker binds the export, artifact and continuity receipts. Missing completion receipts are filled only after verifying the real MP4 and every completed PNG; existing contradictory receipts are never replaced.

[verify_ocular_video_resume_v051.py](../../tools/verify_ocular_video_resume_v051.py) is a separate standard-library consumer. It hashes every completed PNG, compares the entire original prefix and records the native renderer metadata for each frame. It compares execution-owner creation identities rather than treating a reused numeric PID as proof of the same process.

Each completed media or portable stage keeps its own receipt. The speech review is a separate mux of the original silent native stream and retained WAV. The portable worker opens the exported project in another interpreter, renders the declared closed and return views, and independently consumes its animated GLB. The final summary reports the actual raw EXR differences and PNG byte comparisons separately. Visual observations and whole-character acceptance remain independent records.

Video submission and completion-receipt recovery have dedicated fault-injection tests. An interrupted portable worker keeps its partial observations and requires a fresh portable continuation; it is not silently restarted over existing snapshots.

Historical failures and the source bytes of each continuation remain retained even when a later helper revision improves interruption recovery. A later helper test does not relabel an earlier native run as having used that revision.

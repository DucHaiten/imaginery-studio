# Retained actor region continuation, v0.5.1

## Public operation

The Studio service exposes `actor.extend_region`; MCP exposes `actor_extend_region`. The route commits one `source.replace` revision and participates in ordinary undo. It appends one part to an existing native actor with retained rest geometry and facial composition. An actor that already owns a `region_extension` is rejected.

Required arguments are `actor_id`, `bottom_z_m`, `base_joint_id`, and `rebind_existing_performance`. The last argument must be `true`. `base_joint_id` must name an existing skin joint. `expected_revision` and `expected_rest_mesh_identity` provide optimistic source checks when supplied. `part_id` defaults to the source part ID plus `-extension` and must be new.

Two profiles are available:

- `explicit`, the default, requires `source_part_id` and `definition.source`, a pinned NPZ reference with `path` and `sha256`. The NPZ contains exactly `vertices`, `faces`, `uv_corners`, `original_triangle_indices`, and `part_vertex_indices`.
- `makehuman_hm08` obtains the full retained MakeHuman source and correspondence from the actor's existing source context. A supplied `source_part_id` must match its anatomy owner. The adapter recovers the canonical affine frame and pins corresponding retained vertex rows to their existing Float32 values.

`bottom_z_m` is a finite coordinate in the actor's canonical rest frame, before entity and parent transforms. It must lie below the retained source part. Selection includes complete source triangles whose lowest corner is at or above this coordinate, excludes the entire reserved original crop, and keeps the edge-connected continuation. It does not cut triangles at a plane. The resulting lower edge can therefore lie above `bottom_z_m`.

## Owned and preserved data

The appended part uses exact retained source triangles and per-corner UVs. Existing vertex, face, normal, UV, part, and skin rows keep their ordering and values. Existing rig, pose, body motion, root translation, deformation policy, facial coefficients, clip clock, timeline state, source paint, original materials, attachments, and unrelated entities remain unchanged by the extension transaction.

New skin weights and facial displacement fields use a uniform graph harmonic solve. The seam copies the retained rows exactly, including influence ordering; the new open boundary outside the seam is pinned to `base_joint_id`. More than four nonzero skin influences is rejected rather than reduced. Oral and ocular support and the facial composition are rebound to the extended rest mesh while preserving their previous supported rows.

The actor stores a `region_extension` binding with schema `imaginery.actor-region-extension.v1`, the previous actor, pinned full source, selected triangle and vertex correspondence, seam groups, base boundary, and appearance receipt. Source admission rejects missing or changed references, non-real or nonfinite coordinates, invalid indices, duplicate or collapsed triangles, lost oriented old-face correspondence, missing original-crop reservation, nonmanifold or inconsistent winding, point-only seams, and divergent retained seam controls.

## Material, normal, and consumer admission

For `explicit`, `material_id` selects an existing material and defaults to the source part's material. Its UV interpretation is the supplied full-source UV interpretation.

For `makehuman_hm08`, the operation requires the retained full diffuse, atlas, and exact crop-packing receipt. It copies scalar material settings into a new material and changes the base-color reference to the full diffuse. Non-null additional texture channels, nonempty procedural fields, or transformed base-color UVs are rejected before source commit because their atlas coordinates have no declared remapping. Null roughness and normal textures remain admitted. The existing material and paint are retained.

The operation requires a zero-start, nonlooping `target_linear` facial composition with native CPU skin normals. It bakes a new correction over the source part, appended part, and previously corrected parts. Declared seam aliases share summed incident area directions; partial ownership of a seam is rejected. `max_angle_error_degrees` defaults to 0.5 and permits values above zero through 15. `normal_correction_max_samples` defaults to 512 and permits 2 through 512. This is sampled normal approximation, not a continuous-time or image-quality proof.

`face_body_composition._read` validates any present extension using its already-read facial arrays. This applies even when the optional normal-correction track is absent and covers native composition plus static and animated GLB consumption. A valid extension without that track remains supported; changed dependencies or ownership are rejected. Ordinary actors without extensions retain their previous path.

### Edits after extension

The source commit path validates retained region owners before advancing the revision or writing journal and undo data. A pose, IK result, deformation configuration, motion replacement, or facial binding that violates the retained extension is rejected with the source unchanged. Direct source replacement cannot remove or replace the binding while retaining its actor entity. Undo and redo preserve the extension's original reversible path.

Rig, skin, gait, observed-motion and facial-control producers do not yet implement an extension rebind. Calls targeting an extended actor are rejected before generating assets, including the nested `media.speech_to_face` producer. The same target resolver is used by facial admission and ordinary facial production. This is a bounded refusal of unsupported source changes; it does not supply a new motion or facial rebind.

Reasserting an unchanged pose or the same default deformation configuration remains supported. Timeline playback and seeking, entity transforms, material edits, attachments, read-only inspection and normal rebaking retain their ordinary paths. These operations still satisfy their own existing ownership checks. A successful normal rebake does not change the extension's preserved rig, skin, source arrays or control clock.

## Retained portrait case and evidence boundary

The retained case used actor `face-actor`, source part `anatomy`, appended part `upper-torso`, profile `makehuman_hm08`, rest-frame `bottom_z_m` of -0.42, and base joint `joint_0`. Revision 65 became 66 through the extension API. It preserved 16,568 existing vertices and added 1,633 vertices and 3,000 triangles across 50 source boundary edges. The normal track retained 181 samples with a 0.5-degree requested bound.

A separate ordinary `entity.update` moved only the support's root position, producing revision 67. Its world top is -0.425441414 m. The neutral extension minimum is -0.418399990 m, leaving 7.0414 mm of clearance. The support contacts the sampled minimum at 0.520833333 seconds; this placement is not a continuous contact guarantee and is not performed by `actor.extend_region`.

The isolated candidate passed 134 focused tests covering region, normals, native surfaces, attachments, and face consumers. The retained author receipts are in `evidence/portrait-surface-v051/author_a/`. Native before/after review, independently decoded delivery, portable reopening, and motion evidence are separate qualification results. This note does not assign final portrait or P2 acceptance.

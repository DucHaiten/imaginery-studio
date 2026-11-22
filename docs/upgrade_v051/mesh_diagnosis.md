# Native mesh and UV diagnosis

The existing native diagnosis path now admits retained mesh positions, selected UV coordinates and deterministic seam atlases. It uses the same authoritative source and AuthoringSession writer as ordinary geometry edits. The original image observations and protected world points remain the repair contract.

## Intervention contract

Each intervention retains the target, field and value structure. The target is an existing entity identity prefixed with entity:. The value must include expected_mesh_sha256 for the exact PLY bytes that were inspected. A multipart entity also needs the active part identity.

- geometry.vertices: vertex_indices and matching absolute positions_m in entity-local metres. Coordinates are normalized to the actual Float32 output representation. The existing geometry writer preserves unselected positions, faces and UVs, recomputes normals and checks affected triangles against the complete part.
- geometry.uv: vertex_indices and matching UV pairs. The existing positions, faces and authored normals are retained. Unselected and explicitly protected UVs remain unchanged. Every affected UV triangle must have a nondegenerate measured Jacobian. Coordinates are allowed outside the unit square because texture wrapping is an existing material choice.
- geometry.uv_atlas: padding, default 0.01 and below 0.15. The existing six-chart projection body creates actual seam vertices and a new UV array. Each output face names its original face; every original face is covered exactly once and its ordered triangle positions remain exact. Authored corner normals are retained. If the input has no authored normals, the receipt records their generation rather than claiming they were unchanged.

Explicit vertex and UV interventions admit at most 4096 selected vertices. The atlas profile admits at most 200000 source vertices and 400000 triangles. Active actor, imported animation and procedural geometry owners remain subject to the existing native geometry ownership checks.

Normalized intervention identity sorts selections and removes Float32 no-op rows. A redundant protected mask cannot relabel the same effective experiment. A request that changes a protected vertex is rejected before candidate creation. The source PLY must agree with any authoritative inline source_mesh representation before either channel can edit it.

## Ordinary authoring use

authoring.read can return selected UV coordinates with include_uv in its geometry request. authoring.edit accepts uv_edits or uv_atlas. These lists are mutually exclusive with one another and with geometry_edits or geometry_brushes in one edit. The normal entity ownership, protected fields, spatial relations, source revision and checkpoint conditions still apply.

A demonstrated mesh diagnosis maps to authoring.edit with geometry_edits, uv_edits or uv_atlas, as appropriate. Applying it requires the owning authoring session. It does not become an entity.update that can replace an arbitrary geometry record. The actual source writer's before and after mesh hashes must match the independently measured intervention.

## Private measurement and independent verification

The native worker copies the retained source and its declared dependencies into a private candidate before invoking a geometry writer. All candidate PLYs, snapshots, textures, rendered PNGs and raw EXRs remain under that worker output directory. The original live source and diagnosis input are not used as candidate write destinations.

The controller independently applies the same admitted mesh operation to another private copy. canonical_intervention_source_hash compares the complete source and actual dependency bytes across those private locations. It uses the existing typed dependency discovery and relocation planner to assign deterministic virtual file slots. Every non-path source field, dependency payload and alias relation remains in the identity; this operation writes no files. The literal candidate JSON hash is retained separately.

The worker also returns intervention_measurements from the ordinary geometry/UV writer, including actual input/output mesh hashes, changed indices, unchanged channels and face correspondence. Those measurements remain separate from image-region acceptance and from final product review.

## Verification scope

The focused tests exercise actual native image changes from vertex edits and UV texture-coordinate changes, atlas seam correspondence, untouched input bytes, independent candidate verification after relocation, source-field and nested-dependency tampering, ownership rejection, protected UV masks and stale checkpoints. Final release evidence must use the completed regression and production consumer runs for the exact implementation being published.

The atlas operation changes topology only to create UV seams with explicit face correspondence. General topology repair, skin rebinding, arbitrary retopology and temporal deformation are separate remaining obligations in the master execution index.

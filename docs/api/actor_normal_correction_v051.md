# Owned actor normal correction

`actor.bake_normal_correction` derives an optional shading-direction track from the actor's posed geometry. It is intended for a source whose blended skin normals diverge from the deformed surface, including a boundary where the triangle faces the viewer but its interpolated shading normal faces away.

The command operates on the existing native actor. It preserves the editable geometry, source normals, rig, skin, facial targets and joint controls. The correction has an explicit owner and is consumed by native rendering and animated GLB export.

## Public request

Call the command through `StudioService.call` with these arguments:

- `actor_id`: required string naming an existing actor.
- `part_ids`: required nonempty array of unique strings. Each name selects a complete part in the actor's retained rest mesh.
- `max_angle_error_degrees`: optional finite number greater than zero and at most 15. The default is 0.5 degrees. This is the angular error admitted at the baker's sampled states.
- `max_samples`: optional integer from 2 through 512. The default is 256. It limits the number of stored correction keys, including the initial source keys and added adaptive keys.
- `expected_revision`: optional integer pinning the project revision through the ordinary service transaction.

For a project that already contains the admitted actor and facial composition:

```python
result = service.call("actor.bake_normal_correction", {
    "actor_id": "character",
    "part_ids": ["body"],
    "max_angle_error_degrees": 0.5,
    "max_samples": 256,
    "expected_revision": service.store.snapshot()["revision"],
})
binding = result["normal_correction"]
measurement = result["measurement"]
```

The result includes `status: "baked"`, the stored binding and a measurement report. The binding uses schema `imaginery.actor-normal-correction.v1` and method `posed_area_pre_skin`. The actor receives this binding under `normal_correction`; its array payload is an immutable, content-addressed NPZ inside the project. A later successful bake replaces the actor's active binding while retaining previously written payloads.

## Admitted source and ownership

Version 1 requires an existing facial composition with `normal_policy: "target_linear"`, `start_seconds: 0` and no loop. Actor deformation must use backend `cpu` and normal policy `skin`. A looping selected body motion is also rejected.

The selected part IDs determine the owned rows: every referenced vertex of each complete selected part. Source-only vertices without a retained face are excluded. Unknown parts, invalid part ranges and vertices shared with an unselected part are rejected. The correction payload contains exact zero deltas on all unowned rows.

This selection explicitly permits derived shading directions to change on the selected parts. Original authored normal arrays remain stored unchanged; unselected parts retain their existing shading normals. Positions, faces, UVs, skin weights, rig, original facial POSITION/NORMAL targets, speech coefficients and material assignments are not rewritten.

## Evaluation and sampled error

The baker first evaluates the ordinary facial morphs, body motion, jaw and ocular controls. It computes area-weighted vertex normals from the resulting posed triangles. For each owned row, it solves the existing blended skin transform for a corresponding pre-skin direction, then subtracts the existing facial normal vector to obtain the correction delta.

At runtime the order is:

1. Evaluate the original `target_linear` facial normal vector.
2. Interpolate and add the stored correction on owned rows.
3. Apply the existing skin transform and final normalization.

The initial correction clock contains the union of the facial and selected body keys. Its end covers both clips, so a body clip can continue after the facial weights have reached their final value. Stored times and deltas use Float32. Nonnegative times beyond the correction range hold the endpoint; negative sample times are unsupported.

Each interval is checked at its quarter, middle and three-quarter times. An interval exceeding the requested angular bound is subdivided and checked again. The report retains the tested times, observed errors, sample count and skin-matrix condition measurements. These observations establish a sampled bound. They do not prove a bound at every unsampled instant or assign image-quality acceptance.

The operation fails before publishing a new binding if the requested bound cannot be met within `max_samples`, the source keys collide in Float32, further subdivision exceeds Float32 time precision, the surface normal support degenerates, or a required skin transform is singular or near-singular. These failures do not raise the requested error threshold.

## Animated GLB

The exporter preserves all original facial target values and appends standard glTF targets containing `NORMAL` only. New targets have no POSITION displacement. One morph-weight channel combines the original facial interpolation with correction weights on their union clock. Original facial keys retain their Float32 values; original body, oral and ocular joint sampler clocks remain unchanged.

The mesh retains the original default weights and appends zero defaults for the correction targets. Its extras record the correction binding separately. Native and GLB consumers apply correction before skinning in the same order. The independent [face normal consumer](../../tools/consume_face_normal_v051.py) decodes the targets and animation directly, checks pinned correction bytes and ownership, and compares them with actual native PLY packets.

## Dependencies, reopening and verification

The binding pins the consumed rest mesh, rig, skin, source pose, motions, deformation settings, facial composition and regional controls. A changed input or payload fails validation and requires an explicit new bake. Camera and lighting changes do not rewrite the correction. The geometry cache includes the correction identity, payload and helper implementation identity together with its sampled state.

The existing project capture and portable bundle paths retain the NPZ. Dependency identities remain based on content when file references are relocated; a new location does not silently substitute different inputs. Source arrays and correction ownership are revalidated when the project is reopened.

[qualify_actor_normal_correction_v051.py](../../tools/qualify_actor_normal_correction_v051.py) exercises public authoring, unchanged source data, observed native normals, animated GLB and material consumers. Its independent interval probes differ from the baker's admission probes. Native images and portable observations are separate evidence. A successful bake or numeric consumer result does not itself accept a finished character or the full Studio.

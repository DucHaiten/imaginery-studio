# Persistent local material strokes

This extends the ordinary `authoring.edit` and `authoring.step` operations. The authored project stores an ordered stroke stack in `entity.params.surface_paint`, keyed by stable part and retained surface-domain identity. Source geometry, presentation UVs and shared source materials remain authoritative.

## Operation

Use the existing session ID, expected checkpoint, base revision and action ID with a nonempty `surface_strokes` array. Each operation supplies `entity_id`, optional `part_id`, `domain_id`, `expected_domain_sha256` and `op`.

- `add` supplies a `stroke` with a new `stroke_id`.
- `replace` supplies a complete `stroke` with an existing ID and keeps its stack position.
- `remove` supplies the existing `stroke_id`. Removing the final stroke removes that part's paint binding and restores its source material in subsequent snapshots.

A stroke contains `stroke_id`, `uv_path_m`, `radius_m`, optional `opacity`, optional `falloff`, and at least one of `base_color` or `roughness`. The path is an ordered list of points in the retained metric material chart. Radius is measured in metres in that chart. A single point makes a round mark; a polyline makes a continuous round-ended stroke. Repeated path joints do not accumulate opacity.

`base_color` contains three linear channel values from 0 to 1. `roughness` is one linear channel value from 0 to 1. Both channels use the same smoothstep mask and opacity. Existing texture factors still apply to already textured channels. Source scalar fallback values are retained when a new texture channel is created.

These coordinates are material coordinates, not world or geodesic distance. Faces sharing the same coordinates in one selected part sample the same mark. A retained domain separates these coordinates from later editable presentation UVs.

## Ownership and continuation

The session must own the selected entity. The part must have a current retained surface-domain binding. Requests with a stale domain SHA, wrong part, different domain, missing stroke ID or repeated new ID are rejected without publishing a partial source edit. A transaction validates every operation before it publishes any part's stack. Repeating the same action uses the existing idempotent authoring result.

The operation is discoverable in the ordinary tool schemas and can run through CLI, service and MCP dispatch. `authoring.step` commits the edit and observes the resulting native frame using the existing recoverable compound operation. It does not invent a review or accept the final product.

Atlas changes and supported refinement retain the domain identity while advancing its correspondence. New edits use the current domain reference. Existing stroke stacks remain attached by domain identity. Compatible procedural regeneration retains those source parameters and recompiles the paint against the current retained surface.

## Fresh procedural continuation after reopening

A portable project retains the authored asset, dependencies and manual edits. To create a new procedural session over that structured asset, pass its complete asset specification to `authoring.produce` with `producer_args.adopt_existing` set to the explicit boolean `true`. Ordinary creation continues to reject duplicate entity IDs.

Adoption requires every declared retained part, generated material and light to be present with matching IDs. Parts must carry the structured-asset schema, version, part identity, attachment ownership and retained PLY geometry references. Inline, imported and actor geometry owners are rejected by this rigid adapter. Each chunk rechecks its current and baseline mesh dependency bytes before generating anything.

The current retained shape, manual vertex and UV edits, surface domains, stroke stacks, materials and lights remain authoritative. An unchanged generated baseline preserves its exact original geometry reference even when a portable archive has relocated that reference. A compatible changed baseline goes through the existing merge and topology-correspondence path. The producer starts with a fresh plan and follows ordinary native observation, review and advance boundaries; it does not restore a previous session's progress.

## Material compilation

Snapshot compilation resolves surface coordinates, compiles existing material fields, then composes strokes into a private material for the selected active part. Other parts sharing the original material keep that material. Geometry, normal maps and channels not affected by the stroke remain unchanged.

Existing maps keep their dimensions and sampling transform. The compiler decodes sRGB color to linear values before blending and re-encodes it afterward. Scalar maps remain linear. Unaffected decoded texels and alpha are retained exactly. A generated map uses float data to retain scalar fallback values outside the stroke. Roughness/metallic and base-color/opacity companion channels must share compatible sampling for ordinary GLB packing.

Cache identity includes implementation, source material, source image hashes, ordered strokes, domain identity, domain bounds and the actual mapping plans. A manifest links every generated channel to its input and output bytes. Reuse validates those bytes; a damaged generated derivative is rebuilt from its source.

## Actual consumers

Native rendering and GLB export read the same compiled snapshot. The project bundle retains authored strokes and their original dependencies, allowing a fresh process to compile them again. A bundled source is editable; an exported GLB contains the resulting material maps.

The qualification harness is `tools/qualify_surface_paint_v051.py`. It compares the source channel equations independently with decoded native material maps and GLB image data, checks texture transforms and samplers, exercises topology and procedural continuation, and renders the portable result in a separate interpreter. Raw measurements and actual image review belong to the current work index, `surface_paint_work_index.json`.

Private compiled material IDs belong to their compilation context. The exported primitive's stable source entity and part identify the material being consumed. The checker first validates that assignment, its isolation, decoded channel values and sampling. It then records the proved private-ID correspondence for the expected geometry binding while leaving the generic geometry consumer and authored source unchanged.

The `consume-retained` phase can independently check exact candidates from an already completed native attempt. It validates the original source basis, native job and image bytes, actual review references, source-retention witnesses and candidate hashes, then opens the retained bundle in a fresh process. The parent attempt keeps its original checker status; the follow-on records its current checker, unchanged parent inputs and its own consumer result.

## Implemented scope

The rigid adapter supports editable parts, up to 128 operations per request, 256 strokes per stack, 1024 points per stroke and 8192 total points. Existing image maps are bounded to 16 megapixels. Repeated and mirrored domains must fit one sampling tile so a local mark has an unambiguous texture location.

A clamped domain may extend outside the image when every active stroke's transformed continuous support stays inside the image with a half-texel border margin. The compiler derives that support from the complete path, radius and mapping matrix, including rotations and negative scale. It then verifies that all four decoded border rows and columns remain unchanged. Exterior faces therefore keep sampling the original edge pixels while the interior mark is edited. This retains the complete domain, original image dimensions and original transform.

Explicit multi-tile rebaking, independent overlapping chart selection and marks crossing clamped boundaries remain separate implementation work. Native actors now use the explicit rest/posed ownership adapter described in [the actor surface API](native_actor_surface_api_v051.md); its measured CPU and export profile retains the same ordinary stroke operations.

This API documents the implemented material mechanism. Character, town-game and film qualification remain governed by the accepted master goal and current qualification policy.

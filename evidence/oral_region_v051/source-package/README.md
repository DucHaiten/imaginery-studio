# Retained MakeHuman oral source handoff

The eight oral asset files in `assets/` have been acquired and verified. They match both the pinned public mirror Git blobs and the decoded files obtained directly from the official MakeHuman system asset ZIP. This is source acquisition and inspection only. It does not claim a completed Studio binding, native render, animation, or exported consumer result.

## Origin and retrieval

The upstream origin is MakeHuman. The official archive is `https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip`, size 280,737,770 bytes, ETag `"10bbb7ea-6160e7c0d7996"`. The retained official verification used conditional HTTP 206 ranges and ZIP CRC verification to retrieve nine selected entries, including the pack metadata. It transferred 2,640,516 bytes. It did not compute a hash of the full archive.

All eight decoded oral asset files exactly match the earlier mirror retrieval from `simgine/simgine` at commit `86fcd2ee908326a280e93f6e4142ccc3c41a948c`. The initial Git blob SHA checks, transport responses, failed connector binary reads, and successful alternate texture retrieval remain distinct historical receipts. They have not been relabelled as official retrieval.

`provenance/official-pack-verification.json` is an exact copy of the parent verification receipt, SHA256 `c517b29e389d3410adda6c5310f3698eda705d50c1093b9cf79444d2acff1a0d`. `provenance/official-comparison.json` independently records byte comparisons against all eight local handoff files. `provenance/makehuman_system_assets.json` is the exact official pack metadata. Its `teeth_base` and `tongue01` records identify author `makehuman_system`, source `http://www.makehumancommunity.org`, and license CC0.

The six original OBJ, MHCLO and material files retain their September 2020 CC0 headers, including the named copyright holders Data Collection AB, Joel Palmius, and Jonas Hauquier. `reference/LICENSE.ASSETS.md` retains the upstream CC0 text.

## Actual geometry and UV data

- `assets/teeth/teeth_base/teeth_base.obj` has 3,868 source vertices, 4,712 UVs, 3,560 quads and no authored normals or named object groups. The diagnostic fan triangulation contains 7,120 triangles.
- The teeth mesh contains 32 separate 63-vertex tooth components and one 1,852-vertex soft-tissue component. Sixteen tooth components map to the upper helper and sixteen to the lower helper. Each tooth has a 12-edge open root boundary. The source geometry is retained without caps or replacement teeth.
- The 1,852-vertex component has 3,536 triangles and two boundary loops, containing 144 and 24 vertices. Its shape and retained diffuse texture support the interpretation as oral support/lining. The source OBJ does not name this component. It is not a sealed cavity by itself. The smaller loop is posterior in retained head coordinates.
- The lining has 876 lower-mapped and 976 upper-mapped vertices. Its triangles comprise 1,654 lower, 1,848 upper and 34 crossing the upper/lower ownership boundary. The crossing faces are retained explicitly, not discarded when separating rigid tooth ownership.
- `assets/tongue/tongue01/tongue01.obj` has 226 vertices, 264 UVs and 224 quads. Its 448 diagnostic triangles form one closed manifold component.
- Source corner UV indices are present in the NPZ arrays. Teeth require 4,712 distinct position/UV pairs, including 788 source positions with multiple UV indices. Tongue requires 264 pairs, including 38 seam positions. Position-only import would lose these seams.

`inspection/inspection.json` retains every component's source vertex and triangle indices. `inspection/teeth_base-source-arrays.npz` and `inspection/tongue01-source-arrays.npz` retain original vertices, UVs, triangulated corner indices, source polygon IDs, MHCLO rows, mapped positions, and exact helper ownership codes. `inspection/source-boundaries.json` retains ordered lining loops and all 34 crossing triangle IDs.

## Mapping to the existing head

The retained full base mesh has SHA256 `8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c`, Git blob `d26635e9326e3cca30778fd7b9c00062b03cce09`. Its bytes match the base mesh in the pinned mirror. It is also the original source retained by the frozen .5 specimen. `reference/source-mapping.npz` is an exact copy of that specimen's crop/seam correspondence.

MHCLO indices refer to the complete original base mesh, not crop-local or seam-duplicated vertices. For each axis, the scale factor is the absolute coordinate separation of the two declared source vertices divided by the declared scale denominator. A three-reference row evaluates the weighted base positions plus its offset multiplied by the three scale factors.

The current teeth factors are x 1.1879248300679728, y 1.1883780332056204, z 1.1881298992161253. Lower rows reference full-base vertices 15006, 15010 and 15041. Upper rows reference 15069, 15077 and 15111. All three references in every row belong to the same source dental helper. Teeth weights include signed values from -0.89433 to 1.27297. They are geometry mapping coefficients and are retained without clamping or normalization. Fitted coordinates differ from the authored OBJ reference shape, so raw OBJ insertion is not the fitted result.

Tongue rows directly reference base vertices 13380 through 13605, one vertex per row. These fitted positions exactly match the original tongue OBJ decimal coordinates on this base. Its actual asset UVs are retained separately from the base helper's UVs.

The source OBJ to retained head transform, in metres, is:

- head x = 0.1 * OBJ x + 0.0003475
- head y = -0.1 * OBJ z + 0.13741
- head z = 0.1 * OBJ y - 0.72104

The reported mapped inspection arrays evaluate the decoded decimal source in Float64. Upstream MakeHuman stores proxy weights and offsets in Float32. The arrays are explicit source analysis, not a claim of bitwise execution of upstream MakeHuman.

The mapping convention was checked against `Proxy.getCoords` and `TMatrix.getMatrix` in upstream `makehuman/shared/proxy.py` at commit `a8bc2d54ff0ac92e78ff71431b1023eda42bf482`. Program source was read as a reference and was not copied into the Studio application or asset data.

## Original authored jaw binding

`reference/default.mhskel` and `reference/default_weights.mhw` were obtained directly from official `makehumancommunity/makehuman` at commit `a8bc2d54ff0ac92e78ff71431b1023eda42bf482`. Their bytes match Git blobs `b02cbecae00143856410d7561adf006d83bf9b3e` and `66185806afacf87749be8e5cf6dbf66496b2a6b0`. Both files explicitly declare CC0. The retrieval receipt is `upstream-rig-retrieval.json`.

The default rig explicitly gives `jaw` a `head` parent and places its head at the centroid of source vertices 14590 through 14597, the posterior `joint-mouth` helper. Its tail is source vertex 991. The separate `joint-jaw` helper centre is not the tail selected by this rig.

- Jaw head in the retained head gauge: x 0.3475 mm, y 73.265 mm, z -32.565 mm.
- Jaw tail: x 0.3475 mm, y 14.350 mm, z -105.490 mm.
- The authored rotation plane is defined by `neck03____tail`, `jaw____tail`, and `jaw____head`. Its transverse normal establishes the left/right axis. Positive rotation around retained head +X moves the anterior lower jaw down and posteriorly.

The weighted descendants of the jaw are `jaw`, `oris01`, `oris07.L`, `oris07.R`, `special04`, `tongue00` through `tongue04`, and `tongue05.L/R`, `tongue06.L/R`, `tongue07.L/R`. The full hierarchy, including unweighted intermediate bones, is retained in `inspection/jaw-binding.json`.

Raw source weight totals are not unit sums. Upstream `VertexBoneWeights._build_vertex_weights_data` in `makehuman/shared/animation.py` first accumulates Float32 totals across all source bones, normalizes each contribution, merges duplicate bone/vertex rows, stores Float32 weights, and removes normalized contributions at or below 0.0001. It assigns any zero-total vertex to the root and does not renormalize after thresholding. These rules apply to skin weights, independently of the signed MHCLO geometry mapping coefficients.

`inspection/default-jaw-binding.npz` retains the source bone order, normalized bone matrix, jaw-descendant indices, full-base aggregate jaw weights, and exact crop/seam correspondence. The aggregate uses 1,011 of the 4,500 retained anatomy positions including seam duplicates. Synthetic eyes and collar are separate parts and are not represented by this source anatomy array.

The upper lip's actual overhang vertices 509, 468 and 474 have zero aggregated source jaw weight. The lower lip vertices 523, 493 and 494 have approximately 0.851, 0.877 and 0.890. Thus the original authored data distinguishes the visible folds that the previous inner semantic anchors alone did not describe.

## Lip topology and inspection image

The current body's only open edge loop is its 50-vertex lower crop boundary. The lips are folds of the connected source surface. Exact medial edge chains are:

- Outer upper lip inward: 467, 509, 468, 474, 520, 537, 554.
- Inner lower lip outward: 523, 493, 494, 513, 495.

Each consecutive pair is an actual retained body edge. These observations are not a complete authored control ring. The existing inner semantic anchors at source vertices 554 and 523 sit behind the visible upper overhang. Source crop triangles 587 and 5032 contain the visible upper strip around 509 and 468.

An independent opposite-edge traversal of the original body quads also verifies the implementation agent's closed 38-vertex loop through upper source vertex 474 and lower vertex 493. Every vertex has degree four. Lateral extrema are source vertices 432 and 7192. Excluding those corners, the upper arc contains 23 vertices and the lower arc 13. Normalized jaw fractions range from 0 to 0.225 on the upper arc and from 0.409 to 0.877 on the lower arc; both corner fractions are 0.313. `inspection/lip-rim-loop-verification.json` retains the complete loop, original quad IDs, positions, and exact source oris/jaw fractions. This is an observed source edge loop, not a pre-existing named control in MakeHuman.

`inspection/source-mouth-section.png` shows the retained source body, fitted lining and tongue, the authored jaw frame, and a magnified view of these folds. It was inspected directly. It is a measured sagittal section 1 micrometre off centre, not a native render or acceptance proof. The tooth shells do not intersect this central section between the incisors.

## Materials and completion scope

Both actual diffuse textures were decoded successfully: `teeth.png` is 2048 by 2048 RGBA and `tongue01_diffuse.png` is 1024 by 1024 RGB. The teeth texture has alpha values from 0 through 255. `inspection/materials-and-uv.json` records image dimensions, UV seam counts, and sampled source diffuse values.

The original teeth material uses the legacy Phong route; the tongue uses a legacy litsphere route and names `data/litspheres/lit_matte.png`. That additional legacy shader image is not acquired in this handoff. All eight oral asset files requested for mesh, mapping, original material and diffuse texture are retained. A native PBR material built from these diffuse images is an explicit material adaptation, not a reproduction of the original legacy shader.

The acquisition and data inspection are complete. Application binding, rigid intermediate-time dental motion, protected eye/neck/collar ownership, native closeups, and consumer export verification belong to the implementation qualification and are not asserted by this source handoff.

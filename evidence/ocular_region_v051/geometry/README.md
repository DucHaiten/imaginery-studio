# Ocular source geometry evidence

This directory retains the bounded geometry evidence for the source-owned ocular slice. The helper input anatomy and two globe meshes have the same content identities as the corresponding parts in the final author's pre-bind source. Native appearance, mixed actor replay, export and product acceptance are evaluated by their separate consumers.

## Retained records

- `final-sleeves-left.json` and `final-sleeves-right.json` are unchanged copies of the final helper reports.
- `source-adapter-report.json` is the unchanged source inspection summary. `source-identities.json` identifies its existing pinned references, canonical input meshes, application modules and test files by SHA256.
- `helper-tests.txt` is the complete stdout and stderr of a fresh focused test replay. `helper-tests.json` records its arguments, environment, time, exit code and file identities.
- `rejected-direct-rim/` preserves the original rejected numeric arrays and reports byte for byte. Its two `retrospective-self-intersections` reports were measured later on those retained arrays with the frozen final checker. They are explicitly separate from the original reports.
- `replay_rejected_direct_rim.py` checks retained identities and replays that retrospective measurement. `manifest.json` identifies every evidence file in this directory except itself.

## Observed cause and repair

Each original source socket has 734 triangles and a 40-vertex outer rim. The upper rim contains a folded lacrimal region, with six backward horizontal edges on the left and seven on the right. It is not a single-valued curve in the horizontal coordinate. Preserving its cumulative edge order while directly sweeping it toward a simple globe opening twisted the intervening strip. The retained rejected arrays contain 42 proper nonadjacent triangle crossings per eye in the open state. These are actual geometric crossings, independently checked after the FCL broad phase.

The original rejected reports also used a triangle's normal dot product against its open-state normal as a pass condition. That condition was superseded: a surface rotating more than 90 degrees is not by itself a collapsed or crossed surface. The original reports remain unchanged as historical records. The later crossing reports supply the relevant diagnosis without relying on that obsolete condition.

The final construction retains the real source collar around the fold. It clips original socket triangles at an enclosing sphere whose radius is 97.5 percent of the smallest original rim radius, approximately 14.9991 mm here. It selects the connected collar that contains the complete original rim, retaining 176 collar triangles and a 56-vertex inner boundary per eye. The moving sleeves attach to that inner boundary. Original outer positions remain exact; no existing source vertex is moved or renumbered by this helper.

Each collar triangle belongs to the upper or lower component by its original eyelid support. Shared positions and source ancestry are identical. Cut corners retain three-source-vertex barycentric ancestry, source UV and source normals. Collar blink deltas are zero. Moving sleeves keep their source ancestry and use their own parameter and radial coordinates for rendering UV. This UV distinction is explicit in the output and does not claim that the sleeve is an unmodified original source surface.

The final sleeves use 16 blink intervals, eight radial segments and 102 shared horizontal samples. The two moving inner edges meet exactly at closure. The outer boundary remains fixed. Parameter coalescing uses Float32 coordinate resolution while retaining each arc's own authored source corners, addressing near-duplicate strips at the translated head height.

## Measurement and limits

The fitted globe radius is 11.5 mm and the declared inner-edge radial clearance is 250 micrometres. Actual triangles, rather than just their vertices, are measured against that sphere. Every key and the quarter, midpoint and three-quarter states of each linear interval are evaluated. A conservative motion bound covers the unsampled positions in those same intervals. The final complete-interval clearance lower bounds are 180.8504 micrometres on the left and 182.4500 micrometres on the right. The smallest sampled triangle clearance is approximately 232.4619 micrometres.

For each interval, the triangle cross product is quadratic in time. Its projection on the interval-start normal is minimized analytically over the full interval; the resulting positive bound rejects a collapsed triangle without treating accumulated normal rotation as inversion. Float32 triangle area is also measured at the recorded sample states, with zero zero-area triangles in either final eye.

Self-intersections are checked on Float32 geometry at all 17 keys and 16 interval midpoints, 33 states per eye. FCL supplies candidate contacts. Exact-coordinate adjacency, proper segment-triangle crossings and coplanar area overlap checks distinguish crossings from shared boundaries, source boundary T junctions and the closed eyelid seam. The final reports have zero proper nonadjacent crossings and no truncated broad-phase results. This is a sampled self-intersection result, not a continuous collision proof. Continuous clearance and oriented-area bounds apply to the helper's local linear morph intervals; downstream skinning, scene motion and native rendering are separate obligations.

## Source and replay

Pinned MakeHuman base, skeleton, weights and retained crop/seam mapping are referenced from the existing `evidence/oral_region_v051/source-package/reference/` directory. They are not duplicated here. That package's README retains their upstream and license provenance. The canonical input mesh identities also match the `geometry/anatomy.ply`, `geometry/eye-0.ply` and `geometry/eye-1.ply` parts in the final author's pre-bind project. Their construction is the retained `tools/qualify_face_normal_v051.py` specimen path: the 0.5 face-height neck crop, cylindrical source seam and existing 24-segment, 12-ring spherical eye parts.

Run `replay_rejected_direct_rim.py` in the recorded Python runtime with NumPy, trimesh and python-fcl available. It reads only the retained rejected arrays, verifies the frozen checker hash, and compares the new measurements with the recorded retrospective reports. The original failed arrays are preserved to make the cause inspectable; they are not admitted geometry.

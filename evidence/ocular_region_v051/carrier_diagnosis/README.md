# Ocular carrier diagnosis and bounded simulation

This package records the body-pose failure found after the local source-collar geometry checks, the original-boundary diagnosis, and the simulated source-owned rigid carrier correction. It is separate from the unchanged `../geometry/` package. It does not assign native appearance, export or complete-animation acceptance to the corrected actor.

## Evidence and inputs

`analysis.json` is the complete result of the retained `analyze.py` run. It contains the actual failing triangle corners, independent distance measurements, original rim measurements at 14 times, both correction simulations and an independent SciPy oracle for the implemented helper. `execution.json` records the command, times, code hash and output hash. `summary.json` extracts the main measured outcomes.

`source-identities.json` records exact SHA256 identities for attempt C's source, previous actor, GLB, deformation, ancestry, original implementation identity and other required inputs. It also identifies the application dependencies used for this later analysis and references the existing pinned anatomical sources. The diagnostic input implementation is `11fe9ca65211e3bbe04f53e7faa208ecd3195edd094df12a88b6db41f876d681`.

`c-native-posed-clearance-original.json` is an unchanged copy of the original native triangle diagnosis. The three small independent consumer source files in `analysis_support/` are retained snapshots, so later edits to those tools cannot silently change this analysis. Source archives, the large scene JSON and the GLB are referenced by their identities rather than duplicated here.

## Confirmed posed failure

The original C consumer found three failing lid triangles in two sampled eye states:

- At 0.5161795918367347 seconds, right upper lid triangle 106 has clearance -65.8577 micrometres in the decoded GLB. This triangle is outside the fixed collar prefix.
- At 1.3583673469387756 seconds, left upper lid triangle 70 has clearance -303.5147 micrometres.
- At the same time, left lower lid triangle 61 has clearance -833.7711 micrometres. Both left triangles are within the fixed source collar prefix.

These are real intrusions. An independent long-double calculation projects onto the triangle plane, admits that projection only when its barycentric coordinates lie within the triangle, and also evaluates all three clamped edge segments. It selects the nearest admissible point. The result agrees with trimesh in the original metre coordinates and after rescaling to millimetres and micrometres. The recorded closest-point barycentric coordinates are inside the triangles, and several actual vertices are inside the fitted globe. This excludes an extrapolated closest-point or coordinate-scale explanation for these failures.

The fixed collar vertices retain approximately 57.5 percent joint_0 and 42.5 percent joint_1 ownership. The C globe follows joint_1 through its gaze joints. This difference moves the globe relative to its source socket. Original eye vertices average approximately 59.04 percent joint_0 and 40.96 percent joint_1; nearby original rim vertices average approximately 56.89 percent joint_0 and 43.11 percent joint_1.

## Original boundary at the omitted body key

The original C consumer's 12 times did not include the body key at 1.2 seconds. Adding that key reveals penetration of the preserved original left rim itself. The exact segment between source skin vertices 2332 and 2329 has clearance -0.5885908 mm against the actual decoded globe. Vertex 2332 is already inside by 0.5288733 mm. The closest segment fraction is 0.43976141189865325. These are original source boundary positions, not new sleeve vertices.

This observation rules out a collar-only skin blend correction while preserving the original rim. The globe's body attachment must follow its original source region. At this key, the existing globe centre differs from the rigid frame fitted to the original skinned eye by 6.121567 mm. The same original rim has positive clearance of approximately 3.898887 mm against that fitted carrier.

## Simulated correction

The correction fits a proper rigid transform to all original eye vertices after the original body skin. It preserves the original collar and source skin contributions. Only each sleeve's radial head contribution is replaced by its eye's carrier; the globe and its gaze axes follow that carrier.

Two variants were measured on the same 14 states, including the original consumer times and body keys at 0.6 and 1.2 seconds:

- An instantaneous rigid fit at every sampled time has minimum actual triangle clearance 226.6420 micrometres.
- A carrier fitted only at the four original body keys, 0, 0.6, 1.2 and 1.8 seconds, has minimum clearance 224.9214 micrometres when sampled through the existing native SLERP and linear local-translation rules.

Neither simulation has a negative clearance at those states. Original body frame fields, times and original joint pose entries remain exact. The four-key carrier is an interpolated approximation to the instantaneous fit: the largest sampled centre deviation is 0.658288 mm, and the largest rotation-matrix component difference is 0.0009648801. The full report records the residual deformation of the old skinned eye from its best rigid fit as well.

The helper's four-key transforms were also compared with an independent `scipy Rotation.align_vectors` calculation on the original skinned eye vertices. Rotation and centre agreement is within numerical precision. A deliberate 100-micrometre change to one derived carrier translation is rejected by source rederivation. These checks concern the retained key construction and preservation rules. The simulation is bounded to its 14 states and does not prove continuous posed clearance or self-intersection absence.

## Replay

Run `analyze.py --attempt PATH_TO_RETAINED_ATTEMPT_C` with the recorded NumPy, SciPy, trimesh and pygltflib runtime available. The script verifies all declared C input identities and its application dependencies, reads the retained independent consumer snapshots, and emits its full result as JSON on stdout. It does not alter the attempt, application, tests or prior geometry package. The matching C input folder is required; this compact evidence folder intentionally does not contain another scene archive or GLB copy.

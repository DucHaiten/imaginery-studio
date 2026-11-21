# Reference reconstruction in v0.5.0

## Product contract

The reference engine consumes actual image pixels, supplied or estimated cameras,
landmark observations, silhouettes and depth. It produces normal editable mesh
parts in metres with Z up. Its evaluator projects the current source geometry;
it does not compare two copies of input annotations or accept a producer's PASS
claim as evidence.

StudioService dispatches the commands in REFERENCE_COMMANDS. A mutating command
returns a source proposal and a result. The service commits that proposal through
one ProjectStore source replacement, producing one revision and one undo entry.
Read-only analysis returns only a result. Generated arrays, meshes and textures
are content addressed and carry byte hashes.

## Commands and inputs

- reference.configure accepts targets, views, criteria, assumptions and fit_options.
  targets contains existing entity IDs. Each view has a stable id, a camera,
  role fit, heldout or observation, and one or more of image, mask, depth or
  landmarks. Masks and depth arrays must have the calibrated image dimensions.
  An image alone does not count as a measured silhouette or landmark array.
- reference.calibrate accepts world_points, image_points and camera. Four or
  more noncollinear correspondences are required. Perspective cameras use PnP
  initialization and robust joint refinement. Orthographic cameras use the same
  explicit pose model and nonlinear refinement. Optional view_id applies the
  fitted camera to one configured view through a source proposal. Residuals,
  success, iterations and elapsed time are returned.
- reference.fit accepts entity_id and options. Options include iterations,
  rigidity, prior_weight, max_step_m, protected_vertices, robust_px,
  silhouette_samples, depth_samples and min_improvement. It jointly solves all
  training-view constraints. Held-out observations never enter the deformation
  objective. It returns iteration errors, accepted steps, local inversion damping,
  all affected training views, before metrics and measured after evidence.
- reference.evaluate accepts an optional criterion override, either a direct
  threshold dictionary or a dictionary containing thresholds. It evaluates the
  actual current mesh, transforms, material dependencies and observation bytes.
- reference.segment accepts image, optional portrait_package and face_index.
  It runs the real local MediaPipe detector and semantic segmentation model and
  returns immutable arrays for 478 facial landmark predictions and category
  labels. More than one detected face requires explicit face_index. Labels are
  background, hair, body skin, face skin, clothes and accessories.
- depth.import accepts an optical-axis depth map and camera, plus optional mask,
  depth_scale, depth_offset, stride, max_depth_jump_m and backing_thickness_m.
  It unprojects valid pixels into a native mesh. Triangles crossing a declared
  depth discontinuity are omitted. Optional backing and boundary walls are
  labelled inferred geometry, separately from depth-observed front triangles.
- depth.estimate accepts method monocular or stereo. The monocular route accepts
  image, model_package, input_size, threads, provider, and either explicit depth
  anchors or an explicitly assumed depth range. Stereo accepts left, right,
  left_camera, right_camera, near_m, far_m, planes, window and uniqueness.
- reconstruction.triangulate accepts a camera dictionary and tracks with named
  view observations. It returns accepted 3D points and rejected tracks with
  reprojection, cheirality or insufficient-parallax reasons.
- reconstruction.visual_hull accepts views with calibrated silhouettes, bounds
  and resolution. It intersects all training silhouette cones, optionally
  intersects optical-axis depth, and extracts one editable 3D surface.
- reconstruction.from_images accepts image records and provider auto, object
  or portrait. Each record can supply camera, view_role, role or mask. Omitted
  masks are generated from the input pixels. With no camera or view-role
  answers, the object route recovers cameras from SIFT correspondences,
  essential-pose recovery, triangulation and common-gauge PnP. Uniform images,
  pure rotation, insufficient parallax and cameras that cannot join the common
  gauge fail with explicit reasons. They do not return an invented mesh.
- reconstruction.from_video accepts video, optional ascending frame_indices
  or frame_count, and the same image-provider arguments. The legacy frames
  spelling remains supported; supplying both spellings requires identical
  selections. An explicit selection cannot be combined with frame_count.
  Decoding uses the
  shared video_observations helper. Every selected frame retains integer source
  PTS, rational time_base, timestamp_fraction, exact decoded time and a pixel
  hash. Nominal FPS is never substituted for PTS. Duplicate, missing or
  nonmonotonic timestamps are rejected.
- reconstruction.portrait invokes the explicit semantic portrait provider.
  The automatic image route chooses this provider when the first supplied image
  contains a detected face. provider object disables this domain selection.

## Coordinates and calibration

World coordinates are metres, X right, Y rear and Z up. Camera coordinates are
X right, Y down and Z forward. world_to_camera is a 4 by 4 affine transform with
a proper orthonormal rotation. Perspective projection supports fx, fy, cx, cy
and radial/tangential distortion k1, k2, p1, p2, k3. Orthographic projection uses
pixels per metre. Image coordinates address pixel centres at integer x/y.

camera_model rejects nonfinite arrays, principal points and near distances,
invalid dimensions, nonpositive focal lengths or near distances, reflected
rotations and unsupported projection types. Positions and
look-at targets may be supplied instead of a matrix. Imported depth is the
camera's optical-axis Z distance, not Euclidean ray length. Projection,
unprojection, triangulation, geometric evaluation and the native calibrated
sensor share this convention.

Source units and measured scale are different facts. A source mesh has metre
coordinates even when those metres derive from an assumed face height or
assumed object extent. scale_status records that distinction. An automatically
recovered monocular or essential-matrix gauge is not certified metric scale.

## Joint fitting and correspondence

Landmarks anchor either a mesh vertex or a triangle with three nonnegative
barycentric weights summing to one. An entity_id and optional part_id resolve
local anchors in scenes containing multiple mesh parts. A two-dimensional
observation is measured in its own calibrated image. Visible false explicitly
excludes a landmark from the objective and evaluator.

The solver assembles all active view constraints in one sparse system. Image
landmarks use robust residual weights. Silhouette correspondences are recomputed
from actual z-buffer boundaries. Depth constraints sample the same rendered
triangles and barycentrics. Laplacian displacement regularization preserves
local shape; a declared prior controls unconstrained displacement. Protected
vertices are fixed exactly by removing their displacement degrees of freedom
from the solve, rather than by a large penalty. Local inversion damping limits only incident
vertices, followed by a global positive-orientation and objective-descent check.

The result records every accepted iteration, objective before and after,
equation count, solver iterations, maximum displacement, local damping count,
global step and affected view IDs. These checks prevent local triangle reversal;
they do not claim to be a general self-intersection proof.

Silhouette containment is available internally for anatomical support geometry.
It penalizes visible support outside the observed person outline without
pulling a bare scalp all the way to the outer hair boundary. All such views
still participate in the same solve.

An outer_boundary silhouette mode fills interior projected holes only while
forming boundary correspondences. Anatomical eye and mouth apertures therefore
do not become correspondences to the exterior of a person. The actual source
mesh and the evaluator's projected mask retain those apertures. Object views
keep the default full-boundary behavior.

## Raw object reconstruction

The object route uses an input alpha channel when present. Otherwise it runs
GrabCut initialized from observed border colours. That border-background prior
is recorded. Calibrated input and supplied view roles remain distinct from
automatically estimated cameras. A supplied role carries an assumed scale and
does not acquire a calibrated label by being used in a successful reconstruction.

Camera estimation uses actual SIFT features and ratio-filtered correspondences.
The first reconstructable pair supplies the essential pose; later cameras use
PnP against the shared sparse scene. Correspondence intersection rejects weak
parallax and points with excessive reprojection error. A supplied baseline can
provide a metric gauge. Focal length inferred from a declared FOV remains an
intrinsic prior.

The volume generator first computes conservative silhouette-frustum bounds by
linear programming. It then carves one common volume using every training view
and extracts a closed marching-cubes surface. This spends resolution on occupied
extent instead of empty outer margins. A silhouette envelope cannot recover
concavities absent from the observations. Inferred surfaces and unmeasured
scale remain explicit in the source provenance.

## Semantic portrait provider

The provider uses a neutral CC0 MakeHuman anatomical template, the MIT
HumanForge-to-MediaPipe correspondence data and actual MediaPipe detections from
the supplied RGB photographs. It contains no prior subject's fitted geometry,
hand-labelled photo coordinates, vertex deletions or per-view repair scripts.
The template includes skull, face, ears, neck and upper chest. Cropping and scale
are expressed relative to semantic forehead/chin landmarks and declared options.

The default face-height gauge is 146.05 mm and is explicitly assumed. An image
does not establish metric face size. Weak-perspective cameras are estimated from
the detected facial correspondences. An initial pose is followed by two
registrations using landmarks that face the camera and pass actual z-buffer
visibility against the fitted anatomical support. A detector prediction through
a nose, cheek or eyelid occluder is not treated as a visible pixel observation.
Nonfacial views can supply a camera or
view role. Sharing subject framing across nonfacial views is also recorded as a
prior. A supplied calibrated camera is authoritative even when a face is
detected; detector landmarks do not replace its extrinsics. Working image size
and its scale relative to the original are retained. Intrinsics are resized
using the pixel-centre convention, including the half-pixel principal-point
offset. A supplied foreground mask must match the original image, contain
finite values and have nonempty foreground. It is resized with nearest-neighbor
sampling, used in fitting and evaluation, and included in cache identity by
its original file hash.

The semantic model produces person, hair, skin, clothing and accessory evidence.
Colour-boundary GrabCut refines those predictions, without assuming a white
background. The connected subject is selected again after GrabCut, which can
otherwise leave an isolated background pixel that changes the entire silhouette
camera framing. Nonfacial framing includes the anatomical coordinate origin;
placing the principal point directly at the observed bounding-box centre is
incorrect for a profile whose anatomical depth coordinates are offset.
An uncropped training bust determines the necessary lower anatomical crop when
the caller has not explicitly set a crop extent.

The joint anatomical fit uses visible facial correspondences and training
silhouettes. Observed skin contours can expand anatomical support, while hair
and garment outlines constrain containment. The defaults are eight iterations,
rigidity 65 and a 12 mm step limit. Triangle orientation and nonadjacent triangle
collisions are checked after Float32 conversion, with a coordinate-precision
clearance. Local damping cannot allow an independent distant region to stop
moving merely because a small anatomical feature contacts another surface.
Swept broad-phase bounds are reused during damping and line search; exact
triangle separation is still checked at every candidate position. Native FCL
is an independent qualification oracle for this predicate.

Silhouette intersections measure outer extent but cannot recover the concavity
under a chin or between a neck and collar. A signed-distance field combines the
fitted anatomical solid in skin regions with the observed silhouette envelope
in hair and garment regions, with a continuous semantic transition. This skin
support is explicitly a prior, not measured image depth. A connected detailed
face patch, including its oral and orbital topology, is then inserted through
a conforming boundary-ring graft. The detailed patch is retained unchanged;
the envelope beneath it is removed. The joined surface must have consistent
winding, no added open seams and no nonadjacent intersections. Adaptive seam
search depends on those geometric conditions, never on evaluation-image scores.
Temporary caps used to form the anatomical solid are not copied as facial
triangles into the delivered model.

Image-edge foreground is treated as a cropped observation. Foreground rays can
continue through a declared crop only where the nearest image-edge mask is
foreground, and only if every crossed edge is declared cropped. A cropped top
does not admit background rays or uncropped side directions. Anatomical
completion and semantic propagation beyond that edge are labelled inferred.
Hair and clothing have separate editable surface parts and complete anatomical
support parts. Two fitted eyeball surfaces use the target's actual fitted eye
rims. Source facial topology takes precedence over a segmentation network's
hair label on beard pixels.

Photo atlases retain actual source appearance. Every triangle has its own
disjoint surface chart, baked from world-space samples using surface facing,
source foreground and complete-target z-buffer visibility. Depth is evaluated
on the projected triangle plane at the actual subpixel sample position, so
nearest-pixel depth differences on a sloping surface do not create false
occlusion holes. A partly occluded
triangle therefore cannot read another triangle's foreground texels through an
overlapping projective chart. Three-pixel gutters extend the same surface's edge
samples; hidden faces never borrow a neighbor's chart. Unobserved regions use
observed class-colour priors. Continuous-envelope triangles can cross a semantic
boundary, so their visible foreground photo samples are not discarded merely
because the triangle's editable part label differs from a pixel's class. The
independent eyeball surfaces retain skin-class restrictions. Texture projection retains photographic lighting;
it does not claim to have separated illumination from material albedo. Held-out
images do not supply texture pixels or shape deformation constraints.

## Depth providers

The monocular estimator is Depth Anything V2 Small, executed through ONNX Runtime.
Its output is learned relative inverse depth. Pixel brightness is not converted
to geometric depth. Preprocessing follows the pinned DPT configuration: RGB,
ImageNet normalization, bicubic resizing, preserved aspect ratio and dimensions
that are multiples of 14. The default network target is 518 pixels. Invalid or
constant inference output is rejected.

Two or more distinguishable positive depth anchors can calibrate inverse depth.
Contradictory near/far ordering is rejected. An assumed near/far range produces
assumed scale, never measured scale. Monocular prediction alone does not
establish the shape of a hidden back surface.

The stereo provider searches inverse-depth planes through calibrated camera
rays and uses local normalized cross-correlation. Confidence compares the best
plane with nonadjacent competing planes. Constant texture, occlusion and
ambiguous matches remain invalid rather than receiving arbitrary filled depths.
Sub-plane interpolation refines valid depths. Metric status derives from the
calibrated baseline, not from the image dimensions.

## Evaluation and evidence

Supported thresholds are max_landmark_rms_px, max_depth_rmse_m,
min_silhouette_iou, max_boundary_p95_px and min_surface_coverage. Additional gates
are require_heldout and require_metric_scale. Unknown criterion names are
rejected. Missing required measurements produce UNKNOWN. Failed thresholds
produce FAIL. With no declared criteria the evaluator does not issue PASS.

Landmark and depth limits apply to the worst measured view, so many easy views
cannot average away one failing view. Landmarks behind the camera fail the
relevant gate. Silhouette IoU and symmetric boundary residuals come from the
current source mesh rasterization. A configured image filename or annotation
file is never sufficient for a likeness PASS.

Evidence includes original/working image provenance, actual projected outlines,
landmark residual segments, per-view residuals and camera-scale status. Surface
coverage uses seven interior samples per triangle, z-buffer face identity and
area weighting. It is a finite-resolution visibility estimate; partially
sampled and unseen triangle indices are recorded. Visibility is not proof of
the accuracy of unseen surfaces, material identity or perceptual likeness.

A held-out view never deforms the mesh and never paints the texture. Its camera
may still be registered from that view's image landmarks when no calibrated
camera exists. Such a test measures shape generalization conditional on that
estimated camera; it is not a fully held-out camera-calibration benchmark.

Evaluation caches include source/dependency bytes, configuration, implementation
hashes and criterion overrides. Depth and portrait caches verify all generated
artifact hashes before reuse. Changing a tolerance, observation, mesh, template,
model or relevant implementation invalidates the appropriate receipt. Cold
execution and verified warm reuse have separate timing records.

## Pinned model and data provenance

Depth package: runtime/models/depth-anything-v2-small. The ONNX conversion is
onnx-community/depth-anything-v2-small-ONNX at revision
c3b67641fd837b2368757101311e5d21e511441e. The upstream model is
https://github.com/DepthAnything/Depth-Anything-V2 . Small weights and upstream
code use Apache-2.0. model.onnx SHA-256 is
345f249eda90f33e0548890f2fe1e89662c1dbb5a8b7c10a50492558f65e85a3.
The external ONNX tensor file SHA-256 is
c4fba31e921953367d8c5348b92296b2bf41f9cef9745ffaca01e2b1653e6d08.

Portrait package: runtime/models/portrait. Every file is hash-verified before
inference. MediaPipe is pinned to 0.10.32; actual inference is verified with this
version and the packaged Linux graphics-library closure.

- Face Landmarker float16 version 1:
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task .
  SHA-256 64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff.
- Selfie Multiclass float32 version 1:
  https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/1/selfie_multiclass_256x256.tflite .
  SHA-256 c6748b1253a99067ef71f7e26ca71096cd449baefa8f101900ea23016507e0e0.
  Official model card:
  https://storage.googleapis.com/mediapipe-assets/Model%20Card%20Multiclass%20Segmentation.pdf .
- CC0 MakeHuman base mesh is pinned to repository revision
  3c701a8e52f09e69922e8b598d23be2d7dfc49e3, path makehuman/data/3dobjs/base.obj.
- HumanForge correspondence source is pinned to revision
  9275f72ec4a6dec010d8c862773733ad4f6eff96, path src/human/faceMap.ts.
  face_map.json is a deterministic extraction of its typed-array literals;
  derivation and hashes are in the manifest. Template and correspondence licenses
  accompany the actual bytes.

Official detector documentation:
https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker .
Official segmentation documentation:
https://developers.google.com/edge/mediapipe/solutions/vision/image_segmenter .

## Verification artifacts

tests/test_reference_v050.py exercises metric projection/unprojection, camera
fitting, parallax rejection, simultaneous shape constraints, held-out exclusion,
protected vertices, current-geometry invalidation, actual overlays, worst-view
criteria, criterion-cache invalidation, real RGB stereo, depth discontinuities,
multiple object families, camera recovery from unprepared RGB files, an actual
ONNX inference and a second real portrait photograph. The portrait fixture is
the public-domain NASA image distributed by scikit-image; attribution is next
to the fixture. It also verifies supplied-camera authority and pixel-centre
resizing, supplied-mask retention, invalid principal-point/near-plane rejection,
exact protected vertices and anatomical outer-boundary fitting.

tests/test_media_projection_v050.py exercises real FFmpeg alpha-video encoding
and reopening with variable frame holds, rational source timestamps and decoded
RGBA hashes. It rejects fractional, nonpositive and boolean duration ticks. The
video-reconstruction regression executes the actual frame decoder through both
frame-selection spellings and checks original PTS, rational times and pixels;
only the downstream image reconstruction is substituted in that routing test.

tests/test_reconstruction_appearance_v050.py includes an actual folded mesh
whose partly hidden face shares a projected footprint with its occluder. It
checks the baked surface colors, held-out texture exclusion, protected facial
neighborhoods, crop-edge constraint exclusion, surface-normal displacement,
outward bounds, hidden anatomical interiors and visibility through an occluder.

evidence/reference_v050/portrait_depth contains actual learned depth from the
previous portrait input and cold/warm timings. portrait_general contains the
three-training-view reconstruction with elevated view held out. Its independent
silhouette failure remains a failure in its receipt. portrait_all_views contains
the separate delivery reconstruction using every supplied image; it is labelled
training-view evidence. Both preserve invocation arguments, source projects,
residuals, native views and export receipts. These distinguish implemented
execution from the stronger and separate claim that every possible photograph
has been reconstructed accurately.

The continuation receipts are in portrait_verified_all_outline and
portrait_verified_holdout_outline. Both contain cold/warm invocation results,
native CPU Mitsuba renders for all four cameras and GLB exports through the
public service route. At a 640-pixel working width, the four-training-view
reconstruction passes the declared 0.85 silhouette IoU and 5-pixel worst-view
landmark RMS gates: minimum IoU 0.8680502718 and worst RMS 2.7266475846 pixels.
Measured cold and warm execution times are 89.8435 and 0.2395 seconds on this
host, with other verification processes running concurrently. These are
training-view measurements.

With front, profile and back used for fitting and elevated excluded from both
shape and texture, the separate held-out run remains FAIL: minimum IoU
0.7880179694 against the unchanged 0.85 threshold, with worst landmark RMS
3.1631330848 pixels. Cold and warm times are 72.5780 and 0.2163 seconds. The
largest remaining held-out silhouette discrepancy is in the shoulder and
garment envelope. Native visual inspection also shows localized forehead and
neck/garment artifacts. Neither the training-view PASS nor a successful GLB
export certifies perceptual likeness or accurate hidden surfaces. Earlier
failing receipts are preserved.

The later `portrait_verified_all_graft_v4` run passes only its declared numeric
gates: minimum training silhouette IoU 0.8627028999 and aggregate landmark RMS
2.1087933062 pixels. Cold execution was 232.6885 seconds and cache reuse was
0.3051 seconds. Its `visual_review.json` is **FAIL**: native front, profile, back
and elevated inspection found a shelf under the chin, neck/collar texture
discontinuities, an expanded top cap and irregular eye rims. Its successful GLB
export does not override that visual failure.

`lee_unseen_input_corrected_20261121` fixes three training views and two separate
evaluation views of the licensed Lee Perry-Smith scan before reconstruction.
The scan mesh was used to produce input photographs and was never supplied to
the portrait provider. The first completed reconstruction,
`lee_independent_graft_v6`, is **FAIL**. Training front/profile/back IoUs are
0.7811750531, 0.2607744626 and 0.7586036481. The two evaluation-view IoUs are
0.7664963520 and 0.6086450863, against the unchanged 0.85 criterion. Cold and
warm execution were 141.7020 and 0.2661 seconds. These evaluation views have now
been examined as measurements and must be described as regression evidence in
later iterations, not as previously unused validation. Further fixes must use
training observations and geometric conditions. Portrait release acceptance
remains unresolved until both measured and visual checks pass.

evidence/render_execution_v050/r2_resume_v050_verified retains the native R2
checkpoint qualification. A six-frame render stopped after three frames and
resumed with raw EXR, reconstructed EXR and PNG arrays equal to uninterrupted
execution; PNG files were also byte-identical. The authored-source comparison
excludes the v0.5 derived geometry-result arrays and separately verifies those
arrays are empty for its fixed primitive fixture. Numeric and temporal gates
remain unchanged.

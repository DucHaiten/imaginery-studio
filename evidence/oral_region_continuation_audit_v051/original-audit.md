# Character continuation after oral binding

Scope: read-only source audit during oral native attempt D. This report changes no application, test, qualification tool or work index and claims no new rendered result. Completing and publishing progress.6 remains the current priority.

## Selected obligation

Implement one reusable ocular-region binding on the retained anatomical head: source-owned upper/lower eyelids, visible iris/pupil orientation and editable blink controls composed with the existing oral speech and body motion. This advances the existing human photoreal outcomes within the six-outcome set. It uses the same head as engineering evidence and adds no representative population.

This follows G05 and P3 in [master_plan_contract.json](sandbox:/workspace/scratch/4e40bba42bb2/imaginery-studio/docs/development/master_plan_contract.json), WP06 in [workpackages.json](sandbox:/workspace/scratch/4e40bba42bb2/imaginery-studio/docs/development/accepted_plan/workpackages.json), and AC15 in [acceptance.json](sandbox:/workspace/scratch/4e40bba42bb2/imaginery-studio/docs/development/accepted_plan/acceptance.json). AC15 already calls for looking, blinking and speaking on one clock, with actual lid/globe contact checks. The current [execution index](sandbox:/workspace/scratch/4e40bba42bb2/imaginery-studio/docs/development/execution_index.json) leaves complete character structure and expression open after the oral frontier.

## Existing implementation and source

The exact D [authored source](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_d/authored-source.json), SHA256 fb2857c88a5b228b041ab47c55c9d3a4921a89516fc8fdc15ad2e172baf69dd6, has 10,256 rest vertices, two body joints and one oral jaw joint. Its eye-0 and eye-1 parts each have 325 vertices and the uniform eye-neutral material. It has no dedicated ocular joints or retained eyelid control binding.

- [reconstruction_portrait.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/reconstruction_portrait.py) already discovers source socket/rim ownership and contains _open_fitted_eyes, which creates true apertures and retains fitted inner-lid walls. That topology-changing operation was not applied to this specimen.
- [portrait_detail.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/portrait_detail.py), build_eye_components, already creates continuous sclera, iris and pupil surfaces. Without observations its gaze, hidden colour and optical parameters are declared priors. This existing geometry can make eye orientation visible; the uniform current spheres cannot demonstrate gaze visually.
- The pinned [base mesh](sandbox:/workspace/scratch/fd1dccedd6db/oral_asset_sources/reference/makehuman_base.obj) retains each socket as 734 triangles, 388 original vertices and a 40-vertex outer rim. All these vertices occur in the retained head [correspondence](sandbox:/workspace/scratch/fd1dccedd6db/oral_asset_sources/reference/source-mapping.npz).
- [default.mhskel](sandbox:/workspace/scratch/fd1dccedd6db/oral_asset_sources/reference/default.mhskel) supplies eye.L/R and orbicularis03.L/R, orbicularis04.L/R. Their eye-centre pivots and upper/lower lid directions come from source joint markers. [default_weights.mhw](sandbox:/workspace/scratch/fd1dccedd6db/oral_asset_sources/reference/default_weights.mhw) provides nonzero normalized upper/lower lid support on 173/206 crop vertices per side. Joint markers and helper-eye groups supply correspondence, not finished visible geometry.

## Concrete integration prerequisite

[face_performance.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/face_performance.py) can infer general landmark motion from video, but has no explicit eye/lid binding operation. Its generated controls remain oral visemes. In [oral_region.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/oral_region.py), control_binding returns None when any target name is outside VISEMES; [face_body_composition.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/face_body_composition.py) consequently omits oral_control for that mixed basis. A blink channel therefore needs explicit region-to-channel ownership in the existing composed clip, retaining the oral coefficients and clock. This is an unimplemented composition boundary, not a failed claim of progress.6.

The binding should preserve the source outside the declared ocular region and retain the original skin before any local rebind. Source eye/lid frames and weights are available now. Actual aperture, full closure and triangle-level globe clearance still need measurement. If the existing aperture constructor proves necessary, its changed faces and new vertices require explicit local ancestry plus skin, surface-domain, oral-binding and target-normal rebind. Copying the static constructor into the current actor would not satisfy those ownership requirements.

## Required observable proof

Use the same head and retained speech/body motion. Show actual frontal and oblique open, half-closed, closed and reopened lids with visible pupil orientation. Compare source rim/globe geometry throughout the motion, not only four landmarks or endpoint poses. Retain native intermediate PLY packets, continuous decoded GLB and fresh portable reopening. Reuse [consume_face_normal_v051.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/tools/consume_face_normal_v051.py) and [consume_oral_region_v051.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/tools/consume_oral_region_v051.py) for the existing normal, skin, oral rigidity and clock obligations. Add an independent interior-time eye/lid mutation case and verify that adding blink channels leaves the retained jaw signal unchanged. Root's actual image review determines the bounded visible result.

## Suggested work-index wording

“Bind source-owned eyelids and ocular orientation on the retained native head, reusing existing socket correspondence and ocular detail. Compose editable blink and look controls with retained speech/jaw and body motion through explicit regional channel ownership. Preserve oral geometry, cheek paint, unrelated skin rows and canonical normal ownership. Qualify actual closure, reopening and pupil-visible orientation in native closeups, continuous exported consumption and portable reopening. Keep any required local topology change explicit and source-traceable.”

## Runtime observation kept separate

Root observed 76 of 175 native frames after 681.6 seconds at 384 by 384 pixels, 8 spp and 96 fps while D was active. [video.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/video.py) prepares and retains each compiled frame; [renderer.py](sandbox:/workspace/scratch/fd1dccedd6db/oral_region_work/app/imaginery/renderer.py) currently reuses a scene for camera-only changes and invalidates it for changed geometry/file fingerprints. Those are concrete profiling boundaries, but this audit does not establish their shares of the observed runtime. No profiling or new native work was launched.

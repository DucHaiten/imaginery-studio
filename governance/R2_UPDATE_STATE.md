# Imaginery Studio 0.3.0: temporal reconstruction

## User outcome

Upgrade the existing usable studio to address the delivered clips' noise and temporal flicker, then rerender the pelican bicycle (3 seconds, 1920 by 1080, 24 fps) and coast (15 seconds, 960 by 540, 30 fps). Publish the updated application and replacement playback assets to the same authorized GitHub repository. Preserve Windows/Linux and native GPU selection. Execute production renders in the assistant's CPU VM.

The original clips, source scenes and evidence remain baselines. Success requires visible stability and retained fine geometry/material detail in moving output, not only successful decoding. Native dimensions and durations are not reduced. Samples are selected from inspected moving comparisons, with exact budgets recorded. No interpolated frames or display-space blur are substituted for source rendering.

## Source and implementation scope

- v1.5 `QUY_TRINH(1).html`: R2DENOISE and R2TAA numerical steps and B06-S15. The frozen document marks these future implementation; implementation results are recorded here separately.
- Existing exporter: independent native scene snapshots, shutter integration, per-frame OIDN; no previous-image history.
- Reference: Schied et al., SVGF (HPG 2017); Crucible pinned source temporal reconstruction, depth/normal rejection and edge-aware filtering. These inform a new backend-independent CPU reconstruction stage with actual scene guides.
- R2UPSCALE is not used for these full-resolution deliveries. Do not describe completion of the entire Imaginery engine or all original R2 qualification domains.

## Work index

1. R2-01: source/fixture audit and implementation interface. Input: retained source, v1.5 contracts, exact baseline metadata. Output: native guides and reconstruction contract. Check: same camera/time/source and stable geometry identity.
2. R2-02: geometric guides and rigid/affine motion correspondence. Owner: video_playback_fix. Files: motion_guides.py, renderer helper only, focused tests. Check: native static/moving/occlusion fixtures and camera-coordinate agreement.
3. R2-03: temporal history, moments/variance, rejection/clamping and edge-aware filtering. Owner: gpu_backends. Files: temporal.py and focused tests. Check: noise reduction, disocclusion, moved geometry, invalid history and preserved high-frequency signal.
4. R2-04: exporter and UI integration, retained raw/control output, deterministic frame timing, resumable production. Owner: root. Depends on R2-02/03. Check: actual small source video through public export route and film source fidelity.
5. R2-05: moving production excerpts and comparison. Owner: root. Check: feather/spokes/road, coast reflection/rocks, stability versus original PNG/video, temporal rejection metrics and fixed exposure. Repair concrete causes before full export.
6. R2-06: complete native production of both clips. Depends on R2-05. Check: every frame count/time, decode and moving visual review; no leftover incomplete render replaces baseline.
7. R2-07: v0.3.0 application update, source and evidence. Owner: github_source_preparation. Check: preservation of projects/runtime, targeted Windows native smoke, Linux relocated update.
8. R2-08: publish application and genuine playable GitHub videos. Owner: root. Depends on complete checks. Check: repository content, release assets and actual video playback references.

## Current state

R2-01 through R2-04 implemented and checked on Linux: 18 numerical tests, 10 native guide tests, and actual native video cancellation/resume with identical output pixels. Windows standalone native video and real entrypoints pass. The combined-process exit fault was localized to an unmapped LLVM FLS callback and fixed by exact module lifetime ownership; the original five-process gate subsequently passed. Full-source integration and final-film delivery remain pending. No final release has been made.

Real-film R2-05 found two separate defects and repaired their causes:

- Standalone partially blended a-trous output retained glossy and defocused fireflies. Same-radiance comparisons selected R2 geometric temporal accumulation followed by one OIDN spatial resolve. The spatially filtered result never feeds temporal history. Optional a-trous code remains available, with a tested C++ accelerator, but is disabled in the default video profile.
- Mitsuba beauty sh_normal uses the native BSDF shading frame, which differs from raw SurfaceInteraction.sh_frame for production bump/normal wrappers. Guides now query the exact native AOV-only integrator, with no stochastic light transport. Pelican retained geometry IDs and world positions are unchanged. On the actual body, median normal agreement improved from 0.194 to 0.994. Cross-backend shading-normal mismatch comparison is used only when the actual beauty renderer is Mitsuba; all geometric and other guards remain active for LuxCore.

A moving coast excerpt using equal 32-spp native frames reduced motion-compensated displayed RGB residual from 1.352 to 0.670 on 158006 matched low-reflectivity pixels. This measurement includes true shading changes and is a bounded comparison, not an assertion of zero ghosting or all-film quality.

R2-06 started from an exact 39-file production source snapshot at github-publish/r2-release/production-source. Pelican: native 1920 by 1080, 24 fps, 72 frames, 64 total spp, 4 actual shutter strata, original source revision 5. Coast target remains native 960 by 540, 30 fps, 450 frames, source revision 7, with 32 spp. Production pauses after 8 encoded-frame images for moving quality review before continuing. Final decoding, all-frame checks and publication are still pending.


## Production refinement: directional emitter JIT

The first eight native 1080p pelican frames were reviewed and retained. A conservative motion-compensated pair comparison measured 17.77% lower display residual versus same-sample OIDN overall, 20.64% on the road, 12.45% on the bird, and no improvement on the wheel. This does not establish complete flicker removal. Portable inputs and exact-runtime reproduction are retained separately.

A two-pose IR diagnosis found one changed scalar: the native directional emitter bounding-sphere center Z. It invalidated both large transport kernels for every moving pose. The application now keeps the exact native sphere values as opaque runtime inputs through `opaque_directional.py`. Both actual pelican poses matched native linear RGB byte-for-byte, with 29 emitter API parity checks each. The second pose reused both kernels with zero compilation time. This is a sampling-preserving performance change; it does not lower resolution, samples, bounce depth or exposure strata.

Production was restarted from a new immutable 532-file source snapshot at `github-publish/r2-release/production-source-v2`. All final frames will use this implementation. The earlier checkpoint was preserved without weakening the strict implementation identity check. Final outputs are under `deliverables/r2_v0.3.0/final`. A separate supervisor uses existing checkpoint/cancel/resume boundaries to keep individual native sessions bounded.

Windows cause and fix are retained in [native exit run 12](../evidence/r2/windows-native-exit-run12.json) and [lifetime validation](../evidence/r2/windows-llvm-lifetime-fix-validation.json). Three ordinary cold-cache diagnostic children confirmed Windows calling RtlProcessFlsData into an unmapped LLVM code page after Python finalization. The Windows bootstrap now pins the exact bundled LLVM module through native process exit. Five ordinary combined processes, 32 tests each, then passed and exited 0, as did native video and real CLI/worker/Qt entrypoints. No runtime binary changed and normal cleanup/exit remained active. The frozen film source remains a separate exact snapshot, with its own archive and manifest.

The retained Windows pixel differences were already present before the resume boundary. [Fixture replay](../evidence/r2/native-fixture-equivalence-retained.json) preserves the exact numerical R2 state save/load test while reporting observed native byte equality separately from explicit finite-precision gates. Both retained cases passed 258 contracts; all five deliberately invalid controls were rejected. This did not change the native crash gate or final-film quality criteria. The full-source candidate adds the directional adapter, its four native parity tests, and the final-film metadata verifier before application packaging is finalized.

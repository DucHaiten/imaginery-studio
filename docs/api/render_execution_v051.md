# Render execution and deforming R2, progress.12

The application identity for this milestone is 931e2baa4eaa4675f5521f423e2fc674ba0b3a6c93e710da7b214793bf8a8741. The existing project schema remains version 1. Execution qualification covers the retained Linux x86_64 LLVM CPU runtime.

## Per-operation preparation reuse

Snapshot preparation opens an operation-local read scope. Repeated semantic JSON and actor-rest evaluation within that operation can reuse an already validated result. The scope is discarded when the operation exits, including an exception path.

Dependency byte reads and source structure remain part of validation. Source changes made while a dependency read is in progress invalidate reuse. Consumers that can mutate returned arrays or dictionaries receive independent values. Distinct project roots, changed dependency bytes, symlink escape and changed in-memory source are covered by the retained regression cases. There is no new persistent cache setting for the user to manage.

The retained preparation comparison measured 31.302365914998518 seconds before reuse and 20.192764799001452 seconds afterward. This is one fresh-process pair with concurrent work on the host. Compiler-addressed filenames and implementation fields correctly differ between the two builds; a separate comparison reconstructs and validates those identities rather than replacing them in the original receipt.

A real native consumer rendered both compiled results at 320 by 400 pixels, 32 spp, batch_spp 1, two native threads and source time 0.25 seconds. All 384000 Float32 channels, PNG bytes and raw EXR bytes match. The original comparison that rejected implementation-addressed identities remains in the retained development evidence.

## Optional parallel raw frames

The existing export.video operation accepts settings.frame_workers as an integer from 1 through 4. The default is 1. Values above 1 require explicit backend=mitsuba and device=cpu, reconstruction=off, temporal_samples=1 and shutter=0. Per-frame threads must be a positive integer and must respect an existing IMAGINERY_RENDER_THREADS ceiling.

Each child process owns one native frame and one resource lease. Slot-local project captures and derived caches prevent concurrent preparation of the same output files. The coordinator reserves its own CPU/RAM budget, checks aggregate capacity before launching workers, and records per-worker requests, completion, exit codes and sampled memory. RAM enforcement uses sampled process-tree RSS and termination on an observed overrun; it is not an operating-system hard memory cap.

Completed frames become part of sequence.json only as a contiguous ordered prefix. A later frame finishing first does not advance the committed frame count. Cancellation or a child failure retires owned children and releases their leases. Resume validates the retained prefix and continues from its first missing frame. An owner monitor retires a child if its coordinator identity disappears.

Temporal R2 reconstruction uses ordered history and retains the sequential route. Enabling raw frame workers does not parallelize that history.

The retained actual-character comparison uses four distinct frames at 160 by 200 pixels, 8 spp, one native thread per child and 48 fps. Sequential and two-worker output have identical PNG and EXR bytes, frame times and camera settings. The MP4 hashes also match. Whole-operation times were 145.0867 and 115.9443 seconds on those invocations. These observations belong to the retained execution candidate f9d148032d6d039f83752d8d34caa28e0b3ab84573dcca7233f53c8bb8328653.

## One-thread native EXR

The pinned upstream OpenEXR provider queues work through the native pool. In the retained Mitsuba 3.9.1 and Dr.Jit 1.5.0 runtime, pool_size includes the caller. A pool size of one therefore has no background worker. The original provider's zero-worker condition did not include that case, and actual Bitmap.write subprocesses timed out.

The native exr_threadpool component executes queued tasks on the caller when pool_size is at most one. Larger pools keep the upstream dispatch path. The component does not add worker threads, change the PIZ codec, resample an image or round channel values.

The loader checks the build platform, architecture, Mitsuba and Dr.Jit versions, source files, binary and the exact linked runtime libraries. It repeats validation when an installed provider is reused and rejects a changed build. The application implementation identity includes the native source, build metadata, license, upstream record and binary bytes.

The retained fresh-process codec tests compare one- and two-thread output for 3, 4 and 17 Float32 channels, including negative and above-one values. Readback equals the generated arrays and the PIZ files are byte-identical. The final public R2 consumer additionally completes actual RGB and 12-channel beauty AOV files with one requested and observed thread.

The Linux build recipe is tools/build_native_exr_threadpool.py. Its build receipt identifies the runtime used to compile it. Windows and other native runtime builds have not been executed in this milestone.

## Deforming previous-surface correspondence

R2 can now associate a current native actor hit with the same triangle in the previous posed surface. Native primitive identity and barycentric coordinates carry the point onto the previous geometry. Previous geometric normals are reconstructed from that triangle.

Admission binds source owner, rest geometry, rig, performance data, producer identity and exact ordered topology. It verifies that the measured native vertex and index buffers correspond to the retained geometry. Changed previous bytes, unmatched topology or an unrecognized native shape do not produce a valid motion sample.

Existing depth, normal, identity, disocclusion, opacity and beauty-footprint checks still decide whether that sample can reuse temporal history. OIDN presentation is not fed back as raw radiance history. This route admits the measured CPU native actor geometry; it does not establish a GPU deformation path.

Guide capture applies the same explicit thread request and environment ceiling as beauty rendering. Its metadata records native_threads and thread_configuration, including requested, request_source, environment_limit and request_honored.

On the final application identity, the public export.video consumer rendered three actual 240 by 300 frames at 16 spp. Beauty rendering and motion guides each observed one native thread with no environment ceiling. After the first frame, all 18 deforming character/hair parts were admitted, temporal reuse occurred, footprint checks remained active and native OIDN completed. The source project, its assets and application bytes stayed unchanged. All 16 consumer checks passed.

## Evidence scope

The final native/provenance gate passed 51 cases. An earlier integrated application passed 274 distinct cases after a missing decoder-path harness was provisioned for its one bounded rerun. That earlier application, its original failed invocation and the final application have separate retained identities. The three-frame final public R2 consumer is evidence on the final application itself.

The 88-frame speech clip shown in the repository remains the unchanged progress.11 result. It is not labeled as a new progress.12 R2 render. Actual still inspection of the final three-frame excerpt is recorded separately from numerical and media decoding checks. Human playback, speech perception and complete character quality remain open.

The development transport retains original failed attempts, frozen candidates, producers, tests, native results and consumers. Every selected regular file is verified through archive objects before and after exact transport assembly. Intentional test/runtime symlinks are recorded by path and target without following them. Workflow signing keys and routine transient caches follow the existing public retention policy. This procedure does not claim a second fully materialized restore or relocation of a live session.

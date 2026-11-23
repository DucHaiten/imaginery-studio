# Actor pipeline performance, v0.5.1

Release scope: v0.5.1-progress.9, following progress.8 commit 77c8fcfc4f344e802df4f32b3966392534937b55. The release decision covers the recorded comparison and measurements below; the complete product goal remains governed by execution_index.json.

## Measured result

The measured character frame pipeline averaged 48.822 seconds with the retained implementation and 32.568 seconds with the combined optimization. The saving was 16.254 seconds, or 33.292%, across four fresh processes in original, fast, fast, original order. These are two observations per implementation. [Comparison](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

The mean phase times locate the saving:

- Source capture: 7.445 to 3.286 seconds.
- Snapshot preparation: 27.193 to 18.383 seconds.
- Compiled dependency capture: 7.656 to 4.094 seconds.
- Native renderer phase: 6.464 to 6.748 seconds, an increase of 0.285 seconds.

The measured reduction therefore comes from capture and preparation. The native renderer phase did not become faster. Queue, service and UI overhead are outside the timed scope. [Phase measurements](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

## Implementation changes

The generic facial composition path can pass its completed validation to normal correction through a private, one-use admission within the same synchronous compose call. The admission checks the actor, binding, arrays and project root, fingerprints their current contents, and rechecks the deformation file hash. It cannot be reused across calls. Standalone normal-correction reads still perform full facial and regional validation, and the independent surface consumer retains its own admission. The separate fixture comparison reduced face reads from two to one per compose and from four to two per prepare, with exact rest, posed, body and prepared PLY bytes at seven sampled times. [Admission evidence](../../evidence/actor_pipeline_performance_v051/normal-admission/comparison.json)

Wavefront dependency parsing uses simple tokenization for unambiguous plain ASCII lines. Quoting, escaping, comments, non-ASCII text and unusual whitespace retain the existing shlex fallback and syntax errors. The separate capture validation matched all 131,220 actual OBJ/MTL line token results, including 64 fallback lines, and preserved all 72 retained files and names exactly. [Tokenizer validation](../../evidence/actor_pipeline_performance_v051/wavefront/result.json)

## Preserved outputs and measurement scope

All four character trials used the same source identity, correction binding and payload, pose at 0.516180 seconds, oblique camera, 480 by 480 resolution, 24 spp, two CPU threads, seed 183 and disabled denoising. All 17 prepared PLY files and decoded arrays were exact. All shader properties across 11 materials were exact after relocated paths and derived names were normalized through verified source/domain identities; all 11 texture references retained exact bytes. PNG and raw EXR were byte-identical. Provenance paths and implementation/cache identities can differ between trials. [Verification](../../evidence/actor_pipeline_performance_v051/actual/verification.json), [comparison](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

The original application identity is faf14ff214216f6256beb40745c539924d7127c2a6e028644bc7297116617483. The combined fast identity is 5c882d14cbc204ea1fe8e6954cec03fe38e72d821be9259e70c5de59b000744a. Both remained stable during their trials. [Implementation identities](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

This is a bounded frame measurement on one host. OS caches were not flushed. The frozen numeric survey remained active, and a brief read-only retention size estimate overlapped the beginning. Post-measurement inventory path errors were repaired by reading existing outputs; no timed application phase was repeated. These observations do not establish whole-video throughput or final visual quality. [Recorded conditions](../../evidence/actor_pipeline_performance_v051/actual/comparison.json), [observer recovery](../../evidence/actor_pipeline_performance_v051/actual/observer-failures.json)

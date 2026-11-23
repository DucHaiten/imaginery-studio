# Public speech route audit and retained-source fix

The speech overwrite defect is fixed in the isolated oral-region worktree. The final source captured by this audit has application hash e0c8a1452fed4a6794f352c32ee6fe5db5bfc8d85f8c9689df8cac19f37f8589. Both delayed oral onset guards are present in that source. This bundle preserves the earlier source identities and focused test result without relabeling them as tests of the final combined application.

## Source and verification basis

- [source-provenance.json](source-provenance.json) records eight exact final source files, the original source capture, and independent decoding/hash checks of the two WAVs from the parent-owned actual retention attempt B. The application hash was equal before and after the read-only collection.
- [source_before/manifest.json](source_before/manifest.json) retains the original per-file hashes. This is a partial source capture, not a complete application snapshot. [source_final_e0c8a145](source_final_e0c8a145) contains the final audited route, media, face, oral, actor, video and provenance implementations.
- [fix-summary.json](fix-summary.json) and [speech-retention-tests.xml](speech-retention-tests.xml) retain the original 10 passing focused cases. That run's combined application hash was 324b3c84bf3b66c7d77194da1e6c0cb55d553d077d01e4683d95fc0e53fd9758. No owned source/test bytes changed after that run.
- [collect_readonly_audit.py](collect_readonly_audit.py) only reads application, runtime and qualification inputs and writes this audit directory. It performs no synthesis, rendering, project mutation or publication.

## Exact speech, alignment and face clocks

The original runtime smoke independently decodes to mono PCM16 at 22,050 Hz with 22,528 samples, lasting 1.0216780045351475 seconds. Its WAV SHA256 is 3ae8de72f8b01f93d9f07ebb267e014b443e50d65e8cc9e2fcaedec33f87142d. The 34 Piper phoneme intervals partition samples 0 through 22,528 without gaps or overlaps. The derived alignment preserves those intervals and names that same WAV hash. Its rate and sample count match the decoded WAV.

The original smoke exercised public media.speech and media.align on application 0d4db13, with the newly installed runtime voice. It did not exercise media.speech_to_face, an oral actor, a GLB consumer or native video. Its result must remain separate from the later oral qualification.

In producer_wiring.speech_to_face, synthesis supplies the exact WAV and raw alignment to media.align. Caller alignment overrides are limited to hop_samples and threshold_db. The face request cannot replace audio, path, audio_id or alignment. Both generated media receipts are registered before face.from_audio builds the performance, and the source transaction commits only after native target evaluation passes.

face.from_audio verifies the alignment's audio hash against the actual file, decodes its sample clock, checks interval bounds and constructs triangle envelopes with zero values at interval edges and weight 1 at each center. The retained face times are local audio seconds. Facial start_seconds shifts native composition relative to the project clock; the response's clock object remains the local WAV rate, count and duration. The route does not schedule audio playback or insert an audio offset into a rendered video.

The original smoke has one open interval: samples 19,712 through 20,224, or 0.893968253968254 through 0.9171882086167801 seconds. Its true peak is 0.905578231292517 seconds and its extent is 23.219955 ms. A uniform 12 or 24 fps sequence starting at zero samples at most weight 0.044921875. At 30 or 60 fps it samples at most 0.51953125. A retained image at the actual peak is therefore distinct evidence from the video. These calculated values describe the original smoke only; the final length_scale 1.65 specimen must use its own measured intervals. Full input hashes and calculations are in [clock-measurements.json](clock-measurements.json).

video.render_sequence samples at start + index / fps and encodes round(duration * fps) frames. Its FFmpeg command contains only PNG inputs, so the original native output is silent. For the original smoke at 60 fps, requesting the exact WAV duration produces 61 frames, ending 5.011338 ms before the WAV. The material consumer reports that its final harness instead rounds the actual extent upward to whole frames, retains the original WAV and native video, and uses an explicit offset/padding mux without shortest-duration truncation. The final mux receipt, not this calculation, owns the actual encoded stream/audio measurements.

## Delayed onset finding and resolution

An arbitrary discontinuity at a Float64 start time cannot be represented exactly by adjacent Float32 glTF keys. At requested start 0.6 seconds, the neighboring exported times are 0.5999999642372131 and 0.6000000238418579 seconds, separated by 59.604645 ns. A held root translation of 0 mm followed immediately by a first body translation of 10 mm evaluates natively to 10 mm at 0.6 seconds, while glTF linear interpolation yields approximately 6 mm. This gap exists even when every initial facial weight is zero.

The read source chain was face_body_composition._read, compose_actor_rest, actors.prepare_actor_geometry, actors.export_binding and export_actor_face_binding. The selected body started at local time zero but could independently have a first pose or root translation different from the held actor. The numerical proof and preserved source basis are in [delayed-body-clock-audit.json](delayed-body-clock-audit.json). This was a source/control-flow audit and arithmetic proof, not a new executed GLB consumer test.

The final captured oral_region.validate_control now rejects delayed oral controls unless initial facial weights are exactly zero. When a body motion is selected, it also compares the first evaluated body world matrices against the actor's held matrices, including root translation, and rejects any difference. This closes the identified discontinuous oral inputs while preserving existing non-oral behavior. The inspector/material consumer owns the actual accepted/rejected delayed-start tests and native/GLB comparison.

## Immutable speech outputs and exact voice cache

Previously, equal text/model/parameters selected the same output path even though Piper's default stochastic synthesis could produce different PCM. A repeat could replace an earlier WAV and raw alignment while old source asset records continued to identify the previous bytes.

The fixed media_tools.py names actual encoded WAV bytes and each raw/derived alignment manifest by their full SHA256. It writes a unique temporary file, flushes it and publishes complete bytes through an exclusive hard link. An existing matching file is reused. Existing unequal or symlinked content at that address raises an error without replacement. Concurrent staging never exposes a partially written destination.

The Piper cache now binds the resolved ONNX path, exact ONNX SHA256 and exact model.onnx.json SHA256. Model/config hashes are checked again after load and synthesis. The response preserves ordinary fields and adds model_config_sha256, synthesis_parameters, request_identity and alignment_sha256. These hashes provide voice provenance without adding the whole runtime directory to project dependencies. The generated WAV and manifests remain ordinary retained source assets.

The 10 focused cases cover varying actual PCM for equal mocked requests, byte-identical reuse, different phoneme manifests, config changes and cache reuse, config replacement during load/synthesis, concurrent equal/different publication, refusal to overwrite corrupted immutable content, and preservation of old StudioService source media/asset records. They use mocked Piper synthesis with real WAV encoding/decoding.

The parent-owned actual public retention attempt B separately passed all 10 checks on final app e0c8a145. Two equal requests generated distinct real WAVs: 24,064 samples with SHA256 26c03bf670587d280c4ebcb6120c613dae87f70235821e3601160cc3f2191491 and 23,296 samples with SHA256 fc936f1b0697eb13e855578b003d5565caeda063096da29e15f7c64c33d3fd35, both at 22,050 Hz. The earlier WAV/manifest and registered source assets survived the second request and reopen. This audit independently redecoded both retained WAVs and verified their raw-manifest hashes; it did not rerun synthesis. The complete parent receipt remains at ../oral_speech_retention_native/attempt_b/summary.json and is identified in source-provenance.json.

## Optional voice installation provenance

The exact published progress.5 installer and old voice metadata are preserved here:

- [published_fetch_models_v050.py](published_fetch_models_v050.py)
- [published_piper_provenance_progress5.json](published_piper_provenance_progress5.json)
- [published_piper_config_progress5.json](published_piper_config_progress5.json)
- [published_piper_MODEL_CARD_progress5](published_piper_MODEL_CARD_progress5)

Each file was checked against its Git blob in published commit 45a3715f611e18f5e3f38258d567943bb9ac81a3, not reconstructed from the local recovered checkout. The old provenance pins revision e9c8a39444359388adaa94255becb37a5a2b8e51, ONNX SHA256 0567643f67b8329a46b3f0b549befc58e1e7e21ef558677768068d23a41d8471 and config SHA256 19240ab1eb13e5eb9c7dd00f9d1de5db08ff88d591c5008cbd24f1a25f51e13a.

The actual runtime smoke and retention qualification use pinned v1.0.0 revision 375a0fe641dea077c2a47b4e9a056d6da521eed3, ONNX SHA256 ec7c89e2c85f4d1edc24b6120c18aaf1bda614f06b511567eb9c7c0de15e2dab and config SHA256 fafb9da1354ed4b77c31af228ed41fb41cd825c14cffa105454b25e6ae751ee0. This audit independently hashes the installed ONNX, config, MODEL_CARD and README against that receipt.

The original installer already supports exact byte counts, SHA256 and pinned URLs. It discovers manifest.json and provenance.json; the runtime's uppercase VOICE_PROVENANCE.json alone is not an installer registration. The required change is a canonical current provenance.json describing the actual installed model/config, with the prior published metadata retained as history. Parent owns that staged registration. No old execution or qualification is relabeled, and this audit changes no runtime/model bytes. [model-registration-audit.json](model-registration-audit.json) retains exact source identities and the additive package-provisioning receipt.

## Bundle boundary

This audit owns the speech source-retention fix and read-only timing/provenance findings. It does not claim perceptual speech quality, natural lip-sync acceptance, final oral native qualification, final product completion or a progress.6 publication. The exact owned media source hash remains c7c427fa996e7fbaa687b39143f23ec7fcef166bddbf7df61ccbd72c3b589009; the focused test file hash remains 76ad804824d792e49205d5b0b7526dddec0dd717466fb8ca09ccb86a853968dc.

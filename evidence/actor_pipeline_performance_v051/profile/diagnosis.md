# One-frame normal-correction CPU profile

The actual snapshot at 0.6 seconds completed. The source project JSON and application implementation remained byte-identical. No source project, application code or frozen attempt was edited. Native rendering was not repeated because the requested uncertainty concerns preparation and capture.

Application SHA256: faf14ff214216f6256beb40745c539924d7127c2a6e028644bc7297116617483.

Source JSON SHA256: 71552118ba4898451caa0a3dc7025f918c9f0fdce1dd334cdf1013e5d97d2893.

## Measured phase times

These wall times include cProfile overhead. They establish attribution and call counts, not an uninstrumented frame-rate benchmark. Nested cumulative times below must not be added together.

- Initial fresh source capture: 13.353 s, 49,045,428 calls. This is setup, separate from the recurring video frame.
- prepare_snapshot: 27.089 s, 51,804,774 calls.
- Compiled capture through video._retain_compiled: 15.033 s, 52,717,499 calls.
- Final verify_retained: 0.027 s, 8,012 calls.

## Repeated validation within prepare_snapshot

At app/imaginery/actors.py:726, prepare_actor_geometry evaluates the facial composition to create native geometry. At app/imaginery/actor_surface.py:208, compile_surface independently evaluates the authoritative actor again to compare actual PLY corners, normals and material coordinates. The second evaluation is intentional independent consumer validation and must remain tied to the authoritative source rather than trusting a compiled packet.

Measured call path:

- face_body_composition.compose_actor_rest, line 181: 2 calls, 20.256 s cumulative.
- face_body_composition._read, line 98: 4 calls, 16.804 s cumulative.
- Two _read calls are direct from compose_actor_rest: 8.368 s.
- The other two come through actor_normal_correction.apply, line 368, then read, line 332, then _admit, line 58: 8.436 s in _admit. compose_actor_rest already has the admitted face binding and arrays before invoking the correction.
- validate_ocular_binding, ocular_region.py:362: 9 calls, 10.834 s cumulative.
- validate_oral_binding, oral_region.py:451: 9 calls, 5.231 s cumulative.
- Each family includes one direct actor preparation call, four calls from face _read and four more from validate_control -> control_binding. Control construction repeats a binding validation that the same _read has just completed.
- target_normal_basis, face_body_composition.py:56: 4 calls, 2.120 s cumulative.
- oral_region._json_content_identity, line 66: 135 calls, 11.814 s cumulative. Its recursive normalize at line 82 receives 10,261,791 calls and costs 9.033 s cumulative. Its cache is scoped to one root identity traversal; _checked_reference starts new traversals repeatedly.

The snapshot phase alone executes 2,384 Path.read_bytes calls returning 808,752,450 bytes. The measured time inside read_bytes is 0.136 s. This excludes streaming file_digest and NumPy ZIP reads. The dominant cost is repeated parsing, recursive normalization and Python validation, rather than observed storage throughput. For example teeth.png is read 117 times, the ocular previous-actor JSON 27 times, and makehuman_base.obj 45 times.

## Compiled capture re-parses original OBJ geometry every frame

app/imaginery/video.py:13 _retain_compiled calls provenance.freeze_source at line 471 on the complete compiled snapshot. Its dependency closure still includes original source OBJ documents.

provenance._wavefront_dependency_tokens at line 97 is called 262,440 times in this one capture, consuming 6.828 s cumulative. It calls shlex.split before checking whether the first token describes an actual dependency. Consequently v, vt, vn and f geometry lines are fully tokenized while discovering dependencies and again while rewriting retained OBJ text. DependencyClosure.__init__ costs 5.276 s; RelocationPlan.materialize costs 5.313 s; those overlap the tokenizer costs.

The same 262,440 tokenizations cost 6.672 s in the initial source capture. Thus merely eliminating duplicate facial reads would leave a separate repeated capture bottleneck.

## Minimal safe repair proposal

1. Split normal-correction admission into policy checks and face-input loading. Keep standalone correction.read fully validating. Add a private correction path callable from compose_actor_rest that consumes the exact binding and arrays returned by its immediately preceding _read, while still performing correction binding identity, source_input_identity, owned-part, payload-byte, dimension and numeric checks. Do not add a public skip-validation boolean or cache across requests. This removes the measured duplicate _admit face reads while preserving independent actor and surface evaluations.

2. Give control construction a private path accepting the binding already validated within the same face _read. Public control readers continue performing full validation. This removes repeated regional admission inside the same call, while retaining all controller comparisons, basis/clock checks and joint-ownership limits.

3. Add a conservative fast path to _wavefront_dependency_tokens for ordinary unquoted and unescaped known geometry directives that cannot contain a dependency. Preserve shlex for actual mtllib, map_* and other texture/dependency directives, and for quoted/escaped or otherwise ambiguous lines. Keep malformed-input behavior and all raw file hashes, closure checks, relocation checks and before/after source verification. This changes dependency scanning cost without changing retained bytes.

The first and third items are independently implementable bounded changes. No speedup factor is claimed until they are applied under a new implementation basis and measured without cProfile. The existing independent surface consumer should not be bypassed to make the timings smaller.

## Retained diagnostic files

- profile-summary.json: phase timings, source/application identity and read totals.
- prepare_snapshot-functions.json: all function counters, cumulative/self time and caller attribution.
- source_capture-functions.json and compiled_capture-functions.json: capture attribution.
- path-read-bytes.json: per-path read call count, returned bytes and read wall time.
- Four .pstats files: original cProfile measurements.
- compiled-snapshot.json and compiled-closure.json: actual prepared frame and verified dependency capture.
- profile_frame.py: exact diagnostic producer.

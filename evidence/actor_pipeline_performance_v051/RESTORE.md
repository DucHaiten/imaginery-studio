# Restore the retained performance evidence

The archive SHA256 is cb96347d3e16d443dde76e233d324a9863e8be83cb62e4769ac88f535051748f. The public transport reconstructs the original manifest and 63 unchanged archive parts; the original retention helper then restores 1,202 evidence paths, including all four raw EXR paths.

1. Use the existing tools/transport_retained_evidence.py assemble command with retained-transport/transport-manifest.json, a fresh destination, the expected archive SHA256 above, and a separate proof path.
2. Use tools/retain_native_diagnosis_evidence.py restore with the reconstructed retained-data-manifest.json and a second fresh destination.
3. Inspect retention/roundtrip-full.json, retention/transport-assembly-proof.json and retention/staging-selection.json for exact file identities, source paths and omitted signing-key/lock records.

The full Wavefront capture-identity reports in wavefront/ are single-member ZIP wrappers. Their decoded member names, sizes and hashes are recorded in lossless-report-wrappers.json; the same original JSON bytes are also present in the full raw archive.

Do not also fetch or publish a second raw archive part set when the transport is present. Restoration preserves historical evidence bytes and paths; it does not rewrite absolute historical references or restore omitted local workflow signing authority. The original progress.8 portable parent is retained separately, while every source capture made during these performance trials is included here.

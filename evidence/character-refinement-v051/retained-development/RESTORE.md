# Retained character refinement development

This transport preserves the stopped `render_reliability`, `lid_appearance`, `hair` and `speech` development trees. It includes failed attempts, raw native outputs, source captures, implementation copies and test receipts. Each report retains its original scope and result. Integration, eye optics, the combined implementation and integrated regression belong to the later final package.

The archive contains 4,743 retained files, including 41 raw EXRs, in 1,568 unique content objects. Its exact size is 301,876,409 bytes and its SHA256 is `f817b13702c2d223cd2fe34c327924cbef332eb709b74abb5b80ae6a3bedec2f`. The transport contains 34 ZIP containers plus `transport-manifest.json`.

## Restore

Use the repository's unchanged `tools/transport_retained_evidence.py` to assemble `transport-manifest.json` into a fresh directory, supplying the archive SHA256 above through `--expected-archive-sha256`. The command form is `python tools/transport_retained_evidence.py assemble <transport-manifest.json> <fresh-assembly-directory> --expected-archive-sha256 <archive-sha256> --proof <new-proof.json>`.

Then restore the assembled `retained-data-manifest.json` with `python tools/retain_native_diagnosis_evidence.py restore --manifest <fresh-assembly-directory>/retained-data-manifest.json --destination <restore-directory>`. The restorer checks every archive object and restored file against its declared size and SHA256. It refuses to replace different existing bytes.

The original four directory names appear at the restored root. Helper code, the initial staging failure and projection records are retained under `retention-support`. Historical absolute path strings are preserved as evidence; archive restoration is separate from relocating a live project session.

## Exact selection and verification

`proofs/source-to-staging.json` maps all 4,820 original regular files to their exact staged bytes. Thirty-five pytest `*current` directory symlinks are represented by their original link text, verified in-root numbered target and complete target file inventory. Every regular target file remains at its numbered path. Other symlinks were not followed or silently excluded. The first stager refusal remains in the archive.

The unchanged public retention policy excludes 18 local workflow HMAC signing keys and 76 transient locks, recording their paths and available byte identities in `proofs/roundtrip.json`. Signing material is absent from the archive. Original source trees remain unchanged.

`proofs/roundtrip.json` records the initial complete restoration and every retained file comparison. `proofs/transport-assembly.json` records exact reconstruction of the original archive manifest and all ordered archive parts. `proofs/restored-files.json` records the subsequent full assembled-archive verification against the already exact restored tree, with no second copy of identical files, and the final unchanged inventories of all four original roots. `proofs/workflow.json` and the retained step logs identify the actual commands and results.

The two `hair/parent-consumer` runs are included. Identical copies under the later `integration_consumer` scope are aliases of the same executions and are not additional test runs.

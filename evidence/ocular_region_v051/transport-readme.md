# Exact retained-evidence transport

The containers in retained-transport use deterministic ZIP_STORED packaging to carry the existing original manifest and all 1088 original archive parts. No original archive bytes or evidence are rewritten. transport-proof.json records the actual complete assembly and its focused integrity checks.

Run tools/transport_retained_evidence.py assemble with retained-transport/transport-manifest.json and a fresh output directory. The tool verifies every container, exact safe regular membership, every original part identity, the original manifest and the ordered full archive SHA256. Use --expected-archive-sha256 70e621728e567397d67cb4ae5827075a852b6f0a97c79d1e83f801946ab5bcf7 to pin this published archive.

Then pass the assembled retained-data-manifest.json to tools/retain_native_diagnosis_evidence.py verify or restore according to its existing CLI. That existing core remains the full raw-evidence restore authority. The previous full raw roundtrip already restored every retained byte. This transport verification reassembles exactly the same archive input; it does not repeat a 7.6 GB raw restore or assign new product acceptance.

Each container carries at most 9000000 source payload bytes. ZIP headers are counted separately in the manifest. A completed transport is identified by transport-manifest.json; containers emitted before it exists are only immutable partial progress. Both pack and assemble require fresh destination paths.

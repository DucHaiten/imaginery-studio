# Model fetcher: normalize the selected root

The staged installer adds one line at the start of fetch: root=Path(root).resolve(). Every other byte of the historical installer is unchanged. The overlay contains exactly the tool and its focused regression test.

## Observed defect

Root encountered the defect after restoring the published installer during final main integration. Calling it with --root runtime/models/piper-vi-vais1000 --verify resolves each payload to an absolute path, then passes the relative root to path.relative_to when recording the first verified payload. Python raises ValueError even though the actual model bytes match the pinned identity.

verification/original-relative-root-failure.json records an independent reproduction using historical/fetch_models_v050.py. The original traceback and output remain beside it. The historical script is byte-identical to published Git blob f52b4e82df54ca575b8a85436fc14f5a601a7a1a and retains SHA256 f8ddb1ffdcac2b5b2680f7e6214a7ed5f24642f3de3edad72a82e3a9debbcd7c.

## Validation

The fixed script successfully verifies all four actual installed voice payloads using the relative CLI root. It also returns the same four payload identities with an absolute root. The verified total is 63,207,012 bytes. The ONNX, config, MODEL_CARD, README and canonical provenance file have identical hashes before and after verification. No download or model mutation occurred.

The focused regression has three passing cases:

- Relative function and CLI roots return complete results matching the absolute-root call, without writing to the selected model directory.
- A parent-directory payload escape remains rejected.
- A symlink payload escape remains rejected.

The first test command did not collect cases because pytest was not on the unconfigured interpreter path. Its exit status and stderr are preserved in verification. A fresh verification_b run supplied the existing project's runtime/python directory and passed all three cases in 0.16 seconds. No code or test bytes changed between those attempts. The successful actual-model verification was retained without repeating it.

## Exact basis and handoff

Both main and oral worktree application hashes remained 6793af9a6be4af9ef3e643f6b6c60ec283a574f534254f5ff0b5d35dea65a6de. The historical installer and native D contract, qualification source and runner source were also unchanged. The before/after identities are retained for both verification attempts.

handoff.json identifies the exact two overlay files, their expected previous identities, current hashes and validation receipts. The code/test files are under overlay/tools and overlay/tests. The historical script, original failure, test environment correction, actual verification and source-identity receipts remain outside that code overlay for evidence retention.

No main or oral running-tree source file was edited by this work.

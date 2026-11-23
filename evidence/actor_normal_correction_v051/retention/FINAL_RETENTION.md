# Final ocular evidence retention selection

This fresh directory preserves the earlier support/rejected selection unchanged and adds the explicitly listed settled producer and review sources. The earlier root README and manifest remain historical records of that earlier selection.

final-selection.json identifies every copied source, destination, size, SHA256 and omission. final-manifest.json identifies the complete staged tree except itself. All image, raw EXR, GLB, project/history and review bytes are copied unchanged. Equal content shares only internal hardlinks; no source file outside this directory is a backing link.

The existing public retention policy excludes local history/workflow/receipt.key files and ordinary transient/runtime outputs. Every omission is recorded with the policy reason and available identity. Original source evidence and keys remain untouched.

Run tools/retain_surface_domain_evidence.py roundtrip on this settled directory to pack, verify and restore using the existing exact-byte archive format. Staging creates no archive and assigns no new visual, animation, portable-project or product acceptance.

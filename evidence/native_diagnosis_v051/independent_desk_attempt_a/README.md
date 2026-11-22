# Independent desk diagnosis reuse

This is a distinct three-object scene created through existing StudioService source operations and a manual AuthoringSession. No producer was added. The desired reference was rendered and inspected before the controlled light-color fault was injected. Fixed pixel regions and the tolerance rule were sealed beforehand; their actual bounds were derived from that retained reference and were not changed after seeing probe results.

The wrong-class material intervention failed all six original image ranges. Its source, render and failure remain in this folder. The light-color intervention passed six image ranges and three protected world points, was independently remeasured, and then changed the same owned authoring checkpoint. The normal current renderer reproduced the reference raw image exactly at the declared sampling conditions. Entity data, material data, panel PLY, positions, faces and UV bytes remained unchanged.

A separately invoked Python interpreter reopened the same project and checkpoint, rendered again, exported an actual GLB candidate, and decoded it with pygltflib and Trimesh. The panel retained 24 vertices and 12 triangles, faces and UV values matched exactly, and world position error was zero. All three scene meshes were finite.

Start with [independent-summary.json](independent-summary.json), [reference-contract.json](reference-contract.json), [diagnose-summary.json](diagnose-summary.json), [reopen-summary.json](reopen-summary.json), and [host-observation.json](host-observation.json). [Reference](reference.png), [fault](fault.png), [wrong material](wrong-material.png), [repaired](repaired.png), and [reopened](reopened.png) are actual native PNGs. Corresponding raw EXRs are retained; original worker paths and receipts remain under project/history and project/renders.

Qualification used Linux CPU, Mitsuba, two render threads, 384 by 288 pixels and 64 spp, with denoising disabled. Sampling noise is visible. This verifies reusable source diagnosis and repair on independent input. It does not certify hidden-cause discovery, full P1, material export fidelity, final TaskDriver production review, or product visual quality.

The reproducible script is tools/qualify_diagnosis_reuse_v051.py. Prepare, diagnose and reopen are separate invocations with a new destination for each new attempt. Application and script hashes must match the sealed intent. Existing failed attempts and reference bounds are retained.

# Source-derived ocular carrier regressions

Both attempts retain their complete raw pytest log, JUnit XML, command/environment receipt and before/after source hashes. The application identity is 0e7939b25432d6c9118a3d4f9a709bdd04d39ca2ca9816b4d0621d02ac85b204 in both attempts. Application source did not change between them.

Attempt 1 stopped after two passes and one failure. The independent rigid-fit test measured a 24.53 nm discrepancy against a 5 pm algebraic bound. Its oracle had fitted the old native Float32 packet, while the carrier derives its frame from the unrounded original skin equation. The failure log and test-source hash remain unchanged.

Attempt 2 changed only the test oracle. It computes old skin deformation independently from original source vertices, weights and FK matrices, then uses SciPy rigid alignment. The 5 pm algebraic bound remains. Actual old and carrier native vertex packets are checked separately against one Float32 ULP at the eye coordinate scale. All 30 tests passed in 103.17 seconds. Both source captures within this run are identical.

The passing file covers exact original geometry and protected skin, four original body keys with nonzero root translations, unchanged original pose and frame metadata, independent carrier alignment, eleven motion or declaration mutations, native/GLB agreement at ten key and intermediate times, actual dependency relocation, regional channel restrictions and a separate two-sided material for new lids. The material test verifies every original material entry remains exact and that only declared lid parts use the clone.

This is an engineering-fixture regression result. Actual native appearance and subsequent production attempts keep their own evidence. The earlier bd27bc regression and diagnostic packages remain historical and unchanged. index.json summarizes the attempts; manifest.json identifies every file here except itself.

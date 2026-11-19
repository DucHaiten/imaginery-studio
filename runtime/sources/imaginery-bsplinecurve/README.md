# Native B-spline curve source pack

This folder retains the source, dependency headers, licenses and build recipe for Imaginery's CPU-only patch to the Mitsuba 3.9.1 B-spline shape plugin. The curve implementation is by the Mitsuba project and its contributors. Imaginery's changes are the endpoint index correction, a local include path and registration of the llvm_ad_rgb specialization. Mitsuba's complete original license is in licenses/MITSUBA-LICENSE.txt.

## Endpoint correction

The affected code converts the global curve coordinate v into a segment index. At v = 1, floor(v × segment_count) produces segment_count, one beyond the final valid index. The portrait source has 2,800 segments; the original plugin attempted to gather segment 2,800 from an array with 2,800 entries. The retained native probe isolated this read while evaluating curve partial derivatives.

The patch clamps the segment index to the inclusive range 0 through segment_count − 1 before computing the local coordinate. It keeps the original v, so the final endpoint is evaluated at local v = 1 on the final segment. It does not remove hairs, change their control points or radii, replace them with triangles, change the material, or reduce the requested sample count.

The patch file compares the exact upstream source with imaginery_bsplinecurve.cpp. The two other changes make bbox_reduce.h a local include and register only the llvm_ad_rgb plugin specialization. CUDA-related preprocessor definitions match the bundled library ABI; the registered variant and render device remain CPU LLVM.

## Source identity and authorship

SOURCES.json records the retained build inputs' byte counts and SHA256 values, primary source URLs, revisions and any byte transformations. The exact upstream Mitsuba files are in upstream/. The files used to compile the reference candidate are retained separately. Some retrieved copies gained one trailing newline; this is recorded explicitly and does not alter their code.

- Mitsuba: tag v3.9.1, BSD license and enhancement grant retained verbatim.
- nanobind: commit 86e5626728fc282637a6c338597120913dded1bb, BSD license. This pack includes only the three headers required by this native plugin; the broader Mitsuba and Dr.Jit headers are in runtime/python.
- robin-map: commit 4ec1bf19c6a96125ea22062f38c2cf5b958e448e, MIT license. Its complete include directory required by this plugin is retained.
- cmake-defaults: commit d65442956cd78772ba26ba25dc552de22566b717. ABI_BASELINE.json retains its pinned URL, raw-file SHA256 and the observed -march=haswell flag; the CMake source file is not redistributed. The reference chain is Dr.Jit v1.5.0, drjit-core 3b96411288b9938889045308654ba37d4ef24b71, nanothread a2097209e10852962c485ee46d84d28e7a63a1a1, then this cmake-defaults commit.

runtime-inputs.json records hashes of the bundled Mitsuba/Dr.Jit headers and the three native libraries linked by this build. Those inputs are resolved relative to the studio root after relocation. No development-machine path is required to rebuild.

## Build without modifying the installed plugin

Run these commands from the extracted studio root. A Linux x86_64 C++ toolchain compatible with the bundled libraries is required. The recorded candidate was built with Debian GCC 14.2.0. The studio runtime is bundled; the C++ compiler is a build dependency supplied by the host.

Verify retained source and runtime inputs:

./runtime/cpython/bin/python3.12 -I tools/build_native_curve_plugin.py --verify-source

Print the exact build command without compiling:

./runtime/cpython/bin/python3.12 -I tools/build_native_curve_plugin.py --plan --output /tmp/imaginery-curve-candidate.so

Compile to a new candidate file outside runtime:

./runtime/cpython/bin/python3.12 -I tools/build_native_curve_plugin.py --output /tmp/imaginery-curve-candidate.so

The tool uses C++17, -O2, -g, -march=haswell, -fno-strict-aliasing, -fPIC and -shared, with the four MI_ENABLE definitions recorded in SOURCES.json. It writes the compiler log and build JSON beside the requested output. Existing output files are rejected. Input hashes are checked before and after compilation.

The source and build configuration are reproducible from this package. Byte identity of a rebuilt shared library also depends on compiler/linker versions and debug paths because -g is retained. The reference binary hash identifies the binary that was tested; it is not a promise that compilation in another absolute directory produces identical debug bytes.

## Explicit installation

Adding --install to a build command installs the successfully compiled candidate as runtime/native/plugins/imaginery_bsplinecurve.so and writes its new SHA256 and byte count to runtime/native/CURVE_PLUGIN.json. The renderer checks this manifest before loading the native plugin. The build output must still be outside runtime. An existing Imaginery plugin and its manifest are backed up beside the requested build output. The original upstream bsplinecurve.so is never replaced.

Installation does not run endpoint/render regression checks or rewrite runtime/PACKAGE_MANIFEST.json. The new plugin record explicitly reports that the build tool did not execute native regressions. Those checks and the package manifest update are separate release operations. The source-pack preparation itself performed no compilation or installation.

## Retained diagnostics and reference candidate

The Haswell reference candidate has SHA256 45d25fa111711aaf4f56a1781f74be9585ab1ac6da973b98e7fb056e37be69bf. Endpoint checks and the native failing batch are recorded in evidence/renderer/portrait256-crash-probe. These targeted checks do not certify full-frame convergence or the broader research-quality goals.

diagnostics/failed-abi/ retains the first candidate and its failure records. Its SHA256 is 7b93f3b666b61f86b55f2eeae0ff066a36a9aa95d8371a5f844ecacce9b4dd14. It used the wrong CPU compile baseline, loaded control-point components incorrectly and produced an invalid bounding box. It is labeled FAILED and is never a build input, install source or runtime plugin. This failed candidate is retained to explain why the Haswell ABI baseline is part of the build recipe.

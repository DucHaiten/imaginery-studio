# Native CPU and GPU rendering

Imaginery 0.2 uses two native path tracers. The editor, retained scene, source compiler, timeline, material assets and export workflow are shared. A browser raster preview is not involved in final rendering.

## Device selection

- `backend=auto`, `device=auto`: prefer a compatible NVIDIA GPU through Mitsuba CUDA/OptiX, then a LuxCore OpenCL GPU, then a native CPU backend.
- `backend=mitsuba`, `device=cpu`: Mitsuba LLVM/Embree.
- `backend=mitsuba`, `device=cuda:0`: the specified CUDA driver device, mapped to Dr.Jit's compatible device ordinal.
- `backend=luxcore`, `device=cpu`: LuxCore PATHCPU, also used to validate the scene adapter on machines without a GPU.
- `backend=luxcore`, `device=opencl:2`: LuxCore PATHOCL on the exact native device index reported by discovery. Indices can contain gaps because the native list also contains CPU and CUDA entries.

An explicit GPU request fails when the requested runtime or device is unavailable. It does not silently render on CPU. Automatic CPU selection is recorded in metadata. `enumerate_devices()` returns discovered devices; `device_report()` includes missing package or driver errors. Discovery runs in subprocesses and discards results from any process that exits abnormally.

Mitsuba's CUDA/OptiX path is NVIDIA-specific. LuxCore's OpenCL path provides the implementation for compatible AMD and Intel GPUs, and can also use compatible NVIDIA OpenCL devices. A vendor OpenCL driver must enumerate the device. Installing the Python wheel alone does not supply a GPU driver. Both renderers have Windows x86-64 and Linux x86-64 wheels. The hardware capabilities of each GPU still have to satisfy its native renderer and driver.

## The scene adapter

The LuxCore backend consumes the evaluated snapshot produced by `prepare_snapshot`. Hierarchies, metres, Z-up coordinates, source IDs, camera position, vertical field of view, aperture radius, focus distance and clipping distances are retained. Timeline motion is evaluated before each native render. Motion blur uses the existing linear radiance integration across evaluated shutter samples.

Supported scene data includes imported PLY and OBJ meshes, authored normals and UV coordinates, generated Ink geometry, smooth sphere/cylinder/disk adapters, rectangles, boxes, and tessellated cubic B-spline surface curves. Source curves remain in the project. Their LuxCore mesh adapter records 16 samples per spline span and 32 radial segments; it is not described as an analytic Mitsuba curve.

Materials map to native Disney reflection, rough dielectric transmission, thin glossy translucent leaves, and the epidermal/volume skin mixture. Native homogeneous absorption and scattering use the source coefficients in inverse metres. Texture support includes base color, metallic, roughness, normal, bump, opacity and emission, explicit factors, UV scale/offset/rotation, and declared filtering/wrapping. Color images are decoded with the sRGB transfer function into linear EXR inputs. Area, point, directional and environment lights feed the native renderer.

The two renderers use different native BSDF implementations. Material audit records describe the mapping; pixel-identical material responses are not claimed. Principled transmission uses an energy-conserving Disney/rough dielectric mixture. Skin retains the simplified epidermal/volume model and is not labeled an anatomical BSSRDF.

Explicit unsupported cases in the LuxCore adapter are the pigment-based Mitsuba hair BSDF, Mitsuba `.serialized` meshes, custom unevaluated layers/displacement, and unlimited `max_depth=-1`. These raise an error instead of being replaced by a different feature. The same source can use the Mitsuba backend for its native hair model. Curve geometry with supported surface materials is supported by LuxCore.

## Output and execution evidence

Both backends return `frame.json`, a linear radiance EXR, a display PNG and progress metadata. OIDN denoising remains a separate postprocess and preserves raw radiance. Depth, source object ID, shading normal and albedo AOVs are exported. LuxCore does not expose the studio's primitive index AOV; `primitive.I` is explicitly zero and listed in `unavailable_channels`.

LuxCore uses its own full-film native scheduler. `batch_spp`, `tile_size` and `release_native_before_postprocess` are retained as requested source settings but explicitly listed as inactive controls, with the applied scheduling/memory policy. A native halt threshold can overshoot on small images; actual minimum, maximum, mean and total pixel sample counts are recorded.

LuxCore renders in a dedicated child process because its Linux wheel globally loads a TBB allocator proxy that is incompatible with subsequently loaded Mitsuba scene plugins. The process boundary preserves the native scene and pixels. It also makes cancellation during driver or kernel initialization bounded: the parent first requests cancellation and then terminates a child that remains unresponsive. A nonzero worker exit is an error, even if a partial output file exists.

`hardware_render_verified` is false in discovery records and becomes true only in a successfully completed render record. CPU verification does not verify GPU kernels or drivers.

## Verified in the Linux VM

The [backend evidence](../evidence/platform/gpu-backends-linux.json) records nine passing focused tests: device selection and actual CUDA ordinal mapping policy, explicit GPU failure behavior, native PATHCPU radiance/DOF/EXR/AOV output, texture factors/UV transforms/normal-plus-bump, homogeneous volume transport, cancellation and the OpenCL device mask.

The reverse-order integration probe rendered a three-frame H.264 video using LuxCore, two native shutter samples per frame and OIDN. In the same parent process it then rendered the first Mitsuba scene and another LuxCore frame. All completed. The video decodes as H.264, yuv420p, 64 by 48, three frames and one second. This small fixture tests execution and temporal integration, not a visual quality benchmark.

This VM has no exposed GPU. NVIDIA CUDA/OptiX and vendor OpenCL hardware renders have not been run here. Windows validation is recorded separately by the Windows build workflow and its artifacts.

## Primary implementation references

- [Mitsuba rendering variants](https://mitsuba.readthedocs.io/en/latest/src/key_topics/variants.html)
- [Mitsuba supported platforms and native backends](https://github.com/mitsuba-renderer/mitsuba3)
- [Dr.Jit CUDA device API](https://github.com/mitsuba-renderer/drjit-core/blob/master/include/drjit-core/jit.h)
- [Official pyluxcore 2.11.2 distribution](https://pypi.org/project/pyluxcore/2.11.2/)
- [LuxCore Python bindings and native device enumeration](https://github.com/LuxCoreRender/LuxCore/blob/main/src/pyluxcore/pyluxcore.cpp)
- [LuxCore material parser](https://github.com/LuxCoreRender/LuxCore/blob/main/src/slg/scene/parsematerials.cpp)
- [LuxCore texture mapping](https://github.com/LuxCoreRender/LuxCore/blob/main/src/slg/textures/mapping/mapping.cpp)
- [LuxCore volume parser](https://github.com/LuxCoreRender/LuxCore/blob/main/src/slg/scene/parsevolumes.cpp)

Runtime versions: Mitsuba 3.9.1, Dr.Jit 1.5.0 and pyluxcore 2.11.2. Platform launchers pin their compatible LLVM runtime separately.

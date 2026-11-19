# Windows LLVM compatibility patch

This source patch keeps Dr.Jit 1.5.0 and its native ABI. It adds LLVM's documented
COFF symbol-responsibility configuration to the custom RTDyld object layer that
Dr.Jit already creates. The existing memory-allocation, finalization, relocation
and compiled-kernel cache callbacks are preserved.

The helper calls public C++ setters using the exact official LLVM 22.1.0 Windows
x64 SDK headers. It does not write numeric object offsets, modify a binary, skip
native cleanup, or suppress an abnormal process exit. Both compile-time SDK
checks and a runtime version check reject another LLVM version.

## Why the layer must be retained

Dr.Jit's `llvm_core.cpp` copies compiled code out of the buffer populated by its
custom allocation callbacks, then relocates callable addresses into that copy.
Replacing this layer with LLVM's default allocator would break that contract.

LLVM's default LLJIT layer enables
`setOverrideObjectFlagsWithResponsibilityFlags(true)` and
`setAutoClaimResponsibilityForObjectSymbols(true)` for COFF. The C API function
used by Dr.Jit creates a custom layer without these settings. Compiler-generated
constant symbols such as `__real@3f000000` can consequently fail materialization.

LLVM 22.1.0 also includes upstream commit
`e5fe825c13384492825fa8fb456fc1ca4d850a5a`, which fixes Windows DLL allocator TLS
cleanup. This is separate from the COFF symbol configuration.

## Reproduction

Use `tools/build_drjit_windows.py` on Windows x64 in an MSVC developer shell.
Pass the app directory, a separate build directory, and the extracted official
LLVM 22.1.0 Windows x64 SDK directory. The SDK directory must contain `include/`
with its generated LLVM configuration headers and `bin/LLVM-C.dll`.

The tool downloads exact commit archives, verifies retained source identities,
builds the original core and nanothread sources with this helper, and verifies
that each rebuilt DLL has the same exported symbol names as the pinned wheel.
It retains the original archives, licenses, patch, compiler log, SDK hashes and
binary hashes in the app. Native rendering and normal process shutdown are
verified separately by the Windows release gate; a compilation receipt alone
does not claim a successful render or GPU hardware test.

## Primary sources

- Dr.Jit 1.5.0 core commit:
  https://github.com/mitsuba-renderer/drjit-core/tree/3b96411288b9938889045308654ba37d4ef24b71
- Dr.Jit custom object layer:
  https://github.com/mitsuba-renderer/drjit-core/blob/3b96411288b9938889045308654ba37d4ef24b71/src/llvm_orcv2.cpp
- LLVM default COFF layer settings:
  https://github.com/llvm/llvm-project/blob/llvmorg-22.1.0/llvm/lib/ExecutionEngine/Orc/LLJIT.cpp
- LLVM C API custom layer:
  https://github.com/llvm/llvm-project/blob/llvmorg-22.1.0/llvm/lib/ExecutionEngine/Orc/OrcV2CBindings.cpp
- LLVM public layer setters:
  https://github.com/llvm/llvm-project/blob/llvmorg-22.1.0/llvm/include/llvm/ExecutionEngine/Orc/RTDyldObjectLinkingLayer.h
- Windows DLL TLS cleanup fix:
  https://github.com/llvm/llvm-project/commit/e5fe825c13384492825fa8fb456fc1ca4d850a5a

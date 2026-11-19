/*
 * Windows COFF configuration for Dr.Jit 1.5.0's existing RTDyld layer.
 *
 * The two public setters below reproduce LLVM 22.1.0 LLJIT's default COFF
 * configuration while retaining Dr.Jit's allocation and relocation callbacks.
 * This translation unit deliberately does not include Dr.Jit's llvm_api.h:
 * its dynamically loaded C-API aliases conflict with LLVM's native headers.
 *
 * Distributed under the BSD-3-Clause license in LICENSE.
 */

#if !defined(_WIN32) || !defined(_M_X64)
#  error "This compatibility helper is only for Windows x64."
#endif
#if !defined(NDEBUG) || !defined(_MSC_VER)
#  error "Compile against the release MSVC-compatible LLVM SDK."
#endif

#include <llvm/Config/llvm-config.h>
#include <llvm/Config/abi-breaking.h>
#include <llvm/ExecutionEngine/Orc/RTDyldObjectLinkingLayer.h>

#if LLVM_VERSION_MAJOR != 22 || LLVM_VERSION_MINOR != 1 || LLVM_VERSION_PATCH != 0
#  error "The compatibility helper requires the exact LLVM 22.1.0 SDK."
#endif
#if LLVM_ENABLE_ABI_BREAKING_CHECKS
#  error "The official release LLVM SDK must have ABI-breaking checks disabled."
#endif
#if _ITERATOR_DEBUG_LEVEL != 0
#  error "The helper and official LLVM DLL require the release STL ABI."
#endif

extern "C" void imaginery_orc_configure_coff(void *opaque_layer) {
    static_assert(sizeof(void *) == 8, "Windows x64 is required.");
    auto *base = reinterpret_cast<llvm::orc::ObjectLayer *>(opaque_layer);
    auto *layer = static_cast<llvm::orc::RTDyldObjectLinkingLayer *>(base);
    layer->setOverrideObjectFlagsWithResponsibilityFlags(true);
    layer->setAutoClaimResponsibilityForObjectSymbols(true);
}

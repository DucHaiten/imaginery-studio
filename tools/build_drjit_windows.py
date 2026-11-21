#!/usr/bin/env python3
"""Build the pinned Dr.Jit Windows core with its LLVM lifetime/COFF corrections.

The caller owns LLVM SDK acquisition and app packaging. This tool only rebuilds
the exact Dr.Jit 1.5.0 core/dependencies and installs verified ABI-compatible DLLs.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RETAINED = ROOT / "runtime/sources/drjit-windows"
LLVM_VERSION = "22.1.0"
CORE_COMMIT = "3b96411288b9938889045308654ba37d4ef24b71"
DEPENDENCIES = [
    {"name": "drjit-core", "repository": "mitsuba-renderer/drjit-core", "commit": CORE_COMMIT, "directory": "."},
    {"name": "nanothread", "repository": "mitsuba-renderer/nanothread", "commit": "a2097209e10852962c485ee46d84d28e7a63a1a1", "directory": "ext/nanothread"},
    {"name": "robin-map", "repository": "mitsuba-renderer/robin-map", "commit": "f70fd39a960385ef0a963aef00b750e4740228c0", "directory": "ext/robin_map"},
    {"name": "cmake-defaults", "repository": "mitsuba-renderer/cmake-defaults", "commit": "d65442956cd78772ba26ba25dc552de22566b717", "directory": "ext/nanothread/ext/cmake-defaults"},
]
EXPECTED_BLOBS = {
    "CMakeLists.txt": "fd4a174b8e8f861f67e2f804b9ac7c2f7cc0d5c5",
    "src/llvm_orcv2.cpp": "485cc68127571a86ad1be7e325b9ba2e98404db4",
    "src/llvm_core.cpp": "ef2c6ade584e71c513ab763ea06ba659f9a2393b",
    "src/llvm_api.h": "71ee94529d1df838fa3d86b9b6a3d85b03834590",
    "src/llvm_api.cpp": "090100bb9b261ec37d280248acc15ee832367398",
    "src/llvm_mcjit.cpp": "b6680a6991eb0d9e47459f5cc746c0db0bbae894",
    "include/drjit-core/jit.h": "dc577580144ca6b22a53591e521b7ef2ca230597",
    "LICENSE": "5f6e3350a03af3cbec092fa2772d6af46139c7bd",
}
# The official cp312-win_amd64 wheel stores the identical 3330-line header
# with CRLF. Check its exact raw identity as well as the upstream LF identity.
WINDOWS_WHEEL_JIT_H_BLOB = "0ee826619fe242c2dd78530077739fbd8ff5f0e5"


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git_blob_sha(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def verify_wheel_header(path):
    data = Path(path).read_bytes()
    raw_blob = git_blob_sha(data)
    normalized_blob = git_blob_sha(data.replace(b"\r\n", b"\n"))
    expected = EXPECTED_BLOBS["include/drjit-core/jit.h"]
    if raw_blob not in {expected, WINDOWS_WHEEL_JIT_H_BLOB} or normalized_blob != expected:
        raise RuntimeError("Installed Dr.Jit wheel header does not match the pinned core ABI")
    return {"path": "drjit/include/drjit-core/jit.h", "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "raw_git_blob": raw_blob,
            "upstream_lf_git_blob": normalized_blob, "crlf_lines": data.count(b"\r\n")}


def run(command, log, *, cwd=None, check=True):
    command = [str(value) for value in command]
    log.write("\n" + subprocess.list2cmdline(command) + "\n")
    log.flush()
    result = subprocess.run(command, cwd=cwd, text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
    log.write(result.stdout)
    log.flush()
    if check and result.returncode:
        raise RuntimeError("Native build command failed with exit " + str(result.returncode) + ": " + command[0])
    return result


def source_archive(spec, cache, retained):
    name = spec["name"] + "-" + spec["commit"] + ".zip"
    archive = cache / name
    saved = retained / "upstream" / name
    if not archive.is_file() and saved.is_file():
        shutil.copy2(saved, archive)
    url = "https://github.com/" + spec["repository"] + "/archive/" + spec["commit"] + ".zip"
    if not archive.is_file():
        temporary = archive.with_suffix(".zip.part")
        with urllib.request.urlopen(url, timeout=180) as response, temporary.open("wb") as output:
            shutil.copyfileobj(response, output)
        temporary.replace(archive)
    with zipfile.ZipFile(archive) as stream:
        bad = stream.testzip()
        if bad:
            raise RuntimeError("Corrupt pinned source archive: " + bad)
    return archive, {**spec, "url": url, "archive": name, "bytes": archive.stat().st_size, "sha256": sha(archive)}


def extract_source(archive, target):
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as stream:
        roots = {PurePosixPath(item.filename).parts[0] for item in stream.infolist() if item.filename}
        if len(roots) != 1:
            raise RuntimeError("Pinned source archive must have one top-level directory")
        for item in stream.infolist():
            parts = PurePosixPath(item.filename).parts[1:]
            if not parts:
                continue
            destination = target.joinpath(*parts).resolve()
            if not destination.is_relative_to(target):
                raise RuntimeError("Source archive member leaves its extraction directory")
            if item.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with stream.open(item) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)


def patched_orcv2(original):
    """Apply only the guarded layer configuration to the exact upstream source."""
    if git_blob_sha(original.encode("utf-8")) != EXPECTED_BLOBS["src/llvm_orcv2.cpp"]:
        raise RuntimeError("Unexpected Dr.Jit ORCv2 source identity")
    declaration = '''
#if defined(_WIN32)
extern "C" void imaginery_orc_configure_coff(void *opaque_layer);
#endif
'''
    original_include = '#include "eval.h"\n'
    text = original.replace(original_include, original_include + declaration, 1)
    call = "    return LLVMOrcCreateRTDyldObjectLinkingLayerWithMCJITMemoryManagerLikeCallbacks("
    replacement = '''#if defined(_WIN32)
    if (jitc_llvm_version_major != 22 || jitc_llvm_version_minor != 1 ||
        jitc_llvm_version_patch != 0)
        jitc_fail("Imaginery's Windows COFF layer requires bundled LLVM 22.1.0; "
                  "a different DLL cannot use the pinned C++ SDK ABI.");
#endif
    LLVMOrcObjectLayerRef layer = LLVMOrcCreateRTDyldObjectLinkingLayerWithMCJITMemoryManagerLikeCallbacks('''
    if text.count(call) != 1:
        raise RuntimeError("Unexpected Dr.Jit object-layer factory")
    text = text.replace(call, replacement, 1)
    ending = "        jitc_llvm_memmgr_destroy\n    );\n"
    replacement_end = '''        jitc_llvm_memmgr_destroy
    );
#if defined(_WIN32)
    imaginery_orc_configure_coff(layer);
#endif
    return layer;
'''
    if text.count(ending) != 1:
        raise RuntimeError("Unexpected Dr.Jit allocation-callback block")
    return text.replace(ending, replacement_end, 1)


def patched_context_lifetime(relative, original):
    """Give this core an owned context, without constructing LLVM's static one.

    LLVM 22.1.0's Windows global context is a CRT-static object. Its late
    destructor can free rpmalloc allocations after allocator TLS teardown.
    Dispose the private context while LLVM's API and allocator are still live.
    All source replacements are guarded by the pinned upstream Git blob.
    """
    expected = EXPECTED_BLOBS.get(relative)
    if expected is None or git_blob_sha(original.encode("utf-8")) != expected:
        raise RuntimeError("Unexpected Dr.Jit context source identity: " + relative)

    def replace_once(text, before, after):
        if text.count(before) != 1:
            raise RuntimeError("Unexpected context ownership anchor in " + relative)
        return text.replace(before, after, 1)

    text = original
    if relative == "src/llvm_api.h":
        text = replace_once(text, "DR_LLVM_SYM(LLVMContextRef (*LLVMGetGlobalContext)());",
                            "DR_LLVM_SYM(LLVMContextRef (*LLVMContextCreate)());\n"
                            "DR_LLVM_SYM(void (*LLVMContextDispose)(LLVMContextRef));")
        text = replace_once(text, "DR_LLVM_SYM(LLVMModuleRef (*LLVMModuleCreateWithName)(const char *));",
                            "DR_LLVM_SYM(LLVMModuleRef (*LLVMModuleCreateWithNameInContext)(const char *, LLVMContextRef));")
    elif relative == "src/llvm_api.cpp":
        for operation, category in (("LOAD", "core, "), ("CLEAR", "")):
            text = replace_once(text, f"    {operation}({category}LLVMGetGlobalContext);",
                                f"    {operation}({category}LLVMContextCreate);\n"
                                f"    {operation}({category}LLVMContextDispose);")
        text = text.replace("LLVMModuleCreateWithName", "LLVMModuleCreateWithNameInContext")
    elif relative == "src/llvm_core.cpp":
        # Internal C++ linkage is shared with MCJIT, not added to the DLL ABI.
        text = replace_once(text, "static LLVMContextRef jitc_llvm_context = nullptr;",
                            "LLVMContextRef jitc_llvm_context = nullptr;")
        text = replace_once(text, "    if (LLVMLinkInMCJIT)\n", """    // Own this context from first resource acquisition until backend shutdown.
    // Do not instantiate LLVM's CRT-static global context on Windows.
    jitc_llvm_context = LLVMContextCreate();
    if (!jitc_llvm_context) {
        jitc_log(Warn, "jit_llvm_init(): could not create an owned LLVM context");
        jitc_llvm_api_shutdown();
        return false;
    }

    if (LLVMLinkInMCJIT)
""")
        text = replace_once(text, "    jitc_llvm_context = LLVMGetGlobalContext();\n", "")
        text = replace_once(text, "void jitc_llvm_shutdown() {\n    if (!jitc_llvm_init_success)\n",
                            "void jitc_llvm_shutdown() {\n    if (!jitc_llvm_init_success && !jitc_llvm_context)\n")
        text = replace_once(text, "    jitc_llvm_mcjit_shutdown();\n", """    jitc_llvm_mcjit_shutdown();

    // Execution engines own modules that reference this context. Destroy them
    // first, then the context, before jitc_llvm_api_shutdown clears the API.
    if (jitc_llvm_context) {
        LLVMContextDispose(jitc_llvm_context);
        jitc_llvm_context = nullptr;
    }
""")
        text = replace_once(text, "    jitc_llvm_target_cpu = nullptr;\n",
                            "    jitc_llvm_target_triple = nullptr;\n    jitc_llvm_target_cpu = nullptr;\n")
        text = replace_once(text, "    jitc_llvm_vector_width = 0;\n    jitc_llvm_context = nullptr;\n",
                            "    jitc_llvm_vector_width = 0;\n")
        # A partial-init cleanup must not continue through cleared API pointers.
        text = replace_once(text, "        jitc_llvm_shutdown();\n    }\n\n    if (jitc_llvm_api_has_orcv2()",
                            "        jitc_llvm_shutdown();\n        return false;\n    }\n\n    if (jitc_llvm_api_has_orcv2()")
    elif relative == "src/llvm_mcjit.cpp":
        text = replace_once(text, "extern LLVMTargetMachineRef jitc_llvm_tm;\n",
                            "extern LLVMTargetMachineRef jitc_llvm_tm;\nextern LLVMContextRef jitc_llvm_context;\n")
        text = replace_once(text, 'LLVMModuleCreateWithName("drjit")',
                            'LLVMModuleCreateWithNameInContext("drjit", jitc_llvm_context)')
    else:
        raise ValueError("Not a context ownership source: " + relative)
    if "LLVMGetGlobalContext" in text or re.search(r"\bLLVMModuleCreateWithName\b", text):
        raise RuntimeError("An implicit global context remains in " + relative)
    return text


def read_exports(dll, log):
    output = run(["dumpbin", "/nologo", "/exports", dll], log).stdout
    names = []
    for line in output.splitlines():
        match = re.match(r"\s*\d+\s+[0-9A-Fa-f]+\s+[0-9A-Fa-f]+\s+(\S+)", line)
        if match:
            names.append(match.group(1))
    if not names:
        raise RuntimeError("Native DLL has no readable export table: " + str(dll))
    return sorted(set(names))


def check_sdk(sdk, bundled_dll):
    include = sdk / "include"
    required = ["llvm/Config/llvm-config.h", "llvm/Config/abi-breaking.h",
                "llvm/ExecutionEngine/Orc/RTDyldObjectLinkingLayer.h",
                "llvm/ExecutionEngine/Orc/Layer.h"]
    for relative in required:
        if not (include / relative).is_file():
            raise RuntimeError("Official LLVM C++ SDK header missing: " + relative)
    config = (include / required[0]).read_text(encoding="utf-8")
    version = []
    for component in ("MAJOR", "MINOR", "PATCH"):
        match = re.search(r"#\s*define\s+LLVM_VERSION_" + component + r"\s+(\d+)\b", config)
        if not match:
            raise RuntimeError("LLVM SDK version macro is missing")
        version.append(match.group(1))
    if ".".join(version) != LLVM_VERSION:
        raise RuntimeError("LLVM SDK must exactly match " + LLVM_VERSION)
    official_dll = sdk / "bin/LLVM-C.dll"
    if not official_dll.is_file() or not bundled_dll.is_file() or sha(official_dll) != sha(bundled_dll):
        raise RuntimeError("The app LLVM-C.dll does not match the exact SDK distribution")
    return {"version": LLVM_VERSION, "dll_sha256": sha(official_dll),
            "headers": [{"path": name, "sha256": sha(include / name)} for name in required]}


def build_core(package_root, build_dir, llvm_sdk_dir, *, output_dir=None):
    """Build verified DLLs, optionally as an app overlay without changing runtime."""
    if os.name != "nt" or sys.maxsize < 4_000_000_000:
        raise RuntimeError("Dr.Jit Windows compatibility build requires Windows x64")
    for executable in ("cl", "cmake", "dumpbin"):
        if not shutil.which(executable):
            raise RuntimeError("Native build tool is missing from the developer shell: " + executable)
    package_root, build_dir, sdk = map(lambda p: Path(p).resolve(), (package_root, build_dir, llvm_sdk_dir))
    overlay = Path(output_dir).resolve() if output_dir is not None else None
    if overlay is not None:
        # Application-only CI reads the installed baseline under build/ but
        # writes the source checkout's app overlay before packaging the update.
        if overlay.is_relative_to(package_root / "runtime") or tuple(overlay.parts[-4:]) != (
                "app", "imaginery", "_native", "windows"):
            raise RuntimeError("The native overlay must target app/imaginery/_native/windows outside the baseline runtime")
    build_dir.mkdir(parents=True, exist_ok=True)
    packages = package_root / "runtime/python"
    versions = {d.metadata["Name"].lower(): d.version for d in importlib.metadata.distributions(path=[str(packages)])
                if d.metadata["Name"].lower() in {"mitsuba", "drjit"}}
    if versions != {"mitsuba": "3.9.1", "drjit": "1.5.0"}:
        raise RuntimeError("The compatibility patch only supports Mitsuba 3.9.1 and Dr.Jit 1.5.0")
    wheel_header = verify_wheel_header(packages / "drjit/include/drjit-core/jit.h")
    llvm = check_sdk(sdk, package_root / "runtime/lib/LLVM-C.dll")
    source = build_dir / "upstream"
    source_assets = RETAINED if RETAINED.is_dir() else package_root / "runtime/sources/drjit-windows"
    if not (source_assets / "llvm_coff_layer.cpp").is_file():
        raise RuntimeError("Retained Dr.Jit COFF helper source is missing")
    # Every invocation extracts pristine archives before applying pinned patches.
    if source.exists():
        shutil.rmtree(source)
    archives = build_dir / "downloads"
    archives.mkdir(parents=True, exist_ok=True)
    records = []
    for spec in DEPENDENCIES:
        archive, record = source_archive(spec, archives, source_assets)
        extract_source(archive, source / spec["directory"])
        records.append(record)
    for relative, expected in EXPECTED_BLOBS.items():
        if git_blob_sha((source / relative).read_bytes()) != expected:
            raise RuntimeError("Pinned source differs from its commit: " + relative)
    file = source / "src/llvm_orcv2.cpp"
    original = file.read_text(encoding="utf-8")
    modified = patched_orcv2(original)
    file.write_text(modified, encoding="utf-8", newline="\n")
    patch = "".join(difflib.unified_diff(original.splitlines(True), modified.splitlines(True),
                                       fromfile="a/src/llvm_orcv2.cpp", tofile="b/src/llvm_orcv2.cpp"))
    (build_dir / "coff-layer.patch").write_text(patch, encoding="utf-8", newline="\n")
    context_patch = ""
    context_sources = []
    for relative in ("src/llvm_api.h", "src/llvm_api.cpp", "src/llvm_core.cpp", "src/llvm_mcjit.cpp"):
        file = source / relative
        original = file.read_text(encoding="utf-8")
        modified = patched_context_lifetime(relative, original)
        file.write_text(modified, encoding="utf-8", newline="\n")
        context_patch += "".join(difflib.unified_diff(original.splitlines(True), modified.splitlines(True),
                                                    fromfile="a/" + relative, tofile="b/" + relative))
        context_sources.append({"path": relative, "upstream_git_blob": EXPECTED_BLOBS[relative],
                                "patched_sha256": sha(file)})
    (build_dir / "context-lifetime.patch").write_text(context_patch, encoding="utf-8", newline="\n")
    helper = build_dir / "llvm_coff_layer.cpp"
    shutil.copy2(source_assets / "llvm_coff_layer.cpp", helper)
    # A wrapper CMake project adds one TU without altering upstream build settings.
    cmake = '''cmake_minimum_required(VERSION 3.18)
project(imaginery_drjit_windows LANGUAGES C CXX)
if(NOT MSVC OR NOT WIN32 OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "MSVC-compatible Windows x64 release build required")
endif()
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreadedDLL")
add_subdirectory(upstream core)
target_sources(drjit-core PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/llvm_coff_layer.cpp")
target_include_directories(drjit-core PRIVATE "${IMAGINERY_LLVM_SDK}/include")
target_compile_definitions(drjit-core PRIVATE _ITERATOR_DEBUG_LEVEL=0)
'''
    (build_dir / "CMakeLists.txt").write_text(cmake, encoding="utf-8", newline="\n")
    binary = build_dir / "build"
    generator = "Ninja" if shutil.which("ninja") else "NMake Makefiles"
    log_path = build_dir / "drjit-windows-build.log"
    replacements = []
    with log_path.open("w", encoding="utf-8", newline="\n") as log:
        compiler = run(["cl", "/Bv"], log, check=False).stdout
        configure = ["cmake", "-S", build_dir, "-B", binary, "-G", generator,
                     "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_COMPILER=" + shutil.which("cl"),
                     "-DCMAKE_C_COMPILER=" + shutil.which("cl"),
                     "-DIMAGINERY_LLVM_SDK=" + str(sdk), "-DDRJIT_DYNAMIC_LLVM=ON",
                     "-DDRJIT_ENABLE_CUDA=ON", "-DDRJIT_DYNAMIC_CUDA=ON", "-DDRJIT_ENABLE_OPTIX=ON",
                     "-DDRJIT_ENABLE_METAL=OFF", "-DDRJIT_CORE_ENABLE_TESTS=OFF",
                     "-DNANOTHREAD_STATIC=OFF", "-DNANOTHREAD_ENABLE_TESTS=OFF"]
        run(configure, log)
        run(["cmake", "--build", binary, "--config", "Release", "--target", "drjit-core",
             "--parallel", str(min(4, os.cpu_count() or 1))], log)
        for name in ("drjit-core.dll", "nanothread.dll"):
            candidates = list(binary.rglob(name))
            if len(candidates) != 1:
                raise RuntimeError("Expected exactly one rebuilt DLL: " + name)
            built = candidates[0]
            original_dll = packages / "drjit" / name
            if not original_dll.is_file():
                raise RuntimeError("Pinned wheel DLL is missing: " + name)
            before, after = read_exports(original_dll, log), read_exports(built, log)
            if before != after:
                raise RuntimeError("Native ABI export set changed for " + name + ": " +
                                   json.dumps({"removed": sorted(set(before) - set(after)),
                                               "added": sorted(set(after) - set(before))}))
            target = overlay / name if overlay is not None else original_dll
            replacements.append((built, target, {"name": name, "original_sha256": sha(original_dll),
                "sha256": sha(built), "bytes": built.stat().st_size, "export_count": len(after),
                "exports_sha256": hashlib.sha256("\n".join(after).encode("utf-8")).hexdigest(),
                "export_names_preserved": True}))
    retained = overlay / "sources" if overlay is not None else package_root / "runtime/sources/drjit-windows"
    retained.mkdir(parents=True, exist_ok=True)
    (retained / "upstream").mkdir(exist_ok=True)
    for record in records:
        shutil.copy2(archives / record["archive"], retained / "upstream" / record["archive"])
    for name in ("llvm_coff_layer.cpp", "README.md", "LICENSE"):
        if (source_assets / name).resolve() != (retained / name).resolve():
            shutil.copy2(source_assets / name, retained / name)
    shutil.copy2(build_dir / "coff-layer.patch", retained / "coff-layer.patch")
    shutil.copy2(build_dir / "context-lifetime.patch", retained / "context-lifetime.patch")
    notices = overlay / "licenses" if overlay is not None else package_root / "runtime/licenses/windows/drjit-core-patched"
    notices.mkdir(parents=True, exist_ok=True)
    for record in records:
        directory = source / record["directory"]
        for path in directory.glob("LICENSE*"):
            if path.is_file():
                shutil.copy2(path, notices / (record["name"] + "-" + path.name))
    originals = build_dir / "original-wheel-dlls"
    originals.mkdir(exist_ok=True)
    for built, target, _ in replacements:
        if not (originals / target.name).exists():
            shutil.copy2(packages / "drjit" / target.name, originals / target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built, target)
    report = {"schema_version": 1, "status": "built", "platform": "Windows x64",
        "drjit": "1.5.0", "mitsuba": "3.9.1", "core_commit": CORE_COMMIT,
        "correction": "Configure the custom COFF layer and explicitly own/dispose the LLVM context before API shutdown",
        "installation_mode": "application_overlay" if overlay is not None else "bundled_runtime",
        "output_directory": (overlay.relative_to(package_root).as_posix() if overlay is not None and overlay.is_relative_to(package_root)
                             else str(overlay) if overlay is not None else "runtime/python/drjit"),
        "output_directory_base": "absolute" if overlay is not None and not overlay.is_relative_to(package_root) else "package_root",
        "llvm_context_ownership": "drjit", "llvm_global_context_used": False,
        "partial_init_context_cleanup": True, "mcjit_context_explicit": True,
        "compiled_code_capture_preserved": True, "native_shutdown_preserved": True,
        "llvm": llvm, "wheel_header": wheel_header, "sources": records, "dlls": [item[2] for item in replacements],
        "compiler": compiler.strip(), "generator": generator, "build_type": "Release /MD",
        "enabled_backends": ["LLVM", "CUDA", "OptiX"],
        "helper_sha256": sha(helper), "patch_sha256": sha(build_dir / "coff-layer.patch"),
        "context_patch_sha256": sha(build_dir / "context-lifetime.patch"), "context_sources": context_sources,
        "build_tool_sha256": sha(Path(__file__)), "log_sha256": sha(log_path),
        "native_runtime_tests_executed": False, "gpu_hardware_render_verified": False,
        "built_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    native = overlay if overlay is not None else package_root / "runtime/native"
    native.mkdir(parents=True, exist_ok=True)
    (native / "DRJIT_WINDOWS.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(log_path, native / "DRJIT_WINDOWS_BUILD.log")
    (build_dir / "drjit-windows-build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--llvm-sdk-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path,
                        help="Write an application-local overlay and leave the baseline runtime unchanged")
    args = parser.parse_args()
    print(json.dumps(build_core(args.package_root, args.build_dir, args.llvm_sdk_dir, output_dir=args.output_dir), indent=2))


if __name__ == "__main__":
    main()

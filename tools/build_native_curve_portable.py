#!/usr/bin/env python3
"""Build the preserved B-spline endpoint patch for Windows/Linux CPU and CUDA.

The original CPU source pack and Linux reproduction tool are retained unchanged.
Only plugin registration is generated into the build directory. The algorithm,
control points, subdivision and endpoint correction are identical on both variants.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "runtime/sources/imaginery-bsplinecurve"
VARIANTS = ["llvm_ad_rgb", "cuda_ad_rgb"]


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_source():
    manifest = json.loads((SOURCE / "SOURCES.json").read_text(encoding="utf-8"))
    records = []
    for item in manifest["files"]:
        relative = Path(item["path"])
        if relative.suffix not in {".h", ".hpp", ".cpp"}:
            continue
        path = (SOURCE / relative).resolve()
        if not path.is_relative_to(SOURCE.resolve()) or not path.is_file():
            raise RuntimeError("Missing retained native source: " + str(relative))
        if sha(path) != item["sha256"]:
            raise RuntimeError("Native source hash changed: " + str(relative))
        records.append({"path": relative.as_posix(), "sha256": item["sha256"]})
    return records


def generate_source(build):
    original = SOURCE / "imaginery_bsplinecurve.cpp"
    text = original.read_text(encoding="utf-8")
    marker = 'extern "C" MI_EXPORT void init_plugin('
    start = text.index(marker)
    ending = text.index("NAMESPACE_END(mitsuba)", start)
    registration = '''extern "C" MI_EXPORT void init_plugin(std::string_view name, PluginRegisterFn fn) {
    using LF = dr::DiffArray<JitBackend::LLVM, float>;
    using LS = Color<LF, 3>;
    fn(name, "llvm_ad_rgb", BSplineCurve<LF, LS>::Type,
       [](void *, const Properties &p) -> ref<Object> { return new BSplineCurve<LF, LS>(p); });
    using CF = dr::DiffArray<JitBackend::CUDA, float>;
    using CS = Color<CF, 3>;
    fn(name, "cuda_ad_rgb", BSplineCurve<CF, CS>::Type,
       [](void *, const Properties &p) -> ref<Object> { return new BSplineCurve<CF, CS>(p); });
}
'''
    result = build / "imaginery_bsplinecurve.cpp"
    result.write_text(text[:start] + registration + text[ending:], encoding="utf-8")
    return result


def windows_import_library(folder, stem, build):
    for name in (stem + ".lib", "lib" + stem + ".lib"):
        found = next(folder.rglob(name), None)
        if found:
            return found
    # Wheel builds do not always retain MSVC import libraries. Generate the
    # exact import table from the wheel's DLL; no runtime binary is modified.
    dll = next((p for name in (stem + ".dll", "lib" + stem + ".dll") for p in folder.rglob(name)), None)
    if not dll:
        raise FileNotFoundError("Missing native wheel DLL: " + stem)
    dump = subprocess.run(["dumpbin", "/nologo", "/exports", str(dll)], check=True,
                          capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    names = []
    for line in dump.splitlines():
        match = re.match(r"\s*\d+\s+[0-9A-Fa-f]+\s+[0-9A-Fa-f]+\s+(\S+)", line)
        if match:
            names.append(match.group(1))
    if not names:
        raise RuntimeError("No exported symbols in " + str(dll))
    definition = build / (stem + ".def")
    definition.write_text('LIBRARY "' + dll.name + '"\nEXPORTS\n' + "\n".join(names) + "\n", encoding="utf-8")
    target = build / (stem + ".lib")
    subprocess.run(["lib", "/nologo", "/machine:X64", "/def:" + str(definition), "/out:" + str(target)], check=True)
    return target


def build_plugin(package_root, build, compiler=None):
    package_root, build = Path(package_root).resolve(), Path(build).resolve()
    build.mkdir(parents=True, exist_ok=True)
    records = verified_source()
    packages = package_root / "runtime/python"
    packages = packages if (packages / "mitsuba").is_dir() else Path(importlib.metadata.distribution("mitsuba").locate_file(""))
    versions = {name: next(d.version for d in importlib.metadata.distributions(path=[str(packages)]) if d.metadata["Name"].lower() == name)
                for name in ("mitsuba", "drjit")}
    if versions != {"mitsuba": "3.9.1", "drjit": "1.5.0"}:
        raise RuntimeError("Native ABI versions do not match: " + json.dumps(versions))
    source = generate_source(build)
    include = [packages / "mitsuba/include", packages / "drjit/include", SOURCE,
               SOURCE / "nanobind/include", SOURCE / "robin-map/include"]
    defines = ["MI_ENABLE_EMBREE=1", "MI_ENABLE_LLVM=1", "MI_ENABLE_CUDA=1", "MI_ENABLE_AUTODIFF=1"]
    target = build / ("imaginery_bsplinecurve.dll" if os.name == "nt" else "imaginery_bsplinecurve.so")
    compiler = compiler or ("cl" if os.name == "nt" else "g++")
    if not shutil.which(compiler):
        raise RuntimeError("Native compiler is missing: " + compiler)
    if os.name == "nt":
        libraries = [windows_import_library(packages / "mitsuba", "mitsuba", build),
                     windows_import_library(packages / "drjit", "drjit-extra", build),
                     windows_import_library(packages / "drjit", "drjit-core", build)]
        command = [compiler, "/nologo", "/std:c++17", "/O2", "/MD", "/EHsc", "/bigobj", "/arch:AVX2", "/LD",
                   "/DNOMINMAX", "/D_CRT_SECURE_NO_WARNINGS", *["/D" + item for item in defines],
                   *["/I" + str(path) for path in include], str(source), "/Fo" + str(build) + os.sep,
                   "/link", "/OUT:" + str(target), *map(str, libraries)]
    else:
        command = [compiler, "-std=c++17", "-O2", "-march=haswell", "-fno-strict-aliasing", "-fPIC", "-shared",
                   *["-D" + item for item in defines], *["-I" + str(path) for path in include], str(source),
                   "-L" + str(packages / "mitsuba"), "-L" + str(packages / "drjit"),
                   "-lmitsuba", "-ldrjit-extra", "-ldrjit-core", "-o", str(target)]
    log = build / "native-curve-build.log"
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=build, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
    if result.returncode:
        print(log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
        raise RuntimeError("Native curve compilation failed; see " + str(log))
    magic = target.read_bytes()[:4]
    if (os.name == "nt" and not magic.startswith(b"MZ")) or (os.name != "nt" and magic != b"\x7fELF"):
        raise RuntimeError("Compiler did not produce the expected native format")
    if verified_source() != records:
        raise RuntimeError("Native source changed during compilation")
    destination = package_root / "runtime/native/plugins" / target.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, destination)
    report = {"schema_version": 2, "plugin": "imaginery_bsplinecurve",
              "binary": destination.relative_to(package_root).as_posix(), "bytes": destination.stat().st_size,
              "sha256": sha(destination), "variant": "llvm_ad_rgb", "variants": VARIANTS,
              "platform": platform.system(), "architecture": platform.machine(),
              "upstream": "Mitsuba 3.9.1", "drjit": "1.5.0", "cpu_baseline": "AVX2/FMA3 (Haswell)",
              "change": "Clamp global-v endpoint segment index to N-1 while preserving local v=1; register LLVM and CUDA",
              "geometry_reduction": False, "source_manifest": "runtime/sources/imaginery-bsplinecurve/SOURCES.json",
              "source_manifest_sha256": sha(SOURCE / "SOURCES.json"), "source_inputs": records,
              "generated_source_sha256": sha(source), "build_tool_sha256": sha(Path(__file__)),
              "compiler_command": command, "build_log": "native-curve-build.log",
              "built_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "regression_tests_executed": False}
    (package_root / "runtime/native/CURVE_PLUGIN.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (build / "native-curve-build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, default=ROOT)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--cxx")
    args = parser.parse_args()
    print(json.dumps(build_plugin(args.package_root, args.build_dir, args.cxx), indent=2))


if __name__ == "__main__":
    main()

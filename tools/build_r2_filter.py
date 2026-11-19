#!/usr/bin/env python3
"""Build the optional, original Imaginery CPU R2 filter with the host C++ compiler.

Linux: g++ C++17, pthreads, static libstdc++/libgcc; no OpenMP or Python ABI.
Windows: run from an MSVC developer shell, C++17 /MT /LD, no external SDK.
The NumPy reference remains available when the local library cannot load.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile


def build_filter(root, compiler=None):
    root = Path(root).resolve()
    directory = root / "app" / "imaginery"
    source = directory / "r2_filter_native.cpp"
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("This optional native build currently targets x86_64")
    compiler = compiler or ("cl" if os.name == "nt" else "g++")
    executable = shutil.which(compiler)
    if not executable:
        raise RuntimeError("C++ compiler unavailable: " + compiler)
    windows = os.name == "nt"
    if not windows and platform.system() != "Linux":
        raise RuntimeError("Supported native build hosts: Windows and Linux")
    name = "_r2_filter_windows.dll" if windows else "_r2_filter_linux.so"
    version = subprocess.run([executable] if windows else [executable, "--version"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
    compiler_text = (version.stdout + version.stderr).strip().splitlines()
    with tempfile.TemporaryDirectory(prefix="imaginery-r2-build-") as temporary:
        build = Path(temporary)
        output = build / name
        if windows:
            command = [executable, "/nologo", "/std:c++17", "/O2", "/EHsc", "/fp:precise", "/MT", "/LD",
                       '/DIMAGINERY_R2_SOURCE_SHA256="' + source_hash + '"', str(source),
                       "/Fo" + str(build / "r2.obj"), "/link", "/OUT:" + str(output)]
        else:
            command = [executable, "-std=c++17", "-O3", "-ffp-contract=off", "-fPIC", "-fvisibility=hidden",
                       "-shared", "-pthread", "-static-libstdc++", "-static-libgcc", "-s",
                       '-DIMAGINERY_R2_SOURCE_SHA256="' + source_hash + '"', str(source), "-o", str(output)]
        result = subprocess.run(command, cwd=build, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError("R2 native compile failed:\n" + result.stdout + result.stderr)
        binary_hash = hashlib.sha256(output.read_bytes()).hexdigest()
        destination = directory / name
        receipt = {"abi": 1, "source": "app/imaginery/r2_filter_native.cpp", "source_sha256": source_hash,
                   "library": "app/imaginery/" + name, "library_sha256": binary_hash,
                   "bytes": output.stat().st_size, "compiler": compiler_text[0] if compiler_text else compiler,
                   "platform": platform.platform(), "machine": platform.machine(),
                   "command": command, "compile_stdout": result.stdout, "compile_stderr": result.stderr,
                   "threading": "std::thread; no OpenMP; independent row ownership",
                   "authorship": "Original Imaginery source; no third-party kernel source copied",
                   "numeric_policy": "float32 fixed tap order; no fast-math; no cross-pixel reductions"}
        staged = destination.with_suffix(destination.suffix + ".tmp")
        shutil.copy2(output, staged)
        os.replace(staged, destination)
        metadata = destination.with_suffix(".json")
        staged_metadata = metadata.with_suffix(".json.tmp")
        staged_metadata.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(staged_metadata, metadata)
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--compiler")
    args = parser.parse_args()
    print(json.dumps(build_filter(args.root, args.compiler), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

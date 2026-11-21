#!/usr/bin/env python3
"""Build the owned-context Windows core beside the application, preserving its baseline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

from build_drjit_windows import build_core, check_sdk
from build_windows import LLVM_VERSION, LLVM_SDK_SHA256, llvm_windows_sdk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--sdk-cache", type=Path, required=True)
    args = parser.parse_args()
    baseline, source, build, cache = (path.resolve() for path in
                                    (args.baseline_root, args.source_root, args.build_dir, args.sdk_cache))
    sdk = cache / ("llvm-" + LLVM_VERSION + "-sdk")
    acquisition = []
    if sdk.is_dir():
        check_sdk(sdk, baseline / "runtime/lib/LLVM-C.dll")
    else:
        cache.mkdir(parents=True, exist_ok=True)
        sdk = llvm_windows_sdk(cache, acquisition)
    destination = source / "app/imaginery/_native/windows"
    if destination.exists():
        raise FileExistsError("Native overlay output must be fresh: " + str(destination))
    report = build_core(baseline, build, sdk, output_dir=destination)
    # The helper uses public LLVM C++ SDK types. Keep its distribution notice
    # alongside the core/dependency notices already retained by build_core.
    for path in sdk.iterdir():
        if path.is_file() and "license" in path.name.lower():
            notices = destination / "licenses"
            notices.mkdir(exist_ok=True)
            shutil.copy2(path, notices / ("LLVM-" + path.name))
    identity = {"schema_version": 1, "version": LLVM_VERSION,
                "official_archive_sha256": LLVM_SDK_SHA256,
                "official_archive_url": "https://github.com/llvm/llvm-project/releases/download/llvmorg-" +
                    LLVM_VERSION + "/clang%2Bllvm-" + LLVM_VERSION + "-x86_64-pc-windows-msvc.tar.xz",
                "sdk_verified_against_baseline": True, "acquisition": acquisition,
                "llvm": report["llvm"]}
    (destination / "LLVM_SDK_SOURCE.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "installation_mode": report["installation_mode"],
                      "llvm_context_ownership": report["llvm_context_ownership"],
                      "output": str(destination), "dlls": report["dlls"]}, indent=2))


if __name__ == "__main__":
    main()

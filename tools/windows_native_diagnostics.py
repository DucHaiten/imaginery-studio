#!/usr/bin/env python3
"""Compare explicit LLVM DLLs in isolated native Windows processes.

This is diagnostic evidence, not a replacement for the full release gate. A
native child that writes a successful result and then crashes remains failed.
"""
from __future__ import annotations

import argparse
import ctypes
import faulthandler
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback


def loaded_module(name):
    kernel = ctypes.windll.kernel32
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
    kernel.GetModuleFileNameW.restype = ctypes.c_uint
    module = kernel.GetModuleHandleW(name)
    if not module:
        return None
    buffer = ctypes.create_unicode_buffer(32768)
    if not kernel.GetModuleFileNameW(module, buffer, len(buffer)):
        return None
    return buffer.value


def child(root, llvm, phase, out, cache):
    faulthandler.enable(all_threads=True)
    os.environ["IMAGINERY_ROOT"] = str(root)
    sys.path[:0] = [str(root / "runtime/python"), str(root / "app"), str(root / "tools")]
    from imaginery.runtime_paths import configure_runtime
    configure_runtime(root)
    # Configure the portable DLL directories first, then explicitly override
    # only this diagnostic child's LLVM. Product launches keep their pin.
    os.environ["DRJIT_LIBLLVM_PATH"] = str(llvm)
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["DRJIT_CACHE_DIR"] = str(cache.resolve())
    try:
        if phase in {"stock", "stock-warm"}:
            import drjit as dr
            import mitsuba as mi
            import numpy as np
            mi.set_variant("llvm_ad_rgb")
            dr.set_thread_count(2)
            values = dr.arange(mi.Float, 4096)
            total = float(dr.sum(values * .5 + .25)[0])
            assert abs(total - 4194304) < .1
            scene = mi.cornell_box()
            scene["sensor"]["film"].update(width=64, height=36)
            pixels = np.asarray(mi.render(mi.load_dict(scene), spp=4))
            assert pixels.shape == (36, 64, 3) and np.isfinite(pixels).all() and pixels.max() > pixels.min()
            result = {"stock_vector_sum": total, "stock_cornell_render": "passed", "dimensions": [64, 36]}
        else:
            import windows_smoke
            selected = {"curve": windows_smoke.phase_curve, "app-render": windows_smoke.phase_render}[phase]
            result = selected(root, out)
        result.update(status="passed", expected_llvm=str(llvm), kernel_cache=str(cache), loaded_llvm=loaded_module("LLVM-C.dll"),
                      loaded_msvcp=loaded_module("msvcp140.dll"), loaded_vcruntime=loaded_module("vcruntime140.dll"),
                      loaded_tbb=loaded_module("tbb12.dll"))
    except Exception:
        result = {"status": "failed", "error": traceback.format_exc(), "loaded_llvm": loaded_module("LLVM-C.dll")}
    (out / "result.json").write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, default=str), flush=True)
    return 0 if result["status"] == "passed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--llvm", type=Path, action="append", required=True)
    parser.add_argument("--phase", choices=["stock", "stock-warm", "curve", "app-render"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--kernel-cache", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if args.phase:
        return child(root, args.llvm[0].resolve(), args.phase, args.output, args.kernel_cache)
    evidence = root / "evidence/windows/llvm-comparison"
    evidence.mkdir(parents=True, exist_ok=True)
    report = {"scope": "Explicit LLVM A/B diagnostics; full Windows release checks are separate", "candidates": []}
    for index, llvm in enumerate(args.llvm):
        candidate = {"llvm": str(llvm), "phases": {}}
        for phase in ("stock", "stock-warm", "curve", "app-render"):
            output = evidence / (str(index + 1) + "-" + phase)
            output.mkdir(parents=True, exist_ok=True)
            cache = evidence / (str(index + 1) + "-cache-" + ("stock" if phase == "stock-warm" else phase))
            if phase != "stock-warm" and cache.exists():
                shutil.rmtree(cache)
            command = [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()), "--root", str(root),
                       "--llvm", str(llvm), "--phase", phase, "--output", str(output), "--kernel-cache", str(cache)]
            completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            (output / "stdout.txt").write_text(completed.stdout, encoding="utf-8")
            (output / "stderr.txt").write_text(completed.stderr, encoding="utf-8")
            result_file = output / "result.json"
            result = json.loads(result_file.read_text(encoding="utf-8")) if result_file.is_file() else {"status": "failed", "error": "Native child exited before writing a report"}
            result.update(exit_code=completed.returncode, exit_hex=hex(completed.returncode & 0xFFFFFFFF))
            candidate["phases"][phase] = result
            print("LLVM diagnostic:", llvm, phase, result["status"], result["exit_hex"], flush=True)
            if completed.returncode:
                print(completed.stderr, completed.stdout, flush=True)
        candidate["status"] = "passed" if all(p["status"] == "passed" and p["exit_code"] == 0 for p in candidate["phases"].values()) else "failed"
        report["candidates"].append(candidate)
        (evidence / "comparison.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

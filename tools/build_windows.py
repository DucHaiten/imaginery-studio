#!/usr/bin/env python3
"""Assemble a relocatable Windows x64 app from pinned native distributions.

Run with Python 3.12 in a Visual Studio 2022 x64 developer shell. The generated
bundle includes Python, Node, LLVM, FFmpeg and native Python dependencies.
Installed GPU drivers are discovered at runtime, never replaced by this builder.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.12.10"
NODE_VERSION = "22.14.0"
# First stable LLVM release carrying upstream Windows TLS allocator fix
# e5fe825c. The paired Dr.Jit COFF correction uses this exact SDK's public types.
# Linux retains its separately validated LLVM runtime.
LLVM_VERSION = "22.1.0"
LLVM_SDK_SHA256 = "2dd6a6c990865f98766dec58cce1cbfba48e5affc0098e5b1fff96c2f1d23e81"


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, target, records):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        temporary = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        temporary.replace(target)
    records.append({"url": url, "filename": target.name, "bytes": target.stat().st_size, "sha256": sha(target)})
    return target


def safe_extract(archive, target):
    target = Path(target).resolve()
    with zipfile.ZipFile(archive) as source:
        for item in source.infolist():
            if not (target / item.filename).resolve().is_relative_to(target):
                raise ValueError("Archive contains a path outside its destination")
        source.extractall(target)


def run(command, **kwargs):
    print("Running:", subprocess.list2cmdline([str(item) for item in command]), flush=True)
    return subprocess.run([str(item) for item in command], check=True, **kwargs)


def llvm_windows_sdk(cache, records):
    name = f"clang+llvm-{LLVM_VERSION}-x86_64-pc-windows-msvc.tar.xz"
    sdk_archive = download(f"https://github.com/llvm/llvm-project/releases/download/llvmorg-{LLVM_VERSION}/" + name.replace("+", "%2B"),
                           cache / name, records)
    if sha(sdk_archive) != LLVM_SDK_SHA256:
        raise RuntimeError("Official Windows LLVM SDK SHA256 does not match its pinned release digest")
    sdk = cache / ("llvm-" + LLVM_VERSION + "-sdk")
    sdk.mkdir(parents=True, exist_ok=True)
    # Only headers, shared libraries and license notices are needed. Streaming
    # avoids materializing the multi-GB compiler/tool archive on the CI disk.
    with tarfile.open(sdk_archive, mode="r|xz") as archive:
        for member in archive:
            parts = Path(member.name.replace("\\", "/")).parts
            if len(parts) > 1 and parts[0].startswith("clang+llvm-"):
                parts = parts[1:]
            if not parts or not member.isfile():
                continue
            selected = (parts[0] == "include" or (parts[0] == "bin" and parts[-1].lower().endswith(".dll"))
                        or ("license" in parts[-1].lower() and member.size < 200_000))
            if not selected:
                continue
            target = sdk.joinpath(*parts).resolve()
            if not target.is_relative_to(sdk.resolve()):
                raise ValueError("LLVM SDK contains a path outside its extraction directory")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
    for required in ("bin/LLVM-C.dll", "include/llvm/Config/llvm-config.h", "include/llvm/ExecutionEngine/Orc/RTDyldObjectLinkingLayer.h"):
        if not (sdk / required).is_file():
            raise FileNotFoundError("The official LLVM SDK is missing " + required)
    return sdk


def windows_file_version(path):
    api = ctypes.windll.version
    api.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    api.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
    api.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    api.GetFileVersionInfoW.restype = ctypes.c_int
    api.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint)]
    api.VerQueryValueW.restype = ctypes.c_int
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path), 0, size, data):
        return None
    pointer, length = ctypes.c_void_p(), ctypes.c_uint()
    if not api.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)):
        return None
    words = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32))
    version = (words[2] >> 16, words[2] & 65535, words[3] >> 16, words[3] & 65535)
    translations = []
    if api.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(pointer), ctypes.byref(length)):
        values = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint16))
        translations = [f"{values[i]:04x}{values[i+1]:04x}" for i in range(0, length.value // 2, 2)]
    for key in [*translations, "040904b0", "040904e4"]:
        if api.VerQueryValueW(data, "\\StringFileInfo\\" + key + "\\OriginalFilename", ctypes.byref(pointer), ctypes.byref(length)):
            return {"version": version, "original_filename": ctypes.wstring_at(pointer, length.value).rstrip("\0")}
    return {"version": version, "original_filename": Path(path).name}


def bundle_current_msvc(cache, libraries, python, packages, notices, records):
    # The pinned wheel was built with a newer compiler than windows-2022's
    # installed toolset. Use the official current redistributable, validating
    # each app-local runtime against the actual wheel compiler version.
    config = (packages / "drjit/config.py").read_text(encoding="utf-8")
    match = re.search(r'MSVC (\d+)\.(\d+)\.(\d+)\.(\d+)', config)
    if not match:
        raise RuntimeError("Could not identify the pinned Windows wheel's MSVC version")
    compiler = tuple(map(int, match.groups()))
    # CRT and compiler servicing build numbers can differ within one toolset.
    # The required ABI family is v14.<compiler-minor>, supplied by current redist.
    minimum = (compiler[0] - 5, compiler[1])
    installer = download("https://aka.ms/vc14/vc_redist.x64.exe", cache / "vc_redist.x64.exe", records)
    # Use the supported Microsoft installer on the build host instead of
    # depending on private Burn/CAB payload names. End users receive app-local
    # copies and do not need to install build tools or a system runtime.
    print("Installing official current Microsoft Visual C++ runtime on build host", flush=True)
    installation = subprocess.run([str(installer), "/install", "/quiet", "/norestart", "/log", str(cache / "vc-redist-install.log")], timeout=300)
    if installation.returncode not in (0, 3010, 1638, 0x80070666):
        raise RuntimeError("Microsoft Visual C++ runtime installer failed with code " + str(installation.returncode))
    system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
    found = {}
    redistributable_names = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll",
                            "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll", "concrt140.dll", "vccorlib140.dll", "vcomp140.dll"}
    candidates = [system / name for name in sorted(redistributable_names) if (system / name).is_file()]
    for path in candidates:
        with path.open("rb") as stream:
            if stream.read(2) != b"MZ":
                continue
            stream.seek(60)
            offset = struct.unpack("<I", stream.read(4))[0]
            stream.seek(offset + 4)
            if stream.read(2) != b"\x64\x86":
                continue
        info = windows_file_version(path)
        if not info:
            continue
        name = info["original_filename"].lower()
        if name not in redistributable_names:
            continue
        previous = found.get(name)
        if previous and previous[1]["version"] >= info["version"]:
            continue
        found[name] = (path, info)
    receipt = {"wheel_compiler": ".".join(map(str, compiler)), "minimum_runtime": ".".join(map(str, minimum)),
               "installer_exit_code": installation.returncode, "method": "Official Microsoft redistributable installed on build host; version-checked x64 app-local copies", "files": []}
    discovered = {name: ".".join(map(str, info["version"])) for name, (_, info) in sorted(found.items())}
    print("Microsoft app-local CRT versions:", json.dumps(discovered, sort_keys=True), flush=True)
    (cache / "msvc-runtime-discovery.json").write_text(json.dumps({**receipt, "discovered": discovered}, indent=2) + "\n", encoding="utf-8")
    for required in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        if required not in found or found[required][1]["version"][:2] < minimum:
            raise RuntimeError("Microsoft redistributable is older than the renderer wheel: " + required + "; required " + str(minimum) + "; discovered " + json.dumps(discovered, sort_keys=True))
    for name, (path, info) in sorted(found.items()):
        # EXE-directory DLLs are loaded before PATH. Replace Python's older
        # bundled CRT too so a process cannot mix old VCRUNTIME and new MSVCP.
        for destination in (libraries, python):
            shutil.copy2(path, destination / name)
        receipt["files"].append({"name": name, "version": ".".join(map(str, info["version"])), "sha256": sha(path)})
    (notices / "MSVC-runtime-origin.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def copy_source(destination):
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules", ".git", "*.so", "*.dll", "*.pyd")
    for folder in ("app", "vendor", "assets", "projects", "docs", "tools", "tests", "governance"):
        if (ROOT / folder).is_dir():
            shutil.copytree(ROOT / folder, destination / folder, dirs_exist_ok=True, ignore=ignore)
    for folder in ("sources", "licenses"):
        if (ROOT / "runtime" / folder).is_dir():
            shutil.copytree(ROOT / "runtime" / folder, destination / "runtime" / folder, dirs_exist_ok=True, ignore=ignore)
    for name in ("launch.py", "run-studio.cmd", "run-studio.ps1", "start-agent-mcp.cmd", "setup-windows.ps1",
                 "requirements-runtime.txt", "requirements-build-windows.txt", "README.md"):
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, destination / name)


def merge_content(content_zip, destination, cache):
    destination = destination.resolve()
    seen = set()
    with zipfile.ZipFile(content_zip) as source:
        for item in source.infolist():
            parts = Path(item.filename).parts
            if parts and parts[0] not in {"assets", "projects"}:
                parts = parts[1:]
            if not parts or parts[0] not in {"assets", "projects"}:
                continue
            target = destination.joinpath(*parts).resolve()
            if not target.is_relative_to(destination):
                raise ValueError("Content archive contains a path outside the package")
            seen.add(parts[0])
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(item) as stream, target.open("wb") as output:
                    shutil.copyfileobj(stream, output)
    if seen != {"assets", "projects"}:
        raise RuntimeError("Content ZIP must include both assets/ and projects/")


def create_welcome(destination):
    sys.path.insert(0, str(ROOT / "app"))
    from imaginery.store import ProjectStore, empty_project
    source = empty_project("Welcome to Imaginery Studio")
    source["camera"].update(position=[3, -5, 2.5], target=[0, 0, .6], fov=42)
    source["render"].update(width=640, height=360, spp=16, batch_spp=4, backend="auto", device="auto")
    store = ProjectStore.create(destination / "projects/00_welcome", source=source)
    store.execute("entity.add", {"entity": {"id": "floor", "kind": "rectangle", "params": {"size": [12, 12]}}})
    store.execute("material.add", {"material": {"id": "copper", "type": "principled", "base_color": [.6, .19, .07], "metallic": .85, "roughness": .23}})
    store.execute("entity.add", {"entity": {"id": "subject", "kind": "sphere", "material": "copper", "position": [0, 0, .65], "params": {"radius": .65}}})
    store.execute("light.add", {"light": {"id": "softbox", "position": [-1.5, -2, 4], "rotation": [180, 0, 0], "size": [3, 3], "intensity": 14}})


def assemble(destination, cache, content_zip=None, remove_content_after_extract=False):
    if os.name != "nt" or sys.maxsize < 4_000_000_000 or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build host must be Windows x64 with Python 3.12")
    if not shutil.which("cl"):
        raise RuntimeError("Run setup-windows.ps1 to initialize the Visual Studio 2022 x64 build tools")
    destination, cache = destination.resolve(), cache.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    if destination != ROOT:
        copy_source(destination)
    records = []
    runtime = destination / "runtime"
    python = runtime / "cpython"
    binaries, libraries, packages = runtime / "bin", runtime / "lib", runtime / "python"
    for folder in (python, binaries, libraries, packages):
        folder.mkdir(parents=True, exist_ok=True)

    archive = download(f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip",
                       cache / f"python-{PYTHON_VERSION}-embed-amd64.zip", records)
    safe_extract(archive, python)
    # The embedded distribution ignores PYTHONPATH. Explicit relative paths also
    # make all `python -m imaginery.*` workers relocatable with the same packages.
    (python / "python312._pth").write_text("python312.zip\n.\n../python\n../../app\nimport site\n", encoding="utf-8")
    pip_report = runtime / "WINDOWS_PIP_INSTALL.json"
    run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
         "--upgrade", "--target", packages, "--report", pip_report, "-r", ROOT / "requirements-runtime.txt"])
    run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", ROOT / "requirements-build-windows.txt"])

    node_name = f"node-v{NODE_VERSION}-win-x64.zip"
    node = download(f"https://nodejs.org/dist/v{NODE_VERSION}/{node_name}", cache / node_name, records)
    sums = download(f"https://nodejs.org/dist/v{NODE_VERSION}/SHASUMS256.txt", cache / f"node-{NODE_VERSION}-SHASUMS256.txt", records)
    expected = next(line.split()[0] for line in sums.read_text().splitlines() if line.split()[-1] == node_name)
    if sha(node) != expected:
        raise RuntimeError("Node archive SHA256 does not match the upstream checksum")
    safe_extract(node, cache / "node")
    node_root = cache / "node" / f"node-v{NODE_VERSION}-win-x64"
    shutil.copy2(node_root / "node.exe", binaries / "node.exe")
    notices = runtime / "licenses/windows"
    notices.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "LICENSE.txt"):
        if (node_root / name).is_file():
            shutil.copy2(node_root / name, notices / "Node-LICENSE.txt")

    fonts = destination / "assets/fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    font_zip = download("https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.zip",
                        cache / "dejavu-fonts-ttf-2.37.zip", records)
    with zipfile.ZipFile(font_zip) as archive:
        for member in archive.infolist():
            name = Path(member.filename).name
            if name.startswith("DejaVuSans") and name.endswith(".ttf"):
                (fonts / name).write_bytes(archive.read(member))
            elif name == "LICENSE":
                (fonts / "DejaVu-LICENSE.txt").write_bytes(archive.read(member))

    llvm_sdk = llvm_windows_sdk(cache, records)
    shutil.copy2(llvm_sdk / "bin/LLVM-C.dll", libraries / "LLVM-C.dll")
    for candidate in llvm_sdk.rglob("*LICENSE*"):
        if candidate.is_file() and candidate.stat().st_size < 200_000:
            shutil.copy2(candidate, notices / ("LLVM-" + candidate.name))

    import imageio_ffmpeg
    ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe())
    shutil.copy2(ffmpeg, binaries / "ffmpeg.exe")
    version = subprocess.run([str(binaries / "ffmpeg.exe"), "-version"], capture_output=True, text=True, check=True).stdout
    (notices / "FFmpeg-build.txt").write_text(version, encoding="utf-8")
    records.append({"package": "imageio-ffmpeg", "version": "0.6.0", "binary": "runtime/bin/ffmpeg.exe",
                    "sha256": sha(binaries / "ffmpeg.exe"), "upstream": "https://github.com/imageio/imageio-ffmpeg",
                    "source_build": "https://github.com/imageio/imageio-binaries/tree/master/ffmpeg"})
    shutil.copy2(python / "LICENSE.txt", notices / "Python-LICENSE.txt")

    msvc = bundle_current_msvc(cache, libraries, python, packages, notices, records)

    from build_drjit_windows import build_core
    drjit_core = build_core(destination, cache / "drjit-windows", llvm_sdk)

    if content_zip:
        merge_content(content_zip, destination, cache)
        records.append({"content_archive": Path(content_zip).name, "sha256": sha(content_zip)})
        if remove_content_after_extract:
            Path(content_zip).unlink()
    create_welcome(destination)
    from build_native_curve_portable import build_plugin
    native = build_plugin(destination, cache / "native-curve")
    build = {"schema_version": 1, "version": "0.2.0", "platform": "Windows x64", "minimum_os": "Windows 10 x64",
             "python": PYTHON_VERSION, "node": NODE_VERSION, "llvm": LLVM_VERSION, "downloads": records,
             "msvc_runtime": msvc,
             "drjit_windows_core": drjit_core,
             "native_curve_sha256": native["sha256"], "native_curve_variants": native["variants"],
             "content_included": bool(content_zip), "built_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "hardware_validation": {"windows_cpu": "pending smoke test", "gpu": "requires target-device test"},
             "source_commit": os.environ.get("GITHUB_SHA"), "workflow_run": os.environ.get("GITHUB_RUN_ID")}
    (runtime / "WINDOWS_BUILD.json").write_text(json.dumps(build, indent=2) + "\n", encoding="utf-8")
    return destination


class SplitZipWriter(io.RawIOBase):
    """An unseekable ZIP stream, split without keeping a duplicate full archive."""
    def __init__(self, target, limit=1_500_000_000):
        self.target, self.limit = target, limit
        self.parts, self.stream, self.total, self.part_bytes = [], None, 0, 0
        self.digest = hashlib.sha256()

    def writable(self):
        return True

    def seekable(self):
        return False

    def tell(self):
        return self.total

    def write(self, data):
        size = len(data)
        self.digest.update(data)
        view = memoryview(data)
        while view:
            if self.stream is None or self.part_bytes == self.limit:
                if self.stream is not None:
                    self.stream.close()
                path = self.target.with_name(self.target.name + ".part" + str(len(self.parts) + 1).zfill(3))
                self.parts.append(path)
                self.stream, self.part_bytes = path.open("wb"), 0
            count = min(len(view), self.limit - self.part_bytes)
            self.stream.write(view[:count])
            self.part_bytes += count
            self.total += count
            view = view[count:]
        return size

    def flush(self):
        if self.stream is not None and not self.stream.closed:
            self.stream.flush()

    def close(self):
        if self.stream is not None:
            self.stream.close()
        super().close()


def make_archive(destination, target, part_bytes=1_500_000_000):
    destination, target = destination.resolve(), target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    for old in target.parent.glob(target.name + ".part[0-9][0-9][0-9]"):
        old.unlink()
    with SplitZipWriter(target, part_bytes) as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
            for path in sorted(destination.rglob("*")):
                relative = path.relative_to(destination)
                native_test_cache = (relative.parts[:3] == ("evidence", "windows", "kernel-cache") or
                    (relative.parts[:3] == ("evidence", "windows", "llvm-comparison") and any("cache" in part for part in relative.parts[3:])))
                if (path.is_file() and not {"__pycache__", ".pytest_cache"}.intersection(path.parts)
                        and path.suffix not in {".pyc", ".pyo"} and not native_test_cache):
                    archive.write(path, "Imaginery-Studio/" + relative.as_posix())
        digest, parts = stream.digest.hexdigest(), stream.parts
    if len(parts) == 1:
        parts[0].replace(target)
    else:
        target.unlink(missing_ok=True)
        shutil.copy2(ROOT / "tools/Restore-Windows.ps1", target.parent / "Restore-Windows.ps1")
        shutil.copy2(ROOT / "tools/Restore-Windows.cmd", target.parent / "Restore-Windows.cmd")
    target.with_suffix(target.suffix + ".sha256").write_text(digest + "  " + target.name + "\n", encoding="utf-8")
    from verify_split_zip import verify_archive
    verification = verify_archive(target)
    target.with_suffix(target.suffix + ".integrity.json").write_text(json.dumps(verification, indent=2) + "\n", encoding="utf-8")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / "build/windows/Imaginery-Studio")
    parser.add_argument("--cache", type=Path, default=ROOT / "build/windows-cache")
    parser.add_argument("--content-zip", type=Path)
    parser.add_argument("--remove-content-after-extract", action="store_true", help="CI disk conservation; delete the supplied content ZIP only after extraction")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--in-place", action="store_true")
    parser.add_argument("--skip-smoke", action="store_true", help="Build only; resulting package is explicitly unverified")
    args = parser.parse_args()
    destination = assemble(ROOT if args.in_place else args.destination, args.cache, args.content_zip, args.remove_content_after_extract)
    if os.environ.get("IMAGINERY_WINDOWS_DIAGNOSTICS") == "1":
        diagnostic_evidence = destination / "evidence/windows/llvm-comparison"
        diagnostic_evidence.mkdir(parents=True, exist_ok=True)
        (diagnostic_evidence / "comparison-inputs.json").write_text(json.dumps({"llvm_version": LLVM_VERSION,
            "bundled_llvm_sha256": sha(destination / "runtime/lib/LLVM-C.dll"),
            "scope": "Pinned corrected runtime with fresh and warm object caches; previous LLVM18/19 A/B is retained in run6 evidence"}, indent=2) + "\n", encoding="utf-8")
        run([destination / "runtime/cpython/python.exe", "-I", "-X", "utf8", destination / "tools/windows_native_diagnostics.py",
             "--root", destination, "--llvm", destination / "runtime/lib/LLVM-C.dll"])
    if not args.skip_smoke:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("IMAGINERY_", "DRJIT_", "QT_"))}
        env.update(IMAGINERY_ROOT=str(destination), QT_QPA_PLATFORM="offscreen", IMAGINERY_RENDER_THREADS="2")
        run([destination / "runtime/cpython/python.exe", "-I", "-X", "utf8", destination / "tools/windows_smoke.py", "--root", destination], env=env, cwd=destination)
    if args.archive:
        print(make_archive(destination, args.archive))


if __name__ == "__main__":
    main()

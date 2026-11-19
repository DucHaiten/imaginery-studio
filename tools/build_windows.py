#!/usr/bin/env python3
"""Assemble a relocatable Windows x64 app from pinned native distributions.

Run with Python 3.12 in a Visual Studio 2022 x64 developer shell. The generated
bundle includes Python, Node, LLVM, FFmpeg and native Python dependencies.
Installed GPU drivers are discovered at runtime, never replaced by this builder.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.12.10"
NODE_VERSION = "22.14.0"
# Match the Windows runtime used to build/test the pinned Dr.Jit wheel.
# Linux keeps its own LLVM19 distribution; this is a Windows DLL compatibility
# choice, not a different renderer or scene-quality setting.
LLVM_VERSION = "18.1.8"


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

    llvm = download(f"https://github.com/llvm/llvm-project/releases/download/llvmorg-{LLVM_VERSION}/LLVM-{LLVM_VERSION}-win64.exe",
                    cache / f"LLVM-{LLVM_VERSION}-win64.exe", records)
    sevenzip = shutil.which("7z") or str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "7-Zip/7z.exe")
    if not Path(sevenzip).is_file():
        raise FileNotFoundError("7-Zip is required on the build host to extract the LLVM distribution")
    run([sevenzip, "x", "-y", "-o" + str(cache / "llvm"), llvm], stdout=subprocess.DEVNULL)
    llvm_dll = next((cache / "llvm").rglob("LLVM-C.dll"), None)
    if not llvm_dll:
        raise FileNotFoundError("Official LLVM distribution does not contain LLVM-C.dll")
    shutil.copy2(llvm_dll, libraries / "LLVM-C.dll")
    for candidate in (cache / "llvm").rglob("*LICENSE*"):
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

    # Python embeds vcruntime but renderer DLLs also need msvcp140 and friends.
    # Copy the official app-local Visual C++ redistributable, not a system DLL.
    redist = os.environ.get("VCToolsRedistDir")
    if not redist:
        raise RuntimeError("VCToolsRedistDir is missing from the Visual Studio developer environment")
    crt_dirs = list((Path(redist) / "x64").glob("Microsoft.VC*.CRT"))
    if not crt_dirs:
        raise FileNotFoundError("Visual C++ x64 app-local redistributable was not found")
    for dll in sorted(crt_dirs[-1].glob("*.dll")):
        shutil.copy2(dll, libraries / dll.name)
    for license_file in Path(redist).glob("**/license*.txt"):
        shutil.copy2(license_file, notices / ("MSVC-" + license_file.name))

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
                if path.is_file() and "__pycache__" not in path.parts:
                    archive.write(path, "Imaginery-Studio/" + path.relative_to(destination).as_posix())
        digest, parts = stream.digest.hexdigest(), stream.parts
    if len(parts) == 1:
        parts[0].replace(target)
    else:
        target.unlink(missing_ok=True)
        shutil.copy2(ROOT / "tools/Restore-Windows.ps1", target.parent / "Restore-Windows.ps1")
    target.with_suffix(target.suffix + ".sha256").write_text(digest + "  " + target.name + "\n", encoding="utf-8")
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
    if not args.skip_smoke:
        env = dict(os.environ, IMAGINERY_ROOT=str(destination), QT_QPA_PLATFORM="offscreen", IMAGINERY_RENDER_THREADS="2")
        run([destination / "runtime/cpython/python.exe", "-I", "-X", "utf8", destination / "tools/windows_smoke.py", "--root", destination], env=env, cwd=destination)
    if args.archive:
        print(make_archive(destination, args.archive))


if __name__ == "__main__":
    main()

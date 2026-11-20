#!/usr/bin/env python3
"""Package a versioned application overlay without copying runtimes or projects."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def runtime_dependencies_by_platform(dependencies):
    """Exact pins of the already shipped v0.2.0 bundles, not new installs."""
    if dependencies.get("pycparser") != "3.12":
        raise RuntimeError("The v0.2.0 Windows baseline requires pycparser 3.12")
    return {"Windows": dict(dependencies), "Linux": dict(dependencies, pycparser="3.0")}


def build(source, output, source_commit=None):
    from install_application_update import ALLOWED_ROOT, safe_path, app_version, validate_update_version
    version = app_version(source)
    version_parts = validate_update_version(version)
    archive_name = f"Imaginery_Studio_Application_Update_v{version}.zip"
    update_guide = source / f"docs/APPLICATION_UPDATE_v{version}.md"
    if not update_guide.is_file():
        raise FileNotFoundError("Versioned application update guide is missing: " + str(update_guide))
    if source_commit is not None and not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("Source commit must be a full 40-character Git SHA")
    dependencies = {}
    for line in (source / "requirements-runtime.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s;]+)", line)
            if not match:
                raise RuntimeError("Runtime requirements must remain exact pins: " + line)
            dependencies[match.group(1).lower().replace("_", "-")] = match.group(2)
    output.mkdir(parents=True, exist_ok=True)
    archive_path = output / archive_name
    if archive_path.exists():
        raise FileExistsError("Use a fresh output directory; update archive already exists")
    stage = Path(tempfile.mkdtemp(prefix="application-update-", dir=output))
    payload = stage / "payload"
    selected = []
    for directory in ("app", "docs", "tools", "tests"):
        for path in sorted((source / directory).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
                continue
            if path.is_symlink():
                raise ValueError("Source contains a symlink: " + str(path))
            selected.append(path)
    for relative in sorted(ALLOWED_ROOT - {"APPLICATION_RELEASE.json"}):
        path = source / relative
        if path.is_file():
            selected.append(path)
    source_files = []
    for path in sorted(selected):
        relative = path.relative_to(source).as_posix()
        target = safe_path(payload, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        if path.suffix == ".sh":
            target.chmod(target.stat().st_mode | 0o111)
        source_files.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256(path)})
    code_hash = hashlib.sha256(json.dumps(source_files, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    application = {"schema_version": 1, "application_version": version, "source_commit": source_commit,
                   "application_payload_sha256": code_hash,
                   "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "runtime_baseline": "0.2.0", "runtime_rebuilt": False, "runtime_files_replaced": 0,
                   "platforms": ["Windows x64", "Linux x86_64"],
                   "renderer_backends_preserved": ["mitsuba_cpu", "mitsuba_cuda", "luxcore_cpu", "luxcore_opencl"],
                   "runtime_build_record": "Existing runtime/WINDOWS_BUILD.json or Linux runtime manifests remain the baseline record.",
                   "gpu_hardware_revalidated_by_this_package": False,
                   "validation": "Validation receipts are separate evidence attached to this release; packaging does not mark tests passed."}
    (payload / "APPLICATION_RELEASE.json").write_text(json.dumps(application, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    files = [{"path": path.relative_to(payload).as_posix(), "bytes": path.stat().st_size,
              "sha256": sha256(path), "mode": 0o755 if path.suffix == ".sh" else 0o644}
             for path in sorted(payload.rglob("*")) if path.is_file()]
    manifest = {"schema_version": 2, "kind": "application-only", "version": version,
                "source_commit": source_commit, "application_payload_sha256": code_hash,
                "compatible_application_versions": ["0.2.0"] + [f"0.3.{patch}" for patch in range(version_parts[2] + 1)],
                "runtime_baseline": "0.2.0", "runtime_dependencies": dependencies,
                "runtime_dependencies_by_platform": runtime_dependencies_by_platform(dependencies),
                "runtime_files_replaced": 0, "project_and_asset_files_replaced": 0,
                "files": files}
    (stage / "UPDATE_MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name in ("install_application_update.py", "Install-Application-Update.cmd", "Install-Application-Update.ps1", "install-application-update.sh"):
        shutil.copy2(source / "tools" / name, stage / name)
    (stage / "install-application-update.sh").chmod(0o755)
    shutil.copy2(update_guide, stage / "README_UPDATE.md")
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(stage).as_posix())
    with zipfile.ZipFile(archive_path) as archive:
        bad = archive.testzip()
        if bad:
            raise RuntimeError("Update ZIP CRC failed: " + bad)
        for item in files:
            data = archive.read("payload/" + item["path"])
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise RuntimeError("Update ZIP content hash failed: " + item["path"])
    for item in source_files:
        if sha256(source / item["path"]) != item["sha256"]:
            raise RuntimeError("Source changed during packaging: " + item["path"])
    digest = sha256(archive_path)
    archive_path.with_suffix(".zip.sha256").write_text(digest + "  " + archive_name + "\n", encoding="utf-8")
    report = {"schema_version": 1, "status": "packaged_and_integrity_verified", "version": version,
              "source_commit": source_commit, "archive": str(archive_path), "archive_bytes": archive_path.stat().st_size,
              "archive_sha256": digest, "stage": str(stage), "payload_files": len(files),
              "payload_bytes": sum(item["bytes"] for item in files), "application_payload_sha256": code_hash,
              "zip_crc_verified": True, "payload_hashes_verified": True, "source_unchanged": True,
              "runtime_files_replaced": 0, "project_and_asset_files_replaced": 0}
    (output / "APPLICATION_UPDATE_PACKAGE.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-commit", default=os.environ.get("GITHUB_SHA"))
    args = parser.parse_args()
    print(json.dumps(build(args.source_root.resolve(), args.output_dir.resolve(), args.source_commit), indent=2))


if __name__ == "__main__":
    main()

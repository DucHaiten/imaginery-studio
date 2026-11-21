#!/usr/bin/env python3
"""Install or roll back an application-only update using the existing runtime."""
from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import sys
import tempfile
import uuid

STATE = ".imaginery-app-updates"
ALLOWED_FOLDERS = {"app", "docs", "tools", "tests"}
ALLOWED_ROOT = {"APPLICATION_RELEASE.json", "README.md", "launch.py", "run-studio.sh",
                "run-studio.cmd", "run-studio.ps1", "start-agent-mcp.sh",
                "start-agent-mcp.cmd", "requirements-runtime.txt"}


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_path(root, relative, *, payload=True):
    if not isinstance(relative, str) or "\\" in relative or ":" in relative:
        raise ValueError("Invalid update path: " + str(relative))
    parts = PurePosixPath(relative).parts
    if (not parts or PurePosixPath(relative).is_absolute() or
            any(part in {".", "..", ""} for part in parts)):
        raise ValueError("Invalid update path: " + relative)
    if payload and not ((len(parts) == 1 and relative in ALLOWED_ROOT) or
                        (len(parts) > 1 and parts[0] in ALLOWED_FOLDERS)):
        raise ValueError("Application update cannot replace this path: " + relative)
    result = root.joinpath(*parts)
    cursor = result
    while cursor != root:
        if cursor.is_symlink() or (hasattr(cursor, "is_junction") and cursor.is_junction()):
            raise ValueError("Update path contains a link or junction: " + relative)
        cursor = cursor.parent
    if result.exists() and not result.is_file():
        raise ValueError("Update destination is not a regular file: " + relative)
    return result


def atomic_copy(source, target, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".imaginery-update-", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as output, Path(source).open("rb") as stream:
            shutil.copyfileobj(stream, output, 1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(mode & 0o777)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def update_lock(root):
    state = root / STATE
    if state.is_symlink() or (hasattr(state, "is_junction") and state.is_junction()):
        raise RuntimeError("Application update state cannot be a link or junction")
    state.mkdir(exist_ok=True)
    with (state / "install.lock").open("a+b") as stream:
        stream.seek(0)
        if not stream.read(1):
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def app_version(root):
    source = (root / "app/imaginery/__init__.py").read_text(encoding="utf-8")
    match = re.search(r'(?m)^__version__\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]', source)
    if not match:
        raise RuntimeError("Existing application version is missing")
    return match.group(1)


def validate_interpreter(root):
    windows = sys.platform == "win32"
    if not (windows or sys.platform.startswith("linux")) or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("This application update requires Windows x64 or Linux x86-64")
    executable = root / ("runtime/cpython/python.exe" if windows else "runtime/cpython/bin/python3.12")
    if sys.version_info[:2] != (3, 12) or Path(sys.executable).resolve() != executable.resolve():
        raise RuntimeError("Run this updater through its launcher using this Studio's bundled Python 3.12")
    return windows


def validate_dependency_versions(manifest, versions, system):
    """Validate the exact existing bundle for the selected operating system."""
    platforms = manifest.get("runtime_dependencies_by_platform", {})
    expected = platforms.get(system)
    if not isinstance(expected, dict) or not expected:
        raise RuntimeError("Package does not declare validated runtime pins for " + system)
    for package, version in expected.items():
        actual = versions.get(package.lower().replace("_", "-"))
        if actual != version:
            raise RuntimeError(f"Existing {system} runtime requires {package} {version}; found {actual}")
    return dict(expected)


def validate_base(root, manifest):
    windows = validate_interpreter(root)
    version = app_version(root)
    if version not in manifest["compatible_application_versions"]:
        raise RuntimeError("Unsupported existing application version: " + version)
    required = ["launch.py", "runtime/native/CURVE_PLUGIN.json",
                "runtime/lib/LLVM-C.dll" if windows else "runtime/lib/libLLVM.so.19.1"]
    for relative in required:
        if not safe_path(root, relative, payload=False).is_file():
            raise RuntimeError("Existing runtime is incomplete: " + relative)
    versions = {d.metadata["Name"].lower().replace("_", "-"): d.version
                for d in importlib.metadata.distributions(path=[str(root / "runtime/python")])}
    expected = validate_dependency_versions(manifest, versions, "Windows" if windows else "Linux")
    curve_path = root / "runtime/native/CURVE_PLUGIN.json"
    curve = json.loads(curve_path.read_text(encoding="utf-8"))
    binary = safe_path(root, curve["binary"], payload=False)
    expected_suffix = ".dll" if windows else ".so"
    if (binary.suffix.lower() != expected_suffix or not binary.is_file() or
            sha256(binary) != curve["sha256"] or
            not {"llvm_ad_rgb", "cuda_ad_rgb"}.issubset(curve.get("variants", []))):
        raise RuntimeError("Existing CPU/CUDA curve plugin does not match the v0.2 runtime manifest")
    identity = {"platform": platform.system(), "application_version_before": version,
                "python": platform.python_version(), "runtime_dependencies": versions,
                "validated_runtime_pins": expected,
                "curve_manifest_sha256": sha256(curve_path), "curve_binary_sha256": sha256(binary)}
    if windows:
        overlay = manifest.get("application_native_core")
        if (not isinstance(overlay, dict) or overlay.get("installation_mode") != "application_overlay" or
                overlay.get("llvm_context_ownership") != "drjit" or overlay.get("llvm_global_context_used") is not False):
            raise RuntimeError("This Windows update requires its application-owned LLVM context core")
        build_path = root / "runtime/WINDOWS_BUILD.json"
        build = json.loads(build_path.read_text(encoding="utf-8"))
        if build.get("version") != "0.2.0" or build.get("hardware_validation", {}).get("windows_cpu") != "passed":
            raise RuntimeError("Expected the validated v0.2.0 Windows runtime")
        drjit_path = root / "runtime/native/DRJIT_WINDOWS.json"
        drjit = json.loads(drjit_path.read_text(encoding="utf-8"))
        llvm = root / "runtime/lib/LLVM-C.dll"
        if sha256(llvm) != drjit["llvm"]["dll_sha256"]:
            raise RuntimeError("Existing Windows LLVM identity does not match its manifest")
        for entry in drjit["dlls"]:
            dll = safe_path(root, "runtime/python/drjit/" + entry["name"], payload=False)
            if sha256(dll) != entry["sha256"]:
                raise RuntimeError("Existing Windows Dr.Jit identity mismatch: " + entry["name"])
        if sha256(llvm) != overlay["llvm"]["dll_sha256"]:
            raise RuntimeError("Application native overlay requires a different LLVM baseline")
        for entry in overlay["dlls"]:
            if entry.get("name") not in {"drjit-core.dll", "nanothread.dll"}:
                raise RuntimeError("Unexpected application native overlay DLL")
            dll = root / "runtime/python/drjit" / entry["name"]
            if sha256(dll) != entry["original_sha256"]:
                raise RuntimeError("Application native overlay requires a different baseline core: " + entry["name"])
        identity.update(windows_build_sha256=sha256(build_path), drjit_manifest_sha256=sha256(drjit_path),
                        baseline_runtime_source_commit=build.get("source_commit"))
    return identity


def validate_package(package):
    manifest_path = package / "UPDATE_MANIFEST.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 2 or manifest.get("kind") != "application-only":
        raise RuntimeError("Unsupported application update manifest")
    if manifest.get("version") != "0.4.0" or manifest.get("runtime_files_replaced") != 0:
        raise RuntimeError("This installer requires an application-only v0.4.0 package")
    paths = [item["path"] for item in manifest["files"]]
    if len({p.casefold() for p in paths}) != len(paths):
        raise RuntimeError("Duplicate or case-colliding update paths")
    if not {"app/imaginery/__init__.py", "APPLICATION_RELEASE.json"}.issubset(paths):
        raise RuntimeError("Application version and release identity are required in the payload")
    for item in manifest["files"]:
        source = safe_path(package / "payload", item["path"])
        if not source.is_file() or source.stat().st_size != item["bytes"] or sha256(source) != item["sha256"]:
            raise RuntimeError("Payload checksum failed: " + item["path"])
    if app_version(package / "payload") != manifest["version"]:
        raise RuntimeError("Payload application version does not match the update manifest")
    application = json.loads((package / "payload/APPLICATION_RELEASE.json").read_text(encoding="utf-8"))
    if application.get("application_version") != manifest["version"] or application.get("source_commit") != manifest.get("source_commit"):
        raise RuntimeError("Payload release identity does not match the update manifest")
    if (application.get("application_payload_sha256") != manifest.get("application_payload_sha256") or
            application.get("application_native_core") != manifest.get("application_native_core")):
        raise RuntimeError("Payload implementation identity does not match the update manifest")
    overlay = manifest.get("application_native_core")
    if overlay:
        native_path = safe_path(package / "payload", overlay["manifest_path"])
        if sha256(native_path) != overlay["manifest_sha256"]:
            raise RuntimeError("Application native core receipt does not match its payload identity")
    return manifest


def restore_files(root, backup, records, *, partial=False, check_current=True):
    for record in records:
        target = safe_path(root, record["path"])
        if check_current:
            actual = sha256(target) if target.is_file() else None
            accepted = {record["installed_sha256"]}
            if partial:
                accepted.add(record.get("previous_sha256"))
            if actual not in accepted:
                raise RuntimeError("File changed after update; rollback stopped: " + record["path"])
        if record["existed"] and sha256(backup / "files" / record["path"]) != record["previous_sha256"]:
            raise RuntimeError("Backup checksum failed: " + record["path"])
    for record in reversed(records):
        target = safe_path(root, record["path"])
        if record["existed"]:
            atomic_copy(backup / "files" / record["path"], target, record["previous_mode"])
        else:
            target.unlink(missing_ok=True)


def install(root, package, manifest, runtime_identity):
    state = root / STATE
    active = state / "active.json"
    if active.exists():
        raise RuntimeError("An interrupted update exists. Run --rollback before installing again")
    required_space = 64 * 1024 * 1024
    for item in manifest["files"]:
        target = safe_path(root, item["path"])
        required_space += item["bytes"] + (target.stat().st_size if target.is_file() else 0)
    if shutil.disk_usage(root).free < required_space:
        raise RuntimeError("Insufficient free space for the update and its backup")
    current = state / "current.json"
    previous_current = json.loads(current.read_text(encoding="utf-8")) if current.is_file() else None
    identifier = manifest["version"] + "-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    backup = state / "backups" / identifier
    backup.mkdir(parents=True)
    receipt = {"schema_version": 2, "id": identifier, "version": manifest["version"],
               "status": "installing", "manifest_sha256": sha256(package / "UPDATE_MANIFEST.json"),
               "runtime_identity": runtime_identity, "previous_current": previous_current,
               "runtime_files_replaced": 0, "project_and_asset_files_replaced": 0, "files": []}
    atomic_json(backup / "receipt.json", receipt)
    atomic_json(active, {"id": identifier})
    try:
        for item in manifest["files"]:
            target = safe_path(root, item["path"])
            record = {"path": item["path"], "installed_sha256": item["sha256"], "existed": target.is_file()}
            if record["existed"]:
                record.update(previous_sha256=sha256(target), previous_mode=target.stat().st_mode & 0o777)
                atomic_copy(target, backup / "files" / item["path"], record["previous_mode"])
            receipt["files"].append(record)
            atomic_json(backup / "receipt.json", receipt)
            atomic_copy(package / "payload" / item["path"], target, item["mode"])
        receipt["status"] = "installed"
        atomic_json(backup / "receipt.json", receipt)
        atomic_json(current, {"id": identifier, "version": manifest["version"]})
        active.unlink()
    except BaseException:
        restore_files(root, backup, receipt["files"], check_current=False)
        receipt["status"] = "installation_failed_and_restored"
        atomic_json(backup / "receipt.json", receipt)
        if previous_current is None:
            current.unlink(missing_ok=True)
        else:
            atomic_json(current, previous_current)
        active.unlink(missing_ok=True)
        raise
    return {"status": "installed", "version": manifest["version"], "files": len(receipt["files"]),
            "receipt": str(backup / "receipt.json"), "runtime_files_replaced": 0,
            "project_and_asset_files_replaced": 0}


def rollback(root):
    state = root / STATE
    active, current = state / "active.json", state / "current.json"
    pointer_file = active if active.is_file() else current
    if not pointer_file.is_file():
        raise RuntimeError("No application update receipt was found")
    pointer = json.loads(pointer_file.read_text(encoding="utf-8"))
    identifier = pointer["id"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", identifier):
        raise RuntimeError("Invalid update receipt identifier")
    backup = state / "backups" / identifier
    receipt = json.loads((backup / "receipt.json").read_text(encoding="utf-8"))
    restore_files(root, backup, receipt["files"], partial=active.is_file())
    receipt["status"] = "rolled_back"
    atomic_json(backup / "receipt.json", receipt)
    if receipt["previous_current"] is None:
        current.unlink(missing_ok=True)
    else:
        atomic_json(current, receipt["previous_current"])
    active.unlink(missing_ok=True)
    return {"status": "rolled_back", "id": identifier, "files": len(receipt["files"]),
            "runtime_files_replaced": 0, "project_and_asset_files_replaced": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("studio", type=Path)
    parser.add_argument("--package", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.rollback and args.check_only:
        parser.error("--rollback and --check-only are mutually exclusive")
    root, package = args.studio.resolve(), args.package.resolve()
    if args.rollback:
        validate_interpreter(root)
        with update_lock(root):
            result = rollback(root)
    else:
        manifest = validate_package(package)
        identity = validate_base(root, manifest)
    if args.check_only:
        for item in manifest["files"]:
            safe_path(root, item["path"])
        result = {"status": "ready", "version": manifest["version"], "runtime": identity,
                  "files": len(manifest["files"]), "files_changed": 0}
    elif not args.rollback:
        with update_lock(root):
            result = install(root, package, manifest, identity)
    if args.report:
        atomic_json(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("Imaginery application update: " + str(exc), file=sys.stderr)
        raise SystemExit(1)

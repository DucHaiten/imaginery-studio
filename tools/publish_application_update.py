#!/usr/bin/env python3
"""Attach a validated application overlay and evidence to a new draft release."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import zipfile


def gh(*args, check=True):
    result = subprocess.run(["gh", *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--notes", type=Path, default=Path("docs/RELEASE_v0.4.0.md"))
    args = parser.parse_args()
    repository, commit = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if repository != "DucHaiten/imaginery-studio" or os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Draft publication requires the authorized repository's main branch")
    report = json.loads(args.validation.read_text(encoding="utf-8"))
    application = report.get("application_release", {})
    if (report.get("status") != "passed" or application.get("source_commit") != commit or
            application.get("application_version") != "0.4.0" or
            report.get("checks", {}).get("runtime_before", {}).get("status") != "unchanged" or
            report.get("checks", {}).get("runtime_after", {}).get("status") != "unchanged"):
        raise RuntimeError("Exact-source Windows application validation is required")
    package_report = json.loads((args.dist / "APPLICATION_UPDATE_PACKAGE.json").read_text(encoding="utf-8"))
    archive = args.dist / "Imaginery_Studio_Application_Update_v0.4.0.zip"
    if (package_report.get("source_commit") != commit or sha256(archive) != package_report.get("archive_sha256") or
            package_report.get("application_payload_sha256") != application.get("application_payload_sha256")):
        raise RuntimeError("Update package identity does not match the tested source")
    with zipfile.ZipFile(archive) as stream:
        if stream.testzip():
            raise RuntimeError("Update ZIP CRC failed")
        manifest = json.loads(stream.read("UPDATE_MANIFEST.json"))
        for item in manifest["files"]:
            data = stream.read("payload/" + item["path"])
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise RuntimeError("Update ZIP payload verification failed: " + item["path"])
    tag = "v0.4.0"
    existing = gh("release", "view", tag, "--repo", repository, "--json", "databaseId,isDraft,targetCommitish", check=False)
    if existing.returncode == 0:
        release = json.loads(existing.stdout)
        resolved = gh("api", f"repos/{repository}/commits/{tag}", "--jq", ".sha", check=False)
        matches = resolved.stdout.strip() == commit if resolved.returncode == 0 else release["isDraft"] and release["targetCommitish"] == commit
        if not release["isDraft"] or not matches:
            raise RuntimeError("An existing published or different-source v0.4.0 release was left unchanged")
    else:
        gh("release", "create", tag, "--repo", repository, "--target", commit, "--draft",
           "--title", "Imaginery Studio 0.4.0: connected workflow and source integrity", "--notes-file", args.notes)
        release = json.loads(gh("release", "view", tag, "--repo", repository, "--json", "databaseId,isDraft,targetCommitish").stdout)
    files = [archive, archive.with_suffix(".zip.sha256"), args.dist / "APPLICATION_UPDATE_PACKAGE.json", args.validation]
    endpoint = f"repos/{repository}/releases/{release['databaseId']}/assets?per_page=100"
    known = {item["name"]: item for page in json.loads(gh("api", endpoint, "--paginate", "--slurp").stdout) for item in page}
    for path in files:
        digest = "sha256:" + sha256(path)
        if path.name in known:
            old = known[path.name]
            if old.get("size") != path.stat().st_size or old.get("digest") != digest or old.get("state") != "uploaded":
                raise RuntimeError("Existing draft asset differs and was not replaced: " + path.name)
        else:
            gh("release", "upload", tag, path, "--repo", repository)
    uploaded = {item["name"]: item for page in json.loads(gh("api", endpoint, "--paginate", "--slurp").stdout) for item in page}
    for path in files:
        item = uploaded.get(path.name, {})
        if item.get("state") != "uploaded" or item.get("size") != path.stat().st_size or item.get("digest") != "sha256:" + sha256(path):
            raise RuntimeError("Uploaded draft asset verification failed: " + path.name)
    print(json.dumps({"status": "draft_assets_verified", "release_id": release["databaseId"], "tag": tag,
                      "source_commit": commit, "published": False,
                      "remaining": "Attach final source archive, new clips and their evidence, then complete release review."}, indent=2))


if __name__ == "__main__":
    main()

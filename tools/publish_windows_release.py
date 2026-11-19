#!/usr/bin/env python3
"""Publish a fully validated Windows package from this exact CI commit."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


def gh(*arguments, check=True):
    result = subprocess.run(["gh", *map(str, arguments)], capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def release_assets(repository, release_id):
    pages = json.loads(gh("api", f"repos/{repository}/releases/{release_id}/assets?per_page=100", "--paginate", "--slurp").stdout)
    return {asset["name"]: asset for page in pages for asset in page}


def matching_asset(path, asset, digest):
    return (asset.get("state") == "uploaded" and asset.get("size") == path.stat().st_size
            and asset.get("digest") == "sha256:" + digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--evidence", type=Path, default=Path("windows-evidence"))
    parser.add_argument("--notes", type=Path, default=Path("docs/RELEASE_v0.2.0.md"))
    args = parser.parse_args()
    repository, commit = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Release publication requires the main branch")
    manifests = list(args.evidence.rglob("WINDOWS_BUILD.json"))
    reports = [p for p in args.evidence.rglob("report.json") if p.parent.name == "windows"]
    if len(manifests) != 1 or len(reports) != 1:
        raise RuntimeError("Exactly one build manifest and native validation report are required")
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    report = json.loads(reports[0].read_text(encoding="utf-8"))
    if (not manifest.get("content_included") or manifest.get("source_commit") != commit
            or manifest.get("hardware_validation", {}).get("windows_cpu") != "passed" or report.get("status") != "passed"):
        raise RuntimeError("Only a complete content bundle that passed native checks at this commit can be published")
    if not args.notes.is_file():
        raise FileNotFoundError(args.notes)
    archive = args.dist / "Imaginery_Studio_v0.2.0_Windows_x64.zip"
    from verify_split_zip import verify_archive
    verification = verify_archive(archive)
    files = sorted(p for p in args.dist.iterdir() if p.is_file())
    if not files:
        raise RuntimeError("Release package files are missing")
    tag = "v0.2.0"
    existing = gh("release", "view", tag, "--repo", repository, "--json", "databaseId,isDraft,targetCommitish", check=False)
    if existing.returncode == 0:
        release = json.loads(existing.stdout)
        target = gh("api", f"repos/{repository}/commits/{tag}", "--jq", ".sha", check=False)
        if target.returncode == 0:
            same_commit = target.stdout.strip() == commit
        else:
            same_commit = release["isDraft"] and release["targetCommitish"] == commit
        if not same_commit:
            raise RuntimeError("Existing release tag points to a different commit; it was left unchanged")
    else:
        gh("release", "create", tag, "--repo", repository, "--target", commit,
           "--title", "Imaginery Studio 0.2.0: Windows and GPU backends", "--notes-file", args.notes, "--draft")
        release = json.loads(gh("release", "view", tag, "--repo", repository, "--json", "databaseId,isDraft,targetCommitish").stdout)
    known = release_assets(repository, release["databaseId"])
    part_hashes = {part["name"]: part["sha256"] for part in verification["parts"]}
    expected = {}
    for path in files:
        digest = part_hashes.get(path.name) or sha(path)
        expected[path.name] = digest
        if path.name in known:
            if not matching_asset(path, known[path.name], digest):
                raise RuntimeError("Existing release asset differs and was left unchanged: " + path.name)
            print("Already uploaded with matching SHA256:", path.name, flush=True)
            continue
        # gh deliberately omits --clobber. A failed upload can be retried, while
        # an existing asset must match byte count and server-reported SHA256.
        gh("release", "upload", tag, path, "--repo", repository)
    uploaded = release_assets(repository, release["databaseId"])
    for path in files:
        if path.name not in uploaded or not matching_asset(path, uploaded[path.name], expected[path.name]):
            raise RuntimeError("Release upload did not pass size/SHA256 verification: " + path.name)
    if release["isDraft"]:
        gh("release", "edit", tag, "--repo", repository, "--draft=false")
    print(f"https://github.com/{repository}/releases/tag/{tag}")


if __name__ == "__main__":
    main()

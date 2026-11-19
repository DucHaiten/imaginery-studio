#!/usr/bin/env python3
"""Publish a fully validated Windows package from this exact CI commit."""
import argparse
import json
import os
from pathlib import Path
import subprocess


def gh(*arguments, check=True):
    result = subprocess.run(["gh", *map(str, arguments)], capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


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
    if not manifest.get("content_included") or manifest.get("source_commit") != commit or report.get("status") != "passed":
        raise RuntimeError("Only a complete content bundle that passed native checks at this commit can be published")
    if not args.notes.is_file():
        raise FileNotFoundError(args.notes)
    archive = args.dist / "Imaginery_Studio_v0.2.0_Windows_x64.zip"
    from verify_split_zip import verify_archive
    verify_archive(archive)
    files = sorted(p for p in args.dist.iterdir() if p.is_file())
    if not files:
        raise RuntimeError("Release package files are missing")
    tag = "v0.2.0"
    existing = gh("release", "view", tag, "--repo", repository, "--json", "isDraft", check=False)
    if existing.returncode == 0:
        target = gh("api", f"repos/{repository}/commits/{tag}", "--jq", ".sha").stdout.strip()
        if target != commit:
            raise RuntimeError("Existing release tag points to a different commit; it was left unchanged")
        was_draft = json.loads(existing.stdout)["isDraft"]
    else:
        gh("release", "create", tag, "--repo", repository, "--target", commit,
           "--title", "Imaginery Studio 0.2.0: Windows and GPU backends", "--notes-file", args.notes, "--draft")
        was_draft = True
    # gh deliberately omits --clobber. Previously delivered assets are immutable.
    gh("release", "upload", tag, *files, "--repo", repository)
    if was_draft:
        gh("release", "edit", tag, "--repo", repository, "--draft=false")
    print(f"https://github.com/{repository}/releases/tag/{tag}")


if __name__ == "__main__":
    main()

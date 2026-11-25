"""Repeat ordinary P1 and reuse real reviews only at exact image equivalence."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, indent=2)
        out.write("\n")


def frames(folder, fingerprints):
    matched = {}
    for path in (folder / "project/renders").glob("*/frame.png"):
        fingerprint = sha(path)
        if fingerprint in fingerprints:
            frame = read(path.parent / "frame.json")
            identity = (frame["camera"], frame["settings"])
            if fingerprint in matched and matched[fingerprint] != identity:
                raise ValueError("Ambiguous camera/settings for frame " + fingerprint)
            matched[fingerprint] = identity
    return matched


def checkpoint_review(previous, output, name):
    original_path = previous / f"observed-{name}.json"
    original = read(original_path)
    hashes = set(original["inspected_image_sha256"])
    archived = frames(previous, hashes)
    current = frames(output, hashes)
    if set(archived) != hashes or current != archived:
        raise ValueError(f"Current {name} images, cameras or settings differ. Obtain a current review.")
    state = read(output / "state.json")
    fresh_ids = [row["id"] for row in state["observations"] if row["image_sha256"] in hashes]
    if not fresh_ids:
        raise ValueError("None of the reviewed images binds the current checkpoint")
    request = dict(original)
    request.update(
        session_id=state["session_id"],
        base_revision=state["base_revision"],
        expected_checkpoint=state["checkpoint_id"],
        observation_ids=fresh_ids,
    )
    request_path = output / original_path.name
    write(request_path, request)
    write(output / f"exact-reuse-{name}.json", {
        "schema": "imaginery.p1-intermediate-review-reuse.v1",
        "previous_review_sha256": sha(original_path),
        "current_submission_sha256": sha(request_path),
        "inspected_images": sorted(hashes),
        "checks": {"image_bytes_camera_and_settings_exact": True,
                   "submission_binds_current_checkpoint": True},
        "new_reviews_claimed": False,
    })
    return request_path


def diagnostic_review(previous, output):
    old = previous / "diagnosis"
    new = output / "diagnosis"
    original_path = old / "observed-diagnosis.json"
    original = read(original_path)
    current = read(new / "prepare-summary.json")
    if original["images"] != current["review_images"]:
        raise ValueError("Diagnostic image set differs. Obtain a current review.")
    if read(old / "reference-contract.json")["render"] != read(new / "reference-contract.json")["render"]:
        raise ValueError("Diagnostic camera/settings differ. Obtain a current review.")
    if any(sha(old / row["path"]) != row["sha256"] or sha(new / row["path"]) != row["sha256"]
           for row in original["images"]):
        raise ValueError("Diagnostic image bytes differ. Obtain a current review.")
    target = new / original_path.name
    write(target, original)
    write(new / "exact-reuse-diagnosis.json", {
        "schema": "imaginery.p1-diagnostic-review-reuse.v1",
        "previous_review_sha256": sha(original_path),
        "current_submission_sha256": sha(target),
        "inspected_images": original["images"],
        "checks": {"image_bytes_camera_and_settings_exact": True},
        "new_reviews_claimed": False,
    })
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    root = options.repository.resolve(strict=True)
    previous = options.previous.resolve(strict=True)
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    base = [sys.executable, str(HERE / "run_p1_current.py"), "--repository", str(root), "--output", str(output)]

    def command(argv, filename):
        path = output / filename
        with path.open("xb") as log:
            result = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, env=os.environ)
        if result.returncode:
            raise RuntimeError(f"{filename} failed with exit {result.returncode}: {path}")

    counters = {}

    def phase(name, review=None):
        counters[name] = counters.get(name, 0) + 1
        args = [name] if review is None else [name, "--review", str(review)]
        print("P1 phase", name, flush=True)
        command([*base, *args], f"console-{name}-{counters[name]}.log")

    command([*base, "--freeze"], "console-freeze.log")
    for name in ("create", "edit", "pause", "reopen"):
        phase(name)
    phase("review", checkpoint_review(previous, output, "blockout"))
    for name in ("advance", "space", "diagnosis-prepare"):
        phase(name)
    phase("diagnosis-apply", diagnostic_review(previous, output))
    phase("review", checkpoint_review(previous, output, "repaired"))
    phase("advance")
    phase("review", checkpoint_review(previous, output, "refreshed"))
    phase("advance")
    command([
        sys.executable, str(root / "evidence/phase-qualification-v051/p1/rebind_exact_reviews.py"),
        str(root), str(output / "final-review-request-result.json"), str(output / "reviews"),
    ], "console-review-reuse.log")
    for index in (1, 2):
        phase("final-review", output / "reviews" / f"review-submission-{index}.json")
    for name in ("finish", "portable-reopen", "audit"):
        phase(name)


if __name__ == "__main__":
    main()

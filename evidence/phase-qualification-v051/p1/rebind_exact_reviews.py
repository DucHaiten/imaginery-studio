"""Bind an existing visual observation to an exact current P1 image."""
import argparse
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, document):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(document, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("current_request", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    repository = args.repository.resolve()
    old_root = repository / "evidence/progress20/inputs"
    prior_request_path = old_root / "prerequisites/p1-fresh/final-review-request-result.json"
    prior = read(prior_request_path)
    current = read(args.current_request)
    contract_fields = ("intent", "required_parts", "reference_assumptions", "references", "required_view_ids",
                       "checks", "visual_requirements", "required_reviewers")
    if any(prior[key] != current[key] for key in contract_fields) or current["missing_view_ids"]:
        raise ValueError("The original review obligations or required native observations differ")

    old_views = {view["id"]: view for view in prior["views"]}
    current_views = {view["id"]: view for view in current["views"]}
    if old_views.keys() != current_views.keys() or len(current_views) != 7:
        raise ValueError("The seven observed views differ")
    images = []
    for view_id, view in current_views.items():
        old = old_views[view_id]
        archived = old_root / "compact/p1/final-views" / (view_id + ".png")
        image = Path(view["path"])
        if view["camera"] != old["camera"] or not (sha(image) == view["sha256"] == old["sha256"] == sha(archived)):
            raise ValueError("Native camera or complete image bytes differ: " + view_id)
        images.append({"view_id": view_id, "sha256": view["sha256"], "archived_image": archived.relative_to(repository).as_posix(),
                       "current_render_job": view["job_id"], "camera": view["camera"]})

    source_reviews = [old_root / "p1/reviews" / name
                      for name in ("final-primary-actual.json", "final-independent-visual.json")]
    submissions = []
    for path in source_reviews:
        review = read(path)
        if review["request_id"] != prior["request_id"] or any(
                row["image_sha256"] != current_views[row["view_id"]]["sha256"] for row in review["observations"]):
            raise ValueError("Original review does not bind the same images: " + path.name)
        submissions.append({"origin": path.relative_to(repository).as_posix(), "sha256": sha(path),
                            "reviewer": review["reviewer"], "observation_count": len(review["observations"]),
                            "submission": {"request_id": current["request_id"], "reviewer": review["reviewer"],
                                           "observations": review["observations"]}})
    if len({row["reviewer"] for row in submissions}) != 2:
        raise ValueError("Two independent original reviewers are required")

    args.output.mkdir(parents=True, exist_ok=True)
    references = []
    for index, row in enumerate(submissions, 1):
        path = args.output / f"review-submission-{index}.json"
        write(path, row.pop("submission"))
        references.append({**row, "submitted_observations_sha256": sha(path)})
    write(args.output / "exact-review-reuse.json", {
        "schema": "imaginery.p1.exact-review-reuse.v1",
        "original_request": prior_request_path.relative_to(repository).as_posix(),
        "original_request_sha256": sha(prior_request_path),
        "original_request_id": prior["request_id"], "current_request_id": current["request_id"],
        "current_request_sha256": sha(args.current_request), "images": images, "review_sources": references,
        "checks": {"original_obligations_and_cameras_exact": True, "seven_current_native_images_byte_exact": True,
                   "two_original_reviewers_have_exact_image_evidence": True},
        "new_reviews_claimed": False,
    })


if __name__ == "__main__":
    main()

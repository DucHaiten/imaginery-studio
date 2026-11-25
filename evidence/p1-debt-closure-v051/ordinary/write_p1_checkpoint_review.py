"""Bind a human-authored observation note to a current checkpoint's inspected image."""
import argparse
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("run", type=Path)
parser.add_argument("name")
parser.add_argument("note")
parser.add_argument("images", type=Path, nargs="+")
arguments = parser.parse_args()
state = json.loads((arguments.run / "state.json").read_bytes())
inspected = []
for image in arguments.images:
    with image.open("rb") as stream:
        inspected.append(hashlib.file_digest(stream, "sha256").hexdigest())
observations = [row for row in state["observations"] if row["image_sha256"] in inspected]
if not observations:
    raise ValueError("None of the inspected images binds the current checkpoint")
review = {
    "session_id": state["session_id"],
    "base_revision": state["base_revision"],
    "expected_checkpoint": state["checkpoint_id"],
    "action_id": f"p1-current-{arguments.name}-inspected",
    "observation_ids": [row["id"] for row in observations],
    "decision": "advance",
    "reviewer": "Codex /root/base_runtime, current-image review",
    "notes": arguments.note,
    "inspected_image_sha256": inspected,
}
with (arguments.run / f"observed-{arguments.name}.json").open("x", encoding="utf-8") as stream:
    json.dump(review, stream, indent=2)
    stream.write("\n")

"""Replay the ordinary P1 qualification against an explicitly frozen current build."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

PROBES = (
    "tools/qualify_p1_ordinary_room_v051.py",
    "tools/qualify_room_authoring_v051.py",
    "tools/qualify_room_space_v051.py",
    "tools/probe_spatial_authoring_v051.py",
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freeze", action="store_true")
    options, phase = parser.parse_known_args()
    root = options.repository.resolve(strict=True)
    out = options.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if Path(os.environ.get("IMAGINERY_ROOT", "")).resolve() != root:
        raise ValueError("IMAGINERY_ROOT must select the current replay build")
    if os.environ.get("IMAGINERY_RENDER_THREADS") != "2":
        raise ValueError("The ordinary P1 replay uses two CPU threads")
    os.environ["IMAGINERY_RESOURCE_STATE"] = str(out / "resources")
    sys.path[:0] = [str(root / "app"), str(root / "tools")]

    from imaginery.provenance import implementation_hash
    from imaginery.store import atomic_json
    import qualify_p1_ordinary_room_v051 as original

    observed = {
        "schema": "imaginery.p1-current-revalidation-basis.v1",
        "implementation_hash": implementation_hash(),
        "probe_hashes": {path: sha(root / path) for path in PROBES},
        "runner_sha256": sha(Path(__file__)),
        "render_threads": 2,
        "reviews_automatically_generated": False,
    }
    basis = out / "replay-basis.json"
    if options.freeze:
        if basis.exists() or phase:
            raise ValueError("Freeze once before running any phase")
        atomic_json(basis, observed)
        print(json.dumps(observed))
        return
    if not phase or json.loads(basis.read_bytes()) != observed:
        raise ValueError("The build, probe versions or runner changed since freezing")

    invocation = {
        "phase": phase[0],
        "arguments": phase,
        "process_id": os.getpid(),
        "started_ns": time.time_ns(),
        "basis_sha256": sha(basis),
        **observed,
    }
    receipt = out / f"replay-{phase[0]}-{uuid.uuid4().hex}.json"
    start = time.monotonic()
    original.EXPECTED_IMPLEMENTATION = observed["implementation_hash"]
    sys.argv = [str(root / PROBES[0]), phase[0], "--output", str(out), *phase[1:]]
    try:
        original.main()
        if implementation_hash() != observed["implementation_hash"] or any(
            sha(root / path) != digest for path, digest in observed["probe_hashes"].items()
        ):
            raise ValueError("The application or probe changed during replay")
        invocation["status"] = "completed"
    except BaseException as error:
        invocation.update(status="failed", error_type=type(error).__name__, error=str(error))
        raise
    finally:
        invocation["elapsed_seconds"] = time.monotonic() - start
        atomic_json(receipt, invocation)


if __name__ == "__main__":
    main()

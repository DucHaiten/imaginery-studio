"""Re-execute the unchanged P1 qualifier against one explicitly sealed build.

This runner changes only the expected application identity for a NEW attempt.
It does not alter the original qualifier, its contract, views, gates, checks,
review requirements, or historical evidence. Each invocation is a new process.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid


ROOT = Path(__file__).resolve().parents[3]
ORIGINAL_PROBES = {
    "tools/qualify_p1_ordinary_room_v051.py": "f1ca8152d3ee6804137853347294632a0327af86cd02f345b740147000026a07",
    "tools/qualify_room_authoring_v051.py": "8a11309be43944c20d6ece74307e8049ce83ede9a8300b55b9ad765cbaddb4bf",
    "tools/qualify_room_space_v051.py": "55a2770f9b10cd09e1600f30139a0680302e137fb2e592e6341c013e89ccb234",
    "tools/probe_spatial_authoring_v051.py": "d4db0239327732724d30d25b4df9c51b6087c9fcb89c18e7849979ea7f91b654",
}


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("--basis", type=Path, required=True)
    args, original_arguments = parser.parse_known_args()
    basis_path = args.basis.resolve(strict=True)
    basis_bytes = basis_path.read_bytes()
    basis = json.loads(basis_bytes)
    expected = basis.get("implementation_hash", "")
    if basis.get("schema") != "imaginery.p1-revalidation-basis.v1" or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("The new attempt requires an explicitly sealed implementation basis")
    if basis.get("original_probe_hashes") != ORIGINAL_PROBES:
        raise ValueError("The sealed basis must preserve every original probe identity")
    observed_probes = {path: sha(ROOT / path) for path in ORIGINAL_PROBES}
    if observed_probes != ORIGINAL_PROBES:
        raise ValueError("An original qualification probe changed; do not relabel historical contracts")
    if not original_arguments or "--output" not in original_arguments:
        raise ValueError("Supply the original phase and --output arguments")
    output = Path(original_arguments[original_arguments.index("--output") + 1]).resolve()
    if not output.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("New qualification evidence must stay under this revalidation directory")
    if os.environ.get("IMAGINERY_RENDER_THREADS") != "2":
        raise ValueError("This qualification requires the declared two CPU render threads")
    os.environ["IMAGINERY_RESOURCE_STATE"] = str(output / "resources")
    sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
    from imaginery.provenance import implementation_hash
    from imaginery.store import atomic_json
    import qualify_p1_ordinary_room_v051 as original

    actual = implementation_hash()
    if actual != expected:
        raise ValueError("Application identity does not match the sealed new basis: " + actual)
    original.EXPECTED_IMPLEMENTATION = expected
    output.mkdir(parents=True, exist_ok=True)
    invocation = uuid.uuid4().hex
    receipt_path = output / ("runner-" + original_arguments[0] + "-" + invocation + ".json")
    receipt = {
        "schema": "imaginery.p1-revalidation-invocation.v1",
        "invocation": invocation,
        "phase": original_arguments[0],
        "arguments": original_arguments,
        "python": sys.executable,
        "process_id": os.getpid(),
        "started_ns": time.time_ns(),
        "basis_file": str(basis_path),
        "basis_sha256": hashlib.sha256(basis_bytes).hexdigest(),
        "implementation_hash": expected,
        "original_probe_hashes": observed_probes,
        "runner_sha256": sha(__file__),
        "original_qualification_contract_changed": False,
        "status": "running",
    }
    atomic_json(receipt_path, receipt)
    started = time.monotonic()
    sys.argv = [str(ROOT / "tools/qualify_p1_ordinary_room_v051.py"), *original_arguments]
    try:
        original.main()
        after = implementation_hash()
        if after != expected or basis_path.read_bytes() != basis_bytes:
            raise ValueError("The sealed implementation or basis changed during the phase")
        if {path: sha(ROOT / path) for path in ORIGINAL_PROBES} != ORIGINAL_PROBES:
            raise ValueError("An original qualification probe changed during the phase")
        receipt.update(status="completed", implementation_hash_after=after,
                       elapsed_seconds=time.monotonic() - started)
    except BaseException as error:
        receipt.update(status="failed", error_type=type(error).__name__, error=str(error),
                       elapsed_seconds=time.monotonic() - started)
        raise
    finally:
        atomic_json(receipt_path, receipt)


if __name__ == "__main__":
    main()

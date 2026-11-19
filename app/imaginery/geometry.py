"""Deterministic Ink source geometry compiler, independent of display hardware.

The canonical project and its revisions stay in Python. Node only evaluates
explicit geometry recipes and emits local, metre-scale, Z-up meshes.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

INK_COMMIT = "14f79c2d062b101fe5f8f69db46ae7f71b801d4a"
ADAPTER_VERSION = 1
COMPILED_KINDS = frozenset({"wall", "terrain", "stairs", "frame", "arch", "rock", "boolean"})
NATIVE_KINDS = frozenset({"box", "sphere", "cylinder", "disk", "rectangle", "mesh", "curves"})


class GeometryError(RuntimeError):
    """A source geometry recipe could not be evaluated without changing intent."""


def _worker_path() -> Path:
    override = os.environ.get("IMAGINERY_INK_WORKER")
    return Path(override) if override else Path(__file__).resolve().parents[2] / "vendor" / "ink" / "worker.cjs"


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _relative_manifest(manifest: dict, output: Path, project: Path) -> dict:
    result = copy.deepcopy(manifest)
    for key in ("path", "binary_path", "glb_path", "manifest_path"):
        if result.get(key):
            result[key] = (output / result[key]).relative_to(project).as_posix()
    for part in result.get("parts", []):
        part["path"] = (output / part["path"]).relative_to(project).as_posix()
    return result


def compile_entity(entity: dict, project_dir: str | Path, seed: int = 0) -> dict:
    """Compile a source entity, preserving its ID and returning project-local paths.

    Complex source recipes call the pinned Ink implementation. Native analytic
    primitives remain native; imported meshes retain their authored scale. Cache
    entries are addressed by source parameters, material, seed and worker hash.
    A failed compile leaves no half-written cache entry visible to a renderer.
    """
    project = Path(project_dir).resolve()
    project.mkdir(parents=True, exist_ok=True)
    if not isinstance(entity, dict) or not isinstance(entity.get("id"), str) or not entity["id"]:
        raise GeometryError("Geometry entity requires a non-empty stable string ID")
    kind = entity.get("kind")
    if kind in NATIVE_KINDS:
        result = copy.deepcopy(entity.get("geometry", {}))
        result.setdefault("source_entity_id", entity["id"])
        result.setdefault("source_kind", kind)
        if kind in {"mesh", "curves"}:
            candidate = result.get("path")
            if not candidate or not (project / candidate).is_file():
                raise GeometryError(f"Imported geometry is missing for {entity['id']}")
        else:
            result.setdefault("native", True)
        return result
    if kind not in COMPILED_KINDS:
        raise GeometryError(f"Unsupported geometry kind: {kind}")
    if not isinstance(seed, int):
        raise GeometryError("Geometry seed must be an integer")
    worker = _worker_path()
    if not worker.is_file():
        raise GeometryError(f"Vendored Ink worker was not found: {worker}")
    node = shutil.which(os.environ.get("IMAGINERY_NODE", "node"))
    if not node:
        raise GeometryError("Node 18 or later is required for Ink source geometry")
    source = {"id": entity["id"], "kind": kind, "params": copy.deepcopy(entity.get("params", {})), "material": entity.get("material", "default")}
    try:
        digest = hashlib.sha256(_canonical({"source": source, "seed": seed & 0xFFFFFFFF, "commit": INK_COMMIT, "version": ADAPTER_VERSION, "worker_hash": hashlib.sha256(worker.read_bytes()).hexdigest()})).hexdigest()
    except (TypeError, ValueError) as exc:
        raise GeometryError(f"Geometry source must contain finite JSON values: {exc}") from exc
    label = re.sub(r"[^A-Za-z0-9._-]", "_", entity["id"])[:64] or "entity"
    geometry_root = project / "geometry"
    geometry_root.mkdir(exist_ok=True)
    output = geometry_root / f"{label}-{digest[:20]}"
    cached = output / "manifest.json"
    if cached.is_file():
        manifest = json.loads(cached.read_text(encoding="utf-8"))
        paths = [manifest.get(k, "") for k in ("path", "binary_path", "glb_path")] + [p["path"] for p in manifest.get("parts", [])]
        if all(p and (output / p).is_file() for p in paths):
            result = _relative_manifest(manifest, output, project)
            result["cache_key"] = digest
            return result
        raise GeometryError(f"Geometry cache is incomplete: {output}")
    temporary = Path(tempfile.mkdtemp(prefix=f".{label}-", dir=geometry_root))
    try:
        request = {"entity": source, "seed": seed & 0xFFFFFFFF, "output_dir": str(temporary)}
        completed = subprocess.run([node, str(worker)], input=json.dumps(request, allow_nan=False), text=True, encoding='utf-8', capture_output=True, timeout=180, check=False)
        if completed.returncode:
            try:
                error = json.loads(completed.stderr.strip()).get("error", completed.stderr)
            except (json.JSONDecodeError, AttributeError):
                error = completed.stderr[-3000:]
            raise GeometryError(f"Ink could not compile {entity['id']}: {error}")
        manifest = json.loads(completed.stdout)
        if manifest.get("source_entity_id") != entity["id"] or manifest.get("pixel_bake") is not False:
            raise GeometryError("Ink worker returned a mismatched source identity or renderer path")
        payload = temporary / manifest["binary_path"]
        if hashlib.sha256(payload.read_bytes()).hexdigest() != manifest["sha256"]:
            raise GeometryError("Ink geometry payload failed its integrity check")
        try:
            temporary.rename(output)
        except OSError:
            # Another process may have compiled the same deterministic key.
            if not (output / "manifest.json").is_file():
                raise
        result = _relative_manifest(manifest, output, project)
        result["cache_key"] = digest
        return result
    except subprocess.TimeoutExpired as exc:
        raise GeometryError(f"Ink geometry exceeded the 180 second job limit for {entity['id']}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise GeometryError(f"Geometry transport failed for {entity['id']}: {exc}") from exc
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def read_mesh_arrays(manifest: dict, project_dir: str | Path) -> dict:
    """Read validated typed geometry for tests, export, selection or inspection."""
    import numpy as np

    payload = (Path(project_dir) / manifest["binary_path"]).read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest["sha256"]:
        raise GeometryError("Geometry payload hash does not match its manifest")
    arrays = {}
    for name, info in manifest["layout"].items():
        count = info["byte_length"] // np.dtype(info["dtype"]).itemsize
        arrays[name] = np.frombuffer(payload, dtype=info["dtype"], count=count, offset=info["offset"]).reshape(-1, info["components"])
    return arrays

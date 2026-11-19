#!/usr/bin/env python3
"""Read-only integrity checks for native video sequences and linear EXR captures.

This does not render, modify media, certify convergence, or assign a visual
quality grade. Every source PNG, EXR, snapshot and intermediate is retained.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "runtime/python").is_dir():
    sys.path.insert(0, str(ROOT / "runtime/python"))


def load_json(path):
    with Path(path).open(encoding="utf-8") as stream:
        return json.load(stream)


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def value_hash(value, *, ensure_ascii=True):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=ensure_ascii, allow_nan=False).encode()).hexdigest()


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".verify-media-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


class Audit:
    def __init__(self, report):
        self.report = report

    def check(self, name, passed, observed=None, expected=None):
        item = {"check": name, "passed": bool(passed)}
        if observed is not None:
            item["observed"] = observed
        if expected is not None:
            item["expected"] = expected
        self.report["checks"].append(item)
        if not passed:
            self.report["errors"].append(name)
        return bool(passed)


def executable(name, override=None):
    # The product's compact FFmpeg build is an encoder. Prefer the independent
    # system decoder for verification, and record its exact binary in reports.
    choices = [override] if override else [str(Path("/usr/bin") / name), shutil.which(name), str(ROOT / "runtime/bin" / name)]
    for value in choices:
        if value and Path(value).is_file() and os.access(value, os.X_OK):
            return str(Path(value).resolve())
    return None


def run_command(command, timeout=300):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Command exited {result.returncode}: {command!r}\n{result.stderr[-4000:]}")
    return result.stdout


def close_values(a, b, tolerance=0.000001):
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(close_values(a[k], b[k], tolerance) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close_values(x, y, tolerance) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tolerance
    return a == b


def camera_at(source, seconds):
    """Independently evaluate the source's declared linear camera keys."""
    camera = copy.deepcopy(source["camera"])

    def interpolate(a, b, amount):
        if isinstance(a, list):
            return [interpolate(x, y, amount) for x, y in zip(a, b)]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a + (b - a) * amount
        return copy.deepcopy(a if amount < 1 else b)

    for track in source.get("timeline", {}).get("tracks", []):
        if track.get("target") != "camera":
            continue
        mode = track.get("interpolation", "linear")
        if mode != "linear":
            raise ValueError(f"Independent camera evaluator does not support {mode!r}")
        keys = sorted(track.get("keyframes", []), key=lambda key: key["time"])
        if not keys:
            continue
        if seconds <= keys[0]["time"]:
            value = keys[0]["value"]
        elif seconds >= keys[-1]["time"]:
            value = keys[-1]["value"]
        else:
            a, b = next((a, b) for a, b in zip(keys, keys[1:]) if a["time"] <= seconds <= b["time"])
            value = interpolate(a["value"], b["value"], (seconds - a["time"]) / (b["time"] - a["time"]))
        target = camera
        parts = track["property"].split(".")
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = copy.deepcopy(value)
    return camera


def inspect_native_frame(path, expected_time, source, source_digest, dimensions, expected_spp, audit, label):
    frame = load_json(path)
    snapshot_path = path.parent / "snapshot.json"
    snapshot = load_json(snapshot_path)
    settings = frame.get("settings", {})
    sampling = frame.get("sampling", {})
    snapshot_digest = value_hash(snapshot, ensure_ascii=False)
    audit.check(label + ".completed", frame.get("status") == "completed", frame.get("status"))
    audit.check(label + ".source_revision", frame.get("revision") == source["revision"], frame.get("revision"), source["revision"])
    audit.check(label + ".source_id", frame.get("source_id") == source["id"], frame.get("source_id"), source["id"])
    audit.check(label + ".snapshot_hash", snapshot_digest == frame.get("snapshot_sha256"), snapshot_digest, frame.get("snapshot_sha256"))
    audit.check(label + ".compiled_source_hash", snapshot.get("source_hash") == source_digest, snapshot.get("source_hash"), source_digest)
    audit.check(label + ".dimensions", frame.get("dimensions") == dimensions, frame.get("dimensions"), dimensions)
    audit.check(label + ".spp", settings.get("spp") == expected_spp, settings.get("spp"), expected_spp)
    audit.check(label + ".finite_record", frame.get("finite") is True, frame.get("finite"))
    audit.check(label + ".native_renderer", frame.get("renderer", {}).get("name") == "Mitsuba", frame.get("renderer", {}).get("name"))
    audit.check(label + ".native_samples", sampling.get("complete_pixel_samples") == dimensions[0] * dimensions[1] * expected_spp,
                sampling.get("complete_pixel_samples"), dimensions[0] * dimensions[1] * expected_spp)
    audit.check(label + ".native_batches", sampling.get("native_batches", 0) > 0, sampling.get("native_batches"))
    actual_time = snapshot.get("timeline", {}).get("time")
    audit.check(label + ".snapshot_time", actual_time is not None and close_values(actual_time, expected_time), actual_time, expected_time)
    expected_camera = camera_at(source, expected_time)
    audit.check(label + ".camera_matches_source_keys", close_values(snapshot.get("camera"), expected_camera))
    audit.check(label + ".camera_matches_metadata", close_values(frame.get("camera"), snapshot.get("camera")))
    return {"metadata": str(path), "metadata_sha256": file_hash(path), "snapshot_sha256": snapshot_digest,
            "renderer_implementation_sha256": frame.get("renderer", {}).get("implementation_sha256"),
            "camera_sha256": value_hash(frame["camera"]), "time": expected_time,
            "spp": expected_spp, "linear_exr_retained": (path.parent / "linear.exr").is_file()}


def verify_sequence(sequence_path, source_path, args, report, audit):
    from PIL import Image

    sequence = load_json(sequence_path)
    source = load_json(source_path)
    source_digest = value_hash(source)
    folder = sequence_path.parent
    dimensions = [args.width, args.height]
    records = sequence.get("frames", [])
    report["sequence"] = {"path": str(sequence_path), "sha256": file_hash(sequence_path),
                          "source_path": str(source_path), "source_file_sha256": file_hash(source_path),
                          "source_hash": source_digest, "source_revision": source.get("revision"),
                          "declared_settings": sequence.get("settings"), "frames": []}
    audit.check("sequence.completed", sequence.get("status") == "completed", sequence.get("status"))
    audit.check("sequence.frame_count", sequence.get("frame_count") == args.frames, sequence.get("frame_count"), args.frames)
    audit.check("sequence.completed_count", sequence.get("completed_frames") == args.frames, sequence.get("completed_frames"), args.frames)
    audit.check("sequence.record_count", len(records) == args.frames, len(records), args.frames)
    audit.check("sequence.dimensions", sequence.get("dimensions") == dimensions, sequence.get("dimensions"), dimensions)
    audit.check("sequence.fps", close_values(sequence.get("fps"), args.fps), sequence.get("fps"), args.fps)
    audit.check("sequence.duration", close_values(sequence.get("duration_seconds"), args.duration), sequence.get("duration_seconds"), args.duration)
    audit.check("sequence.source_hash", sequence.get("source_hash") == source_digest, sequence.get("source_hash"), source_digest)
    audit.check("sequence.source_revision", sequence.get("source_revision") == source.get("revision"), sequence.get("source_revision"), source.get("revision"))
    if args.spp is not None:
        audit.check("sequence.spp", sequence.get("settings", {}).get("spp") == args.spp, sequence.get("settings", {}).get("spp"), args.spp)
    expected_names = {f"frame_{i:06d}.png" for i in range(args.frames)}
    found_names = {path.name for path in folder.glob("frame_*.png")}
    audit.check("sequence.exact_png_index_set", found_names == expected_names,
                {"found": len(found_names), "missing": sorted(expected_names - found_names), "extra": sorted(found_names - expected_names)})
    png_paths, camera_positions, camera_targets, camera_hashes, png_hashes = [], [], [], [], []
    native = []
    start = float(records[0]["time"]) if records else 0.0
    for i, record in enumerate(records):
        label = f"frame.{i:06d}"
        png = folder / f"frame_{i:06d}.png"
        metadata_path = folder / f"render_{i:06d}" / "frame.json"
        frame = load_json(metadata_path)
        expected_time = start + i / args.fps
        actual_hash = file_hash(png)
        with Image.open(png) as image:
            actual_dimensions = list(image.size)
            image.load()
        audit.check(label + ".index", record.get("index") == i, record.get("index"), i)
        audit.check(label + ".time", close_values(record.get("time"), expected_time), record.get("time"), expected_time)
        audit.check(label + ".png_hash", actual_hash == record.get("sha256"), actual_hash, record.get("sha256"))
        audit.check(label + ".png_dimensions", actual_dimensions == dimensions, actual_dimensions, dimensions)
        audit.check(label + ".png_is_native_output", file_hash(metadata_path.parent / "frame.png") == actual_hash)
        audit.check(label + ".camera_record", close_values(frame.get("camera"), record.get("camera")))
        audit.check(label + ".camera_source", close_values(frame.get("camera"), camera_at(source, expected_time)))
        spp = args.spp if args.spp is not None else int(sequence["settings"]["spp"])
        motion = frame.get("motion_blur", {})
        capture_records = []
        if motion.get("applied"):
            strata = motion.get("samples", [])
            audit.check(label + ".temporal_strata", len(strata) == motion.get("temporal_samples"), len(strata), motion.get("temporal_samples"))
            audit.check(label + ".temporal_spp_total", sum(s["spp"] for s in strata) == spp)
            audit.check(label + ".temporal_weights", close_values(sum(s["weight"] for s in strata), 1.0))
            for j, stratum in enumerate(strata):
                stratum_path = metadata_path.parent / stratum["metadata"]
                capture = inspect_native_frame(stratum_path, stratum["time"], source, source_digest,
                                               dimensions, int(stratum["spp"]), audit, label + f".stratum.{j}")
                audit.check(label + f".stratum.{j}.recorded_snapshot", capture["snapshot_sha256"] == stratum.get("snapshot_sha256"))
                capture_records.append(capture)
        else:
            capture_records.append(inspect_native_frame(metadata_path, expected_time, source, source_digest,
                                                         dimensions, spp, audit, label + ".native"))
        camera = frame["camera"]
        camera_positions.append(camera["position"])
        camera_targets.append(camera["target"])
        camera_hashes.append(value_hash(camera))
        png_paths.append(png)
        png_hashes.append(actual_hash)
        native.extend(capture_records)
        report["sequence"]["frames"].append({"index": i, "time": record["time"], "png": str(png),
                                               "png_sha256": actual_hash, "camera": camera,
                                               "native_captures": capture_records})
        if (i + 1) % 50 == 0:
            print(f"Verified native frame provenance {i + 1}/{len(records)}", file=sys.stderr, flush=True)
    def distance(a, b):
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))
    camera_steps = [distance(a, b) for a, b in zip(camera_positions, camera_positions[1:])]
    target_steps = [distance(a, b) for a, b in zip(camera_targets, camera_targets[1:])]
    report["sequence"].update({"unique_png_hashes": len(set(png_hashes)), "unique_camera_hashes": len(set(camera_hashes)),
                               "native_capture_count": len(native), "unique_native_snapshot_hashes": len({x['snapshot_sha256'] for x in native}),
                               "renderer_implementation_hashes": sorted({x['renderer_implementation_sha256'] or 'not_recorded' for x in native}),
                               "native_linear_exr_retained_count": sum(x['linear_exr_retained'] for x in native),
                               "camera_path_length_metres": sum(camera_steps), "target_path_length_metres": sum(target_steps),
                               "minimum_camera_step_metres": min(camera_steps) if camera_steps else 0,
                               "maximum_camera_step_metres": max(camera_steps) if camera_steps else 0})
    if args.require_camera_motion:
        audit.check("sequence.camera_moves", len(set(camera_hashes)) > 1 and sum(camera_steps) + sum(target_steps) > 0.000001)
        audit.check("sequence.native_pngs_are_distinct", len(set(png_hashes)) == args.frames, len(set(png_hashes)), args.frames)
    report["sequence"]["interpolation_scope"] = (
        "Each encoded-input PNG is byte-identical to its native render output, with retained native sampling and snapshot evidence. "
        "Camera interpolation is evaluation of 3D keyframes, not synthesis between completed image frames. "
        "File checks do not replace visual inspection for ghosting or flicker.")
    return sequence, png_paths


def parse_framemd5(text):
    dimensions, timebase, frames = None, None, []
    for line in text.splitlines():
        if line.startswith("#dimensions 0:"):
            dimensions = [int(x) for x in line.split(":", 1)[1].strip().split("x")]
        elif line.startswith("#tb 0:"):
            timebase = Fraction(line.split(":", 1)[1].strip())
        elif line and not line.startswith("#"):
            values = [item.strip() for item in line.split(",")]
            frames.append({"stream": int(values[0]), "dts": int(values[1]), "pts": int(values[2]),
                           "duration": int(values[3]), "bytes": int(values[4]), "decoded_md5": values[5]})
    if dimensions is None or timebase is None or not frames:
        raise ValueError("Incomplete FFmpeg framemd5 output")
    return dimensions, timebase, frames


def read_exact(stream, size):
    parts, remaining = [], size
    while remaining:
        piece = stream.read(remaining)
        if not piece:
            break
        parts.append(piece)
        remaining -= len(piece)
    return b"".join(parts)


def compare_decoded_pngs(ffmpeg, video, png_paths, dimensions, report_path):
    import numpy as np
    from PIL import Image

    width, height = dimensions
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
               "-i", str(video), "-map", "0:v:0", "-an", "-sn", "-dn", "-vsync", "0",
               "-filter_threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    rows = []
    log_path = report_path.with_suffix(".rgb-decode.log")
    with log_path.open("w") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log)
        try:
            index = 0
            while True:
                data = read_exact(process.stdout, width * height * 3)
                if not data:
                    break
                if len(data) != width * height * 3:
                    raise ValueError("Truncated decoded RGB frame")
                row = {"index": index, "decoded_rgb_sha256": hashlib.sha256(data).hexdigest()}
                if index < len(png_paths):
                    with Image.open(png_paths[index]) as image:
                        source = np.asarray(image.convert("RGB"), dtype=np.int16)
                    decoded = np.frombuffer(data, dtype=np.uint8).reshape((height, width, 3))
                    delta = decoded.astype(np.int16) - source
                    absolute = np.abs(delta)
                    mse = float(np.mean(np.square(delta.astype(np.float32))))
                    row.update(mean_absolute_error_8bit=float(absolute.mean()), maximum_absolute_error_8bit=int(absolute.max()),
                               psnr_db=10 * math.log10(255 * 255 / mse) if mse > 0 else None,
                               exact_rgb_match=mse == 0)
                rows.append(row)
                index += 1
                if index % 50 == 0:
                    print(f"Decoded RGB comparison {index}/{len(png_paths)}", file=sys.stderr, flush=True)
            code = process.wait(timeout=60)
            if code:
                raise RuntimeError(f"FFmpeg RGB decode exited {code}: {log_path.read_text()[-2000:]}")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    values = [row["mean_absolute_error_8bit"] for row in rows if "mean_absolute_error_8bit" in row]
    return {"command": command, "stderr_log": str(log_path), "decoded_frame_count": len(rows),
            "mean_of_frame_mae_8bit": sum(values) / len(values) if values else None,
            "maximum_frame_mae_8bit": max(values) if values else None, "frames": rows,
            "scope": "H.264 is lossy. Pixel differences are reported, not used as a convergence or AAA criterion."}


def verify_video(args, report, audit):
    video = args.video.resolve()
    if not video.is_file():
        raise FileNotFoundError(f"Video is not yet present: {video}")
    ffmpeg = executable("ffmpeg", args.ffmpeg)
    ffprobe = executable("ffprobe", args.ffprobe)
    if ffmpeg is None:
        raise RuntimeError("A separate FFmpeg decoder is required; none was found")
    report["video"] = {"path": str(video), "bytes": video.stat().st_size, "sha256": file_hash(video)}
    report["decoder"] = {"ffmpeg": ffmpeg, "ffmpeg_sha256": file_hash(ffmpeg),
                         "version": run_command([ffmpeg, "-version"]).splitlines()[0], "threads": 1}
    if ffprobe:
        command = [ffprobe, "-v", "error", "-threads", "1", "-count_frames", "-select_streams", "v:0",
                   "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate,nb_read_frames,nb_frames,duration,codec_name,pix_fmt:format=duration",
                   "-of", "json", str(video)]
        probe = json.loads(run_command(command))
        report["ffprobe"] = {"executable": ffprobe, "sha256": file_hash(ffprobe), "command": command, "result": probe}
        stream = probe["streams"][0]
        audit.check("ffprobe.dimensions", [stream.get("width"), stream.get("height")] == [args.width, args.height],
                    [stream.get("width"), stream.get("height")], [args.width, args.height])
        audit.check("ffprobe.decoded_frame_count", int(stream.get("nb_read_frames", -1)) == args.frames, stream.get("nb_read_frames"), args.frames)
        audit.check("ffprobe.fps", abs(float(Fraction(stream["avg_frame_rate"])) - args.fps) <= 0.000001,
                    stream["avg_frame_rate"], args.fps)
    else:
        report["ffprobe"] = {"available": False, "fallback": "FFmpeg full decoding with per-frame timing/hash records"}
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1",
               "-i", str(video), "-map", "0:v:0", "-an", "-sn", "-dn", "-vsync", "0", "-f", "framemd5", "pipe:1"]
    text = run_command(command)
    md5_path = args.report.with_suffix(".framemd5.txt")
    md5_path.parent.mkdir(parents=True, exist_ok=True)
    md5_path.write_text(text)
    dimensions, timebase, decoded = parse_framemd5(text)
    duration = float((decoded[-1]["pts"] + decoded[-1]["duration"] - decoded[0]["pts"]) * timebase)
    intervals = [float((b["pts"] - a["pts"]) * timebase) for a, b in zip(decoded, decoded[1:])]
    report["decoded_video"] = {"command": command, "framemd5_path": str(md5_path), "dimensions": dimensions,
                               "frame_count": len(decoded), "duration_seconds": duration, "timebase": str(timebase),
                               "unique_decoded_frame_hashes": len({row['decoded_md5'] for row in decoded}),
                               "minimum_frame_interval_seconds": min(intervals) if intervals else None,
                               "maximum_frame_interval_seconds": max(intervals) if intervals else None,
                               "frames": decoded}
    audit.check("decode.dimensions", dimensions == [args.width, args.height], dimensions, [args.width, args.height])
    audit.check("decode.frame_count", len(decoded) == args.frames, len(decoded), args.frames)
    audit.check("decode.duration", abs(duration - args.duration) <= max(float(timebase), 0.000001), duration, args.duration)
    audit.check("decode.constant_frame_interval", all(abs(value - 1 / args.fps) <= max(float(timebase) / 1000, 0.000001) for value in intervals))
    png_paths = None
    if args.sequence:
        sequence_path = args.sequence.resolve()
        source_path = args.source.resolve() if args.source else video.with_suffix(".source.json")
        sequence, png_paths = verify_sequence(sequence_path, source_path, args, report, audit)
        audit.check("sequence.encoded_video_hash", sequence.get("sha256") == report["video"]["sha256"], sequence.get("sha256"), report["video"]["sha256"])
    else:
        report["native_sequence_verification"] = "not_requested; native capture provenance was not checked"
        if args.png_frames:
            from PIL import Image
            indexed = {}
            for path in args.png_frames.glob("*.png"):
                match = re.fullmatch(r"(?:frame_)?(\d+)\.png", path.name)
                if match:
                    index = int(match.group(1))
                    if index in indexed:
                        raise ValueError(f"Duplicate PNG index {index} in {args.png_frames}")
                    indexed[index] = path
            audit.check("png_inputs.index_set", set(indexed) == set(range(args.frames)), sorted(indexed), list(range(args.frames)))
            png_paths = [indexed[i] for i in range(args.frames)]
            report["png_inputs"] = {"directory": str(args.png_frames.resolve()), "scope": "captured PNG inputs; no native source claim", "frames": []}
            for i, path in enumerate(png_paths):
                with Image.open(path) as image:
                    dims = list(image.size)
                    image.load()
                audit.check(f"png_inputs.{i:06d}.dimensions", dims == dimensions, dims, dimensions)
                report["png_inputs"]["frames"].append({"index": i, "path": str(path.resolve()), "sha256": file_hash(path)})
    if png_paths is not None:
        report["encoded_png_comparison"] = compare_decoded_pngs(ffmpeg, video, png_paths, dimensions, args.report)
        audit.check("decode.rgb_frame_count", report["encoded_png_comparison"]["decoded_frame_count"] == args.frames)
        maximum_mae = report["encoded_png_comparison"]["maximum_frame_mae_8bit"]
        audit.check("decode.no_gross_source_png_color_mismatch", maximum_mae is not None and maximum_mae <= args.max_encoding_mae,
                    maximum_mae, {"maximum_frame_mean_absolute_error_8bit": args.max_encoding_mae,
                                  "purpose": "detect corrupt color conversion or wrong encoded input; not a visual-quality or convergence threshold"})
        if args.require_camera_motion:
            audit.check("decode.distinct_frames", report["decoded_video"]["unique_decoded_frame_hashes"] == args.frames,
                        report["decoded_video"]["unique_decoded_frame_hashes"], args.frames)


def read_cstring(stream, limit=1024):
    value = bytearray()
    while len(value) <= limit:
        byte = stream.read(1)
        if not byte:
            raise ValueError("Truncated OpenEXR header")
        if byte == b"\0":
            return value.decode("utf-8")
        value.extend(byte)
    raise ValueError("OpenEXR header string exceeds safety limit")


def read_exr_header(path):
    import io
    attributes = {}
    with path.open("rb") as stream:
        magic, flags = struct.unpack("<II", stream.read(8))
        if magic != 20000630:
            raise ValueError("Not an OpenEXR file")
        while True:
            name = read_cstring(stream)
            if not name:
                break
            kind = read_cstring(stream)
            size, = struct.unpack("<I", stream.read(4))
            if size > 16 * 1024 * 1024:
                raise ValueError("OpenEXR header attribute exceeds safety limit")
            value = stream.read(size)
            if len(value) != size:
                raise ValueError("Truncated OpenEXR attribute")
            decoded = None
            if kind == "box2i":
                decoded = list(struct.unpack("<4i", value))
            elif kind == "chlist":
                decoded = []
                payload = io.BytesIO(value)
                while True:
                    channel = read_cstring(payload)
                    if not channel:
                        break
                    pixel_type, linear, x_sampling, y_sampling = struct.unpack("<iB3xii", payload.read(16))
                    decoded.append({"name": channel, "pixel_type_code": pixel_type,
                                    "pixel_type": {0: "UINT32", 1: "FLOAT16", 2: "FLOAT32"}.get(pixel_type, "unknown"),
                                    "p_linear": bool(linear), "x_sampling": x_sampling, "y_sampling": y_sampling})
            elif kind == "compression":
                decoded = value[0]
            elif kind in ("string", "stringvector"):
                decoded = value.decode("utf-8", errors="replace")
            attributes[name] = {"type": kind, "bytes": size, "value": decoded}
    window = attributes["dataWindow"]["value"]
    return {"magic": magic, "version": flags & 255, "flags": flags,
            "dimensions": [window[2] - window[0] + 1, window[3] - window[1] + 1],
            "data_window": window, "channels": attributes["channels"]["value"], "attributes": attributes}


def verify_exr(args, report, audit):
    import numpy as np
    import mitsuba as mi

    path = args.exr.resolve()
    header = read_exr_header(path)
    report["exr"] = {"path": str(path), "bytes": path.stat().st_size, "sha256": file_hash(path), "header": header}
    dimensions = [args.width, args.height]
    audit.check("exr.dimensions", header["dimensions"] == dimensions, header["dimensions"], dimensions)
    names = [channel["name"] for channel in header["channels"]]
    audit.check("exr.rgb_channels", set(names) == {"R", "G", "B"}, names, ["R", "G", "B"])
    audit.check("exr.float32_channels", all(channel["pixel_type"] == "FLOAT32" for channel in header["channels"]),
                {channel['name']: channel['pixel_type'] for channel in header['channels']})
    audit.check("exr.full_resolution_channels", all(channel["x_sampling"] == channel["y_sampling"] == 1 for channel in header["channels"]))
    bitmap = mi.Bitmap(str(path))
    array = np.asarray(bitmap)
    fields = [bitmap.struct_()[i].name for i in range(len(bitmap.struct_()))]
    report["exr"]["decoder"] = {"library": "Mitsuba Bitmap", "version": mi.__version__, "dtype": str(array.dtype),
                                  "shape": list(array.shape), "channel_order": fields}
    audit.check("exr.decoded_shape", list(array.shape) == [args.height, args.width, 3], list(array.shape), [args.height, args.width, 3])
    audit.check("exr.decoded_dtype", array.dtype == np.float32, str(array.dtype), "float32")
    counts = {name: {"nan": 0, "positive_infinity": 0, "negative_infinity": 0, "minimum_finite": None, "maximum_finite": None} for name in fields}
    for y in range(0, array.shape[0], 128):
        block = array[y:y + 128]
        for c, name in enumerate(fields):
            channel = block[:, :, c]
            counts[name]["nan"] += int(np.isnan(channel).sum())
            counts[name]["positive_infinity"] += int(np.isposinf(channel).sum())
            counts[name]["negative_infinity"] += int(np.isneginf(channel).sum())
            finite = channel[np.isfinite(channel)]
            if finite.size:
                lo, hi = float(finite.min()), float(finite.max())
                previous = counts[name]
                previous["minimum_finite"] = lo if previous["minimum_finite"] is None else min(previous["minimum_finite"], lo)
                previous["maximum_finite"] = hi if previous["maximum_finite"] is None else max(previous["maximum_finite"], hi)
    report["exr"]["channel_statistics"] = counts
    nonfinite = sum(item["nan"] + item["positive_infinity"] + item["negative_infinity"] for item in counts.values())
    audit.check("exr.all_pixels_finite", nonfinite == 0, nonfinite, 0)
    if args.metadata:
        metadata = load_json(args.metadata)
        report["capture_metadata"] = {"path": str(args.metadata.resolve()), "sha256": file_hash(args.metadata),
                                      "status": metadata.get("status"), "revision": metadata.get("revision"),
                                      "settings": metadata.get("settings"), "renderer": metadata.get("renderer"),
                                      "timing": metadata.get("timing"), "color": metadata.get("color"),
                                      "snapshot_sha256": metadata.get("snapshot_sha256")}
        audit.check("capture.completed", metadata.get("status") == "completed", metadata.get("status"))
        audit.check("capture.dimensions", metadata.get("dimensions") == dimensions, metadata.get("dimensions"), dimensions)
        if args.spp is not None:
            audit.check("capture.spp", metadata.get("settings", {}).get("spp") == args.spp, metadata.get("settings", {}).get("spp"), args.spp)
        if args.seed is not None:
            audit.check("capture.seed", metadata.get("settings", {}).get("seed") == args.seed, metadata.get("settings", {}).get("seed"), args.seed)
        snapshot_path = args.metadata.parent / "snapshot.json"
        if snapshot_path.exists() and metadata.get("snapshot_sha256"):
            actual = value_hash(load_json(snapshot_path), ensure_ascii=False)
            audit.check("capture.snapshot_hash", actual == metadata["snapshot_sha256"], actual, metadata["snapshot_sha256"])
        raw_name = Path(metadata.get("paths", {}).get("linear_exr", "")).name
        audit.check("capture.raw_linear_filename", raw_name == path.name, path.name, raw_name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    video = commands.add_parser("video", help="Decode a complete MP4 and optionally verify all native sequence evidence")
    video.add_argument("video", type=Path)
    video.add_argument("--sequence", type=Path)
    video.add_argument("--source", type=Path)
    video.add_argument("--png-frames", type=Path,
                       help="Optional captured PNG input directory for non-native videos such as a Qt walkthrough; filenames 000000.png or frame_000000.png")
    video.add_argument("--frames", type=int, required=True)
    video.add_argument("--fps", type=float, required=True)
    video.add_argument("--duration", type=float, required=True)
    video.add_argument("--width", type=int, required=True)
    video.add_argument("--height", type=int, required=True)
    video.add_argument("--spp", type=int)
    video.add_argument("--require-camera-motion", action="store_true")
    video.add_argument("--max-encoding-mae", type=float, default=16.0,
                       help="Gross mismatch guard for decoded RGB versus native PNG, in 8-bit channel units; not an image-quality grade")
    video.add_argument("--ffmpeg")
    video.add_argument("--ffprobe")
    video.add_argument("--report", type=Path, required=True)
    exr = commands.add_parser("exr", help="Read EXR header and decode every pixel to check FLOAT32 RGB and finite values")
    exr.add_argument("exr", type=Path)
    exr.add_argument("--metadata", type=Path)
    exr.add_argument("--width", type=int, required=True)
    exr.add_argument("--height", type=int, required=True)
    exr.add_argument("--spp", type=int)
    exr.add_argument("--seed", type=int)
    exr.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "video" and args.require_camera_motion and not args.sequence:
        parser.error("--require-camera-motion requires --sequence with native source evidence")
    args.report = args.report.resolve()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    report = {"schema_version": 1, "mode": args.mode, "status": "checking",
              "checked_at_utc": datetime.now(timezone.utc).isoformat(), "tool_sha256": file_hash(Path(__file__)),
              "scope": "File integrity, actual decode, capture provenance and declared configuration only",
              "qualification": {"raw_convergence_certified": False, "visual_quality_certified": False,
                                "aaa_equivalence_certified": False, "workflow_gate_passes_created": 0},
              "mutations": "Only verification reports/logs are written; source media and intermediates are not changed",
              "checks": [], "errors": []}
    audit = Audit(report)
    try:
        if args.mode == "video":
            verify_video(args, report, audit)
        else:
            verify_exr(args, report, audit)
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    report["status"] = "passed" if not report["errors"] else "failed"
    report["elapsed_seconds"] = time.monotonic() - began
    save_json(args.report, report)
    print(json.dumps({"status": report["status"], "report": str(args.report), "checks": len(report["checks"]),
                      "errors": report["errors"], "elapsed_seconds": report["elapsed_seconds"]}, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

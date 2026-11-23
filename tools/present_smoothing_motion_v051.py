"""Retain an OIDN-only control clip and exact-pixel motion review sheets.

Consumes completed public native output. This tool does not render, modify source,
change the frozen application, or feed a presentation image back into R2 history.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw


def record(path):
    path = Path(path).resolve(strict=True)
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def read(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    with Path(path).open("x") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--motion-output", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--media-helper", type=Path, required=True)
    args = parser.parse_args()
    source = args.motion_output.resolve(strict=True)
    output = args.output.resolve()
    summary = read(source / "summary.json")
    sequence = read(source / "r2-motion-frames/sequence.json")
    configuration = read(source / "configuration.json")
    require(summary["passed"] is True and sequence["status"] == "completed",
            "Wait for the actual native sequence and its consumers to complete")
    require(not output.is_relative_to(source), "Use a separate presentation directory")
    count, fps = summary["frame_count"], Fraction(summary["fps"])
    duration = Fraction(count, 1) / fps
    require(count == len(sequence["frames"]) == len(summary["frames"]) == sequence["completed_frames"],
            "Missing qualified native sequence frame")
    producer = record(__file__)
    helper_record = record(args.media_helper)
    pinned = [record(source / "summary.json"), record(source / "r2-motion-frames/sequence.json"),
              record(source / "original-speech.wav"), record(summary["source"]["path"]),
              producer, helper_record, record(source / "configuration.json"),
              record(configuration["original_audio"]["path"])]
    require(pinned[1] == summary["sequence"], "Sequence differs from the completed motion receipt")
    require(pinned[3] == summary["source"], "Authored source differs from its completed native summary")
    require(pinned[7] == configuration["original_audio"], "Original speech input changed")
    require(all(pinned[2][key] == configuration["original_audio"][key] for key in ("bytes", "sha256")),
            "Retained speech copy differs from qualified original audio")
    rows = []
    for index, frame in enumerate(sequence["frames"]):
        metadata = read(frame["metadata"])
        require(frame["index"] == index and frame["time"] == float(Fraction(index, 1) / fps),
                "Native sequence clock or order changed")
        require(metadata["comparison_denoise"]["raw_linear_unchanged"] is True,
                "Control does not preserve its raw input")
        expected = source / f"r2-motion-frames/render_{index:06d}/oidn.png"
        require(Path(metadata["paths"]["oidn_png"]).resolve() == expected,
                "Explicit image2 input differs from recorded OIDN control")
        row = {"index": index, "time_rational": str(Fraction(index, 1) / fps),
                     "metadata": record(frame["metadata"]),
                     "oidn": record(metadata["paths"]["oidn_png"]),
                     "r2": record(metadata["paths"]["png"]),
                     "raw": record(metadata["paths"]["raw_png"])}
        qualified = summary["frames"][index]
        require(qualified["passed"] is True and qualified["index"] == index,
                "Frame lacks a passing native qualification")
        require(row["metadata"] == qualified["metadata"], "Qualified native metadata changed")
        for name, key in (("oidn", "oidn_png"), ("r2", "png"), ("raw", "raw_png")):
            require(row[name] == qualified["outputs"][key], "Qualified native image changed: " + name)
        require(row["r2"]["sha256"] == frame["sha256"], "Sequence R2 image identity changed")
        rows.append(row)
    output.mkdir(parents=True, exist_ok=False)
    save(output / "invocation.json", {"producer": producer, "media_helper": helper_record,
         "native_summary": pinned[0], "sequence": pinned[1], "input_frames": rows,
         "fps": str(fps), "frame_count": count,
         "scope": "OIDN-only companion from existing per-frame native control pixels"})
    ffmpeg = os.environ.get("IMAGINERY_FFMPEG", "/usr/bin/ffmpeg")
    silent = output / "oidn-only-motion.mp4"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
               "-framerate", str(fps), "-start_number", "0", "-i",
               str(source / "r2-motion-frames/render_%06d/oidn.png"),
               "-frames:v", str(count), "-an", "-c:v", "libx264", "-preset", "medium",
               "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(silent)]
    process = subprocess.run(command, text=True, capture_output=True)
    save(output / "encode.json", {"command": command, "returncode": process.returncode,
                                  "stdout": process.stdout, "stderr": process.stderr,
                                  "ffmpeg": record(ffmpeg)})
    require(process.returncode == 0, "OIDN-only control encode failed")
    spec = importlib.util.spec_from_file_location("smoothing_presentation_media", args.media_helper)
    media = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(media)
    mux = media.mux_audio(silent, source / "original-speech.wav",
                         output / "oidn-only-motion-speech.mp4", float(duration))
    save(output / "media-consumer.json", mux)
    require(mux["passed"] is True, "Independent picture/audio consumer rejected control clip")
    decoded = mux["decoded_native_video"]
    require(decoded["frame_count"] == count and decoded["duration_seconds"] == float(duration),
            "Decoded control count or duration differs")
    require(all(Fraction(row["pts"]) * Fraction(row["time_base"]) == Fraction(index, 1) / fps
                for index, row in enumerate(decoded["frames"])), "Decoded control clock differs")

    sheets = []
    for branch in ("r2", "oidn"):
        for start in range(0, count, 9):
            selected = rows[start:start + 9]
            with Image.open(selected[0][branch]["path"]) as first:
                width, height = first.size
            label_height = 24
            canvas = Image.new("RGB", (width * 3, (height + label_height) * 3), "#f3f3f3")
            draw = ImageDraw.Draw(canvas)
            exact = []
            for offset, frame in enumerate(selected):
                x, y = (offset % 3) * width, (offset // 3) * (height + label_height)
                with Image.open(frame[branch]["path"]) as raw_image:
                    image = raw_image.convert("RGB")
                    require(image.size == (width, height), "Review frame dimensions changed")
                    canvas.paste(image, (x, y + label_height))
                    exact.append(canvas.crop((x, y + label_height, x + width,
                                               y + label_height + height)).tobytes() == image.tobytes())
                draw.text((x + 6, y + 5), f"{branch} | frame {frame['index']:02d} | t={frame['time_rational']} s",
                          fill="#111111")
            path = output / f"{branch}-frames-{start:02d}-{selected[-1]['index']:02d}.png"
            canvas.save(path)
            require(all(exact), "A review sheet changed source pixels")
            sheets.append({"branch": branch, "frames": [row["index"] for row in selected],
                           "file": record(path), "all_source_pixels_copied_exactly": all(exact)})
    unchanged = all(record(row["path"]) == row for row in pinned)
    unchanged = unchanged and all(record(frame[key]["path"]) == frame[key]
                                  for frame in rows for key in ("metadata", "r2", "oidn", "raw"))
    require(unchanged, "Native source, outputs or presentation producer changed")
    final = {"schema": "imaginery.smoothing-motion-control-presentation.v1", "passed": True,
             "frame_count": count, "fps": str(fps), "duration_rational": str(duration),
             "input_frames": rows, "native_source_and_outputs_unchanged": unchanged,
             "silent_video": record(silent), "speech_video": record(output / "oidn-only-motion-speech.mp4"),
             "media_consumer": record(output / "media-consumer.json"), "review_sheets": sheets,
             "raw_native_render_repeated": False, "application_modified": False,
             "temporal_history_used_by_companion": False,
             "visual_acceptance_claimed": False,
             "scope": "Separate OIDN-only control, original R2 clip retained, exact decoded picture/audio clock, exact-pixel labeled review sheets"}
    save(output / "summary.json", final)
    print(json.dumps({"passed": True, "summary": str(output / "summary.json"), "review_sheets": len(sheets)}))


if __name__ == "__main__":
    main()

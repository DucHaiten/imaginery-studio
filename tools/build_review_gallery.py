#!/usr/bin/env python3
"""Build a portable visual review from completed native frames, without rendering.

Run with the bundled Python or a Python that can import Pillow. Re-running this
script discovers newly completed frames. Images embedded in REVIEW.html are
PNG thumbnails; the selected native PNGs are copied byte for byte alongside
their metadata under evidence/review/frames.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "runtime/python").is_dir():
    sys.path.insert(0, str(ROOT / "runtime/python"))
from PIL import Image

SCENES = [
    ("01_hallway", "Hành lang sau mưa", "Không gian kín · Bodycam"),
    ("02_dayroom", "Phòng làm việc ven biển", "Ánh sáng ban ngày · Nội thất"),
    ("03_nightstreet", "Đêm ở nhà nghỉ", "Ngoại cảnh đêm · Mặt đường ướt"),
    ("04_forest", "Dưới tán rừng", "Thảm thực vật · Địa hình"),
    ("05_coast", "Đá ven bờ", "Tài sản quét · Nước và bề mặt ướt"),
    ("06_portrait", "Nghiên cứu chân dung", "Da · Vải · Kim loại · Kính"),
]
UI_IMAGES = [
    ("studio-final", "Studio với ảnh native 4K, 256 spp", "evidence/release/studio-final.png", "evidence/release/studio-final.json"),
    ("studio-hallway", "Studio với cảnh hành lang", "evidence/ui/studio-hallway.png", "evidence/ui/studio-hallway.json"),
    ("studio-dayroom", "Studio với cảnh nội thất", "evidence/ui/studio-dayroom.png", "evidence/ui/studio-dayroom.json"),
    ("studio-recipes", "Soạn và chạy recipe", "evidence/ui/studio-recipes.png", "evidence/ui/recipe-ui-report.json"),
]
QUALIFICATION = [
    "Gallery ghi lại ảnh và số đo của các lượt render cụ thể. Chưa có phép đối chiếu cảm nhận hình ảnh có kiểm soát để xác nhận tương đương Bodycam hoặc GTA 6.",
    "Thời gian ở mỗi cảnh là số đo của một lượt native CPU trên máy ảo. Số luồng, cache và cảnh khác nhau; các số này không đại diện cho tốc độ khung hình tương tác.",
    "Ảnh nhúng được thu nhỏ từ PNG thật để xem bố cục. Kiểm tra chi tiết ở tỷ lệ 1:1 phải dùng PNG native; ảnh 4K được thêm tự động không đồng nghĩa đã được xem từng vùng ở tỷ lệ 1:1.",
    "Gallery này không nghiệm thu toàn bộ 107 bước, mọi góc máy, mọi vật liệu hoặc toàn bộ chuỗi video. Những hạng mục đó cần bằng chứng và kết quả riêng.",
]


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def atomic_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gallery-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path: Path, value):
    atomic_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def sha256(path: Path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(root: Path, path: Path):
    return path.resolve().relative_to(root.resolve()).as_posix()


def copy_exact(source: Path, target: Path):
    if source.resolve() == target.resolve():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gallery-", dir=target.parent)
    os.close(fd)
    try:
        shutil.copyfile(source, tmp)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def png_thumbnail(path: Path, max_width: int):
    with Image.open(path) as source:
        source.load()
        native = list(source.size)
        image = source.convert("RGB")
        image.thumbnail((max_width, max_width), Image.Resampling.LANCZOS)
        encoded = io.BytesIO()
        image.save(encoded, format="PNG", optimize=True)
        return {
            "native_dimensions": native,
            "thumbnail_dimensions": list(image.size),
            "data_url": "data:image/png;base64," + base64.b64encode(encoded.getvalue()).decode("ascii"),
        }


def reports_for(root: Path, scene_id: str):
    paths = [
        root / "evidence/scenes" / scene_id / "final-review-report.json",
        root / "evidence/scenes" / scene_id / "final-review.json",
        root / "evidence/scenes" / f"{scene_id}-latest-render.json",
        root / "evidence/scenes" / f"{scene_id}-final-render-measurements.json",
    ]
    preferred = set()
    existing = []
    for path in paths:
        data = read_json(path)
        if data is None:
            continue
        existing.append(relative(root, path))
        for record in data if isinstance(data, list) else [data]:
            if not isinstance(record, dict):
                continue
            if record.get("status", "completed") != "completed":
                continue
            if record.get("role") not in (None, "hero_final"):
                continue
            job_id = record.get("native_job_id", record.get("job_id", record.get("id")))
            if job_id:
                preferred.add(job_id)
    return preferred, existing


def completed_candidates(root: Path, scene_id: str, preferred: set):
    paths = list((root / "projects" / scene_id / "renders").glob("*/frame.json"))
    # The retained copy keeps the gallery rerunnable after a release has pruned
    # superseded native jobs. It carries provenance separately from frame.json.
    retained = root / "evidence/review/frames" / scene_id
    if (retained / "frame.json").is_file():
        paths.append(retained / "frame.json")
    candidates = []
    for path in paths:
        record = read_json(path)
        png = path.parent / "frame.png"
        if not isinstance(record, dict) or record.get("status") != "completed" or not png.is_file():
            continue
        try:
            with Image.open(png) as image:
                dimensions = list(image.size)
                image.verify()
            expected = record.get("dimensions", [record.get("width"), record.get("height")])
            if dimensions != expected:
                continue
        except (OSError, ValueError):
            continue
        provenance = read_json(path.parent / "provenance.json", {}) if path.parent == retained else {}
        job_id = provenance.get("job_id", path.parent.name)
        settings = record.get("settings", {})
        candidates.append({
            "metadata": record,
            "metadata_path": path,
            "png_path": png,
            "job_id": job_id,
            "original_metadata_path": provenance.get("original_metadata_path", relative(root, path)),
            "original_png_path": provenance.get("original_png_path", relative(root, png)),
            "rank": (int(record.get("revision", -1)), dimensions[0] * dimensions[1],
                     int(settings.get("spp", record.get("sampling", {}).get("requested_spp", 0))),
                     job_id in preferred, path.stat().st_mtime),
        })
    return candidates


def scene_record(root: Path, scene_id: str, title: str, subtitle: str, observations: list, max_width: int):
    source_path = root / "projects" / scene_id / "project.json"
    source = read_json(source_path, {})
    preferred, reports = reports_for(root, scene_id)
    candidates = completed_candidates(root, scene_id, preferred)
    entry = {"scene_id": scene_id, "title": title, "subtitle": subtitle,
             "project_name": source.get("name", scene_id), "source_revision": source.get("revision"),
             "source_path": relative(root, source_path), "report_paths": reports}
    if not candidates:
        entry.update({"status": "no_completed_frame", "observations": []})
        return entry
    chosen = max(candidates, key=lambda item: item["rank"])
    metadata = chosen["metadata"]
    png_sha = sha256(chosen["png_path"])
    target = root / "evidence/review/frames" / scene_id
    copy_exact(chosen["png_path"], target / "frame.png")
    copy_exact(chosen["metadata_path"], target / "frame.json")
    if sha256(target / "frame.png") != png_sha:
        raise RuntimeError(f"Native PNG copy hash mismatch: {scene_id}")
    provenance = {key: chosen[key] for key in ("job_id", "original_metadata_path", "original_png_path")}
    provenance["png_sha256"] = png_sha
    write_json(target / "provenance.json", provenance)
    thumbs = png_thumbnail(target / "frame.png", max_width)
    reviews = [item for item in observations if item.get("scene_id") == scene_id]
    matched = [item for item in reviews if item.get("png_sha256") == png_sha]
    previous = max(reviews, key=lambda item: item.get("reviewed_at_utc", "")) if reviews else None
    review = matched[-1] if matched else previous
    settings = metadata.get("settings", {})
    entry.update({
        "status": "completed", "job_id": chosen["job_id"], "frame_revision": metadata.get("revision"),
        "revision_matches_source": metadata.get("revision") == source.get("revision"),
        "native_dimensions": thumbs["native_dimensions"], "thumbnail_dimensions": thumbs["thumbnail_dimensions"],
        "thumbnail_data_url": thumbs["data_url"], "spp": settings.get("spp"),
        "png_path": relative(root, target / "frame.png"), "metadata_path": relative(root, target / "frame.json"),
        "png_sha256": png_sha, "original_png_path": chosen["original_png_path"],
        "original_metadata_path": chosen["original_metadata_path"],
        "renderer": metadata.get("renderer", {}), "timing": metadata.get("timing", {}),
        "memory": metadata.get("memory", {}), "denoise": metadata.get("denoise"),
        "camera": metadata.get("camera", {}), "settings": settings,
        "scene_cache": metadata.get("scene_audit", {}).get("scene_cache", {}),
        "snapshot_sha256": metadata.get("snapshot_sha256"),
        "visual_review_matches_selected_png": bool(matched), "visual_review": review,
    })
    return entry


def ui_records(root: Path):
    result = []
    for ident, title, image_path, report_path in UI_IMAGES:
        path = root / image_path
        if not path.is_file():
            continue
        report = read_json(root / report_path, {})
        thumb = png_thumbnail(path, 1440)
        result.append({"id": ident, "title": title, "png_path": image_path,
                       "metadata_path": report_path if (root / report_path).is_file() else None,
                       "png_sha256": sha256(path), "native_dimensions": thumb["native_dimensions"],
                       "thumbnail_dimensions": thumb["thumbnail_dimensions"], "thumbnail_data_url": thumb["data_url"],
                       "captured_revision": report.get("revision"),
                       "native_job_id": report.get("job_id", report.get("native_render_job")),
                       "qt_platform": report.get("qt_platform"), "report_status": report.get("status", report.get("job_status"))})
    return result


def number(value, suffix=""):
    return "Chưa ghi số đo" if value is None else f"{value:,.2f}".replace(",", " ").replace(".", ",") + suffix


def esc(value):
    return html.escape(str(value))


def facts(items):
    return '<dl class="facts">' + "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in items) + "</dl>"


def review_text(scene):
    review = scene.get("visual_review")
    if not review:
        return "Chưa có ghi nhận xem ảnh gắn với mã PNG của cảnh này."
    if scene.get("visual_review_matches_selected_png"):
        return f"Đã xem ảnh được chọn: {review['job_id']}. " + review.get("review_scope", "")
    return (f"Ảnh đang hiển thị chưa có ghi nhận xem gắn với mã PNG. Các nhận xét dưới đây thuộc lượt "
            f"{review['job_id']}, revision {review.get('frame_revision', '?')}, "
            f"{review.get('dimensions', ['?', '?'])[0]} × {review.get('dimensions', ['?', '?'])[1]} px.")


def scene_html(scene):
    head = f'<div class="card-heading"><p class="eyebrow">{esc(scene["scene_id"])} / {esc(scene["subtitle"])}</p><h3>{esc(scene["title"])}</h3><p class="project-name">{esc(scene["project_name"])}</p></div>'
    if scene["status"] != "completed":
        return f'<article class="scene" id="{esc(scene["scene_id"])}">{head}<p class="empty">Chưa có frame completed kèm PNG hợp lệ.</p></article>'
    w, h = scene["native_dimensions"]
    renderer = scene["renderer"]
    timing = scene["timing"]
    rev_class = "match" if scene["revision_matches_source"] else "older"
    rev_label = "Khớp revision nguồn" if scene["revision_matches_source"] else "Nguồn đã có revision mới hơn ảnh"
    image = (f'<button class="image-button" type="button" aria-label="Mở ảnh {esc(scene["title"])}" data-title="{esc(scene["title"])}">'
             f'<img loading="lazy" src="{scene["thumbnail_data_url"]}" width="{scene["thumbnail_dimensions"][0]}" height="{scene["thumbnail_dimensions"][1]}" alt="Ảnh native đã render: {esc(scene["title"])}"></button>')
    detail = facts([
        ("Frame native", f"{w} × {h} px · {scene['spp']} spp"),
        ("Revision", f"Nguồn {scene['source_revision']} · Ảnh {scene['frame_revision']}"),
        ("Native CPU", number(timing.get("render_seconds_synchronized"), " s")),
        ("Tổng lượt render", number(timing.get("total_seconds"), " s")),
        ("Dựng native scene", number(timing.get("build_seconds"), " s")),
        ("Thiết bị", f"{renderer.get('device', '?')} · {renderer.get('thread_count', '?')} luồng"),
        ("Bộ lọc nhiễu", "Intel Open Image Denoise" if scene.get("denoise") else "Không bật"),
        ("Bộ nhớ đỉnh worker", number(scene["memory"]["peak_rss_bytes"] / 1000000000 if scene.get("memory", {}).get("peak_rss_bytes") is not None else None, " GB")),
    ])
    review = scene.get("visual_review") or {}
    notes = "".join(f"<li>{esc(item)}</li>" for item in review.get("observed", []))
    remaining = "".join(f"<li>{esc(item)}</li>" for item in review.get("not_qualified", []))
    details = (f'<details><summary>Quan sát và nguồn bằng chứng</summary><p>{esc(review_text(scene))}</p>'
               + (f"<ul>{notes}</ul>" if notes else "")
               + (f'<p class="note-title">Phần chưa được xác nhận</p><ul>{remaining}</ul>' if remaining else "")
               + ('<div class="links">' + ''.join(f'<a href="{esc(item["path"])}">{esc(item["label"])}</a>' for item in review.get("review_artifacts", [])) + '</div>' if review.get("review_artifacts") else '')
               + f'<p class="mono">Job: {esc(scene["job_id"])}<br>SHA-256 PNG: {esc(scene["png_sha256"])}</p>'
               + f'<p class="path">Nguồn ảnh: {esc(scene["original_png_path"])}</p></details>')
    return (f'<article class="scene" id="{esc(scene["scene_id"])}">{head}{image}'
            f'<div class="card-body"><span class="revision {rev_class}">{rev_label}</span>{detail}'
            f'<div class="links"><a href="{esc(scene["png_path"])}" target="_blank" rel="noopener">PNG native</a>'
            f'<a href="{esc(scene["metadata_path"])}" target="_blank" rel="noopener">Metadata gốc</a></div>{details}</div></article>')


def ui_html(item):
    revision = (f"Revision tại lúc chụp: {item['captured_revision']}. " if item.get("captured_revision") is not None else "")
    if item["id"] == "studio-recipes":
        revision += "Ảnh kiểm tra recipe với một vật thể mẫu."
    else:
        revision += "Ảnh chụp giao diện có thể hiển thị lượt render cũ hơn gallery bên trên."
    w, h = item["native_dimensions"]
    report = f'<a href="{esc(item["metadata_path"])}">Báo cáo gắn với ảnh</a>' if item.get("metadata_path") else ""
    return (f'<article class="ui-card"><h3>{esc(item["title"])}</h3><button class="image-button" type="button" data-title="{esc(item["title"])}" aria-label="Mở ảnh giao diện {esc(item["title"])}">'
            f'<img loading="lazy" src="{item["thumbnail_data_url"]}" width="{item["thumbnail_dimensions"][0]}" height="{item["thumbnail_dimensions"][1]}" alt="Ảnh chụp giao diện Imaginery: {esc(item["title"])}"></button>'
            f'<p>{esc(revision)}</p><p class="muted">Ảnh chụp {w} × {h} px; không phải một lượt native render mới.</p>'
            f'<div class="links"><a href="{esc(item["png_path"])}">PNG giao diện</a>{report}</div></article>')


CSS = """
:root { color-scheme:dark; --bg:#101517; --panel:#182024; --line:#303b40; --ink:#edf2ee; --muted:#a8b6b4; --accent:#87d3bd; --warm:#e5bc83; }
* { box-sizing:border-box } html { scroll-behavior:smooth } body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.65 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif }
a { color:var(--accent); text-underline-offset:4px } a:hover { color:white } main { max-width:1480px; padding:0 38px 72px; margin:auto }
header { padding:62px 0 35px; border-bottom:1px solid var(--line) } .brand { letter-spacing:.2em; font-size:13px; font-weight:700; color:var(--accent); margin:0 0 26px }
h1 { font-size:clamp(35px,5vw,68px); line-height:1.12; font-weight:600; letter-spacing:-.035em; max-width:900px; margin:0 0 23px }
.lead { font-size:19px; max-width:860px; color:#c5d0cd; margin:0 } .stamp { font-size:13px; color:var(--muted); margin-top:25px }
nav { display:flex; flex-wrap:wrap; gap:9px; margin:26px 0 0 } nav a { color:var(--ink); text-decoration:none; border:1px solid var(--line); border-radius:999px; padding:7px 14px; font-size:13px }
.section-head { display:flex; align-items:end; gap:24px; justify-content:space-between; margin:40px 0 22px } h2 { font-size:28px; font-weight:550; margin:0 } .section-head p { color:var(--muted); max-width:690px; margin:0; font-size:14px }
.scene-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:26px } .scene,.ui-card { background:var(--panel); border:1px solid var(--line); border-radius:12px; overflow:hidden }
.card-heading { padding:24px 25px 17px } .eyebrow { font-size:11px; letter-spacing:.09em; text-transform:uppercase; color:var(--accent); margin:0 0 7px } h3 { font-size:23px; line-height:1.3; font-weight:600; margin:0 0 7px } .project-name { margin:0; font-size:13px; color:var(--muted) }
.image-button { display:block; border:0; padding:0; background:#090d0f; width:100%; cursor:zoom-in; line-height:0 } .image-button img { width:100%; height:auto; display:block } .image-button:focus-visible { outline:3px solid var(--accent); outline-offset:-3px }
.card-body { padding:20px 25px 25px } .revision { display:inline-block; padding:3px 9px; border-radius:4px; font-size:11px; font-weight:600 } .match { background:#233d36; color:#b4e7d5 } .older { background:#453823; color:#f0cf99 }
.facts { display:grid; grid-template-columns:1fr 1fr; gap:14px 18px; margin:20px 0 } .facts div { min-width:0 } dt { color:var(--muted); font-size:11px; letter-spacing:.025em } dd { margin:3px 0 0; font-size:14px; font-weight:500; overflow-wrap:anywhere }
.links { display:flex; flex-wrap:wrap; gap:18px; font-size:13px; margin:15px 0 0 } details { border-top:1px solid var(--line); padding-top:15px; margin-top:20px; font-size:13px; color:#c5d0cd } summary { cursor:pointer; color:var(--ink) } details ul { padding-left:19px; margin:12px 0 } li + li { margin-top:8px } .note-title { color:var(--warm); margin-bottom:4px } .mono,.path { font:11px/1.7 ui-monospace,SFMono-Regular,Consolas,monospace; overflow-wrap:anywhere; color:var(--muted) }
.ui-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:26px } .ui-card h3 { padding:22px 24px 12px; font-size:20px } .ui-card p,.ui-card .links { margin:14px 24px; font-size:13px } .ui-card .links { margin-bottom:24px } .muted { color:var(--muted) }
.scope { background:#1a2225; padding:28px 32px; border-left:3px solid var(--accent); border-radius:3px 10px 10px 3px; margin-top:42px; max-width:1080px } .scope h2 { font-size:24px; margin-bottom:18px } .scope ul { padding-left:20px; margin:0; color:#c5d0cd; font-size:14px } footer { border-top:1px solid var(--line); margin-top:38px; padding-top:22px; color:var(--muted); font-size:12px } .empty { padding:0 25px 25px }
dialog { border:1px solid var(--line); border-radius:12px; padding:12px; background:#101517; color:var(--ink); width:min(96vw,1480px); max-height:95vh } dialog::backdrop { background:rgba(0,0,0,.85) } .dialog-top { display:flex; align-items:center; justify-content:space-between; gap:18px; padding:4px 2px 12px } .dialog-top p { margin:0; font-size:14px } dialog button { color:var(--ink); background:#263238; border:1px solid #45545b; border-radius:5px; padding:6px 14px; cursor:pointer } #large-image { width:100%; height:auto; display:block; max-height:82vh; object-fit:contain } .dialog-help { color:var(--muted); font-size:11px; margin:8px 2px 0 }
@media(max-width:850px) { main { padding:0 20px 45px } header { padding-top:36px } .scene-grid,.ui-grid { grid-template-columns:1fr } .section-head { display:block } .section-head p { margin-top:10px } h1 { max-width:640px } .scope { padding:22px } }
@media print { body { background:white;color:black } main { padding:0 } nav,dialog,.image-button::after { display:none } .scene,.ui-card,.scope { background:white;color:black; break-inside:avoid } .scene-grid,.ui-grid { display:block } .scene,.ui-card { margin:0 0 22px } details { display:block } .facts { grid-template-columns:repeat(4,1fr) } a { color:#125449 } }
"""


def make_html(manifest):
    scenes = manifest["scenes"]
    completed = sum(item["status"] == "completed" for item in scenes)
    native4k = sum(item.get("native_dimensions", [0, 0])[0] >= 3840 and item.get("native_dimensions", [0, 0])[1] >= 2160 for item in scenes)
    nav = "".join(f'<a href="#{esc(s["scene_id"])}">{esc(s["scene_id"][:2])} · {esc(s["title"])}</a>' for s in scenes)
    scope = "".join(f"<li>{esc(text)}</li>" for text in QUALIFICATION)
    audit_link = '<a href="evidence/review/qualification-evidence-audit.json">Đối chiếu bằng chứng nghiệm thu</a>' if manifest.get("qualification_audit") else ''
    return f'''<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark"><title>Imaginery Studio | Ảnh và số đo thực</title><style>{CSS}</style></head>
<body><main><header><p class="brand">IMAGINERY / STUDIO VM</p><h1>Sáu cảnh.<br>Ảnh và số đo thực.</h1><p class="lead">Các frame đã hoàn thành trên renderer CPU của studio, đi cùng revision nguồn, cấu hình và thời gian đo được. Ảnh nhúng lấy từ đầu ra native và ảnh chụp giao diện.</p><p class="stamp">Cập nhật {esc(manifest['generated_at_utc'])} · {completed}/6 cảnh có frame completed · {native4k} cảnh có frame native từ 3840 × 2160 px</p><nav aria-label="Các cảnh">{nav}<a href="#ui">Giao diện</a><a href="#scope">Phạm vi ghi nhận</a></nav></header>
<section aria-labelledby="scenes-heading"><div class="section-head"><h2 id="scenes-heading">Ảnh từ các dự án</h2><p>Mỗi thẻ ghi thông số của chính ảnh được chọn. Nhấp ảnh để phóng phần nhúng; liên kết PNG native mở bản đầy đủ trong gói studio.</p></div><div class="scene-grid">{''.join(scene_html(s) for s in scenes)}</div></section>
<section id="ui" aria-labelledby="ui-heading"><div class="section-head"><h2 id="ui-heading">Giao diện đang chạy</h2><p>Ảnh chụp cửa sổ thật của ứng dụng Qt. Chúng ghi lại trạng thái tại thời điểm chụp, riêng với revision của các ảnh cảnh phía trên.</p></div><div class="ui-grid">{''.join(ui_html(u) for u in manifest['ui'])}</div></section>
<section class="scope" id="scope"><h2>Phạm vi ghi nhận</h2><ul>{scope}</ul><p class="muted">PNG trình bày có bộ lọc nhiễu khi metadata ghi bật OIDN. Radiance Monte Carlo gốc được giữ riêng trong lượt render. Bộ nhớ đỉnh là đỉnh của tiến trình worker; worker được tái sử dụng có thể mang đỉnh từ lượt trước.</p><div class="links"><a href="docs/SCENE_REVIEW.md">Ghi nhận chi tiết</a><a href="evidence/review/gallery.json">Manifest gallery</a>{audit_link}</div></section>
<footer>HTML này chứa sẵn các ảnh PNG thu nhỏ và không tải tài nguyên mạng. Liên kết tới PNG native, JSON và tài liệu dùng thư mục của gói studio. Cập nhật bằng tools/build_review_gallery.py; chỉ đọc đầu ra completed, không khởi chạy render.</footer></main>
<dialog id="image-dialog"><div class="dialog-top"><p id="image-title"></p><button id="close-image" type="button">Đóng</button></div><img id="large-image" alt=""><p class="dialog-help">Đây là ảnh nhúng thu nhỏ. PNG native nằm ở liên kết trên thẻ cảnh. Phím Esc đóng ảnh.</p></dialog>
<script>const dialog=document.getElementById('image-dialog');for(const button of document.querySelectorAll('.image-button')){{button.addEventListener('click',()=>{{const source=button.querySelector('img');const target=document.getElementById('large-image');target.src=source.src;target.alt=source.alt;document.getElementById('image-title').textContent=button.dataset.title;dialog.showModal();}});}}document.getElementById('close-image').addEventListener('click',()=>dialog.close());dialog.addEventListener('click',event=>{{if(event.target===dialog){{const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();}}}});</script></body></html>'''


def make_document(manifest):
    lines = ["# Ghi nhận hình ảnh của sáu cảnh", "", f"Cập nhật: {manifest['generated_at_utc']}.", "",
             "Tài liệu này được tạo từ frame.json của các lượt native render completed và ghi nhận xem ảnh lưu theo mã SHA-256. HTML trình bày ở ../REVIEW.html. Bản PNG đầy đủ được sao chép nguyên bytes vào evidence/review/frames; thumbnail chỉ dùng trong HTML.", "",
             "## Cách chọn ảnh", "",
             "Ưu tiên revision mới nhất có đầu ra hoàn thành; trong cùng revision, ưu tiên độ phân giải rồi số mẫu mỗi pixel. Nếu các thông số này bằng nhau, dùng lượt hero ghi trong báo cáo final-review, sau đó mới dùng thời gian ghi file. Job đang chạy, cancelled, failed và preview chưa hoàn thành không được chọn. Gallery không tự xác nhận ảnh mới đã được xem.", ""]
    for scene in manifest["scenes"]:
        lines += [f"## {scene['scene_id']}: {scene['title']}", "", f"Tên dự án: {scene['project_name']}.", ""]
        if scene["status"] != "completed":
            lines += ["Chưa có frame completed kèm PNG hợp lệ.", ""]
            continue
        w, h = scene["native_dimensions"]
        timing = scene["timing"]
        lines += [f"- Nguồn hiện tại: revision {scene['source_revision']}. Ảnh: revision {scene['frame_revision']}.",
                  f"- Job: {scene['job_id']}. PNG native: {w} × {h} px, {scene['spp']} spp.",
                  f"- Renderer: {scene['renderer'].get('name', '?')} {scene['renderer'].get('version', '?')}, {scene['renderer'].get('device', '?')}, {scene['renderer'].get('thread_count', '?')} luồng.",
                  f"- Thời gian đo: dựng scene {number(timing.get('build_seconds'), ' s')}; native render {number(timing.get('render_seconds_synchronized'), ' s')}; toàn lượt {number(timing.get('total_seconds'), ' s')}.",
                  f"- Bộ lọc nhiễu: {'Intel Open Image Denoise' if scene.get('denoise') else 'không bật'}.",
                  f"- [PNG native](../{scene['png_path']}) · [Metadata gốc](../{scene['metadata_path']}).", ""]
        if not scene["revision_matches_source"]:
            lines += ["Revision nguồn và revision ảnh khác nhau. Ảnh này không chứng minh mọi thay đổi trong revision nguồn hiện tại.", ""]
        lines += [review_text(scene), ""]
        review = scene.get("visual_review") or {}
        if review.get("observed"):
            lines += ["Quan sát trên ảnh đã ghi nhận:", ""] + [f"- {text}" for text in review["observed"]] + [""]
        if review.get("not_qualified"):
            lines += ["Phần chưa được xác nhận:", ""] + [f"- {text}" for text in review["not_qualified"]] + [""]
        if review.get("review_artifacts"):
            lines += ["Bằng chứng xem cận:", ""] + [f"- [{item['label']}](../{item['path']})." for item in review["review_artifacts"]] + [""]
        lines += [f"Mã SHA-256 của PNG được chọn: {scene['png_sha256']}.", ""]
    lines += ["## Ảnh giao diện", ""]
    for item in manifest["ui"]:
        revision = f"; revision lúc chụp {item['captured_revision']}" if item.get("captured_revision") is not None else ""
        lines += [f"- [{item['title']}](../{item['png_path']}): {item['native_dimensions'][0]} × {item['native_dimensions'][1]} px{revision}. Đây là ảnh cửa sổ Qt, không phải lượt native render mới."]
    lines += ["", "## Phạm vi chưa được kiểm chứng", ""] + [f"- {text}" for text in QUALIFICATION]
    lines += ["", "Số đo peak RSS thuộc tiến trình worker. Khi worker được tái sử dụng, đỉnh đã ghi có thể đến từ một lượt trước. Các timing không được chuẩn hóa thành phép so sánh giữa sáu cảnh.", "",
              ]
    audit = manifest.get("qualification_audit")
    if audit:
        lines += ["## Đối chiếu bằng chứng với quy trình", "",
                  f"Bản rà soát được ghi tại {audit['reviewed_at_utc']}. Đây là đối chiếu các hồ sơ hiện có tại thời điểm đó, không phải kết quả chạy lại toàn bộ quy trình. Không sửa trạng thái gate và không tạo pass mới.", ""]
        for item in audit.get("findings", []):
            lines += [f"- {', '.join(item['requirement_ids'])}: {item['finding']}"]
        lines += ["", "[Báo cáo đối chiếu và đường dẫn bằng chứng](../evidence/review/qualification-evidence-audit.json).", ""]
    lines += [
              "## Cập nhật", "", "Chạy tools/build_review_gallery.py từ gói studio. Script chỉ đọc các frame đã hoàn thành và tạo lại REVIEW.html, manifest cùng tài liệu này. Ghi nhận xem ảnh nằm trong evidence/review/observations.json; một PNG mới chỉ được đánh dấu đã xem khi có bản ghi trùng SHA-256.", ""]
    return "\n".join(lines)


def validate_gallery(root: Path, markup: str, manifest: dict):
    """Verify embedded image bytes and local references without a browser."""
    class References(HTMLParser):
        def __init__(self):
            super().__init__()
            self.images, self.links = [], []

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "img" and values.get("src"):
                self.images.append(values["src"])
            if tag == "a" and values.get("href"):
                self.links.append(values["href"])

    refs = References()
    refs.feed(markup)
    expected = sum(scene["status"] == "completed" for scene in manifest["scenes"]) + len(manifest["ui"])
    if len(refs.images) != expected:
        raise RuntimeError("Gallery embedded image count mismatch")
    for data in refs.images:
        if not data.startswith("data:image/png;base64,"):
            raise RuntimeError("Gallery contains a non-embedded image")
        with Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1], validate=True))) as image:
            image.verify()
    missing = [link for link in refs.links if not link.startswith("#") and not (root / link).is_file()]
    if missing:
        raise RuntimeError("Gallery contains missing local links: " + repr(missing))
    return {"status": "passed", "checked_at_utc": manifest["generated_at_utc"],
            "embedded_png_count": len(refs.images), "local_link_count": len(refs.links), "missing_links": [],
            "selected_png_sha256_verified": sum(scene["status"] == "completed" for scene in manifest["scenes"]),
            "only_completed_frames_selected": True, "html_bytes": len(markup.encode("utf-8")),
            "verification_scope": "PNG decoding, exact native PNG copies, local links and manifest; no browser layout assertion"}


def build(root: Path, max_width=1280):
    root = root.resolve()
    observations = read_json(root / "evidence/review/observations.json", {}).get("records", [])
    scenes = [scene_record(root, *definition, observations, max_width) for definition in SCENES]
    manifest = {"schema_version": 1, "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "purpose": "Native render evidence and observed image review, not a quality certification",
                "selection_policy": "completed PNG only; revision, pixels, spp, reported hero, mtime",
                "thumbnail_policy": "PNG thumbnail only; original PNG copied byte for byte; no image generation, tone or content edits",
                "scenes": scenes, "ui": ui_records(root), "qualification": QUALIFICATION,
                "qualification_audit": read_json(root / "evidence/review/qualification-evidence-audit.json")}
    markup = make_html(manifest)
    atomic_bytes(root / "REVIEW.html", markup.encode("utf-8"))
    atomic_bytes(root / "docs/SCENE_REVIEW.md", make_document(manifest).encode("utf-8"))
    public_manifest = json.loads(json.dumps(manifest))
    for item in public_manifest["scenes"] + public_manifest["ui"]:
        item.pop("thumbnail_data_url", None)
    write_json(root / "evidence/review/gallery.json", public_manifest)
    write_json(root / "evidence/review/gallery-validation.json", validate_gallery(root, markup, manifest))
    return {"html": str(root / "REVIEW.html"), "bytes": (root / "REVIEW.html").stat().st_size,
            "scenes": [{k: item.get(k) for k in ("scene_id", "job_id", "source_revision", "frame_revision", "native_dimensions", "spp", "visual_review_matches_selected_png")} for item in scenes],
            "ui_images": len(manifest["ui"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--thumbnail-width", type=int, default=1280)
    args = parser.parse_args()
    if not 320 <= args.thumbnail_width <= 3840:
        parser.error("--thumbnail-width must be between 320 and 3840")
    print(json.dumps(build(args.root, args.thumbnail_width), ensure_ascii=False, indent=2))

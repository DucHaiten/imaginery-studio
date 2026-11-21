"""Native scene projections and editable timed 2D assets with explicit clocks."""
from __future__ import annotations

import copy
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

from .store import atomic_json, digest, RevisionConflict
from .provenance import file_sha256, source_basis


def _fraction(value):
    if isinstance(value, bool):
        raise ValueError('Media clock values must be rational numbers, not flags')
    try:
        result = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError('Media clock value is not finite/rational') from exc
    return result


def sample_clock(args, count=None):
    """Retain exact rational sample PTS, duration and source clock origin."""
    fps = _fraction(args.get('fps', 30))
    if fps <= 0 or fps > 1000:
        raise ValueError('Media sample frame rate must lie in (0,1000]')
    tick_durations = None
    if 'duration_ticks' in args:
        ticks = args['duration_ticks']; base = _fraction(args['time_base'])
        if base <= 0 or not isinstance(ticks, (list, tuple)) or not ticks or any(type(t) is not int or t <= 0 for t in ticks):
            raise ValueError('Media duration_ticks must be positive integer ticks with a positive time base')
        tick_durations = [t * base for t in ticks]
    if 'pts' in args:
        base = _fraction(args['time_base']); pts = args['pts']
        if base <= 0 or any(type(p) is not int for p in pts):
            raise ValueError('Media source PTS must be integer ticks with a positive time base')
        times = [p * base for p in pts]
    elif 'times' in args:
        times = [_fraction(t) for t in args['times']]
    elif 'durations' in args or 'duration_ticks' in args:
        supplied = [_fraction(x) for x in args['durations']] if 'durations' in args else tick_durations
        cursor = _fraction(args.get('start', 0)); times = []
        for duration in supplied:
            times.append(cursor); cursor += duration
    else:
        count = int(count or args.get('frame_count', 1)); start = _fraction(args.get('start', 0)); times = [start + Fraction(i, 1) / fps for i in range(count)]
    if not times or len(times) > 512 or count is not None and len(times) != count or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError('Media requires 1..512 strictly increasing sample times matching the actual frame count')
    if 'duration_ticks' in args:
        durations = tick_durations
    elif 'durations' in args:
        durations = [_fraction(x) for x in args['durations']]
    else:
        durations = [b - a for a, b in zip(times, times[1:])] + [_fraction(args.get('last_duration', Fraction(1, 1) / fps))]
    if len(durations) != len(times) or min(durations) <= 0:
        raise ValueError('Each media frame requires a positive explicit duration')
    if any(times[i] + durations[i] != times[i + 1] for i in range(len(times) - 1)):
        raise ValueError('Media frame duration must reach its next presentation timestamp without a hidden gap or overlap')
    denominator = math.lcm(*(x.denominator for x in times + durations))
    if denominator > 1000000:
        raise ValueError('Media clock exceeds the supported exact microsecond-denominator domain')
    base = Fraction(1, denominator); pts = [int(x / base) for x in times]; ticks = [int(x / base) for x in durations]
    return {'time_base': str(base), 'pts': pts, 'duration_ticks': ticks,
        'times_seconds': [float(x) for x in times], 'durations_seconds': [float(x) for x in durations],
        'origin_seconds': float(times[0]), 'origin_fraction': str(times[0]),
        'duration_seconds': float(sum(durations)), 'duration_fraction': str(sum(durations)), 'fps_request': str(fps)}


def _path(store, path):
    path = Path(path); return path if path.is_absolute() else store.project_dir / path


def _folder(store, kind, identity):
    path = store.project_dir / 'media' / kind / digest(identity)[:24]; path.mkdir(parents=True, exist_ok=True); return path


def _pixel_hash(image):
    return hashlib.sha256(np.asarray(image.convert('RGBA'), dtype=np.uint8).tobytes()).hexdigest()


def _atlas(store, frames, clock, options=None):
    from .media_tools import atlas
    options = options if isinstance(options, dict) else {}; width = int(options.get('width', max(1024, max(Image.open(f['path']).width for f in frames) + 4)))
    result = atlas(store, {**options, 'width': width, 'frames': [
        {'id': f['id'], 'path': f['path'], 'anchor': f['anchor'], 'duration': clock['durations_seconds'][i]} for i, f in enumerate(frames)]})
    result['clock'] = copy.deepcopy(clock)
    for i, row in enumerate(result['frames']):
        row.update(source_pts=clock['pts'][i], source_time_base=clock['time_base'], duration_ticks=clock['duration_ticks'][i],
            crop_rect=frames[i].get('crop_rect'), source_anchor=frames[i].get('source_anchor', frames[i]['anchor']))
    # Reopen the actual atlas and compare every packed byte to its source frame.
    packed = Image.open(result['path']).convert('RGBA'); decoded = []
    for frame, row in zip(frames, result['frames']):
        x, y, w, h = row['rect']; crop = packed.crop((x, y, x + w, y + h))
        if _pixel_hash(crop) != _pixel_hash(Image.open(frame['path'])):
            raise RuntimeError('Packed sprite pixels differ after atlas reopen')
        decoded.append({'id': frame['id'], 'pixel_sha256': _pixel_hash(crop), 'alpha_preserved': True})
    result['reopen'] = {'verified_frames': len(decoded), 'frames': decoded, 'method': 'independent PNG decode and exact RGBA crop comparison'}
    atomic_json(result['manifest'], result)
    return result


def encode_alpha_film(frames, clock, folder):
    """Encode lossless alpha video, then independently reopen pixels and timing."""
    import av
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    shape = None
    for i, frame in enumerate(frames):
        image = Image.open(frame['path']).convert('RGBA')
        if shape is None: shape = image.size
        if image.size != shape:
            raise ValueError('Film frames require one canvas size; normalize raw frame canvases first')
    base = _fraction(clock['time_base']); denominator = base.denominator
    relative = [(p - clock['pts'][0]) * base.numerator for p in clock['pts']]
    last_duration = clock['duration_ticks'][-1] * base; rate = 1 / last_duration; path = folder / 'film.mov'
    holds = {Fraction(p, denominator): d * base for p, d in zip(relative, clock['duration_ticks'])}
    with av.open(str(path), 'w', format='mov', options={'video_track_timescale': str(denominator)}) as container:
        stream = container.add_stream('qtrle', rate=rate); stream.width, stream.height = shape; stream.pix_fmt = 'argb'
        stream.time_base = Fraction(1, denominator); stream.codec_context.time_base = Fraction(1, denominator)
        def mux(packet):
            stamp = packet.pts * packet.time_base
            duration = holds[stamp] / packet.time_base
            if duration.denominator != 1:
                raise RuntimeError('Codec time base cannot represent the authored hold duration')
            packet.duration = int(duration); container.mux(packet)
        for i, frame in enumerate(frames):
            image = np.asarray(Image.open(frame['path']).convert('RGBA'))
            sample = av.VideoFrame.from_ndarray(image, format='rgba'); sample.pts = relative[i]; sample.time_base = Fraction(1, denominator)
            for packet in stream.encode(sample): mux(packet)
        for packet in stream.encode(None): mux(packet)
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_streams',
        '-show_entries', 'stream=time_base,width,height,pix_fmt,codec_name:frame=pts,duration,pkt_duration', '-of', 'json', str(path)],
        capture_output=True, text=True, check=True, timeout=60)
    parsed = json.loads(probe.stdout); streams = parsed['streams']; decoded = parsed['frames']
    if len(streams) != 1 or len(decoded) != len(frames):
        raise RuntimeError('Reopened alpha film has an incorrect stream or frame count')
    stream = streams[0]; native_base = _fraction(stream['time_base']); timestamps = [int(f['pts']) * native_base for f in decoded]
    expected = [p * base - clock['pts'][0] * base for p in clock['pts']]
    if timestamps != expected:
        raise RuntimeError('Codec/mux changed exact media presentation timestamps')
    durations = [int(f.get('duration', f.get('pkt_duration', 0))) * native_base for f in decoded]
    expected_durations = [d * base for d in clock['duration_ticks']]
    if durations != expected_durations:
        raise RuntimeError('Codec/mux changed frame hold durations: ' + str(durations) + ' versus ' + str(expected_durations))
    process = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', str(path), '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    hashes = []; frame_bytes = shape[0] * shape[1] * 4
    try:
        for frame in frames:
            payload = bytearray()
            while len(payload) < frame_bytes:
                chunk = process.stdout.read(frame_bytes - len(payload))
                if not chunk: break
                payload.extend(chunk)
            if len(payload) != frame_bytes or hashlib.sha256(payload).hexdigest() != _pixel_hash(Image.open(frame['path'])):
                raise RuntimeError('Independent film decode changed the source RGBA pixels')
            hashes.append(hashlib.sha256(payload).hexdigest())
        if process.stdout.read(1):
            raise RuntimeError('Film decoder produced unexpected extra frames')
        process.wait(timeout=30)
        if process.returncode:
            raise RuntimeError('Film decode failed: ' + process.stderr.read().decode(errors='replace'))
    finally:
        if process.poll() is None: process.kill(); process.wait()
    return {'path': str(path), 'sha256': file_sha256(path), 'codec': 'qtrle', 'pixel_format': stream['pix_fmt'],
        'frame_count': len(frames), 'time_base': str(native_base), 'pts': [int(f['pts']) for f in decoded],
        'duration_ticks': [int(x / native_base) for x in durations], 'duration_seconds': float(sum(durations)),
        'source_origin_seconds': clock['origin_seconds'], 'clock_map': 'film time plus source_origin_seconds equals source presentation time',
        'rgba_decode_sha256': hashes, 'alpha_preserved': True, 'verified_after_mux_close': True,
        'encoder_runtime': 'PyAV ' + av.__version__, 'independent_decoder': 'FFmpeg CLI raw RGBA and ffprobe source ticks'}


def normalize_frames(store, args):
    """Normalize canvases while retaining every original pixel/anchor/time relation."""
    raw = args.get('frames', [])
    if not raw or args.get('dimensionality', '2D') != '2D':
        raise ValueError('Frame normalization consumes actual frames for a declared 2D asset')
    if len({frame.get('id', str(i)) for i, frame in enumerate(raw)}) != len(raw):
        raise ValueError('Frame IDs must be unique')
    clock_args = copy.deepcopy(args)
    if 'times' not in args and 'pts' not in args and all('time_seconds' in f for f in raw): clock_args['times'] = [f['time_seconds'] for f in raw]
    if 'durations' not in args and all('duration' in f for f in raw): clock_args['durations'] = [f['duration'] for f in raw]
    clock = sample_clock(clock_args, len(raw)); decoded = []; base_gray = None; base_anchor = None; tracking = []
    for i, frame in enumerate(raw):
        path = _path(store, frame['path']); original = Image.open(path); image = original.convert('RGBA'); w, h = image.size
        anchor = np.asarray(frame.get('anchor', [w / 2, h / 2]), dtype=float)
        if anchor.shape != (2,) or not np.isfinite(anchor).all():
            raise ValueError('Frame anchor must contain two finite source-pixel coordinates')
        track = {'kind': 'authored_anchor' if 'anchor' in frame else 'generated_source_canvas_center'}
        if args.get('track_translation') and 'anchor' not in frame:
            import cv2
            pixels = np.asarray(image); gray = cv2.cvtColor(pixels[:, :, :3], cv2.COLOR_RGB2GRAY).astype(np.float32) * (pixels[:, :, 3] / 255)
            if base_gray is None:
                base_gray = gray; base_anchor = anchor.copy()
            if gray.shape != base_gray.shape:
                raise ValueError('Raw translation registration requires equal source dimensions')
            shift, confidence = cv2.phaseCorrelate(base_gray, gray, cv2.createHanningWindow((w, h), cv2.CV_32F))
            if not math.isfinite(confidence) or confidence < args.get('minimum_tracking_confidence', .2):
                raise ValueError('Raw frame correspondence is ambiguous at frame ' + str(i))
            anchor = base_anchor + shift; track = {'kind': 'inferred_global_pixel_translation', 'shift_pixels': list(shift), 'response': confidence,
                'scope': 'whole-frame translation registration; no semantic part or independent 3D inference'}
        tracking.append(track); alpha = image.getchannel('A'); box = alpha.getbbox() if args.get('trim', False) else (0, 0, w, h)
        if box is None: box = (0, 0, 1, 1)
        crop = image.crop(box); adjusted = anchor - box[:2]
        decoded.append({'id': frame.get('id', 'frame_' + str(i)), 'image': crop, 'source_path': str(path), 'source_sha256': file_sha256(path),
            'source_size': [w, h], 'source_mode': original.mode, 'source_anchor': anchor.tolist(), 'crop_rect': list(box), 'anchor': adjusted.tolist(),
            'alpha_basis': 'source alpha pixels' if 'A' in original.getbands() else 'source RGB retained as fully opaque'})
    left = max(float(f['anchor'][0]) for f in decoded); top = max(float(f['anchor'][1]) for f in decoded)
    for frame in decoded:
        ax, ay = frame['anchor']; frame['padding'] = [int(math.ceil(left - ax)), int(math.ceil(top - ay))]
    minimum = [max(f['image'].width + f['padding'][0] for f in decoded), max(f['image'].height + f['padding'][1] for f in decoded)]
    size = list(args.get('canvas_size', minimum))
    if len(size) != 2 or any(type(x) is not int for x in size) or min(size) < 1 or max(size) > 16384 or any(a < b for a, b in zip(size, minimum)):
        raise ValueError('Normalized canvas cannot contain the actual anchor-relative pixels')
    identity = {'sources': [f['source_sha256'] for f in decoded], 'clock': clock, 'args': args}; folder = _folder(store, 'normalized_frames', identity); frames = []
    for i, frame in enumerate(decoded):
        canvas = Image.new('RGBA', size, (0, 0, 0, 0)); canvas.paste(frame['image'], tuple(frame['padding'])); path = folder / f'frame_{i:06d}.png'; canvas.save(path)
        record = {k: v for k, v in frame.items() if k != 'image'}; record.update(path=str(path), pixel_sha256=_pixel_hash(canvas),
            anchor=(np.asarray(frame['anchor']) + frame['padding']).tolist(), source_pts=clock['pts'][i], source_time_base=clock['time_base'],
            duration_seconds=clock['durations_seconds'][i], tracking=tracking[i]); frames.append(record)
    atlas = _atlas(store, frames, clock, args.get('atlas', {})) if args.get('atlas', True) is not False else None
    film = encode_alpha_film(frames, clock, folder / 'film') if args.get('film') else None
    result = {'schema': 'imaginery.normalized-frames.v1', 'kind': 'normalized_frames', 'frames': frames, 'clock': clock, 'canvas_size': size,
        'atlas': atlas, 'film': film, 'resampling': 'none; integer crop/pad with exact per-frame anchor offset',
        'input_dimension': '2D', 'output_dimension': '2D', 'source_scope': 'preserved source pixels and explicit/inferred 2D anchors; no background removal'}
    manifest = folder / 'manifest.json'; result['manifest'] = str(manifest); atomic_json(manifest, result); return result


def _source_at(source, time, actor_motions=None, entity_ids=None):
    result = copy.deepcopy(source)
    if actor_motions:
        from .actors import sample_motion
        for aid, binding in actor_motions.items():
            actor = result.get('actors', {}).get(aid)
            if actor is None:
                raise ValueError('Projection actor binding references an unknown actor')
            binding = {'motion_id': binding} if isinstance(binding, str) else binding
            clip = actor['motions'][binding['motion_id']]
            local_time = (time - binding.get('start', 0)) * binding.get('speed', 1) + binding.get('offset', 0)
            posed = sample_motion(clip, actor['rig'], local_time, loop=binding.get('loop', False))
            actor['pose'] = posed['pose']; actor['root_translation'] = posed.get('root_translation', [0, 0, 0])
    if entity_ids is not None:
        chosen = set(entity_ids); lookup = {e['id']: e for e in result['entities']}
        if chosen - set(lookup):
            raise ValueError('Projection selection references an unknown source entity')
        for eid in chosen:
            parent = lookup[eid].get('parent')
            if parent and parent not in chosen:
                raise ValueError('Projection selections must retain their authored ancestor instances')
        for entity in result['entities']:
            entity['visible'] = entity.get('visible', True) and entity['id'] in chosen
        result['actors'] = {k: v for k, v in result.get('actors', {}).items() if v['entity_id'] in chosen}
    return result


def _envelope(source, store, times, actor_motions=None, entity_ids=None):
    from .snapshot import prepare_snapshot
    from .physics import scene_transforms, entity_meshes
    points = []
    for time in times:
        snapshot = prepare_snapshot(_source_at(source, time, actor_motions, entity_ids), store.project_dir, time=time)
        transforms, visible = scene_transforms(snapshot)
        for entity in snapshot['entities']:
            if not visible[entity['id']]: continue
            meshes, missing = entity_meshes(entity, store.project_dir)
            if missing:
                raise ValueError('Automatic camera envelope requires actual mesh bounds for ' + entity['id'])
            matrix = transforms[entity['id']]
            for mesh in meshes:
                v = np.asarray(mesh['vertices']) @ matrix[:3, :3].T + matrix[:3, 3]; lo, hi = v.min(axis=0), v.max(axis=0)
                points.extend([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    if not points:
        raise ValueError('Automatic camera envelope has no visible native geometry')
    return np.asarray(points)


def frame_camera(camera, points, pivot, width, height, margin=.08):
    """Fit one fixed sampled-pose envelope against both horizontal and vertical FOV."""
    from .reconstruction import camera_model, project_points
    if not 0 <= margin < .4:
        raise ValueError('Projection framing margin must lie in [0,.4)')
    model = camera_model(camera, width, height); basis = np.asarray(model['world_to_camera'])[:3, :3]
    relative = (np.asarray(points) - pivot) @ basis.T; safe_width = width - 1 - 2 * margin * width; safe_height = height - 1 - 2 * margin * height
    model['cx'], model['cy'] = (width - 1) / 2, (height - 1) / 2
    if model['projection'] == 'perspective':
        need = np.maximum(abs(relative[:, 0]) * model['fx'] / (safe_width / 2), abs(relative[:, 1]) * model['fy'] / (safe_height / 2)) - relative[:, 2]
        distance = max(float(need.max()), -float(relative[:, 2].min()) + .01) * 1.001
    else:
        extent = np.max(abs(relative[:, :2]), axis=0)
        focal = min(safe_width / max(2 * extent[0], .000001), safe_height / max(2 * extent[1], .000001))
        model['fx'] = model['fy'] = focal; distance = max(1., float(np.ptp(relative[:, 2])) + 1 - float(relative[:, 2].min()))
    position = np.asarray(pivot) - basis[2] * distance; matrix = np.eye(4); matrix[:3, :3] = basis; matrix[:3, 3] = -basis @ position
    model['world_to_camera'] = matrix.tolist(); depths = relative[:, 2] + distance
    model['near_m'] = max(.000001, float(depths.min()) * .5)
    combined = {**copy.deepcopy(camera), **model, 'far_clip': max(10., float(depths.max()) * 2)}
    projected, _ = project_points(points, model)
    return combined, {'method': 'one fixed camera fits union of actual sampled native bounds using both image axes',
        'sampled_bounds_min': np.min(points, axis=0).tolist(), 'sampled_bounds_max': np.max(points, axis=0).tolist(),
        'projected_bounds': [projected.min(axis=0).tolist(), projected.max(axis=0).tolist()],
        'distance_m': distance, 'margin_fraction': margin, 'autocenter_per_frame': False}


def _raster_cells(path, target, source_binding):
    """Explicit editable raster-cell conversion of the actual rendered appearance."""
    import cairosvg
    image = Image.open(path).convert('RGBA'); pixels = np.asarray(image); h, w = pixels.shape[:2]
    if h * w > 262144:
        raise ValueError('Editable raster-cell projection exceeds its 262144 cell budget')
    root = ET.Element('svg', {'xmlns': 'http://www.w3.org/2000/svg', 'width': str(w), 'height': str(h), 'viewBox': f'0 0 {w} {h}'})
    ET.SubElement(root, 'metadata').text = json.dumps(source_binding, sort_keys=True)
    layer = ET.SubElement(root, 'g', {'id': 'rendered_appearance'})
    for y, x in np.argwhere(pixels[:, :, 3] > 0):
        r, g, b, a = pixels[y, x]
        ET.SubElement(layer, 'rect', {'id': f'pixel_{x}_{y}', 'x': str(x), 'y': str(y), 'width': '1', 'height': '1',
            'fill': f'rgb({r},{g},{b})', 'fill-opacity': str(float(a) / 255)})
    raw = ET.tostring(root, encoding='utf-8'); target = Path(target); target.write_bytes(raw); preview = target.with_suffix('.png')
    cairosvg.svg2png(bytestring=raw, write_to=str(preview), output_width=w, output_height=h)
    decoded = np.asarray(Image.open(preview).convert('RGBA')).astype(float); original = pixels.astype(float)
    error = float(np.max(abs(decoded[:, :, :3] * decoded[:, :, 3:] / 255 - original[:, :, :3] * original[:, :, 3:] / 255)))
    if error > 2.01 or not np.array_equal(decoded[:, :, 3], original[:, :, 3]):
        raise RuntimeError('Raster-cell vector conversion changed alpha or exceeded its 2-level premultiplied color quantization')
    return {'path': str(target), 'preview': str(preview), 'profile': 'editable_raster_cells', 'cells': len(layer),
        'source_binding': source_binding, 'premultiplied_reopen_max_error_8bit': error, 'alpha_preserved': True,
        'semantic_scope': 'per-pixel editable rectangles from actual native appearance; not inferred clean part contours'}


def project_3d(service, args):
    from .reconstruction import camera_model, project_points
    from .store import evaluate_timeline
    store = service.store; source = store.snapshot(); basis = source_basis(source, store.project_dir); clock = sample_clock(args)
    width, height = int(args.get('width', 128)), int(args.get('height', 128))
    if min(width, height) < 2 or max(width, height) > 4096:
        raise ValueError('Native projection dimensions must lie in 2..4096')
    pivot = np.asarray(args.get('pivot_world', [0, 0, 0]), dtype=float)
    if pivot.shape != (3,) or not np.isfinite(pivot).all():
        raise ValueError('Sprite pivot requires a finite authored source-world point')
    views = copy.deepcopy(args.get('views', [{'id': 'camera', 'camera': source['camera']}]))
    if not views or len(views) > 32 or len({v.get('id') for v in views}) != len(views) or any(not isinstance(v.get('id'), str) or not v['id'] for v in views):
        raise ValueError('Projection views require 1..32 unique stable IDs')
    profile = args.get('vector_profile')
    if profile not in (None, 'raster_cells'):
        raise ValueError('Native projection supports the explicit raster_cells vector appearance profile')
    points = _envelope(source, store, clock['times_seconds'], args.get('actor_motions'), args.get('entity_ids')) if args.get('auto_frame', True) else None
    folder = _folder(store, 'projection_3d', {'basis': basis, 'args': args}); input_path = folder / 'source.json'; atomic_json(input_path, source)
    view_results = []
    for view_index, view in enumerate(views):
        camera = copy.deepcopy(view.get('camera', source['camera'])); framing = None
        if points is not None:
            if view.get('follow_timeline'):
                raise ValueError('A fixed union envelope and an authored moving camera require separate declared views')
            camera, framing = frame_camera(camera, points, pivot, width, height, args.get('margin', .08))
        else:
            camera = {**camera, **camera_model(camera, width, height)}
        view_folder = folder / ('view_' + str(view_index)); view_folder.mkdir(exist_ok=True); frames = []; vectors = []
        for i, time in enumerate(clock['times_seconds']):
            frame_source = _source_at(source, time, args.get('actor_motions'), args.get('entity_ids'))
            active_camera = camera
            if view.get('follow_timeline'):
                authored = evaluate_timeline(source, time)['camera']; active_camera = {**authored, **camera_model(authored, width, height)}
            settings = {**args.get('settings', {}), 'width': width, 'height': height, 'spp': int(args.get('spp', 8)),
                'transparent_background': True, 'denoise': False}
            jid = service.manager.submit(frame_source, store.project_dir, settings, camera_override=active_camera,
                timeline_override={'time': time, 'evaluate': True})
            job = service.manager.wait(jid, timeout=float(args.get('timeout_seconds', 3600)))
            if job['status'] not in ('completed', 'completed_stale') or not job.get('result', {}).get('alpha', {}).get('enabled'):
                raise RuntimeError('Native alpha projection did not complete: ' + json.dumps({'job_id': jid, 'status': job['status'], 'error': job.get('error')}))
            native = job['result']; image = Image.open(native['paths']['png'])
            if image.mode != 'RGBA' or native['alpha'].get('background_inferred_from_rgb') is not False:
                raise RuntimeError('Projection requires actual native film alpha')
            anchor, depth = project_points([pivot], camera_model(active_camera, width, height)); anchor = anchor[0]
            if depth[0] <= 0:
                raise ValueError('Authored sprite pivot lies behind the selected camera')
            box = image.getchannel('A').getbbox() if args.get('trim', False) else (0, 0, width, height)
            if box is None: box = (0, 0, 1, 1)
            cropped = image.crop(box); path = view_folder / f'frame_{i:06d}.png'; cropped.save(path)
            frame = {'id': view['id'] + ':' + str(i), 'path': str(path), 'pixel_sha256': _pixel_hash(cropped),
                'source_pts': clock['pts'][i], 'source_time_base': clock['time_base'], 'duration_seconds': clock['durations_seconds'][i],
                'source_anchor': anchor.tolist(), 'anchor': (anchor - box[:2]).tolist(), 'crop_rect': list(box), 'source_size': [width, height],
                'pivot_world': pivot.tolist(), 'camera': active_camera, 'job_id': jid, 'native_frame_metadata': native['paths']['metadata'],
                'native_alpha_path': native['paths']['alpha_exr'], 'alpha': native['alpha'], 'source_revision': source['revision'],
                'input_basis': job['input_basis'], 'render_snapshot_sha256': native['snapshot_sha256']}
            frames.append(frame)
            if profile == 'raster_cells':
                vectors.append(_raster_cells(path, view_folder / f'frame_{i:06d}.svg',
                    {'source_id': source['id'], 'revision': source['revision'], 'view_id': view['id'], 'source_pts': clock['pts'][i],
                        'time_base': clock['time_base'], 'entity_ids': args.get('entity_ids', [e['id'] for e in source['entities']]), 'camera': active_camera}))
        atlas = _atlas(store, frames, clock, args.get('atlas')) if args.get('atlas', True) is not False else None
        film_frames = frames
        if args.get('film') and args.get('trim'):
            # Film keeps the fixed native canvas. Sprite crop metadata remains
            # separate and never recenters the camera or authored pivot.
            film_frames = [{'path': json.loads(Path(f['native_frame_metadata']).read_text())['paths']['png']} for f in frames]
        film = encode_alpha_film(film_frames, clock, view_folder / 'film') if args.get('film') else None
        view_results.append({'id': view['id'], 'camera': camera, 'framing': framing, 'frames': frames, 'atlas': atlas, 'film': film, 'vectors': vectors})
    result = {'schema': 'imaginery.scene-projection.v1', 'kind': 'projection_3d', 'views': view_results, 'clock': clock,
        'source_id': source['id'], 'source_revision': source['revision'], 'source_basis': basis, 'source_path': str(input_path),
        'source_entity_ids': [e['id'] for e in source['entities']], 'source_material_ids': sorted(source['materials']),
        'selected_entity_ids': args.get('entity_ids'), 'actor_motion_bindings': args.get('actor_motions', {}), 'pivot_world': pivot.tolist(),
        'alpha_basis': 'actual native film coverage; never background color inference', 'vector_profile': profile}
    result['manifest'] = str(folder / 'manifest.json'); atomic_json(result['manifest'], result); return result


_SHAPE_ATTRIBUTES = {
    'rect': {'x', 'y', 'width', 'height', 'rx', 'ry'}, 'circle': {'cx', 'cy', 'r'},
    'ellipse': {'cx', 'cy', 'rx', 'ry'}, 'line': {'x1', 'y1', 'x2', 'y2'},
    'polygon': {'points', 'point_ids'}, 'polyline': {'points', 'point_ids'}, 'path': {'d'},
}
_PAINT = {'fill', 'stroke', 'stroke_width', 'fill_rule', 'stroke_linecap', 'stroke_linejoin', 'opacity'}
_TRANSFORM_DEFAULTS = {'position': [0., 0.], 'anchor': [0., 0.], 'scale': [1., 1.], 'rotation_deg': 0., 'opacity': 1.}


def _finite_value(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool): return math.isfinite(value)
    if isinstance(value, list): return all(_finite_value(x) for x in value)
    return False


def _shape_value(shape, field):
    if field not in shape:
        raise ValueError('Vector track addresses an unauthored shape property')
    return shape[field]


def validate_vector_clip(clip):
    """Admit an explicit editable geometry/transform/precomposition subset."""
    clip = copy.deepcopy(clip)
    if set(clip) - {'schema', 'width', 'height', 'layers', 'profile', 'duration_seconds', 'metadata'}:
        raise ValueError('Unsupported vector clip wrapper/feature')
    if clip.get('schema', 'imaginery.vector-clip.v1') != 'imaginery.vector-clip.v1' or clip.get('profile', 'basic_geometry_v1') != 'basic_geometry_v1':
        raise ValueError('Unsupported editable vector feature profile')
    width, height = clip.get('width'), clip.get('height')
    if type(width) is not int or type(height) is not int or min(width, height) <= 0 or max(width, height) > 16384:
        raise ValueError('Vector clip requires valid pixel dimensions')
    layers = clip.get('layers', []); ids = [l.get('id') for l in layers]
    if not layers or len(layers) > 2048 or len(set(ids)) != len(ids) or any(not isinstance(x, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.:-]*', x) for x in ids):
        raise ValueError('Vector layers need unique stable XML-compatible IDs')
    lookup = dict(zip(ids, layers))
    for layer in layers:
        if set(layer) - {'id', 'parent', 'type', 'shapes', 'transform', 'clock', 'duration_seconds', 'tracks', 'visible'}:
            raise ValueError('Unsupported required vector layer feature on ' + layer['id'])
        if layer.get('type', 'shape') not in {'shape', 'group', 'precomp'}:
            raise ValueError('Unsupported vector layer type')
        seen = {layer['id']}; parent = layer.get('parent')
        while parent:
            if parent not in lookup or parent in seen:
                raise ValueError('Vector layer hierarchy is missing a parent or contains a cycle')
            seen.add(parent); parent = lookup[parent].get('parent')
        transform = {**copy.deepcopy(_TRANSFORM_DEFAULTS), **layer.get('transform', {})}
        if set(transform) != set(_TRANSFORM_DEFAULTS) or any(np.asarray(transform[k]).shape != (2,) or not _finite_value(transform[k]) for k in ('position', 'anchor', 'scale')) or not _finite_value(transform['rotation_deg']) or not isinstance(transform['rotation_deg'], (int, float)) or not isinstance(transform['opacity'], (int, float)) or not 0 <= transform['opacity'] <= 1 or any(x == 0 for x in transform['scale']):
            raise ValueError('Vector layer transform/opacity is invalid')
        layer['transform'] = transform; clock = layer.setdefault('clock', {})
        if set(clock) - {'start', 'scale', 'offset', 'quantize_fps', 'loop_duration'}:
            raise ValueError('Unsupported vector precomposition clock feature')
        for field, value in clock.items():
            number = _fraction(value)
            if field in ('scale', 'quantize_fps', 'loop_duration') and number <= 0:
                raise ValueError('Vector clock scale/grid/loop duration must be positive')
        if layer.get('duration_seconds') is not None and _fraction(layer['duration_seconds']) <= 0:
            raise ValueError('Vector layer duration must be positive')
        shapes = layer.setdefault('shapes', []); shape_ids = [s.get('id') for s in shapes]
        if len(shape_ids) != len(set(shape_ids)) or any(not isinstance(x, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.:-]*', x) for x in shape_ids):
            raise ValueError('Vector shapes need stable unique identities within their layer')
        shape_lookup = dict(zip(shape_ids, shapes))
        for shape in shapes:
            kind = shape.get('type')
            if kind not in _SHAPE_ATTRIBUTES or set(shape) - (_SHAPE_ATTRIBUTES[kind] | _PAINT | {'id', 'type'}):
                raise ValueError('Unsupported vector geometry/effect requires an explicit alternate profile')
            if kind in {'polygon', 'polyline'}:
                points = np.asarray(shape.get('points'), dtype=float)
                if points.ndim != 2 or points.shape[1] != 2 or len(points) < (3 if kind == 'polygon' else 2) or not np.isfinite(points).all():
                    raise ValueError('Vector point geometry is invalid')
                if 'point_ids' in shape and (len(shape['point_ids']) != len(points) or len(set(shape['point_ids'])) != len(points)):
                    raise ValueError('Vector correspondence point IDs do not match its geometry')
            for field, value in shape.items():
                if field in {'id', 'type', 'points', 'point_ids', 'd', 'fill', 'stroke', 'fill_rule', 'stroke_linecap', 'stroke_linejoin'}: continue
                if not _finite_value(value): raise ValueError('Vector coordinates must be finite')
            for field in ('fill', 'stroke'):
                if field in shape: _svg_color(shape[field])
        written = set()
        for track in layer.get('tracks', []):
            prop = track.get('property'); interpolation = track.get('interpolation', 'linear')
            if prop in written or interpolation not in ('linear', 'step'):
                raise ValueError('Vector channel has conflicting writers or unsupported interpolation')
            written.add(prop)
            if prop in transform: template = transform[prop]
            else:
                parts = str(prop).split('.')
                if len(parts) != 3 or parts[0] != 'shape' or parts[1] not in shape_lookup:
                    raise ValueError('Vector track target is missing')
                shape = shape_lookup[parts[1]]; template = _shape_value(shape, parts[2])
                if parts[2] == 'points' and (not shape.get('point_ids') or track.get('point_ids') != shape['point_ids']):
                    raise ValueError('Animated vector points require identical authored correspondence IDs; reordering is not inferred')
            keys = track.get('keyframes', []); times = [_fraction(k['time']) for k in keys]
            if not keys or any(a >= b for a, b in zip(times, times[1:])):
                raise ValueError('Vector keyframe clocks must be strictly increasing')
            for key in keys:
                value = key['value']
                if np.asarray(value).shape != np.asarray(template).shape:
                    raise ValueError('Vector key topology differs from its authored target')
                if interpolation == 'linear' and not _finite_value(value):
                    raise ValueError('Vector path/string interpolation needs authored compatible numeric correspondence or STEP')
                if isinstance(template, str) and not isinstance(value, str):
                    raise ValueError('Vector STEP values must match their target type')
    clip['schema'] = 'imaginery.vector-clip.v1'; clip['profile'] = 'basic_geometry_v1'; return clip


def _svg_color(value):
    if isinstance(value, list) and len(value) in (3, 4) and _finite_value(value):
        if any(not 0 <= x <= 255 for x in value[:3]) or len(value) == 4 and not 0 <= value[3] <= 1:
            raise ValueError('Vector color requires RGB in 0..255 and alpha in 0..1')
        return 'rgba(' + ','.join(str(x) for x in value[:3]) + ',' + str(value[3] if len(value) == 4 else 1) + ')'
    if not isinstance(value, str) or not re.fullmatch(r'(?:#[A-Fa-f0-9]{3,8}|[A-Za-z]+|rgba?\([0-9.,%\s]+\))', value):
        raise ValueError('Unsupported vector color or external paint resource')
    return value


def _key_value(track, time):
    keys = track['keyframes']; moments = [_fraction(k['time']) for k in keys]
    if time <= moments[0]: return copy.deepcopy(keys[0]['value'])
    if time >= moments[-1]: return copy.deepcopy(keys[-1]['value'])
    index = next(i for i in range(len(keys) - 1) if moments[i] <= time < moments[i + 1])
    if track.get('interpolation', 'linear') == 'step': return copy.deepcopy(keys[index]['value'])
    amount = float((time - moments[index]) / (moments[index + 1] - moments[index]))
    a, b = np.asarray(keys[index]['value']), np.asarray(keys[index + 1]['value']); value = a * (1 - amount) + b * amount
    return value.tolist()


def sample_vector_clip(clip, time):
    clip = validate_vector_clip(clip); global_time = _fraction(time); layers = {l['id']: l for l in clip['layers']}; evaluated = {}
    def visit(lid):
        if lid in evaluated: return evaluated[lid]
        layer = copy.deepcopy(layers[lid]); parent = visit(layer['parent']) if layer.get('parent') else None
        parent_time = _fraction(parent['local_time_fraction']) if parent else global_time; clock = layer['clock']; start = _fraction(clock.get('start', 0))
        local = (parent_time - start) * _fraction(clock.get('scale', 1)) + _fraction(clock.get('offset', 0))
        if clock.get('loop_duration'): local %= _fraction(clock['loop_duration'])
        if clock.get('quantize_fps'):
            fps = _fraction(clock['quantize_fps']); index = local * fps; local = Fraction(index.numerator // index.denominator, 1) / fps
        shown = layer.get('visible', True) and (parent is None or parent['visible']) and parent_time >= start
        if layer.get('duration_seconds') is not None: shown = shown and 0 <= local < _fraction(layer['duration_seconds'])
        for track in layer.get('tracks', []):
            prop = track['property']; value = _key_value(track, local)
            if prop in layer['transform']: layer['transform'][prop] = value
            else:
                _, sid, field = prop.split('.'); next(s for s in layer['shapes'] if s['id'] == sid)[field] = value
        t = layer['transform']; angle = math.radians(t['rotation_deg']); c, s = math.cos(angle), math.sin(angle)
        linear = np.array([[c, -s], [s, c]]) @ np.diag(t['scale']); local_matrix = np.eye(3); local_matrix[:2, :2] = linear
        local_matrix[:2, 2] = np.asarray(t['position']) - linear @ np.asarray(t['anchor'])
        world = np.asarray(parent['world_matrix']) @ local_matrix if parent else local_matrix
        layer.update(local_time_fraction=str(local), local_time_seconds=float(local), visible=bool(shown), local_matrix=local_matrix.tolist(),
                     world_matrix=world.tolist(), world_anchor=(world @ np.r_[t['anchor'], 1])[:2].tolist())
        evaluated[lid] = layer; return layer
    for layer in clip['layers']: visit(layer['id'])
    root = ET.Element('svg', {'xmlns': 'http://www.w3.org/2000/svg', 'width': str(clip['width']), 'height': str(clip['height']), 'viewBox': f"0 0 {clip['width']} {clip['height']}"})
    def draw(lid, parent):
        layer = evaluated[lid]
        if not layer['visible']: return
        m = np.asarray(layer['local_matrix']); coefficients = [m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2]]
        group = ET.SubElement(parent, 'g', {'id': lid, 'transform': 'matrix(' + ' '.join(str(x) for x in coefficients) + ')', 'opacity': str(layer['transform']['opacity'])})
        for shape in layer['shapes']:
            attributes = {'id': lid + ':' + shape['id']}
            for key, value in shape.items():
                if key in {'id', 'type', 'point_ids'}: continue
                if key == 'points': value = ' '.join(','.join(str(v) for v in p) for p in value)
                elif key in ('fill', 'stroke'): value = _svg_color(value)
                attributes[key.replace('_', '-')] = str(value)
            ET.SubElement(group, shape['type'], attributes)
        for child in clip['layers']:
            if child.get('parent') == lid: draw(child['id'], group)
    for layer in clip['layers']:
        if not layer.get('parent'): draw(layer['id'], root)
    return ET.tostring(root, encoding='utf-8'), {'time_fraction': str(global_time), 'layers': evaluated}


def vector_clip(store, args):
    import cairosvg
    if args.get('asset_id'):
        asset = store.source.get('media_assets', {}).get(args['asset_id'])
        if not asset or not asset.get('source_path'): raise ValueError('Editable vector clip source is missing')
        clip = json.loads(_path(store, asset['source_path']).read_text())
    elif args.get('path'):
        clip = json.loads(_path(store, args['path']).read_text())
    else:
        clip = copy.deepcopy(args['clip'])
    for edit in args.get('edits', []):
        layer = next((l for l in clip.get('layers', []) if l['id'] == edit['layer_id']), None)
        if layer is None or 'id' in edit['patch']:
            raise ValueError('Vector edit must preserve a current stable layer identity')
        for key, value in edit['patch'].items():
            if isinstance(value, dict) and isinstance(layer.get(key), dict): layer[key].update(copy.deepcopy(value))
            else: layer[key] = copy.deepcopy(value)
    clip = validate_vector_clip(clip); clock = sample_clock(args); folder = _folder(store, 'vector_clip', {'clip': clip, 'args': args})
    source_path = folder / 'source.json'; atomic_json(source_path, clip)
    if digest(validate_vector_clip(json.loads(source_path.read_text()))) != digest(clip):
        raise RuntimeError('Editable vector source changed on JSON reopen')
    frames = []; samples = []
    for i, ticks in enumerate(clock['pts']):
        exact = ticks * _fraction(clock['time_base']); raw, sample = sample_vector_clip(clip, exact)
        svg = folder / f'frame_{i:06d}.svg'; png = folder / f'frame_{i:06d}.png'; svg.write_bytes(raw)
        ET.parse(svg); cairosvg.svg2png(bytestring=raw, write_to=str(png), output_width=clip['width'], output_height=clip['height'])
        image = Image.open(png).convert('RGBA'); frames.append({'id': 'frame_' + str(i), 'path': str(png), 'vector_path': str(svg),
            'pixel_sha256': _pixel_hash(image), 'anchor': args.get('anchor', [clip['width'] / 2, clip['height'] / 2]),
            'source_pts': ticks, 'source_time_base': clock['time_base'], 'duration_seconds': clock['durations_seconds'][i]}); samples.append(sample)
    result = {'schema': 'imaginery.timed-vector.v1', 'kind': 'vector_clip', 'source_path': str(source_path), 'source_sha256': file_sha256(source_path),
        'profile': clip['profile'], 'clock': clock, 'frames': frames, 'samples': samples, 'layer_ids': [l['id'] for l in clip['layers']],
        'editable': True, 'clock_semantics': 'nested rational affine clocks, optional exact fixed-grid quantization, authored local channels',
        'atlas': _atlas(store, frames, clock, args.get('atlas')) if args.get('atlas', True) is not False else None,
        'film': encode_alpha_film(frames, clock, folder / 'film') if args.get('film') else None}
    result['manifest'] = str(folder / 'manifest.json'); atomic_json(result['manifest'], result); return result


def dispatch_projection(service, name, args):
    revision = service.store.source['revision']
    if args.get('expected_revision', revision) != revision:
        raise RevisionConflict('Media production has a stale source revision')
    if name == 'media.project_3d': result = project_3d(service, args)
    elif name == 'media.normalize_frames': result = normalize_frames(service.store, args)
    elif name == 'media.vector_clip': result = vector_clip(service.store, args)
    else: raise ValueError('Unknown media projection route')
    source = service.store.snapshot()
    if source['revision'] != revision:
        raise RevisionConflict('Source changed during media production; derived bytes remain at ' + result['manifest'])
    files = {}; fields = {'path', 'manifest', 'preview', 'source_path', 'vector_path', 'native_frame_metadata', 'native_alpha_path'}
    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in fields and isinstance(item, str):
                    path = _path(service.store, item)
                    if path.is_file(): files[str(path.resolve())] = file_sha256(path)
                elif isinstance(item, (dict, list)): collect(item)
        elif isinstance(value, list):
            for item in value: collect(item)
    collect(result); mid = args.get('id', result['kind'] + '_' + digest({'manifest': file_sha256(result['manifest']), 'source_id': source['id']})[:16])
    def local(path):
        path = Path(path).resolve()
        return str(path.relative_to(service.store.project_dir)) if path.is_relative_to(service.store.project_dir) else str(path)
    entry = {'id': mid, 'kind': result['kind'], 'manifest': local(result['manifest']), 'clock': result['clock'],
        'files': [{'path': local(path), 'sha256': sha} for path, sha in sorted(files.items())], 'source_revision': revision}
    if result.get('source_path'): entry['source_path'] = local(result['source_path'])
    source.setdefault('media_assets', {})[mid] = entry
    existing = {a['path'] for a in source['assets']}
    for file in entry['files']:
        if file['path'] not in existing:
            source['assets'].append({'id': mid + ':' + digest(file['path'])[:12], 'kind': 'media', **file}); existing.add(file['path'])
    commit = service.store.execute('source.replace', {'source': source, 'script': 'native:' + name}, revision)
    return {**result, 'id': mid, 'revision': commit['revision'], 'registered_files': len(files)}

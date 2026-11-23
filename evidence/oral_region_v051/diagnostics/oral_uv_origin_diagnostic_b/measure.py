"""Sample exact retained B OBJ/PLY UVs using its actual native bitmap runtime.

Only scratch outputs are written. This does not alter textures, UVs, materials,
the retained project, application code, or frozen consumer code.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import drjit as dr
import mitsuba as mi
import numpy as np
from PIL import Image

ATTEMPT = Path('/workspace/scratch/fd1dccedd6db/oral_region_native/attempt_b')
PROJECT = ATTEMPT / 'project'
OUT = Path(__file__).resolve().parent
INPUTS = {}


def file(path):
    path = path.resolve()
    INPUTS[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path


def read_json(path):
    return json.loads(file(path).read_text())


def load_npz(path):
    with np.load(file(path), allow_pickle=False) as archive:
        return {key: archive[key].copy() for key in archive.files}


def obj(path):
    vertices, uv, faces, uv_faces = [], [], [], []
    for line in file(path).read_text().splitlines():
        values = line.split()
        if not values:
            continue
        if values[0] == 'v':
            vertices.append([float(value) for value in values[1:4]])
        elif values[0] == 'vt':
            uv.append([float(value) for value in values[1:3]])
        elif values[0] == 'f':
            corners = [[int(index) - 1 for index in value.split('/')[:2]] for value in values[1:]]
            for i in range(1, len(corners) - 1):
                triangle = np.asarray([corners[0], corners[i], corners[i + 1]])
                faces.append(triangle[:, 0]); uv_faces.append(triangle[:, 1])
    vertices, uv, faces, uv_faces = map(np.asarray, (vertices, uv, faces, uv_faces))
    parent = list(range(len(vertices)))
    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for row in faces:
        for j in row[1:]:
            parent[root(int(j))] = root(int(row[0]))
    component_numbers = {}
    components = np.asarray([component_numbers.setdefault(root(i), len(component_numbers)) for i in range(len(vertices))])
    return vertices, uv, faces, uv_faces, components


def srgb(value):
    return np.where(value <= .0031308, value * 12.92, 1.055 * np.maximum(value, 0) ** (1 / 2.4) - .055)


def linear(value):
    return np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4)


def bitmap(spec):
    mapping = (mi.ScalarTransform3f.translate(spec.get('uv_offset', [0, 0]))
               @ mi.ScalarTransform3f.rotate(spec.get('uv_rotation', 0))
               @ mi.ScalarTransform3f.scale(spec.get('uv_scale', [1, 1])))
    return mi.load_dict({'type': 'bitmap', 'filename': str(file(PROJECT / spec['path'])),
                         'raw': spec.get('color_space', 'sRGB').lower() == 'linear',
                         'filter_type': spec.get('filter', 'bilinear'),
                         'wrap_mode': spec.get('wrap', 'repeat'), 'to_uv': mapping})


def evaluate(texture, uv):
    interaction = mi.SurfaceInteraction3f()
    interaction.uv = mi.Point2f(mi.Float(uv[:, 0].tolist()), mi.Float(uv[:, 1].tolist()))
    value = texture.eval_3(interaction)
    dr.eval(value)
    return np.asarray(value).T.astype(float)


def top_origin_bilinear(image, uv):
    # Exact bitmap centre convention, bilinear after the declared sRGB decode.
    uv = uv.astype(np.float32).astype(np.float64)
    image = linear(np.asarray(image, dtype=float)[..., :3] / 255)
    height, width = image.shape[:2]
    x = uv[:, 0] * width - .5; y = uv[:, 1] * height - .5
    x0 = np.floor(x).astype(int); y0 = np.floor(y).astype(int)
    dx = x - x0; dy = y - y0
    result = np.zeros((len(uv), 3))
    for xi, wx in ((x0, 1 - dx), (x0 + 1, dx)):
        for yi, wy in ((y0, 1 - dy), (y0 + 1, dy)):
            result += image[np.clip(yi, 0, height - 1), np.clip(xi, 0, width - 1)] * (wx * wy)[:, None]
    return result


def colours(values):
    rgb = srgb(values)
    black = rgb.max(axis=1) < 1 / 255
    red = ~black & ((rgb[:, 0] - rgb[:, 1]) >= .08) & ((rgb[:, 0] - rgb[:, 2]) >= .08)
    gray = ~black & ~red & ((rgb.max(axis=1) - rgb.min(axis=1)) <= .08)
    return {'sample_count': len(rgb), 'mean_srgb_255': (rgb.mean(axis=0) * 255).tolist(),
            'black_count': int(black.sum()), 'red_dominant_count': int(red.sum()),
            'near_neutral_count': int(gray.sum()), 'other_count': int((~(black | red | gray)).sum())}


def main():
    mi.set_variant('llvm_ad_rgb'); dr.set_thread_count(2)
    source = read_json(ATTEMPT / 'authored-source.json')
    snapshot = read_json(ATTEMPT / 'peak-mouth-snapshot.json')
    render = read_json(ATTEMPT / 'peak-mouth-native.json')
    contract = read_json(ATTEMPT / 'contract.json')
    actor = source['actors']['face-actor']; oral = actor['oral_region']
    native_entity = next(row for row in snapshot['entities'] if row['id'] == actor['entity_id'])
    helper_path = file(ATTEMPT / 'qualification-code/tools/consume_face_normal_v051.py')
    module_spec = importlib.util.spec_from_file_location('face_decoder', helper_path)
    face = importlib.util.module_from_spec(module_spec); module_spec.loader.exec_module(face)
    native_parts = {row['id']: row for row in face._parts(native_entity)}
    rest_parts = {row['id']: row for row in actor['rest_mesh']['parts']}
    app = ATTEMPT / 'qualification-code/app/imaginery'
    for name in ('oral_makehuman.py', 'renderer.py', 'assets.py'):
        file(app / name)
    material_specs = {}
    sampled = {}
    result = []
    figures = {}
    for component in oral['components']:
        part_id, role = component['part_id'], component['role']
        original, uv, source_faces, source_uv_faces, components = obj(PROJECT / component['source']['obj']['path'])
        correspondence = load_npz(PROJECT / component['source']['correspondence']['path'])
        rest_part = rest_parts[part_id]
        material = source['materials'][rest_part['material']]
        spec = material['textures']['base_color']; material_specs[material['id']] = spec
        texture = bitmap(spec)
        image = np.asarray(Image.open(file(PROJECT / spec['path'])))
        face_ids = correspondence['source_face_indices']
        assert np.array_equal(correspondence['source_triangle_vertices'], source_faces[face_ids])
        assert np.array_equal(correspondence['source_triangle_uv_indices'], source_uv_faces[face_ids])
        file(PROJECT / native_parts[part_id]['path'])
        _, native_faces, _, native_uv = face._native_arrays(native_parts[part_id], PROJECT)
        source_corners = uv[source_uv_faces[face_ids]]
        native_corners = native_uv[native_faces]
        current = native_corners.mean(axis=1).astype(float)
        flipped = current.copy(); flipped[:, 1] = 1 - flipped[:, 1]
        actual_rgb = evaluate(texture, current)
        proposed_rgb = evaluate(texture, flipped)
        cpu_top = top_origin_bilinear(image, current)
        cpu_bottom = top_origin_bilinear(image, np.column_stack((current[:, 0], 1 - current[:, 1])))
        per_component = []
        component_ids = components[source_faces[face_ids, 0]]
        assert np.all(components[source_faces[face_ids]] == component_ids[:, None])
        for component_id in np.unique(component_ids):
            selected = np.flatnonzero(component_ids == component_id)
            per_component.append({'source_connected_component': int(component_id), 'source_vertex_count': int(np.count_nonzero(components == component_id)),
                                  'current': colours(actual_rgb[selected]), 'v_origin_converted': colours(proposed_rgb[selected])})
        row = {'part_id': part_id, 'role': role, 'source_connected_component_count': len(per_component),
               'source_uv_to_actual_ply_corner_max_component_error': float(np.abs(source_corners - native_corners).max()),
               'current': colours(actual_rgb), 'v_origin_converted': colours(proposed_rgb),
               'actual_native_vs_independent_top_origin_rgb_max_component_error': float(np.abs(actual_rgb - cpu_top).max()),
               'actual_native_vs_bottom_origin_rgb_mean_abs_component_error': float(np.abs(actual_rgb - cpu_bottom).mean()),
               'per_component': per_component}
        result.append(row)
        sampled[role + '_source_triangle_indices'] = face_ids
        sampled[role + '_source_component_ids'] = component_ids
        sampled[role + '_current_uv'] = current
        sampled[role + '_v_origin_converted_uv'] = flipped
        sampled[role + '_current_linear_rgb'] = actual_rgb
        sampled[role + '_v_origin_converted_linear_rgb'] = proposed_rgb
        if role in ('upper_teeth', 'lower_teeth'):
            figures[role] = current

    # This figure plots measured sampling coordinates over the unmodified source
    # image. It is a UV diagnostic, not a rendered appearance prediction.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    image_path = PROJECT / material_specs['oral-teeth']['path']
    image = Image.open(image_path).convert('RGB')
    fig, axes = plt.subplots(1, 2, figsize=(12, 7), dpi=150)
    for ax, title, flip in zip(axes, ('Current native UV', 'V-origin conversion only'), (False, True)):
        ax.imshow(image, extent=(0, 1, 1, 0))
        for role, colour in (('upper_teeth', '#20c8ff'), ('lower_teeth', '#f6d330')):
            coords = figures[role].copy()
            if flip:
                coords[:, 1] = 1 - coords[:, 1]
            ax.scatter(coords[:, 0], coords[:, 1], s=.5, color=colour, alpha=.65, label=role.replace('_', ' '))
        ax.set_title(title); ax.set_xlim(0, 1); ax.set_ylim(1, 0)
        ax.set_xlabel('U'); ax.set_ylabel('Image-top V')
        ax.legend(loc='upper center', bbox_to_anchor=(.5, -.09), ncol=2, markerscale=6)
    fig.suptitle('Actual native bitmap sampling at every source dental triangle centre')
    fig.tight_layout(); fig.savefig(OUT / 'tooth-uv-origin-comparison.png'); plt.close(fig)
    np.savez_compressed(OUT / 'native-bitmap-samples.npz', **sampled)
    unchanged = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in INPUTS.items()}
    assert all(unchanged.values())
    report = {
        'schema': 'imaginery.read-only-oral-uv-origin-diagnostic.v051',
        'attempt': str(ATTEMPT), 'implementation_hash': contract['implementation_hash'],
        'runtime': {'mitsuba': mi.__version__, 'drjit': dr.__version__, 'variant': mi.variant(), 'threads': 2,
                    'matches_actual_renderer_version': mi.__version__ == render['job']['result']['renderer']['version']
                       and dr.__version__ == render['job']['result']['renderer']['drjit_version']
                       and mi.variant() == render['job']['result']['renderer']['variant']},
        'scope': 'Actual retained OBJ tooth shell triangles and actual peak-frame PLY UV corners sampled with the same native bitmap runtime, declared image, sRGB decoding, clamp wrap, bilinear filter and identity material UV transform. V-origin-converted results are numeric only; no project or rendered source modified.',
        'classification': 'Descriptive only. From actual linear RGB converted to sRGB: black=max(R,G,B)<1/255; red dominant=R-G>=0.08 and R-B>=0.08; near neutral=max-min<=0.08 outside black/red; remaining=other. These labels are not acceptance thresholds.',
        'material_descriptors': material_specs,
        'parts': result,
        'inputs_unchanged': all(unchanged.values()),
        'input_count': len(INPUTS),
        'texture_recoloured': False, 'geometry_modified': False, 'visual_acceptance': None,
    }
    (OUT / 'measurements.json').write_text(json.dumps(report, indent=2) + '\n')
    (OUT / 'input-identities.json').write_text(json.dumps({'files': INPUTS, 'unchanged_after': unchanged}, indent=2) + '\n')
    print(json.dumps({'runtime': report['runtime'], 'parts': [{k: v for k, v in row.items() if k != 'per_component'} for row in result]}, indent=2))


if __name__ == '__main__':
    main()

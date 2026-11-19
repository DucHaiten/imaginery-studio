"""A retained, continuously surfaced pelican and a pedal-constrained leg rig.

The anatomy is authored as native meshes. Feather vanes, quills and selected
barbs are geometry; the small generated maps supply keratin/feather microrelief.
Coordinates are metres, Z up, X forward. No picture is used as the bird.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageFilter
from scipy.interpolate import CubicSpline, PchipInterpolator

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from meshkit import add_mesh, group, entity, tube, sweep_elliptic, merge_meshes, ellipsoid, unit


TAU = 2 * math.pi
BODY_PIVOT = np.array([-.27, 0., 1.20])
HIP = np.array([-.29, .145, .94])
UPPER_LEG = .34
LOWER_LEG = .39
PEDAL_TOP = .012
ANKLE_FROM_PEDAL = np.array([-.075, 0., .064])


def _head_pose(vertices):
    """Six-degree resting downpitch shared by skull, eyes and both mandibles."""
    angle = math.radians(6.)
    c, s = math.cos(angle), math.sin(angle)
    rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    pivot = np.array([.04, 0., 1.81])
    return (np.asarray(vertices) - pivot) @ rotation.T + pivot


def _noise(rng, shape, cells):
    low = rng.random((cells, cells)).astype(np.float32)
    image = Image.fromarray(np.uint8(low * 255)).resize((shape[1], shape[0]), Image.Resampling.BICUBIC)
    return np.asarray(image, dtype=np.float32) / 255.


def _maps(scene):
    """Generate material data in the project, with fixed physical amplitude."""
    folder = scene.project_dir / 'textures'
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(754119)
    h, w = 1024, 1024
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    u /= w - 1
    v /= h - 1
    fine = _noise(rng, (h, w), 192)
    soft = _noise(rng, (h, w), 24)
    barb = (.5 + .5 * np.cos(TAU * (v * 86 + np.abs(u - .5) * 14))) ** 5
    rachis = np.exp(-((u - .5) / .012) ** 2)
    feather = np.clip(.20 + .42 * barb + .30 * rachis + .06 * fine, 0, 1)
    feather_path = folder / 'pelican_refined_feather_microheight.png'
    Image.fromarray(np.uint8(feather * 255)).save(feather_path)
    down = .35 * fine + .45 * soft + .12 * _noise(rng, (h, w), 72)
    down_path = folder / 'pelican_refined_down_microheight.png'
    Image.fromarray(np.uint8(np.clip(down, 0, 1) * 255)).save(down_path)
    down_tint = np.stack([.895 + .015 * soft, .888 + .014 * soft,
                          .858 + .019 * soft], axis=-1)
    down_color = folder / 'pelican_refined_down_cream_variation.png'
    Image.fromarray(np.uint8(np.clip(down_tint, 0, 1) * 255)).save(down_color)
    # Longitudinal keratin grain follows the bill. The pale upper ridge and
    # slightly darker tip arise from local surface UV, not a scene projection.
    stripes = .5 + .5 * np.sin(TAU * (u * 113 + soft * .35))
    tint = np.stack([.84 - .12 * v, .60 - .16 * v, .32 - .18 * v], axis=-1)
    tint *= (.91 + .09 * soft + .025 * stripes)[..., None]
    bill_color = folder / 'pelican_refined_bill_keratin.png'
    Image.fromarray(np.uint8(np.clip(tint, 0, 1) * 255)).save(bill_color)
    bill_height = folder / 'pelican_refined_bill_microheight.png'
    Image.fromarray(np.uint8(np.clip(.47 * stripes + .30 * fine + .15 * soft, 0, 1) * 255)).save(bill_height)
    return {name: scene.rel(path) for name, path in {
        'feather': feather_path, 'down': down_path, 'down_color': down_color, 'bill_color': bill_color,
        'bill_height': bill_height}.items()}


class _Loft:
    """One smooth centreline from the tail through breast, S neck and skull."""
    def __init__(self):
        controls = np.array([
            [-.91, 0, 1.19, .009, .009],
            [-.77, 0, 1.21, .095, .052],
            [-.63, 0, 1.23, .213, .173],
            [-.45, 0, 1.22, .275, .260],
            [-.23, 0, 1.20, .286, .300],
            [-.035, 0, 1.26, .232, .236],
            [.105, 0, 1.37, .135, .152],
            [.060, 0, 1.49, .082, .093],
            [-.060, 0, 1.60, .068, .077],
            [-.052, 0, 1.735, .063, .071],
            [.033, 0, 1.829, .074, .076],
            [.145, 0, 1.857, .086, .081],
            [.240, 0, 1.839, .058, .052],
            [.291, 0, 1.824, .024, .024],
            [.305, 0, 1.819, .002, .002],
        ], dtype=float)
        controls[10:, :3] = _head_pose(controls[10:, :3])
        controls[9, :3] += (_head_pose(controls[9, :3]) - controls[9, :3]) * .30
        self.knots = np.r_[0., np.cumsum(np.linalg.norm(np.diff(controls[:, :3], axis=0), axis=1))]
        self.center = CubicSpline(self.knots, controls[:, :3], axis=0)
        self.width = PchipInterpolator(self.knots, controls[:, 3])
        self.depth = PchipInterpolator(self.knots, controls[:, 4])
        self.length = self.knots[-1]

    def frame(self, s):
        tangent = unit(self.center(s, 1))
        across = np.array([0., 1., 0.])
        depth = unit(np.cross(tangent, across))
        return tangent, across, depth

    def surface(self, s, angle):
        tangent, across, depth = self.frame(s)
        width, radius = float(self.width(s)), float(self.depth(s))
        p = self.center(s) + across * width * math.cos(angle) + depth * radius * math.sin(angle)
        normal = unit(across * math.cos(angle) / width + depth * math.sin(angle) / radius)
        return p, normal, tangent

    def mesh(self, rings=225, sides=64):
        samples = np.linspace(0, self.length, rings)
        vertices, uv = [], []
        for s in samples:
            for j in range(sides + 1):
                p, _, _ = self.surface(s, TAU * j / sides)
                vertices.append(p)
                uv.append([j / sides * 2.5, s * 2.5])
        faces = []
        stride = sides + 1
        for i in range(rings - 1):
            for j in range(sides):
                a = i * stride + j
                faces.extend([(a, a + 1, a + stride + 1), (a, a + stride + 1, a + stride)])
        first, last = len(vertices), len(vertices) + 1
        vertices.extend([self.center(0), self.center(self.length)])
        uv.extend([[0, 0], [0, self.length]])
        for j in range(sides):
            faces.append((first, j + 1, j))
            a = (rings - 1) * stride + j
            faces.append((last, a, a + 1))
        return np.asarray(vertices), np.asarray(faces, dtype=np.int32), np.asarray(uv)


def _feather(root, direction, normal, length, halfwidth, *, rows=12,
             arch=.0009, tip_lift=.0012, barb_count=12, phase=0., support=None):
    """A cambered, closed feather vane plus a quill and real barb ridges."""
    root, normal = np.asarray(root, float), unit(normal)
    # The silhouette of a covert is a narrow taper, not a broad oval scale.
    # A capped full vane width gives body/wing coverts about a 5:1 aspect.
    halfwidth = min(halfwidth, length / (2 * 1.20 * 4.8))
    forward = unit(np.asarray(direction) - normal * np.dot(direction, normal))
    side = unit(np.cross(normal, forward))
    ts = np.linspace(0, 1, rows)
    across = np.array([-1., -.55, 0., .55, 1.])
    relief = min(1., max(.16, length / .18))

    def width_at(t):
        return halfwidth * (.06 + 1.15 * math.sin(math.pi * t) ** .70) * (1 - .92 * t ** 4)

    def point(t, q, layer=0):
        width = width_at(t)
        lateral = q * width * (1 + .04 * q)
        if support is None:
            base = root + forward * length * t + side * lateral
            local_normal = normal
        else:
            base, local_normal = support(t, lateral)
        # Small coverts lie on the continuous body. Relief and shafts scale
        # with feather length, so neck plumage does not become raised plates.
        edge = .00007 * relief * math.sin(t * TAU * 7 + phase) * abs(q) ** 5
        height = arch * math.sin(math.pi * t) + tip_lift * t * t
        height += .00025 * relief * (1 - q * q) * math.sin(math.pi * t)
        return base + local_normal * (height + edge - layer * .000045 * relief)

    vertices, uv, faces = [], [], []
    for layer in range(2):
        for t in ts:
            for q in across:
                vertices.append(point(float(t), float(q), layer))
                uv.append([(q + 1) * .5, float(t)])
    surface_n = rows * len(across)
    for i in range(rows - 1):
        for j in range(4):
            a = i * 5 + j
            # forward cross side points outwards along the supplied normal.
            faces.extend([(a, a + 5, a + 6), (a, a + 6, a + 1)])
            b = a + surface_n
            faces.extend([(b, b + 6, b + 5), (b, b + 1, b + 6)])
    border = list(range(5)) + [i * 5 + 4 for i in range(1, rows)] + list(range((rows - 1) * 5 + 3, (rows - 1) * 5 - 1, -1)) + [i * 5 for i in range(rows - 2, 0, -1)]
    for a, b in zip(border, border[1:] + border[:1]):
        faces.extend([(a, b + surface_n, b), (a, a + surface_n, b + surface_n)])
    shaft_points = [point(t, 0) + normal * .00018 * relief for t in np.linspace(.015, .97, 7)]
    shaft = tube(shaft_points, np.linspace(.00035, .00007, 7) * relief, sides=5, cap=True)
    barb_vertices, barb_faces = [], []
    for t in np.linspace(.12, .90, barb_count):
        for sign in (-1., 1.):
            end_t = min(.995, t + .13)
            a = point(float(t), 0) + normal * .00012 * relief
            b = point(float(end_t), .91 * sign) + normal * .00010 * relief
            c = (a + b) * .5 + normal * .00012 * relief
            tangent = unit(b - a)
            lateral = unit(np.cross(normal, tangent)) * .00010 * relief
            start = len(barb_vertices)
            barb_vertices.extend([a - lateral, a + lateral, c + lateral, c - lateral,
                                  b + lateral * .30, b - lateral * .30])
            barb_faces.extend([(start, start + 1, start + 2), (start, start + 2, start + 3),
                               (start + 3, start + 2, start + 4), (start + 3, start + 4, start + 5)])
    return ((np.asarray(vertices), np.asarray(faces, dtype=np.int32), np.asarray(uv)),
            shaft, (np.asarray(barb_vertices), np.asarray(barb_faces, dtype=np.int32)))


def _merge_uv(meshes):
    vertices, faces, uvs, offset = [], [], [], 0
    for v, f, uv in meshes:
        vertices.append(v)
        faces.append(f + offset)
        uvs.append(uv)
        offset += len(v)
    return np.concatenate(vertices), np.concatenate(faces), np.concatenate(uvs)


def _ring(center, axis, radius_a, radius_b, thickness, count=72):
    axis = unit(axis)
    a = unit(np.cross(axis, [0, 0, 1]))
    b = unit(np.cross(axis, a))
    points = [np.asarray(center) + a * radius_a * math.cos(t) + b * radius_b * math.sin(t)
              for t in np.linspace(0, TAU, count + 1)]
    return tube(points, thickness, sides=8, cap=False)


def _disk(center, normal, radius, convex=.0015, rings=8, sectors=64):
    normal = unit(normal)
    a = unit(np.cross(normal, [0, 0, 1]))
    b = unit(np.cross(normal, a))
    vertices, faces = [np.asarray(center) + normal * convex], []
    for r in np.linspace(radius / rings, radius, rings):
        for angle in np.linspace(0, TAU, sectors, endpoint=False):
            vertices.append(np.asarray(center) + r * (a * math.cos(angle) + b * math.sin(angle))
                            + normal * convex * (1 - (r / radius) ** 2))
    for j in range(sectors):
        faces.append((0, 1 + j, 1 + (j + 1) % sectors))
    for ring in range(rings - 1):
        for j in range(sectors):
            start = 1 + ring * sectors
            a0, b0 = start + j, start + (j + 1) % sectors
            faces.extend([(a0, a0 + sectors, b0 + sectors), (a0, b0 + sectors, b0)])
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32)


def _foot():
    """A solid webbed foot with four toe directions and dorsal tendons."""
    outline = np.array([
        [-.093, -.025], [-.035, -.041], [.090, -.078], [.126, -.073],
        [.100, -.047], [.064, -.032], [.136, -.014], [.151, .001],
        [.135, .017], [.061, .036], [.096, .069], [.115, .079],
        [.089, .093], [-.035, .049], [-.118, .067], [-.130, .052],
        [-.102, .027], [-.102, -.008],
    ])
    centre = np.array([-.048, 0.])
    rings, n = 9, len(outline)
    vertices, faces = [], []
    for bottom in (False, True):
        for r in np.linspace(.015, 1, rings):
            for edge in outline:
                xy = centre * (1 - r) + edge * r
                z = PEDAL_TOP + .0025 + .020 * (1 - r) ** 1.4
                z += .0018 * math.sin(xy[0] * 110 + xy[1] * 45) * math.sin(math.pi * r)
                if bottom:
                    z = PEDAL_TOP + .0005 + .007 * (1 - r) ** 2
                vertices.append([xy[0], xy[1], z])
    layer = rings * n
    for i in range(rings - 1):
        for j in range(n):
            a, b = i * n + j, i * n + (j + 1) % n
            faces.extend([(a, a + n, b + n), (a, b + n, b)])
            a, b = a + layer, b + layer
            faces.extend([(a, b + n, a + n), (a, b, b + n)])
    for j in range(n):
        a, b = (rings - 1) * n + j, (rings - 1) * n + (j + 1) % n
        faces.extend([(a, b + layer, b), (a, a + layer, b + layer)])
        faces.extend([(j, (j + 1) % n, (j + 1) % n + layer), (j, (j + 1) % n + layer, j + layer)])
    skin = [(np.asarray(vertices), np.asarray(faces, dtype=np.int32))]
    toes = [np.array([.124, -.072, PEDAL_TOP + .008]),
            np.array([.150, 0., PEDAL_TOP + .007]),
            np.array([.105, .078, PEDAL_TOP + .009]),
            np.array([-.125, .053, PEDAL_TOP + .009])]
    tendons, claws, scales = [], [], []
    for i, tip in enumerate(toes):
        path = np.array([ANKLE_FROM_PEDAL, [-.060, 0, PEDAL_TOP + .030],
                         (tip + np.array([-.060, 0, PEDAL_TOP + .025])) * .5, tip])
        samples = CubicSpline(np.arange(4), path, axis=0)(np.linspace(0, 3, 18))
        skin.append(tube(samples, np.linspace(.010 if i != 3 else .007, .0035, 18), sides=12))
        direction = unit(tip - path[-2])
        claws.append(tube([tip, tip + direction * .009 + [0, 0, .002],
                           tip + direction * .015 - [0, 0, .002]], [.0042, .0035, .0007], sides=10))
        for t in np.linspace(.40, .89, 7):
            pos = CubicSpline(np.arange(4), path, axis=0)(t * 3)
            lateral = unit(np.cross(direction, [0, 0, 1]))
            arch = [pos + lateral * q * .006 + [0, 0, .004 * (1 - q*q)] for q in np.linspace(-1, 1, 7)]
            scales.append(tube(arch, .00065, sides=5))
        tendons.append(tube(samples[3:-2] + [0, 0, .004], .0011, sides=5))
    return merge_meshes(skin), merge_meshes(tendons + scales), merge_meshes(claws)


def _leg_mesh(length, upper):
    zs = np.linspace(0, length, 28)
    if upper:
        radius = np.interp(zs / length, [0, .20, .48, .82, 1], [.038, .032, .024, .018, .021])
    else:
        radius = np.interp(zs / length, [0, .12, .5, .87, 1], [.022, .017, .013, .014, .018])
    points = np.column_stack([.004 * np.sin(zs / length * math.pi), np.zeros_like(zs), zs])
    core = sweep_elliptic(points, radius, radius * .83, sides=24)
    scales = []
    for z in np.linspace(length * .16, length * .88, 13 if upper else 19):
        r = float(np.interp(z, zs, radius))
        pts = [[.004 * math.sin(z / length * math.pi) + r * math.cos(a),
                r * .835 * math.sin(a), z + .0013 * math.sin(a)]
               for a in np.linspace(-math.pi, math.pi, 25)]
        scales.append(tube(pts, .00075, sides=5, cap=False))
    return core, merge_meshes(scales)


def _rotation_to(direction):
    d = unit(direction)
    return np.array([math.asin(float(-d[1])), math.atan2(float(d[0]), float(d[2])), 0.])


def _ik(hip, ankle):
    direction = ankle - hip
    distance = float(np.linalg.norm(direction))
    if not abs(UPPER_LEG - LOWER_LEG) < distance < UPPER_LEG + LOWER_LEG:
        raise ValueError('Pelican ankle is outside the authored two-bone reach')
    axis = direction / distance
    # A fixed forward bend plane selects one continuous anatomical branch.
    forward = unit(np.array([1., 0, 0]) - axis * axis[0])
    along = (UPPER_LEG * UPPER_LEG - LOWER_LEG * LOWER_LEG + distance * distance) / (2 * distance)
    height = math.sqrt(max(0., UPPER_LEG * UPPER_LEG - along * along))
    return hip + axis * along + forward * height


def build(scene):
    """Add a realistic white pelican, with a 3-second retained pedal animation."""
    if not any(e['id'] == 'cycle_root' for e in scene.source['entities']):
        group(scene, 'cycle_root')
    maps = _maps(scene)
    white_materials = []
    for index, color in enumerate([[.79, .785, .745], [.81, .80, .76], [.775, .775, .74], [.82, .81, .77]]):
        white_materials.append(scene.material(f'pelican_white_vane_{index}', base_color=color,
            roughness=.53, sheen=.24, anisotropic=.22,
            textures={'bump': maps['feather']}, native={'bump_scale': .000060}))
    down = scene.material('pelican_continuous_down', base_color=[.78, .775, .735], roughness=.66, sheen=.25,
                          textures={'bump': maps['down'], 'base_color': maps['down_color']}, native={'bump_scale': .00022})
    down_fibre_materials = [scene.material('pelican_down_fibres_' + str(i),
        base_color=color, roughness=.56, sheen=.32, anisotropic=.35)
        for i, color in enumerate([[.79, .775, .725], [.81, .795, .75], [.76, .745, .69]])]
    shaft_white = scene.material('pelican_ivory_quill', base_color=[.77, .76, .71], roughness=.51, anisotropic=.35)
    barb_white = scene.material('pelican_white_barb_ridges', base_color=[.81, .80, .755], roughness=.58, sheen=.22)
    black = scene.material('pelican_black_flight_feather', base_color=[.012, .014, .016], roughness=.47,
                           sheen=.30, anisotropic=.55, textures={'bump': maps['feather']}, native={'bump_scale': .000095})
    shaft_black = scene.material('pelican_dark_quill', base_color=[.028, .026, .022], roughness=.39, anisotropic=.6)
    barb_black = scene.material('pelican_charcoal_barbs', base_color=[.035, .038, .04], roughness=.55, sheen=.22)
    bill = scene.material('pelican_bill_keratin', base_color=[.78, .42, .10], roughness=.48, clearcoat=.04,
                          textures={'base_color': maps['bill_color'], 'bump': maps['bill_height']}, native={'bump_scale': .00028})
    bill_edge = scene.material('pelican_pale_bill_margin', base_color=[.82, .58, .23], roughness=.4)
    pouch = scene.material('pelican_gular_membrane', base_color=[.53, .31, .115], roughness=.64, transmission=.035,
                           textures={'bump': maps['bill_height']}, native={'bump_scale': .00019})
    crease = scene.material('pelican_mouth_crease', base_color=[.105, .045, .014], roughness=.65)
    foot_skin = scene.material('pelican_orange_foot_skin', base_color=[.62, .29, .064], roughness=.53,
                              textures={'bump': maps['down']}, native={'bump_scale': .00015})
    foot_scales = scene.material('pelican_raised_leg_scales', base_color=[.69, .35, .09], roughness=.50)
    claw_mat = scene.material('pelican_toe_claws', base_color=[.18, .105, .046], roughness=.46)
    orbital = scene.material('pelican_orbital_skin', base_color=[.37, .27, .16], roughness=.62)
    orbital_light = scene.material('pelican_eyelid_margin', base_color=[.31, .22, .13], roughness=.61)
    eye_dark = scene.material('pelican_eye_sclera', base_color=[.028, .016, .006], roughness=.15, clearcoat=.8)
    iris = scene.material('pelican_amber_iris', base_color=[.065, .043, .018], roughness=.27, clearcoat=.35)
    iris_light = scene.material('pelican_iris_radial_fibres', base_color=[.085, .058, .027], roughness=.32, clearcoat=.25)
    pupil = scene.material('pelican_black_pupil', base_color=[.0025, .002, .0018], roughness=.07, clearcoat=.9)
    body_group = group(scene, 'pelican_body_rig', parent='cycle_root', position=BODY_PIVOT)
    totals = {'triangles': 0, 'feathers': 0, 'down_fibres': 0}

    def bird_mesh(name, mesh, material, uv=None):
        v, f = mesh
        totals['triangles'] += len(f)
        return add_mesh(scene, name, np.asarray(v) - BODY_PIVOT, f, material, parent=body_group, uv=uv)

    def head_mesh(name, mesh, material, uv=None):
        v, f = mesh
        return bird_mesh(name, (_head_pose(v), f), material, uv)

    loft = _Loft()
    v, f, uv = loft.mesh()
    bird_mesh('pelican_body_neck_skull_continuous', (v, f), down, uv)
    rng = np.random.default_rng(271833)
    vanes = [[] for _ in range(5)]
    shafts, barbs = [[], []], [[], []]

    def feather(p, direction, normal, length, width, *, dark=False, rows=10, barb_count=10,
                lift=.0012, arch=.0009, support=None, coat=False):
        vane, quill, ridges = _feather(p, direction, normal, length, width, rows=rows,
                                     tip_lift=lift, arch=arch, support=support,
                                     barb_count=barb_count, phase=float(rng.random() * TAU))
        index = 4 if dark else (0 if coat else int(rng.choice(4, p=[.43, .29, .12, .16])))
        vanes[index].append(vane)
        shafts[int(dark)].append(quill)
        barbs[int(dark)].append(ridges)
        totals['feathers'] += 1

    def loft_support(s, angle, length, clearance):
        def support(t, lateral):
            sample_s = max(.001, s - length * t)
            w, d = float(loft.width(sample_s)), float(loft.depth(sample_s))
            metres_per_radian = math.sqrt((w * math.sin(angle)) ** 2 + (d * math.cos(angle)) ** 2)
            sample_angle = angle + lateral / max(.002, metres_per_radian)
            point, normal, _ = loft.surface(sample_s, sample_angle)
            return point + normal * clearance, normal
        return support

    # Coverts follow the surface tangent towards the tail. Staggered rings
    # overlap naturally; the closed continuous mesh remains underneath.
    for row, s in enumerate(np.linspace(loft.knots[2] + .035, loft.knots[6] - .02, 18)):
        for j in range(88):
            angle = TAU * (j + .5 * (row % 2)) / 88
            p, normal, tangent = loft.surface(float(s), angle)
            length = .086 + .016 * rng.random()
            feather(p, -tangent, normal, length, .018 + .0025 * rng.random(), rows=11, barb_count=11,
                    lift=.00024 + .00024 * rng.random(), arch=.00020,
                    support=loft_support(float(s), angle, length, .00045))
    # Small, densely packed lanceolate feathers give the S-neck an avian
    # surface without hiding its continuous muscle volume.
    for row, s in enumerate(np.linspace(loft.knots[6], loft.knots[11] - .035, 31)):
        for j in range(64):
            angle = TAU * (j + .5 * (row % 2)) / 64
            p, normal, tangent = loft.surface(float(s), angle)
            length = .027 + .006 * rng.random()
            feather(p, -tangent, normal, length, .0050 + .0006 * rng.random(),
                    rows=7, barb_count=6, lift=.00020, arch=.00012, coat=True,
                    support=loft_support(float(s), angle, length, .00032))
    # Reclining down strands give the fine neck coat a resolved silhouette.
    # Every strand follows the loft before lifting gently at its tapered tip;
    # these are narrow fibres, not another layer of raised feather plates.
    fibre_rng = np.random.default_rng(521803)
    fibre_groups = [[], [], []]
    for _ in range(4400):
        s = float(fibre_rng.uniform(loft.knots[6] + .008, loft.knots[12] + .010))
        angle = float(fibre_rng.uniform(0, TAU))
        root, normal, tangent = loft.surface(s, angle)
        if min(np.linalg.norm(root - _head_pose([.205, eye_side * .080, 1.868]))
               for eye_side in (-1., 1.)) < .029:
            continue
        length = float(fibre_rng.uniform(.005, .012))
        lift = float(fibre_rng.uniform(.003, .005) if fibre_rng.random() < .22
                     else fibre_rng.uniform(.0007, .0019))
        drift = float(fibre_rng.uniform(-.0015, .0015))
        support = loft_support(s, angle, length, .00058)
        fibre_points = []
        for fraction in (0., .34, .69, 1.):
            point, normal = support(fraction, drift * fraction)
            height = lift * fraction ** 1.3 + .00045 * math.sin(math.pi * fraction)
            fibre_points.append(point + normal * height)
        radius = np.array([.00023, .00019, .00012, .000035]) * fibre_rng.uniform(.80, 1.10)
        group_index = int(fibre_rng.choice(3, p=[.55, .33, .12]))
        fibre_groups[group_index].append(tube(fibre_points, radius, sides=4, cap=True))
        totals['down_fibres'] += 1
    for i, fibres in enumerate(fibre_groups):
        bird_mesh('pelican_neck_head_down_fibres_' + str(i), merge_meshes(fibres), down_fibre_materials[i])
    # Short square tail: overlapping rectrices, rather than a pointed duck tail.
    for j in range(13):
        y = (j - 6) * .019
        p = np.array([-.675 + .025 * abs(j - 6) / 6, y, 1.245])
        direction = unit([-.99, y * .75, -.075])
        feather(p, direction, [0, 0, 1], .245 - .025 * abs(j - 6) / 6, .024, rows=17, barb_count=19, lift=.003)

    # Each folded wing has a continuous shoulder/forearm envelope. Individual
    # coverts layer over it, and a black primary fan lies behind the body.
    for side in (-1., 1.):
        points = np.array([[-.43, side * .245, 1.38], [-.23, side * .316, 1.34],
                           [.015, side * .330, 1.20], [.28, side * .305, 1.04],
                           [.46, side * .267, .978], [.505, side * .258, .964]])
        knots = np.r_[0., np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
        sample = np.linspace(0, knots[-1], 55)
        wing_centre = CubicSpline(knots, points, axis=0)
        wing_width = PchipInterpolator(knots, [.11, .105, .082, .053, .025, .008])
        wing_depth = PchipInterpolator(knots, [.075, .075, .055, .036, .020, .006])
        centre = wing_centre(sample)
        widths = wing_width(sample)
        depths = wing_depth(sample)
        wing = sweep_elliptic(centre, widths, depths, sides=24, normal_hint=(0, side, .1))
        bird_mesh('pelican_folded_wing_' + ('near' if side < 0 else 'far'), wing, down)

        def wing_surface(s, angle):
            tangent = unit(wing_centre(s, 1))
            outward = np.array([0., side, .10])
            outward = unit(outward - tangent * np.dot(outward, tangent))
            lateral = unit(np.cross(tangent, outward))
            w, d = float(wing_width(s)), float(wing_depth(s))
            point = wing_centre(s) + outward * w * math.cos(angle) + lateral * d * math.sin(angle)
            normal = unit(outward * math.cos(angle) / w + lateral * math.sin(angle) / d)
            return point, normal, tangent, w, d

        def wing_support(s, angle, length):
            def support(t, lateral):
                sample_s = max(.001, s - length * t)
                _, _, _, w, d = wing_surface(sample_s, angle)
                metres_per_radian = math.sqrt((w * math.sin(angle)) ** 2 + (d * math.cos(angle)) ** 2)
                # For -tangent growth, the feather's lateral direction
                # follows the positive angle of the wing ellipse.
                sample_angle = angle + lateral / max(.002, metres_per_radian)
                point, normal, _, _, _ = wing_surface(sample_s, sample_angle)
                return point + normal * .00045, normal
            return support

        for row, angle in enumerate(np.linspace(-1.30, 1.30, 9)):
            for j in range(36):
                q = (j + .4 * (row % 2)) / 36
                s = .075 + q * (knots[-1] - .11)
                p, out, tangent, _, _ = wing_surface(s, float(angle))
                length = min(.080 + .045 * (1 - q), s * .90)
                feather(p, -tangent, out, length, .018,
                        rows=12, barb_count=12, lift=.00065, arch=.00025,
                        support=wing_support(float(s), float(angle), length))
        for j in range(11):
            p = np.array([-.23 + j * .018, side * (.292 + .0015 * j), 1.29 - j * .011])
            direction = unit([-.93 + j * .018, side * (.10 + j * .014), -.21 - j * .014])
            feather(p, direction, [0, side, .15], .34 - j * .008, .024 - j * .0002,
                    dark=True, rows=20, barb_count=23, lift=.006)
        for j in range(6):
            p = np.array([.43 - j * .018, side * (.27 + j * .003), .985 + j * .008])
            feather(p, [-.28, side * .03, -.10], [0, side, .3], .095, .012,
                    rows=11, barb_count=11, lift=.0008, arch=.0005)

    for index, items in enumerate(vanes):
        if items:
            v, f, uv = _merge_uv(items)
            bird_mesh('pelican_layered_vanes_' + str(index), (v, f), black if index == 4 else white_materials[index], uv)
    for dark in (0, 1):
        bird_mesh('pelican_rachis_' + str(dark), merge_meshes(shafts[dark]), shaft_black if dark else shaft_white)
        bird_mesh('pelican_barb_geometry_' + str(dark), merge_meshes(barbs[dark]), barb_black if dark else barb_white)

    # Long laterally compressed upper mandible, narrow lower mandible, and a
    # separate closed gular membrane with fine longitudinal folds.
    x = np.linspace(.226, .805, 97)
    q = (x - x[0]) / (x[-1] - x[0])
    z = 1.849 - .112 * q - .014 * q ** 8
    top_width = .058 * (1 - q) ** .64 + .005
    top_depth = .029 * (1 - q) ** .85 + .006
    v, f = sweep_elliptic(np.column_stack([x, np.zeros_like(x), z]), top_width, top_depth, sides=40)
    uv = np.vstack([np.array([[j / 40, float(t)] for j in range(40)]) for t in q] + [np.array([[0, 0], [0, 1]])])
    head_mesh('pelican_upper_mandible', (v, f), bill, uv)
    lower_z = 1.817 - .086 * q - .011 * q ** 7
    v, f = sweep_elliptic(np.column_stack([x, np.zeros_like(x), lower_z]), top_width * .98,
                         .009 * (1 - q) + .0035, sides=32)
    uv = np.vstack([np.array([[j / 32, float(t)] for j in range(32)]) for t in q] + [np.array([[0, 0], [0, 1]])])
    head_mesh('pelican_lower_mandible', (v, f), bill_edge, uv)
    px = np.linspace(.157, .792, 94)
    t = (px - px[0]) / (px[-1] - px[0])
    jaw_t = np.clip((px - x[0]) / (x[-1] - x[0]), 0, 1)
    top_z = 1.817 - .086 * jaw_t - .011 * jaw_t ** 7 - .006
    # A resting folded membrane is fuller near the throat and tapers along
    # the bill, rather than hanging as a symmetric inflated bowl.
    folded_profile = np.maximum(0., t) ** .70 * np.maximum(0., 1 - t) ** 1.40
    peak_profile = (1 / 3) ** .70 * (2 / 3) ** 1.40
    sag = .064 * folded_profile / peak_profile + .004 * (1 - t) + .001
    pouch_width = .047 * (1 - t) ** .85 + .003
    pv, pf = sweep_elliptic(np.column_stack([px, np.zeros_like(px), top_z - sag * .50]),
                           pouch_width, sag * .50, sides=48)
    for i in range(len(px)):
        for j in range(48):
            angle = TAU * j / 48
            pv[i * 48 + j, 2] += .00042 * math.sin(angle * 13 + t[i] * .8) * math.sin(math.pi * t[i])
    puv = np.vstack([np.array([[j / 48, float(s)] for j in range(48)]) for s in t] + [np.array([[0, 0], [0, 1]])])
    head_mesh('pelican_throat_pouch', (pv, pf), pouch, puv)
    for side in (-1., 1.):
        mouth = np.column_stack([x, side * (top_width + .0007), lower_z + .0065])
        head_mesh('pelican_mouth_line_' + str(int(side)), tube(mouth, .00075, sides=6), crease)
        lip = mouth + [0, side * .0010, .0030]
        head_mesh('pelican_bill_lip_' + str(int(side)), tube(lip, .00085, sides=6), bill_edge)
        folds = []
        indices = [27, 29, 31, 33, 35] if side < 0 else [37, 39, 41, 43, 45]
        for j in indices:
            line = pv[np.arange(5, 88, 2) * 48 + j] + [0, side * .00005, -.00008]
            folds.append(tube(line, .00016, sides=5))
        head_mesh('pelican_gular_pleats_' + str(int(side)), merge_meshes(folds), pouch)

    # Small species-proportioned eyes with a raised bare orbital ring and
    # radial iris fibres. Clearcoat provides a real light-dependent catchlight.
    for side in (-1., 1.):
        centre = np.array([.205, side * .080, 1.868])
        normal = unit([.15, side, .05])
        def eye_mesh(name, mesh, material):
            v, f = mesh
            return head_mesh(name, (centre + (np.asarray(v) - centre) * .72, f), material)
        eye_mesh('pelican_orbit_' + str(int(side)), _disk(centre - normal * .002, normal, .021, .001), orbital)
        eye_mesh('pelican_eye_globe_' + str(int(side)), ellipsoid(centre + normal * .002, [.0175, .014, .0125], rings=22, sectors=44), eye_dark)
        front = centre + normal * .0158
        eye_mesh('pelican_iris_' + str(int(side)), _disk(front, normal, .0100, .0010), iris)
        radial = []
        a = unit(np.cross(normal, [0, 0, 1]))
        b = unit(np.cross(normal, a))
        for j in range(45):
            angle = TAU * j / 45
            direction = a * math.cos(angle) + b * math.sin(angle)
            radial.append(tube([front + normal * .0010 + direction * .0077,
                                front + normal * .0006 + direction * (.0094 - .0004 * (j % 3))], .00014, sides=4))
        eye_mesh('pelican_iris_fibres_' + str(int(side)), merge_meshes(radial), iris_light)
        eye_mesh('pelican_pupil_' + str(int(side)), _disk(front + normal * .00135, normal, .0074, .0007), pupil)
        eye_mesh('pelican_eyelid_' + str(int(side)), _ring(centre + normal * .0035, normal, .019, .013, .00085), orbital_light)

    # Bones are separate native meshes for rigid animation, with scaled skin
    # relief and feathered proximal cuffs. Feet remain in the pedal frame.
    leg_ids = {}
    foot_mesh, foot_ridges, claws = _foot()
    for side in (-1., 1.):
        name = 'near' if side < 0 else 'far'
        hip = HIP.copy()
        hip[1] *= side
        upper_group = group(scene, 'pelican_upper_leg_rig_' + name, parent='cycle_root', position=hip)
        lower_group = group(scene, 'pelican_lower_leg_rig_' + name, parent='cycle_root')
        foot_group = group(scene, 'pelican_foot_rig_' + name, parent='cycle_root')
        for label, length, parent, is_upper in [('upper', UPPER_LEG, upper_group, True), ('lower', LOWER_LEG, lower_group, False)]:
            core, plates = _leg_mesh(length, is_upper)
            for suffix, mesh, mat in [('skin', core, foot_skin), ('scales', plates, foot_scales)]:
                add_mesh(scene, f'pelican_{name}_{label}_{suffix}', *mesh, mat, parent=parent)
                totals['triangles'] += len(mesh[1])
            if is_upper:
                cuff = sweep_elliptic([[0, 0, 0], [0, 0, .04], [0, 0, .10], [0, 0, .145]],
                                     [.061, .056, .042, .028], [.052, .048, .036, .024], sides=28)
                add_mesh(scene, 'pelican_feathered_thigh_' + name, *cuff, down, parent=parent)
                totals['triangles'] += len(cuff[1])
        # Mirror the lateral outline for the far foot while keeping winding.
        for suffix, mesh, mat in [('web', foot_mesh, foot_skin), ('tendons', foot_ridges, foot_scales), ('claws', claws, claw_mat)]:
            v, f = np.array(mesh[0], copy=True), np.array(mesh[1], copy=True)
            if side > 0:
                v[:, 1] *= -1
                f = f[:, [0, 2, 1]]
            add_mesh(scene, f'pelican_{name}_foot_{suffix}', v, f, mat, parent=foot_group)
            totals['triangles'] += len(f)
        leg_ids[side] = (upper_group, lower_group, foot_group)

    # The retained clip includes shutter guard keys on both sides of the
    # delivered interval, so temporal samples never clamp a moving pedal.
    times = np.linspace(-.05, 3.05, 373)
    initial_index = int(np.argmin(np.abs(times)))
    bob = .006 * np.sin(times * TAU * 2)
    pitch = np.radians(.45) * np.sin(times * TAU)
    scene.track(body_group, 'position', [(float(t), (BODY_PIVOT + [0, 0, float(b)]).tolist()) for t, b in zip(times, bob)])
    scene.track(body_group, 'rotation', [(float(t), [0, math.degrees(float(p)), 0]) for t, p in zip(times, pitch)])
    for side, (upper_id, lower_id, foot_id) in leg_ids.items():
        upper_positions, lower_positions, feet, upper_angles, lower_angles = [], [], [], [], []
        for t, bounce, p in zip(times, bob, pitch):
            c, s = math.cos(p), math.sin(p)
            rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
            hip_local = HIP.copy()
            hip_local[1] *= side
            hip = BODY_PIVOT + rotation @ (hip_local - BODY_PIVOT) + [0, 0, bounce]
            theta = TAU * t + (math.pi if side > 0 else 0)
            pedal = np.array([-.11 + .165 * math.cos(theta), side * .20, .38 - .165 * math.sin(theta)])
            ankle = pedal + ANKLE_FROM_PEDAL
            knee = _ik(hip, ankle)
            upper_positions.append((float(t), hip.tolist()))
            lower_positions.append((float(t), knee.tolist()))
            feet.append((float(t), pedal.tolist()))
            upper_angles.append(_rotation_to(knee - hip))
            lower_angles.append(_rotation_to(ankle - knee))
        upper_angles = np.degrees(np.unwrap(np.asarray(upper_angles), axis=0))
        lower_angles = np.degrees(np.unwrap(np.asarray(lower_angles), axis=0))
        scene.track(upper_id, 'position', upper_positions)
        scene.track(lower_id, 'position', lower_positions)
        scene.track(foot_id, 'position', feet)
        scene.track(upper_id, 'rotation', [(float(t), angle.tolist()) for t, angle in zip(times, upper_angles)])
        scene.track(lower_id, 'rotation', [(float(t), angle.tolist()) for t, angle in zip(times, lower_angles)])
        entity(scene, upper_id)['position'] = upper_positions[initial_index][1]
        entity(scene, lower_id)['position'] = lower_positions[initial_index][1]
        entity(scene, foot_id)['position'] = feet[initial_index][1]
        entity(scene, upper_id)['rotation'] = upper_angles[initial_index].tolist()
        entity(scene, lower_id)['rotation'] = lower_angles[initial_index].tolist()
    scene.source['annotations'].append({
        'id': 'pelican_anatomy_and_rig', 'kind': 'recipe_provenance',
        'species_reference': 'American White Pelican, nonbreeding adult',
        'reference_url': 'https://www.allaboutbirds.org/guide/American_White_Pelican/id',
        'source': 'Authored continuous body-neck-skull loft, separate mandibles and gular pouch, layered native feather meshes',
        'appearance_revision': 'Slender conforming 5:1 coverts, fine down, compact dark eye, six-degree resting head downpitch',
        'feather_count': totals['feathers'], 'down_fibre_count': totals['down_fibres'],
        'native_triangles': totals['triangles'],
        'animation': {'pedal_revolutions_per_second': 1, 'phase_opposition_radians': math.pi,
                      'pedal_top_metres': PEDAL_TOP, 'upper_bone_metres': UPPER_LEG,
                      'lower_bone_metres': LOWER_LEG, 'keyframes_per_second': 120,
                      'foot_constraint': 'Pedal translation with horizontal webbed sole; two-bone continuous forward-bend IK',
                      'body_bob_metres': .006},
    })
    return {'body_rig': body_group, 'leg_rigs': leg_ids, **totals}

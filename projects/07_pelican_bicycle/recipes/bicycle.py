"""A metre-scale, articulated steel bicycle for the pelican film.

The coordinate system is Z up, X forward, Y across the axles. Wheel centres,
pedal phase and gearing are shared with the bird rig. All geometry is authored
as actual swept or revolved surfaces and written to local PLY by meshkit.
"""
from __future__ import annotations

from collections import defaultdict
import math
import numpy as np

from meshkit import (add_mesh, cubic, ellipsoid, entity, group, merge_meshes,
                     sweep_elliptic, torus, tube, unit)
from imaginery.meshes import write_ply


TAU = math.tau
REAR = np.array([-.70, 0., .31])
FRONT = np.array([.68, 0., .31])
CRANK = np.array([-.11, 0., .38])
CRANK_RADIUS = .165
PEDAL_TOP = .012
CHAIN_PITCH = .0127
FRONT_TEETH, REAR_TEETH = 40, 30
FRONT_GEAR_R = FRONT_TEETH * CHAIN_PITCH / TAU
REAR_GEAR_R = REAR_TEETH * CHAIN_PITCH / TAU
CHAIN_Y = -.102


def _shift(mesh, offset):
    return np.asarray(mesh[0]) + np.asarray(offset), mesh[1]


def _revolve_y(profile, segments=128):
    """Closed lathed profile: pairs are radius and axial Y coordinate."""
    profile = np.asarray(profile, dtype=float)
    vertices, faces = [], []
    for a in np.linspace(0, TAU, segments, endpoint=False):
        vertices.extend([[r * math.cos(a), y, -r * math.sin(a)] for r, y in profile])
    count = len(profile)
    for i in range(segments):
        for j in range(count):
            a = i * count + j
            b = ((i + 1) % segments) * count + j
            c = ((i + 1) % segments) * count + (j + 1) % count
            d = i * count + (j + 1) % count
            faces.extend([(a, b, c), (a, c, d)])
    vertices, faces = np.asarray(vertices), np.asarray(faces, dtype=np.int32)
    # Profile orientation can be supplied either way. Orient the outside of
    # this closed lathe by signed volume rather than guessing its winding.
    q = vertices[faces]
    volume = np.einsum('ij,ij->i', q[:, 0], np.cross(q[:, 1], q[:, 2])).sum()
    if volume < 0:
        faces = faces[:, [0, 2, 1]]
    return vertices, faces


def _tyre():
    """Rounded 44 mm tyre with recessed chevron and shoulder grooves."""
    major, minor = 384, 40
    vertices, faces = [], []
    for i in range(major):
        a = TAU * i / major
        for j in range(minor):
            b = TAU * j / minor
            y = .021 * math.sin(b)
            radial = .278 + .022 * math.cos(b)
            outer = max(0., min(1., (math.cos(b) - .1) / .6))
            phase = (64 * a / TAU + .6 * abs(math.sin(b))) % 1
            transverse = max(0., 1 - min(phase, 1 - phase) / .13)
            shoulder = math.exp(-((abs(y) - .011) / .0015) ** 2)
            radial -= outer * (.00085 * transverse + .0006 * shoulder)
            vertices.append([radial * math.cos(a), y, -radial * math.sin(a)])
    for i in range(major):
        for j in range(minor):
            a = i * minor + j
            b = ((i + 1) % major) * minor + j
            c = ((i + 1) % major) * minor + (j + 1) % minor
            d = i * minor + (j + 1) % minor
            faces.extend([(a, b, c), (a, c, d)])
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32)


def _gear(teeth, radius, inner_radius, y, thickness=.003):
    """Sprocket annulus with forty / thirty actual trapezoidal teeth."""
    steps = teeth * 4
    vertices, faces = [], []
    for i in range(steps):
        a = TAU * i / steps
        r = radius + (.0022 if i % 4 in (1, 2) else -.0022)
        for yy, rr in [(y - thickness / 2, r), (y + thickness / 2, r),
                       (y - thickness / 2, inner_radius), (y + thickness / 2, inner_radius)]:
            vertices.append([rr * math.cos(a), yy, -rr * math.sin(a)])
    for i in range(steps):
        a, b = i * 4, ((i + 1) % steps) * 4
        faces.extend([(a, b, b + 1), (a, b + 1, a + 1),
                      (a + 2, a + 3, b + 3), (a + 2, b + 3, b + 2),
                      (a, a + 2, b + 2), (a, b + 2, b),
                      (a + 1, b + 1, b + 3), (a + 1, b + 3, a + 3)])
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32)


def _emit(scene, buckets, prefix, parent, position=(0, 0, 0)):
    ids = []
    for material, pieces in buckets.items():
        if not pieces:
            continue
        vertices, faces = merge_meshes(pieces)
        # Metre-scale UV coordinates preserve the leather source texture's
        # physical repetition scale. Constant metal/rubber materials ignore UV.
        uv = vertices[:, [0, 1]]
        ids.append(add_mesh(scene, prefix + '_' + material, vertices, faces,
                            material, parent=parent, position=position, uv=uv))
    return ids


def _saddle():
    """Leather saddle loft: narrow curved nose, flared rear, rolled edge."""
    from scipy.interpolate import PchipInterpolator
    controls = np.array([[-.385, .003, .006, .880],
                         [-.365, .080, .015, .880],
                         [-.325, .112, .018, .878],
                         [-.265, .101, .019, .875],
                         [-.215, .069, .017, .875],
                         [-.165, .039, .014, .878],
                         [-.105, .027, .012, .884],
                         [-.083, .003, .005, .886]])
    xs = np.linspace(controls[0, 0], controls[-1, 0], 54)
    profile = PchipInterpolator(controls[:, 0], controls[:, 1:], axis=0)(xs)
    vertices, faces = [], []
    sides = 40
    for x, (width, thick, z) in zip(xs, profile):
        for a in np.linspace(0, TAU, sides, endpoint=False):
            # The subtle centre channel has actual relief in the top surface.
            yy = width * math.cos(a)
            zz = z + thick * math.sin(a)
            if math.sin(a) > 0:
                zz -= .0035 * math.exp(-(yy / .014) ** 2) * math.sin(a)
            vertices.append([x, yy, zz])
    for i in range(len(xs) - 1):
        for j in range(sides):
            a = i * sides + j
            b = i * sides + (j + 1) % sides
            c = (i + 1) * sides + (j + 1) % sides
            d = (i + 1) * sides + j
            faces.extend([(a, b, c), (a, c, d)])
    for i, x in [(0, xs[0]), (len(xs) - 1, xs[-1])]:
        centre = len(vertices)
        vertices.append([x, 0, profile[i, 2]])
        for j in range(sides):
            a, b = i * sides + j, i * sides + (j + 1) % sides
            faces.append((centre, b, a) if i == 0 else (centre, a, b))
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32), xs, profile


def _chain_path():
    """One physically tangent closed chain loop, traversed in drive direction."""
    c0, c1 = CRANK[[0, 2]], REAR[[0, 2]]
    delta = c1 - c0
    length = np.linalg.norm(delta)
    u = delta / length
    perpendicular = np.array([-u[1], u[0]])
    a = (FRONT_GEAR_R - REAR_GEAR_R) / length
    n0 = a * u + math.sqrt(1 - a * a) * perpendicular
    n1 = a * u - math.sqrt(1 - a * a) * perpendicular
    upper, lower = (n0, n1) if n0[1] > n1[1] else (n1, n0)
    hi, lo = math.atan2(upper[1], upper[0]), math.atan2(lower[1], lower[0])
    while lo >= hi:
        lo -= TAU
    front = c0 + FRONT_GEAR_R * np.c_[np.cos(np.linspace(hi, lo, 160)),
                                     np.sin(np.linspace(hi, lo, 160))]
    rear_angles = np.linspace(lo, hi - TAU, 160)
    rear = c1 + REAR_GEAR_R * np.c_[np.cos(rear_angles), np.sin(rear_angles)]
    bottom = np.linspace(front[-1], rear[0], 220)
    top = np.linspace(rear[-1], front[0], 220)
    points = np.concatenate([front[:-1], bottom[:-1], rear[:-1], top])
    distances = np.r_[0., np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    return points, distances


def _chain_link_template(outer):
    """Two waisted steel side plates and a cylindrical roller, local X axis."""
    half = CHAIN_PITCH / 2
    radius = .0036
    left = [[-half + radius * math.cos(a), radius * math.sin(a)]
            for a in np.linspace(math.pi / 2, 3 * math.pi / 2, 7)]
    right = [[half + radius * math.cos(a), radius * math.sin(a)]
             for a in np.linspace(-math.pi / 2, math.pi / 2, 7)]
    outline = np.asarray(left + [[0, -.0022]] + right + [[0, .0022]])
    count = len(outline)
    parts = []
    offset = .0056 if outer else .0039
    for side in (-1, 1):
        y = side * offset
        vertices = [[x, yy, z] for yy in [y - .00075, y + .00075]
                    for x, z in outline]
        vertices.extend([[0, y - .00075, 0], [0, y + .00075, 0]])
        faces = []
        for i in range(count):
            j = (i + 1) % count
            faces.extend([(i, j, j + count), (i, j + count, i + count),
                          (2 * count, j, i), (2 * count + 1, i + count, j + count)])
        # Outline is counter-clockwise in XZ, whose normal points toward -Y.
        # Reverse the plate shell to face outward on both exposed sides.
        parts.append((np.asarray(vertices), np.asarray(faces)[:, [0, 2, 1]]))
    parts.append(tube([[-half, -.0068, 0], [-half, .0068, 0]], .0027, sides=8))
    return merge_meshes(parts)


def _build_chain(scene):
    points, distances = _chain_path()
    length = distances[-1]
    # An even number preserves alternating inner and outer links at the join.
    links = int(round(length / CHAIN_PITCH / 2)) * 2
    spacing = length / links
    templates = [_chain_link_template(False), _chain_link_template(True)]
    phases, phase_files = 12, []
    first_mesh = None
    for phase in range(phases):
        ss = (np.arange(links) * spacing + phase / phases * spacing) % length
        xz = np.c_[np.interp(ss, distances, points[:, 0]),
                   np.interp(ss, distances, points[:, 1])]
        ahead = (ss + .0002) % length
        behind = (ss - .0002) % length
        tangents = np.c_[np.interp(ahead, distances, points[:, 0]) - np.interp(behind, distances, points[:, 0]),
                         np.interp(ahead, distances, points[:, 1]) - np.interp(behind, distances, points[:, 1])]
        tangents /= np.linalg.norm(tangents, axis=1)[:, None]
        pieces = []
        for i, (pos, tangent) in enumerate(zip(xz, tangents)):
            vertices, faces = templates[i % 2]
            v = np.empty_like(vertices)
            v[:, 0] = pos[0] + vertices[:, 0] * tangent[0] - vertices[:, 2] * tangent[1]
            v[:, 1] = CHAIN_Y + vertices[:, 1]
            v[:, 2] = pos[1] + vertices[:, 0] * tangent[1] + vertices[:, 2] * tangent[0]
            pieces.append((v, faces))
        vertices, faces = merge_meshes(pieces)
        path = scene.project_dir / 'geometry' / f'bicycle_chain_phase_{phase:02d}.ply'
        write_ply(path, vertices, faces, uv=vertices[:, [0, 2]])
        phase_files.append(scene.rel(path))
        if phase == 0:
            first_mesh = (vertices, faces)
    eid = add_mesh(scene, 'bicycle_drive_chain', *first_mesh, 'bike_chain', parent='cycle_root')
    entity(scene, eid)['geometry']['path'] = phase_files[0]
    # Path changes choose the preceding physical mesh, as defined by the
    # application's timeline string interpolation. No image is animated here.
    rate = FRONT_TEETH * phases
    keys = []
    for tick in range(-24, int(3.05 * rate) + 1):
        keys.append((tick / rate, phase_files[tick % phases]))
    scene.track(eid, 'geometry.path', keys)
    entity(scene, eid)['geometry']['authoring'].update(
        type='tangent_roller_chain', inner_outer_links=links,
        geometric_pitch_m=spacing, nominal_pitch_m=CHAIN_PITCH,
        phase_meshes=phases, sprocket_teeth=[FRONT_TEETH, REAR_TEETH])
    return eid, links


def build(scene):
    """Append the detailed, animated bicycle below the existing cycle_root."""
    scene.material('bike_paint', base_color=[.025, .255, .285], roughness=.23,
                   metallic=.24, clearcoat=.72)
    scene.material('bike_silver', base_color=[.64, .68, .71], roughness=.22,
                   metallic=1, anisotropic=.30)
    scene.material('bike_chrome', base_color=[.77, .80, .82], roughness=.125,
                   metallic=1, anisotropic=.22)
    scene.material('bike_dark_metal', base_color=[.035, .045, .052], roughness=.31,
                   metallic=.9)
    scene.material('bike_chain', base_color=[.24, .27, .28], roughness=.32,
                   metallic=1)
    scene.material('bike_tyre', base_color=[.012, .015, .017], roughness=.73)
    scene.material('bike_sidewall', base_color=[.029, .032, .032], roughness=.57)
    scene.material('bike_cable', base_color=[.018, .021, .022], roughness=.43)
    scene.material('bike_brass', base_color=[.65, .40, .16], roughness=.28, metallic=1)
    scene.material('bike_stitch', base_color=[.57, .38, .19], roughness=.79)
    scene.material('bike_cream', base_color=[.83, .78, .59], roughness=.35)
    scene.material('bike_amber', base_color=[.92, .19, .018], roughness=.24,
                   metallic=.18, clearcoat=.55)
    scene.pbr('fabric_leather_01', id='bike_leather', size_m=[.62, .62],
              roughness=.49, clearcoat=.12,
              texture_factors={'base_color': [.43, .22, .105], 'roughness': .83})

    static = defaultdict(list)
    seat_joint = np.array([-.205, 0, .765])
    head_bottom = np.array([.54, 0, .68])
    head_top = np.array([.47, 0, .83])
    # Diamond frame, each centreline ends in its actual welded connection.
    main_tubes = [(CRANK, seat_joint, .020),
                  (seat_joint, head_top, .0185),
                  (CRANK, head_bottom, .024),
                  (head_bottom, head_top, .0245)]
    for a, b, radius in main_tubes:
        static['bike_paint'].append(tube([a, b], radius, sides=32))
        direction = unit(b - a)
        for p in (a + direction * .018, b - direction * .018):
            static['bike_paint'].append(torus(p, radius + .0006, .0009,
                                                axis=direction, major_steps=40, minor_steps=6))
    for side in (-1, 1):
        dropout = REAR + [0, side * .057, 0]
        static['bike_paint'].append(sweep_elliptic(
            cubic([CRANK + [0, side * .045, 0], [-.35, side * .067, .32], dropout], 32),
            np.linspace(.014, .009, 32), np.linspace(.014, .010, 32), sides=20))
        static['bike_paint'].append(sweep_elliptic(
            cubic([seat_joint + [0, side * .012, -.012], [-.42, side * .050, .56], dropout], 28),
            np.linspace(.011, .0075, 28), np.linspace(.012, .009, 28), sides=20))
        static['bike_silver'].append(ellipsoid(dropout, [.023, .006, .022], rings=12, sectors=24))
        fork_path = cubic([head_bottom + [0, side * .018, -.010],
                           [.565, side * .043, .57], [.615, side * .046, .39],
                           FRONT + [0, side * .046, 0]], 42)
        static['bike_paint'].append(sweep_elliptic(
            fork_path, np.linspace(.0135, .0080, 42), np.linspace(.020, .010, 42), sides=24))
        static['bike_chrome'].append(ellipsoid(FRONT + [0, side * .047, 0],
                                                [.018, .006, .019], rings=12, sectors=24))

    # Bottom bracket shell and seat clamp are stationary around the crank axle.
    static['bike_paint'].append(tube([CRANK + [0, -.058, 0], CRANK + [0, .058, 0]], .031, sides=40))
    static['bike_chrome'].append(tube([seat_joint, [-.232, 0, .863]], .0135, sides=32))
    static['bike_silver'].append(torus(seat_joint + [0, 0, .009], .0205, .004,
                                      axis=unit(np.array([-.232, 0, .863]) - seat_joint),
                                      major_steps=48, minor_steps=10))
    static['bike_dark_metal'].append(tube([[-.20, -.029, .775], [-.20, .029, .775]], .004, sides=12))

    head_axis = unit(head_top - head_bottom)
    for c in (head_bottom - head_axis * .007, head_top + head_axis * .005):
        static['bike_chrome'].append(torus(c, .025, .0045, axis=head_axis,
                                          major_steps=56, minor_steps=10))
    stem_base = head_top + head_axis * .073
    static['bike_silver'].append(tube([head_top, stem_base], .015, sides=28))
    static['bike_silver'].append(sweep_elliptic(
        cubic([stem_base, [.48, 0, .94], [.565, 0, .946]], 20),
        .015, .018, sides=24))
    bar_points = cubic([[.435, -.305, .947], [.48, -.26, .95], [.553, -.16, .96],
                        [.568, 0, .947], [.553, .16, .96], [.48, .26, .95], [.435, .305, .947]], 100)
    static['bike_chrome'].append(tube(bar_points, .0115, sides=20))
    static['bike_brass'].append(ellipsoid([.522, 0, .758], [.003, .011, .016], rings=14, sectors=24))
    # Fine pinstripe follows the upper steel tube and is real raised lacquer.
    static['bike_cream'].append(tube([seat_joint + [0, -.010, .016], head_top + [0, -.010, .016]], .0007, sides=6))

    for side in (-1, 1):
        start, end = np.array([.509, side * .232, .952]), np.array([.435, side * .305, .947])
        static['bike_leather'].append(tube([start, end], .0160, sides=32))
        direction = unit(end - start)
        for c in (start, end):
            static['bike_chrome'].append(torus(c, .0158, .0014, axis=direction,
                                              major_steps=32, minor_steps=8))
        normal = unit(np.cross(direction, [0, 0, 1]))
        binormal = np.cross(direction, normal)
        for i in range(1, 10):
            c = start + (end - start) * i / 10
            static['bike_stitch'].append(tube([c + normal * .016 + binormal * .001,
                                               c + normal * .016 - binormal * .003], .0006, sides=6))
        # A hinged brake lever below each grip, with pivot pin and clamp.
        pivot = start + [.017, side * -.012, -.012]
        static['bike_dark_metal'].append(ellipsoid(pivot, [.016, .017, .013], rings=10, sectors=16))
        lever = cubic([pivot, [.51, side * .245, .925], [.469, side * .278, .919]], 25)
        static['bike_silver'].append(sweep_elliptic(lever, .005, .007, sides=12))
        static['bike_chrome'].append(tube([pivot + [0, 0, -.014], pivot + [0, 0, .014]], .0036, sides=10))

    for centre in (REAR, FRONT):
        static['bike_chrome'].append(tube([centre + [0, -.080, 0], centre + [0, .080, 0]], .0065, sides=16))
        for side in (-1, 1):
            static['bike_silver'].append(tube([centre + [0, side * .060, 0],
                                               centre + [0, side * .071, 0]], .012, sides=6))
        static['bike_dark_metal'].append(tube(
            cubic([centre + [0, -.078, 0], centre + [.022, -.083, .022],
                   centre + [.047, -.080, .037]], 18), .004, sides=12))

    # Rim brakes have two separate pads, pivot arms, spring and adjuster.
    brake_centres = [np.array([.663, 0, .573]), np.array([-.538, 0, .520])]
    for centre in brake_centres:
        for side in (-1, 1):
            arm = cubic([centre + [-.027, 0, .047], centre + [-.008, side * .043, .035],
                         centre + [0, side * .030, 0]], 24)
            static['bike_silver'].append(tube(arm, .0050, sides=12))
            static['bike_tyre'].append(ellipsoid(centre + [0, side * .020, 0],
                                                 [.019, .004, .008], rings=10, sectors=20))
            static['bike_chrome'].append(tube([centre + [0, side * .023, 0],
                                               centre + [0, side * .043, 0]], .003, sides=10))
        static['bike_chrome'].append(tube([centre + [-.027, -.010, .047],
                                           centre + [-.027, .010, .047]], .006, sides=16))
    cables = [
        [[.526, -.22, .94], [.675, -.18, .879], [.683, -.095, .72], [.636, -.02, .620]],
        [[.526, .22, .94], [.37, .17, .992], [.16, .045, .814], [-.15, .034, .797],
         [-.35, .031, .683], [-.565, .01, .567]],
        [[.515, -.21, .936], [.29, -.10, .87], [.08, -.041, .649], [-.18, -.045, .382],
         [-.55, -.07, .325], [-.75, -.08, .332]],
    ]
    for controls in cables:
        path = cubic(controls, 100)
        static['bike_cable'].append(tube(path, .0021, sides=10))
        static['bike_chrome'].append(tube(path[-5:], .0030, sides=12))

    saddle_v, saddle_f, saddle_x, saddle_profile = _saddle()
    static['bike_leather'].append((saddle_v, saddle_f))
    for side in (-1, 1):
        rail = cubic([[-.355, side * .055, .858], [-.30, side * .047, .831],
                      [-.20, side * .038, .829], [-.13, side * .026, .862]], 42)
        static['bike_chrome'].append(tube(rail, .0035, sides=12))
        edge = [[x, side * width * .95, z + thick * .31]
                for x, (width, thick, z) in zip(saddle_x, saddle_profile)]
        static['bike_dark_metal'].append(tube(edge, .0019, sides=8))
        for i in range(3, len(edge) - 3, 2):
            a, b = np.asarray(edge[i]), np.asarray(edge[i + 1])
            a[1] *= .97; b[1] *= .97
            a[2] += .0024; b[2] += .0024
            static['bike_stitch'].append(tube([a, b], .00065, sides=6))
        for x, y, z in [(-.345, .093, .889), (-.296, .101, .887), (-.247, .085, .886)]:
            static['bike_brass'].append(ellipsoid([x, side * y, z], [.0033, .0033, .0015], rings=8, sectors=12))
    static_ids = _emit(scene, static, 'bicycle_fixed', 'cycle_root')

    wheel_ids = []
    for name, centre in [('rear', REAR), ('front', FRONT)]:
        pivot = group(scene, 'bicycle_' + name + '_wheel', parent='cycle_root', position=centre)
        wheel_ids.append(pivot)
        buckets = defaultdict(list)
        buckets['bike_tyre'].append(_tyre())
        rim_profile = [(.258, -.014), (.269, -.016), (.274, -.013), (.274, -.010),
                       (.267, -.010), (.267, .010), (.274, .010), (.274, .013),
                       (.269, .016), (.258, .014)]
        buckets['bike_silver'].append(_revolve_y(rim_profile, 192))
        for side in (-1, 1):
            buckets['bike_sidewall'].append(torus([0, side * .0204, 0], .281, .0006,
                                                  major_steps=192, minor_steps=6))
            buckets['bike_sidewall'].append(torus([0, side * .0192, 0], .286, .00045,
                                                  major_steps=192, minor_steps=6))
            # Braking track and hub flanges are lathed metal surfaces.
            buckets['bike_chrome'].append(_revolve_y(
                [(.258, side * .0142), (.269, side * .0162),
                 (.269, side * .0168), (.258, side * .0148)], 160))
            buckets['bike_silver'].append(tube([[0, side * .033, 0], [0, side * .038, 0]], .028, sides=40))
        buckets['bike_silver'].append(_revolve_y(
            [(.008, -.045), (.017, -.045), (.022, -.033), (.019, -.021),
             (.019, .021), (.022, .033), (.017, .045), (.008, .045)], 64))
        for i in range(32):
            a = TAU * i / 32
            side = -1 if i % 2 == 0 else 1
            crossed = a + (1 if (i // 2) % 2 == 0 else -1) * TAU * 3 / 16
            start = np.array([.024 * math.cos(crossed), side * .037, -.024 * math.sin(crossed)])
            finish = np.array([.258 * math.cos(a), side * .0105, -.258 * math.sin(a)])
            buckets['bike_chrome'].append(tube([start, finish], .00105, sides=8))
            inner = finish + unit(start - finish) * .008
            buckets['bike_silver'].append(tube([inner, finish], .00205, sides=8))
        valve_angle = 2.42
        radial = np.array([math.cos(valve_angle), 0., -math.sin(valve_angle)])
        buckets['bike_brass'].append(tube([radial * .240, radial * .259], .0028, sides=12))
        buckets['bike_cable'].append(tube([radial * .236, radial * .243], .0034, sides=10))
        if name == 'rear':
            for j, teeth in enumerate([12, 14, 16, 18, 21, 24, 27, REAR_TEETH]):
                radius = teeth * CHAIN_PITCH / TAU
                y = -.060 - j * .006
                buckets['bike_chain'].append(_gear(teeth, radius, .012, y, thickness=.0022))
        _emit(scene, buckets, 'bicycle_' + name, pivot)
        scene.track(pivot, 'rotation', [(-.05, [0, -24., 0]), (3.05, [0, 1464., 0])])

    crank_pivot = group(scene, 'bicycle_crank', parent='cycle_root', position=CRANK)
    crank_parts = defaultdict(list)
    crank_parts['bike_chrome'].append(tube([[0, -.145, 0], [0, .145, 0]], .009, sides=24))
    crank_parts['bike_chain'].append(_gear(FRONT_TEETH, FRONT_GEAR_R, .059, CHAIN_Y, thickness=.003))
    for i in range(5):
        a = TAU * i / 5
        radial = np.array([math.cos(a), 0, -math.sin(a)])
        p, q = radial * .018, radial * .065
        p[1] = q[1] = CHAIN_Y
        crank_parts['bike_dark_metal'].append(sweep_elliptic([p, q], .0035, .0085, sides=16))
        bolt = radial * .064; bolt[1] = CHAIN_Y - .0025
        crank_parts['bike_chrome'].append(tube([bolt, bolt + [0, -.005, 0]], .004, sides=12))
    for side in (-1, 1):
        sign = -side
        arm = cubic([[0, side * .128, 0], [sign * .060, side * .140, -.003],
                     [sign * CRANK_RADIUS, side * .175, 0]], 24)
        crank_parts['bike_silver'].append(sweep_elliptic(arm, .008, .0125, sides=20))
        crank_parts['bike_chrome'].append(tube([[0, side * .140, 0], [0, side * .147, 0]], .009, sides=6))
        crank_parts['bike_dark_metal'].append(torus([sign * CRANK_RADIUS, side * .178, 0],
                                                   .009, .003, major_steps=24, minor_steps=8))
    _emit(scene, crank_parts, 'bicycle_crank_parts', crank_pivot)
    scene.track(crank_pivot, 'rotation', [(-.05, [0, -18., 0]), (3.05, [0, 1098., 0])])

    pedal_ids = []
    for side in (-1, 1):
        position = [-side * CRANK_RADIUS, side * .20, 0]
        pivot = group(scene, 'bicycle_pedal_' + ('near' if side < 0 else 'far'),
                      parent=crank_pivot, position=position)
        pedal_ids.append(pivot)
        pieces = defaultdict(list)
        outline = []
        for cx, cy, start_angle in [(.041, .036, 0), (-.041, .036, math.pi / 2),
                                     (-.041, -.036, math.pi), (.041, -.036, 3 * math.pi / 2)]:
            for a in np.linspace(start_angle, start_angle + math.pi / 2, 7, endpoint=False):
                outline.append([cx + .015 * math.cos(a), cy + .015 * math.sin(a), .003])
        outline.append(outline[0])
        pieces['bike_dark_metal'].append(tube(outline, .009, sides=12, cap=False))
        for y in [-.025, 0, .025]:
            pieces['bike_silver'].append(tube([[-.047, y, .006], [.047, y, .006]], .0055, sides=12))
        pieces['bike_chrome'].append(tube([[0, -.056, -.002], [0, .056, -.002]], .0055, sides=16))
        for x in [-.043, .043]:
            for y in [-.035, 0, .035]:
                pieces['bike_silver'].append(tube([[x, y, .008], [x, y, .014]], .0018, sides=8))
            pieces['bike_amber'].append(ellipsoid([math.copysign(.059, x), 0, .002],
                                                 [.0023, .028, .006], rings=10, sectors=24))
        _emit(scene, pieces, 'bicycle_pedal_parts_' + str(side).replace('-', 'n'), pivot)
        # The crank rotates its centre; counter-rotation leaves its platform
        # horizontal in cycle_root space throughout all three revolutions.
        scene.track(pivot, 'rotation', [(-.05, [0, 18., 0]), (3.05, [0, -1098., 0])])

    chain_id, chain_links = _build_chain(scene)
    info = {'root': 'cycle_root', 'wheel_pivots': wheel_ids, 'crank_pivot': crank_pivot,
            'pedal_pivots': pedal_ids, 'chain_entity': chain_id,
            'rear_wheel_center_m': REAR.tolist(), 'front_wheel_center_m': FRONT.tolist(),
            'wheel_radius_m': .30, 'wheel_revolutions_per_second': 4 / 3,
            'crank_center_m': CRANK.tolist(), 'crank_radius_m': CRANK_RADIUS,
            'crank_revolutions_per_second': 1, 'pedal_top_above_center_m': PEDAL_TOP,
            'pedal_y_m': [-.20, .20], 'phase_at_zero': 'near pedal +X, far pedal -X',
            'drive_rotation_axis': '+Y', 'spokes_per_wheel': 32,
            'chain_links': chain_links, 'chain_phase_meshes': 12,
            'gearing_teeth': [FRONT_TEETH, REAR_TEETH],
            'rolling_speed_m_per_second': TAU * .30 * 4 / 3,
            'static_material_groups': len(static_ids)}
    scene.source['annotations'].append({'id': 'bicycle_kinematics', 'kind': 'procedural_rig', **info})
    return info

"""Continuous, metre-scale mesh recipes for the pelican bicycle film.

These helpers produce native editable Imaginery mesh entities. Z is up.
"""
from pathlib import Path
import hashlib
import math
import numpy as np
from imaginery.meshes import write_ply


def entity(scene, eid):
    return next(e for e in scene.source['entities'] if e['id'] == eid)


def add_mesh(scene, id, vertices, faces, material, parent=None,
             position=(0, 0, 0), rotation=(0, 0, 0), uv=None, normals=None):
    vertices = np.asarray(vertices, dtype=np.float32)
    faces = np.asarray(faces, dtype=np.int32)
    fingerprint = hashlib.sha256()
    for array in (vertices, faces, uv, normals):
        if array is not None:
            data = np.ascontiguousarray(array)
            fingerprint.update(str(data.shape).encode())
            fingerprint.update(data.tobytes())
    path = scene.project_dir / 'geometry' / (id + '-' + fingerprint.hexdigest()[:16] + '.ply')
    info = write_ply(path, vertices, faces, normals=normals, uv=uv)
    eid = scene.add(id, 'mesh', material, position=position, rotation=rotation,
                    geometry={'path': scene.rel(path), 'format': 'ply',
                              'vertices': info['vertices'],
                              'triangles': info['triangles'],
                              'authoring': {'type': 'procedural_surface',
                                            'experiment': 'pelican_bicycle'}},
                    tags=['pelican_bicycle'])
    entity(scene, eid)['parent'] = parent
    return eid


def group(scene, id, parent=None, position=(0, 0, 0)):
    # A retained mesh pivot stays the same native shape type under animation.
    # Its 10 micrometre shell lies inside the attached geometry. Analytic
    # spheres can otherwise switch to affine adapters from transform roundoff.
    size = .00001
    vertices = np.asarray([[1,1,1],[-1,-1,1],[-1,1,-1],[1,-1,-1]]) * size
    faces = [[0,2,1],[0,1,3],[0,3,2],[1,2,3]]
    eid = add_mesh(scene, id, vertices, faces, 'default', position=position)
    item = entity(scene, eid)
    item['parent'] = parent
    item['tags'] = ['rig_pivot', 'no_collision']
    return eid


def unit(v):
    v = np.asarray(v, dtype=np.float64)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def merge_meshes(meshes):
    vertices, faces, offset = [], [], 0
    for mesh in meshes:
        v, f = np.asarray(mesh[0]), np.asarray(mesh[1], dtype=np.int32)
        if not len(v):
            continue
        vertices.append(v)
        faces.append(f + offset)
        offset += len(v)
    return (np.concatenate(vertices) if vertices else np.empty((0, 3)),
            np.concatenate(faces) if faces else np.empty((0, 3), dtype=np.int32))


def sweep_elliptic(points, widths, depths, sides=24, cap=True,
                   normal_hint=(0, 1, 0)):
    points = np.asarray(points, dtype=np.float64)
    count = len(points)
    widths = np.broadcast_to(np.asarray(widths, dtype=float), (count,))
    depths = np.broadcast_to(np.asarray(depths, dtype=float), (count,))
    angles = np.linspace(0, 2 * math.pi, sides, endpoint=False)
    frames, previous = [], None
    for i, p in enumerate(points):
        tangent = unit(points[min(i + 1, count - 1)] - points[max(i - 1, 0)])
        hint = np.asarray(normal_hint if previous is None else previous)
        normal = hint - tangent * np.dot(hint, tangent)
        if np.linalg.norm(normal) < 1e-7:
            hint = np.eye(3)[int(np.argmin(np.abs(tangent)))]
            normal = hint - tangent * np.dot(hint, tangent)
        normal = unit(normal)
        binormal = unit(np.cross(tangent, normal))
        frames.append((normal, binormal))
        previous = normal
    vertices = np.asarray([p + widths[i] * math.cos(a) * frames[i][0]
                           + depths[i] * math.sin(a) * frames[i][1]
                           for i, p in enumerate(points) for a in angles])
    faces = []
    for i in range(count - 1):
        for j in range(sides):
            a = i * sides + j
            b = i * sides + (j + 1) % sides
            c = (i + 1) * sides + (j + 1) % sides
            d = (i + 1) * sides + j
            faces.extend([(a, b, c), (a, c, d)])
    if cap:
        start, end = len(vertices), len(vertices) + 1
        vertices = np.concatenate([vertices, [points[0], points[-1]]])
        for j in range(sides):
            faces.append((start, (j + 1) % sides, j))
            faces.append((end, (count - 1) * sides + j,
                          (count - 1) * sides + (j + 1) % sides))
    return vertices, np.asarray(faces, dtype=np.int32)


def tube(points, radius, sides=12, cap=True):
    return sweep_elliptic(points, radius, radius, sides=sides, cap=cap)


def torus(center, major_radius, minor_radius, axis='y',
          major_steps=128, minor_steps=12):
    center = np.asarray(center, dtype=float)
    axis = {'x': np.array([1., 0, 0]), 'y': np.array([0., 1, 0]),
            'z': np.array([0., 0, 1])}[axis] if isinstance(axis, str) else unit(axis)
    first = unit(np.cross(axis, np.eye(3)[int(np.argmin(np.abs(axis)))]))
    second = np.cross(axis, first)
    vertices, faces = [], []
    for i in range(major_steps):
        a = 2 * math.pi * i / major_steps
        radial = math.cos(a) * first + math.sin(a) * second
        for j in range(minor_steps):
            b = 2 * math.pi * j / minor_steps
            vertices.append(center + (major_radius + minor_radius * math.cos(b)) * radial
                            + minor_radius * math.sin(b) * axis)
    for i in range(major_steps):
        for j in range(minor_steps):
            a = i * minor_steps + j
            b = ((i + 1) % major_steps) * minor_steps + j
            c = ((i + 1) % major_steps) * minor_steps + (j + 1) % minor_steps
            d = i * minor_steps + (j + 1) % minor_steps
            faces.extend([(a, b, c), (a, c, d)])
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32)


def ellipsoid(center, radii, rings=20, sectors=40):
    center, radii = np.asarray(center), np.asarray(radii)
    vertices = [center + [0, 0, radii[2]]]
    for i in range(1, rings):
        phi = math.pi * i / rings
        for j in range(sectors):
            a = 2 * math.pi * j / sectors
            vertices.append(center + radii * [math.sin(phi) * math.cos(a),
                                             math.sin(phi) * math.sin(a), math.cos(phi)])
    bottom = len(vertices)
    vertices.append(center - [0, 0, radii[2]])
    faces = []
    for j in range(sectors):
        faces.append((0, 1 + j, 1 + (j + 1) % sectors))
    for i in range(rings - 2):
        for j in range(sectors):
            a = 1 + i * sectors + j
            b = 1 + (i + 1) * sectors + j
            c = 1 + (i + 1) * sectors + (j + 1) % sectors
            d = 1 + i * sectors + (j + 1) % sectors
            faces.extend([(a, b, c), (a, c, d)])
    for j in range(sectors):
        faces.append((bottom, 1 + (rings - 2) * sectors + (j + 1) % sectors,
                      1 + (rings - 2) * sectors + j))
    return np.asarray(vertices), np.asarray(faces, dtype=np.int32)


def cubic(points, count=48):
    """Interpolate a smooth open curve through control points."""
    from scipy.interpolate import CubicSpline
    points = np.asarray(points, dtype=float)
    distance = np.r_[0., np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    if len(points) < 3:
        return np.linspace(points[0], points[-1], count)
    return CubicSpline(distance / distance[-1], points, axis=0)(np.linspace(0, 1, count))

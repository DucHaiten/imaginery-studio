"""Surface-bound portrait detail derived from the current reconstruction.

The R19 portrait used three useful production mechanisms: contact-constrained
fibre guides, spherical eye components, and closed garment facings.  This
module implements those mechanisms without that portrait's meshes, vertex
numbers, camera constants, hand drawn masks, colours, or measured coordinates.

Reference pixels are observations.  Strand layout, hidden surface colour,
material response, and garment construction remain explicitly named priors.
No function edits an input mesh, image, label map, or camera in place.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree

from .reconstruction import camera_model, project_points


def _unit(value):
    value = np.asarray(value, dtype=float)
    return value / np.maximum(np.linalg.norm(value, axis=-1, keepdims=True), 1e-15)


def _array_identity(value):
    value = np.ascontiguousarray(value)
    return hashlib.sha256(value.dtype.str.encode() + str(value.shape).encode() + value.tobytes()).hexdigest()


def _mesh_arrays(surface):
    vertices = np.asarray(surface['vertices'], dtype=float)
    faces = np.asarray(surface['faces'], dtype=np.int64)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices)
            or faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
            or not np.isfinite(vertices).all() or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError('Portrait detail requires a finite, indexed triangle surface')
    cross = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    area = np.linalg.norm(cross, axis=1) / 2
    if not np.isfinite(area).all() or area.sum() <= 0:
        raise ValueError('Portrait detail support has no finite surface area')
    if surface.get('normals') is not None:
        normals = np.asarray(surface['normals'], dtype=float)
        if normals.shape != vertices.shape or not np.isfinite(normals).all() or np.any(np.linalg.norm(normals, axis=1) < 1e-10):
            raise ValueError('Portrait detail support normals must be finite nonzero vectors')
        normals = _unit(normals)
    else:
        normals = np.zeros_like(vertices)
        for k in range(3):
            np.add.at(normals, faces[:, k], cross)
        normals = _unit(normals)
    return vertices, faces, normals, area


def portrait_frame(anatomy=None, fitted_vertices=None, frame=None):
    """Return photo-right, anterior and superior axes in current world space.

    Indices below are public MediaPipe *landmark names*, resolved through the
    current anatomy's correspondence.  They are never fixed mesh vertex IDs.
    An explicit frame is accepted for a different detector or arbitrary pose.
    """
    if frame is not None:
        origin = np.asarray(frame.get('origin', [0, 0, 0]), float)
        right, up = np.asarray(frame['right'], float), np.asarray(frame['up'], float)
        if origin.shape != (3,) or right.shape != (3,) or up.shape != (3,) or not np.isfinite(np.r_[origin, right, up]).all():
            raise ValueError('Portrait frame must contain finite three-dimensional axes')
        right = _unit(right)
        up = up - right * np.dot(right, up)
        if np.linalg.norm(up) < 1e-8 or np.linalg.norm(right) < .99:
            raise ValueError('Portrait right and up axes must be independent')
        up = _unit(up)
        front = _unit(np.cross(right, up))
        if frame.get('front') is not None and np.dot(front, _unit(frame['front'])) < .999:
            raise ValueError('Portrait front must agree with right cross up')
    elif anatomy is not None and fitted_vertices is not None:
        ids = np.asarray(anatomy['landmark_vertices'], int)
        points = np.asarray(fitted_vertices, float)[ids]
        right = _unit(points[[263, 362]].mean(0) - points[[33, 133]].mean(0))
        up = points[10] - points[152]
        up = _unit(up - right * np.dot(up, right))
        front = _unit(np.cross(right, up))
        origin = points[[33, 133, 263, 362]].mean(0)
        if min(np.linalg.norm(right), np.linalg.norm(up), np.linalg.norm(front)) < .99:
            raise ValueError('Current fitted facial landmarks cannot define a portrait frame')
    else:
        origin = np.zeros(3)
        right, front, up = np.eye(3)[0], -np.eye(3)[1], np.eye(3)[2]
    return {'origin': origin, 'right': right, 'front': front, 'up': up}


class SurfaceContact:
    """Exact closest-point queries over nearby triangles, including their edges.

    The acceleration structure chooses candidate triangles, not approximate
    vertex contacts.  Contact positions and roots are stored as triangle IDs
    and barycentrics, so a caller can re-evaluate them on another fitted pose.
    """
    def __init__(self, surface):
        self.vertices, self.faces, self.normals, self.area = _mesh_arrays(surface)
        self.triangles = self.vertices[self.faces]
        self.tree = cKDTree(self.triangles.mean(1))
        self.identity = _array_identity(self.vertices) + ':' + _array_identity(self.faces)

    def closest(self, points, candidates=20):
        points = np.asarray(points, float)
        if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
            raise ValueError('Contact query points must be finite three-vectors')
        if not len(points):
            return {'points': points.copy(), 'normals': points.copy(), 'faces': np.empty(0, int),
                    'barycentric': points.copy(), 'distance': np.empty(0)}
        result = {key: [] for key in ('points', 'normals', 'faces', 'barycentric', 'distance')}
        # Bound the temporary query tensor for a production-sized groom.
        for first in range(0, len(points), 4096):
            p = points[first:first + 4096]
            ids = self.tree.query(p, k=min(int(candidates), len(self.faces)))[1]
            if ids.ndim == 1:
                ids = ids[:, None]
            tri = self.triangles[ids]
            a, b, c = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
            ab, ac, ap = b - a, c - a, p[:, None] - a
            d00 = np.einsum('nki,nki->nk', ab, ab)
            d01 = np.einsum('nki,nki->nk', ab, ac)
            d11 = np.einsum('nki,nki->nk', ac, ac)
            d20 = np.einsum('nki,nki->nk', ap, ab)
            d21 = np.einsum('nki,nki->nk', ap, ac)
            den = d00 * d11 - d01 * d01
            safe = np.where(np.abs(den) > 1e-28, den, 1.)
            v = (d11 * d20 - d01 * d21) / safe
            w = (d00 * d21 - d01 * d20) / safe
            bary = np.stack([1 - v - w, v, w], axis=2)
            inside = (bary >= 0).all(2) & (den > 1e-28)
            q = np.einsum('nkj,nkji->nki', bary, tri)
            distance = np.sum((q - p[:, None]) ** 2, axis=2)
            distance[~inside] = np.inf
            best_bary = bary.copy()
            best_point = q.copy()
            for ia, ib in ((0, 1), (1, 2), (2, 0)):
                edge = tri[:, :, ib] - tri[:, :, ia]
                t = np.clip(np.einsum('nki,nki->nk', p[:, None] - tri[:, :, ia], edge)
                            / np.maximum(np.sum(edge ** 2, axis=2), 1e-30), 0, 1)
                q = tri[:, :, ia] + t[:, :, None] * edge
                d = np.sum((q - p[:, None]) ** 2, axis=2)
                use = d < distance
                edge_bary = np.zeros_like(bary)
                edge_bary[:, :, ia], edge_bary[:, :, ib] = 1 - t, t
                best_bary[use], best_point[use], distance[use] = edge_bary[use], q[use], d[use]
            choice = np.argmin(distance, axis=1)
            row = np.arange(len(p))
            face_ids = ids[row, choice]
            weights = best_bary[row, choice]
            normal = _unit(np.einsum('nj,nji->ni', weights, self.normals[self.faces[face_ids]]))
            for key, value in [('points', best_point[row, choice]), ('normals', normal), ('faces', face_ids),
                               ('barycentric', weights), ('distance', np.sqrt(distance[row, choice]))]:
                result[key].append(value)
        return {key: np.concatenate(value) for key, value in result.items()}

    def closest_exact(self, points):
        """Complete closest triangles using centroid-radius bounds.

        A fixed nearest-centroid count can miss a long triangle. The initial
        query only supplies an upper bound; every triangle capable of beating
        it enters the exact narrow phase. This is used for layer contact where
        a missed surface could become an exposed penetration.
        """
        import trimesh
        points=np.asarray(points,float)
        if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():raise ValueError('Contact points must be finite three-vectors')
        centres=self.triangles.mean(1);radius=np.linalg.norm(self.triangles-centres[:,None],axis=2).max(1)
        result={key:[] for key in ('points','normals','faces','barycentric','distance')}
        tolerance=max(float(np.linalg.norm(np.ptp(self.vertices,axis=0))),1e-12)*1e-12
        for first in range(0,len(points),256):
            current=points[first:first+256];initial=self.closest(current,candidates=8);bounds=initial['distance']
            groups=self.tree.query_ball_point(current,bounds+radius.max()+tolerance)
            for point,bound,group in zip(current,bounds,groups):
                ids=np.asarray(group,int);ids=ids[np.linalg.norm(centres[ids]-point,axis=1)-radius[ids]<=bound+tolerance]
                closest=trimesh.triangles.closest_point(self.triangles[ids],np.broadcast_to(point,(len(ids),3)))
                distances=np.linalg.norm(closest-point,axis=1);choice=int(np.argmin(distances));face=int(ids[choice]);position=closest[choice]
                bary=trimesh.triangles.points_to_barycentric(self.triangles[[face]],position[None])[0]
                normal=_unit(bary@self.normals[self.faces[face]])
                for key,value in [('points',position),('normals',normal),('faces',face),('barycentric',bary),('distance',float(distances[choice]))]:result[key].append(value)
        return {key:np.asarray(value,int if key=='faces' else float) for key,value in result.items()}

    def sample(self, count, rng, face_weights=None):
        probability = self.area.copy()
        if face_weights is not None:
            probability *= np.asarray(face_weights, float)
        if not np.isfinite(probability).all() or np.any(probability < 0) or probability.sum() <= 0:
            raise ValueError('Surface sampling requires positive finite weighted area')
        ids = rng.choice(len(self.faces), int(count), p=probability / probability.sum())
        a = np.sqrt(rng.random(len(ids)))
        b = rng.random(len(ids))
        bary = np.column_stack([1 - a, a * (1 - b), a * b])
        return {'faces': ids, 'barycentric': bary,
                'points': np.einsum('nj,nji->ni', bary, self.triangles[ids]),
                'normals': _unit(np.einsum('nj,nji->ni', bary, self.normals[self.faces[ids]]))}


class DetailObservations:
    """Semantically gated source pixels and line orientation in calibrated views."""
    def __init__(self, views, images, categories, *, support=None, face_height=.14605):
        if not (len(views) == len(images) == len(categories)) or not len(views):
            raise ValueError('Portrait observations require matching cameras, images and categories')
        self.records = []
        self.face_height = float(face_height)
        self.identity = []
        for index, (view, rgb, labels) in enumerate(zip(views, images, categories)):
            if view.get('role') == 'heldout':
                continue
            rgb = np.asarray(rgb)
            labels = np.asarray(labels).squeeze()
            if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or labels.shape != rgb.shape[:2]:
                raise ValueError('Detail observations require unchanged uint8 RGB and matching semantic labels')
            camera = camera_model(view['camera'])
            if rgb.shape[:2] != (camera['height'], camera['width']):
                raise ValueError('Detail camera dimensions must match the supplied pixels')
            mask = np.asarray(view.get('mask', labels != 0), bool)
            if mask.shape != labels.shape:
                raise ValueError('Detail foreground mask dimensions do not match its source image')
            lum = rgb.astype(float) @ np.array([.2126, .7152, .0722]) / 255
            # Background and a neighbouring garment/hair class cannot become
            # beard evidence through the blur kernel.  Extend only observed
            # skin luminance across that semantic boundary before filtering.
            skin = np.isin(labels, [2, 3]) & mask
            skin_lum = lum
            if skin.any() and not skin.all():
                nearest = ndimage.distance_transform_edt(~skin, return_distances=False, return_indices=True)
                skin_lum = lum[tuple(nearest)]
            orientation_lum = lum
            if mask.any() and not mask.all():
                nearest = ndimage.distance_transform_edt(~mask, return_distances=False, return_indices=True)
                orientation_lum = lum[tuple(nearest)]
            # The smaller tensor eigenvector follows fibres, independently of
            # contrast sign.  Isotropic pixels retain an explicit guide prior.
            dy, dx = np.gradient(ndimage.gaussian_filter(orientation_lum, .6))
            xx = ndimage.gaussian_filter(dx * dx, 1.5)
            yy = ndimage.gaussian_filter(dy * dy, 1.5)
            xy = ndimage.gaussian_filter(dx * dy, 1.5)
            angle = .5 * np.arctan2(2 * xy, xx - yy) + np.pi / 2
            anisotropy = np.sqrt((xx - yy) ** 2 + 4 * xy * xy) / np.maximum(xx + yy, 1e-8)
            strength = np.clip(np.sqrt(xx + yy) / .025, 0, 1)
            record = {'source_index': index, 'id': view.get('id', str(index)), 'camera': camera, 'image': rgb,
                      'labels': labels, 'mask': mask, 'luminance': lum,
                      'dark_detail': np.maximum(ndimage.gaussian_filter(skin_lum, 1.8) - skin_lum, 0),
                      'broad_dark_detail': np.maximum(ndimage.gaussian_filter(skin_lum, 6) - skin_lum, 0),
                      'orientation': np.stack([np.cos(angle), np.sin(angle)], axis=2),
                      'orientation_confidence': anisotropy * strength}
            self.records.append(record)
            self.identity.append({'view': record['id'], 'image_sha256': _array_identity(rgb),
                                  'categories_sha256': _array_identity(labels), 'mask_sha256': _array_identity(mask),
                                  'camera': camera})
        if not self.records:
            raise ValueError('Detail generation needs at least one training reference')
        self.visibility = None
        if support is not None:
            from .reconstruction_appearance import projected_surface_context
            sv, sf, _, _ = _mesh_arrays(support)
            self.visibility = projected_surface_context(sv, sf, [{'camera': r['camera']} for r in self.records])

    def sample(self, points, normals, labels, *, regions=None):
        from .reconstruction_appearance import _surface_depth
        points, normals = np.asarray(points, float), _unit(normals)
        n = len(points)
        best = np.zeros(n)
        result = {'confidence': best, 'colors': np.zeros((n, 3), np.uint8), 'direction': np.zeros((n, 3)),
                  'orientation_confidence': np.zeros(n), 'dark_detail': np.zeros(n),
                  'broad_dark_detail': np.zeros(n), 'luminance': np.ones(n),
                  'source_view': np.full(n, -1, int), 'source_pixel': np.zeros((n, 2), int)}
        for index, record in enumerate(self.records):
            camera = record['camera']
            xy, depth = project_points(points, camera)
            x, y = np.rint(xy).astype(int).T
            h, w = record['labels'].shape
            valid = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (depth > camera['near_m'])
            x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
            valid &= record['mask'][y, x] & np.isin(record['labels'][y, x], labels)
            if regions is not None:
                region = regions[record['source_index']]
                valid &= np.asarray(region, bool)[y, x]
            transform = np.asarray(camera['world_to_camera'])
            facing = np.maximum(normals @ -transform[2, :3], 0)
            if self.visibility is not None:
                surface_depth = _surface_depth(self.visibility, index, xy)
                valid &= np.isfinite(surface_depth) & (depth - surface_depth <= max(self.face_height * .01, 2.2 / camera['fx']))
            confidence = facing ** 3 * valid
            use = confidence > best
            if not use.any():
                continue
            result['colors'][use] = record['image'][y[use], x[use]]
            result['source_view'][use] = record['source_index']
            result['source_pixel'][use] = np.column_stack([x[use], y[use]])
            direction2 = record['orientation'][y[use], x[use]]
            # Camera axes already contain the true orientation of this view.
            direction3 = direction2[:, :1] * transform[0, :3] + direction2[:, 1:] * transform[1, :3]
            direction3 -= normals[use] * np.sum(direction3 * normals[use], axis=1)[:, None]
            result['direction'][use] = _unit(direction3)
            for key in ('orientation_confidence', 'dark_detail', 'broad_dark_detail', 'luminance'):
                result[key][use] = record[key][y[use], x[use]]
            best[use] = confidence[use]
        return result


def _choose_tangent(normal, desired, frame):
    normal = _unit(normal)
    desired = np.broadcast_to(desired, normal.shape).copy()
    tangent = desired - normal * np.sum(desired * normal, axis=1)[:, None]
    missing = np.linalg.norm(tangent, axis=1) < 1e-6
    for axis in (frame['right'], frame['up'], frame['front']):
        alternative = axis - normal * np.sum(axis * normal, axis=1)[:, None]
        use = missing & (np.linalg.norm(alternative, axis=1) > .1)
        tangent[use] = alternative[use]
        missing = np.linalg.norm(tangent, axis=1) < 1e-6
    return _unit(tangent)


def _swept_fibres(paths, support_normals, radii, *, sides=6, taper=.94):
    """Closed, tapered fibres with a stable frame along each curved guide."""
    paths = np.asarray(paths, float)
    count, rings, _ = paths.shape
    if not count or rings < 3 or sides < 4:
        raise ValueError('A fibre sweep needs nonempty paths, three rings and four sides')
    tangent = _unit(np.gradient(paths, axis=1))
    first = _unit(np.cross(tangent[:, 0], support_normals[:, 0]))
    bad = np.linalg.norm(first, axis=1) < .9
    if bad.any():
        alternative = np.eye(3)[np.argmin(np.abs(tangent[bad, 0]), axis=1)]
        first[bad] = _unit(np.cross(tangent[bad, 0], alternative))
    axis = np.zeros_like(paths)
    axis[:, 0] = first
    for ring in range(1, rings):
        projected = axis[:, ring - 1] - tangent[:, ring] * np.sum(axis[:, ring - 1] * tangent[:, ring], axis=1)[:, None]
        bad = np.linalg.norm(projected, axis=1) < .1
        projected[bad] = np.cross(tangent[bad, ring], support_normals[bad, ring])
        axis[:, ring] = _unit(projected)
    other = _unit(np.cross(tangent, axis))
    angle = np.arange(sides) * (2 * np.pi / sides)
    radial = axis[:, :, None] * np.cos(angle)[None, None, :, None] + other[:, :, None] * np.sin(angle)[None, None, :, None]
    fraction = np.linspace(0, 1, rings)
    thickness = np.maximum((1 - fraction) ** .55, 1 - float(taper))
    vertices = paths[:, :, None] + radial * np.asarray(radii)[:, None, None, None] * thickness[None, :, None, None]
    local = []
    for ring in range(rings - 1):
        for j in range(sides):
            a, b = ring * sides + j, ring * sides + (j + 1) % sides
            local.extend([[a, b, a + sides], [b, b + sides, a + sides]])
    # The side winding uses the tangent cross-section orientation.  Closed
    # polygon fans make each strand an independently exportable solid.
    for j in range(1, sides - 1):
        local.append([0, j + 1, j])
        end = (rings - 1) * sides
        local.append([end, end + j, end + j + 1])
    local = np.asarray(local, np.int32)
    faces = (local[None] + (np.arange(count) * rings * sides)[:, None, None]).reshape(-1, 3)
    return vertices.reshape(-1, 3), faces, radial.reshape(-1, 3)


def _strand_color_atlas(colors, rings, sides):
    colors = np.asarray(colors, np.uint8)
    width = min(128, max(1, len(colors)))
    height = (len(colors) + width - 1) // width
    cells = np.zeros((height * width, 3), np.uint8)
    cells[:len(colors)] = colors
    if len(colors) < len(cells):
        cells[len(colors):] = colors[-1]
    texture = np.repeat(np.repeat(cells.reshape(height, width, 3), 2, axis=0), 2, axis=1)
    index = np.arange(len(colors))
    centres = np.column_stack([(index % width + .5) / width, (index // width + .5) / height])
    # A small nondegenerate longitudinal/circumferential chart stays entirely
    # inside the repeated source-colour texel.  Normal maps therefore have a
    # defined tangent basis even though each fibre retains one sampled colour.
    longitudinal, circumference = np.meshgrid(np.linspace(-.2, .2, rings), np.linspace(-.2, .2, sides), indexing='ij')
    local = np.column_stack([circumference.ravel() / width, longitudinal.ravel() / height])
    uv = centres[:, None] + local[None]
    return texture, uv.reshape(-1, 2)


def grow_surface_fibres(surface, observations, *, frame=None, face_height=.14605,
                        count=5000, kind='hair', seed=501, regions=None, options=None):
    """Grow an image-directed groom on this exact fitted support surface.

    Hair follows the current hair envelope.  Short facial fibres bind directly
    to the current anatomical skin.  A dark, textureless patch cannot create a
    beard: facial roots need observed local contrast in an anatomical region.
    """
    options = dict(options or {})
    if kind not in ('hair', 'brow', 'beard'):
        raise ValueError('Fibre kind must be hair, brow or beard')
    frame = portrait_frame(frame=frame)
    face_height = float(face_height)
    if not np.isfinite(face_height) or face_height <= 0 or not 0 <= int(count) <= 50000:
        raise ValueError('Fibre size and budget must be finite positive anatomical dimensions')
    contact = SurfaceContact(surface)
    report = {'kind': kind, 'requested_fibres': int(count), 'support_sha256': contact.identity,
              'method': 'image-directed tapered swept fibres with barycentric roots and triangle-surface contact',
              'observed': 'source RGB, semantic mask and projected line orientation',
              'inferred': 'individual strand positions, lengths, diameter, curve phase and occluded roots',
              'reference_identity': observations.identity}
    if not count:
        return {'part': None, 'report': {**report, 'fibres': 0, 'status': 'disabled'}}
    labels = [1] if kind == 'hair' else [2, 3]
    centres = contact.triangles.mean(1)
    normals = _unit(contact.normals[contact.faces].mean(1))
    evidence = observations.sample(centres, normals, labels, regions=regions)
    eligible = evidence['confidence'] > .015
    if not eligible.any():
        return {'part': None, 'report': {**report, 'fibres': 0, 'status': 'no_visible_semantic_support'}}
    rng = np.random.default_rng(int(seed))
    root = contact.sample(max(64, int(count) * (7 if kind != 'hair' else 3)), rng, eligible)
    sampled = observations.sample(root['points'], root['normals'], labels, regions=regions)
    visible = sampled['confidence'] > .015
    if kind == 'hair':
        density = np.ones(len(visible))
    elif kind == 'brow':
        density = np.clip((sampled['dark_detail'] - .006) * 16 + (sampled['broad_dark_detail'] - .018) * 7, 0, .97)
    else:
        density = np.clip((sampled['dark_detail'] - .009) * 25, 0, .9)
    selection = np.flatnonzero(visible & (rng.random(len(visible)) < density))[:int(count)]
    if not len(selection):
        return {'part': None, 'report': {**report, 'fibres': 0, 'status': 'no_observed_facial_fibre_contrast'}}
    root = {key: value[selection] for key, value in root.items()}
    sampled = {key: value[selection] for key, value in sampled.items()}
    n = len(selection)
    if kind == 'hair':
        facing = root['normals'] @ frame['front']
        desired = np.where((facing > .25)[:, None], frame['up'] * .8, -frame['up'] * .6)
        desired = desired - frame['front'] * .65 + frame['right'] * .25
        length_range, radius_range, rings = (.13, .34), (.00024, .00048), 18
        lift = face_height * .004
    elif kind == 'brow':
        side = np.sign((root['points'] - frame['origin']) @ frame['right'])
        desired = side[:, None] * frame['right'] * .9 + frame['up'] * .18
        length_range, radius_range, rings = (.009, .022), (.00014, .00023), 8
        lift = face_height * .0007
    else:
        desired = -frame['up'] + frame['front'] * .35
        length_range, radius_range, rings = (.0018, .0055), (.00012, .00020), 5
        lift = face_height * .0005
    if options.get('direction') is not None:
        direction = np.asarray(options['direction'], float)
        if direction.shape != (3,) or not np.isfinite(direction).all() or np.linalg.norm(direction) < 1e-8:
            raise ValueError('Fibre guide direction must be a finite nonzero world-space vector')
        desired = np.broadcast_to(direction, root['points'].shape)
    desired = _choose_tangent(root['normals'], desired, frame)
    observed_direction = sampled['direction']
    observed_direction *= np.where(np.sum(observed_direction * desired, axis=1) >= 0, 1, -1)[:, None]
    weight = sampled['orientation_confidence'][:, None] * .85
    direction = _unit(desired * (1 - weight) + observed_direction * weight)
    # Nearby roots share a guide phase and broad curl.  Fine jitter is small
    # compared with the guide: random independent spaghetti is not a hairstyle.
    guide_count = min(n, max(8, int(np.sqrt(n) * 1.5)))
    guide_ids = rng.choice(n, guide_count, replace=False)
    guide = cKDTree(root['points'][guide_ids]).query(root['points'])[1]
    phase = rng.uniform(0, 2 * np.pi, guide_count)[guide]
    lengths = face_height * rng.uniform(*length_range, n) * float(options.get('length_scale', 1.))
    radii = face_height * rng.uniform(*radius_range, n)
    if not np.isfinite(lengths).all() or np.any(lengths <= 0):
        raise ValueError('Fibre lengths must be finite and positive')
    paths = np.zeros((n, rings, 3))
    support_points = np.zeros_like(paths)
    support_normals = np.zeros_like(paths)
    support_points[:, 0], support_normals[:, 0] = root['points'], root['normals']
    step = lengths / (rings - 1)
    moving = root['points'].copy()
    normal = root['normals'].copy()
    bad_path = np.zeros(n, bool)
    for ring in range(1, rings):
        direction = _choose_tangent(normal, direction, frame)
        across = _unit(np.cross(normal, direction))
        # Shared low-amplitude waves, measured in strand length rather than in
        # fixed portrait coordinates, remain stable under changes of scale.
        wave = np.sin(phase + ring / (rings - 1) * np.pi * 1.3)
        advance = _unit(direction + across * wave[:, None] * (.20 if kind == 'hair' else .07))
        query = contact.closest(moving + advance * step[:, None])
        progress = np.linalg.norm(query['points'] - moving, axis=1)
        bad_path |= (progress < step * .18) | (progress > step * 1.8)
        bad_path |= np.sum(query['normals'] * normal, axis=1) < .65
        new_direction = _unit(query['points'] - moving)
        direction = _unit(direction * .45 + new_direction * .55)
        moving, normal = query['points'], query['normals']
        support_points[:, ring], support_normals[:, ring] = moving, normal
    fraction = np.linspace(0, 1, rings)
    taper = np.maximum((1 - fraction) ** .55, .06)
    clearance = radii[:, None] * taper[None] * 1.3 + lift * np.sin(np.pi * fraction)[None] ** 1.2
    if kind == 'beard':
        clearance += lengths[:, None] * fraction[None] * .30
    paths[:] = support_points + support_normals * clearance[:, :, None]
    # A whole fibre is rejected when its guide hits the support boundary.  Do
    # not slice a strand into open pieces or let it bridge an ear/skin gap.
    keep = ~bad_path
    if kind == 'hair':
        for ring in np.unique(np.linspace(1, rings - 1, 5).astype(int)):
            observed = observations.sample(support_points[:, ring], support_normals[:, ring], [1])
            keep &= observed['confidence'] > .005
    if not keep.any():
        return {'part': None, 'report': {**report, 'fibres': 0, 'status': 'all_guides_reached_support_boundary'}}
    root = {key: value[keep] for key, value in root.items()}
    sampled = {key: value[keep] for key, value in sampled.items()}
    paths, support_points, support_normals, radii = paths[keep], support_points[keep], support_normals[keep], radii[keep]
    clearance, lengths = clearance[keep], lengths[keep]
    vertices, faces, normals = _swept_fibres(paths, support_normals, radii, sides=6 if kind == 'hair' else 5)
    sides = 6 if kind == 'hair' else 5
    texture, uv = _strand_color_atlas(sampled['colors'], rings, sides)
    anchors = {'triangle_indices': root['faces'], 'barycentric': root['barycentric'],
               'points': root['points'], 'normals': root['normals'], 'support_sha256': contact.identity}
    reconstructed = np.einsum('nj,nji->ni', root['barycentric'], contact.triangles[root['faces']])
    root_error = np.linalg.norm(reconstructed - root['points'], axis=1)
    # Verify the actual cross sections, not only their centre paths.
    shaped = vertices.reshape(len(radii), rings, sides, 3)
    separation = np.sum((shaped - support_points[:, :, None]) * support_normals[:, :, None], axis=3)
    report.update({'status': 'generated_with_geometric_checks', 'fibres': len(radii), 'guide_groups': guide_count,
                   'rejected_boundary_guides': int((~keep).sum()), 'vertices': len(vertices), 'triangles': len(faces),
                   'root_surface_max_error_m': float(root_error.max()),
                   'minimum_cross_section_plane_clearance_m': float(separation.min()),
                   'minimum_centre_clearance_m': float(clearance.min()),
                   'length_range_m': [float(lengths.min()), float(lengths.max())],
                   'radius_range_m': [float(radii.min()), float(radii.max())],
                   'source_pixel_colors_exact': True, 'finite_geometry': bool(np.isfinite(vertices).all()),
                   'observed_orientation_fraction': float(np.mean(sampled['orientation_confidence'] > .2)),
                   'geometry_sha256': _array_identity(vertices), 'colors_sha256': _array_identity(sampled['colors'])})
    if report['minimum_cross_section_plane_clearance_m'] < -face_height * 1e-8:
        raise ValueError('Generated fibre cross section penetrates its supporting tangent plane')
    return {'part': {'vertices': vertices, 'faces': faces, 'normals': normals, 'uv': uv,
                     'texture_rgb': texture, 'appearance_mode': 'detail_source_pixels', 'attachment': anchors,
                     'material_kind': 'hair', 'material': {'roughness': .48 if kind == 'hair' else .65,
                                                        'native': {'two_sided': False}},
                     'method': report['method'], 'detail_report': report,
                     'guide_paths': paths, 'guide_surface_points': support_points,
                     'guide_surface_normals': support_normals, 'guide_radii_m': radii}, 'report': report}


def _polygon_mask(shape, points):
    result = Image.new('1', (shape[1], shape[0]))
    ImageDraw.Draw(result).polygon([tuple(map(float, p)) for p in points], fill=1)
    # PIL may expose a read-only memory view.  Region construction subtracts
    # mouths and dilates brows in place, so this function owns its array.
    return np.array(result, dtype=bool, copy=True)


def facial_regions(anatomy, fitted_vertices, views, categories, kind):
    """Landmark-defined observation regions, independent of portrait dimensions."""
    points = np.asarray(fitted_vertices)[np.asarray(anatomy['landmark_vertices'], int)]
    brows = ([70, 63, 105, 66, 107, 55, 65, 52, 53, 46],
             [300, 293, 334, 296, 336, 285, 295, 282, 283, 276])
    lower_face = [234, 93, 132, 58, 172, 136, 150, 149, 176, 148, 152,
                  377, 400, 378, 379, 365, 397, 288, 361, 323, 454, 327, 2, 98]
    lips = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
    result = []
    for view, labels in zip(views, categories):
        shape = np.asarray(labels).squeeze().shape
        xy, _ = project_points(points, view['camera'])
        if kind == 'brow':
            mask = np.logical_or.reduce([_polygon_mask(shape, xy[ids]) for ids in brows])
            mask = ndimage.binary_dilation(mask, iterations=max(1, int(round(view['camera']['fx'] * anatomy['face_height_m'] * .005))))
        elif kind == 'beard':
            mask = _polygon_mask(shape, xy[lower_face])
            mouth = _polygon_mask(shape, xy[lips])
            mask &= ~ndimage.binary_dilation(mouth, iterations=max(1, int(round(view['camera']['fx'] * anatomy['face_height_m'] * .008))))
        else:
            raise ValueError('Facial region kind must be brow or beard')
        result.append(mask)
    return result


def _fit_sphere(vertices):
    vertices = np.asarray(vertices, float)
    centre = np.linalg.lstsq(np.column_stack([2 * vertices, np.ones(len(vertices))]), np.sum(vertices ** 2, axis=1), rcond=None)[0][:3]
    radius = float(np.median(np.linalg.norm(vertices - centre, axis=1)))
    error = float(np.max(np.abs(np.linalg.norm(vertices - centre, axis=1) - radius)))
    if not np.isfinite(np.r_[centre, radius, error]).all() or radius <= 0 or error > radius * .015:
        raise ValueError('Eye detail requires a spherical current eyeball support')
    return centre, radius, error


def _sphere_direction_for_pixel(centre, radius, camera, pixel, fallback):
    transform = np.asarray(camera['world_to_camera'])
    local = np.array([(pixel[0] - camera['cx']) / camera['fx'], (pixel[1] - camera['cy']) / camera['fy'], 1.])
    origin = -transform[:3, :3].T @ transform[:3, 3]
    if camera['projection'] == 'orthographic':
        origin = origin + transform[:3, :3].T @ np.r_[local[:2], 0.]
        direction = transform[2, :3]
    else:
        direction = _unit(transform[:3, :3].T @ local)
    offset = origin - centre
    b = np.dot(offset, direction)
    discriminant = b * b - np.dot(offset, offset) + radius * radius
    if discriminant <= 0:
        return np.asarray(fallback), False
    hit = origin + direction * (-b - np.sqrt(discriminant))
    axis = _unit(hit - centre)
    return (axis, True) if np.dot(axis, fallback) > .4 else (np.asarray(fallback), False)


def _spherical_piece(centre, radius, axis, right, theta, sectors):
    """Spherical annulus/cap, with exact shared boundary rings and no overlap."""
    horizontal = _unit(right - axis * np.dot(right, axis))
    vertical = _unit(np.cross(axis, horizontal))
    phi = np.linspace(0, 2 * np.pi, sectors + 1)
    rings = []
    uv = []
    ids = []
    for angle in theta:
        if abs(np.sin(angle)) < 1e-12:
            ids.append(np.array([len(rings)]))
            rings.append(centre + radius * axis * np.cos(angle))
            uv.append([.5, (angle - theta[0]) / max(theta[-1] - theta[0], 1e-12)])
        else:
            start = len(rings)
            points = centre + radius * (axis * np.cos(angle) + np.sin(angle)
                                       * (np.cos(phi)[:, None] * horizontal + np.sin(phi)[:, None] * vertical))
            rings.extend(points)
            uv.extend(np.column_stack([np.arange(sectors + 1) / sectors,
                                       np.full(sectors + 1, (angle - theta[0]) / max(theta[-1] - theta[0], 1e-12))]))
            ids.append(np.arange(start, start + sectors + 1))
    faces = []
    for a, b in zip(ids[:-1], ids[1:]):
        if len(a) == 1:
            for j in range(sectors):
                faces.append([a[0], b[j], b[j + 1]])
        elif len(b) == 1:
            for j in range(sectors):
                faces.append([a[j], b[0], a[j + 1]])
        else:
            for j in range(sectors):
                k = j + 1
                faces.extend([[a[j], b[j], a[k]], [a[k], b[j], b[k]]])
    vertices, faces = np.asarray(rings), np.asarray(faces, int)
    normals = _unit(vertices - centre)
    crosses = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    if np.mean(np.sum(crosses * normals[faces].mean(1), axis=1)) < 0:
        faces = faces[:, [0, 2, 1]]
    return {'vertices': vertices, 'faces': faces, 'normals': normals, 'uv': np.asarray(uv),
            'boundary_first': vertices[ids[0]].copy(), 'boundary_last': vertices[ids[-1]].copy(),
            'theta_range': [float(theta[0]), float(theta[-1])]}


def _eye_texture(piece, centre, radius, axis, right, record, fallback, resolution=128):
    theta0, theta1 = piece['theta_range']
    horizontal = _unit(right - axis * np.dot(right, axis))
    vertical = _unit(np.cross(axis, horizontal))
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    theta = theta0 + (yy + .5) / resolution * (theta1 - theta0)
    phi = (xx + .5) / resolution * 2 * np.pi
    normals = axis * np.cos(theta)[:, :, None] + np.sin(theta)[:, :, None] * (
        np.cos(phi)[:, :, None] * horizontal + np.sin(phi)[:, :, None] * vertical)
    points = centre + radius * normals
    texture = np.broadcast_to(np.asarray(fallback, np.uint8), (resolution, resolution, 3)).copy()
    if record is None:
        return texture, 0.
    camera = record['camera']
    xy, depth = project_points(points.reshape(-1, 3), camera)
    x, y = np.rint(xy).astype(int).T
    h, w = record['labels'].shape
    valid = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (depth > camera['near_m'])
    x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
    valid &= record['mask'][y, x] & np.isin(record['labels'][y, x], [2, 3])
    valid &= normals.reshape(-1, 3) @ -np.asarray(camera['world_to_camera'])[2, :3] > .1
    texture.reshape(-1, 3)[valid] = record['image'][y[valid], x[valid]]
    return texture, float(valid.mean())


def build_eye_components(eyeball, *, frame=None, observations=None, detected_landmarks=None,
                         eye_index=0, sectors=96, iris_radius_ratio=.47, pupil_radius_ratio=.30):
    """Split the current spherical eye into a continuous sclera, iris and pupil.

    Optional 478-point observations constrain gaze and visible iris radius.
    Without them the axis and radii are declared anatomical priors.  Components
    share exact positions and outward normals along both circular boundaries.
    """
    frame = portrait_frame(frame=frame)
    centre, radius, sphere_error = _fit_sphere(eyeball['vertices'])
    axis = frame['front'].copy()
    record = None
    gaze_observed = False
    iris_ratio = float(iris_radius_ratio)
    if observations is not None:
        ranked = sorted(observations.records, key=lambda r: float(np.dot(frame['front'], -np.asarray(r['camera']['world_to_camera'])[2, :3])), reverse=True)
        for candidate in ranked:
            if np.dot(frame['front'], -np.asarray(candidate['camera']['world_to_camera'])[2, :3]) < .35:
                continue
            record = candidate
            if detected_landmarks is not None:
                observed = detected_landmarks[candidate['source_index']]
                if observed is not None and len(observed) >= 478:
                    observed = np.asarray(observed, float)
                    central = 468 if eye_index == 0 else 473
                    axis, gaze_observed = _sphere_direction_for_pixel(centre, radius, candidate['camera'], observed[central, :2], frame['front'])
                    ring = observed[central + 1:central + 5, :2] - observed[central, :2]
                    camera = candidate['camera']
                    measured = np.median(np.linalg.norm(ring / [camera['fx'], camera['fy']], axis=1))
                    if camera['projection'] == 'perspective':
                        measured *= project_points(centre[None], camera)[1][0]
                    if np.isfinite(measured) and measured > 0:
                        iris_ratio = float(np.clip(measured / radius, .25, .65))
            break
    pupil_ratio = float(pupil_radius_ratio)
    if not (0 < iris_ratio < .85 and 0 < pupil_ratio < .8) or not 24 <= int(sectors) <= 512:
        raise ValueError('Eye detail requires nested positive iris and pupil radii and at least 24 sectors')
    theta_iris = float(np.arcsin(iris_ratio))
    theta_pupil = float(np.arcsin(iris_ratio * pupil_ratio))
    theta = {'pupil': np.linspace(0, theta_pupil, 7),
             'iris': np.linspace(theta_pupil, theta_iris, 18),
             'sclera': np.linspace(theta_iris, np.pi, 40)}
    parts = {}
    default = {'pupil': [10, 10, 10], 'iris': [80, 75, 65], 'sclera': [184, 176, 167]}
    for name in ('pupil', 'iris', 'sclera'):
        piece = _spherical_piece(centre, radius, axis, frame['right'], theta[name], int(sectors))
        fallback = np.asarray(default[name], np.uint8)
        if record is not None:
            midpoint = (theta[name][0] + min(theta[name][-1], .9)) / 2
            sample = centre + radius * (axis * np.cos(midpoint) + frame['right'] * np.sin(midpoint))
            xy, _ = project_points(sample[None], record['camera'])
            x, y = np.rint(xy[0]).astype(int)
            h, w = record['labels'].shape
            if 0 <= x < w and 0 <= y < h and record['labels'][y, x] in (2, 3):
                fallback = record['image'][y, x]
        texture, observed_fraction = _eye_texture(piece, centre, radius, axis, frame['right'], record, fallback)
        piece.update({'texture_rgb': texture, 'appearance_mode': 'detail_source_pixels', 'material_kind': 'eye',
                      'material': {'roughness': .16 if name == 'sclera' else .12,
                                   'ior': 1.376, 'clearcoat': .25, 'native': {'two_sided': False}},
                      'method': 'concentric spherical components with shared exact boundary positions and normals',
                      'observed_texture_fraction': observed_fraction})
        parts[name] = piece
    boundary_error = max(float(np.max(np.abs(parts['pupil']['boundary_last'] - parts['iris']['boundary_first']))),
                         float(np.max(np.abs(parts['iris']['boundary_last'] - parts['sclera']['boundary_first']))))
    report = {'method': parts['iris']['method'], 'centre_m': centre.tolist(), 'radius_m': radius,
              'input_sphere_max_error_m': sphere_error, 'axis': axis.tolist(), 'gaze_from_observed_iris': gaze_observed,
              'iris_radius_m': radius * iris_ratio, 'pupil_radius_m': radius * iris_ratio * pupil_ratio,
              'shared_boundary_max_error_m': boundary_error, 'spherical_continuity': True,
              'observed': 'visible source pixels and detected iris centre/ring when supplied',
              'inferred': 'spherical eyeball, hidden surface colour, pupil radius and optical material response',
              'parts': {name: {'vertices': len(p['vertices']), 'triangles': len(p['faces']),
                               'observed_texture_fraction': p['observed_texture_fraction']} for name, p in parts.items()}}
    return {'parts': parts, 'report': report}


def material_detail_maps(base_color, *, kind='skin', valid_mask=None):
    """Preserve photographed colour and derive bounded, explicitly inferred maps."""
    rgb = np.asarray(base_color)
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3 or min(rgb.shape[:2]) < 2:
        raise ValueError('Material detail requires an unchanged uint8 RGB image of at least two pixels per axis')
    settings = {'skin': (.56, .38, .72, .85), 'hair': (.48, .30, .70, .65),
                'clothing': (.70, .48, .88, 1.1), 'eye': (.15, .10, .23, .08),
                'accessories': (.58, .35, .82, .6)}
    if kind not in settings:
        raise ValueError('Unknown portrait detail material kind: ' + str(kind))
    baseline, low, high, strength = settings[kind]
    luminance = rgb.astype(float) @ np.array([.2126, .7152, .0722]) / 255
    detail = luminance - ndimage.gaussian_filter(luminance, 1.6)
    detail = ndimage.gaussian_filter(detail, .45)
    dy, dx = np.gradient(detail)
    # OpenGL tangent convention, with a texture's downward raster axis mapped
    # to negative tangent V.  The base colour is returned byte-for-byte intact.
    nx = np.clip(-dx * strength, -.22, .22)
    ny = np.clip(dy * strength, -.22, .22)
    normal = _unit(np.stack([nx, ny, np.ones_like(nx)], axis=2))
    roughness = np.clip(baseline - detail * .45, low, high)
    if valid_mask is not None:
        mask = np.asarray(valid_mask, bool)
        if mask.shape != rgb.shape[:2]:
            raise ValueError('Material detail mask dimensions do not match the texture')
        usable = ndimage.binary_erosion(mask, iterations=2)
        normal[~usable] = [0, 0, 1]
        roughness[~usable] = baseline
    normal_image = np.rint(np.clip(normal * .5 + .5, 0, 1) * 255).astype(np.uint8)
    roughness_image = np.rint(roughness * 255).astype(np.uint8)
    report = {'kind': kind, 'base_color_sha256': _array_identity(rgb), 'base_color_unchanged': True,
              'method': 'bounded luminance-detail normal and roughness prior; not measured reflectance or recovered pore geometry',
              'roughness_domain': [low, high], 'roughness_range': [float(roughness_image.min() / 255), float(roughness_image.max() / 255)],
              'normal_minimum_z': float(normal[:, :, 2].min()), 'normal_convention': 'opengl',
              'finite_maps': bool(np.isfinite(normal).all() and np.isfinite(roughness).all())}
    return {'base_color': rgb.copy(), 'normal': normal_image, 'roughness': roughness_image, 'report': report}


def add_material_detail_maps(texture, *, root, kind='skin', prefix='portrait', chart_regions=None):
    """Persist native/exportable normal and roughness assets for an existing bake."""
    from .reference import _asset, _resolve
    root = Path(root)
    path = _resolve(texture['path'] if isinstance(texture, dict) else texture, root)
    source_file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    with Image.open(path) as image:
        rgb = np.asarray(image.convert('RGB'))
    result = material_detail_maps(rgb, kind=kind)
    if chart_regions is not None:
        regions=np.asarray(chart_regions,int)
        if regions.ndim!=2 or regions.shape[1]!=4:
            raise ValueError('Material charts require x, y, width, height rectangles')
        for x,y,width,height in regions:
            if min(x,y)<0 or min(width,height)<2 or x+width>rgb.shape[1] or y+height>rgb.shape[0]:
                raise ValueError('Material chart lies outside its source texture')
            local=material_detail_maps(rgb[y:y+height,x:x+width],kind=kind)
            result['normal'][y:y+height,x:x+width]=local['normal']
            result['roughness'][y:y+height,x:x+width]=local['roughness']
        result['report']['disjoint_charts_filtered_independently']=len(regions)
        result['report']['cross_chart_gradient_sampling']=False
    folder = root / 'textures' / 'portrait_detail'
    folder.mkdir(parents=True, exist_ok=True)
    textures, assets = {}, []
    for name in ('normal', 'roughness'):
        pixels = result[name]
        destination = folder / (prefix + '-' + name + '-' + _array_identity(pixels)[:20] + '.png')
        if not destination.exists():
            Image.fromarray(pixels).save(destination)
        asset = _asset(destination, root)
        textures[name] = {**asset, 'color_space': 'linear', 'filter': 'bilinear', 'wrap': 'repeat'}
        if name == 'normal':
            textures[name]['normal_convention'] = 'opengl'
            textures[name]['normal_source_sha256'] = source_file_hash
        assets.append(asset)
    if hashlib.sha256(path.read_bytes()).hexdigest() != source_file_hash:
        raise ValueError('Base-colour source changed during material detail generation')
    return {'textures': textures, 'artifacts': assets,
            'report': {**result['report'], 'source_file_sha256': source_file_hash}}


def _boundary_loops(faces):
    """Return manifold surface boundary cycles, without guessing across gaps."""
    faces = np.asarray(faces, int)
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    edges, counts = np.unique(edges, axis=0, return_counts=True)
    adjacency = {}
    for a, b in edges[counts == 1]:
        adjacency.setdefault(int(a), []).append(int(b))
        adjacency.setdefault(int(b), []).append(int(a))
    pending = set(adjacency)
    result = []
    while pending:
        start = min(pending)
        stack, component = [start], set()
        while stack:
            current = stack.pop()
            if current in component:
                continue
            component.add(current)
            stack.extend(adjacency[current])
        pending -= component
        if any(len(adjacency[v]) != 2 for v in component):
            continue
        path, previous, current = [start], -1, start
        while True:
            next_vertex = next(v for v in adjacency[current] if v != previous)
            if next_vertex == start:
                break
            path.append(next_vertex)
            previous, current = current, next_vertex
            if len(path) > len(component):
                raise ValueError('Nonmanifold garment boundary cycle')
        if len(path) >= 6:
            result.append(np.asarray(path, int))
    return result


def _collapse_float32_return_edges(vertices, faces, exterior_vertices, exterior_faces, roots):
    """Triangulate collapsed return strips in their actual stored precision.

    Adjacent return samples can share one nearest anatomical point. Welding
    those zero-length edges turns the last quad into a triangle instead of
    exporting a zero-area triangle. Exterior rows and faces keep their exact
    identities. Distinct positions and merely small triangles are not merged.
    """
    vertices = np.asarray(vertices, float)
    faces = np.asarray(faces, np.int64)
    roots = np.asarray(roots, np.int64)
    rounded = np.asarray(vertices, np.float32)
    returned = faces[exterior_faces:]
    edges = np.sort(np.concatenate([returned[:, [0, 1]], returned[:, [1, 2]], returned[:, [2, 0]]]), axis=1)
    edges = np.unique(edges, axis=0)
    coincident = edges[np.all(rounded[edges[:, 0]] == rounded[edges[:, 1]], axis=1)]
    parent = np.arange(len(vertices))

    def representative(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for a, b in coincident:
        a, b = representative(a), representative(b)
        if a == b:
            continue
        if a < exterior_vertices and b < exterior_vertices:
            raise ValueError('Anatomical return collapse would merge distinct exterior vertices')
        keep, remove = min(a, b), max(a, b)
        parent[remove] = keep
    mapping = np.asarray([representative(i) for i in range(len(vertices))])
    triangles = mapping[returned]
    retained = ((triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2])
                & (triangles[:, 2] != triangles[:, 0]))
    output_faces = np.vstack([faces[:exterior_faces], triangles[retained]])
    mapped_roots = mapping[roots]
    used = np.unique(np.r_[output_faces.ravel(), mapped_roots])
    kept = np.r_[np.arange(exterior_vertices), used[used >= exterior_vertices]]
    remap = np.full(len(vertices), -1, int)
    remap[kept] = np.arange(len(kept))
    output_vertices = vertices[kept]
    output_faces = remap[output_faces]
    output_roots = remap[mapped_roots]
    if not np.array_equal(output_vertices[output_roots].astype(np.float32), rounded[roots]):
        raise ValueError('Anatomical return collapse changed a stored attachment position')
    report = {'method': 'collapse only connected return edges with identical Float32 positions',
              'coincident_return_edges': len(coincident),
              'collapsed_return_vertices': len(vertices) - len(output_vertices),
              'collapsed_return_triangles': int((~retained).sum()),
              'exterior_positions_unchanged': np.array_equal(output_vertices[:exterior_vertices], vertices[:exterior_vertices]),
              'exterior_faces_unchanged': np.array_equal(output_faces[:exterior_faces], faces[:exterior_faces]),
              'float32_attachment_positions_unchanged': True,
              'attachment_representative_max_change_m': float(np.linalg.norm(output_vertices[output_roots] - vertices[roots], axis=1).max()) if len(roots) else 0.}
    return output_vertices, output_faces, output_roots, report


def _anatomical_classification_support(anatomy):
    """Close open support boundaries only to define a continuous signed field.

    The caps are never delivered and never become attachment triangles. Query
    their small mesh separately: a long cap triangle must not expand the
    nearest-triangle search radius over the complete anatomical mesh.
    """
    import trimesh
    from .reconstruction_surface import boundary_loops
    directed=np.concatenate([anatomy.faces[:,[0,1]],anatomy.faces[:,[1,2]],anatomy.faces[:,[2,0]]])
    _,inverse,count=np.unique(np.sort(directed,axis=1),axis=0,return_inverse=True,return_counts=True)
    boundary=directed[count[inverse]==1]
    vertices=anatomy.vertices.tolist();caps=[]
    for ring in boundary_loops(anatomy.faces):
        edges=boundary[np.isin(boundary,ring).all(1)]
        centre=len(vertices);vertices.append(anatomy.vertices[ring].mean(0).tolist())
        caps.extend([[int(b),int(a),centre] for a,b in edges])
    vertices=np.asarray(vertices,float);caps=np.asarray(caps,int).reshape(-1,3)
    faces=np.vstack([anatomy.faces,caps])
    closed=trimesh.Trimesh(vertices,faces,process=False)
    if not closed.is_watertight or not closed.is_winding_consistent:
        raise ValueError('Anatomical side classification requires closed oriented temporary support')
    support=None
    if len(caps):
        _,_,normals,_=_mesh_arrays({'vertices':vertices,'faces':faces})
        used=np.unique(caps);mapping=np.full(len(vertices),-1,int);mapping[used]=np.arange(len(used))
        support=SurfaceContact({'vertices':vertices[used],'faces':mapping[caps],'normals':normals[used]})
    # Interpolated vertex normals do not define inside/outside, even on a
    # convex tetrahedron. Use the native geometric first hit of the actual
    # closed mesh, preserving an already initialized renderer/backend.
    from .renderer import _runtime
    mi,_=_runtime()
    mesh=mi.Mesh('anatomical_side_classification',len(vertices),len(faces),
                 has_vertex_normals=False,has_vertex_texcoords=False)
    params=mi.traverse(mesh)
    params['vertex_positions']=vertices.astype(np.float32).ravel()
    params['faces']=faces.astype(np.uint32).ravel();params.update()
    scene=mi.load_dict({'type':'scene','support':mesh})
    return support,scene,{'temporary_cap_triangles':len(caps),'temporary_caps_delivered':False,
        'attachment_support':'unchanged original anatomical triangles',
        'sign_method':'native first geometric hit on closed oriented support in three ray directions',
        'native_geometry_precision':'Float32','classification_samples':0,'ray_vote_disagreement_samples':0}


def _anatomical_signed_distance(anatomy,points,classification):
    caps,scene,receipt=classification
    nearest=anatomy.closest_exact(points)
    distance=nearest['distance'].copy()
    if caps is not None:
        distance=np.minimum(distance,caps.closest_exact(points)['distance'])
    from .renderer import _runtime
    mi,dr=_runtime();votes=[]
    for value in ((1.,.371,.127),(-.213,1.,.519),(.427,-.273,1.)):
        direction=mi.Vector3f(*value)
        hit=scene.ray_intersect(mi.Ray3f(mi.Point3f(points.T),direction))
        votes.append(np.asarray(hit.is_valid()&(dr.dot(direction,hit.n)>0),bool))
    count=np.sum(votes,axis=0);ambiguous=(count!=0)&(count!=3)
    receipt['classification_samples']+=len(points)
    receipt['ray_vote_disagreement_samples']+=int(ambiguous.sum())
    precision=max(float(np.abs(anatomy.vertices).max()),float(np.ptp(anatomy.vertices,axis=0).max()))*np.finfo(np.float32).eps*16
    if np.any(ambiguous&(distance>precision)):
        raise ValueError('Closed anatomical volume has ambiguous native ray classification away from its surface')
    return np.where(count>=2,-distance,distance)


def _construct_anatomical_return(vertices,faces,boundary,edges,target):
    if not len(boundary):return vertices.copy(),faces.copy(),np.empty(0,int),{}
    mapping=np.full(len(vertices),-1,int);mapping[boundary]=np.arange(len(boundary))
    previous=np.arange(len(vertices));rows=[vertices];triangles=[faces];offset=len(vertices)
    for step in range(1,7):
        amount=step/6;position=vertices[boundary]*(1-amount)+target*amount
        ids=offset+np.arange(len(boundary));rows.append(position);offset+=len(position)
        a,b=edges.T;next_a=ids[mapping[a]];next_b=ids[mapping[b]]
        triangles.append(np.vstack([np.column_stack([previous[b],previous[a],next_a]),
                                    np.column_stack([previous[b],next_a,next_b])]))
        previous=np.full(len(vertices),-1,int);previous[boundary]=ids
    return _collapse_float32_return_edges(np.vstack(rows),np.vstack(triangles),len(vertices),len(faces),ids)


def _uncross_anatomical_roots(vertices,faces,boundary,edges,contact,embedding,*,initial,budget,output,max_trials=16):
    """Uncross a local root assignment, retaining its exact support tuples."""
    from .meshes import validate_mesh_arrays
    from .reconstruction_surface import surface_self_intersections
    output_v,output_f,roots,topology,pairs=output
    trials=[];accepted_count=0;maximum_reassignment=0.
    while len(pairs) and len(trials)<max_trials:
        root_columns={}
        for column,vertex in enumerate(roots):root_columns.setdefault(int(vertex),[]).append(column)
        candidates=set();candidate_checks=0
        for pair in pairs[:max_trials*8]:
            if candidate_checks>=max_trials*16:break
            if np.any(pair<len(faces)):continue
            sides=[]
            for triangle in output_f[pair]:
                root_ids=[int(vertex) for vertex in triangle if int(vertex) in root_columns]
                sides.append([column for vertex in root_ids for column in root_columns[vertex][:8]] if len(set(root_ids))>=2 else [])
            for a in sides[0]:
                if candidate_checks>=max_trials*16:break
                for b in sides[1]:
                    if candidate_checks>=max_trials*16:break
                    candidate_checks+=1
                    if a==b or embedding[a]!=embedding[b] or contact['faces'][a]!=contact['faces'][b]:continue
                    if np.linalg.norm(contact['points'][b]-initial[a])>budget[a] or np.linalg.norm(contact['points'][a]-initial[b])>budget[b]:continue
                    if np.array_equal(contact['points'][a].astype(np.float32),contact['points'][b].astype(np.float32)):continue
                    candidates.add(tuple(sorted((a,b))))
        candidates=sorted(candidates,key=lambda pair:(float(np.linalg.norm(contact['points'][pair[0]]-contact['points'][pair[1]])),pair))
        improved=False
        for a,b in candidates[:max_trials-len(trials)]:
            movement=float(np.linalg.norm(contact['points'][a]-contact['points'][b]))
            for value in contact.values():value[[a,b]]=value[[b,a]]
            target=contact['points']-contact['normals']*embedding[:,None]
            candidate_v,candidate_f,candidate_roots,candidate_topology=_construct_anatomical_return(vertices,faces,boundary,edges,target)
            candidate_pairs=surface_self_intersections(candidate_v.astype(np.float32),candidate_f)
            admissible=len(candidate_pairs)<len(pairs)
            if admissible:
                try:validate_mesh_arrays(candidate_v,candidate_f)
                except ValueError:admissible=False
            trials.append({'columns':[int(a),int(b)],'support_face':int(contact['faces'][a]),
                           'tuple_reassignment_m':movement,'float32_self_intersection_pairs':len(candidate_pairs),'accepted':admissible})
            if admissible:
                output_v,output_f,roots,topology,pairs=candidate_v,candidate_f,candidate_roots,candidate_topology,candidate_pairs
                accepted_count+=1;maximum_reassignment=max(maximum_reassignment,movement);improved=True;break
            for value in contact.values():value[[a,b]]=value[[b,a]]
        if not improved:break
    return output_v,output_f,roots,topology,pairs,{
        'method':'bounded same-triangle root-edge assignment uncrossing','maximum_trials':max_trials,
        'maximum_candidate_checks_per_round':max_trials*16,
        'trials':trials,'accepted_reassignments':accepted_count,'maximum_tuple_reassignment_m':maximum_reassignment,
        'support_point_normal_face_barycentric_tuples_preserved':True,'exterior_vertex_displacement_m':0.}


def _regularize_anatomical_return(vertices,faces,boundary,edges,loops,contact,embedding,anatomy,height):
    """Resolve a local noninjective nearest-point map within a metric budget.

    Only inferred anatomical correspondences move. Every trial projects back
    to actual support triangles and the complete Float32 layer is checked.
    An unresolved return remains a hard geometry failure.
    """
    from .reconstruction_surface import surface_self_intersections
    if not len(boundary):
        output=_construct_anatomical_return(vertices,faces,boundary,edges,np.empty((0,3)))
        return (*output,surface_self_intersections(vertices.astype(np.float32),faces),{'iterations':[],'root_displacement_max_m':0.})
    initial=contact['points'].copy();outer=vertices[boundary]
    budget=np.minimum(height*.01,np.maximum(height*.004,np.linalg.norm(initial-outer,axis=1)*.25))
    lookup=np.full(len(vertices),-1,int);lookup[boundary]=np.arange(len(boundary))
    neighbours=np.empty((len(boundary),2),int)
    for loop in loops:
        ids=lookup[loop];neighbours[ids,0]=np.roll(ids,1);neighbours[ids,1]=np.roll(ids,-1)
    history=[];best=None
    for attempt in range(9):
        target=contact['points']-contact['normals']*embedding[:,None]
        output_v,output_f,roots,topology=_construct_anatomical_return(vertices,faces,boundary,edges,target)
        pairs=surface_self_intersections(output_v.astype(np.float32),output_f)
        history.append({'iteration':attempt,'float32_self_intersection_pairs':len(pairs),
                        'root_displacement_max_m':float(np.linalg.norm(contact['points']-initial,axis=1).max())})
        if best is None or len(pairs)<best[0]:
            best=(len(pairs),attempt,output_v,output_f,roots,topology,pairs,
                  {key:value.copy() for key,value in contact.items()})
        if not len(pairs) or attempt==8 or np.any((pairs<len(faces)).all(1)):break
        affected=np.unique(output_f[pairs.ravel()]);affected=affected[affected>=len(vertices)]
        if not len(affected):break
        direction=target-outer;den=np.maximum(np.sum(direction*direction,axis=1),1e-30)
        columns=[]
        for start in range(0,len(affected),128):
            delta=output_v[affected[start:start+128],None]-outer
            amount=np.clip(np.einsum('nki,ki->nk',delta,direction)/den,0,1)
            columns.extend(np.argmin(np.sum((delta-amount[:,:,None]*direction)**2,axis=2),axis=1))
        columns=np.unique(columns);selected=np.unique(np.r_[columns,neighbours[columns].ravel()])
        goal=(contact['points'][selected]+contact['points'][neighbours[selected]].mean(1))*.5
        projected=anatomy.closest_exact(goal)
        accepted=np.linalg.norm(projected['points']-initial[selected],axis=1)<=budget[selected]
        if not accepted.any():break
        for key in ('points','normals','faces','barycentric','distance'):
            contact[key][selected[accepted]]=projected[key][accepted]
    _,retained_iteration,output_v,output_f,roots,topology,pairs,retained_contact=best
    for key,value in retained_contact.items():contact[key]=value
    output_v,output_f,roots,topology,pairs,uncrossing=_uncross_anatomical_roots(
        vertices,faces,boundary,edges,contact,embedding,initial=initial,budget=budget,
        output=(output_v,output_f,roots,topology,pairs))
    return output_v,output_f,roots,topology,pairs,{
        'method':'bounded local anatomical root correspondence regularization','iterations':history,
        'maximum_iterations':8,'retained_iteration':retained_iteration,
        'best_float32_self_intersection_pairs':len(pairs),'root_displacement_budget_max_m':float(budget.max()),
        'root_assignment_uncrossing':uncrossing,
        'root_displacement_max_m':float(np.linalg.norm(contact['points']-initial,axis=1).max()),
        'exterior_vertex_displacement_m':0.,'attachment_support':'actual anatomical triangles'}


def bind_outer_layer(surface, anatomy_surface, *, face_height, kind):
    """Finish an observed hair/cloth layer against its current anatomical support.

    Portions inside actual anatomy are trimmed at a continuous intersection,
    preserving the exterior envelope. Each real skin boundary returns to its
    exact nearest anatomical surface, ending slightly inside it as an explicit
    attachment, so an open sheet cannot expose a black void at its rim.
    The contact return is part of this layer, not a cosmetic covering object.
    """
    import trimesh
    from .reconstruction_surface import surface_cross_intersections,partition_surface_fields,split_surface_edges,simplify_boundary_sampling,surface_self_intersections
    vertices,faces,normals,_=_mesh_arrays(surface);vertices=vertices.copy();faces=faces.copy()
    anatomy=SurfaceContact({'vertices':anatomy_surface['vertices'],'faces':anatomy_surface['faces']})
    height=float(face_height)
    if kind not in ('hair','clothing') or not np.isfinite(height) or height<=0:raise ValueError('Anatomical layer kind and scale are required')
    vertices,faces,retained,boundary_sampling=simplify_boundary_sampling(vertices,faces,height*.002)
    normals=normals[retained];original=vertices.copy()
    clearance=height*.002;embedding=height*.0008;history=[];distance_cache={}
    original_faces=faces.copy();initial_area=float(trimesh.Trimesh(vertices,faces,process=False).area)
    classification=_anatomical_classification_support(anatomy)
    precision=max(float(np.abs(vertices).max()),float(np.ptp(vertices,axis=0).max()))*np.finfo(np.float32).eps*8
    initial_pairs=surface_cross_intersections(anatomy.vertices.astype(np.float32),anatomy.faces,vertices.astype(np.float32),faces)
    for iteration in range(9):
        keys=[np.ascontiguousarray(point).tobytes() for point in vertices]
        missing=np.asarray([i for i,key in enumerate(keys) if key not in distance_cache],int)
        if len(missing):
            signed=_anatomical_signed_distance(anatomy,vertices[missing],classification)
            for index,value in zip(missing,signed):distance_cache[keys[index]]=float(value)
        signed=np.array([distance_cache[key] for key in keys]);margin=signed-clearance
        # Reclassifying a Float32 boundary by sub-ULP arithmetic noise creates
        # slivers on every repeated cut. Retain the existing position within
        # its operation-error bound; the actual triangle contact gate below
        # still decides whether this exterior is admissible.
        stable=(margin<0)&(margin>=-precision);margin[stable]=0.
        if np.any(margin<0):
            values=np.column_stack([np.maximum(margin,0)+height*1e-12,np.maximum(-margin,0)+height*1e-12])
            partition,_=partition_surface_fields(vertices,faces,values)
            if 0 not in partition:raise ValueError('Observed outer layer lies entirely inside anatomical support')
            kept=partition[0];vertices=kept['vertices'];faces=kept['faces'];normals=kept['normals']
        pairs=surface_cross_intersections(anatomy.vertices.astype(np.float32),anatomy.faces,vertices.astype(np.float32),faces)
        history.append({'iteration':iteration,'outer_triangle_contact_pairs':len(pairs),'vertices':len(vertices),'triangles':len(faces),
                        'precision_stabilized_boundary_vertices':int(stable.sum()),'precision_tolerance_m':float(precision)})
        if not len(pairs):break
        vertices,faces=split_surface_edges(vertices,faces,np.unique(pairs[:,1]))
    if len(pairs):
        error=ValueError('Observed outer layer retains exposed anatomical intersections: '+str(len(pairs)))
        error.geometry_diagnostic={'vertices':vertices,'faces':faces,'original_vertices':original,
                                   'pairs':pairs,'history':history}
        raise error
    # Continuous trimming introduces boundary samples that the source-only
    # sampling pass could not inspect. Admit the simplification only if its
    # complete exported exterior retains both strict geometric properties.
    candidate_v,candidate_f,_,post_sampling=simplify_boundary_sampling(vertices,faces,height*.002)
    candidate_self=surface_self_intersections(candidate_v.astype(np.float32),candidate_f)
    candidate_cross=surface_cross_intersections(anatomy.vertices.astype(np.float32),anatomy.faces,candidate_v.astype(np.float32),candidate_f)
    post_sampling={**post_sampling,'candidate_self_intersection_pairs':len(candidate_self),
                   'candidate_anatomical_contact_pairs':len(candidate_cross),'accepted':not len(candidate_self) and not len(candidate_cross)}
    if post_sampling['accepted']:vertices,faces=candidate_v,candidate_f
    # Keep the source edge identity for folded facing/stitch construction even
    # after its open boundary has moved to the hidden anatomical attachment.
    loops=_boundary_loops(faces);contact_loops=loops
    boundary=np.unique(np.concatenate(contact_loops)) if contact_loops else np.empty(0,int)
    contact=anatomy.closest_exact(vertices[boundary]) if len(boundary) else None
    root_embedding=np.empty(0)
    semantic_roots=np.empty(0,bool)
    if len(boundary):
        source_edges=np.concatenate([original_faces[:,[0,1]],original_faces[:,[1,2]],original_faces[:,[2,0]]])
        _,source_inverse,source_counts=np.unique(np.sort(source_edges,axis=1),axis=0,return_inverse=True,return_counts=True)
        source_edges=source_edges[source_counts[source_inverse]==1]
        a=original[source_edges[:,0]];direction=original[source_edges[:,1]]-a;den=np.maximum(np.sum(direction*direction,axis=1),1e-30)
        distance=[]
        for first in range(0,len(boundary),256):
            points=vertices[boundary[first:first+256]];delta=points[:,None]-a
            t=np.clip(np.einsum('nki,ki->nk',delta,direction)/den,0,1)
            distance.extend(np.linalg.norm(delta-t[:,:,None]*direction,axis=2).min(1))
        semantic_roots=np.asarray(distance)<height*1e-8
        # A freshly cut root already tracks the anatomy. Its exact surface
        # return has zero embedding; only the original free semantic rim needs
        # an under-skin attachment. Do not wrap both kinds by one extrusion.
        root_embedding=np.where(semantic_roots,embedding,0.)
    directed=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    _,inverse,counts=np.unique(np.sort(directed,axis=1),axis=0,return_inverse=True,return_counts=True)
    edges=directed[(counts[inverse]==1)&np.isin(directed,boundary).all(1)]
    if len(boundary):
        contact=anatomy.closest_exact(contact['points'])
    output_v,output_f,root_indices,return_topology,self_pairs,correspondence=_regularize_anatomical_return(
        vertices,faces,boundary,edges,contact_loops,contact,root_embedding,anatomy,height)
    cross=np.cross(output_v[output_f[:,1]]-output_v[output_f[:,0]],output_v[output_f[:,2]]-output_v[output_f[:,0]])
    output_n=np.zeros_like(output_v)
    for corner in range(3):np.add.at(output_n,output_f[:,corner],cross)
    output_n/=np.maximum(np.linalg.norm(output_n,axis=1,keepdims=True),1e-300)
    from .meshes import validate_mesh_arrays
    from .reconstruction_surface import surface_self_intersections
    validate_mesh_arrays(output_v,output_f,output_n)
    self_pairs=surface_self_intersections(output_v.astype(np.float32),output_f)
    if len(self_pairs):
        error=ValueError('Anatomical layer return intersects itself: '+str(len(self_pairs)))
        error.geometry_diagnostic={'vertices':output_v,'faces':output_f,'pairs':self_pairs,'history':history,
                                   'root_correspondence':correspondence,'post_trim_boundary_sampling':post_sampling,
                                   'classification':classification[2]}
        raise error
    result={**surface,'vertices':output_v,'faces':output_f,'normals':output_n,
            'construction_rim_loops':contact_loops,'skin_boundary_vertices':boundary,
            'original_vertices':np.arange(len(output_v))}
    attachment={'support_sha256':np.asarray(anatomy.identity),'outer_face_count':np.asarray(len(faces),np.int64),
        'root_vertices':root_indices,'embedding_m':root_embedding,'semantic_roots':semantic_roots,
        'root_faces':contact['faces'] if contact else np.empty(0,int),
        'root_barycentric':contact['barycentric'] if contact else np.empty((0,3)),
        'root_points':contact['points'] if contact else np.empty((0,3)),
        'root_normals':contact['normals'] if contact else np.empty((0,3))}
    result['anatomical_layer_contact']=attachment
    report={'method':'continuous anatomical overlap trim and surface-bound skin return',
        'kind':kind,'support_sha256':anatomy.identity,'outer_vertices':len(vertices),'outer_triangles':len(faces),
        'source_outer_vertices':len(original),'source_outer_triangles':len(original_faces),'source_triangle_contact_pairs':len(initial_pairs),
        'retained_surface_area_m2':float(trimesh.Trimesh(vertices,faces,process=False).area),'source_surface_area_m2':initial_area,
        'exterior_envelope_displacement_m':0.,
        'outer_clearance_m':clearance,'outer_contact_pairs':0,'contact_return_triangles':len(output_f)-len(faces),
        'actual_float32_self_intersection_pairs':0,
        'contact_boundary_loops':len(contact_loops),'contact_root_vertices':len(root_indices),
        'semantic_rim_roots':int(semantic_roots.sum()),'anatomical_intersection_roots':int((~semantic_roots).sum()),
        'semantic_root_embedding_m':embedding,'anatomical_intersection_root_embedding_m':0.,
        'boundary_sampling':boundary_sampling,'post_trim_boundary_sampling':post_sampling,
        'root_correspondence':correspondence,'classification':classification[2],
        'unique_contact_root_vertices':len(np.unique(root_indices)),
        'return_topology':return_topology,
        'contact_is_intentional':'only the return ends enter the anatomical support; the exterior sheet has no triangle contacts',
        'hidden_construction':'anatomical attachment return is inferred from current geometry, not observed internal thickness',
        'repair_history':history}
    return result,report


def _resample_cycle(points, count):
    points = np.asarray(points, float)
    closed = np.vstack([points, points[0]])
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(closed, axis=0), axis=1))]
    at = np.arange(count) / count * arc[-1]
    return np.column_stack([np.interp(at, arc, closed[:, k]) for k in range(3)]), float(arc[-1])


def _closed_facing(surface_points, support_normals, thickness):
    """A folded band with a continuous inside return and closed edge walls."""
    rows, columns, _ = surface_points.shape
    outer = np.asarray(surface_points)
    inner = outer - np.asarray(support_normals) * thickness
    vertices = np.concatenate([outer.reshape(-1, 3), inner.reshape(-1, 3)])
    number = rows * columns
    faces = []
    for row in range(rows - 1):
        for col in range(columns):
            k = (col + 1) % columns
            a, b, c, d = row * columns + col, row * columns + k, (row + 1) * columns + col, (row + 1) * columns + k
            faces.extend([[a, c, b], [b, c, d], [a + number, b + number, c + number], [b + number, d + number, c + number]])
    for row in (0, rows - 1):
        for col in range(columns):
            k = (col + 1) % columns
            a, b = row * columns + col, row * columns + k
            wall = [[a, b, a + number], [b, b + number, a + number]]
            if row == 0:
                wall = [f[::-1] for f in wall]
            faces.extend(wall)
    import trimesh
    mesh = trimesh.Trimesh(vertices, np.asarray(faces, int), process=False)
    # The ordering of an observed border is arbitrary.  Set winding from its
    # generated closed topology, without replacing or changing any coordinates.
    trimesh.repair.fix_normals(mesh, multibody=True)
    if not mesh.is_watertight or not mesh.is_winding_consistent:
        raise ValueError('Generated garment facing must be a closed oriented surface')
    return np.asarray(mesh.vertices), np.asarray(mesh.faces), np.asarray(mesh.vertex_normals)


def _periodic_piping(points, normals, radius, sides=6):
    """A cyclic sweep with one consistent frame per real edge sample."""
    points, normals = np.asarray(points), _unit(normals)
    tangent = _unit(np.roll(points, -1, axis=0) - np.roll(points, 1, axis=0))
    across = _unit(np.cross(tangent, normals))
    other = _unit(np.cross(tangent, across))
    angle = np.arange(sides) * 2 * np.pi / sides
    radial = across[:, None] * np.cos(angle)[None, :, None] + other[:, None] * np.sin(angle)[None, :, None]
    vertices = (points[:, None] + float(radius) * radial).reshape(-1, 3)
    faces = []
    for ring in range(len(points)):
        next_ring = (ring + 1) % len(points)
        for j in range(sides):
            k = (j + 1) % sides
            a, b, c, d = ring * sides + j, ring * sides + k, next_ring * sides + j, next_ring * sides + k
            faces.extend([[a, b, c], [b, d, c]])
    import trimesh
    mesh = trimesh.Trimesh(vertices, np.asarray(faces, int), process=False)
    trimesh.repair.fix_normals(mesh, multibody=True)
    if not mesh.is_watertight or not mesh.is_winding_consistent:
        raise ValueError('Periodic garment piping must be a closed oriented surface')
    return mesh


def _geodesic_garment_layers(contact,loop,*,frame,face_height,options):
    """Thicken an intrinsic surface strip without intersecting guide columns."""
    import trimesh
    from scipy import sparse
    from scipy.sparse.csgraph import dijkstra
    from .reconstruction_surface import nonadjacent_intersections
    mesh=trimesh.Trimesh(contact.vertices,contact.faces,process=False)
    edges=np.asarray(mesh.edges_unique)
    lengths=np.linalg.norm(contact.vertices[edges[:,0]]-contact.vertices[edges[:,1]],axis=1)
    graph=sparse.coo_matrix((np.r_[lengths,lengths],(np.r_[edges[:,0],edges[:,1]],np.r_[edges[:,1],edges[:,0]])),
                           shape=(len(contact.vertices),len(contact.vertices))).tocsr()
    distance=dijkstra(graph,directed=False,indices=loop,min_only=True)
    width=face_height*float(options.get('width_face_heights',.13))
    thickness=face_height*float(options.get('thickness_face_heights',.005))
    lift=face_height*float(options.get('fold_lift_face_heights',.018))
    if not np.isfinite([width,thickness,lift]).all() or not (width>thickness>0 and 0<=lift<width):
        raise ValueError('Garment facing width, thickness and lift must be finite nested dimensions')
    vertices=contact.vertices.tolist();normals=contact.normals.tolist();values=distance.tolist();crossings={};faces=[]
    def intersection(a,b):
        key=tuple(sorted((int(a),int(b))))
        if key not in crossings:
            t=float((width-distance[a])/(distance[b]-distance[a]))
            crossings[key]=len(vertices)
            vertices.append(((1-t)*contact.vertices[a]+t*contact.vertices[b]).tolist())
            normals.append(((1-t)*contact.normals[a]+t*contact.normals[b]).tolist());values.append(width)
        return crossings[key]
    for face in contact.faces:
        polygon=[]
        for a,b in zip(face,np.roll(face,-1)):
            if distance[a]<=width:polygon.append(int(a))
            if (distance[a]<=width)!=(distance[b]<=width):polygon.append(intersection(a,b))
        polygon=list(dict.fromkeys(polygon))
        if len(polygon)>=3:faces.extend([[polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1)])
    faces=np.asarray(faces,int);used=np.unique(faces);remap=np.full(len(vertices),-1,int);remap[used]=np.arange(len(used))
    faces=remap[faces];base=np.asarray(vertices)[used];normal=_unit(np.asarray(normals)[used]);distance=np.asarray(values)[used]
    count=len(base);directed=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    _,inverse,edge_count=np.unique(np.sort(directed,axis=1),axis=0,return_inverse=True,return_counts=True)
    boundary=directed[edge_count[inverse]==1];walls=[]
    for a,b in boundary:walls.extend([[int(a),int(a)+count,int(b)],[int(b),int(a)+count,int(b)+count]])
    shell_faces=np.vstack([faces,faces[:,::-1]+count,np.asarray(walls,int)])
    root=contact.closest(contact.vertices[loop]);history=[];solved=False
    requested_thickness,requested_lift=thickness,lift;solid_receipt=None
    fraction=np.clip(distance/width,0,1)
    for attempt in range(5):
        displacement=thickness*1.08+lift*np.sin(np.pi*fraction)**1.4
        outer=base+normal*displacement[:,None];inner=outer-normal*thickness
        shell_vertices=np.vstack([outer,inner])
        collisions=nonadjacent_intersections(shell_vertices.astype(np.float32),shell_faces)
        history.append({'attempt':attempt,'width_m':width,'thickness_m':thickness,'fold_lift_m':lift,
                        'nonadjacent_intersections':int(len(collisions))})
        if not len(collisions):solved=True;break
        thickness*=.7;lift*=.5
    if not solved:
        # Normal offsets of a concave fold can overlap even though the support
        # itself is valid. Resolve their union as an implicit solid. This keeps
        # the requested construction thickness and folds instead of making the
        # entire garment arbitrarily thin until a collision counter vanishes.
        from skimage.measure import marching_cubes
        thickness,lift=requested_thickness,requested_lift
        displacement=thickness*1.08+lift*np.sin(np.pi*fraction)**1.4
        outer=base+normal*displacement[:,None];inner=outer-normal*thickness
        overlapping=trimesh.Trimesh(np.vstack([outer,inner]),shell_faces,process=False)
        pitch=thickness*.5;voxel=overlapping.voxelized(pitch).fill()
        field=ndimage.gaussian_filter(np.pad(voxel.matrix.astype(np.float32),2),.65)
        for sampling in (2,1):
            candidate_v,candidate_f,_,_=marching_cubes(field,.5,spacing=(pitch,)*3,
                                                      step_size=sampling,allow_degenerate=False)
            candidate_v+=voxel.transform[:3,3]-2*pitch
            candidate=trimesh.Trimesh(candidate_v,candidate_f,process=False);candidate.fix_normals()
            if not candidate.is_watertight or not candidate.is_winding_consistent:continue
            intersections=nonadjacent_intersections(np.asarray(candidate.vertices,np.float32),candidate.faces)
            history.append({'method':'implicit normal-offset union','voxel_size_m':pitch,'surface_sampling_step':sampling,
                            'nonadjacent_intersections':int(len(intersections))})
            if len(intersections):continue
            shell_vertices=np.asarray(candidate.vertices);shell_faces=np.asarray(candidate.faces);solved=True
            solid_receipt={'method':'implicit union of the intrinsic cloth-offset prisms',
                           'voxel_size_m':pitch,'surface_sampling_step':sampling,'surface_filter_sigma_m':pitch*.65,
                           'grid_shape':list(voxel.shape),'requested_construction_thickness_retained':True}
            break
    if not solved:return {'parts':{},'report':{'status':'intrinsic_facing_collision_not_resolved','repair_history':history}}
    shell=trimesh.Trimesh(shell_vertices,shell_faces,process=False)
    if not shell.is_watertight or not shell.is_winding_consistent:
        return {'parts':{},'report':{'status':'intrinsic_facing_topology_not_resolved','repair_history':history}}
    part={'vertices':shell_vertices,'faces':shell_faces,'normals':np.asarray(shell.vertex_normals),
          'appearance_mode':'projective','material_kind':'clothing','material':{'roughness':.7,'native':{'two_sided':False}},
          'method':'intrinsic geodesic cloth strip with an exact level-set edge, folded closed facing and sewn return',
          'attachment':{'triangle_indices':root['faces'],'barycentric':root['barycentric'],'points':root['points'],
                        'normals':root['normals'],'support_sha256':contact.identity}}
    parts={'clothing_edge_facing':part};seams=[];seam_normals=[]
    # The outer cut is a true level set. Its samples keep their cyclic order;
    # no independently advancing guide can cross a neighbouring guide.
    outer_contact=SurfaceContact({'vertices':shell_vertices,'faces':shell_faces,'normals':np.asarray(shell.vertex_normals)}) if solid_receipt else SurfaceContact({'vertices':outer,'faces':faces,'normals':normal})
    for ring in _boundary_loops(faces):
        if np.mean(distance[ring])<width*.8:continue
        length=float(np.linalg.norm(outer[ring]-np.roll(outer[ring],1,axis=0),axis=1).sum())
        points,_=_resample_cycle(outer[ring],int(np.clip(np.ceil(length/(face_height*.008)),24,640)))
        points=ndimage.gaussian_filter1d(points,1.,axis=0,mode='wrap')
        if solid_receipt:points+=contact.closest(points)['normals']*thickness
        query=outer_contact.closest(points)
        seams.append(query['points']+query['normals']*thickness*.4);seam_normals.append(query['normals'])
    if not seams:return {'parts':{},'report':{'status':'intrinsic_facing_seam_not_resolved','repair_history':history}}
    piping=[];stitch_meshes=[];spacing=face_height*.017;stitch_length=face_height*.009;stitches=0
    for points,ns in zip(seams,seam_normals):
        radius=thickness*.24
        for _ in range(5):
            pipe=_periodic_piping(points,ns,radius)
            if not len(nonadjacent_intersections(np.asarray(pipe.vertices,np.float32),pipe.faces)):break
            radius*=.6
        else:return {'parts':{},'report':{'status':'intrinsic_piping_collision_not_resolved','repair_history':history}}
        piping.append(pipe)
        closed=np.vstack([points,points[0]]);closed_n=np.vstack([ns,ns[0]])
        arc=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(closed,axis=0),axis=1))]
        at=np.arange(spacing*.5,arc[-1]-stitch_length,spacing);stitches+=len(at)
        if not len(at):continue
        sample_at=at[:,None]+np.linspace(0,stitch_length,4)[None]
        path=np.stack([np.interp(sample_at,arc,closed[:,k]) for k in range(3)],axis=2)
        sn=_unit(np.stack([np.interp(sample_at,arc,closed_n[:,k]) for k in range(3)],axis=2))
        path+=sn*thickness*.55
        sv,sf,nn=_swept_fibres(path,sn,np.full(len(at),thickness*.10),sides=5,taper=.1)
        stitch_meshes.append(trimesh.Trimesh(sv,sf,vertex_normals=nn,process=False))
    for name,meshes in (('clothing_edge_piping',piping),('clothing_edge_stitches',stitch_meshes)):
        if not meshes:continue
        combined=trimesh.util.concatenate(meshes)
        parts[name]={'vertices':np.asarray(combined.vertices),'faces':np.asarray(combined.faces),
                     'normals':np.asarray(combined.vertex_normals),'appearance_mode':'projective','material_kind':'clothing',
                     'material':{'roughness':.7,'native':{'two_sided':False}},'method':'separate sewn solids following the actual intrinsic facing return'}
    collisions={name:len(nonadjacent_intersections(p['vertices'].astype(np.float32),p['faces'])) for name,p in parts.items()}
    if any(collisions.values()):return {'parts':{},'report':{'status':'intrinsic_seam_collision_not_resolved','repair_history':history,'nonadjacent_intersections':collisions}}
    reconstructed=np.einsum('nj,nji->ni',root['barycentric'],contact.triangles[root['faces']])
    report={'method':part['method'],'status':'generated_with_geometric_checks','support_sha256':contact.identity,
            'observed':'current garment surface and supported skin/cloth neck opening',
            'inferred':'intrinsic facing width, fold lift, material thickness and stitch spacing',
            'boundary_length_m':float(np.linalg.norm(contact.vertices[loop]-np.roll(contact.vertices[loop],1,axis=0),axis=1).sum()),
            'boundary_samples':len(loop),'facing_width_m':width,'thickness_m':thickness,'fold_lift_m':lift,
            'root_surface_max_error_m':float(np.max(np.linalg.norm(reconstructed-root['points'],axis=1))),
            'minimum_inside_clearance_m':float(displacement.min()-thickness),'facing_watertight':True,'piping_watertight':True,
            'nonadjacent_intersections':collisions,'collision_checked_geometry':'export float32 vertices',
            'repair_history':history,'stitches':stitches,'stitch_spacing_m':spacing,
            'parts':{name:{'vertices':len(p['vertices']),'triangles':len(p['faces'])} for name,p in parts.items()}}
    if solid_receipt:
        report['implicit_solid_repair']=solid_receipt
        report['minimum_inside_clearance_m']=None
        report['construction_minimum_inner_offset_m']=float(displacement.min()-thickness)
        report['inside_clearance_status']='implicit solid may embed into its cloth support at convex edges; not asserted from nominal offsets'
    for p in parts.values():p['detail_report']=report
    return {'parts':parts,'report':report}


def build_garment_layers(garment, *, frame=None, face_height=.14605,
                         skin_boundary_vertices=None, options=None):
    """Build a folded facing, piping and stitches on a measured garment edge.

    This does not invent a jacket silhouette or use the old portrait's collar
    profile.  The existing garment envelope is retained.  An observed shared
    skin/cloth border identifies the neck opening; ambiguous or missing borders
    return an explicit skip instead of a detached decorative ring.
    """
    options = dict(options or {})
    frame = portrait_frame(frame=frame)
    contact = SurfaceContact(garment)
    face_height = float(face_height)
    if not np.isfinite(face_height) or face_height <= 0:
        raise ValueError('Garment details require a positive finite anatomical scale')
    loops = garment.get('construction_rim_loops')
    if loops is None:loops = _boundary_loops(contact.faces)
    report = {'method': 'folded closed facing, piping and separated stitches attached to current semantic garment boundary',
              'support_sha256': contact.identity, 'observed': 'current garment envelope and skin/clothing boundary',
              'inferred': 'facing construction, fold lift, material thickness and seam spacing'}
    if not loops:
        return {'parts': {}, 'report': {**report, 'status': 'no_manifold_garment_boundary'}}
    candidates = []
    height = (contact.vertices - frame['origin']) @ frame['up']
    shared = None
    if skin_boundary_vertices is not None:
        shared = set(map(int, np.asarray(skin_boundary_vertices)))
    for loop in loops:
        if shared is not None:
            fraction = np.mean([int(v) in shared for v in loop])
            if fraction < .75:
                continue
        else:
            # A lower crop edge is not a collar.  Without shared semantics use
            # only a boundary lying entirely in the upper half of this garment.
            fraction = 0.
            if np.quantile(height[loop], .1) < np.quantile(height, .5):
                continue
        points = contact.vertices[loop]
        length = np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1).sum()
        if not face_height * .25 < length < face_height * 15:
            continue
        # An isolated skin-labelled island beside a collar is not its neck
        # opening. The opening must span both sides of the anatomical frame
        # and enclose a finite neck-sized area in its transverse projection.
        across=(points-frame['origin'])@frame['right']
        depth=(points-frame['origin'])@frame['front']
        area=abs(float(np.sum(across*np.roll(depth,-1)-depth*np.roll(across,-1))))*.5
        if np.ptp(across)<face_height*.28 or area<face_height*face_height*.025:
            continue
        if np.mean(height[loop])<np.quantile(height,.25):
            continue
        candidates.append((float(np.mean(height[loop])) + fraction * face_height, loop, length))
    if not candidates:
        return {'parts': {}, 'report': {**report, 'status': 'no_supported_neck_boundary', 'boundary_cycles': len(loops)}}
    _, loop, length = max(candidates, key=lambda item: item[0])
    intrinsic=_geodesic_garment_layers(contact,loop,frame=frame,face_height=face_height,options=options)
    if intrinsic['parts']:
        intrinsic['report']['repair_history']=list(options.get('_repair_history',[]))+intrinsic['report']['repair_history']
        return intrinsic
    report['intrinsic_attempt']=intrinsic['report']
    columns = int(np.clip(np.ceil(length / (face_height * .012)), 48, 320))
    boundary, _ = _resample_cycle(contact.vertices[loop], columns)
    # Semantic ownership follows triangles, so its boundary has sampling-size
    # stair steps. Smooth the closed path in arc-length gauge before recovering
    # exact surface contacts. Adjacent sweep columns then share a continuous
    # direction instead of folding back along alternating triangle edges.
    smoothing_m=face_height*float(options.get('boundary_smoothing_face_heights',.018))
    if smoothing_m>0:
        boundary=ndimage.gaussian_filter1d(boundary,sigma=max(.5,smoothing_m*columns/length),axis=0,mode='wrap')
    root = contact.closest(boundary)
    # The adjacent triangle centroid points into cloth, regardless of camera,
    # head tilt, a sloping collar or the winding of this boundary loop.
    hint = contact.triangles[root['faces']].mean(1) - root['points']
    edge_tangent = _unit(np.roll(root['points'], -1, axis=0) - np.roll(root['points'], 1, axis=0))
    direction = _unit(np.cross(edge_tangent, root['normals']))
    # Triangle centroids choose only the inward sign.  Their lateral offsets
    # must not steer neighbouring rows towards one another and fold the band.
    sign = np.sum(direction * hint, axis=1)
    ambiguous = abs(sign) < face_height * 1e-8
    sign[ambiguous] = direction[ambiguous] @ -frame['up']
    direction *= np.where(sign >= 0, 1., -1.)[:, None]
    direction = _choose_tangent(root['normals'], direction + np.roll(direction, 1, axis=0) + np.roll(direction, -1, axis=0), frame)
    width = face_height * float(options.get('width_face_heights', .13))
    thickness = face_height * float(options.get('thickness_face_heights', .005))
    lift = face_height * float(options.get('fold_lift_face_heights', .018))
    if not np.isfinite([width, thickness, lift]).all() or not (width > thickness > 0 and 0 <= lift < width):
        raise ValueError('Garment facing width, thickness and lift must be finite nested dimensions')
    rows = 16
    surface_points = np.zeros((rows, columns, 3))
    surface_normals = np.zeros_like(surface_points)
    surface_points[0], surface_normals[0] = root['points'], root['normals']
    moving, normal = root['points'].copy(), root['normals'].copy()
    progress_rows = []
    for row in range(1, rows):
        direction = _choose_tangent(normal, direction, frame)
        query = contact.closest(moving + direction * width / (rows - 1))
        delta = query['points'] - moving
        progress_rows.append(np.linalg.norm(delta, axis=1))
        direction = _unit(direction * .5 + _unit(delta) * .5)
        moving, normal = query['points'], query['normals']
        surface_points[row], surface_normals[row] = moving, normal
    progress_rows = np.asarray(progress_rows)
    if np.mean(progress_rows < width / (rows - 1) * .12) > .03:
        return {'parts': {}, 'report': {**report, 'status': 'insufficient_cloth_support_for_facing',
                                       'stalled_fraction': float(np.mean(progress_rows < width / (rows - 1) * .12))}}
    fraction = np.linspace(0, 1, rows)
    # A rounded crest returns to the observed cloth instead of ending as an
    # open tube.  Both end bands have one full material thickness of contact.
    displacement = thickness * 1.08 + lift * np.sin(np.pi * fraction) ** 1.4
    outer = surface_points + surface_normals * displacement[:, None, None]
    vertices, faces, normals = _closed_facing(outer, surface_normals, thickness)
    part = {'vertices': vertices, 'faces': faces, 'normals': normals,
            'appearance_mode': 'projective', 'material_kind': 'clothing',
            'material': {'roughness': .7, 'native': {'two_sided': False}},
            'method': report['method'], 'attachment': {'triangle_indices': root['faces'],
            'barycentric': root['barycentric'], 'points': root['points'], 'support_sha256': contact.identity}}
    parts = {'clothing_edge_facing': part}
    seam_points = outer[-2] + surface_normals[-2] * thickness * .25
    closed = np.vstack([seam_points, seam_points[0]])
    closed_normals = np.vstack([surface_normals[-2], surface_normals[-2, 0]])
    pipe = _periodic_piping(seam_points, surface_normals[-2], thickness * .34)
    parts['clothing_edge_piping'] = {'vertices': np.asarray(pipe.vertices), 'faces': np.asarray(pipe.faces),
        'normals': np.asarray(pipe.vertex_normals), 'appearance_mode': 'projective', 'material_kind': 'clothing',
        'material': {'roughness': .65, 'native': {'two_sided': False}},
        'method': 'continuous piping following the generated facing return edge'}
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(closed, axis=0), axis=1))]
    spacing, stitch_length = face_height * .017, face_height * .009
    at = np.arange(spacing * .5, arc[-1] - stitch_length, spacing)
    if len(at):
        sample_at = at[:, None] + np.linspace(0, stitch_length, 4)[None]
        stitch_path = np.stack([np.interp(sample_at, arc, closed[:, k]) for k in range(3)], axis=2)
        stitch_normal = _unit(np.stack([np.interp(sample_at, arc, closed_normals[:, k]) for k in range(3)], axis=2))
        stitch_path += stitch_normal * thickness * .45
        sv, sf, sn = _swept_fibres(stitch_path, stitch_normal, np.full(len(at), thickness * .12), sides=5, taper=.1)
        parts['clothing_edge_stitches'] = {'vertices': sv, 'faces': sf, 'normals': sn,
            'appearance_mode': 'projective', 'material_kind': 'clothing',
            'material': {'roughness': .75, 'native': {'two_sided': False}},
            'method': 'separate closed stitches placed by actual seam arc length'}
    from .reconstruction_surface import nonadjacent_intersections
    collisions = {name: len(nonadjacent_intersections(p['vertices'].astype(np.float32), p['faces']))
                  for name, p in parts.items()}
    if any(collisions.values()):
        attempt = int(options.get('_repair_attempt', 0))
        history = list(options.get('_repair_history', [])) + [
            {'method':'intrinsic strip attempt','result':intrinsic['report']},
            {'attempt': attempt, 'width_m': width, 'thickness_m': thickness,
             'fold_lift_m': lift, 'nonadjacent_intersections': collisions}]
        if attempt < 2:
            repaired = dict(options)
            repaired.update(width_face_heights=width / face_height * .65,
                            thickness_face_heights=thickness / face_height * .75,
                            fold_lift_face_heights=lift / face_height * .65,
                            _repair_attempt=attempt + 1, _repair_history=history)
            return build_garment_layers(garment, frame=frame, face_height=face_height,
                                       skin_boundary_vertices=skin_boundary_vertices, options=repaired)
        return {'parts': {}, 'report': {**report, 'status': 'garment_detail_collision_not_resolved',
                                       'repair_history': history, 'nonadjacent_intersections': collisions}}
    root_reconstructed = np.einsum('nj,nji->ni', root['barycentric'], contact.triangles[root['faces']])
    report.update({'status': 'generated_with_geometric_checks', 'boundary_length_m': length,
                   'boundary_samples': columns, 'facing_width_m': width, 'thickness_m': thickness,
                   'fold_lift_m': lift, 'root_surface_max_error_m': float(np.max(np.linalg.norm(root_reconstructed - root['points'], axis=1))),
                   'minimum_inside_clearance_m': float(displacement.min() - thickness),
                   'facing_watertight': True, 'piping_watertight': bool(pipe.is_watertight),
                   'nonadjacent_intersections': collisions, 'collision_checked_geometry': 'export float32 vertices',
                   'repair_history': list(options.get('_repair_history', [])),
                   'stitches': len(at), 'stitch_spacing_m': spacing,
                   'parts': {name: {'vertices': len(p['vertices']), 'triangles': len(p['faces'])} for name, p in parts.items()}})
    for p in parts.values():
        p['detail_report'] = report
    return {'parts': parts, 'report': report}


def _merged_support(parts):
    vertices, faces, offset = [], [], 0
    for name, part in parts.items():
        if name.startswith('eye'):
            continue
        v, f, _, _ = _mesh_arrays(part)
        vertices.append(v)
        faces.append(f + offset)
        offset += len(v)
    return {'vertices': np.concatenate(vertices), 'faces': np.concatenate(faces)}


def build_portrait_details(parts, *, anatomy, fitted_vertices, views, images, categories,
                           detected_landmarks=None, options=None):
    """Return additions and explicit replacements for the portrait pipeline.

    Contract:
      * Existing arrays and source pixels remain unchanged.
      * ``parts`` contains new native meshes.  ``detail_source_pixels`` parts
        already have UVs and uint8 RGB textures; write them directly, without
        reprojecting, colour correction or unwrap.  ``projective`` parts use
        the existing support-only appearance context.
      * ``replace_parts`` names only spherical eyeballs replaced by their exact
        continuous components.  Keep original supports for visibility baking.
      * ``report`` is JSON serializable.  Attachment/guide arrays remain in the
        part for a caller to persist as editable binding data if desired.
    """
    options = dict(options or {})
    frame = portrait_frame(anatomy, fitted_vertices, options.get('frame'))
    face_height = float(anatomy['face_height_m'])
    observations = DetailObservations(views, images, categories, support=_merged_support(parts), face_height=face_height)
    added, reports, replace = {}, {}, []
    hair = parts.get('hair')
    if hair is not None:
        groom = grow_surface_fibres(hair, observations, frame=frame, face_height=face_height,
                                   count=int(options.get('hair_fibres', 5000)), seed=int(options.get('seed', 501)),
                                   options=options.get('hair'))
        reports['hair'] = groom['report']
        if groom['part'] is not None:
            added['hair_strands'] = groom['part']
    skin = parts.get('anatomy')
    if skin is not None:
        for offset, kind, default in ((1, 'brow', 1100), (2, 'beard', 4500)):
            region = facial_regions(anatomy, fitted_vertices, views, categories, kind)
            groom = grow_surface_fibres(skin, observations, frame=frame, face_height=face_height, kind=kind,
                                       count=int(options.get(kind + '_fibres', default)), regions=region,
                                       seed=int(options.get('seed', 501)) + offset, options=options.get(kind))
            reports[kind] = groom['report']
            if groom['part'] is not None:
                added['facial_' + kind] = groom['part']
    for index in (0, 1):
        name = 'eye_' + str(index)
        if name not in parts:
            continue
        eye = build_eye_components(parts[name], frame=frame, observations=observations,
                                   detected_landmarks=detected_landmarks, eye_index=index,
                                   sectors=int(options.get('eye_sectors', 96)))
        added.update({name + '_' + key: value for key, value in eye['parts'].items()})
        replace.append(name)
        reports[name] = eye['report']
    garment = parts.get('clothing')
    if garment is not None and options.get('garment_layers', True):
        # Anatomy and the observed outer envelope have independent vertex
        # number spaces. Only a real shared semantic boundary is a neck rim.
        shared = garment.get('skin_boundary_vertices')
        layers = build_garment_layers(garment, frame=frame, face_height=face_height,
                                     skin_boundary_vertices=shared, options=options.get('garment'))
        added.update(layers['parts'])
        reports['garment'] = layers['report']
    report = {'schema': 'imaginery.portrait_detail.v1',
              'implementation': 'reusable current-surface groom, spherical eye components and garment edge construction',
              'reference_identity': observations.identity,
              'frame': {key: value.tolist() for key, value in frame.items()},
              'face_height_m': face_height, 'source_geometry_reused_from_previous_portrait': False,
              'reference_rgb_modified': False, 'parts_added': list(added), 'parts_replaced': replace,
              'checks': reports, 'visual_acceptance': 'not_evaluated_by_this_geometry_builder'}
    # Keep serialization failure at the source of the report, not at the end of
    # a long native render/export job.
    json.dumps(report, allow_nan=False)
    return {'parts': added, 'replace_parts': replace, 'report': report}

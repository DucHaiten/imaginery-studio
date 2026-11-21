"""Shared structural geometry contracts and native-compatible mesh adapters."""
from __future__ import annotations
import math
import os
from pathlib import Path
import tempfile

import numpy as np


class MeshValidationError(ValueError):
    """A mesh cannot be consumed under its declared structural contract."""


def topology_report(vertices, faces):
    """Check edge and vertex-fan topology after exact normal/UV seam welding.

    This is an edge/connected-component check, not a self-intersection solver.
    No tolerance weld or geometry repair is performed.
    """
    v = np.asarray(vertices)
    f = np.asarray(faces, dtype=np.int64)
    points, aliases = np.unique(v, axis=0, return_inverse=True)
    triangles = aliases[f]
    directed = np.concatenate((triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]))
    ordered = np.sort(directed, axis=1)
    edges, inverse, counts = np.unique(ordered, axis=0, return_inverse=True, return_counts=True)
    signs = np.where(directed[:, 0] < directed[:, 1], 1, -1)
    winding = np.bincount(inverse, weights=signs, minlength=len(edges))
    boundary = counts == 1
    nonmanifold = counts > 2
    inconsistent = (counts == 2) & (winding != 0)
    # Each triangle corner belongs to a vertex fan. Join corners through
    # manifold shared edges, then count separate fans at each welded vertex.
    # This detects two closed shells touching at only one vertex, which an
    # edge-count-only check would incorrectly accept as a manifold surface.
    corner_parents = np.arange(len(triangles) * 3)
    def corner_root(a):
        while corner_parents[a] != a:
            corner_parents[a] = corner_parents[corner_parents[a]]
            a = corner_parents[a]
        return a
    rows = np.arange(len(directed))
    start_corner = (rows % len(triangles)) * 3 + rows // len(triangles)
    end_corner = (rows % len(triangles)) * 3 + (rows // len(triangles) + 1) % 3
    low_corner = np.where(directed[:, 0] < directed[:, 1], start_corner, end_corner)
    high_corner = np.where(directed[:, 0] < directed[:, 1], end_corner, start_corner)
    sorted_rows = np.argsort(inverse, kind='stable')
    starts = np.cumsum(counts) - counts
    for start in starts[counts == 2]:
        a, b = sorted_rows[start:start + 2]
        for left, right in ((low_corner[a], low_corner[b]), (high_corner[a], high_corner[b])):
            ra, rb = corner_root(left), corner_root(right)
            if ra != rb:
                corner_parents[rb] = ra
    roots = np.array([corner_root(i) for i in range(len(corner_parents))])
    distinct_fans = np.unique(np.column_stack((triangles.reshape(-1), roots)), axis=0)
    fan_counts = np.bincount(distinct_fans[:, 0], minlength=len(points))
    nonmanifold_vertices = int(np.count_nonzero(fan_counts > 1))
    parents = np.arange(len(points))
    def root(a):
        while parents[a] != a:
            parents[a] = parents[parents[a]]
            a = parents[a]
        return a
    for a, b in edges:
        ra, rb = root(a), root(b)
        if ra != rb:
            parents[rb] = ra
    used = np.unique(triangles)
    components = len({int(root(a)) for a in used})
    return {"method": "exact-position-welded triangle edges and vertex fans", "weld_tolerance_m": 0,
            "boundary_edges": int(boundary.sum()), "nonmanifold_edges": int(nonmanifold.sum()),
            "inconsistent_winding_edges": int(inconsistent.sum()), "components": components,
            "nonmanifold_vertices": nonmanifold_vertices,
            "closed": not bool(np.any(boundary | nonmanifold | inconsistent) or nonmanifold_vertices),
            "edge_examples": edges[boundary | nonmanifold | inconsistent][:8].tolist(),
            "self_intersection": "not_evaluated"}


def validate_mesh_arrays(vertices, faces, normals=None, uv=None, *, degeneracy="reject",
                         require_closed=False, report_topology=False):
    """Validate before narrowing indices or writing any artifact.

    The default rejects zero-area triangles after Float32 conversion. Near-zero
    triangles remain valid; a task-specific metric tolerance is a separate test.
    Missing normals/UV remain None so callers retain authored-data provenance.
    """
    if degeneracy not in {"reject", "allow"}:
        raise MeshValidationError("Mesh degeneracy policy must be reject or allow")
    try:
        raw_v = np.asarray(vertices)
        raw_f = np.asarray(faces)
        if raw_v.ndim != 2 or raw_v.shape[1] != 3 or len(raw_v) < 3 or raw_v.dtype.kind not in "fiu":
            raise MeshValidationError("Mesh vertices must be a numeric Nx3 array with at least three vertices")
        if raw_f.ndim != 2 or raw_f.shape[1] != 3 or not len(raw_f) or raw_f.dtype.kind not in "fiu":
            raise MeshValidationError("Mesh faces must be a nonempty numeric Mx3 index array")
        if not np.isfinite(raw_v).all():
            raise MeshValidationError("Mesh vertices must be finite")
        if not np.isfinite(raw_f).all() or np.any(raw_f != np.floor(raw_f)):
            raise MeshValidationError("Mesh face indices must be finite integers")
        if raw_f.min() < 0 or raw_f.max() >= len(raw_v) or raw_f.max() > np.iinfo(np.int32).max:
            raise MeshValidationError("Mesh face index is outside the vertex/index range")
        with np.errstate(over="ignore", invalid="ignore"):
            v = np.array(raw_v, dtype="<f4", order="C", copy=True)
        if not np.isfinite(v).all():
            raise MeshValidationError("Mesh vertices exceed the Float32 output range")
        f = np.array(raw_f, dtype="<i4", order="C", copy=True)
        n = None
        if normals is not None:
            raw_n = np.asarray(normals)
            if raw_n.shape != v.shape or raw_n.dtype.kind not in "fiu" or not np.isfinite(raw_n).all():
                raise MeshValidationError("Mesh normals must be a finite Nx3 array matching vertices")
            with np.errstate(over="ignore", invalid="ignore"):
                n = np.array(raw_n, dtype="<f4", order="C", copy=True)
            if not np.isfinite(n).all() or np.any(np.linalg.norm(n.astype(np.float64), axis=1) == 0):
                raise MeshValidationError("Mesh normals must be finite and nonzero after Float32 conversion")
        tex = None
        if uv is not None:
            raw_uv = np.asarray(uv)
            if raw_uv.shape != (len(v), 2) or raw_uv.dtype.kind not in "fiu" or not np.isfinite(raw_uv).all():
                raise MeshValidationError("Mesh UV must be a finite Nx2 array matching vertices")
            with np.errstate(over="ignore", invalid="ignore"):
                tex = np.array(raw_uv, dtype="<f4", order="C", copy=True)
            if not np.isfinite(tex).all():
                raise MeshValidationError("Mesh UV exceeds the Float32 output range")
        tri = v[f].astype(np.float64)
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
        degenerate = int(np.count_nonzero(area == 0))
        if degenerate and degeneracy == "reject":
            raise MeshValidationError(f"Mesh contains {degenerate} zero-area triangles after Float32 conversion")
        report = {"status": "pass", "vertices": len(v), "triangles": len(f),
                  "degeneracy_policy": degeneracy, "degenerate_triangles": degenerate,
                  "bounds": [v.min(axis=0).tolist(), v.max(axis=0).tolist()],
                  "authored_normals": normals is not None, "authored_uv": uv is not None}
        if require_closed or report_topology:
            report["topology"] = topology_report(v, f)
            if require_closed and not report["topology"]["closed"]:
                raise MeshValidationError("Declared closed mesh failed edge topology: " + str(report["topology"]))
        return {"vertices": v, "faces": f, "normals": n, "uv": tex, "report": report}
    except (TypeError, OverflowError) as exc:
        raise MeshValidationError(f"Invalid mesh numeric arrays: {exc}") from exc


def effective_material_id(entity, part=None):
    """Primary geometry inherits its entity; only active parts override it."""
    geometry = entity.get('geometry') or {}
    uses_parts = bool(geometry.get('parts')) and geometry.get('render_parts') is not False
    return ((part or {}).get('material') if uses_parts else None) or entity.get('material')


def active_geometry_parts(entity):
    """Resolve the same active representation for render, export and collision."""
    geometry = entity.get("geometry") or {}
    if not isinstance(geometry, dict):
        raise MeshValidationError("Entity geometry must be an object")
    if "render_parts" in geometry and type(geometry["render_parts"]) is not bool:
        raise MeshValidationError("geometry.render_parts must be a boolean")
    parts = geometry.get("parts", [])
    if not isinstance(parts, list) or any(not isinstance(p, dict) for p in parts):
        raise MeshValidationError("geometry.parts must contain objects")
    if geometry.get("render_parts") is not False and parts:
        if any(not isinstance(p.get("path"), str) or not p["path"] for p in parts):
            raise MeshValidationError("Every active geometry part needs a nonempty path")
        return parts
    return [geometry]


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise MeshValidationError(f"{name} must be a positive finite number")
    return float(value)


def primitive_mesh_arrays(kind, params=None, *, segments=256, rings=128):
    """Metre/Z-up arrays matching native sphere/cylinder charts and defaults.

    Curved analytic surfaces are explicitly tessellated approximations. Sphere
    and cylinder use the same mesh route as the renderer's affine adapter.
    """
    params = params or {}
    if type(segments) is not int or segments < 8 or type(rings) is not int or rings < 2:
        raise MeshValidationError("Primitive tessellation requires integer segments>=8 and rings>=2")
    vertices, normals, uv, faces = [], [], [], []
    if kind == "sphere":
        radius = _positive(params.get("radius", .5), "sphere radius")
        for i in range(rings + 1):
            theta = math.pi * i / rings
            for j in range(segments + 1):
                phi = 2 * math.pi * (j % segments) / segments
                n = ([0., 0., 1.] if i == 0 else [0., 0., -1.] if i == rings else
                     [math.sin(theta)*math.cos(phi), math.sin(theta)*math.sin(phi), math.cos(theta)])
                normals.append(n); vertices.append([x*radius for x in n]); uv.append([j/segments, i/rings])
        for i in range(rings):
            for j in range(segments):
                a=i*(segments+1)+j; b=a+segments+1
                if i != rings-1:faces.append([a,b,b+1])
                if i != 0:faces.append([a,b+1,a+1])
    elif kind == "cylinder":
        radius = _positive(params.get("radius", .5), "cylinder radius")
        length = _positive(params.get("length", params.get("height", 1)), "cylinder length")
        capped = params.get("capped", True)
        if type(capped) is not bool:raise MeshValidationError("cylinder capped must be a boolean")
        for z in (-length/2, length/2):
            for j in range(segments+1):
                phi=2*math.pi*(j % segments)/segments;c,s=math.cos(phi),math.sin(phi)
                vertices.append([radius*c,radius*s,z]);normals.append([c,s,0]);uv.append([j/segments,z/length+.5])
        for j in range(segments):
            a,b=j,j+segments+1;faces.extend([[a,a+1,b+1],[a,b+1,b]])
        if capped:
            for sign in (-1,1):
                center=len(vertices);vertices.append([0,0,sign*length/2]);normals.append([0,0,sign]);uv.append([.5,.5])
                for j in range(segments+1):
                    phi=2*math.pi*(j % segments)/segments;c,s=math.cos(phi),math.sin(phi)
                    vertices.append([radius*c,radius*s,sign*length/2]);normals.append([0,0,sign]);uv.append([.5+.5*c,.5+.5*s])
                for j in range(segments):
                    a,b=center+1+j,center+2+j;faces.append([center,a,b] if sign>0 else [center,b,a])
    elif kind == "rectangle":
        size=params.get("size",[1,1])
        if not isinstance(size,(list,tuple)) or len(size)!=2:raise MeshValidationError("rectangle size requires two values")
        x,y=[_positive(a,"rectangle size")/2 for a in size]
        vertices=[[-x,-y,0],[x,-y,0],[x,y,0],[-x,y,0]];faces=[[0,1,2],[0,2,3]]
        normals=[[0,0,1]]*4;uv=[[0,0],[1,0],[1,1],[0,1]]
    elif kind == "disk":
        radius=_positive(params.get("radius",.5),"disk radius")
        # Separate wedges preserve the polar angle discontinuity at the centre.
        for j in range(segments):
            a=2*math.pi*j/segments;b=2*math.pi*((j+1)%segments)/segments;start=len(vertices)
            vertices.extend([[0,0,0],[radius*math.cos(a),radius*math.sin(a),0],[radius*math.cos(b),radius*math.sin(b),0]])
            normals.extend([[0,0,1]]*3);uv.extend([[0,(j+.5)/segments],[1,j/segments],[1,(j+1)/segments]])
            faces.append([start,start+1,start+2])
    elif kind == "box":
        size=params.get("size",[1,1,1])
        if not isinstance(size,(list,tuple)) or len(size)!=3:raise MeshValidationError("box size requires three values")
        half=np.array([_positive(x,"box size") for x in size])/2
        for axis in range(3):
            a,b=[k for k in range(3) if k!=axis]
            for sign in (-1,1):
                start=len(vertices)
                for av,bv in [(-1,-1),(1,-1),(1,1),(-1,1)]:
                    p=np.zeros(3);p[axis]=sign*half[axis];p[a]=av*half[a];p[b]=bv*half[b]
                    n=np.zeros(3);n[axis]=sign;vertices.append(p);normals.append(n)
                    x,y,z=p/(2*half)
                    # Native Mitsuba cube face charts, verified by ray hits on
                    # all six faces. Each face retains its own seam vertices.
                    charts={(0,-1):(y+.5,z+.5),(0,1):(y+.5,.5-z),
                            (1,-1):(z+.5,x+.5),(1,1):(.5-x,.5-z),
                            (2,-1):(.5-y,x+.5),(2,1):(y+.5,x+.5)}
                    uv.append(charts[(axis,sign)])
                for tri in [[start,start+1,start+2],[start,start+2,start+3]]:
                    p0,p1,p2=[vertices[k] for k in tri]
                    if np.dot(np.cross(p1-p0,p2-p0),normals[start])<0:tri.reverse()
                    faces.append(tri)
    else:raise MeshValidationError(f"No shared primitive mesh for {kind}")
    checked=validate_mesh_arrays(vertices,faces,normals,uv)
    return tuple(checked[k] for k in ("vertices","faces","normals","uv"))


def write_ply(path, vertices, faces, normals=None, uv=None, *, degeneracy="reject", require_closed=False):
    checked=validate_mesh_arrays(vertices,faces,normals,uv,degeneracy=degeneracy,require_closed=require_closed)
    v,f,n,tex=(checked[k] for k in ("vertices","faces","normals","uv"))
    if n is None:
        import trimesh
        n=trimesh.Trimesh(v,f,process=False).vertex_normals
        validate_mesh_arrays(v,f,n,tex,degeneracy=degeneracy)
    if tex is None:tex=np.zeros((len(v),2),dtype="<f4")
    data=np.concatenate([v,n,tex],axis=1).astype("<f4")
    triangles=np.empty(len(f),dtype=[("count","u1"),("indices","<i4",(3,))]);triangles["count"]=3;triangles["indices"]=f
    header=f"ply\nformat binary_little_endian 1.0\ncomment Imaginery authored metric source\nelement vertex {len(v)}\nproperty float x\nproperty float y\nproperty float z\nproperty float nx\nproperty float ny\nproperty float nz\nproperty float u\nproperty float v\nelement face {len(f)}\nproperty list uchar int vertex_indices\nend_header\n"
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,temporary=tempfile.mkstemp(prefix="."+path.name+"-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(header.encode());stream.write(data.tobytes());stream.write(triangles.tobytes());stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
    return {"path":str(path),"vertices":len(v),"triangles":len(f),"bounds":checked["report"]["bounds"],"validation":checked["report"]}

def rounded_box(size,radius=.012,segments=3):
    half=np.asarray(size,dtype=float)/2;radius=min(float(radius),float(half.min())*.95);inner=half-radius
    vertices=[];normals=[];uv=[];faces=[]
    def grid(axis):
        h=half[axis];r=radius
        return np.unique(np.concatenate([np.linspace(-h,-h+r,segments+1),np.linspace(h-r,h,segments+1)]))
    for axis in range(3):
        a,b=[k for k in range(3) if k!=axis];aa,bb=grid(a),grid(b)
        for sign in [-1,1]:
            start=len(vertices)
            for av in aa:
                for bv in bb:
                    p=np.zeros(3);p[axis]=sign*half[axis];p[a]=av;p[b]=bv
                    c=np.clip(p,-inner,inner);n=p-c;n/=np.linalg.norm(n);q=c+n*radius
                    vertices.append(q);normals.append(n);uv.append([av+half[a],bv+half[b]])
            for i in range(len(aa)-1):
                for j in range(len(bb)-1):
                    u=start+i*len(bb)+j;v=u+len(bb)
                    for tri in [[u,v,v+1],[u,v+1,u+1]]:
                        p0,p1,p2=[vertices[k] for k in tri]
                        if np.dot(np.cross(p1-p0,p2-p0),normals[tri[0]])<0:tri=[tri[0],tri[2],tri[1]]
                        faces.append(tri)
    return vertices,faces,normals,uv

def cloth_grid(width,depth,nx=80,ny=80,drape=.07,seed=0):
    vertices=[];uv=[];faces=[]
    for i in range(ny+1):
        y=depth*(i/ny-.5)
        for j in range(nx+1):
            x=width*(j/nx-.5)
            z=drape*(.52*np.sin(9*x+2*y)+.24*np.sin(19*y-x)+.13*np.sin(35*x+7*y))
            vertices.append([x,y,z]);uv.append([x+width/2,y+depth/2])
    for i in range(ny):
        for j in range(nx):
            k=i*(nx+1)+j;faces.extend([[k,k+1,k+nx+2],[k,k+nx+2,k+nx+1]])
    return vertices,faces,None,uv

def puddle_mesh(width,depth,seed=0,segments=72,top=.0015,bottom=-.005):
    """Closed, flat water pool with a non-circular shoreline and hard side normals."""
    import math
    outline=[]
    for i in range(segments):
        a=math.tau*i/segments;r=1+.16*math.sin(3*a+seed)+.1*math.sin(7*a+1.3*seed)
        outline.append([width*r*math.cos(a),depth*r*math.sin(a)])
    vertices=[[0,0,top],[0,0,bottom]];normals=[[0,0,1],[0,0,-1]];uv=[[0,0],[0,0]];faces=[]
    for x,y in outline:vertices.extend([[x,y,top],[x,y,bottom]]);normals.extend([[0,0,1],[0,0,-1]]);uv.extend([[x,y],[x,y]])
    for i in range(segments):
        a=2+2*i;b=2+2*((i+1)%segments);faces.extend([[0,a,b],[1,b+1,a+1]])
        p=outline[i];q=outline[(i+1)%segments];delta=np.asarray(q)-p;n=np.array([delta[1],-delta[0],0]);n/=np.linalg.norm(n);start=len(vertices)
        vertices.extend([[p[0],p[1],top],[p[0],p[1],bottom],[q[0],q[1],bottom],[q[0],q[1],top]])
        normals.extend([n.tolist()]*4);uv.extend([p,p,q,q]);faces.extend([[start,start+1,start+2],[start,start+2,start+3]])
    return vertices,faces,normals,uv

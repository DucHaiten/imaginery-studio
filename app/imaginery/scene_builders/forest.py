"""Editable forest-floor photograph study with real scans and thin foliage."""
from __future__ import annotations

import copy
import math
import numpy as np
from ..meshes import write_ply
from ..store import digest


def _source(b, asset):
    if not hasattr(b,"_forest_sources"):
        b._forest_sources={}
    if asset not in b._forest_sources:
        placed = b.import_asset(asset, instance=f"source-{asset}")
        ids = set(placed["ids"])
        b._forest_sources[asset]={"entities":[copy.deepcopy(e) for e in b.source["entities"] if e["id"] in ids],"metadata":copy.deepcopy(placed["metadata"])}
        b.source["entities"] = [e for e in b.source["entities"] if e["id"] not in ids]
    return b._forest_sources[asset]


def _place(b, asset, name, at, scale=1, angle=0, variant=None):
    record = _source(b, asset)
    originals = record["entities"] if variant is None else [record["entities"][variant % len(record["entities"])]]
    bounds = record["metadata"]["bounds"] if variant is None else originals[0]["geometry"]["bounds"]
    anchor = np.asarray([(bounds["min"][0]+bounds["max"][0])/2, (bounds["min"][1]+bounds["max"][1])/2, bounds["min"][2]])
    theta = math.radians(angle)
    rotation = np.asarray([[math.cos(theta), -math.sin(theta), 0], [math.sin(theta), math.cos(theta), 0], [0, 0, 1]])
    position = np.asarray(at) - rotation @ (anchor * scale)
    ids = []
    for index, original in enumerate(originals):
        entity = copy.deepcopy(original)
        entity.update(id=f"{name}/{index}", name=name.replace("_", " "), position=position.tolist(), rotation=[0, 0, angle], scale=[scale]*3)
        b.source["entities"].append(entity)
        ids.append(entity["id"])
    return ids


def _ground(x, y):
    back=np.clip((np.asarray(y)-5)/12,0,1)
    left=np.clip((-np.asarray(x)-3)/9,0,1)
    ridge=2.1*back*back*(3-2*back)+2.0*left*left*(3-2*left)
    return ridge + 0.035*np.sin(0.85*x+0.4*y) + 0.05*np.cos(0.7*y) + 0.11*np.exp(-((x+0.5)**2+(y-1.4)**2)/3)


def _leaf_mesh(path):
    vertices, uv, faces = [], [], []
    for i in range(9):
        t = i/8
        width = 0.032 * math.sin(math.pi*t)**0.8
        for side in (-1, 0, 1):
            x = side*width
            y = 0.13*(t-0.5)
            z = 0.018*math.sin(math.pi*t) + abs(side)*0.007*math.sin(5*t) + side*0.006*t
            vertices.append([x, y, z])
            uv.append([(side+1)/2, t])
    for i in range(8):
        for j in range(2):
            a = i*3+j
            faces.extend([[a, a+1, a+4], [a, a+4, a+3]])
    write_ply(path, vertices, faces, None, uv)


def _trunk_mesh(path, height, radius, seed):
    vertices, normals, uv, faces = [], [], [], []
    rings, sides = 40, 32
    phase = seed*0.173
    for i in range(rings+1):
        t=i/rings;z=height*t
        centre=np.asarray([.09*math.sin(1.9*t+phase)*t,.07*math.sin(2.7*t+phase*.7)*t,z])
        nominal=radius*(1-.62*t)*(1+.42*math.exp(-15*t))
        for j in range(sides+1):
            angle=2*math.pi*j/sides
            r=nominal*(1+.055*math.sin(7*angle+4*t+phase)+.025*math.sin(13*angle-3*t))
            vertices.append(centre+np.asarray([r*math.cos(angle),r*math.sin(angle),0]))
            normal=np.asarray([math.cos(angle),math.sin(angle),radius*.62/height]);normal/=np.linalg.norm(normal);normals.append(normal)
            uv.append([angle*radius,z])
    for i in range(rings):
        for j in range(sides):
            a=i*(sides+1)+j;b=a+sides+1
            faces.extend([[a,a+1,b+1],[a,b+1,b]])
    write_ply(path,vertices,faces,normals,uv)


def build(b):
    rng = np.random.default_rng(70441)
    soil = b.pbr("forest_ground_04", "forest_soil", fields={"wetness": {"amount": 0.35, "scale_m": 0.42, "darkening": 0.3, "roughness": 0.65}}, field_domain={"size_m": [3.15, 3.15]}, texture_factors={"base_color":[.9,.82,.68]})
    bark = b.pbr("bark_brown_02", "forest_bark", size_m=[1, 2])
    stone = b.pbr("dark_rock_02", "forest_stone", size_m=[1.3, 1.3])
    from ..fields import normalize_metric_normal_texture
    from ..scene_builder import LIBRARY
    import mitsuba as mi
    for material_id in [soil,bark,stone]:
        material=b.source["materials"][material_id]
        material["textures"]["normal"]=normalize_metric_normal_texture(material["textures"]["normal"],b.project_dir)
    height_path=LIBRARY/b.catalog["forest_ground_04"]["maps"]["height"]
    height_pixels=np.asarray(mi.Bitmap(str(height_path)))
    if height_pixels.ndim==3:height_pixels=height_pixels[...,0]
    texture_size=3.1500000953674316
    def ground(x,y):
        # The image and the native mesh use the same positive metre UV chart.
        xx=np.mod(np.asarray(x)/texture_size,1)*height_pixels.shape[1]-.5
        yy=np.mod((np.asarray(y)-8)/texture_size,1)*height_pixels.shape[0]-.5
        ix,iy=np.floor(xx).astype(int),np.floor(yy).astype(int);fx,fy=xx-ix,yy-iy
        a=height_pixels[iy%height_pixels.shape[0],ix%height_pixels.shape[1]]
        c=height_pixels[(iy+1)%height_pixels.shape[0],ix%height_pixels.shape[1]]
        d=height_pixels[(iy+1)%height_pixels.shape[0],(ix+1)%height_pixels.shape[1]]
        e=height_pixels[iy%height_pixels.shape[0],(ix+1)%height_pixels.shape[1]]
        relief=((a*(1-fx)+e*fx)*(1-fy)+(c*(1-fx)+d*fx)*fy-.38)*.14
        return _ground(x,y)+relief
    ground_size = [32, 40]
    xx,yy=np.meshgrid(np.linspace(-16,16,513),np.linspace(-12,28,513))
    heights=ground(xx,yy).tolist()
    b.add("forest_ground", "terrain", soil,position=[0,8,0],params={"size": ground_size, "resolution": [512, 512], "heights": heights, "height_map_authoring":{"source":b.rel(height_path),"scale_m":.14,"mid_level":.38,"texture_size_m":texture_size},"terrain_landform":{"type":"smooth_background_ridge","back_height_m":2.1,"back_range_y_m":[5,17],"left_height_m":2,"left_range_x_m":[-12,-3]},"microdetail": {"amplitude": 0.004, "wavelength": 0.25, "octaves": 3}}, tags=["actual_height_geometry", "metric_surface"])
    _source(b, "fern_02")
    _source(b, "root_cluster_01")
    _source(b, "island_tree_01")
    for mid, material in b.source["materials"].items():
        if "fern_02/" in mid or "leaves" in material.get("name", "").lower():
            material["type"] = "leaf"
            material.setdefault("native", {})["diff_trans"] = 0.55
    _place(b, "root_cluster_01", "hero_roots", [-0.65, 1.25, float(ground(-0.65, 1.25))-0.21], scale=0.8, angle=24)
    _place(b, "root_cluster_01", "fallen_roots", [2.8, 3.4, float(ground(2.8, 3.4))-0.14], scale=0.6, angle=112)
    tree_bounds = _source(b,"island_tree_01")["metadata"]["bounds"]
    tree_height = tree_bounds["max"][2] - tree_bounds["min"][2]
    _place(b, "island_tree_01", "canopy_tree", [-1.9, 3.4, float(ground(-1.9, 3.4))-0.08], scale=7.5/max(tree_height, 0.1), angle=38)
    _place(b, "island_tree_01", "canopy_tree_right", [3.6, 6.0, float(ground(3.6, 6.0))-0.08], scale=7.2/max(tree_height, 0.1), angle=142)
    _place(b, "island_tree_01", "rear_canopy_left", [-6.8,10.0,float(ground(-6.8,10.0))-.08],scale=8.5/max(tree_height,.1),angle=86)
    _place(b, "island_tree_01", "rear_canopy_right", [4.8,13.5,float(ground(4.8,13.5))-.08],scale=9.2/max(tree_height,.1),angle=224)
    _place(b, "root_cluster_01", "slope_roots", [-5.0,7.0,float(ground(-5.0,7.0))-.22],scale=.7,angle=158)
    # The fern source contains four independent scanned variants. Each placement
    # chooses one real mesh rather than displaying the atlas as a screen image.
    locations = [(-1.65,-1.8,1.35), (1.8,-1.3,1.4), (-2.0,-0.1,1.1), (1.0,1.0,1.2), (2.0,2.5,1.4), (-2.4,2.2,1.35)]
    for _ in range(34):
        x, y = rng.uniform(-5.5, 5.5), rng.uniform(-0.7, 8)
        if abs(x-0.3) < 0.7 and y < 3:
            continue
        locations.append((x, y, rng.uniform(0.6, 1.3)))
    near_count=len(locations);far_rng=np.random.default_rng(19807)
    for _ in range(72):
        x,y=float(far_rng.uniform(-13,13)),float(far_rng.uniform(6,24))
        locations.append((x,y,float(far_rng.uniform(.8,1.5))))
    for i, (x, y, scale) in enumerate(locations):
        _place(b, "fern_02", f"fern_{i:02d}", [x, y, float(ground(x,y))-0.012], scale=float(scale), angle=float((rng if i<near_count else far_rng).uniform(0,360)), variant=i%4)
    for i in range(17):
        x = float(rng.uniform(-8, 8))
        y = float(rng.uniform(5, 10))
        h = float(rng.uniform(4.5, 8))
        radius = float(rng.uniform(0.075, 0.19))
        trunk=b.project_dir/"geometry"/("tapered-trunk-"+digest({"height":h,"radius":radius,"seed":i+71,"generator":1})[:16]+".ply")
        if not trunk.exists():_trunk_mesh(trunk,h,radius,i+71)
        rotation=[float(rng.uniform(-5,5)),float(rng.uniform(-5,5)),float(rng.uniform(0,360))]
        b.add(f"distant_trunk_{i:02d}","mesh",bark,position=[x,y,float(ground(x,y))-.03],rotation=rotation,geometry={"path":b.rel(trunk),"authoring":{"type":"curved_tapered_trunk","height_m":h,"radius_m":radius,"rings":40,"sides":32,"seed":i+71}})
        for side in (-1,1):
            branch=b.project_dir/"geometry"/("branch-"+digest({"height":h*.36,"radius":radius*.32,"seed":i+31,"generator":1})[:16]+".ply")
            if not branch.exists():_trunk_mesh(branch,h*.36,radius*.32,i+31)
            b.add(f"tree_branch_{i:02d}_{side}","mesh",bark,position=[x,y,float(ground(x,y))+h*.52],rotation=[side*32,side*18,rotation[2]+side*40],geometry={"path":b.rel(branch)})
    for i in range(9):
        x, y = rng.uniform(-3,3), rng.uniform(-2,5)
        b.add(f"forest_stone_{i}", "rock", stone, position=[float(x),float(y),float(ground(x,y))], rotation=[0,0,float(rng.uniform(0,360))], params={"radii":[float(rng.uniform(.05,.15)),float(rng.uniform(.05,.11)),float(rng.uniform(.035,.08))],"irregularity":.18,"resolution":.012})
    leaves = []
    for i, color in enumerate([[.16,.075,.025],[.27,.13,.045],[.31,.22,.075],[.12,.095,.027]]):
        leaves.append(b.material(f"dry_leaf_{i}",type="leaf",base_color=color,roughness=.72,ior=1.45,native={"diff_trans":.18,"two_sided":True}))
    leaf_path = b.project_dir/"geometry"/"forest_leaf.ply"
    _leaf_mesh(leaf_path)
    for i in range(95):
        x,y = float(rng.uniform(-3.5,3.5)),float(rng.uniform(-3,4.5))
        b.add(f"fallen_leaf_{i:03d}","mesh",leaves[i%len(leaves)],position=[x,y,float(ground(x,y))+.006],rotation=[float(rng.uniform(-10,10)),float(rng.uniform(-8,8)),float(rng.uniform(0,360))],scale=[float(rng.uniform(.65,1.4))]*3,geometry={"path":b.rel(leaf_path)})
    for i,(x,y,angle) in enumerate([(-.2,-1.1,60),(1.5,.1,115),(-1.4,2.8,38)]):
        b.cylinder(f"fallen_twig_{i}",.012,.7,bark,position=[x,y,float(ground(x,y))+.025],rotation=[87,0,angle])
    b.hdri("forest_slope",strength=.65,rotation=138)
    b.light("canopy_sun",[0,0,10],intensity=1.6,color=[1,.88,.67],kind="directional",rotation=[154,-24,-38])
    b.camera([1.6,-3.5,.85],[-.55,1.35,.58],fov=48,focus_distance=5,aperture_radius=.002,exposure=.1,profile="neutral")
    b.source["timeline"].update(duration=15,fps=24,time=0,evaluate=False)
    b.track("camera","position",[(0,[1.6,-3.5,.85]),(15,[1.15,-3.1,.75])])
    b.track("camera","target",[(0,[-.55,1.35,.58]),(15,[-.65,1.25,.55])])
    views=[("main",[1.6,-3.5,.85],[-.55,1.35,.58],48), ("ground_level",[1.1,-3.3,.4],[-.8,1.1,.45],48), ("roots_left",[-3,-2.8,1.3],[-.5,1.3,.5],48), ("backlight",[2.6,4,1.3],[-.6,1.1,.6],48), ("canopy",[3,-5,2.0],[-2.5,4,3.3],58), ("wide",[4,-7,2.1],[0,1.5,.7],57), ("crop_roots",[.6,-.9,.85],[-.6,1.3,.5],36), ("crop_fern",[.9,-2.4,.65],[1.8,-1.3,.25],38)]
    b.source["annotations"].append({"id":"forest_views","kind":"camera_presets","views":[{"id":name,"camera":{"position":p,"target":t,"up":[0,0,1],"fov":f}} for name,p,t,f in views]})
    b.source["annotations"].append({"id":"forest_source_details","kind":"scene_specification","text":"Full scanned root, tree and fern surfaces with original UVs. Leaf cards use the source alpha mask and a native thin-sheet transmission BSDF. Seeded wetness changes linked soil channels; a 512 by 512 Ink mesh carries sampled source height-map relief and seeded microdetail over a 32 by 40 metre ground with authored background ridges. Four full scanned tree canopies and real ferns occupy the rising terrain. Sun shadows are traced through the real canopy."})

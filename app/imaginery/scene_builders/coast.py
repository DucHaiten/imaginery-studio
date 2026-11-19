"""Editable tidal-rock study with closed refracting water and full scans."""
from __future__ import annotations

import copy
import math
import numpy as np
from ..meshes import write_ply


def _water(path):
    # Closed water volume. Normal derivatives belong to this same wave geometry.
    width, depth = 4000.0, 3000.0
    xs=np.unique(np.r_[[-2000,-1000,-400,-150,-60,-30],np.linspace(-18,18,361),[30,60,150,400,1000,2000]])
    ys=np.r_[np.linspace(0,32,257),[45,65,100,160,260,420,700,1100,1800,3000]]
    nx,ny=len(xs)-1,len(ys)-1
    vertices, normals, uv, faces = [], [], [], []
    def fade(x,y):
        tx=max(0,min(1,(abs(x)-16)/14));ty=max(0,min(1,(y-24)/24))
        fx=1-tx*tx*(3-2*tx);fy=1-ty*ty*(3-2*ty)
        dfx=(-6*tx*(1-tx)/14*(1 if x>=0 else -1) if 16<abs(x)<30 else 0)
        dfy=(-6*ty*(1-ty)/24 if 24<y<48 else 0)
        return fx*fy,dfx*fy,fx*dfy
    def ripple(x,y):
        return .018*math.sin(2.7*x+.8*y) + .011*math.sin(-1.4*x+4.2*y) + .006*math.sin(7*x+1.8*y)
    def height(x,y):
        return .105 + fade(x,y)[0]*ripple(x,y)
    for j in range(ny+1):
        y=float(ys[j])
        for i in range(nx+1):
            x=float(xs[i])
            f,dfx,dfy=fade(x,y)
            dx=f*(.018*2.7*math.cos(2.7*x+.8*y)-.011*1.4*math.cos(-1.4*x+4.2*y)+.006*7*math.cos(7*x+1.8*y))+dfx*ripple(x,y)
            dy=f*(.018*.8*math.cos(2.7*x+.8*y)+.011*4.2*math.cos(-1.4*x+4.2*y)+.006*1.8*math.cos(7*x+1.8*y))+dfy*ripple(x,y)
            n=np.asarray([-dx,-dy,1]);n/=np.linalg.norm(n)
            vertices.append([x,y,height(x,y)]);normals.append(n);uv.append([x,y])
    for j in range(ny):
        for i in range(nx):
            a=j*(nx+1)+i;faces.extend([[a,a+1,a+nx+2],[a,a+nx+2,a+nx+1]])
    perimeter=list(range(nx+1))+[j*(nx+1)+nx for j in range(1,ny+1)]+[ny*(nx+1)+i for i in range(nx-1,-1,-1)]+[j*(nx+1) for j in range(ny-1,0,-1)]
    for k,index in enumerate(perimeter):
        following=perimeter[(k+1)%len(perimeter)];a=np.asarray(vertices[index]);b=np.asarray(vertices[following]);base=len(vertices)
        points=[a,[a[0],a[1],-20],[b[0],b[1],-20],b];n=np.cross(np.asarray(points[1])-a,np.asarray(points[2])-a);n=n/np.linalg.norm(n)
        vertices.extend(points);normals.extend([n]*4);uv.extend([[0,0],[0,20],[np.linalg.norm(b-a),20],[np.linalg.norm(b-a),0]]);faces.extend([[base,base+1,base+2],[base,base+2,base+3]])
    # Match every bottom perimeter segment, so the volume has no T-junctions.
    base=len(vertices);vertices.append([0,depth/2,-20]);normals.append([0,0,-1]);uv.append([0,depth/2])
    for index in perimeter:
        x,y,_=vertices[index];vertices.append([x,y,-20]);normals.append([0,0,-1]);uv.append([x,y])
    for k in range(len(perimeter)):
        faces.append([base,base+1+(k+1)%len(perimeter),base+1+k])
    write_ply(path,vertices,faces,normals,uv)


def _height(x,y):
    return .23-.065*y+.035*np.sin(.6*x+1.1*y)+.012*np.sin(3.4*x-.8*y)


def build(b):
    sand=b.pbr("damp_beach_sand","tidal_sand",fields={"wetness":{"amount":.45,"scale_m":1.3,"darkening":.12,"roughness":.37}},field_domain={"size_m":[2,2]},native={"bump_scale":.002})
    rock=b.pbr("dark_rock_02","tidal_pebble",size_m=[.8,.8],roughness=.55)
    from ..fields import normalize_metric_normal_texture
    for material_id in [sand,rock]:
        material=b.source["materials"][material_id]
        material["textures"]["normal"]=normalize_metric_normal_texture(material["textures"]["normal"],b.project_dir)
    heights=[[float(_height(x,y)) for x in np.linspace(-14,14,80)] for y in np.linspace(-10,24,96)]
    b.add("tidal_sand_geometry","terrain",sand,position=[0,7,0],params={"size":[28,34],"resolution":[224,272],"heights":heights,"microdetail":{"amplitude":.0035,"wavelength":.28,"octaves":3}},tags=["actual_height_geometry"])
    placed=b.import_asset("coast_rocks_02",instance="tidal_rock_formation")
    bounds=placed["metadata"]["bounds"];minimum=np.asarray(bounds["min"]);maximum=np.asarray(bounds["max"])
    scale=12.8/max(maximum[0]-minimum[0],maximum[1]-minimum[1])
    anchor=np.asarray([(minimum[0]+maximum[0])/2,(minimum[1]+maximum[1])/2,minimum[2]])
    angle=-24;theta=math.radians(angle);rotation=np.asarray([[math.cos(theta),-math.sin(theta),0],[math.sin(theta),math.cos(theta),0],[0,0,1]])
    position=np.asarray([-.7,3.1,-.035])-rotation@(anchor*scale)
    for entity in b.source["entities"]:
        if entity["id"] in placed["ids"]:entity.update(position=position.tolist(),rotation=[0,0,angle],scale=[scale]*3)
    for mid in placed["materials"]:
        material=b.source["materials"][mid];material["fields"]={"wetness":{"amount":.38,"scale_m":.42,"darkening":.18,"roughness":.28}};material["field_domain"]={"size_m":[2,2]}
    rng=np.random.default_rng(8192)
    for i in range(24):
        x,y=float(rng.uniform(-4.5,4.5)),float(rng.uniform(-2,6))
        b.add(f"tidal_stone_{i:02d}","rock",rock,position=[x,y,float(_height(x,y))-.012],rotation=[0,0,float(rng.uniform(0,360))],params={"radii":[float(rng.uniform(.06,.22)),float(rng.uniform(.05,.16)),float(rng.uniform(.025,.075))],"irregularity":.2,"resolution":.012})
    water=b.material("sea_water",name="Clear tidal seawater",type="water",base_color=[1,1,1],roughness=.035,ior=1.333,transmission=1,medium={"sigma_a":[.18,.055,.025],"sigma_s":[.006,.009,.011],"g":.2})
    water_path=b.project_dir/"geometry"/"tidal-water-volume-v5.ply";_water(water_path)
    b.add("refracting_tidal_water","mesh",water,geometry={"path":b.rel(water_path),"closed":True,"authoring":{"type":"analytic_wave_volume","width_m":4000,"depth_m":3000,"bottom_z_m":-20,"grid":[372,266],"near_grid_spacing_m":[.1,.125],"ripple_fade_y_m":[24,48],"ripple_fade_abs_x_m":[16,30],"ripple_amplitudes_m":[.018,.011,.006]}},tags=["closed_water_volume","actual_refraction","metric_wave_geometry"])
    b.plane("distant_seafloor",[4000,3000],sand,position=[0,1500,-20.05],tags=["no_collision"])
    b.hdri("blue_lagoon",strength=.7,rotation=18)
    b.light("coastal_sun",[0,0,20],intensity=2.2,color=[1,.93,.8],kind="directional",rotation=[146,12,-34])
    b.camera([2.8,-2.5,.85],[-.3,2.7,.15],fov=48,focus_distance=6,far_clip=10000,aperture_radius=.002,exposure=-.35,profile="neutral")
    b.source["render"].update(max_depth=16)
    b.source["timeline"].update(duration=15,fps=24,time=0,evaluate=False)
    b.track("camera","position",[(0,[2.8,-2.5,.85]),(15,[2.1,-2.0,.8])]);b.track("camera","target",[(0,[-.3,2.7,.15]),(15,[-.3,3.0,.15])])
    views=[("main",[2.8,-2.5,.85],[-.3,2.7,.15],48),("shore_level",[3.5,-3.4,.85],[-.8,3.1,.35],48),("rock_left",[-5,-3,2.2],[-.7,3.1,.7],50),("water_side",[4.6,5.2,1.4],[-.7,3.1,.5],50),("overlook",[4,-4,5.5],[-.7,3.1,.2],55),("wide",[7,-9,3.4],[0,4,.8],58),("crop_rock",[1.6,-.8,1.5],[-.7,3,.45],32),("crop_refraction",[1,-.9,.7],[.4,2,.03],36)]
    b.source["annotations"].append({"id":"coast_views","kind":"camera_presets","views":[{"id":name,"camera":{"position":p,"target":t,"up":[0,0,1],"fov":f}} for name,p,t,f in views]})
    b.source["annotations"].append({"id":"coast_source_details","kind":"scene_specification","text":"Full coastal rock scan with authored UVs and PBR maps. Sand uses actual Ink height geometry. Water is a closed volume extending 3 km seaward with a densely sampled near-shore rippled surface with native dielectric refraction and homogeneous absorption/scattering. Analytic waves are authored geometry, not a fluid simulation. Material wetness is a seeded authoring field, not a hydrodynamic solver."})

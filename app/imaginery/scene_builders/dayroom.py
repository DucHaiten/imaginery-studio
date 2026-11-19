"""Daylit study with physical joinery, scanned furniture and woven fabric."""
from __future__ import annotations

import math
import random
import numpy as np

from .hallway import chip, ground_asset, lathe, mesh, sign, torus


def hanging_curtain(b, name, center_y, width, material):
    """Measured, vertically pleated cloth attached to the rod at its top edge."""
    vertices, faces, uv = [], [], []
    nu, nv, height = 96, 128, 2.56
    for j in range(nv + 1):
        t = j / nv
        for i in range(nu + 1):
            u = i / nu
            phase = u * math.tau * 5.4 + .14 * math.sin(t * 4)
            fold = (.024 + .025*t) * math.cos(phase) + .006*math.cos(2*phase + .4)
            x = -2.56 + fold + .026*t*t
            y = center_y + width*(u-.5)*(1 + .09*t) + .013*t*math.sin(t*5+u*2)
            z = 2.94 - height*t + .013*t*t*math.cos(phase)
            vertices.append([x,y,z]);uv.append([u*width*1.33,t*height])
    for j in range(nv):
        for i in range(nu):
            k=j*(nu+1)+i;faces.extend([[k,k+nu+1,k+nu+2],[k,k+nu+2,k+1]])
    return mesh(b,name,vertices,faces,material,uv=uv)


def arm_throw(b, chair, material):
    """A folded textile crosses the wooden arm and hangs below it on both sides."""
    from scipy.interpolate import CubicSpline
    points=np.array([[.63,.22],[.58,.43],[.48,.63],[.39,.731],[.32,.70],[.26,.57],[.20,.48]])
    distance=np.concatenate([[0],np.cumsum(np.linalg.norm(np.diff(points,axis=0),axis=1))])
    curve=CubicSpline(distance,points,bc_type='natural')
    vertices,faces,uv=[],[],[];nu,nv=72,112;width=.36
    for j in range(nv+1):
        t=j/nv;point=curve(t*distance[-1]);tangent=curve(t*distance[-1],1)
        normal=np.array([-tangent[1],tangent[0]]);normal/=np.linalg.norm(normal)
        for i in range(nu+1):
            u=i/nu
            wrinkle=.008*math.sin(u*math.tau*3.5+t*2)+.003*math.sin(u*math.tau*8-t*4)
            x,z=point+normal*wrinkle
            y=(u-.5)*width + .009*math.sin(t*5)*math.cos(u*2)
            # Native ray probes of the scanned wooden arm place its crown at
            # z=.7154 (y=-.12) and z=.6924 (y=.09). Follow that slope and its
            # diagonal X position; leave approximately 1.4 cm for folded cloth.
            x-=.03+.15*(y-.09)
            z-=.025+.11*(y-.09)
            vertices.append([x,y,z]);uv.append([u*width,t*distance[-1]])
    for j in range(nv):
        for i in range(nu):
            k=j*(nu+1)+i;faces.extend([[k,k+1,k+nu+2],[k,k+nu+2,k+nu+1]])
    source=next(e for e in b.source['entities'] if e['id']==chair['ids'][0])
    return mesh(b,'chair_arm_throw',vertices,faces,material,position=source['position'],rotation=source['rotation'],uv=uv)


def build(b):
    rng = random.Random(77102)
    floor = b.pbr("wood_floor_worn", "study_oak_floor", size_m=[2, 2])
    deskwood = b.pbr("wood_floor_worn", "desk_oak", size_m=[2.1, 2.1], roughness=.42, clearcoat=.12)
    wall = b.pbr("blue_plaster_weathered", "study_blue_plaster", size_m=[2.8, 2.8])
    masonry = b.pbr("chipped_concrete", "window_stone", size_m=[2, 2])
    fabric = b.pbr("denim_fabric", "woven_blue_throw", size_m=[.1, .1], roughness=.8, sheen=.35,
                   native={"bump_scale": .00013, "sheen_tint": .35, "two_sided": True})
    rug = b.pbr("denim_fabric", "woven_floor_rug", size_m=[.14, .14], roughness=.88, sheen=.2,
                native={"bump_scale": .0002})
    cream = b.material("old_ivory_paint", base_color=[.61, .59, .51], roughness=.5, clearcoat=.08)
    ceiling = b.material("warm_white_plaster", base_color=[.7, .68, .62], roughness=.85)
    steel = b.material("blackened_steel", base_color=[.024, .027, .026], roughness=.3, metallic=.75)
    brass = b.material("satin_brass", base_color=[.47, .35, .15], roughness=.24, metallic=.9, anisotropic=.3)
    ceramic = b.material("ivory_ceramic", base_color=[.68, .66, .59], roughness=.19, clearcoat=.3)
    terracotta = b.material("terracotta", base_color=[.25, .092, .045], roughness=.79)
    soil = b.material("potting_soil", base_color=[.029, .019, .009], roughness=.95)
    paper = b.material("book_paper", base_color=[.65, .61, .50], roughness=.87)
    coffee = b.material("coffee_surface", type="water", base_color=[.65, .47, .30], roughness=.025, ior=1.333,
                        medium={"sigma_a": [35, 80, 150], "sigma_s": [0, 0, 0]})
    lampglass = b.material("lamp_opal", type="emissive", base_color=[1, .66, .32], native={"emission_strength": .8})
    book_colors = [[.12,.035,.025],[.06,.10,.10],[.16,.115,.055],[.035,.055,.11],[.22,.20,.14],[.11,.13,.07]]
    books = [b.material("cloth_book_"+str(i), base_color=c, roughness=.7, sheen=.18) for i,c in enumerate(book_colors)]

    b.box("floor_slab", [5.75, 6.95, .2], floor, position=[0, 0, -.1], bevel=.006)
    # Actual openings admit the native sky and produce occlusion from their reveals.
    b.wall("study_left_wall", 6.8, 3.25, .28, wall, position=[-2.94, 0, 0], rotation=[0, 0, 90],
           openings=[{"id":"main_casement", "kind":"window", "x":.70, "z":.62, "width":2.7, "height":2.12}])
    b.wall("study_back_wall", 5.88, 3.25, .28, wall, position=[0, 3.54, 0],
           openings=[{"id":"rear_casement", "kind":"window", "x":.5, "z":.72, "width":2.1, "height":1.94}])
    b.wall("study_right_wall", 6.8, 3.25, .28, wall, position=[2.94, 0, 0], rotation=[0, 0, -90])
    b.wall("study_entry_wall", 5.88, 3.25, .28, wall, position=[0, -3.54, 0],
           openings=[{"id":"entry", "kind":"door", "x":-.9, "width":1.0, "height":2.2}])
    b.box("plaster_ceiling", [5.88, 7.1, .16], ceiling, position=[0, 0, 3.33], bevel=.01)
    for x in [-2.775, 2.775]:
        b.box("wall_skirting", [.04, 6.78, .16], cream, position=[x, 0, .08], bevel=.005)
        b.box("picture_rail", [.035, 6.78, .045], cream, position=[x, 0, 2.90], bevel=.004)
    for y in [-3.375, 3.375]:
        b.box("end_skirting", [5.55, .04, .16], cream, position=[0, y, .08], bevel=.005)
        b.box("end_picture_rail", [5.55, .035, .045], cream, position=[0, y, 2.90], bevel=.004)
    # Painted jamb profiles, stone sills and opened casements remain inspectable 3D.
    for y in [-.69, 2.09]:
        b.box("left_window_jamb", [.33, .10, 2.24], cream, position=[-2.78, y, 1.68], bevel=.007)
    for z in [.62, 2.77]:
        b.box("left_window_transom", [.33, 2.88, .1], cream, position=[-2.78, .70, z], bevel=.007)
    b.box("left_window_sill", [.49, 2.97, .065], masonry, position=[-2.67, .70, .58], bevel=.016)
    b.box("left_window_center", [.14, .07, 2.08], cream, position=[-2.82, .7, 1.68], bevel=.005)
    for yy in [-.62, 2.02]:
        # Slim frames are folded inward; the open aperture gives genuine direct light.
        for z in [.74, 2.65]:
            b.box("open_casement_horizontal", [.055, 1.20, .055], cream, position=[-2.37, yy+(.31 if yy<0 else -.31), z], rotation=[0,0,35 if yy<0 else -35], bevel=.005)
        b.box("open_casement_edge", [.06,.06,1.96], cream, position=[-2.08, yy+(.49 if yy<0 else -.49), 1.69], bevel=.005)
    for x in [-.6, .5, 1.6]:
        b.box("back_window_mullion", [.075,.31,2.02], cream, position=[x,3.39,1.70], bevel=.006)
    for z in [.71,1.70,2.7]:
        b.box("back_window_transom", [2.30,.31,.075], cream, position=[.5,3.39,z], bevel=.006)
    b.box("back_window_sill", [2.41,.48,.075], masonry, position=[.5,3.26,.67], bevel=.015)
    # Real woven drapes and a rod with separate rings.
    b.cylinder("curtain_rod", .018, 3.23, brass, position=[-2.56,.7,2.97], rotation=[90,0,0])
    for yy in [-.77, 2.17]:
        b.sphere("curtain_finial", .036, brass, position=[-2.56,yy,2.97])
    hanging_curtain(b,"left_drape",-.61,.68,fabric)
    hanging_curtain(b,"right_drape",2.04,.62,fabric)
    for yy in [-.88,-.73,-.58,-.43,-.28,1.78,1.93,2.08,2.23]:
        torus(b,"curtain_ring_"+str(yy),.025,.003,brass,[-2.56,yy,2.95],[90,0,0])

    # Desk joinery, chamfered rails, drawer fronts and hardware, all at actual scale.
    b.box("desk_top", [1.85,.82,.058], deskwood, position=[-.45,1.25,.79], bevel=.013)
    for x in [-1.30,.40]:
        for y in [.90,1.60]:
            b.box("desk_leg", [.055,.055,.75], steel, position=[x,y,.375], bevel=.006)
        b.box("desk_side_rail", [.032,.73,.055], steel, position=[x,1.25,.70], bevel=.005)
    b.box("desk_rear_rail", [1.75,.032,.06], steel, position=[-.45,1.60,.69], bevel=.004)
    b.box("desk_pedestal", [.47,.70,.68], deskwood, position=[.16,1.25,.36], bevel=.01)
    for i,z in enumerate([.18,.39,.60]):
        b.box("drawer_shadow", [.43,.012,.185], steel, position=[.16,.891,z], bevel=.002)
        b.box("drawer_front", [.413,.035,.172], deskwood, position=[.16,.868,z], bevel=.004)
        for x in [.10,.22]:
            b.cylinder("drawer_handle_post",.009,.035,brass,position=[x,.835,z],rotation=[90,0,0])
        b.cylinder("drawer_pull",.008,.15,brass,position=[.16,.812,z],rotation=[0,90,0])

    chair = ground_asset(b,"modern_arm_chair_01",[1.03,-.15,.008],yaw=20,instance="reading_chair")
    arm_throw(b,chair,fabric)
    # A low irregular rug breaks floor continuity with real woven geometry.
    b.cloth("woven_rug", [2.35,2.7], rug, position=[.35,-.30,.014], rotation=[0,0,-4], drape=.006)
    for i in range(45):
        x=-.82+i*.053
        b.cylinder("rug_fringe",.0015,.065,fabric,position=[x,-1.69,.013],rotation=[90,0,-4])

    # Notebook, individual book covers, loose sheets, pen and a hollow glazed cup.
    b.box("notebook_binding", [.34,.245,.014], books[1], position=[-.82,1.12,.828], rotation=[0,0,-12], bevel=.004)
    b.box("notebook_pages", [.327,.232,.01], paper, position=[-.82,1.12,.839], rotation=[0,0,-12], bevel=.002)
    sign(b,"notebook_print","FIELD NOTES\n17 OCTOBER",[.30,.21],[204,194,164],[-.82,1.12,.845],[0,0,-12],ink=[83,86,76],border=False)
    for i in range(3):
        b.box("desk_book_cover", [.24,.31,.025], books[i+2], position=[-.98,1.49,.83+i*.029], rotation=[0,0,3+i*3], bevel=.003)
        b.box("desk_book_pages", [.227,.298,.019], paper, position=[-.98,1.487,.831+i*.029], rotation=[0,0,3+i*3], bevel=.001)
    b.cylinder("pen",.004,.145,steel,position=[-.51,1.04,.828],rotation=[90,0,40])
    b.cylinder("pen_tip",.002,.017,brass,position=[-.46,.98,.828],rotation=[90,0,40])
    lathe(b,"ceramic_mug",[(0,0),(.034,0),(.042,.006),(.045,.09),(.044,.102),(.039,.102),(.036,.014),(0,.014),(0,0)],ceramic,[-.35,1.30,.821])
    torus(b,"mug_handle",.033,.0065,ceramic,[-.297,1.30,.879],[90,0,0])
    b.cylinder("coffee",.036,.004,coffee,position=[-.35,1.30,.909])
    # Brass table lamp with spun reflector, stem, cable and a light-emitting opal bulb.
    lathe(b,"desk_lamp_base",[(0,0),(.10,0),(.105,.012),(.08,.026),(.03,.031),(0,.031),(0,0)],brass,[-1.16,1.53,.82])
    b.cylinder("desk_lamp_stem",.008,.30,brass,position=[-1.16,1.53,.99])
    lathe(b,"desk_lamp_shade",[(.10,0),(.104,.006),(.046,.145),(.025,.155),(.023,.149),(.041,.137),(.094,.006),(.10,0)],brass,[-1.16,1.53,1.13])
    b.sphere("desk_lamp_bulb",.026,lampglass,position=[-1.16,1.53,1.16])
    torus(b,"desk_cable_loop",.085,.003,steel,[-1.20,1.45,.826],arc=1.8*math.pi)

    # Built-in bookcase: narrow edge bands, shelf pins and nonuniform book sizes.
    for yy in [.65,2.48]:
        b.box("bookcase_upright",[.35,.038,2.28],deskwood,position=[2.59,yy,1.14],bevel=.006)
    b.box("bookcase_back",[.025,1.85,2.28],deskwood,position=[2.78,1.57,1.14],bevel=.003)
    shelf_z=[.16,.61,1.06,1.51,1.96,2.28]
    for z in shelf_z:
        b.box("bookcase_shelf",[.37,1.89,.027],deskwood,position=[2.585,1.57,z],bevel=.005)
    for row,z in enumerate(shelf_z[:-1]):
        y=.71
        count=0
        while y<2.35:
            width=rng.uniform(.032,.067);height=rng.uniform(.21,.35);depth=rng.uniform(.19,.27)
            if count%8==6:
                y+=.09
            b.box("shelf_book",[depth,width,height],books[(count+row)%len(books)],position=[2.43+depth/2-.12,y+width/2,z+.017+height/2],rotation=[0,0,0],bevel=.0015)
            b.box("shelf_page_edge",[depth-.009,width-.006,.006],paper,position=[2.43+depth/2-.12,y+width/2,z+.013+height],bevel=.0008)
            if count%5==0:
                sign(b,"spine_"+str(row)+"_"+str(count),str(1978+row*3+count),[width*.74,.035],[184,167,126],
                     [2.305,y+width/2,z+.08],[90,0,-90],ink=[58,54,40],border=False)
            y+=width+.005;count+=1

    # A photographic fern sits in an actual hollow clay vessel on the stone sill.
    lathe(b,"window_plant_pot",[(0,0),(.11,0),(.16,.25),(.158,.275),(.144,.275),(.139,.245),(.098,.025),(0,.025),(0,0)],terracotta,[-2.42,1.55,.62])
    b.cylinder("plant_soil",.137,.015,soil,position=[-2.42,1.55,.858])
    b.import_asset("fern_02",[-2.42,1.55,.88],rotation=[0,0,-15],scale=.45,instance="window_fern")
    ground_asset(b,"industrial_wall_lamp",[2.72,-1.5,1.85],yaw=90,instance="study_wall_lamp")
    # A framed print is authored lettering and geometry, not a photographic backdrop.
    b.box("print_backing",[.025,.54,.76],steel,position=[2.76,-.40,1.91],bevel=.008)
    sign(b,"archive_print","ATELIER\nNo. 17",[.46,.66],[197,189,166],[2.742,-.4,1.91],[90,0,-90],ink=[57,69,63],border=True)

    # Exterior masonry and the HDR environment are visible through the openings.
    # There are no luminous rectangles blocking the window views.
    b.box("outside_stone_terrace",[4.8,9.0,.16],masonry,position=[-5.18,.4,-.12],bevel=.01)
    b.box("terrace_low_parapet",[.18,9,.70],wall,position=[-7.35,.4,.27],bevel=.018)
    b.box("rear_terrace",[5.9,4.1,.16],masonry,position=[0,5.6,-.12],bevel=.01)
    b.box("rear_parapet",[6,.18,.70],wall,position=[0,7.6,.27],bevel=.018)
    for yy in [-1.6,1.3,4.2]:
        b.box("terrace_coping",[.27,2.89,.06],masonry,position=[-7.35,yy,.65],bevel=.009)
    b.hdri("blue_lagoon",strength=1.0,rotation=25)
    b.light("afternoon_sun",[0,0,0],2.2,color=[1,.84,.63],rotation=[0,112,-20],kind="directional")
    b.camera([2.18,-2.87,1.61],[-.64,1.16,1.28],fov=51,profile="cinematic",exposure=1.30,
             aperture_radius=.0025,focus_distance=4.9,grain=0,distortion=0,chromatic_aberration=0)
    b.track("camera","position",[(0,[2.18,-2.87,1.61]),(7.5,[1.56,-2.53,1.52]),(15,[.89,-2.1,1.46])])
    b.track("camera","target",[(0,[-.64,1.16,1.28]),(7.5,[-.5,1.25,1.1]),(15,[-.65,1.25,1.02])])
    views=[
        {"name":"Study from entry","position":[2.18,-2.87,1.61],"target":[-.64,1.16,1.28],"fov":51},
        {"name":"Desk toward open window","position":[1.75,-.4,1.35],"target":[-1.35,1.3,1.25],"fov":50},
        {"name":"Window toward bookcase","position":[-1.9,.5,1.7],"target":[1.8,1.4,1.4],"fov":55},
        {"name":"Low light across worn floor","position":[.7,-2.65,.38],"target":[-.4,1.4,.7],"fov":55},
        {"name":"Chair and woven throw","position":[1.9,-1.0,1.2],"target":[1.03,-.15,.65],"fov":48},
        {"name":"Reverse study","position":[-1.5,2.6,1.75],"target":[1,-1.3,1.2],"fov":60},
    ]
    closeups=[
        {"name":"Ceramic glaze and notebook","position":[-.08,.55,1.25],"target":[-.62,1.22,.87],"fov":40},
        {"name":"Woven fibres and chair upholstery","position":[1.7,-.95,.9],"target":[1.20,-.20,.6],"fov":37},
    ]
    b.source["annotations"].append({"id":"inspection_views","views":views,"closeups":closeups,
        "intent":"Daylit coastal material study. Worn metric oak and plaster, scanned chair and fern, vertically pleated woven curtains and hanging textile, visible exterior masonry, functioning window openings, hollow ceramic vessel, native sun and sky transport."})
    return b.finish()

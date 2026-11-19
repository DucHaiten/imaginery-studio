"""An editable derelict service corridor with metric construction and wear."""
from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from imaginery.meshes import write_ply

FONT_PATH = Path(__file__).resolve().parents[3] / "assets" / "fonts" / "DejaVuSans.ttf"


def mesh(b, name, vertices, faces, material, position=(0, 0, 0), rotation=(0, 0, 0), normals=None, uv=None):
    path = b.project_dir / "geometry" / (name + ".ply")
    write_ply(path, vertices, faces, normals, uv)
    return b.add(name, "mesh", material, position, rotation, geometry={"path": b.rel(path), "authoring": {"type": "authored_detail"}})


def torus(b, name, radius, tube, material, position, rotation=(0, 0, 0), arc=2 * math.pi):
    vertices, normals, uv, faces = [], [], [], []
    nu, nv = 64, 12
    for i in range(nu + 1):
        a = arc * i / nu
        for j in range(nv + 1):
            t = 2 * math.pi * j / nv
            normals.append([math.cos(a) * math.cos(t), math.sin(a) * math.cos(t), math.sin(t)])
            vertices.append([(radius + tube * math.cos(t)) * math.cos(a), (radius + tube * math.cos(t)) * math.sin(a), tube * math.sin(t)])
            uv.append([radius * a, tube * t])
    for i in range(nu):
        for j in range(nv):
            k = i * (nv + 1) + j
            faces.extend([[k, k + nv + 1, k + nv + 2], [k, k + nv + 2, k + 1]])
    return mesh(b, name, vertices, faces, material, position, rotation, normals, uv)


def lathe(b, name, profile, material, position, rotation=(0, 0, 0), segments=96):
    """Revolve a closed radial cross section; include an inner wall for vessels."""
    vertices, uv, faces = [], [], []
    for r, z in profile:
        for i in range(segments + 1):
            a = i * 2 * math.pi / segments
            vertices.append([r * math.cos(a), r * math.sin(a), z])
            uv.append([a * r, z])
    for j in range(len(profile) - 1):
        for i in range(segments):
            a = j * (segments + 1) + i
            c = a + segments + 1
            faces.extend([[a, a + 1, c + 1], [a, c + 1, c]])
    return mesh(b, name, vertices, faces, material, position, rotation, uv=uv)


def chip(b, name, radius, thickness, material, position, rotation, rng):
    n = rng.randrange(5, 9)
    points = []
    for i in range(n):
        angle = i * 2 * math.pi / n
        r = radius * rng.uniform(.6, 1)
        points.append([math.cos(angle) * r, math.sin(angle) * r])
    v = [[x, y, z] for z in (0, thickness) for x, y in points]
    v += [[0, 0, 0], [0, 0, thickness]]
    faces = []
    for i in range(n):
        j = (i + 1) % n
        faces += [[2*n, j, i], [2*n+1, n+i, n+j], [i, j, n+j], [i, n+j, n+i]]
    return mesh(b, name, v, faces, material, position, rotation, uv=[[x + radius, y + radius] for x, y, _ in v])


def sign(b, name, text, size, material_color, position, rotation=(90, 0, 0), ink=(45, 48, 43), border=True):
    path = b.project_dir / "textures" / (name + ".png")
    path.parent.mkdir(exist_ok=True)
    ratio = size[1] / size[0]
    w, h = 1536, max(256, round(1536 * ratio))
    image = Image.new("RGB", (w, h), tuple(material_color))
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(FONT_PATH), max(32, int(h * .44)))
    lines = text.split("\n")
    if len(lines) > 1:
        font = ImageFont.truetype(str(FONT_PATH), max(25, int(h * .32)))
    bounds = draw.multiline_textbbox((0, 0), text, font=font, spacing=int(h * .04), align="center")
    fit = min(.9*w / max(1, bounds[2]-bounds[0]), .8*h / max(1, bounds[3]-bounds[1]), 1)
    if fit < 1:
        font = ImageFont.truetype(str(FONT_PATH), max(20, int(font.size*fit)))
        bounds = draw.multiline_textbbox((0, 0), text, font=font, spacing=int(h*.04), align="center")
    draw.multiline_text(((w - bounds[2]) / 2, (h - bounds[3] + bounds[1]) / 2 - bounds[1]), text, font=font, fill=tuple(ink), spacing=int(h * .04), align="center")
    if border:
        draw.rectangle([14, 14, w-15, h-15], outline=tuple(ink), width=5)
    image.save(path)
    mat = b.material(name + "_print", base_color=[.6, .6, .6], roughness=.66,
                     textures={"base_color": b.rel(path)}, texture_scale=[1 / size[0], -1 / size[1]], texture_offset=[0, 1])
    return b.plane(name, size, mat, position, rotation)


def ground_asset(b, asset, position, yaw=0, scale=1, instance=None):
    result = b.import_asset(asset, position=position, rotation=[0, 0, yaw], scale=scale, instance=instance)
    bounds = result.get("metadata", {}).get("bounds")
    if bounds:
        center = (np.array(bounds["min"]) + np.array(bounds["max"])) / 2
        center[2] = bounds["min"][2]
        a = math.radians(yaw)
        offset = np.array([math.cos(a)*center[0] - math.sin(a)*center[1], math.sin(a)*center[0] + math.cos(a)*center[1], center[2]]) * scale
        for entity in b.source["entities"]:
            if entity["id"] in result["ids"]:
                entity["position"] = (np.asarray(position) - offset).tolist()
    return result


def build(b):
    rng = random.Random(81031)
    plaster = b.pbr("blue_plaster_weathered", "corridor_flaking_blue", size_m=[2, 3.1],
                    fields={"wetness": {"amount": .5, "scale_m": .47, "height_m": .42, "falloff_m": .9,
                                         "darkening": .35, "roughness": .2}},
                    field_domain={"size_m": [2, 3.1]}, field_resolution=4096)
    concrete = b.pbr("chipped_concrete", "exposed_cement", size_m=[2, 2])
    floor = b.pbr("chipped_concrete", "damp_concrete_floor", size_m=[2, 2],
                  fields={"wetness": {"amount": .43, "scale_m": .68, "darkening": .58, "roughness": .07},
                          "dust": {"amount": .15, "scale_m": .28, "thickness_m": .00008}},
                  field_domain={"size_m": [2, 2]}, field_resolution=4096, clearcoat=.12)
    wood = b.pbr("wood_floor_worn", "door_worn_wood", size_m=[1.6, 2.1])
    rust = b.pbr("rusty_metal", "pipe_rust", size_m=[.7, .7], metallic=.55)
    trim = b.material("old_cream_enamel", base_color=[.38, .36, .29], roughness=.52, clearcoat=.12)
    green = b.material("old_green_enamel", base_color=[.06, .11, .095], roughness=.48, metallic=.1)
    black = b.material("oxidized_dark_steel", base_color=[.026, .031, .03], roughness=.39, metallic=.75)
    brass = b.material("worn_nickel", base_color=[.46, .43, .32], roughness=.28, metallic=.9)
    dark = b.material("room_shadow", base_color=[.035, .034, .028], roughness=.85)
    red = b.material("valve_paint", base_color=[.18, .025, .016], roughness=.48, metallic=.35)
    water = b.material("pooled_water", type="water", base_color=[.99, 1, 1], roughness=.025, ior=1.333,
                       medium={"sigma_a": [.1, .04, .02], "sigma_s": [0, 0, 0]})
    tube = b.material("fluorescent_diffuser", type="emissive", base_color=[.85, 1, .8], native={"emission_strength": 2.7})

    # The corridor is 3.0 m wide, 13.0 m long and 3.1 m high. Walls carry real openings.
    b.box("concrete_slab", [3.15, 13.2, .16], floor, position=[0, 0, -.08], bevel=.004)
    peel = {"amount": .32, "scale_m": .3, "spacing_m": .065, "thickness_m": .0025,
            "curl_height_m": .002, "seed": 8}
    b.wall("left_plaster_wall", 13, 3.1, .22, plaster, position=[-1.61, 0, 0], rotation=[0, 0, 90],
           openings=[{"id": "side_window", "kind": "window", "x": -.5, "z": .95, "width": 1.8, "height": 1.75},
                     {"id": "left_store", "kind": "door", "x": 3.8, "width": .95, "height": 2.25}],
           peel_displacement=peel)
    door_y = [-3.0, .6, 4.1]
    b.wall("right_plaster_wall", 13, 3.1, .22, plaster, position=[1.61, 0, 0], rotation=[0, 0, -90],
           openings=[{"id": "room_"+str(i), "kind": "door", "x": -y, "width": .98, "height": 2.45} for i, y in enumerate(door_y)],
           peel_displacement={**peel, "seed": 19})
    b.wall("end_wall", 3.44, 3.1, .24, plaster, position=[0, 6.5, 0],
           openings=[{"id": "end_window", "kind": "window", "x": .1, "z": 1.02, "width": 2.05, "height": 1.72}])
    b.box("ceiling", [3.42, 13.15, .16], concrete, position=[0, 0, 3.18], bevel=.01)
    for y in [-4.8, -1.6, 1.6, 4.8]:
        b.box("ceiling_beam", [3.1, .16, .19], concrete, position=[0, y, 3.015], bevel=.012)
    # Broken skirting is separate shaped source geometry rather than dark painted lines.
    for side in [-1, 1]:
        for j in range(13):
            yy = j - 6
            if side == 1 and any(abs(yy-y) < .65 for y in door_y):
                continue
            if side == -1 and abs(yy-3.8) < .7:
                continue
            b.box("skirting", [.026, rng.uniform(.83, .96), .105], green,
                  position=[side*1.49, yy, .053], bevel=.004)

    # Recessed doors, transoms, hinges and handles retain their physical thickness.
    for i, y in enumerate(door_y):
        for yy in [y-.535, y+.535]:
            b.box("door_jamb", [.16, .075, 2.52], trim, position=[1.49, yy, 1.26], bevel=.006)
        b.box("door_header", [.16, 1.14, .085], trim, position=[1.49, y, 2.48], bevel=.006)
        b.box("transom_bar", [.1, 1.0, .065], green, position=[1.52, y, 2.13], bevel=.003)
        b.box("dark_transom", [.018, .9, .23], dark, position=[1.68, y, 2.30], bevel=.002)
        # Door leaf coordinates after yaw: thin dimension X, width Y.
        opening = [-16, 48, 8][i]
        cy = y + .42 * (1 - math.cos(math.radians(opening)))
        cx = 1.58 + .42 * math.sin(math.radians(opening))
        b.box("door_leaf", [.055, .91, 2.09], wood if i != 1 else green,
              position=[cx, cy, 1.055], rotation=[0, 0, opening], bevel=.004)
        for z in [.28, 1.8]:
            b.cylinder("door_hinge", .012, .095, brass, position=[1.51, y+.45, z])
        b.box("handle_plate", [.012, .045, .2], brass, position=[cx-.037, cy-.31, 1.03], rotation=[0, 0, opening], bevel=.004)
        b.cylinder("door_lever", .013, .135, brass, position=[cx-.08, cy-.26, 1.07], rotation=[90, 0, 0])
        b.box("room_back", [.08, 1.7, 2.6], dark, position=[3.1, y, 1.3], bevel=0)
        b.box("room_floor", [1.6, 1.7, .08], wood, position=[2.32, y, -.04], bevel=0)
        for yy in [y-.83, y+.83]:
            b.box("room_return", [1.65, .08, 2.7], concrete, position=[2.32, yy, 1.35], bevel=0)
        sign(b, "door_number_"+str(i), ["04", "06", "08"][i], [.15, .1], [184, 174, 139],
             [1.487, y+.70, 1.72], [90, 0, -90], border=False)

    # Side storage opening and a recessed half-height steel door.
    b.box("left_store_door", [.065, .87, 2.16], green, position=[-1.63, 3.8, 1.08], bevel=.008)
    for y in [3.28, 4.32]:
        b.box("left_store_jamb", [.13, .075, 2.3], trim, position=[-1.49, y, 1.15], bevel=.005)
    b.box("left_store_head", [.13, 1.11, .08], trim, position=[-1.49, 3.8, 2.28], bevel=.004)

    # Deep window reveals and narrow metal bars give distinct cast shadows.
    for y in [-1.43, .43]:
        b.box("side_window_jamb", [.3, .075, 1.85], trim, position=[-1.51, y, 1.825], bevel=.004)
    for z in [.94, 2.72]:
        b.box("side_window_rail", [.3, 1.94, .075], trim, position=[-1.51, -.5, z], bevel=.004)
    b.box("side_window_sill", [.45, 2.02, .065], concrete, position=[-1.43, -.5, .92], bevel=.012)
    for y in [-1.1, -.7, -.3, .1]:
        b.cylinder("window_security_bar", .011, 1.76, rust, position=[-1.69, y, 1.82])
    for x in [-.97, .1, 1.17]:
        b.box("rear_window_mullion", [.065, .24, 1.8], trim, position=[x, 6.47, 1.88], bevel=.004)
    for z in [1.0, 1.9, 2.77]:
        b.box("rear_window_rail", [2.2, .24, .06], trim, position=[.1, 6.47, z], bevel=.004)
    b.box("rear_window_sill", [2.27, .43, .07], concrete, position=[.1, 6.36, .97], bevel=.012)

    # Pipe runs, collars, mounting straps and a complete wheel-valve assembly.
    for x, z in [(-1.30, 2.88), (-1.17, 2.88)]:
        b.cylinder("heating_pipe", .025, 12.7, rust, position=[x, 0, z], rotation=[90, 0, 0])
        for y in [-5.8, -3.2, -.6, 2, 4.6, 6]:
            b.cylinder("pipe_union", .035, .08, rust, position=[x, y, z], rotation=[90, 0, 0])
            b.box("pipe_bracket", [.055, .055, .14], black, position=[x, y, 2.98], bevel=.004)
    b.cylinder("pipe_drop", .032, 2.5, rust, position=[-1.32, 2.4, 1.45])
    b.cylinder("valve_body", .065, .15, brass, position=[-1.32, 2.4, 1.45])
    b.cylinder("valve_stem", .014, .16, brass, position=[-1.21, 2.4, 1.45], rotation=[0, 90, 0])
    torus(b, "red_valve_wheel", .092, .009, red, [-1.12, 2.4, 1.45], [0, 90, 0])
    for rotation in [[0, 0, 0], [90, 0, 0]]:
        b.cylinder("valve_spoke", .008, .17, red, position=[-1.12, 2.4, 1.45], rotation=rotation)

    b.box("electrical_cabinet", [.10, .35, .46], green, position=[1.43, -4.55, 1.55], bevel=.012)
    b.box("cabinet_inset", [.016, .29, .39], black, position=[1.37, -4.55, 1.55], bevel=.006)
    b.box("cabinet_door", [.019, .275, .375], green, position=[1.352, -4.55, 1.55], bevel=.005)
    b.cylinder("cabinet_lock", .011, .012, brass, position=[1.337, -4.65, 1.55], rotation=[0, 90, 0])
    b.cylinder("cable_conduit", .012, 1.28, black, position=[1.43, -4.55, 2.41])
    for z in [1.39, 1.71]:
        for y in [-4.66, -4.44]:
            b.cylinder("cabinet_screw", .0035, .004, brass, position=[1.34, y, z], rotation=[0, 90, 0])
    sign(b, "electrical_notice", "230 V", [.19, .085], [187, 154, 68], [1.339, -4.55, 1.57], [90, 0, -90])

    for i, y in enumerate([-3.8, .4, 4.5]):
        b.box("ceiling_fixture", [.18, .95, .065], trim, position=[.1, y, 3.005], bevel=.012)
        b.cylinder("fluorescent_tube", .022, .83, tube if i == 1 else trim, position=[.1, y, 2.953], rotation=[90, 0, 0])
        for yy in [y-.43, y+.43]:
            b.box("fluorescent_socket", [.10, .04, .06], black, position=[.1, yy, 2.96], bevel=.006)
    # A scanned practical fixture and abandoned chair supply authored source detail.
    ground_asset(b, "industrial_wall_lamp", [1.42, 2.05, 2.15], yaw=90, instance="wall_fixture")
    ground_asset(b, "modern_arm_chair_01", [1.0, 5.35, .005], yaw=-30, instance="abandoned_chair")

    for i in range(38):
        side = -1 if i % 2 else 1
        x = side * rng.uniform(1.04, 1.43)
        y = rng.uniform(-5.8, 5.9)
        chip(b, "plaster_debris_"+str(i), rng.uniform(.012, .065), rng.uniform(.003, .011),
             concrete if i % 3 else trim, [x, y, .003], [rng.uniform(-4, 4), rng.uniform(-4, 4), rng.uniform(0, 360)], rng)
    for i, (x, y, sx, sy) in enumerate([(-.7, -1.7, .55, 1.0), (.38, 1.1, .62, 1.3), (-.38, 4.7, .68, .8)]):
        b.puddle("shallow_water_"+str(i), [sx, sy], water, position=[x, y, 0], seed=81031+i)
    sign(b, "end_wayfinding", "SERVICE WING", [.8, .14], [153, 165, 148], [.1, 6.35, 2.94], [90, 0, 0])

    b.hdri("blue_lagoon", strength=.18, rotation=45)
    b.light("rear_sky_aperture", [.1, 6.67, 1.9], 9, color=[.70, .82, 1], size=[2.0, 1.64], rotation=[90, 0, 0])
    b.light("side_sky_aperture", [-1.76, -.5, 1.85], 5.0, color=[.79, .87, 1], size=[1.72, 1.77], rotation=[0, 90, 0])
    b.light("camera_side_bounce", [-.35, -6.2, 2.2], .45, color=[.68, .79, 1], size=[1.7, 1.3], target=[0, 0, 1.3])
    b.camera([.32, -5.85, 1.60], [-.1, 5.4, 1.42], fov=67, profile="bodycam", exposure=.25,
             distortion=.035, chromatic_aberration=.0008, grain=.0025, aperture_radius=0)
    b.track("camera", "position", [(0, [.32, -5.85, 1.60]), (7.5, [-.10, -4.25, 1.56]), (15, [.22, -2.75, 1.61])])
    b.track("camera", "target", [(0, [-.1, 5.4, 1.42]), (7.5, [.3, 4.6, 1.45]), (15, [-.1, 4.4, 1.53])])
    views = [
        {"name": "Corridor entry", "position": [.32, -5.85, 1.60], "target": [-.1, 5.4, 1.42], "fov": 67},
        {"name": "Reverse from rear window", "position": [-.15, 5.8, 1.65], "target": [.1, -4.5, 1.4], "fov": 62},
        {"name": "Side daylight and wall", "position": [1.2, -2.8, 1.55], "target": [-1.45, -.2, 1.5], "fov": 55},
        {"name": "Doors and transoms", "position": [-1.1, -1.8, 1.5], "target": [1.45, 1.0, 1.4], "fov": 50},
        {"name": "Wet floor reflection", "position": [-.55, -3.5, .35], "target": [.2, 4.5, .8], "fov": 62},
        {"name": "Rear chair and window", "position": [-1.1, 3.6, 1.5], "target": [.65, 5.5, 1.2], "fov": 55},
    ]
    closeups = [
        {"name": "Peeling plaster at metric scale", "position": [-.72, -2.4, 1.1], "target": [-1.49, -2.0, 1.0], "fov": 38},
        {"name": "Rust valve hardware", "position": [-.54, 1.90, 1.52], "target": [-1.17, 2.4, 1.45], "fov": 38},
    ]
    b.source["annotations"].append({"id": "inspection_views", "views": views, "closeups": closeups,
        "intent": "Derelict institutional service corridor. Physical wall openings, wetness-linked material fields, geometric paint relief, actual imported chair and lamp, narrow daylight and visible scale cues."})
    return b.finish()

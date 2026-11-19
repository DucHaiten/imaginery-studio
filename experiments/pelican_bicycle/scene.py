"""Pelican bicycle: a three-second native Imaginery production scene.

All visible content is editable three-dimensional geometry. The coastal
materials and HDRI come from the studio's licensed offline asset catalog.
"""
from __future__ import annotations
import math
import sys
import numpy as np


def environment(scene):
    from meshkit import add_mesh, merge_meshes, tube
    rng = np.random.default_rng(73129)
    asphalt = scene.pbr('asphalt_02', 'coastal_asphalt', size_m=[2, 2],
                        roughness=.86, native={'bump_scale':.0022})
    sand = scene.pbr('damp_beach_sand', 'coastal_sand', size_m=[2.6, 2.6],
                     roughness=.93, native={'bump_scale':.002})
    concrete = scene.pbr('chipped_concrete', 'road_concrete', size_m=[1.5, 1.5],
                         roughness=.8, native={'bump_scale':.0012})
    wood = scene.pbr('wood_floor_worn', 'coastal_timber', size_m=[.8, 2.4],
                    roughness=.77)
    scene.material('worn_road_paint', base_color=[.56,.55,.46], roughness=.87)
    scene.material('grass_olive', type='leaf', base_color=[.15,.21,.052], roughness=.62,
                   native={'diff_trans':.36})
    scene.material('grass_dry', type='leaf', base_color=[.41,.31,.13], roughness=.75,
                   native={'diff_trans':.22})
    scene.material('coastal_rope', base_color=[.31,.25,.16], roughness=.95)
    scene.material('blue_sea', type='water', base_color=[.92,.97,.98],
                   roughness=.035, ior=1.333)
    scene.material('sea_depth',base_color=[.018,.075,.086],roughness=.9)
    scene.material('shore_foam',base_color=[.55,.59,.57],roughness=.86)

    scene.plane('asphalt_road', [90, 5.2], asphalt, position=[7,0,.01])
    # Fine chipped line edges are geometry, not a photographic background.
    vertices, faces = [], []
    for lane_y in [-2.36,2.36]:
        for i in range(360):
            x=-38+i*.25
            half=.035+rng.uniform(-.004,.004)
            base=len(vertices)
            vertices.extend([[x,lane_y-half,.011],[x+.25,lane_y-half,.011],
                             [x+.25,lane_y+half,.011],[x,lane_y+half,.011]])
            faces.extend([[base,base+1,base+2],[base,base+2,base+3]])
    for x in np.arange(-35,55,5):
        base=len(vertices)
        vertices.extend([[x,-1.12,.0113],[x+2.1,-1.12,.0113],
                         [x+2.1,-1.03,.0113],[x,-1.03,.0113]])
        faces.extend([[base,base+1,base+2],[base,base+2,base+3]])
    add_mesh(scene,'road_markings',vertices,faces,'worn_road_paint')
    for side in [-1,1]:
        scene.box('road_shoulder_'+str(side),[90,.20,.10],concrete,
                  position=[7,side*2.68,-.015],bevel=.012)

    # A shallow dune falls away towards the water. Its metric UVs carry the
    # scanned sand surface while real relief catches sun and grass shadows.
    nx,ny=180,46
    verts=[]
    for y in np.linspace(2.8,20,ny):
        for x in np.linspace(-40,55,nx):
            z=-.045 + .16*math.exp(-((y-5.5)/2.8)**2)
            z+=.045*math.sin(x*.42+y*.8)*math.exp(-((y-6)/4.5)**2)
            z-=.022*max(0,y-10)
            verts.append([x,y,z])
    fs=[]
    for j in range(ny-1):
        for i in range(nx-1):
            a=j*nx+i
            fs.extend([[a,a+1,a+1+nx],[a,a+1+nx,a+nx]])
    add_mesh(scene,'beach_dunes',verts,fs,sand,uv=np.asarray(verts)[:,:2])
    scene.plane('foreground_sand',[90,14],sand,position=[7,-9.8,-.07])

    # Long, low wavelets give actual water-surface highlights at grazing angle.
    nx,ny=300,210
    verts=[]
    for y in np.geomspace(18,420,ny):
        for x in np.linspace(-180,200,nx):
            z=-.27 + .025*math.sin(y*2.1+x*.11)+.009*math.sin(x*.85-y*.36)
            verts.append([x,y,z])
    fs=[]
    for j in range(ny-1):
        for i in range(nx-1):
            a=j*nx+i
            fs.extend([[a,a+1,a+1+nx],[a,a+1+nx,a+nx]])
    add_mesh(scene,'ocean_surface',verts,fs,'blue_sea',uv=np.asarray(verts)[:,:2])
    scene.plane('ocean_depth',[500,500],'sea_depth',position=[10,255,-1.6])
    foam=[]
    for x0 in np.arange(-55,68,2.1):
        points=[]
        for s in np.linspace(0,1,17):
            x=x0+1.95*s
            y=19.9+.14*math.sin(x*.65)
            points.append([x,y,-.245+.012*math.sin(x*2.8)])
        foam.append(tube(points,.013,sides=6))
    add_mesh(scene,'shore_break',*merge_meshes(foam),'shore_foam')

    grass={k:([],[]) for k in ['grass_olive','grass_dry']}
    for clump in range(220):
        cx=rng.uniform(-27,42);cy=rng.uniform(3.0,11.0)
        cz=-.045+.16*math.exp(-((cy-5.5)/2.8)**2)
        cz+=.045*math.sin(cx*.42+cy*.8)*math.exp(-((cy-6)/4.5)**2)
        for blade in range(rng.integers(8,17)):
            angle=rng.uniform(0,math.tau)
            origin=np.array([cx+rng.normal(0,.07),cy+rng.normal(0,.07),cz])
            height=rng.uniform(.12,.52);lean=rng.uniform(.06,.26)
            direction=np.array([math.cos(angle),math.sin(angle),0])
            sideways=np.array([-direction[1],direction[0],0])
            material='grass_dry' if rng.random()<.38 else 'grass_olive'
            v,f=grass[material];base=len(v)
            for s in np.linspace(0,1,6):
                p=origin+direction*lean*s*s+[0,0,height*(s-.14*s*s)]
                width=.006*(1-s)**.7+.0001
                v.extend([(p-sideways*width).tolist(),(p+sideways*width).tolist()])
            for j in range(5):
                a=base+2*j
                f.extend([[a,a+1,a+3],[a,a+3,a+2]])
    for mat,(v,f) in grass.items():add_mesh(scene,'dune_'+mat,v,f,mat)

    # Sparse weathered boundary posts give real parallax during the tracking shot.
    ropes=[]
    for x in np.arange(-27,43,3.6):
        scene.box('beach_post',[.078,.078,.67],wood,position=[x,6.4,.33],
                  rotation=[0,rng.uniform(-3,3),rng.uniform(-5,5)],bevel=.005)
        if x<39:
            points=[[x+3.6*s,6.4,.57-.09*math.sin(math.pi*s)] for s in np.linspace(0,1,18)]
            ropes.append(tube(points,.009,sides=8))
    add_mesh(scene,'beach_rope',*merge_meshes(ropes),'coastal_rope')
    scene.hdri('blue_lagoon',strength=.42,rotation=32)
    scene.light('afternoon_sun',[0,0,8],kind='directional',rotation=[146,14,-34],
                intensity=2.1,color=[1,.94,.86])


def build(scene):
    sys.path.insert(0,str(scene.project_dir/'recipes'))
    from meshkit import group
    import bicycle
    import pelican

    scene.source['seed']=73129
    scene.source['timeline']={'duration':3.0,'fps':24,'time':0.125,'evaluate':True,'tracks':[]}
    scene.source['annotations']=[]
    environment(scene)
    group(scene,'cycle_root')
    bicycle.build(scene)
    pelican.build(scene)

    speed=math.tau*.30*4/3
    endpoints=[-.05,3.05]
    scene.track('cycle_root','position',[(t,[speed*t,0,0]) for t in endpoints])
    camera=np.array([1.5,-6.5,1.95]);target=np.array([.05,0,1.0])
    scene.camera(camera,target,fov=20,focus_distance=float(np.linalg.norm(camera-target)),
                 aperture_radius=.018,exposure=-.38,profile='neutral',
                 shutter=1/96,distortion=0,chromatic_aberration=0,grain=0)
    scene.track('camera','position',[(t,(camera+[speed*t,0,0]).tolist()) for t in endpoints])
    scene.track('camera','target',[(t,(target+[speed*t,0,0]).tolist()) for t in endpoints])
    scene.source['render'].update(width=1920,height=1080,spp=64,denoise=True,
                                  max_depth=10,batch_spp=32,tile_size=512,integrator='path')
    scene.source['exports'].update(video_width=1920,video_height=1080,video_spp=64,
                                  fps=24,duration=3.0)
    scene.source['annotations'].append({'id':'pelican_film','kind':'scene_specification',
        'text':'Three-second 3D pelican bicycle film. Native Imaginery CPU path tracing. '
               'Metre-scale custom bird and bicycle geometry; 3 crank revolutions, '
               '4 wheel revolutions, 7.539822 m forward travel. Tracking camera. '
               'Original prompt asks a pelican riding a bicycle, adapted by user '
               'to realistic 3D instead of HTML/SVG. No reference photograph is rendered.'})

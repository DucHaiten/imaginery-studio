"""Rain-wet motor court: real car, authored architecture and practical lights."""
import math,random
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from imaginery.scene_builder import LIBRARY,ROOT

def sign(b,id,text,size,position,rotation,color=(255,175,90),emissive=True):
    path=b.project_dir/'textures'/(id+'.png');path.parent.mkdir(exist_ok=True)
    image=Image.new('RGB',(2048,512),(8,11,14));draw=ImageDraw.Draw(image)
    fontpath=ROOT/'assets/fonts/DejaVuSans-Bold.ttf'
    if not fontpath.exists():fontpath=Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')
    font=ImageFont.truetype(str(fontpath),300)
    bounds=draw.textbbox((0,0),text,font=font);draw.text(((2048-bounds[2])/2,(512-(bounds[3]-bounds[1]))/2-bounds[1]),text,font=font,fill=tuple(color))
    draw.rectangle([20,20,2028,492],outline=tuple(color),width=6);image.save(path)
    textures={'base_color':b.rel(path)}
    if emissive:textures['emission']=b.rel(path)
    mat=b.material(id,base_color=[.2,.2,.2],roughness=.25,textures=textures)
    # Plane's UVs are metric; normalize this particular graphic to its bounds.
    b.source['materials'][mat]['texture_scale']=[1/size[0],-1/size[1]]
    b.source['materials'][mat]['texture_offset']=[0,1]
    b.plane(id,size,mat,position,rotation)

def build(b):
    rng=random.Random(83)
    asphalt=b.pbr('asphalt_02',id='rain_asphalt',fields={'wetness':{'amount':.71,'scale_m':.55,'darkening':.5,'roughness':.045}},field_domain={'size_m':[3,3]},field_resolution=2048,clearcoat=.5)
    plaster=b.pbr('blue_plaster_weathered',id='motel_paint',size_m=[3,3])
    concrete=b.pbr('chipped_concrete',id='curb_concrete',size_m=[2,2])
    rust=b.pbr('rusty_metal',id='rain_gutters',size_m=[.8,.8],metallic=.65)
    black=b.material('black_enamel',base_color=[.018,.022,.026],roughness=.24,metallic=.55,clearcoat=.4)
    trim=b.material('ivory_aluminum',base_color=[.48,.49,.44],roughness=.32,metallic=.7)
    glass=b.material('window_glass',type='glass',roughness=.025,ior=1.5)
    puddle=b.material('clear_rain_water',type='water',roughness=.045,ior=1.333)
    stripe=b.material('worn_lane_paint',base_color=[.53,.48,.28],roughness=.65)
    warm=b.material('warm_practical',type='emissive',base_color=[1,.48,.17],native={'emission_strength':7})
    teal=b.material('cyan_practical',type='emissive',base_color=[.08,.55,.58],native={'emission_strength':4})
    b.plane('rain_soaked_road',[28,34],asphalt,position=[0,0,-.002])
    # Pavement, individual expansion joints, curb and gutter are independent meshes.
    for i in range(17):
        b.box('sidewalk_slab',[1.18,2,.14],concrete,position=[i*1.2-9.6,4.1,.07],bevel=.009)
        b.box('curb_stone',[1.17,.2,.23],concrete,position=[i*1.2-9.6,3.02,.115],bevel=.012)
    for x in [-4.6,3.8]:
        for y in [-8,-4,0]:b.box('parking_mark',[.085,1.9,.003],stripe,position=[x,y,.004],bevel=.001)
    # Puddle surfaces are real dielectric thin volumes, not reflection decals.
    for i,(x,y,w,h) in enumerate([(-2.3,-2.6,1.35,.65),(1.1,-2.8,.7,1.15),(-1.7,-5.3,.9,.4),(2.8,.3,.65,.5),(-4.2,.8,.5,.7)]):
        b.puddle('rain_pool_'+str(i),[w,h],puddle,position=[x,y,0],seed=i)
    b.wall('motel_lower_facade',20,3.4,.35,plaster,position=[0,5.15,.14],openings=[{'id':'door_'+str(i),'kind':'door','width':.98,'height':2.22,'x':x,'z':0} for i,x in enumerate([-7,-3.6,0,3.6,7])])
    b.box('motel_upper_story',[20,.36,2.7],plaster,position=[0,5.15,4.9],bevel=.02)
    b.box('balcony_floor',[20,1.4,.22],concrete,position=[0,4.6,3.47],bevel=.012)
    b.box('roof_edge',[20.5,1.8,.24],concrete,position=[0,5.15,6.35],bevel=.018)
    for x in [-7,-3.6,0,3.6,7]:
        b.box('recess_door',[.91,.07,2.15],black,position=[x,5.32,1.22],bevel=.006)
        b.add('door_frame','frame',trim,position=[x,4.94,.14],params={'width':1.15,'height':2.34,'border':.07,'depth':.08})
        b.cylinder('brass_handle',.014,.15,trim,position=[x+.32,4.86,1.15],rotation=[0,90,0])
        b.box('entry_lamp',[.36,.1,.07],warm,position=[x,4.91,2.65],bevel=.012)
        b.light('entry_pool',[x,4.6,2.68],7,color=[1,.52,.24],size=[.5,.3])
        b.box('upper_window',[1.7,.06,1.55],glass,position=[x,4.94,4.9],bevel=.001)
        b.box('window_interior_back',[1.68,.03,1.53],warm if x in [-3.6,7] else black,position=[x,5.4,4.9],bevel=0)
        for dx in [-.87,.87]:b.box('window_mullion',[.065,.11,1.7],trim,position=[x+dx,4.85,4.9],bevel=.005)
        for z in [4.08,5.72]:b.box('window_transom',[1.8,.11,.065],trim,position=[x,4.85,z],bevel=.005)
    # Balcony handrails, rain pipes and electrical details read at intermediate scale.
    for x in [i*.6-9.6 for i in range(33)]:b.cylinder('balcony_picket',.019,1,black,position=[x,3.9,4.1])
    b.cylinder('balcony_rail',.035,20,black,position=[0,3.9,4.6],rotation=[0,90,0])
    for x in [-9.5,9.5]:
        b.cylinder('drainpipe',.065,6,rust,position=[x,4.88,3.1])
        for z in [.4,1.8,3.2,4.6,6]:b.cylinder('pipe_clamp',.079,.035,black,position=[x,4.88,z])
    b.box('neon_canopy',[4.1,.9,.25],black,position=[-4,3.6,3.14],bevel=.025)
    b.box('neon_edge',[4,.05,.045],teal,position=[-4,3.13,3.15],bevel=.015)
    b.light('neon_bounce',[-4,3,2.9],12,color=[.13,.65,.78],size=[3.6,.25],rotation=[120,0,0])
    b.box('motel_sign_back',[4.8,.14,1.3],black,position=[0,4.88,7.5],bevel=.035)
    sign(b,'motel_letters','MOTEL',[4.6,1.15],[0,4.79,7.5],[90,0,0],color=[255,106,63])
    for x in [-1.8,1.8]:b.cylinder('sign_support',.055,1.1,rust,position=[x,5.12,6.95])
    sign(b,'vacancy_sign','VACANCY',[1.55,.39],[-7,4.78,2.95],[90,0,0],color=[84,223,198])
    # Usable imported vehicle, no baked scene image.
    car=b.import_asset('car_concept',position=[.1,-.2,.018],rotation=[0,0,-22],instance='hero_car')
    for mid in car['materials']:
        m=b.source['materials'][mid]
        if 'paint' in m.get('name','').lower():m.update(clearcoat=1,roughness=.2)
    b.light('street_softbox',[3.38,2.4,6.28],220,color=[.75,.85,1],size=[.6,.3],target=[0,-2,.3])
    # Pole and reflector are visible geometry around the practical light.
    b.cylinder('street_lamp_pole',.07,6.5,black,position=[5,2.4,3.25])
    b.cylinder('street_lamp_arm',.05,1.7,black,position=[4.2,2.4,6.45],rotation=[0,90,0])
    b.box('street_lamp_housing',[.7,.36,.12],black,position=[3.38,2.4,6.4],bevel=.04)
    b.plane('street_lamp_diffuser',[.6,.3],warm,position=[3.38,2.4,6.32],rotation=[180,0,0])
    # Distant buildings remain 3D and have separate window bays.
    for i,(x,y,h) in enumerate([(-13,13,13),(11,15,18),(-3,19,16)]):
        b.box('distant_building',[7,5,h],concrete,position=[x,y,h/2],bevel=.035)
        for z in range(2,int(h),3):
            for xx in [-2.2,0,2.2]:b.plane('distant_window',[.85,1.4],warm if rng.random()<.2 else black,position=[x+xx,y-2.51,z],rotation=[90,0,0])
    b.hdri('cobblestone_street_night',strength=.18,rotation=135)
    b.camera([6.3,-9.5,2.05],[0,2,1.8],fov=47,exposure=.5,profile='cinematic',aperture_radius=.001,focus_distance=11)
    b.track('camera','position',[(0,[6.3,-9.5,2.05]),(7.5,[4.4,-8.5,1.85]),(15,[1.8,-7.5,1.6])])
    b.track('camera','target',[(0,[0,2,1.8]),(15,[.1,.1,1.2])])
    b.source['annotations'].append({'id':'inspection_views','views':[{'name':'car paint','position':[2.7,-3.5,1.15],'target':[.6,-.2,.9]},{'name':'wet asphalt','position':[1.5,-3,.38],'target':[0,1,.05]},{'name':'door and lamp','position':[-4,1.4,1.6],'target':[-3.6,5,1.6]},{'name':'balcony','position':[5,-3,5],'target':[0,5,4.8]},{'name':'wide reverse','position':[-8,-9,3],'target':[0,3,2]},{'name':'road level','position':[-3,-8,.65],'target':[0,2,1.4]}]})

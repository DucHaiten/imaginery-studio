"""Scanned portrait with real volume transport and a native hair/fabric study."""
import math,random
from imaginery.scene_builder import LIBRARY

def build(b):
    ceramic=b.material('smoked_plinth',base_color=[.045,.055,.065],roughness=.27,metallic=.25,clearcoat=.5)
    backdrop=b.material('studio_background',base_color=[.12,.15,.17],roughness=.88)
    bronze=b.material('machined_bronze',type='metal',base_color=[.44,.25,.095],roughness=.24,metallic=1,anisotropic=.75)
    cloth=b.pbr('denim_fabric',id='woven_indigo',size_m=[.7,.7],sheen=.55,roughness=.72,native={'bump_scale':.00025})
    skin=b.material('scanned_skin',type='skin',base_color=[.62,.39,.29],roughness=.43,ior=1.4,medium={'mean_free_path':[.0015,.0008,.00045],'albedo':[.94,.91,.87],'g':.3},textures={'base_color':b.rel(LIBRARY/'models/lee_perry_smith_original/lambertian.jpg'),'bump':b.rel(LIBRARY/'models/lee_perry_smith_original/bump.png')},native={'bump_scale':.0003,'epidermal_weight':.78})
    b.import_asset('lee_perry_smith_original',position=[0,0,.53],rotation=[0,0,0],scale=1,instance='scanned_portrait',material_override=skin,import_options={'source_up_axis':'Y'})
    b.box('head_plinth',[.54,.37,.19],ceramic,position=[0,.055,.115],bevel=.012)
    b.box('brass_inlay',[.5,.34,.006],bronze,position=[0,.055,.213],bevel=.003)
    b.plane('table',[6,5],backdrop,position=[0,0,.012])
    b.plane('backdrop',[6,5],backdrop,position=[0,1.6,1.6],rotation=[90,0,0])
    b.cloth('folded_fabric',[.65,.46],cloth,position=[.35,-.02,.055],rotation=[0,0,-18],drape=.025)
    hair=b.material('dark_brown_hair',type='hair',roughness=.28,ior=1.55,native={'eumelanin':1.4,'pheomelanin':.15,'longitudinal_roughness':.28,'azimuthal_roughness':.34})
    rng=random.Random(63);lines=[]
    for i in range(700):
        x0=-.4+rng.uniform(-.035,.035);y0=.12+rng.uniform(-.015,.015);spread=rng.uniform(-1,1)
        for j in range(7):
            t=j/6;x=x0+.07*math.sin(t*2.7)+spread*.015*t;y=y0-.26*t;z=.065+.07*math.sin(t*math.pi)+rng.uniform(-.0015,.0015)
            radius=.000055*(1-.65*t);lines.append(f'{x:.7f} {y:.7f} {z:.7f} {radius:.7f}')
        lines.append('')
    path=b.project_dir/'geometry'/'hair_tress.curves';path.parent.mkdir(exist_ok=True);path.write_text('\n'.join(lines))
    b.add('native_hair_tress','curves',hair,geometry={'path':b.rel(path)})
    glass=b.material('optical_glass',type='glass',roughness=.008,ior=1.52,medium={'sigma_a':[.4,.1,.04],'sigma_s':[0,0,0]})
    b.sphere('glass_sample',.06,glass,position=[-.4,-.2,.075])
    b.cylinder('turned_brass_sample',.05,.09,bronze,position=[.36,-.25,.065])
    b.hdri('brown_photostudio_02',strength=.06,rotation=70)
    b.light('large_window',[-1,-.6,1.6],.5,color=[1,.87,.72],size=[.65,.8],target=[0,0,.45])
    b.light('face_key',[-.85,-.7,1.25],6,color=[1,.86,.73],size=[.6,.65],target=[0,0,.45])
    b.light('cool_edge',[.6,.35,1.2],4.5,color=[.63,.8,1],size=[.3,.5],target=[0,0,.45])
    b.light('front_fill',[.25,-1.1,.55],.5,color=[.88,.94,1],size=[.5,.5],target=[0,0,.45])
    b.camera([.45,-1.05,.65],[0,-.02,.32],fov=39,exposure=.5,profile='neutral',aperture_radius=.0012,focus_distance=1.18)
    b.source['render'].update(max_depth=32,integrator='volpath')
    b.track('camera','position',[(0,[.45,-1.05,.65]),(15,[-.2,-1.0,.6])]);b.track('camera','target',[(0,[0,-.02,.32]),(15,[0,-.02,.34])])
    b.source['annotations'].append({'id':'inspection_views','views':[{'name':'portrait straight','position':[0,-.8,.52],'target':[0,-.02,.45]},{'name':'ear and skin','position':[.32,-.4,.58],'target':[.1,.0,.5]},{'name':'fabric fibres','position':[.46,-.46,.22],'target':[.3,0,.08]},{'name':'hair sample','position':[-.4,-.4,.18],'target':[-.36,-.06,.1]},{'name':'glass and bronze','position':[.3,-.6,.22],'target':[0,-.2,.07]},{'name':'wide material study','position':[.6,-1.2,.7],'target':[0,0,.3]}],'material_note':'Measured photographic textures; simplified tinted-boundary skin plus homogeneous volume transport, not calibrated anatomical skin.'})

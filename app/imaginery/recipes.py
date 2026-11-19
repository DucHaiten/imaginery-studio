"""Six authored starting scenes, editable through the shared source model."""
from pathlib import Path
from .scene_builder import Builder
PRESETS=[
 {'id':'01_hallway','name':'01 / Abandoned passage','description':'Bodycam-scale corridor, weathered plaster, linked dampness and real door openings.'},
 {'id':'02_dayroom','name':'02 / Afternoon study','description':'Daylight, timber, fabric, glass and detailed interior furniture.'},
 {'id':'03_nightstreet','name':'03 / Rain at the motor court','description':'Wet asphalt, colored practical lights, glass and a detailed car.'},
 {'id':'04_forest','name':'04 / Forest floor','description':'Scanned roots, alpha foliage, displaced ground and dappled light.'},
 {'id':'05_coast','name':'05 / Tidal rocks','description':'Scanned coastal rock, wet sand, transparent water and daylight.'},
 {'id':'06_portrait','name':'06 / Material and portrait study','description':'4K scanned skin color, actual volume scattering, native hair and woven fabric.'}]
def list_presets():return [dict(x) for x in PRESETS]
def create_preset(preset_id,project_dir):
    import importlib
    spec=next((s for s in PRESETS if s['id']==preset_id),None)
    if spec is None:raise ValueError('Unknown preset '+preset_id)
    path=Path(project_dir)
    if (path/'project.json').exists():raise FileExistsError('Project already exists: '+str(path))
    builder=Builder(spec['name'],path,seed=27183+int(preset_id[:2]))
    module=importlib.import_module('.scene_builders.'+preset_id[3:],package='imaginery')
    module.build(builder);return builder.finish()

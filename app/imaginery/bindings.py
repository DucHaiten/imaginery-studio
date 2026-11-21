"""Deterministic architectural dependencies over stable source identities."""
from __future__ import annotations
import copy
import hashlib
import json
import math


def resolve_field_bindings(source):
    """Resolve the supported material-to-geometry field contract on wall fronts.

    This runs on a snapshot copy. A private front material uses the wall's metric
    chart; other objects sharing the authored material keep their own chart.
    Binding an unsupported surface/field is an error, not an implied deformation.
    """
    records = []
    materials = source.get("materials", {})
    for entity in source.get("entities", []):
        params = entity.setdefault("params", {})
        link = params.get("field_binding")
        if link is None:
            continue
        if not isinstance(link, dict) or set(link) - {"material_id", "field"}:
            raise ValueError("Field binding requires material_id and field")
        if entity.get("kind") != "wall" or link.get("field") != "peel":
            raise ValueError("Geometric field binding currently supports wall/front peel only")
        material_id = link.get("material_id", entity.get("material", "default"))
        if material_id not in materials:
            raise ValueError("Field binding refers to a missing material")
        original = materials[material_id]
        fields = original.get("fields", {})
        if "peel" not in fields:
            raise ValueError("Field binding requires the material's peel field")
        peel = copy.deepcopy(fields["peel"])
        if isinstance(peel, (int, float)) and not isinstance(peel, bool):
            peel = {"amount": peel}
        if not isinstance(peel, dict):
            raise ValueError("Bound peel field requires a parameter object or amount")
        peel.setdefault("amount", 0)
        if "origin" in peel and peel["origin"] != [0, 0]:
            raise ValueError("Bound peel uses wall-local metric coordinates; a separate peel origin is unsupported")
        width, height = float(params.get("width", 4)), float(params.get("height", 3))
        if not math.isfinite(width) or not math.isfinite(height) or min(width, height) <= 0:
            raise ValueError("Bound wall field requires positive finite width and height")
        chart = {"size_m": [width, height], "origin": [-width / 2, 0, 0]}
        canonical_scale, canonical_offset = [1 / width, 1 / height], [0.5, 0]
        for name, expected in (("texture_scale", canonical_scale), ("texture_offset", canonical_offset)):
            if name in original and list(original[name]) != expected:
                raise ValueError("Bound peel requires a single wall/front chart; authored " + name + " differs")
        for texture in original.get("textures", {}).values():
            if isinstance(texture, dict) and (list(texture.get("uv_scale", canonical_scale)) != canonical_scale
                    or list(texture.get("uv_offset", canonical_offset)) != canonical_offset
                    or texture.get("uv_rotation", 0) != 0):
                raise ValueError("Bound peel does not support a separate per-texture UV transform")
        declared = fields.get("mapping", original.get("field_domain"))
        if declared:
            expected_origin = list(declared.get("origin", chart["origin"]))
            expected_size = list(declared.get("size_m", chart["size_m"]))
            if expected_size != chart["size_m"] or expected_origin[:2] != chart["origin"][:2]:
                raise ValueError("Bound field mapping must match the wall/front metric chart")
        if "peel_displacement" in params and params["peel_displacement"] != peel:
            raise ValueError("A bound peel field cannot have a conflicting independent peel_displacement")
        params["peel_displacement"] = copy.deepcopy(peel)
        seed=original.get('field_seed',entity.get('procedural_seed',source.get('seed',0)))
        if type(seed) is not int:raise ValueError('Bound field seed must be an integer')
        # Geometry and the private material use one retained field context.
        # A copied asset must not acquire the destination project's seed.
        entity['procedural_seed']=seed
        record = {"entity_id": entity["id"], "material_id": material_id, "field": "peel", "surface": "front",
                  "seed": seed, "chart": chart,
                  "scope": "wall/front normal displacement and material peel mask; no overhang solver"}
        record["field_sha256"] = hashlib.sha256(json.dumps({"peel": peel, "seed": record["seed"], "chart": chart}, sort_keys=True, allow_nan=False).encode()).hexdigest()
        base_id = material_id + "__field_" + hashlib.sha256(entity["id"].encode()).hexdigest()[:12]
        derived_id = base_id
        suffix = 1
        while derived_id in materials:
            derived_id = base_id + "_" + str(suffix)
            suffix += 1
        derived = copy.deepcopy(original)
        derived["id"] = derived_id
        derived["fields"]["peel"] = copy.deepcopy(peel)
        derived["fields"]["mapping"] = chart
        # Wall UVs store x,z in metres. These explicit transforms also apply
        # when a source image is retained in the same canonical chart.
        derived["texture_scale"] = canonical_scale
        derived["texture_offset"] = canonical_offset
        derived["_geometry_field_binding"] = copy.deepcopy(record)
        materials[derived_id] = derived
        params.setdefault("materials", {})["front"] = derived_id
        params["resolved_field_binding"] = copy.deepcopy(record)
        records.append(record)
    if records:
        source["field_bindings"] = records
    return records

def resolve_opening_bindings(source):
    entities={e['id']:e for e in source.get('entities',[])};changed=[]
    for entity in entities.values():
        link=entity.get('params',{}).get('opening_binding')
        if not link:continue
        wall=entities.get(link['wall_id'])
        if wall is None:raise ValueError('Opening binding refers to a missing wall')
        opening=next((o for o in wall.get('params',{}).get('openings',[]) if o['id']==link['opening_id']),None)
        if opening is None:raise ValueError('Opening binding refers to a missing opening')
        before=copy.deepcopy(entity);width=float(opening['width']);height=float(opening['height']);x=float(opening.get('x',0));z=float(opening.get('z',0));border=float(link.get('border',.07))
        entity['parent']=wall['id'];entity['rotation']=[0,0,0];entity['scale']=[1,1,1]
        offset=float(link.get('offset_y',-float(wall.get('params',{}).get('thickness',.2))/2-.02))
        role=link.get('role','frame');door=opening.get('kind','door')=='door'
        if role=='frame':
            entity['kind']='frame';entity['position']=[x,offset,z if door else z-border]
            entity['params'].update(width=width+2*border,height=height+border*(1 if door else 2),border=border,depth=float(link.get('depth',.12)),open_bottom=door)
        elif role=='door_leaf':
            gap=float(link.get('gap',.012));depth=float(link.get('depth',.045))
            entity['position']=[x,offset,z+height/2];entity['kind']='mesh'
            entity['params']['source_rounded_box']={'size':[width-gap,depth,height-gap],'bevel':float(link.get('bevel',.004))}
        elif role=='glass_pane':
            gap=float(link.get('gap',.01));depth=float(link.get('depth',.008))
            entity['position']=[x,offset,z+height/2];entity['kind']='box';entity['params']['size']=[width-gap,depth,height-gap]
        else:raise ValueError('Unsupported opening binding role: '+role)
        if entity!=before:
            entity['geometry']={};changed.append(entity['id'])
    return changed

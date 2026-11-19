"""Deterministic architectural dependencies over stable source identities."""
from __future__ import annotations
import copy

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

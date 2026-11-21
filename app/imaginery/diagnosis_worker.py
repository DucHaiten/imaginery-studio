"""Independent native matrix measurement body for a private source intervention."""
def run(request):
    import copy
    import json
    import os
    from pathlib import Path
    import numpy as np
    from imaginery.physics import scene_transforms
    from imaginery.provenance import file_sha256
    from imaginery.store import validate_source,digest
    source=json.loads(Path(request['source']).read_text());source=copy.deepcopy(source)
    patch=request['patch']
    if set(patch)!={'entity_id','field','value'} or patch['field'] not in {'position','rotation','scale'}:
        raise ValueError('Native probe accepts one transform intervention')
    entity=next(e for e in source['entities'] if e['id']==patch['entity_id'])
    entity[patch['field']]=copy.deepcopy(patch['value']);validate_source(source)
    matrices,_=scene_transforms(source);points={}
    for observation in request['points']:
        value=(matrices[observation['entity_id']]@np.asarray([*observation['local_point'],1.],dtype=np.float64))[:3]
        if not np.isfinite(value).all():raise ValueError('Native measurement is outside the finite domain')
        points[observation['id']]=value.tolist()
    native=Path(np._core._multiarray_umath.__file__)
    return {'points':points,'source_sha256':file_sha256(request['source']),'intervened_source_sha256':digest(source),
            'process_id':os.getpid(),'native_provider':{'name':'NumPy float64 native array/matrix operations',
            'version':np.__version__,'path':str(native),'sha256':file_sha256(native)},
            'received_fields':sorted(request),'prediction_or_target_received':False}

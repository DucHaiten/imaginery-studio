"""Connect ordinary reference and procedural tasks to intermediate sessions.

The task owns one resumable production operation. A native observation and a
host decision, recorded by authoring_session, authorize each subsequent stage.
This adapter never supplies that decision and never accepts a final product.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .file_lock import exclusive_file_lock
from .provenance import file_sha256
from .store import atomic_json, digest


def _action(session, phase):
    return 'production-'+digest({'session_id':session['session_id'],
                                 'checkpoint_id':session['checkpoint_id'],
                                 'review_action_id':(session.get('review') or {}).get('action_id'),
                                 'phase':phase})[:32]


def _advance(service, current):
    return service.call('authoring.advance',{
        'session_id':current['session_id'], 'base_revision':current['base_revision'],
        'expected_checkpoint':current['checkpoint_id'], 'action_id':_action(current,'advance')})


def _envelope(current):
    complete=bool(current.get('producer_complete') and current.get('current',{}).get('matches_checkpoint'))
    return {'status':'completed' if complete and not current.get('paused') else 'waiting_host',
            'session_id':current['session_id'], 'checkpoint_id':current['checkpoint_id'],
            'stage':current.get('stage'), 'next_stage':current.get('next_stage'),
            'producer_complete':complete, 'paused':bool(current.get('paused')), 'authoring':current,
            'delivery_state':'requires_final_verification',
            'scope':'Current editable producer state; original product checks and visual acceptance remain required.'}


def _identity(service,args):
    from .verification_loop import _paths
    root=service.store.project_dir
    inputs={}
    for name in sorted(set(_paths(args))):
        path=Path(name)
        if not path.is_absolute():path=root/path
        if path.is_file():inputs[name]=file_sha256(path)
    modules=('authoring_production.py','authoring_session.py','authoring_requests.py','authoring_step.py',
             'authoring_geometry.py','authoring_uv.py','authoring_topology.py','authoring_surface_domain.py','surface_domain.py','authoring_surface_paint.py','surface_paint.py',
             'portrait_progress.py','reconstruction_portrait.py','reconstruction_images.py',
             'procedural_progress.py','room_authoring.py','cloth_normals.py','authoring_relations.py','authoring_sweep.py')
    bodies={name:file_sha256(Path(__file__).with_name(name)) for name in modules}
    if args.get('producer') == 'procedural':
        from .procedural_progress import recipe_implementation_paths
        for path in recipe_implementation_paths(args.get('producer_args', {}).get('recipe')):
            path = Path(path).resolve()
            bodies[path.name] = file_sha256(path)
    return {'project_id':service.store.source['id'],
            'goal':copy.deepcopy(service.store.source.get('workflow',{}).get('goal',{})),
            'arguments':copy.deepcopy(args), 'input_files':inputs,'implementation':bodies}


def produce(service,request):
    from .reconstruction_images import select_image_provider
    args=copy.deepcopy(request)
    options=args.pop('authoring',{})
    if not isinstance(options,dict) or set(options)-{'protected_fields','request_id','spatial_relations'}:
        raise ValueError('Authoring options accept protected_fields, spatial_relations and an optional request_id')
    explicit=args.pop('producer',None)
    if explicit not in {None,'portrait','procedural'}:
        raise ValueError('Unsupported production authoring provider')
    if explicit=='procedural':
        if set(args)!={'producer_args'} or not isinstance(args['producer_args'],dict):
            raise ValueError('Procedural production accepts one producer_args object with its registered recipe')
    elif 'producer_args' in args:
        raise ValueError('producer_args requires producer=procedural')
    elif explicit=='portrait':
        if args.get('provider') not in {None,'auto','portrait'}:
            raise ValueError('Explicit portrait producer conflicts with image provider')
        args['provider']='portrait'
    service.store.refresh()
    identity=_identity(service,{**args,'producer':explicit,'authoring':options})
    key=digest(identity)
    folder=service.store.project_dir/'history'/'authoring-production'
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/(key+'.json')
    with exclusive_file_lock(folder/(key+'.lock')):
        if path.is_file():
            record=json.loads(path.read_text(encoding='utf-8'))
            if record.get('identity')!=identity:
                raise ValueError('Production authoring identity changed')
            return resume(service,{'session_id':record['session_id']})
        provider='procedural' if explicit=='procedural' else select_image_provider(args,service.store.project_dir)
        if provider not in {'portrait','procedural'}:
            # Object reconstruction retains its existing producer. Only a
            # provider with actual resumable stages claims interactive work.
            return service.call('reconstruction.from_images',{**args,'provider':provider})
        current=service.call('authoring.create',{
            'producer':provider,'producer_args':args['producer_args'] if provider=='procedural' else args,
            'protected_fields':copy.deepcopy(options.get('protected_fields',[])),
            **({'spatial_relations':copy.deepcopy(options['spatial_relations'])} if 'spatial_relations' in options else {}),
            'action_id':'production-create-'+key[:32],
            'base_revision':service.store.source['revision']})
        atomic_json(path,{'identity':identity,'session_id':current['session_id']})
        # Expose the first editable blockout/cage. Subsequent geometry chunks
        # require an actual host observation and decision through the same loop.
        if not current.get('has_geometry') and current.get('can_advance'):
            current=_advance(service,current)
        return _envelope(current)


def resume(service,request):
    if set(request)!={'session_id'}:
        raise ValueError('Production resume accepts one owned authoring session')
    current=service.call('authoring.read',request)
    if not current.get('producer_complete') and current.get('can_advance'):
        current=_advance(service,current)
    return _envelope(current)


def dispatch_production(service,name,args):
    return {'authoring.produce':produce,'authoring.resume':resume}[name](service,args)

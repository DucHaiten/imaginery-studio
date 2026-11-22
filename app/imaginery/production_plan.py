"""Reference and procedural tasks expand to the same production loop."""
from __future__ import annotations
import copy
from pathlib import Path


def reference_contract(store, intent, producer, *, record_process=False, visual_requirements=None):
    from .production_review import _folder
    # The empty index is an explicit input. Later host observations are a real
    # changed dependency, not a caller-supplied success flag or a lowered gate.
    review_index = str(_folder(store) / 'index.json')
    producer = copy.deepcopy(producer)
    if not producer.get('images'):
        raise ValueError('Reference production needs actual image observations')
    producer.setdefault('criteria', {'min_silhouette_iou': .85})
    entity_id = producer['entity_id']
    producer_bodies = [str(Path(__file__).with_name(name)) for name in (
        'reference.py', 'reconstruction.py', 'reconstruction_images.py', 'reconstruction_depth.py',
        'reconstruction_portrait.py', 'reconstruction_appearance.py', 'reconstruction_surface.py', 'portrait_detail.py',
        'portrait_body_contact.py', 'portrait_observations.py', 'portrait_progress.py',
        'authoring_session.py', 'authoring_geometry.py', 'authoring_production.py')]
    requirements = [
        ('observed_shape', 'Reconstruct the supplied image observations under their original measured fidelity thresholds.'),
        ('editable_structure', 'Retain editable native geometry and every applicable portrait component, with attached surface detail and continuous eyes.'),
        ('material_channels', 'Retain actual source colours, UVs and all generated material channels without missing or substituted asset bytes.'),
        ('native_views', 'Retain all seven native views of the current source, with independently readable image bytes and camera evidence.'),
        ('visual_appearance', 'Two identified host reviews must inspect the actual required views and supplied references, with no unresolved visible defect or uncertain judgement.'),
        ('consumer_glb', 'Read the exact GLB candidate independently and retain the source geometry and required material channels.'),
        ('portable_project', 'Relocate the complete project archive and open its source and assets without depending on the original workspace.'),
    ]
    if record_process:
        requirements.append(('recorded_process', 'Close and independently decode the actual recorded work session before final delivery.'))
    records = [{'id': key, 'text': text, 'source_ref': 'builtin:reference-production-v051#' + key} for key, text in requirements]
    from .workflow import visual_requirements as validate_visual_requirements
    visual_rows=validate_visual_requirements({'visual_requirements':visual_requirements or []})
    visual_ids=['visual.'+row['id'] for row in visual_rows]
    records.extend({'id':identity,'text':row['text'],'source_ref':row['source_ref']}
                   for identity,row in zip(visual_ids,visual_rows))

    def check(identity, operation, reqs, args=None, *, assertions=None, consumes=None, dependencies=None):
        return {'id': identity, 'operation': operation, 'args': copy.deepcopy(args or {}),
                'requirement_ids': reqs, 'assertions': assertions or [{'path': 'blocker_count', 'equals': 0}],
                'reads': ['$source'], 'consumes': consumes or [], 'dependencies': dependencies or []}

    project_args = {'entity_id': entity_id, 'profile': 'reference'}
    inspect_geometry = check('geometry.actual', 'production.inspect_project', ['editable_structure', 'material_channels'], project_args)
    inspect_reference = check('reference.actual', 'reference.evaluate', ['observed_shape'],
                              assertions=[{'path': 'status', 'equals': 'PASS'}])
    inspect_views = check('views.actual', 'production.inspect_views', ['native_views'], {'minimum_views': 7})
    inspect_visual = check('visual.actual', 'production.inspect_review', ['visual_appearance']+visual_ids,
                           dependencies=[review_index])
    gates = [
        {'id': 'reconstruct', 'requirement_ids': ['observed_shape', 'editable_structure', 'material_channels'],
         'depends_on': [], 'reads': [], 'effects': ['entities', 'materials', 'camera', 'reference_pipeline', 'references', 'assets'],
         'work': [{'operation': 'authoring.produce', 'args': producer, 'dependencies': producer_bodies}],
         'checks': [inspect_geometry, inspect_reference]},
        {'id': 'observe', 'requirement_ids': ['native_views'], 'depends_on': ['reconstruct'],
         'consumes': ['reconstruct'], 'reads': ['$source'], 'effects': [],
         'work': [{'operation': 'workflow.observe', 'args': {}}], 'checks': [inspect_views]},
        {'id': 'visual_review', 'requirement_ids': ['visual_appearance']+visual_ids, 'depends_on': ['observe'],
         'consumes': ['observe'], 'reads': ['$source'], 'effects': [], 'dependencies': [review_index],
         'work': [{'operation': 'production.review_request', 'args': {}, 'dependencies': [review_index]}],
         'checks': [inspect_visual]},
    ]
    previous = 'visual_review'
    final_checks = [copy.deepcopy(value) for value in (inspect_geometry, inspect_reference, inspect_views, inspect_visual)]
    if record_process:
        recorded = check('recording.actual', 'recording.verify', ['recorded_process'],
                         {'session_id': {'$result': 'recording.id'}},
                         assertions=[{'path': 'status', 'equals': 'PASS'}])
        gates.append({'id': 'recording', 'requirement_ids': ['recorded_process'],
                      'depends_on': [previous], 'reads': ['$source'], 'effects': [],
                      'work': [{'operation': 'recording.stop', 'args': {}}], 'checks': [recorded]})
        final_checks.append(copy.deepcopy(recorded))
        previous = 'recording'
    for identity, kind, requirement, operation in (
            ('model', 'glb', 'consumer_glb', 'production.inspect_export'),
            ('portable', 'project', 'portable_project', 'production.inspect_portable')):
        consumer = check(identity + '.consumer', operation, [requirement],
                         {'path': {'$result': identity + '.path'},
                          'receipt_path': {'$result': identity + '.receipt_path'},
                          'require_material_fidelity': True},
                         assertions=[{'path': 'blocker_count', 'equals': 0},
                                     {'path': 'artifact.path', 'file': {'min_bytes': 64}}])
        gates.append({'id': identity, 'requirement_ids': [requirement], 'depends_on': [previous],
                      'consumes': ['reconstruct'], 'reads': ['$source'], 'effects': [],
                      'work': [{'operation': 'production.export_candidate',
                                'args': {'kind': kind, 'require_material_fidelity': True}}],
                      'checks': [consumer]})
        final_checks.append(copy.deepcopy(consumer))
        previous = identity
    for check_spec in final_checks:
        check_spec['id'] = 'final.' + check_spec['id']
    # A complete product must satisfy the owner's whole current goal, including
    # parts and extra criteria supplied outside this profile. Keep this at FINAL
    # so a late omission rewinds its causal source instead of retrying export.
    final_checks.append(check('final.owner_goal', 'workflow.check', [row['id'] for row in records],
        {'observe': False}, assertions=[{'path':'status','equals':'accepted'}]))
    return {'intent': intent, 'source_goal_ref': 'task:original-owner-text',
            'requirements': records, 'gates': gates, 'final_checks': final_checks}


def required_operations(contract):
    specs = [spec for gate in contract['gates'] for spec in gate['work'] + gate['checks']]
    return list(dict.fromkeys(spec['operation'] for spec in specs + contract['final_checks']))


def procedural_contract(store, intent, producer, *, record_process=False, visual_requirements=None):
    """Bind an ordinary registered recipe to geometry, relation and consumer checks.

    This retains the real intermediate authoring session and the existing final
    visual-review/export mechanisms. Completion of the recipe is only one gate.
    """
    from .production_review import _folder
    from .procedural_progress import prepare_plan, recipe_implementation_paths
    from .workflow import visual_requirements as validate_visual_requirements
    if producer.get('producer') != 'procedural' or not isinstance(producer.get('producer_args'), dict):
        raise ValueError('Procedural task needs registered producer_args')
    prepare_plan(copy.deepcopy(producer['producer_args']), store.snapshot())
    review_index = str(_folder(store) / 'index.json')
    rows = [
        ('editable_structure', 'Create the requested registered recipe as editable source geometry with retained manual changes.'),
        ('spatial_relations', 'Complete every declared spatial relation on the current source, including any required continuous motion clearance.'),
        ('material_channels', 'Retain source materials, coordinates and all referenced asset bytes.'),
        ('native_views', 'Retain seven actual native views of the current source for inspection.'),
        ('visual_appearance', 'Two identified host reviews inspect the current required views, without unresolved required visible defects.'),
        ('consumer_glb', 'Independently decode the GLB candidate and compare it with the compiled source geometry and material channels.'),
        ('portable_project', 'Relocate and reopen the project archive with all its source assets.'),
    ]
    if record_process:
        rows.append(('recorded_process', 'Close and independently decode the actual recorded production session.'))
    requirements = [{'id': key, 'text': text, 'source_ref': 'builtin:procedural-production-v051#'+key} for key, text in rows]
    visual_rows = validate_visual_requirements({'visual_requirements': visual_requirements or []})
    visual_ids = ['visual.'+row['id'] for row in visual_rows]
    requirements += [{'id': identity, 'text': row['text'], 'source_ref': row['source_ref']} for identity, row in zip(visual_ids, visual_rows)]

    def check(identity, operation, reqs, args=None, assertions=None, dependencies=None):
        return {'id': identity, 'operation': operation, 'args': copy.deepcopy(args or {}),
                'requirement_ids': reqs, 'assertions': assertions or [{'path': 'blocker_count', 'equals': 0}],
                'reads': ['$source'], 'consumes': [], 'dependencies': dependencies or []}

    structure = check('geometry.actual', 'production.inspect_project', ['editable_structure', 'material_channels'], {'profile': 'procedural'})
    session = check('session.actual', 'authoring.inspect', ['editable_structure', 'spatial_relations'],
                    {'session_id': {'$result': 'build.session_id'}},
                    [{'path': 'blocker_count', 'equals': 0},
                     {'path': 'producer_complete', 'equals': True},
                     {'path': 'current.matches_checkpoint', 'equals': True},
                     {'path': 'spatial_report.status', 'equals': 'pass'}])
    views = check('views.actual', 'production.inspect_views', ['native_views'], {'minimum_views': 7})
    visual = check('visual.actual', 'production.inspect_review', ['visual_appearance']+visual_ids, dependencies=[review_index])
    bodies = [str(Path(__file__).with_name(name)) for name in (
        'authoring_production.py', 'authoring_session.py', 'authoring_geometry.py',
        'authoring_relations.py', 'authoring_sweep.py')]
    bodies = list(dict.fromkeys(bodies + recipe_implementation_paths(producer['producer_args']['recipe'])))
    gates = [
        {'id': 'build', 'requirement_ids': ['editable_structure', 'spatial_relations', 'material_channels'],
         'depends_on': [], 'reads': [], 'effects': ['entities', 'materials', 'camera', 'lights', 'assets'],
         'work': [{'operation': 'authoring.produce', 'args': copy.deepcopy(producer), 'dependencies': bodies}],
         'checks': [structure, session]},
        {'id': 'observe', 'requirement_ids': ['native_views'], 'depends_on': ['build'], 'consumes': ['build'],
         'reads': ['$source'], 'effects': [], 'work': [{'operation': 'workflow.observe', 'args': {}}], 'checks': [views]},
        {'id': 'visual_review', 'requirement_ids': ['visual_appearance']+visual_ids, 'depends_on': ['observe'],
         'consumes': ['observe'], 'reads': ['$source'], 'effects': [], 'dependencies': [review_index],
         'work': [{'operation': 'production.review_request', 'args': {}, 'dependencies': [review_index]}], 'checks': [visual]},
    ]
    final_checks = [copy.deepcopy(row) for row in (structure, session, views, visual)]
    previous = 'visual_review'
    if record_process:
        recorded = check('recording.actual', 'recording.verify', ['recorded_process'],
                         {'session_id': {'$result': 'recording.id'}}, [{'path': 'status', 'equals': 'PASS'}])
        gates.append({'id': 'recording', 'requirement_ids': ['recorded_process'], 'depends_on': [previous],
                      'reads': ['$source'], 'effects': [], 'work': [{'operation': 'recording.stop', 'args': {}}], 'checks': [recorded]})
        final_checks.append(copy.deepcopy(recorded)); previous = 'recording'
    for identity, kind, requirement, operation in (
            ('model', 'glb', 'consumer_glb', 'production.inspect_export'),
            ('portable', 'project', 'portable_project', 'production.inspect_portable')):
        consumer = check(identity+'.consumer', operation, [requirement],
                         {'path': {'$result': identity+'.path'}, 'receipt_path': {'$result': identity+'.receipt_path'},
                          'require_material_fidelity': True},
                         [{'path': 'blocker_count', 'equals': 0}, {'path': 'artifact.path', 'file': {'min_bytes': 64}}])
        gates.append({'id': identity, 'requirement_ids': [requirement], 'depends_on': [previous],
                      'consumes': ['build'], 'reads': ['$source'], 'effects': [],
                      'work': [{'operation': 'production.export_candidate', 'args': {'kind': kind, 'require_material_fidelity': True}}],
                      'checks': [consumer]})
        final_checks.append(copy.deepcopy(consumer)); previous = identity
    for row in final_checks:
        row['id'] = 'final.'+row['id']
    final_checks.append(check('final.owner_goal', 'workflow.check', [r['id'] for r in requirements],
                              {'observe': False}, [{'path': 'status', 'equals': 'accepted'}]))
    return {'intent': intent, 'source_goal_ref': 'task:original-owner-text', 'requirements': requirements,
            'gates': gates, 'final_checks': final_checks}

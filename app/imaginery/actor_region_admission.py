"""Reject unsupported edits of retained region owners before publication.

The extension's existing validator remains the authority for its source and
control invariants. This module admits source transactions and stops producers
that would otherwise write new assets before discovering an unsupported rebind.
It does not reinterpret the retained controls or synthesize a new binding.
"""
from __future__ import annotations


def validate_transition(before, after, root, *, history=False):
    """Validate proposed owners before the store writes revision or history."""
    old_actors, new_actors = before.get('actors', {}), after.get('actors', {})
    extended = {key: actor for key, actor in old_actors.items() if actor.get('region_extension')}
    current = {key: actor for key, actor in new_actors.items() if actor.get('region_extension')}
    if not extended and not current:
        return
    entities = {entity['id'] for entity in after.get('entities', [])}
    if not history:
        for key, old in extended.items():
            actor = new_actors.get(key)
            if actor is None and old['entity_id'] not in entities:
                # Removing the complete owner and its entity is a deletion,
                # not an unsupported migration of the retained actor.
                continue
            if actor is None or actor.get('region_extension') != old['region_extension']:
                raise ValueError('Region extension ownership cannot be replaced or removed by an ordinary edit; undo the extension to restore its prior source')
    from .actor_region_extension import validate_extension
    for key, actor in current.items():
        if actor.get('entity_id') not in entities:
            raise ValueError('Region extension requires its retained actor entity')
        if actor != old_actors.get(key) or history:
            validate_extension(actor, root)


def admit_operation(source, root, name, args):
    """Stop unsupported asset producers before they create files.

    Pure actor mutations are checked on their actual proposed source by the
    store. Read-only operations, normal rebakes, attachments, materials and
    scene/timeline edits retain their normal routes.
    """
    actors = source.get('actors', {})
    extended = {key: actor for key, actor in actors.items() if actor.get('region_extension')}
    if not extended:
        return
    actor_id = args.get('actor_id', args.get('entity_id', 'actor'))
    targets = []
    if name == 'actor.rig':
        # Re-rig can address the owner by a new actor ID and an old entity ID.
        targets = [actor for key, actor in extended.items()
                   if key == actor_id or actor['entity_id'] == args.get('entity_id')]
    elif name in {'actor.skin', 'actor.gait', 'actor.gait_from_world', 'actor.motion_from_video',
                  'face.bind_oral_region', 'face.bind_ocular_region', 'face.animate_ocular'}:
        if actor_id in extended:
            targets = [extended[actor_id]]
    elif name in {'face.from_audio', 'face.from_video', 'media.speech_to_face'}:
        from .face_performance import target_entity_id
        facial = args.get('face', {}) if name == 'media.speech_to_face' else args
        entity_id = target_entity_id(source, facial)
        targets = [actor for actor in extended.values() if actor['entity_id'] == entity_id]
    if targets:
        from .actor_region_extension import validate_extension
        for actor in targets:
            validate_extension(actor, root)
        raise ValueError(name + ' requires a region-extension rebind that is not supported; the retained rig, skin and facial/motion controls are unchanged')

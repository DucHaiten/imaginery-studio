"""Rebind selected editable attachments through continuous parent surface fields."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from imaginery.provenance import file_sha256, freeze_source, implementation_hash
from imaginery.service import StudioService
from imaginery.store import ProjectStore, atomic_json


def save(path, value):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Use a new continuation: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def author(predecessor, output, attachment_ids):
    predecessor, output = (Path(p).resolve() for p in (predecessor, output))
    if output.is_relative_to(predecessor) or predecessor.is_relative_to(output):
        raise ValueError('Use a separate sibling continuation directory')
    if not attachment_ids or len(attachment_ids) != len(set(attachment_ids)):
        raise ValueError('Name each existing attachment exactly once')
    original_path = predecessor / 'project.json'
    original_hash, application_hash = file_sha256(original_path), implementation_hash()
    source = json.loads(original_path.read_text())
    if any(key not in source.get('actor_attachments', {}) for key in attachment_ids):
        raise ValueError('The requested source attachment does not exist')
    output.mkdir(parents=True, exist_ok=False)
    project = output / 'project'
    capture = freeze_source(source, predecessor, project / 'input')
    before = capture['source']
    save(project / 'project.json', before)
    save(output / 'before-source.json', before)
    save(output / 'capture.json', {key: value for key, value in capture.items() if key != 'source'})
    save(output / 'implementation.json', {'sha256': application_hash,
        'producer_sha256': file_sha256(__file__), 'predecessor_source_sha256': original_hash})
    service = StudioService(ProjectStore.open(project))
    operations = []
    try:
        for attachment_id in attachment_ids:
            reference = service.store.snapshot()['actor_attachments'][attachment_id]
            document = json.loads((project / reference['path']).read_text())
            request = {'actor_id': document['parent_actor_id'], 'parent_part_id': document['parent_part_id'],
                'entity_id': document['entity_id'], 'attachment_id': attachment_id,
                'profile': 'explicit', 'deformation_profile': 'surface_weight_lbs',
                'exclude_joint_ids': document['ownership_policy']['excluded_joint_ids'],
                'replace_identity': document['identity'], 'expected_revision': service.store.source['revision']}
            result = service.call('actor.attach_surface', request)
            operations.append({'operation': 'actor.attach_surface', 'arguments': request, 'result': result})
        service.call('project.save')
        after = service.store.snapshot()
        expected = copy.deepcopy(before)
        for key in attachment_ids:
            expected['actor_attachments'][key] = copy.deepcopy(after['actor_attachments'][key])
        expected['revision'] = after['revision']
        checks = {'only_selected_attachment_bindings_and_revision_changed': after == expected,
            'original_source_bytes_unchanged': file_sha256(original_path) == original_hash,
            'original_dependencies_unchanged': all(file_sha256(row['path']) == row['sha256'] for row in capture['basis']['assets']),
            'application_bytes_unchanged': implementation_hash() == application_hash}
        save(output / 'authoring-operations.json', operations)
        save(output / 'source-preservation.json', {'passed': all(checks.values()), 'checks': checks,
            'owned_writes': ['actor_attachments.' + key for key in attachment_ids] + ['revision'],
            'protected': 'Parent rig, skin, rest mesh, facial/ocular/oral controls, normal correction, paint, materials, child geometry and complete timeline'})
        if not all(checks.values()):
            raise AssertionError('Surface rebind changed protected source')
        summary = {'passed': True, 'project': str(project), 'attachments': attachment_ids,
            'source_sha256': file_sha256(project / 'project.json'), 'implementation_sha256': application_hash,
            'predecessor_source_sha256': original_hash, 'rendered': False, 'visual_quality_accepted': False}
        save(output / 'result.json', summary)
        return summary
    except Exception as error:
        save(output / 'failure.json', {'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        service.manager.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predecessor', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--attachment', action='append', required=True)
    args = parser.parse_args()
    print(json.dumps(author(args.predecessor, args.output, args.attachment)), flush=True)

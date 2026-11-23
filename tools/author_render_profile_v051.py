"""Retain a project and change its renderer through the public Studio route.

This makes the selected transport part of the editable source. Older source
and evidence stay unchanged, and observation helpers can consume the same
stored renderer configuration as a reopened project.
"""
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
        raise FileExistsError('Use a fresh source continuation: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, value)


def author(predecessor, destination, integrator):
    predecessor, destination = (Path(p).resolve() for p in (predecessor, destination))
    if integrator not in ('path', 'volpath'):
        raise ValueError('Integrator must be path or volpath')
    if destination.is_relative_to(predecessor) or predecessor.is_relative_to(destination):
        raise ValueError('Use a separate sibling continuation directory')
    source_path = predecessor / 'project.json'
    original_hash = file_sha256(source_path)
    original = json.loads(source_path.read_text())
    application_hash = implementation_hash()
    helper_hash = file_sha256(__file__)
    destination.mkdir(parents=True, exist_ok=False)
    project = destination / 'project'
    capture = freeze_source(original, predecessor, project / 'input')
    before = capture['source']
    save(project / 'project.json', before)
    save(destination / 'before-source.json', before)
    save(destination / 'capture.json', {key: value for key, value in capture.items() if key != 'source'})
    save(destination / 'implementation.json', {
        'sha256': application_hash, 'helper_sha256': helper_hash,
        'predecessor': str(predecessor), 'predecessor_source_sha256': original_hash})
    request = {'patch': {'integrator': integrator}}
    save(destination / 'authoring-request.json', {'operation': 'render.set', 'arguments': request})
    service = StudioService(ProjectStore.open(project))
    try:
        result = service.call('render.set', request)
        save(destination / 'authoring-result.json', result)
        after = service.store.snapshot()
        expected = copy.deepcopy(before)
        expected.setdefault('render', {})['integrator'] = integrator
        expected['revision'] = after['revision']
        checks = {
            'only_selected_render_field_and_revision_changed': after == expected,
            'original_project_bytes_unchanged': file_sha256(source_path) == original_hash,
            'original_dependency_bytes_unchanged': all(
                file_sha256(row['path']) == row['sha256'] for row in capture['basis']['assets']),
            'implementation_unchanged': implementation_hash() == application_hash,
            'producer_unchanged': file_sha256(__file__) == helper_hash,
            'render_profile_persisted': after['render']['integrator'] == integrator,
        }
        save(destination / 'source-preservation.json', {
            'passed': all(checks.values()), 'checks': checks,
            'owned_writes': ['render.integrator', 'revision'],
            'original_integrator': before.get('render', {}).get('integrator'),
            'selected_integrator': integrator})
        if not all(checks.values()):
            raise AssertionError('Render profile continuation changed protected source')
        service.call('project.save')
        summary = {'passed': True, 'project': str(project),
                   'source_sha256': file_sha256(project / 'project.json'),
                   'implementation_sha256': application_hash, 'integrator': integrator,
                   'predecessor_source_sha256': original_hash,
                   'visual_quality_accepted': False, 'product_accepted': False}
        save(destination / 'result.json', summary)
        return summary
    finally:
        service.manager.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--predecessor', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--integrator', choices=('path', 'volpath'), required=True)
    args = parser.parse_args()
    print(json.dumps(author(args.predecessor, args.output, args.integrator)), flush=True)


if __name__ == '__main__':
    main()

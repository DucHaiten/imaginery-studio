"""Run exact-source portrait consumers one bounded process at a time."""
from pathlib import Path
import argparse
import gc
import hashlib
import importlib.util
import json
import os
import sys

ROOT = Path('/home/agent/imaginery-5e2d/repo')
BASE = Path('/home/agent/imaginery-5e2d/portrait/delivery-split')
SOURCE = Path('/home/agent/imaginery-5e2d/portrait/source')
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
CONFIG = Path('/home/agent/imaginery-5e2d/portrait/region-contract.json')

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def rec(path):
    path = Path(path).resolve(strict=True)
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size}

def save(path, value):
    path = Path(path)
    assert not path.exists(), str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n')

def helper(name):
    p = ROOT / 'tools' / name
    spec = importlib.util.spec_from_file_location('split_' + p.stem, p)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module

def capture():
    from imaginery.provenance import freeze_source
    from imaginery.store import ProjectStore
    original = rec(SOURCE / 'project.json')
    source = json.loads((SOURCE / 'project.json').read_text())
    output = BASE / 'source'
    captured = freeze_source(source, SOURCE, output / 'input')
    store = ProjectStore.create(output, source=captured['source'])
    assert sha(SOURCE / 'project.json') == original['sha256']
    save(BASE / 'capture.json', dict(source=original, captured_source=rec(output / 'project.json'),
        manifest=captured['manifest_path'], application_sha256=APP,
        scope='Read-only source-derived consumer project; original source and undo history remain retained unchanged.'))

def export(kind):
    from imaginery.service import StudioService
    from imaginery.store import ProjectStore
    project = BASE / 'source'; before = rec(project / 'project.json')
    service = StudioService(ProjectStore.open(project))
    try:
        if kind == 'glb':
            result = service.call('export.glb', dict(path=str(BASE / 'extended-character.glb'),
                export_mode='animated', candidate_only=True))
        else:
            result = service.call('project.bundle', dict(path=str(BASE / 'extended-character.imaginery.zip'), candidate_only=True))
        assert sha(project / 'project.json') == before['sha256']
        save(BASE / (kind + '-export.json'), dict(result=result, file=rec(result['path']),
            application_sha256=APP, source_before=before, source_unchanged=True))
        print(json.dumps({'export': kind, 'path': result['path']}), flush=True)
    finally:
        service.manager.close()

def compare(index, portable=False):
    from imaginery.snapshot import prepare_snapshot
    project = BASE / ('reopened/project' if portable else 'source')
    config = json.loads(CONFIG.read_text()); seconds = config['sample_times'][index]
    source = json.loads((project / 'project.json').read_text())
    snapshot = prepare_snapshot(source, project, time=seconds)
    prefix = 'portable-samples' if portable else 'samples'
    output = BASE / prefix / ('sample-%02d' % index)
    save(output / 'snapshot.json', snapshot)
    fingerprints = helper('qualify_character_refinement_v051.py').native_fingerprints(snapshot, project)
    save(output / 'native-fingerprints.json', fingerprints)
    if portable:
        original = json.loads((BASE / 'samples' / ('sample-%02d' % index) / 'native-fingerprints.json').read_text())
        report = {'passed': original == fingerprints, 'time_seconds': seconds,
                  'exact_native_meshes_and_materials': original == fingerprints, 'application_sha256': APP}
        save(output / 'result.json', report)
        assert report['passed'], 'Portable sample differs'
        print(json.dumps({'portable_sample': index, 'passed': True}), flush=True)
        return
    glb = json.loads((BASE / 'glb-export.json').read_text())['file']['path']
    coordinates = helper('consume_material_coordinates_v051.py')
    hair = helper('qualify_character_hair_v051.py')
    region = helper('qualify_region_extension_v051.py')
    rows = [{'time_seconds': seconds, 'snapshot': snapshot}]
    reports = dict(
        parent=coordinates.compare_glb(source, rows, project, glb, scope='parent_geometry_with_attachments'),
        attachments=hair.compare_attachments(source, rows, project, glb),
        support=region.compare_support(source, project, glb, config['support_entity_id']))
    if index == 0:
        reports['materials'] = hair.compare_card_materials(source, snapshot, project, glb)
    for name, report in reports.items():
        save(output / (name + '.json'), report)
    save(output / 'result.json', dict(passed=all(r['passed'] for r in reports.values()),
        checks={k: v['passed'] for k, v in reports.items()}, time_seconds=seconds, application_sha256=APP))
    assert all(r['passed'] for r in reports.values()), 'Independent decoded GLB differs'
    print(json.dumps({'glb_sample': index, 'passed': True}), flush=True)

def reopen():
    from imaginery.provenance import DependencyClosure
    archive = json.loads((BASE / 'bundle-export.json').read_text())['file']['path']
    project = BASE / 'reopened/project'
    report = helper('consume_asset_exports_v051.py').restore_archive(Path(archive), project)
    assert report['passed']
    save(BASE / 'reopened/archive.json', report)
    source = json.loads((project / 'project.json').read_text())
    closure = DependencyClosure(source, project).manifest()
    checks = [Path(row['path']).is_relative_to(project) for row in closure]
    speech = [sha(project / item['alignment_path']) == item['alignment_sha256'] and
              sha(project / item['path']) == item['sha256'] for item in source.get('media_assets', {}).values() if item.get('alignment_path')]
    assert all(checks) and speech and all(speech)
    save(BASE / 'reopened/result.json', dict(passed=True, application_sha256=APP, pid=os.getpid(),
        archive_members=len(report['members']), dependencies=closure, source=rec(project / 'project.json'),
        all_dependencies_internal=True, speech_references_exact=True))
    print(json.dumps({'portable_restore': True, 'members': len(report['members'])}), flush=True)

def main():
    from imaginery.provenance import implementation_hash
    assert implementation_hash() == APP
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=['capture', 'glb', 'bundle', 'compare', 'reopen', 'portable-compare'])
    parser.add_argument('--index', type=int, default=0)
    args = parser.parse_args()
    if args.phase == 'capture': capture()
    elif args.phase in ['glb', 'bundle']: export(args.phase)
    elif args.phase in ['compare', 'portable-compare']: compare(args.index, args.phase == 'portable-compare')
    elif args.phase == 'reopen': reopen()
    assert implementation_hash() == APP

if __name__ == '__main__':
    main()

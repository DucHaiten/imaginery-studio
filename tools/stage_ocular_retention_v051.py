"""Stage settled ocular evidence for the existing public retention archive.

Copy an existing support/rejected selection unchanged into a fresh destination,
then add explicitly named settled source trees. Unique content is copied once;
aliases are hardlinks only inside the fresh staging tree. Original evidence and
its historical manifests are never rewritten. No archive is created here.

Use retain_surface_domain_evidence.py roundtrip on the completed destination.
That helper and retain_native_diagnosis_evidence.py remain the public inventory,
archive, omission and restoration authorities. Do not stage live producers.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import traceback


HERE = Path(__file__).resolve()
PUBLIC_HELPER = HERE.with_name('retain_surface_domain_evidence.py')
GENERATED = ('final-selection.json', 'final-manifest.json', 'FINAL_RETENTION.md')


def load_public():
    spec = importlib.util.spec_from_file_location('_ocular_public_retention', PUBLIC_HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module.load_core()


def write_new(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(payload)


def same_inventory(first, second):
    # Absolute provenance paths are intentionally retained as part of identity.
    return first == second


def hardlinks_are_internal(root):
    paths = [p for p in root.rglob('*') if p.is_file()]
    counts = Counter((p.stat().st_dev, p.stat().st_ino) for p in paths)
    return all(p.stat().st_nlink == counts[(p.stat().st_dev, p.stat().st_ino)]
               for p in paths)


def named_sources(core, specifications):
    result, names = [], []
    for specification in specifications:
        if '=' not in specification:
            raise ValueError('A source must have the form relative-destination=source-directory')
        name, raw = specification.split('=', 1)
        name = core.safe_relative(name).as_posix()
        if name == 'existing-selection' or core.omitted_reason(name):
            raise ValueError('A source destination uses a reserved retention name: ' + name)
        if any(name == old or name.startswith(old + '/') or old.startswith(name + '/') for old in names):
            raise ValueError('Source destinations overlap: ' + name)
        names.append(name)
        result.append((name, core.root_path(raw)))
    return result


def stage(base, destination, specifications, scope):
    public, core = load_public()
    base = core.root_path(base)
    destination = Path(destination).absolute()
    core.root_path(destination.parent, must_exist=False)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Keep existing staging results and use a fresh destination')
    if destination.resolve().is_relative_to(base) or base.is_relative_to(destination.resolve()):
        raise ValueError('The fresh staging destination must be outside its existing selection')
    sources = named_sources(core, specifications)
    if not sources:
        raise ValueError('At least one settled producer or review source is required')
    all_roots = [('existing-selection', base), *sources]
    for name, root in sources:
        if root == base or root.is_relative_to(base) or base.is_relative_to(root):
            raise ValueError('A producer source must not overlap the existing selection: ' + name)
        if root.is_relative_to(destination.resolve()) or destination.resolve().is_relative_to(root):
            raise ValueError('A producer source must not overlap the new destination: ' + name)
        if (base / name).exists() or (base / name).is_symlink():
            raise FileExistsError('A producer destination already exists in the preserved selection: ' + name)
    reserved = {*GENERATED, 'retention-staging-tools'}
    for name in reserved:
        if (base / name).exists() or any(prefix == name or prefix.startswith(name + '/')
                                       for prefix, _ in sources):
            raise FileExistsError('Reserved staging record already exists: ' + name)
    if (base / core.MANIFEST_NAME).exists() or (base / 'retained-data').exists():
        raise ValueError('Use the unarchived immutable selection as the base')

    inventories = {name: core.inventory(root) for name, root in all_roots}
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=destination.name + '.staging-', dir=destination.parent))
    records, omissions, unique, groups = [], [], {}, []
    started = datetime.now(timezone.utc).isoformat()

    def copy_once(source, target, expected):
        target.parent.mkdir(parents=True, exist_ok=True)
        identity = expected['sha256']
        if identity in unique:
            previous = unique[identity]
            if previous.stat().st_size != expected['bytes']:
                raise ValueError('One content identity has inconsistent sizes')
            target.hardlink_to(previous)
        else:
            # Never link to a source outside the fresh staging directory.
            with source.open('rb') as original, target.open('xb') as output:
                shutil.copyfileobj(original, output, 1024 * 1024)
            if target.stat().st_size != expected['bytes'] or core.file_hash(target) != identity:
                raise ValueError('A source changed during copy: ' + str(source))
            unique[identity] = target

    try:
        for name, root in all_roots:
            files, omitted = inventories[name]
            prefix = '' if name == 'existing-selection' else name + '/'
            for row in files:
                relative = prefix + row['path']
                target = core.safe_path(temporary, relative)
                source = core.safe_path(root, row['path'])
                copy_once(source, target, row)
                records.append({'group': name, 'source': str(source), 'destination': relative,
                                'bytes': row['bytes'], 'sha256': row['sha256']})
            omissions.extend({'group': name, 'source_root': str(root), **row} for row in omitted)
            groups.append({'name': name, 'source_root': str(root), 'destination_prefix': prefix,
                           'files': len(files), 'bytes': sum(row['bytes'] for row in files),
                           'omissions': len(omitted)})

        # Freeze the actual staging and archive-consumer helper bytes as evidence.
        tool_rows = []
        for source in (HERE, PUBLIC_HELPER, public.CORE):
            relative = 'retention-staging-tools/' + source.name
            row = {'bytes': source.stat().st_size, 'sha256': core.file_hash(source)}
            copy_once(source, core.safe_path(temporary, relative), row)
            tool_rows.append({'source': str(source), 'destination': relative, **row})

        changed = [name for name, root in all_roots
                   if not same_inventory(inventories[name], core.inventory(root))]
        if changed:
            raise ValueError('Source inventories changed during staging: ' + ', '.join(changed))
        if not hardlinks_are_internal(temporary):
            raise ValueError('Staged hardlinks must all be internal aliases')
        for row in records:
            target = core.safe_path(temporary, row['destination'])
            if target.stat().st_size != row['bytes'] or core.file_hash(target) != row['sha256']:
                raise ValueError('A staged destination differs: ' + row['destination'])

        selection = {
            'schema': 'imaginery.ocular-final-retention-selection.v1',
            'started_utc': started, 'completed_utc': datetime.now(timezone.utc).isoformat(),
            'scope': scope, 'original_selection': str(base), 'final_destination': str(destination),
            'policy': public.POLICY, 'groups': groups, 'files': records,
            'omitted': omissions, 'retained_tools': tool_rows,
            'checks': {'source_inventories_unchanged': True, 'every_selected_byte_verified': True,
                       'only_internal_hardlinks': True, 'original_evidence_written': False,
                       'historical_manifests_rewritten': False},
            'selected_files': len(records), 'selected_logical_bytes': sum(row['bytes'] for row in records),
            'unique_objects_including_tools': len(unique),
            'unique_bytes_including_tools': sum(path.stat().st_size for path in unique.values()),
            'archive_created': False, 'qualification_reexecuted': False, 'product_accepted': False,
            'interpretation': 'Selection and exact byte preservation only. Every copied report keeps its original scope.'}
        write_new(temporary / GENERATED[0], core.json_bytes(selection))
        guide = (
            '# Final ocular evidence retention selection\n\n'
            'This fresh directory preserves the earlier support/rejected selection unchanged and adds '
            'the explicitly listed settled producer and review sources. The earlier root README and '
            'manifest remain historical records of that earlier selection.\n\n'
            'final-selection.json identifies every copied source, destination, size, SHA256 and omission. '
            'final-manifest.json identifies the complete staged tree except itself. All image, raw EXR, '
            'GLB, project/history and review bytes are copied unchanged. Equal content shares only '
            'internal hardlinks; no source file outside this directory is a backing link.\n\n'
            'The existing public retention policy excludes local history/workflow/receipt.key files '
            'and ordinary transient/runtime outputs. Every omission is recorded with the policy reason '
            'and available identity. Original source evidence and keys remain untouched.\n\n'
            'Run tools/retain_surface_domain_evidence.py roundtrip on this settled directory to pack, '
            'verify and restore using the existing exact-byte archive format. Staging creates no archive '
            'and assigns no new visual, animation, portable-project or product acceptance.\n')
        write_new(temporary / GENERATED[2], guide.encode('utf-8'))
        staged, staged_omitted = core.inventory(temporary)
        if staged_omitted:
            raise ValueError('The selected staging directory still contains omitted entries')
        final = {'schema': 'imaginery.ocular-final-staging-manifest.v1',
                 'files': {row['path']: {'sha256': row['sha256'], 'bytes': row['bytes']} for row in staged},
                 'excludes_itself': True, 'archive_created': False, 'product_accepted': False}
        write_new(temporary / GENERATED[1], core.json_bytes(final))
        if destination.exists() or destination.is_symlink():
            raise FileExistsError('Destination was created concurrently; staged evidence remains separate')
        temporary.rename(destination)
        return {'destination': str(destination), 'selected_files': len(records),
                'selected_logical_bytes': selection['selected_logical_bytes'],
                'unique_bytes_including_tools': selection['unique_bytes_including_tools'],
                'final_manifest': str(destination / GENERATED[1]),
                'final_manifest_sha256': core.file_hash(destination / GENERATED[1]),
                'archive_created': False, 'product_accepted': False}
    except Exception:
        failure = {'started_utc': started, 'failed_utc': datetime.now(timezone.utc).isoformat(),
                   'temporary_staging': str(temporary), 'destination': str(destination),
                   'traceback': traceback.format_exc(), 'archive_created': False, 'product_accepted': False}
        write_new(temporary / 'staging-failure.json', core.json_bytes(failure))
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True, help='Existing unarchived support/rejected selection')
    parser.add_argument('--destination', type=Path, required=True, help='Fresh settled staging directory')
    parser.add_argument('--source', action='append', default=[],
                        help='Explicit relative-destination=settled-source-directory; repeat for each source')
    parser.add_argument('--scope', required=True, help='Measured scope, preserving each report\'s original meaning')
    args = parser.parse_args(argv)
    print(json.dumps(stage(args.base, args.destination, args.source, args.scope), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

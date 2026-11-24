#!/usr/bin/env python3
"""Assemble exact direct evidence mappings after raw packing and verification.

Only a fresh disk output directory is written. This helper does not modify the
application, apply metadata, pack evidence, run consumers or publish anything.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

HOME = Path('/home/agent/imaginery-5e2d')
DISK = Path('/workspace/library-files/imaginery-task-5e2d')
PREFIX = 'evidence/progress20/'
APP = '26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c'
BASE = 'a3360a525353b00891a6d2c6f08073fb36c01880'
SMALL = 512 * 1024
CONTROL_LIMIT = 4 * 1024 * 1024
OBSERVATION = 'Small black gaps remain along the central forehead fringe in the front and elevated views.'
OLD = Path('/workspace/library-files/imaginery-task-565b/repo/evidence')
AUTHOR = OLD / 'portrait-surface-v051/current/author-final'
NORMAL = OLD / 'cloth-normal-v051/current/normal-final'


def need(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text())


def encoded(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode()


def write_new(path, value):
    path = Path(path)
    with path.open('xb') as stream:
        stream.write(encoded(value))


def safe_path(value):
    p = PurePosixPath(value)
    need(isinstance(value, str) and value and not p.is_absolute() and str(p) == value
         and '\\' not in value and ':' not in value
         and all(part not in ('', '.', '..') for part in value.split('/')), 'Unsafe repository path: ' + repr(value))
    return value


def file_record(source, target):
    source = Path(source).resolve(strict=True)
    before = source.stat()
    need(source.is_file(), 'Expected ordinary evidence file: ' + str(source))
    with source.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    after = source.stat()
    need((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
         == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns),
         'Source changed while hashing: ' + str(source))
    return {'source': str(source), 'path': safe_path(target), 'sha256': sha, 'bytes': before.st_size}


class Assembler:
    def __init__(self, args):
        self.args = args
        need(args.runs_stopped, 'The owner must attest all selected source writers remain stopped')
        self.output = args.output_dir.absolute()
        need(not self.output.exists(), 'Assembly output must be a fresh directory')
        need(self.output.resolve().is_relative_to((DISK / 'archive-build').resolve()),
             'Assembly outputs must remain under excluded DISK/archive-build')
        self.manifest = read(args.template)
        need(self.manifest['application_hash'] == APP and self.manifest['base_commit'] == BASE,
             'Unexpected manifest template basis')
        self.repo = Path(self.manifest['repo_root']).resolve(strict=True)
        self.manifest['publication_root'] = str(args.publication_root.absolute())
        self.inputs, self.by_source, self.by_inode, self.roles, self.aliases = {}, {}, {}, {}, []
        self.reference_rows, self.archive_only, self.parsed_docs = [], {}, {}
        self.alias_copies = {}
        compact_map = HOME / 'final-evidence/compact/direct-source-mapping.json'
        for row in read(compact_map)['files']:
            self.alias_copies[row['source_path']] = row
        self.portrait_numeric = args.portrait_numeric.absolute()
        self.portrait_review = args.portrait_review.absolute()

    def preferred(self, source):
        source = Path(source).absolute()
        routes = [
            (HOME / 'portrait', 'inputs/portrait/'),
            (HOME / 'prerequisites', 'inputs/prerequisites/'),
            (DISK / 'ram-evidence-offload/completed-prerequisites', 'inputs/prerequisites/'),
            (HOME / 'fixture-validation', 'inputs/fixture-validation/'),
            (DISK / 'ram-evidence-offload/completed-fixture-validation', 'inputs/fixture-validation/'),
            (HOME / 'final-evidence/compact', 'inputs/compact/'),
            (HOME / 'final-evidence', 'inputs/final-evidence/'),
            (HOME / 'publication-prep', 'tools/publication/'),
            (HOME / 'metadata-reconciliation', 'tools/metadata/'),
            (HOME / 'guard-preparation', 'tools/guard/'),
            (DISK / 'publication-overlay-preparation', 'tools/overlay/'),
            (DISK / 'portrait-delivery-final', 'inputs/portrait/delivery/'),
            (DISK / 'portrait-critical-pair', 'inputs/portrait/critical/'),
            (DISK / 'native-baselines', 'inputs/portrait/native-baselines/'),
            (OLD, 'inputs/retained/'),
        ]
        for root, prefix in routes:
            if source.is_relative_to(root):
                return PREFIX + prefix + source.relative_to(root).as_posix()
        if source.parent == HOME:
            return PREFIX + ('tools/execution/' if source.suffix == '.py' else 'inputs/execution/') + source.name
        if source.is_relative_to(DISK) and source.relative_to(DISK).parts[0].startswith('portrait-delivery-driver'):
            return PREFIX + 'inputs/portrait/drivers/' + source.relative_to(DISK).as_posix()
        suffix = hashlib.sha256(str(source).encode()).hexdigest()[:16]
        return PREFIX + 'inputs/referenced/' + suffix + '-' + source.name

    def add(self, source, target=None, role='direct_evidence', expected=None):
        original = Path(source).absolute()
        alias = self.alias_copies.get(str(original))
        if alias:
            retained = Path(alias['retained_path'])
            if retained.exists():
                source = retained
                expected = expected or alias
        source = Path(source).resolve(strict=True)
        need(source.is_file(), 'Direct source must be an ordinary file: ' + str(source))
        size = source.stat().st_size
        need(source.suffix.lower() not in ('.exr', '.zip', '.glb', '.ply', '.bin'),
             'Bulk source belongs in the sealed raw archive: ' + str(source))
        target = safe_path(target or self.preferred(original))
        info = source.stat(); inode = (info.st_dev, info.st_ino)
        existing = self.by_source.get(str(source)) or self.by_inode.get(inode)
        if existing:
            row = self.inputs[existing]
            need(row['bytes'] == size, 'Previously mapped source changed size: ' + str(source))
        else:
            row = file_record(source, target)
            need(target not in self.inputs, 'Two physical files request one repository destination: ' + target)
            self.inputs[target] = row
            self.by_source[str(source)] = target
            self.by_inode[inode] = target
            self.roles[target] = []
            existing = target
        if expected:
            if isinstance(expected.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', expected['sha256']):
                need(row['sha256'] == expected['sha256'], 'Referenced file SHA differs: ' + str(original))
            count = expected.get('bytes', expected.get('size'))
            if type(count) is int:
                need(row['bytes'] == count, 'Referenced file byte count differs: ' + str(original))
        if role not in self.roles[existing]:
            self.roles[existing].append(role)
        self.by_source[str(original)] = existing
        if str(original) != row['source'] or target != existing:
            self.aliases.append({'requested_source': str(original), 'requested_repository_path': target,
                'retained_repository_path': existing, 'materialized_source': row['source'],
                'sha256': row['sha256'], 'bytes': row['bytes'], 'reason': 'one mapping per physical source or verified compact copy'})
        return existing

    def document(self, source, target=None, role='direct_json', expected=None):
        target = self.add(source, target, role, expected)
        row = self.inputs[target]
        need(row['bytes'] <= CONTROL_LIMIT, 'Control document exceeds the lightweight parsing limit: ' + row['source'])
        data = read(row['source'])
        self.parsed_docs[target] = data
        return target, data

    def note_archive(self, source, reason, expected=None):
        path = Path(source).absolute()
        row = {'source': str(path), 'reason': reason}
        if path.exists() and path.is_file():
            row['bytes'] = path.stat().st_size
        if expected and isinstance(expected.get('sha256'), str):
            row['source_record_sha256'] = expected['sha256']
        self.archive_only.setdefault(str(path), row)

    def add_light(self, source, role, target=None, required=False):
        source = Path(source)
        if not source.is_file():
            need(not required, 'Required compact source missing: ' + str(source))
            self.note_archive(source, 'Original path is preserved inside a retained lossless archive')
            return None
        if source.suffix.lower() == '.png' or (source.stat().st_size <= SMALL and source.suffix.lower() in ('.json', '.py', '.md', '.txt', '.log')):
            return self.add(source, target, role)
        self.note_archive(source, 'Bulk or noncompact input remains in complete raw archive')
        return None

    def references(self, data, document_source, role):
        document_source = Path(document_source)
        def visit(value):
            if isinstance(value, dict):
                p = value.get('path')
                if isinstance(p, str) and (Path(p).is_absolute() or p.lower().endswith('.png')):
                    source = Path(p)
                    if not source.is_absolute():
                        if document_source.name == 'host-visual-review.json' and 'ink' in str(document_source):
                            source = HOME / 'prerequisites/ink-fresh' / source
                        else:
                            source = document_source.parent / source
                    if source.exists() and source.is_file():
                        if source.suffix.lower() == '.png' or (source.suffix.lower() in ('.json', '.py') and source.stat().st_size <= SMALL):
                            mapped = self.add(source, role=role, expected=value)
                            self.reference_rows.append({'document_source': str(document_source), 'original_reference': p,
                                'source': str(source), 'repository_path': mapped, 'sha256': self.inputs[mapped]['sha256']})
                        else:
                            self.note_archive(source, 'Referenced payload retained by complete archive; exact original reference is unchanged', value)
                    elif str(source.absolute()) in self.alias_copies:
                        mapped = self.add(source, role=role, expected=value)
                        self.reference_rows.append({'document_source': str(document_source), 'original_reference': p,
                            'source': str(source), 'repository_path': mapped, 'sha256': self.inputs[mapped]['sha256']})
                    else:
                        self.note_archive(source, 'Historical source path moved into a preserved lossless archive; original review is unchanged', value)
                for nested in value.values():
                    if isinstance(nested, (dict, list)):
                        visit(nested)
            elif isinstance(value, list):
                for nested in value:
                    visit(nested)
        visit(data)

    def collect(self):
        # Preserve the established repository proof paths while replacing only
        # the two explicitly pending source bindings in the example manifest.
        for original in self.manifest['direct_inputs']:
            item = dict(original)
            if item['path'] == PREFIX + 'inputs/portrait/current.json':
                item = {'source': str(self.portrait_numeric), 'path': item['path']}
            elif item['path'] == PREFIX + 'inputs/portrait/host-final-review.json':
                item = {'source': str(self.portrait_review), 'path': item['path']}
            self.document(item['source'], item['path'], 'original_numeric_or_actual_review', item)
        numeric = read(self.portrait_numeric); review = read(self.portrait_review)
        need(numeric.get('implementation_hash') == APP and numeric.get('passed') is True
             and len(numeric.get('results', {})) == 5 and all(x is True for x in numeric['results'].values()),
             'Final portrait numeric source has not closed all five original exits')
        need(review.get('application_sha256') == APP and review.get('passed') is True
             and len(review.get('images', [])) == 10, 'Actual final portrait review is incomplete')
        need(OBSERVATION in json.dumps(review, ensure_ascii=False), 'Exact observed hair frontier is missing')
        need(all(x.get('application_sha256') == APP and x.get('directly_viewed_original_png') is True
                 for x in review['images']), 'Final portrait image list contains an unreviewed or different-basis image')
        for claim in ('full_P2_complete', 'product_accepted', 'full_character_accepted'):
            need(numeric.get(claim) is False and review.get(claim) is False, 'Unbounded portrait acceptance claim: ' + claim)

        compact = HOME / 'final-evidence/compact'
        for path in sorted(compact.rglob('*')):
            if path.is_file():
                self.add(path, role='complete_compact_evidence_subtree')
        for path in sorted((HOME / 'final-evidence').rglob('*')):
            if path.is_file() and not path.is_relative_to(compact) and 'inherited-unpublished-metadata' not in path.parts:
                self.add_light(path, 'current_numeric_recovery_and_relocation_receipts')
        for path in sorted(AUTHOR.glob('*.json')):
            self.add_light(path, 'original_author_final_json')
        for path in sorted(NORMAL.glob('*.json')):
            self.add_light(path, 'original_cloth_normal_consumer_reports')
        cloth = HOME / 'prerequisites/cloth-fresh'
        for name in ('contract.json', 'coarse-charts.json', 'fine-charts.json', 'refinement-retention.json',
                     'portable-reopen-summary.json', 'independent-glb.json', 'embedded-materials.json',
                     'portable-bundle-verification.json', 'diagnosis/prepare-summary.json',
                     'diagnosis/repair-summary.json', 'diagnosis/host-review.json'):
            self.add_light(cloth / name, 'original_cloth_exit_and_consumer_inputs', required=True)

        # Record every finite original and portable sample result/fingerprint,
        # all consumer receipts and every executed driver invocation. Snapshot
        # JSON, exported GLB data and EXRs stay in the raw archive.
        delivery = DISK / 'portrait-delivery-final'
        for path in sorted(delivery.glob('*.json')):
            self.add_light(path, 'portrait_delivery_reports')
        for sub in ('samples', 'portable-samples'):
            for number in range(6):
                folder = delivery / sub / ('sample-%02d' % number)
                for name in ('native-fingerprints.json', 'preparation.json'):
                    self.add_light(folder / name, 'six_original_and_portable_sample_inputs', required=True)
                if sub == 'portable-samples':
                    self.add_light(folder / 'result.json', 'six_portable_sample_results', required=True)
        for path in sorted((delivery / 'v4-invocations').glob('*.json')):
            self.add_light(path, 'executed_delivery_invocations', required=True)
        for path in sorted((delivery / 'reopened').glob('*.json')):
            self.add_light(path, 'portable_reopen_reports')
        for folder in sorted(DISK.glob('portrait-delivery-driver*')):
            for path in sorted(folder.iterdir()):
                if path.is_file():
                    self.add_light(path, 'all_failed_and_completed_delivery_driver_records')
        critical = DISK / 'portrait-critical-pair'
        for path in sorted(critical.glob('*.json')):
            self.add_light(path, 'critical_pair_contract_comparison_and_drivers', required=True)
        for side in ('original', 'portable'):
            folder = critical / side / 'front-critical'
            for name in ('compiled-input-manifest.json', 'immutable-input-sharing.json', 'native-process.json',
                         'prepare.json', 'receipt.json', 'settings.json', 'native/frame.json', 'native/frame.png'):
                self.add_light(folder / name, 'critical_pair_actual_images_and_execution_inputs', required=True)
            for path in sorted((critical / side).glob('*.json')):
                self.add_light(path, 'critical_pair_result_and_prepare_process')

        # Runtime sources are exact existing repository inputs. External
        # orchestration and publication helpers use only the evidence namespace.
        basis = read(self.manifest['code_basis']['source'])
        need(basis['implementation_hash'] == APP, 'Final code-basis manifest differs')
        for item in basis['implementation_files']:
            self.add(self.repo / item['path'], item['path'], 'frozen_implementation_source', item)
        inventory = read(HOME / 'publication-prep/overlay-inventory.json')
        need(len(inventory['code_deltas']) == 31, 'Frozen code delta inventory changed')
        for item in inventory['code_deltas']:
            self.add(self.repo / item['path'], item['path'], 'frozen_implementation_or_regression_delta', item)
        for name in ('qualify_p1_ordinary_room_v051.py', 'qualify_ink_surface_v051.py',
                     'qualify_cloth_surface_v051.py', 'qualify_cloth_normals_v051.py',
                     'qualify_retained_portrait_surface_v051.py', 'qualify_region_extension_v051.py',
                     'development_guard.py'):
            self.add(self.repo / 'tools' / name, 'tools/' + name, 'unchanged_original_public_harness')
        self.add(self.repo / 'examples/structured_assets/surface_survey_compass.json',
                 'examples/structured_assets/surface_survey_compass.json', 'exact_upstream_regression_fixture')
        for path in sorted(HOME.glob('*.py')):
            self.add(path, role='all_retained_root_harness_versions')
        for folder in sorted((HOME / 'prerequisites').iterdir()):
            if folder.is_dir():
                for path in sorted(folder.glob('*.py')):
                    self.add(path, PREFIX + 'tools/prerequisites/' + folder.name + '/' + path.name,
                             'prerequisite_driver_and_resource_recovery_helpers')
        helpers = [HOME / 'publication-prep', HOME / 'metadata-reconciliation', HOME / 'guard-preparation',
                   DISK / 'publication-overlay-preparation']
        for folder in helpers:
            for path in sorted(folder.iterdir()):
                if path.is_file() and path.suffix.lower() in ('.py', '.md', '.txt'):
                    self.add(path, role='archive_metadata_and_guard_helper_sources')
        self.add(Path(__file__), PREFIX + 'tools/publication/assemble_final_manifest.py',
                 'final_manifest_assembler_executed_source')
        for path in (DISK / 'publication-overlay-preparation/builder-inputs.json',
                     DISK / 'publication-overlay-preparation/preparation-receipt.json',
                     DISK / 'publication-overlay-preparation/fixtures-a/fixture-result.json',
                     HOME / 'guard-preparation/guard-preparation-audit.json',
                     HOME / 'guard-preparation/upstream-gitattributes'):
            self.add(path, role='publication_helper_pinned_inputs_and_static_validation')

        # Only existing proof/review documents are traversed. There is no
        # unbounded recursive crawl through application/source JSON references.
        proof_documents = [(row['source'], data) for path, data in self.parsed_docs.items()
                           for row in [self.inputs[path]]]
        for source, data in proof_documents:
            self.references(data, source, 'direct_referenced_numeric_and_actual_review_inputs')
        for path in (cloth / 'host-final-review.json', HOME / 'final-evidence/compact/ink/host-visual-review.json',
                     self.portrait_review, HOME / 'final-evidence/cloth-normal-actual-visual-review.json'):
            self.references(read(path), path, 'all_final_review_images_and_bound_receipts')
        for source, target in self.args.extra_input:
            self.add(source, target, 'owner_declared_extra_direct_input')

        for task_id, proof in self.manifest['proofs'].items():
            numeric_source = self.portrait_numeric if task_id == 'P2-PORTRAIT-SURFACE-01' else Path(proof['numeric_path'])
            proof['numeric_path'] = self.add(numeric_source, role='registered_original_numeric_proof')
            reviews = [self.portrait_review] if task_id == 'P2-PORTRAIT-SURFACE-01' else proof['review_paths']
            proof['review_paths'] = [self.add(p, role='registered_actual_review') for p in reviews]
        self.manifest['next_task'] = {'selection_review_path': self.add(self.portrait_review, role='next_task_observation_source'),
                                      'selection_observation': OBSERVATION}
        portraits = {row['view_id']: row for row in review['images']}
        readme = [(portraits['current-baseline-front']['path'], 'Retained portrait before the bounded torso extension'),
                  (portraits['current-after-front']['path'], 'Retained portrait after the bounded torso extension'),
                  (NORMAL / 'baseline-edge-A/native/frame.png', 'Retained cloth edge before the owned normal repair'),
                  (NORMAL / 'edge-A/native/frame.png', 'Retained cloth edge after the owned normal repair')]
        self.manifest['readme_images'] = [{'path': self.add(path, role='actual_readme_before_after_image'), 'alt': alt}
                                          for path, alt in readme]
        self.manifest['compact_repo_input_budget_bytes'] = 8 * 1024 * 1024

    def assemble(self):
        self.collect()
        index_path = self.args.archive_index.resolve(strict=True)
        verification_path = self.args.archive_verification.resolve(strict=True)
        need(index_path.is_relative_to(DISK / 'archive-build') and verification_path.is_relative_to(DISK / 'archive-build'),
             'Final archive index and verification must stay outside every selected raw source root')
        index_record = file_record(index_path, PREFIX + 'archive/index.json')
        verification_record = file_record(verification_path, PREFIX + 'archive-verification.json')
        index = read(index_path); verification = read(verification_path)
        need(index.get('schema') == 'imaginery.multipart-zip.v1' and index.get('parts'), 'Invalid final archive index')
        need((verification.get('verified') is True or verification.get('passed') is True)
             and verification.get('all_part_bytes_verified') is True and verification.get('all_payload_bytes_verified') is True,
             'The complete original stream verifier receipt is required')
        need(verification.get('index', {}).get('sha256') == index_record['sha256']
             and verification.get('manifest_sha256') == index['manifest_sha256'], 'Archive verification binding differs')
        need(verification_path.parent != index_path.parent, 'Verification must remain outside the strict multipart directory')
        self.manifest['archive'] = {'index': index_record, 'verification': verification_record,
            'parts_source_directory': str(index_path.parent), 'parts_repository_directory': PREFIX + 'archive'}
        source_map = {'schema': 'imaginery.progress20-direct-source-map.v1', 'application_hash': APP,
            'scope': 'Exact source mappings for direct review and guard inputs. Original JSON contents and absolute historical references are unchanged.',
            'entries': [{**self.inputs[path], 'roles': self.roles[path]} for path in sorted(self.inputs)],
            'verified_compact_copy_and_physical_aliases': self.aliases,
            'review_and_numeric_reference_mappings': self.reference_rows,
            'archive_only_references': [self.archive_only[p] for p in sorted(self.archive_only)],
            'full_P2_complete': False, 'product_accepted': False,
            'native_consumers_or_archive_verifier_executed_by_this_helper': False}
        self.output.mkdir(parents=True, exist_ok=False)
        source_map_path = self.output / 'direct-source-map.json'
        write_new(source_map_path, source_map)
        self.add(source_map_path, PREFIX + 'direct-source-map.json', 'acyclic_direct_reference_map')
        self.manifest['direct_inputs'] = [self.inputs[path] for path in sorted(self.inputs)]
        manifest_path = self.output / 'manifest.json'
        write_new(manifest_path, self.manifest)
        unique_sources = [Path(row['source']).resolve() for row in self.inputs.values()]
        need(len(unique_sources) == len(set(unique_sources)), 'One physical source has multiple direct mappings')
        report = {'schema': 'imaginery.progress20-manifest-assembly-report.v1',
            'created_at_utc': datetime.now(timezone.utc).isoformat(), 'application_hash': APP, 'base_commit': BASE,
            'manifest': file_record(manifest_path, 'manifest.json'), 'direct_source_map': file_record(source_map_path, 'direct-source-map.json'),
            'direct_input_count': len(self.inputs), 'direct_input_bytes': sum(row['bytes'] for row in self.inputs.values()),
            'direct_review_image_count': sum(Path(row['source']).suffix.lower() == '.png' for row in self.inputs.values()),
            'direct_review_image_bytes': sum(row['bytes'] for row in self.inputs.values() if Path(row['source']).suffix.lower() == '.png'),
            'role_counts': dict(Counter(role for roles in self.roles.values() for role in roles)),
            'archive_only_reference_count': len(self.archive_only), 'physical_alias_count': len(self.aliases),
            'optional_compact_copy_budget_in_isolated_ram_repo_bytes': 8 * 1024 * 1024,
            'all_direct_inputs_staged_on_disk_by_reconciler': True,
            'archive_parts_rehashed_by_this_helper': False, 'archive_verification_receipt': verification_record,
            'metadata_applied': False, 'application_modified': False, 'remote_mutations': False,
            'source_freeze_boundary': 'All selected sources remain stopped. Only these acyclic manifest/report/source-map outputs are written under excluded archive-build. Later uploads use excluded publication-upload-receipts.',
            'reconcile_argv': [sys.executable, str(HOME / 'metadata-reconciliation/reconcile_progress20.py'),
                '--manifest', str(manifest_path), '--report', str(self.output / 'metadata-plan.json')],
            'all_original_exit_values_validated_by': 'The unchanged reconciliation generator validates all 30 original exit names and true values when the owner executes it.'}
        write_new(self.output / 'assembly-report.json', report)
        return report


def main():
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs-stopped', action='store_true', required=True)
    parser.add_argument('--template', type=Path, default=HOME / 'metadata-reconciliation/manifest.example.json')
    parser.add_argument('--portrait-numeric', type=Path, default=HOME / 'final-evidence/portrait-current.json')
    parser.add_argument('--portrait-review', type=Path, default=HOME / 'portrait/independent-visual-review-final.json')
    parser.add_argument('--archive-index', type=Path, required=True)
    parser.add_argument('--archive-verification', type=Path, required=True)
    parser.add_argument('--publication-root', type=Path, default=DISK / 'publication-files')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--extra-input', nargs=2, action='append', default=[], metavar=('SOURCE', 'REPOSITORY_PATH'))
    args = parser.parse_args()
    result = Assembler(args).assemble()
    print(json.dumps({key: value for key, value in result.items() if key not in ('role_counts', 'reconcile_argv')}, indent=2))


if __name__ == '__main__':
    main()

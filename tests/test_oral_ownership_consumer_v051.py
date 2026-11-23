"""Actual PLY ownership checks and a separately retained correction wrapper."""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import struct

import numpy as np
import pytest

from imaginery.snapshot import prepare_snapshot
from test_oral_region_v051 import oral_scene

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('independent_oral_ownership', ROOT / 'tools/consume_oral_ownership_v051.py')
consumer = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(consumer)
TIMES = (0., .17, .43, .7, .91, 1.3, 1.69, 2.)


@pytest.fixture(scope='module')
def observed(tmp_path_factory):
    parent = tmp_path_factory.mktemp('oral-ownership')
    root = parent / 'project'
    service, _, source, _ = oral_scene(root, skin_transfer='source_total_fraction')
    try:
        samples = [{'time_seconds': t, 'snapshot': prepare_snapshot(source, root, time=t)} for t in TIMES]
    finally:
        service.manager.close()
    return {'parent': parent, 'root': root, 'source': source, 'samples': samples}


def test_actual_native_corners_follow_separate_position_and_normal_ownership(observed):
    report = consumer.compare_ownership(observed['source'], observed['samples'], observed['root'])
    assert report['passed'], report
    assert all(report['checks'].values())
    assert report['ownership']['normal_protected_source_vertices'] > 0
    assert report['ownership']['position_protected_source_vertices'] > 0
    assert report['ownership']['old_position_mask_inside_canonical_normal_support'] > 0
    assert any(row['changed_old_position_mask_normal_vertices'] for row in report['samples'])
    assert not report['regenerated_native_artifacts']
    assert not report['visual_acceptance_claimed']
    assert all(row['source_protected_normal_component_max'] == 0 for row in report['samples'])


def _change_one_ply_normal(path, destination, vertex, value):
    payload = bytearray(path.read_bytes())
    end = payload.index(b'end_header\n') + len(b'end_header\n')
    lines = payload[:end].decode('ascii').splitlines()
    assert 'format binary_little_endian 1.0' in lines
    vertex_properties = []; in_vertices = False
    for line in lines:
        fields = line.split()
        if fields[:1] == ['element']:
            in_vertices = fields[1] == 'vertex'
        elif in_vertices and fields[:1] == ['property']:
            assert fields[1] in ('float', 'float32')
            vertex_properties.append(fields[2])
    stride = len(vertex_properties) * 4
    for name, component in zip(('nx', 'ny', 'nz'), value):
        offset = end + vertex * stride + vertex_properties.index(name) * 4
        struct.pack_into('<f', payload, offset, float(component))
    destination.write_bytes(payload)


def test_single_duplicated_protected_corner_normal_mutation_is_observed(observed):
    source, root = observed['source'], observed['root']
    actor = next(iter(source['actors'].values())); oral = actor['oral_region']
    observed_dependencies = {}
    data = consumer._arrays(actor['facial_composition']['deformation'], root, observed_dependencies)
    support = consumer._arrays(oral['support'], root, observed_dependencies)
    _, _, target_support = consumer._canonical_normals(actor, data)
    protected = np.r_[(support['jaw_fraction'] == 0) & ~target_support.any(0)[:oral['old_vertex_count']],
                      np.zeros(len(data['rest']) - oral['old_vertex_count'], dtype=bool)]
    samples = copy.deepcopy(observed['samples']); snapshot = samples[2]['snapshot']
    entity = next(row for row in snapshot['entities'] if row['id'] == actor['entity_id'])
    chosen = None
    for part in consumer.face._parts(entity):
        mapping = np.asarray(part['actor_surface']['rest_vertex_indices'])
        values, counts = np.unique(mapping, return_counts=True)
        candidates = values[(counts > 1) & protected[values]]
        if len(candidates):
            source_vertex = int(candidates[0]); copies = np.flatnonzero(mapping == source_vertex)
            chosen = part, source_vertex, copies; break
    assert chosen is not None
    part, source_vertex, copies = chosen
    original_path = root / part['path']; original_bytes = original_path.read_bytes()
    positions, faces, normals, _ = consumer.face._native_arrays(part, root)
    altered = normals[copies[0]].astype(float) + [.17, -.11, .08]
    altered /= np.linalg.norm(altered)
    destination = root / 'mutated-single-protected-normal.ply'
    _change_one_ply_normal(original_path, destination, int(copies[0]), altered)
    part['path'] = destination.name
    for name in ('sha256', 'artifact_sha256'):
        if name in part:
            part[name] = consumer.face._sha(destination)
    new_positions, new_faces, new_normals, _ = consumer.face._native_arrays(part, root)
    assert np.array_equal(positions, new_positions) and np.array_equal(faces, new_faces)
    assert np.count_nonzero(np.any(normals != new_normals, axis=1)) == 1
    assert np.array_equal(normals[copies[1:]], new_normals[copies[1:]])
    report = consumer.compare_ownership(source, samples, root)
    assert not report['passed']
    assert report['checks']['canonical_basis_identity']
    assert report['checks']['protected_positions_exact']
    assert report['checks']['source_only_protected_normals_exact']
    assert not report['checks']['protected_normals_exact']
    assert not report['checks']['every_native_normal_matches_declared_source']
    assert source_vertex in report['samples'][2]['changes_outside_current_canonical_support']
    assert original_path.read_bytes() == original_bytes


@pytest.mark.parametrize('another_original_failure', [False, True])
def test_later_correction_preserves_original_summary_and_other_predicates(observed, tmp_path, another_original_failure):
    parent = tmp_path / 'parent'; shutil.copytree(observed['root'], parent / 'project')
    shutil.copytree(observed['root'], parent / 'portable-project')
    def retain(name, value):
        path = parent / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + '\n')
    # This is a wrapper fixture over real observed native PLYs, not a claim
    # that this synthetic metadata is an actual production qualification.
    qualifier = parent / 'qualification-source.py'; qualifier.write_text('# Synthetic wrapper test provenance\n')
    identity = consumer.face._sha(qualifier)
    implementation = 'synthetic-wrapper-fixture'
    original = {'passed': False, 'implementation_hash': implementation, 'script_sha256': identity,
                'checks': {'native_protected_positions': True, 'native_protected_normals': False,
                           'independent_oral': not another_original_failure}}
    retain('summary.json', original)
    retain('authored-source.json', observed['source'])
    retain('clock.json', {'sample_times_seconds': list(TIMES)})
    retain('contract.json', {'implementation_hash': implementation, 'script': {'sha256': identity}})
    retain('qualification-code/basis.json', {'implementation_hash': implementation, 'inputs': []})
    retain('sample-measurements.json', [{'time_seconds': t, 'protected_normal_component_max': .02} for t in TIMES])
    for i, row in enumerate(observed['samples']):
        retain(f'sample-{i}-snapshot.json', row['snapshot'])
    for label in (*consumer.NATIVE_STILLS, *consumer.PORTABLE_STILLS):
        retain(label + '-source.json', observed['source'])
        retain(label + '-snapshot.json', observed['samples'][2]['snapshot'])
    before = {path.relative_to(parent).as_posix(): consumer.face._sha(path) for path in parent.rglob('*') if path.is_file()}
    result = consumer.retain_correction(parent, tmp_path / 'correction')
    after = {path.relative_to(parent).as_posix(): consumer.face._sha(path) for path in parent.rglob('*') if path.is_file()}
    assert before == after
    assert result['original_summary']['value'] == original
    assert result['replacement']['passed']
    assert all(result['replacement']['native_still_checks'].values())
    assert all(result['replacement']['portable_still_checks'].values())
    assert result['passed'] is (not another_original_failure)
    assert result['other_original_failed_checks'] == (['independent_oral'] if another_original_failure else [])
    assert json.loads((tmp_path / 'correction/correction-summary.json').read_text()) == result


def _follow_on_fixture(observed, tmp_path, *, another_failure=False, relocate=False):
    """Synthetic wrapper metadata around real PLYs; no video/audio quality claim."""
    parent, continuation = tmp_path / 'aborted-parent', tmp_path / 'follow-on'
    shutil.copytree(observed['root'], parent / 'project')
    shutil.copytree(observed['root'], continuation / 'portable-project')
    def retain(root, name, value):
        path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + '\n')
    implementation = 'synthetic-follow-on-fixture'
    qualifier = parent / 'qualification-source.py'; qualifier.write_text('# Original wrapper fixture\n')
    script = continuation / 'continuation-source.py'; script.write_text('# Separate follow-on wrapper fixture\n')
    identity = consumer.face._sha(qualifier)
    clock = {'sample_times_seconds': list(TIMES), 'video_frame_count': len(TIMES)}
    retain(parent, 'contract.json', {'implementation_hash': implementation, 'script': {'sha256': identity}})
    retain(parent, 'qualification-code/basis.json', {'implementation_hash': implementation, 'inputs': []})
    retain(parent, 'authored-source.json', observed['source'])
    retain(parent, 'clock.json', clock)
    retain(parent, 'sample-measurements.json', [{'time_seconds': t, 'protected_normal_component_max': .02} for t in TIMES])
    retain(parent, 'runner-result.json', {'exit_code': 1, 'implementation_hash': implementation})
    # The wrapper binds byte identity; independent media decoders remain the
    # continuation's responsibility. These bytes are explicitly fixture data.
    video = parent / 'native-continuous.mp4'; video.write_bytes(b'synthetic completed video identity')
    audio = parent / 'public-speech.wav'; audio.write_bytes(b'synthetic retained speech identity')
    source_audio = parent / 'project' / 'public-fixture.wav'; shutil.copy2(audio, source_audio)
    retain(parent, 'video-export.json', {'status': 'completed', 'output_path': str(video),
        'frame_count': len(TIMES), 'completed_frames': len(TIMES)})
    retain(parent, 'public-speech-to-face.json', {'speech': {'path': str(source_audio), 'sha256': consumer.face._sha(audio)}})
    retain(parent, 'consumers.json', {name: {'passed': True} for name in ('geometry', 'material', 'oral')})
    for i, row in enumerate(observed['samples']):
        retain(parent, f'sample-{i}-snapshot.json', row['snapshot'])
    for label in consumer.NATIVE_STILLS:
        retain(parent, label + '-source.json', observed['source'])
        retain(parent, label + '-snapshot.json', observed['samples'][2]['snapshot'])
    portable_source = copy.deepcopy(observed['source'])
    portable_snapshot = copy.deepcopy(observed['samples'][2]['snapshot'])
    if relocate:
        project = continuation / 'portable-project'
        def relocated(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == 'path':
                        original = project / item; relative = 'relocated/' + item
                        destination = project / relative; destination.parent.mkdir(parents=True, exist_ok=True)
                        if not destination.exists(): shutil.copy2(original, destination)
                        value[key] = relative
                    else: relocated(item)
            elif isinstance(value, list):
                for item in value: relocated(item)
        # Move all identity-bearing actor/entity/material dependencies and the
        # actual PLY packet paths; other project history is not an input here.
        for value in (portable_source['actors'], portable_source['entities'], portable_source['materials'],
                      portable_snapshot['actors'], portable_snapshot['entities'], portable_snapshot['materials']):
            relocated(value)
    for label in consumer.PORTABLE_STILLS:
        retain(continuation, label + '-source.json', portable_source)
        retain(continuation, label + '-snapshot.json', portable_snapshot)
    checks = {name: True for name in consumer.FOLLOW_ON_CHECKS | consumer.FOLLOW_ON_ADDITIONAL_CHECKS}
    checks.update(native_protected_normals=False, portable_oral=not another_failure)
    portable = {'implementation_hash': implementation, 'clock': clock,
        'consumers': {name: {'passed': not another_failure if name == 'oral' else True}
                      for name in ('geometry', 'material', 'oral')}}
    retain(continuation, 'portable-result.json', portable)
    names = ['contract.json', 'authored-source.json', 'clock.json', 'sample-measurements.json',
        'video-export.json', 'consumers.json', 'public-speech.wav', 'runner-result.json',
        'public-speech-to-face.json', 'qualification-source.py', 'qualification-code/basis.json', video.name]
    names += [f'sample-{i}-snapshot.json' for i in range(len(TIMES))]
    names += [label + suffix for label in consumer.NATIVE_STILLS for suffix in ('-source.json', '-snapshot.json')]
    summary = {'schema': consumer.FOLLOW_ON_SCHEMA, 'scope': 'post_video_follow_on',
        'parent_attempt': str(parent), 'parent_inputs': {name: consumer._record(parent / name) for name in names},
        'script_sha256': consumer.face._sha(script), 'parent_qualifier_sha256': identity,
        'implementation_hash': implementation, 'passed': False, 'checks': checks, 'clock': clock,
        'original_parent_summary_absent': True, 'native_video_rendered_in_this_run': False}
    retain(continuation, 'contract.json', {'schema': 'imaginery.oral-post-video-follow-on-contract.v051',
        'scope': 'post_video_follow_on', 'parent_attempt': str(parent), 'implementation_hash': implementation,
        'script': consumer._record(script), 'parent_inputs': summary['parent_inputs'],
        'parent_qualifier_sha256': identity, 'original_parent_summary_absent': True, 'native_video_rendered_in_this_run': False})
    retain(continuation, 'parent-inventory.json', {'parent_attempt': str(parent), 'summary_absent': True,
        'files': {p.relative_to(parent).as_posix(): consumer._record(p) for p in parent.rglob('*') if p.is_file()}})
    retain(continuation, 'summary.json', summary)
    return parent, continuation, summary


@pytest.mark.parametrize('another_failure', [False, True])
def test_post_video_follow_on_preserves_absent_original_summary_and_other_failures(observed, tmp_path, another_failure):
    parent, continuation, summary = _follow_on_fixture(observed, tmp_path, another_failure=another_failure, relocate=True)
    before = {str(path): consumer.face._sha(path) for root in (parent, continuation)
              for path in root.rglob('*') if path.is_file()}
    result = consumer.retain_correction(parent, tmp_path / 'correction', continuation)
    after = {str(path): consumer.face._sha(path) for root in (parent, continuation)
             for path in root.rglob('*') if path.is_file()}
    assert before == after and not (parent / 'summary.json').exists()
    assert result['original_summary'] == {'path': str(parent / 'summary.json'), 'present': False}
    assert result['original_runtime_outcome']['value']['exit_code'] == 1
    assert result['continuation_summary']['value'] == summary
    assert result['replacement_applies_to'] == 'continuation_summary.checks.native_protected_normals'
    assert result['replacement']['passed']
    assert result['passed'] is (not another_failure)
    assert result['other_continuation_failed_checks'] == (['portable_oral'] if another_failure else [])
    lineage = result['portable_parent_content_identity']
    assert all(value == lineage['original'] for value in lineage['portable'].values())
    assert json.loads((tmp_path / 'correction/correction-summary.json').read_text()) == result


@pytest.mark.parametrize('name', ['public-speech.wav', 'native-continuous.mp4'])
def test_post_video_follow_on_rejects_changed_original_media(observed, tmp_path, name):
    parent, continuation, _ = _follow_on_fixture(observed, tmp_path)
    path = parent / name; path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='exact original bytes'):
        consumer.retain_correction(parent, tmp_path / 'correction', continuation)
    assert not (parent / 'summary.json').exists() and not (tmp_path / 'correction').exists()


@pytest.mark.parametrize('change', ['runner', 'summary'])
def test_post_video_follow_on_cannot_relabel_the_original_runtime_failure(observed, tmp_path, change):
    parent, continuation, summary = _follow_on_fixture(observed, tmp_path)
    if change == 'runner':
        path = parent / 'runner-result.json'; runner = json.loads(path.read_text()); runner['exit_code'] = 0
        path.write_text(json.dumps(runner))
        summary['parent_inputs']['runner-result.json'] = consumer._record(path)
        (continuation / 'summary.json').write_text(json.dumps(summary))
        for filename in ('contract.json', 'parent-inventory.json'):
            path = continuation / filename; value = json.loads(path.read_text())
            value['parent_inputs' if filename == 'contract.json' else 'files']['runner-result.json'] = summary['parent_inputs']['runner-result.json']
            path.write_text(json.dumps(value))
    else:
        (parent / 'summary.json').write_text(json.dumps(summary))
    with pytest.raises(ValueError, match='failed runtime outcome|original summary must remain absent'):
        consumer.retain_correction(parent, tmp_path / 'correction', continuation)
    assert not (tmp_path / 'correction').exists()


def test_post_video_follow_on_requires_every_original_predicate(observed, tmp_path):
    parent, continuation, summary = _follow_on_fixture(observed, tmp_path)
    summary['passed'] = True; del summary['checks']['portable_material']
    (continuation / 'summary.json').write_text(json.dumps(summary))
    with pytest.raises(ValueError, match='omits a required qualification predicate'):
        consumer.retain_correction(parent, tmp_path / 'correction', continuation)


def test_portable_ownership_cannot_use_a_different_self_consistent_source(observed, tmp_path):
    parent, continuation, _ = _follow_on_fixture(observed, tmp_path)
    label = consumer.PORTABLE_STILLS[0]
    source_path, snapshot_path = continuation / (label + '-source.json'), continuation / (label + '-snapshot.json')
    source, snapshot = json.loads(source_path.read_text()), json.loads(snapshot_path.read_text())
    actor = next(iter(source['actors'].values()))
    for value in (source, snapshot):
        entity = next(row for row in value['entities'] if row['id'] == actor['entity_id'])
        entity['position'][0] += .003
    # Local native corner ownership remains self-consistent, but the retained
    # entity has moved relative to D and is not the same portable source.
    report = consumer.compare_ownership(source, [{'time_seconds': TIMES[2], 'snapshot': snapshot}], continuation / 'portable-project')
    assert report['passed'], report
    source_path.write_text(json.dumps(source)); snapshot_path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match='different actor, paint or material content'):
        consumer.retain_correction(parent, tmp_path / 'correction', continuation)


def _finalized_fixture(observed, tmp_path):
    parent, continuation, summary = _follow_on_fixture(observed, tmp_path)
    script = continuation / 'finalization-source.py'; script.write_text('# Read-only scalar-finalizer fixture\n')
    traceback = continuation / 'serialization-failure.log'; traceback.write_text('Synthetic NumPy bool serialization failure\n')
    original_script = consumer._record(continuation / 'continuation-source.py')
    failure = {'original_continuation_exit_code': 1, 'original_continuation_script': original_script,
        'traceback': consumer._record(traceback), 'summary_absent': True, 'temporary_json_survived': False}
    failure_path = continuation / 'serialization-failure.json'; failure_path.write_text(json.dumps(failure))
    summary['finalization'] = {'schema': 'imaginery.oral-summary-scalar-finalization.v1',
        'script': consumer._record(script), 'failed_run': consumer._record(failure_path),
        'original_continuation_script': original_script, 'original_continuation_exit_code': 1,
        'summary_absent_before': True, 'temporary_json_survived': False, 'native_artifacts_regenerated': False,
        'transformation': consumer.FINALIZATION_TRANSFORMATION}
    (continuation / 'summary.json').write_text(json.dumps(summary))
    return parent, continuation, summary


def test_later_scalar_finalization_retains_both_failed_processes_and_its_actual_producer(observed, tmp_path):
    parent, continuation, summary = _finalized_fixture(observed, tmp_path)
    result = consumer.retain_correction(parent, tmp_path / 'correction', continuation)
    assert result['passed'] and not (parent / 'summary.json').exists()
    assert result['original_runtime_outcome']['value']['exit_code'] == 1
    assert result['original_continuation_outcome']['value']['original_continuation_exit_code'] == 1
    assert result['continuation_finalization'] == summary['finalization']
    assert result['continuation_summary']['value']['script_sha256'] != summary['finalization']['script']['sha256']
    assert result['all_pinned_original_inputs_unchanged']


@pytest.mark.parametrize('change', ['finalizer_bytes', 'failed_run_relabel'])
def test_later_scalar_finalization_cannot_lose_its_bytes_or_failure_identity(observed, tmp_path, change):
    parent, continuation, summary = _finalized_fixture(observed, tmp_path)
    if change == 'finalizer_bytes':
        path = continuation / 'finalization-source.py'; path.write_bytes(path.read_bytes() + b'changed')
    else:
        path = continuation / 'serialization-failure.json'; failure = json.loads(path.read_text())
        failure['original_continuation_exit_code'] = 0; path.write_text(json.dumps(failure))
        summary['finalization']['failed_run'] = consumer._record(path)
        (continuation / 'summary.json').write_text(json.dumps(summary))
    with pytest.raises(ValueError, match='identity differs|rewrote or lost'):
        consumer.retain_correction(parent, tmp_path / 'correction', continuation)
    assert not (tmp_path / 'correction').exists()


def _captured_native_fixture(observed, tmp_path):
    from imaginery.provenance import freeze_source
    project = tmp_path / 'captured-project'; shutil.copytree(observed['root'], project)
    source = copy.deepcopy(observed['source'])
    snapshot = freeze_source(copy.deepcopy(observed['samples'][2]['snapshot']), project, project / 'render-capture')['source']
    return source, snapshot, project


def test_actual_native_capture_actor_projection_requires_role_bound_file_and_domain_proofs(observed, tmp_path):
    source, snapshot, project = _captured_native_fixture(observed, tmp_path)
    original = copy.deepcopy(snapshot); dependencies = {}
    projected, proof = consumer.project_captured_actors(source, snapshot, project, dependencies)
    assert snapshot == original
    assert projected['actors'] == source['actors'] and projected['entities'] == snapshot['entities']
    assert proof['all_other_actor_fields_exact'] and proof['native_entity_geometry_unmodified']
    assert any(row['source']['path'] != row['captured']['path'] for row in proof['verified_file_references'])
    assert proof['verified_domain_mesh_path_rewrites']
    for row in proof['verified_domain_mesh_path_rewrites']:
        assert row['part_id'] and row['actor_id'] in source['actors']
        assert row['source_domain']['sha256'] != row['captured_domain']['sha256']
        assert row['all_domain_fields_except_mesh_path_exact']
        assert row['source_mesh']['sha256'] == row['captured_mesh']['sha256']
        assert row['source_mesh']['bytes'] == row['captured_mesh']['bytes']
    report = consumer.compare_ownership(source, [{'time_seconds': TIMES[2], 'snapshot': projected}], project)
    assert report['passed'], report


@pytest.mark.parametrize('change', ['dependency_bytes', 'domain_coordinates', 'actor_metadata'])
def test_capture_path_projection_rejects_changed_content_even_with_consistent_new_hash(observed, tmp_path, change):
    source, snapshot, project = _captured_native_fixture(observed, tmp_path)
    actor = next(iter(snapshot['actors'].values()))
    if change == 'dependency_bytes':
        reference = actor['facial_composition']['deformation']; path = Path(reference['path'])
        path.write_bytes(path.read_bytes() + b'new actual dependency bytes')
        reference['sha256'] = consumer.face._sha(path)
        if 'bytes' in reference: reference['bytes'] = path.stat().st_size
        expected = 'dependency bytes differ'
    elif change == 'domain_coordinates':
        reference = next(part['surface_domain'] for part in actor['surface_binding']['parts'] if part.get('surface_domain'))
        path = Path(reference['path']); domain = json.loads(path.read_text())
        domain['uv_m'][0][0] += .001
        path.write_text(json.dumps(domain)); reference['sha256'] = consumer.face._sha(path)
        if 'bytes' in reference: reference['bytes'] = path.stat().st_size
        expected = 'surface-domain content differs beyond mesh.path'
    else:
        actor['root_translation'][0] += .001
        expected = 'nonpath metadata differs'
    with pytest.raises(ValueError, match=expected):
        consumer.project_captured_actors(source, snapshot, project, {})


def test_exact_d_source_mask_fixture_preserves_the_diagnosed_94_vertex_overlap():
    # Boolean ownership projection from frozen D, not a new anatomical fixture.
    # Original oral support NPZ SHA256: cd586a3070303e508952b2b006ada7f40e417bf99ecabad2d11c33eaa56a7549
    # Original facial deformation SHA256: 79de7dad1e636fb34f7df2d317eb52e843bcc587c920c2a42c7c5aa8c6c84dfb
    # Numeric influence magnitudes are intentionally not represented in this
    # compact zero/nonzero mask fixture; original weight tests remain separate.
    import base64
    packed = {
        'jaw_positive': (
            '000000000000000000000000000000000000000001f~E000000000008sz<00IBM|NsC0zyJgv|NsAk&mZTH^T+w){Biy`-yCm_'
            'C&v&2hyVZp0f2x1|Nr2Afe-kA0000000000JOBtEXaoQM0000000007f4~3$0DJ%d00000000000000000000000000000000000'
            '000000000000000000000001g|Np@M|9}7h0000000000000CK00000C*nW<|0IwAFW>k44RHVv00061{{R3m9{vCT0000000000'
            '00000000000000000000000000000000000000000000001Xi!Pyhe`0000000000000000000000000000000000000000000L7'
            '000000000005Jdf00IBM|NsC0zyL%4|NJ@U^Uvp>&p(cT9KJbxaQNT>zyJUMFc1I#|G@nMACLe50000003HA!eV`Bj`~Uy|0000D'
            '{{R302fzRT0000000000000000000000000000000000000000000000000000000004jg|G@wMfB*mh000000000006_o%000F1'
            'NB{qlNB}S2@9;Iq0Du4hKmWi07!Q5`000000000000000000000000000000000000000000000000000000000Trw6aWAK00000'
            '0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000000'
        ),
        'soft_positive': (
            '000000000000000000000000000000000000000000006fDrfofF4HxAMpS900IC1|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0'
            '|Nrm+000000f2n|KmY&$00000000000000000000XaGL|0000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000001|Np@M|9}7h0000000=+~_y7O^00000|NamE{{R300H62#0000G00061{{R3mAOHXN`~Uy|00000'
            '0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'
            '13*WApa+qF5Agr^00IC1|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0|Nr;^00000Fb_UJ000000000000000000000iXc<0000000000'
            '0000000000000000000000000000000000000000000000000000000000000000000061|G@wMfB*mh000005ddd^00000001BV'
            '!T<k&0001=@9+Qs0Du4hKmWi07!Uvd@Av=!00000000000000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000000'
        ),
        'normal_support': (
            '00000000000000000000000000001h01yBG00000001x!fIt8LmOkH*|M36#00IC1|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0'
            '|NsC0_y7O^0f2x1Ko9@`0000000000000000000SXaGN80000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000003|Nr6t|9}7h0000004Tr?_y7O^00000|NpQ5{{R300N?lg06-8B00061|3CmZAOHXV`~Uy|00000'
            '00000000000000000000000000000000000000000000000000000000000000000000000000000000000000Du4>000000000O'
            '2SES-<&U?>fAIhK00IC1|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0|NsC0@Bjb+Fc1Gg00000000000000000000ai9SGfB*mh00000'
            '00000000000000000000000000000000000000000000000000000000000000000000C3|Kb1tfB*mh00000Qvi2>00000001BV'
            '_5c5X0002r@9+TtfPer1KmX7G91s8h|M&m^00000000000000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'
            '0000000000000000000000000'
        ),
    }
    count = 5280
    decoded = {name: np.unpackbits(np.frombuffer(base64.b85decode(value), dtype=np.uint8),
                                   count=count).astype(bool) for name, value in packed.items()}
    support = np.repeat(np.r_[decoded["normal_support"], np.zeros(4976, dtype=bool)][None, :], 5, axis=0)
    assert consumer._array_hash(support) == '9f422c00bfc039703fda8b5c7a48627fdbf6b83c72a7da50e648f719ab94874d'
    masks = consumer.protected_masks(decoded["jaw_positive"].astype(float),
                                     decoded["soft_positive"].astype(float), support)
    assert int(masks["position"].sum()) == 4119
    assert int(masks["normal"].sum()) == 4025
    assert int(np.count_nonzero(masks["position"] & ~masks["normal"])) == 94
    assert np.all(~masks["normal"][decoded["normal_support"]])

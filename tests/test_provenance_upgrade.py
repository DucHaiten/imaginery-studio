import json
from pathlib import Path
import pytest
from imaginery.provenance import source_basis, freeze_source, verify_retained
from imaginery.store import empty_project


def test_same_revision_changed_asset_is_a_different_basis(tmp_path):
    p=tmp_path/'texture.bin';p.write_bytes(b'first')
    s=empty_project();s['assets']=[{'path':'texture.bin'}]
    a=source_basis(s,tmp_path)
    p.write_bytes(b'other')
    b=source_basis(s,tmp_path)
    assert a['source_hash']==b['source_hash']
    assert a['fingerprint']!=b['fingerprint']


def test_retained_bytes_survive_original_edit_and_detect_capture_edit(tmp_path):
    p=tmp_path/'mesh.bin';p.write_bytes(b'original')
    s=empty_project();s['assets']=[{'path':'mesh.bin'}]
    frozen=freeze_source(s,tmp_path,tmp_path/'capture')
    p.write_bytes(b'changed')
    retained=Path(frozen['source']['assets'][0]['path'])
    assert retained.read_bytes()==b'original'
    assert verify_retained(frozen['manifest_path'])==frozen['basis']
    retained.write_bytes(b'forged')
    with pytest.raises(RuntimeError,match='Retained dependency'):
        verify_retained(frozen['manifest_path'])


def test_missing_declared_dependency_fails_instead_of_partial_capture(tmp_path):
    s=empty_project();s['assets']=[{'path':'absent.glb'}]
    with pytest.raises(FileNotFoundError,match='Missing declared'):
        freeze_source(s,tmp_path,tmp_path/'capture')


def test_gltf_sibling_closure_is_retained_and_missing_child_rejected(tmp_path):
    project=tmp_path/'project';project.mkdir()
    (project/'data.bin').write_bytes(b'buffer')
    model=project/'model.gltf'
    model.write_text(json.dumps({'asset':{'version':'2.0'},'buffers':[{'uri':'data.bin','byteLength':6}]}))
    s=empty_project();s['assets']=[{'path':'model.gltf'}]
    frozen=freeze_source(s,project,tmp_path/'capture')
    new=Path(frozen['source']['assets'][0]['path'])
    (project/'data.bin').unlink();model.unlink()
    assert json.loads(new.read_text())['buffers'][0]['uri']=='data.bin'
    assert (new.parent/'data.bin').read_bytes()==b'buffer'
    assert verify_retained(frozen['manifest_path'])


def test_import_record_project_paths_resolve_to_retained_files(tmp_path):
    p=tmp_path/'mesh.ply';p.write_bytes(b'fixture geometry')
    record=tmp_path/'import.json';record.write_text(json.dumps({'entities':[{'geometry':{'path':'mesh.ply'}}]}))
    s=empty_project();s['assets']=[{'path':'import.json'}]
    frozen=freeze_source(s,tmp_path,tmp_path/'capture')
    captured=json.loads(Path(frozen['source']['assets'][0]['path']).read_text())
    p.unlink();record.unlink()
    assert Path(captured['entities'][0]['geometry']['path']).read_bytes()==b'fixture geometry'


def test_editor_selection_does_not_change_basis_and_output_goal_is_not_input(tmp_path):
    s=empty_project();s['workflow']={'goal':{'path':'future/output.glb'}}
    a=source_basis(s,tmp_path);s['selection']=['editor-only']
    assert source_basis(s,tmp_path)==a

"""Recipe source commits and actual retained asset bytes are one observable unit."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
import zipfile

import pytest

from imaginery.assets import _read_ply
from imaginery.portability import bundle_project
from imaginery.provenance import DependencyClosure, file_sha256
from imaginery.recipe_worker import execute_recipe, _record_python_reads
from imaginery.store import ProjectStore, RevisionConflict, digest


def recipe(store, text, name='cloth'):
    path = store.project_dir/'recipes'/(name+'.py')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_os_open_read_audit_does_not_require_posix_o_accmode(tmp_path, monkeypatch):
    # Windows exposes the individual access flags, but not O_ACCMODE.
    monkeypatch.delattr(os, 'O_ACCMODE', raising=False)
    read_only, read_write, write_only = [tmp_path/name for name in ['read.bin', 'update.bin', 'write.bin']]
    for path in (read_only, read_write, write_only):
        path.write_bytes(b'actual bytes')
    with _record_python_reads() as observed:
        for path, flags in [(read_only, os.O_RDONLY), (read_write, os.O_RDWR),
                            (write_only, os.O_WRONLY | os.O_APPEND)]:
            fd = os.open(path, flags | getattr(os, 'O_BINARY', 0))
            try:
                if path != write_only:
                    assert os.read(fd, 6) == b'actual'
                else:
                    os.write(fd, b' appended')
            finally:
                os.close(fd)
    assert str(read_only.resolve()) in observed
    assert str(read_write.resolve()) in observed
    assert str(write_only.resolve()) not in observed


@pytest.mark.parametrize('access_flag', ['O_RDONLY', 'O_RDWR'])
def test_raw_undeclared_recipe_read_remains_rejected_without_o_accmode(tmp_path, monkeypatch, access_flag):
    monkeypatch.delattr(os, 'O_ACCMODE', raising=False)
    data = tmp_path/'hidden.bin'
    data.write_bytes(b'external input')
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "import os\ndef build(scene):\n    fd = os.open(" + repr(str(data)) + ", os." + access_flag + ")\n    try:\n        data = os.read(fd, 14)\n    finally:\n        os.close(fd)\n    scene.box('box', [1, 1, 1], 'default')\n")
    with pytest.raises(ValueError, match='Undeclared recipe input read'):
        execute_recipe(store.project_dir, path)
    store.refresh()
    assert store.source['revision'] == 0 and not store.source['entities']


def test_failed_cloth_rerun_cannot_change_committed_geometry(tmp_path):
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.01)\n")
    execute_recipe(store.project_dir, path)
    store.refresh()
    before = store.snapshot()
    before_files = {key: value['sha256'] for key, value in DependencyClosure(before, store.project_dir).records.items()}
    mesh = store.resolve(store.entity('cloth')['geometry']['path'])
    assert '/recipe-generated/' in mesh.as_posix()
    path.write_text("def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.25)\n    raise RuntimeError('intentional failure after write')\n")
    with pytest.raises(RuntimeError, match='intentional failure'):
        execute_recipe(store.project_dir, path)
    store.refresh()
    assert store.snapshot() == before
    assert all(file_sha256(key) == value for key, value in before_files.items())


def test_successful_rerun_and_undo_keep_old_mesh_bytes(tmp_path):
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.01)\n")
    execute_recipe(store.project_dir, path)
    store.refresh()
    old_path = store.resolve(store.entity('cloth')['geometry']['path'])
    old_bytes = old_path.read_bytes()
    path.write_text("def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.25)\n")
    execute_recipe(store.project_dir, path)
    store.refresh()
    assert len(store.source['entities']) == 1
    assert old_path.read_bytes() == old_bytes
    assert store.resolve(store.entity('cloth')['geometry']['path']) != old_path
    store.execute('undo')
    assert store.resolve(store.entity('cloth')['geometry']['path']) == old_path
    assert old_path.read_bytes() == old_bytes


def test_cancel_after_generated_write_has_no_committed_asset_side_effect(tmp_path):
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.01)\n")
    execute_recipe(store.project_dir, path)
    store.refresh()
    before = store.snapshot()
    original = store.resolve(store.entity('cloth')['geometry']['path']).read_bytes()
    cancel = tmp_path/'cancel.request'
    path.write_text("from pathlib import Path\ndef build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.25)\n    Path(" + repr(str(cancel)) + ").write_text('cancel')\n")
    result = execute_recipe(store.project_dir, path, cancel_path=cancel)
    assert result['status'] == 'cancelled'
    store.refresh()
    assert store.snapshot() == before
    assert store.resolve(store.entity('cloth')['geometry']['path']).read_bytes() == original


def test_revision_conflict_after_generation_does_not_mutate_old_mesh(tmp_path):
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "def build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.01)\n")
    execute_recipe(store.project_dir, path)
    store.refresh()
    old_path = store.resolve(store.entity('cloth')['geometry']['path'])
    old_bytes = old_path.read_bytes()
    path.write_text("import time\ndef build(scene):\n    scene.cloth('cloth', [1, 1], 'default', drape=.25)\n    (scene.project_dir/'generated.marker').write_text('ready')\n    time.sleep(.25)\n")
    errors = []
    def work():
        try:
            execute_recipe(store.project_dir, path, expected_revision=store.source['revision'])
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=work)
    thread.start()
    deadline = time.monotonic()+5
    while time.monotonic() < deadline and not list((store.project_dir/'recipes/staging').glob('*/generated.marker')):
        time.sleep(.01)
    assert list((store.project_dir/'recipes/staging').glob('*/generated.marker'))
    store.execute('camera.set', {'patch': {'fov': 45}})
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert errors and isinstance(errors[0], RevisionConflict)
    assert old_path.read_bytes() == old_bytes
    store.refresh()
    assert store.resolve(store.entity('cloth')['geometry']['path']) == old_path


def test_declared_recipe_input_survives_bundle_and_isolated_archive_rebuild(tmp_path):
    external = tmp_path/'external'
    external.mkdir()
    data = external/'source_dimensions.json'
    data.write_text(json.dumps({'size': [1.2, .8, .5]}))
    store = ProjectStore.create(tmp_path/'project')
    code = "import json\nINPUT_FILES = {'dimensions': " + repr(str(data)) + "}\ndef build(scene):\n    dimensions = json.loads(scene.input_path('dimensions').read_text())\n    scene.box('box', dimensions['size'], 'default', bevel=.02)\n"
    path = recipe(store, code, name='dimensions')
    execute_recipe(store.project_dir, path)
    store.refresh()
    before_entity = copy.deepcopy(store.entity('box'))
    before_mesh = store.resolve(before_entity['geometry']['path']).read_bytes()
    record = store.source['recipes'][0]
    assert record['input_files']['dimensions']['hash_policy'] == 'required'
    assert record['reproducibility']['hidden_native_io'] == 'unverified'
    report = bundle_project(store, tmp_path/'portable.zip')
    shutil.rmtree(external)
    shutil.rmtree(store.project_dir)
    relocated = tmp_path/'relocated'
    with zipfile.ZipFile(report['path']) as archive:
        archive.extractall(relocated)
    reopened = ProjectStore.open(relocated)
    # Normal editable-script route must work too, not just a caller that knows
    # to select the immutable archive path manually.
    execute_recipe(reopened.project_dir, reopened.project_dir/'recipes/dimensions.py')
    reopened.refresh()
    assert reopened.resolve(reopened.entity('box')['geometry']['path']).read_bytes() == before_mesh
    archived_script = reopened.resolve(reopened.source['recipes'][0]['path'])
    execute_recipe(reopened.project_dir, archived_script)
    reopened.refresh()
    assert len(reopened.source['entities']) == 1
    assert reopened.entity('box')['geometry']['authoring'] == before_entity['geometry']['authoring']
    assert reopened.resolve(reopened.entity('box')['geometry']['path']).read_bytes() == before_mesh
    assert reopened.source['recipes'][0]['id'] == 'dimensions'


def test_observed_undeclared_external_python_read_is_not_called_reproducible(tmp_path):
    data = tmp_path/'hidden.json'
    data.write_text('{"size": [1, 1, 1]}')
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "import json\nfrom pathlib import Path\ndef build(scene):\n    data = json.loads(Path(" + repr(str(data)) + ").read_text())\n    scene.box('box', data['size'], 'default')\n")
    with pytest.raises(ValueError, match='Undeclared recipe input read'):
        execute_recipe(store.project_dir, path)
    store.refresh()
    assert store.source['revision'] == 0 and not store.source['entities']


def test_declared_missing_recipe_input_fails_before_execution(tmp_path):
    store = ProjectStore.create(tmp_path/'project')
    path = recipe(store, "def build(scene):\n    scene.box('box', [1, 1, 1], 'default')\n")
    with pytest.raises(FileNotFoundError, match='Missing declared'):
        execute_recipe(store.project_dir, path, input_files={'missing': str(tmp_path/'absent.json')})
    store.refresh()
    assert store.source['revision'] == 0

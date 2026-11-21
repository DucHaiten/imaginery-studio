"""Retire local execution owners before a project can be removed or reopened."""
from pathlib import Path
import threading
import time

from imaginery.jobs import RenderManager, _process_identity, project_native_slot
from imaginery.store import empty_project


def source():
    result = empty_project('Shutdown ownership')
    result['entities'] = [{'id': 'subject', 'kind': 'sphere', 'material': 'default',
        'position': [0,0,.4], 'params': {'radius': .4}}]
    result['render'].update(width=32,height=24,spp=2,denoise=False)
    return result


def test_close_waits_for_a_terminal_jobs_still_owned_project_lock(tmp_path):
    manager = RenderManager(tmp_path)
    terminal = threading.Event();release = threading.Event();done = threading.Event();closed = threading.Event()
    failures = []
    job = {'id': 'finishing', 'status': 'running', 'detached': False, '_done': done}
    manager.jobs[job['id']] = job
    def owner():
        try:
            with project_native_slot(tmp_path):
                job['status'] = 'failed';terminal.set();release.wait(5)
        finally:done.set()
    def close():
        try:manager.close()
        except Exception as error:failures.append(error)
        finally:closed.set()
    worker = threading.Thread(target=owner);worker.start();assert terminal.wait(2)
    closer = threading.Thread(target=close);closer.start()
    try:
        assert not closed.wait(.1), 'close returned while the terminal owner still held native.lock'
    finally:
        release.set();worker.join(5);closer.join(5)
    assert closed.is_set() and done.is_set() and not failures
    assert not manager._resource_thread.is_alive()
    (tmp_path/'jobs/native.lock').unlink()


def test_close_cancels_a_real_native_worker_and_waits_for_retirement(tmp_path):
    manager = RenderManager(tmp_path)
    jid = manager.submit(source(),tmp_path,{'spp':1000000})
    try:
        deadline = time.monotonic()+30
        while manager.jobs[jid]['status'] not in {'rendering','failed'} and time.monotonic()<deadline:time.sleep(.01)
        assert manager.jobs[jid]['status']=='rendering',manager.status(jid)
        pid = manager.jobs[jid]['worker_pid']
        manager.close()
        assert manager.jobs[jid]['_done'].is_set()
        assert manager.status(jid)['status']=='cancelled'
        assert _process_identity(pid) is None
        assert manager._worker_holder[0] is None and not manager._resource_thread.is_alive()
        (tmp_path/'jobs/native.lock').unlink()
    finally:manager.close()


def test_failed_native_resource_finalization_still_releases_project_slot(tmp_path,monkeypatch):
    from imaginery.resource_pool import ResourceLease
    def broken_measurement(self,**values):raise RuntimeError('Injected measurement persistence failure')
    monkeypatch.setattr(ResourceLease,'measured',broken_measurement)
    manager = RenderManager(tmp_path)
    try:
        result = manager.wait(manager.submit(source(),tmp_path),timeout=60)
        assert result['status']=='failed' and 'Injected measurement persistence failure' in result['error']
        assert manager.jobs[result['id']]['_done'].is_set() and manager._worker_holder[0] is None
        with project_native_slot(tmp_path):pass
        (tmp_path/'jobs/native.lock').unlink()
    finally:manager.close()

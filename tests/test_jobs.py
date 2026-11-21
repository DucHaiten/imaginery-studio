import copy,json,signal,subprocess,sys,time
from pathlib import Path
import pytest
from imaginery.store import empty_project
from imaginery.jobs import RenderManager

def scene():
    source=empty_project('Persistent worker')
    source['camera'].update(position=[2,-3,1.6],target=[0,0,.4])
    source['entities']=[{'id':'floor','name':'Floor','kind':'rectangle','visible':True,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{'size':[6,6]},'geometry':{}}, {'id':'ball','name':'Ball','kind':'sphere','visible':True,'position':[0,0,.45],'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{'radius':.45},'geometry':{}}]
    source['render'].update(width=160,height=90,spp=8,denoise=False,tile_size=160)
    return source

def test_worker_reuses_camera_cache_and_recovers_after_actual_cancel(tmp_path):
    manager=RenderManager();source=scene()
    try:
        a=manager.wait(manager.submit(source,tmp_path),timeout=60)
        assert a['status']=='completed'
        source['revision']=1;source['camera']['position']=[1.6,-3,1.6]
        b=manager.wait(manager.submit(source,tmp_path),timeout=60)
        assert b['status']=='completed' and b['worker_reused']
        assert a['worker_pid']==b['worker_pid']
        assert b['result']['camera']['position']==[1.6,-3,1.6]
        c=manager.submit(source,tmp_path,{'spp':100000})
        began=time.monotonic()
        while manager.status(c)['status'] not in ['rendering','failed']:
            assert time.monotonic()-began<30;time.sleep(.01)
        manager.cancel(c);cancelled=manager.wait(c,timeout=30)
        assert cancelled['status']=='cancelled'
        d=manager.wait(manager.submit(source,tmp_path,{'spp':4}),timeout=60)
        assert d['status']=='completed' and d['worker_pid']!=b['worker_pid']
        assert not d['worker_reused']
        assert manager.latest_frame()['job_id']==d['id']
        assert json.loads((tmp_path/'renders'/d['id']/'job.json').read_text())['status']=='completed'
        source['materials']['default']['roughness']=.18;source['revision']=2
        e=manager.wait(manager.submit(source,tmp_path,{'spp':4}),timeout=60)
        assert e['status']=='completed' and e['worker_pid']!=d['worker_pid']
        assert e['released_idle_cache_before_compile'] and not e['worker_reused']
    finally:manager.close()


@pytest.mark.parametrize('exit_code,signal_name',[(7,None),
    (int(signal.SIGTERM),None) if sys.platform=='win32' else (-signal.SIGTERM,'SIGTERM')])
def test_stdout_eof_reaps_delayed_exit_and_retains_diagnostics(tmp_path,monkeypatch,exit_code,signal_name):
    # A real process closes both output descriptors first, then exits later.
    # This deterministically reaches EOF while poll() still returns None.
    import imaginery.snapshot
    monkeypatch.setattr(imaginery.snapshot,'prepare_snapshot',lambda source,*args,**kwargs:copy.deepcopy(source))
    manager=RenderManager();children=[];poll_at_reap=[];release=tmp_path/'allow-worker-exit'
    def worker(resource_lease=None):
        end='os._exit(7)' if exit_code==7 else 'os.kill(os.getpid(),signal.SIGTERM)'
        code="import os,sys,time,signal\nsys.stdin.readline()\nprint('retained diagnostic before stdout EOF',flush=True)\nos.close(1)\nos.close(2)\ndeadline=time.monotonic()+5\nwhile not os.path.exists(sys.argv[1]) and time.monotonic()<deadline:time.sleep(.005)\n"+end
        child=subprocess.Popen([sys.executable,'-I','-u','-c',code,str(release)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',bufsize=1)
        actual_wait=child.wait
        def wait(*args,**kwargs):
            poll_at_reap.append(child.poll());release.touch();return actual_wait(*args,**kwargs)
        monkeypatch.setattr(child,'wait',wait)
        manager._worker_holder[0]=child;children.append(child);return child,False
    monkeypatch.setattr(manager,'_ensure_worker',worker)
    try:
        result=manager.wait(manager.submit(empty_project('EOF diagnostics'),tmp_path),timeout=5)
        assert result['status']=='failed' and result['worker_stdout_eof']
        assert poll_at_reap[0] is None
        assert result['worker_exit_code']==exit_code and children[0].returncode==exit_code
        assert result['worker_signal']==(-exit_code if exit_code<0 else None)
        assert result['worker_signal_name']==signal_name and not result['worker_exit_pending']
        assert str(exit_code) in result['error'] and 'retained diagnostic before stdout EOF' in result['error']
        if signal_name:assert signal_name in result['error']
        assert 'Worker returned no retained frame metadata' not in result['error']
        assert Path(result['worker_log_path']).read_text()=='retained diagnostic before stdout EOF\n'
        persisted=json.loads((Path(result['output_dir'])/'job.json').read_text())
        assert persisted['worker_exit_code']==exit_code and persisted['worker_signal_name']==signal_name
    finally:manager.close()

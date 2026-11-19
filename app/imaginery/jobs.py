"""Real render jobs with subprocess isolation, retained frames and cancellation."""
from __future__ import annotations
import contextlib,copy,hashlib,json,os,signal,subprocess,sys,threading,time,uuid,weakref
from pathlib import Path
from .store import atomic_json
from .process_utils import process_group_options, terminate_process_tree

def _cleanup_worker(holder,graceful=False):
    process=holder[0];holder[0]=None
    if process is None:return
    failure=None
    try:
        if process.poll() is None:
            if graceful:
                # The caller owns render_lock, so this persistent worker is
                # idle. EOF lets its product finally release native scenes.
                if process.stdin:
                    try:process.stdin.close()
                    except (BrokenPipeError,OSError):pass
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    failure='Idle native render worker did not close within 10 seconds'
                    terminate_process_tree(process)
            else:terminate_process_tree(process)
        code=process.wait(timeout=3)
        if graceful and code!=0 and failure is None:
            failure='Native render worker exited with code '+str(code)+' during graceful close'
    except (OSError,subprocess.TimeoutExpired) as exc:
        if graceful:failure='Native render worker close failed: '+str(exc)
        try:process.kill();process.wait(timeout=2)
        except Exception:pass
    for stream in [process.stdin,process.stdout]:
        if stream:
            try:stream.close()
            except Exception:pass
    if failure:raise RuntimeError(failure)

class RenderManager:
    def __init__(self):
        self.jobs={};self.lock=threading.RLock();self.render_lock=threading.Lock();self.current_revision=None;self.current_source_id=None;self._latest=None;self.listeners=[];self._worker_holder=[None];self._external_active=False;self._compiled_source_key=None
        self._finalizer=weakref.finalize(self,_cleanup_worker,self._worker_holder)
    def begin_external_job(self,blocking=False):
        """Reserve the native-memory slot and release a cached idle render scene.

        Running renders finish normally. UI callers poll with blocking=False;
        a separate export process can then use the same VM memory budget.
        """
        acquired=self.render_lock.acquire(blocking=blocking)
        if not acquired:return False
        try:
            _cleanup_worker(self._worker_holder,graceful=True);self._external_active=True
            return True
        except Exception:
            self.render_lock.release();raise
    def end_external_job(self):
        if not self._external_active:return
        self._external_active=False;self.render_lock.release()
    @contextlib.contextmanager
    def external_job(self):
        self.begin_external_job(blocking=True)
        try:yield
        finally:self.end_external_job()
    def _ensure_worker(self):
        process=self._worker_holder[0]
        if process is not None and process.poll() is None:return process,True
        _cleanup_worker(self._worker_holder)
        env=dict(os.environ);paths=[str(Path(__file__).resolve().parents[1])]+[p for p in sys.path if p];env['PYTHONPATH']=os.pathsep.join(dict.fromkeys(paths))
        process=subprocess.Popen([sys.executable,'-X','utf8','-m','imaginery.render_worker','--serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',bufsize=1,env=env,**process_group_options())
        self._worker_holder[0]=process;return process,False
    def subscribe(self,callback):self.listeners.append(callback)
    def _notify(self,job):
        atomic_json(Path(job['output_dir'])/'job.json',{k:v for k,v in job.items() if not k.startswith('_')})
        for fn in tuple(self.listeners):
            try:fn(self.status(job['id']))
            except Exception:pass
    def submit(self,snapshot,project_dir,settings=None):
        jid='render_'+uuid.uuid4().hex[:12];out=Path(project_dir).resolve()/'renders'/jid;out.mkdir(parents=True)
        source=copy.deepcopy(snapshot);atomic_json(out/'source.json',source)
        job={'id':jid,'status':'queued','source_id':source.get('id'),'revision':source['revision'],'project_dir':str(Path(project_dir).resolve()),'output_dir':str(out),'created_at':time.time(),'started_at':None,'finished_at':None,'settings':copy.deepcopy(settings or {}),'progress':{},'error':None,'result':None,'cancel_requested':False,'_done':threading.Event()}
        self.current_revision=source['revision'];self.current_source_id=source.get('id')
        with self.lock:self.jobs[jid]=job
        self._notify(job)
        threading.Thread(target=self._run,args=(jid,source),daemon=True).start()
        return jid
    def _run(self,jid,source):
        job=self.jobs[jid];out=Path(job['output_dir']);process=None;acquired=False
        try:
            # One render at a time avoids CPU oversubscription and boundless wavefront memory.
            while not acquired and not job['cancel_requested']:
                acquired=self.render_lock.acquire(timeout=.05)
            if job['cancel_requested']:job['status']='cancelled';return
            job['status']='compiling';job['started_at']=time.time();self._notify(job)
            # Keep the native cache only for source-identical camera changes.
            # A material/geometry rebuild can otherwise allocate full-resolution
            # fields while the idle worker still owns several GB of textures.
            content={k:source.get(k) for k in ['id','entities','materials','lights','environment','seed']}
            content['project_dir']=job['project_dir']
            requested={**source.get('render',{}),**job['settings']}
            content['renderer_device']={k:requested.get(k,'auto') for k in ('backend','device')}
            timeline=source.get('timeline',{})
            if timeline.get('clips') or any(t.get('target')!='camera' for t in timeline.get('tracks',[])):content['timeline']=timeline
            key=hashlib.sha256(json.dumps(content,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            width=job['settings'].get('width',source.get('render',{}).get('width',960));height=job['settings'].get('height',source.get('render',{}).get('height',540))
            if key!=self._compiled_source_key or int(width)*int(height)>=8000000:
                job['released_idle_cache_before_compile']=self._worker_holder[0] is not None
                _cleanup_worker(self._worker_holder,graceful=True)
            self._compiled_source_key=key
            from .snapshot import prepare_snapshot
            def progress(event):job['progress']=event;self._notify(job)
            compiled=prepare_snapshot(source,job['project_dir'],progress=progress)
            if job['cancel_requested']:job['status']='cancelled';return
            atomic_json(out/'snapshot.json',compiled);atomic_json(out/'settings.json',job['settings'])
            process,reused=self._ensure_worker();job['_process']=process;job['worker_pid']=process.pid;job['worker_reused']=reused
            request={'job_id':jid,'snapshot':str(out/'snapshot.json'),'project_dir':job['project_dir'],'output_dir':str(out),'settings':str(out/'settings.json'),'cancel_path':str(out/'cancel.request')}
            process.stdin.write(json.dumps(request,ensure_ascii=False)+'\n');process.stdin.flush();job['status']='rendering';self._notify(job)
            lines=[];stdout_eof=True
            for line in process.stdout:
                lines.append(line)
                try:
                    event=json.loads(line)
                    if event.get('event')=='result' or event.get('type')=='result':
                        if event.get('job_id') not in [None,jid]:raise RuntimeError('Worker response belongs to another job')
                        job['result']=event.get('result',event);stdout_eof=False;self._notify(job);break
                    else:job['progress']=event
                    self._notify(job)
                except (json.JSONDecodeError,AttributeError):pass
            code=process.poll();worker_log=out/'worker.log';worker_log.write_text(''.join(lines),encoding='utf-8')
            if stdout_eof and not job['cancel_requested']:
                # Closing stdout can precede the kernel publishing the exit
                # status. Reap this failed protocol session before diagnosing
                # missing frame metadata; persistent successful jobs never wait.
                try:code=process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:code=process.poll()
                number=-code if code is not None and code<0 else None
                try:name=signal.Signals(number).name if number is not None else None
                except ValueError:name='SIGNAL_'+str(number)
                job.update(worker_stdout_eof=True,worker_exit_code=code,worker_signal=number,
                           worker_signal_name=name,worker_log_path=str(worker_log),worker_exit_pending=code is None)
            if job['cancel_requested'] or (job.get('result') or {}).get('status')=='cancelled':job['status']='cancelled'
            elif code is not None and code!=0:
                details=' ('+job['worker_signal_name']+')' if job.get('worker_signal_name') else ''
                if stdout_eof:details+='; log: '+str(worker_log)
                raise RuntimeError('Render worker exited with '+str(code)+details+': '+''.join(lines)[-3500:])
            elif stdout_eof and code is None:raise RuntimeError('Render worker closed stdout without a result and did not exit within 1 second; log: '+str(worker_log)+': '+''.join(lines)[-3500:])
            elif (job.get('result') or {}).get('status')=='failed':raise RuntimeError(job['result'].get('error','Native render failed'))
            else:
                metadata=out/'frame.json'
                if metadata.exists():job['result']=json.loads(metadata.read_text(encoding='utf-8'))
                if not job['result']:raise RuntimeError('Worker returned no retained frame metadata')
                job['status']='completed' if job['revision']==self.current_revision and job['source_id']==self.current_source_id else 'completed_stale'
                if job['status']=='completed':self._latest=copy.deepcopy(job['result']);self._latest['job_id']=jid;self._latest['output_dir']=str(out)
        except Exception as exc:job['status']='cancelled' if job['cancel_requested'] else 'failed';job['error']=str(exc) if job['status']=='failed' else None
        finally:
            job['finished_at']=time.time();job.pop('_process',None)
            try:self._notify(job)
            finally:
                if acquired:self.render_lock.release()
                job['_done'].set()
    def cancel(self,jid):
        with self.lock:
            job=self.jobs[jid]
            if job['status'] in ['completed','completed_stale','cancelled','failed']:return self.status(jid)
            job['cancel_requested']=True;(Path(job['output_dir'])/'cancel.request').write_text('cancel')
            process=job.get('_process')
            if process and process.poll() is None:terminate_process_tree(process)
            self._notify(job);return self.status(jid)
    def status(self,jid):
        with self.lock:return copy.deepcopy({k:v for k,v in self.jobs[jid].items() if not k.startswith('_')})
    def list_jobs(self):return [self.status(jid) for jid in self.jobs]
    def latest_frame(self):return copy.deepcopy(self._latest)
    def set_current_revision(self,revision,source_id=None):
        self.current_revision=revision
        if source_id is not None:self.current_source_id=source_id
    def close(self):
        for job in self.list_jobs():
            if job['status'] not in ['completed','completed_stale','failed','cancelled']:self.cancel(job['id'])
        idle=self.render_lock.acquire(blocking=False)
        try:_cleanup_worker(self._worker_holder,graceful=idle)
        finally:
            if idle:self.render_lock.release()
    def wait(self,jid,timeout=300):
        # Do not let a short-lived CLI exit between setting the terminal status
        # in memory and persisting it to job.json.
        if not self.jobs[jid]['_done'].wait(timeout):raise TimeoutError(jid)
        return self.status(jid)

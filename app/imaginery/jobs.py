"""Real render jobs with subprocess isolation, retained frames and cancellation."""
from __future__ import annotations
import argparse,contextlib,copy,hashlib,json,math,os,re,signal,subprocess,sys,threading,time,uuid,weakref
from pathlib import Path
from .store import atomic_json
from .file_io import read_text
from .process_utils import process_group_options, terminate_process_tree

TERMINAL={'completed','completed_stale','failed','cancelled','interrupted','validation_failed','candidate'}


def _process_identity(pid):
    """PID plus kernel creation identity. A reused PID is not the job owner."""
    try:
        if sys.platform.startswith('linux'):
            fields=Path('/proc/'+str(int(pid))+'/stat').read_text().rsplit(')',1)[1].split()
            if fields[0]=='Z':return None
            return 'linux:'+str(pid)+':'+fields[19]
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
            kernel.OpenProcess.restype=wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
            kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
            kernel.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=kernel.OpenProcess(0x1000,False,int(pid))
            if not handle:return None
            try:
                code=wintypes.DWORD()
                if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value!=259:return None
                times=[wintypes.FILETIME() for _ in range(4)]
                if not kernel.GetProcessTimes(handle,*(ctypes.byref(t) for t in times)):return None
                return 'windows:'+str(pid)+':'+str((times[0].dwHighDateTime<<32)|times[0].dwLowDateTime)
            finally:kernel.CloseHandle(handle)
        os.kill(int(pid),0)
        return 'pid:'+str(pid)
    except (OSError,ValueError,IndexError):return None


def owner_alive(job):
    pid=job.get('owner_pid');identity=job.get('owner_identity')
    if not pid or not identity:return None
    return _process_identity(pid)==identity


@contextlib.contextmanager
def project_native_slot(project_dir, cancel_path=None):
    """One active native computation per project across local processes.

    OS file ownership releases on process death. This is a project scheduling
    limit, not a claim of global RAM/VRAM admission for unrelated projects.
    """
    path=Path(project_dir)/'jobs'/'native.lock';path.parent.mkdir(parents=True,exist_ok=True)
    stream=path.open('a+b');stream.seek(0);stream.write(b'0');stream.flush()
    acquired=False
    try:
        while not acquired:
            if cancel_path and Path(cancel_path).exists():raise InterruptedError('Job cancelled while waiting for native slot')
            try:
                if os.name=='nt':
                    import msvcrt
                    stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                acquired=True
            except (BlockingIOError,OSError):time.sleep(.05)
        yield
    finally:
        if acquired:
            if os.name=='nt':
                import msvcrt
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
        stream.close()


def current_job_state(job, current_source=None, basis_context=None):
    """Return live project identity, retaining the original result and evidence."""
    result=copy.deepcopy({k:v for k,v in job.items() if not k.startswith('_')})
    project=Path(result['project_dir'])
    if current_source is None and (project/'project.json').is_file():
        try:current_source=json.loads(read_text(project/'project.json'))
        except (ValueError,OSError):current_source=None
    if current_source is not None:
        from .provenance import source_basis
        result['current_revision']=current_source.get('revision')
        try:
            canonical_source=copy.deepcopy(current_source);canonical_source.pop('selection',None)
            from .store import digest
            if result.get('basis') and digest(canonical_source)!=result['basis']['source_hash']:
                result['is_current']=False
            elif result.get('basis'):
                context=basis_context if basis_context is not None else {}
                key=str(project)
                if key not in context:context[key]=source_basis(current_source,project)
                result['is_current']=context[key]['fingerprint']==result['basis']['fingerprint']
            else:result['is_current']=current_source.get('id')==result.get('source_id') and current_source.get('revision')==result.get('revision')
        except (ValueError,OSError) as exc:
            result['is_current']=False;result['current_basis_error']=str(exc)
        if result.get('status') in {'completed','completed_stale'}:
            result['status']='completed' if result['is_current'] else 'completed_stale'
    alive=owner_alive(result)
    result['owner_alive']=alive
    if result.get('status') not in TERMINAL and alive is False:
        result['status']='interrupted';result['error']='The recorded job owner is no longer alive'
    return result


def persisted_job(project_dir,jid):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',str(jid)) or jid in {'.','..'}:raise KeyError(jid)
    project=Path(project_dir).resolve()
    for parent in ('renders','exports'):
        path=project/parent/jid/'job.json'
        if path.is_file():
            value=json.loads(read_text(path))
            value.update(output_dir=str(path.parent),project_dir=str(project))
            return current_job_state(value)
    raise KeyError(jid)

def _cleanup_worker(holder,graceful=False):
    process=holder[0];holder[0]=None
    if process is None:return
    failure=None
    was_running=process.poll() is None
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
        if graceful and was_running and code!=0 and failure is None:
            failure='Native render worker exited with code '+str(code)+' during graceful close'
    except (OSError,subprocess.TimeoutExpired) as exc:
        if graceful:failure='Native render worker close failed: '+str(exc)
        try:process.kill();process.wait(timeout=2)
        except Exception:pass
    for stream in [process.stdin,process.stdout]:
        if stream:
            try:stream.close()
            except Exception:pass
    lease=getattr(process,'_resource_lease',None)
    if lease is not None:lease.release();process._resource_lease=None
    if failure:raise RuntimeError(failure)

def _idle_resource_monitor(reference,stop):
    while not stop.wait(.1):
        manager=reference()
        if manager is None:return
        if manager.render_lock.acquire(blocking=False):
            try:
                process=manager._worker_holder[0];lease=getattr(process,'_resource_lease',None)
                if lease is not None:
                    record=lease.record()
                    if record is None or record.get('evict_requested'):
                        _cleanup_worker(manager._worker_holder,graceful=True);manager._compiled_source_key=None
            except Exception as exc:manager.resource_cleanup_error=str(exc)
            finally:manager.render_lock.release()
        del manager

class RenderManager:
    def __init__(self,project_dir=None):
        self.jobs={};self.lock=threading.RLock();self.render_lock=threading.Lock();self.current_revision=None;self.current_source_id=None;self._latest=None;self.listeners=[];self._worker_holder=[None];self._external_active=False;self._compiled_source_key=None
        self.project_dirs=set();self.project_dir=None;self._external_slot=None;self._closing=threading.Event()
        if project_dir is not None:self.attach_project(project_dir)
        self._finalizer=weakref.finalize(self,_cleanup_worker,self._worker_holder)
        self._resource_stop=threading.Event()
        self._resource_thread=threading.Thread(target=_idle_resource_monitor,args=(weakref.ref(self),self._resource_stop),daemon=True)
        self._resource_thread.start()
    def attach_project(self,project_dir):
        self.project_dir=Path(project_dir).resolve();self.project_dirs.add(str(self.project_dir));return self
    def begin_external_job(self,blocking=False):
        """Reserve the native-memory slot and release a cached idle render scene.

        Running renders finish normally. UI callers poll with blocking=False;
        a separate export process can then use the same VM memory budget.
        """
        if self._closing.is_set():raise RuntimeError('Native manager is closing')
        acquired=self.render_lock.acquire(blocking=blocking)
        if not acquired:return False
        try:
            if self._closing.is_set():raise RuntimeError('Native manager is closing')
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
        try:
            from .resource_pool import admitted
            with project_native_slot(self.project_dir) if self.project_dir else contextlib.nullcontext():
                with admitted({'cpu':1,'ram_bytes':256000000},label='asset-export'):yield
        finally:self.end_external_job()
    def _ensure_worker(self,resource_lease=None):
        process=self._worker_holder[0]
        if process is not None and process.poll() is None:return process,True
        _cleanup_worker(self._worker_holder)
        env=dict(os.environ);paths=[str(Path(__file__).resolve().parents[1])]+[p for p in sys.path if p];env['PYTHONPATH']=os.pathsep.join(dict.fromkeys(paths))
        if resource_lease is not None:
            cpus=resource_lease.record()['resources']['cpu'];env['IMAGINERY_RENDER_THREADS']=str(cpus);env['OMP_NUM_THREADS']=str(cpus)
        process=subprocess.Popen([sys.executable,'-X','utf8','-m','imaginery.render_worker','--serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',bufsize=1,env=env,**process_group_options())
        process._resource_lease=resource_lease;process._resource_cpu=int(env.get('IMAGINERY_RENDER_THREADS',8))
        self._worker_holder[0]=process;return process,False
    def subscribe(self,callback):self.listeners.append(callback)
    def _notify(self,job):
        if job.get('status') in {'completed','completed_stale'}:
            fresh=current_job_state(job)
            job.update({k:v for k,v in fresh.items() if k in {'status','is_current','current_revision','current_basis_error'}})
        atomic_json(Path(job['output_dir'])/'job.json',{k:v for k,v in job.items() if not k.startswith('_')})
        for fn in tuple(self.listeners):
            try:fn(copy.deepcopy({k:v for k,v in job.items() if not k.startswith('_')}))
            except Exception:pass
    def _prepare_job(self,snapshot,project_dir,settings,kind,detached):
        from .provenance import freeze_source,verify_retained
        from .resource_pool import ResourcePool,current_lineage
        self.attach_project(project_dir)
        jid=('render_' if kind=='render' else 'export_')+uuid.uuid4().hex[:12]
        parent=current_lineage();pool=ResourcePool()
        scope=parent['owner_scope'] if parent else 'native-job:'+str(self.project_dir)
        lineage=pool.new_lineage(scope,jid,parent_lineage=parent['lineage_id'] if parent else None)
        out=self.project_dir/('renders' if kind=='render' else 'exports')/jid;out.mkdir(parents=True)
        original=copy.deepcopy(snapshot);atomic_json(out/'requested_source.json',original)
        retained=freeze_source(original,project_dir,out/'input');verify_retained(retained['manifest_path'])
        source=retained['source'];atomic_json(out/'source.json',source)
        job={'id':jid,'kind':kind,'status':'queued','source_id':source.get('id'),'revision':source['revision'],
             'requested_revision':source['revision'],'actual_source_revision':source['revision'],
             'project_dir':str(self.project_dir),'output_dir':str(out),'created_at':time.time(),
             'started_at':None,'finished_at':None,'settings':copy.deepcopy(settings or {}),'progress':{},
             'error':None,'result':None,'cancel_requested':False,'basis':retained['basis'],
             'input_basis':retained['basis'],'retained_source_manifest':retained['manifest_path'],
             'input_manifest':retained['manifest_path'],'detached':bool(detached),'resource_lineage':lineage,
             'owner_pid':None if detached else os.getpid(),'owner_identity':None if detached else _process_identity(os.getpid()),
             'resource_policy':'FIFO CPU/RAM/VRAM reservations shared by processes and projects; measured worker RSS bound; resident idle cache remains accounted and evictable',
             '_done':threading.Event()}
        content={k:original.get(k) for k in ['id','entities','materials','lights','environment','seed','actors']}
        content['assets']=retained['basis']['assets'];content['implementation']=retained['basis']['implementation_hash']
        timeline=original.get('timeline',{})
        if timeline.get('clips') or any(t.get('target')!='camera' for t in timeline.get('tracks',[])):content['timeline']=timeline
        job['compile_content_hash']=hashlib.sha256(json.dumps(content,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        self.current_revision=source['revision'];self.current_source_id=source.get('id')
        with self.lock:self.jobs[jid]=job
        return jid,job,source
    def _launch_detached(self,job):
        out=Path(job['output_dir']);self._notify(job)
        env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(dict.fromkeys([str(Path(__file__).resolve().parents[1])]+[p for p in sys.path if p]))
        with (out/'owner.log').open('w') as log:
            process=subprocess.Popen([sys.executable,'-X','utf8','-m','imaginery.jobs','--run-job',str(out/'job.json')],
                                     stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,env=env,**process_group_options())
        job['owner_pid']=process.pid;job['owner_identity']=_process_identity(process.pid);job['_owner_process']=process
        self._notify(job);(out/'start.request').touch()
    def submit(self,snapshot,project_dir,settings=None,*,detached=False,camera_override=None,timeline_override=None):
        if camera_override is not None and not isinstance(camera_override,dict):raise ValueError('Observation camera override must be an object')
        if timeline_override is not None:
            if not isinstance(timeline_override,dict) or set(timeline_override)-{'time','evaluate'}:
                raise ValueError('Render timeline override accepts time and evaluate only')
            if 'time' in timeline_override and (isinstance(timeline_override['time'],bool) or not isinstance(timeline_override['time'],(int,float)) or not math.isfinite(timeline_override['time'])):
                raise ValueError('Render timeline time must be finite')
            if 'evaluate' in timeline_override and type(timeline_override['evaluate']) is not bool:
                raise ValueError('Render timeline evaluation must be a boolean')
        jid,job,source=self._prepare_job(snapshot,project_dir,settings,'render',detached)
        if camera_override is not None:job['camera_override']=copy.deepcopy(camera_override)
        if timeline_override is not None:job['timeline_override']=copy.deepcopy(timeline_override)
        if detached:self._launch_detached(job);return jid
        self._notify(job)
        threading.Thread(target=self._run,args=(jid,source),daemon=True).start()
        return jid
    def submit_export(self,source,project_dir,output_path=None,settings=None,*,detached=True,cancel_path=None):
        jid,job,frozen=self._prepare_job(source,project_dir,settings,'export.video',detached)
        job['request']={'path':str(Path(output_path).resolve()) if output_path else str(self.project_dir/'exports'/'timeline.mp4'),
                        'cancel_path':str(Path(cancel_path).resolve()) if cancel_path else str(Path(job['output_dir'])/'cancel.request')}
        if detached:self._launch_detached(job)
        else:
            self._notify(job);threading.Thread(target=self._run_export,args=(jid,frozen),daemon=True).start()
        return jid
    def resume(self,jid,*,detached=True):
        """Resume video checkpoints, or explicitly restart an interrupted still.

        A changed original source/asset/implementation basis is a conflict. An
        earlier cancellation marker never belongs to the new attempt.
        """
        job=self.status(jid)
        if job['status'] not in TERMINAL:raise ValueError('Cannot resume a live job')
        from .provenance import source_basis,verify_retained
        verify_retained(job['input_manifest'])
        source=json.loads(read_text(Path(job['project_dir'])/'project.json'))
        if source_basis(source,job['project_dir'])['fingerprint']!=job['basis']['fingerprint']:
            raise ValueError('Cannot resume: original source, assets or implementation changed')
        from .resource_pool import resource_lineage
        with resource_lineage(job.get('resource_lineage')):
            if job.get('kind')=='export.video':
                return self.submit_export(source,job['project_dir'],job['request']['path'],{**job['settings'],'resume':True},detached=detached)
            return self.submit(source,job['project_dir'],job['settings'],detached=detached,camera_override=job.get('camera_override'),timeline_override=job.get('timeline_override'))
    def _run(self,jid,source):
        job=self.jobs[jid];out=Path(job['output_dir']);process=None;acquired=False;slot=None;lease=None;monitor_stop=threading.Event()
        def cancelled():
            if (out/'cancel.request').exists():job['cancel_requested']=True
            return job['cancel_requested']
        try:
            # One render at a time avoids CPU oversubscription and boundless wavefront memory.
            while not acquired and not cancelled():
                acquired=self.render_lock.acquire(timeout=.05)
            if cancelled():job['status']='cancelled';return
            slot=project_native_slot(job['project_dir'],out/'cancel.request');slot.__enter__()
            job['status']='compiling';job['started_at']=time.time();self._notify(job)
            # A UI playhead is a render request, not an authored source change.
            # Keep the project basis intact and retain the requested pose in the
            # job, compiled snapshot and cache identity.
            if job.get('timeline_override') is not None:
                source=copy.deepcopy(source)
                source.setdefault('timeline',{}).update(copy.deepcopy(job['timeline_override']))
            # Keep the native cache only for source-identical camera changes.
            # A material/geometry rebuild can otherwise allocate full-resolution
            # fields while the idle worker still owns several GB of textures.
            content=({'semantic_source_digest':job['compile_content_hash']} if job.get('compile_content_hash') else
                     copy.deepcopy(job.get('compile_content') or {k:source.get(k) for k in ['id','entities','materials','lights','environment','seed']}))
            content['project_dir']=job['project_dir']
            if job.get('timeline_override') is not None:content['timeline_override']=job['timeline_override']
            requested={**source.get('render',{}),**job['settings']}
            content['renderer_device']={k:requested.get(k,'auto') for k in ('backend','device')}
            timeline=source.get('timeline',{})
            if not job.get('compile_content_hash') and (timeline.get('clips') or any(t.get('target')!='camera' for t in timeline.get('tracks',[]))):content['timeline']=timeline
            key=hashlib.sha256(json.dumps(content,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            width=job['settings'].get('width',source.get('render',{}).get('width',960));height=job['settings'].get('height',source.get('render',{}).get('height',540))
            if key!=self._compiled_source_key or int(width)*int(height)>=8000000:
                job['released_idle_cache_before_compile']=self._worker_holder[0] is not None
                _cleanup_worker(self._worker_holder,graceful=True)
            self._compiled_source_key=key
            from .resource_pool import ResourcePool,native_request,resident_bytes
            resources=native_request(source,job['settings']);cached=self._worker_holder[0]
            retained=getattr(cached,'_resource_lease',None);old=retained.record() if retained else None
            if retained and (not old or old.get('evict_requested') or old['resources']['ram_bytes']<resources['ram_bytes'] or old['resources']['vram_bytes']!=resources['vram_bytes'] or getattr(cached,'_resource_cpu',resources['cpu'])!=resources['cpu']):
                _cleanup_worker(self._worker_holder,graceful=True);retained=None
            job['status']='waiting_resources';self._notify(job)
            lineage=job.get('resource_lineage') or {}
            lease=ResourcePool().acquire(resources,label='render:'+jid,cancel=cancelled,retained=retained,
                                         lineage_id=lineage.get('lineage_id'),lineage_scope=lineage.get('owner_scope'))
            job['resource_admission']=lease.record();job['status']='compiling';self._notify(job)
            from .snapshot import prepare_snapshot
            from .provenance import freeze_source,verify_retained
            verify_retained(job['input_manifest'])
            def progress(event):job['progress']=event;self._notify(job)
            compiled=prepare_snapshot(source,job['project_dir'],progress=progress)
            if job.get('camera_override') is not None:compiled['camera'].update(copy.deepcopy(job['camera_override']))
            if cancelled():job['status']='cancelled';return
            retained=freeze_source(compiled,job['project_dir'],out/'compiled-input')
            compiled=retained['source'];job['compiled_manifest']=retained['manifest_path'];job['retained_compiled_manifest']=retained['manifest_path'];verify_retained(job['compiled_manifest'])
            atomic_json(out/'snapshot.json',compiled);atomic_json(out/'settings.json',job['settings'])
            process,reused=self._ensure_worker(lease);process._resource_lease=lease;job['_process']=process;job['worker_pid']=process.pid;job['worker_reused']=reused
            def measure_memory():
                peak=0
                while not monitor_stop.wait(.05):
                    rss=resident_bytes(process.pid)
                    if rss is None:return
                    peak=max(peak,rss);job['peak_worker_rss_bytes']=peak
                    if rss>resources['ram_bytes']:
                        job['resource_violation']={'resource':'ram_bytes','measured':rss,'admitted':resources['ram_bytes']}
                        terminate_process_tree(process);return
            threading.Thread(target=measure_memory,daemon=True).start()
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
            if stdout_eof and not cancelled():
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
            if cancelled() or (job.get('result') or {}).get('status')=='cancelled':job['status']='cancelled'
            elif code is not None and code!=0:
                details=' ('+job['worker_signal_name']+')' if job.get('worker_signal_name') else ''
                if stdout_eof:details+='; log: '+str(worker_log)
                raise RuntimeError('Render worker exited with '+str(code)+details+': '+''.join(lines)[-3500:])
            elif stdout_eof and code is None:raise RuntimeError('Render worker closed stdout without a result and did not exit within 1 second; log: '+str(worker_log)+': '+''.join(lines)[-3500:])
            elif (job.get('result') or {}).get('status')=='failed':raise RuntimeError(job['result'].get('error','Native render failed'))
            else:
                metadata=out/'frame.json'
                if metadata.exists():job['result']=json.loads(read_text(metadata))
                if not job['result']:raise RuntimeError('Worker returned no retained frame metadata')
                verify_retained(job['input_manifest']);verify_retained(job['compiled_manifest'])
                job['output_artifacts']={}
                for name in ('frame.png','frame.json','snapshot.json'):
                    path=out/name
                    if path.is_file():
                        with path.open('rb') as stream:job['output_artifacts'][name]=hashlib.file_digest(stream,'sha256').hexdigest()
                job['status']='completed' if job['revision']==self.current_revision and job['source_id']==self.current_source_id else 'completed_stale'
                fresh=current_job_state(job);job.update({k:v for k,v in fresh.items() if k in {'status','is_current','current_revision','current_basis_error'}})
                if job['status']=='completed':self._latest=copy.deepcopy(job['result']);self._latest['job_id']=jid;self._latest['output_dir']=str(out)
        except Exception as exc:job['status']='cancelled' if cancelled() else 'failed';job['error']=str(exc) if job['status']=='failed' else None
        finally:
            monitor_stop.set()
            cleanup_errors=[]
            try:
                if lease is not None:
                    if process is not None:lease.measured(pid=process.pid,peak_rss_bytes=job.get('peak_worker_rss_bytes',0))
                    if self._worker_holder[0] is not None and job.get('status') in {'completed','completed_stale'}:
                        lease.idle()
                    else:
                        if self._worker_holder[0] is not None:_cleanup_worker(self._worker_holder)
                        lease.release()
            except Exception as exc:
                cleanup_errors.append('native resources: '+str(exc))
                try:_cleanup_worker(self._worker_holder)
                except Exception as retire_error:cleanup_errors.append('worker retirement: '+str(retire_error))
                try:
                    if lease is not None:lease.release()
                except Exception as release_error:cleanup_errors.append('reservation release: '+str(release_error))
            finally:
                try:
                    if slot is not None:slot.__exit__(None,None,None)
                except Exception as exc:cleanup_errors.append('project slot: '+str(exc))
                finally:
                    if acquired:self.render_lock.release()
            if cleanup_errors:
                job['status']='failed';job['error']='; '.join(filter(None,[job.get('error'),*cleanup_errors]))
            job['finished_at']=time.time();job.pop('_process',None)
            if job.get('_detached_owner'):
                job['_terminal_status']=job['status'];job['status']='finalizing'
            try:self._notify(job)
            finally:job['_done'].set()
    def _run_export(self,jid,source):
        from .resource_pool import resource_lineage
        with resource_lineage(self.jobs[jid].get('resource_lineage')):
            return self._run_export_owned(jid,source)

    def _run_export_owned(self,jid,source):
        job=self.jobs[jid];out=Path(job['output_dir']);cancel=Path(job['request']['cancel_path'])
        try:
            from .provenance import source_basis,verify_retained
            from .video import export_video
            from .store import ProjectStore
            from .workflow import ProjectWorkflow
            store=ProjectStore.open(job['project_dir']);workflow=ProjectWorkflow(store)
            # Required view renders use the same manager and native slot, so
            # compute them before acquiring the export's slot. A queued stale
            # input must not generate observations for a newer goal.
            if not cancel.exists() and source_basis(store.snapshot(),job['project_dir'])['fingerprint']==job['input_basis']['fingerprint']:
                workflow.ensure_observations(self,cancel_path=cancel)
            def finalize_candidate(candidate,report):
                return workflow.finalize(candidate,'video',observed_validation=report,
                                         input_basis=job['input_basis'],publish_to=job['request']['path'],cancel_path=cancel)
            with self.render_lock,project_native_slot(job['project_dir'],cancel):
                _cleanup_worker(self._worker_holder,graceful=True)
                verify_retained(job['input_manifest'])
                if cancel.exists():job['status']='cancelled';return
                job.update(status='rendering',started_at=time.time());self._notify(job)
                def progress(event):job['progress']=event;self._notify(job)
                result=export_video(source,job['project_dir'],job['request']['path'],job['settings'],cancel,progress,
                                    input_basis=job['basis'],finalize_candidate=finalize_candidate)
                verify_retained(job['input_manifest']);job['result']=result
                job['status']=result.get('goal_status',result.get('status','failed'))
                for key in ('goal_status','acceptance','receipt_path'):
                    if key in result:job[key]=copy.deepcopy(result[key])
                if job['status']=='completed':
                    fresh=current_job_state(job);job.update({k:v for k,v in fresh.items() if k in {'status','is_current','current_revision','current_basis_error'}})
                elif job['status'] not in {'candidate','cancelled','failed','validation_failed'}:job['status']='failed';job['error']='Exporter returned a nonterminal result'
                if result.get('error'):job['error']=result['error']
        except Exception as exc:job['status']='cancelled' if cancel.exists() else 'failed';job['error']=None if cancel.exists() else str(exc)
        finally:
            job['finished_at']=time.time()
            if job.get('_detached_owner'):
                job['_terminal_status']=job['status'];job['status']='finalizing'
            self._notify(job);job['_done'].set()
    def cancel(self,jid):
        with self.lock:
            state=self.status(jid)
            if state['status'] in TERMINAL:return state
            local=self.jobs.get(jid);job=local if local and not local.get('detached') else state
            job['cancel_requested']=True
            cancel=Path(job.get('request',{}).get('cancel_path',Path(job['output_dir'])/'cancel.request'));cancel.write_text('cancel')
            process=job.get('_process') if local and not local.get('detached') else None
            if process and process.poll() is None:terminate_process_tree(process)
            if local and not local.get('detached'):self._notify(job)
            state.update(cancel_requested=True,status='cancelling');return state
    def status(self,jid,project_dir=None):
        with self.lock:
            local=self.jobs.get(jid)
            if local and not local.get('detached'):return current_job_state(local)
            roots=[str(Path(project_dir).resolve())] if project_dir is not None else list(self.project_dirs)
            for root in roots:
                try:return persisted_job(root,jid)
                except KeyError:continue
            raise KeyError(jid)
    def list_jobs(self,project_dir=None):
        roots=[str(Path(project_dir).resolve())] if project_dir is not None else list(self.project_dirs)
        records={};basis_context={}
        for root in roots:
            for parent in ('renders','exports'):
                for path in (Path(root)/parent).glob('*/job.json'):
                    try:
                        data=json.loads(read_text(path));data.update(output_dir=str(path.parent),project_dir=root)
                        records[data['id']]=current_job_state(data,basis_context=basis_context)
                    except (ValueError,OSError,KeyError):continue
        for jid,job in self.jobs.items():
            if not job.get('detached') and job['project_dir'] in roots:records[jid]=current_job_state(job,basis_context=basis_context)
        return sorted(records.values(),key=lambda j:j.get('created_at',0))
    def latest_frame(self):return copy.deepcopy(self._latest)
    def set_current_revision(self,revision,source_id=None):
        self.current_revision=revision
        if source_id is not None:self.current_source_id=source_id
    def close(self):
        self._closing.set()
        self._resource_stop.set()
        local=[job for job in list(self.jobs.values()) if not job.get('detached')]
        for job in local:
            if job['status'] not in TERMINAL:self.cancel(job['id'])
        # Join the idle reaper before touching the same worker holder. A
        # terminal status can precede finally releasing the project's native
        # file lock, especially on Windows where open handles block removal.
        monitor=getattr(self,'_resource_thread',None)
        if monitor is not None and monitor is not threading.current_thread():
            monitor.join(timeout=15)
            if monitor.is_alive():raise RuntimeError('Native resource monitor did not retire')
        idle=self.render_lock.acquire(blocking=False)
        failure=None
        try:_cleanup_worker(self._worker_holder,graceful=idle)
        except Exception as exc:failure=exc
        finally:
            if idle:self.render_lock.release()
        for job in local:
            done=job.get('_done')
            if done is not None and not done.wait(timeout=15):
                failure=failure or RuntimeError('Local native job did not retire: '+job['id'])
        acquired=self.render_lock.acquire(timeout=15)
        if acquired:self.render_lock.release()
        else:failure=failure or RuntimeError('External native operation did not retire')
        if failure is not None:raise failure
    def wait(self,jid,timeout=300):
        # Do not let a short-lived CLI exit between setting the terminal status
        # in memory and persisting it to job.json.
        job=self.jobs.get(jid)
        if job and not job.get('detached'):
            if not job['_done'].wait(timeout):raise TimeoutError(jid)
        else:
            deadline=time.monotonic()+timeout
            while self.status(jid)['status'] not in TERMINAL:
                if time.monotonic()>deadline:raise TimeoutError(jid)
                time.sleep(.05)
            if job and job.get('_owner_process'):
                try:job['_owner_process'].wait(timeout=3)
                except subprocess.TimeoutExpired:pass
        return self.status(jid)


def _run_persisted(path):
    path=Path(path).resolve();started=time.monotonic()
    while not (path.parent/'start.request').exists():
        if time.monotonic()-started>30:raise RuntimeError('Owner handoff was not committed')
        time.sleep(.01)
    job=json.loads(read_text(path))
    if job.get('owner_pid')!=os.getpid() or job.get('owner_identity')!=_process_identity(os.getpid()):
        raise RuntimeError('Persisted job owner identity mismatch')
    manager=RenderManager(job['project_dir']);job['_done']=threading.Event();job['_detached_owner']=True
    manager.jobs[job['id']]=job;manager.current_revision=job['revision'];manager.current_source_id=job['source_id']
    source=json.loads((path.parent/'source.json').read_text(encoding='utf-8'))
    try:
        if job.get('kind')=='export.video':manager._run_export(job['id'],source)
        else:manager._run(job['id'],source)
    finally:
        try:
            _cleanup_worker(manager._worker_holder,graceful=True)
            from .renderer import release_native_resources
            release_native_resources()
            job['status']=job.pop('_terminal_status',job['status'])
            job['resources_retired']=True
        except Exception as exc:
            job['status']='failed';job['error']='Job owner resource finalization failed: '+str(exc)
        job['finished_at']=time.time();manager._notify(job)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--run-job',required=True)
    _run_persisted(parser.parse_args().run_job)

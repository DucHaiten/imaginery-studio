"""Cross-process FIFO admission, native ownership and sampled memory evidence.

Reservations are explicit estimates. RSS polling observes overruns and can
terminate a worker; it is not an operating-system hard allocation limit.
"""
from __future__ import annotations
import contextlib
from contextvars import ContextVar
import ctypes
import getpass
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import uuid
from .file_lock import exclusive_file_lock
from .store import atomic_json, digest

KEYS=('cpu','ram_bytes','vram_bytes')
SCHEDULER_SETTINGS={'threads','memory_budget_bytes','vram_budget_bytes','resource_timeout_seconds'}
_RESOURCE_LINEAGE=ContextVar('imaginery_resource_lineage',default=None)


def current_lineage():
    record=_RESOURCE_LINEAGE.get()
    return json.loads(json.dumps(record)) if record is not None else None


@contextlib.contextmanager
def resource_lineage(record):
    """Propagate an owner-issued identity without accepting a caller-owned age."""
    if record is not None:
        if not isinstance(record,dict) or not isinstance(record.get('lineage_id'),str) or not record['lineage_id'] or not isinstance(record.get('owner_scope'),str) or not record['owner_scope']:
            raise ValueError('Resource lineage context needs an issued identity and owner scope')
        record=json.loads(json.dumps(record,allow_nan=False))
    token=_RESOURCE_LINEAGE.set(record)
    try:yield current_lineage()
    finally:_RESOURCE_LINEAGE.reset(token)


def _identity(pid):
    from .jobs import _process_identity
    return _process_identity(pid)


def _integer(value,name,minimum=0):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or int(value)!=value or value<minimum:
        raise ValueError(name+' must be a finite integer of at least '+str(minimum))
    return int(value)


def _windows_kernel():
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
    return kernel


def resident_bytes(pid):
    """Current resident bytes for one process, or None when it cannot be read."""
    try:
        if os.name=='nt':
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(name,ctypes.c_size_t) for name in
                    ('peak','working','quota_peak_paged','quota_paged','quota_peak_nonpaged','quota_nonpaged','pagefile','peak_pagefile')]
            kernel=_windows_kernel();handle=kernel.OpenProcess(0x1000|0x0010,False,int(pid))
            if not handle:return None
            counter=Counters();counter.cb=ctypes.sizeof(counter)
            psapi=ctypes.WinDLL('psapi',use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype=wintypes.BOOL
            try:return int(counter.working) if psapi.GetProcessMemoryInfo(handle,ctypes.byref(counter),counter.cb) else None
            finally:kernel.CloseHandle(handle)
        fields=(Path('/proc')/str(int(pid))/'statm').read_text().split()
        return int(fields[1])*os.sysconf('SC_PAGE_SIZE')
    except (OSError,ValueError,IndexError):return None


def _process_parents():
    result={}
    if os.name=='nt':
        from ctypes import wintypes
        class Entry(ctypes.Structure):
            _fields_=[('size',wintypes.DWORD),('usage',wintypes.DWORD),('pid',wintypes.DWORD),('heap',ctypes.c_size_t),
                ('module',wintypes.DWORD),('threads',wintypes.DWORD),('parent',wintypes.DWORD),('priority',wintypes.LONG),
                ('flags',wintypes.DWORD),('executable',wintypes.WCHAR*260)]
        kernel=_windows_kernel()
        kernel.CreateToolhelp32Snapshot.argtypes=[wintypes.DWORD,wintypes.DWORD];kernel.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
        kernel.Process32FirstW.argtypes=[wintypes.HANDLE,ctypes.POINTER(Entry)];kernel.Process32FirstW.restype=wintypes.BOOL
        kernel.Process32NextW.argtypes=kernel.Process32FirstW.argtypes;kernel.Process32NextW.restype=wintypes.BOOL
        handle=kernel.CreateToolhelp32Snapshot(2,0)
        if handle in (None,ctypes.c_void_p(-1).value):return result
        try:
            entry=Entry();entry.size=ctypes.sizeof(entry);valid=kernel.Process32FirstW(handle,ctypes.byref(entry))
            while valid:
                result[int(entry.pid)]=int(entry.parent);valid=kernel.Process32NextW(handle,ctypes.byref(entry))
        finally:kernel.CloseHandle(handle)
    else:
        for path in Path('/proc').glob('[0-9]*/stat'):
            try:result[int(path.parent.name)]=int(path.read_text().rsplit(')',1)[1].split()[1])
            except (OSError,ValueError,IndexError):continue
    return result


def process_tree_memory(pid):
    """Sample a native worker and descendants, including its LuxCore child."""
    pid=int(pid);parents=_process_parents();selected={pid}
    while True:
        extended=selected|{child for child,parent in parents.items() if parent in selected}
        if extended==selected:break
        selected=extended
    values={str(child):value for child in selected if (value:=resident_bytes(child)) is not None}
    return {'rss_bytes':sum(values.values()),'processes':values,'sampled_at':time.time(),
            'scope':'sum of process resident sets; shared mappings are conservatively counted per process'}


def _terminate_orphan(row):
    pid=row.get('measured_pid');identity=row.get('worker_identity')
    if not pid or not identity or _identity(pid)!=identity:return
    try:
        if os.name=='nt':
            subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],capture_output=True,timeout=5)
        elif row.get('owns_process_group') and os.getpgid(pid)==pid:
            os.killpg(pid,signal.SIGTERM)
        else:os.kill(pid,signal.SIGTERM)
    except (OSError,subprocess.TimeoutExpired):pass


def hardware_capacity():
    cpu=len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else os.cpu_count() or 1
    quota=Path('/sys/fs/cgroup/cpu.max')
    if quota.is_file():
        amount,period=quota.read_text().split()
        if amount!='max':cpu=min(cpu,max(1,math.floor(int(amount)/int(period))))
    if os.name=='nt':
        from ctypes import wintypes
        class Memory(ctypes.Structure):
            _fields_=[('length',wintypes.DWORD),('load',wintypes.DWORD)]+[(key,ctypes.c_ulonglong) for key in
                ('total','available','total_page','available_page','total_virtual','available_virtual','extended')]
        memory=Memory();memory.length=ctypes.sizeof(memory);kernel=_windows_kernel()
        kernel.GlobalMemoryStatusEx.argtypes=[ctypes.POINTER(Memory)];kernel.GlobalMemoryStatusEx.restype=wintypes.BOOL
        if not kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):raise ctypes.WinError(ctypes.get_last_error())
        ram=int(memory.total)
    else:ram=os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')
    memory_max=Path('/sys/fs/cgroup/memory.max')
    if memory_max.is_file() and memory_max.read_text().strip()!='max':ram=min(ram,int(memory_max.read_text()))
    return {'cpu':cpu,'ram_bytes':int(ram*.75),'vram_bytes':0,'gpu_groups':{},
            'ram_policy':'75 percent of physical/cgroup total','gpu_policy':'conservative shared vendor groups across native backend aliases'}


class ResourcePool:
    def __init__(self,root=None,capacity=None):
        namespace=os.readlink('/proc/self/ns/pid') if Path('/proc/self/ns/pid').exists() else 'host'
        default=Path(tempfile.gettempdir())/('imaginery-resources-'+digest([getpass.getuser(),namespace])[:12])
        self.root=Path(root or os.environ.get('IMAGINERY_RESOURCE_STATE') or default).resolve()
        self.root.mkdir(parents=True,exist_ok=True);self.path=self.root/'state.json';self.lock=self.root/'state.lock'
        with exclusive_file_lock(self.lock):
            if not self.path.exists():
                cap=dict(capacity or hardware_capacity())
                for key,env in [('cpu','IMAGINERY_CPU_BUDGET'),('ram_bytes','IMAGINERY_RAM_BUDGET_BYTES'),('vram_bytes','IMAGINERY_VRAM_BUDGET_BYTES')]:
                    if os.environ.get(env):cap[key]=min(cap[key],_integer(int(os.environ[env]),env,0 if key=='vram_bytes' else 1))
                for key in KEYS:cap[key]=_integer(cap[key],key,0 if key=='vram_bytes' else 1)
                atomic_json(self.path,{'schema':'imaginery.resources/2','capacity':cap,'leases':{},'queue':[],'sequence':0})
            elif capacity and any(self._read()['capacity'][k]!=capacity[k] for k in KEYS):
                raise ValueError('Resource pool capacity is already established')

    def _read(self):return json.loads(self.path.read_text())

    def _prune(self,state):
        orphans=[]
        for key,row in list(state['leases'].items()):
            if _identity(row['owner_pid'])==row['owner_identity']:continue
            pid=row.get('measured_pid');identity=row.get('worker_identity')
            if pid and identity and _identity(pid)==identity:
                row['state']='orphaned';row['evict_requested']=True;orphans.append(dict(row))
            else:del state['leases'][key]
        state['queue']=[row for row in state['queue'] if _identity(row['owner_pid'])==row['owner_identity']]
        return orphans

    def status(self):
        with exclusive_file_lock(self.lock):
            state=self._read();orphans=self._prune(state);atomic_json(self.path,state)
        for row in orphans:_terminate_orphan(row)
        return {**state,'reserved':{key:sum(row['resources'][key] for row in state['leases'].values()) for key in KEYS}}

    def register_gpus(self,devices):
        """Use one conservative vendor budget across CUDA/OpenCL aliases."""
        groups={}
        for device in devices:
            if device.get('device_type')=='cpu':continue
            amount=int(device.get('memory_bytes') or 0)
            if amount<=0:continue
            group='gpu:'+str(device.get('vendor') or 'unknown').lower()
            groups[group]=min(groups.get(group,amount),amount)
        groups={key:int(value*.75) for key,value in groups.items()}
        with exclusive_file_lock(self.lock):
            state=self._read();self._prune(state);capacity=state['capacity']
            if state['leases'] and groups!=capacity.get('gpu_groups',{}) and any(row['resources']['vram_bytes'] for row in state['leases'].values()):
                raise ValueError('GPU inventory changed while native VRAM is still reserved')
            capacity['gpu_groups']=groups;capacity['vram_bytes']=sum(groups.values())
            if os.environ.get('IMAGINERY_VRAM_BUDGET_BYTES'):
                capacity['vram_bytes']=min(capacity['vram_bytes'],_integer(int(os.environ['IMAGINERY_VRAM_BUDGET_BYTES']),'VRAM budget'))
            atomic_json(self.path,state)

    def new_lineage(self,owner_scope,work_id,*,parent_lineage=None):
        """Issue a durable ready-work age; a real child inherits its parent's age."""
        if not isinstance(owner_scope,str) or not owner_scope or not isinstance(work_id,str) or not work_id:
            raise ValueError('Work lineage needs an owned task scope and work identity')
        with exclusive_file_lock(self.lock):
            state=self._read();lineages=state.setdefault('lineages',{})
            parent=lineages.get(parent_lineage) if parent_lineage else None
            if parent_lineage and (parent is None or parent['owner_scope']!=owner_scope):
                raise ValueError('Split work must inherit an existing lineage in the same owner scope')
            existing=next((key for key,row in lineages.items() if row['owner_scope']==owner_scope and row['work_id']==work_id),None)
            if existing:
                if lineages[existing].get('parent_lineage')!=parent_lineage:raise ValueError('One work identity cannot change its lineage parent')
                return copy_lineage(existing,lineages[existing])
            if len(lineages)>=100000:raise ValueError('Finite resource lineage history requires owner compaction before adding more work')
            state['sequence']+=1;identity=uuid.uuid4().hex
            row={'owner_scope':owner_scope,'work_id':work_id,'label':work_id,'parent_lineage':parent_lineage,
                 'root_lineage':parent['root_lineage'] if parent else identity,
                 'age_sequence':parent['age_sequence'] if parent else state['sequence'],
                 'ready_at':parent['ready_at'] if parent else time.time(),'created_at':time.time()}
            lineages[identity]=row;atomic_json(self.path,state)
            return copy_lineage(identity,row)

    def rename_lineage(self,lineage_id,owner_scope,label):
        if not isinstance(label,str) or not label:raise ValueError('Work label must be nonempty text')
        with exclusive_file_lock(self.lock):
            state=self._read();row=state.get('lineages',{}).get(lineage_id)
            if row is None or row['owner_scope']!=owner_scope:raise ValueError('Work lineage does not belong to this task scope')
            row['label']=label
            for ticket in state['queue']:
                if ticket.get('lineage_id')==lineage_id:ticket['label']=label
            atomic_json(self.path,state);return copy_lineage(lineage_id,row)

    def split_lineage(self,lineage_id,owner_scope,work_ids):
        if not isinstance(work_ids,list) or not 1<=len(work_ids)<=128 or not all(isinstance(x,str) and x for x in work_ids) or len(work_ids)!=len(set(work_ids)):
            raise ValueError('A finite split needs one to 128 distinct child work identities')
        return [self.new_lineage(owner_scope,work_id,parent_lineage=lineage_id) for work_id in work_ids]

    def acquire(self,resources=None,*,label='task',cancel=None,timeout=None,retained=None,on_evict_retained=None,
                lineage_id=None,lineage_scope=None):
        if lineage_id is None:
            inherited=current_lineage()
            if inherited is not None:lineage_id=inherited['lineage_id'];lineage_scope=inherited['owner_scope']
        if lineage_id is not None and (not isinstance(lineage_id,str) or not lineage_id):
            raise ValueError('Resource lineage identity must be nonempty text')
        supplied=resources or {};resources={key:_integer(supplied.get(key,0),key) for key in KEYS}
        group=supplied.get('gpu_group')
        if group is not None:resources['gpu_group']=str(group)
        if not any(resources[key] for key in KEYS):raise ValueError('Resource request must contain a positive allocation')
        if timeout is not None and (not math.isfinite(timeout) or timeout<0):raise ValueError('Resource timeout must be finite and nonnegative')
        owner=os.getpid();identity=_identity(owner)
        if not identity:raise RuntimeError('Cannot establish resource owner identity')
        ticket=uuid.uuid4().hex;start=time.monotonic();lease_id=retained.id if retained else uuid.uuid4().hex
        with exclusive_file_lock(self.lock):
            state=self._read();self._prune(state);capacity=state['capacity']
            exceeded=[key for key in KEYS if resources[key]>capacity[key]]
            if group is not None and resources['vram_bytes']>capacity.get('gpu_groups',{}).get(group,0):exceeded.append('gpu_group')
            if exceeded:raise ValueError('Requested resources exceed installed capacity: '+', '.join(exceeded))
            if retained:
                row=state['leases'].get(lease_id)
                if retained.pool.root!=self.root or not row or row['owner_pid']!=owner or row['owner_identity']!=identity or row['state']!='idle':
                    raise ValueError('Retained memory is not an idle lease owned by this process')
            state['sequence']+=1;sequence=state['sequence']
            lineage=state.get('lineages',{}).get(lineage_id) if lineage_id else None
            if lineage_id and (lineage is None or lineage['owner_scope']!=lineage_scope):
                raise ValueError('Resource work has no admitted lineage in the claimed owner scope')
            state['queue'].append({'ticket':ticket,'sequence':sequence,'owner_pid':owner,'owner_identity':identity,
                'resources':resources,'lease_id':lease_id,'label':label,'lineage_id':lineage_id,
                'lineage_age_sequence':lineage['age_sequence'] if lineage else sequence,
                'lineage_root':lineage['root_lineage'] if lineage else None})
            state['queue'].sort(key=lambda row:(row.get('lineage_age_sequence',row['sequence']),row['sequence']))
            atomic_json(self.path,state)
        try:
            while True:
                if cancel and cancel():raise InterruptedError('Resource admission cancelled')
                release_retained=False
                with exclusive_file_lock(self.lock):
                    state=self._read();orphans=self._prune(state)
                    used={key:sum(row['resources'][key] for lid,row in state['leases'].items() if lid!=lease_id) for key in KEYS}
                    first=bool(state['queue'] and state['queue'][0]['ticket']==ticket)
                    fits=all(used[key]+resources[key]<=state['capacity'][key] for key in KEYS)
                    if group is not None:
                        reserved=sum(row['resources']['vram_bytes'] for lid,row in state['leases'].items()
                            if lid!=lease_id and row['resources'].get('gpu_group')==group)
                        fits=bool(fits and reserved+resources['vram_bytes']<=state['capacity']['gpu_groups'][group])
                    cached=state['leases'].get(lease_id)
                    if cached and retained and (not first or cached.get('evict_requested')):
                        release_retained=True
                    elif first and fits:
                        state['queue'].pop(0)
                        binding={key:cached[key] for key in ('measured_pid','worker_identity','owns_process_group','peak_rss_bytes') if cached and key in cached}
                        state['leases'][lease_id]={'owner_pid':owner,'owner_identity':identity,'resources':resources,'label':label,
                            'state':'active','admitted_at':time.time(),'wait_seconds':time.monotonic()-start,'sequence':sequence,
                            'lineage_id':lineage_id,'lineage_age_sequence':lineage['age_sequence'] if lineage else sequence,
                            'lineage_root':lineage['root_lineage'] if lineage else None,**binding}
                        atomic_json(self.path,state);return ResourceLease(self,lease_id)
                    if first and not fits:
                        for lid,row in state['leases'].items():
                            if lid!=lease_id and row['state']=='idle':row['evict_requested']=True
                    atomic_json(self.path,state)
                for row in orphans:_terminate_orphan(row)
                if release_retained:
                    if on_evict_retained is None:raise RuntimeError('Queued retained memory must be retired before promotion; supply on_evict_retained')
                    on_evict_retained();retained=None
                if timeout is not None and time.monotonic()-start>=timeout:raise TimeoutError('Resource admission deadline expired')
                time.sleep(.025)
        finally:
            with exclusive_file_lock(self.lock):
                state=self._read();state['queue']=[row for row in state['queue'] if row['ticket']!=ticket];atomic_json(self.path,state)


def copy_lineage(identity,row):
    return {'lineage_id':identity,**json.loads(json.dumps(row))}


class ResourceLease:
    def __init__(self,pool,lease_id):self.pool=pool;self.id=lease_id
    def record(self):return self.pool.status()['leases'].get(self.id)
    def idle(self):
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();row=state['leases'].get(self.id)
            if row:
                row['resources']['cpu']=0;row['state']='idle';row['idle_since']=time.time();atomic_json(self.pool.path,state)
    def bind_process(self,pid,*,owns_process_group=False):
        identity=_identity(pid)
        if identity is None:raise ValueError('Native resource process is not alive')
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();row=state['leases'].get(self.id)
            if row:
                row.update(measured_pid=int(pid),worker_identity=identity,owns_process_group=bool(owns_process_group));atomic_json(self.pool.path,state)
    def measured(self,*,pid,peak_rss_bytes):
        value=_integer(peak_rss_bytes,'sampled peak RSS')
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();row=state['leases'].get(self.id)
            if row:
                row.update(measured_pid=int(pid),worker_identity=_identity(pid),peak_rss_bytes=max(value,row.get('peak_rss_bytes',0)),
                    memory_measurement='sampled process RSS, not an OS hard allocation bound');atomic_json(self.pool.path,state)
    def release(self):
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();state['leases'].pop(self.id,None);atomic_json(self.pool.path,state)
    def __enter__(self):return self
    def __exit__(self,*exc):self.release()


def native_request(source,settings=None,*,pool=None,selection=None,project_dir=None,details=False):
    settings={**source.get('render',{}),**(settings or {})};pool=pool or ResourcePool()
    width=_integer(settings.get('width',960),'width',1);height=_integer(settings.get('height',540),'height',1)
    geometry=0
    for entity in source.get('entities',[]):
        mesh=entity.get('params',{}).get('source_mesh',{})
        geometry+=len(mesh.get('vertices',[]))*160+len(mesh.get('faces',[]))*64
    fields=sum(int(material.get('field_resolution',1024))**2*96 for material in source.get('materials',{}).values() if material.get('fields'))
    files=set();textures=0
    def visit(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if key=='path' and isinstance(item,str):files.add(item)
                else:visit(item)
        elif isinstance(value,list):
            for item in value:visit(item)
    visit(source.get('entities',[]));visit(source.get('materials',{}))
    for name in files:
        path=Path(name);path=path if path.is_absolute() else Path(project_dir or '.')/path
        if not path.is_file():continue
        if path.suffix.lower() in {'.ply','.obj','.glb','.gltf','.serialized','.curves','.hair'}:
            geometry+=path.stat().st_size*4
        elif path.suffix.lower() in {'.png','.jpg','.jpeg','.tiff','.tif','.bmp','.webp'}:
            from PIL import Image
            with Image.open(path) as image:textures+=image.width*image.height*16
        else:textures+=path.stat().st_size*8
    parts={'runtime_baseline':512000000,'film_and_working_buffers':width*height*(288 if settings.get('denoise') else 192),
           'geometry_and_acceleration':geometry*4,'procedural_fields':fields*2,'textures_and_decode':textures*2}
    estimate=max(768000000,sum(parts.values()));capacity=pool.status()['capacity']
    ram=_integer(settings.get('memory_budget_bytes',estimate),'memory_budget_bytes',1)
    cpu=_integer(settings.get('threads',int(os.environ.get('IMAGINERY_RENDER_THREADS',min(8,capacity['cpu'])))),'threads',1)
    cpu=min(capacity['cpu'],cpu);resources={'cpu':cpu,'ram_bytes':ram,'vram_bytes':0}
    if selection is None:
        from .devices import select_backend
        selection=select_backend(settings,source=source)
    if selection['device_type']!='cpu':
        from .devices import enumerate_devices
        pool.register_gpus(enumerate_devices());capacity=pool.status()['capacity']
        group='gpu:'+str(selection.get('vendor') or 'unknown').lower()
        if not selection.get('memory_bytes') or not capacity.get('gpu_groups',{}).get(group):
            raise ValueError('Selected GPU did not report a usable native VRAM capacity')
        resources.update(vram_bytes=_integer(settings.get('vram_budget_bytes',estimate),'vram_budget_bytes',1),gpu_group=group)
    elif settings.get('vram_budget_bytes',0):raise ValueError('CPU render cannot reserve a GPU-specific budget')
    result={'resources':resources,'estimated_ram_bytes':estimate,'estimate_components':parts,'selection':selection,
        'memory_enforcement':'sampled process-tree RSS; over-budget workers are terminated when observed',
        'gpu_memory_enforcement':'native-device capacity reservations; no unmeasured hardware peak claim'}
    return result if details else resources


@contextlib.contextmanager
def admitted(resources=None,**kwargs):
    lease=ResourcePool().acquire(resources or {'cpu':1,'ram_bytes':128000000},**kwargs)
    try:yield lease
    finally:lease.release()

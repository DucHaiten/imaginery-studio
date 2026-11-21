"""Cross-process FIFO admission and retained native-memory ownership.

Reservations are explicit estimates. Resident process measurements are separate
evidence; a reservation is never represented as a measured allocation.
"""
from __future__ import annotations
import contextlib
import ctypes
import getpass
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
from .file_lock import exclusive_file_lock
from .store import atomic_json,digest

KEYS=('cpu','ram_bytes','vram_bytes')

def _identity(pid):
    from .jobs import _process_identity
    return _process_identity(pid)

def resident_bytes(pid):
    try:
        if os.name=='nt':
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(name,ctypes.c_size_t) for name in ('peak','working','quota_peak_paged','quota_paged','quota_peak_nonpaged','quota_nonpaged','pagefile','peak_pagefile')]
            kernel=ctypes.WinDLL('kernel32',use_last_error=True);kernel.OpenProcess.restype=wintypes.HANDLE
            handle=kernel.OpenProcess(0x1000|0x0010,False,int(pid));counter=Counters();counter.cb=ctypes.sizeof(counter)
            try:
                return int(counter.working) if handle and ctypes.WinDLL('psapi').GetProcessMemoryInfo(handle,ctypes.byref(counter),counter.cb) else None
            finally:
                if handle:kernel.CloseHandle(handle)
        fields=(Path('/proc')/str(pid)/'statm').read_text().split()
        return int(fields[1])*os.sysconf('SC_PAGE_SIZE')
    except (OSError,ValueError,IndexError):return None

def hardware_capacity():
    cpu=len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else os.cpu_count() or 1
    quota=Path('/sys/fs/cgroup/cpu.max')
    if quota.is_file():
        amount,period=quota.read_text().split()
        if amount!='max':cpu=min(cpu,max(1,math.floor(int(amount)/int(period))))
    if os.name=='nt':
        class Memory(ctypes.Structure):
            _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(key,ctypes.c_ulonglong) for key in ('total','available','total_page','available_page','total_virtual','available_virtual','extended')]
        memory=Memory();memory.length=ctypes.sizeof(memory);ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory));ram=int(memory.total)
    else:ram=os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')
    memory_max=Path('/sys/fs/cgroup/memory.max')
    if memory_max.is_file() and memory_max.read_text().strip()!='max':ram=min(ram,int(memory_max.read_text()))
    gpu=0;device=None
    try:
        probe=subprocess.run(['nvidia-smi','--query-gpu=uuid,memory.total','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2)
        if probe.returncode==0 and probe.stdout.strip():
            device,total=probe.stdout.strip().splitlines()[0].split(',');gpu=int(float(total))*1048576;device=device.strip()
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return {'cpu':cpu,'ram_bytes':int(ram*.75),'vram_bytes':int(gpu*.75),'gpu_device':device}

class ResourcePool:
    def __init__(self,root=None,capacity=None):
        self.root=Path(root or os.environ.get('IMAGINERY_RESOURCE_STATE') or Path(tempfile.gettempdir())/('imaginery-resources-'+digest(getpass.getuser())[:12]))
        self.root.mkdir(parents=True,exist_ok=True);self.path=self.root/'state.json';self.lock=self.root/'state.lock'
        with exclusive_file_lock(self.lock):
            if not self.path.exists():
                cap=capacity or hardware_capacity()
                for key,env in [('cpu','IMAGINERY_CPU_BUDGET'),('ram_bytes','IMAGINERY_RAM_BUDGET_BYTES'),('vram_bytes','IMAGINERY_VRAM_BUDGET_BYTES')]:
                    if os.environ.get(env):cap[key]=min(cap[key],int(os.environ[env]))
                atomic_json(self.path,{'schema':'imaginery.resources/1','capacity':cap,'leases':{},'queue':[],'sequence':0})
            elif capacity and any(self._read()['capacity'][k]!=capacity[k] for k in KEYS):raise ValueError('Resource pool capacity is already established')

    def _read(self):return json.loads(self.path.read_text())

    def _prune(self,state):
        for key,row in list(state['leases'].items()):
            if _identity(row['owner_pid'])!=row['owner_identity']:del state['leases'][key]
        state['queue']=[row for row in state['queue'] if _identity(row['owner_pid'])==row['owner_identity']]

    def status(self):
        with exclusive_file_lock(self.lock):
            state=self._read();self._prune(state);atomic_json(self.path,state)
        return {**state,'reserved':{key:sum(row['resources'][key] for row in state['leases'].values()) for key in KEYS}}

    def acquire(self,resources=None,*,label='task',cancel=None,timeout=None,retained=None):
        resources={key:int((resources or {}).get(key,0)) for key in KEYS}
        if any(value<0 for value in resources.values()) or not any(resources.values()):raise ValueError('Resource request must be finite positive allocation')
        owner=os.getpid();identity=_identity(owner);ticket=uuid.uuid4().hex;start=time.monotonic();lease_id=retained.id if retained else uuid.uuid4().hex
        with exclusive_file_lock(self.lock):
            state=self._read();self._prune(state)
            exceeded=[key for key in KEYS if resources[key]>state['capacity'][key]]
            if exceeded:raise ValueError('Requested resources exceed installed capacity: '+', '.join(exceeded))
            if retained and lease_id not in state['leases']:raise ValueError('Retained memory owner has already been released')
            state['sequence']+=1;state['queue'].append({'ticket':ticket,'sequence':state['sequence'],'owner_pid':owner,'owner_identity':identity,'resources':resources,'lease_id':lease_id,'label':label});atomic_json(self.path,state)
        try:
            while True:
                if cancel and cancel():raise InterruptedError('Resource admission cancelled')
                if timeout is not None and time.monotonic()-start>=timeout:raise TimeoutError('Resource admission deadline expired')
                with exclusive_file_lock(self.lock):
                    state=self._read();self._prune(state)
                    used={key:sum(row['resources'][key] for lid,row in state['leases'].items() if lid!=lease_id) for key in KEYS}
                    first=state['queue'] and state['queue'][0]['ticket']==ticket
                    fits=all(used[key]+resources[key]<=state['capacity'][key] for key in KEYS)
                    if first and fits:
                        state['queue'].pop(0);state['leases'][lease_id]={'owner_pid':owner,'owner_identity':identity,'resources':resources,'label':label,'state':'active','admitted_at':time.time(),'wait_seconds':time.monotonic()-start,'sequence':state['sequence']}
                        atomic_json(self.path,state);return ResourceLease(self,lease_id)
                    if first and not fits:
                        for lid,row in state['leases'].items():
                            if lid!=lease_id and row['state']=='idle':row['evict_requested']=True
                    atomic_json(self.path,state)
                time.sleep(.025)
        finally:
            with exclusive_file_lock(self.lock):
                state=self._read();state['queue']=[row for row in state['queue'] if row['ticket']!=ticket];atomic_json(self.path,state)

class ResourceLease:
    def __init__(self,pool,lease_id):self.pool=pool;self.id=lease_id
    def record(self):return self.pool.status()['leases'].get(self.id)
    def idle(self):
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();row=state['leases'].get(self.id)
            if row:row['resources']['cpu']=0;row['state']='idle';row['idle_since']=time.time();atomic_json(self.pool.path,state)
    def measured(self,*,pid,peak_rss_bytes):
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();row=state['leases'].get(self.id)
            if row:row.update(measured_pid=pid,peak_rss_bytes=max(peak_rss_bytes,row.get('peak_rss_bytes',0)));atomic_json(self.pool.path,state)
    def release(self):
        with exclusive_file_lock(self.pool.lock):
            state=self.pool._read();state['leases'].pop(self.id,None);atomic_json(self.pool.path,state)
    def __enter__(self):return self
    def __exit__(self,*exc):self.release()

def native_request(source,settings=None):
    settings={**source.get('render',{}),**(settings or {})};capacity=ResourcePool().status()['capacity']
    width=int(settings.get('width',960));height=int(settings.get('height',540));geometry=0
    for entity in source.get('entities',[]):
        mesh=entity.get('params',{}).get('source_mesh',{});geometry+=len(mesh.get('vertices',[]))*160+len(mesh.get('faces',[]))*64
    fields=sum(int(m.get('field_resolution',0))**2*96 for m in source.get('materials',{}).values())
    estimate=max(768000000,512000000+width*height*192+geometry*4+fields*2)
    ram=int(settings.get('memory_budget_bytes',min(capacity['ram_bytes'],estimate)))
    gpu=settings.get('device','cpu') in {'cuda','gpu','optix'} or settings.get('device')=='auto' and bool(capacity['vram_bytes'])
    return {'cpu':min(capacity['cpu'],max(1,int(settings.get('threads',os.environ.get('IMAGINERY_RENDER_THREADS',min(8,capacity['cpu'])))))),
            'ram_bytes':ram,'vram_bytes':int(settings.get('vram_budget_bytes',min(capacity['vram_bytes'],estimate))) if gpu else 0}

@contextlib.contextmanager
def admitted(resources=None,**kwargs):
    lease=ResourcePool().acquire(resources or {'cpu':1,'ram_bytes':128000000},**kwargs)
    try:yield lease
    finally:lease.release()

"""Owned native simulation process, isolated Play state and durable event replay."""
from __future__ import annotations
import hashlib
import hmac
import json
import math
import os
import re
from pathlib import Path
import secrets
import subprocess
import sys
import time
import uuid
from multiprocessing.connection import Client
from .store import atomic_json,digest
from .file_lock import exclusive_file_lock
from .provenance import source_basis

class EngineHost:
    def __init__(self,store):
        self.store=store;self.folder=store.project_dir/'history'/'enginehost';self.folder.mkdir(parents=True,exist_ok=True)

    def _folder(self,wid):
        if not isinstance(wid,str) or len(wid)!=32 or any(c not in '0123456789abcdef' for c in wid):raise ValueError('Invalid world identity')
        folder=self.folder/wid
        if not (folder/'config.json').is_file():raise ValueError('Unknown world')
        return folder

    def create(self,args):
        wid=uuid.uuid4().hex;folder=self.folder/wid;folder.mkdir()
        source=self.store.snapshot();config={'id':wid,'project_id':source['id'],'source':source,
          'source_basis':source_basis(source,self.store.project_dir),'project_dir':str(self.store.project_dir),
          'settings':args,'implementation':'bullet-3.2.7+imaginery-host/1','created_at':time.time()}
        atomic_json(folder/'config.json',config);(folder/'auth.key').write_bytes(secrets.token_bytes(32))
        self._start(folder);return self._rpc(folder,{'operation':'state'})

    def _start(self,folder):
        with exclusive_file_lock(folder/'launch.lock'):
            try:
                return self._rpc(folder,{'operation':'ping'},restart=False)
            except (OSError,EOFError,ValueError,ConnectionError,FileNotFoundError):pass
            env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(x) for x in sys.path if x)
            with (folder/'worker.log').open('ab') as log:
                child=subprocess.Popen([sys.executable,'-m','imaginery.engine_worker',str(folder)],stdout=log,stderr=log,env=env,start_new_session=os.name!='nt')
            end=time.monotonic()+30
            while time.monotonic()<end:
                if child.poll() is not None:raise RuntimeError('Native world worker failed: '+(folder/'worker.log').read_text(errors='replace')[-2000:])
                try:return self._rpc(folder,{'operation':'ping'},restart=False)
                except (OSError,EOFError,ValueError,FileNotFoundError,ConnectionError):time.sleep(.03)
            raise TimeoutError('Native world owner did not start')

    def _rpc(self,folder,message,restart=True):
        try:
            endpoint=json.loads((folder/'owner.json').read_text());conn=Client(('127.0.0.1',endpoint['port']),authkey=(folder/'auth.key').read_bytes())
        except (OSError,EOFError,ValueError,FileNotFoundError,ConnectionError):
            if not restart:raise
            self._start(folder);return self._rpc(folder,message,False)
        try:
            conn.send(message)
            if not conn.poll(message.get('timeout',120)):raise TimeoutError('Native world operation timed out; state is retained by its owner')
            response=conn.recv()
        finally:conn.close()
        if response.get('error'):raise RuntimeError(response['error'])
        return response['result']

    def dispatch(self,name,args):
        if name=='world.create':return self.create(args)
        folder=self._folder(args['world_id']);operation=name.split('.',1)[1]
        if operation=='load':
            checkpoint=json.loads(Path(args['path']).read_text());payload=checkpoint['payload']
            key=(folder/'auth.key').read_bytes()
            if not hmac.compare_digest(checkpoint['signature'],hmac.new(key,digest(payload).encode(),hashlib.sha256).hexdigest()):raise ValueError('World checkpoint signature mismatch')
            if payload['world_id']!=args['world_id']:raise ValueError('Checkpoint belongs to another world')
            return self._rpc(folder,{'operation':'restore','checkpoint':payload})
        return self._rpc(folder,{'operation':operation,**args})

    def verify_outcome(self,world_id,event_id):
        if not isinstance(event_id,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',event_id):raise ValueError('Invalid event identity')
        folder=self._folder(world_id);event=json.loads((folder/'outcomes'/(event_id+'.json')).read_text())
        payload=event['payload'];key=(folder/'auth.key').read_bytes()
        if not hmac.compare_digest(event['signature'],hmac.new(key,digest(payload).encode(),hashlib.sha256).hexdigest()):raise ValueError('World outcome integrity failed')
        if payload['project_id']!=self.store.source['id']:raise ValueError('World outcome project mismatch')
        journal=json.loads((folder/'events.json').read_text())
        accepted=next((e for e in journal if e['request']['event_id']==event_id),None)
        if accepted is None or accepted['result_hash']!=digest(payload):raise ValueError('World outcome is not in the current accepted journal')
        return payload

    def project_outcome(self,args):
        with exclusive_file_lock(self._folder(args['world_id'])/'outbox.lock'):
            return self._project_outcome(args)

    def _project_outcome(self,args):
        outcome=self.verify_outcome(args['world_id'],args['event_id'])
        outbox=self._folder(args['world_id'])/'outbox.json';rows=json.loads(outbox.read_text()) if outbox.exists() else {}
        key=outcome['event_id']
        self.store.refresh();data=self.store.source.get('workflow',{}).get('ncl',{});branch=data.get('active_branch','main')
        row=rows.setdefault(key,{'status':'pending','outcome':outcome})
        if row['outcome']!=outcome:raise ValueError('Outbox outcome differs from the accepted world event')
        if 'request' not in row:
            request={'event_id':'world:'+outcome['world_id']+':'+key,'kind':'authored_canon',
                     'delta':{'world_observations':{outcome['world_id']:{key:outcome}}},'branch':branch}
            # Preserve already accepted legacy projection identities when
            # resuming a project created before namespaced event IDs.
            for name,b in data.get('branches',{}).items():
                for event in b.get('events',[]):
                    payload=event['payload']
                    if payload.get('event_id')=='world:'+key and payload.get('delta',{}).get('world_observations',{}).get(key)==outcome:
                        request={'event_id':payload['event_id'],'kind':'authored_canon','delta':payload['delta'],'branch':name}
            row['request']=request
        request=dict(row['request']);branch=request['branch']
        if data and branch not in data['branches']:raise ValueError('The bound narrative delivery branch is absent: '+branch)
        request['expected_version']=data.get('branches',{}).get(branch,{}).get('version',0)
        # Freeze the destination before attempting the inbox transaction. A
        # retry after a crash or a branch switch delivers exactly this event.
        row['status']='pending';atomic_json(outbox,rows)
        result=self.store.execute('ncl.commit',request,self.store.source['revision'])
        row['status']='delivered';row['ncl_revision']=result['revision'];atomic_json(outbox,rows)
        # Repeating the accepted inbox event is idempotent. It also restores
        # the projection after an authoring undo removed its accepted delta;
        # a cached outbox flag alone does not prove current delivery.
        return {'delivery':row['status'],'event_id':key,'world_id':outcome['world_id'],
                'branch':branch,'ncl_event_id':request['event_id'],'ncl_revision':result['revision'],
                'reused':result.get('result',{}).get('idempotent',False)}

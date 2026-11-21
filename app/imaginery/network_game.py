"""Authenticated ordered gameplay packets on a real loopback TCP endpoint."""
from __future__ import annotations
import copy
import hashlib
import hmac
import json
import secrets
import socket
import socketserver
import threading
import uuid
from .store import atomic_json,digest

class NetworkAuthority:
    def __init__(self,world):
        self.world=world;self.path=world.folder/'network_peers.json'
        self.peers=json.loads(self.path.read_text()) if self.path.is_file() else {}
        authority=self
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(15)
                while True:
                    line=self.rfile.readline(1048577)
                    if not line:return
                    if len(line)>1048576:return
                    try:result=authority.receive(json.loads(line))
                    except Exception as exc:result={'error':type(exc).__name__+': '+str(exc)}
                    self.wfile.write((json.dumps(result,allow_nan=False,separators=(',',':'))+'\n').encode());self.wfile.flush()
        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address=False;daemon_threads=True
        self.server=Server(('127.0.0.1',0),Handler);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def connect(self,args):
        actor=args.get('entity_id')
        if actor not in self.world.bodies:raise ValueError('Peer actor does not exist in this world')
        pid=uuid.uuid4().hex;key=secrets.token_bytes(32).hex();self.peers[pid]={'key':key,'entity_id':actor,'last_sequence':0,'requests':{},'revoked':False}
        atomic_json(self.path,self.peers)
        return {'peer_id':pid,'token':key,'address':list(self.server.server_address),'world_id':self.world.config['id'],'sequence':0,'model':'authoritative accepted-event replication; ordered per-peer input'}

    def receive(self,packet):
        payload=packet.get('payload',{});pid=payload.get('peer_id');peer=self.peers.get(pid)
        if not peer or peer['revoked']:raise PermissionError('Unknown or revoked peer')
        signature=hmac.new(bytes.fromhex(peer['key']),digest(payload).encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature,packet.get('signature','')):raise PermissionError('Packet authentication failed')
        if payload.get('world_id')!=self.world.config['id']:raise PermissionError('Packet world identity mismatch')
        seq=payload.get('sequence')
        if type(seq) is not int or seq<1:raise ValueError('Packet sequence must be a positive integer')
        with self.world.lock:
            if str(seq) in peer['requests']:
                prior=peer['requests'][str(seq)]
                if prior['hash']!=digest(payload):raise ValueError('Packet sequence reused with different content')
                result=prior['result']
            else:
                if seq!=peer['last_sequence']+1:raise ValueError('Out-of-order packet sequence')
                request=copy.deepcopy(payload['request']);operation=request.get('operation')
                if operation not in {'state','action','navigate','interact'}:raise PermissionError('Peer operation is not authorized')
                if operation!='state':
                    if request.get('entity_id',peer['entity_id'])!=peer['entity_id']:raise PermissionError('Peer cannot control another actor')
                    request['entity_id']=peer['entity_id'];request['event_id']='net-'+pid+'-'+str(seq)
                result=self.world.handle(request)
                peer['last_sequence']=seq;peer['requests'][str(seq)]={'hash':digest(payload),'result':result}
                # Recent packet replies are bounded; physical accepted event IDs
                # remain in the world journal and are never applied twice.
                for old in sorted(peer['requests'],key=int)[:-256]:peer['requests'].pop(old)
                atomic_json(self.path,self.peers)
            reply={'world_id':self.world.config['id'],'peer_id':pid,'sequence':seq,'result':result}
            return {'payload':reply,'signature':hmac.new(bytes.fromhex(peer['key']),digest(reply).encode(),hashlib.sha256).hexdigest()}

    def revoke_all(self):
        for p in self.peers.values():p['revoked']=True
        atomic_json(self.path,self.peers)

    def close(self):self.server.shutdown();self.server.server_close()

class WorldPeer:
    """Independent client used by games and qualification, with no store access."""
    def __init__(self,connection):
        self.connection=connection;self.sequence=connection.get('sequence',0)

    def request(self,operation,*,sequence=None,**args):
        sequence=self.sequence+1 if sequence is None else sequence;c=self.connection
        payload={'peer_id':c['peer_id'],'world_id':c['world_id'],'sequence':sequence,'request':{'operation':operation,**args}}
        key=bytes.fromhex(c['token']);packet={'payload':payload,'signature':hmac.new(key,digest(payload).encode(),hashlib.sha256).hexdigest()}
        with socket.create_connection(tuple(c['address']),timeout=15) as stream:
            stream.sendall((json.dumps(packet,separators=(',',':'))+'\n').encode());reply=json.loads(stream.makefile('rb').readline(16777216))
        if reply.get('error'):raise RuntimeError(reply['error'])
        expected=hmac.new(key,digest(reply['payload']).encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,reply.get('signature','')):raise ValueError('Network response authentication failed')
        if reply['payload']['peer_id']!=c['peer_id'] or reply['payload']['sequence']!=sequence:raise ValueError('Network response binding mismatch')
        self.sequence=max(self.sequence,sequence);return reply['payload']['result']

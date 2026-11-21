"""Durable capability promotion and an actual idempotent local activation target.

The SQLite coordinator is authoritative for capability versions, decisions and
the delivery outbox. The separate target ledger is what ordinary resolution
observes as activated. A missing acknowledgement never reverses a committed
decision. This is an owned local CPU/storage profile, not a power-loss, arbitrary
native isolation, remote target or physical GPU durability qualification.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .file_lock import exclusive_file_lock
from .provenance import file_sha256
from .store import atomic_json,digest

SCHEMA='imaginery.capability-coordinator/1'


def _json(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def _value(text):return json.loads(text)


@contextmanager
def _connection(path):
    connection=sqlite3.connect(path,timeout=30,isolation_level=None)
    connection.row_factory=sqlite3.Row
    try:
        mode=connection.execute('PRAGMA journal_mode=WAL').fetchone()[0]
        connection.execute('PRAGMA synchronous=FULL')
        connection.execute('PRAGMA foreign_keys=ON')
        if str(mode).lower()!='wal' or connection.execute('PRAGMA synchronous').fetchone()[0]!=2:
            raise RuntimeError('Capability SQLite storage did not admit WAL/FULL')
        yield connection
    finally:connection.close()


class CapabilityCoordinator:
    def __init__(self,store):
        self.store=store;self.folder=store.project_dir/'history'/'capabilities';self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'coordinator.sqlite3';self.target=self.folder/'activation.sqlite3';self.projection=self.folder/'registry.json'
        self._initialize()

    def _initialize(self):
        with exclusive_file_lock(self.folder/'coordinator-init.lock'):
            with _connection(self.path) as db:
                db.executescript('''
                    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS versions (version_id TEXT PRIMARY KEY,provider_id TEXT NOT NULL,body_hash TEXT NOT NULL,record_json TEXT NOT NULL,created_ns INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS heads (provider_id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES versions(version_id),generation INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS outbox (operation_id TEXT PRIMARY KEY,generation INTEGER NOT NULL,payload_json TEXT NOT NULL,payload_hash TEXT NOT NULL,status TEXT NOT NULL,ack_json TEXT,error TEXT,created_ns INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS uses (use_id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES versions(version_id),receipt_json TEXT NOT NULL,created_ns INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS leases (lease_id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES versions(version_id),owner_pid INTEGER NOT NULL,input_hash TEXT,started_ns INTEGER NOT NULL,finished_ns INTEGER,outcome TEXT);
                ''')
                if db.execute("SELECT value FROM meta WHERE key='initialized'").fetchone():return
                legacy=_value(self.projection.read_text()) if self.projection.is_file() else {'generation':0,'providers':{}}
                db.execute('BEGIN IMMEDIATE')
                try:
                    generation=0
                    for provider in legacy.get('providers',{}).values():
                        record=copy.deepcopy(provider);old_uses=record.pop('uses',[]);record.pop('expected_hash',None)
                        for key in ('coordinator_version_id','coordinator_generation','activation_status'):record.pop(key,None)
                        record['state']='SCOPED_ROUTABLE_PENDING_REUSE'
                        self._verify_provider(record)
                        version_id=digest(record);generation+=1;created=time.time_ns()
                        db.execute('INSERT INTO versions VALUES (?,?,?,?,?)',(version_id,record['id'],record['implementation_hash'],_json(record),created))
                        db.execute('INSERT INTO heads VALUES (?,?,?)',(record['id'],version_id,generation))
                        payload={'provider':record,'version_id':version_id,'generation':generation,'kind':'activate'}
                        operation_id='migration-'+digest(payload)
                        db.execute('INSERT INTO outbox VALUES (?,?,?,?,?,?,?,?)',(operation_id,generation,_json(payload),digest(payload),'pending',None,None,created))
                        for receipt in old_uses:
                            self._verify_run(receipt,record)
                            receipt=copy.deepcopy(receipt)
                            receipt['reuse_kind']='qualification_input_repeated' if receipt['input_hash'] in {q['input_hash'] for q in record['qualification']} else 'independent_normal_route'
                            db.execute('INSERT OR IGNORE INTO uses VALUES (?,?,?,?)',(digest(receipt),version_id,_json(receipt),created))
                    settings={'sqlite_version':sqlite3.sqlite_version,'journal_mode':db.execute('PRAGMA journal_mode').fetchone()[0],
                              'synchronous':db.execute('PRAGMA synchronous').fetchone()[0],
                              'compile_options':[row[0] for row in db.execute('PRAGMA compile_options')],
                              'profile':'Owned local SQLite WAL/FULL process-crash profile; power loss and storage firmware unqualified.'}
                    db.executemany('INSERT INTO meta VALUES (?,?)',[('initialized','1'),('generation',str(generation)),('storage_profile',_json(settings)),
                        ('legacy_source_hash',file_sha256(self.projection) if self.projection.is_file() else 'absent')])
                    db.commit()
                except BaseException:db.rollback();raise

    def _body_path(self,provider):
        path=provider.get('path') or provider.get('implementation_path')
        if not path:raise ValueError('Capability promotion requires an actual owned body path')
        return self.store.resolve(path)

    def _verify_run(self,receipt,provider):
        folder=Path(receipt.get('run_path','')).resolve();owned=(self.store.project_dir/'recipes'/'factory'/'runs').resolve()
        if not folder.is_relative_to(owned):raise ValueError('Qualification must come from an owned actual Factory run')
        files={name:folder/name for name in ('input.json','output.json','receipt.json','stdout.txt','stderr.txt')}
        if not all(path.is_file() for path in files.values()):raise ValueError('Factory run is missing actual execution artifacts')
        disk=_value(files['receipt.json'].read_text());inputs=_value(files['input.json'].read_text());outputs=_value(files['output.json'].read_text())
        for key in ('input_hash','output_hash','body_hash','process_exit_code','run_path'):
            if receipt.get(key)!=disk.get(key):raise ValueError('Qualification receipt differs from the retained actual run')
        if disk.get('process_exit_code')!=0 or disk.get('body_hash')!=provider.get('implementation_hash'):
            raise ValueError('Qualification is not a successful run of the selected actual body')
        if digest(inputs)!=disk['input_hash'] or digest(outputs)!=disk['output_hash']:
            raise ValueError('Actual Factory input/output bytes changed since observation')
        return inputs,outputs

    def _verify_provider(self,provider):
        if provider.get('kind')!='factory' or not isinstance(provider.get('id'),str) or not provider['id']:
            raise ValueError('This promotion profile admits owned Factory bodies only')
        body=self._body_path(provider)
        if not body.is_file() or file_sha256(body)!=provider.get('implementation_hash'):
            raise ValueError('Actual provider body changed before promotion/activation')
        qualification=provider.get('qualification',[])
        if len(qualification)<2 or len({row.get('input_hash') for row in qualification})<2:
            raise ValueError('Independent actual qualification inputs are required for promotion')
        from .capabilities import _check_result
        for row in qualification:
            _,output=self._verify_run(row,provider)
            checks=row.get('checks',[])
            if not checks or not all(_check_result(output,check) for check in checks):
                raise ValueError('Actual qualification output does not satisfy its retained predicates')
        _json(provider)
        return True

    @staticmethod
    def _query(db,definition):
        if set(definition)-{'operation','prefix','denotation'}:raise ValueError('Unsupported exact capability query domain')
        members=[]
        for row in db.execute('SELECT h.provider_id,h.version_id,v.body_hash,v.record_json FROM heads h JOIN versions v USING(version_id)'):
            record=_value(row['record_json'])
            if 'operation' in definition and row['provider_id']!=definition['operation']:continue
            if 'prefix' in definition and not row['provider_id'].startswith(definition['prefix']):continue
            if 'denotation' in definition and not any(value.get('contract',{}).get('denotation')==definition['denotation'] for value in record.get('semantic_signature',{}).get('outputs',{}).values()):continue
            members.append({'id':row['provider_id'],'version_id':row['version_id'],'body_hash':row['body_hash']})
        members.sort(key=lambda x:x['id'])
        return {'definition':copy.deepcopy(definition),'members':members,'membership_sha256':digest(members),'complete':True,'empty':not members}

    def query(self,definition):
        with _connection(self.path) as db:return self._query(db,definition)

    def _check_conditions(self,db,conditions):
        if set(conditions)-{'queries','read_files','source_sha256','control_files'}:raise ValueError('Unknown promotion precondition')
        for witness in conditions.get('queries',[]):
            current=self._query(db,witness['definition'])
            if not witness.get('complete') or current['membership_sha256']!=witness['membership_sha256']:
                raise ValueError('Promotion positive/negative query membership is stale')
        for witness in conditions.get('read_files',[])+conditions.get('control_files',[]):
            path=self.store.resolve(witness['path'])
            current=file_sha256(path) if path.is_file() else None
            if current!=witness['sha256']:raise ValueError('Promotion read/control bytes changed')
        if conditions.get('source_sha256'):
            source=_value((self.store.project_dir/'project.json').read_text())
            if digest(source)!=conditions['source_sha256']:raise ValueError('Promotion current source basis changed')

    def promote(self,provider,*,expected_hash=None,conditions=None,operation_id=None,hook=None):
        record=copy.deepcopy(provider);previous_hash=record.pop('expected_hash',None);expected_hash=expected_hash or previous_hash;record.pop('uses',None)
        for key in ('coordinator_version_id','coordinator_generation','activation_status'):record.pop(key,None)
        record['state']='SCOPED_ROUTABLE_PENDING_REUSE'
        self._verify_provider(record);version_id=digest(record);conditions=copy.deepcopy(conditions or {})
        operation_id=operation_id or uuid.uuid4().hex
        if not isinstance(operation_id,str) or not operation_id:raise ValueError('Promotion needs a stable operation identity')
        decided=None
        with self.store.lock,exclusive_file_lock(self.store.project_dir/'history'/'transaction.lock'):
            with _connection(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    previous=db.execute('SELECT * FROM outbox WHERE operation_id=?',(operation_id,)).fetchone()
                    if previous:
                        payload=_value(previous['payload_json'])
                        if payload['version_id']!=version_id:raise ValueError('One promotion operation cannot carry two payloads')
                        decided={'operation_id':operation_id,'version_id':version_id,'generation':previous['generation']};db.rollback()
                    else:
                        old=db.execute('SELECT v.body_hash FROM heads h JOIN versions v USING(version_id) WHERE h.provider_id=?',(record['id'],)).fetchone()
                        if old and expected_hash!=old['body_hash']:raise ValueError('Factory replacement needs exact predecessor implementation')
                        if not old and expected_hash:raise ValueError('Expected predecessor does not exist')
                        if hook:hook('before_validation')
                        self._check_conditions(db,conditions);self._verify_provider(record)
                        generation=int(db.execute("SELECT value FROM meta WHERE key='generation'").fetchone()[0])+1
                        created=time.time_ns();payload={'provider':record,'version_id':version_id,'generation':generation,'kind':'activate'}
                        db.execute('INSERT OR IGNORE INTO versions VALUES (?,?,?,?,?)',(version_id,record['id'],record['implementation_hash'],_json(record),created))
                        db.execute('INSERT INTO heads VALUES (?,?,?) ON CONFLICT(provider_id) DO UPDATE SET version_id=excluded.version_id,generation=excluded.generation',(record['id'],version_id,generation))
                        db.execute('INSERT INTO outbox VALUES (?,?,?,?,?,?,?,?)',(operation_id,generation,_json(payload),digest(payload),'pending',None,None,created))
                        db.execute("UPDATE meta SET value=? WHERE key='generation'",(str(generation),))
                        if hook:hook('before_commit')
                        db.commit();decided={'operation_id':operation_id,'version_id':version_id,'generation':generation}
                except BaseException:db.rollback();raise
        if hook:hook('after_commit')
        deliveries=self.reconcile(operation_id=operation_id,hook=hook)
        activated=bool(deliveries and deliveries[0]['status']=='delivered')
        return {**decided,'decision':'COMMIT_DECIDED','activation':'activated' if activated else 'pending_reconciliation',
                'delivery':deliveries[0] if deliveries else None,'provider':self._current_record(record['id'])}

    def _receive(self,event):
        payload=_value(event['payload_json']);provider=payload['provider'];self._verify_provider(provider)
        with _connection(self.target) as target:
            target.executescript('''
                CREATE TABLE IF NOT EXISTS applied (operation_id TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,receipt_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS active (provider_id TEXT PRIMARY KEY,version_id TEXT NOT NULL,generation INTEGER NOT NULL,record_json TEXT NOT NULL);
            ''')
            target.execute('BEGIN IMMEDIATE')
            try:
                prior=target.execute('SELECT * FROM applied WHERE operation_id=?',(event['operation_id'],)).fetchone()
                if prior:
                    if prior['payload_hash']!=event['payload_hash']:raise ValueError('Activation identity reused for different bytes')
                    receipt=_value(prior['receipt_json']);target.rollback();return receipt
                existing=target.execute('SELECT generation FROM active WHERE provider_id=?',(provider['id'],)).fetchone()
                applied=not existing or existing['generation']<=event['generation']
                if applied:
                    target.execute('INSERT INTO active VALUES (?,?,?,?) ON CONFLICT(provider_id) DO UPDATE SET version_id=excluded.version_id,generation=excluded.generation,record_json=excluded.record_json',
                        (provider['id'],payload['version_id'],event['generation'],_json(provider)))
                current=target.execute('SELECT version_id,generation,record_json FROM active WHERE provider_id=?',(provider['id'],)).fetchone()
                receipt={'operation_id':event['operation_id'],'payload_hash':event['payload_hash'],'receiver':str(self.target),
                         'observed_version_id':current['version_id'],'observed_generation':current['generation'],
                         'observed_record_sha256':digest(_value(current['record_json'])),'body_sha256':file_sha256(self._body_path(provider)),
                         'applied':applied,'superseded':not applied,'applied_ns':time.time_ns()}
                target.execute('INSERT INTO applied VALUES (?,?,?)',(event['operation_id'],event['payload_hash'],_json(receipt)))
                target.commit();return receipt
            except BaseException:target.rollback();raise

    def reconcile(self,*,operation_id=None,hook=None):
        with exclusive_file_lock(self.folder/'activation-delivery.lock'):
            with _connection(self.path) as db:
                events=list(db.execute('SELECT * FROM outbox WHERE operation_id=? ORDER BY generation',(operation_id,))) if operation_id else list(db.execute("SELECT * FROM outbox WHERE status!='delivered' ORDER BY generation"))
            receipts=[]
            for event in events:
                if event['status']=='delivered':
                    receipts.append({'operation_id':event['operation_id'],'status':'delivered','ack':_value(event['ack_json'])});continue
                try:
                    ack=self._receive(event)
                    if hook:hook('after_receive')
                    with _connection(self.path) as db:
                        db.execute('BEGIN IMMEDIATE');db.execute("UPDATE outbox SET status='delivered',ack_json=?,error=NULL WHERE operation_id=?",(_json(ack),event['operation_id']));db.commit()
                    receipts.append({'operation_id':event['operation_id'],'status':'delivered','ack':ack})
                except Exception as exc:
                    with _connection(self.path) as db:db.execute("UPDATE outbox SET status='uncertain',error=? WHERE operation_id=?",(str(exc),event['operation_id']))
                    receipts.append({'operation_id':event['operation_id'],'status':'uncertain','error':str(exc)})
            self._write_projection()
            return receipts

    def _active_versions(self):
        if not self.target.is_file():return {}
        with _connection(self.target) as db:
            if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='active'").fetchone():return {}
            return {row['provider_id']:row['version_id'] for row in db.execute('SELECT provider_id,version_id FROM active')}

    def _records(self):
        active=self._active_versions()
        with _connection(self.path) as db:
            providers={}
            for row in db.execute('SELECT h.provider_id,h.version_id,h.generation,v.record_json FROM heads h JOIN versions v USING(version_id)'):
                record=_value(row['record_json']);uses=[_value(use[0]) for use in db.execute('SELECT receipt_json FROM uses WHERE version_id=? ORDER BY created_ns',(row['version_id'],))]
                record['uses']=uses;record['coordinator_version_id']=row['version_id'];record['coordinator_generation']=row['generation']
                independent={r['input_hash'] for r in uses if r.get('reuse_kind')=='independent_normal_route'}
                if len(independent)>=2:record['state']='QUALIFIED_NORMAL_REUSE'
                record['activation_status']='active' if active.get(row['provider_id'])==row['version_id'] else 'pending_reconciliation'
                if record['activation_status']!='active':record['state']='ACTIVATION_PENDING'
                providers[record['id']]=record
            generation=int(db.execute("SELECT value FROM meta WHERE key='generation'").fetchone()[0])
            return {'schema':SCHEMA,'generation':generation,'providers':providers,'authority':str(self.path)}

    def _write_projection(self):atomic_json(self.projection,self._records())

    def _current_record(self,provider_id):return self._records()['providers'].get(provider_id)

    def records(self):
        self.reconcile();return self._records()

    def acquire(self,provider_id,body_hash,*,input_hash=None):
        self.reconcile();active=self._active_versions()
        with _connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                row=db.execute('SELECT h.version_id,v.body_hash,v.record_json FROM heads h JOIN versions v USING(version_id) WHERE h.provider_id=?',(provider_id,)).fetchone()
                if not row or row['body_hash']!=body_hash or active.get(provider_id)!=row['version_id']:
                    raise ValueError('Ordinary invocation requires the exact current activated provider')
                self._verify_provider(_value(row['record_json']))
                lease=uuid.uuid4().hex
                db.execute('INSERT INTO leases VALUES (?,?,?,?,?,?,?)',(lease,row['version_id'],os.getpid(),input_hash,time.time_ns(),None,None));db.commit()
                return {'lease_id':lease,'version_id':row['version_id'],'body_hash':body_hash,'owner_pid':os.getpid()}
            except BaseException:db.rollback();raise

    def release(self,lease,outcome):
        with _connection(self.path) as db:
            cursor=db.execute('UPDATE leases SET finished_ns=?,outcome=? WHERE lease_id=? AND version_id=? AND finished_ns IS NULL',
                             (time.time_ns(),str(outcome),lease['lease_id'],lease['version_id']))
            if cursor.rowcount!=1:raise ValueError('Capability execution lease is absent or already retired')

    def record_use(self,provider_id,body_hash,receipt,*,lease=None):
        with _connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                if lease:
                    row=db.execute('SELECT v.record_json,l.version_id FROM leases l JOIN versions v USING(version_id) WHERE l.lease_id=? AND l.finished_ns IS NULL',(lease['lease_id'],)).fetchone()
                else:row=db.execute('SELECT v.record_json,h.version_id FROM heads h JOIN versions v USING(version_id) WHERE h.provider_id=?',(provider_id,)).fetchone()
                if not row:raise ValueError('Normal use has no admitted live provider version')
                provider=_value(row['record_json'])
                if provider['id']!=provider_id or provider['implementation_hash']!=body_hash:raise ValueError('Normal use is bound to another provider body')
                self._verify_run(receipt,provider);record=copy.deepcopy(receipt)
                prior_inputs={q['input_hash'] for q in provider['qualification']}
                record['reuse_kind']='qualification_input_repeated' if record['input_hash'] in prior_inputs else 'independent_normal_route'
                identity=digest({'version_id':row['version_id'],'run_path':record['run_path']})
                db.execute('INSERT OR IGNORE INTO uses VALUES (?,?,?,?)',(identity,row['version_id'],_json(record),time.time_ns()))
                count=len({_value(r[0])['input_hash'] for r in db.execute('SELECT receipt_json FROM uses WHERE version_id=?',(row['version_id'],)) if _value(r[0]).get('reuse_kind')=='independent_normal_route'})
                db.commit()
            except BaseException:db.rollback();raise
        self._write_projection()
        return {'provider_state':'QUALIFIED_NORMAL_REUSE' if count>=2 else 'SCOPED_ROUTABLE_PENDING_REUSE',
                'version_id':row['version_id'],'receipt':record}

    def versions(self,provider_id):
        with _connection(self.path) as db:
            output=[]
            for row in db.execute('SELECT * FROM versions WHERE provider_id=? ORDER BY created_ns',(provider_id,)):
                record=_value(row['record_json']);leases=[dict(lease) for lease in db.execute('SELECT * FROM leases WHERE version_id=?',(row['version_id'],))]
                output.append({'version_id':row['version_id'],'provider':record,'leases':leases,
                               'live_or_uncertain_lease_count':sum(lease['finished_ns'] is None for lease in leases)})
            return output

    def storage_profile(self):
        with _connection(self.path) as db:return _value(db.execute("SELECT value FROM meta WHERE key='storage_profile'").fetchone()[0])

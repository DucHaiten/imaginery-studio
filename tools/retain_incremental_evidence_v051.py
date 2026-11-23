"""Build and replay exact incremental evidence using published archive objects.

The replayer is standard-library-only. It reads the supplied predecessor and
delta manifests/parts; historical absolute source paths are provenance only.
The builder requires explicit writer settlement, uses the established archive
core, and never mutates source files. A replayed tree is immutable evidence;
unpack its retained portable ZIP into a separate project before editing.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import zipfile

ARCHIVE_SCHEMA='imaginery.native-diagnosis-retention.v1'
SCHEMA='imaginery.incremental-evidence-replay.v1'
HEX=re.compile(r'[0-9a-f]{64}')
TRANSIENT={'.locks','__pycache__','.pytest_cache'}


def read_json(path):
    return json.loads(Path(path).read_text())


def json_bytes(value):
    return (json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def safe_relative(value):
    if not isinstance(value,str) or not value or '\\' in value or any(ord(c)<32 for c in value):
        raise ValueError('Invalid relative evidence path')
    path=PurePosixPath(value)
    if not path.parts or path.is_absolute() or path.as_posix()!=value or any(p in {'.','..'} or ':' in p for p in path.parts):
        raise ValueError('Unsafe relative evidence path: '+value)
    return path


def safe_root(path):
    path=Path(path).absolute()
    current=Path(path.anchor)
    for component in path.parts[1:]:
        current=current/component
        if current.is_symlink():
            raise ValueError('Symlink in evidence root: '+str(current))
    return path


def safe_child(root,relative):
    path=safe_root(root)
    for component in safe_relative(relative).parts:
        path=path/component
        if path.is_symlink():
            raise ValueError('Symlink in evidence path: '+str(path))
    return path


def write_new(path,value):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as stream:
        stream.write(json_bytes(value))


def file_record(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Required regular source file: '+str(path))
    before=path.stat()
    result={'path':str(path),'bytes':before.st_size,'sha256':sha(path),'mode':stat.S_IMODE(before.st_mode)}
    after=path.stat()
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise ValueError('Source changed while hashing: '+str(path))
    return result


class PartStream(io.RawIOBase):
    """Seekable verified archive parts, without a second assembled archive."""
    def __init__(self,root,parts):
        self.root=root
        self.parts=parts
        self.offsets=[]
        offset=0
        for row in parts:
            self.offsets.append(offset)
            offset+=row['bytes']
        self.length=offset
        self.position=0
    def readable(self):return True
    def seekable(self):return True
    def tell(self):return self.position
    def seek(self,offset,whence=0):
        value=offset if whence==0 else self.position+offset if whence==1 else self.length+offset if whence==2 else -1
        if value<0:raise ValueError('Invalid archive seek')
        self.position=value
        return value
    def read(self,size=-1):
        remaining=max(0,self.length-self.position) if size<0 else min(size,max(0,self.length-self.position))
        pieces=[]
        while remaining:
            number=bisect.bisect_right(self.offsets,self.position)-1
            row=self.parts[number]
            local=self.position-self.offsets[number]
            count=min(remaining,row['bytes']-local)
            with safe_child(self.root,row['path']).open('rb') as stream:
                stream.seek(local)
                block=stream.read(count)
            if len(block)!=count:raise ValueError('Archive part changed during read')
            pieces.append(block)
            remaining-=count
            self.position+=count
        return b''.join(pieces)


class Archive:
    """Verify every archive part, index, object, count and member identity."""
    def __init__(self,manifest_path):
        self.manifest_path=safe_root(manifest_path)
        if not self.manifest_path.is_file():raise ValueError('Missing retention manifest')
        self.root=self.manifest_path.parent
        self.manifest_bytes=self.manifest_path.read_bytes()
        self.manifest=json.loads(self.manifest_bytes)
        m=self.manifest
        if m.get('schema')!=ARCHIVE_SCHEMA or not HEX.fullmatch(m.get('archive_sha256','')):
            raise ValueError('Unknown retention manifest')
        parts=m.get('parts')
        if not isinstance(parts,list) or not parts:raise ValueError('Archive parts required')
        seen=set();total=0;digest=hashlib.sha256();self.part_records=[]
        for row in parts:
            path=safe_child(self.root,row['path'])
            if row['path'] in seen or type(row['bytes']) is not int or not 0<row['bytes']<=1000000 or not HEX.fullmatch(row.get('sha256','')):
                raise ValueError('Invalid or duplicate archive part')
            seen.add(row['path'])
            value=path.read_bytes()
            if len(value)!=row['bytes'] or hashlib.sha256(value).hexdigest()!=row['sha256']:
                raise ValueError('Archive part identity mismatch: '+row['path'])
            digest.update(value);total+=len(value)
            self.part_records.append(file_record(path))
        if total!=m['archive_bytes'] or digest.hexdigest()!=m['archive_sha256']:
            raise ValueError('Archive assembled identity mismatch')
        self.stream=PartStream(self.root,parts)
        self.zip=zipfile.ZipFile(self.stream)
        names=self.zip.namelist()
        if len(names)!=len(set(names)):raise ValueError('Duplicate archive member')
        for item in self.zip.infolist():
            safe_relative(item.filename)
            if item.is_dir() or stat.S_ISLNK(item.external_attr>>16):raise ValueError('Nonregular archive member')
        data=self.zip.read('index.json')
        if hashlib.sha256(data).hexdigest()!=m['index_sha256']:raise ValueError('Archive index mismatch')
        self.index=json.loads(data)
        if self.index.get('schema')!=ARCHIVE_SCHEMA:raise ValueError('Archive index schema mismatch')
        self.files={};self.objects={}
        for row in self.index['files']:
            path=safe_relative(row['path']).as_posix()
            if path in self.files or type(row['bytes']) is not int or row['bytes']<0 or not HEX.fullmatch(row.get('sha256','')):
                raise ValueError('Invalid archived file record')
            if row['sha256'] in self.objects and self.objects[row['sha256']]!=row['bytes']:
                raise ValueError('Conflicting object length')
            self.files[path]=row;self.objects[row['sha256']]=row['bytes']
        paths=set(self.files)
        if any(any(p.as_posix() in paths for p in PurePosixPath(path).parents if str(p)!='.') for path in paths):
            raise ValueError('Conflicting archive path ancestry')
        if set(names)!={'index.json'}|{'objects/'+identity for identity in self.objects}:
            raise ValueError('Archive object set mismatch')
        if len(self.files)!=m['retained_file_count'] or len(self.objects)!=m['unique_object_count'] or len(self.index.get('omitted',[]))!=m['omitted_count'] or sum(r['bytes'] for r in self.files.values())!=m['retained_logical_bytes']:
            raise ValueError('Archive counts mismatch')
        for identity,size in self.objects.items():
            count=0;digest=hashlib.sha256()
            with self.zip.open('objects/'+identity) as source:
                while block:=source.read(1048576):count+=len(block);digest.update(block)
            if count!=size or digest.hexdigest()!=identity:raise ValueError('Archive object bytes mismatch')
    def identity(self):
        return {'manifest_sha256':hashlib.sha256(self.manifest_bytes).hexdigest(),'archive_sha256':self.manifest['archive_sha256'],'archive_bytes':self.manifest['archive_bytes'],'index_sha256':self.manifest['index_sha256']}
    def open_object(self,identity,size):
        if self.objects.get(identity)!=size:raise ValueError('Missing or mismatched declared object')
        return self.zip.open('objects/'+identity)
    def file_bytes(self,path):
        row=self.files[path]
        with self.open_object(row['sha256'],row['bytes']) as source:return source.read()
    def unchanged(self):
        if self.manifest_path.read_bytes()!=self.manifest_bytes:raise ValueError('Manifest changed during replay')
        for before in self.part_records:
            if file_record(before['path'])!=before:raise ValueError('Archive parts changed during replay')
    def close(self):
        self.zip.close();self.stream.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def excluded(relative):
    parts=safe_relative(relative).parts
    if any(p in TRANSIENT for p in parts) or parts[-1].endswith('.lock'):
        return 'transient lock or cache; not artifact evidence'
    if tuple(parts[-3:])==('history','workflow','receipt.key'):
        return 'local workflow signing material; only path,size,SHA256 recorded'
    if any(a=='runtime' and b=='python' for a,b in zip(parts,parts[1:])):
        return 'external runtime interpreter excluded under existing retention policy'
    if parts[-1].endswith('.key'):
        raise ValueError('Unclassified key file requires explicit handling')
    return None


def inventory(sources):
    rows=[];omitted=[]
    def walk(source,relative):
        relative=safe_relative(relative).as_posix()
        reason=excluded(relative)
        if source.is_symlink():
            if not reason and not source.name.endswith('current'):
                raise ValueError('Unclassified source symlink: '+str(source))
            omitted.append({'path':relative,'original_path':str(source),'kind':'symlink','target':os.readlink(source),'reason':reason or 'pytest convenience alias; target files selected directly'})
        elif source.is_dir():
            if reason:
                omitted.append({'path':relative,'original_path':str(source),'kind':'directory','recursive':True,'reason':reason})
            else:
                for child in sorted(source.iterdir()):walk(child,relative+'/'+child.name)
        elif source.is_file():
            row=file_record(source);row={'path':relative,'original_path':row.pop('path'),**row}
            if reason:omitted.append({**row,'kind':'file','reason':reason})
            else:rows.append(row)
        else:raise ValueError('Missing or nonregular selected source: '+str(source))
    for item in sources:
        walk(safe_root(item['source']),item['retained_prefix'])
    validate_paths(rows)
    return sorted(rows,key=lambda r:r['path']),sorted(omitted,key=lambda r:r['path'])


def validate_paths(rows):
    seen=set()
    for row in rows:
        path=safe_relative(row['path']).as_posix()
        if path in seen:raise ValueError('Duplicate replay destination')
        seen.add(path)
        if type(row['bytes']) is not int or row['bytes']<0 or not HEX.fullmatch(row.get('sha256','')):
            raise ValueError('Invalid replay byte identity')
        if type(row.get('mode')) is not int or not 0<=row['mode']<=0o777:
            raise ValueError('Unsupported replay file mode')
    if any(any(p.as_posix() in seen for p in PurePosixPath(path).parents if str(p)!='.') for path in seen):
        raise ValueError('Replay file/directory conflict')


def check_nested_zip(stream,label,key_hashes,depth=0):
    if depth>8:raise ValueError('Nested archive requires explicit retention review: '+label)
    with zipfile.ZipFile(stream) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)):raise ValueError('Duplicate nested archive member: '+label)
        for row in archive.infolist():
            safe_relative(row.filename.rstrip('/') if row.is_dir() else row.filename)
            if stat.S_ISLNK(row.external_attr>>16):raise ValueError('Symlink nested archive member: '+label)
            if row.is_dir():continue
            name=label+'!'+row.filename
            if PurePosixPath(row.filename).suffix.lower()=='.key':raise ValueError('Signing-key-like nested member: '+name)
            if row.file_size==32 and hashlib.sha256(archive.read(row)).hexdigest() in key_hashes:
                raise ValueError('Nested archive duplicates omitted signing material')
            if PurePosixPath(row.filename).suffix.lower() in {'.zip','.npz'}:
                check_nested_zip(io.BytesIO(archive.read(row)),name,key_hashes,depth+1)


def nested_records(value):
    if isinstance(value,dict):
        if isinstance(value.get('path'),str) and Path(value['path']).is_absolute() and type(value.get('bytes')) is int and isinstance(value.get('sha256'),str) and HEX.fullmatch(value['sha256']):
            yield {k:value[k] for k in ('path','bytes','sha256')}
        for child in value.values():yield from nested_records(child)
    elif isinstance(value,list):
        for child in value:yield from nested_records(child)


def build(plan_path,destination,predecessor_manifest,core_path):
    plan=read_json(plan_path)
    if plan.get('ready_to_stage') is not True or plan.get('writers_settled') is not True:
        raise ValueError('All selected writers must be explicitly settled before capture')
    for gate in plan.get('json_gates',[]):
        document=read_json(gate['path'])
        for key,expected in gate['equals'].items():
            if document.get(key)!=expected:raise ValueError('Unmet retention gate: '+gate['path']+':'+key)
    stage=safe_root(destination)
    if stage.exists():raise ValueError('Refusing existing delta stage')
    before,omitted=inventory(plan['sources'])
    with Archive(predecessor_manifest) as predecessor:
        rows=[dict(r) for r in before]
        by_hash={r['sha256']:r for r in rows}
        external=[];unresolved=[];observed_external={}
        for row in before:
            if Path(row['path']).name not in {'invocation.json','capture.json','implementation.json'}:
                continue
            for record in nested_records(read_json(row['original_path'])):
                if record['sha256'] in by_hash and by_hash[record['sha256']]['bytes']==record['bytes']:
                    external.append({**record,'resolved':'selected_object'})
                elif predecessor.objects.get(record['sha256'])==record['bytes']:
                    external.append({**record,'resolved':'predecessor_object'})
                    path='external/'+record['sha256']+'/'+Path(record['path']).name
                    if record['sha256'] not in by_hash:
                        original=Path(record['path'])
                        retained_mode=stat.S_IMODE(predecessor.zip.getinfo('objects/'+record['sha256']).external_attr>>16)
                        mode=retained_mode;mode_basis='verified_archive_object_member_mode_original_filesystem_mode_unrecorded'
                        if original.is_file() and not original.is_symlink():
                            observed=file_record(original)
                            if observed['bytes']==record['bytes'] and observed['sha256']==record['sha256']:
                                mode=observed['mode'];mode_basis='observed_exact_external_source'
                                observed_external[record['path']]=observed
                        added={'path':path,'original_path':record['path'],'bytes':record['bytes'],'sha256':record['sha256'],'mode':mode,'mode_basis':mode_basis}
                        rows.append(added);by_hash[record['sha256']]=added
                else:unresolved.append({**record,'declared_by':row['path']})
        if unresolved:
            raise ValueError('Unresolved declared dependency objects; add exact source selections: '+json.dumps(unresolved[:12]))
        validate_paths(rows)
        new={}
        for row in rows:
            row['origin']='predecessor' if predecessor.objects.get(row['sha256'])==row['bytes'] else 'delta'
            if row['origin']=='delta':new.setdefault(row['sha256'],row)
        key_hashes={r['sha256'] for r in omitted if r.get('path','').endswith('/history/workflow/receipt.key') and 'sha256' in r}
        for row in rows:
            if row['sha256'] in key_hashes:raise ValueError('Public object duplicates omitted signing material')
        for row in new.values():
            path=Path(row['original_path'])
            if zipfile.is_zipfile(path):check_nested_zip(path,row['path'],key_hashes)
        stage.mkdir(parents=True)
        object_root=stage/'objects';object_root.mkdir()
        for identity,row in sorted(new.items()):
            original=Path(row['original_path']);actual=file_record(original)
            if any(actual[k]!=row[k] for k in ('bytes','sha256','mode')):raise ValueError('Source changed before staging')
            os.link(original,object_root/identity)
        index={'schema':SCHEMA,'repository_version':plan.get('repository_version'),'application_sha256':plan.get('frozen_application_sha256'),'parent_commit':plan.get('expected_parent_commit'),'parent_tree':plan.get('expected_parent_tree'),'predecessor':predecessor.identity(),'files':sorted(rows,key=lambda r:r['path']),'omitted':omitted,'declared_dependency_closure':external,'original_absolute_paths_are_provenance_only':True,'historical_bytes_rewritten':False,'runtime_policy':plan.get('runtime_policy','Runtime remains an explicitly recorded external dependency.'),'original_logical_bytes':sum(r['bytes'] for r in rows),'new_unique_objects':len(new),'new_unique_bytes':sum(r['bytes'] for r in new.values()),'restoration_policy':'Immutable evidence tree; use its exact portable ZIP for a separately writable project.'}
        write_new(stage/'replay-index.json',index)
        spec=importlib.util.spec_from_file_location('incremental_archive_core',core_path)
        core=importlib.util.module_from_spec(spec);spec.loader.exec_module(core)
        result=core.pack(stage)
        after,omitted_after=inventory(plan['sources'])
        if before!=after or omitted!=omitted_after:raise ValueError('Selected sources changed during archive capture')
        if any(file_record(path)!=record for path,record in observed_external.items()):
            raise ValueError('Observed external dependency source changed during capture')
        predecessor.unchanged()
        return {'schema':'imaginery.incremental-build-receipt.v1','passed':True,'manifest':str(stage/'retained-data-manifest.json'),'archive':result,'predecessor':predecessor.identity(),'selected_files':len(before),'replay_files':len(rows),'new_unique_objects':len(new),'new_unique_bytes':index['new_unique_bytes'],'predecessor_unique_objects':len({r['sha256'] for r in rows if r['origin']=='predecessor'}),'omitted_paths':len(omitted),'source_inventory_stable':True,'producer':file_record(__file__),'core':file_record(core_path),'plan':file_record(plan_path)}


def validate_replay(delta,predecessor):
    if 'replay-index.json' not in delta.files:raise ValueError('Delta has no replay index')
    index=json.loads(delta.file_bytes('replay-index.json'))
    if index.get('schema')!=SCHEMA or index.get('predecessor')!=predecessor.identity():
        raise ValueError('Replay predecessor identity mismatch')
    rows=index.get('files')
    if not isinstance(rows,list):raise ValueError('Replay file index required')
    validate_paths(rows)
    expected_new=set()
    for row in rows:
        origin=row.get('origin')
        if origin not in {'delta','predecessor'}:raise ValueError('Unknown replay object origin')
        archive=delta if origin=='delta' else predecessor
        if archive.objects.get(row['sha256'])!=row['bytes']:raise ValueError('Missing replay object or declared size mismatch')
        if origin=='delta':expected_new.add(row['sha256'])
    expected_paths={'replay-index.json'}|{'objects/'+identity for identity in expected_new}
    if set(delta.files)!=expected_paths:raise ValueError('Unplanned delta files or missing object mapping')
    for identity in expected_new:
        if delta.files['objects/'+identity]['sha256']!=identity:raise ValueError('Delta named object content mismatch')
    if index.get('original_logical_bytes')!=sum(r['bytes'] for r in rows) or index.get('new_unique_objects')!=len(expected_new) or index.get('new_unique_bytes')!=sum(delta.objects[x] for x in expected_new):
        raise ValueError('Replay index counts mismatch')
    return index


def replay(delta_manifest,predecessor_manifest,destination=None):
    target=safe_root(destination) if destination is not None else None
    if target is not None and target.exists():raise ValueError('Replay needs a new destination')
    with Archive(delta_manifest) as delta,Archive(predecessor_manifest) as predecessor:
        index=validate_replay(delta,predecessor)
        if target is not None:
            # All archive/object/path checks finish before the first output write.
            target.mkdir(parents=True)
            owners={}
            for row in index['files']:
                path=safe_child(target,row['path']);path.parent.mkdir(parents=True,exist_ok=True)
                key=(row['sha256'],row['mode'])
                if key in owners:os.link(owners[key],path)
                else:
                    archive=delta if row['origin']=='delta' else predecessor
                    with archive.open_object(row['sha256'],row['bytes']) as source,path.open('xb') as output:
                        shutil.copyfileobj(source,output,1048576)
                    os.chmod(path,row['mode']);owners[key]=path
            checked={}
            for row in index['files']:
                path=safe_child(target,row['path']);s=path.stat();key=(s.st_dev,s.st_ino)
                if key not in checked:checked[key]=sha(path)
                if s.st_size!=row['bytes'] or checked[key]!=row['sha256'] or stat.S_IMODE(s.st_mode)!=row['mode']:
                    raise ValueError('Restored evidence identity/mode mismatch')
        delta.unchanged();predecessor.unchanged()
        return {'schema':'imaginery.incremental-replay-receipt.v1','passed':True,'operation':'restored_and_verified' if target is not None else 'verified_without_materialization','delta':delta.identity(),'predecessor':predecessor.identity(),'destination':str(target) if target is not None else None,'replay_files':len(index['files']),'logical_bytes':sum(r['bytes'] for r in index['files']),'new_unique_objects':index['new_unique_objects'],'predecessor_unique_objects':len({r['sha256'] for r in index['files'] if r['origin']=='predecessor'}),'all_paths_bytes_and_declared_modes_verified':True,'selected_file_modes_observed_before_capture':True,'historical_only_external_modes_from_archive_member_count':sum(r.get('mode_basis','').startswith('verified_archive_object_member_mode') for r in index['files']),'historical_source_files_read':False,'source_paths_used_as_resolvers':False,'live_session_relocation_qualified':False}


def replay_batched(delta_manifest,predecessor_manifest,destination,batch_bytes=256000000):
    """Materialize and read-verify every path in bounded temporary batches.

    The entire archive and global path graph are verified first. Only a batch
    created here, whose complete file set has passed byte/mode verification, is
    removed. Any failure leaves its unverified batch in place for inspection.
    The default full-tree replay above remains a separate available operation.
    """
    if type(batch_bytes) is not int or batch_bytes<=0:
        raise ValueError('Batch byte limit must be a positive integer')
    target=safe_root(destination)
    if target.exists():raise ValueError('Batched replay needs a new destination')
    with Archive(delta_manifest) as delta,Archive(predecessor_manifest) as predecessor:
        index=validate_replay(delta,predecessor)
        groups=collections.OrderedDict()
        for row in index['files']:
            groups.setdefault((row['sha256'],row['mode']),[]).append(row)
        batches=[];pending=[];size=0
        for rows in groups.values():
            item_size=rows[0]['bytes']
            if item_size>batch_bytes:
                raise ValueError('One retained file exceeds the batch byte limit')
            if pending and size+item_size>batch_bytes:
                batches.append((pending,size));pending=[];size=0
            pending.append(rows);size+=item_size
        if pending:batches.append((pending,size))
        # Both archives, every object, all global destinations and every batch
        # size have passed preflight before creating even the work directory.
        target.mkdir(parents=True)
        proofs=[];verified_paths=set();verified_groups=0
        for number,(batch_groups,unique_bytes) in enumerate(batches,1):
            batch=safe_child(target,'batch-'+str(number).zfill(6))
            batch.mkdir()
            expected=[]
            for rows in batch_groups:
                owner=None
                for row in rows:
                    path=safe_child(batch,row['path']);path.parent.mkdir(parents=True,exist_ok=True)
                    if owner is None:
                        archive=delta if row['origin']=='delta' else predecessor
                        with archive.open_object(row['sha256'],row['bytes']) as source,path.open('xb') as output:
                            shutil.copyfileobj(source,output,1048576)
                        os.chmod(path,row['mode']);owner=path
                    else:os.link(owner,path)
                    expected.append(row)
            observed_files=set();observed_dirs=set()
            for parent,directories,names in os.walk(batch,followlinks=False):
                for name in directories:
                    child=Path(parent)/name
                    if child.is_symlink():raise ValueError('Unexpected symlink in temporary replay batch')
                    observed_dirs.add(child.relative_to(batch).as_posix())
                for name in names:
                    child=Path(parent)/name
                    if child.is_symlink() or not child.is_file():
                        raise ValueError('Unexpected nonregular file in temporary replay batch')
                    observed_files.add(child.relative_to(batch).as_posix())
            expected_files={r['path'] for r in expected}
            expected_dirs={p.as_posix() for row in expected for p in PurePosixPath(row['path']).parents if str(p)!='.'}
            if observed_files!=expected_files or observed_dirs!=expected_dirs:
                raise ValueError('Temporary replay batch contains unplanned paths')
            verified=[];identities={};allocated={}
            for row in expected:
                path=safe_child(batch,row['path']);actual=file_record(path)
                if any(actual[key]!=row[key] for key in ('bytes','sha256','mode')):
                    raise ValueError('Restored batch file identity or mode mismatch')
                s=path.stat();identities[row['path']]=(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_mode,s.st_nlink)
                allocated[(s.st_dev,s.st_ino)]=s.st_blocks*512
                verified.append({key:row[key] for key in ('path','bytes','sha256','mode','origin')})
            for relative,observed in identities.items():
                s=safe_child(batch,relative).stat()
                if (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_mode,s.st_nlink)!=observed:
                    raise ValueError('Verified batch changed before temporary cleanup')
            # Remove only the exact verified files created here. Do not recurse
            # over any unexpected concurrent file or directory. Unlinking another
            # alias changes ctime/nlink, so the per-unlink check excludes those.
            for relative,observed in identities.items():
                path=safe_child(batch,relative);s=path.stat()
                if (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_mode)!=(observed[0],observed[1],observed[2],observed[3],observed[5]):
                    raise ValueError('Verified batch file changed during temporary cleanup')
                path.unlink()
            for relative in sorted(expected_dirs,key=lambda value:(value.count('/'),value),reverse=True):
                safe_child(batch,relative).rmdir()
            batch.rmdir()
            if batch.exists():raise ValueError('Verified temporary batch cleanup failed')
            proof={'batch':number,'file_count':len(verified),'hash_mode_groups':len(batch_groups),
                   'logical_bytes':sum(r['bytes'] for r in verified),'unique_materialized_bytes':unique_bytes,
                   'allocated_file_bytes_before_cleanup':sum(allocated.values()),
                   'every_file_materialized_and_read_verified':True,'verified_temporary_batch_removed':True,
                   'verified_files':sorted(verified,key=lambda r:r['path'])}
            proof_path=safe_child(target,'batch-'+str(number).zfill(6)+'.proof.json')
            write_new(proof_path,proof)
            proofs.append({**proof,'proof_file':file_record(proof_path)})
            verified_paths.update(r['path'] for r in verified);verified_groups+=len(batch_groups)
        if verified_paths!={row['path'] for row in index['files']} or verified_groups!=len(groups):
            raise ValueError('Bounded replay did not materialize the complete index')
        delta.unchanged();predecessor.unchanged()
        return {'schema':'imaginery.incremental-batched-replay-receipt.v1','passed':True,
                'operation':'verify-batched',
                'materialization_method':'every_path_materialized_and_verified_in_bounded_temporary_batches',
                'simultaneous_full_tree':False,'every_file_materialized_and_verified':True,
                'global_path_and_ancestor_preflight_before_output':True,
                'historical_source_files_read':False,'source_paths_used_as_resolvers':False,
                'delta':delta.identity(),'predecessor':predecessor.identity(),'work_directory':str(target),
                'batch_unique_byte_limit':batch_bytes,'batch_count':len(proofs),'batches':proofs,
                'replay_files':len(index['files']),'verified_file_count':sum(p['file_count'] for p in proofs),
                'hash_mode_groups':len(groups),'logical_bytes':sum(row['bytes'] for row in index['files']),
                'unique_materialized_bytes':sum(p['unique_materialized_bytes'] for p in proofs),
                'peak_batch_unique_materialized_bytes':max((p['unique_materialized_bytes'] for p in proofs),default=0),
                'new_unique_objects':index['new_unique_objects'],
                'predecessor_unique_objects':len({r['sha256'] for r in index['files'] if r['origin']=='predecessor'}),
                'all_paths_bytes_and_declared_modes_verified':True,'selected_file_modes_observed_before_capture':True,
                'historical_only_external_modes_from_archive_member_count':sum(r.get('mode_basis','').startswith('verified_archive_object_member_mode') for r in index['files']),
                'only_own_verified_temporary_batches_removed':True,'live_session_relocation_qualified':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('build');p.add_argument('--plan',required=True,type=Path);p.add_argument('--destination',required=True,type=Path);p.add_argument('--predecessor-manifest',required=True,type=Path);p.add_argument('--core',type=Path,default=Path(__file__).with_name('retain_native_diagnosis_evidence.py'));p.add_argument('--receipt',required=True,type=Path)
    for name in ('verify','replay','verify-batched'):
        p=sub.add_parser(name);p.add_argument('--delta-manifest',required=True,type=Path);p.add_argument('--predecessor-manifest',required=True,type=Path);p.add_argument('--receipt',required=True,type=Path)
        if name in {'replay','verify-batched'}:p.add_argument('--destination',required=True,type=Path)
        if name=='verify-batched':p.add_argument('--batch-bytes',type=int,default=256000000)
    args=parser.parse_args()
    if args.receipt.exists():raise ValueError('Refusing existing receipt')
    if args.command=='build':result=build(args.plan,args.destination,args.predecessor_manifest,args.core)
    elif args.command=='verify-batched':result=replay_batched(args.delta_manifest,args.predecessor_manifest,args.destination,args.batch_bytes)
    else:result=replay(args.delta_manifest,args.predecessor_manifest,getattr(args,'destination',None))
    write_new(args.receipt,result)
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()

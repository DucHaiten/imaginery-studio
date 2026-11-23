"""Independently reconcile actual assembled index, batch proofs and public summary."""
from pathlib import Path
import base64, bisect, gzip, hashlib, io, json, stat, zipfile

ROOT=Path('/workspace/scratch/198e010cbf7a')
CONTEXT=ROOT/'progress14-publication-context'
REPO=Path('/workspace/scratch/b20a889985af/imaginery-studio')
PUBLIC=REPO/'evidence/attachment-smoothing-v051'

def read(p):return json.loads(Path(p).read_text())
def digest(b):return hashlib.sha256(b).hexdigest()
def record(p):
 p=Path(p)
 with p.open('rb') as s:h=hashlib.file_digest(s,'sha256').hexdigest()
 return {'path':str(p),'bytes':p.stat().st_size,'sha256':h}
def require(v,label):
 if not v:raise ValueError(label)

class JoinedParts(io.RawIOBase):
 def __init__(self,root,parts):
  self.parts=[];self.ends=[];self.position=0
  for row in parts:
   p=(root/row['path']).resolve()
   require(p.is_relative_to(root.resolve()) and p.is_file(),'Part containment')
   require(p.stat().st_size==row['bytes'],'Part size')
   self.parts.append((p,row['bytes']));self.ends.append((self.ends[-1] if self.ends else 0)+row['bytes'])
  self.total=self.ends[-1]
 def readable(self):return True
 def seekable(self):return True
 def tell(self):return self.position
 def seek(self,n,w=0):
  target=n if w==0 else self.position+n if w==1 else self.total+n if w==2 else -1
  require(target>=0,'Seek extent');self.position=target;return target
 def read(self,n=-1):
  n=max(0,self.total-self.position) if n<0 else min(n,max(0,self.total-self.position));result=[]
  while n:
   i=bisect.bisect_right(self.ends,self.position);start=self.ends[i-1] if i else 0
   take=min(n,self.ends[i]-self.position)
   with self.parts[i][0].open('rb') as s:s.seek(self.position-start);b=s.read(take)
   require(len(b)==take,'Part read extent');result.append(b);n-=take;self.position+=take
  return b''.join(result)

def main():
 replay_path=CONTEXT/'retention-batched-replay-receipt.json';summary_path=PUBLIC/'retention/development.json'
 replay=read(replay_path);public=read(summary_path);build=read(CONTEXT/'retention-build-receipt.json')
 execution=read(CONTEXT/'retention-batched-replay-execution.json')
 require(replay['passed'] is True and public['passed'] is True and build['passed'] is True,'Actual success')
 require(execution['passed'] is True and execution['returncode']==0 and execution['command'][3]=='verify-batched','CLI result')
 require(execution['producer']['sha256']=='e34f17f5c1d7e330a061cf24061ab6aae13b766b8706a481f4823eb9c98f85ac','Executed helper identity')
 require(record(execution['producer']['path'])==execution['producer'],'Current exact helper')
 stdout=Path(execution['stdout']['path']);require(record(stdout)==execution['stdout'] and read(stdout)==replay,'CLI stdout matches receipt')
 assembled=Path('/tmp/imaginery-progress14-delta-assembled/retained-data-manifest.json');m=read(assembled)
 require(record(assembled)['sha256']==replay['delta']['manifest_sha256'],'Assembled manifest identity')
 with zipfile.ZipFile(JoinedParts(assembled.parent,m['parts'])) as z:
  core_data=z.read('index.json');require(digest(core_data)==m['index_sha256'],'Archived core index hash')
  core= json.loads(core_data);obj=next(x for x in core['files'] if x['path']=='replay-index.json')
  data=z.read('objects/'+obj['sha256']);require(len(data)==obj['bytes'] and digest(data)==obj['sha256'],'Archived replay index object')
 index=json.loads(data);rows=index['files'];keys=('path','bytes','sha256','mode','origin')
 expected={x['path']:{k:x[k] for k in keys} for x in rows};require(len(expected)==len(rows),'Unique global paths')
 actual={};allgroups=set();peaks=[];proof_records=[];batches=replay['batches']
 for batch_no,b in enumerate(batches,1):
  require(b['batch']==batch_no and b['every_file_materialized_and_read_verified'] is True and b['verified_temporary_batch_removed'] is True,'Batch operation')
  proof_path=Path(b['proof_file']['path']);require(all(record(proof_path)[k]==b['proof_file'][k] for k in ['path','bytes','sha256']) and stat.S_IMODE(proof_path.stat().st_mode)==b['proof_file']['mode'],'Actual proof bytes and mode')
  require(read(proof_path)=={k:v for k,v in b.items() if k!='proof_file'},'Proof payload identity')
  group={(x['sha256'],x['mode']):x['bytes'] for x in b['verified_files']}
  require(not allgroups.intersection(group),'Hash/mode group repeated across batches');allgroups.update(group)
  require(b['file_count']==len(b['verified_files']) and b['hash_mode_groups']==len(group),'Per-batch counts')
  require(b['unique_materialized_bytes']==sum(group.values())<=replay['batch_unique_byte_limit'],'Actual bounded size')
  require(b['logical_bytes']==sum(x['bytes'] for x in b['verified_files']),'Per-batch logical bytes')
  for x in b['verified_files']:
   require(x['path'] not in actual,'Duplicate proven path');actual[x['path']]=x
  peaks.append(sum(group.values()));proof_records.append(b['proof_file'])
 require(actual==expected,'Every exact archived path proven once')
 require(len(rows)==replay['replay_files']==replay['verified_file_count']==build['replay_files']==public['retained_files'],'Global path counts')
 require(len(batches)==replay['batch_count']==28,'Actual batch count')
 groups={(x['sha256'],x['mode']):x['bytes'] for x in rows};new={x['sha256']:x['bytes'] for x in rows if x['origin']=='delta'};prior={x['sha256'] for x in rows if x['origin']=='predecessor'}
 require(len(groups)==replay['hash_mode_groups'] and sum(groups.values())==replay['unique_materialized_bytes']==sum(peaks),'Global hash/mode count')
 require(max(peaks)==replay['peak_batch_unique_materialized_bytes']<=256000000,'Peak actual size')
 require(sum(x['bytes'] for x in rows)==replay['logical_bytes']==index['original_logical_bytes'],'Logical count')
 require(len(new)==replay['new_unique_objects']==build['new_unique_objects']==public['new_unique_objects'] and sum(new.values())==build['new_unique_bytes']==public['new_unique_bytes'],'New object counts')
 require(len(prior)==replay['predecessor_unique_objects']==build['predecessor_unique_objects']==public['predecessor_unique_objects'],'Prior object count')
 require(set(Path(replay['work_directory']).iterdir())=={Path(x['path']) for x in proof_records},'Only final proofs remain')
 for k,v in public['replay'].items():
  if k in replay:require(v==replay[k],'Public replay field differs: '+k)
 require(public['replay']['receipt']==record(replay_path) and public['replay']['receipt_sha256']==record(replay_path)['sha256'],'Public exact receipt binding')
 for pub,b in zip(public['replay']['batch_proofs'],batches):require(all(pub[k]==b[k] for k in pub),'Public batch fields')
 require(len(public['replay']['batch_proofs'])==len(batches),'Public proof count')
 require(public['archive_sha256']==replay['delta']['archive_sha256']==build['archive']['archive_sha256'] and public['archive_bytes']==replay['delta']['archive_bytes']==build['archive']['archive_bytes'],'Archive identity chain')
 require(public['application_sha256']==index['application_sha256']=='71c2e05a8524a706628354ecf3732b7dd65aa390a663b6e780b905970bd7542b','Application identity')
 require(public['source_sha256']==expected['public-operation/author_a/observation-project/project.json']['sha256']=='1c6c74df4a275c20049672cfea54de31c8e7da3dd3254fea36446d579b43623a','Operated source identity')
 for name in ['transport']:
  row=public[name];a=record(REPO/row['path']);require(all(a[k]==row[k] for k in ['bytes','sha256']),'Public transport bytes')
 verification=public['verification'];gzip_path=REPO/verification['path'];compressed=gzip_path.read_bytes()
 require(len(compressed)==verification['bytes'] and digest(compressed)==verification['sha256'],'Public compressed proof identity')
 full_data=gzip.decompress(compressed);require(digest(full_data)==verification['uncompressed_sha256'],'Public uncompressed proof identity');full=json.loads(full_data)
 require(full['receipts']['replay']==replay and full['receipts']['build']==build and full['receipts']['replay_execution']==execution,'Embedded original receipts')
 require(full['replay_index_sha256']==digest(data) and full['replay_index_bytes']==len(data),'Embedded archived index identity')
 producer=full['summary_producer'];source=base64.b64decode(producer['exact_source_base64']);require(len(source)==producer['bytes'] and digest(source)==producer['sha256']==record(producer['path'])['sha256'],'Exact summary producer retained')
 for h in full['helper_test_history']:
  b=base64.b64decode(h['exact_bytes_base64']);require(len(b)==h['bytes'] and digest(b)==h['sha256'] and Path(h['path']).read_bytes()==b,'Exact historical JUnit payload')
 require(public['scope']==full['scope'] and public['scope']['simultaneous_full_tree'] is False and public['scope']['post_archive_native_rerender_performed'] is False and public['scope']['post_archive_portable_consumer_performed'] is False,'Honest bounded scope')
 require(public['replay']['historical_source_files_read'] is False and public['replay']['source_paths_used_as_resolvers'] is False,'Archive-only resolver scope')
 require(public['live_session_relocation_qualified'] is False,'No live session claim')
 report={'schema':'imaginery.retention-delivery-independent-audit.v1','passed':True,'method':'Independent standard-library multipart ZIP reader extracts actual assembled archive index; reconcile every materialized path proof and public compressed receipts without importing the retention producer. No second materialization or native rerender.','consumer':record(__file__),'public_summary':record(summary_path),'full_verification':record(gzip_path),'actual_replay':record(replay_path),'actual_execution':record(CONTEXT/'retention-batched-replay-execution.json'),'assembled_manifest':record(assembled),'actual_replay_index_sha256':digest(data),'checks':{'actual_archived_index_extracted_and_hash_verified':True,'every_batch_proof_file_and_payload_exact':True,'every_archived_path_proven_exactly_once':True,'every_per_batch_and_global_count_recomputed':True,'public_fields_copied_from_actual_receipts':True,'compressed_receipts_and_summary_producer_exact':True,'historical_JUnit_payloads_exact':True,'scope_matches_actual_bounded_materialization':True},'measurements':{'replay_paths':len(rows),'logical_bytes':replay['logical_bytes'],'hash_mode_groups':len(groups),'unique_materialized_bytes':sum(groups.values()),'batches':len(batches),'peak_batch_unique_bytes':max(peaks),'batch_limit_bytes':256000000,'new_unique_objects':len(new),'new_unique_bytes':sum(new.values()),'predecessor_unique_objects':len(prior),'archive_bytes':public['archive_bytes'],'archive_sha256':public['archive_sha256'],'historical_JUnit_receipts':len(full['helper_test_history']),'excluded_synthetic_fixture_inventory_rows':len(full['excluded_synthetic_helper_fixture_inventory'])},'simultaneous_full_tree':False,'additional_native_rerender_or_portable_consumer':False,'source_files_modified':False,'initial_consumer_failure_retained':record(CONTEXT/'retention-delivery-audit-attempt-a-failure.json')}
 out=CONTEXT/'retention-delivery-independent.json'
 with out.open('x') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
 print(json.dumps({'passed':True,'audit':record(out),'measurements':report['measurements']},indent=2))

if __name__=='__main__':main()

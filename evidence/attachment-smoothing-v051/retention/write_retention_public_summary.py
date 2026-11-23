"""Publish only the actual completed archive/transport/bounded-replay receipts."""
from pathlib import Path
import base64
import gzip
import hashlib
import importlib.util
import json
import os
import stat
import zipfile

ROOT=Path('/workspace/scratch/198e010cbf7a')
CONTEXT=ROOT/'progress14-publication-context'
REPO=Path('/workspace/scratch/b20a889985af/imaginery-studio')
PUBLIC=REPO/'evidence/attachment-smoothing-v051'
DELTA_ASSEMBLED=Path('/tmp/imaginery-progress14-delta-assembled/retained-data-manifest.json')
PRIOR_ASSEMBLED=Path('/tmp/imaginery-progress14-predecessor-assembled/retained-data-manifest.json')

def read(path):return json.loads(Path(path).read_text())
def rawjson(value):return (json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()
def record(path,relative=False):
    path=Path(path)
    with path.open('rb') as stream:identity=hashlib.file_digest(stream,'sha256').hexdigest()
    return {'path':path.relative_to(REPO).as_posix() if relative else str(path),'bytes':path.stat().st_size,'sha256':identity}
def require(condition,message):
    if not condition:raise ValueError(message)


def main():
    receipts={name:read(CONTEXT/file) for name,file in {
      'build':'retention-build-receipt.json','transport_pack':'retention-transport-pack-receipt.json',
      'delta_assembly':'retention-delta-assembly-receipt.json','predecessor_assembly':'retention-predecessor-assembly-receipt.json',
      'replay':'retention-batched-replay-receipt.json','selection_audit':'retention-selection-independent.json',
      'replay_execution':'retention-batched-replay-execution.json',
      'final_preflight':'retention-final-preflight.json','source_preflight':'retention-source-preflight.json'}.items()}
    build=receipts['build'];replay=receipts['replay'];plan=read(CONTEXT/'retention-plan.json')
    required={'passed':True,'operation':'verify-batched','simultaneous_full_tree':False,
              'every_file_materialized_and_verified':True,'historical_source_files_read':False,
              'source_paths_used_as_resolvers':False,'all_paths_bytes_and_declared_modes_verified':True,
              'global_path_and_ancestor_preflight_before_output':True,'only_own_verified_temporary_batches_removed':True}
    for key,value in required.items():require(replay.get(key)==value,'Missing actual bounded replay gate: '+key)
    require(build['passed'] is True and build['source_inventory_stable'] is True,'Source capture did not pass')
    require(receipts['transport_pack']['passed'] is True,'Transport packing did not pass')
    require(build['plan']['sha256']==record(CONTEXT/'retention-plan.json')['sha256'],'Capture plan changed')
    require(build['producer']['sha256']=='e34f17f5c1d7e330a061cf24061ab6aae13b766b8706a481f4823eb9c98f85ac','Unexpected qualified replayer')
    require(record(CONTEXT/'incremental_retention_v051.py')['sha256']==build['producer']['sha256'],'Current index reader differs from qualified producer')
    for name in ('selection_audit','final_preflight','source_preflight','replay_execution'):
        require(receipts[name]['passed'] is True,'Required completed receipt did not pass: '+name)
    require(receipts['replay_execution']['returncode']==0 and receipts['replay_execution']['command'][3]=='verify-batched','Actual CLI operation differs')
    require(receipts['replay_execution']['producer']['sha256']==build['producer']['sha256'],'Actual CLI producer differs')
    for name in ('delta_assembly','predecessor_assembly'):
        require(receipts[name]['passed'] is True and all(receipts[name]['checks'].values()),'Transport assembly failed: '+name)
    for name,path in [('delta',DELTA_ASSEMBLED),('predecessor',PRIOR_ASSEMBLED)]:
        manifest=read(path)
        actual={'manifest_sha256':record(path)['sha256'],'archive_sha256':manifest['archive_sha256'],
                'archive_bytes':manifest['archive_bytes'],'index_sha256':manifest['index_sha256']}
        require(actual==replay[name],'Actual replay archive identity differs: '+name)
    require(replay['predecessor']==build['predecessor'],'Build/replay predecessor mismatch')
    require(replay['delta']['archive_sha256']==build['archive']['archive_sha256'],'Build/replay delta mismatch')
    spec=importlib.util.spec_from_file_location('retention_summary_reader',CONTEXT/'incremental_retention_v051.py')
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    delta_manifest=read(DELTA_ASSEMBLED)
    stream=helper.PartStream(DELTA_ASSEMBLED.parent,delta_manifest['parts'])
    with zipfile.ZipFile(stream) as archive:
        core_bytes=archive.read('index.json')
        require(hashlib.sha256(core_bytes).hexdigest()==delta_manifest['index_sha256'],'Core index identity differs')
        core_index=json.loads(core_bytes)
        row=next(row for row in core_index['files'] if row['path']=='replay-index.json')
        replay_index_bytes=archive.read('objects/'+row['sha256'])
        require(len(replay_index_bytes)==row['bytes'] and hashlib.sha256(replay_index_bytes).hexdigest()==row['sha256'],'Replay index object differs')
    index=json.loads(replay_index_bytes)
    fields=('path','bytes','sha256','mode','origin')
    expected=sorted(({key:row[key] for key in fields} for row in index['files']),key=lambda r:r['path'])
    actual=[];proof_records=[]
    for batch in replay['batches']:
        require(batch['every_file_materialized_and_read_verified'] is True and batch['verified_temporary_batch_removed'] is True,'Unverified batch')
        batch_groups={(row['sha256'],row['mode']):row['bytes'] for row in batch['verified_files']}
        require(batch['file_count']==len(batch['verified_files']) and batch['hash_mode_groups']==len(batch_groups),'Per-batch file/group count differs')
        require(batch['unique_materialized_bytes']==sum(batch_groups.values()),'Per-batch unique byte count differs')
        require(batch['logical_bytes']==sum(row['bytes'] for row in batch['verified_files']),'Per-batch logical byte count differs')
        require(batch['unique_materialized_bytes']<=replay['batch_unique_byte_limit'],'Batch exceeded bound')
        proof=Path(batch['proof_file']['path'])
        require(all(record(proof)[key]==batch['proof_file'][key] for key in ('path','bytes','sha256')),'Batch proof file differs')
        require(read(proof)=={key:value for key,value in batch.items() if key!='proof_file'},'Batch proof content differs')
        actual.extend(batch['verified_files']);proof_records.append({key:batch[key] for key in ('batch','file_count','hash_mode_groups','unique_materialized_bytes','proof_file')})
    require(sorted(actual,key=lambda row:row['path'])==expected,'Actual materialized file proof does not cover exact replay index')
    require(len(actual)==len({row['path'] for row in actual})==build['replay_files']==replay['replay_files']==replay['verified_file_count'],'Replay counts differ')
    require(replay['logical_bytes']==sum(row['bytes'] for row in expected)==index['original_logical_bytes'],'Logical byte count differs')
    require(build['new_unique_objects']==replay['new_unique_objects']==index['new_unique_objects'],'New object count differs')
    require(build['new_unique_bytes']==index['new_unique_bytes'],'New object byte count differs')
    groups={(row['sha256'],row['mode']):row['bytes'] for row in expected}
    require(replay['hash_mode_groups']==len(groups) and replay['unique_materialized_bytes']==sum(groups.values()),'Materialized hash/mode count differs')
    require(sum(batch['hash_mode_groups'] for batch in replay['batches'])==len(groups),'One hash/mode group spans multiple batches')
    require(replay['peak_batch_unique_materialized_bytes']==max((batch['unique_materialized_bytes'] for batch in replay['batches']),default=0),'Peak batch size differs')
    prior_objects={row['sha256']:row['bytes'] for row in expected if row['origin']=='predecessor'}
    new_objects={row['sha256']:row['bytes'] for row in expected if row['origin']=='delta'}
    require(replay['predecessor_unique_objects']==build['predecessor_unique_objects']==len(prior_objects),'Predecessor object count differs')
    require(len(new_objects)==build['new_unique_objects'] and sum(new_objects.values())==build['new_unique_bytes'],'New object aggregate differs')
    require(replay['batch_count']==len(replay['batches']) and not any(p.is_dir() for p in Path(replay['work_directory']).iterdir()),'Temporary batch state differs')
    source_row=next(row for row in index['files'] if row['path']=='public-operation/author_a/observation-project/project.json')
    require(source_row['sha256']==plan['expected_public_source_sha256'],'Wrong public source retained')
    require(index['application_sha256']==plan['frozen_application_sha256'],'Wrong frozen application retained')
    delta_transport=PUBLIC/'retained-development/transport-manifest.json'
    prior_transport=REPO/plan['closed_basis']['parent_transport_repository_path']
    for path,identity in [(delta_transport,replay['delta']),(prior_transport,replay['predecessor'])]:
        data=read(path)
        require(data['original_archive']['sha256']==identity['archive_sha256'] and data['original_archive']['bytes']==identity['archive_bytes'],'Transport/archive binding differs')
        require(data['original_manifest']['sha256']==identity['manifest_sha256'],'Transport/manifest binding differs')
    require(record(prior_transport)['sha256']==plan['closed_basis']['parent_transport_sha256'],'Published predecessor transport changed')
    require(record(delta_transport)['sha256']==receipts['transport_pack']['transport_manifest_identity']['sha256'],'Delta transport differs from pack receipt')
    histories=[]
    for path in sorted(CONTEXT.glob('retention-tests*.xml')):
        histories.append({**record(path),'exact_bytes_base64':base64.b64encode(path.read_bytes()).decode('ascii')})
    fixture_inventory=[]
    fixture_roots=sorted({p for pattern in ('retention-test-fixtures*','retention-tests-*-fixtures') for p in CONTEXT.glob(pattern) if p.is_dir()})
    for root in fixture_roots:
        for parent,dirs,files in os.walk(root,followlinks=False):
            for name in list(dirs):
                path=Path(parent)/name
                if path.is_symlink():
                    fixture_inventory.append({'path':str(path),'kind':'symlink','target':os.readlink(path)})
                    dirs.remove(name)
            for name in sorted(files):
                path=Path(parent)/name
                if path.is_symlink():fixture_inventory.append({'path':str(path),'kind':'symlink','target':os.readlink(path)})
                else:fixture_inventory.append({**record(path),'mode':stat.S_IMODE(path.stat().st_mode)})
    scope={'performed':'Every production replay-index path was actually materialized and independently read/size/hash/mode verified in bounded batches using assembled archives only.',
           'simultaneous_full_tree':False,'post_archive_native_rerender_performed':False,
           'post_archive_portable_consumer_performed':False,'existing_actual_GLB_portable_and_native_reopen_receipts_retained':True,
           'planning_scope_note':'The final authorized bounded archive-only proof supersedes earlier planning suggestions for an additional post-archive native rerender/consumer. Those additional operations are not claimed.',
           'synthetic_fixture_exclusion':'Generated temporary helper test fixtures contain intentionally malformed archives and are outside the production replay index. Exact test code, all original JUnit byte payloads and this fixture identity inventory are retained; no claim is made that these excluded fixtures were restored.',
           'earlier_iterative_helper_source_scope':'The retained qualified helper snapshots are v1/v2/v3. Earlier19/20-test JUnit bytes remain historical receipts; no separately frozen source version is invented for those earlier iterations.'}
    full={'schema':'imaginery.attachment-smoothing-retention-full-verification.v1','passed':True,
          'receipts':receipts,'capture_plan':plan,'replay_index_sha256':hashlib.sha256(replay_index_bytes).hexdigest(),
          'replay_index_bytes':len(replay_index_bytes),'scope':scope,'helper_test_history':histories,
          'excluded_synthetic_helper_fixture_inventory':fixture_inventory,
          'summary_producer':{**record(__file__),'exact_source_base64':base64.b64encode(Path(__file__).read_bytes()).decode('ascii')}}
    full_bytes=rawjson(full);compressed=gzip.compress(full_bytes,compresslevel=9,mtime=0)
    require(gzip.decompress(compressed)==full_bytes,'Verification gzip roundtrip differs')
    target=PUBLIC/'retention';summary_path=target/'development.json';verification_path=target/'development.verification.json.gz'
    require(not summary_path.exists() and not verification_path.exists(),'Refusing existing public retention output')
    replay_keys=('passed','operation','materialization_method','every_file_materialized_and_verified','simultaneous_full_tree',
                 'historical_source_files_read','source_paths_used_as_resolvers','replay_files','verified_file_count',
                 'hash_mode_groups','logical_bytes','unique_materialized_bytes','batch_count','batch_unique_byte_limit',
                 'peak_batch_unique_materialized_bytes','all_paths_bytes_and_declared_modes_verified',
                 'historical_only_external_modes_from_archive_member_count')
    summary={'schema':'imaginery.attachment-smoothing-incremental-retention.v1','passed':True,
             'application_sha256':index['application_sha256'],'source_sha256':source_row['sha256'],
             'archive_sha256':replay['delta']['archive_sha256'],'archive_bytes':replay['delta']['archive_bytes'],
             'selected_files':build['selected_files'],'retained_files':replay['replay_files'],
             'new_unique_objects':build['new_unique_objects'],'new_unique_bytes':build['new_unique_bytes'],
             'predecessor_unique_objects':build['predecessor_unique_objects'],'omitted_paths':build['omitted_paths'],
             'checks':{'stable_source_capture':build['source_inventory_stable'],'exact_transport_roundtrip':True,
                       'every_replay_path_materialized_and_verified':replay['every_file_materialized_and_verified'],
                       'exact_replay_index_coverage':True,'archive_only_replay':not replay['historical_source_files_read'],
                       'global_path_preflight':replay['global_path_and_ancestor_preflight_before_output']},
             'predecessor':{'commit':index['parent_commit'],'tree':index['parent_tree'],
                            'transport':record(prior_transport,True),**replay['predecessor']},
             'transport':record(delta_transport,True),
             'replay':{**{key:replay[key] for key in replay_keys},'receipt':record(CONTEXT/'retention-batched-replay-receipt.json'),
                       'receipt_sha256':record(CONTEXT/'retention-batched-replay-receipt.json')['sha256'],
                       'execution':record(CONTEXT/'retention-batched-replay-execution.json'),'batch_proofs':proof_records},
             'verification':{'path':verification_path.relative_to(REPO).as_posix(),'bytes':len(compressed),
                             'sha256':hashlib.sha256(compressed).hexdigest(),'uncompressed_sha256':hashlib.sha256(full_bytes).hexdigest()},
             'scope':scope,'live_session_relocation_qualified':False}
    target.mkdir(parents=True,exist_ok=True)
    with verification_path.open('xb') as output:output.write(compressed)
    require(gzip.decompress(verification_path.read_bytes())==full_bytes,'Written verification gzip differs')
    with summary_path.open('xb') as output:output.write(rawjson(summary))
    require(read(summary_path)==summary,'Written public summary differs')
    print(json.dumps({'passed':True,'summary':record(summary_path),'verification':record(verification_path),
                      'replay_files':replay['replay_files'],'batch_count':replay['batch_count'],
                      'synthetic_fixture_inventory_rows':len(fixture_inventory),'original_JUnit_receipts':len(histories)}),flush=True)


if __name__=='__main__':main()

"""Invoke the unchanged production exporter on already prepared frozen inputs.

The earlier StudioService wrapper was host-killed. This route deliberately
records that failure and does not claim successful execution of that wrapper.
The production exporter and all six-clock independent acceptance checks remain
unchanged; repeated workflow captures are absent from this bounded invocation.
"""
from pathlib import Path
import gc
import gzip
import faulthandler
import sys
import json
import os
import resource
import time
import uuid
import delivery_driver_v2 as delivery
from scalar_input_identity import value_identity


def _run_in_scope():
    from imaginery.assets import export_glb
    inputs=delivery.guard()
    delivery.deduplicate_task_assets('after-failed-public-glb')
    rows=delivery.LazySamples()
    root=delivery.project()
    before=delivery.rec(root/'project.json')
    ordinary_source=delivery.load(delivery.BASE/'ordinary-source-identity.json')
    ordinary_compiled=delivery.load(delivery.BASE/'ordinary-compiled-identity.json')
    source_time=ordinary_source['timeline_time']
    sample_index=delivery.TIMES.index(source_time)
    delivery.require(ordinary_compiled['timeline_time']==source_time, 'Compiled input must match the authored current clock')
    floats,integers={},{}
    scalar_counts={'float_tokens':0,'int_tokens':0}
    def parse_float(token):
        scalar_counts['float_tokens']+=1
        if token not in floats:floats[token]=float(token)
        return floats[token]
    def parse_int(token):
        scalar_counts['int_tokens']+=1
        if token not in integers:integers[token]=int(token)
        return integers[token]
    with (root/'project.json').open() as stream:
        source=json.load(stream,parse_float=parse_float,parse_int=parse_int)
    prepared=Path(rows.records[sample_index]['snapshot']['path'])
    delivery.require(delivery.rec(prepared)==ordinary_compiled['input'], 'Independent ordinary identity names another input')
    delivery.require(before==ordinary_source['input'], 'Independent ordinary source identity names another input')
    # Admit exact typed source references before compiled/export arrays exist.
    # Only the existing validator populates its own current-byte-checked memo.
    from imaginery.oral_region import _checked_reference, JSON_REFERENCE_SCHEMA
    from imaginery.operation_reads import current_validation_reads
    references={}
    def find_references(value):
        if type(value) is dict:
            identity=value.get('content_identity')
            if type(identity) is dict and identity.get('schema')==JSON_REFERENCE_SCHEMA:
                references[(value['path'],value['sha256'],identity['sha256'])]=value
            for child in value.values():find_references(child)
        elif type(value) is list:
            for child in value:find_references(child)
    find_references(source)
    checked=[]
    for key,reference in sorted(references.items()):
        resolved=_checked_reference(reference,root)
        checked.append({'path':reference['path'],'sha256':reference['sha256'],
                        'content_identity':dict(reference['content_identity']),
                        'actual_file':delivery.rec(resolved)})
    scope=current_validation_reads()
    memo_rows=[]
    for key,value in scope.items():
        delivery.require(key[0]=='oral_json_content_identity','Prewarm unexpectedly retained non-identity compiler arrays')
        memo_rows.append({'key':list(key),'identity':value['identity'],
                          'json_byte_records':len(value['reads']['json_bytes']),
                          'typed_dependency_records':len(value['reads']['references'])})
    prewarm={'schema':'imaginery.existing-validation-scope-prewarm.v1','passed':bool(checked),
        'implementation_hash':delivery.APP,'source':before,'authored_current_clock':source_time,
        'checked_references':checked,'memo_entries':memo_rows,'facial_or_morph_arrays_loaded':False,
        'existing_validator':'imaginery.oral_region._checked_reference',
        'existing_scope':'imaginery.operation_reads.validation_read_scope',
        'scope_source':delivery.rec(delivery.ROOT/'app/imaginery/operation_reads.py'),
        'validator_source':delivery.rec(delivery.ROOT/'app/imaginery/oral_region.py'),
        'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,
        'scope':'Exact source typed references only. Existing validator creates entries; no direct memo injection. Hits re-read root and transitive dependency bytes under existing code. No face_body_composition._read prewarm.'}
    delivery.require(prewarm['passed'],'No authoritative typed references were prewarmed')
    delivery.save(delivery.BASE/'existing-scope-prewarm.json',prewarm)
    del references,checked,memo_rows
    gc.collect()
    print(json.dumps({'stage':'existing_scope_prewarmed','entries':len(scope),'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}),flush=True)
    with gzip.open(prepared,'rt',encoding='utf-8') as stream:
        snapshot=json.load(stream,parse_float=parse_float,parse_int=parse_int)
    scalar_counts.update(unique_float_tokens=len(floats),unique_int_tokens=len(integers))
    floats.clear();integers.clear();del floats,integers
    gc.collect()
    source_identity=value_identity(source);compiled_identity=value_identity(snapshot)
    seen=set();container_count=0
    def visit_containers(value):
        nonlocal container_count
        if type(value) is dict:
            container_count+=1
            if id(value) in seen:raise ValueError('Distinct JSON dictionaries became aliased')
            seen.add(id(value))
            for child in value.values():visit_containers(child)
        elif type(value) is list:
            container_count+=1
            if id(value) in seen:raise ValueError('Distinct JSON lists became aliased')
            seen.add(id(value))
            for child in value:visit_containers(child)
    visit_containers(source);visit_containers(snapshot)
    expected_containers=sum(row['value_identity']['type_profile'][kind] for row in (ordinary_source,ordinary_compiled) for kind in ('dict','list'))
    container_check=container_count==expected_containers==len(seen)
    del seen
    checks={'source_canonical_typed_values_exact':source_identity==ordinary_source['value_identity'],
            'compiled_canonical_typed_values_exact':compiled_identity==ordinary_compiled['value_identity'],
            'all_dict_and_list_containers_distinct':container_check,
            'signed_zero_and_numeric_types_preserved':all(current['type_profile']==reference['value_identity']['type_profile'] for current,reference in ((source_identity,ordinary_source),(compiled_identity,ordinary_compiled))),
            'compiled_clock_matches_authored_current_clock':snapshot['timeline']['time']==source['timeline']['time']==source_time}
    equivalence={'schema':'imaginery.numeric-scalar-decoder-equivalence.v1','passed':all(checks.values()),'checks':checks,
        'ordinary_source':delivery.rec(delivery.BASE/'ordinary-source-identity.json'),'ordinary_compiled':delivery.rec(delivery.BASE/'ordinary-compiled-identity.json'),
        'source_identity':source_identity,'compiled_identity':compiled_identity,'scalar_counts':scalar_counts,
        'distinct_container_count':container_count,'caches_cleared_before_export':True,'decoder':delivery.rec(__file__),
        'method':'Unmodified json.load containers with token-keyed separate float/int callbacks returning builtin numeric objects; all caches cleared. No field omitted; no mutable container shared. Independent ordinary parsers ran in separate processes.'}
    delivery.save(delivery.BASE/'decoder-equivalence-scoped.json',equivalence)
    delivery.require(equivalence['passed'],'Shared scalar decoding differs from ordinary complete input values')
    gc.collect()
    print(json.dumps({'stage':'decoder_equivalence_passed','checks':checks,'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}),flush=True)
    output=delivery.STORE/'bounded-character-scoped.glb'
    delivery.require(not output.exists(),'Retain any previous direct-export attempt')
    started=time.monotonic()
    print(json.dumps({'stage':'production_exporter_started','source':before['sha256']}),flush=True)
    report=export_glb(snapshot,root,output,export_mode='animated',source_snapshot=source,require_material_fidelity=False)
    del snapshot,source
    gc.collect()
    rows.verify();delivery.verify_files(inputs)
    delivery.require(delivery.sha(root/'project.json')==before['sha256'],'Direct exporter changed source')
    failures=[delivery.rec(path) for path in sorted((delivery.BASE/'processes').glob('glb-*.json'))
              if delivery.load(path)['returncode']!=0]
    delivery.require(bool(failures),'Public wrapper failure must remain explicitly recorded')
    failed_manifests=[delivery.rec(path) for path in sorted((root/'history/workflow/exports').rglob('closure.json'))]
    result={'result':report,'file':delivery.rec(output),'application_sha256':delivery.APP,
            'source_before':before,'source_unchanged':True,'prepared_snapshot':rows.records[sample_index]['snapshot'],
            'execution_path':'Unchanged imaginery.assets.export_glb on one prepared snapshot matching the authored current clock and the complete authoritative source; immutable numeric scalar sharing verified against independent ordinary JSON loading',
            'studio_service_export_succeeded':False,'production_exporter_succeeded':True,
            'source_decoder':{'identity':delivery.rec(__file__),'basis':'Token-keyed separate builtin float/int scalar sharing; distinct dict/list containers; caches cleared before export'},
            'decoder_equivalence':delivery.rec(delivery.BASE/'decoder-equivalence-scoped.json'),
            'previous_direct_failure':delivery.rec(delivery.BASE/'bounded-export-failure.json'),
            'previous_scalar_failure':delivery.rec(delivery.BASE/'bounded-scalar-export-process.json'),
            'validation_scope':{'existing_scope':'imaginery.operation_reads.validation_read_scope',
                'prewarm_receipt':delivery.rec(delivery.BASE/'existing-scope-prewarm.json'),
                'memo_entry_categories':{category:sum(1 for key in scope if key[0]==category) for category in sorted({key[0] for key in scope})},
                'same_scope_active_through_export':True,'memo_entries_fabricated':False,'dependency_byte_checks_changed':False},
            'same_original_export_options':{'export_mode':'animated','require_material_fidelity':False},
            'failed_studio_service_attempts':failures,'retained_failed_capture_manifests':failed_manifests,
            'elapsed_seconds':time.monotonic()-started,'process_id':os.getpid(),'process_instance':uuid.uuid4().hex,
            'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,
            'harness':delivery.rec(__file__),'all_independent_consumer_checks_required':True}
    result['source_decoder']['basis']+='; existing validator memo prewarmed from exact typed source references in one scope retained through export'
    result['execution_path']+='; existing current-byte-checked validation_read_scope prewarmed before export allocations'
    delivery.save(delivery.BASE/'glb-export.json',result)
    delivery.deduplicate_task_assets('bounded-production-glb')
    delivery.guard()
    print(json.dumps({'production_exporter_succeeded':True,'studio_service_export_succeeded':False,
                      'bytes':result['file']['bytes'],'seconds':result['elapsed_seconds'],'peak_rss_bytes':result['peak_rss_bytes']}),flush=True)

def main():
    from imaginery.operation_reads import validation_read_scope
    with validation_read_scope():
        return _run_in_scope()


if __name__=='__main__':
    faulthandler.enable(file=sys.stderr)
    faulthandler.dump_traceback_later(15,repeat=True,file=sys.stderr)
    try:main()
    finally:faulthandler.cancel_dump_traceback_later()

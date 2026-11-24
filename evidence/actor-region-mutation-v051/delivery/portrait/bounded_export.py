"""Invoke the unchanged production exporter on already prepared frozen inputs.

The earlier StudioService wrapper was host-killed. This route deliberately
records that failure and does not claim successful execution of that wrapper.
The production exporter and all six-clock independent acceptance checks remain
unchanged; repeated workflow captures are absent from this bounded invocation.
"""
from pathlib import Path
import gc
import json
import os
import resource
import time
import uuid
import delivery_driver_v2 as delivery


def main():
    from imaginery.assets import export_glb
    inputs=delivery.guard()
    delivery.deduplicate_task_assets('after-failed-public-glb')
    rows=delivery.LazySamples()
    root=delivery.project()
    before=delivery.rec(root/'project.json')
    source=delivery.load(root/'project.json')
    snapshot=rows[0]['snapshot']
    output=delivery.STORE/'bounded-character.glb'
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
            'source_before':before,'source_unchanged':True,'prepared_snapshot':rows.records[0]['snapshot'],
            'execution_path':'imaginery.assets.export_glb on the already prepared current snapshot and exact captured authored source',
            'studio_service_export_succeeded':False,'production_exporter_succeeded':True,
            'same_original_export_options':{'export_mode':'animated','require_material_fidelity':False},
            'failed_studio_service_attempts':failures,'retained_failed_capture_manifests':failed_manifests,
            'elapsed_seconds':time.monotonic()-started,'process_id':os.getpid(),'process_instance':uuid.uuid4().hex,
            'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,
            'harness':delivery.rec(__file__),'all_independent_consumer_checks_required':True}
    delivery.save(delivery.BASE/'glb-export.json',result)
    delivery.deduplicate_task_assets('bounded-production-glb')
    delivery.guard()
    print(json.dumps({'production_exporter_succeeded':True,'studio_service_export_succeeded':False,
                      'bytes':result['file']['bytes'],'seconds':result['elapsed_seconds'],'peak_rss_bytes':result['peak_rss_bytes']}),flush=True)

if __name__=='__main__':main()

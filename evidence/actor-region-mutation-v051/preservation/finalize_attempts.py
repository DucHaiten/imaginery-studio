"""Close actual setup/resource attempts without turning failed runs into passes."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent


def record(path):
    path = Path(path)
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'bytes':path.stat().st_size}


specs = [
    {'id':'candidate-p1-missing-ink-runtime','application':'candidate','source_id':'p1','clock_indices':[0],
     'exit_code':1,'harness':'consume_preservation.py','log':'candidate-p1.log','call_record':'execution-calls.json',
     'classification':'Setup failure: omitted vendor/ink/index.js before consumer preparation.',
     'resolution':'Restored the exact unchanged baseline Ink runtime, verified all 491 files, then reran candidate P1 successfully.'},
    {'id':'baseline-portrait-all-clocks-native','application':'baseline','source_id':'portrait','clock_indices':[0,1,2,3,4,5],
     'exit_code':-9,'harness':'consume_preservation.py','log':'baseline-portrait.log','call_record':None,
     'classification':'Executor reported SIGKILL during the all-clock attempt. Clock 0 progress was printed; no complete result was written.',
     'resolution':'Kept partial log. Replaced only the evidence orchestration with isolated per-clock workers; application unchanged.'},
    {'id':'baseline-portrait-isolated-native','application':'baseline','source_id':'portrait','clock_indices':[0],
     'exit_code':-9,'harness':'consume_preservation_v2.py','log':'baseline-portrait-00-isolated.log','call_record':'portrait-isolated-calls.json',
     'classification':'Isolated extra native-scene attempt exited with SIGKILL before a complete worker result.',
     'resolution':'Extra portrait native scene construction was removed from the numeric revalidation scope. Actual native delivery is independently executed by the delivery worker.'},
    {'id':'candidate-portrait-v3-numeric','application':'candidate','source_id':'portrait','clock_indices':[0],
     'exit_code':-9,'harness':'consume_preservation_v3.py','log':'candidate-portrait-00-numeric.log','call_record':'portrait-numeric-calls.json',
     'classification':'Numeric candidate clock 0 exited with SIGKILL. The corresponding baseline succeeded but remains an unpaired result.',
     'resolution':'Replaced repeated parsing of the 59 MB retained archive inventory with a separately derived compact exact payload identity catalogue; both applications reran in v4.'},
    {'id':'baseline-portrait-v4-clock1','application':'baseline','source_id':'portrait','clock_indices':[1],
     'exit_code':-9,'harness':'consume_preservation_v4.py','log':'baseline-portrait-v4-01.log','call_record':'portrait-v4-calls.json',
     'classification':'Numeric baseline clock 0.317 exited with SIGKILL before a complete result.',
     'resolution':'Used the proven prior delivery source-release pattern, one clock per interpreter, disk capture and symmetric bounded allocator/BLAS settings in v5; all measurements remain exact comparisons.'},
    {'id':'candidate-portrait-v5-clock5-overlap','application':'candidate','source_id':'portrait','clock_indices':[5],
     'exit_code':-9,'harness':'consume_preservation_v5.py','log':'candidate-portrait-v5-05.log','call_record':'portrait-v5-calls-2-3-4-5.json',
     'classification':'Candidate 1.8 s exited with SIGKILL during prepare_actor_geometry/compose_actor_rest while delivery capture and failed-pose work overlapped. Baseline 1.8 s completed.',
     'resolution':'Delivery agent confirmed all of its processes stopped. The one missing candidate sample was rerun in isolation with the unchanged v5 worker and exactly the same environment; both attempts remain retained.'},
]
failures=[]
for spec in specs:
    row={k:v for k,v in spec.items() if k not in {'harness','log','call_record'}}
    row.update(harness=record(ROOT/spec['harness']),log=record(ROOT/'logs'/spec['log']),
               call_record=record(ROOT/spec['call_record']) if spec['call_record'] else None,
               counted_as_passed=False,consumer_inequality_observed=False)
    failures.append(row)
calls=[]
for path in sorted(ROOT.glob('*calls*.json')):
    value=json.loads(path.read_text())
    calls.append({'record':record(path),'recorded_invocation_count':len(value),
        'exit_codes':[r['exit_code'] for r in value]})
result={'schema':'imaginery.finite-consumer-preservation-attempts.v1',
    'failed_attempts':failures,'failed_attempt_count':len(failures),'call_records':calls,
    'unpaired_successful_results':[record(ROOT/'results/baseline-portrait-00.json')],
    'missing_runtime_resolution':record(ROOT/'basis/ink-runtime-restoration.json'),
    'resource_cause_limit':'SIGKILL is the observed termination signal. Memory pressure motivated bounded execution; unavailable cgroup files prevent assigning a specific kernel memory-limit cause.',
    'accepted_numeric_results':'Only the fully completed paired worker reports selected by compare_finite.py are accepted.',
    'image_review_performed':False,'historical_failure_logs_rewritten':False,
    'periodic_diagnostic_stack_dumps':'Successful v5 workers call faulthandler.dump_traceback_later with repeat enabled. Its Timeout labels denote diagnostic dumps, not subprocess failures or a worker time limit.',
    'executed_harness':record(__file__)}
output=ROOT/'attempts.json'
assert not output.exists()
output.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({'failed_attempts':len(failures),'call_records':len(calls),'path':str(output)}))

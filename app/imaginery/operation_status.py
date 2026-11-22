"""Shared process/result disposition for actual execution and final delivery.

Exit 0 acknowledges a successful operation or an explicitly asynchronous
submission. Exit 1 denotes an execution failure. Exit 2 preserves a produced
candidate that is not a current accepted delivery. Exit 3 retains incomplete
work or failed acceptance criteria. Reading a status is itself a successful
query, independent of the state being observed.
"""
from __future__ import annotations

ERROR={'failed','validation_failed','error','interrupted','integrity_error'}
CANDIDATE={'candidate','completed_stale','stale'}
INCOMPLETE={'needs_repair','needs_bindings','space_unresolved','incomplete','partial','unknown','undetermined','fail','mismatch',
            'requires_implementation','requires_qualification','requires_replanning','requires_inquiry','wait_host_pull','budget','budget_exhausted',
            'requires_probe','probe_selected','ambiguity_retained',
            'provider_not_available','requires_reassessment','requires_reconfiguration','requires_reconciliation','resync_required',
            'not_converged','ambiguous','unsolved','constrained','cancelled','owner_stopped',
            'limit_constrained','contact_unresolved','invalid_evidence','escalated','contract_mismatch',
            'needs_observation','needs_review','needs_advance','needs_revision','requires_adoption',
            'ready_to_advance','stage_failed','ready_for_verification','producer_done','revise'}
PENDING={'ready','queued','running','starting','compiling','rendering',
         'waiting_resources','finalizing','sampling','optimizing','pending','waiting_host'}


def result_exit_code(result,*,allow_pending=True):
    found=set()
    def visit(value):
        if not isinstance(value,dict):return
        for key in ('status','goal_status'):
            status=str(value.get(key,'')).lower()
            if status in ERROR:found.add(1)
            elif status in CANDIDATE:found.add(2)
            elif status in INCOMPLETE or not allow_pending and status in PENDING:found.add(3)
        if value.get('passed') is False or value.get('committed') is False:found.add(3)
        # These are operation envelopes. Do not reinterpret arbitrary user
        # fields, scene data, historical attempts or diagnostic arrays.
        for key in ('result','output','application','acceptance'):visit(value.get(key))
    visit(result)
    return next((code for code in (1,2,3) if code in found),0)


def is_query(operation):
    return operation in {'scene.read','scene.validate','studio.capabilities','runtime.resources',
                         'frame.observe','frame.pick','ncl.replay','library.query',
                         'capability.resolve','cps.specs','world.snapshot','session.snapshot',
                         'task.view','task.view_record','task.events','proof.assess',
                         'verification.history','verification.result','verification.read','verification.context','production.inspect_project',
                         'production.inspect_export','production.inspect_portable','production.inspect_views',
                         'production.review_request','production.inspect_review','production.review_context',
                         'production.review_image','authoring.read','authoring.read_image','authoring.inspect'} or operation.endswith(('.status','.state','.list','.devices','_status'))

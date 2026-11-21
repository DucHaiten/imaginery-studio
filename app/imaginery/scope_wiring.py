"""Build retained full-scope plans from explicit producer/check bindings.

Unmapped obligations stay open. This adapter performs admission and persistence;
VerificationLoop and its actual consumers remain the only execution authority.
"""
from __future__ import annotations

from copy import deepcopy
import json
import re

from .store import atomic_json
from .upgrade_contract import _digest, load_upgrade_contract, validate_plan_coverage
from .verification_loop import _operation, _references, validate_contract


def open_inventory(contract):
    by_id = {r['id']: r for r in contract['requirements']}
    plan = {'intent': 'Retain the complete original upgrade scope until measured closure',
            'contract_sha256': contract['contract_sha256'], 'upgrade_contract_ref': contract['id'],
            'requirements': [{key: r[key] for key in ('id', 'text', 'source_ref')}
                             for r in contract['requirements']],
            'gates': [], 'final_checks': [], 'requirement_bindings': [], 'external_prerequisites': []}
    for rid in contract['dependency_order']:
        req = by_id[rid]; gid = 'scope-' + rid
        plan['gates'].append({'id': gid, 'requirement_ids': [rid],
                             'depends_on': ['scope-' + dep for dep in req['execution_dependencies']],
                             'work': [], 'checks': []})
        plan['final_checks'].append({'id': 'consumer-' + rid, 'requirement_ids': [rid]})
        plan['requirement_bindings'].append({'id': rid, 'definition_sha256': req['definition_sha256'],
                                           'gate_id': gid, 'state': 'open'})
        for unit in req['external_prerequisites']:
            plan['external_prerequisites'].append({'id': unit['key'], 'source_id': unit['source_id'],
                                                  'definition_sha256': _digest(unit), 'state': 'open'})
    return plan


def _admit_operations(plan, known_operations):
    """Validate real operations and result links even while other gates are open."""
    seen = set()
    for gate in plan['gates']:
        gid = gate['id']
        for field in ('depends_on', 'consumes'):
            values = gate.get(field, [])
            if (not isinstance(values, list) or len(set(values)) != len(values)
                    or not set(values) <= seen):
                raise ValueError('A scope gate may only depend on preceding gate IDs')
        for check, operations in ((False, gate.get('work', [])), (True, gate.get('checks', []))):
            for spec in operations:
                _operation(spec, check=check)
                if known_operations is not None and spec['operation'] not in known_operations:
                    raise ValueError('Unknown executable operation: ' + spec['operation'])
                support = set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
                if not support <= seen | ({gid} if check else set()):
                    raise ValueError('Operation refers to a producer that has not run')
        seen.add(gid)
    for spec in plan['final_checks']:
        if not spec.get('operation'):  # The explicit final placeholder for an OPEN obligation.
            continue
        _operation(spec, check=True)
        if known_operations is not None and spec['operation'] not in known_operations:
            raise ValueError('Unknown final consumer operation: ' + spec['operation'])
        support = set(spec.get('consumes', [])) | set(_references(spec.get('args', {})))
        if not support <= seen:
            raise ValueError('Final consumer refers to an unknown producer')


def bind_scope(bindings=(), external_bindings=(), *, contract=None, base_plan=None, known_operations=None):
    contract = contract or load_upgrade_contract()
    plan = deepcopy(base_plan) if base_plan is not None else open_inventory(contract)
    original_validation = validate_plan_coverage(plan, contract)
    if not original_validation['valid']:
        raise ValueError('The retained full-scope plan is invalid: ' + json.dumps(original_validation['errors']))
    by_id = {r['id']: r for r in contract['requirements']}
    gates = {r['id']: r for r in plan['gates']}
    mapped = {r['id']: r for r in plan['requirement_bindings']}
    external = {r['id']: r for r in plan['external_prerequisites']}
    seen = set()
    allowed = {'id', 'definition_sha256', 'producer', 'work', 'checks', 'final_checks',
               'assertion_checks', 'reads', 'dependencies', 'effects', 'consumes', 'depends_on'}
    for request in bindings:
        if not isinstance(request, dict) or set(request) - allowed:
            raise ValueError('Unsupported scope binding fields')
        row = deepcopy(request); rid = row.get('id')
        if rid not in by_id or rid in seen:
            raise ValueError('Scope bindings need distinct original requirement IDs')
        seen.add(rid); original = by_id[rid]
        if row.get('definition_sha256') != original['definition_sha256']:
            raise ValueError('A binding must retain the exact original definition hash')
        for field in ('work', 'checks', 'final_checks', 'assertion_checks'):
            if not isinstance(row.get(field), list) or not row[field]:
                raise ValueError('A scope binding needs nonempty ' + field)
        binding = mapped[rid]; gate = gates[binding['gate_id']]
        for field in ('work', 'checks', 'reads', 'dependencies', 'effects', 'consumes'):
            if field in row:
                gate[field] = row[field]
        if 'depends_on' in row:
            gate['depends_on'] = list(dict.fromkeys([*gate['depends_on'], *row['depends_on']]))
        for check in gate['checks']:
            check.setdefault('requirement_ids', [rid])
            if check['requirement_ids'] != [rid]:
                raise ValueError('A local check must belong to its original requirement')
        for check in row['final_checks']:
            check.setdefault('requirement_ids', [rid])
            if check['requirement_ids'] != [rid]:
                raise ValueError('This binding adapter requires a separate final witness for each requirement')
        plan['final_checks'] = [c for c in plan['final_checks'] if rid not in c.get('requirement_ids', [])]
        plan['final_checks'].extend(row['final_checks'])
        binding.update(state='implemented', producer=row.get('producer'),
                       check_ids=[c.get('id') for c in gate['checks']],
                       final_check_ids=[c.get('id') for c in row['final_checks']],
                       assertion_checks=row['assertion_checks'])
    seen.clear()
    for row in external_bindings:
        if (not isinstance(row, dict) or set(row) - {'id', 'source_id', 'definition_sha256', 'check_ids'}
                or row.get('id') not in external or row['id'] in seen):
            raise ValueError('External bindings must retain distinct original prerequisite IDs')
        seen.add(row['id'])
        external[row['id']].update(deepcopy(row), state='implemented')
    _admit_operations(plan, known_operations)
    validation = validate_plan_coverage(plan, contract)
    if not validation['valid']:
        raise ValueError('Scope binding admission failed: ' + json.dumps(validation['errors']))
    return plan, validation


def dispatch_bind_scope(service, args):
    from .service import COMMANDS, EXTRA_TOOLS
    allowed = {'bindings', 'external_bindings', 'plan_id', 'include_plan', 'create_loop'}
    if set(args) - allowed:
        raise ValueError('Unsupported scope-plan arguments')
    for field in ('bindings', 'external_bindings'):
        if not isinstance(args.get(field, []), list):
            raise ValueError(field + ' must be an array')
    folder = service.store.project_dir / 'history' / 'scope_plans'
    base_plan = None
    if args.get('plan_id') is not None:
        identity = args['plan_id']
        if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity):
            raise ValueError('A retained scope plan requires its full SHA-256 identity')
        base_plan = json.loads((folder / identity / 'plan.json').read_text(encoding='utf-8'))
        if _digest(base_plan) != identity:
            raise ValueError('Retained scope plan bytes changed')
    contract = load_upgrade_contract()
    plan, validation = bind_scope(args.get('bindings', []), args.get('external_bindings', []),
                                  contract=contract, base_plan=base_plan,
                                  known_operations=set(COMMANDS) | set(EXTRA_TOOLS))
    if validation['ready']:
        validate_contract(plan)
    identity = _digest(plan); target = folder / identity
    target.mkdir(parents=True, exist_ok=True)
    atomic_json(target / 'plan.json', plan)
    atomic_json(target / 'admission.json', {'plan_id': identity, 'validation': validation,
                                          'execution': 'not_run', 'qualification': 'not_run'})
    result = {'status': 'ready' if validation['ready'] else 'needs_bindings',
              'plan_id': identity, 'path': str(target / 'plan.json'),
              'contract_sha256': contract['contract_sha256'], 'validation': validation,
              'execution': 'not_run', 'qualification': 'not_run'}
    if args.get('include_plan'):
        result['plan'] = plan
    if args.get('create_loop'):
        if validation['ready']:
            result['loop'] = service.call('verification.create', plan)
            result['execution'] = 'created'
        else:
            result['loop_created'] = False
    return result

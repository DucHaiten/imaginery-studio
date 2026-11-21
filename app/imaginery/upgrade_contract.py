"""Source-preserving upgrade inventory and evidence-bound closure.

This module does not execute a producer or turn a mapped test name into proof.
VerificationLoop owns execution and selective freshness.  This layer retains
the full upgrade universe and assesses only its named, current receipts.
"""
from __future__ import annotations

from collections import Counter, deque
from copy import deepcopy
import gzip
import hashlib
import json
from pathlib import Path


class UpgradeContractError(ValueError):
    pass


def _digest(value):
    # Identical encoding to store.digest and VerificationLoop receipt seals.
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode()).hexdigest()


def _file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _strings(value):
    if isinstance(value, str):
        return [value] if value else []
    return [x for x in value if isinstance(x, str) and x] if isinstance(value, list) else []


def _unique(values):
    return list(dict.fromkeys(values))


def _order(graph):
    """Return dependency-first order and the actual nodes left by a cycle."""
    remaining = {key: set(value) for key, value in graph.items()}
    dependents = {key: set() for key in graph}
    for key, deps in remaining.items():
        for dep in deps:
            if dep in dependents:
                dependents[dep].add(key)
    ready = deque(key for key, deps in remaining.items() if not deps)
    ordered = []
    while ready:
        key = ready.popleft()
        ordered.append(key)
        for nxt in sorted(dependents[key]):
            remaining[nxt].discard(key)
            if not remaining[nxt]:
                ready.append(nxt)
    return ordered, sorted(set(graph) - set(ordered))


def _relations(record, ids):
    deps = record.get('dependencies', {})
    logical, execution, external = [], [], []
    if isinstance(deps, list):
        logical = execution = list(deps)
    elif isinstance(deps, dict):
        logical = _strings(deps.get('dependsOn'))
        execution = _strings(deps.get('executionDependsOn'))
        # Ownership/work-package/category links are not scheduling edges.
        logical += _strings(deps.get('requirements')) + _strings(deps.get('normative_ids'))
        if record.get('kind') == 'baseline_case':
            logical += _strings(deps.get('wire')) + _strings(deps.get('qualification'))
            logical += _strings(record.get('original', {}).get('dependsOn'))
            logical += _strings(record.get('original', {}).get('selectedActualBodies'))
            named_kernels = set(_strings(deps.get('kernels')))
            for index, kernel in enumerate(_strings(deps.get('kernels'))):
                if kernel in ids:
                    logical.append(kernel)
                else:
                    external.append({'key': record['id'] + '/kernels/' + str(index),
                                     'source_id': kernel, 'relation': 'conditional_kernel_candidate',
                                     'conditional_rules': deepcopy(deps.get('conditional_rules', [])),
                                     'source': deepcopy(record.get('source', {}))})
            route = record.get('original', {}).get('exactRoute', {})
            # Some original cases have empty/null summary fields while their
            # authoritative original route retains required kernel bindings.
            def route_units(value, pointer):
                if isinstance(value, dict):
                    if isinstance(value.get('kernelId'), str):
                        yield value['kernelId'], pointer + '/kernelId', value
                    for key, child in value.items():
                        if key in {'kernels', 'selectedKernelOrder'} and isinstance(child, list):
                            for index, name in enumerate(child):
                                if isinstance(name, str):
                                    yield name, pointer + '/' + key + '/' + str(index), name
                        elif isinstance(child, (dict, list)):
                            yield from route_units(child, pointer + '/' + key)
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        yield from route_units(child, pointer + '/' + str(index))
            for kernel, pointer, definition in route_units(route, '/original/exactRoute'):
                if kernel in named_kernels:
                    continue
                named_kernels.add(kernel)
                if kernel in ids:
                    logical.append(kernel)
                else:
                    external.append({'key':record['id'] + pointer, 'source_id':kernel,
                                     'relation':'original_route_kernel', 'source_pointer':pointer,
                                     'definition':deepcopy(definition),
                                     'conditional_rules':deepcopy(route.get('conditionalKernelRules',
                                                                route.get('applicability', []))),
                                     'source':deepcopy(record.get('source', {}))})
    undefined = (set(logical) | set(execution)) - ids
    if undefined:
        raise UpgradeContractError('Undefined source dependency for ' + record['id'] + ': ' + ', '.join(sorted(undefined)))
    return _unique(logical), _unique(execution), external


def _assertions(record):
    """Retain declared assertion IDs/domains; derive pointers for prose clauses."""
    rid = record['id']
    value = record.get('observable_acceptance')
    result = []
    metadata = {'id', 'version', 'status', 'scope', 'operator', 'qualificationRule',
                'originalProofContract', 'evaluation_matrix_source',
                'normative_owner', 'evidence_status', 'no_inferred_runtime_proof', 'notes'}

    def visit(item, pointer):
        if isinstance(item, dict) and isinstance(item.get('requiredAssertions'), list):
            for index, assertion in enumerate(item['requiredAssertions']):
                result.append({'id': assertion['id'], 'statement': assertion.get('statement', ''),
                               'required_domains': deepcopy(assertion.get('requiredDomains', [])),
                               'source_pointer': pointer + '/requiredAssertions/' + str(index),
                               'definition': deepcopy(assertion)})
            # Extra conformance clauses are AND obligations, not replacements.
            for key, child in item.items():
                if key.startswith('v15'):
                    visit(child, pointer + '/' + key)
        elif isinstance(item, dict) and 'id' in item and 'predicate' in item:
            result.append({'id': item['id'], 'statement': item['predicate'],
                           'required_domains': deepcopy(item.get('requiredDomains', [])),
                           'source_pointer': pointer, 'definition': deepcopy(item)})
        elif isinstance(item, dict):
            for key, child in item.items():
                if key not in metadata:
                    visit(child, pointer + '/' + key)
        elif isinstance(item, list):
            for index, child in enumerate(item):
                visit(child, pointer + '/' + str(index))
        elif isinstance(item, str) and item:
            result.append({'id': rid + ':' + pointer, 'statement': item,
                           'required_domains': [], 'source_pointer': pointer})
        elif isinstance(item, (bool, int, float)):
            result.append({'id': rid + ':' + pointer, 'statement': item,
                           'required_domains': [], 'source_pointer': pointer})

    visit(value, '/observable_acceptance')
    if record.get('kind') == 'baseline_case':
        route = record.get('original', {}).get('exactRoute', {})
        identities = {'caseId','familyId','id','title','routeId','caseReference','normativeRefs',
                      'goalIds','goalObligationIds','parentGoalIds','futureWitness'}
        visit({key:child for key,child in route.items() if key not in identities}, '/original/exactRoute')
    if not result:
        result.append({'id': rid + ':contract', 'statement': record.get('implementation_required') or record.get('title') or record,
                       'required_domains': [], 'source_pointer': '/implementation_required',
                       'requires_explicit_predicate': True})
    if len({a['id'] for a in result}) != len(result):
        raise UpgradeContractError('Duplicate assertion IDs in ' + rid)
    return result


def load_upgrade_contract(path=None, *, source_index_path=None, independent_index_path=None):
    """Load every original requirement without replacing its IDs or meaning.

    Optional paths support source auditing and tests. The independent plaintext
    index is checked when supplied; portable installs rely on its pinned import
    digest and the identical packaged source digest.
    """
    path = Path(path) if path else Path(__file__).with_name('specs') / 'upgrade_v051_contract.json'
    spec = json.loads(path.read_text(encoding='utf-8'))
    if spec.get('schema') != 'imaginery.upgrade-contract.v051':
        raise UpgradeContractError('Unsupported upgrade contract schema')
    binding = spec['source_index']
    source_path = Path(source_index_path) if source_index_path else path.parent / binding['packaged_path']
    if _file_hash(source_path) != binding['packaged_sha256']:
        raise UpgradeContractError('Original packaged scope bytes changed')
    source = json.loads(gzip.decompress(source_path.read_bytes()))
    if _digest(source) != binding['canonical_sha256'] or binding['canonical_sha256'] != binding['independent_canonical_sha256']:
        raise UpgradeContractError('Original source indices are not identical')
    if independent_index_path is not None:
        independent = Path(independent_index_path)
        if (_file_hash(independent) != binding['independent_index']['sha256']
                or _digest(json.loads(independent.read_bytes())) != binding['canonical_sha256']):
            raise UpgradeContractError('Independent original scope differs')
    definitions = deepcopy(source['requirements']) + deepcopy(spec['additions'])
    counts = Counter(row['id'] for row in definitions)
    duplicates = sorted(key for key, count in counts.items() if count != 1)
    if duplicates:
        raise UpgradeContractError('Duplicate source requirement IDs: ' + ', '.join(duplicates))
    ids = set(counts)
    requirements = []
    for row in definitions:
        logical, execution, external = _relations(row, ids)
        origin = row.get('source', {})
        source_ref = origin.get('path', '') + '#' + str(origin.get('pointer', origin.get('start_line', '')))
        text = row.get('title')
        if not isinstance(text, str) or not text.strip():
            text = row.get('original', {}).get('exactRoute', {}).get('positive')
        if not isinstance(text, str) or not text.strip():
            text = json.dumps(row, sort_keys=True, ensure_ascii=False)
        requirements.append({'id': row['id'], 'text': text, 'source_ref': source_ref,
                             'definition_sha256': _digest(row), 'definition': row, 'required': True,
                             'logical_dependencies': logical, 'execution_dependencies': execution,
                             'external_prerequisites': external, 'assertions': _assertions(row)})
    graph = {r['id']: set(r['logical_dependencies'] + r['execution_dependencies']) for r in requirements}
    ordered, cycle = _order(graph)
    if cycle:
        raise UpgradeContractError('Cyclic source prerequisites: ' + ', '.join(cycle))
    payload = {'schema': spec['schema'], 'id': spec['id'], 'requirements': requirements,
               'source_index': deepcopy(binding), 'sources': deepcopy(spec['sources']),
               'scope_invariants': deepcopy(source.get('scope_invariants', [])),
               'baseline_counts': deepcopy(source.get('baseline_counts', {})),
               'closure_policy': deepcopy(spec['closure_policy']), 'dependency_order': ordered,
               'original_requirement_ids': [r['id'] for r in source['requirements']]}
    payload['contract_sha256'] = _digest(payload)
    payload['counts'] = {'requirements': len(requirements), 'original_requirements': len(source['requirements']),
                         'added_requirements': len(spec['additions']),
                         'by_kind': dict(Counter(r['definition']['kind'] for r in requirements))}
    return payload


def validate_plan_coverage(plan, contract=None):
    """Check exhaustive mappings and ordering; OPEN bindings remain non-ready.

    Required supplement: requirement_bindings, one row per source ID, with
    id/definition_sha256/gate_id/state. Runnable rows additionally bind producer,
    check_ids, final_check_ids and assertion_checks[{assertion_id,check_id,domain}].
    This is structural admission, not execution or closure.
    """
    contract = contract or load_upgrade_contract()
    errors, open_ids = [], []

    def error(code, message, **context):
        errors.append({'code': code, 'message': message, **context})

    if not isinstance(plan, dict):
        return {'valid': False, 'ready': False, 'coverage_complete': False,
                'errors': [{'code': 'PLAN_TYPE', 'message': 'Plan must be an object'}]}
    unsigned_contract = {k:v for k,v in contract.items() if k not in {'contract_sha256', 'counts'}}
    if _digest(unsigned_contract) != contract.get('contract_sha256'):
        error('CONTRACT_INTEGRITY', 'The loaded source contract changed after import')
    expected = {r['id']: r for r in contract['requirements']}
    for rid, original in expected.items():
        if _digest(original['definition']) != original['definition_sha256']:
            error('CONTRACT_INTEGRITY', 'Original definition differs from its import digest', requirement_id=rid)
    if plan.get('contract_sha256') != contract['contract_sha256']:
        error('CONTRACT_IDENTITY', 'Plan must bind the unchanged full upgrade contract')

    def indexed(rows, label):
        found = {}
        if not isinstance(rows, list):
            error('INVALID_' + label, label + ' must be a list')
            return found
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
                error('INVALID_' + label, 'Every ' + label + ' row needs a stable ID')
            elif row['id'] in found:
                error('DUPLICATE_' + label, 'Repeated ID: ' + row['id'])
            else:
                found[row['id']] = row
        return found

    rows = indexed(plan.get('requirements', []), 'REQUIREMENT')
    missing = sorted(set(expected) - set(rows))
    undefined = sorted(set(rows) - set(expected))
    if missing:
        error('OMITTED_SOURCE_IDS', 'Required original or migration IDs are absent', ids=missing)
    if undefined:
        error('UNDEFINED_SOURCE_IDS', 'Plan introduced undefined source IDs', ids=undefined)
    for rid in set(rows) & set(expected):
        row, original = rows[rid], expected[rid]
        if row.get('text') != original['text'] or row.get('source_ref') != original['source_ref']:
            error('WEAKENED_REQUIREMENT', 'Source-bound text or provenance was changed', requirement_id=rid)
        if row.get('required', True) is not True:
            error('WEAKENED_REQUIREMENT', 'A source obligation cannot become optional', requirement_id=rid)
        for name in ('definition', 'definition_sha256', 'logical_dependencies',
                     'execution_dependencies', 'external_prerequisites', 'assertions'):
            if name in row and row[name] != original[name]:
                error('WEAKENED_REQUIREMENT', 'Supplied source semantics changed: ' + name, requirement_id=rid)

    gates = indexed(plan.get('gates', []), 'GATE')
    placements, checks, work = {}, {}, {}
    graph = {}
    for gid, gate in gates.items():
        deps = gate.get('depends_on', [])
        if not isinstance(deps, list) or any(not isinstance(x, str) for x in deps):
            error('INVALID_GATE_DEPENDENCIES', 'Gate dependencies must be IDs', gate_id=gid)
            deps = []
        graph[gid] = set(deps)
        if len(deps) != len(set(deps)):
            error('DUPLICATE_GATE_DEPENDENCY', 'Repeated prerequisite', gate_id=gid)
        for dep in graph[gid] - set(gates):
            error('UNDEFINED_GATE_DEPENDENCY', 'Unknown gate prerequisite: ' + dep, gate_id=gid)
        assigned = gate.get('requirement_ids', [])
        if not isinstance(assigned, list):
            assigned = []
            error('INVALID_GATE_REQUIREMENTS', 'Gate requirement IDs must be a list', gate_id=gid)
        for rid in assigned:
            if not isinstance(rid, str) or rid not in expected:
                error('UNDEFINED_SOURCE_IDS', 'Unknown gate requirement: ' + str(rid), gate_id=gid)
            elif rid in placements:
                error('DUPLICATE_REQUIREMENT_MAPPING', 'Requirement assigned to multiple gate entries', requirement_id=rid)
            else:
                placements[rid] = gid
        work[gid] = {x.get('operation') for x in gate.get('work', []) if isinstance(x, dict)}
        for check in gate.get('checks', []):
            if not isinstance(check, dict) or not check.get('id'):
                error('UNNAMED_CHECK', 'Each check needs a stable ID', gate_id=gid)
                continue
            if check['id'] in checks:
                error('DUPLICATE_CHECK_ID', 'Check IDs must identify one invocation specification', check_id=check['id'])
            checks[check['id']] = (gid, check)
            if not check.get('operation') or not check.get('assertions'):
                error('EMPTY_CHECK', 'A named check needs an operation and observable assertions', check_id=check['id'])
    unmapped = sorted(set(expected) - set(placements))
    if unmapped:
        error('OMITTED_GATE_MAPPING', 'Required IDs have no gate', ids=unmapped)
    gate_order, cycles = _order(graph)
    if cycles and not any(e['code'] == 'UNDEFINED_GATE_DEPENDENCY' for e in errors):
        error('CIRCULAR_GATE_DEPENDENCIES', 'Gate dependencies are cyclic', ids=cycles)
    ancestors = {}
    for gid in gate_order:
        ancestors[gid] = set(graph[gid])
        for dep in graph[gid]:
            ancestors[gid].update(ancestors.get(dep, set()))
    for rid, gid in placements.items():
        for dep in expected[rid]['execution_dependencies']:
            previous = placements.get(dep)
            if previous is None or (previous != gid and previous not in ancestors.get(gid, set())):
                error('UNCLOSED_EXECUTION_PREREQUISITE', 'Execution predecessor is not in this or a prerequisite gate',
                      requirement_id=rid, prerequisite_id=dep, gate_id=gid)

    declared_open = {b.get('id') for b in plan.get('requirement_bindings', [])
                     if isinstance(b, dict) and b.get('state') == 'open'}
    finals = indexed(plan.get('final_checks', []), 'FINAL_CHECK')
    final_covered = set()
    for cid, check in finals.items():
        if cid in checks:
            error('DUPLICATE_CHECK_ID', 'Final and local checks must have distinct IDs', check_id=cid)
        listed = check.get('requirement_ids', [])
        if not isinstance(listed, list) or any(not isinstance(r, str) for r in listed):
            error('INVALID_FINAL_REQUIREMENTS', 'Final check must name requirement IDs', check_id=cid)
            continue
        if len(listed) != len(set(listed)):
            error('DUPLICATE_FINAL_REQUIREMENT', 'Repeated ID in final check', check_id=cid)
        unknown = set(listed) - set(expected)
        if unknown:
            error('UNDEFINED_SOURCE_IDS', 'Final check names unknown requirements', ids=sorted(unknown))
        final_covered.update(listed)
        if (not check.get('operation') or not check.get('assertions')) and not set(listed) <= declared_open:
            error('EMPTY_FINAL_CHECK', 'Final consumer requires an operation and observable assertions', check_id=cid)
    if set(expected) - final_covered:
        error('OMITTED_FINAL_REQUIREMENTS', 'Final consumer coverage omits required IDs', ids=sorted(set(expected) - final_covered))

    bindings = indexed(plan.get('requirement_bindings', []), 'BINDING')
    if set(bindings) != set(expected):
        error('BINDING_COVERAGE', 'Bindings must preserve the exact complete source ID set',
              missing=sorted(set(expected) - set(bindings)), undefined=sorted(set(bindings) - set(expected)))
    for rid in set(bindings) & set(expected):
        binding, original = bindings[rid], expected[rid]
        if binding.get('definition_sha256') != original['definition_sha256']:
            error('SOURCE_DEFINITION_CHANGED', 'Full original requirement definition is not bound', requirement_id=rid)
        gid = placements.get(rid)
        if binding.get('gate_id') != gid:
            error('WRONG_BINDING_GATE', 'Binding must name the gate owning this ID', requirement_id=rid)
        if binding.get('state') == 'open':
            open_ids.append(rid)
            continue
        if binding.get('state') not in {'implemented', 'ready'}:
            error('INVALID_BINDING_STATE', 'Only open, implemented or ready can be planned; verified is evidence-derived', requirement_id=rid)
        if not binding.get('producer') or binding['producer'] not in work.get(gid, set()):
            error('MISSING_PRODUCER', 'Producer must name actual work in the owning gate', requirement_id=rid)
        local = binding.get('check_ids', [])
        if not local or any(cid not in checks or checks[cid][0] != gid for cid in local):
            error('MISSING_NAMED_CHECK', 'Every runnable requirement needs checks in its gate', requirement_id=rid)
        final_ids = binding.get('final_check_ids', [])
        if not final_ids or any(cid not in finals or rid not in finals[cid].get('requirement_ids', []) for cid in final_ids):
            error('MISSING_FINAL_CONSUMER', 'Every runnable requirement needs a final consumer witness', requirement_id=rid)
        assertion_map = {}
        for item in binding.get('assertion_checks', []):
            aid, cid = item.get('assertion_id'), item.get('check_id')
            if cid not in local:
                error('UNBOUND_ASSERTION_CHECK', 'Assertion uses an undeclared local check', requirement_id=rid)
            paths = item.get('observation_paths', [])
            available = {a.get('path') for a in checks.get(cid, ('', {}))[1].get('assertions', [])}
            if not paths or not set(paths) <= available:
                error('UNBOUND_ASSERTION_PREDICATE', 'Each source assertion must name actual checked result paths', requirement_id=rid,
                      assertion_id=aid, check_id=cid)
            assertion_map.setdefault(aid, set()).add(item.get('domain'))
        assertions = {a['id']: a for a in original['assertions']}
        if set(assertion_map) != set(assertions):
            error('SOURCE_ASSERTION_COVERAGE', 'All and only original acceptance assertions must be mapped', requirement_id=rid,
                  missing=sorted(set(assertions)-set(assertion_map)), undefined=sorted(str(x) for x in set(assertion_map)-set(assertions)))
        for aid in set(assertions) & set(assertion_map):
            domains = set(assertions[aid]['required_domains'])
            if domains - assertion_map[aid] or None in assertion_map[aid]:
                error('WEAKENED_PROOF_DOMAIN', 'Original proof domains require AND coverage', requirement_id=rid, assertion_id=aid)

    required_external = {e['key']: e for r in expected.values() for e in r['external_prerequisites']}
    external = indexed(plan.get('external_prerequisites', []), 'EXTERNAL_PREREQUISITE')
    if set(external) != set(required_external):
        error('EXTERNAL_PREREQUISITE_COVERAGE', 'Source unit prerequisites must remain explicitly accounted for',
              missing=sorted(set(required_external)-set(external)), undefined=sorted(set(external)-set(required_external)))
    open_external = []
    for key in set(external) & set(required_external):
        row, required = external[key], required_external[key]
        if row.get('definition_sha256') != _digest(required) or row.get('source_id') != required['source_id']:
            error('EXTERNAL_DEFINITION_CHANGED', 'Original external prerequisite was changed', prerequisite_id=key)
        if row.get('state') == 'open':
            open_external.append(key)
        else:
            if row.get('state') not in {'implemented', 'ready'}:
                error('INVALID_EXTERNAL_STATE', 'External prerequisite state is evidence-derived only after execution', prerequisite_id=key)
            if not row.get('check_ids') or any(cid not in checks for cid in row['check_ids']):
                error('UNBOUND_EXTERNAL_PROOF', 'External prerequisite requires a current named check', prerequisite_id=key)
    valid = not errors
    return {'valid': valid, 'coverage_complete': not missing and not unmapped and not undefined and set(bindings)==set(expected),
            'ready': valid and not open_ids and not open_external, 'errors': errors,
            'required_count': len(expected), 'mapped_count': len(placements), 'missing_ids': missing,
            'undefined_ids': undefined, 'open_ids': sorted(open_ids), 'open_external_prerequisites': sorted(open_external),
            'gate_order': gate_order, 'scope': 'Structural coverage only; no runtime acceptance is implied.'}


def assess_coverage(plan, evidence, contract=None, *, root=None, current_basis=None, basis_validator=None, path_resolver=None):
    """Derive per-ID status from VerificationLoop status and retained receipts.

    Pass basis_validator=loop.is_basis_current for actual selective freshness.
    Standalone callers can instead supply {receipt_id: exact_current_basis}.
    Receipts must be on disk, canonically sealed and contain current artifacts.
    Unknown semantics/targets remain open; status counters are derived below.
    """
    contract = contract or load_upgrade_contract()
    validation = validate_plan_coverage(plan, contract)
    requirements = {r['id']: r for r in contract['requirements']}
    if not validation['valid']:
        return {'status': 'invalid_plan', 'complete': False, 'validation': validation, 'requirements': []}
    evidence = evidence if isinstance(evidence, dict) else {}
    root = Path(root).resolve() if root else Path.cwd()
    bindings = {b['id']: b for b in plan['requirement_bindings']}
    states = evidence.get('gates', {})
    final = evidence.get('final', {})
    receipts, invalid_receipts = {}, {}
    invalid_acceptances, accepted_nodes, producer_bases = {}, {}, {}
    check_specs = {c['id']:(g['id'], c) for g in plan['gates'] for c in g.get('checks', [])}
    check_specs.update({c['id']:('__final__', c) for c in plan['final_checks']})
    execution_contract = evidence.get('contract')
    evidence_identity = (isinstance(execution_contract, dict)
                         and evidence.get('contract_hash') == _digest(execution_contract)
                         and execution_contract.get('contract_sha256') == contract['contract_sha256']
                         and execution_contract.get('requirement_bindings') == plan['requirement_bindings']
                         and execution_contract.get('requirements') == plan['requirements']
                         and execution_contract.get('external_prerequisites', []) == plan.get('external_prerequisites', [])
                         and bool(evidence.get('loop_id')))

    def resolve(path):
        if path_resolver is not None:
            return Path(path_resolver(path))
        value = Path(path)
        return value if value.is_absolute() else root/value

    # Read the sealed evidence first. Acceptance records select actual invocation
    # sets; arbitrary extra successful receipts cannot substitute for a failed one.
    retained = {}
    for receipt_id, locator in evidence.get('receipt_index', {}).items():
        try:
            path = resolve(locator['path'])
            row = json.loads(path.read_text(encoding='utf-8'))
            actual_hash = _digest({k:v for k,v in row.items() if k != 'receipt_hash'})
            if (row.get('id') != receipt_id or row.get('receipt_hash') != actual_hash
                    or locator.get('receipt_hash') != actual_hash):
                raise ValueError('Receipt identity/seal mismatch')
            if (not evidence_identity or row.get('contract_hash') != evidence.get('contract_hash')
                    or row.get('loop_id') != evidence.get('loop_id')):
                raise ValueError('Receipt does not belong to the bound immutable execution contract')
            if row.get('basis_after', {}).get('args_hash') != _digest(row.get('args', {})):
                raise ValueError('Receipt argument basis does not match the invoked arguments')
            argument_ref = row.get('arguments_ref')
            if argument_ref:
                payload = resolve(argument_ref['path'])
                if (payload.stat().st_size!=argument_ref['bytes'] or _file_hash(payload)!=argument_ref['sha256']
                        or _digest(row.get('args',{}))!=argument_ref['value_sha256']
                        or json.loads(payload.read_text(encoding='utf-8'))!=row.get('args',{})):
                    raise ValueError('Retained large invocation arguments changed')
            if row.get('phase') in {'check', 'final_check'}:
                owner, spec = check_specs.get(row.get('check_id'), (None, {}))
                if row.get('gate_id') != owner or row.get('operation') != spec.get('operation'):
                    raise ValueError('Receipt is not the named checker operation')
                expected_predicates = [
                    {'path': a['path'], 'predicate': key, 'expected': value}
                    for a in spec.get('assertions', []) for key,value in a.items() if key != 'path']
                observed_predicates = [{k:a.get(k) for k in ('path','predicate','expected')}
                                       for a in row.get('assertions', [])]
                if sorted(observed_predicates, key=_digest) != sorted(expected_predicates, key=_digest):
                    raise ValueError('Receipt predicates differ from the immutable named check')
            retained[receipt_id] = row
        except (OSError, ValueError, KeyError, TypeError) as exc:
            invalid_receipts[receipt_id] = str(exc)

    node_specs = {g['id']:g for g in plan['gates']}
    node_specs['__final__'] = {'checks': plan['final_checks'], 'requirement_ids': list(requirements)}
    for gid, state in [*states.items(), ('__final__', final)]:
        accepted = state.get('accepted')
        if state.get('status') != 'accepted' or not accepted:
            continue
        try:
            if accepted.get('proof_hash') != _digest({k:v for k,v in accepted.items() if k != 'proof_hash'}):
                raise ValueError('Acceptance seal changed')
            spec = node_specs[gid]
            if accepted.get('gate_id') != gid or set(accepted.get('requirement_ids', [])) != set(spec['requirement_ids']):
                raise ValueError('Acceptance requirement ownership differs')
            ids = accepted['receipt_ids']
            if len(ids) != len(set(ids)) or any(rid not in retained for rid in ids):
                raise ValueError('Acceptance invocation set is incomplete or duplicated')
            rows = [retained[rid] for rid in ids]
            if any(r.get('gate_id') != gid for r in rows):
                raise ValueError('Acceptance includes an invocation from another gate')
            rounds = accepted['round_receipt_ids']
            if set(rounds['1']) & set(rounds['2']):
                raise ValueError('Independent checker rounds reused an invocation')
            observations = []
            for number in (1,2):
                round_ids = rounds[str(number)]
                if len(round_ids) != len(set(round_ids)) or not set(round_ids) <= set(ids):
                    raise ValueError('Checker round invocation selection differs')
                selected_round = [retained[rid] for rid in round_ids]
                if ([r.get('check_id') for r in selected_round] != [c['id'] for c in spec['checks']]
                        or any(r.get('round') != number or r.get('phase') != ('final_check' if gid == '__final__' else 'check')
                               for r in selected_round)):
                    raise ValueError('Two complete actual checker rounds are required')
                observations.append([{k:r[k] for k in ('check_id','assertions','artifacts')} for r in selected_round])
            if observations[0] != observations[1]:
                raise ValueError('Independent checker observations are unstable')
            work_rows = [r for r in rows if r.get('phase') == 'work']
            if len(work_rows) != len(accepted.get('producer_bases', [])):
                raise ValueError('Accepted producer bases are incomplete')
            effects = {effect for r in work_rows for effect in r.get('effects', [])}
            produced_files = {}
            for work_row in work_rows:
                before_files = work_row.get('basis_before', {}).get('files', {})
                for path, sha in work_row['basis_after'].get('files', {}).items():
                    if sha != before_files.get(path):
                        produced_files[path] = sha
                for artifact in work_row.get('artifacts', []):
                    if artifact['sha256'] != before_files.get(artifact['path']):
                        produced_files[artifact['path']] = artifact['sha256']
            if set(accepted.get('effects', [])) != effects or accepted.get('produced_files', {}) != produced_files:
                raise ValueError('Acceptance authored effects differ from actual work')
            for work_row, basis in zip(work_rows, accepted['producer_bases']):
                expected_basis = deepcopy(work_row['basis_after'])
                def overlaps(a,b):
                    return a == '$source' or b == '$source' or a == b or a.startswith(b+'.') or b.startswith(a+'.')
                expected_basis['reads'] = {key:sha for key,sha in expected_basis.get('reads', {}).items()
                                           if not any(overlaps(key,change) for change in effects)}
                expected_basis['files'] = {key:sha for key,sha in expected_basis.get('files', {}).items() if key not in produced_files}
                expected_basis['declared_dependencies'] = [key for key in expected_basis.get('declared_dependencies', [])
                                                           if key not in produced_files]
                if basis != expected_basis:
                    raise ValueError('Producer basis omitted an external source dependency')
                producer_bases[work_row['id']] = basis
            accepted_nodes[gid] = accepted
        except (ValueError, KeyError, TypeError) as exc:
            invalid_acceptances[gid] = str(exc)

    for receipt_id, row in retained.items():
        try:
            basis = producer_bases.get(receipt_id, row.get('basis_after'))
            if basis_validator is not None:
                verdict = basis_validator(basis)
                fresh = verdict.get('current') is True if isinstance(verdict, dict) else verdict is True
            else:
                fresh = isinstance(current_basis, dict) and receipt_id in current_basis and current_basis[receipt_id] == basis
            if not fresh:
                raise ValueError('Current source/provider/dependency basis is not verified')
            if row.get('status') != 'passed':
                raise ValueError('Invocation did not pass')
            if row.get('phase') in {'check','final_check'}:
                assertions = row.get('assertions', [])
                if not assertions or any(a.get('passed') is not True for a in assertions):
                    raise ValueError('Invocation lacks passing measured assertions')
            for artifact in row.get('artifacts', []):
                target = resolve(artifact['path'])
                if not target.is_file() or target.stat().st_size != artifact['bytes'] or _file_hash(target) != artifact['sha256']:
                    raise ValueError('Artifact bytes changed or missing')
            receipts[receipt_id] = row
        except (OSError, ValueError, KeyError, TypeError) as exc:
            invalid_receipts[receipt_id] = str(exc)

    for gid, accepted in list(accepted_nodes.items()):
        if any(rid not in receipts for rid in accepted['receipt_ids']):
            invalid_acceptances[gid] = 'Acceptance contains failed, stale or missing invocations'
            del accepted_nodes[gid]

    def selected(state, phase, check_id=None):
        accepted = state.get('accepted') or {}
        ids = accepted.get('receipt_ids', []) if accepted.get('gate_id') in accepted_nodes else []
        result = [receipts[rid] for rid in ids if rid in receipts and receipts[rid].get('phase') == phase
                  and (check_id is None or receipts[rid].get('check_id') == check_id)]
        if phase == 'work':
            # Work receipts can precede the accepted two check rounds.
            attempts = state.get('attempts', [])
            if attempts:
                result += [receipts[rid] for rid in attempts[-1].get('receipt_ids', [])
                           if rid in receipts and receipts[rid].get('phase') == 'work']
        return {r['id']:r for r in result}.values()

    def reported_domains(receipt):
        # A self-labelled result field is not a checked domain witness. The
        # immutable checker must actually assert its returned domain identity.
        values = []
        for assertion in receipt.get('assertions', []):
            path = assertion.get('path', '')
            if (path.split('.',1)[0] in {'proof_domain','proof_domains'}
                    and assertion.get('predicate') == 'equals' and assertion.get('passed') is True
                    and assertion.get('expected') == assertion.get('observed')):
                values += _strings(assertion.get('observed'))
        return set(values)

    def round_proof(state, cid, domain=None, phase='check'):
        rows = list(selected(state, phase, cid))
        # Unspecified source domains still need real executed receipt checks.
        if domain and domain != 'actual':
            rows = [row for row in rows if domain in reported_domains(row)]
        rounds = {number:{row['id'] for row in rows if row.get('round')==number} for number in (1,2)}
        return bool(rounds[1] and rounds[2] and rounds[1].isdisjoint(rounds[2]))

    final_ready = '__final__' in accepted_nodes
    external_results = {}
    check_gate = {c['id']:g['id'] for g in plan['gates'] for c in g.get('checks', [])}
    for row in plan.get('external_prerequisites', []):
        proven = row.get('state') != 'open' and bool(row.get('check_ids'))
        for cid in row.get('check_ids', []):
            state = states.get(check_gate.get(cid), {})
            proven = proven and check_gate.get(cid) in accepted_nodes and round_proof(state,cid)
        external_results[row['id']] = {'source_id':row['source_id'], 'status':'verified' if proven else 'open'}

    assessed = {}
    for rid in contract['dependency_order']:
        req, binding = requirements[rid], bindings[rid]
        state = states.get(binding['gate_id'], {})
        reasons = []
        producer_rows = [r for r in selected(state,'work') if r.get('operation') == binding.get('producer')]
        implemented = bool(producer_rows) and binding.get('state') != 'open'
        if not implemented:
            reasons.append('missing_current_named_producer')
        if binding['gate_id'] not in accepted_nodes:
            reasons.append('gate_not_currently_accepted')
        if binding.get('state') == 'open':
            reasons.append('unimplemented_binding')
        for cid in binding.get('check_ids', []):
            if not round_proof(state,cid):
                reasons.append('missing_two_current_rounds:' + cid)
        for obligation in binding.get('assertion_checks', []):
            if not round_proof(state,obligation['check_id'],obligation.get('domain')):
                reasons.append('unverified_source_assertion:' + obligation['assertion_id'] + ':' + str(obligation.get('domain')))
        final_ids = binding.get('final_check_ids', [])
        if not final_ready or not final_ids:
            reasons.append('missing_current_final_consumer')
        final_artifacts = set()
        for cid in final_ids:
            consumers = list(selected(final,'final_check',cid))
            if not round_proof(final,cid,phase='final_check') or any(not r.get('artifacts') for r in consumers):
                reasons.append('missing_final_artifact_witness:' + cid)
            for receipt in consumers:
                final_artifacts.update(a['sha256'] for a in receipt.get('artifacts', []))
        produced = {a['sha256'] for r in producer_rows for a in r.get('artifacts', [])}
        checked = {a['sha256'] for cid in binding.get('check_ids', []) for r in selected(state,'check',cid) for a in r.get('artifacts', [])}
        if final_artifacts and not final_artifacts.intersection(produced | checked):
            reasons.append('final_consumer_not_bound_to_produced_or_checked_bytes')
        for dep in _unique(req['logical_dependencies'] + req['execution_dependencies']):
            if assessed.get(dep, {}).get('status') != 'verified':
                reasons.append('unclosed_prerequisite:' + dep)
        for dep in req['external_prerequisites']:
            if external_results.get(dep['key'],{}).get('status') != 'verified':
                reasons.append('unclosed_external_prerequisite:' + dep['key'])
        status = 'verified' if not reasons else 'implemented' if implemented else 'open'
        assessed[rid] = {'id':rid,'status':status,'definition_sha256':req['definition_sha256'],
                         'gate_id':binding['gate_id'],'reasons':_unique(reasons),
                         'producer_receipt_ids':[r['id'] for r in producer_rows]}
    counts = Counter(row['status'] for row in assessed.values())
    complete = len(assessed)==len(requirements) and all(r['status']=='verified' for r in assessed.values())
    return {'status':'verified' if complete else 'open','complete':complete,'contract_sha256':contract['contract_sha256'],
            'counts':{key:counts[key] for key in ('open','implemented','verified')},
            'requirements':list(assessed.values()),'external_prerequisites':external_results,
            'invalid_receipts':invalid_receipts,'invalid_acceptances':invalid_acceptances,'validation':validation,
            'assurance':'Current named execution and artifact-bound predicate receipts only. The mapping must itself be reviewed against each original statement; this does not infer unencoded semantic or human approval.'}

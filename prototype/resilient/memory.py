"""Bind genuine coach experience and expose only aggregate selection measurements."""
from collections import Counter
from fractions import Fraction
from pathlib import Path
import re

from handoffforge.protocol import fingerprint
from prototype import benchmark as b, experiment as original
from prototype.experience import memory as earlier

POLICY = 'structured-handoff-3-resilient'
HISTORY = original.ROOT/'runs/prototype/communication-experience-five-cycle-20261208'
HISTORY_FINGERPRINT = '4ee1699157c8c88084d8aee69136452a848cd95882cf5dbe216a533d1735c848'
PAIR_METRICS = {'specialist_facts':'upstream_exact', 'coordinator_facts':'coordinator_exact_given_received',
                'end_to_end_facts':'end_to_end_exact', 'correct_conflicts':'end_to_end_conflicts'}
ERROR_METRICS = {'missed_conflicts':'missing_conflict', 'inconsistent_conflicts':'inconsistent_conflict',
                 'unsupported_facts':'unsupported', 'distorted_facts':'changed'}
GATE_NAMES = {
    'primary': 'case_primary_regression', 'upstream_exact': 'specialist_fact_regression',
    'end_to_end_exact': 'end_to_end_fact_regression', 'end_to_end_conflicts': 'conflict_fidelity_regression',
    **{key:key+'_regression' for key in b.REGRESSIONS}
}
OTHER_GATES = {'Mean paired primary gain below threshold':'minimum_paired_gain',
               'Fewer than two improved pairs':'minimum_improved_pairs',
               'tokens ratio missing or over limit':'token_efficiency',
               'seconds ratio missing or over limit':'latency_efficiency'}


def rows_at(cycle_dir, stage):
    return [original.read_json(path) for path in sorted((cycle_dir/stage).glob('*.json'))]


def counts(rows):
    errors = Counter()
    for row in rows:
        errors.update(row['metrics']['errors'])
    totals = {name:[sum(row['metrics'][key][i] for row in rows) for i in (0,1)]
              for name,key in PAIR_METRICS.items()}
    totals.update({name:errors[key] for name,key in ERROR_METRICS.items()})
    totals['distorted_fields'] = sum(errors['changed_'+field] for field in b.FIELDS)
    return totals


def failures(directory, rows):
    grouped = Counter()
    for row in rows:
        if row['status'] not in {'failed','interrupted'}:
            continue
        transfer = row['transfers'][-1] if row['transfers'] else {}
        code = row.get('failure')
        if code is None and row.get('reason','').startswith('ModelError:'):
            path = directory/'attempts'/f"{row['attempt_end']:04d}.json"
            if path.is_file():
                from .execution import provider_output_failure
                saved = original.read_json(path)
                if saved['token_usage']['total_tokens'] is not None:
                    code = provider_output_failure(saved['provider'])
        role = transfer.get('role')
        grouped[row['arm'],role if role in b.ROLES else None,code or 'execution_interrupted'] += 1
    return [{'arm':arm, 'role':role, 'failure':reason, 'count':count}
            for (arm,role,reason),count in grouped.items()]


def measurements(directory, cycle, cycle_dir):
    rows = rows_at(cycle_dir,'comparison')
    planned = cycle['primary_selection_schedule_size']
    schedule = original.read_json(cycle_dir/'schedule.json')
    original.require(planned == len(schedule), 'Comparison denominator differs from frozen schedule')
    result_path = cycle_dir/'comparison.json'
    result = b.compare(rows,schedule)
    if result_path.exists():
        original.require(result == original.read_json(result_path), 'Comparison differs from original scoring')
    if not cycle['candidate']:
        return 'not_run', None, None
    arms = {arm:[r for r in rows if r['arm']==arm and r['status']=='completed'] for arm in ('parent','candidate')}
    if 'primary_mean_paired_gain' not in result:
        partial = {'planned':planned, 'recorded':len(rows),
                   'completed':{arm:len(items) for arm,items in arms.items()},
                   'counts_on_completed_rows_only':{arm:counts(items) for arm,items in arms.items() if items},
                   'execution_failures':failures(directory,rows)}
        return 'incomplete', None, partial
    totals = {arm:counts(items) for arm,items in arms.items()}
    scores = {arm:float(100*sum(Fraction(*r['metrics']['primary']) for r in items)/len(items))
              for arm,items in arms.items()}
    deltas = {key:(totals['candidate'][key][0]-totals['parent'][key][0] if key in PAIR_METRICS
                   else totals['candidate'][key]-totals['parent'][key]) for key in totals['parent']}
    failed_gates = set()
    for reason in result['reasons']:
        if reason in OTHER_GATES:
            failed_gates.add(OTHER_GATES[reason])
        else:
            match = re.fullmatch(r'selection-\d+ (\w+) regression',reason)
            original.require(match is not None and match[1] in GATE_NAMES, 'Unexpected frozen gate reason')
            failed_gates.add(GATE_NAMES[match[1]])
    return 'complete', {'primary_score_pct':scores, 'paired_gain_percentage_points':100*result['primary_mean_paired_gain'],
                        'measurement_counts':totals, 'count_delta_candidate_minus_parent':deltas,
                        'cost_ratios':result['cost_ratios'], 'failed_gates':sorted(failed_gates),
                        'passed_frozen_gates':result['passed'], 'paired_investigations':planned}, None


def record(directory, frozen, attempt, cycle, policy):
    cycle_dir = directory/'cycles'/f"{cycle['cycle']:02d}"
    if attempt is not None:
        row = earlier.record(directory,frozen,attempt,cycle,policy)
        saved = original.read_json(directory/attempt['file'])
        row['proposal_raw_fingerprint'] = fingerprint(saved.get('raw_content') or saved.get('provider',{}).get('raw_content'))
    else:
        row = {'experiment':frozen['experiment'], 'experiment_fingerprint':fingerprint(frozen),
               'cycle':cycle['cycle'], 'attempt_id':None, 'policy':policy,
               'evidence_origin':'synthetic_fixture' if frozen['simulated'] else 'genuine_execution',
               'parent':cycle['parent'], 'parent_role_instruction':None, 'role':None, 'append':None,
               'supporting_development_evidence':[], 'admission':'not_attempted', 'admission_reason':None,
               'selection':cycle['decision'], 'decision_reasons':cycle['reasons'], 'resulting_version':cycle['selected']}
    evaluated, aggregate, partial = measurements(directory,cycle,cycle_dir)
    dev = rows_at(cycle_dir,'development')
    row.update(evaluation=evaluated, aggregate_performance=aggregate, partial_measurements=partial,
               development_coverage={'planned':len(frozen['development']),
                                     'completed':sum(r['status']=='completed' for r in dev),
                                     'execution_failures':failures(directory,dev)})
    return row


def historical():
    from prototype.experience.experiment import load as earlier_load
    seed = [dict(row,partial_measurements=None,development_coverage=None) for row in earlier.historical()]
    directory, frozen, state = earlier_load(HISTORY)
    original.require(fingerprint(frozen) == HISTORY_FINGERPRINT and not frozen['simulated']
                     and state['status'] == 'stopped' and state['counts']['coach'] == len(state['cycles']) == 2,
                     'Expected the two sealed December 8 coach attempts')
    for entry in state['cycles']:
        cycle_path = directory/'cycles'/f"{entry['cycle']:02d}"/'cycle.json'
        cycle = original.read_json(cycle_path)
        row = record(directory,frozen,state['attempts'][cycle['coach_attempt']-1],cycle,earlier.POLICY)
        row.update(origin_cycle_sha256=entry['sha256'],
                   origin_policy_source_sha256=frozen['sources']['prototype/experience/coach.py'])
        seed.append(row)
    return seed


def blocked(rows, parent, role, instruction):
    return any(row['parent']==parent and row['role']==role and row['append']==instruction and
               (row['evaluation']=='complete' and row['selection']=='rejected' or
                row['policy']==POLICY and row['admission_reason'] in earlier.INVARIANT_REJECTIONS)
               for row in rows)


def feedback(row):
    item = {k:row[k] for k in ('experiment','cycle','parent','policy','evidence_origin','admission','evaluation','selection')}
    item['attempt'] = row['attempt_id']
    if row['aggregate_performance'] is not None:
        item['aggregate_performance'] = row['aggregate_performance']
    if row['partial_measurements'] is not None:
        item['partial_measurements'] = row['partial_measurements']
    if row['development_coverage'] and row['development_coverage']['execution_failures']:
        item['development_coverage'] = row['development_coverage']
    if row['admission'] == 'rejected':
        reason = row['admission_reason']
        known = earlier.REASONS | earlier.OTHER_ADMISSION_REASONS | {'invalid_json_output','truncated_output'}
        item['rejection_reason'] = reason if reason in known else 'Proposal did not pass admission'
    return item

"""Keep sealed coach records and expose aggregate selection feedback only."""
from collections import Counter

from handoffforge.protocol import fingerprint
from prototype import experiment as shared
from prototype.experience import memory as inherited
from prototype.resilient.memory import failures, rows_at
from . import coach, task

POLICY = coach.POLICY


def historical():
    return []


def gate_categories(reasons):
    return dict(Counter(reason.split(' ',1)[1] if reason.startswith('selection-') else reason
                        for reason in reasons))


def measurements(directory, cycle, cycle_dir):
    rows = rows_at(cycle_dir,'comparison')
    planned = shared.read_json(cycle_dir/'schedule.json')
    shared.require(len(planned)==cycle['primary_selection_schedule_size'],'Paired schedule count changed')
    if not cycle['candidate']:
        return 'not_run', None, None
    result = task.compare(rows,planned)
    path = cycle_dir/'comparison.json'
    if path.exists():
        shared.require(shared.read_json(path)==result,'Saved comparison differs from deterministic scoring')
    arms = {arm:[row['metrics'] for row in rows if row['status']=='completed' and row['arm']==arm]
            for arm in ('parent','candidate')}
    if 'primary_mean_paired_gain' not in result:
        return 'incomplete', None, {'planned':len(planned),'recorded':len(rows),
                                    'completed':{arm:len(values) for arm,values in arms.items()},
                                    'execution_failures':failures(directory,rows)}
    totals = {}
    for arm, values in arms.items():
        counts = Counter()
        for row in values:
            counts.update(row['errors'])
        ratios = ('upstream_exact','coordinator_exact_given_received','end_to_end_exact','end_to_end_relationships',
                  'citation_accuracy','critical_citations')
        totals[arm] = {
            **{key:[sum(m[key][i] for m in values) for i in (0,1)] for key in ratios},
            **{key:sum(m[key] for m in values) for key in ('category_correct','grounded_diagnosis',
                                                          'appropriate_abstention','contract_complete')},
            'errors':dict(counts),
        }
    aggregate = {'primary_mean_paired_gain':result['primary_mean_paired_gain'],'cost_ratios':result['cost_ratios'],
                 'passed_frozen_gates':result['passed'],'arms':totals,'gate_categories':gate_categories(result['reasons'])}
    return 'complete', aggregate, None


def record(directory, frozen, attempt, cycle, policy):
    folder = directory/'cycles'/f"{cycle['cycle']:02d}"
    evaluation, aggregate, partial = measurements(directory,cycle,folder)
    proposal = {}
    if attempt:
        row = inherited.record(directory,frozen,attempt,cycle,policy)
        saved = shared.read_json(directory/attempt['file'])
        row['proposal_raw_fingerprint'] = fingerprint(saved.get('raw_content') or saved.get('provider',{}).get('raw_content'))
        candidate = saved.get('value')
        if isinstance(candidate,dict):
            proposal = candidate
    else:
        row = {'experiment':frozen['experiment'],'cycle':cycle['cycle'],'attempt_id':None,'policy':policy,
               'evidence_origin':'synthetic_fixture' if frozen['simulated'] else 'genuine_execution',
               'parent':cycle['parent'],'role':None,'append':None,'supporting_development_evidence':[],
               'admission':'not_attempted','selection':cycle['decision'],'resulting_version':cycle['selected']}
    if cycle['reasons']==['Proposal rejected: '+coach.ABSTAIN]:
        row.update(admission='abstained',admission_reason=None)
    return {**row, **{key:proposal.get(key) for key in ('hypothesis','mechanism','rationale','approach','difference',
                                                       'prior_attempt','expected_benefit','regression_risk','reviewed_attempt_ids',
                                                       'prediction_metric')},
            'evaluation':evaluation,'aggregate_performance':aggregate,'partial_measurements':partial,
            'gate_categories':aggregate['gate_categories'] if aggregate else {}}

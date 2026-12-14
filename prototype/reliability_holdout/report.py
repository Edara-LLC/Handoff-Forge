"""Report paired fidelity and efficiency on the unmodified deterministic scorer."""
from collections import Counter
from fractions import Fraction

from prototype.reliability_uncertainty import benchmark, evaluation
from prototype.reliability_recursive.engine import attempt_totals


def confidence(case, metrics):
    upstream, original = set(),set()
    for role in benchmark.SPECIALISTS:
        explicit = {row['id'] for row in case['channels'][role] if row['confidence'] is not None}
        original.update(explicit)
        upstream.update(explicit.intersection(metrics['boundaries'][role]['credit']['confidence']))
    downstream = metrics['boundaries']['coordinator']
    return {'specialist_preservation':[len(upstream),len(original)],
            'coordinator_received_preservation':downstream['ratios']['confidence'],
            'end_to_end_preservation':[len(upstream.intersection(downstream['credit']['confidence'])),len(original)]}


def build(directory, frozen, state, rows, cases, fingerprint):
    gate = evaluation.compare(rows,frozen['schedule'])
    trials = []
    for row in rows:
        refs = state['attempts'][row['attempt_start']-1:row['attempt_end']]
        trial = {key:row.get(key) for key in ('case','arm','repetition','status','protocol','failure')}
        trial['usage'] = attempt_totals(directory,refs)
        if row['status']=='completed':
            metrics = row['metrics']
            trial.update(primary=metrics['primary'],qualification_preservation=metrics['qualification_preserved'],
                         confidence=confidence(cases[row['case']],metrics),
                         errors={key:metrics['errors'].get(key,0) for key in frozen['regressions']})
        trials.append(trial)
    aggregates = {}
    for arm in ('parent','candidate'):
        observed = [row for row in trials if row['arm']==arm and row['status']=='completed']
        refs = [ref for row in rows if row['arm']==arm for ref in state['attempts'][row['attempt_start']-1:row['attempt_end']]]
        counts = Counter()
        for row in observed:
            counts.update(row['errors'])
        aggregates[arm] = {'completed':len(observed),'usage':attempt_totals(directory,refs),
                           'errors':{key:counts[key] for key in frozen['regressions']},
                           **{key:[sum(row[key][i] for row in observed) for i in (0,1)]
                              for key in ('primary','qualification_preservation')},
                           'confidence':{key:[sum(row['confidence'][key][i] for row in observed) for i in (0,1)]
                                         for key in ('specialist_preservation','coordinator_received_preservation',
                                                     'end_to_end_preservation')}}
    pairs = []
    for case,repetition in sorted({(slot['case'],slot['repetition']) for slot in frozen['schedule']}):
        arms = {row['arm']:row for row in trials if (row['case'],row['repetition'])==(case,repetition)}
        pairs.append({'case':case,'repetition':repetition,'parent':arms.get('parent'),'candidate':arms.get('candidate')})
    complete = len(trials)==16 and all(trial['status']=='completed' for trial in trials)
    gain = None
    if complete:
        gain = float(Fraction(*aggregates['candidate']['primary'])-Fraction(*aggregates['parent']['primary']))
    return {'status':state['status'],'stop_reason':state.get('stop_reason'),'fingerprint':fingerprint,
            'versions':{arm:frozen['origin'][arm] for arm in ('parent','candidate')},'matched_pairs':pairs,
            'complete':complete,'aggregate_primary_delta':gain,'aggregate_primary_improved':gain>0 if gain is not None else None,
            'passed_every_holdout_gate':gate['passed'],'regression_and_efficiency_checks':gate,
            'thresholds':frozen['quality'],'aggregates':aggregates,'counts':state['counts'],
            'usage':attempt_totals(directory,state['attempts']),'spend':state['openrouter_spend']}

"""Summarize the original evaluator without changing its paired decision."""
from collections import Counter
from fractions import Fraction

from prototype import benchmark
from prototype.reliability_recursive.engine import attempt_totals


def build(directory,frozen,state,rows,cases,fingerprint):
    gates = benchmark.compare(rows,frozen['schedule'])
    trials = []
    for row in rows:
        item = {key:row.get(key) for key in ('case','arm','repetition','status','protocol','reason')}
        metrics = row.get('metrics')
        if row['status']=='completed':
            expected = set(map(tuple,cases[row['case']]['expected']['conflicts']))
            output = row['transfers'][-1]['output']
            stated = {tuple(sorted((pair['first'],pair['second']))) for pair in output['conflicts']}
            correct,total = metrics['end_to_end_conflicts']
            item.update({key:metrics[key] for key in ('primary','upstream_exact','end_to_end_exact',
                        'coordinator_exact_given_received','end_to_end_conflicts','errors')})
            item.update(missed_conflicts=total-correct,false_conflicts=len(stated-expected),
                        inconsistent_conflicts=metrics['errors'].get('inconsistent_conflict',0))
        trials.append(item)

    arms = {}
    for arm in ('parent','candidate'):
        done = [trial for trial in trials if trial['arm']==arm and trial['status']=='completed']
        refs = [ref for row in rows if row['arm']==arm for ref in state['attempts'][row['attempt_start']-1:row['attempt_end']]]
        errors = Counter()
        for trial in done:
            errors.update(trial['errors'])
        arms[arm] = {'completed':len(done),'usage':attempt_totals(directory,refs),'errors':dict(errors),
                     'primary_mean':float(sum(Fraction(*trial['primary']) for trial in done)/len(done)) if done else None,
                     **{key:[sum(trial[key][i] for trial in done) for i in (0,1)] for key in ('primary','upstream_exact',
                         'end_to_end_exact','coordinator_exact_given_received','end_to_end_conflicts')},
                     **{key:sum(trial[key] for trial in done) for key in ('missed_conflicts','false_conflicts','inconsistent_conflicts')}}
    complete = len(rows)==len(frozen['schedule']) and all(row['status']=='completed' for row in rows)
    delta = gates.get('primary_mean_paired_gain') if complete else None
    return {'status':state['status'],'stop_reason':state.get('stop_reason'),'fingerprint':fingerprint,
            'study_label':frozen['study_label'],'complete':complete,'aggregate_primary_delta':delta,
            'aggregate_primary_improved':delta>0 if delta is not None else None,
            'passed_every_holdout_gate':gates['passed'],'regression_and_efficiency_checks':gates,
            'versions':{arm:frozen['origin'][arm] for arm in arms},'thresholds':frozen['quality'],
            'arms':arms,'trials':trials,'counts':state['counts'],'spend':state['openrouter_spend'],
            'usage':attempt_totals(directory,state['attempts'])}

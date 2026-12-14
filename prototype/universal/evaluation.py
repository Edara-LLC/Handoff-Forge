"""Independent research-selection paths on the frozen incident task metrics."""
from collections import Counter
from fractions import Fraction

from prototype.incident_reference import interface

NEW_POLICY = {
    'structural_readiness':{'completed_development':6,'validated_transfers_per_investigation':4,
                            'allow_zero_selected_references':True,'invalid_reference_errors':0},
    'communication_path':{'min_mean_gain':[1,50],'min_improved_pairs':2},
    'task_path':{'metric':'grounded_diagnosis','minimum_net_gain':2,'minimum_distinct_improved_cases':2},
    'final_usability':{'scope':'Separate, authorized candidate testing and independent review.',
                       'minimum_development_readiness':interface.QUALIFICATION},
}
QUALITY = {**interface.QUALITY,**NEW_POLICY}
# Keep the reference pilot's existing penalty rules and add citation-coverage non-regression.
REGRESSIONS = (*interface.REGRESSIONS,'critical_citations')
RATIOS = ('primary','upstream_exact','coordinator_exact_given_received','end_to_end_exact',
          'end_to_end_relationships','citation_accuracy','critical_citations','reference_validity')
OUTCOMES = ('category_correct','grounded_diagnosis','appropriate_abstention','contract_complete')
GAIN_REASONS = {'Mean paired primary gain below threshold','Fewer than two improved pairs'}


def structural(rows,development):
    required = QUALITY['structural_readiness']
    expected = {case['id'] for case in development}
    completed = [r for r in rows if r['status']=='completed']
    transfers = [t for row in completed for t in row['transfers']]
    counts = Counter()
    for row in rows:
        for t in row['transfers']:
            counts.update(t.get('reference_check',{}).get('errors',{}))
    reasons = []
    if (len(completed)!=required['completed_development'] or len(rows)!=len(expected)
            or {r['case'] for r in completed}!=expected or any(row['arm']!='development' for row in rows)):
        reasons.append('incomplete_development_contracts')
    if (len(transfers)!=required['completed_development']*required['validated_transfers_per_investigation']
            or any(t['status']!='completed' or 'reference_check' not in t or 'output' not in t for t in transfers)):
        reasons.append('missing_validated_transfers')
    if sum(counts.values())>required['invalid_reference_errors']:
        reasons.append('invalid_structural_reference')
    return {'passed':not reasons,'reasons':reasons,'completed':len(completed),'ratios':{},
            'counts':{'validated_transfers':sum(t['status']=='completed' and 'reference_check' in t for t in transfers),
                      'invalid_reference_errors':sum(counts.values())}}


def summarize(rows):
    metrics = [row['metrics'] for row in rows if row['status']=='completed']
    errors = Counter()
    for m in metrics:
        errors.update(m['errors'])
    return {
        'completed':len(metrics),
        'communication':{key:[sum(m[key][i] for m in metrics) for i in (0,1)] for key in RATIOS},
        'task':{key:sum(m[key] for m in metrics) for key in OUTCOMES},
        'errors':dict(errors),
    }


def compare(rows,planned):
    inherited = interface.compare(rows,planned)
    if 'primary_mean_paired_gain' not in inherited:
        return inherited
    safety = [reason for reason in inherited['reasons'] if reason not in GAIN_REASONS]
    communication_passed = not GAIN_REASONS.intersection(inherited['reasons'])
    task_deltas = {}
    task_config = QUALITY['task_path']
    for case in sorted({row['case'] for row in rows}):
        parent,candidate = ([row['metrics'] for row in rows if row['case']==case and row['arm']==arm]
                            for arm in ('parent','candidate'))
        metric = task_config['metric']
        task_deltas[case] = sum(m[metric] for m in candidate)-sum(m[metric] for m in parent)
        if sum(Fraction(*m['critical_citations']) for m in candidate)<sum(Fraction(*m['critical_citations']) for m in parent):
            safety.append(f'{case} critical_citations regression')
    task_passed = (sum(task_deltas.values())>=task_config['minimum_net_gain'] and
                   sum(delta>0 for delta in task_deltas.values())>=task_config['minimum_distinct_improved_cases'])
    routes = [key for key,passed in (('communication',communication_passed),('task',task_passed)) if passed]
    reasons = sorted(safety) + ([] if routes else ['Neither frozen improvement path met its minimum'])
    return {**inherited,'passed':not safety and bool(routes),
            'reasons':reasons,
            'independent_regression_failures':sorted(safety),'improvement_paths_met':routes,
            'classification':(' and '.join(routes) if not safety and routes else None),
            'task_grounded_net_gain':sum(task_deltas.values()),
            'task_grounded_cases_improved':sum(delta>0 for delta in task_deltas.values()),
            'task_case_deltas':task_deltas}

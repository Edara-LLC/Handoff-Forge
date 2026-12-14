"""Store original proposals and return aggregate, dimension-specific paired feedback."""
from handoffforge.protocol import fingerprint
from prototype import experiment as shared
from prototype.experience.memory import record as inherited_record
from prototype.incident.experience import gate_categories
from prototype.resilient.memory import failures, rows_at
from . import adapters, coach, evaluation

POLICY = adapters.Incident.POLICY


def historical():
    return []


def measurements(directory,cycle,folder):
    rows = rows_at(folder,'comparison')
    planned = shared.read_json(folder/'schedule.json')
    shared.require(len(planned)==cycle['primary_selection_schedule_size'],'Paired schedule changed')
    if not cycle['candidate']:
        return 'not_run',None,None
    result = evaluation.compare(rows,planned)
    file = folder/'comparison.json'
    if file.exists():
        shared.require(result==shared.read_json(file),'Comparison differs from frozen scoring')
    arms = {arm:evaluation.summarize([row for row in rows if row['arm']==arm]) for arm in ('parent','candidate')}
    if 'primary_mean_paired_gain' not in result:
        return 'incomplete',None,{'planned':len(planned),'recorded':len(rows),
                                   'completed_by_arm':{arm:m['completed'] for arm,m in arms.items()},
                                   'execution_failures':failures(directory,rows)}
    return 'complete',{
        'arms':arms,'communication_mean_paired_gain':result['primary_mean_paired_gain'],
        'grounded_diagnosis_net_gain':result['task_grounded_net_gain'],
        'grounded_diagnosis_cases_improved':result['task_grounded_cases_improved'],
        'improvement_paths_met':result['improvement_paths_met'],
        'passed_frozen_gates':result['passed'],'cost_ratios':result['cost_ratios'],
        'gate_categories':gate_categories(result['reasons']),
    },None


def record(directory,frozen,attempt,cycle,policy):
    folder = directory/'cycles'/f"{cycle['cycle']:02d}"
    evaluation_status,aggregate,partial = measurements(directory,cycle,folder)
    if not attempt:
        return {'experiment':frozen['experiment'],'cycle':cycle['cycle'],'attempt_id':None,'policy':policy,
                'parent':cycle['parent'],'role':None,'append':None,'evaluation':evaluation_status,
                'admission':'not_attempted','selection':cycle['decision'],'resulting_version':cycle['selected']}
    row = inherited_record(directory,frozen,attempt,cycle,policy)
    saved = shared.read_json(directory/attempt['file'])
    proposal = saved.get('value')
    proposal = proposal if isinstance(proposal,dict) else {}
    amendment = proposal.get('amendment')
    refs = proposal.get('development_example_refs')
    row.update(append=amendment.strip() if isinstance(amendment,str) else None,
               weakness=proposal.get('observed_failure'),hypothesis=proposal.get('hypothesis'),
               mechanism=proposal.get('mechanism'),communication_effect=proposal.get('communication_effect'),
               task_effect=proposal.get('task_effect'),prior_attempt_ref=proposal.get('prior_attempt_ref'),
               risk=proposal.get('risk'),difference=proposal.get('difference'),
               proposal_raw_fingerprint=fingerprint(saved.get('raw_content') or saved.get('provider',{}).get('raw_content')),
               supporting_development_evidence=[e for e in saved['payload']['examples'] if isinstance(refs,list)
                                                 and e['role']==row['role'] and e['id'] in refs],
               evaluation=evaluation_status,aggregate_performance=aggregate,partial_measurements=partial)
    if cycle['reasons']==['Proposal rejected: '+coach.ABSTAIN]:
        row.update(admission='abstained',admission_reason=None)
    return row

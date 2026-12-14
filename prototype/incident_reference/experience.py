"""Reuse sealed experience with the new proposal reference names."""
from prototype import experiment as shared
from prototype.incident import experience as inherited
from . import coach

POLICY = coach.POLICY
historical = inherited.historical


def measurements(directory,cycle,folder):
    evaluation,aggregate,partial = inherited.measurements(directory,cycle,folder)
    if aggregate:
        rows = inherited.rows_at(folder,'comparison')
        for arm,totals in aggregate['arms'].items():
            totals['valid_references'] = [
                sum(row['metrics']['reference_validity'][i] for row in rows if row['arm']==arm) for i in (0,1)]
    if partial:
        for arm in ('parent','candidate'):
            refs = [transfer['reference_check'] for row in inherited.rows_at(folder,'comparison') if row['arm']==arm
                    for transfer in row['transfers'] if 'reference_check' in transfer]
            partial.setdefault('valid_references_by_arm',{})[arm] = [
                sum(r[key] for r in refs) for key in ('valid','submitted')]
    return evaluation,aggregate,partial


def record(directory,frozen,attempt,cycle,policy):
    row = inherited.record(directory,frozen,attempt,cycle,policy)
    folder = directory/'cycles'/f"{cycle['cycle']:02d}"
    evaluation,aggregate,partial = measurements(directory,cycle,folder)
    row.update(evaluation=evaluation,aggregate_performance=aggregate,partial_measurements=partial)
    if attempt:
        saved = shared.read_json(directory/attempt['file'])
        value = saved.get('value')
        if isinstance(value,dict):
            refs = value.get('development_example_refs')
            row['supporting_development_evidence'] = [
                example for example in saved['payload']['examples'] if example['role']==row['role']
                and isinstance(refs,list) and example['id'] in refs]
            row['development_example_refs'] = refs
            row['prior_attempt_ref'] = value.get('prior_attempt_ref')
            row['reviewed_prior_attempt_refs'] = value.get('reviewed_prior_attempt_refs')
            if isinstance(row['append'],str):
                row['append'] = row['append'].strip()
    return row

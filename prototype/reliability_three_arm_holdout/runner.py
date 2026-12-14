"""Reuse the holdout runtime and apply the existing paired scorer to each contrast."""
from types import SimpleNamespace

from prototype.incident.engine import isolated
from prototype.reliability_holdout import report as paired,run as prior,trace as projection
from . import design

CONTRASTS = (('defective','recovered'),('original','recovered'),('defective','original'))


def build(directory,frozen,state,rows,cases,fingerprint):
    comparisons = {}
    for control,tested in CONTRASTS:
        names = {control:'parent',tested:'candidate'}
        visits = [{**slot,'arm':names[slot['arm']]} for slot in frozen['schedule'] if slot['arm'] in names]
        trials = [{**row,'arm':names[row['arm']]} for row in rows if row['arm'] in names]
        bound = {**frozen,'schedule':visits,'origin':{'parent':frozen['origin'][control],
                                                     'candidate':frozen['origin'][tested]}}
        evaluation = paired.build(directory,bound,state,trials,cases,fingerprint)
        comparisons[f'{tested}_vs_{control}'] = {'control':control,'tested':tested,**evaluation}
    return {'status':state['status'],'stop_reason':state.get('stop_reason'),'fingerprint':fingerprint,
            'complete':all(result['complete'] for result in comparisons.values()),
            'versions':{arm:frozen['origin'][arm] for arm in design.ARMS},'comparisons':comparisons,
            'counts':state['counts'],'spend':state['openrouter_spend'],
            'usage':paired.attempt_totals(directory,state['attempts'])}


trace = isolated(projection,'prototype.reliability_holdout._three_arm_trace')
trace.design = design
base_delivery = trace.delivery.deliver


def deliver(directory,destination,max_calls,max_conversations,seals):
    for name in ('receipts','transport-receipts'):
        (directory/'telemetry'/name).mkdir(parents=True,exist_ok=True)
    return base_delivery(directory,destination,max_calls,max_conversations,seals)


trace.delivery.deliver = deliver
runner = isolated(prior,'prototype.reliability_holdout._three_arm_runner')
runner.design,runner.report,runner.trace = design,SimpleNamespace(build=build),trace
execute = runner.execute

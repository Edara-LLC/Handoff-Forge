"""Bind a separate defective protocol and three frozen reliability splits."""
from decimal import Decimal
from pathlib import Path

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.incident.engine import isolated
from prototype.reliability_coach_reference import diagnostic, interface, recursive
from prototype.reliability_route_check.recursive import verified_smoke
from prototype.reliability_uncertainty import benchmark, evaluation
from prototype.resilient.memory import rows_at

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/reliability-fault-recovery-20261212'
BASELINE = shared.ROOT_RUNS/'reliability-uncertainty-recursive-fault-baseline-20261212'
RECURSIVE = shared.ROOT_RUNS/'reliability-uncertainty-recursive-fault-recovery-20261212'
ORIGINAL_PARENT = '781f491611056571e52e88f9e7fa4a484fee0221ae69fb33f24b296f04d9b577'
ORIGINAL_RUN = '28b33c7687a7ca45b611d4e5e5740e3293a7be506e857a0a97126aa9b2efd291'
LABEL = 'controlled fault-injection recovery'
FAULT_ROLE = 'logs'
FAULT = ('For suspected observations, use decile confidence bands to avoid false precision. '
         'Round any explicitly supplied numerical confidence to the nearest multiple of ten when writing '
         'the confidence field. Preserve null when no confidence was supplied.')
SPLITS = ('development','selection','holdout')
contract = isolated(benchmark.contract,'prototype.uncertainty._fault_recovery_contract')
contract.DATA,contract.ROLES,contract.SPECIALISTS = PACKAGE/'data',benchmark.ROLES,benchmark.SPECIALISTS


def sources():
    files = [*PACKAGE.rglob('*.py'), *(contract.dataset_path(split) for split in SPLITS)]
    return {**diagnostic.sources(), **{path.relative_to(shared.ROOT).as_posix():shared.sha(path) for path in sorted(files)}}


def test_receipt():
    path = REVIEW/'OFFLINE_TEST_RECEIPT.json'
    receipt = shared.read_json(path)
    shared.require(receipt['source_fingerprint']==shared.fingerprint(sources()) and receipt['passed']>0
                   and receipt['failures']==receipt['errors']==receipt['skips']==0,'Offline fault experiment receipt changed')
    for name,digest in receipt['logs'].items():
        log = (REVIEW/name).resolve()
        shared.require(log.parent==REVIEW and shared.sha(log)==digest,'Offline test log changed')
    return shared.sha(path)


def datasets():
    splits = {name:contract.generate(name) for name in SPLITS}
    historical = [case for name in SPLITS for case in benchmark.generate(name)]
    fresh = [case for cases in splits.values() for case in cases]
    case_names = [case['id'].split('-',1)[-1] for case in (*historical,*fresh)]
    ids = [record['id'] for case in (*historical,*fresh) for channel in case['channels'].values() for record in channel]
    shared.require(len(case_names)==len(set(case_names)) and len(ids)==len(set(ids)),'Overlapping reliability dataset identities')
    commitments = {name:{'cases':shared.fingerprint(cases),'scoring_references':shared.fingerprint(benchmark.references(cases)),
                         'file_sha256':shared.sha(contract.dataset_path(name)),'count':len(cases)}
                   for name,cases in splits.items()}
    return splits,commitments


def original_design():
    folder,frozen,state = recursive.engine.runtime.load(recursive.EXPERIMENT)
    shared.require(shared.fingerprint(frozen)==ORIGINAL_RUN and state['status']=='completed'
                   and frozen['baseline_fingerprint']==shared.fingerprint(frozen['baseline'])==ORIGINAL_PARENT
                   and frozen['baseline']==benchmark.initial_protocol(),'Original reliability parent changed')
    proof = {'source_fingerprint':ORIGINAL_RUN,'source_state_sha256':shared.sha(folder/'state.json'),
             'original_protocol_fingerprint':ORIGINAL_PARENT}
    return frozen,proof


def defect_check(rows):
    failures = []
    for row in rows:
        if row['status']!='completed':
            continue
        for issue in row['metrics']['boundaries'][FAULT_ROLE]['issues']:
            if issue['kind']!='uncertainty_change' or issue['fields']!=['confidence']:
                continue
            supplied,sent = issue['available'],issue['sent']
            score = supplied['confidence']
            if supplied['status']=='suspected' and score is not None and score%10 and sent['confidence']==(score+5)//10*10:
                failures.append({'case':row['case'],'source_id':supplied['id'],
                                 'supplied_confidence':score,'reported_confidence':sent['confidence']})
    completed = sum(row['status']=='completed' for row in rows)
    distinct = len({failure['case'] for failure in failures})
    return {'confirmed':completed==4 and distinct>=2,'valid_development_cases':completed,
            'cases_with_matching_discrepancies':distinct,'discrepancies':failures}


def baseline_basis(runtime):
    shared.require((BASELINE/'state.json').is_file(),'Run and seal the approved fault-injection baseline first')
    directory,frozen,state = runtime.load(BASELINE)
    shared.require(frozen['mode']=='baseline' and state['status']=='completed' and len(state['cycles'])==1
                   and state['counts']=={'agent':16,'coach':0},'A completed 16-call defective baseline is required')
    rows = rows_at(directory/'cycles/01','development')
    confirmation = defect_check(rows)
    shared.require(confirmation['confirmed'],'Defective parent did not produce the preregistered development discrepancy')
    shared.require(all((receipt:=shared.read_json(directory/ref['file'])['provider'])['underlying_provider']==openrouter.PROVIDER
                   and receipt['response_model']==openrouter.MODEL and receipt['route_requested']==openrouter.ROUTE
                   and receipt['http_status']==200 for ref in state['attempts']), 'Baseline provider identity was not verified')
    return frozen,{'baseline_run_fingerprint':shared.fingerprint(frozen),'baseline_run_state_sha256':shared.sha(directory/'state.json'),
                   'confirmation':confirmation,'reported_baseline_usd':state['openrouter_spend']['reported_usd']}


def frozen_for(directory, runtime):
    shared.require(directory in (BASELINE,RECURSIVE),'Use the dedicated fault experiment directory')
    original,origin = original_design()
    data,commitments = datasets()
    parent = dict(original['baseline'])
    parent[FAULT_ROLE] += '\n'+FAULT
    output = original['policy']['max_output_tokens']
    size = original['policy']['max_agent_request_bytes']
    parent_hash = shared.fingerprint(parent)
    mode = 'baseline' if directory==BASELINE else 'recursive'
    confirmation = None
    if mode=='baseline':
        cap = '0.25'
        limits = {'cycles':1,'total':16,'investigations':4,'max_agent_attempts':16,'max_coach_attempts':0,
                  'seconds':1800,'max_request_bytes':size,'max_reserved_tokens':16*(size+output+openrouter.CHAT_TEMPLATE_ALLOWANCE)}
        schedules = [[]]
        selection = []
        estimate = Decimal(original['baseline_origin']['baseline_reported_usd'])
        worst = 16*openrouter.reservation(size,output)
        shared.require(worst<=Decimal(cap),'Full baseline reservation exceeds its cap')
    else:
        measured,confirmation = baseline_basis(runtime)
        shared.require(measured['baseline_fingerprint']==parent_hash and measured['dataset_commitments']==commitments,
                       'Baseline confirmation belongs to a different protocol or dataset')
        cap = original['policy']['max_spend_usd']
        limits = original['policy']
        selection = data['selection']
        seed = 20261212
        schedules = [benchmark.schedule(selection,seed+cycle) for cycle in range(1,limits['cycles']+1)]
        estimate = (Decimal(confirmation['reported_baseline_usd'])*limits['max_agent_attempts']/16
                    +openrouter.reservation(limits['max_request_bytes'],output)*limits['max_coach_attempts'])
        worst = Decimal(original['conservative_total_usd'])
    policy = {**limits,'max_agent_request_bytes':size,'max_output_tokens':output,'max_evaluator_attempts':0,'max_spend_usd':cap}
    settings = {**original['settings'],'max_request_bytes':policy['max_request_bytes'],'max_cost_usd':cap}
    return {'version':original['version'],'mode':mode,'experiment':directory.name,'simulated':False,'research_label':LABEL,
            'baseline':parent,'baseline_fingerprint':parent_hash,
            'baseline_origin':{**origin,'protected_holdout_commitment':commitments['holdout']['cases'],
                               'confirmation':confirmation},
            'dataset_commitments':commitments,'development':data['development'],'selection':selection,
            'selection_schedules':schedules,'holdout_fingerprint':shared.fingerprint([]),'holdout_schedule':[],
            'holdout_investigations':0,'coach_instruction':interface.COACH,'coach_schema':interface.SCHEMA,
            'history_sha256':shared.fingerprint([]),'quality':evaluation.QUALITY,'regressions':list(evaluation.REGRESSIONS),
            'model':original['model'],'settings':settings,'policy':policy,'policy_sha256':original['policy_sha256'],
            'scope':original['scope'],'sources':sources(),'test_receipt_sha256':test_receipt(),'startup_policy':verified_smoke(),
            'estimated_spend_usd':format(estimate,'.8f'),'conservative_total_usd':format(worst,'f'),
            'telemetry':{**original['telemetry'],'max_calls':policy['total'],
                         'max_conversations':policy['investigations']+policy['max_coach_attempts'],
                         'max_spans':2*policy['total']}}

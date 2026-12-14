"""Bind the original held-out cases, exact model-generated child, and matched schedule."""
from decimal import Decimal
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.reliability_coach_reference import recursive
from prototype.reliability_route_check.recursive import verified_smoke
from prototype.reliability_uncertainty import benchmark, engine as baseline, evaluation
from prototype.telemetry.outbox import SCOPE

PACKAGE = Path(__file__).resolve().parent
NAME = 'reliability-reference-holdout-20261212'
EXPERIMENT = shared.ROOT_RUNS/NAME
REVIEW = shared.ROOT/'review'/NAME
SOURCE = '28b33c7687a7ca45b611d4e5e5740e3293a7be506e857a0a97126aa9b2efd291'
PARENT = '781f491611056571e52e88f9e7fa4a484fee0221ae69fb33f24b296f04d9b577'
CHILD = '045f53b6c75e843faf0649b67116c39d6741ac9787bfc4ac6362de678f52753f'
HOLDOUT = 'f87c709c90a8004a2e47edfa4dfc106fc7ee8c3f4a9075943c4666a2b2728586'
SEED = 20261212
CAP = '0.25'
DESTINATION = {**SCOPE,'includes_holdout':True}


def sources():
    return {**recursive.diagnostic.sources(), **{file.relative_to(shared.ROOT).as_posix():shared.sha(file)
                                                 for file in sorted(PACKAGE.rglob('*.py'))}}


def test_receipt():
    receipt = REVIEW/'OFFLINE_TEST_RECEIPT.json'
    report = shared.read_json(receipt)
    shared.require(report['source_fingerprint']==shared.fingerprint(sources()) and report['passed']>0
                   and report['errors']==report['failures']==report['skips']==0,'Offline holdout test receipt changed')
    for name,digest in report['logs'].items():
        path = (REVIEW/name).resolve()
        shared.require(path.parent==REVIEW and shared.sha(path)==digest,'Offline holdout test log changed')
    return shared.sha(receipt)


def held_cases():
    folder,base,state = baseline.controller.runtime.load(baseline.EXPERIMENT)
    path = folder/'holdout-private.json'
    cases = benchmark.generate('holdout')
    commitment = baseline.controller.binding(cases)
    shared.require(state['status']=='completed' and cases==shared.read_json(path)
                   and commitment==base['dataset_commitments']['holdout'] and commitment['cases']==HOLDOUT
                   and not (folder/'holdout.lock').exists() and not (folder/'final-holdout').exists(),
                   'The original reliability holdout or its untouched state changed')
    return cases,{**commitment,'snapshot_sha256':shared.sha(path),'count':len(cases)}


def selected_protocols():
    folder,frozen,state = recursive.engine.runtime.load(recursive.EXPERIMENT)
    shared.require(shared.fingerprint(frozen)==SOURCE and state['status']=='completed'
                   and state['lineage']==[PARENT,CHILD] and state['selected']==CHILD
                   and frozen['scope']['holdout_attempts']==0 and not (folder/'holdout.lock').exists()
                   and not (folder/'final-holdout').exists(),'Sealed recursive history or selected lineage changed')
    parent = shared.protocol_at(folder,frozen,state,PARENT)
    child = shared.protocol_at(folder,frozen,state,CHILD)
    entry, = [c for c in state['cycles'] if c['decision']=='selected' and c['selected']==CHILD]
    cycle_folder = folder/'cycles'/f"{entry['cycle']:02d}"
    cycle = shared.read_json(cycle_folder/'cycle.json')
    gate = shared.read_json(cycle_folder/'comparison.json')
    ref = state['attempts'][cycle['coach_attempt']-1]
    attempt = shared.read_json(folder/ref['file'])
    raw = attempt['provider']['raw_content']
    decision,example = recursive.interface.resolve(attempt['value'],attempt['payload'],raw)
    role = example['role']
    shared.require(gate['passed'] and cycle['parent']==PARENT and cycle['candidate']==CHILD
                   and shared.fingerprint(parent)==PARENT and shared.fingerprint(child)==CHILD
                   and attempt['kind']=='coach' and not attempt['simulated']
                   and child=={**parent,role:parent[role]+'\n'+decision['append']},
                   'The selected child differs from the coach-generated amendment')
    development_report = shared.read_json(folder/'execution-report.json')
    cost = Decimal(development_report['spend']['reported_usd'])
    attempts = sum(development_report['counts'].values())
    provenance = {'source_fingerprint':SOURCE,'source_state_sha256':shared.sha(folder/'state.json'),
                  'parent':PARENT,'candidate':CHILD,'selected_cycle':entry['cycle'],'changed_role':role,
                  'candidate_artifact_sha256':shared.sha(cycle_folder/'candidate.json'),
                  'source_attempt_id':ref['attempt_id'],'source_attempt_sha256':ref['sha256']}
    return {'parent':parent,'candidate':child},frozen,provenance,cost/attempts


def configuration():
    cases,commitment = held_cases()
    protocols,main,origin,observed_cost = selected_protocols()
    schedule = benchmark.schedule(cases,SEED)
    shared.require(len(schedule)==16 and len({(row['case'],row['repetition'],row['arm']) for row in schedule})==16
                   and len(cases)==4,'Holdout needs sixteen visits to four original cases')
    shared.require(main['quality']==evaluation.QUALITY and main['regressions']==list(evaluation.REGRESSIONS)
                   and main['baseline_origin']['protected_holdout_commitment']==HOLDOUT,
                   'Empirical evaluator or protected case binding changed')
    size = main['policy']['max_agent_request_bytes']
    settings = {**main['settings'],'max_request_bytes':size,'max_cost_usd':CAP}
    output = settings['max_tokens']
    maximum = 16*len(benchmark.ROLES)
    return {'version':'reliability-reference-holdout-1','experiment':EXPERIMENT.name,'origin':origin,
            'model':main['model'],'settings':settings,'startup_policy':verified_smoke(),'simulated':False,
            'protocols':protocols,'case_commitments':commitment,'schedule':schedule,'seed':SEED,
            'policy':{'max_agent_attempts':maximum,'max_coach_attempts':0,'max_evaluator_attempts':0,
                      'max_request_bytes':size,'max_agent_request_bytes':size,'max_output_tokens':output,
                      'max_reserved_tokens':maximum*(size+output+openrouter.CHAT_TEMPLATE_ALLOWANCE),
                      'max_spend_usd':CAP,'seconds':1800},
            'scope':{'retries':0,'fallbacks':0,'protocol_changes':False,'promotion':False},
            'quality':main['quality'],'regressions':main['regressions'],'sources':sources(),
            'test_receipt_sha256':test_receipt(),
            'estimated_spend_usd':format(observed_cost*maximum,'.8f'),
            'max_request_reservation_usd':format(openrouter.reservation(size,output),'f'),
            'telemetry':{'destination':DESTINATION,'max_calls':maximum,'max_conversations':len(schedule),
                         'max_spans':2*maximum,'schedule':'after_local_seal','payload':'actual runtime traces',
                         'private_evaluator_references':False,'per_case_scores':False}}


def load():
    directory = shared.folder(EXPERIMENT)
    frozen = shared.read_json(directory/'configuration.json')
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(frozen==configuration() and shared.fingerprint(frozen)==manifest['fingerprint'],
                   'Frozen holdout experiment changed')
    return directory,frozen,manifest


def preflight():
    directory,frozen,manifest = load()
    shared.require(not any((directory/name).exists() for name in ('run.lock','authorization.json','attempts','trials',
                   'state.json','results.json','STOP')), 'Frozen holdout experiment already used or stopped')
    return {key:frozen[key] for key in ('experiment','origin','model','settings','startup_policy','case_commitments',
             'schedule','policy','scope','quality','regressions','test_receipt_sha256','estimated_spend_usd',
             'max_request_reservation_usd','telemetry')} | {'status':'prepared','fingerprint':manifest['fingerprint']}


def prepare():
    frozen = configuration()
    EXPERIMENT.mkdir(exist_ok=False)
    shared.write(EXPERIMENT/'configuration.json',frozen)
    shared.write(EXPERIMENT/'manifest.json',{'fingerprint':shared.fingerprint(frozen),'created_at':utc_now()})
    return preflight()

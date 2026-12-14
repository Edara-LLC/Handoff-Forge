"""Bind the three sealed protocols and a counterbalanced schedule after selection."""
from decimal import Decimal
from pathlib import Path
from random import Random

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.reliability_coach_exploration import diagnostic,recursive
from prototype.reliability_fault_recovery import design as fault
from prototype.reliability_holdout import design as prior
from prototype.reliability_uncertainty import benchmark,evaluation

PACKAGE = Path(__file__).resolve().parent
NAME = 'reliability-three-arm-fault-holdout-20261213'
EXPERIMENT = shared.ROOT_RUNS/NAME
REVIEW = shared.ROOT/'review'/NAME
SOURCE = '580e1bac194936b8f3dc4655b348c2352ca4592b00cd6db84389a8db54c417c9'
ARMS = ('defective','recovered','original')
CAP = '0.25'
SEED = 20261213


def sources():
    return {**prior.sources(),**diagnostic.sources(),
            **{path.relative_to(shared.ROOT).as_posix():shared.sha(path) for path in sorted(PACKAGE.rglob('*.py'))}}


def test_receipt():
    receipt = REVIEW/'OFFLINE_TEST_RECEIPT.json'
    document = shared.read_json(receipt)
    shared.require(document['source_fingerprint']==shared.fingerprint(sources()) and document['passed']>0
                   and document['errors']==document['failures']==document['skips']==0,'Offline holdout test receipt changed')
    for name,digest in document['logs'].items():
        log = (REVIEW/name).resolve()
        shared.require(log.parent==REVIEW and shared.sha(log)==digest,'Holdout test log changed')
    return shared.sha(receipt)


def eligible_run():
    folder,frozen,state = recursive.engine.runtime.load(recursive.EXPERIMENT)
    shared.require(shared.fingerprint(frozen)==SOURCE and state['status']=='completed' and len(state['cycles'])==10
                   and state['selected']!=frozen['baseline_fingerprint'] and state['selected']==state['lineage'][-1]
                   and state['lineage'][0]==frozen['baseline_fingerprint']
                   and frozen['scope']['holdout_attempts']==0 and not (folder/'holdout.lock').exists(),
                   'A completed recovery with a selected descendant is required')
    return folder,frozen,state


def protocols(folder, frozen, state):
    original,_ = fault.original_design()
    versions = {'defective':frozen['baseline'],
                'recovered':shared.protocol_at(folder,frozen,state,state['selected']),
                'original':original['baseline']}
    fingerprints = {arm:shared.fingerprint(protocol) for arm,protocol in versions.items()}
    shared.require(fingerprints=={'defective':frozen['baseline_fingerprint'],'recovered':state['selected'],
                                  'original':fault.ORIGINAL_PARENT},'Holdout version fingerprints changed')
    predecessor = state['lineage'][0]
    selections = []
    for entry in state['cycles']:
        if entry['decision']!='selected':
            continue
        cycle_path = folder/'cycles'/f"{entry['cycle']:02d}"
        gate = shared.read_json(cycle_path/'comparison.json')
        cycle = shared.read_json(cycle_path/'cycle.json')
        saved = shared.read_json(cycle_path/'candidate.json')
        diff = shared.read_json(cycle_path/'protocol-diff.json')
        parent = shared.protocol_at(folder,frozen,state,predecessor)
        child = saved['instructions']
        shared.require(gate['passed'] and cycle['parent']==predecessor
                       and cycle['candidate']==entry['selected']==shared.fingerprint(child)
                       and child=={**parent,diff['role']:diff['after']} and diff['before']==parent[diff['role']]
                       and diff['parent_fingerprint']==predecessor and diff['candidate_fingerprint']==entry['selected'],
                       'Selected candidate provenance changed')
        predecessor = entry['selected']
        selections.append({'cycle':entry['cycle'],'candidate':predecessor,'diff_sha256':shared.sha(cycle_path/'protocol-diff.json')})
    shared.require([row['candidate'] for row in selections]==state['lineage'][1:],'Selection lineage changed')
    return versions,{**fingerprints,'source_fingerprint':SOURCE,'source_state_sha256':shared.sha(folder/'state.json'),
                     'selected_lineage':state['lineage'],'selections':selections}


def held_cases():
    _,frozen,_ = eligible_run()
    cases = fault.contract.generate('holdout')
    commitment = {'cases':shared.fingerprint(cases),'scoring_references':shared.fingerprint(benchmark.references(cases)),
                  'file_sha256':shared.sha(fault.contract.dataset_path('holdout')),'count':len(cases)}
    shared.require(commitment==frozen['dataset_commitments']['holdout'] and len(cases)==4,
                   'The untouched four-case commitment changed')
    return cases,commitment


def schedule(cases):
    rng = Random(SEED)
    starting_order = list(ARMS)
    rng.shuffle(starting_order)
    blocks = []
    for index,case in enumerate(sorted(cases,key=lambda row:row['id'])):
        split = index%len(ARMS)
        order = starting_order[split:]+starting_order[:split]
        for repetition,arms in enumerate((order,order[::-1]),1):
            blocks.append([{'case':case['id'],'repetition':repetition,'arm':arm} for arm in arms])
    rng.shuffle(blocks)
    return [slot for block in blocks for slot in block]


def configuration():
    folder,main,state = eligible_run()
    versions,origin = protocols(folder,main,state)
    cases,commitment = held_cases()
    visits = schedule(cases)
    shared.require(main['quality']==evaluation.QUALITY and main['regressions']==list(evaluation.REGRESSIONS),
                   'The original empirical gates changed')
    attempts = len(visits)*len(benchmark.ROLES)
    size = main['policy']['max_agent_request_bytes']
    settings = {**main['settings'],'max_request_bytes':size,'max_cost_usd':CAP}
    output = settings['max_tokens']
    estimate = Decimal(main['baseline_origin']['confirmation']['reported_baseline_usd'])*attempts/16
    return {'version':'reliability-three-arm-holdout-1','experiment':EXPERIMENT.name,'origin':origin,
            'model':main['model'],'settings':settings,'startup_policy':main['startup_policy'],'simulated':False,
            'protocols':versions,'case_commitments':commitment,'schedule':visits,'seed':SEED,
            'policy':{'max_agent_attempts':attempts,'max_coach_attempts':0,'max_evaluator_attempts':0,
                      'max_request_bytes':size,'max_agent_request_bytes':size,'max_output_tokens':output,
                      'max_reserved_tokens':attempts*(size+output+openrouter.CHAT_TEMPLATE_ALLOWANCE),
                      'max_spend_usd':CAP,'seconds':1800},
            'scope':{'retries':0,'fallbacks':0,'protocol_changes':False,'promotion':False},
            'quality':main['quality'],'regressions':main['regressions'],'sources':sources(),
            'test_receipt_sha256':test_receipt(),'estimated_spend_usd':format(estimate,'.8f'),
            'max_request_reservation_usd':format(openrouter.reservation(size,output),'f'),
            'telemetry':{'destination':prior.DESTINATION,'max_calls':attempts,'max_conversations':len(visits),
                         'max_spans':2*attempts,'schedule':'after_local_seal','payload':'actual runtime traces',
                         'private_evaluator_references':False,'per_case_scores':False}}


def load():
    directory = shared.folder(EXPERIMENT)
    frozen = shared.read_json(directory/'configuration.json')
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(frozen==configuration() and shared.fingerprint(frozen)==manifest['fingerprint'],
                   'Frozen three-arm evaluation changed')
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

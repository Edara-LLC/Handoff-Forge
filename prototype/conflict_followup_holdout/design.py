"""Bind the original two protocols, fresh references and the once-only comparison."""
from decimal import Decimal
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import benchmark,experiment as shared
from prototype.reliability_route_check.recursive import verified_smoke
from prototype.telemetry.outbox import SCOPE
from . import cases

PACKAGE = Path(__file__).resolve().parent
NAME = 'conflict-followup-holdout-20261213'
EXPERIMENT = shared.ROOT_RUNS/NAME
REVIEW = shared.ROOT/'review'/NAME
HISTORICAL = shared.ROOT_RUNS/'communication-resilient-ten-cycle-20261209'
ORIGINAL_REVIEW = shared.ROOT/'review'/'holdout-live-20261209'
SOURCE = '8f234fc81d132c90d86048fee7cbdd9e5503d0c5f2d67d25106c110ebe71c410'
PARENT = 'e210062944b0dc8fa2bff735fff8ab54504ab5460ec5ba58424c469616adffba'
CHILD = '359e9b0402f254f92121e5e3eb465da7ad4107e23f8f9d3e344eea29d3474d52'
DESTINATION = {**SCOPE,'includes_holdout':True}
CAP = '0.50'
SCHEDULE_SEED = 20261213
PRESERVATION = REVIEW/'HISTORICAL_PRESERVATION.json'


def historical_files():
    root = shared.ROOT
    roots = [*shared.ROOT_RUNS.glob('reliability-*'),*(root/'review').glob('reliability-*'),
             *(root/'prototype').glob('reliability_*'),HISTORICAL,ORIGINAL_REVIEW]
    files = [file for folder in roots if folder.is_dir() for file in folder.rglob('*')
             if file.is_file() and '__pycache__' not in file.parts and file.suffix not in ('.pyc','.tmp')]
    files += [file for folder in (root/'dist',root/'review'/'evidence-packages') for file in folder.rglob('*')
              if file.is_file() and any(word in file.name.casefold() for word in ('reliability','evidence_fidelity','fault_recovery'))]
    return {file.relative_to(root).as_posix():shared.sha(file) for file in sorted(set(files))}


def freeze_history():
    REVIEW.mkdir(parents=True,exist_ok=True)
    shared.require(not PRESERVATION.exists(),'Historical inventory has already been sealed')
    files = historical_files()
    shared.require(any(name.startswith('runs/prototype/reliability-three-arm-fault-holdout-') for name in files),
                   'Evidence Fidelity holdout history is missing')
    shared.write(PRESERVATION,{'at':utc_now(),'scope':'read-only content commitment','count':len(files),
                              'files_sha256':shared.fingerprint(files),'files':files})


def preservation():
    saved = shared.read_json(PRESERVATION)
    current = historical_files()
    shared.require(saved['count']==len(current) and saved['files']==current
                   and saved['files_sha256']==shared.fingerprint(current),'Preserved historical files changed')
    return {'count':len(current),'files_sha256':saved['files_sha256'],'receipt_sha256':shared.sha(PRESERVATION)}


def sources():
    root = shared.ROOT
    paths = [*PACKAGE.rglob('*.py'),root/'prototype/reliability_holdout/run.py',
             root/'prototype/reliability_holdout/trace.py',root/'prototype/reliability_route_check/catalog.py',
             root/'prototype/reliability_route_check/recursive.py',root/'prototype/resilient/execution.py',
             root/'prototype/openrouter_incident/spend.py',root/'prototype/incident/engine.py',
             root/'prototype/incident_reference/persistence.py',root/'prototype/coordinator_prompt/run.py',
             root/'src/handoffforge/providers/openrouter.py',root/'prototype/forge.py',
             *(root/'prototype/telemetry').glob('*.py'),root/'prototype/reliability_recursive/engine.py',
             root/'autonomy/controller.py']
    return {**shared.sources(),**{path.relative_to(root).as_posix():shared.sha(path) for path in sorted(paths)}}


def test_receipt():
    path = REVIEW/'OFFLINE_TEST_RECEIPT.json'
    receipt = shared.read_json(path)
    shared.require(receipt['source_fingerprint']==shared.fingerprint(sources()) and receipt['passed']>0
                   and receipt['failures']==receipt['errors']==receipt['skips']==0,'Offline test receipt changed')
    for name,digest in receipt['logs'].items():
        log = (REVIEW/name).resolve()
        shared.require(log.parent==REVIEW and shared.sha(log)==digest,'Offline test log changed')
    return shared.sha(path)


def selected_versions():
    manifest = shared.read_json(HISTORICAL/'manifest.json')
    original = shared.read_json(HISTORICAL/'frozen-private.json')
    state = shared.state_at(HISTORICAL)
    shared.require(manifest['fingerprint']==shared.fingerprint(original)==SOURCE
                   and state['status']=='completed' and state['lineage']==[PARENT,CHILD] and state['selected']==CHILD,
                   'December 9 experiment or lineage changed')
    shared.require(original['sources']['prototype/benchmark.py']==shared.sha(shared.ROOT/'prototype/benchmark.py')
                   and original['quality']==benchmark.QUALITY and original['regressions']==list(benchmark.REGRESSIONS),
                   'Original evaluator or frozen gates differ')
    selected, = [item for item in state['cycles'] if item['decision']=='selected']
    folder = HISTORICAL/'cycles'/f"{selected['cycle']:02d}"
    cycle = shared.read_json(folder/'cycle.json')
    comparison = shared.read_json(folder/'comparison.json')
    candidate_artifact = shared.read_json(folder/'candidate.json')
    protocols = {'parent':original['baseline'],'candidate':candidate_artifact['instructions']}
    shared.require(selected['cycle']==2 and selected['sha256']==shared.sha(folder/'cycle.json')
                   and selected['selected']==cycle['candidate']==candidate_artifact['fingerprint']==CHILD
                   and cycle['parent']==candidate_artifact['parent']==PARENT and comparison['passed']
                   and set(protocols['parent'])==set(protocols['candidate'])==set(benchmark.ROLES)
                   and shared.fingerprint(protocols['parent'])==PARENT and shared.fingerprint(protocols['candidate'])==CHILD
                   and all(shared.sha(folder/name)==cycle['artifact_hashes'][name]
                           for name in ('comparison.json','candidate.json')),'Archived selection evidence changed')
    snapshot = shared.read_json(ORIGINAL_REVIEW/'PROTOCOLS.json')
    shared.require(snapshot['exact_instructions']==protocols and snapshot['fingerprints']=={'parent':PARENT,'candidate':CHILD},
                   'Independent original protocol snapshot disagrees')
    old_holdout = HISTORICAL/'final-holdout'
    old_state = shared.state_at(old_holdout)
    old_result = shared.read_json(old_holdout/'result.json')
    shared.require((HISTORICAL/'holdout.lock').is_file() and old_state['status']=='completed'
                   and len(old_state['attempts'])==64 and not old_result['passed'] and len(old_result['reasons'])==4,
                   'The earlier failed holdout evidence changed')
    return protocols,original,{'parent':PARENT,'candidate':CHILD,'source_fingerprint':SOURCE,'selected_cycle':2,
                               'cycle_comparison_sha256':shared.sha(folder/'comparison.json'),
                               'candidate_artifact_sha256':shared.sha(folder/'candidate.json'),
                               'original_holdout_failed':True,'original_holdout_result_sha256':shared.sha(old_holdout/'result.json'),
                               'original_holdout_state_sha256':shared.sha(old_holdout/'state.json')},old_state


def binding(dataset):
    return {'cases':shared.fingerprint(dataset),'scoring_references':shared.fingerprint({row['id']:row['expected'] for row in dataset}),
            'delivered_cases':shared.fingerprint([{key:value for key,value in row.items() if key!='expected'} for row in dataset]),
            'count':len(dataset)}


def held_cases():
    path = EXPERIMENT/'followup-private.json'
    dataset = shared.read_json(path)
    shared.require(dataset==cases.generate(),'Fresh case snapshot or preregistered references changed')
    return dataset,{**binding(dataset),'file_sha256':shared.sha(path)}


def configuration():
    frozen_history = preservation()
    protocols,old,origin,old_state = selected_versions()
    dataset,commitment = held_cases()
    schedule = benchmark.schedule(dataset,SCHEDULE_SEED)
    shared.require(len(schedule)==32 and len({(row['case'],row['arm'],row['repetition']) for row in schedule})==32,
                   'The holdout must cover all 32 distinct visits')
    settings = {**old['settings'],'base_url':openrouter.BASE_URL,
                'max_request_bytes':old['policy']['max_request_bytes'],'max_cost_usd':CAP,'routing':openrouter.routing(),
                'api_gateway':openrouter.GATEWAY,'underlying_provider':openrouter.PROVIDER}
    shared.require(old['model'].casefold()==openrouter.MODEL and settings['max_tokens']==old['policy']['max_output_tokens'],
                   'Historical model or output settings differ')
    maximum = len(schedule)*len(benchmark.ROLES)
    size,output = settings['max_request_bytes'],settings['max_tokens']
    forecast = Decimal(old_state['reported_tokens'])*maximum/len(old_state['attempts'])*openrouter.RATE
    return {'version':'conflict-followup-holdout-1','experiment':EXPERIMENT.name,'origin':origin,
            'study_label':'New follow-up holdout designed after the original holdout evaluation',
            'historical_preservation':frozen_history,'simulated':False,'protocols':protocols,'case_commitments':commitment,
            'model':openrouter.MODEL,'settings':settings,'startup_policy':verified_smoke(),'schedule':schedule,
            'seed':SCHEDULE_SEED,'case_seed':cases.CASE_SEED,
            'policy':{'max_agent_attempts':maximum,'max_coach_attempts':0,'max_evaluator_attempts':0,
                      'max_request_bytes':size,'max_agent_request_bytes':size,'max_output_tokens':output,
                      'max_reserved_tokens':maximum*(size+output+openrouter.CHAT_TEMPLATE_ALLOWANCE),
                      'max_spend_usd':CAP,'seconds':3600},
            'scope':{'retries':0,'fallbacks':0,'protocol_changes':False,'promotion':False},
            'quality':old['quality'],'regressions':old['regressions'],'sources':sources(),'test_receipt_sha256':test_receipt(),
            'estimated_spend_usd':format(forecast,'.8f'),'max_request_reservation_usd':format(openrouter.reservation(size,output),'f'),
            'telemetry':{'destination':DESTINATION,'max_calls':maximum,'max_conversations':len(schedule),'max_spans':2*maximum,
                         'schedule':'after_local_seal','payload':'actual runtime traces','private_evaluator_references':False,
                         'per_case_scores':False}}


def load():
    directory = shared.folder(EXPERIMENT)
    frozen = shared.read_json(directory/'configuration.json')
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(frozen==configuration() and shared.fingerprint(frozen)==manifest['fingerprint'],'Follow-up freeze changed')
    return directory,frozen,manifest


def preflight():
    directory,frozen,manifest = load()
    shared.require(not any((directory/name).exists() for name in ('run.lock','authorization.json','attempts','trials',
                   'state.json','results.json','STOP')),'Follow-up holdout has already run or stopped')
    return {key:value for key,value in frozen.items() if key not in ('protocols','sources','schedule')} | {
            'status':'prepared','fingerprint':manifest['fingerprint'],'visits':len(frozen['schedule']),'pairs':len(frozen['schedule'])//2}


def prepare():
    shared.require(not EXPERIMENT.exists(),'Use the existing follow-up freeze')
    historical = preservation()
    shared.require(historical and test_receipt(),'Historical preservation or test receipt missing')
    selected_versions()
    EXPERIMENT.mkdir(exist_ok=False)
    shared.write(EXPERIMENT/'followup-private.json',cases.generate())
    frozen = configuration()
    shared.write(EXPERIMENT/'configuration.json',frozen)
    shared.write(EXPERIMENT/'manifest.json',{'fingerprint':shared.fingerprint(frozen),'created_at':utc_now()})
    return preflight()

"""Freeze a change to the final chronology guidance and replay six exact inputs."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coordinator_prompt import design as prompt_design
from prototype.coordinator_schema import design as phase2
from prototype.telemetry.projection import check_payload

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/coordinator-chronology-phase3-20261212'
EXPERIMENT = shared.ROOT_RUNS/'incident-coordinator-chronology-ab-20261212'
ORIGIN = shared.ROOT_RUNS/'incident-autonomous-assessment-ten-cycle-ready-20261212'
ORIGIN_FINGERPRINT = 'aa7fa724bdd47aaaf69cd80137db055349347f97da1ffe70fde10c426e45a487'
PHASE2_FINGERPRINT = 'b6ea6067db386f011ee83dfed806b5b36c0ab3ed0d75e2bd196216f7bfddb222'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
VERSION = 'coordinator-chronology-prompt-replay-1'
CAP = phase2.CAP
development_cases = phase2.development_cases
ORIGINAL_ENDING = ('In relationships report supported, diagnosis-relevant chronology between selected records with earlier ID '
                   'first and relation before. Omit unknown orderings.')


def saved_archive():
    manifest = shared.read_json(ORIGIN/'manifest.json')
    state = shared.state_at(ORIGIN)
    shared.require(manifest['fingerprint']==ORIGIN_FINGERPRINT and state['status']=='completed' and not state['simulated']
                   and state['counts']=={'agent':240,'coach':10} and len(state['cycles'])==10
                   and len(state['lineage'])==1 and not (ORIGIN/'holdout.lock').exists(), 'The sealed autonomous development source changed')
    development = []
    for cycle in state['cycles']:
        path = ORIGIN/'cycles'/f"{cycle['cycle']:02d}"
        cycle_file = path/'cycle.json'
        shared.require(shared.sha(cycle_file)==cycle['sha256'],'Original cycle seal changed')
        cycle_record = shared.read_json(cycle_file)
        for case in sorted((path/'development').glob('*.json')):
            digest = shared.sha(case)
            shared.require(digest==cycle_record['artifact_hashes']['development/'+case.name], 'Development investigation seal changed')
            row = shared.read_json(case)
            transfer = row['transfers'][-1]
            ref = state['attempts'][transfer['attempt']-1]
            attempt = shared.read_json(ORIGIN/ref['file'])
            wire = attempt['provider']['wire_request']
            shared.require(row['status']=='completed' and row['arm']=='development' and row['protocol']==state['selected']
                           and transfer['role']==attempt['role']=='coordinator' and attempt['kind']=='agent'
                           and not attempt['simulated'] and attempt['status']=='returned' and attempt['cycle']==cycle['cycle']
                           and attempt['value']==transfer['raw_output'] and attempt['payload']==transfer['payload']
                           and json.loads(wire['messages'][1]['content'])==transfer['payload']
                           and wire['messages']==attempt['request']['messages'] and wire['response_format']==attempt['request']['response_format'],
                           'Saved Coordinator response or wire request differs from its sealed investigation')
            development.append({'cycle':cycle['cycle'],'case':row['case'],'path':case,'record_sha256':digest,
                                'investigation':row,'attempt':attempt,'attempt_ref':ref})
    shared.require(len(development)==60 and len({(r['cycle'],r['case']) for r in development})==60,
                   'Expected sixty distinct development investigations')
    return state,development


def sources():
    paths = [*PACKAGE.rglob('*.py'),PACKAGE/'CHRONOLOGY_INSTRUCTIONS.txt']
    return {**phase2.sources(),**{path.relative_to(shared.ROOT).as_posix():shared.sha(path) for path in sorted(paths)}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['source_fingerprint']==shared.fingerprint(sources()) and receipt['passed']>0
                   and receipt['failures']==receipt['errors']==receipt['skips']==0,'Chronology comparison offline receipt changed')
    for name,digest in receipt['logs'].items():
        file = (RECEIPT.parent/name).resolve()
        shared.require(file.parent==RECEIPT.parent and shared.sha(file)==digest,'Chronology comparison test log changed')
    return shared.sha(RECEIPT)


def request_for(config,slot):
    saved = config['inputs'][slot['case']]['wire_request']
    wire = deepcopy(saved)
    wire['messages'][0]['content'] = config['prompts'][slot['arm']]
    schema = wire['response_format']['json_schema']['schema']
    body = openrouter.request_body('coordinator',wire['messages'],schema,config['settings'])
    shared.require(body==json.dumps(wire).encode('utf-8'),'A field outside the Coordinator system prompt changed')
    return wire,schema,body


def configuration(name):
    _,old,manifest = phase2.load(phase2.EXPERIMENT)
    state,records = saved_archive()
    shared.require(manifest['fingerprint']==PHASE2_FINGERPRINT,'The Phase 2 request source changed')
    initial = old['prompt']
    shared.require(initial.endswith(ORIGINAL_ENDING),'Original Coordinator chronology ending changed')
    updated = initial[:-len(ORIGINAL_ENDING)]+(PACKAGE/'CHRONOLOGY_INSTRUCTIONS.txt').read_text(encoding='utf-8').strip()
    inputs = {}
    for source in records:
        if source['cycle']!=10:
            continue
        case,row,attempt = source['case'],source['investigation'],source['attempt']
        wire,_,body = phase2.request_for(old,{'case':case,'arm':'B'})
        shared.require(wire==attempt['provider']['wire_request'] and len(body)==attempt['provider']['request_bytes']
                       and [t['role'] for t in row['transfers'][:-1]]==['logs','deployment','database']
                       and attempt['payload']['reports']=={t['role']:t['output'] for t in row['transfers'][:-1]},
                       'Cycle 10 request differs from the Phase 2 extended-schema handoff')
        ref = source['attempt_ref']
        inputs[case] = {'wire_request':wire,'attempt_id':ref['attempt_id'],'attempt_file':ref['file'],
                        'attempt_sha256':ref['sha256'],'investigation_sha256':source['record_sha256'],
                        'specialist_checks':[t['reference_check'] for t in row['transfers'][:-1]],
                        'original_cost_usd':attempt['provider']['actual_cost_usd']}
    shared.require(set(inputs)==set(old['inputs']),'Expected the same six development inputs')
    config = {'schema':VERSION,'experiment':name,'origin_fingerprint':ORIGIN_FINGERPRINT,'origin_cycle':10,
              'origin_state_sha256':shared.sha(ORIGIN/'state.json'),'baseline':state['selected'],'phase2_schema_origin':PHASE2_FINGERPRINT,
              'model':old['model'],'settings':old['settings'],'prompts':{'A':initial,'B':updated},'inputs':inputs,
              'policy':old['policy'],'scope':old['scope'],'telemetry':old['telemetry'],'schedule':old['schedule'],
              'sources':sources(),'test_receipt_sha256':test_receipt(),'intervention':'Coordinator chronology instructions only'}
    quotes = []
    for slot in config['schedule']:
        wire,_,body = request_for(config,slot)
        check_payload({'records':[{'messages':wire['messages']}]})
        shared.require(len(body)<=config['settings']['max_request_bytes'],'Chronology request exceeds the frozen byte budget')
        reserve = openrouter.reservation(len(body),config['settings']['max_tokens'])
        quotes.append({'index':slot['index'],'request_bytes':len(body),'wire_sha256':sha256(body).hexdigest(),
                       'reservation_usd':format(reserve,'f')})
    total = sum(openrouter.dollar_value(row['reservation_usd']) for row in quotes)
    shared.require(len(quotes)==24 and total<=openrouter.dollar_value(CAP),'Chronology replay exceeds the authorized bounds')
    return {**config,'quotes':quotes,'conservative_total_usd':format(total,'f')}


def folder(path):
    path = shared.folder(path)
    shared.require(path.name.startswith('incident-coordinator-chronology-ab-'),'Use a new Coordinator chronology comparison directory')
    return path


def prepare(path=EXPERIMENT):
    directory = folder(path)
    config = configuration(directory.name)
    directory.mkdir(exist_ok=False)
    shared.write(directory/prompt_design.PREPARED,config)
    shared.write(directory/'manifest.json',{'fingerprint':shared.fingerprint(config),'created_at':utc_now()})
    return preflight(directory)


def load(path):
    directory = folder(path)
    config = shared.read_json(directory/prompt_design.PREPARED)
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(shared.fingerprint(config)==manifest['fingerprint'] and config==configuration(directory.name),
                   'Coordinator chronology comparison freeze changed')
    return directory,config,manifest


def preflight(path=EXPERIMENT):
    directory,config,manifest = load(path)
    shared.require(not any((directory/name).exists() for name in ('run.lock','STOP','authorization.json','attempts','state.json','results.json')),
                   'Prepared chronology comparison is spent or stopped')
    return {'status':'prepared','experiment':directory.relative_to(shared.ROOT).as_posix(),'fingerprint':manifest['fingerprint'],
            'origin_cycle':config['origin_cycle'],'cases':list(config['inputs']),'calls':len(config['schedule']),
            'scope':config['scope'],'model':config['model'],'settings':config['settings'],'test_receipt_sha256':config['test_receipt_sha256'],
            'conservative_total_usd':config['conservative_total_usd'],'max_spend_usd':CAP,'telemetry':config['telemetry']}

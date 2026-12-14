"""Bind both schema arms to the exact verified Phase 1 revised requests."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coordinator_prompt import design as previous
from prototype.telemetry.projection import check_payload
from . import assessment

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT / 'review/coordinator-schema-phase2-20261212'
EXPERIMENT = shared.ROOT_RUNS / 'incident-coordinator-schema-ab-20261212'
ORIGIN_FP = '6be8163137fa69119dbc32c5bc6222efbe00eb920d7d38120315bab5fc833f2a'
VERSION = 'coordinator-evidence-assessment-replay-1'
CAP = previous.CAP
RECEIPT = REVIEW / 'OFFLINE_TEST_RECEIPT.json'
development_cases = previous.development_cases


def sources():
    paths = sorted(PACKAGE.rglob('*.py'))
    return {**previous.checked_sources(),**{p.relative_to(shared.ROOT).as_posix():shared.sha(p) for p in paths}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['source_fingerprint']==shared.fingerprint(sources()) and receipt['passed']>0
                   and receipt['failures']==receipt['errors']==receipt['skips']==0, 'Schema comparison test receipt changed')
    for name,digest in receipt['logs'].items():
        path = (RECEIPT.parent/name).resolve()
        shared.require(path.parent==RECEIPT.parent and shared.sha(path)==digest,'Schema comparison test log changed')
    return shared.sha(RECEIPT)


def source_requests():
    directory,old,manifest = previous.load(previous.EXPERIMENT)
    state = shared.state_at(directory)
    shared.require(manifest['fingerprint']==ORIGIN_FP and state['status']=='completed' and state['counts']=={'agent':24,'coach':0}
                   and state['results_sha256']==shared.sha(directory/'results.json') and not (directory/'holdout.lock').exists(),
                   'The completed Phase 1 source run changed')
    phase1 = shared.read_json(directory/'results.json')
    inputs = {}
    for case, source in old['inputs'].items():
        rows = sorted((row for row in phase1['trials'] if row['case']==case and row['arm']=='B'),key=lambda row:row['repetition'])
        shared.require([row['repetition'] for row in rows]==[1,2] and all(row['status']=='completed' for row in rows),
                       'Missing a completed historical revised-prompt repetition')
        wire,schema,body = previous.request_for(old,{'case':case,'arm':'B'})
        refs = []
        for row in rows:
            bound = state['attempts'][row['index']-1]
            attempt = shared.read_json(directory / bound['file'])
            provider = attempt['provider']
            shared.require(row['attempt_id']==bound['attempt_id']==attempt['attempt_id'] and attempt['role']=='coordinator'
                           and not attempt['simulated'] and attempt['status']=='returned'
                           and provider['wire_request']==wire and provider['request_bytes']==len(body)
                           and provider['underlying_provider']==openrouter.PROVIDER and provider['api_gateway']==openrouter.GATEWAY,
                           'Phase 1 revised replay inputs differ from the saved wire requests')
            refs.append({'attempt_id':bound['attempt_id'],'file':bound['file'],'sha256':bound['sha256']})
        inputs[case] = {'wire_request':wire,'attempt_id':refs[0]['attempt_id'],'phase1_attempts':refs,
                        'original_handoff_attempt_id':source['attempt_id'],'specialist_checks':source['specialist_checks']}
    return old,inputs,{'fingerprint':ORIGIN_FP,'state_sha256':shared.sha(directory/'state.json'),
                       'state_seal_sha256':shared.sha(directory/'state-seal.json'),'results_sha256':state['results_sha256'],
                       'revised_arm_reported_usd':phase1['aggregate']['B']['reported_cost_usd']}


def case_schema(original_wire, arm):
    base = original_wire['response_format']['json_schema']['schema']
    if arm=='A':
        return base
    shared.require(arm=='B','Unknown Coordinator schema arm')
    payload = json.loads(original_wire['messages'][1]['content'])
    delivered = [fact['id'] for report in payload['reports'].values() for fact in report['facts']]
    shared.require(delivered==payload['allowed_source_refs'] and len(delivered)==len(set(delivered)),
                   'The allowed source IDs must match the delivered records exactly')
    return assessment.extend(base,delivered)


def request_for(config,slot):
    saved = config['inputs'][slot['case']]['wire_request']
    wire = deepcopy(saved)
    schema = case_schema(saved,slot['arm'])
    wire['response_format']['json_schema']['schema'] = schema
    body = openrouter.request_body('coordinator',wire['messages'],schema,config['settings'])
    shared.require(wire['messages'][0]['content']==config['prompt'] and body==json.dumps(wire).encode('utf-8'),
                   'An outbound request parameter or prompt differs from the Phase 1 revised replay')
    return wire,schema,body


def configuration(name):
    old,inputs,source = source_requests()
    base = {**old,'schema':VERSION,'experiment':name,'origin_fingerprint':ORIGIN_FP,'phase1_source':source,
            'prompt':old['prompts']['B'],'prompts':{'A':old['prompts']['B'],'B':old['prompts']['B']},
            'inputs':inputs,'sources':sources(),'test_receipt_sha256':test_receipt()}
    for key in ('origin_cycle','quotes','conservative_total_usd'):
        base.pop(key)
    quotes = []
    for slot in base['schedule']:
        wire,_,body = request_for(base,slot)
        check_payload({'records':[{'messages':wire['messages']}]})
        shared.require(len(body)<=base['settings']['max_request_bytes'],'Coordinator schema body exceeds the frozen wire limit')
        quote = openrouter.reservation(len(body),base['settings']['max_tokens'])
        quotes.append({'index':slot['index'],'request_bytes':len(body),'wire_sha256':sha256(body).hexdigest(),
                       'reservation_usd':format(quote,'f')})
    total = sum(openrouter.dollar_value(quote['reservation_usd']) for quote in quotes)
    shared.require(len(quotes)==24 and total<=openrouter.dollar_value(CAP),'Conservative reservations exceed the authorized bounds')
    return {**base,'quotes':quotes,'conservative_total_usd':format(total,'f')}


def folder(path):
    path = shared.folder(path)
    shared.require(path.name.startswith('incident-coordinator-schema-ab-'),'Use a new Coordinator schema comparison directory')
    return path


def prepare(path=EXPERIMENT):
    directory = folder(path)
    config = configuration(directory.name)
    directory.mkdir(exist_ok=False)
    shared.write(directory/previous.PREPARED,config)
    shared.write(directory/'manifest.json',{'fingerprint':shared.fingerprint(config),'created_at':utc_now()})
    return preflight(directory)


def load(path):
    directory = folder(path)
    config = shared.read_json(directory/previous.PREPARED)
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(shared.fingerprint(config)==manifest['fingerprint'] and config==configuration(directory.name),
                   'Coordinator schema comparison freeze changed')
    return directory,config,manifest


def preflight(path=EXPERIMENT):
    directory,config,manifest = load(path)
    shared.require(not any((directory/name).exists() for name in ('run.lock','STOP','authorization.json','attempts','state.json','results.json')),
                   'Prepared schema comparison is spent or stopped')
    return {'status':'prepared','experiment':directory.relative_to(shared.ROOT).as_posix(),'fingerprint':manifest['fingerprint'],
            'cases':list(config['inputs']),'calls':len(config['schedule']),'scope':config['scope'],'model':config['model'],
            'settings':config['settings'],'test_receipt_sha256':config['test_receipt_sha256'],
            'conservative_total_usd':config['conservative_total_usd'],'max_spend_usd':CAP,'telemetry':config['telemetry']}

"""Freeze three existing packets and exact model-specific request bytes."""
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.reliability_recursive import coach
from prototype.reliability_route_check import recursive
from prototype.telemetry.outbox import SCOPE
from prototype.telemetry.projection import check_payload
from . import provider

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT/'review/reliability-coach-model-ab-20261212'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
CATALOG = REVIEW/'PUBLIC_CATALOG_RECEIPT.json'
EXPERIMENT = shared.ROOT_RUNS/'reliability-coach-model-ab-20261212'
SOURCE = '612feb254d6af2e289e460a648300b3e80da62b658e0b411bceaa73d0800f823'
CYCLES = (1,5,10)
ROLE = 'prototype_coach'


def sources():
    return {**recursive.sources(), **{f.relative_to(shared.ROOT).as_posix():shared.sha(f)
                                    for f in sorted(PACKAGE.rglob('*.py'))}}


def test_receipt():
    report = shared.read_json(RECEIPT)
    shared.require(report['source_fingerprint']==shared.fingerprint(sources()) and report['passed']>0
                   and report['failures']==report['errors']==report['skips']==0, 'Offline test receipt changed')
    for name,digest in report['logs'].items():
        path = (REVIEW/name).resolve()
        shared.require(path.parent==REVIEW and shared.sha(path)==digest, 'Offline test log changed')
    return shared.sha(RECEIPT)


def archive():
    folder, frozen, state = recursive.engine.runtime.load(recursive.EXPERIMENT)
    shared.require(shared.fingerprint(frozen)==SOURCE and state['status']=='completed' and len(state['cycles'])==10
                   and state['counts']=={'agent':160,'coach':10} and frozen['coach_schema']==coach.SCHEMA
                   and frozen['coach_instruction']==coach.COACH and not (folder/'holdout.lock').exists(),
                   'Sealed reliability source differs from the approved archived experiment')
    inputs, history = {}, []
    for ref in state['cycles']:
        number = ref['cycle']
        directory = folder/'cycles'/f'{number:02d}'
        cycle = shared.read_json(directory/'cycle.json')
        attempt_ref = state['attempts'][cycle['coach_attempt']-1]
        attempt = shared.read_json(folder/attempt_ref['file'])
        if number in CYCLES:
            wire = attempt['provider']['wire_request']
            packet = attempt['payload']
            shared.require(attempt['kind']=='coach' and not attempt['simulated'] and attempt['cycle']==number
                           and attempt['request']['messages']==wire['messages']
                           and wire['response_format']['json_schema']['schema']==frozen['coach_schema']
                           and wire['messages'][0]=={'role':'system','content':frozen['coach_instruction']}
                           and json.loads(wire['messages'][1]['content'])==packet
                           and all(key.startswith('development-') for key in packet['investigations'])
                           and packet['instructions']==frozen['baseline']
                           and len(packet['experience'])==len(history), 'Archived coach request or prior history changed')
            check_payload({'records':[{'messages':wire['messages']}]})
            inputs[str(number)] = {'messages':wire['messages'],'source_attempt_id':attempt_ref['attempt_id'],
                                   'source_attempt_sha256':attempt_ref['sha256'],
                                   'prior_history_sha256':shared.fingerprint(history)}
        memory = shared.read_json(directory/'coach-experience.json')
        shared.require(memory['attempt_id']==attempt_ref['attempt_id'], 'Archived experience attempt changed')
        history.append(memory)
    return inputs, history, {'fingerprint':SOURCE,'state_sha256':shared.sha(folder/'state.json'),
                             'protocol_fingerprint':frozen['baseline_fingerprint']}


def request_for(frozen, slot):
    messages = frozen['inputs'][str(slot['source_cycle'])]['messages']
    return provider.request_body(frozen['arms'][slot['arm']],ROLE,messages,frozen['schema'],frozen['settings'])


def configuration():
    inputs, _, origin = archive()
    schedule = [{'index': index, 'source_cycle': number, 'arm': arm}
                for index,(number,arm) in enumerate([(1,'A'),(1,'B'),(5,'B'),(5,'A'),(10,'A'),(10,'B')],1)]
    limit = provider.SETTINGS['max_tokens']
    config = {'version':'reliability-coach-model-replay-1','experiment':EXPERIMENT.name,'origin':origin,
              'arms':provider.ARMS,'settings':provider.SETTINGS,'schema':coach.SCHEMA,'inputs':inputs,
              'arm_a_startup_evidence':recursive.verified_smoke(),
              'schedule':schedule,'simulated':False,'sources':sources(),'test_receipt_sha256':test_receipt(),
              'policy':{'max_coach_attempts':6,'max_agent_attempts':0,'max_evaluator_attempts':0,
                        'max_request_bytes':provider.SETTINGS['max_request_bytes'],'max_output_tokens':limit,
                        'seconds':1200,'max_spend_usd':'0.25',
                        'max_reserved_tokens':6*(provider.SETTINGS['max_request_bytes']+limit+openrouter.CHAT_TEMPLATE_ALLOWANCE)},
              'scope':{'retries':0,'holdout_attempts':0,'paired_comparisons':0,'selection':False},
              'telemetry':{'destination':SCOPE,'schedule':'after_local_seal','max_conversations':6,'max_calls':6,'max_spans':12}}
    quotes = []
    for slot in schedule:
        body = request_for(config,slot)
        shared.require(len(body)<=config['policy']['max_request_bytes'], 'Archived request exceeds the frozen byte limit')
        cost = provider.reservation(config['arms'][slot['arm']],len(body),limit)
        quotes.append({'wire_sha256':sha256(body).hexdigest(),'request_bytes':len(body),'reserved_usd':format(cost,'f')})
    proof = shared.read_json(CATALOG)
    for label, arm in config['arms'].items():
        doc = proof[arm['model']]
        shared.require(doc['http_status']==200, 'Public route catalog failed')
        peak = max(quote['request_bytes'] for slot,quote in zip(schedule,quotes) if slot['arm']==label)
        provider.validate_catalog(arm,doc['coreweave_routes'],peak)
    total = sum(openrouter.dollar_value(quote['reserved_usd']) for quote in quotes)
    shared.require(total<=openrouter.dollar_value(config['policy']['max_spend_usd']), 'Full replay reservation exceeds cap')
    return {**config,'quotes':quotes,'maximum_total_reservation_usd':format(total,'f'),'catalog_receipt_sha256':shared.sha(CATALOG)}


def load(path=None):
    directory = shared.folder(EXPERIMENT if path is None else path)
    frozen = shared.read_json(directory/'configuration.json')
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(frozen==configuration() and shared.fingerprint(frozen)==manifest['fingerprint'],
                   'Prepared coach model comparison changed')
    return directory,frozen,manifest


def preflight(path=None):
    directory,frozen,manifest = load(path)
    shared.require(not any((directory/name).exists() for name in
                          ('run.lock','STOP','authorization.json','attempts','state.json','results.json')),
                   'Coach model comparison already spent or stopped')
    return {key:frozen[key] for key in ('experiment','origin','arms','settings','schedule','quotes','policy','scope','arm_a_startup_evidence',
             'telemetry','maximum_total_reservation_usd','catalog_receipt_sha256','test_receipt_sha256')} | {
                 'status':'prepared','fingerprint':manifest['fingerprint']}


def prepare():
    frozen = configuration()
    EXPERIMENT.mkdir(exist_ok=False)
    shared.write(EXPERIMENT/'configuration.json',frozen)
    shared.write(EXPERIMENT/'manifest.json',{'fingerprint':shared.fingerprint(frozen),'created_at':utc_now()})
    return preflight()

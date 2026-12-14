"""Freeze exactly two Coordinator prompts over six authenticated saved inputs."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from handoffforge.backends import json_response_format
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.incident_reference import interface
from prototype.openrouter.coach import verified_smoke
from prototype.telemetry.outbox import SCOPE
from prototype.telemetry.projection import check_payload

PACKAGE = Path(__file__).resolve().parent
REVIEW = shared.ROOT / 'review/coordinator-prompt-phase1-20261212'
EXPERIMENT = shared.ROOT_RUNS / 'incident-coordinator-prompt-ab-20261212'
ORIGIN = shared.ROOT_RUNS / 'incident-universal-openrouter-five-cycle-20261212'
ORIGIN_FP = '7220bdfb20c64102398d0363892ea1fed3de5e4a4c87e865222d798410cd6bba'
PARENT = '45fb968f331f1562da9599fa00372a655eaa45b3f87950429f3027dc8bc4da2c'
RECEIPT = REVIEW / 'OFFLINE_TEST_RECEIPT.json'
CAP = '0.25'
VERSION = 'coordinator-prompt-replay-1'
PREPARED = 'configuration.json'


def checked_sources():
    files = [*PACKAGE.rglob('*.py'), PACKAGE / 'REVISED_COORDINATOR.txt',
             *[interface.original.DEVELOPMENT / name for name in ('incidents.json','answers.json','annotations.json')],
             *[shared.ROOT / name for name in ('prototype/incident_reference/interface.py', 'prototype/incident/task.py',
              'prototype/incident_reference/persistence.py','prototype/openrouter/telemetry.py',
              'prototype/openrouter_incident/spend.py','prototype/telemetry/outbox.py','prototype/telemetry/cli.py',
              'prototype/telemetry/projection.py','prototype/incident_reference/telemetry.py',
              'prototype/incident/telemetry.py','prototype/resilient/execution.py',
              'src/handoffforge/lens_export.py','src/handoffforge/providers/openrouter.py','src/handoffforge/evidence.py')]]
    return {**shared.sources(), **{path.relative_to(shared.ROOT).as_posix():shared.sha(path) for path in sorted(files)}}


def test_receipt():
    doc = shared.read_json(RECEIPT)
    shared.require(doc['source_fingerprint'] == shared.fingerprint(checked_sources()) and doc['passed'] > 0
                   and doc['failures'] == doc['errors'] == doc['skips'] == 0, 'Focused offline test receipt changed')
    for name, digest in doc['logs'].items():
        path = (RECEIPT.parent / name).resolve()
        shared.require(path.parent == RECEIPT.parent and shared.sha(path) == digest,'Offline test log changed')
    return shared.sha(RECEIPT)


def replay_inputs():
    manifest = shared.read_json(ORIGIN / 'manifest.json')
    state = shared.state_at(ORIGIN)
    shared.require(manifest['fingerprint'] == ORIGIN_FP and state['status'] == 'completed' and not state['simulated']
                   and state['counts'] == {'agent':120,'coach':5} and state['lineage'] == [PARENT]
                   and len(state['cycles']) == 5 and not (ORIGIN / 'holdout.lock').exists(), 'The sealed development origin changed')
    directory = ORIGIN / 'cycles/05'
    cycle = shared.read_json(directory / 'cycle.json')
    shared.require(state['cycles'][-1]['cycle'] == 5 and shared.sha(directory / 'cycle.json') == state['cycles'][-1]['sha256'],
                   'Latest cycle seal changed')
    cases = development_cases()
    rows = {}
    for case_id, case in cases.items():
        path = directory / 'development' / (case_id + '.json')
        digest = cycle['artifact_hashes']['development/' + path.name]
        shared.require(shared.sha(path) == digest, 'Saved development investigation does not match the seal')
        row = shared.read_json(path)
        transfer = row['transfers'][-1]
        ref = state['attempts'][transfer['attempt'] - 1]
        attempt = shared.read_json(ORIGIN / ref['file'])
        provider = attempt['provider']
        wire = provider['wire_request']
        request = attempt['request']
        user = json.loads(request['messages'][1]['content'])
        shared.require(row['status'] == 'completed' and row['protocol'] == PARENT and row['case'] == case_id
                       and attempt['role'] == transfer['role'] == 'coordinator' and attempt['status'] == 'returned'
                       and attempt['cycle'] == 5 and attempt['value'] == transfer['raw_output']
                       and wire['messages'] == request['messages'] and wire['response_format'] == request['response_format']
                       and user == attempt['payload'] == transfer['payload'] and user['context'] == case['context']
                       and [t['role'] for t in row['transfers'][:-1]] == list(interface.SPECIALISTS)
                       and user['reports'] == {t['role']:t['output'] for t in row['transfers'][:-1]}
                       and wire['response_format'] == json_response_format('coordinator',interface.response_schema('coordinator',user['allowed_source_refs']))
                       and provider['underlying_provider'] == openrouter.PROVIDER and provider['api_gateway'] == openrouter.GATEWAY,
                       'Coordinator wire request, schema or specialist handoff differed from the sealed execution')
        specialist_checks = [t['reference_check'] for t in row['transfers'][:-1]]
        rows[case_id] = {'attempt_id': ref['attempt_id'], 'attempt_file': ref['file'], 'attempt_sha256': ref['sha256'],
                         'source_record': path.relative_to(shared.ROOT).as_posix(), 'source_sha256': digest,
                         'wire_request': wire, 'specialist_checks': specialist_checks,
                         'original_output': attempt['value'], 'original_usage': attempt['token_usage'],
                         'original_cost_usd': provider['actual_cost_usd'], 'original_request_bytes': provider['request_bytes']}
    all_coordinators = [a for ref in state['attempts'] if ref['kind'] == 'agent'
                        and (a := shared.read_json(ORIGIN / ref['file']))['role'] == 'coordinator']
    originals = {row['wire_request']['messages'][0]['content'] for row in rows.values()}
    users = {row['wire_request']['messages'][1]['content'] for row in rows.values()}
    shared.require(len(originals) == 1 and len(users) == 6 and len(all_coordinators) == 30
                   and all(a['request']['messages'][0]['content'] in originals and a['request']['messages'][1]['content'] in users
                           and a['value']['root_cause'] == 'insufficient_evidence' for a in all_coordinators),
                   'Prior Coordinator prompt or abstention audit differs')
    return next(iter(originals)), rows


def development_cases():
    return {case['id']:case for case in interface.generate('development')}


def counterbalanced(cases):
    result = []
    for repetition, ordered in ((1, cases), (2, list(reversed(cases)))):
        for case in ordered:
            pair = ('A','B') if (cases.index(case) + repetition) % 2 else ('B','A')
            for arm in pair:
                result.append({'index':len(result)+1,'case':case,'repetition':repetition,'arm':arm})
    return result


def request_for(config, slot):
    wire = deepcopy(config['inputs'][slot['case']]['wire_request'])
    wire['messages'][0]['content'] = config['prompts'][slot['arm']]
    schema = wire['response_format']['json_schema']['schema']
    body = openrouter.request_body('coordinator',wire['messages'],schema,config['settings'])
    shared.require(body == json.dumps(wire).encode('utf-8'), 'An outbound parameter other than the Coordinator prompt changed')
    return wire, schema, body


def configuration(name):
    original, inputs = replay_inputs()
    revised = (PACKAGE / 'REVISED_COORDINATOR.txt').read_text(encoding='utf-8').strip()
    settings = {'base_url':openrouter.BASE_URL,'project':None,'timeout':180,'temperature':0.2,'top_p':1.0,
                'max_tokens':4096,'max_request_bytes':24000,'max_cost_usd':CAP,'routing':openrouter.routing(),
                'api_gateway':openrouter.GATEWAY,'underlying_provider':openrouter.PROVIDER}
    body = {'schema':VERSION,'experiment':name,'origin_fingerprint':ORIGIN_FP,'origin_cycle':5,'parent':PARENT,
            'model':openrouter.MODEL,'settings':settings,'prompts':{'A':original,'B':revised},'inputs':inputs,
            'schedule':counterbalanced(list(inputs)), 'test_receipt_sha256':test_receipt(),
            'smoke_receipt_sha256':verified_smoke(),'sources':checked_sources(),
            'policy':{'seconds':1200,'max_output_tokens':4096,'max_agent_attempts':24,'max_coach_attempts':0,
                      'max_request_bytes':24000,'max_reserved_tokens':24*(24000+4096+1024),'spend_cap_usd':CAP},
            'telemetry':{'destination':SCOPE,'schedule':'after_local_seal','max_calls':24,'max_conversations':12,'max_spans':48},
            'scope':{'specialist_attempts':0,'coach_attempts':0,'evaluator_attempts':0,'holdout_attempts':0,
                     'inference_retries':0,'selection':'descriptive_only'}}
    quotes = []
    for slot in body['schedule']:
        wire, _, data = request_for(body,slot)
        check_payload({'records':[{'messages':wire['messages']}]})
        size = len(data)
        if slot['arm'] == 'A':
            shared.require(size == inputs[slot['case']]['original_request_bytes'],'Original arm differs in serialized size')
        shared.require(size <= settings['max_request_bytes'],'Coordinator wire request exceeds its byte ceiling')
        quotes.append({'index':slot['index'],'request_bytes':size,'wire_sha256':hashlib.sha256(data).hexdigest(),
                       'reservation_usd':format(openrouter.reservation(size,settings['max_tokens']),'f')})
    total = sum(openrouter.dollar_value(quote['reservation_usd']) for quote in quotes)
    shared.require(len(quotes) == 24 and total <= openrouter.dollar_value(CAP),'24 conservative reservations exceed authorization')
    return {**body,'quotes':quotes,'conservative_total_usd':format(total,'f')}


def folder(path):
    path = shared.folder(path)
    shared.require(path.name.startswith('incident-coordinator-prompt-ab-'),'Use a new Coordinator A/B directory')
    return path


def prepare(path=EXPERIMENT):
    directory = folder(path)
    config = configuration(directory.name)
    directory.mkdir(exist_ok=False)
    fingerprint = shared.fingerprint(config)
    shared.write(directory / PREPARED,config)
    shared.write(directory / 'manifest.json',{'fingerprint':fingerprint,'created_at':utc_now()})
    return preflight(directory)


def load(path):
    directory = folder(path)
    config = shared.read_json(directory / PREPARED)
    manifest = shared.read_json(directory / 'manifest.json')
    shared.require(shared.fingerprint(config) == manifest['fingerprint'] and config == configuration(directory.name),
                   'Coordinator A/B fingerprint or inputs changed')
    return directory,config,manifest


def preflight(path=EXPERIMENT):
    directory,config,manifest = load(path)
    shared.require(not any((directory / item).exists() for item in ('run.lock','STOP','authorization.json','attempts','state.json','results.json')),
                   'Prepared A/B experiment is spent or stopped')
    return {'status':'prepared','experiment':directory.relative_to(shared.ROOT).as_posix(),'fingerprint':manifest['fingerprint'],
            'cases':list(config['inputs']),'calls':len(config['schedule']),'scope':config['scope'],
            'model':config['model'],'settings':config['settings'],'test_receipt_sha256':config['test_receipt_sha256'],
            'conservative_total_usd':config['conservative_total_usd'],'max_spend_usd':CAP,'telemetry':config['telemetry']}

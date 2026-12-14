"""Freeze an input-only comparison against the sealed Phase 3 control arm."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coordinator_chronology import design as phase3
from prototype.coordinator_prompt.design import PREPARED
from prototype.telemetry.projection import check_payload
from . import timeline


PREFIX = 'incident-coordinator-timeline-ab-'
EXPERIMENT = shared.ROOT_RUNS / (PREFIX + '20261212')
REVIEW = shared.ROOT / 'review/coordinator-timeline-phase3b-20261212'
RECEIPT = REVIEW / 'OFFLINE_TEST_RECEIPT.json'
VERSION = 'coordinator-recorded-timeline-replay-1'
CAP = phase3.CAP
PHASE3_FINGERPRINT = 'db250d51e0c79b7da52a39e4da4b0bf6fcdf9340f4d9ba0fc5c7613a1a374b2a'
OPERATIONAL_SELECTION = shared.ROOT / 'runs/milestone5/proposer-v34-20261203/selection.json'
development_cases = phase3.development_cases


def sources():
    return {
        **phase3.sources(),
        **{path.relative_to(shared.ROOT).as_posix(): shared.sha(path)
           for path in sorted(Path(__file__).resolve().parent.rglob('*.py'))},
    }


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['source_fingerprint'] == shared.fingerprint(sources()) and receipt['passed'] > 0
                   and receipt['failures'] == receipt['errors'] == receipt['skips'] == 0,
                   'Timeline comparison offline receipt changed')
    for name, digest in receipt['logs'].items():
        file = (REVIEW / name).resolve()
        shared.require(file.parent == REVIEW and shared.sha(file) == digest, 'Timeline test log changed')
    return shared.sha(RECEIPT)


def request_for(config, slot):
    saved = config['inputs'][slot['case']]['wire_request']
    wire = deepcopy(saved)
    arm = slot['arm']
    shared.require(arm in ('A', 'B') and wire['messages'][0]['content'] == config['prompts'][arm],
                   'Timeline arm or Phase 2 Coordinator system prompt differs from the freeze')
    if arm == 'B':
        payload = json.loads(wire['messages'][1]['content'])
        shared.require(timeline.FIELD not in payload, 'Saved handoff already has an observation timeline')
        payload[timeline.FIELD] = timeline.build(payload['reports'])
        wire['messages'][1]['content'] = json.dumps(payload)
    schema = wire['response_format']['json_schema']['schema']
    body = openrouter.request_body('coordinator', wire['messages'], schema, config['settings'])
    shared.require(body == json.dumps(wire).encode('utf-8'), 'A wire field outside the timeline differs')
    return wire, schema, body


def configuration(name):
    directory, parent, manifest = phase3.load(phase3.EXPERIMENT)
    state = shared.state_at(directory)
    shared.require(manifest['fingerprint'] == PHASE3_FINGERPRINT and state['status'] == 'completed'
                   and state['counts'] == {'agent': 24, 'coach': 0}
                   and shared.sha(directory / 'results.json') == state['results_sha256'],
                   'Sealed Phase 3 source changed')
    selection = shared.read_json(OPERATIONAL_SELECTION)
    shared.require(selection['selected'] == 'V1' and not selection['automatic_promotion'],
                   'Operational V1 selection changed')
    baseline = parent['prompts']['A']
    config = {
        **parent,
        'schema': VERSION,
        'experiment': name,
        'prompts': {'A': baseline, 'B': baseline},
        'intervention': timeline.FIELD,
        'phase3_source': {'fingerprint': PHASE3_FINGERPRINT, 'state_sha256': shared.sha(directory / 'state.json'),
                          'results_sha256': state['results_sha256']},
        'operational_selection_sha256': shared.sha(OPERATIONAL_SELECTION),
        'sources': sources(),
        'test_receipt_sha256': test_receipt(),
    }
    quotes = []
    for slot in config['schedule']:
        wire, _, body = request_for(config, slot)
        check_payload({'records': [{'messages': wire['messages']}]})
        shared.require(len(body) <= config['settings']['max_request_bytes'], 'Timeline request exceeds the byte budget')
        reserve = openrouter.reservation(len(body), config['settings']['max_tokens'])
        quotes.append({'index': slot['index'], 'request_bytes': len(body), 'wire_sha256': sha256(body).hexdigest(),
                       'reservation_usd': format(reserve, 'f')})
    total = sum(openrouter.dollar_value(row['reservation_usd']) for row in quotes)
    shared.require(len(quotes) == 24 and total <= openrouter.dollar_value(CAP),
                   'Timeline replay exceeds the call or spending limit')
    return {**config, 'quotes': quotes, 'conservative_total_usd': format(total, 'f')}


def folder(path):
    path = shared.folder(path)
    shared.require(path.name.startswith(PREFIX), 'Use a new Coordinator timeline comparison directory')
    return path


def prepare(path=EXPERIMENT):
    directory = folder(path)
    config = configuration(directory.name)
    directory.mkdir(exist_ok=False)
    shared.write(directory / PREPARED, config)
    shared.write(directory / 'manifest.json', {'fingerprint': shared.fingerprint(config), 'created_at': utc_now()})
    return preflight(directory)


def load(path):
    directory = folder(path)
    config = shared.read_json(directory / PREPARED)
    manifest = shared.read_json(directory / 'manifest.json')
    shared.require(shared.fingerprint(config) == manifest['fingerprint'] and config == configuration(directory.name),
                   'Coordinator timeline comparison freeze changed')
    return directory, config, manifest


def preflight(path=EXPERIMENT):
    directory, config, manifest = load(path)
    shared.require(not any((directory / name).exists() for name in
                           ('run.lock', 'STOP', 'authorization.json', 'attempts', 'state.json', 'results.json')),
                   'Prepared timeline comparison is spent or stopped')
    return {
        'status': 'prepared', 'experiment': directory.relative_to(shared.ROOT).as_posix(),
        'fingerprint': manifest['fingerprint'], 'phase3_source': config['phase3_source'],
        'cases': list(config['inputs']), 'calls': len(config['schedule']), 'scope': config['scope'],
        'model': config['model'], 'settings': config['settings'], 'test_receipt_sha256': config['test_receipt_sha256'],
        'conservative_total_usd': config['conservative_total_usd'], 'max_spend_usd': CAP,
        'telemetry': config['telemetry'],
    }

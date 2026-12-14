"""Freeze the prompt-only comparison over five archived development contexts."""
from hashlib import sha256
import json
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.autonomous_incident import coach as original, engine as old
from prototype.coordinator_chronology import design as phase3
from prototype.coordinator_timeline import design as phase3b
from prototype.telemetry.outbox import SCOPE
from prototype.telemetry.projection import check_payload
from prototype.universal import evaluation
from . import coach, context


PREFIX = 'incident-coach-correction-ab-'
EXPERIMENT = shared.ROOT_RUNS / (PREFIX + '20261212')
REVIEW = shared.ROOT / 'review/coach-correction-phase4-20261212'
RECEIPT = REVIEW / 'OFFLINE_TEST_RECEIPT.json'
VERSION = 'universal-coach-prompt-replay-1'
TASK = original.Incident
CAP = '0.10'
ROLE = 'prototype_coach'
MAX_BYTES = 13200
MAX_OUTPUT = 1200
ARCHIVE_SELECTION = ((1, 'D01'), (3, 'D02'), (6, 'D03'), (8, 'D08'), (10, 'D10'))
TIMELINE_FINGERPRINT = '29b24c4497563ae8066b49aaa521b7a130fe084135cae17233e87cf91c938e0c'


def sources():
    files = sorted(Path(__file__).resolve().parent.rglob('*.py'))
    return {**old.sources(), **phase3b.sources(),
            **{file.relative_to(shared.ROOT).as_posix(): shared.sha(file) for file in files}}


def test_receipt():
    receipt = shared.read_json(RECEIPT)
    shared.require(receipt['passed'] > 0 and receipt['source_fingerprint'] == shared.fingerprint(sources())
                   and receipt['failures'] == receipt['errors'] == receipt['skips'] == 0, 'Coach correction test receipt changed')
    for name, digest in receipt['logs'].items():
        path = (REVIEW / name).resolve()
        shared.require(path.parent == REVIEW and shared.sha(path) == digest, 'Coach correction test log changed')
    return shared.sha(RECEIPT)


def archive():
    state, investigations = phase3.saved_archive()
    directory = phase3.ORIGIN
    frozen = shared.read_json(directory / 'frozen-private.json')
    seed = shared.read_json(old.SEED)
    shared.require(shared.fingerprint(frozen) == phase3.ORIGIN_FINGERPRINT and frozen['coach_instruction'] == original.COACH
                   and state['selected'] == shared.fingerprint(frozen['baseline'])
                   and shared.fingerprint(seed) == frozen['history_sha256'],
                   'Archived coach instructions or initial experience changed')
    rows = []
    for reference in state['cycles']:
        folder = directory / 'cycles' / f"{reference['cycle']:02d}"
        cycle = shared.read_json(folder / 'cycle.json')
        path = folder / 'coach-experience.json'
        ref = state['attempts'][cycle['coach_attempt'] - 1]
        attempt = shared.read_json(directory / ref['file'])
        memory = shared.read_json(path)
        packet = attempt['payload']
        schema = original.schema(TASK, packet)
        shared.require(shared.sha(path) == cycle['artifact_hashes'][path.name] and memory['attempt_id'] == ref['attempt_id']
                       and memory['attempt_sha256'] == ref['sha256'] and memory['evidence_origin'] == 'genuine_execution'
                       and attempt['kind'] == 'coach' and not attempt['simulated'] and attempt['status'] == 'returned'
                       and attempt['request']['messages'] == original.messages(original.COACH, packet)
                       and attempt['provider']['wire_request']['response_format']['json_schema']['schema'] == schema
                       and packet['instructions'] == frozen['baseline'], 'Archived coach call or memory seal changed')
        issues = coach.legacy_wording_issues(attempt['value'])
        feedback = memory
        if (issues and memory['admission'] == 'rejected' and
                memory['admission_reason'] == 'Choose a bound role/example and state a concrete input-based decision and output action'):
            feedback = {**memory, 'admission_code': 'legacy_wording_gate',
                        'admission_reason': 'Old wording check: ' + ', '.join(issues)}
        rows.append({'cycle': reference['cycle'], 'attempt': attempt, 'ref': ref, 'memory': memory,
                     'feedback': feedback, 'memory_sha256': shared.sha(path)})
    return frozen, state, investigations, seed, rows


def provisional_baseline(instructions):
    directory, frozen, manifest = phase3b.load(phase3b.EXPERIMENT)
    state = shared.state_at(directory)
    results = shared.read_json(directory / 'results.json')
    shared.require(manifest['fingerprint'] == TIMELINE_FINGERPRINT and state['status'] == 'completed'
                   and state['counts'] == {'agent': 24, 'coach': 0}
                   and state['results_sha256'] == shared.sha(directory / 'results.json')
                   and frozen['prompts']['A'] == frozen['prompts']['B'] == instructions['coordinator'],
                   'Approved Phase 3B replay or Phase 2 prompt changed')
    schemas = {}
    for row in results['trials']:
        if row['arm'] == 'B':
            attempt = shared.read_json(directory / row['attempt_file'])
            wire, schema, _ = phase3b.request_for(frozen, row)
            sent = json.loads(frozen['inputs'][row['case']]['wire_request']['messages'][1]['content'])
            shared.require(attempt['provider']['wire_request'] == wire and context.coordinator_payload(sent) ==
                           json.loads(wire['messages'][1]['content']) and 'evidence_assessment' in schema['properties'],
                           'Provisional baseline differs from the live Phase 3B input')
            schemas[row['case']] = shared.fingerprint(schema)
    shared.require(len(schemas) == 6 and shared.read_json(phase3b.OPERATIONAL_SELECTION)['selected'] == 'V1',
                   'Expected six baseline schemas and operational V1')
    return {'instructions': instructions, 'schema_source': frozen['phase2_schema_origin'], 'schema_fingerprints': schemas,
            'timeline_source': TIMELINE_FINGERPRINT, 'timeline_field': phase3b.timeline.FIELD,
            'timeline_results_sha256': state['results_sha256'],
            'operational_selection_sha256': shared.sha(phase3b.OPERATIONAL_SELECTION)}


def request_for(config, slot):
    case = config['inputs'][slot['case']]
    packet = case['packet']
    schema = coach.schema(TASK, packet)
    messages = original.messages(config['prompts'][slot['arm']], packet)
    return messages, schema, openrouter.request_body(ROLE, messages, schema, config['settings'])


def configuration(name):
    old_config, _, archived, seed, coach_rows = archive()
    settings = {**old_config['settings'], 'max_tokens': MAX_OUTPUT, 'max_request_bytes': MAX_BYTES, 'max_cost_usd': CAP}
    config = {
        'schema': VERSION, 'experiment': name, 'source': phase3.ORIGIN_FINGERPRINT,
        'source_state_sha256': shared.sha(phase3.ORIGIN / 'state.json'),
        'baseline': provisional_baseline(old_config['baseline']),
        'model': openrouter.MODEL, 'settings': settings, 'simulated': False,
        'prompts': {'A': original.COACH, 'B': coach.COACH},
        'policy': {'max_coach_attempts': 10, 'max_agent_attempts': 0, 'max_evaluator_attempts': 0, 'seconds': 420,
                   'max_output_tokens': MAX_OUTPUT, 'max_request_bytes': MAX_BYTES, 'max_spend_usd': CAP,
                   'max_reserved_tokens': 10 * (MAX_BYTES + MAX_OUTPUT + openrouter.CHAT_TEMPLATE_ALLOWANCE)},
        'scope': {'coach': 10, 'agent': 0, 'evaluator': 0, 'paired_selection': 0, 'holdout': 0, 'retries': 0},
        'telemetry': {'destination': SCOPE, 'schedule': 'after_local_seal', 'max_calls': 10,
                      'max_conversations': 10, 'max_spans': 20},
        'empirical_policy_fingerprint': shared.fingerprint([evaluation.QUALITY, list(evaluation.REGRESSIONS)]),
        'sources': sources(), 'test_receipt_sha256': test_receipt(), 'inputs': {}, 'schedule': [], 'quotes': [],
    }
    for index, (cycle, suffix) in enumerate(ARCHIVE_SELECTION):
        case_id = 'development-M2-' + suffix
        bound = next(row for row in archived if row['cycle'] == cycle and row['case'] == case_id)
        baseline_attempt = coach_rows[cycle - 1]
        public_prior = [*seed, *(row['feedback'] for row in coach_rows[:cycle-1])]
        key = f'cycle-{cycle:02d}-{suffix}'
        case = {'archive_cycle': cycle, 'case': case_id, 'investigation_sha256': bound['record_sha256'],
                'coach_attempt_id': baseline_attempt['ref']['attempt_id'], 'coach_attempt_sha256': baseline_attempt['ref']['sha256'],
                'history_sha256': shared.fingerprint(public_prior)}
        config['inputs'][key] = case
        order = 'AB' if index % 2 == 0 else 'BA'
        slots = [{'index': 2*index+step, 'case': key, 'arm': arm, 'repetition': 1}
                 for step, arm in enumerate(order, 1)]
        for width, history_limit, instruction_width in ((60, 2, 170), (40, 2, 110)):
            case['packet'] = context.packet(TASK, [bound['investigation']], old_config['baseline'],
                                            public_prior, width, history_limit, instruction_width)
            if all(len(request_for(config, slot)[2]) <= MAX_BYTES for slot in slots):
                break
        shared.require(case['packet']['allowed_targets'], 'Archived context has no witnessed failure to investigate')
        for slot in slots:
            messages, _, body = request_for(config, slot)
            check_payload({'records': [{'messages': messages}]})
            shared.require(len(body) <= MAX_BYTES, 'Role evidence and history exceed the frozen wire budget')
            config['quotes'].append({'index': slot['index'], 'bytes': len(body), 'sha256': sha256(body).hexdigest(),
                                     'reserved_usd': str(openrouter.reservation(len(body), MAX_OUTPUT))})
        config['schedule'].extend(slots)
    reserved = sum(openrouter.dollar_value(row['reserved_usd']) for row in config['quotes'])
    shared.require(len(config['schedule']) == 10 and reserved <= openrouter.dollar_value(CAP),
                   'Coach comparison exceeds the approved design limit')
    return {**config, 'conservative_total_usd': format(reserved, 'f')}


def folder(path):
    path = shared.folder(path)
    shared.require(path.name.startswith(PREFIX), 'Use a new Phase 4 coach comparison directory')
    return path


def prepare(path):
    directory = folder(path)
    config = configuration(directory.name)
    directory.mkdir(exist_ok=False)
    shared.write(directory / 'configuration.json', config)
    shared.write(directory / 'manifest.json', {'fingerprint': shared.fingerprint(config), 'created_at': utc_now()})
    return preflight(directory)


def load(path):
    directory = folder(path)
    config = shared.read_json(directory / 'configuration.json')
    manifest = shared.read_json(directory / 'manifest.json')
    shared.require(shared.fingerprint(config) == manifest['fingerprint'] and config == configuration(directory.name),
                   'Phase 4 freeze changed')
    return directory, config, manifest


def preflight(path):
    directory, config, manifest = load(path)
    shared.require(not any((directory / name).exists() for name in
                           ('run.lock', 'STOP', 'authorization.json', 'attempts', 'state.json', 'results.json')),
                   'Prepared coach comparison is spent or stopped')
    return {'status': 'prepared', 'experiment': directory.relative_to(shared.ROOT).as_posix(),
            'fingerprint': manifest['fingerprint'], 'scope': config['scope'], 'routing': config['settings']['routing'],
            'model': config['model'], 'settings': config['settings'], 'telemetry': config['telemetry'],
            'test_receipt_sha256': config['test_receipt_sha256'], 'conservative_total_usd': config['conservative_total_usd'],
            'max_spend_usd': CAP, 'max_frozen_wire_bytes': max(q['bytes'] for q in config['quotes']),
            'packets': list(config['inputs'])}

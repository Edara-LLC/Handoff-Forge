"""Execute only ten coach calls, then evaluate admission and publish sealed traces."""
from collections import Counter
from hashlib import sha256
import json

from handoffforge import lens_export
from handoffforge.backends import ModelError
from handoffforge.tracing import utc_now
from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.coordinator_prompt.run import backend_for
from prototype.openrouter.telemetry import inference_event, isolated_outbox
from prototype.openrouter_incident import spend
from prototype.resilient.execution import OutputFailure
from prototype.telemetry import outbox
from prototype.telemetry.cli import execution_lock
from . import coach, design


def dispatch(transport, config, slot, history):
    messages, schema, body = design.request_for(config, slot)
    quote = config['quotes'][slot['index'] - 1]
    shared.require(quote['sha256'] == sha256(body).hexdigest() and quote['bytes'] == len(body),
                   'Coach wire request changed after freeze')
    packet = config['inputs'][slot['case']]['packet']
    try:
        reply = transport.call('coach', design.ROLE, messages, packet, schema)
    except OutputFailure as error:
        structural = {'valid': False, 'reason': error.code}
        evaluations = {name: {'outcome': 'invalid_proposal_format', 'reason': error.code, 'evaluation': 'not_run'}
                       for name in ('original', 'revised')}
    else:
        # The wire may excerpt the instructions. Both offline validators use the complete committed parent.
        bound = {**packet, 'instructions': config['baseline']['instructions']}
        raw = reply.attempt.get('raw_content')
        evaluations = coach.evaluate(design.TASK, reply.value, bound, raw, history)
        try:
            coach.decision_for(design.TASK, reply.value, bound, raw)
        except coach.Rejection as error:
            structural = {'valid': False, 'reason': str(error)}
        else:
            structural = {'valid': True}
    ref = transport.state['attempts'][-1]
    saved = shared.read_json(transport.directory / ref['file'])
    provider = saved.get('provider', {})
    return {**slot, 'attempt_id': ref['attempt_id'], 'attempt_file': ref['file'],
            'decision': saved.get('value'), 'structure': structural, 'admission': evaluations,
            'cost_usd': provider.get('actual_cost_usd'), 'usage': saved['token_usage'],
            'latency_seconds': provider.get('seconds'), 'empirical_evaluation': 'not_run'}


def review_draft(config, results):
    reviews = {}
    for row in results['trials']:
        key = row['case']
        pair = reviews.setdefault(key, {'context': config['inputs'][key]['packet'], 'responses': []})
        pair['responses'].append({'review_id': row['attempt_id'], 'decision': row['decision'],
                                  'observed_failure_grounded': None, 'role_attribution_supported': None,
                                  'task_aware': None, 'communication_aware': None,
                                  'relevant': None, 'actionable_with_existing_contract': None,
                                  'mechanism_description': None, 'evidence_or_uncertainty': None})
    for pair in reviews.values():
        pair['responses'].sort(key=lambda response: response['review_id'])
    return {'status': 'pending_human_review', 'reviewer': None,
            'rubric': 'Use observed context only. Mark each item supported, unsupported, or unclear and cite an excerpt or ID. '
                      'Describe the actionable mechanism and group semantically equivalent mechanisms across responses. '
                      'Review observed failures, attribution and actionability separately from structural admission. '
                      'An abstention may be justified. No empirical effect or promotion is inferred.',
            'packets': reviews}


def project(directory):
    _, config, manifest = design.load(directory)
    state = shared.state_at(directory)
    shared.require(state['status'] in ('completed', 'stopped')
                   and state['results_sha256'] == shared.sha(directory / 'results.json'), 'Coach results are unsealed')
    rows = shared.read_json(directory / 'results.json')['trials']
    by_id = {row['attempt_id']: row for row in rows}
    groups, omitted = [], []
    for slot, ref in zip(config['schedule'], state['attempts']):
        saved = shared.read_json(directory / ref['file'])
        provider = saved.get('provider', {})
        if (provider.get('underlying_provider') != openrouter.PROVIDER or not provider.get('response_id')
                or provider.get('actual_cost_usd') is None or not provider.get('started_at') or not provider.get('ended_at')):
            omitted.append(ref['attempt_id'])
            continue
        messages, _, body = design.request_for(config, slot)
        wire = json.loads(body)
        shared.require(wire == provider['wire_request'] and saved['kind'] == 'coach', 'Projected coach wire request changed')
        label = f"{slot['case']}-{slot['arm']}"
        fingerprint = shared.fingerprint(config['prompts'][slot['arm']])
        metadata = {'run_id': f'{directory.name}-{label}', 'case_id': f'HandoffForge | Phase 4 | {label}',
                    'protocol_version': design.VERSION, 'protocol_fingerprint': fingerprint,
                    'provider_settings': config['settings']}
        event = {'type': 'coach_prompt_ab', 'arm': slot['arm'], 'context': slot['case'],
                 'fingerprint': manifest['fingerprint'], 'admission': by_id.get(ref['attempt_id'], {}).get('admission'),
                 'empirical_evaluation': 'not_run'}
        record = {
            'call': {'agent': design.ROLE, 'call_id': ref['attempt_id'], 'requested_model': wire['model'],
                     'response_model': provider['response_model'], 'response_id': provider['response_id'],
                     'raw_content': provider.get('raw_content'), 'finish_reason': provider.get('finish_reason'),
                     'started_at': provider['started_at'], 'ended_at': provider['ended_at'],
                     'token_usage': saved['token_usage'], 'outcome': saved['status']},
            'messages': messages, 'request_event_id': ref['attempt_id'] + ':request',
            'provider_settings': config['settings'], 'response_format': wire['response_format'],
            'protocol_fingerprint': fingerprint, 'message_ids': [],
            'communication_events': [inference_event(provider), event], 'source_sha256': ref['sha256'],
        }
        groups.append((label, {'metadata': metadata, 'records': [record], 'source_digest': ref['sha256']}))
    return groups, [], omitted


def execute(path, fingerprint):
    directory, config, manifest = design.load(path)
    shared.require(fingerprint == manifest['fingerprint'], 'Exact Phase 4 fingerprint required')
    with execution_lock(directory):
        design.preflight(directory)
        backend = backend_for(config)
        scope = config['telemetry']
        key = outbox.verify_route(scope['destination'])
        route = openrouter.get_catalog_route()
        size = max(quote['bytes'] for quote in config['quotes'])
        output = config['settings']['max_tokens']
        shared.require(output <= route['max_completion_tokens']
                       and size + output + openrouter.CHAT_TEMPLATE_ALLOWANCE <= route['context_length'],
                       'CoreWeave route cannot support the frozen request limits')
        for slot in config['schedule']:
            label = f"{slot['case']}-{slot['arm']}"
            shared.require(not lens_export.query_spans(outbox.PROJECT, f'handoffforge-{directory.name}-{label}', key),
                           'Forge already has a conversation for this experiment')
        _, _, _, seed, archived = design.archive()
        shared.exclusive(directory / 'run.lock')
        shared.write(directory / 'authorization.json', {'fingerprint': fingerprint, 'at': utc_now(),
                                                        'scope': config['scope'], 'telemetry': scope, 'max_spend_usd': design.CAP})
        state = {'status': 'running', 'started_at': utc_now(), 'attempts': [], 'cycles': [],
                 'counts': {'agent': 0, 'coach': 0, 'evaluator': 0}, 'openrouter_spend': spend.initial(),
                 'reserved_tokens': 0, 'reported_tokens': 0, 'unknown_usage_attempts': 0}
        transport = spend.Transport(backend, directory, config, state)
        transport.persist()
        trials = []
        try:
            for slot in config['schedule']:
                source = config['inputs'][slot['case']]
                records = [*seed, *(row['feedback'] for row in archived[:source['archive_cycle'] - 1])]
                shared.require(shared.fingerprint(records) == source['history_sha256'], 'Bound admission history changed')
                trials.append(dispatch(transport, config, slot, records))
                shared.write(directory / 'results.json', {'status': 'running', 'trials': trials})
                transport.checkpoint()
            state['status'] = 'completed'
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, ModelError) as error:
            state.update(status='stopped', stop_reason=str(error).replace(backend.key, '[REDACTED]'))
        results = {
            'status': state['status'], 'fingerprint': fingerprint, 'trials': trials, 'attempt_counts': state['counts'],
            'spend': state['openrouter_spend'], 'stop_reason': state.get('stop_reason'), 'selection': 'none',
            'by_arm': {arm: {name: dict(Counter(r['admission'][name]['outcome'] for r in trials if r['arm'] == arm))
                            for name in ('original', 'revised')} for arm in ('A', 'B')},
        }
        shared.write(directory / 'results.json', results)
        shared.write(directory / 'COACH_REVIEW_DRAFT.json', review_draft(config, results))
        state.update(ended_at=utc_now(), results_sha256=shared.sha(directory / 'results.json'))
        transport.persist()
        seals = {name: shared.sha(directory / name) for name in
                 ('state.json', 'state-seal.json', 'results.json', 'COACH_REVIEW_DRAFT.json')}
        results['telemetry'] = isolated_outbox(project).deliver(directory, scope['destination'], scope['max_calls'],
                                                              scope['max_conversations'], seals)
        return results

"""Freeze and run the existing recursive controller on the reliability benchmark."""
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now
from prototype import experiment as shared
from prototype.coach_correction.coach import Rejection
from prototype.incident.engine import isolated
from prototype.openrouter_incident import spend
from prototype.reliability_uncertainty import benchmark, engine as baseline
from prototype.resilient.memory import rows_at
from prototype.uncertainty import engine as workflow
from . import coach

PACKAGE = Path(__file__).resolve().parent
POLICY = PACKAGE/'policy.json'
REVIEW = shared.ROOT/'review/reliability-uncertainty-recursive-20261212'
RECEIPT = REVIEW/'OFFLINE_TEST_RECEIPT.json'
PREFIX = 'reliability-uncertainty-recursive-'
EXPERIMENT = shared.ROOT_RUNS/(PREFIX+'20261212')
BASELINE_FINGERPRINT = 'e3a9ece33b6ddf96ce5b889e9affbc23d616336ead99af845ab55eebd0d20b2f'

controller = isolated(workflow, 'prototype.reliability_uncertainty._recursive_controller')
controller.REVIEW, controller.RECEIPT, controller.POLICY = REVIEW, RECEIPT, POLICY
runtime = controller.runtime
adapter = controller.adapter
budget = isolated(spend, 'prototype.openrouter_incident._reliability_recursive_spend')
original_quote = budget.quote


def quote(body, settings, ledger, cap):
    try:
        return original_quote(body, settings, ledger, cap)
    except ValueError as error:
        raise ValueError(str(error).replace('$1 budget', f'${cap} budget')) from None


budget.quote = quote


class Transport(budget.Transport):
    def call(self, kind, role, messages, payload, response_schema=None):
        if kind == 'agent':
            body = openrouter.request_body(role, messages, response_schema, self.f['settings'])
            if len(body) > self.f['policy']['max_agent_request_bytes']:
                self.stop('Agent request exceeds the original reliability baseline byte limit')
        return super().call(kind, role, messages, payload, response_schema)


def sources():
    files = [*PACKAGE.rglob('*.py'), POLICY]
    return {**baseline.sources(), **{f.relative_to(shared.ROOT).as_posix(): shared.sha(f) for f in sorted(files)}}


def baseline_origin():
    directory, frozen, state = baseline.controller.runtime.load(baseline.EXPERIMENT)
    manifest = shared.read_json(directory/'manifest.json')
    shared.require(manifest['fingerprint'] == BASELINE_FINGERPRINT and state['status'] == 'completed'
                   and state['counts'] == {'agent': 16, 'coach': 0} and len(state['cycles']) == 1
                   and state['selected'] == frozen['baseline_fingerprint'] and state['lineage'] == [state['selected']]
                   and not (directory/'holdout.lock').exists(), 'The completed reliability baseline changed')
    summary_path = directory/'cycles/01/baseline-summary.json'
    summary = shared.read_json(summary_path)
    shared.require(summary == {'status': 'complete', 'completed_cases': 4, 'planned_cases': 4, 'primary': [24, 25]}
                   and frozen['baseline'] == benchmark.initial_protocol(), 'Reliability reference baseline changed')
    return frozen, {
        'fingerprint': manifest['fingerprint'], 'protocol_fingerprint': frozen['baseline_fingerprint'],
        'state_sha256': shared.sha(directory/'state.json'), 'summary_sha256': shared.sha(summary_path),
        'baseline_primary': summary['primary'], 'baseline_reported_usd': state['openrouter_spend']['reported_usd'],
        'protected_holdout_commitment': manifest['holdout_commitment'],
    }


def frozen_for(directory):
    baseline_config, source = baseline_origin()
    policy = shared.read_json(POLICY)
    selection = benchmark.generate('selection')
    development = benchmark.generate('development')
    limits = shared.limits(policy['cycles'], len(development), len(selection))
    shared.require(limits == {'cycles': 10, 'investigations': 200, 'max_agent_attempts': 800,
                              'max_coach_attempts': 10, 'total': 810} and policy['selection_repetitions_per_arm'] == 2,
                   'Recursive budget or counterbalanced repetitions changed')
    for split, items in (('development', development), ('selection', selection)):
        shared.require(controller.binding(items) == baseline_config['dataset_commitments'][split],
                       'Prepared reliability case commitments changed')
    seed = shared.read_json(controller.SEED.parent/'policy.json')['paired_selection_seed']
    schedules = [benchmark.schedule(selection, seed+cycle) for cycle in range(1, policy['cycles']+1)]
    shared.require(all(len(schedule) == 16 and len({(r['case'], r['arm'], r['repetition']) for r in schedule}) == 16
                       for schedule in schedules), 'Each cycle needs all 16 counterbalanced slots')
    settings = {**baseline_config['settings'], 'max_request_bytes': policy['max_request_bytes'],
                'max_cost_usd': policy['max_spend_usd']}
    max_agent_bytes = baseline_config['policy']['max_request_bytes']
    output = settings['max_tokens']
    forecast = (Decimal(source['baseline_reported_usd']) * limits['max_agent_attempts'] / 16
                + openrouter.reservation(policy['max_request_bytes'], output) * limits['max_coach_attempts'])
    worst = (openrouter.reservation(max_agent_bytes, output) * limits['max_agent_attempts']
             + openrouter.reservation(policy['max_request_bytes'], output) * limits['max_coach_attempts'])
    return {
        **baseline_config, 'mode': 'recursive', 'experiment': directory.name, 'baseline_origin': source,
        'policy': {**limits, 'max_request_bytes': policy['max_request_bytes'], 'max_agent_request_bytes': max_agent_bytes,
                   'max_output_tokens': output, 'max_evaluator_attempts': 0, 'seconds': policy['seconds'],
                   'max_spend_usd': policy['max_spend_usd'],
                   'max_reserved_tokens': (limits['max_agent_attempts'] * max_agent_bytes
                       + limits['max_coach_attempts'] * policy['max_request_bytes']
                       + limits['total'] * (output + openrouter.CHAT_TEMPLATE_ALLOWANCE))},
        'settings': settings, 'sources': sources(), 'policy_sha256': shared.sha(POLICY),
        'test_receipt_sha256': controller.test_receipt(), 'development': development,
        'selection': selection, 'selection_schedules': schedules, 'coach_instruction': coach.COACH, 'coach_schema': coach.SCHEMA,
        'holdout_fingerprint': shared.fingerprint([]), 'holdout_schedule': [], 'holdout_investigations': 0,
        'scope': {'retries': 0, 'evaluator_attempts': 0, 'holdout_attempts': 0, 'operational_promotion': False},
        'telemetry': {**baseline_config['telemetry'], 'max_calls': limits['total'],
                      'max_conversations': limits['investigations']+limits['max_coach_attempts'], 'max_spans': 2*limits['total']},
        'estimated_spend_usd': format(forecast, 'f'),
        'conservative_total_usd': format(worst, 'f'),
    }


def folder(path):
    directory = shared.folder(path)
    shared.require(directory.name.startswith(PREFIX), 'Use a new reliability recursive directory')
    return directory


def prepare(path):
    directory = folder(path)
    config = frozen_for(directory)
    directory.mkdir(exist_ok=False)
    placeholder = directory/'holdout-private.json'
    shared.write(placeholder, [])
    shared.write(directory/'frozen-private.json', config)
    shared.write(directory/'manifest.json', {'fingerprint': shared.fingerprint(config), 'created_at': utc_now(),
                 'holdout_commitment': config['holdout_fingerprint'], 'holdout_file_sha256': shared.sha(placeholder),
                 'protected_holdout_commitment': config['baseline_origin']['protected_holdout_commitment']})
    shared.save_state(directory, {**shared.new_state(config), 'openrouter_spend': spend.initial()})
    return preflight(directory)


def preflight(path):
    directory, frozen, state = runtime.load(folder(path))
    shared.require(frozen == frozen_for(directory) and state['status'] == 'prepared' and not state['attempts']
                   and not state['cycles'] and not any(state['counts'].values())
                   and state['lineage'] == [frozen['baseline_fingerprint']] and state['selected'] == frozen['baseline_fingerprint']
                   and state['openrouter_spend'] == spend.initial() and shared.read_json(controller.SEED) == []
                   and not any((directory/name).exists() for name in ('authorization.json','run.lock','STOP','holdout.lock','progress.ndjson')),
                   'Recursive freeze, evidence scope, or unused state changed')
    return {'status': 'prepared', 'experiment': directory.relative_to(shared.ROOT).as_posix(),
            'fingerprint': shared.fingerprint(frozen), 'baseline_origin': frozen['baseline_origin'],
            'development_cases': [c['id'] for c in frozen['development']], 'selection_case_count': len(frozen['selection']),
            'selection_investigations_per_candidate': len(frozen['selection_schedules'][0]),
            'seed_records': 0, 'policy': frozen['policy'], 'scope': frozen['scope'], 'model': frozen['model'],
            'routing': frozen['settings']['routing'], 'telemetry': frozen['telemetry'],
            'estimated_spend_usd': frozen['estimated_spend_usd'],
            'all_requests_at_maximum_reservation_usd': frozen['conservative_total_usd'],
            'test_receipt_sha256': frozen['test_receipt_sha256']}


def primary(rows):
    completed = [r for r in rows if r['status'] == 'completed']
    cases = defaultdict(list)
    for row in rows:
        cases[row['case']].append({'repetition': row.get('repetition'), 'status': row['status'],
                                   'primary': row.get('metrics', {}).get('primary')})
    return {'completed': len(completed), 'recorded': len(rows),
            'primary': [sum(row['metrics']['primary'][i] for row in completed) for i in (0, 1)],
            'by_case': dict(cases)}


def readiness(observations, target):
    if len(observations) != target:
        return 'development_incomplete'
    if all(row['metrics']['primary'][0] == row['metrics']['primary'][1] > 0 for row in observations):
        return 'development_ceiling'
    return 'ready'


class Hooks(controller.Hooks):
    COACH = coach.COACH

    def curate(self, observations, instructions):
        records, _, frozen = adapter.CONTEXT.get()
        status = readiness(observations, len(frozen['development']))
        if status != 'ready':
            return {'examples': [], 'development_status': status}
        return coach.packet(observations, instructions, records)

    def compile_edit(self, value, packet, raw):
        records, _, _ = adapter.CONTEXT.get()
        try:
            return coach.compile_edit(value, packet, raw, records)
        except Rejection as error:
            if error.code == 'abstained':
                raise
            raise ValueError(f'{error.code}: {error}') from None


def record(directory, frozen, attempt, cycle, policy):
    row = controller.record(directory, frozen, attempt, cycle, policy)
    if attempt:
        saved = shared.read_json(directory/attempt['file'])
        value = saved.get('value') or {}
        row['prediction'] = value.get('prediction') if isinstance(value, dict) else None
        if row.get('admission') == 'rejected' and row.get('admission_reason'):
            row['admission_code'] = row['admission_reason'].split(':', 1)[0]
    return row


def attempt_totals(directory, references):
    attempts = [shared.read_json(directory/ref['file']) for ref in references]
    providers = [a.get('provider', {}) for a in attempts]
    latencies = [p['seconds'] for p in providers if p.get('seconds') is not None]
    costs = [Decimal(p['actual_cost_usd']) for p in providers if p.get('actual_cost_usd') is not None]
    token_fields = ('input_tokens', 'output_tokens', 'total_tokens')
    return {'attempts': len(attempts), 'usage_complete': sum(a.get('token_usage', {}).get('complete', False) for a in attempts),
            'tokens': {key: sum(a.get('token_usage', {}).get(key) or 0 for a in attempts) for key in token_fields},
            'provider_seconds': sum(latencies), 'latency_records': len(latencies), 'cost_records': len(costs),
            'reported_usd': format(sum(costs, Decimal(0)), 'f')}


def run_cycle(transport, frozen, number, parent, directory):
    offset = len(transport.state['attempts'])
    cycle, caught = adapter.run_cycle(transport, frozen, number, parent, directory)
    development = rows_at(directory, 'development')
    comparison = rows_at(directory, 'comparison')
    memory_path = directory/'coach-experience.json'
    memory = shared.read_json(memory_path)
    if caught is None and cycle['decision'] == 'skipped':
        stage = readiness([row for row in development if row['status'] == 'completed'], len(frozen['development']))
        if stage != 'ready':
            cycle.update(decision=stage, reasons={
                'development_ceiling': ['Every development record reached the primary fidelity ceiling'],
                'development_incomplete': ['Development evidence incomplete; coach not dispatched'],
            }[stage])
    if caught is None and memory['admission'] == 'abstained':
        cycle.update(decision='abstained', reasons=[memory['abstention_reason']])
    memory.update(selection=cycle['decision'], decision_reasons=cycle['reasons'])
    bound = cycle.get('coach_attempt', 0)
    attempted = transport.state['attempts']
    coach_attempt = shared.read_json(transport.directory/attempted[bound-1]['file']) if 0 < bound <= len(attempted) else None
    selection = defaultdict(list)
    for row in comparison:
        selection[row['arm']].append(row)
    score_path = directory/'comparison.json'
    report = {'cycle': number, 'parent': cycle['parent'], 'candidate': cycle['candidate'], 'selected': cycle['selected'],
              'parent_development': primary(development),
              'coach': {'attempt_id': (coach_attempt or {}).get('attempt_id'), 'raw': (coach_attempt or {}).get('raw_content')
                         or (coach_attempt or {}).get('provider', {}).get('raw_content'),
                        'role': memory.get('role'), 'hypothesis': memory.get('weakness'), 'prediction': memory.get('prediction'),
                        'amendment': memory.get('append'), 'admission': memory['admission'],
                        'reason': memory.get('admission_reason') or memory.get('abstention_reason')},
              'selection_performance': {arm: primary(selection[arm]) for arm in ('parent','candidate')},
              'regression_and_gain_checks': shared.read_json(score_path) if score_path.exists() else None,
              'evaluation': memory['evaluation'], 'decision': cycle['decision'], 'reasons': cycle['reasons'],
              'usage': attempt_totals(transport.directory, attempted[offset:]), 'spend_after_cycle': transport.state['openrouter_spend']}
    shared.write(memory_path, memory)
    shared.write(directory/'cycle-report.json', report)
    for name in (memory_path.name, 'cycle-report.json'):
        cycle['artifact_hashes'][name] = shared.sha(directory/name)
    shared.write(directory/'cycle.json', cycle)
    return cycle, caught


def exclude_holdout(*args, **kwargs):
    raise ValueError('This authorization cannot dispatch holdout cases')


controller.sources = adapter.sources = runtime.sources = sources
adapter.POLICY = runtime.POLICY = POLICY
adapter.preflight = runtime.preflight = preflight
runtime.Transport, runtime.b, runtime.run_cycle = Transport, Hooks(), run_cycle
runtime.evaluate_holdout = exclude_holdout
adapter.memory.record = record


def execute(path, fingerprint):
    directory, frozen, _ = runtime.load(folder(path))
    shared.require(fingerprint == shared.fingerprint(frozen), 'Exact recursive reliability fingerprint required')
    with controller.execution_lock(directory):
        preflight(directory)
        backend = controller.backend_for(frozen)
        scope = frozen['telemetry']
        key = controller.outbox.verify_route(scope['destination'])
        route = openrouter.get_catalog_route()
        settings = frozen['settings']
        shared.require(settings['max_tokens'] <= route['max_completion_tokens']
                       and settings['max_request_bytes']+settings['max_tokens']+openrouter.CHAT_TEMPLATE_ALLOWANCE
                       <= route['context_length'], 'Pinned route cannot support the frozen limits')
        first = frozen['development'][0]['id']
        label = f'handoffforge-automatic-prototype-{directory.name}-01-development-{first}'
        shared.require(not controller.lens_export.query_spans(controller.outbox.PROJECT,label,key),
                       'Forge already contains a conversation for this experiment')
        state = runtime.execute(directory, backend, approval=fingerprint)
        shared.write(directory/'telemetry-authorization.json',
                     {'fingerprint': fingerprint, 'scope': scope, 'authorized_at': utc_now()})
        cycles = [shared.read_json(directory/'cycles'/f"{row['cycle']:02d}"/'cycle-report.json') for row in state['cycles']]
        report = {'status': state['status'], 'reason': state.get('stop_reason'), 'fingerprint': fingerprint,
                  'cycles': cycles, 'counts': state['counts'], 'lineage': state['lineage'], 'selected': state['selected'],
                  'spend': state['openrouter_spend'], 'usage': attempt_totals(directory, state['attempts'])}
        path = directory/'execution-report.json'
        shared.write(path, report)
        seals = {name:shared.sha(directory/name) for name in ('state.json','state-seal.json',path.name)}
        try:
            telemetry = controller.isolated_outbox(controller.project).deliver(directory, scope['destination'],
                         scope['max_calls'], scope['max_conversations'], seals)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
            detail = str(error).replace(key, '[REDACTED]').replace(backend.key, '[REDACTED]')
            telemetry = {'status': 'failed', 'error': detail[:300], 'new_inference_calls_for_telemetry': 0}
            shared.write(directory/'telemetry/summary.json', telemetry)
        return {**report, 'telemetry': telemetry}
